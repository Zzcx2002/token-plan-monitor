#![forbid(unsafe_code)]

//! Wave R12B UI state, safe 2-step onboard orchestration, manual-only update actions,
//! and catalog partitioning for `Settings -> Agents` (`D-63c`, `D-63d`).

use std::collections::{HashMap, HashSet};
use std::path::Path;

use tpm_core::agent::catalog::{all_catalog_entries, AgentCatalogEntry};
use tpm_core::agent::install_scan::InstallScanSnapshot;
use tpm_core::agent::version_check::{
    endpoint_spec_for, AgentUpdateCheckReport, AgentUpdateResult, EndpointClass, UpdateCheckStatus,
};
use tpm_core::hook::install::{HookInstallTarget, CLOSED_SOURCE_IDE_AGENTS};
use tpm_core::hookup::batch::BATCH_CLI_ORDER;
use tpm_core::runtime::agent_ops::{run_apply_agent_onboard, AgentOnboardRequest};

use crate::main_window::settings::{AgentProbeEntry, SettingsState};
use crate::win32_sys::clipboard::set_clipboard_text;
use crate::win32_sys::confirm_dialog::{confirm_modal, ConfirmDialogSpec};
use crate::win32_sys::dynload::Hwnd;
use crate::win32_sys::dynload_ui::open_https_url;

/// Pure in-memory Wave R12B state on `SettingsState`.
/// `update_report` starts strictly `None` so app startup and idle emit `0` HTTP requests.
#[derive(Debug, Default)]
pub struct AgentsR12bUiState {
    pub scan_snapshot: Option<InstallScanSnapshot>,
    pub update_report: Option<AgentUpdateCheckReport>,
    pub update_check_gen: u64,
    pub update_check_in_flight: bool,
    pub detected_hookup_clis: Vec<String>,
}

impl AgentsR12bUiState {
    pub fn apply_scan_snapshot(&mut self, snap: InstallScanSnapshot) {
        self.detected_hookup_clis = snap.detected_hookup_clis.clone();
        self.scan_snapshot = Some(snap);
    }

    /// Monotonic generation guard for manual-only `检查更新` results.
    pub fn apply_update_report(&mut self, gen: u64, report: AgentUpdateCheckReport) -> bool {
        if gen != self.update_check_gen {
            return false;
        }
        self.update_check_in_flight = false;
        self.update_report = Some(report);
        true
    }

    pub fn installed_versions_map(&self) -> HashMap<String, String> {
        let mut out = HashMap::new();
        if let Some(snap) = self.scan_snapshot.as_ref() {
            for rec in &snap.agents {
                if (rec.installed || rec.running) && rec.version.is_some() {
                    if let Some(v) = rec.version.as_ref() {
                        out.insert(rec.agent_id.clone(), v.clone());
                    }
                }
            }
        }
        out
    }

    pub fn update_result_for(&self, agent_id: &str) -> Option<&AgentUpdateResult> {
        self.update_report
            .as_ref()
            .and_then(|r| r.results.iter().find(|item| item.agent_id == agent_id))
    }

    pub fn scan_record_for(
        &self,
        agent_id: &str,
    ) -> Option<&tpm_core::agent::install_scan::InstalledAgentRecord> {
        self.scan_snapshot
            .as_ref()
            .and_then(|s| s.agents.iter().find(|r| r.agent_id == agent_id))
    }

    /// Partition all 21 built-in agents into `(installed_or_detected, uninstalled)`.
    pub fn partition_catalog(
        &self,
        probe_cache: &HashMap<String, AgentProbeEntry>,
    ) -> (
        Vec<&'static AgentCatalogEntry>,
        Vec<&'static AgentCatalogEntry>,
    ) {
        let mut detected_ids: HashSet<&str> = HashSet::new();
        if let Some(snap) = self.scan_snapshot.as_ref() {
            for rec in &snap.agents {
                if rec.installed || rec.running {
                    detected_ids.insert(rec.agent_id.as_str());
                }
            }
        }
        for (id, p) in probe_cache {
            if p.detected {
                detected_ids.insert(id.as_str());
            }
        }
        let mut installed = Vec::new();
        let mut uninstalled = Vec::new();
        for entry in all_catalog_entries() {
            if detected_ids.contains(entry.agent_id) {
                installed.push(entry);
            } else {
                uninstalled.push(entry);
            }
        }
        (installed, uninstalled)
    }

