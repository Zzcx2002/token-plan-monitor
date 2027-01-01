#![forbid(unsafe_code)]

//! Wave R10A 13 new overlay & island-menu UI snapshot scenes (`91 -> 104`).
//! Zero real tokens, credentials, user emails, or OS usernames.

use std::sync::Arc;

use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot_with_opts, MainSnapshotParams, SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{PlanAccountView, ViewState, WindowQuotaView};
use crate::state_m3::{HistoryMode, MainTab, TokenDims, TokenModelRow};
use crate::surfaces::snapshot_hooks::render_island_menu_snapshot;
use crate::ui_snapshot_scenes::SnapshotScene;

fn synthetic_five_accounts(base: &ViewState) -> Vec<PlanAccountView> {
    let mut accs = base.accounts.clone();
    let tmpl_win = accs
        .first()
        .and_then(|a| a.windows.first().cloned())
        .unwrap_or_else(|| WindowQuotaView {
            label: "5h 窗口".to_string(),
            used_percent: 28.0,
            reset_label: "3h 10m".to_string(),
            tone: "ok".to_string(),
            risk: String::new(),
            threshold_percent: 10.0,
            ..Default::default()
        });
    for (id, name, brand, used) in [
        ("demo-extra-1", "通义千问 · 示例", "qwen", 34.0),
        ("demo-extra-2", "智谱清言 · 示例", "glm", 52.0),
        ("demo-extra-3", "深度求索 · 示例", "deepseek", 18.0),
        ("demo-extra-4", "月之暗面 · 示例", "kimi", 61.0),
        ("demo-extra-5", "稀宇科技 · 示例", "minimax", 25.0),
    ] {
        if accs.len() >= 5 {
            break;
        }
        let mut w = tmpl_win.clone();
        w.used_percent = used;
        accs.push(PlanAccountView {
            id: id.to_string(),
            name: name.to_string(),
            brand_id: brand.to_string(),
            tone: "ok".to_string(),
            windows: vec![w],
            ..Default::default()
        });
    }
    accs
}

fn augment_twelve_models(state: &mut ViewState) {
    let Some(m3_arc) = state.m3.as_ref() else {
        return;
    };
    let mut m3 = (**m3_arc).clone();
    let fmt_model = tpm_core::presentation::brand::format_model_display_name;
    let base_ep = m3
        .token_stats
        .models
        .first()
        .map(|m| m.recent_epoch)
        .unwrap_or(0);
    let extras = [
        ("kimi-k2.5", "kimi", "proxy", "本地代理", 88_000u64),
        ("glm-5", "glm", "proxy", "本地代理", 76_000),
        ("minimax-m2.5", "minimax", "proxy", "本地代理", 64_000),
        (
            "doubao-seed-2-0-pro",
            "doubao",
            "official",
            "官方账单",
            58_000,
        ),
        (
            "gemini-3-pro",
            "gemini",
            "antigravity",
            "Antigravity",
            52_000,
        ),
        (
            "mimo-v2.6-pro",
            "xiaomi_mimo",
            "mimo_code",
            "MiMo Code",
            44_000,
        ),
        (
            "claude-sonnet-4-6",
            "claude",
            "claude_code",
            "Claude Code",
            38_000,
        ),
        ("gpt-5-codex", "codex", "codex", "Codex", 32_000),
    ];
    for (idx, (key, brand, src_id, src_lbl, input)) in extras.into_iter().enumerate() {
        if m3.token_stats.models.len() >= 12 {
            break;
        }
        m3.token_stats.models.push(TokenModelRow {
            model_key: key.to_string(),
            display_name: fmt_model(key),
            brand_id: brand.to_string(),
            source_id: src_id.to_string(),
            source_label: src_lbl.to_string(),
            requests: 10 + idx as u64,
            dims: TokenDims {
                input,
                cache_read: input / 2,
                cache_write: 0,
                pure_output: input / 4,
                reasoning: input / 8,
            },
            recent_epoch: base_ep.saturating_sub((idx as i64 + 1) * 10),
            active_live: false,
        });
    }
    state.m3 = Some(Arc::new(m3));
}

