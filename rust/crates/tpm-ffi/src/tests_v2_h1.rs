//! Wave H1 FFI v2 dispatch & D-28 conservation tests (zero new C-ABI symbols).

use std::ffi::CString;
use std::fs;
use std::sync::Arc;

use serde_json::{json, Value};
use tpm_core::decimal::parse_decimal_str;
use tpm_core::runtime::state_dashboard::{
    DailyModelSourceCell, DashboardViewData, HourlyModelSourceCell, HourlyPointView,
    WindowKpiSummary,
};
use tpm_core::runtime::state_load::load_live_view_state_with_default_idle;
use tpm_core::runtime::state_m3::{
    HistoryViewData, M3ViewData, MeteredHistoryPoint, SparklineBucket, TokenDims, TokenModelRow,
    TokenStatsViewData,
};

use crate::tests_v2::{read_and_free, TempDir, FFI_ALLOC_TEST_LOCK};
use crate::*;

fn dispatch_json(rt: *mut TpmRuntime, body: &Value) -> Result<Value, Box<dyn std::error::Error>> {
    let c_cmd = CString::new(body.to_string())?;
    // SAFETY: Caller guarantees `rt` is a live `TpmRuntime` and `c_cmd` is valid UTF-8.
    let raw = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_cmd.as_ptr()) })?;
    Ok(serde_json::from_str(&raw)?)
}

#[test]
fn h1_dispatch_probe_auth_resolve_context_and_instance_lock(
) -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let tmp = TempDir::new("h1-dispatch")?;
    let data = tmp.0.join("data");
    let home = tmp.0.join("home");
    fs::create_dir_all(&data)?;
    fs::create_dir_all(&home)?;
    let c_dir = CString::new(data.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    let canary = "sk-sp-ffi-h1-canary-987654";

    // D-39 /api/v3 block -> blocked_url (zero echo).
    let blocked = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_probe_auth",
            "payload": {
                "provider": "volcengine",
                "plan_scope": "agent_plan",
                "api_mode": "openai",
                "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                "api_key": canary
            }
        }),
    )?;
    assert_eq!(blocked["ok"], true);
    assert_eq!(blocked["status"], "blocked_url");
    assert!(!blocked.to_string().contains(canary));

    // env_key without api_key -> skipped_env_key.
    let skipped = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_probe_auth",
            "payload": {
                "provider": "volcengine",
                "plan_scope": "coding_plan",
                "api_mode": "openai",
                "base_url": "https://ark.cn-beijing.volces.com/api/coding/v3",
                "env_key": "ARK_API_KEY"
            }
        }),
    )?;
    assert_eq!(skipped["ok"], true);
    assert_eq!(skipped["status"], "skipped_env_key");

    // Wrong key pool -> wrong_key_pool.
    let wrong_pool = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_probe_auth",
            "payload": {
                "provider": "bailian",
                "plan_scope": "coding_plan",
                "api_mode": "openai",
                "base_url": "https://coding.dashscope.aliyuncs.com/v1",
                "api_key": "sk-not-coding-plan"
            }
        }),
    )?;
    assert_eq!(wrong_pool["ok"], true);
    assert_eq!(wrong_pool["status"], "wrong_key_pool");

    // Missing Vault key -> auth_failed.
    let missing = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_probe_auth",
            "payload": {
                "provider": "bailian",
                "plan_scope": "coding_plan",
                "account_id": "missing_acct",
                "account_plan_scope": "coding_plan",
                "api_mode": "openai",
                "base_url": "https://coding.dashscope.aliyuncs.com/v1"
            }
        }),
    )?;
    assert_eq!(missing["ok"], true);
    assert_eq!(missing["status"], "auth_failed");

    // Seed scoped Vault key, then query hookup_resolve_context.
    let v_req = CString::new(
        json!({
            "op": "save_inference_key_scoped",
            "provider": "bailian",
            "account_id": "b1",
            "scope_slug": "coding_plan",
            "api_key": canary
        })
        .to_string(),
    )?;
    // SAFETY: valid live pointers.
    let v_resp = read_and_free(unsafe { tpm_runtime_vault_write_json(rt, v_req.as_ptr()) })?;
    assert_eq!(serde_json::from_str::<Value>(&v_resp)?["ok"], true);

    let ctx = dispatch_json(
        rt,
        &json!({
            "cmd": "hookup_resolve_context",
            "payload": {
                "provider": "bailian",
                "plan_scope": "coding_plan",
                "account_id": "b1",
                "account_plan_scope": "coding_plan",
                "home_override": home.to_string_lossy()
            }
        }),
    )?;
    assert_eq!(ctx["ok"], true);
    assert_eq!(ctx["canonical_scope_slug"], "coding_plan");
    assert_eq!(ctx["key_placeholder"], "sk-sp-...");
    assert_eq!(ctx["vault_saved"], true);
    assert!(ctx["vault_masked_suffix"].is_string());
    assert!(!ctx.to_string().contains(canary));
    let ctx_obj = ctx.as_object().ok_or("ctx not obj")?;
    assert!(!ctx_obj.contains_key("vault_read_error"));
    let targets = ctx["resolved_targets"].as_array().ok_or("targets arr")?;
    assert_eq!(targets.len(), 9);
    let oc = targets
        .iter()
        .find(|t| t["cli_target"] == "openclaw")
        .ok_or("missing openclaw")?;
    assert!(oc["auth_profiles_path"]
        .as_str()
        .unwrap_or("")
        .contains("main"));
    assert!(oc["models_path"].as_str().unwrap_or("").contains("main"));

    // acquire_instance_lock returns ok=true, acquired=true.
    let lock_res = dispatch_json(rt, &json!({"cmd": "acquire_instance_lock"}))?;
    assert_eq!(lock_res["ok"], true);
    assert_eq!(lock_res["acquired"], true);

    #[cfg(target_os = "macos")]
    {
        use std::os::unix::fs::PermissionsExt;
        let rt2 = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
        assert!(!rt2.is_null());
        let lock2 = dispatch_json(rt2, &json!({"cmd": "acquire_instance_lock"}))?;
        assert_eq!(lock2["acquired"], false);
        let lock_path = tpm_core::sys_mac::instance_posix::PosixInstanceLock::lock_path(&data)?;
        assert_eq!(fs::metadata(lock_path)?.permissions().mode() & 0o777, 0o600);
        unsafe { tpm_runtime_free(rt) };
        let lock2_after = dispatch_json(rt2, &json!({"cmd": "acquire_instance_lock"}))?;
        assert_eq!(lock2_after["acquired"], true);
        unsafe { tpm_runtime_free(rt2) };
        assert_eq!(tpm_ffi_active_allocations(), 0);
        return Ok(());
    }

    #[cfg(not(target_os = "macos"))]
    {
        // SAFETY: free once.
        unsafe { tpm_runtime_free(rt) };
        assert_eq!(tpm_ffi_active_allocations(), 0);
        Ok(())
    }
}

