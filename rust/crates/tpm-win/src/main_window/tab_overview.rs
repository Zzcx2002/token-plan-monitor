#![forbid(unsafe_code)]

//! Tab 1 (`概览` / Overview) renderer:
//! - Multi-plan switcher (`<=4` -> `SegmentedBar` with `"全部 (N)"`; `>4` -> `"全部"` + `FluentSelect`)
//! - Quota window cards (4-tier gradient bars/rings, threshold markers, reset countdowns, `"接入 Agent ▾"`)
//! - Metered overview card (collapsible `"▸ 按模型拆解 (N)"` / `"▾ 收起模型拆解 (N)"`, `8dp` `StackedBreakdownBar`, clickable rows)
//! - Agent panel (`overview_agents::render_agent_panel`).

use std::collections::BTreeSet;

#[path = "overview_offline.rs"]
pub(super) mod overview_offline;
#[path = "overview_overlays.rs"]
mod overview_overlays;
#[path = "overview_rings.rs"]
pub(super) mod overview_rings;

use tiny_skia::PixmapMut;
use tpm_core::presentation::{headroom_level, SemanticPalette};

use crate::main_window::controls::{
    draw_action_button, draw_fluent_select, draw_inset_group_card, draw_seam, draw_segmented_bar,
    fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::overview_agents::render_agent_panel;
use crate::main_window::overview_metered::render_metered_overview_card;
use crate::main_window::tab_tokens::apply_numeric_pulse;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{draw_progress_bar, hex_color};
use crate::state::{CardStyle, ViewState};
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
    if content_w >= 340.0 {
        rbx -= 66.0;
        draw_action_button(
            pm,
            texts,
            hits,
            rbx,
            y,
            58.0,
            tb_h,
            scale,
            if ov.sort_by_headroom {
                "按余量"
            } else {
                "默认序"
            },
            ov.sort_by_headroom,
            HitAction::ToggleOverviewSort,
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

    // 2. Quota window cards.
    let pulse_start = texts.len();
    let mut hookup_anchor_y: Option<f32> = None;
    if !show_plans {
        // Hidden when overview_mode == Metered.
    } else if state.accounts.is_empty() {
        draw_inset_group_card(pm, origin_x, y, content_w, 64.0, scale, palette);
        push_text(
            texts,
            "尚未配置套餐账号，可在“设置”中添加",
            origin_x + 14.0,
            y + 22.0,
            content_w - 28.0,
            20.0,
            TextRole::Body,
            13.0,
            palette.muted,
        );
        y += 74.0;
    } else {
        let mut order: Vec<usize> = (0..state.accounts.len()).collect();
        if ov.sort_by_headroom {
            tpm_core::small_sort::sort_by(&mut order, |&a, &b| {
                let min_rem = |i: usize| {
                    state.accounts[i]
                        .windows
                        .iter()
                        .map(|w| (100.0 - w.used_percent).clamp(0.0, 100.0))
                        .fold(100.0_f64, f64::min)
                };
                min_rem(a).total_cmp(&min_rem(b)).then(a.cmp(&b))
            });
        }
        for idx in order {
            let acc = &state.accounts[idx];
            if let Some(sel) = eff_selected {
                if sel != idx {
                    continue;
                }
            }
            if ov.hookup_menu_for == Some(idx) {
                hookup_anchor_y = Some(y + 34.0);
            }
            let banner_msg = acc.last_error.clone().or_else(|| {
                if !acc.is_stale && acc.tone == "warning" {
                    Some("配额剩余低于告警阈值".to_string())
                } else {
                    None
                }
            });
            let banner_h = if banner_msg.is_some() { 20.0 } else { 0.0 };
            let win_count = acc.windows.len().max(1);
            let card_h = match state.card_style {
                CardStyle::Ring => {
                    overview_rings::compute_ring_grid(content_w, win_count, banner_h).card_h
                }
                CardStyle::Bar => 54.0 + banner_h + overview_offline::bar_rows_height(&acc.windows),
            };
            if y + 36.0 > viewport_bottom || y + card_h < start_y - 1.0 {
                y += card_h + 10.0;
                continue;
            }
            draw_inset_group_card(pm, origin_x, y, content_w, card_h, scale, palette);
            draw_seam(
                pm,
                origin_x + 12.0,
                y + 36.0,
                content_w - 24.0,
                scale,
                palette,
            );
            crate::render::layout_kit::draw_resolved_icon_dp(
                pm,
                icons,
                crate::render::layout_kit::IconRef::resolve(&acc.brand_id),
                origin_x + 12.0,
                y + 12.0,
                16.0,
                scale,
                is_dark,
            );
            let show_hookup =
                !crate::main_window::settings::page_account::is_keyless_provider(&acc.brand_id);
            let meta_right = if show_hookup {
                origin_x + content_w - 108.0
            } else {
                origin_x + content_w - 14.0
            };
            let max_meta_w = (meta_right - (origin_x + 34.0 + 76.0)).max(0.0);
            let meta_w = overview_offline::draw_overview_stale_header_meta(
                pm, texts, hits, acc, meta_right, y, max_meta_w, scale, is_dark, palette,
            );
            let base_budget = if show_hookup {
                content_w - 150.0
            } else {
                content_w - 48.0
            };
            let title_budget =
                (base_budget - if meta_w > 0.0 { meta_w + 8.0 } else { 0.0 }).max(48.0);
            push_text(
                texts,
                fit_dp(&acc.name, title_budget, 14.0),
                origin_x + 34.0,
                y + 10.0,
                title_budget,
                20.0,
                TextRole::SubheadLatin,
                14.0,
                palette.text,
            );
            if show_hookup {
                draw_action_button(
                    pm,
                    texts,
                    hits,
                    origin_x + content_w - 102.0,
                    y + 8.0,
                    90.0,
                    24.0,
                    scale,
                    "接入 Agent  ",
                    false,
                    HitAction::HookupMenu(idx),
                    palette,
                );
                crate::render::icons::draw_chevron_vertical(
                    pm,
                    (origin_x + content_w - 22.0) * scale,
                    (y + 20.0) * scale,
                    8.0 * scale,
                    ov.hookup_menu_for == Some(idx),
                    hex_color(palette.text_secondary, 255),
                );
            }

            if let Some(ref bmsg) = banner_msg {
                if y + 58.0 <= viewport_bottom {
                    let bcol = if acc.last_error.is_some() {
                        palette.error
                    } else {
                        palette.warning
                    };
                    push_text(
                        texts,
                        fit_dp(bmsg, content_w - 28.0, 11.0),
                        origin_x + 14.0,
                        y + 42.0,
                        content_w - 28.0,
                        16.0,
                        TextRole::Body,
                        11.0,
                        bcol,
                    );
                }
            }
            match state.card_style {
                CardStyle::Bar => {
                    let mut wy = y + 46.0 + banner_h;
                    for (wi, w) in acc.windows.iter().enumerate() {
                        let row_extra = overview_offline::window_row_extra_h(w);
                        if wy + 26.0 + row_extra <= viewport_bottom {
                            let rem = (100.0 - w.used_percent).clamp(0.0, 100.0);
                            let rem = crate::main_window::overview_quota_anim::frame_rem_for(
                                idx,
                                wi,
                                &acc.brand_id,
                                &w.label,
                                rem,
                            );
                            let lvl = headroom_level(
                                w.used_percent,
                                &w.tone,
                                &w.risk,
                                w.threshold_percent,
                            );
                            push_text(
                                texts,
                                &w.label,
                                origin_x + 14.0,
                                wy,
                                60.0,
                                16.0,
                                TextRole::BodyBold,
                                12.0,
                                palette.text_secondary,
                            );
                            overview_offline::draw_overview_window_meta(
                                pm,
                                texts,
                                w,
                                rem,
                                origin_x + content_w - 14.0,
                                wy,
                                scale,
                                is_dark,
                                palette,
                            );
                            draw_progress_bar(
                                pm,
                                (origin_x + 14.0) * scale,
                                (wy + 19.0 + row_extra) * scale,
                                (content_w - 28.0) * scale,
                                7.0 * scale,
                                rem,
                                w.threshold_percent,
                                lvl,
                                palette,
                            );
                        }
                        wy += 36.0 + row_extra;
                    }
                }
                CardStyle::Ring => {
                    if crate::main_window::overview_quota_anim::frame_account_animating(idx, acc) {
                        let anim_wins: Vec<crate::state::WindowQuotaView> = acc
                            .windows
                            .iter()
                            .enumerate()
                            .map(|(wi, w)| {
                                let mut cw = w.clone();
                                let fb = (100.0 - w.used_percent).clamp(0.0, 100.0);
                                let arem = crate::main_window::overview_quota_anim::frame_rem_for(
                                    idx,
                                    wi,
                                    &acc.brand_id,
                                    &w.label,
                                    fb,
                                );
                                cw.used_percent = (100.0 - arem).clamp(0.0, 100.0);
                                cw
                            })
                            .collect();
                        overview_rings::render_ring_grid(
                            pm, texts, &anim_wins, origin_x, y, banner_h, content_w, scale, palette,
                        );
                    } else {
                        overview_rings::render_ring_grid(
                            pm,
                            texts,
                            &acc.windows,
                            origin_x,
                            y,
                            banner_h,
                            content_w,
                            scale,
                            palette,
                        );
                    }
                }
            }
            y += card_h + 10.0;
        }
    }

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