#[allow(clippy::too_many_arguments)]
fn push_main_r10a(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    base: ViewState,
    tab: MainTab,
    w_dp: f64,
    h_dp: f64,
    opts: SidebarSnapshotOpts,
    setup: impl FnOnce(&mut ViewState, &mut OverviewTabState, &mut TokensTabState, &mut HistoryTabState)
        + 'static,
) {
    let theme = if is_dark { "dark" } else { "light" };
    out.push(SnapshotScene {
        id: format!("main/{variant}/{theme}/100pct"),
        surface: "main",
        variant,
        theme,
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = base;
            let mut ov = OverviewTabState::default();
            let mut tk = TokensTabState::default();
            let mut ht = HistoryTabState::default();
            let cfg = SettingsState::default();
            setup(&mut st, &mut ov, &mut tk, &mut ht);
            let frame = render_main_window_snapshot_with_opts(
                MainSnapshotParams {
                    state: &st,
                    tab,
                    w_dp,
                    h_dp,
                    dpi_pct: 100,
                    scroll_y: 0.0,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut ht,
                    settings: &cfg,
                },
                opts,
                renderer,
            )?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

fn push_island_menu_r10a(out: &mut Vec<SnapshotScene>, is_dark: bool, base: ViewState) {
    let theme = if is_dark { "dark" } else { "light" };
    out.push(SnapshotScene {
        id: format!("island_menu/r10a_default/{theme}/100pct"),
        surface: "island_menu",
        variant: "r10a_default",
        theme,
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            render_island_menu_snapshot(&base, renderer, false, true, Some(1), 100)
        }),
    });
}

/// Register all 13 Wave R10A overlay & island-menu scenes (`91 -> 104`).
pub(crate) fn push_r10_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // 1-2: Overview Plan FluentSelect over dense Plan Card KPIs (5 accounts -> FluentSelect).
    for (is_dark, base) in [(true, dark_base.clone()), (false, light_base.clone())] {
        push_main_r10a(
            out,
            "r10a_dd_overview_plan",
            is_dark,
            base,
            MainTab::Overview,
            920.0,
            640.0,
            SidebarSnapshotOpts::default(),
            |st, ov, _, _| {
                st.accounts = synthetic_five_accounts(st);
                ov.plan_dropdown_open = true;
            },
        );
    }

    // 3-4: Overview "接入 Agent" popup over dense quota card bars.
    for (is_dark, base) in [(true, dark_base.clone()), (false, light_base.clone())] {
        push_main_r10a(
            out,
            "r10a_dd_overview_hookup",
            is_dark,
            base,
            MainTab::Overview,
            920.0,
            640.0,
            SidebarSnapshotOpts::default(),
            |st, ov, _, _| {
                if let Some(acc) = st.accounts.first_mut() {
                    acc.brand_id = "volcengine".to_string();
                }
                ov.hookup_menu_for = Some(0);
            },
        );
    }

    // 5: Tokens Source dropdown over KPI cards & trend chart (Dark).
    push_main_r10a(
        out,
        "r10a_dd_tokens_source",
        true,
        dark_base.clone(),
        MainTab::Tokens,
        920.0,
        640.0,
        SidebarSnapshotOpts::default(),
        |_, _, tk, _| {
            tk.source_dropdown_open = true;
        },
    );

    // 6: Tokens Model dropdown (12 models -> bounded max_h = 224dp + scrollbar thumb) (Light).
    push_main_r10a(
        out,
        "r10a_dd_tokens_model",
        false,
        light_base.clone(),
        MainTab::Tokens,
        920.0,
        640.0,
        SidebarSnapshotOpts::default(),
        |st, _, tk, _| {
            augment_twelve_models(st);
            tk.model_dropdown_open = true;
        },
    );

    // 7: History Metric dropdown over Metered KPIs & chart (Dark).
    push_main_r10a(
        out,
        "r10a_dd_history_metric",
        true,
        dark_base.clone(),
        MainTab::History,
        920.0,
        640.0,
        SidebarSnapshotOpts::default(),
        |_, _, _, ht| {
            ht.mode = HistoryMode::Metered;
            ht.metric_dropdown_open = true;
        },
    );

    // 8: History Account dropdown over Plans KPIs & chart (Light).
    push_main_r10a(
        out,
        "r10a_dd_history_account",
        false,
        light_base.clone(),
        MainTab::History,
        920.0,
        640.0,
        SidebarSnapshotOpts::default(),
        |st, _, _, ht| {
            if st.accounts.len() < 2 {
                st.accounts = synthetic_five_accounts(st);
            }
            ht.mode = HistoryMode::Plans;
            ht.account_dropdown_open = true;
        },
    );

    // 9-10: Collapsed rail tooltip forced directly over Tokens KPI text ("315.0K").
    for (is_dark, base) in [(true, dark_base.clone()), (false, light_base.clone())] {
        push_main_r10a(
            out,
            "r10a_rail_tooltip_over_text",
            is_dark,
            base,
            MainTab::Tokens,
            760.0,
            620.0,
            SidebarSnapshotOpts {
                user_collapsed: false,
                rail_tooltip_item: Some(2),
                focus_slot: None,
                hover_tooltip: None,
                ..SidebarSnapshotOpts::default()
            },
            |_, _, _, _| {},
        );
    }

    // 11: Pass 2 HoverTooltip forced directly over dense Overview KPI text (Dark).
    push_main_r10a(
        out,
        "r10a_hover_tooltip_over_text",
        true,
        dark_base.clone(),
        MainTab::Overview,
        920.0,
        640.0,
        SidebarSnapshotOpts {
            user_collapsed: false,
            rail_tooltip_item: None,
            focus_slot: None,
            hover_tooltip: Some((
                vec![
                    "火山方舟 · 示例".to_string(),
                    "5h 窗口剩余 36% · 告警线 15%".to_string(),
                ],
                290.0,
                150.0,
            )),
            ..SidebarSnapshotOpts::default()
        },
        |_, _, _, _| {},
    );

    // 12-13: Independent layered Dynamic Island right-click context menu (Dark + Light).
    push_island_menu_r10a(out, true, dark_base.clone());
    push_island_menu_r10a(out, false, light_base.clone());

    crate::ui_snapshot_scenes_r10b::push_r10b_scenes(out, dark_base.clone(), light_base.clone());
    push_r10c_scenes(out, dark_base.clone(), light_base.clone());
    crate::ui_snapshot_scenes_r10d::push_r10d_scenes(out, dark_base.clone(), light_base.clone());
    crate::ui_snapshot_scenes_r11::push_r11_scenes(out, dark_base.clone(), light_base.clone());
    crate::ui_snapshot_scenes_r11_hresize::push_hresize(out, dark_base.clone(), light_base.clone());
    crate::ui_snapshot_scenes_r12a::push_r12a_scenes(out, dark_base.clone(), light_base.clone());
    crate::ui_snapshot_scenes_r12b::push_r12b_scenes(out, dark_base.clone(), light_base.clone());
    crate::ui_snapshot_scenes_h1::push_h1_scenes(out, dark_base.clone(), light_base.clone());
    crate::ui_snapshot_scenes_r10e::push_r10e_scenes(out, dark_base, light_base);
}

