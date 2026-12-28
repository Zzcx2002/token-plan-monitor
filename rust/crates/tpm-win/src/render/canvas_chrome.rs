#![forbid(unsafe_code)]

//! Titlebar and caption button chrome controls extracted from `canvas.rs`.

use tiny_skia::{Color, LineCap, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::{chrome_button_size, SemanticPalette};

use super::canvas::{fill_rounded_rect, hex_color};
use super::icons::{draw_chrome_glyph, draw_theme_icon, ChromeGlyphKind, ThemeIconKind};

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

/// Draw a 1px top specular rim that fades smoothly along rounded corners (zero abrupt cutoff).
pub fn stroke_soft_top_rim(pm: &mut PixmapMut<'_>, x: f32, y: f32, w: f32, r: f32, color: Color) {
    if !(x.is_finite() && y.is_finite() && w.is_finite() && r.is_finite()) || w <= 2.0 {
        return;
    }
    let rad = r.clamp(0.0, w * 0.5);
    let inner_l = x + rad;
    let inner_r = x + w - rad;
    let y_snap = y.round() + 0.5;
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    let stroke = Stroke {
        width: 1.0,
        line_cap: LineCap::Butt,
        ..Stroke::default()
    };
    if inner_r > inner_l {
        let mut pb = PathBuilder::new();
        pb.move_to(inner_l, y_snap);
        pb.line_to(inner_r, y_snap);
        if let Some(path) = pb.finish() {
            paint.set_color(color);
            pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
        }
    }
    if rad < 1.0 {
        return;
    }
    let base_a = color.alpha();
    if base_a <= 0.001 {
        return;
    }
    let steps: usize = 6;
    let arc_r = (rad - 0.5).max(0.5);
    let cy = y_snap + arc_r;
    for side in [-1.0_f32, 1.0_f32] {
        let cx = if side < 0.0 { inner_l } else { inner_r };
        for i in 0..steps {
            let t0 = i as f32 / steps as f32;
            let t1 = (i + 1) as f32 / steps as f32;
            let tm = (t0 + t1) * 0.5;
            let fade = (1.0 - tm) * (1.0 - tm);
            let a = (base_a * fade * 255.0).round().clamp(0.0, 255.0) as u8;
            if a == 0 {
                continue;
            }
            let a0 = t0 * std::f32::consts::FRAC_PI_2;
            let a1 = t1 * std::f32::consts::FRAC_PI_2;
            let mut pb = PathBuilder::new();
            pb.move_to(cx + side * arc_r * a0.sin(), cy - arc_r * a0.cos());
            pb.line_to(cx + side * arc_r * a1.sin(), cy - arc_r * a1.cos());
            if let Some(path) = pb.finish() {
                let col = Color::from_rgba8(
                    (color.red() * 255.0).round() as u8,
                    (color.green() * 255.0).round() as u8,
                    (color.blue() * 255.0).round() as u8,
                    a,
                );
                paint.set_color(col);
                pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
            }
        }
    }
}
