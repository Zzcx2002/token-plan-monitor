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
        is_bot: false,
        source: source.to_string(),
        workspace: None,
        remote_host: None,
    }
}

pub(crate) fn waiting_only_agents() -> Vec<AgentRowView> {
    vec![agent_row(
        "发布检查 · 等待中",
        "claude_code",
        AgentPhase::Waiting,
        "等待中",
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
                        is_bot: false,
                        source: "orca_session".to_string(),
                        workspace: None,
                        remote_host: None,
                    },
                    collapsed_phase: AgentPhase::WaitingApproval,
                    raw_status: "等待子任务".to_string(),
                    waiting_for_subagents: true,
                    is_orphan: false,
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
                            subagent_kind: "执行".to_string(),
                            elapsed_base_secs: Some(48),
                            is_orca: true,
                            is_bot: false,
                            source: "orca_session".to_string(),
                            workspace: None,
                            remote_host: None,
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
                            subagent_kind: "探索".to_string(),
                            elapsed_base_secs: Some(65),
                            is_orca: true,
                            is_bot: false,
                            source: "orca_session".to_string(),
                            workspace: None,
                            remote_host: None,
                        },
                    ],
                },
                AgentGroupView {
                    id: "orca-full-1".to_string(),
                    parent: AgentRowView {
                        title: "OpenCode · bot-ws".to_string(),
                        brand_id: "opencode".to_string(),
                        phase: AgentPhase::WaitingApproval,
                        status_text: "等待审批 · 命令".to_string(),
                        is_subagent: false,
                        is_last_child: false,
                        elapsed_label: "03:05".to_string(),
                        subagent_count: 0,
                        subagent_kind: String::new(),
                        elapsed_base_secs: Some(185),
                        is_orca: false,
                        is_bot: false,
                        source: "hook".to_string(),
                        workspace: None,
                        remote_host: None,
                    },
                    collapsed_phase: AgentPhase::WaitingApproval,
                    raw_status: "等待审批 · 命令".to_string(),
                    waiting_for_subagents: false,
                    is_orphan: false,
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
                        is_bot: false,
                        source: "orca_session".to_string(),
                        workspace: None,
                        remote_host: None,
                    },
                    collapsed_phase: AgentPhase::Idle,
                    raw_status: "等待中".to_string(),
                    waiting_for_subagents: false,
                    is_orphan: false,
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

