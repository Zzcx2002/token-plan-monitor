#![forbid(unsafe_code)]

//! JSON command handlers & optional DTO serializers for `scan_installed_agents`,
//! `check_agent_updates`, and `apply_agent_onboard` routed through `tpm_runtime_dispatch_json`.
//!
//! Strictly ZERO new C-ABI symbols (`TPM_FFI_ABI_VERSION == 2`).
//! All optional DTO fields carry `#[serde(skip_serializing_if = "Option::is_none")]`.

use std::collections::HashMap;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{json, Value};
use tpm_core::__serde::Serialize;
use tpm_core::agent::install_scan::{InstallScanSnapshot, InstalledAgentRecord};
use tpm_core::agent::version_check::{AgentUpdateCheckReport, AgentUpdateResult};
use tpm_core::hook::install::HookInstallReport;
use tpm_core::http::{default_transport, HttpTransport};
use tpm_core::runtime::agent_ops::{
    run_apply_agent_onboard_with_uninstall, run_check_agent_updates, run_scan_installed_agents,
    AgentOnboardRequest,
};

use crate::dispatch::refresh_state_after_config_change;
use crate::{TpmRuntime, TPM_EVENT_CONFIG_CHANGED, TPM_EVENT_SNAPSHOT_UPDATED};

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
pub(crate) struct InstalledAgentDto<'a> {
    agent_id: &'a str,
    display_name: &'a str,
    installed: bool,
    running: bool,
    detected_channel: &'a str,
    primary_track: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    version: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    version_source: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cli_version: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    desktop_version: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    binary_path: Option<String>,
    hook_installed: bool,
    hook_supported: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    hookup_cli_id: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
pub(crate) struct InstallScanDto<'a> {
    ok: bool,
    agents: Vec<InstalledAgentDto<'a>>,
    detected_hookup_clis: &'a [String],
    spawn_count: usize,
    tier_a_us: u64,
    tier_b_us: u64,
    tier_c_us: u64,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
pub(crate) struct AgentUpdateResultDto<'a> {
    agent_id: &'a str,
    status: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    installed_version: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    latest_version: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    update_command: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    release_url: Option<&'a str>,
    from_cache: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    http_status: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    error_reason: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    checked_at_secs: Option<f64>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
pub(crate) struct AgentUpdateReportDto<'a> {
    ok: bool,
    checked_at_secs: f64,
    http_requests_sent: usize,
    results: Vec<AgentUpdateResultDto<'a>>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct HookInstallReportDto<'a> {
    succeeded: bool,
    installed_agents: &'a [String],
    #[serde(skip_serializing_if = "Option::is_none")]
    failed_agent: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    error_zh: Option<&'a str>,
    rolled_back: bool,
    rollback_errors: &'a [String],
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct AgentOnboardDto<'a> {
    ok: bool,
    enabled_agents: &'a [String],
    #[serde(skip_serializing_if = "Option::is_none")]
    hook_report: Option<HookInstallReportDto<'a>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    uninstall_hook_report: Option<HookInstallReportDto<'a>>,
    detected_hookup_clis: &'a [String],
    zcode_running: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    zcode_block_message: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    revision: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    error_zh: Option<&'a str>,
}

fn agent_record_dto(a: &InstalledAgentRecord) -> InstalledAgentDto<'_> {
    InstalledAgentDto {
        agent_id: &a.agent_id,
        display_name: &a.display_name,
        installed: a.installed,
        running: a.running,
        detected_channel: &a.detected_channel,
        primary_track: a.primary_track.as_str(),
        version: a.version.as_deref(),
        version_source: a.version_source.as_deref(),
        cli_version: a.cli_version.as_deref(),
        desktop_version: a.desktop_version.as_deref(),
        binary_path: a.binary_path.as_ref().map(|p| p.display().to_string()),
        hook_installed: a.hook_installed,
        hook_supported: a.hook_supported,
        hookup_cli_id: a.hookup_cli_id.as_deref(),
    }
}

