#![forbid(unsafe_code)]

//! Wave R7 11 new snapshot scenes (expanding baseline `56 -> 67`).

use std::sync::Arc;

use rust_decimal::Decimal;

use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{render_main_window_snapshot, MainSnapshotParams};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{AgentPhase, AgentRowView, CardPlanMode, CardStyle, CardTabMode, ViewState};
use crate::state_m3::{AgentGroupView, MainTab, MeteredModelRowView, TokenDims};
use crate::state_m3_fixture::fixture_m3_view_data;
use crate::surfaces::snapshot_hooks::{
    render_card_snapshot, render_hover_snapshot, render_island_snapshot,
    render_island_snapshot_delta,
};
use crate::ui_snapshot_scenes::SnapshotScene;

fn dec(val: i64, scale: u32) -> Decimal {
    Decimal::from_i128_with_scale(i128::from(val), scale)
}

fn bot_parent(title: &str, phase: AgentPhase, status: &str, elapsed: &str) -> AgentRowView {
    AgentRowView {
        title: title.to_string(),
        brand_id: "openclaw".to_string(),
        phase,
        status_text: status.to_string(),
        is_subagent: false,
        is_last_child: false,
        elapsed_label: elapsed.to_string(),
        subagent_count: 1,
        subagent_kind: String::new(),
        elapsed_base_secs: Some(92),
        is_orca: true,
        is_bot: true,
        source: "orca_session".to_string(),
        workspace: None,
        remote_host: None,
    }
}

fn helper_child(phase: AgentPhase, status: &str) -> AgentRowView {
    AgentRowView {
        title: "Codex".to_string(),
        brand_id: "codex".to_string(),
        phase,
        status_text: status.to_string(),
        is_subagent: true,
        is_last_child: true,
        elapsed_label: "00:34".to_string(),
        subagent_count: 0,
        subagent_kind: "执行".to_string(),
        elapsed_base_secs: Some(34),
        is_orca: true,
        is_bot: false,
        source: "orca_session".to_string(),
        workspace: None,
        remote_host: None,
    }
}

fn configure_r7_bot_state(st: &mut ViewState) {
    st.agent_island_show_idle = true;
    st.agents = vec![
        bot_parent(
            "Orca Bot · 值班巡检",
            AgentPhase::Running,
            "执行中",
            "1m32s",
        ),
        helper_child(AgentPhase::WaitingApproval, "等待审批"),
    ];
    st.agent_overflow = 0;
    st.metered.enabled = true;
    st.metered.today_tokens = 1_240_000;
    st.metered.today_dims = TokenDims {
        input: 420_000,
        cache_read: 640_000,
        cache_write: 60_000,
        pure_output: 100_000,
        reasoning: 20_000,
    };
    st.metered.live_tok_s = 0.0;
    let mut m3 = (*fixture_m3_view_data()).clone();
    m3.agent_summary_text = "1 Bot · 1 子待审批".to_string();
    m3.agent_summary_tone = "warning".to_string();
    m3.agent_groups = vec![
        AgentGroupView {
            id: "r7-bot-0".to_string(),
            parent: bot_parent(
                "Orca Bot · 值班巡检",
                AgentPhase::Running,
                "执行中",
                "01:32",
            ),
            collapsed_phase: AgentPhase::WaitingApproval,
            raw_status: "执行中".to_string(),
            waiting_for_subagents: true,
            is_orphan: false,
            subagents: vec![helper_child(AgentPhase::WaitingApproval, "等待审批")],
        },
        AgentGroupView {
            id: "r7-agent-1".to_string(),
            parent: AgentRowView {
                title: "Claude Code · 文档核验".to_string(),
                brand_id: "claude_code".to_string(),
                phase: AgentPhase::WaitingApproval,
                status_text: "等待审批 · 命令".to_string(),
                is_subagent: false,
                is_last_child: false,
                elapsed_label: "02:05".to_string(),
                subagent_count: 0,
                subagent_kind: String::new(),
                elapsed_base_secs: Some(125),
                is_orca: true,
                is_bot: false,
                source: "orca_session".to_string(),
                workspace: None,
                remote_host: None,
            },
            collapsed_phase: AgentPhase::WaitingApproval,
            raw_status: "等待审批 · 命令".to_string(),
            waiting_for_subagents: false,
            is_orphan: false,
            subagents: Vec::new(),
        },
    ];
    m3.metered_models = vec![
        MeteredModelRowView {
            model_key: "deepseek-v4-pro".to_string(),
            display_name: "DeepSeek V4 Pro".to_string(),
            brand_id: "deepseek".to_string(),
            cost: dec(412, 2),
            tokens: 680_000,
            share_pct: 55.0,
        },
        MeteredModelRowView {
            model_key: "claude-opus-4-6".to_string(),
            display_name: "Claude Opus 4.6".to_string(),
            brand_id: "claude_code".to_string(),
            cost: dec(298, 2),
            tokens: 560_000,
            share_pct: 45.0,
        },
    ];
    st.m3 = Some(Arc::new(m3));
}

