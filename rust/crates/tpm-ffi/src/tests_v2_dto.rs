//! Targeted unit tests for `tpm-ffi` ABI v2 optional DTO serialization and contract parity.

#[path = "tests_v2_dto_fixture.rs"]
mod fixture;

use std::collections::BTreeSet;
use std::ffi::CString;
use std::fs;
use std::path::PathBuf;
use std::sync::Arc;

use serde_json::{json, Map, Value};
use tpm_core::agent::install_scan::{InstallScanSnapshot, InstallTrack, InstalledAgentRecord};
use tpm_core::agent::version_check::{
    AgentUpdateCheckReport, AgentUpdateResult, UpdateCheckStatus,
};
use tpm_core::runtime::alerts::AlertNotification;
use tpm_core::runtime::state::{AgentPhase, AgentRowView, PlanAccountView, WindowQuotaView};
use tpm_core::runtime::state_load::load_live_view_state_with_default_idle;
use tpm_core::runtime::state_m3::{AgentGroupView, M3ViewData};

use self::fixture::{full_view_state, FailingSecretBackend};
use crate::tests_v2::{read_and_free, TempDir, FFI_ALLOC_TEST_LOCK};
use crate::*;

const CONTRACT_JSON: &str = include_str!("../contracts/snapshot_v2_contract.json");
const BANNED_DISPLAY_KEYS: &[&str] = &[
    "cache_write",
    "cacheWrite",
    "cache_creation",
    "cache_creation_input_tokens",
];

fn load_contract() -> Result<Value, Box<dyn std::error::Error>> {
    Ok(serde_json::from_str(CONTRACT_JSON)?)
}

fn check_banned_keys(value: &Value, path: &str) -> Result<(), String> {
    match value {
        Value::Object(map) => {
            for (k, v) in map {
                if BANNED_DISPLAY_KEYS.contains(&k.as_str()) {
                    return Err(format!("banned 4th-category display key `{k}` at {path}"));
                }
                check_banned_keys(v, &format!("{path}.{k}"))?;
            }
        }
        Value::Array(items) => {
            for (i, item) in items.iter().enumerate() {
                check_banned_keys(item, &format!("{path}[{i}]"))?;
            }
        }
        Value::Number(n) if n.as_f64().is_some_and(|f| !f.is_finite()) => {
            return Err(format!("non-finite float at {path}"));
        }
        _ => {}
    }
    Ok(())
}

fn validate_type(
    objects: &Map<String, Value>,
    spec: &str,
    value: &Value,
    path: &str,
    visited: &mut BTreeSet<String>,
) -> Result<(), String> {
    if let Some(inner) = spec.strip_suffix("|null") {
        return if value.is_null() {
            Ok(())
        } else {
            validate_type(objects, inner, value, path, visited)
        };
    }
    if let Some(obj_name) = spec.strip_prefix("object:") {
        return validate_object(objects, obj_name, value, path, visited);
    }
    if let Some(elem_spec) = spec.strip_prefix("array:") {
        let arr = value
            .as_array()
            .ok_or_else(|| format!("{path}: expected array for {spec}, got {value}"))?;
        for (i, item) in arr.iter().enumerate() {
            validate_type(objects, elem_spec, item, &format!("{path}[{i}]"), visited)?;
        }
        return Ok(());
    }
    if let Some(val_spec) = spec.strip_prefix("map:") {
        let map = value
            .as_object()
            .ok_or_else(|| format!("{path}: expected map object for {spec}, got {value}"))?;
        for (k, v) in map {
            validate_type(objects, val_spec, v, &format!("{path}.{k}"), visited)?;
        }
        return Ok(());
    }
    if let Some(tuple_spec) = spec.strip_prefix("tuple:") {
        let parts: Vec<&str> = tuple_spec.split(',').collect();
        let arr = value
            .as_array()
            .ok_or_else(|| format!("{path}: expected tuple array for {spec}, got {value}"))?;
        if arr.len() != parts.len() {
            return Err(format!(
                "{path}: tuple len {} != {}",
                arr.len(),
                parts.len()
            ));
        }
        for (i, (part, item)) in parts.iter().zip(arr.iter()).enumerate() {
            validate_type(objects, part, item, &format!("{path}[{i}]"), visited)?;
        }
        return Ok(());
    }
    match spec {
        "string" if value.is_string() => Ok(()),
        "boolean" if value.is_boolean() => Ok(()),
        "integer" if value.is_i64() || value.is_u64() => Ok(()),
        "number" if value.as_f64().is_some_and(f64::is_finite) => Ok(()),
        _ => Err(format!("{path}: expected {spec}, got {value}")),
    }
}