pub(crate) fn scan_snapshot_dto(snap: &InstallScanSnapshot) -> InstallScanDto<'_> {
    InstallScanDto {
        ok: true,
        agents: snap.agents.iter().map(agent_record_dto).collect(),
        detected_hookup_clis: &snap.detected_hookup_clis,
        spawn_count: snap.spawn_count,
        tier_a_us: snap.tier_a_us,
        tier_b_us: snap.tier_b_us,
        tier_c_us: snap.tier_c_us,
    }
}

pub(crate) fn scan_snapshot_value(snap: &InstallScanSnapshot) -> Value {
    serde_json::to_value(scan_snapshot_dto(snap)).unwrap_or_else(|_| json!({"ok": false}))
}

fn update_result_dto(r: &AgentUpdateResult) -> AgentUpdateResultDto<'_> {
    AgentUpdateResultDto {
        agent_id: &r.agent_id,
        status: r.status.as_str(),
        installed_version: r.installed_version.as_deref(),
        latest_version: r.latest_version.as_deref(),
        update_command: r.update_command.as_deref(),
        release_url: r.release_url.as_deref(),
        from_cache: r.from_cache,
        http_status: r.http_status,
        error_reason: r.error_reason.as_deref(),
        checked_at_secs: r.checked_at_secs,
    }
}

pub(crate) fn update_report_dto(rep: &AgentUpdateCheckReport) -> AgentUpdateReportDto<'_> {
    AgentUpdateReportDto {
        ok: true,
        checked_at_secs: rep.checked_at_secs,
        http_requests_sent: rep.http_requests_sent,
        results: rep.results.iter().map(update_result_dto).collect(),
    }
}

pub(crate) fn update_report_value(rep: &AgentUpdateCheckReport) -> Value {
    serde_json::to_value(update_report_dto(rep)).unwrap_or_else(|_| json!({"ok": false}))
}

fn hook_report_dto(r: &HookInstallReport) -> HookInstallReportDto<'_> {
    HookInstallReportDto {
        succeeded: r.succeeded,
        installed_agents: &r.installed_agents,
        failed_agent: r.failed_agent.as_deref(),
        error_zh: r.error_zh.as_deref(),
        rolled_back: r.rolled_back,
        rollback_errors: &r.rollback_errors,
    }
}

fn now_epoch_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn parse_string_vec(payload: &serde_json::Map<String, Value>, key: &str) -> Vec<String> {
    payload
        .get(key)
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .map(ToString::to_string)
                .collect()
        })
        .unwrap_or_default()
}

pub(crate) fn handle_check_agent_updates_with_transport(
    rt: &TpmRuntime,
    payload: &serde_json::Map<String, Value>,
    transport: &dyn HttpTransport,
    now_secs: f64,
) -> String {
    let mut installed_versions: HashMap<String, String> = HashMap::new();
    if let Some(obj) = payload.get("installed_versions").and_then(Value::as_object) {
        for (k, v) in obj {
            if let Some(ver) = v.as_str().map(str::trim).filter(|s| !s.is_empty()) {
                installed_versions.insert(k.clone(), ver.to_string());
            }
        }
    } else if let Ok(guard) = rt.last_agent_scan.lock() {
        if let Some(ref snap) = *guard {
            for a in &snap.agents {
                if let Some(ref ver) = a.version {
                    installed_versions.insert(a.agent_id.clone(), ver.clone());
                }
            }
        }
    }
    let filter_vec = parse_string_vec(payload, "agent_ids");
    let filter = (!filter_vec.is_empty()).then_some(filter_vec.as_slice());
    let force_refresh = payload
        .get("force_refresh")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let rep = run_check_agent_updates(
        &rt.data_dir,
        &installed_versions,
        filter,
        force_refresh,
        transport,
        now_secs,
    );
    let out = update_report_value(&rep).to_string();
    if let Ok(mut guard) = rt.last_agent_updates.lock() {
        *guard = Some(rep);
    }
    let _ = rt.bump_and_notify(TPM_EVENT_SNAPSHOT_UPDATED);
    out
}

