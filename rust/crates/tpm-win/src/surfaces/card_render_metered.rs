#![forbid(unsafe_code)]

//! Metered, Stacked-Plans, and card-local soft progress bar helpers for `DesktopCardSurface`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::layout::{compute_card_layout_spec, CardLayoutMode};
use tpm_core::presentation::{display_remaining, headroom_level, CARD_BAR_HEIGHT};

use super::format_plan_summary;
use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, fit_label_text, format_tokens_compact,
};
use crate::render::canvas::fill_rounded_rect;
use crate::render::layout_kit::{draw_resolved_icon_dp, format_plus_count, IconRef, TypeTier};
use crate::state::{CardMeteredMode, ViewState};
use crate::surfaces::card::card_anim::CardControlId;
use crate::surfaces::card::CardHitAction;
use crate::surfaces::card_chips::{
    clamped_radius_dp, draw_l1_interactive, draw_l1_module, ink_a, inset_rect_px, put_c, CardCx,
};
use crate::surfaces::surface_chrome::{draw_card_progress_bar, draw_inset_hairline};
use crate::surfaces::{format_cost, hex_rgb, trailing_text_x, SharedRenderer, TextRow};
use crate::win32_sys::dwrite::TextRole;

#[path = "card_render_geom.rs"]
mod card_render_geom;
#[cfg(test)]
pub(crate) use card_render_geom::stacked_plan_row_geom;
pub(crate) use card_render_geom::{
    compute_resize_step, metered_summary_subtext, stacked_plan_name_budget,
    stacked_plan_row_geom_adaptive,
};

