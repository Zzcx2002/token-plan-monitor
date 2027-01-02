#![forbid(unsafe_code)]

//! Tab 1 (`概览` / Overview) renderer:
//! - Multi-plan switcher (`<=4` -> `SegmentedBar` with `"全部 (N)"`; `>4` -> `"全部"` + `FluentSelect`)
//! - Quota window cards (4-tier gradient bars/rings, threshold markers, reset countdowns, `"接入 Agent ▾"`)
//! - Metered overview card (collapsible `"▸ 按模型拆解 (N)"` / `"▾ 收起模型拆解 (N)"`, `8dp` `StackedBreakdownBar`, clickable rows)
//! - Agent panel (`overview_agents::render_agent_panel`).

use std::collections::BTreeSet;

#[path = "overview_offline.rs"]
pub(crate) mod overview_offline;
#[path = "overview_overlays.rs"]
mod overview_overlays;
#[path = "overview_rings.rs"]
pub(super) mod overview_rings;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_fluent_select, draw_segmented_bar, push_text, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::overview_agents::render_agent_panel;
use crate::main_window::overview_metered::render_metered_overview_card;
use crate::main_window::tab_tokens::apply_numeric_pulse;
use crate::render::brand_icons::BrandIconPool;
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;

#[derive(Debug, Default)]
pub struct OverviewTabState {
    pub selected_plan: Option<usize>,
    pub overview_mode: u8, // 0=Both, 1=Plan, 2=Metered
    pub sort_by_headroom: bool,
    pub plan_dropdown_open: bool,
    pub hookup_menu_for: Option<usize>,
    pub metered_expanded: bool,
    pub agents_expand_all: bool,
    pub expanded_subagents: BTreeSet<String>,
    pub collapsed_groups: BTreeSet<String>,
    pub feedback: Option<(String, std::time::Instant)>,
    pub(crate) tick_delta_secs: u64,
}

