#![deny(unsafe_op_in_unsafe_fn)]

//! Flat C-ABI boundary for future macOS Swift/AppKit and foreign callers.
//! Every `extern "C"` entrypoint wraps its body in `std::panic::catch_unwind`
//! so panics never unwind across FFI.

use std::ffi::{c_char, c_void, CStr, CString};
use std::panic::{self, AssertUnwindSafe};
use std::path::PathBuf;
use std::ptr;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;

/// Frozen C-ABI contract version.
pub const TPM_FFI_ABI_VERSION: u32 = 1;

/// Event kinds delivered to [`TpmEventCallback`].
pub const TPM_EVENT_SNAPSHOT_UPDATED: u32 = 1;
pub const TPM_EVENT_REFRESH_FAILED: u32 = 2;

#[cfg(any(test, feature = "ffi-test-probes"))]
static ACTIVE_ALLOCATIONS: AtomicU64 = AtomicU64::new(0);

#[inline]
fn track_alloc_inc() {
    #[cfg(any(test, feature = "ffi-test-probes"))]
    ACTIVE_ALLOCATIONS.fetch_add(1, Ordering::Relaxed);
}

#[inline]
fn track_alloc_dec() {
    #[cfg(any(test, feature = "ffi-test-probes"))]
    ACTIVE_ALLOCATIONS.fetch_sub(1, Ordering::Relaxed);
}

/// Callback invoked on revision changes: `on_event(ctx, kind, revision)`.
pub type TpmEventCallback =
    Option<unsafe extern "C" fn(ctx: *mut c_void, kind: u32, revision: u64)>;

#[derive(Clone, Copy)]
struct CallbackSlot {
    func: TpmEventCallback,
    ctx: usize,
}

/// Opaque runtime handle owned by foreign callers and freed via [`tpm_runtime_free`].
pub struct TpmRuntime {
    data_dir: PathBuf,
    revision: AtomicU64,
    callback: Mutex<CallbackSlot>,
}

/// Heap-allocated NUL-terminated UTF-8 string returned across FFI; free via [`tpm_str_free`].
#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct TpmOwnedStr {
    pub ptr: *mut c_char,
    pub len: usize,
}

impl TpmOwnedStr {
    pub const fn empty() -> Self {
        Self {
            ptr: ptr::null_mut(),
            len: 0,
        }
    }

    fn from_string(value: String) -> Self {
        let len = value.len();
        match CString::new(value) {
            Ok(cstr) => {
                track_alloc_inc();
                Self {
                    ptr: cstr.into_raw(),
                    len,
                }
            }
            Err(_) => Self::empty(),
        }
    }
}

/// Catch any Rust panic before crossing an `extern "C"` boundary.
pub fn ffi_catch_unwind<T, F>(fallback: T, f: F) -> T
where
    F: FnOnce() -> T,
{
    match panic::catch_unwind(AssertUnwindSafe(f)) {
        Ok(val) => val,
        Err(_) => fallback,
    }
}

/// Return the compiled C-ABI version (`TPM_FFI_ABI_VERSION = 1`).
#[no_mangle]
pub extern "C" fn tpm_ffi_abi_version() -> u32 {
    ffi_catch_unwind(0, || TPM_FFI_ABI_VERSION)
}

/// Allocate a new [`TpmRuntime`] scoped to `data_dir_utf8` (or default data directory when null).
///
/// # Safety
/// If `data_dir_utf8` is non-null, it must point to a valid NUL-terminated UTF-8 string.
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_new(data_dir_utf8: *const c_char) -> *mut TpmRuntime {
    ffi_catch_unwind(ptr::null_mut(), || {
        let data_dir = if data_dir_utf8.is_null() {
            tpm_core::paths::data_directory()
        } else {
            // SAFETY: Caller contract guarantees a valid NUL-terminated C string when non-null.
            let cstr = unsafe { CStr::from_ptr(data_dir_utf8) };
            match cstr.to_str() {
                Ok(s) if !s.trim().is_empty() => PathBuf::from(s.trim()),
                _ => return ptr::null_mut(),
            }
        };
        track_alloc_inc();
        Box::into_raw(Box::new(TpmRuntime {
            data_dir,
            revision: AtomicU64::new(1),
            callback: Mutex::new(CallbackSlot { func: None, ctx: 0 }),
        }))
    })
}

/// Free a [`TpmRuntime`] handle previously allocated by [`tpm_runtime_new`]. Null is a no-op.
///
/// # Safety
/// `runtime` must be null or a live pointer returned by [`tpm_runtime_new`] not yet freed.
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_free(runtime: *mut TpmRuntime) {
    ffi_catch_unwind((), || {
        if !runtime.is_null() {
            // SAFETY: `runtime` came from `Box::into_raw` in `tpm_runtime_new` and is freed once.
            unsafe {
                drop(Box::from_raw(runtime));
            }
            track_alloc_dec();
        }
    });
}