fn draw_row_hl(v: &mut PixmapMut<'_>, r_dp: [f32; 4], id: CardControlId, cx: CardCx<'_>) {
    let (ht, pt) = (cx.pose.hover_t(id), cx.pose.press_t(id));
    if ht <= 0.01 && pt <= 0.01 {
        return;
    }
    let a = (ht * if cx.is_dark { 18.0 } else { 12.0 } + pt * if cx.is_dark { 22.0 } else { 16.0 })
        .round()
        .clamp(0.0, 64.0) as u8;
    let [x, y, w, h] = inset_rect_px(r_dp, cx.pose.press_inset_px(id, cx.s), cx.s);
    let r = clamped_radius_dp(8.0, w / cx.s.max(0.5), h / cx.s.max(0.5)) * cx.s;
    fill_rounded_rect(v, x, y, w, h, r, ink_a(cx.is_dark, a));
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_stacked_plans_body(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    row_hits: &mut Vec<(f64, f64, CardHitAction, CardControlId)>,
    state: &ViewState,
    renderer: &SharedRenderer,
    cx: CardCx<'_>,
    dp_sz: [f64; 2],
    pbt: [f32; 3],
    show_agents: bool,
) {
    let ([w_dp, h_dp], [pad_dp, body_top, body_h], s) = (dp_sz, pbt, cx.s);
    let (text_rgb, card_w) = (hex_rgb(cx.pal.text), (w_dp as f32 - pad_dp * 2.0).max(80.0));
    let spec = compute_card_layout_spec(
        CardLayoutMode::StackedPlans {
            count: state.accounts.len(),
        },
        show_agents,
        w_dp,
        h_dp,
    );
    let (vis, overflow) = (spec.visible_rows, spec.overflow_count);
    let gap = if vis <= 3 && body_h >= 136.0 {
        8.0_f32
    } else {
        6.0_f32
    };
    let extra_h = if overflow > 0 { 16.0 } else { 0.0 };
    let row_h = if vis > 0 {
        ((body_h - extra_h - gap * vis.saturating_sub(1) as f32) / vis as f32)
            .clamp(26.0, 54.0)
            .floor()
    } else {
        0.0
    };
    let two_line = row_h >= 46.0;
    let (title_dp, body_dp, meta_dp) = (
        TypeTier::Title.font_dp(),
        TypeTier::Body.font_dp(),
        TypeTier::Meta.font_dp(),
    );
    let meas_num = |t: &str| {
        renderer
            .dwrite
            .as_ref()
            .and_then(|d| d.measure_text_width_dp(t, TextRole::Numeric, body_dp, 220.0, 18.0, s))
            .unwrap_or_else(|| estimate_text_width_dp(t, body_dp))
    };
    let meas_name = |t: &str| {
        renderer
            .dwrite
            .as_ref()
            .and_then(|d| d.measure_text_width_dp(t, TextRole::BodyBold, title_dp, 220.0, 18.0, s))
            .unwrap_or_else(|| estimate_text_width_dp(t, title_dp))
    };
    let max_compact_sum_w = (card_w - 28.0 - 8.0 - 48.0).clamp(44.0, 180.0);
    let pre: Vec<(String, f32, f32, f32)> = if two_line {
        Vec::new()
    } else {
        state
            .accounts
            .iter()
            .take(vis)
            .map(|acc| {
                let summary = format_plan_summary(acc, true);
                let rw = (meas_num(&summary) + 4.0).clamp(44.0, max_compact_sum_w);
                let bpw = crate::render::tier_badge::visible_plan_tier(acc.plan_tier.as_deref())
                    .map_or(0.0, |t| {
                        crate::render::tier_badge::tier_badge_width_dp(t, 10.0)
                    });
                let avail_b = stacked_plan_name_budget(card_w, pad_dp, rw);
                let reserve = if bpw > 0.0 && avail_b >= 96.0 {
                    bpw + 6.0
                } else {
                    0.0
                };
                let nw = meas_name(&acc.name) + 4.0 + reserve;
                (summary, rw, nw, bpw)
            })
            .collect()
    };
    let col_sum_w = pre.iter().map(|x| x.1).fold(44.0_f32, f32::max);
    let col_name_w = pre.iter().map(|x| x.2).fold(48.0_f32, f32::max);
    for (i, acc) in state.accounts.iter().take(vis).enumerate() {
        let (ry, id) = (
            body_top + i as f32 * (row_h + gap),
            CardControlId::plan_row(i),
        );
        row_hits.push((
            ry as f64,
            (ry + row_h) as f64,
            CardHitAction::PlanRow(i),
            id,
        ));
        draw_l1_interactive(
            v,
            [pad_dp, ry, card_w, row_h],
            (cx.pal.card_top, cx.pal.card_bottom),
            id,
            cx,
        );
        let icon_y = if two_line {
            ry + 9.0
        } else {
            ry + (row_h - 16.0) * 0.5
        };
        draw_resolved_icon_dp(
            v,
            renderer.icons,
            IconRef::resolve(&acc.brand_id),
            pad_dp + 8.0,
            icon_y,
            16.0,
            s,
            cx.is_dark,
        );
        let wq = acc.windows.first();
        let (used, thresh) = (
            wq.map(|x| x.used_percent).unwrap_or(0.0),
            wq.map(|x| x.threshold_percent).unwrap_or(10.0),
        );
        let rem = cx.pose.quota_rem(i, display_remaining(used));
        let lvl = headroom_level(
            used,
            &acc.tone,
            wq.map(|x| x.risk.as_str()).unwrap_or(""),
            thresh,
        );
        let sc = hex_rgb(if acc.last_error.is_some() {
            cx.pal.error
        } else {
            cx.pal.text_secondary
        });
        if two_line {
            let summary = format_plan_summary(acc, true);
            let est_sum = estimate_text_width_dp(&summary, body_dp);
            let sum_w = (meas_num(&summary).max(est_sum) + 6.0).clamp(44.0, 180.0);
            let sum_fit = fit_dp(&summary, sum_w, body_dp);
            let (sx, sw) = trailing_text_x(
                renderer.dwrite.as_ref(),
                &sum_fit,
                TextRole::Numeric,
                body_dp,
                sum_w,
                24.0,
                s,
                pad_dp + card_w - 8.0,
            );
            let nx = pad_dp + 28.0;
            let nw = (sx - 8.0 - nx).max(60.0);
            draw_card_progress_bar(
                v,
                [
                    nx * s,
                    (ry + 35.0) * s,
                    (card_w - 36.0) * s,
                    (CARD_BAR_HEIGHT as f32) * s,
                ],
                rem,
                thresh,
                lvl,
                cx.pal,
                cx.is_dark,
            );
            let bpw = crate::render::tier_badge::visible_plan_tier(acc.plan_tier.as_deref())
                .map_or(0.0, |t| {
                    crate::render::tier_badge::tier_badge_width_dp(t, 10.0)
                });
            let can_badge = bpw > 0.0 && nw >= 96.0;
            let text_w = if can_badge {
                (nw - bpw - 6.0).max(40.0)
            } else {
                nw
            };
            let fitted = fit_dp(&acc.name, text_w, title_dp);
            let est_nw = meas_name(&fitted).min(text_w);
            items.push((
                fitted,
                nx,
                ry + 8.0,
                text_w,
                TextRole::BodyBold,
                title_dp,
                text_rgb,
            ));
            if can_badge {
                let bx = nx + est_nw + 5.0;
                crate::render::tier_badge::draw_tier_badge_card(
                    v,
                    items,
                    mask,
                    acc.plan_tier.as_deref(),
                    bx,
                    ry + 9.0,
                    (sx - 6.0 - bx).max(0.0),
                    s,
                    cx.is_dark,
                    crate::render::palette_presets::active_frame_palette(),
                    cx.pal,
                );
            }
            items.push((sum_fit, sx, ry + 9.0, sw, TextRole::Numeric, body_dp, sc));
        } else {
            let (ref summary, row_sum_w, row_name_w, bpw) = pre[i];
            let sum_fit = fit_label_text(summary, row_sum_w, &meas_num);
            let (sx, sw) = trailing_text_x(
                renderer.dwrite.as_ref(),
                &sum_fit,
                TextRole::Numeric,
                body_dp,
                row_sum_w,
                24.0,
                s,
                pad_dp + card_w - 8.0,
            );
            let aligned =
                stacked_plan_row_geom_adaptive(card_w, pad_dp, col_sum_w, Some(col_name_w));
            let (use_sum_w, (nx, nw, bar_opt, _)) = if aligned.2.is_some() {
                (col_sum_w, aligned)
            } else {
                (
                    row_sum_w,
                    stacked_plan_row_geom_adaptive(card_w, pad_dp, row_sum_w, Some(row_name_w)),
                )
            };
            if let Some((bx, bw)) = bar_opt {
                draw_card_progress_bar(
                    v,
                    [
                        bx * s,
                        (ry + row_h * 0.5 - (CARD_BAR_HEIGHT as f32) * 0.5) * s,
                        bw * s,
                        (CARD_BAR_HEIGHT as f32) * s,
                    ],
                    rem,
                    thresh,
                    lvl,
                    cx.pal,
                    cx.is_dark,
                );
            }
            let avail_b = stacked_plan_name_budget(card_w, pad_dp, use_sum_w);
            let can_badge = bpw > 0.0 && avail_b >= 96.0 && nw >= bpw + 46.0;
            let text_w = if can_badge {
                (nw - bpw - 5.0).max(40.0)
            } else {
                nw
            };
            let fitted = fit_label_text(&acc.name, text_w, &meas_name);
            let est_nw = meas_name(&fitted).min(text_w);
            items.push((
                fitted,
                nx,
                ry + (row_h - 17.0) * 0.5,
                text_w,
                TextRole::BodyBold,
                title_dp,
                text_rgb,
            ));
            if can_badge {
                let bx = nx + est_nw + 5.0;
                crate::render::tier_badge::draw_tier_badge_card(
                    v,
                    items,
                    mask,
                    acc.plan_tier.as_deref(),
                    bx,
                    ry + (row_h - 15.0) * 0.5,
                    (nx + nw - bx).max(0.0),
                    s,
                    cx.is_dark,
                    crate::render::palette_presets::active_frame_palette(),
                    cx.pal,
                );
            }
            items.push((
                sum_fit,
                sx,
                ry + (row_h - 16.0) * 0.5,
                sw,
                TextRole::Numeric,
                body_dp,
                sc,
            ));
        }
    }
    if overflow > 0 {
        let oy = (body_top + vis as f32 * (row_h + gap) - if vis > 0 { 3.0 } else { 0.0 })
            .min(body_top + body_h - 15.0);
        row_hits.push((
            (oy - 4.0) as f64,
            (oy + 20.0) as f64,
            CardHitAction::PlanRow(0),
            CardControlId::PlanOverflow,
        ));
        draw_row_hl(
            v,
            [pad_dp, oy - 1.0, card_w, 16.0],
            CardControlId::PlanOverflow,
            cx,
        );
        put_c(
            items,
            mask,
            format_plus_count(overflow, " 个套餐账号"),
            [pad_dp + 4.0, oy, card_w - 8.0],
            TextRole::Body,
            meta_dp,
            hex_rgb(cx.pal.accent_link),
        );
    }
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_metered_card_body(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    row_hits: &mut Vec<(f64, f64, CardHitAction, CardControlId)>,
    state: &ViewState,
    renderer: &SharedRenderer,
    cx: CardCx<'_>,
    dp_sz: [f64; 2],
    pbf: [f32; 3],
    show_agents: bool,
) {
    let ([w_dp, h_dp], [pad_dp, body_top, footer_dp], s) = (dp_sz, pbf, cx.s);
    let (text_rgb, muted_rgb, sec_rgb) = (
        hex_rgb(cx.pal.text),
        hex_rgb(cx.pal.muted),
        hex_rgb(cx.pal.text_secondary),
    );
    let (body_h, m, card_w) = (
        (h_dp as f32 - body_top - footer_dp).max(40.0),
        &state.metered,
        (w_dp as f32 - pad_dp * 2.0).max(60.0),
    );
    if !m.enabled {
        let dp = TypeTier::Body.font_dp();
        put_c(
            items,
            mask,
            fit_dp("按量计费未启用，可在设置 / 按量中开启", card_w, dp),
            [pad_dp, body_top + (body_h - 16.0).max(0.0) * 0.5, card_w],
            TextRole::Body,
            dp,
            muted_rgb,
        );
        return;
    }

    let is_stacked = state.card_metered_mode == CardMeteredMode::Stacked && !m.accounts.is_empty();
    let spec = compute_card_layout_spec(
        CardLayoutMode::StackedMetered {
            count: m.accounts.len(),
        },
        show_agents,
        w_dp,
        h_dp,
    );
    let (shown_n, hidden) = (spec.visible_rows, spec.overflow_count);
    let ov_h = if hidden > 0 { 16.0 } else { 0.0 };
    let tight = is_stacked
        && (h_dp as f32 - footer_dp - (body_top + 36.0)) < (shown_n as f32 * 24.0 + ov_h - 0.1);
    let (hero_h, hero_gap, hero_ty, sub_ty) = if tight {
        (26.0, 4.0, body_top + 4.0, body_top + 7.0)
    } else {
        (30.0, 6.0, body_top + 6.0, body_top + 9.0)
    };

    row_hits.push((
        body_top as f64,
        (body_top + hero_h) as f64,
        CardHitAction::MeteredRow(0),
        CardControlId::MeteredSummary,
    ));
    let hero_fills = if cx.is_dark {
        (cx.pal.card_elevated, cx.pal.card)
    } else {
        (cx.pal.card_top, cx.pal.card_bottom)
    };
    draw_l1_interactive(
        v,
        [pad_dp, body_top, card_w, hero_h],
        hero_fills,
        CardControlId::MeteredSummary,
        cx,
    );
    let mut hero_txt = String::from("今日 ");
    hero_txt.push_str(&format_cost(
        &m.currency_symbol,
        m.today_cost,
        m.is_estimated,
    ));
    let (hero_dp, meta_dp) = (TypeTier::HeroMetered.font_dp(), TypeTier::Meta.font_dp());
    let hero_w = estimate_text_width_dp(&hero_txt, hero_dp).min(card_w - 20.0);
    items.push((
        fit_dp(&hero_txt, card_w - 20.0, hero_dp),
        pad_dp + 10.0,
        hero_ty,
        (card_w - 20.0).max(40.0),
        TextRole::NumericBold,
        hero_dp,
        text_rgb,
    ));

    let sub_avail = (card_w - 28.0 - hero_w).max(0.0);
    let sub_txt = metered_summary_subtext(
        &format_tokens_compact(m.today_tokens),
        m.live_tok_s,
        sub_avail,
    );
    if !sub_txt.is_empty() {
        let (sx, smw) = trailing_text_x(
            renderer.dwrite.as_ref(),
            &sub_txt,
            TextRole::Body,
            meta_dp,
            sub_avail,
            20.0,
            s,
            pad_dp + card_w - 10.0,
        );
        items.push((sub_txt, sx, sub_ty, smw, TextRole::Body, meta_dp, muted_rgb));
    }
    if !is_stacked {
        return;
    }

    let list_top = body_top + hero_h + hero_gap;
    let avail_h = (h_dp as f32 - footer_dp - list_top).max(0.0);
    if shown_n == 0 && hidden == 0 {
        return;
    }
    let row_h = if shown_n > 0 {
        let min_rh = if tight { 20.0 } else { 24.0 };
        ((avail_h - ov_h) / shown_n as f32).clamp(min_rh, 32.0)
    } else {
        0.0
    };
    let list_h = (shown_n as f32 * row_h + ov_h).min(avail_h.max(ov_h));
    if list_h < 12.0 {
        return;
    }
    draw_l1_module(v, [pad_dp, list_top, card_w, list_h], cx);
    let body_dp = TypeTier::Body.font_dp();
    for (i, ma) in m.accounts.iter().take(shown_n).enumerate() {
        let (ry, id) = (list_top + i as f32 * row_h, CardControlId::metered_row(i));
        if i > 0 {
            draw_inset_hairline(v, pad_dp, ry, card_w, 8.0, s, cx.is_dark);
        }
        draw_row_hl(
            v,
            [pad_dp + 2.0, ry + 1.0, card_w - 4.0, row_h - 2.0],
            id,
            cx,
        );
        row_hits.push((
            ry as f64,
            (ry + row_h) as f64,
            CardHitAction::MeteredRow(i),
            id,
        ));
        draw_resolved_icon_dp(
            v,
            renderer.icons,
            IconRef::resolve(&ma.brand_id),
            pad_dp + 8.0,
            ry + (row_h - 14.0) * 0.5,
            14.0,
            s,
            cx.is_dark,
        );
        let c_str = format_cost(&m.currency_symbol, ma.today_cost, ma.is_estimated);
        let detail = format!("{c_str} · {:.1} tok/s", ma.live_tok_s);
        let dw = (estimate_text_width_dp(&detail, body_dp) + 6.0).clamp(48.0, 148.0);
        let (nx, nw, ty) = (
            pad_dp + 26.0,
            (pad_dp + card_w - 8.0 - dw - 8.0 - (pad_dp + 26.0)).max(40.0),
            ry + (row_h - 15.0) * 0.5,
        );
        items.push((
            fit_dp(&ma.name, nw, body_dp),
            nx,
            ty,
            nw,
            TextRole::Body,
            body_dp,
            sec_rgb,
        ));
        let det_fit = fit_dp(&detail, dw, body_dp);
        let (dx, dmw) = trailing_text_x(
            renderer.dwrite.as_ref(),
            &det_fit,
            TextRole::Numeric,
            body_dp,
            dw,
            24.0,
            s,
            pad_dp + card_w - 8.0,
        );
        items.push((
            det_fit,
            dx,
            ty,
            dmw,
            TextRole::Numeric,
            body_dp,
            if ma.balance_alert {
                hex_rgb(cx.pal.warning)
            } else {
                text_rgb
            },
        ));
    }
    if hidden > 0 {
        let oy = list_top + shown_n as f32 * row_h;
        if shown_n > 0 {
            draw_inset_hairline(v, pad_dp, oy, card_w, 8.0, s, cx.is_dark);
        }
        row_hits.push((
            (oy - 4.0) as f64,
            (oy + ov_h.max(20.0) + 4.0) as f64,
            CardHitAction::MeteredRow(0),
            CardControlId::MeteredOverflow,
        ));
        draw_row_hl(
            v,
            [pad_dp + 2.0, oy + 1.0, card_w - 4.0, (ov_h - 2.0).max(4.0)],
            CardControlId::MeteredOverflow,
            cx,
        );
        put_c(
            items,
            mask,
            format_plus_count(hidden, " 个按量账号"),
            [pad_dp + 4.0, oy + 1.5, card_w - 8.0],
            TextRole::Body,
            meta_dp,
            hex_rgb(cx.pal.accent_link),
        );
    }
}