fn synthetic_r10c_offline_accounts() -> Vec<PlanAccountView> {
    vec![
        PlanAccountView {
            id: "demo-r10c-agy".to_string(),
            name: "Antigravity · 示例".to_string(),
            brand_id: "antigravity".to_string(),
            tone: "ok".to_string(),
            windows: vec![
                WindowQuotaView {
                    label: "5h 窗口".to_string(),
                    used_percent: 38.0,
                    tone: "ok".to_string(),
                    risk: "重置待确认".to_string(),
                    threshold_percent: 10.0,
                    reset_label: "重置待确认".to_string(),
                    ..Default::default()
                },
                WindowQuotaView {
                    label: "本周窗口".to_string(),
                    used_percent: 54.0,
                    tone: "ok".to_string(),
                    risk: String::new(),
                    threshold_percent: 10.0,
                    reset_label: "3d06h".to_string(),
                    ..Default::default()
                },
            ],
            last_error: None,
            is_stale: true,
            stale_hint: Some("客户端未运行或刷新超时，展示最近缓存".to_string()),
            updated_hint: Some("上次更新 12-28 14:30".to_string()),
            ..Default::default()
        },
        PlanAccountView {
            id: "demo-r10c-codex".to_string(),
            name: "Codex · 示例".to_string(),
            brand_id: "codex".to_string(),
            tone: "warning".to_string(),
            windows: vec![
                WindowQuotaView {
                    label: "5h 窗口".to_string(),
                    used_percent: 82.0,
                    tone: "warning".to_string(),
                    risk: "重置待确认".to_string(),
                    threshold_percent: 10.0,
                    reset_label: "重置待确认".to_string(),
                    ..Default::default()
                },
                WindowQuotaView {
                    label: "本周窗口".to_string(),
                    used_percent: 29.0,
                    tone: "ok".to_string(),
                    risk: String::new(),
                    threshold_percent: 10.0,
                    reset_label: "2d18h".to_string(),
                    ..Default::default()
                },
            ],
            last_error: None,
            is_stale: true,
            stale_hint: Some("未安装命令行工具，展示最近缓存".to_string()),
            updated_hint: Some("上次更新 12-28 14:30".to_string()),
            ..Default::default()
        },
    ]
}

fn push_r10c_scenes(out: &mut Vec<SnapshotScene>, dark_base: ViewState, light_base: ViewState) {
    // Wave R10C (`112 -> 115`): Overview offline stale + reset-pending (Dark + Light)
    for (is_dark, base) in [(true, dark_base.clone()), (false, light_base)] {
        push_main_r10a(
            out,
            "overview_r10c_offline_stale_reset_pending",
            is_dark,
            base,
            MainTab::Overview,
            920.0,
            640.0,
            SidebarSnapshotOpts::default(),
            |st, ov, _, _| {
                st.accounts = synthetic_r10c_offline_accounts();
                st.active_plan_index = 0;
                st.updated_label = "14:30".to_string();
                ov.overview_mode = 1;
            },
        );
    }
    // Wave R10C: DesktopCard compact stale + reset-pending (Dark)
    out.push(SnapshotScene {
        id: "card/card_r10c_stale_reset_pending/dark/100pct".to_string(),
        surface: "card",
        variant: "card_r10c_stale_reset_pending",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = dark_base;
            st.theme_pref = "dark".to_string();
            st.accounts = synthetic_r10c_offline_accounts();
            st.active_plan_index = 0;
            st.updated_label = "14:30".to_string();
            st.card_style = crate::state::CardStyle::Bar;
            st.card_plan_mode = crate::state::CardPlanMode::Single;
            st.card_tab_mode = crate::state::CardTabMode::Plans;
            let frame = crate::surfaces::snapshot_hooks::render_card_snapshot(
                &st, renderer, 384.0, 168.0, 100,
            )?;
            Ok((384.0, 168.0, frame))
        }),
    });
}