/// Compute the 16-hex scope hash for `runtime`'s data directory.
/// Caller must free the returned string with [`tpm_str_free`].
///
/// # Safety
/// `runtime` must be null or a valid live pointer from [`tpm_runtime_new`].
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_scope_hash(runtime: *const TpmRuntime) -> TpmOwnedStr {
    ffi_catch_unwind(TpmOwnedStr::empty(), || {
        if runtime.is_null() {
            return TpmOwnedStr::empty();
        }
        // SAFETY: Caller guarantees `runtime` is a live `TpmRuntime` pointer for this call.
        let rt = unsafe { &*runtime };
        match tpm_core::paths::scope_hash(&rt.data_dir) {
            Ok(hash) => TpmOwnedStr::from_string(hash),
            Err(_) => TpmOwnedStr::empty(),
        }
    })
}

/// Serialize an immutable JSON snapshot of `runtime` state. Free with [`tpm_str_free`].
///
/// # Safety
/// `runtime` must be null or a valid live pointer from [`tpm_runtime_new`].
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_snapshot_json(runtime: *const TpmRuntime) -> TpmOwnedStr {
    ffi_catch_unwind(TpmOwnedStr::empty(), || {
        if runtime.is_null() {
            return TpmOwnedStr::empty();
        }
        // SAFETY: Caller guarantees `runtime` is a live `TpmRuntime` pointer for this call.
        let rt = unsafe { &*runtime };
        let scope = tpm_core::paths::scope_hash(&rt.data_dir).unwrap_or_default();
        let rev = rt.revision.load(Ordering::Acquire);
        let payload = serde_json::json!({
            "abi_version": TPM_FFI_ABI_VERSION,
            "revision": rev,
            "scope_hash": scope,
            "data_dir": rt.data_dir.display().to_string(),
        });
        TpmOwnedStr::from_string(payload.to_string())
    })
}

/// Register or clear (`callback = None`) the event notification callback.
///
/// # Safety
/// `runtime` must be null or a valid live pointer from [`tpm_runtime_new`].
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_register_callback(
    runtime: *mut TpmRuntime,
    callback: TpmEventCallback,
    ctx: *mut c_void,
) -> i32 {
    ffi_catch_unwind(-1, || {
        if runtime.is_null() {
            return -1;
        }
        // SAFETY: Caller guarantees `runtime` is a live `TpmRuntime` pointer.
        let rt = unsafe { &*runtime };
        match rt.callback.lock() {
            Ok(mut slot) => {
                slot.func = callback;
                slot.ctx = ctx as usize;
                0
            }
            Err(_) => -1,
        }
    })
}

/// Trigger a synchronous state refresh, bump revision, and notify registered callback.
///
/// # Safety
/// `runtime` must be null or a valid live pointer from [`tpm_runtime_new`].
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_refresh(runtime: *mut TpmRuntime) -> i32 {
    ffi_catch_unwind(-1, || {
        if runtime.is_null() {
            return -1;
        }
        // SAFETY: Caller guarantees `runtime` is a live `TpmRuntime` pointer.
        let rt = unsafe { &*runtime };
        let next_rev = rt.revision.fetch_add(1, Ordering::AcqRel).saturating_add(1);
        let slot = rt.callback.lock().ok().map(|g| *g);
        if let Some(cb_slot) = slot {
            if let Some(cb) = cb_slot.func {
                // SAFETY: Caller registered a valid callback function pointer and opaque context.
                unsafe {
                    cb(
                        cb_slot.ctx as *mut c_void,
                        TPM_EVENT_SNAPSHOT_UPDATED,
                        next_rev,
                    );
                }
            }
        }
        0
    })
}

/// Release a [`TpmOwnedStr`] returned by `tpm-ffi`. Null `ptr` is a safe no-op.
///
/// # Safety
/// `owned.ptr` must be null or a live pointer created by `CString::into_raw` inside `tpm-ffi`.
#[no_mangle]
pub unsafe extern "C" fn tpm_str_free(owned: TpmOwnedStr) {
    ffi_catch_unwind((), || {
        if !owned.ptr.is_null() {
            // SAFETY: `owned.ptr` was produced by `CString::into_raw` and is reclaimed once here.
            unsafe {
                drop(CString::from_raw(owned.ptr));
            }
            track_alloc_dec();
        }
    });
}

/// Deterministic FFI panic-containment probe: returns `0` normally, `-1` if a panic was caught.
#[cfg(any(test, feature = "ffi-test-probes"))]
#[no_mangle]
pub extern "C" fn tpm_ffi_catch_unwind_probe(should_panic: bool) -> i32 {
    ffi_catch_unwind(-1, || {
        if should_panic {
            panic!("intentional FFI boundary panic probe");
        }
        0
    })
}

/// Panic-injection stress helper: optionally panics inside runtime boundary, returns `-1` if caught.
///
/// # Safety
/// `runtime` must be null or a valid live pointer from [`tpm_runtime_new`].
#[cfg(any(test, feature = "ffi-test-probes"))]
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_inject_panic(
    runtime: *mut TpmRuntime,
    should_panic: bool,
) -> i32 {
    ffi_catch_unwind(-1, || {
        if runtime.is_null() {
            return -1;
        }
        if should_panic {
            panic!("intentional tpm_runtime panic injection");
        }
        // SAFETY: Caller guarantees `runtime` is live when non-null.
        let rt = unsafe { &*runtime };
        let _ = rt.revision.load(Ordering::Acquire);
        0
    })
}

