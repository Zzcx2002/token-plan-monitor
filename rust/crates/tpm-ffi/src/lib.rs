#![deny(unsafe_op_in_unsafe_fn)]

//! Flat C-ABI v2 boundary (`TPM_FFI_ABI_VERSION = 2`) for macOS Swift/AppKit
//! and foreign callers.
//! - Exact 14 production + 3 probe `extern "C"` exports (zero unregistered bare exports).
//! - 100% wrapped in `std::panic::catch_unwind` (no panic crosses FFI).
//! - Write-only Vault: plaintext credentials never leave `tpm_runtime_vault_write_json`.

mod dispatch;
mod dispatch_agents;
mod dispatch_catalog;
mod dispatch_hookup;
mod dispatch_hookup_catalog;
mod dispatch_hookup_h1;
mod runtime_state;
mod self_check;
mod snapshot_dashboard_dto;
mod snapshot_dto;
mod vault_write;

#[cfg(test)]
mod tests_v2;
#[cfg(test)]
mod tests_v2_agents;
#[cfg(test)]
mod tests_v2_dto;
#[cfg(test)]
mod tests_v2_h1;
#[cfg(test)]
mod tests_v2_h2;
#[cfg(test)]
mod tests_v2_h3;
#[cfg(test)]
mod tests_v2_m2;

use std::ffi::{c_char, c_void, CStr, CString};
use std::panic::{self, AssertUnwindSafe};
use std::path::PathBuf;
use std::ptr;
#[cfg(any(test, feature = "ffi-test-probes"))]
use std::sync::atomic::{AtomicU64, Ordering};

use tpm_core::runtime::state_load::load_live_view_state_with_default_idle;

#[cfg(test)]
pub(crate) use crate::runtime_state::recent_ffi_logs;
pub use crate::runtime_state::TpmRuntime;

/// Frozen C-ABI contract version (v2).
pub const TPM_FFI_ABI_VERSION: u32 = 2;
const _: () = assert!(TPM_FFI_ABI_VERSION == tpm_core::runtime::TPM_CONTRACT_ABI_VERSION);

/// Event kinds delivered to [`TpmEventCallback`].
pub const TPM_EVENT_SNAPSHOT_UPDATED: u32 = 1;
pub const TPM_EVENT_REFRESH_FAILED: u32 = 2;
pub const TPM_EVENT_CONFIG_CHANGED: u32 = 3;
pub const TPM_EVENT_ALERT_TRIGGERED: u32 = 4;
pub const TPM_EVENT_PROXY_STATUS_CHANGED: u32 = 5;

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

/// Callback invoked on revision or runtime event changes: `on_event(ctx, kind, revision)`.
pub type TpmEventCallback =
    Option<unsafe extern "C" fn(ctx: *mut c_void, kind: u32, revision: u64)>;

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

    pub(crate) fn from_string(value: String) -> Self {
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

/// Return the compiled C-ABI version (`TPM_FFI_ABI_VERSION = 2`).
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
        runtime_state::ensure_ffi_log_sink();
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
        let runtime = Box::into_raw(Box::new(TpmRuntime::new(data_dir)));
        track_alloc_inc();
        runtime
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
                let boxed = Box::from_raw(runtime);
                boxed.stop_collector();
                drop(boxed);
            }
            track_alloc_dec();
        }
    });
}

/// Compute the 16-hex scope hash for `runtime`'s data directory.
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
        TpmOwnedStr::from_string(snapshot_dto::build_snapshot_json(rt))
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

/// Trigger a state refresh (async via background collector when running, sync otherwise).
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
        rt.invalidate_meta_cache();
        if let Ok(guard) = rt.collector.lock() {
            if let Some(ref c) = *guard {
                c.trigger_refresh();
                return 0;
            }
        }
        let next = load_live_view_state_with_default_idle(&rt.data_dir, false, false);
        if let Ok(mut g) = rt.current_state.lock() {
            *g = Some(next);
        }
        let _ = rt.bump_and_notify(TPM_EVENT_SNAPSHOT_UPDATED);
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

/// Idempotently start the background collector and optional lazy metered proxy.
///
/// # Safety
/// `runtime` must be null or a valid live pointer from [`tpm_runtime_new`].
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_start(runtime: *mut TpmRuntime) -> i32 {
    ffi_catch_unwind(-1, || {
        if runtime.is_null() {
            return -1;
        }
        // SAFETY: Caller guarantees `runtime` is a live `TpmRuntime` pointer.
        unsafe { &*runtime }.start_collector()
    })
}

/// Idempotently stop the background collector and drain workers (< 5s).
///
/// # Safety
/// `runtime` must be null or a valid live pointer from [`tpm_runtime_new`].
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_stop(runtime: *mut TpmRuntime) -> i32 {
    ffi_catch_unwind(-1, || {
        if runtime.is_null() {
            return -1;
        }
        // SAFETY: Caller guarantees `runtime` is a live `TpmRuntime` pointer.
        unsafe { &*runtime }.stop_collector();
        0
    })
}

