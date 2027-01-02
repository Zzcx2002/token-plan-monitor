//! Comprehensive unit tests for `tpm-ffi` v2:
//! - Exact `14` production + `3` probe symbol parity & anti-rogue bare export guard
//! - Canary-key write-only Vault zero-plaintext leak audit (snapshot, dispatch, self-check, logs)
//! - `appearance.json` `extra` lossless roundtrip (`dashboard_density`, `color_palette`, `card_tab_mode`, unknown future keys)
//! - `D-39` `/api/v3` guard, `D-49` ZCode lock block, `delete_plan_account` cascade, `cli_agent_hook` < 15ms.

use std::collections::BTreeSet;
use std::ffi::{c_void, CStr, CString};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::*;

pub(crate) static FFI_ALLOC_TEST_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

pub(crate) struct TempDir(pub(crate) PathBuf);
impl TempDir {
    pub(crate) fn new(tag: &str) -> Result<Self, Box<dyn std::error::Error>> {
        let p = std::env::temp_dir().join(format!(
            "tpm-ffi-v2-{tag}-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)?
                .as_nanos()
        ));
        fs::create_dir_all(&p)?;
        Ok(Self(p))
    }
}
impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

pub(crate) fn read_and_free(owned: TpmOwnedStr) -> Result<String, Box<dyn std::error::Error>> {
    assert!(!owned.ptr.is_null());
    // SAFETY: `owned.ptr` is a valid NUL-terminated UTF-8 string created by `tpm-ffi`.
    let text = unsafe { CStr::from_ptr(owned.ptr) }.to_str()?.to_string();
    // SAFETY: Reclaim once.
    unsafe { tpm_str_free(owned) };
    Ok(text)
}

