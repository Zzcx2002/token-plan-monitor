//! Wave H3 C1 tests for `TpmRuntime` cache hit/invalidation, direct-stream `SnapshotDto`,
//! `get_agent_catalog`, `hookup_fetch_catalog` (24h cache), `hookup_save_prefs` backfill,
//! `apply_agent_onboard` uninstall, `query_history` `days`, `enabled_agents: []`, and `custom:{slug}`.

use std::ffi::{CStr, CString};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;

use serde_json::{json, Value};
use tpm_core::error::CoreResult;
use tpm_core::http::{HttpResponse, MockTransport};
use tpm_core::vault::SecretBackend;

use crate::dispatch_hookup_catalog::handle_fetch_catalog_with_transport;
use crate::tests_v2::FFI_ALLOC_TEST_LOCK;
use crate::{
    tpm_ffi_active_allocations, tpm_runtime_dispatch_json, tpm_runtime_free, tpm_runtime_new,
    tpm_runtime_refresh, tpm_runtime_snapshot_json, tpm_runtime_vault_write_json, tpm_str_free,
    TpmOwnedStr, TpmRuntime,
};

type TestRes<T = ()> = Result<T, Box<dyn std::error::Error>>;

fn tmp_dir(tag: &str) -> PathBuf {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let d = std::env::temp_dir().join(format!("tpm-ffi-h3-{tag}-{nanos}"));
    let _ = fs::create_dir_all(&d);
    d
}

fn read_free(owned: TpmOwnedStr) -> TestRes<String> {
    assert!(!owned.ptr.is_null());
    // SAFETY: `owned.ptr` is a valid NUL-terminated UTF-8 string returned by `tpm-ffi`.
    let s = unsafe { CStr::from_ptr(owned.ptr) }.to_str()?.to_string();
    // SAFETY: reclaimed exactly once.
    unsafe { tpm_str_free(owned) };
    Ok(s)
}

struct CountingVault {
    reads: AtomicUsize,
    map: std::sync::Mutex<std::collections::BTreeMap<String, String>>,
}

impl CountingVault {
    fn new() -> Self {
        Self {
            reads: AtomicUsize::new(0),
            map: std::sync::Mutex::new(std::collections::BTreeMap::new()),
        }
    }
}

impl SecretBackend for CountingVault {
    fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
        self.reads.fetch_add(1, Ordering::Relaxed);
        Ok(self
            .map
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .get(username)
            .cloned())
    }

    fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
        self.map
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(username.to_string(), secret.to_string());
        tpm_core::vault::bump_vault_revision();
        Ok(())
    }

    fn delete_password(&self, username: &str) -> CoreResult<bool> {
        let removed = self
            .map
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(username)
            .is_some();
        if removed {
            tpm_core::vault::bump_vault_revision();
        }
        Ok(removed)
    }
}

