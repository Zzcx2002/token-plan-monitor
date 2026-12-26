#![forbid(unsafe_code)]

//! `tiny-skia` anti-aliased primitives + vertical card layout helper.

use std::f32::consts::PI;

use tiny_skia::{Color, FillRule, LineCap, Paint, Path, PathBuilder, PixmapMut, Stroke, Transform};
#[cfg(feature = "bench-harness")]
use tiny_skia::{GradientStop, LinearGradient, Point, SpreadMode};
use tpm_core::presentation::{
    chrome_button_size, headroom_palette, headroom_threshold_color, mix_rgb, parse_hex_rgb,
    HeadroomLevel, SemanticPalette,
};

use super::icons::{draw_chrome_glyph, draw_theme_icon, ChromeGlyphKind, ThemeIconKind};

/// Parse `#RRGGBB` to opaque `tiny_skia::Color`.
pub fn hex_color(hex: &str, alpha: u8) -> Color {
    let (r, g, b) = parse_hex_rgb(hex).unwrap_or((128, 128, 128));
    Color::from_rgba8(r, g, b, alpha)
}

pub fn rgb_color(rgb: (u8, u8, u8), alpha: u8) -> Color {
    Color::from_rgba8(rgb.0, rgb.1, rgb.2, alpha)
}

/// Build an anti-aliased rounded rectangle path using cubic bezier corner arcs.
#[inline(never)]
pub fn rounded_rect_path(x: f32, y: f32, w: f32, h: f32, radius: f32) -> Option<Path> {
    if w <= 0.0 || h <= 0.0 {
        return None;
    }
    let r = radius.clamp(0.0, (w * 0.5).min(h * 0.5));
    let k = 0.552_284_8 * r;
    let mut pb = PathBuilder::new();
    if r <= 0.01 {
        pb.push_rect(tiny_skia::Rect::from_xywh(x, y, w, h)?);
        return pb.finish();
    }
    let right = x + w;
    let bottom = y + h;
    pb.move_to(x + r, y);
    pb.line_to(right - r, y);
    pb.cubic_to(right - r + k, y, right, y + r - k, right, y + r);
    pb.line_to(right, bottom - r);
    pb.cubic_to(
        right,
        bottom - r + k,
        right - r + k,
        bottom,
        right - r,
        bottom,
    );
    pb.line_to(x + r, bottom);
    pb.cubic_to(x + r - k, bottom, x, bottom - r + k, x, bottom - r);
    pb.line_to(x, y + r);
    pb.cubic_to(x, y + r - k, x + r - k, y, x + r, y);
    pb.close();
    pb.finish()
}

