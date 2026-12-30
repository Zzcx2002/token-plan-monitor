#![forbid(unsafe_code)]

//! Classic single-column Overview quota window cards renderer
//! (extracted from `tab_overview.rs` in Wave R11 pre-split).

use tiny_skia::PixmapMut;
use tpm_core::presentation::{headroom_level, SemanticPalette};

use crate::main_window::controls::{
    draw_action_button, draw_inset_group_card, draw_seam, fit_dp, push_text, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::tab_overview::{overview_offline, overview_rings, OverviewTabState};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{draw_progress_bar_toned, hex_color};
use crate::state::{CardStyle, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_classic_plan_cards(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    is_dark: bool,
    show_plans: bool,
    eff_selected: Option<usize>,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    start_y: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> (f32, Option<f32>) {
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
            let fitted_name = fit_dp(&acc.name, title_budget, 14.0);
            let name_w = crate::main_window::controls::estimate_text_width_dp(&fitted_name, 14.0)
                .min(title_budget);
            push_text(
                texts,
                fitted_name,
                origin_x + 34.0,
                y + 10.0,
                title_budget,
                20.0,
                TextRole::TitleSemiBold,
                14.0,
                palette.text,
            );
            let pid = crate::render::palette_presets::palette_id_for_state(state);
            let bx = origin_x + 34.0 + name_w + 6.0;
            crate::render::tier_badge::draw_tier_badge_main(
                pm,
                texts,
                acc.plan_tier.as_deref(),
                bx,
                y + 11.0,
                (origin_x + 34.0 + title_budget - bx).max(0.0),
                scale,
                is_dark,
                pid,
                palette,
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
                            let pid = crate::render::palette_presets::active_frame_palette();
                            let bar_hex =
                                crate::render::palette_presets::resolve_quota_window_color(
                                    is_dark, pid, &w.label, wi, rem, &w.tone, &w.risk, palette,
                                );
                            let _ = lvl;
                            draw_progress_bar_toned(
                                pm,
                                (origin_x + 14.0) * scale,
                                (wy + 19.0 + row_extra) * scale,
                                (content_w - 28.0) * scale,
                                7.0 * scale,
                                rem,
                                w.threshold_percent,
                                bar_hex,
                                None,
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
    (y, hookup_anchor_y)
}