/// Scenes #35-#39 (Wave R4-C3 final UI visual contract matrix).
pub(crate) fn push_r4c3_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    use crate::state::{CardPlanMode, CardStyle, CardTabMode, PlanAccountView, WindowQuotaView};
    use crate::state_m3::{SparklineBucket, SparklineMode, TokenDims, TokenRange};
    use crate::surfaces::snapshot_hooks::{render_card_snapshot, render_hover_snapshot};

    let make_ag_account = |name: &str, brand_id: &str, tone: &str| PlanAccountView {
        id: format!("r4c3-{brand_id}"),
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        tone: tone.to_string(),
        windows: vec![
            WindowQuotaView {
                label: "5h 窗口".to_string(),
                used_percent: 62.0,
                tone: "normal".to_string(),
                risk: "ok".to_string(),
                threshold_percent: 15.0,
                reset_label: "2h14m".to_string(),
                ..Default::default()
            },
            WindowQuotaView {
                label: "本周窗口".to_string(),
                used_percent: 84.0,
                tone: "warning".to_string(),
                risk: "warn".to_string(),
                threshold_percent: 10.0,
                reset_label: "3d06h 后重置".to_string(),
                ..Default::default()
            },
            WindowQuotaView {
                label: "月度窗口".to_string(),
                used_percent: 45.0,
                tone: "normal".to_string(),
                risk: "ok".to_string(),
                threshold_percent: 10.0,
                reset_label: "12d".to_string(),
                ..Default::default()
            },
            WindowQuotaView {
                label: "备用额度".to_string(),
                used_percent: 18.0,
                tone: "normal".to_string(),
                risk: "ok".to_string(),
                threshold_percent: 10.0,
                reset_label: "重置 21d".to_string(),
                ..Default::default()
            },
        ],
        ..Default::default()
    };

    // #35: main__overview_rings_banner__dark__100pct.png
    let st35 = dark_base.clone();
    out.push(SnapshotScene {
        id: "main/overview_rings_banner/dark/100pct".to_string(),
        surface: "main",
        variant: "overview_rings_banner",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = st35;
            st.card_style = CardStyle::Ring;
            st.accounts = vec![make_ag_account(
                "Antigravity · Pro",
                "antigravity",
                "warning",
            )];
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

    // #36: main__tokens_87d_compound__light__100pct.png
    let st36 = light_base.clone();
    out.push(SnapshotScene {
        id: "main/tokens_87d_compound/light/100pct".to_string(),
        surface: "main",
        variant: "tokens_87d_compound",
        theme: "light",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = st36;
            let mut m3 = (*fixture_m3_view_data()).clone();
            let start = chrono::NaiveDate::from_ymd_opt(2026, 9, 28)
                .unwrap_or_else(|| chrono::Utc::now().date_naive());
            let keys = [
                "claude-opus-4-6",
                "gpt-5.3-codex",
                "deepseek-v4-pro",
                "qwen3.8-max",
            ];
            m3.token_stats.buckets = (0..87usize)
                .map(|i| {
                    let day = start + chrono::Duration::days(i as i64);
                    let base = 18_000 + (i as u64 * 11_300) % 72_000;
                    let dims = TokenDims {
                        input: base * 2 / 5,
                        cache_read: base * 3 / 10,
                        cache_write: 0,
                        pure_output: base * 3 / 20,
                        reasoning: base / 20,
                    };
                    let tot = dims.total();
                    let w0 = tot * 40 / 100;
                    let w1 = tot * 30 / 100;
                    let w2 = tot * 20 / 100;
                    let w3 = tot - w0 - w1 - w2;
                    SparklineBucket {
                        label: day.format("%Y-%m-%d").to_string(),
                        dims,
                        by_model: vec![
                            (keys[0].to_string(), w0),
                            (keys[1].to_string(), w1),
                            (keys[2].to_string(), w2),
                            (keys[3].to_string(), w3),
                        ],
                    }
                })
                .collect();
            st.m3 = Some(Arc::new(m3));
            let ov = OverviewTabState::default();
            let tk = TokensTabState {
                range: TokenRange::Days90,
                sparkline_mode: SparklineMode::Model,
                ..TokensTabState::default()
            };
            let mut ht = HistoryTabState::default();
            let cfg = SettingsState::default();
            let frame = render_main_window_snapshot(
                MainSnapshotParams {
                    state: &st,
                    tab: MainTab::Tokens,
                    w_dp: 540.0,
                    h_dp: 672.0,
                    dpi_pct: 100,
                    scroll_y: 0.0,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut ht,
                    settings: &cfg,
                },
                renderer,
            )?;
            Ok((540.0, 672.0, frame))
        }),
    });

    // #37: card__ring_antigravity__light__125pct.png (`< 360dp` -> max 2 rings + "+2 窗口")
    let st37 = light_base.clone();
    out.push(SnapshotScene {
        id: "card/ring_antigravity/light/125pct".to_string(),
        surface: "card",
        variant: "ring_antigravity",
        theme: "light",
        dpi_pct: 125,
        render: Box::new(move |renderer| {
            let mut st = st37;
            st.card_style = CardStyle::Ring;
            st.card_plan_mode = CardPlanMode::Single;
            st.card_tab_mode = CardTabMode::Plans;
            st.active_plan_index = 0;
            st.accounts = vec![make_ag_account("Antigravity", "antigravity", "normal")];
            let frame = render_card_snapshot(&st, renderer, 340.0, 192.0, 125)?;
            Ok((340.0, 192.0, frame))
        }),
    });

    // #38: card__stacked_antigravity__dark__125pct.png
    let st38 = dark_base;
    out.push(SnapshotScene {
        id: "card/stacked_antigravity/dark/125pct".to_string(),
        surface: "card",
        variant: "stacked_antigravity",
        theme: "dark",
        dpi_pct: 125,
        render: Box::new(move |renderer| {
            let mut st = st38;
            st.card_style = CardStyle::Bar;
            st.card_plan_mode = CardPlanMode::Stacked;
            st.card_tab_mode = CardTabMode::Plans;
            st.accounts = vec![
                make_ag_account("Antigravity", "antigravity", "normal"),
                make_ag_account("OpenClaw", "openclaw", "warning"),
                make_ag_account("OpenCode", "opencode", "normal"),
                make_ag_account("OpenAI 兼容", "openai_compatible", "normal"),
            ];
            st.agents = vec![
                agent_row(
                    "Antigravity",
                    "antigravity",
                    AgentPhase::Running,
                    "执行中",
                    false,
                    false,
                    "42s",
                    0,
                    "",
                    Some(42),
                    true,
                    "orca_session",
                ),
                agent_row(
                    "OpenClaw",
                    "openclaw",
                    AgentPhase::Running,
                    "执行中",
                    false,
                    false,
                    "1m",
                    0,
                    "",
                    Some(60),
                    false,
                    "session_log",
                ),
                agent_row(
                    "OpenCode",
                    "opencode",
                    AgentPhase::Waiting,
                    "等待中",
                    false,
                    false,
                    "2m",
                    0,
                    "",
                    Some(120),
                    false,
                    "hook",
                ),
                agent_row(
                    "Codex",
                    "codex",
                    AgentPhase::WaitingApproval,
                    "等待审批",
                    false,
                    false,
                    "15s",
                    0,
                    "",
                    Some(15),
                    true,
                    "orca_session",
                ),
            ];
            let frame = render_card_snapshot(&st, renderer, 384.0, 248.0, 125)?;
            Ok((384.0, 248.0, frame))
        }),
    });

    // #39: hover_preview__antigravity__light__125pct.png
    let st39 = light_base;
    out.push(SnapshotScene {
        id: "hover_preview/antigravity/light/125pct".to_string(),
        surface: "hover_preview",
        variant: "antigravity",
        theme: "light",
        dpi_pct: 125,
        render: Box::new(move |renderer| {
            let mut st = st39;
            st.accounts = vec![
                make_ag_account("Antigravity", "antigravity", "normal"),
                make_ag_account("OpenAI 兼容", "openai_compatible", "normal"),
                make_ag_account("小米 MiMo", "xiaomi_mimo", "warning"),
            ];
            render_hover_snapshot(&st, renderer, 125)
        }),
    });
}
