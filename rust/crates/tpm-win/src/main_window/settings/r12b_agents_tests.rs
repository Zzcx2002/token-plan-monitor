#![forbid(unsafe_code)]

//! Wave R12B Stage 3 functional unit tests (always run under default `cargo test -p tpm-win`):
//! - `Settings -> Agents` 1-col Installed card (`row_h = 36dp`), `IDC_HAND` hover/press,
//!   13/13 badge colors, honest `离线`/`检查失败` (never `"已是最新"`), `仅本地`
//! - Step 1 confirmed atomic L1 Hook install + unconfirmed refusal via `agent_ops`
//! - Step 2 `"一键带入 9-CLI 接入 (N)"` pre-selection + `SettingsEffect::OpenHookup`
//! - Manual update action copies command without silent upgrade
//! - Main Window remote pill non-clipping under narrow widths + `远程主机：<host>` tooltip

use std::path::PathBuf;
use std::sync::Arc;

use tiny_skia::Pixmap;
use tpm_core::agent::install_scan::{InstallScanSnapshot, InstallTrack, InstalledAgentRecord};
use tpm_core::agent::version_check::{
    AgentUpdateCheckReport, AgentUpdateResult, UpdateCheckStatus,
};
use tpm_core::presentation::resolve_palette;

use crate::main_window::anim::supports_hover_press;
use crate::main_window::controls::HitAction;
use crate::main_window::overview_agents::render_agent_panel;
use crate::main_window::settings::agents_r12b_state::{
    bring_detected_clis_to_hookup, confirm_and_install_l1_hooks_with, handle_agent_update_action,
};
use crate::main_window::settings::dispatch::{dispatch_settings_hit, SettingsEffect};
use crate::main_window::settings::page_agents::render_agents_page;
use crate::main_window::settings::page_agents_installed::{
    agents_badge_colors, AgentsBadgeKind, INSTALLED_ROW_H_DP,
};
use crate::main_window::settings::SettingsState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::palette_presets::PaletteFrameGuard;
use crate::state::{AgentPhase, AgentRowView};
use crate::state_dashboard::PaletteId;
use crate::state_m3::AgentGroupView;

fn mk_rec(
    agent_id: &str,
    label: &str,
    channel: &str,
    version: Option<&str>,
    hook_supported: bool,
    hook_installed: bool,
    hookup_cli_id: Option<&str>,
) -> InstalledAgentRecord {
    InstalledAgentRecord {
        agent_id: agent_id.to_string(),
        display_name: label.to_string(),
        installed: true,
        running: false,
        detected_channel: channel.to_string(),
        primary_track: InstallTrack::Cli,
        version: version.map(ToString::to_string),
        version_source: version.map(|_| "fixture".to_string()),
        cli_version: version.map(ToString::to_string),
        desktop_version: None,
        binary_path: Some(PathBuf::from(format!("C:\\fake\\{agent_id}.exe"))),
        hook_installed,
        hook_supported,
        hookup_cli_id: hookup_cli_id.map(ToString::to_string),
    }
}

fn fixture_installed_settings() -> SettingsState {
    let mut st = SettingsState::default();
    st.agents_r12b.apply_scan_snapshot(InstallScanSnapshot {
        agents: vec![
            mk_rec(
                "claude_code",
                "Claude Code",
                "Hook",
                Some("2.1.12"),
                true,
                false,
                Some("claude"),
            ),
            mk_rec(
                "codex",
                "Codex",
                "JSONL",
                Some("0.42.0"),
                false,
                false,
                Some("codex"),
            ),
            mk_rec(
                "dsh",
                "DeepSeek Harness",
                "JSON",
                Some("0.3.1"),
                false,
                false,
                None,
            ),
            mk_rec(
                "copilot_cli",
                "GitHub Copilot CLI",
                "JSONL",
                Some("1.0.5"),
                true,
                false,
                None,
            ),
            mk_rec("cline", "Cline", "目录", Some("3.14.0"), false, false, None),
            mk_rec(
                "roo_code",
                "Roo Code",
                "目录",
                Some("3.18.2"),
                false,
                false,
                None,
            ),
            mk_rec(
                "cursor",
                "Cursor",
                "进程",
                Some("1.2.4"),
                false,
                false,
                None,
            ),
        ],
        detected_hookup_clis: vec!["claude".to_string(), "codex".to_string()],
        spawn_count: 0,
        tier_a_us: 120,
        tier_b_us: 450,
        tier_c_us: 300,
    });
    st.agents_r12b.update_check_gen = 1;
    st.agents_r12b.apply_update_report(
        1,
        AgentUpdateCheckReport {
            checked_at_secs: 1_767_110_000.0,
            http_requests_sent: 6,
            results: vec![
                AgentUpdateResult {
                    agent_id: "claude_code".to_string(),
                    status: UpdateCheckStatus::UpdateAvailable,
                    installed_version: Some("2.1.12".to_string()),
                    latest_version: Some("2.1.18".to_string()),
                    update_command: Some("npm i -g @anthropic-ai/claude-code@latest".to_string()),
                    release_url: Some(
                        "https://www.npmjs.com/package/@anthropic-ai/claude-code".to_string(),
                    ),
                    from_cache: false,
                    http_status: Some(200),
                    error_reason: None,
                    checked_at_secs: Some(1_767_110_000.0),
                },
                AgentUpdateResult {
                    agent_id: "codex".to_string(),
                    status: UpdateCheckStatus::Offline,
                    installed_version: Some("0.42.0".to_string()),
                    latest_version: None,
                    update_command: None,
                    release_url: None,
                    from_cache: true,
                    http_status: None,
                    error_reason: Some("连接超时".to_string()),
                    checked_at_secs: Some(1_767_100_000.0),
                },
                AgentUpdateResult {
                    agent_id: "cline".to_string(),
                    status: UpdateCheckStatus::CheckFailed,
                    installed_version: Some("3.14.0".to_string()),
                    latest_version: None,
                    update_command: None,
                    release_url: Some("https://github.com/cline/cline/releases/latest".to_string()),
                    from_cache: false,
                    http_status: Some(503),
                    error_reason: Some("HTTP 503".to_string()),
                    checked_at_secs: Some(1_767_110_000.0),
                },
            ],
        },
    );
    st
}

