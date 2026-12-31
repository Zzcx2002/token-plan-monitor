#![forbid(unsafe_code)]

//! Wave R10E-1 isolated mock snapshot scenes (`118 -> 123`):
//! 1. `island/island_r10e_phase_anim_collapsed/dark/100pct`
//! 2. `island/island_r10e_phase_anim_expanded/dark/100pct`
//! 3. `main/overview_r10e_phase_anim/dark/100pct`
//! 4. `main/overview_r10e_phase_anim/light/100pct`
//! 5. `card/card_r10e_chip_wc/dark/100pct`
//!
//! Zero real tokens, credentials, emails, or OS usernames. Fixed snapshot phases (`0.25/0.22/0.45`).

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
use crate::surfaces::snapshot_hooks::{render_card_snapshot, render_island_snapshot};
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
        is_orca: false,
        is_bot: false,
        source: "hook".to_string(),
        workspace: None,
        remote_host: None,
    }
}

pub(crate) fn build_r10e_state(
    base: &ViewState,
    is_dark: bool,
    collapsed_approval_lead: bool,
) -> ViewState {
    let mut st = base.clone();
    st.theme_pref = if is_dark { "dark" } else { "light" }.to_string();
    st.accounts.clear();
    st.metered.enabled = false;
    st.agent_enabled = true;
    st.agent_show_island = true;
    st.agent_show_on_card = true;
    st.agent_island_show_idle = true;

    let p_run = mk_row(
        "Claude Code · alpha",
        "claude_code",
        AgentPhase::Running,
        "执行 cargo test",
        false,
        false,
        "01:12",
        Some(72),
        3,
        "",
    );
    let sub_wc = mk_row(
        "Codex · beta",
        "codex",
        AgentPhase::WaitingApproval,
        "等待审批 · 命令",
        true,
        false,
        "00:19",
        Some(19),
        0,
        "审查",
    );
    let sub_ra = mk_row(
        "Claude · #1",
        "claude_code",
        AgentPhase::Running,
        "编译模块",
        true,
        false,
        "00:48",
        Some(48),
        0,
        "执行",
    );
    let sub_err = mk_row(
        "Gemini · gamma",
        "gemini",
        AgentPhase::Error,
        "超时异常",
        true,
        true,
        "",
        None,
        0,
        "验证",
    );
    let p_wait = mk_row(
        "Codex · delta",
        "codex",
        AgentPhase::WaitingApproval,
        "等待审批 · Bash",
        false,
        false,
        "00:26",
        Some(26),
        0,
        "",
    );
    let p_err = mk_row(
        "OpenCode · eps",
        "opencode",
        AgentPhase::Error,
        "异常中断",
        false,
        false,
        "",
        None,
        0,
        "",
    );
    let p_done = mk_row(
        "Antigravity · zeta",
        "antigravity",
        AgentPhase::Completed,
        "已完成",
        false,
        true,
        "",
        None,
        0,
        "",
    );

    let g0 = "r10e:g0".to_string();
    let g1 = "r10e:g1".to_string();
    let g2 = "r10e:g2".to_string();
    let g3 = "r10e:g3".to_string();

    let mut m3: M3ViewData = (*fixture_m3_view_data()).clone();
    m3.agent_summary_text = "1 主 · 1 子待审批".to_string();
    m3.agent_summary_tone = "warning".to_string();
    if collapsed_approval_lead {
        st.agents = vec![p_wait.clone(), p_run.clone(), p_err.clone(), p_done.clone()];
        m3.island_group_keys = vec![g1.clone(), g0.clone(), g2.clone(), g3.clone()];
    } else {
        st.agents = vec![
            p_run.clone(),
            sub_wc.clone(),
            sub_ra.clone(),
            sub_err.clone(),
            p_wait.clone(),
            p_err.clone(),
            p_done.clone(),
        ];
        m3.island_group_keys = vec![
            g0.clone(),
            g0.clone(),
            g0.clone(),
            g0.clone(),
            g1.clone(),
            g2.clone(),
            g3.clone(),
        ];
    }
    m3.agent_groups = vec![
        AgentGroupView {
            id: g0,
            parent: p_run,
            collapsed_phase: AgentPhase::WaitingApproval,
            raw_status: "执行 cargo test".to_string(),
            waiting_for_subagents: false,
            subagents: vec![sub_wc, sub_ra, sub_err],
            is_orphan: false,
        },
        AgentGroupView {
            id: g1,
            parent: p_wait,
            collapsed_phase: AgentPhase::WaitingApproval,
            raw_status: "等待审批 · Bash".to_string(),
            waiting_for_subagents: false,
            subagents: Vec::new(),
            is_orphan: false,
        },
        AgentGroupView {
            id: g2,
            parent: p_err,
            collapsed_phase: AgentPhase::Error,
            raw_status: "异常中断".to_string(),
            waiting_for_subagents: false,
            subagents: Vec::new(),
            is_orphan: false,
        },
        AgentGroupView {
            id: g3,
            parent: p_done,
            collapsed_phase: AgentPhase::Completed,
            raw_status: "已完成".to_string(),
            waiting_for_subagents: false,
            subagents: Vec::new(),
            is_orphan: false,
        },
    ];
    st.agent_overflow = 0;
    st.m3 = Some(Arc::new(m3));
    st
}

