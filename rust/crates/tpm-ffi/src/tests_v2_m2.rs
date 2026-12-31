//! Targeted ABI v2 tests for Phase M2 Stage 1 optional DTOs (`m3.dashboard`,
//! `by_model`, `metered_points_by_account`, `unit_label`, `config_settings`,
//! `metered_prefs`), NaN/Inf safety, secret scrubbing, cache invalidation, and
//! re-entrant callback deadlock safety.

use std::collections::BTreeMap;
use std::ffi::{c_void, CString};
use std::fs;
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};
use tpm_core::agent::version_check::{
    save_versions_cache, AgentVersionsCacheFile, VersionCacheEntry, UPDATE_ENDPOINTS,
};
use tpm_core::decimal::parse_decimal_str;
use tpm_core::runtime::state_dashboard::{
    DailyModelSourceCell, DashboardDensity, DashboardUiPrefs, DashboardViewData, HeatmapDayCell,
    HeatmapTier, HeroDashboardSummary, HourlyModelSourceCell, HourlyPointView, MiniSparkline,
    ModelDictEntry, PaletteId, SourceDictEntry, WindowKpiSummary, HEATMAP_DAYS,
};
use tpm_core::runtime::state_load::load_live_view_state_with_default_idle;
use tpm_core::runtime::state_m3::{
    HistoryViewData, M3ViewData, MeteredHistoryPoint, SparklineBucket, TokenDims,
    TokenStatsViewData,
};

use crate::tests_v2::{read_and_free, TempDir, FFI_ALLOC_TEST_LOCK};
use crate::*;

struct ReentrantProbe {
    rt: *mut TpmRuntime,
    events: Mutex<Vec<(u32, u64, usize)>>,
}

unsafe extern "C" fn reentrant_cb(ctx: *mut c_void, kind: u32, revision: u64) {
    if ctx.is_null() {
        return;
    }
    // SAFETY: `ctx` points to a live `ReentrantProbe` for the callback registration lifetime.
    let probe = unsafe { &*(ctx as *const ReentrantProbe) };
    // Re-enter `tpm_runtime_snapshot_json` directly inside the callback to prove no lock is held.
    let snap_len = unsafe {
        let owned = tpm_runtime_snapshot_json(probe.rt);
        let len = owned.len;
        tpm_str_free(owned);
        len
    };
    if let Ok(mut list) = probe.events.lock() {
        list.push((kind, revision, snap_len));
    }
}

