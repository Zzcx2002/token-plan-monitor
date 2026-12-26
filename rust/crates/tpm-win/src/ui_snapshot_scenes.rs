#![forbid(unsafe_code)]

//! Synthetic non-secret UI snapshot scene matrix (`--features ui-snapshot`).
//! Zero real tokens, credentials, user emails, or local account data.

use std::collections::BTreeMap;

use rust_decimal::Decimal;
use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::schema::metered::MeteredAccountConfig;

use crate::main_window::settings::{SettingsState, EDIT_ACC_INTERVAL};
use crate::main_window::snapshot_hooks::{render_main_window_snapshot, MainSnapshotParams};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{
    AgentPhase, CardMeteredMode, CardPlanMode, CardStyle, CardTabMode, MeteredAccountView,
    MeteredSummaryView, PlanAccountView, ViewState, WindowQuotaView,
};
use crate::state_m3::MainTab;
use crate::state_m3_fixture::fixture_m3_view_data;
use crate::surfaces::snapshot_hooks::{
    render_card_snapshot, render_hover_snapshot, render_island_snapshot, render_menu_snapshot,
    RawSurfaceFrame,
};
use crate::surfaces::SharedRenderer;

#[path = "ui_snapshot_scenes_r5.rs"]
mod ui_snapshot_scenes_r5;
#[path = "ui_snapshot_scenes_r6.rs"]
mod ui_snapshot_scenes_r6;
#[path = "ui_snapshot_scenes_r7.rs"]
mod ui_snapshot_scenes_r7;
#[path = "ui_snapshot_scenes_r8.rs"]
mod ui_snapshot_scenes_r8;
#[path = "ui_snapshot_scenes_r9.rs"]
mod ui_snapshot_scenes_r9;

pub(crate) type SceneRenderFn =
    Box<dyn FnOnce(&SharedRenderer) -> Result<(f64, f64, RawSurfaceFrame), String>>;

pub(crate) struct SnapshotScene {
    pub id: String,
    pub surface: &'static str,
    pub variant: &'static str,
    pub theme: &'static str,
    pub dpi_pct: u32,
    pub render: SceneRenderFn,
}

fn dec(val: i64, scale: u32) -> Decimal {
    Decimal::from_i128_with_scale(i128::from(val), scale)
}

