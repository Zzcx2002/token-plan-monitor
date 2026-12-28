#![forbid(unsafe_code)]

//! Wave R10C DesktopCard compact stale label (`"缓存 · HH:MM"`) and borderless soft amber
//! `"重置待确认"` pill (`18dp` high, zero `"后重置"` suffix).

use tiny_skia::PixmapMut;
use tpm_core::presentation::parse_hex_rgb;

use crate::collector_plan_view::{
    compact_updated_hint_from_plan, format_reset_after, RESET_PENDING_LABEL, RESET_PENDING_LONG,
};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
use crate::render::canvas::fill_rounded_rect;
use crate::render::layout_kit::TypeTier;
use crate::render::surface_tokens::{
    rgba_color, AMBER_PILL_BG_DARK, AMBER_PILL_BG_LIGHT, AMBER_PILL_FG_DARK, AMBER_PILL_FG_LIGHT,
};
use crate::state::{PlanAccountView, WindowQuotaView};
use crate::surfaces::card_chips::{put_c, CardCx};
use crate::surfaces::{hex_rgb, trailing_text_x, TextRow};
use crate::win32_sys::dwrite::{DWriteEngine, TextRole};

pub(crate) fn is_reset_pending(w: &WindowQuotaView) -> bool {
    w.risk == RESET_PENDING_LABEL
        || w.reset_label.trim() == RESET_PENDING_LABEL
        || w.reset_label.trim() == RESET_PENDING_LONG
}

fn card_amber_colors(is_dark: bool) -> (tiny_skia::Color, (u8, u8, u8)) {
    if is_dark {
        let fg = parse_hex_rgb(AMBER_PILL_FG_DARK).unwrap_or((255, 190, 99));
        (rgba_color(AMBER_PILL_BG_DARK), fg)
    } else {
        let fg = parse_hex_rgb(AMBER_PILL_FG_LIGHT).unwrap_or((146, 64, 14));
        (rgba_color(AMBER_PILL_BG_LIGHT), fg)
    }
}

/// Draw compact `"缓存 · HH:MM"` (`10.5dp`, `text_tertiary`) right-aligned at `right_edge_dp`.
/// Returns consumed width (including zero if hidden for lack of space).
pub(crate) fn draw_card_stale_badge(
    items: &mut Vec<TextRow>,
    acc: &PlanAccountView,
    right_edge_dp: f32,
    hdr_y: f32,
    max_w: f32,
    cx: CardCx<'_>,
) -> f32 {
    let Some(lbl) = compact_updated_hint_from_plan(acc) else {
        return 0.0;
    };
    let font_dp = 10.5_f32;
    let w = estimate_text_width_dp(&lbl, font_dp) + 2.0;
    let (draw_lbl, draw_w) = if w <= max_w {
        (lbl, w)
    } else {
        let short = "缓存".to_string();
        let sw = estimate_text_width_dp(&short, font_dp) + 2.0;
        if sw <= max_w {
            (short, sw)
        } else {
            return 0.0;
        }
    };
    items.push((
        draw_lbl,
        right_edge_dp - draw_w,
        hdr_y + 2.0,
        draw_w + 2.0,
        TextRole::Numeric,
        font_dp,
        hex_rgb(cx.pal.text_tertiary),
    ));
    draw_w
}

/// Draw a borderless soft amber `"重置待确认"` pill (`18dp` high) on DesktopCard.
/// `align`: `0` = left-aligned (`x_anchor_dp`), `1` = centered, `2` = right-aligned.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_card_reset_pending_pill(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    x_anchor_dp: f32,
    y_dp: f32,
    max_w_dp: f32,
    align: u8,
    cx: CardCx<'_>,
) -> f32 {
    let font_dp = 10.5_f32;
    let pill_w =
        (estimate_text_width_dp(RESET_PENDING_LABEL, font_dp) + 12.0).min(max_w_dp.max(54.0));
    let pill_h = 18.0_f32;
    let px = match align {
        0 => x_anchor_dp,
        1 => x_anchor_dp - pill_w * 0.5,
        _ => x_anchor_dp - pill_w,
    };
    let (bg, fg) = card_amber_colors(cx.is_dark);
    fill_rounded_rect(
        v,
        px * cx.s,
        y_dp * cx.s,
        pill_w * cx.s,
        pill_h * cx.s,
        9.0 * cx.s,
        bg,
    );
    put_c(
        items,
        mask,
        RESET_PENDING_LABEL.to_string(),
        [px, y_dp + 2.0, pill_w],
        TextRole::BodyBold,
        font_dp,
        fg,
    );
    pill_w
}

/// Draw either the `18dp` soft amber `"重置待确认"` pill or normalized reset text in a bar slot.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_card_bar_reset(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    dwrite: Option<&DWriteEngine>,
    wq: &WindowQuotaView,
    geom: [f32; 5], // [sx, sw, py, pw, iw]
    show_rst: bool,
    cx: CardCx<'_>,
    mut_c: (u8, u8, u8),
) {
    let [sx, sw, py, pw, iw] = geom;
    let mdp = TypeTier::Meta.font_dp();
    if is_reset_pending(wq) {
        if sw < 156.0 {
            if show_rst {
                draw_card_reset_pending_pill(v, items, mask, sx + 10.0, py + 20.0, iw, 0, cx);
            }
        } else {
            draw_card_reset_pending_pill(
                v,
                items,
                mask,
                sx + sw - 10.0,
                py + 2.0,
                (sw - 24.0 - pw).max(58.0),
                2,
                cx,
            );
        }
        return;
    }
    let rmeta = format_reset_after(&wq.reset_label);
    if rmeta.is_empty() {
        return;
    }
    if sw < 156.0 {
        if show_rst {
            items.push((
                fit_dp(&rmeta, iw, mdp),
                sx + 10.0,
                py + 20.0,
                iw,
                TextRole::Body,
                mdp,
                mut_c,
            ));
        }
    } else {
        let raw_mrw = (sw - 26.0 - pw).max(36.0);
        let mrw = if raw_mrw >= 48.0 {
            (raw_mrw / 16.0).floor() * 16.0
        } else {
            36.0
        };
        let fr = fit_dp(&rmeta, mrw, mdp);
        let (rx, rmw) = trailing_text_x(
            dwrite,
            &fr,
            TextRole::Body,
            mdp,
            mrw,
            20.0,
            cx.s,
            sx + sw - 10.0,
        );
        items.push((fr, rx, py + 6.0, rmw, TextRole::Body, mdp, mut_c));
    }
}
