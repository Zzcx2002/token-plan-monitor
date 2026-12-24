#![forbid(unsafe_code)]

//! Shared soft outer drop-shadow & coordinate helpers for `WS_EX_LAYERED` surfaces.
//! Uses 8 concentric alpha `tiny-skia` rounded rects (zero blur crate, `< 0.25ms`/frame).

use tiny_skia::{Color, PixmapMut};

use crate::render::canvas::fill_rounded_rect;

pub const ISLAND_SHADOW_PAD_DP: f64 = 12.0;
pub const POPUP_SHADOW_PAD_DP: f64 = 12.0;

#[derive(Debug, Clone, Copy)]
pub struct ShadowSpec {
    pub y_off_dp: f64,
    pub max_alpha: f32,
}

pub const fn island_shadow_spec(is_dark: bool) -> ShadowSpec {
    ShadowSpec {
        y_off_dp: 2.0,
        max_alpha: if is_dark { 0.27 } else { 0.14 },
    }
}

pub const fn popup_shadow_spec(is_dark: bool) -> ShadowSpec {
    ShadowSpec {
        y_off_dp: 3.0,
        max_alpha: if is_dark { 0.40 } else { 0.16 },
    }
}

pub fn pad_px(pad_dp: f64, scale: f64) -> i32 {
    (pad_dp * scale.max(0.5)).round().max(2.0) as i32
}

pub const fn window_pos_from_content(content_xy: (i32, i32), pad: i32) -> (i32, i32) {
    (content_xy.0 - pad, content_xy.1 - pad)
}

#[cfg(test)]
pub const fn content_pos_from_window(win_xy: (i32, i32), pad: i32) -> (i32, i32) {
    (win_xy.0 + pad, win_xy.1 + pad)
}

pub const fn content_hit_pt(win_pt: (i32, i32), pad: i32) -> (i32, i32) {
    (win_pt.0 - pad, win_pt.1 - pad)
}

/// True when window-relative `(x, y)` lies inside the rounded visual content body.
pub fn inside_content_rrect(x: i32, y: i32, cw: i32, ch: i32, pad: i32, radius_px: f32) -> bool {
    let lx = (x - pad) as f32;
    let ly = (y - pad) as f32;
    let (w, h) = (cw.max(0) as f32, ch.max(0) as f32);
    if lx < 0.0 || ly < 0.0 || lx >= w || ly >= h {
        return false;
    }
    let r = radius_px.clamp(0.0, (w * 0.5).min(h * 0.5));
    let dx = (r - lx).max(lx - (w - r)).max(0.0);
    let dy = (r - ly).max(ly - (h - r)).max(0.0);
    dx * dx + dy * dy <= r * r + 0.5
}

/// Draw 8 concentric rounded-rect shadow layers while keeping the outermost `1px` ring `alpha == 0`.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub fn draw_layered_shadow(
    view: &mut PixmapMut<'_>,
    content_w: u32,
    content_h: u32,
    pad: i32,
    radius_px: f32,
    scale: f32,
    spec: ShadowSpec,
) {
    if content_w == 0 || content_h == 0 || pad <= 1 {
        return;
    }
    let p = pad as f32;
    let cw = content_w as f32;
    let ch = content_h as f32;
    let tw = cw + p * 2.0;
    let th = ch + p * 2.0;
    // Keep all layers >= 1.5px inside canvas bounds so AA feathering leaves outer 1px alpha == 0.
    let safe_min = 1.5_f32;
    let avail = (p - safe_min).max(0.0);
    let y_off = (spec.y_off_dp as f32 * scale.max(0.5)).clamp(0.0, avail);
    const LAYERS: [(f32, f32); 8] = [
        (0.94, 0.05),
        (0.82, 0.08),
        (0.70, 0.11),
        (0.58, 0.14),
        (0.46, 0.17),
        (0.34, 0.21),
        (0.23, 0.25),
        (0.12, 0.30),
    ];
    for (spread_frac, alpha_w) in LAYERS {
        let spread = avail * spread_frac;
        let oy = y_off * (1.0 - 0.35 * spread_frac);
        let l = (p - spread).max(safe_min);
        let t = (p - spread + oy).max(safe_min);
        let r = (p + cw + spread).min(tw - safe_min);
        let b = (p + ch + spread + oy).min(th - safe_min);
        let a = (spec.max_alpha * alpha_w * 255.0).round().clamp(1.0, 255.0) as u8;
        fill_rounded_rect(
            view,
            l,
            t,
            (r - l).max(0.0),
            (b - t).max(0.0),
            radius_px + spread * 0.75,
            Color::from_rgba8(0, 0, 0, a),
        );
    }
}