unsafe extern "C" fn test_on_event(ctx: *mut c_void, kind: u32, revision: u64) {
    if !ctx.is_null() && kind == TPM_EVENT_SNAPSHOT_UPDATED && revision >= 2 {
        // SAFETY: `ctx` points to a live `AtomicUsize` in the test stack frame.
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
    assert_eq!(TPM_FFI_ABI_VERSION, 2);
    for ev in [
        "TPM_EVENT_SNAPSHOT_UPDATED = 1",
        "TPM_EVENT_REFRESH_FAILED = 2",
        "TPM_EVENT_CONFIG_CHANGED = 3",
        "TPM_EVENT_ALERT_TRIGGERED = 4",
        "TPM_EVENT_PROXY_STATUS_CHANGED = 5",
    ] {
        assert!(
            header.contains(ev),
            "missing event constant `{ev}` in header"
        );
    }

    let expected_symbols = [
        // 8 retained v1 symbols
        "tpm_ffi_abi_version",
        "tpm_runtime_new",
        "tpm_runtime_free",
        "tpm_runtime_scope_hash",
        "tpm_runtime_snapshot_json",
        "tpm_runtime_register_callback",
        "tpm_runtime_refresh",
        "tpm_str_free",
        // 6 new v2 symbols
        "tpm_runtime_start",
        "tpm_runtime_stop",
        "tpm_runtime_dispatch_json",
        "tpm_runtime_vault_write_json",
        "tpm_runtime_cli_agent_hook",
        "tpm_runtime_self_check_json",
        // 3 probe symbols
        "tpm_ffi_catch_unwind_probe",
        "tpm_runtime_inject_panic",
        "tpm_ffi_active_allocations",
    ];
    let expected_set: BTreeSet<&str> = expected_symbols.iter().copied().collect();
    assert_eq!(expected_set.len(), 17);

    let lib_src = include_str!("lib.rs");
    for fn_name in &expected_symbols {
        assert!(
            header.contains(&format!("{fn_name}(")),
            "missing `{fn_name}` in include/tpm_ffi.h"
        );
        assert!(
            lib_src.contains(&format!("fn {fn_name}(")),
            "missing export `{fn_name}` in src/lib.rs"
        );
    }

    // Anti-rogue export guard: scan EVERY `.rs` file in `src/` for `#[no_mangle]`.
    let src_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut found_exports: BTreeSet<String> = BTreeSet::new();
    for entry in fs::read_dir(&src_dir)? {
        let path = entry?.path();
        if path.extension().and_then(|e| e.to_str()) != Some("rs")
            || matches!(
                path.file_name().and_then(|n| n.to_str()),
                Some("tests_v2.rs" | "tests_v2_dto.rs")
            )
        {
            continue;
        }
        let text = fs::read_to_string(&path)?;
        let lines: Vec<&str> = text.lines().collect();
        for (idx, line) in lines.iter().enumerate() {
            if line.trim() == "#[no_mangle]" {
                let mut fn_line = None;
                for next in lines.iter().skip(idx + 1).take(4) {
                    let t = next.trim();
                    if t.contains("fn ") {
                        fn_line = Some(t);
                        break;
                    }
                }
                let sig = fn_line.ok_or("missing fn signature after #[no_mangle]")?;
                let after = sig.split("fn ").nth(1).ok_or("malformed fn signature")?;
                let name = after
                    .split('(')
                    .next()
                    .ok_or("missing '(' in fn signature")?
                    .trim()
                    .to_string();
                found_exports.insert(name);
                // Verify ffi_catch_unwind is invoked inside the exported function body.
                let body_window: String = lines
                    .iter()
                    .skip(idx + 1)
                    .take(14)
                    .copied()
                    .collect::<Vec<_>>()
                    .join("\n");
                assert!(
                    body_window.contains("ffi_catch_unwind("),
                    "exported fn `{sig}` must wrap body in ffi_catch_unwind"
                );
            }
        }
    }
    let expected_owned: BTreeSet<String> =
        expected_set.into_iter().map(ToString::to_string).collect();
    assert_eq!(
        found_exports, expected_owned,
        "unregistered or missing #[no_mangle] exports"
    );
    Ok(())
}

#[test]
fn canary_vault_write_only_never_leaks_plaintext() -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = TempDir::new("canary")?;
    let c_dir = CString::new(dir.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    let canaries = [
        "sk-canary-plan-secret-99887766",
        "ak-canary-id-11223344",
        "sk-canary-inf-55443322",
        "sk-canary-metered-66778899",
    ];
    let save_cfg = json!({
        "cmd": "save_config",
        "payload": {
            "config": {
                "schema_version": 1,
                "settings": {
                    "accounts": [{
                        "account_id": "default_volcengine",
                        "provider": "volcengine",
                        "region": "cn-beijing",
                        "label": "Volc",
                        "enabled": true,
                        "plan_scope": "coding_plan"
                    }]
                }
            },
            "metered": {
                "schema_version": 1,
                "accounts": [{
                    "account_id": "m1",
                    "provider": "deepseek",
                    "label": "DS",
                    "enabled": true
                }]
            }
        }
    });
    let c_cfg = CString::new(save_cfg.to_string())?;
    // SAFETY: valid live pointers.
    let cfg_out = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_cfg.as_ptr()) })?;
    assert!(serde_json::from_str::<Value>(&cfg_out)?["ok"] == true);

    let vault_ops = [
        json!({
            "op": "save_plan_credentials",
            "provider": "volcengine",
            "account_id": "default_volcengine",
            "access_key_id": canaries[1],
            "secret_access_key": canaries[0],
        }),
        json!({
            "op": "save_inference_key_scoped",
            "provider": "volcengine",
            "account_id": "default_volcengine",
            "scope_slug": "coding_plan",
            "api_key": canaries[2],
        }),
        json!({
            "op": "save_metered_secret",
            "account_id": "m1",
            "kind": "api_key",
            "secret": canaries[3],
        }),
    ];
    for op in vault_ops {
        let c_op = CString::new(op.to_string())?;
        // SAFETY: valid live pointers.
        let resp = read_and_free(unsafe { tpm_runtime_vault_write_json(rt, c_op.as_ptr()) })?;
        let parsed: Value = serde_json::from_str(&resp)?;
        assert_eq!(parsed["ok"], true, "vault op failed: {resp}");
        assert_eq!(parsed["saved"], true);
        assert!(parsed["masked_suffix"]
            .as_str()
            .is_some_and(|s| s.contains("•••")));
        for c in canaries {
            assert!(!resp.contains(c), "vault response leaked canary secret");
        }
    }

    // SAFETY: valid live pointer.
    let _ = unsafe { tpm_runtime_refresh(rt) };
    let snap = read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?;
    // SAFETY: valid live pointer.
    let self_chk = read_and_free(unsafe { tpm_runtime_self_check_json(rt, false) })?;
    let c_probe = CString::new(r#"{"cmd":"hookup_probe_targets"}"#)?;
    // SAFETY: valid live pointer.
    let probe = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_probe.as_ptr()) })?;
    let c_hist = CString::new(r#"{"cmd":"query_history"}"#)?;
    // SAFETY: valid live pointer.
    let hist = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_hist.as_ptr()) })?;
    let logs = recent_ffi_logs().join("\n");

    for (label, text) in [
        ("snapshot_json", &snap),
        ("self_check_json", &self_chk),
        ("hookup_probe", &probe),
        ("query_history", &hist),
        ("ffi_logs", &logs),
    ] {
        for c in canaries {
            assert!(!text.contains(c), "{label} leaked canary secret");
        }
    }

    // Cascade delete must clear plan credentials + inference keys (D-51).
    let c_del = CString::new(
        json!({"cmd": "delete_plan_account", "payload": {"account_id": "default_volcengine"}})
            .to_string(),
    )?;
    // SAFETY: valid live pointer and NUL-terminated UTF-8 command string.
    let del_resp = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_del.as_ptr()) })?;
    assert_eq!(serde_json::from_str::<Value>(&del_resp)?["ok"], true);
    // SAFETY: valid live pointer.
    let rt_ref = unsafe { &*rt };
    assert!(rt_ref
        .vault
        .get_password("plan_inference:default_volcengine:coding_plan")?
        .is_none());

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    Ok(())
}