fn synthetic_state(is_dark: bool) -> ViewState {
    let accounts = vec![
        PlanAccountView {
            id: "demo-volc".to_string(),
            name: "火山方舟 · 示例".to_string(),
            brand_id: "volcengine".to_string(),
            tone: "warning".to_string(),
            windows: vec![
                WindowQuotaView {
                    label: "5h 窗口".to_string(),
                    used_percent: 64.5,
                    tone: "normal".to_string(),
                    risk: "ok".to_string(),
                    threshold_percent: 15.0,
                    reset_label: "2h14m".to_string(),
                },
                WindowQuotaView {
                    label: "本周窗口".to_string(),
                    used_percent: 82.0,
                    tone: "warning".to_string(),
                    risk: "warn".to_string(),
                    threshold_percent: 10.0,
                    reset_label: "3d06h".to_string(),
                },
            ],
            last_error: None,
            is_stale: false,
        },
        PlanAccountView {
            id: "demo-bailian".to_string(),
            name: "阿里云百炼 · 示例".to_string(),
            brand_id: "bailian".to_string(),
            tone: "normal".to_string(),
            windows: vec![WindowQuotaView {
                label: "月度窗口".to_string(),
                used_percent: 31.2,
                tone: "normal".to_string(),
                risk: "ok".to_string(),
                threshold_percent: 10.0,
                reset_label: "12d".to_string(),
            }],
            last_error: None,
            is_stale: false,
        },
        PlanAccountView {
            id: "demo-mimo".to_string(),
            name: "小米 MiMo · 示例".to_string(),
            brand_id: "xiaomi_mimo".to_string(),
            tone: "error".to_string(),
            windows: vec![WindowQuotaView {
                label: "5h 窗口".to_string(),
                used_percent: 93.4,
                tone: "error".to_string(),
                risk: "crit".to_string(),
                threshold_percent: 10.0,
                reset_label: "28m".to_string(),
            }],
            last_error: None,
            is_stale: false,
        },
    ];

    let metered = MeteredSummaryView {
        enabled: true,
        today_cost: dec(1245, 2),
        month_cost: dec(18690, 2),
        currency_symbol: "¥".to_string(),
        currency_code: "CNY".to_string(),
        usd_to_cny_rate: None,
        is_estimated: false,
        today_tokens: 482_600,
        today_dims: crate::state_m3::TokenDims::default(),
        live_tok_s: 68.4,
        accounts: vec![
            MeteredAccountView {
                name: "DeepSeek API".to_string(),
                brand_id: "deepseek".to_string(),
                today_cost: dec(740, 2),
                today_tokens: 298_000,
                live_tok_s: 42.1,
                balance: Some(dec(12850, 2)),
                balance_alert: false,
                points_balance: None,
                is_estimated: false,
            },
            MeteredAccountView {
                name: "OpenAI 兼容".to_string(),
                brand_id: "openai_compatible".to_string(),
                today_cost: dec(505, 2),
                today_tokens: 184_600,
                live_tok_s: 26.3,
                balance: Some(dec(820, 2)),
                balance_alert: true,
                points_balance: None,
                is_estimated: true,
            },
        ],
    };

    let agents = vec![
        crate::ui_snapshot_scenes_extra::agent_row(
            "监控项目 · 渲染审查",
            "claude_code",
            AgentPhase::Running,
            "执行中",
            false,
            false,
            "2m14s",
            2,
            "",
            Some(134),
            true,
            "orca_session",
        ),
        crate::ui_snapshot_scenes_extra::agent_row(
            "子任务 A · 快照导出",
            "codex",
            AgentPhase::Running,
            "执行中",
            true,
            false,
            "48s",
            0,
            "执行",
            Some(48),
            true,
            "orca_session",
        ),
        crate::ui_snapshot_scenes_extra::agent_row(
            "子任务 B · 发布门禁",
            "antigravity",
            AgentPhase::Waiting,
            "等待子任务",
            true,
            true,
            "19s",
            0,
            "探索",
            Some(19),
            false,
            "session_log",
        ),
        crate::ui_snapshot_scenes_extra::agent_row(
            "文档同步 · 待审批",
            "opencode",
            AgentPhase::WaitingApproval,
            "等待审批",
            false,
            false,
            "3m05s",
            0,
            "",
            Some(185),
            false,
            "hook",
        ),
    ];

    ViewState {
        accounts,
        active_plan_index: 0,
        metered,
        agents,
        agent_overflow: 2,
        updated_label: "刚刚".to_string(),
        is_refreshing: false,
        theme_pref: if is_dark { "dark" } else { "light" }.to_string(),
        system_is_dark: is_dark,
        card_style: CardStyle::Bar,
        card_plan_mode: CardPlanMode::Single,
        card_metered_mode: CardMeteredMode::Stacked,
        card_tab_mode: CardTabMode::Plans,
        top_most: true,
        agent_enabled: true,
        agent_show_island: true,
        agent_show_on_card: true,
        agent_island_show_idle: false,
        m3: Some(fixture_m3_view_data()),
    }
}

fn waiting_only_state(is_dark: bool) -> ViewState {
    let mut st = synthetic_state(is_dark);
    st.agents = crate::ui_snapshot_scenes_extra::waiting_only_agents();
    st.agent_overflow = 0;
    st
}

fn openclaw_state(is_dark: bool) -> ViewState {
    let mut st = synthetic_state(is_dark);
    st.agents = crate::ui_snapshot_scenes_extra::openclaw_agents();
    st.agent_overflow = 0;
    st
}

fn synthetic_settings(subtab: usize) -> SettingsState {
    SettingsState {
        active_subtab: subtab,
        prefers_reduced_motion: true,
        plan_accounts: vec![
            PlanAccountConfig {
                account_id: "demo-volc".to_string(),
                provider: "volcengine".to_string(),
                region: "cn-beijing".to_string(),
                label: "火山方舟 · 示例".to_string(),
                enabled: true,
                plan_scope: "all".to_string(),
                extra: BTreeMap::new(),
            },
            PlanAccountConfig {
                account_id: "demo-bailian".to_string(),
                provider: "bailian".to_string(),
                region: "cn-beijing".to_string(),
                label: "阿里云百炼 · 示例".to_string(),
                enabled: true,
                plan_scope: "all".to_string(),
                extra: BTreeMap::new(),
            },
        ],
        acc_remark: "示例套餐账号".to_string(),
        acc_key: "demo-placeholder-key-not-real".to_string(),
        acc_poll_interval: "60".to_string(),
        acc_alert_threshold: "15".to_string(),
        metered_accounts: vec![MeteredAccountConfig {
            account_id: "met-demo-ds".to_string(),
            provider: "deepseek".to_string(),
            label: "DeepSeek 示例".to_string(),
            enabled: true,
            region: "global".to_string(),
            base_url: "https://api.example.invalid/v1".to_string(),
            reuse_plan_credentials: false,
            currency: "CNY".to_string(),
            daily_budget: Some("50".to_string()),
            monthly_budget: Some("500".to_string()),
            balance_alert_threshold: Some("10".to_string()),
            spike_10m_threshold: Some("15".to_string()),
            proxy_inject_key: false,
            refresh_minutes: 5,
            allow_unauthenticated_passthrough: false,
            extra: BTreeMap::new(),
        }],
        met_edit_label: "DeepSeek 示例".to_string(),
        met_edit_base_url: "https://api.example.invalid/v1".to_string(),
        met_edit_key: "demo-metered-placeholder".to_string(),
        met_proxy_enabled: true,
        met_proxy_port: "8787".to_string(),
        hookup_model: "doubao-seed-code".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/plan".to_string(),
        hookup_status_badge: "已检测 · 未写入".to_string(),
        ..SettingsState::default()
    }
}