/// Return active (unfreed) allocations tracked by `tpm-ffi` (`TpmRuntime` + `TpmOwnedStr`).
#[cfg(any(test, feature = "ffi-test-probes"))]
#[no_mangle]
pub extern "C" fn tpm_ffi_active_allocations() -> u64 {
    ffi_catch_unwind(u64::MAX, || ACTIVE_ALLOCATIONS.load(Ordering::Acquire))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicUsize;

    unsafe extern "C" fn test_on_event(ctx: *mut c_void, kind: u32, revision: u64) {
        if !ctx.is_null() && kind == TPM_EVENT_SNAPSHOT_UPDATED && revision >= 2 {
            // SAFETY: `ctx` points to a live `AtomicUsize` passed by the test below.
            let counter = unsafe { &*(ctx as *const AtomicUsize) };
            counter.fetch_add(1, Ordering::Relaxed);
        }
    }

    #[test]
    fn header_symbol_and_abi_version_parity() -> Result<(), Box<dyn std::error::Error>> {
        let header = include_str!("../include/tpm_ffi.h");
        assert!(
            header.contains(&format!(
                "#define TPM_FFI_ABI_VERSION {TPM_FFI_ABI_VERSION}u"
            )),
            "include/tpm_ffi.h ABI version must match TPM_FFI_ABI_VERSION"
        );
        let expected_symbols = [
            "tpm_ffi_abi_version(",
            "tpm_runtime_new(",
            "tpm_runtime_free(",
            "tpm_runtime_scope_hash(",
            "tpm_runtime_snapshot_json(",
            "tpm_runtime_register_callback(",
            "tpm_runtime_refresh(",
            "tpm_str_free(",
            "tpm_ffi_catch_unwind_probe(",
            "tpm_runtime_inject_panic(",
            "tpm_ffi_active_allocations(",
        ];
        let src = include_str!("lib.rs");
        for sym in expected_symbols {
            let fn_name = sym.trim_end_matches('(');
            assert!(
                header.contains(sym),
                "missing symbol `{fn_name}` in include/tpm_ffi.h"
            );
            assert!(
                src.contains(&format!("fn {fn_name}(")),
                "missing export `{fn_name}` in src/lib.rs"
            );
        }
        Ok(())
    }

    #[test]
    fn abi_version_and_panic_containment() {
        assert_eq!(tpm_ffi_abi_version(), 1);
        assert_eq!(tpm_ffi_catch_unwind_probe(false), 0);
        assert_eq!(tpm_ffi_catch_unwind_probe(true), -1);
    }

    #[test]
    fn runtime_lifecycle_snapshot_callback_and_owned_str_free(
    ) -> Result<(), Box<dyn std::error::Error>> {
        let dir = std::env::temp_dir().join(format!("tpm-ffi-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir)?;
        let c_dir = CString::new(dir.to_string_lossy().as_ref())?;
        let hits = AtomicUsize::new(0);

        // SAFETY: `c_dir` is a valid NUL-terminated UTF-8 string.
        let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
        assert!(!rt.is_null());

        // SAFETY: `rt` is a valid live handle returned by `tpm_runtime_new`.
        unsafe {
            assert_eq!(
                tpm_runtime_register_callback(
                    rt,
                    Some(test_on_event),
                    (&hits as *const AtomicUsize).cast_mut().cast::<c_void>()
                ),
                0
            );
            assert_eq!(tpm_runtime_refresh(rt), 0);
            assert_eq!(tpm_runtime_inject_panic(rt, true), -1);
            assert_eq!(tpm_runtime_inject_panic(rt, false), 0);
        }
        assert_eq!(hits.load(Ordering::Relaxed), 1);

        // SAFETY: `rt` is live; returned strings are freed exactly once.
        let owned = unsafe { tpm_runtime_scope_hash(rt) };
        let snap = unsafe { tpm_runtime_snapshot_json(rt) };
        assert!(!owned.ptr.is_null() && owned.len == 16);
        assert!(!snap.ptr.is_null() && snap.len > 10);

        // SAFETY: `snap.ptr` is a valid NUL-terminated UTF-8 JSON string.
        let snap_s = unsafe { CStr::from_ptr(snap.ptr) }.to_str()?.to_string();
        assert!(snap_s.contains("\"abi_version\":1") && snap_s.contains("\"revision\":2"));

        // SAFETY: Each handle/string is freed exactly once; null frees are also verified.
        unsafe {
            tpm_str_free(owned);
            tpm_str_free(snap);
            tpm_str_free(TpmOwnedStr::empty());
            tpm_runtime_free(rt);
            tpm_runtime_free(ptr::null_mut());
        }

        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }
}
