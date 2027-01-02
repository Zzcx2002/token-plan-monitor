#![forbid(unsafe_code)]

//! Runtime orchestration for zero-spawn installed-agent scanning, manual update checks,
//! and safe 2-step onboarding (`D-39` / `D-40` / `D-49`).
//!
//! Strictly ZERO `serde::Serialize` derives inside `tpm-core::runtime`; DTO serialization
//! stays isolated inside `tpm-ffi`.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};

use crate::agent::catalog::{all_catalog_entries, AGENT_CATALOG_V3_EXTRA};
use crate::agent::install_scan::{
    scan_installed_agents_with_ctx, InstallScanSnapshot, ScanContext, ScanProcessInfo,
};
use crate::agent::version_check::{check_agent_updates, AgentUpdateCheckReport};
use crate::hook::install::{
    install_l1_hooks_atomic, HookInstallReport, HookInstallTarget, CLOSED_SOURCE_IDE_AGENTS,
};
use crate::hookup::batch::BATCH_CLI_ORDER;
use crate::hookup::probe::{resolve_home, HookupEnv};
use crate::hookup::zcode_probe::{probe_zcode_running, ZCODE_RUNNING_BLOCK_MSG};
use crate::http::HttpTransport;
use crate::runtime::proc_platform::{PlatformProcessSampler, ProcessSampler};
use crate::runtime::state_load::update_agents_file_locked;

fn sample_running_processes() -> Vec<ScanProcessInfo> {
    let mut targets = HashSet::new();
    for entry in all_catalog_entries() {
        for &n in entry.process_names {
            let low = n.to_ascii_lowercase();
            targets.insert(low.clone());
            if !low.ends_with(".exe") {
                targets.insert(format!("{low}.exe"));
            }
        }
    }
    // Include exact `mimo` stem for Trap #1 / native mimo.exe and `node`/`bun` for ZCode/dsh.
    for extra in ["mimo", "mimo.exe", "node", "node.exe", "bun", "bun.exe"] {
        targets.insert(extra.to_string());
    }
    let mut sampler = PlatformProcessSampler::new();
    sampler
        .poll_rows(&targets, Some(std::process::id()))
        .unwrap_or_default()
        .into_iter()
        .map(|r| ScanProcessInfo {
            pid: r.pid,
            image_name: r.image_name,
            args: r.args,
        })
        .collect()
}

/// Pure in-process zero-spawn scan (`Tier A + B + C`). Isolated when `home_override` is `Some`.
pub fn run_scan_installed_agents(
    home_override: Option<&Path>,
    include_processes: bool,
) -> InstallScanSnapshot {
    let procs = if include_processes {
        sample_running_processes()
    } else {
        Vec::new()
    };
    let ctx = ScanContext::from_host(home_override, procs);
    scan_installed_agents_with_ctx(&ctx)
}

/// Manual-only update check against the 11 verified public endpoints (0 startup/idle calls).
pub fn run_check_agent_updates(
    data_dir: &Path,
    installed_versions: &HashMap<String, String>,
    target_agent_ids: Option<&[String]>,
    force_refresh: bool,
    transport: &dyn HttpTransport,
    now_secs: f64,
) -> AgentUpdateCheckReport {
    check_agent_updates(
        data_dir,
        installed_versions,
        target_agent_ids,
        force_refresh,
        transport,
        now_secs,
    )
}

#[derive(Debug, Clone, Default)]
pub struct AgentOnboardRequest {
    pub enable_agent_ids: Vec<String>,
    pub install_hook_agent_ids: Vec<String>,
    pub confirmed_hook_install: bool,
    pub exe_path: Option<String>,
    pub home_override: Option<PathBuf>,
}

#[derive(Debug, Clone)]
pub struct AgentOnboardOutcome {
    pub ok: bool,
    pub enabled_agents: Vec<String>,
    pub hook_report: Option<HookInstallReport>,
    pub detected_hookup_clis: Vec<String>,
    pub zcode_running: bool,
    pub zcode_block_message: Option<String>,
    pub error_zh: Option<String>,
}

fn is_known_builtin_agent(agent_id: &str) -> bool {
    all_catalog_entries().any(|e| e.agent_id == agent_id)
        || AGENT_CATALOG_V3_EXTRA
            .iter()
            .any(|e| e.agent_id == agent_id)
}