fn push_card_scene(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    dpi_pct: u32,
    w_dp: f64,
    h_dp: f64,
    configure: impl FnOnce(&mut ViewState) + 'static,
) {
    let theme = if is_dark { "dark" } else { "light" };
    out.push(SnapshotScene {
        id: format!("card/{variant}/{theme}/{dpi_pct}pct"),
        surface: "card",
        variant,
        theme,
        dpi_pct,
        render: Box::new(move |renderer| {
            let mut st = synthetic_state(is_dark);
            configure(&mut st);
            let frame = render_card_snapshot(&st, renderer, w_dp, h_dp, dpi_pct)?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

fn push_island_scene(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    expanded: bool,
    state_fn: impl FnOnce(bool) -> ViewState + 'static,
) {
    let theme = if is_dark { "dark" } else { "light" };
    out.push(SnapshotScene {
        id: format!("island/{variant}/{theme}/100pct"),
        surface: "island",
        variant,
        theme,
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let st = state_fn(is_dark);
            render_island_snapshot(&st, renderer, expanded, expanded, false, 100)
        }),
    });
}

fn push_main_scene(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    tab: MainTab,
    scroll_y: f32,
    settings_fn: impl FnOnce() -> SettingsState + 'static,
) {
    let theme = if is_dark { "dark" } else { "light" };
    let (w_dp, h_dp) = (760.0, 620.0);
    out.push(SnapshotScene {
        id: format!("main/{variant}/{theme}/100pct"),
        surface: "main",
        variant,
        theme,
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let st = synthetic_state(is_dark);
            let ov = OverviewTabState::default();
            let tk = TokensTabState::default();
            let mut ht = HistoryTabState::default();
            let cfg = settings_fn();
            let frame = render_main_window_snapshot(
                MainSnapshotParams {
                    state: &st,
                    tab,
                    w_dp,
                    h_dp,
                    dpi_pct: 100,
                    scroll_y,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut ht,
                    settings: &cfg,
                },
                renderer,
            )?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

/// Build the full 91-scene matrix spanning all 4 UI surface families.
pub(crate) fn build_snapshot_scenes() -> Vec<SnapshotScene> {
    let mut out = Vec::with_capacity(91);

    // 1. Desktop Card (10 scenes: 8 at 100% + 2 at 150% DPI incl. stretched card).
    for is_dark in [false, true] {
        push_card_scene(&mut out, "bar", is_dark, 100, 384.0, 168.0, |st| {
            st.card_style = CardStyle::Bar;
            st.card_plan_mode = CardPlanMode::Single;
            st.card_tab_mode = CardTabMode::Plans;
        });
        push_card_scene(&mut out, "ring", is_dark, 100, 384.0, 192.0, |st| {
            st.card_style = CardStyle::Ring;
            st.card_plan_mode = CardPlanMode::Single;
            st.card_tab_mode = CardTabMode::Plans;
        });
        push_card_scene(
            &mut out,
            "stacked_plans",
            is_dark,
            100,
            384.0,
            244.0,
            |st| {
                st.card_style = CardStyle::Bar;
                st.card_plan_mode = CardPlanMode::Stacked;
                st.card_tab_mode = CardTabMode::Plans;
            },
        );
        push_card_scene(
            &mut out,
            "stacked_metered",
            is_dark,
            100,
            384.0,
            144.0,
            |st| {
                st.card_tab_mode = CardTabMode::Metered;
                st.card_metered_mode = CardMeteredMode::Stacked;
            },
        );
    }
    push_card_scene(&mut out, "bar_stretched", true, 150, 520.0, 210.0, |st| {
        st.card_style = CardStyle::Bar;
        st.card_plan_mode = CardPlanMode::Single;
        st.card_tab_mode = CardTabMode::Plans;
    });
    push_card_scene(&mut out, "ring", false, 150, 384.0, 192.0, |st| {
        st.card_style = CardStyle::Ring;
        st.card_plan_mode = CardPlanMode::Single;
        st.card_tab_mode = CardTabMode::Plans;
    });

    // 2. Dynamic Island (8 scenes: collapsed, expanded w/ subagent indent, waiting, openclaw).
    for is_dark in [false, true] {
        push_island_scene(&mut out, "collapsed", is_dark, false, synthetic_state);
        push_island_scene(&mut out, "expanded", is_dark, true, synthetic_state);
        push_island_scene(&mut out, "waiting", is_dark, false, waiting_only_state);
        push_island_scene(&mut out, "openclaw", is_dark, false, openclaw_state);
    }

    // 3. Hover Preview + Fluent Tray Menu (4 scenes).
    for is_dark in [false, true] {
        let theme = if is_dark { "dark" } else { "light" };
        out.push(SnapshotScene {
            id: format!("hover_preview/default/{theme}/100pct"),
            surface: "hover_preview",
            variant: "default",
            theme,
            dpi_pct: 100,
            render: Box::new(move |renderer| {
                let st = synthetic_state(is_dark);
                render_hover_snapshot(&st, renderer, 100)
            }),
        });
        out.push(SnapshotScene {
            id: format!("tray_menu/default/{theme}/100pct"),
            surface: "tray_menu",
            variant: "default",
            theme,
            dpi_pct: 100,
            render: Box::new(move |renderer| {
                let st = synthetic_state(is_dark);
                render_menu_snapshot(&st, renderer, true, true, Some(0), 100)
            }),
        });
    }

    // 4. Main Window 4 Tabs + Settings 5 Subtabs (9 scenes).
    push_main_scene(
        &mut out,
        "overview",
        true,
        MainTab::Overview,
        0.0,
        SettingsState::default,
    );
    push_main_scene(
        &mut out,
        "tokens",
        false,
        MainTab::Tokens,
        0.0,
        SettingsState::default,
    );
    push_main_scene(
        &mut out,
        "history",
        true,
        MainTab::History,
        0.0,
        SettingsState::default,
    );
    push_main_scene(
        &mut out,
        "settings_account_collapsed",
        false,
        MainTab::Settings,
        0.0,
        || synthetic_settings(0),
    );
    push_main_scene(
        &mut out,
        "settings_account_err_expanded",
        true,
        MainTab::Settings,
        120.0,
        || {
            let mut cfg = synthetic_settings(0);
            cfg.acc_poll_interval = "3".to_string();
            cfg.raise_validation_error(EDIT_ACC_INTERVAL, "轮询间隔必须 >= 15 秒");
            cfg
        },
    );
    push_main_scene(
        &mut out,
        "settings_metered_midscroll",
        true,
        MainTab::Settings,
        140.0,
        || {
            let mut cfg = synthetic_settings(1);
            cfg.expanded_sections.insert("metered:pipeline".to_string());
            cfg.expanded_sections.insert("metered:budgets".to_string());
            cfg
        },
    );
    push_main_scene(
        &mut out,
        "settings_prefs",
        false,
        MainTab::Settings,
        0.0,
        || synthetic_settings(2),
    );
    push_main_scene(
        &mut out,
        "settings_agents",
        true,
        MainTab::Settings,
        0.0,
        || synthetic_settings(3),
    );
    push_main_scene(
        &mut out,
        "settings_hookup",
        false,
        MainTab::Hookup,
        0.0,
        || synthetic_settings(0),
    );

    push_main_scene(
        &mut out,
        "overview_agents",
        true,
        MainTab::Overview,
        360.0,
        SettingsState::default,
    );
    crate::ui_snapshot_scenes_extra::push_overview_agents_orca_full(
        &mut out,
        synthetic_state(true),
    );
    push_card_scene(&mut out, "ring_stale", true, 100, 384.0, 192.0, |st| {
        st.card_style = CardStyle::Ring;
        st.card_plan_mode = CardPlanMode::Single;
        if let Some(acc) = st.accounts.first_mut() {
            acc.is_stale = true;
        }
    });

    crate::ui_snapshot_scenes_extra::push_r4c3_scenes(
        &mut out,
        synthetic_state(true),
        synthetic_state(false),
    );
    ui_snapshot_scenes_r5::push_r5_scenes(&mut out, synthetic_state(true), synthetic_state(false));
    ui_snapshot_scenes_r6::push_r6_scenes(&mut out, synthetic_state(true), synthetic_state(false));
    ui_snapshot_scenes_r7::push_r7_scenes(&mut out, synthetic_state(true), synthetic_state(false));
    ui_snapshot_scenes_r8::push_r8_scenes(&mut out, synthetic_state(true), synthetic_state(false));
    ui_snapshot_scenes_r9::push_r9_scenes(&mut out, synthetic_state(true), synthetic_state(false));
    out
}
