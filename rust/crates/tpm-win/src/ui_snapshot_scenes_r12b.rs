#![forbid(unsafe_code)]

//! Wave R12B Diff-Only snapshot scene groups (§2.4, 11 new scenes across 5 groups).
//! Compiled strictly behind `#[cfg(feature = "ui-snapshot")]`. Zero real secrets.

use std::path::PathBuf;
use std::sync::Arc;

use tpm_core::agent::install_scan::{InstallScanSnapshot, InstallTrack, InstalledAgentRecord};
use tpm_core::agent::version_check::{
    AgentUpdateCheckReport, AgentUpdateResult, UpdateCheckStatus,
};

use crate::main_window::settings::AgentProbeEntry;
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot_with_opts, MainSnapshotParams, SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{AgentPhase, AgentRowView, CardPlanMode, CardStyle, ViewState};
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::state_m3::{AgentGroupView, MainTab};
use crate::surfaces::snapshot_hooks::{render_card_snapshot, render_island_snapshot};
use crate::ui_snapshot_scenes::SnapshotScene;
use crate::ui_snapshot_scenes_r11::r11_rich_state;

pub(crate) const R12B_REMOTE_HOST: &str = "MacBook-Air";
pub(crate) const R12B_REMOTE_TOOLTIP_MATCH: &str = "远程主机：MacBook-Air";
pub(crate) const R12B_OVERVIEW_SCROLL_Y: f32 = 304.0;
pub(crate) const R12B_SETTINGS_SCROLL_Y: f32 = 128.0;

fn mk_scan_rec(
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
        binary_path: Some(PathBuf::from(format!("C:\\demo\\{agent_id}.exe"))),
        hook_installed,
        hook_supported,
        hookup_cli_id: hookup_cli_id.map(ToString::to_string),
    }
}

