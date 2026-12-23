#![forbid(unsafe_code)]

//! Extra Wave R4 snapshot scenes split from `ui_snapshot_scenes.rs` (`<= 600 LOC`).

use std::sync::Arc;

use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{render_main_window_snapshot, MainSnapshotParams};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{AgentPhase, AgentRowView, ViewState};
use crate::state_m3::{AgentGroupView, MainTab};
use crate::state_m3_fixture::fixture_m3_view_data;
use crate::ui_snapshot_scenes::SnapshotScene;

#[allow(clippy::too_many_arguments)]
pub(crate) fn agent_row(
    title: &str,
    brand_id: &str,
    phase: AgentPhase,
    status_text: &str,
    is_subagent: bool,
    is_last_child: bool,
    elapsed_label: &str,
    subagent_count: usize,
    subagent_kind: &str,
    elapsed_base_secs: Option<u64>,
    is_orca: bool,
    source: &str,
) -> AgentRowView {
    AgentRowView {
        title: title.to_string(),
        brand_id: brand_id.to_string(),
        phase,
        status_text: status_text.to_string(),
        is_subagent,
        is_last_child,
        elapsed_label: elapsed_label.to_string(),
        subagent_count,
        subagent_kind: subagent_kind.to_string(),
        elapsed_base_secs,
        is_orca,
        source: source.to_string(),
    }
}

pub(crate) fn waiting_only_agents() -> Vec<AgentRowView> {
    vec![agent_row(
        "release-check · 等待输入",
        "claude_code",
        AgentPhase::Waiting,
        "等待输入",
        false,
        false,
        "1m12s",
        0,
        "",
        Some(72),
        false,
        "hook",
    )]
}

pub(crate) fn openclaw_agents() -> Vec<AgentRowView> {
    vec![agent_row(
        "openclaw · 文档巡检",
        "openclaw",
        AgentPhase::Running,
        "执行中",
        false,
        false,
        "54s",
        0,
        "",
        Some(54),
        false,
        "session_log",
    )]
}

/// Scene #34 (Wave R4-B): full Orca agent tree with `agent_summary_pill`, `配置…`,
/// `"主"`/branch/Orca/source chips, cross-engine `12dp` icons, and `branch_rail`.
pub(crate) fn push_overview_agents_orca_full(out: &mut Vec<SnapshotScene>, base_state: ViewState) {
    out.push(SnapshotScene {
        id: "main/overview_agents_orca_full/dark/100pct".to_string(),
        surface: "main",
        variant: "overview_agents_orca_full",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = base_state;
            let mut m3 = (*fixture_m3_view_data()).clone();
            m3.agent_summary_text = "1 主 · 1 子待审批".to_string();
            m3.agent_summary_tone = "warning".to_string();
            m3.agent_groups = vec![
                AgentGroupView {
                    id: "orca-full-0".to_string(),
                    parent: AgentRowView {
                        title: "Claude Code · elkhorn".to_string(),
                        brand_id: "claude_code".to_string(),
                        phase: AgentPhase::Waiting,
                        status_text: "等待子任务".to_string(),
                        is_subagent: false,
                        is_last_child: false,
                        elapsed_label: "02:14".to_string(),
                        subagent_count: 2,
                        subagent_kind: String::new(),
                        elapsed_base_secs: Some(134),
                        is_orca: true,
                        source: "orca_session".to_string(),
                    },
                    collapsed_phase: AgentPhase::WaitingApproval,
                    raw_status: "等待子任务".to_string(),
                    waiting_for_subagents: true,
                    subagents: vec![
                        AgentRowView {
                            title: "Codex".to_string(),
                            brand_id: "codex".to_string(),
                            phase: AgentPhase::WaitingApproval,
                            status_text: "等待审批".to_string(),
                            is_subagent: true,
                            is_last_child: false,
                            elapsed_label: "00:48".to_string(),
                            subagent_count: 0,
                            subagent_kind: "Worker".to_string(),
                            elapsed_base_secs: Some(48),
                            is_orca: true,
                            source: "orca_session".to_string(),
                        },
                        AgentRowView {
                            title: "Antigravity".to_string(),
                            brand_id: "antigravity".to_string(),
                            phase: AgentPhase::Running,
                            status_text: "执行中".to_string(),
                            is_subagent: true,
                            is_last_child: true,
                            elapsed_label: "01:05".to_string(),
                            subagent_count: 0,
                            subagent_kind: "Explore".to_string(),
                            elapsed_base_secs: Some(65),
                            is_orca: true,
                            source: "orca_session".to_string(),
                        },
                    ],
                },
                AgentGroupView {
                    id: "orca-full-1".to_string(),
                    parent: AgentRowView {
                        title: "OpenCode · bot-ws".to_string(),
                        brand_id: "opencode".to_string(),
                        phase: AgentPhase::WaitingApproval,
                        status_text: "等待审批 · Shell".to_string(),
                        is_subagent: false,
                        is_last_child: false,
                        elapsed_label: "03:05".to_string(),
                        subagent_count: 0,
                        subagent_kind: String::new(),
                        elapsed_base_secs: Some(185),
                        is_orca: false,
                        source: "hook".to_string(),
                    },
                    collapsed_phase: AgentPhase::WaitingApproval,
                    raw_status: "等待审批 · Shell".to_string(),
                    waiting_for_subagents: false,
                    subagents: Vec::new(),
                },
                AgentGroupView {
                    id: "orca-full-2".to_string(),
                    parent: AgentRowView {
                        title: "Gemini CLI · docs".to_string(),
                        brand_id: "gemini_cli".to_string(),
                        phase: AgentPhase::Idle,
                        status_text: "等待中".to_string(),
                        is_subagent: false,
                        is_last_child: false,
                        elapsed_label: String::new(),
                        subagent_count: 0,
                        subagent_kind: String::new(),
                        elapsed_base_secs: None,
                        is_orca: true,
                        source: "orca_session".to_string(),
                    },
                    collapsed_phase: AgentPhase::Idle,
                    raw_status: "等待中".to_string(),
                    waiting_for_subagents: false,
                    subagents: Vec::new(),
                },
            ];
            st.m3 = Some(Arc::new(m3));
            let ov = OverviewTabState {
                overview_mode: 1,
                ..OverviewTabState::default()
            };
            let tk = TokensTabState::default();
            let mut ht = HistoryTabState::default();
            let cfg = SettingsState::default();
            let frame = render_main_window_snapshot(
                MainSnapshotParams {
                    state: &st,
                    tab: MainTab::Overview,
                    w_dp: 760.0,
                    h_dp: 620.0,
                    dpi_pct: 100,
                    scroll_y: 380.0,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut ht,
                    settings: &cfg,
                },
                renderer,
            )?;
            Ok((760.0, 620.0, frame))
        }),
    });
}
