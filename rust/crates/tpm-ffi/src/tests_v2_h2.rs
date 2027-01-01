//! Wave H2 FFI v2 tests: honest Vault/Prefs/TOCTOU error DTOs (`D4-P1-13`)
//! and Bailian Coding Plan `cn`/`intl` endpoint toggle (`M7`).

use std::ffi::CString;
use std::fs;
use std::sync::Arc;

use serde_json::{json, Value};
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::runtime::state::PlanAccountView;
use tpm_core::runtime::state_load::load_live_view_state_with_default_idle;
use tpm_core::schema::config::{ConfigFile, PlanAccountConfig};
use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences};
use tpm_core::schema::write_schema_json;
use tpm_core::vault::SecretBackend;

use crate::tests_v2::{read_and_free, TempDir, FFI_ALLOC_TEST_LOCK};
use crate::*;

struct FailingBackend;
impl SecretBackend for FailingBackend {
    fn get_password(&self, _u: &str) -> CoreResult<Option<String>> {
        Err(CoreError::Vault("wincred denied".into()))
    }
    fn set_password(&self, _u: &str, _s: &str) -> CoreResult<()> {
        Err(CoreError::Vault("wincred denied".into()))
    }
    fn delete_password(&self, _u: &str) -> CoreResult<bool> {
        Err(CoreError::Vault("wincred denied".into()))
    }
}

fn dispatch_json(rt: *mut TpmRuntime, body: &Value) -> Result<Value, Box<dyn std::error::Error>> {
    let c_cmd = CString::new(body.to_string())?;
    // SAFETY: valid live runtime and NUL-terminated UTF-8 command.
    let raw = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_cmd.as_ptr()) })?;
    Ok(serde_json::from_str(&raw)?)
}

fn seed_accounts(dir: &std::path::Path) -> Result<(), Box<dyn std::error::Error>> {
    let mut cfg = ConfigFile::default();
    cfg.settings.accounts.push(PlanAccountConfig {
        account_id: "b1".into(),
        provider: "bailian".into(),
        label: "Bailian".into(),
        region: "cn-beijing".into(),
        plan_scope: "coding_plan".into(),
        enabled: true,
        extra: Default::default(),
    });
    write_schema_json(&dir.join("config.json"), &cfg, true)?;
    let metered = MeteredPreferences {
        accounts: vec![MeteredAccountConfig {
            account_id: "m1".into(),
            provider: "deepseek".into(),
            label: "DS".into(),
            enabled: true,
            ..MeteredAccountConfig::from_json_tolerant(&json!({
                "account_id": "m1",
                "provider": "deepseek",
                "label": "DS"
            }))?
        }],
        ..MeteredPreferences::default()
    };
    write_schema_json(&dir.join("metered.json"), &metered, true)?;
    Ok(())
}