    /// Installed L1-hook-capable agents whose Hook is not yet installed.
    pub fn pending_hook_install_targets(&self) -> Vec<String> {
        let Some(snap) = self.scan_snapshot.as_ref() else {
            return Vec::new();
        };
        snap.agents
            .iter()
            .filter(|r| {
                (r.installed || r.running)
                    && r.hook_supported
                    && !r.hook_installed
                    && !CLOSED_SOURCE_IDE_AGENTS.contains(&r.agent_id.as_str())
                    && HookInstallTarget::from_agent_id(&r.agent_id).is_some()
            })
            .map(|r| r.agent_id.clone())
            .collect()
    }

    pub fn is_local_only_agent(agent_id: &str) -> bool {
        endpoint_spec_for(agent_id).is_some_and(|s| s.class == EndpointClass::LocalOnly)
    }
}

pub fn display_label_for_agent_id(agent_id: &str) -> &str {
    let bn = tpm_core::presentation::brand::brand_display_name(agent_id);
    if !bn.is_empty() {
        return bn;
    }
    all_catalog_entries()
        .find(|e| e.agent_id == agent_id)
        .map(|e| e.label)
        .unwrap_or(agent_id)
}

pub fn spec_confirm_batch_l1_hooks(targets: &[String]) -> ConfirmDialogSpec {
    let labels: Vec<&str> = targets
        .iter()
        .map(|id| display_label_for_agent_id(id))
        .collect();
    ConfirmDialogSpec {
        title: format!("安装 {} 个 L1 Hook？", targets.len()),
        body: format!(
            "将为以下已检测 Agent 原子写入状态 Hook（自动备份 .bak 并支持失败回滚，不修改模型端点）：\n{}",
            labels.join("、")
        ),
        warning: false,
    }
}

/// Testable Step 1 confirmation + atomic L1 Hook install via `tpm-core::runtime::agent_ops`.
pub fn confirm_and_install_l1_hooks_with<F>(
    st: &mut SettingsState,
    data_dir: Option<&Path>,
    home_override: Option<&Path>,
    confirm: F,
) -> bool
where
    F: FnOnce(&ConfirmDialogSpec) -> bool,
{
    let targets = st.agents_r12b.pending_hook_install_targets();
    if targets.is_empty() {
        st.status_feedback = Some(("没有待安装的 L1 Hook。".to_string(), false));
        return false;
    }
    let Some(dir) = data_dir else {
        st.status_feedback = Some(("当前为只读/无数据目录模式，未执行写入。".to_string(), true));
        return false;
    };
    let spec = spec_confirm_batch_l1_hooks(&targets);
    if !confirm(&spec) {
        st.status_feedback = Some(("已取消 L1 Hook 安装。".to_string(), false));
        return false;
    }
    let req = AgentOnboardRequest {
        enable_agent_ids: targets.clone(),
        install_hook_agent_ids: targets,
        confirmed_hook_install: true,
        exe_path: None,
        home_override: home_override.map(Path::to_path_buf),
    };
    let outcome = run_apply_agent_onboard(dir, &req);
    if !outcome.detected_hookup_clis.is_empty() {
        st.agents_r12b.detected_hookup_clis = outcome.detected_hookup_clis.clone();
    }
    if outcome.ok {
        for id in &outcome.enabled_agents {
            st.enabled_agents.insert(id.clone());
            st.agent_probe_cache.insert(
                id.clone(),
                AgentProbeEntry {
                    detected: true,
                    channel: "Hook".to_string(),
                },
            );
            if id == "claude_code" {
                st.claude_hook_installed = true;
            }
            if let Some(snap) = st.agents_r12b.scan_snapshot.as_mut() {
                if let Some(rec) = snap.agents.iter_mut().find(|r| &r.agent_id == id) {
                    rec.hook_installed = true;
                    rec.detected_channel = "Hook".to_string();
                }
            }
        }
        let installed_n = outcome
            .hook_report
            .as_ref()
            .map_or(outcome.enabled_agents.len(), |r| r.installed_agents.len());
        st.status_feedback = Some((format!("已原子安装 {installed_n} 个 L1 Hook。"), false));
        true
    } else {
        let fallback = "安装 L1 Hook 失败，已执行回滚。".to_string();
        let msg = match outcome.error_zh {
            Some(raw)
                if !raw.contains("D-40")
                    && !raw.contains('_')
                    && !raw.contains("os error")
                    && !raw.contains("Access is denied")
                    && !raw.contains("PermissionDenied") =>
            {
                raw
            }
            Some(raw) => {
                crate::logging::log_warn(
                    "agents_r12b",
                    &format!("sanitized agent onboard error_zh: {raw}"),
                );
                fallback
            }
            None => fallback,
        };
        st.status_feedback = Some((msg, true));
        false
    }
}