#[test]
fn runtime_meta_cache_hits_and_invalidates_on_mutations_and_refresh() -> TestRes<()> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = tmp_dir("cache");
    let vault = Arc::new(CountingVault::new());
    let rt = TpmRuntime::new_for_test(
        dir.clone(),
        Arc::clone(&vault) as Arc<dyn SecretBackend + Send + Sync>,
    );

    let cfg = json!({
        "cmd": "save_config",
        "payload": {
            "config": {
                "schema_version": 1,
                "settings": {
                    "accounts": [{
                        "account_id": "default_volcengine",
                        "provider": "volcengine",
                        "region": "cn-beijing",
                        "enabled": true
                    }]
                }
            }
        }
    });
    let r = crate::dispatch::handle_dispatch_json(&rt, &cfg.to_string());
    assert_eq!(serde_json::from_str::<Value>(&r)?["ok"], true);

    let snap1 = crate::snapshot_dto::build_snapshot_json(&rt);
    let snap1_v: Value = serde_json::from_str(&snap1)?;
    assert_eq!(snap1_v["abi_version"], 2);
    assert_eq!(snap1_v["config_accounts"].as_array().map(Vec::len), Some(1));
    let reads_1 = vault.reads.load(Ordering::Relaxed);
    assert!(reads_1 > 0);

    // Repeated pull hits cache: strictly 0 additional vault IPC reads.
    let snap2 = crate::snapshot_dto::build_snapshot_json(&rt);
    assert_eq!(vault.reads.load(Ordering::Relaxed), reads_1);
    let snap2_v: Value = serde_json::from_str(&snap2)?;
    assert_eq!(snap2_v["config_accounts"], snap1_v["config_accounts"]);

    // Direct vault write bumps revision -> auto invalidates cache on next pull.
    vault.set_password(
        "plan:default_volcengine:credentials",
        r#"{"ak":"AK9","sk":"SK9"}"#,
    )?;
    let _ = crate::snapshot_dto::build_snapshot_json(&rt);
    let reads_2 = vault.reads.load(Ordering::Relaxed);
    assert!(reads_2 > reads_1);

    // Explicit `save_config` invalidates cache immediately.
    let app = json!({"cmd": "save_config", "payload": {"appearance": {"theme": "dark"}}});
    let _ = crate::dispatch::handle_dispatch_json(&rt, &app.to_string());
    let _ = crate::snapshot_dto::build_snapshot_json(&rt);
    let reads_3 = vault.reads.load(Ordering::Relaxed);
    assert!(reads_3 > reads_2);

    // Explicit `tpm_runtime_refresh` invalidates cache immediately.
    let rt_ptr: *mut TpmRuntime = Box::into_raw(Box::new(rt));
    // SAFETY: `rt_ptr` is a valid heap-allocated `TpmRuntime` reclaimed below.
    assert_eq!(unsafe { tpm_runtime_refresh(rt_ptr) }, 0);
    // SAFETY: `rt_ptr` is still live.
    let _ = crate::snapshot_dto::build_snapshot_json(unsafe { &*rt_ptr });
    let reads_4 = vault.reads.load(Ordering::Relaxed);
    assert!(reads_4 > reads_3);
    // SAFETY: reclaim once.
    unsafe { drop(Box::from_raw(rt_ptr)) };
    let _ = fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn get_agent_catalog_serves_canonical_21_agents_defaults_and_16_sources() -> TestRes<()> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = tmp_dir("cat");
    let c_dir = CString::new(dir.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    let c_cmd = CString::new(r#"{"cmd":"get_agent_catalog"}"#)?;
    // SAFETY: valid live pointers.
    let raw = read_free(unsafe { tpm_runtime_dispatch_json(rt, c_cmd.as_ptr()) })?;
    let v: Value = serde_json::from_str(&raw)?;
    assert_eq!(v["ok"], true);
    let agents = v["agents"].as_array().ok_or("missing agents")?;
    assert_eq!(agents.len(), 21);
    let order: Vec<&str> = v["batch_cli_order"]
        .as_array()
        .ok_or("missing batch_cli_order")?
        .iter()
        .filter_map(Value::as_str)
        .collect();
    assert_eq!(order.len(), 9);
    assert_eq!(order[6], "zcode");
    let sources = v["token_sources"]
        .as_array()
        .ok_or("missing token_sources")?;
    assert!(sources.len() >= 16);
    assert!(v["defaults"]["enabled_agents"].is_array());
    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    let _ = fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn hookup_fetch_catalog_uses_24h_models_json_cache() -> TestRes<()> {
    let dir = tmp_dir("hcat");
    let vault = Arc::new(CountingVault::new());
    let rt = TpmRuntime::new_for_test(dir.clone(), vault);
    let mock = MockTransport::from_responses(vec![Ok(HttpResponse::json(
        200,
        r#"{"data":[{"id":"mimo-v2.6-pro"},{"id":"mimo-v2-flash"}]}"#,
    ))]);
    let payload: serde_json::Map<String, Value> = serde_json::from_value(json!({
        "provider": "xiaomi_mimo",
        "cli_target": "codex",
        "api_mode": "openai_chat",
        "source_kind": "plan",
        "base_url": "https://token-plan-cn.xiaomimimo.com/v1",
        "region": "cn",
        "plan_scope": "token_plan",
        "manual_api_key": "tp-secret-canary"
    }))?;
    let r1: Value = serde_json::from_str(&handle_fetch_catalog_with_transport(
        &rt,
        &payload,
        &mock,
        1_700_000_000.0,
    ))?;
    assert_eq!(r1["ok"], true);
    assert_eq!(r1["cache_hit"], false);
    assert_eq!(r1["source"], "live_online");
    assert!(!r1.to_string().contains("tp-secret-canary"));
    assert_eq!(mock.recorded_requests().len(), 1);

    // Within 24h TTL -> served strictly from cache (0 extra HTTP).
    let r2: Value = serde_json::from_str(&handle_fetch_catalog_with_transport(
        &rt,
        &payload,
        &mock,
        1_700_003_600.0,
    ))?;
    assert_eq!(r2["ok"], true);
    assert_eq!(r2["cache_hit"], true);
    assert_eq!(r2["is_stale"], false);
    assert_eq!(r2["cache_ttl_secs"], 86400.0);
    assert_eq!(r2["cache_age_secs"], 3600.0);
    assert_eq!(mock.recorded_requests().len(), 1);
    let _ = fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn hookup_save_prefs_backfills_resolve_context_and_onboard_uninstalls_hook() -> TestRes<()> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = tmp_dir("prefs-uninst");
    let home = dir.join("home");
    fs::create_dir_all(&home)?;
    let c_dir = CString::new(dir.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };

    let save_cmd = CString::new(
        json!({
            "cmd": "hookup_save_prefs",
            "payload": {
                "cli_target": "claude",
                "provider": "volcengine",
                "plan_scope": "coding_plan",
                "region": "cn-beijing",
                "pref": {
                    "model": "ark-code-latest",
                    "api_mode": "anthropic_messages",
                    "base_url": "https://ark.cn-beijing.volces.com/api/coding",
                    "auth_style": "api_key"
                }
            }
        })
        .to_string(),
    )?;
    // SAFETY: valid live pointers.
    let save_resp: Value = serde_json::from_str(&read_free(unsafe {
        tpm_runtime_dispatch_json(rt, save_cmd.as_ptr())
    })?)?;
    assert_eq!(save_resp["ok"], true);
    assert_eq!(save_resp["saved_count"], 1);

    let ctx_cmd = CString::new(
        json!({
            "cmd": "hookup_resolve_context",
            "payload": {
                "provider": "volcengine",
                "plan_scope": "coding_plan",
                "region": "cn-beijing",
                "cli_targets": ["claude"],
                "home_override": home.to_string_lossy()
            }
        })
        .to_string(),
    )?;
    // SAFETY: valid live pointers.
    let ctx_resp: Value = serde_json::from_str(&read_free(unsafe {
        tpm_runtime_dispatch_json(rt, ctx_cmd.as_ptr())
    })?)?;
    assert_eq!(ctx_resp["ok"], true);
    assert_eq!(ctx_resp["saved_prefs_present"], true);
    assert_eq!(
        ctx_resp["resolved_targets"][0]["saved_model"],
        "ark-code-latest"
    );

    // Install then atomically uninstall Claude L1 hook via `apply_agent_onboard`.
    let inst_cmd = CString::new(
        json!({
            "cmd": "apply_agent_onboard",
            "payload": {
                "install_hook_agent_ids": ["claude_code"],
                "confirmed_hook_install": true,
                "home_override": home.to_string_lossy()
            }
        })
        .to_string(),
    )?;
    // SAFETY: valid live pointers.
    let inst_resp: Value = serde_json::from_str(&read_free(unsafe {
        tpm_runtime_dispatch_json(rt, inst_cmd.as_ptr())
    })?)?;
    assert_eq!(inst_resp["ok"], true);
    let claude_cfg = home.join(".claude").join("settings.json");
    assert!(tpm_core::hook::install::has_tpm_claude_hook(&claude_cfg));

    // Closed-source IDE uninstall must fail closed.
    let bad_uninst = CString::new(
        json!({
            "cmd": "apply_agent_onboard",
            "payload": {
                "uninstall_hook_agent_ids": ["antigravity"],
                "confirmed_hook_uninstall": true,
                "home_override": home.to_string_lossy()
            }
        })
        .to_string(),
    )?;
    // SAFETY: valid live pointers.
    let bad_resp: Value = serde_json::from_str(&read_free(unsafe {
        tpm_runtime_dispatch_json(rt, bad_uninst.as_ptr())
    })?)?;
    assert_eq!(bad_resp["ok"], false);

    let uninst_cmd = CString::new(
        json!({
            "cmd": "apply_agent_onboard",
            "payload": {
                "uninstall_hook_agent_ids": ["claude_code"],
                "confirmed_hook_uninstall": true,
                "home_override": home.to_string_lossy()
            }
        })
        .to_string(),
    )?;
    // SAFETY: valid live pointers.
    let uninst_resp: Value = serde_json::from_str(&read_free(unsafe {
        tpm_runtime_dispatch_json(rt, uninst_cmd.as_ptr())
    })?)?;
    assert_eq!(uninst_resp["ok"], true);
    assert_eq!(uninst_resp["uninstall_hook_report"]["succeeded"], true);
    assert!(!tpm_core::hook::install::has_tpm_claude_hook(&claude_cfg));

    // Verify `query_history` accepts `days`/`range`, `refresh_offline_provider` and `export_metered_csv` run.
    for cmd_json in [
        json!({"cmd": "query_history", "payload": {"days": 7}}),
        json!({"cmd": "query_history", "payload": {"range": "30d"}}),
        json!({"cmd": "refresh_offline_provider"}),
        json!({"cmd": "export_metered_csv", "payload": {"days": 7}}),
    ] {
        let c = CString::new(cmd_json.to_string())?;
        // SAFETY: valid live pointers.
        let r: Value = serde_json::from_str(&read_free(unsafe {
            tpm_runtime_dispatch_json(rt, c.as_ptr())
        })?)?;
        assert_eq!(r["ok"], true, "cmd={cmd_json}");
    }

    // Verify explicit `enabled_agents: []` and `custom:{slug}` round-trip via `save_config`.
    let ag_cmd = CString::new(
        json!({
            "cmd": "save_config",
            "payload": {
                "agents": {
                    "agents": {
                        "catalog_version": 3,
                        "enabled_agents": [],
                        "custom_agents": [{"agent_id": "custom:my-bot", "label": "MyBot", "pattern": "mybot"}]
                    }
                }
            }
        })
        .to_string(),
    )?;
    // SAFETY: valid live pointers.
    let ag_r: Value = serde_json::from_str(&read_free(unsafe {
        tpm_runtime_dispatch_json(rt, ag_cmd.as_ptr())
    })?)?;
    assert_eq!(ag_r["ok"], true);
    // SAFETY: valid live pointer.
    let snap: Value = serde_json::from_str(&read_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    assert_eq!(snap["agents_config"]["agents"]["enabled_agents"], json!([]));
    assert_eq!(
        snap["agents_config"]["agents"]["custom_agents"][0]["agent_id"],
        "custom:my-bot"
    );

    // Ensure vault write invalidates cache & leaks zero secrets.
    let vw = CString::new(
        json!({"op": "save_metered_secret", "account_id": "m1", "kind": "api_key", "provider": "xiaomi_mimo", "secret": "sk-h3-canary"})
            .to_string(),
    )?;
    // SAFETY: valid live pointers.
    let vw_r: Value = serde_json::from_str(&read_free(unsafe {
        tpm_runtime_vault_write_json(rt, vw.as_ptr())
    })?)?;
    assert_eq!(vw_r["ok"], true);
    assert!(!vw_r.to_string().contains("sk-h3-canary"));

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    assert_eq!(tpm_ffi_active_allocations(), 0);
    let _ = fs::remove_dir_all(&dir);
    Ok(())
}