#[test]
fn h1_dashboard_dto_folds_cache_write_into_input_conserving_total(
) -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = TempDir::new("h1-d28")?;
    let c_dir = CString::new(dir.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    let dims = TokenDims {
        input: 100,
        cache_read: 400,
        cache_write: 50,
        pure_output: 80,
        reasoning: 20,
    };
    let expected_hit_pct = dims.cache_hit_rate() as f32;

    let mut dash = DashboardViewData::default();
    dash.windows[0] = WindowKpiSummary {
        dims,
        total_tokens: dims.total(),
        requests: 1,
        cost: parse_decimal_str("1.00", "c")?,
        cache_saved_cost: parse_decimal_str("0.10", "s")?,
        cache_hit_rate_pct: expected_hit_pct,
        daily_avg_cost: parse_decimal_str("1.00", "a")?,
        ..Default::default()
    };
    dash.today_hourly[0] = HourlyPointView {
        dims,
        cost: parse_decimal_str("1.00", "hc")?,
        cache_saved: parse_decimal_str("0.10", "hs")?,
        requests: 1,
    };
    dash.daily_cells.push(DailyModelSourceCell {
        day_offset: 0,
        source_idx: 0,
        model_idx: 0,
        requests: 1,
        dims,
        cost_f64: 1.0,
        cache_saved_f64: 0.1,
    });
    dash.hourly_cells.push(HourlyModelSourceCell {
        hour: 0,
        source_idx: 0,
        model_idx: 0,
        requests: 1,
        dims,
        cost_f64: 1.0,
        cache_saved_f64: 0.1,
    });

    let mut st = (*load_live_view_state_with_default_idle(&dir.0, false, false)).clone();
    st.m3 = Some(Arc::new(M3ViewData {
        token_stats: TokenStatsViewData {
            models: vec![TokenModelRow {
                model_key: "m".into(),
                display_name: "M".into(),
                brand_id: "claude".into(),
                source_id: "claude_code".into(),
                source_label: "Claude".into(),
                requests: 1,
                recent_epoch: 0,
                active_live: false,
                dims,
            }],
            buckets: vec![SparklineBucket {
                label: "b".into(),
                dims,
                by_model: Vec::new(),
            }],
            ..Default::default()
        },
        history: HistoryViewData {
            metered_points: vec![MeteredHistoryPoint {
                bucket: "2026-12-30".into(),
                is_official: false,
                cost: 1.0,
                cost_dec: parse_decimal_str("1.00", "pc")?,
                dims,
                cache_rate_pct: expected_hit_pct as f64,
            }],
            ..Default::default()
        },
        dashboard: dash,
        ..Default::default()
    }));
    // SAFETY: `rt` is live.
    if let Ok(mut g) = unsafe { &*rt }.current_state.lock() {
        *g = Some(Arc::new(st));
    }
    // SAFETY: `rt` is live.
    let raw = read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?;
    let val: Value = serde_json::from_str(&raw)?;
    assert!(!raw.contains("cache_write"));

    for obj in [
        &val["m3"]["dashboard"]["windows"][0]["dims"],
        &val["m3"]["dashboard"]["today_hourly"][0]["dims"],
        &val["m3"]["dashboard"]["daily_cells"][0]["dims"],
        &val["m3"]["dashboard"]["hourly_cells"][0]["dims"],
        &val["m3"]["token_stats"]["models"][0]["dims"],
    ] {
        assert_eq!(obj["input"], 150);
        assert_eq!(obj["output"], 100);
        assert_eq!(obj["cache_read"], 400);
        assert_eq!(obj["total"], 650);
    }
    assert_eq!(
        val["m3"]["history"]["metered_points"][0]["dims"]["input"],
        150
    );
    assert_eq!(val["m3"]["token_stats"]["buckets"][0]["dims"]["input"], 150);
    let hit = val["m3"]["dashboard"]["windows"][0]["cache_hit_rate_pct"]
        .as_f64()
        .unwrap_or(0.0);
    assert!((hit - f64::from(expected_hit_pct)).abs() < 0.01);

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    assert_eq!(tpm_ffi_active_allocations(), 0);
    Ok(())
}

