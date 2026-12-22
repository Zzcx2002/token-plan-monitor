//! 10,000-call cross-boundary C ABI stress & panic-injection gate for `tpm-ffi`.

use std::ffi::{c_void, CStr, CString};
use std::ptr;
use std::sync::atomic::{AtomicU64, Ordering};

use tpm_ffi::{
    tpm_ffi_abi_version, tpm_ffi_active_allocations, tpm_ffi_catch_unwind_probe, tpm_runtime_free,
    tpm_runtime_inject_panic, tpm_runtime_new, tpm_runtime_refresh, tpm_runtime_register_callback,
    tpm_runtime_scope_hash, tpm_runtime_snapshot_json, tpm_str_free, TpmOwnedStr,
    TPM_EVENT_SNAPSHOT_UPDATED,
};

unsafe extern "C" fn stress_callback(ctx: *mut c_void, kind: u32, _revision: u64) {
    if !ctx.is_null() && kind == TPM_EVENT_SNAPSHOT_UPDATED {
        // SAFETY: `ctx` points to a live `AtomicU64` owned by the stress test.
        let counter = unsafe { &*(ctx as *const AtomicU64) };
        counter.fetch_add(1, Ordering::Relaxed);
    }
}

#[test]
fn stress_10k_cross_boundary_calls_with_panic_injection() -> Result<(), Box<dyn std::error::Error>>
{
    let base_allocs = tpm_ffi_active_allocations();
    let dir = std::env::temp_dir().join(format!("tpm-ffi-stress-{}", std::process::id()));
    std::fs::create_dir_all(&dir)?;
    let c_dir = CString::new(dir.to_string_lossy().as_ref())?;
    let event_count = AtomicU64::new(0);

    // SAFETY: `c_dir` is a valid NUL-terminated UTF-8 string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    // SAFETY: `rt` is live; callback context outlives callback registration.
    unsafe {
        assert_eq!(
            tpm_runtime_register_callback(
                rt,
                Some(stress_callback),
                (&event_count as *const AtomicU64)
                    .cast_mut()
                    .cast::<c_void>()
            ),
            0
        );
    }

    let mut panics_caught = 0u64;
    let mut refreshes = 0u64;
    let total_calls = 10_000usize;
    for i in 0..total_calls {
        match i % 5 {
            0 => {
                assert_eq!(tpm_ffi_abi_version(), 1);
            }
            1 => {
                // SAFETY: `rt` is valid and returned string is freed immediately.
                let hash = unsafe { tpm_runtime_scope_hash(rt) };
                assert!(!hash.ptr.is_null() && hash.len == 16);
                unsafe { tpm_str_free(hash) };
            }
            2 => {
                // SAFETY: `rt` is valid and JSON snapshot is validated & freed immediately.
                let snap = unsafe { tpm_runtime_snapshot_json(rt) };
                assert!(!snap.ptr.is_null() && snap.len > 10);
                // SAFETY: `snap.ptr` is valid UTF-8 CString.
                let s = unsafe { CStr::from_ptr(snap.ptr) }.to_str()?;
                assert!(s.starts_with('{') && s.ends_with('}'));
                unsafe { tpm_str_free(snap) };
            }
            3 => {
                // SAFETY: `rt` is valid and callback is registered.
                unsafe {
                    assert_eq!(tpm_runtime_refresh(rt), 0);
                }
                refreshes += 1;
            }
            _ => {
                let inject = i % 10 == 4;
                if inject {
                    assert_eq!(tpm_ffi_catch_unwind_probe(true), -1);
                    // SAFETY: `rt` is valid; deliberate panic must not cross ABI or corrupt state.
                    assert_eq!(unsafe { tpm_runtime_inject_panic(rt, true) }, -1);
                    panics_caught += 1;
                } else {
                    assert_eq!(tpm_ffi_catch_unwind_probe(false), 0);
                    // SAFETY: `rt` is valid.
                    assert_eq!(unsafe { tpm_runtime_inject_panic(rt, false) }, 0);
                }
            }
        }
        // Assert bounded live allocation count on every iteration (only `rt` itself is live).
        assert_eq!(
            tpm_ffi_active_allocations(),
            base_allocs + 1,
            "leaked allocation detected at iteration {i}"
        );
    }

    assert_eq!(event_count.load(Ordering::Relaxed), refreshes);
    assert!(panics_caught >= 1_000);

    // SAFETY: Clear callback, free runtime once, verify null free safety.
    unsafe {
        assert_eq!(tpm_runtime_register_callback(rt, None, ptr::null_mut()), 0);
        tpm_str_free(TpmOwnedStr::empty());
        tpm_runtime_free(rt);
        tpm_runtime_free(ptr::null_mut());
    }
    assert_eq!(
        tpm_ffi_active_allocations(),
        base_allocs,
        "all TpmRuntime and TpmOwnedStr allocations must be released"
    );

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}
