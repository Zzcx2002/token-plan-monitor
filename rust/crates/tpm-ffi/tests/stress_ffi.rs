//! 10,000-call cross-boundary C ABI v2 stress, write-only Vault, & panic-injection gate.

use std::ffi::{c_void, CStr, CString};
use std::ptr;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

use tpm_ffi::{
    tpm_ffi_abi_version, tpm_ffi_active_allocations, tpm_ffi_catch_unwind_probe,
    tpm_runtime_cli_agent_hook, tpm_runtime_dispatch_json, tpm_runtime_free,
    tpm_runtime_inject_panic, tpm_runtime_new, tpm_runtime_refresh, tpm_runtime_register_callback,
    tpm_runtime_scope_hash, tpm_runtime_self_check_json, tpm_runtime_snapshot_json,
    tpm_runtime_start, tpm_runtime_stop, tpm_runtime_vault_write_json, tpm_str_free, TpmOwnedStr,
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
    std::env::set_var("TPM_MOCK_VAULT", "1");
    let base_allocs = tpm_ffi_active_allocations();
    let dir = std::env::temp_dir().join(format!("tpm-ffi-stress-{}", std::process::id()));
    std::fs::create_dir_all(&dir)?;
    let c_dir = CString::new(dir.to_string_lossy().as_ref())?;
    let c_probe = CString::new(r#"{"cmd":"query_history"}"#)?;
    let c_vault = CString::new(
        r#"{"op":"save_metered_secret","account_id":"s1","kind":"api_key","secret":"sk-stress-canary-987654"}"#,
    )?;
    let hook_args_json = format!(
        r#"["--agent","claude_code","--data-dir",{}]"#,
        serde_json::to_string(&dir.to_string_lossy().as_ref())?
    );
    let c_hook_args = CString::new(hook_args_json)?;
    let c_hook_stdin = CString::new(r#"{"session_id":"stress","hook_event_name":"Stop"}"#)?;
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
        // Verify idempotent background start/stop drain (< 5s) before tight loop.
        assert_eq!(tpm_runtime_start(rt), 0);
        assert_eq!(tpm_runtime_start(rt), 0);
        let t_stop = Instant::now();
        assert_eq!(tpm_runtime_stop(rt), 0);
        assert_eq!(tpm_runtime_stop(rt), 0);
        assert!(t_stop.elapsed() < Duration::from_secs(5));
        let self_chk = tpm_runtime_self_check_json(rt, false);
        assert!(!self_chk.ptr.is_null());
        tpm_str_free(self_chk);
        assert!(tpm_runtime_cli_agent_hook(c_hook_args.as_ptr(), c_hook_stdin.as_ptr()) >= 0);
    }

    let prev_events = event_count.load(Ordering::Relaxed);
    let mut panics_caught = 0u64;
    let mut refreshes = 0u64;
    let total_calls = 10_000usize;
    for i in 0..total_calls {
        match i % 7 {
            0 => {
                assert_eq!(tpm_ffi_abi_version(), 2);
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
                assert!(!s.contains("sk-stress-canary-987654"));
                unsafe { tpm_str_free(snap) };
            }
            3 => {
                // SAFETY: `rt` is valid and callback is registered.
                unsafe {
                    assert_eq!(tpm_runtime_refresh(rt), 0);
                }
                refreshes += 1;
            }
            4 => {
                // SAFETY: `rt` is valid; dispatch result is freed immediately.
                let resp = unsafe { tpm_runtime_dispatch_json(rt, c_probe.as_ptr()) };
                assert!(!resp.ptr.is_null());
                unsafe { tpm_str_free(resp) };
            }
            5 => {
                // SAFETY: `rt` is valid; vault write-only response never contains canary.
                let resp = unsafe { tpm_runtime_vault_write_json(rt, c_vault.as_ptr()) };
                assert!(!resp.ptr.is_null());
                // SAFETY: `resp.ptr` is valid UTF-8 CString.
                let s = unsafe { CStr::from_ptr(resp.ptr) }.to_str()?;
                assert!(!s.contains("sk-stress-canary-987654"));
                unsafe { tpm_str_free(resp) };
            }
            _ => {
                let inject = i % 14 == 6;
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
        assert_eq!(
            tpm_ffi_active_allocations(),
            base_allocs + 1,
            "leaked allocation detected at iteration {i}"
        );
    }

    assert_eq!(event_count.load(Ordering::Relaxed) - prev_events, refreshes);
    assert!(panics_caught >= 700);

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