#[cfg(feature = "ui-snapshot")]
#[allow(clippy::too_many_arguments)]
pub fn render_overview_tab(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_bottom: f32,
    scroll_y: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let args = (origin_x, start_y, content_w, viewport_bottom, scroll_y);
    render_overview_tab_with_pulse(
        pm, texts, hits, state, ov, icons, args.0, args.1, args.2, args.3, args.4, scale, palette,
        0.0,
    )
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_overview_tab_with_pulse(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_bottom: f32,
    scroll_y: f32,
    scale: f32,
    palette: &SemanticPalette,
    refresh_pulse_t: f32,
) -> f32 {
    let mut y = start_y - scroll_y;
    let is_dark = state.effective_is_dark();
    let density = state
        .m3
        .as_ref()
        .map(|m| m.dashboard.ui_prefs.density)
        .unwrap_or_default();

    // 0. Top action bar: overview_mode + sort + Copy Diagnostics (sidebar hosts persistent Refresh).
    let tb_h = if content_w < 460.0 { 26.0 } else { 28.0 };
    let mode_w = 156.0_f32.min((content_w - 130.0).max(120.0));
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        y,
        mode_w,
        tb_h,
        8.0,
        scale,
        &[
            ("全部", HitAction::SelectOverviewMode(0)),
            ("套餐", HitAction::SelectOverviewMode(1)),
            ("按量", HitAction::SelectOverviewMode(2)),
        ],
        ov.overview_mode.min(2) as usize,
        None,
        None,
        palette,
    );
    let mut rbx = origin_x + content_w;
    rbx -= 56.0;
    draw_action_button(
        pm,
        texts,
        hits,
        rbx,
        y,
        56.0,
        tb_h,
        scale,
        "诊断",
        false,
        HitAction::CopyDiagnostics,
        palette,
    );
    let (sort_w, sort_lbl) = if content_w >= 340.0 {
        (
            58.0,
            if ov.sort_by_headroom {
                "按余量"
            } else {
                "默认序"
            },
        )
    } else {
        (
            46.0,
            if ov.sort_by_headroom {
                "余量"
            } else {
                "默认"
            },
        )
    };
    rbx -= sort_w + 8.0;
    draw_action_button(
        pm,
        texts,
        hits,
        rbx,
        y,
        sort_w,
        tb_h,
        scale,
        sort_lbl,
        ov.sort_by_headroom,
        HitAction::ToggleOverviewSort,
        palette,
    );
    let gap_w = rbx - (origin_x + mode_w);
    if content_w >= crate::state_dashboard::BENTO_MIN_CONTENT_W_DP
        && gap_w >= crate::main_window::bento_overview::DENSITY_SWITCH_W_DP + 16.0
    {
        let dx = origin_x
            + mode_w
            + (gap_w - crate::main_window::bento_overview::DENSITY_SWITCH_W_DP) * 0.5;
        crate::main_window::bento_overview::draw_density_switcher(
            pm,
            texts,
            hits,
            density,
            dx,
            y + (tb_h - 24.0).max(0.0) * 0.5,
            24.0,
            scale,
            palette,
        );
    }
    y += tb_h + 6.0;
    if let Some((ref msg, until)) = ov.feedback {
        if std::time::Instant::now() < until {
            push_text(
                texts,
                msg,
                origin_x + 4.0,
                y,
                content_w - 8.0,
                16.0,
                TextRole::Body,
                11.0,
                palette.accent_link,
            );
            y += 18.0;
        }
    }

    let use_bento = density.effective_bento(content_w);
    let (origin_x, content_w) = if use_bento {
        crate::main_window::sidebar_layout::responsive_column(
            origin_x,
            content_w,
            crate::main_window::sidebar_layout::DASHBOARD_MAX_W_DP,
        )
    } else {
        (origin_x, content_w)
    };

    let show_plans = ov.overview_mode != 2;
    let show_metered = ov.overview_mode != 1;
    let eff_selected = ov.selected_plan.filter(|&i| i < state.accounts.len());

    // 1. Multi-plan switcher: hide when `accounts.len() <= 1`; `<=4` and `seg_w >= 88dp` -> SegmentedBar with 14dp icons.
    let use_plan_select = overview_rings::should_use_plan_select(state.accounts.len(), content_w);
    let mut plan_dd_y = y + 30.0;
    if show_plans && state.accounts.len() > 1 {
        plan_dd_y = y + 30.0;
        if !use_plan_select {
            let mut items: Vec<(String, HitAction)> = Vec::with_capacity(state.accounts.len() + 1);
            items.push((
                format!("全部 ({})", state.accounts.len()),
                HitAction::SelectPlan(None),
            ));
            let mut icon_ids: Vec<&str> = Vec::with_capacity(state.accounts.len() + 1);
            icon_ids.push("");
            for (i, acc) in state.accounts.iter().enumerate() {
                items.push((acc.name.clone(), HitAction::SelectPlan(Some(i))));
                icon_ids.push(acc.brand_id.as_str());
            }
            let refs: Vec<(&str, HitAction)> =
                items.iter().map(|(s, a)| (s.as_str(), a.clone())).collect();
            let active_idx = eff_selected.map(|i| i + 1).unwrap_or(0);
            crate::main_window::controls::draw_segmented_bar(
                pm,
                texts,
                hits,
                origin_x,
                y,
                content_w,
                30.0,
                8.0,
                scale,
                &refs,
                active_idx,
                None,
                Some((icons, is_dark, &icon_ids)),
                palette,
            );
            y += 38.0;
        } else {
            draw_action_button(
                pm,
                texts,
                hits,
                origin_x,
                y,
                74.0,
                28.0,
                scale,
                "全部",
                eff_selected.is_none(),
                HitAction::SelectPlan(None),
                palette,
            );
            let sel_acc = eff_selected.and_then(|i| state.accounts.get(i));
            let cur_label = match sel_acc {
                Some(a) => format!("     {}", a.name),
                None => "选择套餐…".to_string(),
            };
            draw_fluent_select(
                pm,
                texts,
                hits,
                origin_x + 82.0,
                y,
                (content_w - 82.0).max(120.0),
                28.0,
                scale,
                &cur_label,
                None,
                ov.plan_dropdown_open,
                false,
                HitAction::TogglePlanDropdown,
                palette,
            );
            if let Some(a) = sel_acc {
                crate::render::layout_kit::draw_resolved_icon_dp(
                    pm,
                    icons,
                    crate::render::layout_kit::IconRef::resolve(&a.brand_id),
                    origin_x + 90.0,
                    y + 7.0,
                    14.0,
                    scale,
                    is_dark,
                );
            }
            y += 36.0;
        }
    }

    // 2. Quota window cards (Bento vs Classic single column).
    let pulse_start = texts.len();
    let (next_y, hookup_anchor_y) = if use_bento {
        crate::main_window::bento_overview::render_bento_overview(
            pm,
            texts,
            hits,
            state,
            ov,
            icons,
            is_dark,
            show_plans,
            eff_selected,
            origin_x,
            y,
            content_w,
            start_y,
            viewport_bottom,
            scale,
            palette,
        )
    } else {
        crate::main_window::overview_plans_classic::render_classic_plan_cards(
            pm,
            texts,
            hits,
            state,
            ov,
            icons,
            is_dark,
            show_plans,
            eff_selected,
            origin_x,
            y,
            content_w,
            start_y,
            viewport_bottom,
            scale,
            palette,
        )
    };
    y = next_y;

    if show_metered {
        y += render_metered_overview_card(
            pm,
            texts,
            hits,
            state,
            ov,
            icons,
            is_dark,
            origin_x,
            y,
            content_w,
            start_y,
            viewport_bottom,
            scale,
            palette,
        );
    }
    apply_numeric_pulse(&mut texts[pulse_start..], palette.accent, refresh_pulse_t);
    // 4. Agent panel.
    y += render_agent_panel(
        pm,
        texts,
        hits,
        state,
        ov,
        icons,
        origin_x,
        y,
        content_w,
        start_y,
        viewport_bottom,
        scale,
        palette,
    );

    overview_overlays::enqueue_overview_popups(
        pm,
        texts,
        hits,
        state,
        ov,
        icons,
        is_dark,
        use_plan_select,
        eff_selected,
        origin_x,
        start_y,
        plan_dd_y,
        hookup_anchor_y,
        content_w,
        scale,
        palette,
    );
    (y + scroll_y) - start_y
}
