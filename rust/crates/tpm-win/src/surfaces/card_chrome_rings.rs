#![forbid(unsafe_code)]

//! Ring card body renderer extracted from `card_chrome.rs` to keep every file `<= 600 LOC`.

use std::f32::consts::PI;
use tiny_skia::{Color, LineCap, Paint, Path, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::{
    adaptive_ring_card_layout, display_remaining, headroom_level, headroom_palette,
    headroom_threshold_color, parse_hex_rgb, HeadroomLevel,
};

use super::card::card_anim::CardControlId;
use super::card_chips::{
    draw_l1_active_slot_uniform, draw_l1_interactive, put_c, window_has_real_risk, CardCx,
};
use super::card_render::{draw_card_account_subheader, format_reset_after};
use super::{hex_rgb, hex_rgba, TextRow};
use crate::main_window::controls::fit_dp;
use crate::render::gradients::draw_chord_ring_grad;
use crate::render::layout_kit::{format_pct_rounded, TypeTier};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const fn ring_max_count(w_dp: f64) -> usize {
    if w_dp < 360.0 {
        2
    } else if w_dp < 460.0 {
        3
    } else {
        4
    }
}

fn stroke_s(v: &mut PixmapMut<'_>, path: &Path, c: Color, w: f32, cap: LineCap) {
    let mut p = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    p.set_color(c);
    v.stroke_path(
        path,
        &p,
        &Stroke {
            width: w,
            line_cap: cap,
            ..Stroke::default()
        },
        Transform::identity(),
        None,
    );
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_ring_card_body(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    acc: &crate::state::PlanAccountView,
    icons: &crate::render::brand_icons::BrandIconPool,
    cx: CardCx<'_>,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    show_agents: bool,
) {
    let (text_rgb, muted_rgb, s) = (hex_rgb(cx.pal.text), hex_rgb(cx.pal.muted), cx.s);
    let vis_rings = acc.windows.len().min(ring_max_count(w_dp));
    let has_risk = acc.windows.iter().take(vis_rings).any(window_has_real_risk);
    let layout =
        adaptive_ring_card_layout(w_dp, h_dp, vis_rings.max(1), false, show_agents, has_risk);
    let extra = acc.windows.len().saturating_sub(vis_rings);
    draw_card_account_subheader(v, items, mask, acc, icons, cx, w_dp, pad_dp, extra);
    let (cy0, cw) = (52.0_f32, (w_dp as f32 - pad_dp * 2.0).max(80.0));
    let ch = (h_dp as f32 - if show_agents { 34.0 } else { 8.0 } - cy0).max(60.0);
    let mut worst_lvl: Option<HeadroomLevel> = None;
    for wq in acc.windows.iter().take(vis_rings) {
        let lvl = headroom_level(wq.used_percent, &wq.tone, &wq.risk, wq.threshold_percent);
        if matches!(lvl, HeadroomLevel::Critical) {
            worst_lvl = Some(lvl);
            break;
        } else if matches!(lvl, HeadroomLevel::Tight) {
            worst_lvl = Some(lvl);
        }
    }
    if let Some(wl) = worst_lvl {
        draw_l1_active_slot_uniform(v, [pad_dp, cy0, cw, ch], wl, CardControlId::PlanRow0, cx);
    } else {
        let cs = (cx.pal.card_top, cx.pal.card_bottom);
        draw_l1_interactive(v, [pad_dp, cy0, cw, ch], cs, CardControlId::PlanRow0, cx);
    }
    let mut tc = |t: String, xyw: [f32; 3], role, dp, c| put_c(items, mask, t, xyw, role, dp, c);
    if acc.windows.is_empty() {
        let msg = acc.last_error.as_deref().unwrap_or("暂无窗口配额数据");
        let col = if acc.last_error.is_some() {
            hex_rgb(cx.pal.error)
        } else {
            muted_rgb
        };
        let bdp = TypeTier::Body.font_dp();
        tc(
            fit_dp(msg, cw - 16.0, bdp),
            [pad_dp + 8.0, cy0 + (ch - 16.0) * 0.5, cw - 16.0],
            TextRole::Body,
            bdp,
            col,
        );
        return;
    }

    let total = vis_rings.max(1);
    let diam_dp = (ch - 32.0).clamp(52.0, 74.0).min(layout.diameter as f32);
    let stroke_px = layout.stroke as f32 * s;
    let kpi_dp = if diam_dp < 56.0 {
        TypeTier::HeroRingCompact.font_dp()
    } else {
        TypeTier::HeroRing.font_dp()
    };
    let (meta_dp, cy_dp, col_w) = (
        TypeTier::Meta.font_dp(),
        cy0 + ((ch - 18.0 - diam_dp) * 0.5).max(6.0) + diam_dp * 0.5,
        (cw - 8.0) / total as f32,
    );
    for (i, wq) in acc.windows.iter().take(vis_rings).enumerate() {
        let cx_dp = if total == 1 {
            (w_dp * 0.5) as f32
        } else {
            layout.centers.get(i).copied().unwrap_or(w_dp * 0.5) as f32
        };
        let rem = cx.pose.quota_rem(i, display_remaining(wq.used_percent));
        let lvl = headroom_level(wq.used_percent, &wq.tone, &wq.risk, wq.threshold_percent);
        let (rcx, rcy, r) = (
            cx_dp * s,
            cy_dp * s,
            ((diam_dp * s - stroke_px) * 0.5).max(4.0),
        );
        if let Some(bg) = PathBuilder::from_circle(rcx, rcy, r) {
            let bg_c = hex_rgba(
                if rem <= 0.0 {
                    cx.pal.depleted_trough
                } else {
                    cx.pal.trough
                },
                255,
            );
            stroke_s(v, &bg, bg_c, stroke_px, LineCap::Butt);
        }
        let pct = rem.clamp(0.0, 100.0) as f32;
        if pct > 0.2 {
            let (sh, eh) = headroom_palette(cx.pal, lvl);
            let cols = [
                parse_hex_rgb(sh).unwrap_or((0, 122, 255)),
                parse_hex_rgb(eh).unwrap_or((64, 156, 255)),
            ];
            draw_chord_ring_grad(v, [rcx, rcy, r, -90.0, pct * 3.6, stroke_px], cols);
        }
        if wq.threshold_percent > 0.0 && wq.threshold_percent < 100.0 {
            let (sy, sx) = ((-90.0 + wq.threshold_percent as f32 * 3.6) * PI / 180.0).sin_cos();
            let (r0, r1) = (r - stroke_px * 0.52, r + stroke_px * 0.52);
            let mut pb = PathBuilder::new();
            pb.move_to(rcx + r0 * sx, rcy + r0 * sy);
            pb.line_to(rcx + r1 * sx, rcy + r1 * sy);
            if let Some(tick) = pb.finish() {
                let tc_hex = headroom_threshold_color(cx.pal, rem, wq.threshold_percent);
                stroke_s(v, &tick, hex_rgba(tc_hex, 255), 1.3, LineCap::Round);
            }
        }
        put_c(
            items,
            mask,
            format_pct_rounded(rem),
            [cx_dp - diam_dp * 0.5, cy_dp - kpi_dp * 0.66, diam_dp],
            TextRole::NumericBold,
            kpi_dp,
            text_rgb,
        );
        if super::card_render::card_offline::is_reset_pending(wq) {
            let max_w = (col_w - 4.0).max(58.0);
            super::card_render::card_offline::draw_card_reset_pending_pill(
                v,
                items,
                mask,
                cx_dp,
                cy_dp + diam_dp * 0.5 + 3.0,
                max_w,
                1,
                cx,
            );
        } else {
            let reset_after = format_reset_after(&wq.reset_label);
            let reset_txt = if reset_after.is_empty() {
                wq.label.clone()
            } else {
                format!("{} · {}", wq.label, reset_after)
            };
            let rst_w = (col_w - 4.0).max(48.0);
            let rx = (cx_dp - rst_w * 0.5).clamp(pad_dp + 2.0, pad_dp + cw - rst_w - 2.0);
            put_c(
                items,
                mask,
                fit_dp(&reset_txt, rst_w, meta_dp),
                [rx, cy_dp + diam_dp * 0.5 + 4.0, rst_w],
                TextRole::Body,
                meta_dp,
                muted_rgb,
            );
        }
    }
}