fn display_name_for_agent(id: &str) -> &'static str {
    let bn = crate::presentation::brand::brand_display_name(id);
    if !bn.is_empty() {
        return bn;
    }
    all_catalog_entries()
        .find(|e| e.agent_id == id)
        .map(|e| e.label)
        .unwrap_or("未知应用")
}

/// Safe 2-step onboard:
/// - Step 1A: toggle monitoring in local `agents.json` (preserves untouched disables & `custom:*`).
/// - Step 1B: confirmed atomic L1 Hook install (`D-40` closed-source refusal + rollback journal).
/// - Step 2 bridge: return detected 9-CLI IDs + ZCode running-state (`D-49`). Zero endpoint writes (`D-39`).
pub fn run_apply_agent_onboard(data_dir: &Path, req: &AgentOnboardRequest) -> AgentOnboardOutcome {
    let mut detected_hookup_clis = Vec::new();
    let home = resolve_home(req.home_override.as_deref());
    let env = HookupEnv::for_home(req.home_override.as_deref());
    for &cli_id in BATCH_CLI_ORDER {
        if env.is_cli_installed(cli_id, &home) {
            detected_hookup_clis.push(cli_id.to_string());
        }
    }
    let zcode_running = if detected_hookup_clis.iter().any(|c| c == "zcode") {
        let zpath = env.zcode_config_path(&home);
        probe_zcode_running(Some(&zpath))
            .map(|r| r.running)
            .unwrap_or(true)
    } else {
        false
    };
    let zcode_block_message = zcode_running.then(|| ZCODE_RUNNING_BLOCK_MSG.to_string());

    if !req.install_hook_agent_ids.is_empty() && !req.confirmed_hook_install {
        return AgentOnboardOutcome {
            ok: false,
            enabled_agents: Vec::new(),
            hook_report: None,
            detected_hookup_clis,
            zcode_running,
            zcode_block_message,
            error_zh: Some("安装 L1 Hook 需先经用户明确确认".to_string()),
        };
    }

    for raw in &req.install_hook_agent_ids {
        let id = raw.trim();
        let label = display_name_for_agent(id);
        if CLOSED_SOURCE_IDE_AGENTS.contains(&id) {
            return AgentOnboardOutcome {
                ok: false,
                enabled_agents: Vec::new(),
                hook_report: None,
                detected_hookup_clis,
                zcode_running,
                zcode_block_message,
                error_zh: Some(format!("按安全约束，禁止自动写入闭源应用配置：{label}")),
            };
        }
        if HookInstallTarget::from_agent_id(id).is_none() {
            return AgentOnboardOutcome {
                ok: false,
                enabled_agents: Vec::new(),
                hook_report: None,
                detected_hookup_clis,
                zcode_running,
                zcode_block_message,
                error_zh: Some(format!("该 Agent 不支持自动安装 L1 Hook：{label}")),
            };
        }
    }

    let valid_enable: Vec<String> = req
        .enable_agent_ids
        .iter()
        .map(|s| s.trim().to_string())
        .filter(|id| !id.is_empty() && is_known_builtin_agent(id))
        .collect();

    let mut enabled_agents = Vec::new();
    if !valid_enable.is_empty() {
        let to_add = valid_enable.clone();
        match update_agents_file_locked(data_dir, |af| {
            for id in &to_add {
                if !af.agents.enabled_agents.iter().any(|x| x == id) {
                    af.agents.enabled_agents.push(id.clone());
                }
            }
        }) {
            Ok(_) => enabled_agents = valid_enable,
            Err(e) => {
                crate::runtime::runtime_log_warn(
                    "agent_ops",
                    &format!("update_agents_file_locked failed: {e}"),
                );
                return AgentOnboardOutcome {
                    ok: false,
                    enabled_agents: Vec::new(),
                    hook_report: None,
                    detected_hookup_clis,
                    zcode_running,
                    zcode_block_message,
                    error_zh: Some("更新监控配置失败，请检查数据目录读写权限后重试。".to_string()),
                };
            }
        }
    }

    let hook_report = if !req.install_hook_agent_ids.is_empty() {
        let exe = req
            .exe_path
            .as_deref()
            .filter(|s| !s.trim().is_empty())
            .map(ToString::to_string)
            .unwrap_or_else(|| {
                std::env::current_exe()
                    .map(|p| p.display().to_string())
                    .unwrap_or_else(|_| "TokenPlanMonitor.exe".to_string())
            });
        Some(install_l1_hooks_atomic(
            data_dir,
            &home,
            &env,
            &req.install_hook_agent_ids,
            &exe,
        ))
    } else {
        None
    };

    let hook_ok = hook_report.as_ref().is_none_or(|r| r.succeeded);
    let err_zh = hook_report.as_ref().and_then(|r| r.error_zh.clone());
    AgentOnboardOutcome {
        ok: hook_ok,
        enabled_agents,
        hook_report,
        detected_hookup_clis,
        zcode_running,
        zcode_block_message,
        error_zh: err_zh,
    }
}