pub fn confirm_and_install_l1_hooks(
    st: &mut SettingsState,
    data_dir: Option<&Path>,
    owner: Hwnd,
) -> bool {
    confirm_and_install_l1_hooks_with(st, data_dir, None, |spec| confirm_modal(owner, spec))
}

/// Step 2 bridge: pre-select detected CLIs (intersected with `BATCH_CLI_ORDER`) and prepare
/// jump to `MainTab::Hookup`. Strictly zero provider endpoint writes (`D-39`).
pub fn bring_detected_clis_to_hookup(st: &mut SettingsState, home_override: Option<&Path>) -> bool {
    let detected: Vec<&'static str> = BATCH_CLI_ORDER
        .iter()
        .copied()
        .filter(|id| st.agents_r12b.detected_hookup_clis.iter().any(|d| d == id))
        .collect();
    if detected.is_empty() {
        return false;
    }
    st.refresh_batch_cli_probes(home_override);
    st.hookup_batch.selected_clis.clear();
    for &id in &detected {
        st.hookup_batch.selected_clis.insert(id.to_string());
    }
    st.hookup_batch.selection_initialized = true;
    st.hookup_cli = detected[0].to_string();
    let msg = if st.hookup_batch.zcode_running && detected.contains(&"zcode") {
        format!(
            "已从 Agent 监控带入 {} 个已装 CLI；检测到 ZCode 正在运行，写入前请先退出 ZCode。",
            detected.len()
        )
    } else {
        format!("已从 Agent 监控带入 {} 个已装 CLI。", detected.len())
    };
    st.hookup_feedback = Some((msg, false));
    true
}