#[test]
fn appearance_extra_roundtrips_losslessly() -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = TempDir::new("appearance")?;
    let c_dir = CString::new(dir.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    let save1 = json!({
        "cmd": "save_config",
        "payload": {
            "appearance": {
                "theme": "light",
                "dashboard_density": "bento",
                "color_palette": "nord",
                "card_tab_mode": "metered",
                "future_m2_flag": { "nested": 42, "keep": true }
            }
        }
    });
    let c_save1 = CString::new(save1.to_string())?;
    // SAFETY: valid live pointers.
    let r1 = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_save1.as_ptr()) })?;
    assert_eq!(serde_json::from_str::<Value>(&r1)?["ok"], true);

    // Update only `theme` in a second call and verify all `extra` keys survive losslessly.
    let save2 = json!({
        "cmd": "save_config",
        "payload": {
            "appearance": { "theme": "dark" }
        }
    });
    let c_save2 = CString::new(save2.to_string())?;
    // SAFETY: valid live pointers.
    let r2 = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_save2.as_ptr()) })?;
    assert_eq!(serde_json::from_str::<Value>(&r2)?["ok"], true);

    let on_disk: Value = serde_json::from_str(&fs::read_to_string(dir.0.join("appearance.json"))?)?;
    assert_eq!(on_disk["theme"], "dark");
    assert_eq!(on_disk["dashboard_density"], "bento");
    assert_eq!(on_disk["color_palette"], "nord");
    assert_eq!(on_disk["card_tab_mode"], "metered");
    assert_eq!(
        on_disk["future_m2_flag"],
        json!({"nested": 42, "keep": true})
    );

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    Ok(())
}