/// Extended onboard helper supporting optional atomic L1 Hook uninstall (`P2-1`)
/// without altering [`AgentOnboardRequest`] or [`run_apply_agent_onboard`] callers.
pub fn run_apply_agent_onboard_with_uninstall(
    data_dir: &Path,
    req: &AgentOnboardRequest,
    uninstall_hook_agent_ids: &[String],
    confirmed_uninstall: bool,
) -> (AgentOnboardOutcome, Option<HookInstallReport>) {
    let mut outcome = run_apply_agent_onboard(data_dir, req);
    if !outcome.ok || uninstall_hook_agent_ids.is_empty() {
        return (outcome, None);
    }
    if !confirmed_uninstall {
        let msg = "卸载 L1 Hook 需先经用户明确确认".to_string();
        outcome.ok = false;
        outcome.error_zh = Some(msg.clone());
        return (
            outcome,
            Some(HookInstallReport {
                succeeded: false,
                installed_agents: Vec::new(),
                failed_agent: None,
                error_zh: Some(msg),
                rolled_back: false,
                rollback_errors: Vec::new(),
                journal: Vec::new(),
            }),
        );
    }
    let home = resolve_home(req.home_override.as_deref());
    let env = HookupEnv::for_home(req.home_override.as_deref());
    let uninst = crate::hook::install::uninstall_l1_hooks_atomic(
        data_dir,
        &home,
        &env,
        uninstall_hook_agent_ids,
    );
    if !uninst.succeeded {
        outcome.ok = false;
        outcome.error_zh = uninst.error_zh.clone();
    }
    (outcome, Some(uninst))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn onboard_errors_hide_internal_codes_bare_ids_and_raw_os_errors() {
        let tmp = std::env::temp_dir().join(format!("tpm-ao-{}", uuid::Uuid::new_v4().simple()));
        let home = tmp.join("home");
        let _ = std::fs::create_dir_all(&home);
        let blocker_file = tmp.join("not_a_dir");
        let _ = std::fs::write(&blocker_file, b"x");

        let closed = run_apply_agent_onboard(
            &tmp,
            &AgentOnboardRequest {
                install_hook_agent_ids: vec!["antigravity".to_string()],
                confirmed_hook_install: true,
                home_override: Some(home.clone()),
                ..Default::default()
            },
        );
        let err1 = closed.error_zh.unwrap_or_default();
        assert!(!closed.ok);
        assert!(err1.contains("Antigravity") && err1.contains("禁止自动写入闭源应用配置"));
        assert!(!err1.contains("D-40") && !err1.contains('_'));

        let unsupported = run_apply_agent_onboard(
            &tmp,
            &AgentOnboardRequest {
                install_hook_agent_ids: vec!["kimi_code".to_string()],
                confirmed_hook_install: true,
                home_override: Some(home.clone()),
                ..Default::default()
            },
        );
        let err2 = unsupported.error_zh.unwrap_or_default();
        assert!(!unsupported.ok);
        assert!(err2.contains("Kimi Code") && !err2.contains('_') && !err2.contains("D-40"));

        let io_fail = run_apply_agent_onboard(
            &blocker_file,
            &AgentOnboardRequest {
                enable_agent_ids: vec!["claude_code".to_string()],
                home_override: Some(home),
                ..Default::default()
            },
        );
        let err3 = io_fail.error_zh.unwrap_or_default();
        assert!(!io_fail.ok);
        assert_eq!(err3, "更新监控配置失败，请检查数据目录读写权限后重试。");
        assert!(!err3.contains("D-40") && !err3.contains('_') && !err3.contains("os error"));

        let _ = std::fs::remove_dir_all(&tmp);
    }
}