fn validate_object(
    objects: &Map<String, Value>,
    type_name: &str,
    value: &Value,
    path: &str,
    visited: &mut BTreeSet<String>,
) -> Result<(), String> {
    let schema = objects
        .get(type_name)
        .and_then(Value::as_object)
        .ok_or_else(|| format!("{path}: unknown contract object `{type_name}`"))?;
    let obj = value
        .as_object()
        .ok_or_else(|| format!("{path}: expected object `{type_name}`, got {value}"))?;
    let req = schema["required"]
        .as_object()
        .ok_or_else(|| format!("{type_name}.required must be object"))?;
    let opt = schema["optional"]
        .as_object()
        .ok_or_else(|| format!("{type_name}.optional must be object"))?;
    visited.insert(type_name.to_string());
    for (k, spec_v) in req {
        let field_val = obj
            .get(k)
            .ok_or_else(|| format!("{path}: missing required key `{k}` on `{type_name}`"))?;
        let spec = spec_v.as_str().ok_or("spec must be string")?;
        validate_type(objects, spec, field_val, &format!("{path}.{k}"), visited)?;
    }
    for (k, field_val) in obj {
        if !req.contains_key(k) {
            let spec = opt
                .get(k)
                .and_then(Value::as_str)
                .ok_or_else(|| format!("{path}: undocumented extra key `{k}` on `{type_name}`"))?;
            validate_type(objects, spec, field_val, &format!("{path}.{k}"), visited)?;
        }
    }
    Ok(())
}

#[test]
fn canonical_snapshot_in_contract_conforms_strictly_to_schema_and_exercises_all_objects(
) -> Result<(), Box<dyn std::error::Error>> {
    let contract = load_contract()?;
    assert_eq!(contract["schema_version"], json!(2));
    assert_eq!(contract["abi_version"], json!(2));
    assert_eq!(
        contract["legacy_fallback_keys"],
        json!(["plan_scope", "is_bot_direct"])
    );
    let objects = contract["objects"].as_object().ok_or("missing objects")?;
    let canonical = &contract["canonical_snapshot"];
    check_banned_keys(canonical, "$")?;
    let mut visited = BTreeSet::new();
    validate_object(objects, "SnapshotRootDto", canonical, "$", &mut visited)?;
    let missing: Vec<&String> = objects.keys().filter(|k| !visited.contains(*k)).collect();
    assert!(
        missing.is_empty(),
        "unexercised contract objects: {missing:?}"
    );
    let dims = &canonical["metered"]["today_dims"];
    assert_eq!(
        dims["input"].as_u64().unwrap_or(0)
            + dims["output"].as_u64().unwrap_or(0)
            + dims["cache_read"].as_u64().unwrap_or(0),
        canonical["metered"]["today_tokens"].as_u64().unwrap_or(0)
    );
    Ok(())
}

fn seed_config_files(dir: &std::path::Path) -> Result<(), Box<dyn std::error::Error>> {
    fs::write(dir.join("config.json"), json!({"schema_version":1,"settings":{"provider":"volcengine","region":"cn-beijing","refresh_minutes":15,"alert":{"enabled":true,"threshold_percent":15,"notify_on_reset":true},"accounts":[{"account_id":"volc-main","provider":"volcengine","region":"cn-beijing","label":"Volc Coding","enabled":true,"plan_scope":"coding_plan","plan_tier_override":"Pro"}],"active_target_id":"volc-main","overview_mode":"single"}}).to_string())?;
    fs::write(dir.join("appearance.json"), json!({"theme":"dark","quota_style":"ring","card_plan_mode":"stacked","card_metered_mode":"summary","color_palette":"teal","dashboard_density":"classic","show_offline_badge":false,"reduce_motion_in_app":true}).to_string())?;
    fs::write(dir.join("agents.json"), json!({"schema_version":1,"agents":{"enabled":true,"custom_agents":[{"agent_id":"custom:demo-bot","label":"Demo Bot","pattern":"demo-bot"}]}}).to_string())?;
    fs::write(dir.join("widget.json"), json!({"schema_version":1,"widget":{"x":120,"y":80,"visible":false,"topmost":true,"desktop_mode":false,"width":420,"height":180,"onboarding_dismissed":true,"layout":"ring","mac_width":440,"mac_height":196}}).to_string())?;
    fs::write(dir.join("metered.json"), json!({"schema_version":1,"accounts":[{"account_id":"m-ds","provider":"deepseek","label":"DeepSeek API","enabled":true,"region":"global","base_url":"https://api.deepseek.com/v1","reuse_plan_credentials":false,"currency":"CNY","daily_budget":"50","monthly_budget":"500","balance_alert_threshold":"20","spike_10m_threshold":"15","proxy_inject_key":false,"refresh_minutes":5,"allow_unauthenticated_passthrough":true}],"proxy":{"enabled":true,"port":18765,"inject_stream_usage":true},"log_reader":{"enabled":true,"claude_enabled":true,"codex_enabled":true,"antigravity_enabled":true,"mimocode_enabled":true,"opencode_enabled":true,"hermes_enabled":true,"openclaw_enabled":true,"orca_enabled":true},"fx":{"enabled":true,"target_currency":"CNY","rates":{"USD":"7.25"}},"alert_enabled":true,"proxy_respect_env_proxy":true}).to_string())?;
    Ok(())
}

