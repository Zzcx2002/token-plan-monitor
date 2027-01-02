#![forbid(unsafe_code)]

//! Offline fixture `ViewState` builders for unit tests and `--m2-telemetry` / `--m3-telemetry`.
//! Extracted from `state.rs` so `state.rs` stays well below 600 LOC.

use std::sync::Arc;

use rust_decimal::Decimal;

use crate::state::{
    AgentPhase, AgentRowView, CardMeteredMode, CardPlanMode, CardStyle, CardTabMode,
    MeteredAccountView, MeteredSummaryView, PlanAccountView, ViewState, WindowQuotaView,
};

/// Offline fixture `ViewState` for `--m2-telemetry` (zero network/WinCred/`%LOCALAPPDATA%`).
pub fn fixture_view_state(system_is_dark: bool, waiting_only: bool) -> Arc<ViewState> {
    let agents = if waiting_only {
        vec![AgentRowView {
            title: "Claude Code".to_string(),
            brand_id: "claude_code".to_string(),
            phase: AgentPhase::Waiting,
            status_text: "等待子任务".to_string(),
            is_subagent: false,
            is_last_child: false,
            elapsed_label: "42s".to_string(),
            subagent_count: 0,
            subagent_kind: String::new(),
            elapsed_base_secs: Some(42),
            is_orca: false,
            is_bot: false,
            source: "session_log".to_string(),
            workspace: None,
            remote_host: None,
        }]
    } else {
        vec![
            AgentRowView {
                title: "Claude Code".to_string(),
                brand_id: "claude_code".to_string(),
                phase: AgentPhase::Running,
                status_text: "编辑 rust/crates/tpm-win".to_string(),
                is_subagent: false,
                is_last_child: false,
                elapsed_label: "1m18s".to_string(),
                subagent_count: 2,
                subagent_kind: String::new(),
                elapsed_base_secs: Some(78),
                is_orca: false,
                is_bot: false,
                source: "hook".to_string(),
                workspace: None,
                remote_host: None,
            },
            AgentRowView {
                title: "Codex Reviewer".to_string(),
                brand_id: "codex".to_string(),
                phase: AgentPhase::Waiting,
                status_text: "等待输入".to_string(),
                is_subagent: true,
                is_last_child: false,
                elapsed_label: "24s".to_string(),
                subagent_count: 0,
                subagent_kind: "Explore".to_string(),
                elapsed_base_secs: Some(24),
                is_orca: false,
                is_bot: false,
                source: "orca_session".to_string(),
                workspace: None,
                remote_host: None,
            },
            AgentRowView {
                title: "OpenClaw".to_string(),
                brand_id: "openclaw".to_string(),
                phase: AgentPhase::WaitingApproval,
                status_text: "等待审批".to_string(),
                is_subagent: true,
                is_last_child: true,
                elapsed_label: "9s".to_string(),
                subagent_count: 0,
                subagent_kind: "Plan".to_string(),
                elapsed_base_secs: Some(9),
                is_orca: false,
                is_bot: false,
                source: "hook".to_string(),
                workspace: None,
                remote_host: None,
            },
            AgentRowView {
                title: "Antigravity".to_string(),
                brand_id: "antigravity".to_string(),
                phase: AgentPhase::Completed,
                status_text: "已完成".to_string(),
                is_subagent: false,
                is_last_child: false,
                elapsed_label: "3m".to_string(),
                subagent_count: 0,
                subagent_kind: String::new(),
                elapsed_base_secs: Some(180),
                is_orca: false,
                is_bot: false,
                source: "session_log".to_string(),
                workspace: None,
                remote_host: None,
            },
        ]
    };

    Arc::new(ViewState {
        accounts: vec![
            PlanAccountView {
                id: "fixture-claude".to_string(),
                name: "Claude Pro".to_string(),
                brand_id: "claude".to_string(),
                tone: "ok".to_string(),
                windows: vec![
                    WindowQuotaView {
                        label: "5h".to_string(),
                        used_percent: 28.0,
                        tone: "ok".to_string(),
                        risk: String::new(),
                        threshold_percent: 10.0,
                        reset_label: "2h14m".to_string(),
                        ..Default::default()
                    },
                    WindowQuotaView {
                        label: "7d".to_string(),
                        used_percent: 61.0,
                        tone: "ok".to_string(),
                        risk: String::new(),
                        threshold_percent: 10.0,
                        reset_label: "3d05h".to_string(),
                        ..Default::default()
                    },
                ],
                ..Default::default()
            },
            PlanAccountView {
                id: "fixture-kimi".to_string(),
                name: "Kimi Coding".to_string(),
                brand_id: "kimi".to_string(),
                tone: "warning".to_string(),
                windows: vec![WindowQuotaView {
                    label: "5h".to_string(),
                    used_percent: 82.0,
                    tone: "warning".to_string(),
                    risk: String::new(),
                    threshold_percent: 10.0,
                    reset_label: "48m".to_string(),
                    ..Default::default()
                }],
                ..Default::default()
            },
        ],
        active_plan_index: 0,
        metered: MeteredSummaryView {
            enabled: true,
            today_cost: Decimal::from_i128_with_scale(485, 2),
            month_cost: Decimal::from_i128_with_scale(4210, 2),
            currency_symbol: "¥".to_string(),
            currency_code: "CNY".to_string(),
            usd_to_cny_rate: None,
            is_estimated: false,
            today_tokens: 1_284_600,
            today_dims: crate::state_m3::TokenDims {
                input: 312_000,
                cache_read: 742_600,
                cache_write: 46_000,
                pure_output: 138_000,
                reasoning: 46_000,
            },
            live_tok_s: 46.8,
            accounts: vec![
                MeteredAccountView {
                    name: "DeepSeek".to_string(),
                    brand_id: "deepseek".to_string(),
                    today_cost: Decimal::from_i128_with_scale(295, 2),
                    today_tokens: 820_400,
                    live_tok_s: 31.2,
                    balance: Some(Decimal::from_i128_with_scale(1850, 2)),
                    balance_alert: false,
                    points_balance: None,
                    is_estimated: false,
                },
                MeteredAccountView {
                    name: "Bailian".to_string(),
                    brand_id: "bailian".to_string(),
                    today_cost: Decimal::from_i128_with_scale(190, 2),
                    today_tokens: 464_200,
                    live_tok_s: 15.6,
                    balance: Some(Decimal::from_i128_with_scale(650, 2)),
                    balance_alert: true,
                    points_balance: Some(Decimal::from(1200)),
                    is_estimated: true,
                },
            ],
        },
        agents,
        agent_overflow: if waiting_only { 0 } else { 2 },
        updated_label: "刚刚".to_string(),
        is_refreshing: false,
        theme_pref: if system_is_dark { "dark" } else { "light" }.to_string(),
        system_is_dark,
        card_style: CardStyle::Bar,
        card_plan_mode: CardPlanMode::Single,
        card_metered_mode: CardMeteredMode::Stacked,
        card_tab_mode: CardTabMode::Plans,
        top_most: true,
        agent_enabled: true,
        agent_show_island: true,
        agent_show_on_card: true,
        agent_island_show_idle: false,
        m3: None,
    })
}

/// Offline M3-A fixture `ViewState` for `--m3-telemetry` (zero network/WinCred/`%LOCALAPPDATA%`).
pub fn fixture_m3_view_state(system_is_dark: bool) -> Arc<ViewState> {
    let mut base = (*fixture_view_state(system_is_dark, false)).clone();
    base.m3 = Some(crate::state_m3_fixture::fixture_m3_view_data());
    Arc::new(base)
}