/// Dispatch a unified JSON command against `runtime`. Free returned string with [`tpm_str_free`].
///
/// # Safety
/// `runtime` must be null or live; `command_json_utf8` must be null or valid NUL-terminated UTF-8.
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_dispatch_json(
    runtime: *mut TpmRuntime,
    command_json_utf8: *const c_char,
) -> TpmOwnedStr {
    ffi_catch_unwind(TpmOwnedStr::empty(), || {
        if runtime.is_null() || command_json_utf8.is_null() {
            return TpmOwnedStr::from_string(
                r#"{"ok":false,"error_zh":"运行时或命令参数为空"}"#.to_string(),
            );
        }
        // SAFETY: Caller guarantees valid live pointer and NUL-terminated C string.
        let (rt, cstr) = unsafe { (&*runtime, CStr::from_ptr(command_json_utf8)) };
        let Ok(raw_json) = cstr.to_str() else {
            return TpmOwnedStr::from_string(
                r#"{"ok":false,"error_zh":"命令 JSON 不是有效 UTF-8"}"#.to_string(),
            );
        };
        TpmOwnedStr::from_string(dispatch::handle_dispatch_json(rt, raw_json))
    })
}

/// Write-only credential vault entrypoint. Zero plaintext ever crosses back out of FFI.
///
/// # Safety
/// `runtime` must be null or live; `payload_json_utf8` must be null or valid NUL-terminated UTF-8.
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_vault_write_json(
    runtime: *mut TpmRuntime,
    payload_json_utf8: *const c_char,
) -> TpmOwnedStr {
    ffi_catch_unwind(TpmOwnedStr::empty(), || {
        if runtime.is_null() || payload_json_utf8.is_null() {
            return TpmOwnedStr::from_string(
                r#"{"ok":false,"saved":false,"masked_suffix":null,"ak_masked_suffix":null,"error_zh":"运行时或凭据参数为空"}"#
                    .to_string(),
            );
        }
        // SAFETY: Caller guarantees valid live pointer and NUL-terminated C string.
        let (rt, raw_slice) = unsafe { (&*runtime, CStr::from_ptr(payload_json_utf8).to_bytes()) };
        let mut owned_bytes = raw_slice.to_vec();
        let resp = vault_write::handle_vault_write(rt.vault.as_ref(), &mut owned_bytes);
        rt.invalidate_meta_cache();
        TpmOwnedStr::from_string(resp)
    })
}

/// Execute the zero-GUI `agent-hook` CLI path (< 15ms).
///
/// # Safety
/// `args_json_utf8` and `stdin_utf8` must each be null or a valid NUL-terminated UTF-8 string.
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_cli_agent_hook(
    args_json_utf8: *const c_char,
    stdin_utf8: *const c_char,
) -> i32 {
    ffi_catch_unwind(0, || {
        let args: Vec<String> = if args_json_utf8.is_null() {
            Vec::new()
        } else {
            // SAFETY: Caller guarantees valid NUL-terminated UTF-8 when non-null.
            let Ok(raw) = unsafe { CStr::from_ptr(args_json_utf8) }.to_str() else {
                return -1;
            };
            let Ok(v) = serde_json::from_str::<Vec<String>>(raw) else {
                return -1;
            };
            v
        };
        let stdin_opt = if stdin_utf8.is_null() {
            None
        } else {
            // SAFETY: Caller guarantees valid NUL-terminated UTF-8 when non-null.
            let Ok(s) = unsafe { CStr::from_ptr(stdin_utf8) }.to_str() else {
                return -1;
            };
            Some(s)
        };
        tpm_core::hook::run_hook_cli(&args, stdin_opt)
    })
}

/// Run the core self-check and return JSON diagnostics. Free with [`tpm_str_free`].
///
/// # Safety
/// `runtime` must be null or a valid live pointer from [`tpm_runtime_new`].
#[no_mangle]
pub unsafe extern "C" fn tpm_runtime_self_check_json(
    runtime: *const TpmRuntime,
    skip_vault: bool,
) -> TpmOwnedStr {
    ffi_catch_unwind(TpmOwnedStr::empty(), || {
        if runtime.is_null() {
            return TpmOwnedStr::from_string(
                r#"{"ok":false,"error":"runtime is null"}"#.to_string(),
            );
        }
        // SAFETY: Caller guarantees `runtime` is a live `TpmRuntime` pointer.
        let rt = unsafe { &*runtime };
        TpmOwnedStr::from_string(self_check::run_self_check_json(rt, skip_vault))
    })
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
        let _ = rt.revision.load(std::sync::atomic::Ordering::Acquire);
        0
    })
}

/// Return active (unfreed) allocations tracked by `tpm-ffi` (`TpmRuntime` + `TpmOwnedStr`).
#[cfg(any(test, feature = "ffi-test-probes"))]
#[no_mangle]
pub extern "C" fn tpm_ffi_active_allocations() -> u64 {
    ffi_catch_unwind(u64::MAX, || ACTIVE_ALLOCATIONS.load(Ordering::Acquire))
}
