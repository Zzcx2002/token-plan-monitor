#![forbid(unsafe_code)]

//! Wave R10D isolated mock snapshot scenes (`115 -> 118`):
//! - `island/island_r10d_subagent_naming_elapsed/dark/100pct`
//! - `main/overview_r10d_subagent_naming_subwrap/{dark,light}/100pct`
//!
//! Zero real tokens, credentials, emails, or OS usernames. Fixed `tick_delta_secs == 0`.

use std::sync::Arc;

use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot_with_opts, MainSnapshotParams, SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{AgentPhase, AgentRowView, ViewState};
use crate::state_m3::{AgentGroupView, M3ViewData, MainTab};
use crate::state_m3_fixture::fixture_m3_view_data;
use crate::surfaces::snapshot_hooks::render_island_snapshot;
use crate::ui_snapshot_scenes::SnapshotScene;

#[allow(clippy::too_many_arguments)]
fn mk_row(
    title: &str,
    brand_id: &str,
    phase: AgentPhase,
    status_text: &str,
    is_subagent: bool,
    is_last_child: bool,
    elapsed_label: &str,
    elapsed_base_secs: Option<u64>,
    subagent_count: usize,
    subagent_kind: &str,
    is_orca: bool,
    is_bot: bool,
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
        is_bot,
        source: source.to_string(),
        workspace: None,
        remote_host: None,
    }
}

fn build_r10d_agent_state(base: &ViewState, is_dark: bool) -> ViewState {
    let mut st = base.clone();
    st.theme_pref = if is_dark { "dark" } else { "light" }.to_string();
    st.accounts.clear();
    st.metered.enabled = false;
    st.agent_enabled = true;
    st.agent_show_island = true;
    st.agent_island_show_idle = true;

    let parent = mk_row(
        "Claude Code · bonnethead",
        "claude_code",
        AgentPhase::Waiting,
        "等待子任务",
        false,
        false,
        "",
        None,
        5,
        "",
        true,
        false,
        "orca_session",
    );
    let sub_named = mk_row(
        "Codex · Track1Worker",
        "codex",
        AgentPhase::Running,
        "思考中",
        true,
        false,
        "00:42",
        Some(42),
        0,
        "执行",
        true,
        false,
        "orca_session",
    );
    let sub_review = mk_row(
        "Claude",
        "claude_code",
        AgentPhase::WaitingApproval,
        "等待审批 · Bash",
        true,
        false,
        "00:18",
        Some(18),
        0,
        "审查",
        false,
        false,
        "hook",
    );
    let sub_dup1 = mk_row(
        "Claude · #1",
        "claude_code",
        AgentPhase::Running,
        "执行 rg",
        true,
        false,
        "01:05",
        Some(65),
        0,
        "探索",
        false,
        false,
        "hook",
    );
    let sub_dup2 = mk_row(
        "Claude · #2",
        "claude_code",
        AgentPhase::Running,
        "执行 cargo test",
        true,
        false,
        "1h05",
        Some(3900),
        0,
        "探索",
        false,
        false,
        "hook",
    );
    let sub_done = mk_row(
        "Antigravity · elephantfish",
        "antigravity",
        AgentPhase::Completed,
        "已完成",
        true,
        true,
        "",
        None,
        0,
        "调研",
        true,
        false,
        "orca_session",
    );
    let orphan_bot = mk_row(
        "Codex · walrus",
        "codex",
        AgentPhase::Running,
        "核验快照",
        true,
        true,
        "02:14",
        Some(134),
        0,
        "验证",
        true,
        true,
        "orca_session",
    );

    let g0_key = "orca:claude_code:bonnethead".to_string();
    let g1_key = "orphan:orca:codex:walrus:0".to_string();
    let mut island_rows = Vec::with_capacity(7);
    let mut island_keys = Vec::with_capacity(7);
    island_rows.push(parent.clone());
    island_keys.push(g0_key.clone());
    for s in [&sub_named, &sub_review, &sub_dup1, &sub_dup2, &sub_done] {
        island_rows.push((*s).clone());
        island_keys.push(g0_key.clone());
    }
    island_rows.push(orphan_bot.clone());
    island_keys.push(g1_key.clone());

    let mut m3: M3ViewData = (*fixture_m3_view_data()).clone();
    m3.agent_summary_text = "1 个子代理待审批".to_string();
    m3.agent_summary_tone = "warning".to_string();
    m3.island_group_keys = island_keys;
    m3.agent_groups = vec![
        AgentGroupView {
            id: g0_key,
            parent,
            collapsed_phase: AgentPhase::WaitingApproval,
            raw_status: "等待子任务".to_string(),
            waiting_for_subagents: true,
            subagents: vec![sub_named, sub_review, sub_dup1, sub_dup2, sub_done],
            is_orphan: false,
        },
        AgentGroupView {
            id: g1_key,
            parent: orphan_bot.clone(),
            collapsed_phase: AgentPhase::Running,
            raw_status: "核验快照".to_string(),
            waiting_for_subagents: false,
            subagents: vec![orphan_bot],
            is_orphan: true,
        },
    ];
    st.agents = island_rows;
    st.agent_overflow = 0;
    st.m3 = Some(Arc::new(m3));
    st
}

pub(crate) fn push_r10d_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // 1: Dynamic Island expanded 392dp (Dark, active parent/subs + named/snake/dup/orphan/completed `—`/Bot).
    let isl_base = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/island_r10d_subagent_naming_elapsed/dark/100pct".to_string(),
        surface: "island",
        variant: "island_r10d_subagent_naming_elapsed",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let st = build_r10d_agent_state(&isl_base, true);
            render_island_snapshot(&st, renderer, true, true, false, 100)
        }),
    });

    // 2-3: Main Window Overview narrow `sub_wrap` (`content_w = 380dp < 400dp`, Dark + Light).
    for (is_dark, base, theme) in [(true, dark_base, "dark"), (false, light_base, "light")] {
        out.push(SnapshotScene {
            id: format!("main/overview_r10d_subagent_naming_subwrap/{theme}/100pct"),
            surface: "main",
            variant: "overview_r10d_subagent_naming_subwrap",
            theme,
            dpi_pct: 100,
            render: Box::new(move |renderer| {
                let st = build_r10d_agent_state(&base, is_dark);
                let mut ov = OverviewTabState {
                    overview_mode: 0,
                    ..OverviewTabState::default()
                };
                if let Some(m3) = st.m3.as_ref() {
                    for g in &m3.agent_groups {
                        ov.expanded_subagents.insert(g.id.clone());
                    }
                }
                let ts = TokensTabState::default();
                let mut hs = HistoryTabState::default();
                let settings = SettingsState::default();
                // Compact collapsed rail (56dp) + 32dp outer pad => content_w == 380.0dp at w_dp == 468.0dp.
                let w_dp = 468.0;
                let h_dp = 700.0;
                let params = MainSnapshotParams {
                    state: &st,
                    tab: MainTab::Overview,
                    w_dp,
                    h_dp,
                    scroll_y: 0.0,
                    dpi_pct: 100,
                    overview: &ov,
                    tokens: &ts,
                    history: &mut hs,
                    settings: &settings,
                };
                let frame = render_main_window_snapshot_with_opts(
                    params,
                    SidebarSnapshotOpts {
                        user_collapsed: true,
                        ..SidebarSnapshotOpts::default()
                    },
                    renderer,
                )?;
                Ok((w_dp, h_dp, frame))
            }),
        });
    }
}
