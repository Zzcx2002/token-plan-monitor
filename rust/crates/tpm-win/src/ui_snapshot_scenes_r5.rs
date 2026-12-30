#![forbid(unsafe_code)]

//! Wave R5 5 new snapshot scenes (expanding baseline `39 -> 44`).

use std::sync::Arc;

use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{render_main_window_snapshot, MainSnapshotParams};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{AgentPhase, CardStyle, PlanAccountView, ViewState, WindowQuotaView};
use crate::state_m3::{MainTab, SparklineBucket, TokenDims, TokenRange};
use crate::state_m3_fixture::fixture_m3_view_data;
use crate::surfaces::snapshot_hooks::render_island_snapshot;
use crate::ui_snapshot_scenes::SnapshotScene;

/// Register the 5 new Wave R5 scenes:
/// - `island__approval_collapsed__dark__100pct`
/// - `island__idle_compact__light__100pct`
/// - `main__overview_bots_hidden__dark__100pct`
/// - `main__tokens_today_single__light__100pct`
/// - `main__overview_4rings_narrow__dark__125pct`
pub(crate) fn push_r5_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // #40: island__approval_collapsed__dark__100pct
    let st40 = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/approval_collapsed/dark/100pct".to_string(),
        surface: "island",
        variant: "approval_collapsed",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = st40;
            st.agents = vec![crate::ui_snapshot_scenes_extra::agent_row(
                "发布门禁 · 待审批",
                "claude_code",
                AgentPhase::WaitingApproval,
                "等待审批",
                false,
                false,
                "1m08s",
                0,
                "",
                Some(68),
                true,
                "hook",
            )];
            st.agent_overflow = 0;
            render_island_snapshot(&st, renderer, false, false, false, 100)
        }),
    });

    // #41: island__idle_compact__light__100pct
    let st41 = light_base.clone();
    out.push(SnapshotScene {
        id: "island/idle_compact/light/100pct".to_string(),
        surface: "island",
        variant: "idle_compact",
        theme: "light",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = st41;
            st.agent_island_show_idle = true;
            st.agents = vec![crate::ui_snapshot_scenes_extra::agent_row(
                "待机监控",
                "codex",
                AgentPhase::Idle,
                "等待中",
                false,
                false,
                "",
                0,
                "",
                None,
                false,
                "session_log",
            )];
            st.agent_overflow = 0;
            render_island_snapshot(&st, renderer, false, false, false, 100)
        }),
    });

    // #42: main__overview_bots_hidden__dark__100pct
    let st42 = dark_base.clone();
    out.push(SnapshotScene {
        id: "main/overview_bots_hidden/dark/100pct".to_string(),
        surface: "main",
        variant: "overview_bots_hidden",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = st42;
            let mut m3 = (*fixture_m3_view_data()).clone();
            m3.agent_groups.clear();
            m3.agent_summary_text = "空闲".to_string();
            m3.agent_summary_tone = "muted".to_string();
            st.m3 = Some(Arc::new(m3));
            st.agents.clear();
            let ov = OverviewTabState::default();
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
                    scroll_y: 0.0,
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

    // #43: main__tokens_today_single__light__100pct
    let st43 = light_base;
    out.push(SnapshotScene {
        id: "main/tokens_today_single/light/100pct".to_string(),
        surface: "main",
        variant: "tokens_today_single",
        theme: "light",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = st43;
            let mut m3 = (*fixture_m3_view_data()).clone();
            m3.token_stats.buckets = vec![SparklineBucket {
                label: "今日".to_string(),
                dims: TokenDims {
                    input: 42_000,
                    cache_read: 98_200,
                    cache_write: 0,
                    pure_output: 12_000,
                    reasoning: 5_000,
                },
                by_model: vec![("claude-opus-4-6".to_string(), 157_200)],
            }];
            st.m3 = Some(Arc::new(m3));
            let ov = OverviewTabState::default();
            let tk = TokensTabState {
                range: TokenRange::Today,
                ..TokensTabState::default()
            };
            let mut ht = HistoryTabState::default();
            let cfg = SettingsState::default();
            let frame = render_main_window_snapshot(
                MainSnapshotParams {
                    state: &st,
                    tab: MainTab::Tokens,
                    w_dp: 640.0,
                    h_dp: 620.0,
                    dpi_pct: 100,
                    scroll_y: 0.0,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut ht,
                    settings: &cfg,
                },
                renderer,
            )?;
            Ok((640.0, 620.0, frame))
        }),
    });

    // #44: main__overview_4rings_narrow__dark__125pct
    let st44 = dark_base;
    out.push(SnapshotScene {
        id: "main/overview_4rings_narrow/dark/125pct".to_string(),
        surface: "main",
        variant: "overview_4rings_narrow",
        theme: "dark",
        dpi_pct: 125,
        render: Box::new(move |renderer| {
            let mut st = st44;
            st.card_style = CardStyle::Ring;
            st.accounts = vec![PlanAccountView {
                id: "r5-4rings".to_string(),
                name: "Antigravity".to_string(),
                brand_id: "antigravity".to_string(),
                tone: "normal".to_string(),
                windows: vec![
                    WindowQuotaView {
                        label: "5h 窗口".to_string(),
                        used_percent: 38.0,
                        tone: "normal".to_string(),
                        risk: "ok".to_string(),
                        threshold_percent: 15.0,
                        reset_label: "3h12m".to_string(),
                        ..Default::default()
                    },
                    WindowQuotaView {
                        label: "本周窗口".to_string(),
                        used_percent: 62.0,
                        tone: "normal".to_string(),
                        risk: "ok".to_string(),
                        threshold_percent: 10.0,
                        reset_label: "2d08h".to_string(),
                        ..Default::default()
                    },
                    WindowQuotaView {
                        label: "月度窗口".to_string(),
                        used_percent: 81.0,
                        tone: "warning".to_string(),
                        risk: "warn".to_string(),
                        threshold_percent: 10.0,
                        reset_label: "11d".to_string(),
                        ..Default::default()
                    },
                    WindowQuotaView {
                        label: "备用额度".to_string(),
                        used_percent: 15.0,
                        tone: "normal".to_string(),
                        risk: "ok".to_string(),
                        threshold_percent: 10.0,
                        reset_label: "19d".to_string(),
                        ..Default::default()
                    },
                ],
                ..Default::default()
            }];
            let ov = OverviewTabState::default();
            let tk = TokensTabState::default();
            let mut ht = HistoryTabState::default();
            let cfg = SettingsState::default();
            let frame = render_main_window_snapshot(
                MainSnapshotParams {
                    state: &st,
                    tab: MainTab::Overview,
                    w_dp: 480.0,
                    h_dp: 560.0,
                    dpi_pct: 125,
                    scroll_y: 0.0,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut ht,
                    settings: &cfg,
                },
                renderer,
            )?;
            Ok((480.0, 560.0, frame))
        }),
    });
}