#[test]
fn producer_full_view_state_matches_snapshot_v2_contract_and_d28_conservation(
) -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let contract = load_contract()?;
    let objects = contract["objects"].as_object().ok_or("missing objects")?;
    let dir = TempDir::new("contract-full")?;
    seed_config_files(&dir.0)?;
    let c_dir = CString::new(dir.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());
    // SAFETY: `rt` is live.
    let r = unsafe { &*rt };
    *r.current_state.lock().map_err(|_| "lock")? = Some(Arc::new(full_view_state(&dir.0)?));
    *r.last_proxy_error.lock().map_err(|_| "lock")? = Some("port 18765 busy".into());
    *r.pending_alerts.lock().map_err(|_| "lock")? = vec![AlertNotification {
        dedup_key: "k1".into(),
        title: "t".into(),
        body: "b".into(),
        warning: true,
    }];
    *r.last_agent_scan.lock().map_err(|_| "lock")? = Some(InstallScanSnapshot {
        agents: vec![InstalledAgentRecord {
            agent_id: "claude_code".into(),
            display_name: "Claude Code".into(),
            installed: true,
            running: true,
            detected_channel: "native".into(),
            primary_track: InstallTrack::Cli,
            version: Some("1.2.3".into()),
            version_source: Some("cli_version".into()),
            cli_version: Some("1.2.3".into()),
            desktop_version: Some("1.2.0".into()),
            binary_path: Some(PathBuf::from("/usr/local/bin/claude")),
            hook_installed: true,
            hook_supported: true,
            hookup_cli_id: Some("claude".into()),
        }],
        detected_hookup_clis: vec!["claude".into()],
        spawn_count: 1,
        tier_a_us: 120,
        tier_b_us: 240,
        tier_c_us: 360,
    });
    *r.last_agent_updates.lock().map_err(|_| "lock")? = Some(AgentUpdateCheckReport {
        checked_at_secs: 1_767_076_320.5,
        http_requests_sent: 1,
        results: vec![AgentUpdateResult {
            agent_id: "claude_code".into(),
            status: UpdateCheckStatus::UpdateAvailable,
            installed_version: Some("1.2.3".into()),
            latest_version: Some("1.3.0".into()),
            update_command: Some("npm i -g @anthropic-ai/claude-code".into()),
            release_url: Some("https://example.invalid/r".into()),
            from_cache: false,
            http_status: Some(200),
            error_reason: Some("none".into()),
            checked_at_secs: Some(1_767_076_320.5),
        }],
    });
    // SAFETY: `rt` is live.
    let parsed: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    check_banned_keys(&parsed, "$")?;
    let mut visited = BTreeSet::new();
    validate_object(objects, "SnapshotRootDto", &parsed, "$", &mut visited)?;
    let d = &parsed["metered"]["today_dims"];
    assert_eq!(d["input"], json!(180_000));
    assert_eq!(d["output"], json!(90_000));
    assert_eq!(d["cache_read"], json!(350_000));
    assert_eq!(
        d["input"].as_u64().unwrap_or(0)
            + d["output"].as_u64().unwrap_or(0)
            + d["cache_read"].as_u64().unwrap_or(0),
        620_000
    );
    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    assert_eq!(tpm_ffi_active_allocations(), 0);

    fs::write(dir.0.join("widget.json"), "{bad")?;
    let err_rt = crate::runtime_state::TpmRuntime::new_for_test(
        dir.0.clone(),
        Arc::new(FailingSecretBackend),
    );
    *err_rt.current_state.lock().map_err(|_| "lock")? = Some(Arc::new(full_view_state(&dir.0)?));
    let err_parsed: Value = serde_json::from_str(&snapshot_dto::build_snapshot_json(&err_rt))?;
    assert!(err_parsed["vault_error_zh"].is_string() && err_parsed["prefs_warning_zh"].is_string());
    check_banned_keys(&err_parsed, "$err")?;
    validate_object(
        objects,
        "SnapshotRootDto",
        &err_parsed,
        "$err",
        &mut visited,
    )?;
    Ok(())
}