fn sample_dashboard() -> Result<DashboardViewData, Box<dyn std::error::Error>> {
    let mut dash = DashboardViewData {
        ui_prefs: DashboardUiPrefs {
            density: DashboardDensity::Classic,
            palette: PaletteId::Indigo,
        },
        hero: HeroDashboardSummary {
            effective_daily_budget: Some(parse_decimal_str("25.00", "budget")?),
            today_cost: parse_decimal_str("4.25", "today_cost")?,
            today_cache_saved: parse_decimal_str("1.10", "today_cache_saved")?,
            daily_budget_pct: Some(f32::NAN),
            lowest_remaining_pct: Some(f64::INFINITY),
            lowest_account_name: "Volc Agent".into(),
            lowest_window_label: "5h".into(),
            lowest_tone: "warning".into(),
            nearest_reset_label: "01:20".into(),
            active_agent_count: 2,
            active_subagent_count: 3,
            total_agent_count: 5,
        },
        ..Default::default()
    };
    let mut bad_spark = MiniSparkline::default();
    bad_spark.points[0] = 0.25;
    bad_spark.points[1] = f32::NAN;
    bad_spark.points[2] = f32::INFINITY;
    bad_spark.len = 3;
    dash.windows[0] = WindowKpiSummary {
        dims: TokenDims {
            input: 100,
            cache_read: 400,
            cache_write: 50,
            pure_output: 80,
            reasoning: 20,
        },
        total_tokens: 650,
        requests: 9,
        cost: parse_decimal_str("1.25", "cost")?,
        cache_saved_cost: parse_decimal_str("0.35", "cache_saved")?,
        cache_hit_rate_pct: f32::NEG_INFINITY,
        active_models: 2,
        active_sources: 1,
        tokens_delta_pct: Some(12.5),
        cost_delta_pct: Some(f32::INFINITY),
        cache_hit_delta_pct: Some(-3.5),
        active_models_delta_pct: None,
        daily_avg_cost: parse_decimal_str("1.25", "daily_avg")?,
        spark_tokens: bad_spark,
        spark_cost: bad_spark,
        spark_cache_hit: bad_spark,
        spark_activity: bad_spark,
    };
    dash.today_hourly[9] = HourlyPointView {
        dims: TokenDims {
            input: 10,
            cache_read: 20,
            cache_write: 0,
            pure_output: 5,
            reasoning: 3,
        },
        cost: parse_decimal_str("0.42", "h_cost")?,
        cache_saved: parse_decimal_str("0.10", "h_saved")?,
        requests: 2,
    };
    dash.earliest_day = Some((2026, 10, 9));
    let tiers = [
        HeatmapTier::BeforeCollection,
        HeatmapTier::Zero,
        HeatmapTier::Level1,
        HeatmapTier::Level2,
        HeatmapTier::Level3,
        HeatmapTier::Level4,
    ];
    for (idx, cell) in dash.heatmap.iter_mut().enumerate().take(HEATMAP_DAYS) {
        *cell = HeatmapDayCell {
            ymd: (2026, 12, ((idx % 28) + 1) as u32),
            total_tokens: (idx as u64) * 10,
            cost_f64: if idx == 0 { f64::NAN } else { idx as f64 * 0.5 },
            requests: idx as u64,
            tier: tiers[idx % tiers.len()],
        };
    }
    dash.model_dict.push(ModelDictEntry {
        model_key: "claude-opus".into(),
        display_name: "Claude Opus".into(),
        brand_id: "claude".into(),
    });
    dash.source_dict.push(SourceDictEntry {
        source_id: "claude_code".into(),
        label: "Claude Code".into(),
    });
    dash.daily_cells.push(DailyModelSourceCell {
        day_offset: 1,
        source_idx: 0,
        model_idx: 0,
        requests: 4,
        dims: TokenDims {
            input: 50,
            cache_read: 200,
            cache_write: 0,
            pure_output: 40,
            reasoning: 10,
        },
        cost_f64: f64::INFINITY,
        cache_saved_f64: f64::NEG_INFINITY,
    });
    dash.hourly_cells.push(HourlyModelSourceCell {
        hour: 9,
        source_idx: 0,
        model_idx: 0,
        requests: 2,
        dims: TokenDims {
            input: 10,
            cache_read: 20,
            cache_write: 0,
            pure_output: 5,
            reasoning: 3,
        },
        cost_f64: 0.42,
        cache_saved_f64: 0.1,
    });
    Ok(dash)
}