#[inline(never)]
pub fn fill_rounded_rect(
    pixmap: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    radius: f32,
    color: Color,
) {
    if w <= 0.0 || h <= 0.0 {
        return;
    }
    let mut paint = Paint::default();
    paint.set_color(color);
    if radius <= 0.01 {
        paint.anti_alias = false;
        if let Some(rect) = tiny_skia::Rect::from_xywh(x, y, w, h) {
            pixmap.fill_rect(rect, &paint, Transform::identity(), None);
        }
        return;
    }
    let Some(path) = rounded_rect_path(x, y, w, h, radius) else {
        return;
    };
    paint.anti_alias = true;
    pixmap.fill_path(
        &path,
        &paint,
        FillRule::Winding,
        Transform::identity(),
        None,
    );
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub fn stroke_rounded_rect(
    pixmap: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    radius: f32,
    stroke_w: f32,
    color: Color,
) {
    let inset = stroke_w * 0.5;
    let Some(path) = rounded_rect_path(
        x + inset,
        y + inset,
        w - stroke_w,
        h - stroke_w,
        (radius - inset).max(0.0),
    ) else {
        return;
    };
    let mut paint = Paint::default();
    paint.set_color(color);
    paint.anti_alias = true;
    let stroke = Stroke {
        width: stroke_w,
        ..Stroke::default()
    };
    pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

/// Draw a filled rounded card with a crisp `1px` theme border using a single path allocation.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub fn draw_card(
    pixmap: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    radius: f32,
    fill: Color,
    border: Color,
) {
    if w <= 1.0 || h <= 1.0 {
        return;
    }
    let Some(path) = rounded_rect_path(x + 0.5, y + 0.5, w - 1.0, h - 1.0, (radius - 0.5).max(0.0))
    else {
        return;
    };
    // Track 2 light-only subtle card shadow (`1px Y rgba(20,23,31,0.045)`); dark strictly 0.
    let lum = 0.2126 * fill.red() + 0.7152 * fill.green() + 0.0722 * fill.blue();
    if lum > 0.5 {
        fill_rounded_rect(
            pixmap,
            x,
            y + 1.0,
            w,
            h,
            radius,
            Color::from_rgba8(20, 23, 31, 11),
        );
    }
    let mut paint = Paint::default();
    paint.set_color(fill);
    paint.anti_alias = true;
    pixmap.fill_path(
        &path,
        &paint,
        FillRule::Winding,
        Transform::identity(),
        None,
    );
    paint.set_color(border);
    let stroke = Stroke {
        width: 1.0,
        ..Stroke::default()
    };
    pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

/// Draw a filled circle centered at `(cx, cy)`.
pub fn fill_circle(pixmap: &mut PixmapMut<'_>, cx: f32, cy: f32, r: f32, color: Color) {
    if r <= 0.0 {
        return;
    }
    let Some(path) = PathBuilder::from_circle(cx, cy, r) else {
        return;
    };
    let mut paint = Paint::default();
    paint.set_color(color);
    paint.anti_alias = true;
    pixmap.fill_path(
        &path,
        &paint,
        FillRule::Winding,
        Transform::identity(),
        None,
    );
}

/// Build an open circular arc path centered at `(cx, cy)` with angles in degrees.
pub fn arc_path(cx: f32, cy: f32, r: f32, start_deg: f32, sweep_deg: f32) -> Option<Path> {
    if r <= 0.0 || sweep_deg.abs() < 0.1 {
        return None;
    }
    let clamped = sweep_deg.clamp(-359.9, 359.9);
    let segments = ((clamped.abs() / 45.0).ceil() as usize).max(1);
    let step = clamped / segments as f32;
    let mut pb = PathBuilder::new();
    for i in 0..segments {
        let a0 = (start_deg + step * i as f32) * PI / 180.0;
        let a1 = (start_deg + step * (i + 1) as f32) * PI / 180.0;
        let da = a1 - a0;
        let k = (4.0 / 3.0) * (da * 0.25).tan();
        let (s0, c0) = a0.sin_cos();
        let (s1, c1) = a1.sin_cos();
        let p0x = cx + r * c0;
        let p0y = cy + r * s0;
        if i == 0 {
            pb.move_to(p0x, p0y);
        }
        pb.cubic_to(
            p0x - k * r * s0,
            p0y + k * r * c0,
            cx + r * c1 + k * r * s1,
            cy + r * s1 - k * r * c1,
            cx + r * c1,
            cy + r * s1,
        );
    }
    pb.finish()
}

/// Draw a `QuotaRing` starting at `-90°` (12 o'clock), sweeping clockwise.
#[cfg(feature = "bench-harness")]
#[allow(clippy::too_many_arguments)]
pub fn draw_quota_ring(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    diameter: f32,
    stroke_w: f32,
    remaining_pct: f64,
    threshold_pct: f64,
    level: HeadroomLevel,
    palette: &SemanticPalette,
) {
    let r = ((diameter - stroke_w) * 0.5).max(4.0);
    let trough_hex = if remaining_pct <= 0.0 {
        palette.depleted_trough
    } else {
        palette.trough
    };
    if let Some(bg) = PathBuilder::from_circle(cx, cy, r) {
        let mut paint = Paint::default();
        paint.set_color(hex_color(trough_hex, 255));
        paint.anti_alias = true;
        let stroke = Stroke {
            width: stroke_w,
            ..Stroke::default()
        };
        pixmap.stroke_path(&bg, &paint, &stroke, Transform::identity(), None);
    }

    let pct = remaining_pct.clamp(0.0, 100.0) as f32;
    let (start_hex, end_hex) = headroom_palette(palette, level);
    let start_rgb = parse_hex_rgb(start_hex).unwrap_or((0, 122, 255));
    let end_rgb = parse_hex_rgb(end_hex).unwrap_or((64, 156, 255));
    if pct > 0.2 {
        let sweep = pct * 3.6;
        if let Some(path) = arc_path(cx, cy, r, -90.0, sweep) {
            let mut paint = Paint {
                anti_alias: true,
                ..Paint::default()
            };
            if let Some(grad) = LinearGradient::new(
                Point::from_xy(cx - r, cy - r),
                Point::from_xy(cx + r, cy + r),
                vec![
                    GradientStop::new(0.0, rgb_color(start_rgb, 255)),
                    GradientStop::new(1.0, rgb_color(end_rgb, 255)),
                ],
                SpreadMode::Pad,
                Transform::identity(),
            ) {
                paint.shader = grad;
            } else {
                paint.set_color(rgb_color(end_rgb, 255));
            }
            let stroke = Stroke {
                width: stroke_w,
                line_cap: LineCap::Round,
                ..Stroke::default()
            };
            pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
        }
        // Bright front bead at `0.24 * stroke_w`.
        let end_rad = (-90.0 + sweep) * PI / 180.0;
        let (sy, sx) = end_rad.sin_cos();
        let bead_rgb = mix_rgb(end_rgb, (255, 255, 255), 0.55);
        fill_circle(
            pixmap,
            cx + r * sx,
            cy + r * sy,
            (stroke_w * 0.24).max(1.2),
            rgb_color(bead_rgb, 255),
        );
    }

    // Radial threshold tick mark.
    if threshold_pct > 0.0 && threshold_pct < 100.0 {
        let angle = (-90.0 + threshold_pct as f32 * 3.6) * PI / 180.0;
        let (sy, sx) = angle.sin_cos();
        let inner = r - stroke_w * 0.52;
        let outer = r + stroke_w * 0.52;
        let mut pb = PathBuilder::new();
        pb.move_to(cx + inner * sx, cy + inner * sy);
        pb.line_to(cx + outer * sx, cy + outer * sy);
        if let Some(tick) = pb.finish() {
            let mut paint = Paint::default();
            paint.set_color(hex_color(
                headroom_threshold_color(palette, remaining_pct, threshold_pct),
                255,
            ));
            paint.anti_alias = true;
            let stroke = Stroke {
                width: 1.3,
                line_cap: LineCap::Round,
                ..Stroke::default()
            };
            pixmap.stroke_path(&tick, &paint, &stroke, Transform::identity(), None);
        }
    }
}

/// Draw a capsule headroom progress bar with 25%/50%/75% ticks and threshold line.
#[allow(clippy::too_many_arguments)]
pub fn draw_progress_bar(
    pixmap: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    remaining_pct: f64,
    threshold_pct: f64,
    level: HeadroomLevel,
    palette: &SemanticPalette,
) {
    let radius = h * 0.5;
    let trough_hex = if remaining_pct <= 0.0 {
        palette.depleted_trough
    } else {
        palette.trough
    };
    fill_rounded_rect(pixmap, x, y, w, h, radius, hex_color(trough_hex, 255));

    // Quarter ticks (pixel-snapped axis-aligned fast path; avoids tiny-skia hairline_aa assert).
    let mut tick_paint = Paint::default();
    tick_paint.set_color(hex_color(palette.headroom_tick, 220));
    let ty = y.round();
    let th = h.round().max(1.0);
    for frac in [0.25_f32, 0.50, 0.75] {
        let tx = (x + w * frac).round();
        if let Some(rect) = tiny_skia::Rect::from_xywh(tx, ty, 1.0, th) {
            pixmap.fill_rect(rect, &tick_paint, Transform::identity(), None);
        }
    }

    let pct = (remaining_pct.clamp(0.0, 100.0) / 100.0) as f32;
    let fw = (w * pct).max(0.0);
    if fw >= 1.5 {
        let (start_hex, end_hex) = headroom_palette(palette, level);
        let start_rgb = parse_hex_rgb(start_hex).unwrap_or((0, 122, 255));
        let end_rgb = parse_hex_rgb(end_hex).unwrap_or((64, 156, 255));
        super::gradients::fill_h_grad_rrect(
            pixmap,
            [x, y, fw, h, radius.min(fw * 0.5)],
            rgb_color(start_rgb, 255),
            rgb_color(end_rgb, 255),
        );
        // Bright 2px end cap.
        let cap_rgb = mix_rgb(end_rgb, (255, 255, 255), 0.68);
        fill_circle(
            pixmap,
            (x + fw - h * 0.4).max(x + 1.0),
            y + h * 0.5,
            (h * 0.25).max(1.0),
            rgb_color(cap_rgb, 235),
        );
    }

    if threshold_pct > 0.0 && threshold_pct < 100.0 {
        let tx = x + w * (threshold_pct as f32 / 100.0);
        let mut pb = PathBuilder::new();
        pb.move_to(tx, y - 1.5);
        pb.line_to(tx, y + h + 1.5);
        if let Some(line) = pb.finish() {
            let mut paint = Paint::default();
            paint.set_color(hex_color(
                headroom_threshold_color(palette, remaining_pct, threshold_pct),
                255,
            ));
            paint.anti_alias = true;
            let stroke = Stroke {
                width: 1.5,
                line_cap: LineCap::Round,
                ..Stroke::default()
            };
            pixmap.stroke_path(&line, &paint, &stroke, Transform::identity(), None);
        }
    }
}

/// Interactive state for Track 2 titlebar control keys.
#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ControlState {
    Normal,
    Hover,
    Pressed,
}

/// Render Track 2 titlebar control cluster (optional Close / Minimize / Maximize + Theme button).
#[allow(clippy::too_many_arguments)]
#[cfg_attr(not(feature = "bench-harness"), allow(dead_code))]
pub fn draw_titlebar_controls(
    pixmap: &mut PixmapMut<'_>,
    window_w: f32,
    scale: f32,
    palette: &SemanticPalette,
    is_dark: bool,
    show_min_max: bool,
    show_close: bool,
    min_state: ControlState,
    max_state: ControlState,
    close_state: ControlState,
    theme_state: ControlState,
) {
    let m = chrome_button_size((window_w / scale.max(0.5)) as f64);
    let bw = m.width_dp as f32 * scale;
    let bh = m.height_dp as f32 * scale;
    let right_x = window_w;
    let glyphs: Vec<(ChromeGlyphKind, ControlState, bool)> = match (show_close, show_min_max) {
        (true, true) => vec![
            (ChromeGlyphKind::Close, close_state, true),
            (ChromeGlyphKind::Maximize, max_state, false),
            (ChromeGlyphKind::Minimize, min_state, false),
        ],
        (true, false) => vec![(ChromeGlyphKind::Close, close_state, true)],
        (false, _) => Vec::new(),
    };
    let slots = glyphs.len() as f32;
    for (idx, (kind, state, is_close)) in glyphs.into_iter().enumerate() {
        let bx = right_x - (idx as f32 + 1.0) * bw;
        let (bg, fg) = match (is_close, state) {
            (true, ControlState::Hover) => (
                Some(hex_color(palette.chrome_close_hover, 255)),
                hex_color(palette.chrome_close_fg, 255),
            ),
            (true, ControlState::Pressed) => (
                Some(hex_color(palette.chrome_close_pressed, 255)),
                hex_color(palette.chrome_close_fg, 255),
            ),
            (false, ControlState::Hover) => (
                Some(hex_color(palette.hover, 255)),
                hex_color(palette.text, 255),
            ),
            (false, ControlState::Pressed) => (
                Some(hex_color(palette.pressed, 255)),
                hex_color(palette.text, 255),
            ),
            _ => (None, hex_color(palette.text, 255)),
        };
        if let Some(fill) = bg {
            fill_rounded_rect(pixmap, bx, 0.0, bw, bh, 0.0, fill);
        }
        draw_chrome_glyph(pixmap, bx + bw * 0.5, bh * 0.5, 10.0 * scale, kind, fg);
    }

    draw_theme_button_only(
        pixmap,
        right_x - slots * bw,
        bh,
        window_w,
        scale,
        palette,
        is_dark,
        theme_state,
    );
}

/// Standalone theme switch button (`28×26dp`, `4dp` radius), usable without titlebar cluster.
#[cfg_attr(not(feature = "bench-harness"), allow(dead_code))]
#[allow(clippy::too_many_arguments)]
pub fn draw_theme_button_only(
    pixmap: &mut PixmapMut<'_>,
    anchor_right_px: f32,
    cluster_h_px: f32,
    window_w_px: f32,
    scale: f32,
    palette: &SemanticPalette,
    is_dark: bool,
    theme_state: ControlState,
) {
    let m = chrome_button_size((window_w_px / scale.max(0.5)) as f64);
    let tw = m.theme_width_dp as f32 * scale;
    let th = m.theme_height_dp as f32 * scale;
    let tr = m.theme_radius_dp as f32 * scale;
    let tx = anchor_right_px - tw - 4.0 * scale;
    let ty = (cluster_h_px - th) * 0.5;
    let t_bg = match theme_state {
        ControlState::Hover => Some(hex_color(palette.hover, 255)),
        ControlState::Pressed => Some(hex_color(palette.pressed, 255)),
        ControlState::Normal => None,
    };
    if let Some(fill) = t_bg {
        fill_rounded_rect(pixmap, tx, ty, tw, th, tr, fill);
    }
    draw_theme_icon(
        pixmap,
        tx + tw * 0.5,
        ty + th * 0.5,
        14.0 * scale,
        if is_dark {
            ThemeIconKind::Dark
        } else {
            ThemeIconKind::Light
        },
        hex_color(palette.text, 255),
    );
}

/// Pure Win11 minimize/maximize/close caption buttons (`states = [min, max, close]`, no theme button).
pub fn draw_window_caption_buttons(
    pm: &mut PixmapMut<'_>,
    window_w: f32,
    scale: f32,
    p: &SemanticPalette,
    maximized: bool,
    states: [ControlState; 3],
) {
    use self::{ChromeGlyphKind as G, ControlState as S};
    let m = chrome_button_size((window_w / scale.max(0.5)) as f64);
    let (bw, bh) = (m.width_dp as f32 * scale, m.height_dp as f32 * scale);
    let mid = if maximized { G::Restore } else { G::Maximize };
    let btns = [
        (G::Close, states[2], true),
        (mid, states[1], false),
        (G::Minimize, states[0], false),
    ];
    for (idx, (kind, st, close)) in btns.into_iter().enumerate() {
        let bx = window_w - (idx as f32 + 1.0) * bw;
        let (bg, fg) = match (close, st) {
            (true, S::Hover) => (Some(p.chrome_close_hover), p.chrome_close_fg),
            (true, S::Pressed) => (Some(p.chrome_close_pressed), p.chrome_close_fg),
            (false, S::Hover) => (Some(p.hover), p.text),
            (false, S::Pressed) => (Some(p.pressed), p.text),
            _ => (None, p.text),
        };
        if let Some(hex) = bg {
            fill_rounded_rect(pm, bx, 0.0, bw, bh, 0.0, hex_color(hex, 255));
        }
        let (cx, cy, g, col) = (bx + bw * 0.5, bh * 0.5, 10.0 * scale, hex_color(fg, 255));
        draw_chrome_glyph(pm, cx, cy, g, kind, col);
    }
}

/// Computed rectangle in physical or logical pixels for vertical stack layout.
#[cfg(feature = "bench-harness")]
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LayoutBox {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
}

/// Compute stacked vertical card rows (column flex arithmetic, zero layout-engine dep).
#[cfg(feature = "bench-harness")]
pub fn compute_card_stack_layout(
    width: f32,
    padding: f32,
    gap: f32,
    child_heights: &[f32],
) -> Vec<LayoutBox> {
    let w = (width - padding * 2.0).max(0.0);
    let mut y = padding;
    child_heights
        .iter()
        .map(|&h| {
            let b = LayoutBox {
                x: padding,
                y,
                w,
                h,
            };
            y += h + gap;
            b
        })
        .collect()
}