#[test]
fn settings_r12b_1col_card_badges_min_font_and_idc_hand() -> Result<(), String> {
    assert_eq!(INSTALLED_ROW_H_DP, 36.0);
    // Exact §2.3 badge hexes across all 13 combinations.
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::AmberUpdate, false, PaletteId::Blue).fg_hex,
        "#9A4600"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::AmberUpdate, false, PaletteId::Warm).fg_hex,
        "#8F4200"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::AmberUpdate, true, PaletteId::Blue).fg_hex,
        "#FFC46B"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::AmberUpdate, false, PaletteId::Hc).fg_hex,
        "#783500"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::AmberUpdate, true, PaletteId::Hc).fg_hex,
        "#FFE08A"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::Neutral, false, PaletteId::Blue).bg_hex,
        "#EAEEF5"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::Neutral, true, PaletteId::Blue).bg_hex,
        "#1A1D24"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::Neutral, false, PaletteId::Hc).bg_hex,
        "#EDEEF3"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::Neutral, true, PaletteId::Hc).bg_hex,
        "#15161B"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::HonestFailure, false, PaletteId::Blue).fg_hex,
        "#B41F2D"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::HonestFailure, true, PaletteId::Blue).fg_hex,
        "#FF9AA2"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::HonestFailure, false, PaletteId::Hc).fg_hex,
        "#931422"
    );
    assert_eq!(
        agents_badge_colors(AgentsBadgeKind::HonestFailure, true, PaletteId::Hc).fg_hex,
        "#FFA8AF"
    );

    for act in [
        HitAction::SettingsProbeAgentsNow,
        HitAction::SettingsCheckAgentUpdates,
        HitAction::SettingsSaveAgents,
        HitAction::SettingsOnboardInstallHooks,
        HitAction::SettingsBringDetectedToHookup,
        HitAction::SettingsAgentUpdateAction("claude_code".to_string()),
    ] {
        assert!(
            supports_hover_press(&act),
            "expected IDC_HAND cursor for {act:?}"
        );
    }

    let st = fixture_installed_settings();
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let mut pm = Pixmap::new(640, 800).ok_or("pixmap")?;
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
    let _ = render_agents_page(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &mut edits,
        &st,
        &[],
        Some(BrandIconPool::global()),
        true,
        14.0,
        0.0,
        524.0,
        0.0,
        800.0,
        1.0,
        resolve_palette(true),
    );
    assert!(texts.iter().any(|t| t.text == "监控的 Agent (7 已装)"));
    assert!(texts.iter().any(|t| t.text == "扫描已装"));
    assert!(texts.iter().any(|t| t.text == "检查更新"));
    assert!(texts.iter().any(|t| t.text == "保存监控设置"));
    assert!(texts.iter().any(|t| t.text == "有更新 v2.1.18"));
    assert!(texts.iter().any(|t| t.text == "离线"));
    assert!(texts.iter().any(|t| t.text == "检查失败"));
    assert!(texts.iter().any(|t| t.text == "仅本地"));
    assert!(texts.iter().any(|t| t.text == "一键带入 9-CLI 接入 (2)"));
    assert!(
        !texts.iter().any(|t| t.text == "已是最新"),
        "must never fake UpToDate on offline/failure"
    );
    for t in &texts {
        assert!(t.font_dp >= 10.0, "font < 10dp: {} ({})", t.text, t.font_dp);
    }
    assert!(hits.iter().any(|h| {
        h.tooltip
            .as_ref()
            .is_some_and(|ls| ls.iter().any(|l| l.contains("连接超时")))
    }));
    assert!(hits.iter().any(|h| {
        h.tooltip
            .as_ref()
            .is_some_and(|ls| ls.iter().any(|l| l.contains("HTTP 503")))
    }));
    Ok(())
}