#[test]
fn m2_dashboard_by_model_and_history_dto_sanitize_non_finite(
) -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = TempDir::new("m2-dash")?;
    let c_dir = CString::new(dir.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    // First verify empty optional fields are skipped.
    let mut empty_st = (*load_live_view_state_with_default_idle(&dir.0, false, false)).clone();
    empty_st.m3 = Some(Arc::new(M3ViewData {
        token_stats: TokenStatsViewData {
            buckets: vec![SparklineBucket {
                label: "12-30".into(),
                dims: TokenDims::default(),
                by_model: Vec::new(),
            }],
            ..Default::default()
        },
        ..Default::default()
    }));
    // SAFETY: `rt` is live.
    if let Ok(mut g) = unsafe { &*rt }.current_state.lock() {
        *g = Some(Arc::new(empty_st));
    }
    // SAFETY: `rt` is live.
    let empty_val: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    assert!(!empty_val["m3"]["token_stats"]["buckets"][0]
        .as_object()
        .ok_or("bucket not obj")?
        .contains_key("by_model"));
    let empty_hist = empty_val["m3"]["history"]
        .as_object()
        .ok_or("hist not obj")?;
    assert!(!empty_hist.contains_key("metered_points_by_account"));
    assert!(!empty_hist.contains_key("unit_label"));

    // Now populate full M2 dashboard, by_model, metered_points_by_account, and unit_label.
    let mut st = (*load_live_view_state_with_default_idle(&dir.0, false, false)).clone();
    let mut by_acc = BTreeMap::new();
    by_acc.insert(
        "m_acct_1".to_string(),
        vec![MeteredHistoryPoint {
            bucket: "2026-12-30".into(),
            is_official: true,
            cost: 1.5,
            cost_dec: parse_decimal_str("1.50", "pt_cost")?,
            dims: TokenDims {
                input: 100,
                cache_read: 50,
                cache_write: 10,
                pure_output: 20,
                reasoning: 5,
            },
            cache_rate_pct: f64::NAN,
        }],
    );
    st.m3 = Some(Arc::new(M3ViewData {
        token_stats: TokenStatsViewData {
            buckets: vec![SparklineBucket {
                label: "12-30".into(),
                dims: TokenDims {
                    input: 10,
                    cache_read: 5,
                    cache_write: 0,
                    pure_output: 2,
                    reasoning: 1,
                },
                by_model: vec![("claude-opus".into(), 18)],
            }],
            ..Default::default()
        },
        history: HistoryViewData {
            currency_symbol: "¥".into(),
            metered_points_by_account: by_acc,
            unit_label: "万 Token".into(),
            daily_budget: Some(f64::INFINITY),
            threshold_pct: f64::NAN,
            reset_marks_x: vec![0.25, f64::INFINITY],
            ..Default::default()
        },
        dashboard: sample_dashboard()?,
        ..Default::default()
    }));
    // SAFETY: `rt` is live.
    if let Ok(mut g) = unsafe { &*rt }.current_state.lock() {
        *g = Some(Arc::new(st));
    }
    // SAFETY: `rt` is live.
    let val: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    let dash = &val["m3"]["dashboard"];
    assert_eq!(dash["ui_prefs"]["density"], "classic");
    assert_eq!(dash["ui_prefs"]["palette"], "indigo");
    let hero = dash["hero"].as_object().ok_or("hero not obj")?;
    assert_eq!(hero["effective_daily_budget"], "25.00");
    assert_eq!(hero["today_cost"], "4.25");
    assert_eq!(hero["today_cache_saved"], "1.10");
    assert!(!hero.contains_key("daily_budget_pct"));
    assert!(!hero.contains_key("lowest_remaining_pct"));
    assert_eq!(hero["lowest_account_name"], "Volc Agent");
    assert_eq!(hero["lowest_window_label"], "5h");
    assert_eq!(hero["lowest_tone"], "warning");
    assert_eq!(hero["nearest_reset_label"], "01:20");
    assert_eq!(hero["active_agent_count"], 2);
    assert_eq!(hero["active_subagent_count"], 3);
    assert_eq!(hero["total_agent_count"], 5);

    let wins = dash["windows"].as_array().ok_or("windows not arr")?;
    assert_eq!(wins.len(), 4);
    let w0 = wins[0].as_object().ok_or("w0 not obj")?;
    assert_eq!(w0["total_tokens"], 650);
    assert_eq!(w0["dims"]["output"], 100);
    assert!(!w0["dims"]
        .as_object()
        .ok_or("dims")?
        .contains_key("cache_write"));
    assert_eq!(w0["cache_hit_rate_pct"], 0.0);
    assert_eq!(w0["tokens_delta_pct"], 12.5);
    assert!(!w0.contains_key("cost_delta_pct"));
    assert_eq!(w0["cache_hit_delta_pct"], -3.5);
    assert!(!w0.contains_key("active_models_delta_pct"));
    assert_eq!(w0["spark_tokens"], json!([0.25, 0.0, 0.0]));

    assert_eq!(dash["today_hourly"].as_array().ok_or("hourly")?.len(), 24);
    assert_eq!(dash["today_hourly"][9]["requests"], 2);
    assert_eq!(dash["earliest_day"], "2026-10-09");
    let hm = dash["heatmap"].as_array().ok_or("heatmap")?;
    assert_eq!(hm.len(), 84);
    assert_eq!(hm[0]["cost_f64"], 0.0);
    assert_eq!(hm[0]["tier"], "BeforeCollection");
    assert_eq!(hm[1]["tier"], "Zero");
    assert_eq!(hm[2]["tier"], "Level1");
    assert_eq!(hm[3]["tier"], "Level2");
    assert_eq!(hm[4]["tier"], "Level3");
    assert_eq!(hm[5]["tier"], "Level4");
    assert_eq!(dash["model_dict"][0]["model_key"], "claude-opus");
    assert_eq!(dash["source_dict"][0]["source_id"], "claude_code");
    assert_eq!(dash["daily_cells"][0]["cost_f64"], 0.0);
    assert_eq!(dash["daily_cells"][0]["cache_saved_f64"], 0.0);
    assert_eq!(dash["hourly_cells"][0]["hour"], 9);

    assert_eq!(
        val["m3"]["token_stats"]["buckets"][0]["by_model"],
        json!([["claude-opus", 18]])
    );
    let hist = &val["m3"]["history"];
    assert_eq!(hist["unit_label"], "万 Token");
    assert_eq!(hist["threshold_pct"], 0.0);
    assert_eq!(hist["reset_marks_x"], json!([0.25, 0.0]));
    assert!(hist["daily_budget"].is_null());
    assert_eq!(
        hist["metered_points_by_account"]["m_acct_1"][0]["cache_rate_pct"],
        0.0
    );

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    assert_eq!(tpm_ffi_active_allocations(), 0);
    Ok(())
}