pub(crate) fn r12b_settings_state(hc_mode: bool) -> SettingsState {
    let mut st = SettingsState {
        active_subtab: 3,
        prefers_reduced_motion: true,
        ..SettingsState::default()
    };
    let records = vec![
        mk_scan_rec(
            "claude_code",
            "Claude Code",
            "Hook",
            Some("2.1.12"),
            true,
            true,
            Some("claude"),
        ),
        mk_scan_rec(
            "codex",
            "Codex",
            "JSONL",
            Some("0.42.0"),
            false,
            false,
            Some("codex"),
        ),
        mk_scan_rec(
            "dsh",
            "DeepSeek Harness",
            "JSON",
            Some("0.3.1"),
            false,
            false,
            None,
        ),
        mk_scan_rec(
            "copilot_cli",
            "GitHub Copilot CLI",
            "JSONL",
            Some("1.0.5"),
            true,
            false,
            None,
        ),
        mk_scan_rec("cline", "Cline", "目录", Some("3.14.0"), false, false, None),
        mk_scan_rec(
            "roo_code",
            "Roo Code",
            "目录",
            Some("3.18.2"),
            false,
            false,
            None,
        ),
        mk_scan_rec(
            "kimi_code",
            "Kimi Code",
            "JSONL",
            Some("1.8.0"),
            false,
            false,
            Some("kimi_code"),
        ),
        mk_scan_rec(
            "cursor",
            "Cursor",
            "进程",
            Some("1.2.4"),
            false,
            false,
            None,
        ),
    ];
    for r in &records {
        st.enabled_agents.insert(r.agent_id.clone());
        st.agent_probe_cache.insert(
            r.agent_id.clone(),
            AgentProbeEntry {
                detected: true,
                channel: r.detected_channel.clone(),
            },
        );
    }
    st.claude_hook_installed = true;
    st.agents_r12b.apply_scan_snapshot(InstallScanSnapshot {
        agents: records,
        detected_hookup_clis: vec![
            "claude".to_string(),
            "codex".to_string(),
            "kimi_code".to_string(),
        ],
        spawn_count: 0,
        tier_a_us: 110,
        tier_b_us: 420,
        tier_c_us: 260,
    });
    st.agents_r12b.update_check_gen = 1;
    let mut results = vec![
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
            status: UpdateCheckStatus::UpToDate,
            installed_version: Some("0.42.0".to_string()),
            latest_version: Some("0.42.0".to_string()),
            update_command: Some("npm i -g @openai/codex@latest".to_string()),
            release_url: Some("https://www.npmjs.com/package/@openai/codex".to_string()),
            from_cache: true,
            http_status: Some(304),
            error_reason: None,
            checked_at_secs: Some(1_767_110_000.0),
        },
        AgentUpdateResult {
            agent_id: "copilot_cli".to_string(),
            status: UpdateCheckStatus::UpdateAvailable,
            installed_version: Some("1.0.5".to_string()),
            latest_version: Some("1.0.8".to_string()),
            update_command: Some("npm i -g @github/copilot@latest".to_string()),
            release_url: Some("https://www.npmjs.com/package/@github/copilot".to_string()),
            from_cache: false,
            http_status: Some(200),
            error_reason: None,
            checked_at_secs: Some(1_767_110_000.0),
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
            error_reason: Some("HTTP 503 服务繁忙".to_string()),
            checked_at_secs: Some(1_767_110_000.0),
        },
        AgentUpdateResult {
            agent_id: "roo_code".to_string(),
            status: if hc_mode {
                UpdateCheckStatus::Offline
            } else {
                UpdateCheckStatus::UpToDate
            },
            installed_version: Some("3.18.2".to_string()),
            latest_version: (!hc_mode).then(|| "3.18.2".to_string()),
            update_command: None,
            release_url: Some("https://github.com/RooCodeInc/Roo-Code/releases/latest".to_string()),
            from_cache: hc_mode,
            http_status: (!hc_mode).then_some(200),
            error_reason: hc_mode.then(|| "连接超时".to_string()),
            checked_at_secs: Some(1_767_100_000.0),
        },
        AgentUpdateResult {
            agent_id: "cursor".to_string(),
            status: UpdateCheckStatus::LocalOnly,
            installed_version: Some("1.2.4".to_string()),
            latest_version: None,
            update_command: None,
            release_url: None,
            from_cache: false,
            http_status: None,
            error_reason: None,
            checked_at_secs: None,
        },
    ];
    if hc_mode {
        results.push(AgentUpdateResult {
            agent_id: "kimi_code".to_string(),
            status: UpdateCheckStatus::Offline,
            installed_version: Some("1.8.0".to_string()),
            latest_version: None,
            update_command: Some("npm i -g @moonshot-ai/kimi-code@latest".to_string()),
            release_url: Some("https://www.npmjs.com/package/@moonshot-ai/kimi-code".to_string()),
            from_cache: true,
            http_status: None,
            error_reason: Some("离线（展示缓存）".to_string()),
            checked_at_secs: Some(1_767_090_000.0),
        });
    }
    st.agents_r12b.apply_update_report(
        1,
        AgentUpdateCheckReport {
            checked_at_secs: 1_767_110_000.0,
            http_requests_sent: 5,
            results,
        },
    );
    st
}

fn r12b_hookup_preselected_settings() -> SettingsState {
    let mut st = r12b_settings_state(false);
    let _ = crate::main_window::settings::agents_r12b_state::bring_detected_clis_to_hookup(
        &mut st, None,
    );
    st
}

#[allow(clippy::too_many_arguments)]
fn remote_row(
    brand_id: &str,
    title: &str,
    phase: AgentPhase,
    status_text: &str,
    is_sub: bool,
    kind: &str,
    base_secs: Option<u64>,
    is_last: bool,
    host: Option<&str>,
) -> AgentRowView {
    let elapsed_label = match base_secs {
        Some(s) if phase.is_pulsing() => {
            tpm_core::presentation::agent_labels::format_agent_elapsed_display(s)
        }
        _ => String::new(),
    };
    AgentRowView {
        title: title.to_string(),
        brand_id: brand_id.to_string(),
        phase,
        status_text: status_text.to_string(),
        is_subagent: is_sub,
        is_last_child: is_last,
        elapsed_label,
        subagent_count: 0,
        subagent_kind: kind.to_string(),
        elapsed_base_secs: base_secs,
        is_orca: host.is_some(),
        is_bot: false,
        source: if host.is_some() {
            "orca_session".to_string()
        } else {
            "hook".to_string()
        },
        workspace: None,
        remote_host: host.map(ToString::to_string),
    }
}