#[test]
fn h2_honest_vault_prefs_toctou_errors_and_healthy_zero_diff(
) -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let tmp = TempDir::new("h2-honest-err")?;
    seed_accounts(&tmp.0)?;
    let c_dir = CString::new(tmp.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    // Seed matching ViewState account so PlanAccountDto serializes.
    let mut st = (*load_live_view_state_with_default_idle(&tmp.0, false, false)).clone();
    st.accounts.push(PlanAccountView {
        id: "b1".into(),
        name: "Bailian".into(),
        brand_id: "bailian".into(),
        tone: "ok".into(),
        ..Default::default()
    });
    // SAFETY: `rt` is live.
    if let Ok(mut g) = unsafe { &*rt }.current_state.lock() {
        *g = Some(Arc::new(st));
    }

    // Healthy snapshot MUST omit optional vault_error_zh and prefs_warning_zh.
    // SAFETY: `rt` is live.
    let healthy: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    let h_obj = healthy.as_object().ok_or("healthy obj")?;
    assert!(!h_obj.contains_key("vault_error_zh"));
    assert!(!h_obj.contains_key("prefs_warning_zh"));
    assert!(!healthy["accounts"][0]
        .as_object()
        .ok_or("acc0 obj")?
        .contains_key("vault_error_zh"));
    assert!(!healthy["metered"]["vault_status"][0]
        .as_object()
        .ok_or("met0 obj")?
        .contains_key("vault_error_zh"));

    // Corrupt config.json + hookup_prefs.json -> honest prefs_warning_zh & prefs_error.
    fs::write(tmp.0.join("config.json"), "{broken")?;
    fs::write(tmp.0.join("hookup_prefs.json"), "{broken")?;
    // SAFETY: `rt` is live.
    let corrupt: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    assert!(corrupt["prefs_warning_zh"].is_string());

    let del_corrupt = dispatch_json(
        rt,
        &json!({"cmd": "delete_plan_account", "payload": {"account_id": "b1"}}),
    )?;
    assert_eq!(del_corrupt["ok"], false);
    assert_eq!(del_corrupt["error_kind"], "prefs_error");
    assert!(del_corrupt["prefs_warning_zh"].is_string());

    let prefs_corrupt = dispatch_json(rt, &json!({"cmd": "hookup_prefs", "payload": {}}))?;
    assert_eq!(prefs_corrupt["ok"], false);
    assert_eq!(prefs_corrupt["error_kind"], "prefs_error");

    let ctx_corrupt = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_resolve_context",
            "payload": {
                "provider": "bailian",
                "plan_scope": "coding_plan",
                "home_override": tmp.0.to_string_lossy()
            }
        }),
    )?;
    assert_eq!(ctx_corrupt["ok"], true);
    assert!(ctx_corrupt["prefs_warning_zh"].is_string());

    // Restore valid config.json and test TOCTOU conflict classification.
    seed_accounts(&tmp.0)?;
    let _ = fs::remove_file(tmp.0.join("hookup_prefs.json"));
    let cfg_path = tmp.0.join(".claude").join("settings.json");
    fs::create_dir_all(tmp.0.join(".claude"))?;
    fs::write(&cfg_path, r#"{"env":{}}"#)?;
    let prev = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_preview_batch",
            "payload": {
                "provider": "bailian",
                "plan_scope": "coding_plan",
                "region": "cn",
                "targets": [{
                    "cli_target": "claude",
                    "config_path": cfg_path.to_string_lossy(),
                    "model": "auto",
                    "api_key": "sk-sp-1234567890"
                }]
            }
        }),
    )?;
    assert_eq!(prev["ok"], true);
    let plan_id = prev["plan_id"].as_str().ok_or("missing plan_id")?;
    // Externally mutate before apply -> toctou_conflict (not io_error).
    fs::write(&cfg_path, r#"{"env":{"OTHER":"1"}}"#)?;
    let toctou = dispatch_json(
        rt,
        &json!({"cmd": "hookup_apply_batch", "payload": {"plan_id": plan_id}}),
    )?;
    assert_eq!(toctou["ok"], false);
    assert_eq!(toctou["error_kind"], "toctou_conflict");

    // Pointing config_path at a directory must return io_error (never fake toctou_conflict).
    let dir_as_cfg = tmp.0.join("dir_not_file");
    fs::create_dir_all(&dir_as_cfg)?;
    let io_err_prev = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_preview_batch",
            "payload": {
                "provider": "bailian",
                "plan_scope": "coding_plan",
                "region": "cn",
                "targets": [{
                    "cli_target": "claude",
                    "config_path": dir_as_cfg.to_string_lossy(),
                    "model": "auto",
                    "api_key": "sk-sp-1234567890"
                }]
            }
        }),
    )?;
    assert_eq!(io_err_prev["ok"], false);
    assert_eq!(io_err_prev["error_kind"], "io_error");
    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };

    // Failing Vault backend -> honest vault_error_zh on snapshot, preview, and metered delete.
    let mut rt_box = Box::new(TpmRuntime::new_for_test(
        tmp.0.clone(),
        Arc::new(FailingBackend),
    ));
    let rt_fail: *mut TpmRuntime = &mut *rt_box;
    let mut st2 = (*load_live_view_state_with_default_idle(&tmp.0, false, false)).clone();
    st2.accounts.push(PlanAccountView {
        id: "b1".into(),
        name: "Bailian".into(),
        brand_id: "bailian".into(),
        tone: "ok".into(),
        ..Default::default()
    });
    if let Ok(mut g) = rt_box.current_state.lock() {
        *g = Some(Arc::new(st2));
    }
    // SAFETY: `rt_fail` is live.
    let fail_snap: Value = serde_json::from_str(&read_and_free(unsafe {
        tpm_runtime_snapshot_json(rt_fail)
    })?)?;
    assert!(fail_snap["vault_error_zh"].is_string());
    assert!(fail_snap["accounts"][0]["vault_error_zh"].is_string());
    assert!(fail_snap["metered"]["vault_status"][0]["vault_error_zh"].is_string());

    let fail_prev = dispatch_json(
        rt_fail,
        &json!({
            "cmd": "hookup_preview_batch",
            "payload": {
                "provider": "bailian",
                "plan_scope": "coding_plan",
                "region": "cn",
                "targets": [{
                    "cli_target": "claude",
                    "provider": "bailian",
                    "account_id": "b1",
                    "account_plan_scope": "coding_plan",
                    "config_path": cfg_path.to_string_lossy(),
                    "model": "auto"
                }]
            }
        }),
    )?;
    assert_eq!(fail_prev["ok"], false);
    assert_eq!(fail_prev["error_kind"], "vault_error");
    assert!(fail_prev["vault_error_zh"].is_string());

    let fail_met_del = dispatch_json(
        rt_fail,
        &json!({"cmd": "set_metered_account", "payload": {"delete": true, "account_id": "m1"}}),
    )?;
    assert_eq!(fail_met_del["ok"], false);
    assert_eq!(fail_met_del["error_kind"], "vault_error");
    assert!(fail_met_del["vault_error_zh"].is_string());
    Ok(())
}

