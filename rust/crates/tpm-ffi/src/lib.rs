#![deny(unsafe_op_in_unsafe_fn)]

//! Flat C-ABI boundary for future macOS Swift/AppKit and foreign callers.
//! Every `extern "C"` entrypoint wraps its body in `std::panic::catch_unwind`
//! so panics never unwind across FFI.

use std::ffi::{c_char, CStr, CString};
use std::panic::{self, AssertUnwindSafe};
use std::path::PathBuf;
use std::ptr;

/// Frozen C-ABI contract version.
pub const TPM_FFI_ABI_VERSION: u32 = 1;

/// Opaque runtime handle owned by foreign callers and freed via [`tpm_runtime_free`].
pub struct TpmRuntime {
    data_dir: PathBuf,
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
            Ok(cstr) => Self {
                ptr: cstr.into_raw(),
                len,
            },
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
        Box::into_raw(Box::new(TpmRuntime { data_dir }))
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
        }
    });
}

/// Deterministic FFI panic-containment probe: returns `0` normally, `-1` if a panic was caught.
#[no_mangle]
pub extern "C" fn tpm_ffi_catch_unwind_probe(should_panic: bool) -> i32 {
    ffi_catch_unwind(-1, || {
        if should_panic {
            panic!("intentional FFI boundary panic probe");
        }
        0
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn abi_version_and_panic_containment() {
        assert_eq!(tpm_ffi_abi_version(), 1);
        assert_eq!(tpm_ffi_catch_unwind_probe(false), 0);
        assert_eq!(tpm_ffi_catch_unwind_probe(true), -1);
    }

    #[test]
    fn runtime_lifecycle_and_owned_str_free() -> Result<(), Box<dyn std::error::Error>> {
        let dir = std::env::temp_dir().join(format!("tpm-ffi-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir)?;
        let c_dir = CString::new(dir.to_string_lossy().as_ref())?;

        // SAFETY: `c_dir` is a valid NUL-terminated UTF-8 string.
        let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
        assert!(!rt.is_null());

        // SAFETY: `rt` is a valid live handle returned by `tpm_runtime_new`.
        let owned = unsafe { tpm_runtime_scope_hash(rt) };
        assert!(!owned.ptr.is_null());
        assert_eq!(owned.len, 16);

        // SAFETY: `owned.ptr` is a valid NUL-terminated UTF-8 C string from `tpm_runtime_scope_hash`.
        let hash_str = unsafe { CStr::from_ptr(owned.ptr) }.to_str()?.to_string();
        assert_eq!(hash_str.len(), 16);

        // SAFETY: Each handle/string is freed exactly once; null frees are also verified.
        unsafe {
            tpm_str_free(owned);
            tpm_str_free(TpmOwnedStr::empty());
            tpm_runtime_free(rt);
            tpm_runtime_free(ptr::null_mut());
        }

        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }
}
