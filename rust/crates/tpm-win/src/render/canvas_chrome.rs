#![forbid(unsafe_code)]

//! Titlebar and caption button chrome controls extracted from `canvas.rs`.

use tiny_skia::{Color, PixmapMut};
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

/// Blend a single-row top specular rim that fades smoothly along rounded corners (zero alloc).
pub fn stroke_soft_top_rim(pm: &mut PixmapMut<'_>, x: f32, y: f32, w: f32, r: f32, color: Color) {
    if !(x.is_finite() && y.is_finite() && w.is_finite() && r.is_finite())
        || w <= 4.0
        || color.alpha() <= 0.001
    {
        return;
    }
    let yi = y.round() as i32;
    let pm_w = pm.width() as usize;
    let pm_h = pm.height() as i32;
    if pm_w == 0 || yi < 0 || yi >= pm_h {
        return;
    }
    let rad = r.clamp(0.0, w * 0.5);
    let dy = 1.0_f32.min(rad);
    let corner_dx = if rad > 0.5 {
        (rad - (2.0 * rad * dy - dy * dy).max(0.0).sqrt()).max(0.0)
    } else {
        0.0
    };
    let start = x + corner_dx + 0.5;
    let end = x + w - corner_dx - 0.5;
    let span = end - start;
    if span <= 2.0 {
        return;
    }
    let fade = (rad * 0.9 + 8.0).min(span * 0.45);
    let x0 = start.floor().max(0.0) as usize;
    let x1 = end.ceil().min(pm_w as f32).max(0.0) as usize;
    let row_off = yi as usize * pm_w * 4;
    let peak_a = color.alpha() * 255.0;
    let (cr, cg, cb) = (color.red(), color.green(), color.blue());
    let data = pm.data_mut();
    for xi in x0..x1 {
        let cx = xi as f32 + 0.5;
        let dist = (cx - start).min(end - cx).max(0.0);
        let t = if fade > 0.5 {
            (dist / fade).clamp(0.0, 1.0)
        } else {
            1.0
        };
        let smooth = t * t * (3.0 - 2.0 * t);
        let sa_f = (peak_a * smooth).clamp(0.0, 255.0);
        let sa = sa_f.round() as u32;
        if sa == 0 {
            continue;
        }
        let sr = (cr * sa_f).round().clamp(0.0, 255.0) as u32;
        let sg = (cg * sa_f).round().clamp(0.0, 255.0) as u32;
        let sb = (cb * sa_f).round().clamp(0.0, 255.0) as u32;
        let off = row_off + xi * 4;
        if off + 4 > data.len() {
            break;
        }
        let inv = 255 - sa;
        data[off] = (sr + (u32::from(data[off]) * inv + 127) / 255).min(255) as u8;
        data[off + 1] = (sg + (u32::from(data[off + 1]) * inv + 127) / 255).min(255) as u8;
        data[off + 2] = (sb + (u32::from(data[off + 2]) * inv + 127) / 255).min(255) as u8;
        data[off + 3] = (sa + (u32::from(data[off + 3]) * inv + 127) / 255).min(255) as u8;
    }
}