#[test]
fn h2_bailian_cn_intl_prefs_roundtrip_via_ffi() -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let tmp = TempDir::new("h2-bailian-ffi")?;
    let c_dir = CString::new(tmp.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    let set_intl = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_prefs",
            "payload": {"action": "set", "bailian_coding_endpoint": "intl"}
        }),
    )?;
    assert_eq!(set_intl["ok"], true);
    assert_eq!(set_intl["bailian_coding_endpoint"], "intl");
    assert!(set_intl["quota_region_hint_zh"]
        .as_str()
        .is_some_and(|s| s.contains("北京")));

    let ctx_intl = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_resolve_context",
            "payload": {
                "provider": "bailian",
                "plan_scope": "coding_plan",
                "home_override": tmp.0.to_string_lossy()
            }
        }),
    )?;
    assert_eq!(ctx_intl["ok"], true);
    assert_eq!(ctx_intl["bailian_coding_endpoint"], "intl");
    for t in ctx_intl["resolved_targets"].as_array().ok_or("targets")? {
        assert!(t["base_url"]
            .as_str()
            .unwrap_or("")
            .contains("coding-intl.dashscope.aliyuncs.com"));
    }

    let set_cn = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_prefs",
            "payload": {"action": "set", "bailian_coding_endpoint": "cn"}
        }),
    )?;
    assert_eq!(set_cn["ok"], true);
    assert_eq!(set_cn["bailian_coding_endpoint"], "cn");

    let bad = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_prefs",
            "payload": {"action": "set", "bailian_coding_endpoint": "us-east-1"}
        }),
    )?;
    assert_eq!(bad["ok"], false);
    assert_eq!(bad["error_kind"], "validation_error");

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    Ok(())
}
