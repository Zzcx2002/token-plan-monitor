#![forbid(unsafe_code)]

//! Wave R6 12 new frozen snapshot scenes (expanding baseline `44 -> 56`).

use std::sync::Arc;

use rust_decimal::Decimal;

use crate::state::{
    AgentPhase, CardMeteredMode, CardPlanMode, CardStyle, CardTabMode, MeteredAccountView,
    PlanAccountView, ViewState, WindowQuotaView,
};
use crate::state_m3::MeteredModelRowView;
use crate::state_m3_fixture::fixture_m3_view_data;
use crate::surfaces::snapshot_hooks::{
    render_card_snapshot, render_island_snapshot, render_island_snapshot_delta,
};
use crate::ui_snapshot_scenes::SnapshotScene;
use crate::ui_snapshot_scenes_extra::agent_row;

fn dec(val: i64, scale: u32) -> Decimal {
    Decimal::from_i128_with_scale(i128::from(val), scale)
}

#[allow(clippy::too_many_arguments)]
fn push_card(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    dpi_pct: u32,
    w_dp: f64,
    h_dp: f64,
    base: ViewState,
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
            let mut st = base;
            configure(&mut st);
            let frame = render_card_snapshot(&st, renderer, w_dp, h_dp, dpi_pct)?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

fn extra_plan(id: &str, name: &str, brand_id: &str, used: f64, tone: &str) -> PlanAccountView {
    PlanAccountView {
        id: id.to_string(),
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        tone: tone.to_string(),
        windows: vec![WindowQuotaView {
            label: "5h 窗口".to_string(),
            used_percent: used,
            tone: tone.to_string(),
            risk: if tone == "error" {
                "crit"
            } else if tone == "warning" {
                "warn"
            } else {
                "ok"
            }
            .to_string(),
            threshold_percent: 10.0,
            reset_label: "1h40m".to_string(),
            ..Default::default()
        }],
        ..Default::default()
    }
}

fn extra_metered(name: &str, brand_id: &str, cents: i64, tok_s: f64) -> MeteredAccountView {
    MeteredAccountView {
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        today_cost: dec(cents, 2),
        today_tokens: 85_000,
        live_tok_s: tok_s,
        balance: Some(dec(6400, 2)),
        balance_alert: false,
        points_balance: None,
        is_estimated: false,
    }
}

/// Register the 12 exact frozen Wave R6 scenes (`44 -> 56`).
pub(crate) fn push_r6_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // #45: card__bar_min__light__100pct (320x124dp, no agents)
    push_card(
        out,
        "bar_min",
        false,
        100,
        320.0,
        124.0,
        light_base.clone(),
        |st| {
            st.card_style = CardStyle::Bar;
            st.card_plan_mode = CardPlanMode::Single;
            st.card_tab_mode = CardTabMode::Plans;
            st.agents.clear();
        },
    );

    // #46: card__bar_min__dark__200pct (320x148dp, with agents, 200% DPI)
    push_card(
        out,
        "bar_min",
        true,
        200,
        320.0,
        148.0,
        dark_base.clone(),
        |st| {
            st.card_style = CardStyle::Bar;
            st.card_plan_mode = CardPlanMode::Single;
            st.card_tab_mode = CardTabMode::Plans;
        },
    );

    // #47: card__bar_min_noagents__dark__200pct (320x124dp, AgentFooter=Off, 200% DPI)
    push_card(
        out,
        "bar_min_noagents",
        true,
        200,
        320.0,
        124.0,
        dark_base.clone(),
        |st| {
            st.card_style = CardStyle::Bar;
            st.card_plan_mode = CardPlanMode::Single;
            st.card_tab_mode = CardTabMode::Plans;
            st.agent_show_on_card = false;
        },
    );

    // #48: card__ring_min__light__125pct (320x192dp, with agents, 125% DPI)
    push_card(
        out,
        "ring_min",
        false,
        125,
        320.0,
        192.0,
        light_base.clone(),
        |st| {
            st.card_style = CardStyle::Ring;
            st.card_plan_mode = CardPlanMode::Single;
            st.card_tab_mode = CardTabMode::Plans;
        },
    );

    // #49: card__ring_3windows__dark__100pct (384x192dp >= 360dp, 3 rings, ok risk regression)
    push_card(
        out,
        "ring_3windows",
        true,
        100,
        384.0,
        192.0,
        dark_base.clone(),
        |st| {
            st.card_style = CardStyle::Ring;
            st.card_plan_mode = CardPlanMode::Single;
            st.card_tab_mode = CardTabMode::Plans;
            st.accounts = vec![PlanAccountView {
                id: "r6-3win".to_string(),
                name: "火山方舟 · 三窗".to_string(),
                brand_id: "volcengine".to_string(),
                tone: "normal".to_string(),
                windows: vec![
                    WindowQuotaView {
                        label: "5h 窗口".to_string(),
                        used_percent: 28.0,
                        tone: "normal".to_string(),
                        risk: "ok".to_string(),
                        threshold_percent: 10.0,
                        reset_label: "2h10m".to_string(),
                        ..Default::default()
                    },
                    WindowQuotaView {
                        label: "本周窗口".to_string(),
                        used_percent: 54.0,
                        tone: "normal".to_string(),
                        risk: "ok".to_string(),
                        threshold_percent: 10.0,
                        reset_label: "3d04h".to_string(),
                        ..Default::default()
                    },
                    WindowQuotaView {
                        label: "月度窗口".to_string(),
                        used_percent: 41.0,
                        tone: "normal".to_string(),
                        risk: "ok".to_string(),
                        threshold_percent: 10.0,
                        reset_label: "14d".to_string(),
                        ..Default::default()
                    },
                ],
                ..Default::default()
            }];
        },
    );

    // #50: card__stacked_plans_narrow__dark__100pct (320x214dp, 4 rows + agents, hidden mini bar)
    push_card(
        out,
        "stacked_plans_narrow",
        true,
        100,
        320.0,
        214.0,
        dark_base.clone(),
        |st| {
            st.card_style = CardStyle::Bar;
            st.card_plan_mode = CardPlanMode::Stacked;
            st.card_tab_mode = CardTabMode::Plans;
            st.accounts.push(extra_plan(
                "r6-ds-plan",
                "DeepSeek · 示例",
                "deepseek",
                46.0,
                "normal",
            ));
        },
    );

    // #51: card__stacked_metered_summary__light__100pct (320x124dp, KPI-only)
    push_card(
        out,
        "stacked_metered_summary",
        false,
        100,
        320.0,
        124.0,
        light_base.clone(),
        |st| {
            st.card_tab_mode = CardTabMode::Metered;
            st.card_metered_mode = CardMeteredMode::Summary;
            st.agents.clear();
        },
    );

    // #52: card__stacked_metered_fit__dark__100pct (320x192dp, 5 accounts -> 3 rows + seam + +2)
    push_card(
        out,
        "stacked_metered_fit",
        true,
        100,
        320.0,
        192.0,
        dark_base.clone(),
        |st| {
            st.card_tab_mode = CardTabMode::Metered;
            st.card_metered_mode = CardMeteredMode::Stacked;
            st.metered
                .accounts
                .push(extra_metered("火山方舟", "volcengine", 320, 18.4));
            st.metered
                .accounts
                .push(extra_metered("阿里云百炼", "bailian", 215, 11.2));
            st.metered
                .accounts
                .push(extra_metered("小米 MiMo", "xiaomi_mimo", 180, 9.6));
        },
    );

    // #53: card__empty_error__dark__100pct (320x148dp, 0-window error centered)
    push_card(
        out,
        "empty_error",
        true,
        100,
        320.0,
        148.0,
        dark_base.clone(),
        |st| {
            st.card_style = CardStyle::Bar;
            st.card_plan_mode = CardPlanMode::Single;
            st.card_tab_mode = CardTabMode::Plans;
            st.accounts = vec![PlanAccountView {
                id: "r6-empty-err".to_string(),
                name: "火山方舟 · 示例".to_string(),
                brand_id: "volcengine".to_string(),
                tone: "error".to_string(),
                windows: Vec::new(),
                last_error: Some("请求超时 · 504 网关无响应".to_string()),
                ..Default::default()
            }];
        },
    );

    // #54: island__idle_compact__dark__100pct (132x28dp centered |L-R| <= 1.5dp)
    let st54 = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/idle_compact/dark/100pct".to_string(),
        surface: "island",
        variant: "idle_compact",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = st54;
            st.agent_island_show_idle = true;
            st.agents = vec![agent_row(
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

    // #55: island__collapsed_long_orca_delta__light__200pct (Obsidian L2 on Light desktop)
    let st55 = light_base;
    out.push(SnapshotScene {
        id: "island/collapsed_long_orca_delta/light/200pct".to_string(),
        surface: "island",
        variant: "collapsed_long_orca_delta",
        theme: "light",
        dpi_pct: 200,
        render: Box::new(move |renderer| {
            let mut st = st55;
            st.agents = vec![agent_row(
                "openclaw · 长标题全天候曜石黑回归验收任务",
                "openclaw",
                AgentPhase::Completed,
                "已完成",
                false,
                false,
                "1m24s",
                0,
                "",
                Some(84),
                true,
                "orca_session",
            )];
            st.agent_overflow = 0;
            render_island_snapshot_delta(&st, renderer, false, false, false, 200, 12_400)
        }),
    });

    // #56: island__expanded_approval_models__dark__125pct
    let st56 = dark_base;
    out.push(SnapshotScene {
        id: "island/expanded_approval_models/dark/125pct".to_string(),
        surface: "island",
        variant: "expanded_approval_models",
        theme: "dark",
        dpi_pct: 125,
        render: Box::new(move |renderer| {
            let mut st = st56;
            let mut m3 = (*fixture_m3_view_data()).clone();
            m3.metered_models = vec![
                MeteredModelRowView {
                    model_key: "deepseek-v4-pro".to_string(),
                    display_name: "DeepSeek V4 Pro".to_string(),
                    brand_id: "deepseek".to_string(),
                    cost: dec(412, 2),
                    tokens: 182_000,
                    share_pct: 52.0,
                },
                MeteredModelRowView {
                    model_key: "claude-opus-4-6".to_string(),
                    display_name: "Claude Opus 4.6".to_string(),
                    brand_id: "claude_code".to_string(),
                    cost: dec(298, 2),
                    tokens: 112_000,
                    share_pct: 32.0,
                },
                MeteredModelRowView {
                    model_key: "gpt-5.3-codex".to_string(),
                    display_name: "GPT-5.3 Codex".to_string(),
                    brand_id: "codex".to_string(),
                    cost: dec(164, 2),
                    tokens: 56_000,
                    share_pct: 16.0,
                },
            ];
            st.m3 = Some(Arc::new(m3));
            st.metered.live_tok_s = 0.0;
            if let Some(row) = st.agents.get_mut(3) {
                row.is_bot = true;
            }
            render_island_snapshot_delta(&st, renderer, true, true, false, 125, 8_600)
        }),
    });
}