pub(crate) fn r12b_remote_state(base: &ViewState, is_dark: bool, palette: PaletteId) -> ViewState {
    let mut st = r11_rich_state(base, is_dark, palette, DashboardDensity::Bento);
    st.agent_enabled = true;
    st.agent_show_island = true;
    st.agent_show_on_card = true;

    let mut p1 = remote_row(
        "dsh",
        "DeepSeek Harness · 主仓",
        AgentPhase::Running,
        "执行中",
        false,
        "",
        Some(94),
        false,
        Some(R12B_REMOTE_HOST),
    );
    p1.subagent_count = 2;
    let c1 = remote_row(
        "copilot_cli",
        "GitHub Copilot CLI · 审查",
        AgentPhase::WaitingApproval,
        "等待审批 · PR",
        true,
        "审查",
        Some(31),
        false,
        Some(R12B_REMOTE_HOST),
    );
    let c2 = remote_row(
        "cline",
        "Cline · 单元测试",
        AgentPhase::Completed,
        "已完成",
        true,
        "实现",
        None,
        true,
        None,
    );
    let p2 = remote_row(
        "roo_code",
        "Roo Code · 重构",
        AgentPhase::Running,
        "执行中",
        false,
        "",
        Some(18),
        true,
        Some(R12B_REMOTE_HOST),
    );
    let groups = vec![
        AgentGroupView {
            id: "r12b-g1".to_string(),
            parent: p1.clone(),
            subagents: vec![c1.clone(), c2.clone()],
            collapsed_phase: AgentPhase::WaitingApproval,
            raw_status: "等待审批 · PR".to_string(),
            waiting_for_subagents: false,
            is_orphan: false,
        },
        AgentGroupView {
            id: "r12b-g2".to_string(),
            parent: p2.clone(),
            subagents: Vec::new(),
            collapsed_phase: AgentPhase::Running,
            raw_status: "执行中".to_string(),
            waiting_for_subagents: false,
            is_orphan: false,
        },
    ];
    let island_rows = vec![p1, c1, c2, p2];
    if let Some(m3) = st.m3.as_mut() {
        let m = Arc::make_mut(m3);
        m.agent_groups = groups;
        m.island_group_keys = vec![
            "r12b-g1".to_string(),
            "r12b-g1".to_string(),
            "r12b-g1".to_string(),
            "r12b-g2".to_string(),
        ];
    }
    st.agents = island_rows;
    st.agent_overflow = 0;
    st
}