#[test]
fn settings_r12b_startup_has_zero_updates_step1_confirm_step2_hookup_and_copy() -> Result<(), String>
{
    let default_st = SettingsState::default();
    assert!(default_st.agents_r12b.update_report.is_none());
    assert!(!default_st.agents_r12b.update_check_in_flight);

    let dir = std::env::temp_dir().join(format!("tpm-r12b-ui-{}", uuid::Uuid::new_v4().simple()));
    let home = dir.join("home");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&home).map_err(|e| e.to_string())?;

    let mut st = fixture_installed_settings();
    // Unconfirmed Step 1 refuses to write any hook file.
    assert!(!confirm_and_install_l1_hooks_with(
        &mut st,
        Some(&dir),
        Some(&home),
        |_| false
    ));
    assert!(!home.join(".claude").join("settings.json").exists());

    // Confirmed Step 1 invokes `agent_ops` atomically and creates `.claude/settings.json`.
    assert!(confirm_and_install_l1_hooks_with(
        &mut st,
        Some(&dir),
        Some(&home),
        |_| true
    ));
    assert!(home.join(".claude").join("settings.json").exists());
    assert!(st.claude_hook_installed);

    // Step 2 pre-selects detected CLIs and routes to `MainTab::Hookup`.
    assert!(bring_detected_clis_to_hookup(&mut st, Some(&home)));
    assert!(st.hookup_batch.selected_clis.contains("claude"));
    assert!(st.hookup_batch.selected_clis.contains("codex"));
    assert_eq!(st.hookup_cli, "claude");
    let eff = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsBringDetectedToHookup,
        Some(&dir),
        std::ptr::null_mut(),
    );
    assert_eq!(eff, Some(SettingsEffect::OpenHookup));

    // Manual update action reports copy command (zero silent auto-upgrade).
    assert!(handle_agent_update_action(
        &mut st,
        "claude_code",
        std::ptr::null_mut()
    ));
    assert!(st
        .status_feedback
        .as_ref()
        .is_some_and(|(m, err)| !err && m.contains("npm i -g @anthropic-ai/claude-code@latest")));

    // Manual check button emits explicit async effect with installed version map.
    let chk_eff = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsCheckAgentUpdates,
        Some(&dir),
        std::ptr::null_mut(),
    );
    assert!(matches!(
        chk_eff,
        Some(SettingsEffect::CheckAgentUpdatesAsync {
            force_refresh: true,
            ..
        })
    ));

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn overview_remote_pill_never_clips_and_keeps_hover_tooltip() -> Result<(), String> {
    let mut remote_parent = AgentRowView {
        title: "一个非常长的跨机远程任务标题用于窄屏截断测试".to_string(),
        brand_id: "dsh".to_string(),
        phase: AgentPhase::Running,
        status_text: "执行中".to_string(),
        source: "orca_session".to_string(),
        is_orca: true,
        remote_host: Some("MacBook-Air".to_string()),
        ..AgentRowView::default()
    };
    remote_parent.elapsed_label = "42s".to_string();
    let groups = vec![AgentGroupView {
        id: "grp-remote".to_string(),
        parent: remote_parent,
        subagents: Vec::new(),
        collapsed_phase: AgentPhase::Running,
        raw_status: "执行中".to_string(),
        waiting_for_subagents: false,
        is_orphan: false,
    }];
    let base = crate::state_fixtures::fixture_view_state(true, false);
    let mut st = (*base).clone();
    st.m3 = Some(Arc::new(crate::state_m3::M3ViewData {
        agent_groups: groups,
        ..Default::default()
    }));
    let mut pm = Pixmap::new(640, 240).ok_or("pixmap")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let _ = render_agent_panel(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        &crate::main_window::tab_overview::OverviewTabState::default(),
        BrandIconPool::global(),
        16.0,
        0.0,
        520.0,
        0.0,
        240.0,
        1.0,
        resolve_palette(true),
    );
    assert!(
        texts.iter().any(|t| t.text == "远程"),
        "remote pill must never be clipped at narrow width"
    );
    assert!(hits.iter().any(|h| {
        h.tooltip
            .as_ref()
            .is_some_and(|ls| ls == &vec!["远程主机：MacBook-Air".to_string()])
    }));
    Ok(())
}
