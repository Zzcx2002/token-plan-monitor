//! Targeted C-ABI v2 tests for `scan_installed_agents`, `check_agent_updates`,
//! and `apply_agent_onboard` routed through `tpm_runtime_dispatch_json`.
//! Zero new C-ABI exports; verifies `TPM_FFI_ABI_VERSION == 2`, `skip_serializing_if`,
//! `D-40` refusal, `.bak.<ts>` atomic Hook install, and `tpm_ffi_active_allocations == 0`.

use std::ffi::CString;
use std::fs;

use serde_json::{json, Value};
use tpm_core::agent::version_check::{
    save_versions_cache, AgentVersionsCacheFile, VersionCacheEntry, UPDATE_ENDPOINTS,
};
use tpm_core::http::{HttpError, HttpResponse, MockTransport};

use crate::dispatch_agents::handle_check_agent_updates_with_transport;
use crate::tests_v2::{read_and_free, TempDir, FFI_ALLOC_TEST_LOCK};
use crate::*;

#[test]
fn ffi_v2_agent_scan_update_and_onboard_routes() -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert_eq!(TPM_FFI_ABI_VERSION, 2);
    assert_eq!(tpm_ffi_abi_version(), 2);
    assert_eq!(tpm_ffi_catch_unwind_probe(true), -1);

    let root = TempDir::new("agents-v2")?;
    let data = root.0.join("data");
    let home = root.0.join("home");
    fs::create_dir_all(&data)?;
    fs::create_dir_all(home.join(".claude"))?;
    fs::create_dir_all(home.join(".codex"))?;
    fs::create_dir_all(
        home.join(".vscode")
            .join("extensions")
            .join("saoudrizwan.claude-dev-3.4.0"),
    )?;
    let claude_settings = home.join(".claude").join("settings.json");
    let orig_claude = b"{\"theme\":\"light\"}\n";
    fs::write(&claude_settings, orig_claude)?;

    let c_dir = CString::new(data.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    // Snapshot omits optional scan/update keys until explicitly triggered.
    // SAFETY: `rt` is live.
    let initial_snap: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    assert!(!initial_snap
        .as_object()
        .ok_or("not obj")?
        .contains_key("installed_agents_scan"));
    assert!(!initial_snap
        .as_object()
        .ok_or("not obj")?
        .contains_key("agent_updates"));

    // 1. scan_installed_agents (isolated, zero spawn).
    let scan_cmd = json!({
        "cmd": "scan_installed_agents",
        "payload": {
            "home_override": home.to_string_lossy(),
            "include_processes": false
        }
    });
    let c_scan = CString::new(scan_cmd.to_string())?;
    // SAFETY: valid live pointers.
    let scan_val: Value = serde_json::from_str(&read_and_free(unsafe {
        tpm_runtime_dispatch_json(rt, c_scan.as_ptr())
    })?)?;
    assert_eq!(scan_val["ok"], true);
    assert_eq!(scan_val["spawn_count"], 0);
    let agents = scan_val["agents"].as_array().ok_or("missing agents")?;
    assert_eq!(agents.len(), 21);
    let cline = agents
        .iter()
        .find(|a| a["agent_id"] == "cline")
        .ok_or("missing cline")?;
    assert_eq!(cline["installed"], true);
    assert_eq!(cline["version"], "3.4.0");
    assert!(!cline
        .as_object()
        .ok_or("not obj")?
        .contains_key("cli_version"));
    let detected = scan_val["detected_hookup_clis"]
        .as_array()
        .ok_or("missing detected_hookup_clis")?;
    assert!(detected.iter().any(|v| v == "claude"));
    assert!(detected.iter().any(|v| v == "codex"));

    // 2. check_agent_updates using pre-seeded fresh cache (0 HTTP calls).
    let mut cache = AgentVersionsCacheFile::default();
    let claude_url = UPDATE_ENDPOINTS
        .iter()
        .find(|e| e.agent_id == "claude_code")
        .and_then(|e| e.url)
        .ok_or("missing claude_code endpoint")?;
    let now_secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)?
        .as_secs_f64();
    cache.entries.insert(
        "claude_code".to_string(),
        VersionCacheEntry {
            url: claude_url.to_string(),
            latest_version: "2.5.0".to_string(),
            etag: Some("\"etag-cc\"".to_string()),
            checked_at_secs: now_secs,
        },
    );
    save_versions_cache(&data, &cache)?;
    let upd_cmd = json!({
        "cmd": "check_agent_updates",
        "payload": {
            "installed_versions": { "claude_code": "2.1.0" },
            "agent_ids": ["claude_code", "zcode", "mimo_code"],
            "force_refresh": false
        }
    });
    let c_upd = CString::new(upd_cmd.to_string())?;
    // SAFETY: valid live pointers.
    let upd_val: Value = serde_json::from_str(&read_and_free(unsafe {
        tpm_runtime_dispatch_json(rt, c_upd.as_ptr())
    })?)?;
    assert_eq!(upd_val["ok"], true);
    assert_eq!(upd_val["http_requests_sent"], 0);
    let results = upd_val["results"].as_array().ok_or("missing results")?;
    let cc_res = results
        .iter()
        .find(|r| r["agent_id"] == "claude_code")
        .ok_or("missing cc")?;
    assert_eq!(cc_res["status"], "update_available");
    assert_eq!(cc_res["latest_version"], "2.5.0");
    assert!(!cc_res
        .as_object()
        .ok_or("not obj")?
        .contains_key("error_reason"));

    // Verify MockTransport path inside handle_check_agent_updates_with_transport (offline -> honest fail).
    let mock = MockTransport::from_responses(vec![Err(HttpError::Timeout("timeout".to_string()))]);
    let mock_payload = json!({
        "installed_versions": { "codex": "1.0.0" },
        "agent_ids": ["codex"],
        "force_refresh": true
    });
    let mock_obj = mock_payload.as_object().ok_or("not obj")?;
    // SAFETY: `rt` is live.
    let mock_raw = handle_check_agent_updates_with_transport(
        unsafe { &*rt },
        mock_obj,
        &mock,
        now_secs + 100.0,
    );
    let mock_val: Value = serde_json::from_str(&mock_raw)?;
    assert_eq!(mock_val["results"][0]["status"], "offline");

    let mock_ok =
        MockTransport::from_responses(vec![Ok(HttpResponse::json(200, r#"{"version":"1.5.0"}"#))]);
    // SAFETY: `rt` is live.
    let mock_ok_raw = handle_check_agent_updates_with_transport(
        unsafe { &*rt },
        mock_obj,
        &mock_ok,
        now_secs + 200.0,
    );
    let mock_ok_val: Value = serde_json::from_str(&mock_ok_raw)?;
    assert_eq!(mock_ok_val["results"][0]["status"], "update_available");

    // Snapshot now includes optional scan/update payloads before onboard invalidation.
    // SAFETY: `rt` is live.
    let pre_onboard_snap: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    assert!(pre_onboard_snap
        .as_object()
        .ok_or("not obj")?
        .contains_key("installed_agents_scan"));
    assert!(pre_onboard_snap
        .as_object()
        .ok_or("not obj")?
        .contains_key("agent_updates"));

    // 3. apply_agent_onboard: unconfirmed hook rejected fail-closed.
    let unconf = json!({
        "cmd": "apply_agent_onboard",
        "payload": {
            "enable_agent_ids": ["cline"],
            "install_hook_agent_ids": ["claude_code"],
            "confirmed_hook_install": false,
            "home_override": home.to_string_lossy()
        }
    });
    let c_unconf = CString::new(unconf.to_string())?;
    // SAFETY: valid live pointers.
    let unconf_val: Value = serde_json::from_str(&read_and_free(unsafe {
        tpm_runtime_dispatch_json(rt, c_unconf.as_ptr())
    })?)?;
    assert_eq!(unconf_val["ok"], false);
    assert_eq!(fs::read(&claude_settings)?, orig_claude);

    // D-40 closed-source IDE rejected.
    let closed = json!({
        "cmd": "apply_agent_onboard",
        "payload": {
            "install_hook_agent_ids": ["cursor"],
            "confirmed_hook_install": true,
            "home_override": home.to_string_lossy()
        }
    });
    let c_closed = CString::new(closed.to_string())?;
    // SAFETY: valid live pointers.
    let closed_val: Value = serde_json::from_str(&read_and_free(unsafe {
        tpm_runtime_dispatch_json(rt, c_closed.as_ptr())
    })?)?;
    assert_eq!(closed_val["ok"], false);
    let closed_err = closed_val["error_zh"].as_str().ok_or("missing error_zh")?;
    assert!(closed_err.contains("禁止自动写入闭源应用配置"));
    assert!(closed_err.contains("Cursor"));
    assert!(!closed_err.contains("D-40"));
    assert!(!closed_err.contains('_'));

    // Confirmed Step 1 onboard writes agents.json, backs up + installs Claude hook, returns 9-CLI list.
    let conf = json!({
        "cmd": "apply_agent_onboard",
        "payload": {
            "enable_agent_ids": ["cline"],
            "install_hook_agent_ids": ["claude_code"],
            "confirmed_hook_install": true,
            "exe_path": "TokenPlanMonitor.exe",
            "home_override": home.to_string_lossy()
        }
    });
    let c_conf = CString::new(conf.to_string())?;
    // SAFETY: valid live pointers.
    let conf_val: Value = serde_json::from_str(&read_and_free(unsafe {
        tpm_runtime_dispatch_json(rt, c_conf.as_ptr())
    })?)?;
    assert_eq!(conf_val["ok"], true);
    assert!(conf_val["revision"].as_u64().is_some());
    assert_eq!(conf_val["hook_report"]["succeeded"], true);
    assert!(conf_val["detected_hookup_clis"]
        .as_array()
        .is_some_and(|a| a.iter().any(|x| x == "claude")));
    let installed_text = fs::read_to_string(&claude_settings)?;
    assert!(installed_text.contains("agent-hook --agent claude_code"));
    let has_bak = fs::read_dir(home.join(".claude"))?
        .filter_map(Result::ok)
        .any(|e| e.file_name().to_string_lossy().contains(".bak."));
    assert!(has_bak, "expected .bak.<ts> backup created during onboard");

    // Onboard invalidates `last_agent_scan` while preserving `agent_updates`.
    // SAFETY: `rt` is live.
    let after_snap: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    assert!(!after_snap
        .as_object()
        .ok_or("not obj")?
        .contains_key("installed_agents_scan"));
    assert!(after_snap
        .as_object()
        .ok_or("not obj")?
        .contains_key("agent_updates"));

    // Re-scanning repopulates the snapshot with updated `hook_installed == true`.
    let rescan_cmd = json!({
        "cmd": "scan_installed_agents",
        "payload": {
            "home_override": home.to_string_lossy(),
            "include_processes": false
        }
    });
    let c_rescan = CString::new(rescan_cmd.to_string())?;
    // SAFETY: valid live pointers.
    let _ = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_rescan.as_ptr()) })?;
    // SAFETY: `rt` is live.
    let rescan_snap: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    let rescan_agents = rescan_snap["installed_agents_scan"]["agents"]
        .as_array()
        .ok_or("missing rescan agents")?;
    let cc_after = rescan_agents
        .iter()
        .find(|a| a["agent_id"] == "claude_code")
        .ok_or("missing claude_code after rescan")?;
    assert_eq!(cc_after["hook_installed"], true);

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    assert_eq!(tpm_ffi_active_allocations(), 0);
    Ok(())
}