#[allow(clippy::too_many_arguments)]
fn push_r12b_main<F>(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    state: ViewState,
    tab: MainTab,
    w_dp: f64,
    h_dp: f64,
    scroll_y: f32,
    opts: SidebarSnapshotOpts,
    make_settings: F,
) where
    F: Fn() -> SettingsState + 'static,
{
    let theme = if is_dark { "dark" } else { "light" };
    out.push(SnapshotScene {
        id: format!("main/{variant}/{theme}/100pct"),
        surface: "main",
        variant,
        theme,
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut ht = HistoryTabState::default();
            let ov = OverviewTabState {
                overview_mode: 1,
                ..OverviewTabState::default()
            };
            let settings = make_settings();
            let frame = render_main_window_snapshot_with_opts(
                MainSnapshotParams {
                    state: &state,
                    tab,
                    w_dp,
                    h_dp,
                    dpi_pct: 100,
                    scroll_y,
                    overview: &ov,
                    tokens: &TokensTabState::default(),
                    history: &mut ht,
                    settings: &settings,
                },
                opts.clone(),
                renderer,
            )?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

pub(crate) fn push_r12b_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // Group 1: settings_r12b_agents_installed_{light,dark} (920x640)
    for (is_dark, base) in [(false, light_base.clone()), (true, dark_base.clone())] {
        push_r12b_main(
            out,
            "settings_r12b_agents_installed",
            is_dark,
            r12b_remote_state(&base, is_dark, PaletteId::Blue),
            MainTab::Settings,
            920.0,
            640.0,
            R12B_SETTINGS_SCROLL_Y,
            SidebarSnapshotOpts::default(),
            || r12b_settings_state(false),
        );
    }

    // Group 2: settings_r12b_agents_narrow_640_dark (640x700) & settings_r12b_agents_hc_{light,dark} (920x640)
    push_r12b_main(
        out,
        "settings_r12b_agents_narrow_640",
        true,
        r12b_remote_state(&dark_base, true, PaletteId::Blue),
        MainTab::Settings,
        640.0,
        700.0,
        R12B_SETTINGS_SCROLL_Y,
        SidebarSnapshotOpts {
            user_collapsed: true,
            ..SidebarSnapshotOpts::default()
        },
        || r12b_settings_state(false),
    );
    for (is_dark, base) in [(false, light_base.clone()), (true, dark_base.clone())] {
        push_r12b_main(
            out,
            "settings_r12b_agents_hc",
            is_dark,
            r12b_remote_state(&base, is_dark, PaletteId::Hc),
            MainTab::Settings,
            920.0,
            640.0,
            R12B_SETTINGS_SCROLL_Y,
            SidebarSnapshotOpts::default(),
            || r12b_settings_state(true),
        );
    }

    // Group 3: overview_r12b_remote_agent_{light,dark} (920x640) with Pass-2 HoverTooltip `远程主机：MacBook-Air`
    for (is_dark, base) in [(false, light_base), (true, dark_base.clone())] {
        push_r12b_main(
            out,
            "overview_r12b_remote_agent",
            is_dark,
            r12b_remote_state(&base, is_dark, PaletteId::Blue),
            MainTab::Overview,
            920.0,
            640.0,
            R12B_OVERVIEW_SCROLL_Y,
            SidebarSnapshotOpts {
                user_collapsed: true,
                hover_tooltip_match: Some(R12B_REMOTE_TOOLTIP_MATCH.to_string()),
                ..SidebarSnapshotOpts::default()
            },
            SettingsState::default,
        );
    }

    // Group 4: island_r12b_{expanded,collapsed}_remote_dark
    let isl_exp_base = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/island_r12b_expanded_remote/dark/100pct".to_string(),
        surface: "island",
        variant: "island_r12b_expanded_remote",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let st = r12b_remote_state(&isl_exp_base, true, PaletteId::Blue);
            render_island_snapshot(&st, renderer, true, true, false, 100)
        }),
    });
    let isl_col_base = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/island_r12b_collapsed_remote/dark/100pct".to_string(),
        surface: "island",
        variant: "island_r12b_collapsed_remote",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = r12b_remote_state(&isl_col_base, true, PaletteId::Blue);
            st.agents.truncate(1);
            render_island_snapshot(&st, renderer, false, false, false, 100)
        }),
    });

    // Group 5: card_r12b_remote_and_new_agents_dark (3 equal-width chips) & hookup_r12b_preselected_from_agents_dark
    let card_base = dark_base.clone();
    out.push(SnapshotScene {
        id: "card/card_r12b_remote_and_new_agents/dark/100pct".to_string(),
        surface: "card",
        variant: "card_r12b_remote_and_new_agents",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = r12b_remote_state(&card_base, true, PaletteId::Blue);
            let p3 = remote_row(
                "copilot_cli",
                "Copilot · 审查",
                AgentPhase::Running,
                "执行中",
                false,
                "",
                Some(27),
                true,
                Some(R12B_REMOTE_HOST),
            );
            if let Some(m3) = st.m3.as_mut() {
                let m = Arc::make_mut(m3);
                m.agent_groups.push(AgentGroupView {
                    id: "r12b-g3".to_string(),
                    parent: p3.clone(),
                    subagents: Vec::new(),
                    collapsed_phase: AgentPhase::Running,
                    raw_status: "执行中".to_string(),
                    waiting_for_subagents: false,
                    is_orphan: false,
                });
                m.island_group_keys.push("r12b-g3".to_string());
            }
            st.agents.push(p3);
            st.card_style = CardStyle::Bar;
            st.card_plan_mode = CardPlanMode::Stacked;
            let frame = render_card_snapshot(&st, renderer, 384.0, 228.0, 100)?;
            Ok((384.0, 228.0, frame))
        }),
    });
    push_r12b_main(
        out,
        "hookup_r12b_preselected_from_agents",
        true,
        r12b_remote_state(&dark_base, true, PaletteId::Blue),
        MainTab::Hookup,
        920.0,
        640.0,
        0.0,
        SidebarSnapshotOpts::default(),
        r12b_hookup_preselected_settings,
    );
}