pub(crate) fn push_r10e_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // 1: Island collapsed (Dark 100pct, lead W-A u_snap=0.22).
    let d1 = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/island_r10e_phase_anim_collapsed/dark/100pct".to_string(),
        surface: "island",
        variant: "island_r10e_phase_anim_collapsed",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let st = build_r10e_state(&d1, true, true);
            render_island_snapshot(&st, renderer, false, false, false, 100)
        }),
    });

    // 2: Island expanded (Dark 100pct, R-A / W-A + 3dp amber bar / Error / Completed).
    let d2 = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/island_r10e_phase_anim_expanded/dark/100pct".to_string(),
        surface: "island",
        variant: "island_r10e_phase_anim_expanded",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let st = build_r10e_state(&d2, true, false);
            render_island_snapshot(&st, renderer, true, true, false, 100)
        }),
    });

    // 3-4: Main Window Overview (Dark + Light 100pct, parent R-A/W-A/Error/Completed, child W-C 57.5dp).
    for (is_dark, base, theme) in [
        (true, dark_base.clone(), "dark"),
        (false, light_base, "light"),
    ] {
        out.push(SnapshotScene {
            id: format!("main/overview_r10e_phase_anim/{theme}/100pct"),
            surface: "main",
            variant: "overview_r10e_phase_anim",
            theme,
            dpi_pct: 100,
            render: Box::new(move |renderer| {
                let st = build_r10e_state(&base, is_dark, false);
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
                let (w_dp, h_dp) = (920.0, 640.0);
                let frame = render_main_window_snapshot_with_opts(
                    MainSnapshotParams {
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
                    },
                    SidebarSnapshotOpts::default(),
                    renderer,
                )?;
                Ok((w_dp, h_dp, frame))
            }),
        });
    }

    // 5: DesktopCard compact chip 8.0dp R-A / W-C / Error (Dark 100pct).
    out.push(SnapshotScene {
        id: "card/card_r10e_chip_wc/dark/100pct".to_string(),
        surface: "card",
        variant: "card_r10e_chip_wc",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = build_r10e_state(&dark_base, true, true);
            // Keep exactly 3 visible agents (W-C, R-A, ErrorCross) so none hide behind `+N` overflow.
            st.agents.truncate(3);
            if let Some(m3) = st.m3.as_mut() {
                let m3 = Arc::make_mut(m3);
                m3.island_group_keys.truncate(3);
                m3.agent_groups.retain(|g| g.id != "r10e:g3");
            }
            st.agent_overflow = 0;
            st.accounts = dark_base.accounts.clone();
            st.card_style = crate::state::CardStyle::Bar;
            st.card_plan_mode = crate::state::CardPlanMode::Single;
            st.card_tab_mode = crate::state::CardTabMode::Plans;
            let frame = render_card_snapshot(&st, renderer, 384.0, 168.0, 100)?;
            Ok((384.0, 168.0, frame))
        }),
    });
}