/// Register the 11 Wave R7 scenes (`56 -> 67`).
pub(crate) fn push_r7_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // #57: island/r7_idle_zero/dark/100pct (132x28dp)
    let s57 = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/r7_idle_zero/dark/100pct".to_string(),
        surface: "island",
        variant: "r7_idle_zero",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = s57;
            st.agent_island_show_idle = true;
            st.agents.clear();
            st.agent_overflow = 0;
            st.metered.today_tokens = 0;
            st.metered.today_dims = TokenDims::default();
            render_island_snapshot(&st, renderer, false, false, false, 100)
        }),
    });

    // #58: island/r7_idle_today/dark/100pct (~176x28dp)
    let s58 = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/r7_idle_today/dark/100pct".to_string(),
        surface: "island",
        variant: "r7_idle_today",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = s58;
            st.agent_island_show_idle = true;
            st.agents.clear();
            st.agent_overflow = 0;
            st.metered.enabled = true;
            st.metered.today_tokens = 1_240_000;
            st.metered.today_dims = TokenDims {
                input: 420_000,
                cache_read: 640_000,
                cache_write: 60_000,
                pure_output: 100_000,
                reasoning: 20_000,
            };
            render_island_snapshot(&st, renderer, false, false, false, 100)
        }),
    });

    // #59: island/r7_bot_collapsed_delta/dark/100pct
    let s59 = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/r7_bot_collapsed_delta/dark/100pct".to_string(),
        surface: "island",
        variant: "r7_bot_collapsed_delta",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = s59;
            configure_r7_bot_state(&mut st);
            render_island_snapshot_delta(&st, renderer, false, false, false, 100, 12_400)
        }),
    });

    // #60: island/r7_bot_expanded_tokens/dark/100pct
    let s60 = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/r7_bot_expanded_tokens/dark/100pct".to_string(),
        surface: "island",
        variant: "r7_bot_expanded_tokens",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = s60;
            configure_r7_bot_state(&mut st);
            render_island_snapshot_delta(&st, renderer, true, true, false, 100, 8_600)
        }),
    });

    // #61: island/r7_bot_expanded_tokens/dark/125pct
    let s61 = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/r7_bot_expanded_tokens/dark/125pct".to_string(),
        surface: "island",
        variant: "r7_bot_expanded_tokens",
        theme: "dark",
        dpi_pct: 125,
        render: Box::new(move |renderer| {
            let mut st = s61;
            configure_r7_bot_state(&mut st);
            render_island_snapshot_delta(&st, renderer, true, true, false, 125, 8_600)
        }),
    });

    // #62 & #63: card/r7_bot_chip/{light,dark}/100pct
    for (base, is_dark) in [(light_base.clone(), false), (dark_base.clone(), true)] {
        let theme = if is_dark { "dark" } else { "light" };
        out.push(SnapshotScene {
            id: format!("card/r7_bot_chip/{theme}/100pct"),
            surface: "card",
            variant: "r7_bot_chip",
            theme,
            dpi_pct: 100,
            render: Box::new(move |renderer| {
                let mut st = base;
                configure_r7_bot_state(&mut st);
                st.card_style = CardStyle::Bar;
                st.card_plan_mode = CardPlanMode::Single;
                st.card_tab_mode = CardTabMode::Plans;
                st.agent_show_on_card = true;
                let frame = render_card_snapshot(&st, renderer, 384.0, 168.0, 100)?;
                Ok((384.0, 168.0, frame))
            }),
        });
    }

    // #64 & #65: main/r7_overview_bot_grouped/{light,dark}/100pct
    for (base, is_dark) in [(light_base.clone(), false), (dark_base.clone(), true)] {
        let theme = if is_dark { "dark" } else { "light" };
        out.push(SnapshotScene {
            id: format!("main/r7_overview_bot_grouped/{theme}/100pct"),
            surface: "main",
            variant: "r7_overview_bot_grouped",
            theme,
            dpi_pct: 100,
            render: Box::new(move |renderer| {
                let mut st = base;
                configure_r7_bot_state(&mut st);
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

    // #66 & #67: hover/r7_bot_zh/{dark,light}/100pct
    for (base, is_dark) in [(dark_base, true), (light_base, false)] {
        let theme = if is_dark { "dark" } else { "light" };
        out.push(SnapshotScene {
            id: format!("hover/r7_bot_zh/{theme}/100pct"),
            surface: "hover",
            variant: "r7_bot_zh",
            theme,
            dpi_pct: 100,
            render: Box::new(move |renderer| {
                let mut st = base;
                configure_r7_bot_state(&mut st);
                render_hover_snapshot(&st, renderer, 100)
            }),
        });
    }
}