pub(crate) fn handle_agent_cmd(
    rt: &TpmRuntime,
    cmd: &str,
    payload: &serde_json::Map<String, Value>,
) -> Option<String> {
    match cmd {
        "get_agent_catalog" => Some(crate::dispatch_catalog::handle_get_agent_catalog()),
        "scan_installed_agents" => {
            let home_override = payload
                .get("home_override")
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .map(PathBuf::from);
            let include_processes = payload
                .get("include_processes")
                .and_then(Value::as_bool)
                .unwrap_or(true);
            let snap = run_scan_installed_agents(home_override.as_deref(), include_processes);
            let out = scan_snapshot_value(&snap).to_string();
            if let Ok(mut guard) = rt.last_agent_scan.lock() {
                *guard = Some(snap);
            }
            let _ = rt.bump_and_notify(TPM_EVENT_SNAPSHOT_UPDATED);
            Some(out)
        }
        "check_agent_updates" => {
            let transport = default_transport();
            Some(handle_check_agent_updates_with_transport(
                rt,
                payload,
                &transport,
                now_epoch_secs(),
            ))
        }
        "apply_agent_onboard" => {
            let req = AgentOnboardRequest {
                enable_agent_ids: parse_string_vec(payload, "enable_agent_ids"),
                install_hook_agent_ids: parse_string_vec(payload, "install_hook_agent_ids"),
                confirmed_hook_install: payload
                    .get("confirmed_hook_install")
                    .and_then(Value::as_bool)
                    .unwrap_or(false),
                exe_path: payload
                    .get("exe_path")
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .map(ToString::to_string),
                home_override: payload
                    .get("home_override")
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .map(PathBuf::from),
            };
            let uninstall_ids = parse_string_vec(payload, "uninstall_hook_agent_ids");
            let confirmed_uninstall = payload
                .get("confirmed_hook_uninstall")
                .and_then(Value::as_bool)
                .unwrap_or(req.confirmed_hook_install);
            let (outcome, uninstall_hook_report) = run_apply_agent_onboard_with_uninstall(
                &rt.data_dir,
                &req,
                &uninstall_ids,
                confirmed_uninstall,
            );
            let hooks_installed = outcome
                .hook_report
                .as_ref()
                .is_some_and(|r| r.succeeded && !r.installed_agents.is_empty());
            let hooks_uninstalled = uninstall_hook_report
                .as_ref()
                .is_some_and(|r| r.succeeded && !r.installed_agents.is_empty());
            rt.invalidate_meta_cache();
            if outcome.ok {
                if let Ok(mut guard) = rt.last_agent_scan.lock() {
                    *guard = None;
                }
                if !outcome.enabled_agents.is_empty() {
                    refresh_state_after_config_change(rt);
                }
            }
            let revision = if outcome.ok
                && (!outcome.enabled_agents.is_empty() || hooks_installed || hooks_uninstalled)
            {
                Some(rt.bump_and_notify(TPM_EVENT_CONFIG_CHANGED))
            } else {
                None
            };
            let dto = AgentOnboardDto {
                ok: outcome.ok,
                enabled_agents: &outcome.enabled_agents,
                hook_report: outcome.hook_report.as_ref().map(hook_report_dto),
                uninstall_hook_report: uninstall_hook_report.as_ref().map(hook_report_dto),
                detected_hookup_clis: &outcome.detected_hookup_clis,
                zcode_running: outcome.zcode_running,
                zcode_block_message: outcome.zcode_block_message.as_deref(),
                revision,
                error_zh: outcome.error_zh.as_deref(),
            };
            Some(
                serde_json::to_string(&dto).unwrap_or_else(|_| {
                    r#"{"ok":false,"error_zh":"序列化接入结果失败"}"#.to_string()
                }),
            )
        }
        _ => None,
    }
}