#[test]
fn snapshot_dto_v2_optional_fields_skip_none_and_serialize_some(
) -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert_eq!(TPM_FFI_ABI_VERSION, 2);
    assert_eq!(tpm_ffi_abi_version(), 2);
    let dir = TempDir::new("dto-opt")?;
    let c_dir = CString::new(dir.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());
    let mut st = (*load_live_view_state_with_default_idle(&dir.0, false, false)).clone();
    st.accounts = vec![
        PlanAccountView {
            id: "a-none".into(),
            name: "Volc Coding".into(),
            brand_id: "volcengine".into(),
            tone: "ok".into(),
            windows: vec![WindowQuotaView {
                label: "5h".into(),
                used_percent: 12.0,
                tone: "ok".into(),
                burn_rate_pct_per_hour: Some(f64::NAN),
                ..Default::default()
            }],
            ..Default::default()
        },
        PlanAccountView {
            id: "a-some".into(),
            name: "Volc Agent".into(),
            brand_id: "volcengine".into(),
            tone: "ok".into(),
            plan_name: Some("Agent Plan Pro".into()),
            plan_tier: Some("Pro".into()),
            plan_tier_source: Some("user".into()),
            windows: vec![WindowQuotaView {
                label: "5h".into(),
                used_percent: 25.0,
                tone: "ok".into(),
                quota: Some(200.0),
                used: Some(50.0),
                burn_rate_pct_per_hour: Some(12.5),
                eta_seconds: Some(14_400),
                time_progress: Some(0.4),
                ..Default::default()
            }],
            ..Default::default()
        },
    ];
    let bare_row = AgentRowView {
        brand_id: "codex".into(),
        phase: AgentPhase::Waiting,
        ..Default::default()
    };
    let named_row = AgentRowView {
        title: "Codex \u{00b7} demo".into(),
        workspace: Some("demo".into()),
        brand_id: "codex".into(),
        phase: AgentPhase::Running,
        remote_host: Some("MacBook-Air".into()),
        ..Default::default()
    };
    st.agents = vec![bare_row, named_row.clone()];
    st.m3 = Some(Arc::new(M3ViewData {
        agent_groups: vec![AgentGroupView {
            id: "g1".into(),
            parent: named_row,
            collapsed_phase: AgentPhase::Running,
            raw_status: "running".into(),
            waiting_for_subagents: false,
            subagents: Vec::new(),
            is_orphan: false,
        }],
        ..Default::default()
    }));
    // SAFETY: `rt` is live.
    if let Ok(mut guard) = unsafe { &*rt }.current_state.lock() {
        *guard = Some(Arc::new(st));
    }
    // SAFETY: `rt` is live.
    let parsed: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    assert_eq!(parsed["abi_version"], 2);
    let acc0 = parsed["accounts"][0].as_object().ok_or("missing acc0")?;
    for k in ["plan_name", "plan_tier", "plan_tier_source"] {
        assert!(!acc0.contains_key(k), "acc0 unexpectedly had {k}");
    }
    let w0 = acc0["windows"][0].as_object().ok_or("missing w0")?;
    for k in [
        "quota",
        "used",
        "burn_rate_pct_per_hour",
        "eta_seconds",
        "time_progress",
    ] {
        assert!(!w0.contains_key(k), "w0 unexpectedly had {k}");
    }
    let acc1 = &parsed["accounts"][1];
    assert_eq!(acc1["plan_name"], "Agent Plan Pro");
    assert_eq!(acc1["plan_tier"], "Pro");
    assert_eq!(acc1["plan_tier_source"], "user");
    let w1 = &acc1["windows"][0];
    assert_eq!(w1["quota"], json!(200.0));
    assert_eq!(w1["used"], json!(50.0));
    assert_eq!(w1["burn_rate_pct_per_hour"], json!(12.5));
    assert_eq!(w1["eta_seconds"], json!(14_400));
    assert_eq!(w1["time_progress"], json!(0.4));
    let ag0 = parsed["agents"][0].as_object().ok_or("missing ag0")?;
    assert!(
        !ag0.contains_key("title")
            && !ag0.contains_key("workspace")
            && !ag0.contains_key("remote_host")
    );
    assert_eq!(parsed["agents"][1]["title"], "Codex \u{00b7} demo");
    assert_eq!(parsed["agents"][1]["workspace"], "demo");
    assert_eq!(parsed["agents"][1]["remote_host"], "MacBook-Air");
    assert_eq!(
        parsed["m3"]["agent_groups"][0]["title"],
        "Codex \u{00b7} demo"
    );
    assert_eq!(parsed["m3"]["agent_groups"][0]["workspace"], "demo");
    assert_eq!(
        parsed["m3"]["agent_groups"][0]["parent"]["remote_host"],
        "MacBook-Air"
    );
    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    assert_eq!(tpm_ffi_active_allocations(), 0);
    Ok(())
}