#[test]
fn m2_settings_roundtrip_scrubs_secrets_and_reentrant_callbacks_never_deadlock(
) -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let root = TempDir::new("m2-settings")?;
    let data = root.0.join("data");
    let home = root.0.join("home");
    fs::create_dir_all(&data)?;
    fs::create_dir_all(home.join(".claude"))?;
    fs::write(
        home.join(".claude/settings.json"),
        b"{\"theme\":\"light\"}\n",
    )?;

    let c_dir = CString::new(data.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    // Write a secret into vault and verify it never appears in snapshot JSON.
    let canary = "sk-m2-never-leak-canary-7777";
    let vault_cmd = json!({
        "op": "save_manual_hookup_key",
        "provider": "volcengine",
        "api_key": canary
    });
    let c_vault = CString::new(vault_cmd.to_string())?;
    // SAFETY: valid live pointers.
    let vault_resp: Value = serde_json::from_str(&read_and_free(unsafe {
        tpm_runtime_vault_write_json(rt, c_vault.as_ptr())
    })?)?;
    assert_eq!(vault_resp["ok"], true);

    let probe = Box::new(ReentrantProbe {
        rt,
        events: Mutex::new(Vec::new()),
    });
    let probe_ptr = &*probe as *const ReentrantProbe as *mut c_void;
    // SAFETY: `probe` outlives callback registration.
    assert_eq!(
        unsafe { tpm_runtime_register_callback(rt, Some(reentrant_cb), probe_ptr) },
        0
    );

    // Save config including extra field & accidental secret-like field.
    let leaked_extra = "sk-accidental-extra-secret";
    let save_cmd = json!({
        "cmd": "save_config",
        "payload": {
            "config": {
                "schema_version": 1,
                "settings": {
                    "provider": "volcengine",
                    "region": "cn-beijing",
                    "refresh_minutes": 30,
                    "overview_mode": "single",
                    "alert": { "enabled": true, "threshold_percent": 15, "notify_on_reset": true },
                    "accounts": [{
                        "account_id": "default_volcengine",
                        "provider": "volcengine",
                        "region": "cn-beijing",
                        "label": "My Volc",
                        "enabled": true,
                        "plan_scope": "coding_plan"
                    }],
                    "custom_flag": "keep_me",
                    "api_key": leaked_extra
                }
            },
            "metered": {
                "schema_version": 1,
                "accounts": [{
                    "account_id": "m_acct_1",
                    "provider": "deepseek",
                    "label": "DeepSeek Main",
                    "enabled": true,
                    "region": "cn-beijing",
                    "base_url": "https://api.deepseek.com",
                    "reuse_plan_credentials": false,
                    "currency": "CNY",
                    "proxy_inject_key": true,
                    "refresh_minutes": 10,
                    "allow_unauthenticated_passthrough": false
                }],
                "proxy": { "enabled": false, "port": 18888, "inject_stream_usage": true },
                "log_reader": { "enabled": true, "claude_enabled": true },
                "fx": { "enabled": true, "target_currency": "CNY", "rates": { "USD": "7.2" } },
                "alert_enabled": false,
                "proxy_respect_env_proxy": false
            }
        }
    });
    let c_save = CString::new(save_cmd.to_string())?;
    // SAFETY: valid live pointers.
    let save_val: Value = serde_json::from_str(&read_and_free(unsafe {
        tpm_runtime_dispatch_json(rt, c_save.as_ptr())
    })?)?;
    assert_eq!(save_val["ok"], true);

    // Immediately verify `current_state` was refreshed and secrets are absent.
    // SAFETY: `rt` is live.
    let snap_raw = read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?;
    assert!(!snap_raw.contains(canary));
    assert!(!snap_raw.contains(leaked_extra));
    let snap: Value = serde_json::from_str(&snap_raw)?;
    assert_eq!(snap["accounts"][0]["name"], "My Volc");
    assert_eq!(snap["config_settings"]["refresh_minutes"], 30);
    assert_eq!(snap["config_settings"]["overview_mode"], "single");
    assert_eq!(snap["config_settings"]["alert"]["threshold_percent"], 15);
    assert_eq!(snap["config_settings"]["custom_flag"], "keep_me");
    assert!(!snap["config_settings"]
        .as_object()
        .ok_or("config_settings not obj")?
        .contains_key("api_key"));
    assert_eq!(snap["metered_prefs"]["proxy"]["port"], 18888);
    assert_eq!(snap["metered_prefs"]["fx"]["enabled"], true);
    assert_eq!(snap["metered_prefs"]["alert_enabled"], false);
    assert_eq!(
        snap["metered_prefs"]["accounts"][0]["proxy_inject_key"],
        true
    );

    // Trigger scan -> check updates (cached, 0 HTTP) -> onboard invalidation.
    let scan_cmd = json!({
        "cmd": "scan_installed_agents",
        "payload": { "home_override": home.to_string_lossy(), "include_processes": false }
    });
    let c_scan = CString::new(scan_cmd.to_string())?;
    // SAFETY: valid live pointers.
    let _ = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_scan.as_ptr()) })?;

    let mut cache = AgentVersionsCacheFile::default();
    let cc_url = UPDATE_ENDPOINTS
        .iter()
        .find(|e| e.agent_id == "claude_code")
        .and_then(|e| e.url)
        .ok_or("missing endpoint")?;
    let now_secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)?
        .as_secs_f64();
    cache.entries.insert(
        "claude_code".into(),
        VersionCacheEntry {
            url: cc_url.into(),
            latest_version: "2.9.0".into(),
            etag: None,
            checked_at_secs: now_secs,
        },
    );
    save_versions_cache(&data, &cache)?;
    let upd_cmd = json!({
        "cmd": "check_agent_updates",
        "payload": { "installed_versions": { "claude_code": "2.0.0" }, "agent_ids": ["claude_code"] }
    });
    let c_upd = CString::new(upd_cmd.to_string())?;
    // SAFETY: valid live pointers.
    let _ = read_and_free(unsafe { tpm_runtime_dispatch_json(rt, c_upd.as_ptr()) })?;

    let onboard_cmd = json!({
        "cmd": "apply_agent_onboard",
        "payload": {
            "enable_agent_ids": ["cline"],
            "install_hook_agent_ids": ["claude_code"],
            "confirmed_hook_install": true,
            "exe_path": "TokenPlanMonitor",
            "home_override": home.to_string_lossy()
        }
    });
    let c_onb = CString::new(onboard_cmd.to_string())?;
    // SAFETY: valid live pointers.
    let onb_val: Value = serde_json::from_str(&read_and_free(unsafe {
        tpm_runtime_dispatch_json(rt, c_onb.as_ptr())
    })?)?;
    assert_eq!(onb_val["ok"], true);

    let after_onb: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    assert!(!after_onb
        .as_object()
        .ok_or("obj")?
        .contains_key("installed_agents_scan"));
    assert!(after_onb
        .as_object()
        .ok_or("obj")?
        .contains_key("agent_updates"));

    let events = probe
        .events
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    assert!(events.len() >= 4, "events={events:?}");
    assert_eq!(events[0].0, TPM_EVENT_CONFIG_CHANGED);
    assert_eq!(events[1].0, TPM_EVENT_SNAPSHOT_UPDATED);
    assert_eq!(events[2].0, TPM_EVENT_SNAPSHOT_UPDATED);
    assert_eq!(events[3].0, TPM_EVENT_CONFIG_CHANGED);
    assert!(events.iter().all(|e| e.2 > 0));

    // SAFETY: clear callback before dropping `probe`.
    assert_eq!(
        unsafe { tpm_runtime_register_callback(rt, None, std::ptr::null_mut()) },
        0
    );
    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    assert_eq!(tpm_ffi_active_allocations(), 0);
    Ok(())
}