/// Manual update action: strictly copies official update command or opens/copies Release URL.
/// Never performs silent auto-upgrade.
pub fn handle_agent_update_action(st: &mut SettingsState, agent_id: &str, owner: Hwnd) -> bool {
    let (cmd_opt, url_opt) = match st.agents_r12b.update_result_for(agent_id) {
        Some(res) => (res.update_command.clone(), res.release_url.clone()),
        None => match endpoint_spec_for(agent_id) {
            Some(spec) => (
                spec.update_command.map(ToString::to_string),
                spec.release_url.map(ToString::to_string),
            ),
            None => (None, None),
        },
    };
    if let Some(cmd) = cmd_opt.filter(|s| !s.trim().is_empty()) {
        let _ = set_clipboard_text(owner, &cmd);
        st.status_feedback = Some((format!("已复制更新命令：{cmd}"), false));
        return true;
    }
    if let Some(url) = url_opt.filter(|s| s.starts_with("https://")) {
        let _ = set_clipboard_text(owner, &url);
        let opened = open_https_url(owner, &url);
        let msg = if opened {
            format!("已打开并复制 Release 链接：{url}")
        } else {
            format!("已复制 Release 链接：{url}")
        };
        st.status_feedback = Some((msg, false));
        return true;
    }
    st.status_feedback = Some((
        "该应用暂无可用更新命令或公开 Release 链接。".to_string(),
        false,
    ));
    false
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AgentsBadgeKind {
    AmberUpdate,
    Neutral,
    HonestFailure,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AgentsBadgeColors {
    pub fg_hex: &'static str,
    pub bg_hex: &'static str,
    pub border_hex: Option<&'static str>,
}

/// Exact §2.3 `contrast.mjs` 13/13 verified color pairs (HC adds `1px` border).
pub fn agents_badge_colors(
    kind: AgentsBadgeKind,
    is_dark: bool,
    palette_id: crate::state_dashboard::PaletteId,
) -> AgentsBadgeColors {
    use crate::state_dashboard::PaletteId;
    let is_hc = palette_id == PaletteId::Hc;
    let is_warm = palette_id == PaletteId::Warm;
    let border_hex = is_hc.then_some(if is_dark { "#8E94A4" } else { "#5E626E" });
    match (kind, is_dark, is_hc, is_warm) {
        (AgentsBadgeKind::AmberUpdate, false, true, _) => AgentsBadgeColors {
            fg_hex: "#783500",
            bg_hex: "#FEF1DC",
            border_hex,
        },
        (AgentsBadgeKind::AmberUpdate, true, true, _) => AgentsBadgeColors {
            fg_hex: "#FFE08A",
            bg_hex: "#3A2910",
            border_hex,
        },
        (AgentsBadgeKind::AmberUpdate, false, false, true) => AgentsBadgeColors {
            fg_hex: "#8F4200",
            bg_hex: "#FBF0DF",
            border_hex: None,
        },
        (AgentsBadgeKind::AmberUpdate, false, false, false) => AgentsBadgeColors {
            fg_hex: "#9A4600",
            bg_hex: "#FEF3E2",
            border_hex: None,
        },
        (AgentsBadgeKind::AmberUpdate, true, false, _) => AgentsBadgeColors {
            fg_hex: "#FFC46B",
            bg_hex: "#382A18",
            border_hex: None,
        },
        (AgentsBadgeKind::Neutral, false, true, _) => AgentsBadgeColors {
            fg_hex: "#11141B",
            bg_hex: "#EDEEF3",
            border_hex,
        },
        (AgentsBadgeKind::Neutral, true, true, _) => AgentsBadgeColors {
            fg_hex: "#ECF0F7",
            bg_hex: "#15161B",
            border_hex,
        },
        (AgentsBadgeKind::Neutral, false, false, _) => AgentsBadgeColors {
            fg_hex: "#334155",
            bg_hex: "#EAEEF5",
            border_hex: None,
        },
        (AgentsBadgeKind::Neutral, true, false, _) => AgentsBadgeColors {
            fg_hex: "#DCE3EE",
            bg_hex: "#1A1D24",
            border_hex: None,
        },
        (AgentsBadgeKind::HonestFailure, false, true, _) => AgentsBadgeColors {
            fg_hex: "#931422",
            bg_hex: "#FDE8EA",
            border_hex,
        },
        (AgentsBadgeKind::HonestFailure, true, true, _) => AgentsBadgeColors {
            fg_hex: "#FFA8AF",
            bg_hex: "#3E1A1F",
            border_hex,
        },
        (AgentsBadgeKind::HonestFailure, false, false, _) => AgentsBadgeColors {
            fg_hex: "#B41F2D",
            bg_hex: "#FDECEC",
            border_hex: None,
        },
        (AgentsBadgeKind::HonestFailure, true, false, _) => AgentsBadgeColors {
            fg_hex: "#FF9AA2",
            bg_hex: "#3D2024",
            border_hex: None,
        },
    }
}

pub(super) fn format_cache_hint(checked_at_secs: Option<f64>, from_cache: bool) -> String {
    let Some(ts) = checked_at_secs else {
        return "缓存时间：无".to_string();
    };
    let label = chrono::DateTime::<chrono::Utc>::from_timestamp(ts.max(0.0) as i64, 0)
        .map(|dt| dt.format("%Y-%m-%d %H:%M UTC").to_string())
        .unwrap_or_else(|| "未知".to_string());
    if from_cache {
        format!("缓存时间：{label}（来自本地缓存）")
    } else {
        format!("检查时间：{label}")
    }
}

pub(super) fn resolve_status_badge(
    agent_id: &str,
    upd: Option<&AgentUpdateResult>,
) -> Option<(String, AgentsBadgeKind, Option<Vec<String>>, bool)> {
    if let Some(res) = upd {
        let cache_line = format_cache_hint(res.checked_at_secs, res.from_cache);
        return match res.status {
            UpdateCheckStatus::UpdateAvailable => {
                let ver = res.latest_version.as_deref().unwrap_or("");
                let lbl = if ver.is_empty() {
                    "有更新".to_string()
                } else {
                    format!("有更新 v{ver}")
                };
                let mut tip = vec!["发现新版本（点击复制更新命令或打开 Release）".to_string()];
                if let Some(cmd) = res.update_command.as_deref() {
                    tip.push(format!("命令：{cmd}"));
                } else if let Some(url) = res.release_url.as_deref() {
                    tip.push(format!("Release：{url}"));
                }
                tip.push(cache_line);
                Some((lbl, AgentsBadgeKind::AmberUpdate, Some(tip), true))
            }
            UpdateCheckStatus::UpToDate => Some((
                "已是最新".to_string(),
                AgentsBadgeKind::Neutral,
                Some(vec!["已向官方源核验".to_string(), cache_line]),
                false,
            )),
            UpdateCheckStatus::LatestOnly => {
                let ver = res.latest_version.as_deref().unwrap_or("");
                let lbl = if ver.is_empty() {
                    "已查最新".to_string()
                } else {
                    format!("最新 v{ver}")
                };
                Some((lbl, AgentsBadgeKind::Neutral, Some(vec![cache_line]), false))
            }
            UpdateCheckStatus::LocalOnly => Some((
                "仅本地".to_string(),
                AgentsBadgeKind::Neutral,
                Some(vec!["闭源桌面应用，零联网更新检查".to_string()]),
                false,
            )),
            UpdateCheckStatus::Deferred => Some((
                "暂缓".to_string(),
                AgentsBadgeKind::Neutral,
                Some(vec!["公开更新源待核实，暂不联网请求".to_string()]),
                false,
            )),
            UpdateCheckStatus::Offline => {
                let reason = res.error_reason.as_deref().unwrap_or("网络不可达或超时");
                Some((
                    "离线".to_string(),
                    AgentsBadgeKind::HonestFailure,
                    Some(vec![format!("原因：{reason}"), cache_line]),
                    false,
                ))
            }
            UpdateCheckStatus::CheckFailed => {
                let reason = res.error_reason.as_deref().unwrap_or("远端返回异常响应");
                Some((
                    "检查失败".to_string(),
                    AgentsBadgeKind::HonestFailure,
                    Some(vec![format!("原因：{reason}"), cache_line]),
                    false,
                ))
            }
        };
    }
    if AgentsR12bUiState::is_local_only_agent(agent_id) {
        return Some((
            "仅本地".to_string(),
            AgentsBadgeKind::Neutral,
            Some(vec!["闭源桌面应用，仅本地状态监控".to_string()]),
            false,
        ));
    }
    None
}

pub(super) fn format_version_label(raw: Option<&str>) -> String {
    match raw.map(str::trim).filter(|s| !s.is_empty()) {
        Some(v) if v.starts_with('v') || v.starts_with('V') => v.to_string(),
        Some(v) => format!("v{v}"),
        None => "—".to_string(),
    }
}