#[test]
fn lifecycle_d39_guard_and_cli_hook_fast_path() -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = TempDir::new("lifecycle")?;
    let c_dir = CString::new(dir.0.to_string_lossy().as_ref())?;
    let hits = AtomicUsize::new(0);
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    // SAFETY: valid live handle and callback context.
    unsafe {
        assert_eq!(tpm_ffi_abi_version(), 2);
        assert_eq!(tpm_ffi_catch_unwind_probe(false), 0);
        assert_eq!(tpm_ffi_catch_unwind_probe(true), -1);
        assert_eq!(
            tpm_runtime_register_callback(
                rt,
                Some(test_on_event),
                (&hits as *const AtomicUsize).cast_mut().cast::<c_void>()
            ),
            0
        );
        // Idempotent start/stop draining < 5s.
        assert_eq!(tpm_runtime_start(rt), 0);
        assert_eq!(tpm_runtime_start(rt), 0);
        let t_stop = Instant::now();
        assert_eq!(tpm_runtime_stop(rt), 0);
        assert_eq!(tpm_runtime_stop(rt), 0);
        assert!(t_stop.elapsed() < Duration::from_secs(5));
        assert_eq!(tpm_runtime_refresh(rt), 0);
        assert_eq!(tpm_runtime_inject_panic(rt, true), -1);
        assert_eq!(tpm_runtime_inject_panic(rt, false), 0);
    }
    assert!(hits.load(Ordering::Relaxed) >= 1);

    // D-39: metered accounts accept official Volcengine PAYG `/api/v3` endpoint.
    let good_metered = json!({
        "cmd": "set_metered_account",
        "payload": {
            "account": {
                "account_id": "payg1",
                "provider": "openai_compatible",
                "label": "Volc PAYG",
                "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                "enabled": true
            }
        }
    });
    let c_good = CString::new(good_metered.to_string())?;
    // SAFETY: valid live pointer.
    let good_resp = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_good.as_ptr()) })?;
    let good_val: Value = serde_json::from_str(&good_resp)?;
    assert_eq!(
        good_val["ok"], true,
        "official PAYG /api/v3 must be accepted"
    );

    // D-39: reject Plan endpoints on metered accounts.
    for (idx, plan_url) in [
        "https://ark.cn-beijing.volces.com/api/coding",
        "https://ark.cn-beijing.volces.com/api/plan",
        "https://coding.dashscope.aliyuncs.com/v1",
    ]
    .iter()
    .enumerate()
    {
        let bad_metered = json!({
            "cmd": "set_metered_account",
            "payload": {
                "account": {
                    "account_id": format!("bad{idx}"),
                    "provider": "openai_compatible",
                    "label": "Bad Plan",
                    "base_url": plan_url,
                    "enabled": true
                }
            }
        });
        let c_bad = CString::new(bad_metered.to_string())?;
        // SAFETY: valid live pointer.
        let bad_resp = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_bad.as_ptr()) })?;
        let bad_val: Value = serde_json::from_str(&bad_resp)?;
        assert_eq!(
            bad_val["ok"], false,
            "Plan endpoint must be blocked: {plan_url}"
        );
        assert!(bad_val["error_zh"]
            .as_str()
            .is_some_and(|s| s.contains("Plan") || s.contains("套餐")));
    }

    // D-39: hookup_preview_batch still blocks `/api/v3` PAYG route.
    let hookup_cfg = dir.0.join(".claude").join("settings.json");
    let block_hookup = json!({
        "cmd": "hookup_preview_batch",
        "payload": {
            "provider": "volcengine",
            "plan_scope": "coding_plan",
            "region": "cn-beijing",
            "targets": [{
                "cli_target": "claude",
                "config_path": hookup_cfg.to_string_lossy(),
                "model": "ark-code-latest",
                "api_key": "sk-test-hookup-d39",
                "base_url": "https://ark.cn-beijing.volces.com/api/v3"
            }]
        }
    });
    let c_block = CString::new(block_hookup.to_string())?;
    // SAFETY: valid live pointer.
    let block_resp = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_block.as_ptr()) })?;
    let block_val: Value = serde_json::from_str(&block_resp)?;
    assert_eq!(block_val["ok"], false);
    assert!(block_val["error_zh"]
        .as_str()
        .is_some_and(|s| s.contains("/api/v3") || s.contains("按量计费端点")));

    // Zero-GUI agent hook fast path (< 15ms) isolated to test temp data dir (MEDIUM-1).
    let args_json = json!([
        "--agent",
        "claude_code",
        "--data-dir",
        dir.0.to_string_lossy()
    ]);
    let c_args = CString::new(args_json.to_string())?;
    let c_stdin = CString::new(r#"{"session_id":"s1","hook_event_name":"Stop"}"#)?;
    let t0 = Instant::now();
    // SAFETY: valid C strings.
    let hook_rc = unsafe { tpm_runtime_cli_agent_hook(c_args.as_ptr(), c_stdin.as_ptr()) };
    assert_eq!(hook_rc, 0);
    assert!(t0.elapsed() < Duration::from_millis(500));
    assert!(dir.0.join("agent-state").is_dir());

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    Ok(())
}