#[test]
fn h1_save_config_preserves_custom_agent_ids() -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = TempDir::new("h1-custom-ids")?;
    let c_dir = CString::new(dir.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    let r1 = dispatch_json(
        rt,
        &json!({
            "cmd": "save_config",
            "payload": {
                "agents": {
                    "agents": {
                        "custom_agents": [{
                            "agent_id": "custom:aider",
                            "label": "Aider Pro",
                            "pattern": "aider",
                            "note": "keep-me"
                        }]
                    }
                }
            }
        }),
    )?;
    assert_eq!(r1["ok"], true);

    let r2 = dispatch_json(
        rt,
        &json!({
            "cmd": "save_config",
            "payload": {
                "agents": {
                    "agents": {
                        "custom_agents": [
                            {"agent_id": "custom_0", "label": "aider", "pattern": "aider"},
                            {"agent_id": "custom_1", "label": "MyBot", "pattern": "mybot"}
                        ]
                    }
                }
            }
        }),
    )?;
    assert_eq!(r2["ok"], true);

    let saved: Value = serde_json::from_str(&fs::read_to_string(dir.0.join("agents.json"))?)?;
    let list = saved["agents"]["custom_agents"]
        .as_array()
        .ok_or("custom_agents arr")?;
    assert_eq!(list.len(), 2);
    assert_eq!(list[0]["agent_id"], "custom:aider");
    assert_eq!(list[0]["label"], "Aider Pro");
    assert_eq!(list[0]["note"], "keep-me");
    assert_eq!(list[1]["agent_id"], "custom:mybot");

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    assert_eq!(tpm_ffi_active_allocations(), 0);
    Ok(())
}
