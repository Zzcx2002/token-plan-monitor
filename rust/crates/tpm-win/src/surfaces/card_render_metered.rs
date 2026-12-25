#![forbid(unsafe_code)]

//! Metered, Stacked-Plans, and card-local soft progress bar helpers for `DesktopCardSurface`.

use tiny_skia::{Color, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::layout::{compute_card_layout_spec, CardLayoutMode};
use tpm_core::presentation::{
    display_remaining, headroom_level, headroom_palette, headroom_threshold_color, HeadroomLevel,
    CARD_BAR_HEIGHT,
};

use super::format_plan_summary;
use crate::main_window::controls::{estimate_text_width_dp, fit_dp, format_tokens_compact};
use crate::render::canvas::fill_rounded_rect;
use crate::render::gradients::{fill_h_grad_rrect, fill_v_grad_rrect};
use crate::render::layout_kit::{draw_resolved_icon_dp, format_plus_count, IconRef, TypeTier};
use crate::state::{CardMeteredMode, ViewState};
use crate::surfaces::card::card_anim::CardControlId;
use crate::surfaces::card::CardHitAction;
use crate::surfaces::card_chips::{
    clamped_radius_dp, draw_h_fading_line, draw_l1_interactive, draw_l1_module, ink_a,
    inset_rect_px, put_c, CardCx,
};
use crate::surfaces::{format_cost, hex_rgb, hex_rgba, trailing_text_x, SharedRenderer, TextRow};
use crate::win32_sys::dwrite::TextRole;

/// Card-local 2-stop soft progress bar (recessed trough, inset ticks, upper sheen, linear glow).
#[inline(never)]
pub(super) fn draw_card_progress_bar(
    v: &mut PixmapMut<'_>,
    rect: [f32; 4],
    rem_pct: f64,
    thresh_pct: f64,
    level: HeadroomLevel,
    cx: CardCx<'_>,
) {
    let [x, y, w, h] = rect;
    if w <= 1.0 || h <= 1.0 {
        return;
    }
    let radius = h * 0.5;
    if rem_pct <= 0.0 {
        fill_rounded_rect(v, x, y, w, h, radius, hex_rgba(cx.pal.depleted_trough, 255));
    } else {
        let (t0, t1) = if cx.is_dark {
            (
                Color::from_rgba8(0x1E, 0x22, 0x2B, 255),
                Color::from_rgba8(0x2A, 0x2F, 0x3B, 255),
            )
        } else {
            (
                Color::from_rgba8(0xD9, 0xE0, 0xEC, 255),
                Color::from_rgba8(0xE5, 0xEA, 0xF2, 255),
            )
        };
        fill_v_grad_rrect(v, [x, y, w, h, radius], t0, t1);
    }

    let mut tp = Paint::default();
    tp.set_color(hex_rgba(cx.pal.headroom_tick, 120));
    let (ty, th) = (y.round() + 1.0, (h.round() - 2.0).max(1.0));
    for frac in [0.25_f32, 0.50, 0.75] {
        if let Some(r) = tiny_skia::Rect::from_xywh((x + w * frac).round(), ty, 1.0, th) {
            v.fill_rect(r, &tp, Transform::identity(), None);
        }
    }

    let fw = (w * (rem_pct.clamp(0.0, 100.0) / 100.0) as f32).max(0.0);
    if fw >= 1.5 {
        let (sh, eh) = headroom_palette(cx.pal, level);
        let fr = radius.min(fw * 0.5);
        fill_h_grad_rrect(v, [x, y, fw, h, fr], hex_rgba(sh, 255), hex_rgba(eh, 255));
        let sheen_h = (h * 0.55).max(1.0);
        fill_v_grad_rrect(
            v,
            [x, y, fw, sheen_h, fr.min(sheen_h * 0.5)],
            Color::from_rgba8(255, 255, 255, if cx.is_dark { 42 } else { 56 }),
            Color::from_rgba8(255, 255, 255, 0),
        );
        let gw = (h * 1.4).min(fw);
        if gw >= 1.5 {
            fill_h_grad_rrect(
                v,
                [x + fw - gw, y, gw, h, radius.min(gw * 0.5)],
                Color::from_rgba8(255, 255, 255, 0),
                Color::from_rgba8(255, 255, 255, 88),
            );
        }
    }
    if thresh_pct > 0.0 && thresh_pct < 100.0 {
        let tx = x + w * (thresh_pct as f32 / 100.0);
        let mut pb = PathBuilder::new();
        pb.move_to(tx, y - 1.5);
        pb.line_to(tx, y + h + 1.5);
        if let Some(line) = pb.finish() {
            let mut p = Paint {
                anti_alias: true,
                ..Paint::default()
            };
            p.set_color(hex_rgba(
                headroom_threshold_color(cx.pal, rem_pct, thresh_pct),
                255,
            ));
            v.stroke_path(
                &line,
                &p,
                &Stroke {
                    width: 1.3,
                    ..Stroke::default()
                },
                Transform::identity(),
                None,
            );
        }
    }
}

pub(crate) fn metered_summary_subtext(tokens_str: &str, tok_s: f64, avail_w: f32) -> String {
    if avail_w < 36.0 {
        return String::new();
    }
    let meta_dp = TypeTier::Meta.font_dp();
    let full = format!("{tokens_str} Token · {tok_s:.1} tok/s");
    if estimate_text_width_dp(&full, meta_dp) <= avail_w {
        return full;
    }
    full.split_once(" · ")
        .filter(|(m, _)| estimate_text_width_dp(m, meta_dp) <= avail_w)
        .map_or_else(String::new, |(m, _)| m.to_string())
}

pub(crate) fn stacked_plan_row_geom(
    card_w: f32,
    pad_dp: f32,
    sum_w: f32,
) -> (f32, f32, Option<(f32, f32)>, f32) {
    let (name_x, sum_x) = (pad_dp + 28.0, pad_dp + card_w - 6.0 - sum_w);
    let base_w = (card_w * 0.27).clamp(72.0, 108.0);
    let bar_x = name_x + base_w + 6.0;
    let raw = sum_x - 8.0 - bar_x;
    if raw >= 36.0 {
        (name_x, base_w, Some((bar_x, raw)), sum_x)
    } else {
        (name_x, (sum_x - 6.0 - name_x).max(40.0), None, sum_x)
    }
}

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
    let (vis, overflow, gap) = (spec.visible_rows, spec.overflow_count, 6.0_f32);
    let extra_h = if overflow > 0 { 16.0 } else { 0.0 };
    let row_h = if vis > 0 {
        ((body_h - extra_h - gap * vis.saturating_sub(1) as f32) / vis as f32).clamp(26.0, 36.0)
    } else {
        0.0
    };
    let (title_dp, body_dp, meta_dp) = (
        TypeTier::Title.font_dp(),
        TypeTier::Body.font_dp(),
        TypeTier::Meta.font_dp(),
    );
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
        draw_resolved_icon_dp(
            v,
            renderer.icons,
            IconRef::resolve(&acc.brand_id),
            pad_dp + 8.0,
            ry + (row_h - 16.0) * 0.5,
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
        let summary = format_plan_summary(acc, true);
        let sum_w = (estimate_text_width_dp(&summary, body_dp) * 1.04 + 8.0).clamp(48.0, 148.0);
        let (nx, nw, bar_opt, _) = stacked_plan_row_geom(card_w, pad_dp, sum_w);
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
                cx,
            );
        }
        items.push((
            fit_dp(&acc.name, nw, title_dp),
            nx,
            ry + (row_h - 17.0) * 0.5,
            nw,
            TextRole::BodyBold,
            title_dp,
            text_rgb,
        ));
        let sc = hex_rgb(if acc.last_error.is_some() {
            cx.pal.error
        } else if acc.is_stale {
            cx.pal.warning
        } else {
            cx.pal.text_secondary
        });
        let sum_fit = fit_dp(&summary, sum_w, body_dp);
        let (sx, sw) = trailing_text_x(
            renderer.dwrite.as_ref(),
            &sum_fit,
            TextRole::Numeric,
            body_dp,
            sum_w,
            24.0,
            s,
            pad_dp + card_w - 6.0,
        );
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
    if overflow > 0 {
        let oy = (body_top + vis as f32 * (row_h + gap) - if vis > 0 { 3.0 } else { 0.0 })
            .min(body_top + body_h - 15.0);
        row_hits.push((
            oy as f64,
            (oy + 16.0) as f64,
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

    row_hits.push((
        body_top as f64,
        (body_top + 30.0) as f64,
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
        [pad_dp, body_top, card_w, 30.0],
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
        body_top + 6.0,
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
        items.push((
            sub_txt,
            sx,
            body_top + 9.0,
            smw,
            TextRole::Body,
            meta_dp,
            muted_rgb,
        ));
    }
    if state.card_metered_mode != CardMeteredMode::Stacked || m.accounts.is_empty() {
        return;
    }

    // UI Audit A: 6dp breathing gap matching Stacked Plans (`body_top + 36.0`).
    let list_top = body_top + 36.0;
    let avail_h = (h_dp as f32 - footer_dp - list_top).max(0.0);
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
    if shown_n == 0 && hidden == 0 {
        return;
    }
    let row_h = if shown_n > 0 {
        ((avail_h - ov_h) / shown_n as f32).clamp(24.0, 32.0)
    } else {
        0.0
    };
    let list_h = (shown_n as f32 * row_h + ov_h).min(avail_h.max(ov_h));
    if list_h < 12.0 {
        return;
    }
    draw_l1_module(v, [pad_dp, list_top, card_w, list_h], cx);
    let (seam_rgb, body_dp) = (
        if cx.is_dark {
            (255, 255, 255)
        } else {
            (15, 23, 42)
        },
        TypeTier::Body.font_dp(),
    );
    for (i, ma) in m.accounts.iter().take(shown_n).enumerate() {
        let (ry, id) = (list_top + i as f32 * row_h, CardControlId::metered_row(i));
        if i > 0 {
            draw_h_fading_line(
                v,
                (pad_dp + 8.0) * s,
                ry * s,
                (card_w - 16.0) * s,
                seam_rgb,
                18,
            );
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
            draw_h_fading_line(
                v,
                (pad_dp + 8.0) * s,
                oy * s,
                (card_w - 16.0) * s,
                seam_rgb,
                18,
            );
        }
        row_hits.push((
            oy as f64,
            (oy + ov_h) as f64,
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

#[allow(clippy::too_many_arguments)]
pub(crate) fn compute_resize_step(
    min_px: [i32; 2],
    work: (i32, i32, i32, i32),
    cur_px: [i32; 2],
    cur_h_dp: f64,
    dh: f64,
    w_dp: f64,
    scale: f64,
    flags: [bool; 2],
) -> ([i32; 2], Option<[i32; 2]>) {
    let ([min_w, min_h], [cw0, ch0], [pres, force_h]) = (min_px, cur_px, flags);
    let (ww, wh) = ((work.2 - work.0).max(1), (work.3 - work.1).max(1));
    let th = ((dh * scale).round() as i32).clamp(min_h, wh);
    let tw = ((w_dp * scale).ceil() as i32).min(ww);
    let need_h = if force_h {
        ch0 <= 0 || th != ch0
    } else {
        (dh - cur_h_dp).abs() > 0.75
    };
    let need = if !pres || need_h || (cw0 > 0 && cw0 < min_w) {
        let cw = if pres && cw0 > 0 { cw0 } else { tw }.max(min_w).min(ww);
        (!pres || cw != cw0 || th != ch0).then_some([cw, th])
    } else {
        None
    };
    ([tw, th], need)
}
