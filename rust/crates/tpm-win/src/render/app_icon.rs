#![forbid(unsafe_code)]

//! Shared Obsidian Gauge App Icon renderer (pure `tiny-skia`, zero `RadialGradient`,
//! zero intermediate `Pixmap` allocation). Mirrors `assets/brand/app_icon_master.svg`
//! and `assets/brand/app_icon_optical_16.svg`.

use tiny_skia::{Color, LineCap, Paint, PixmapMut, Stroke, Transform};

use super::canvas::{arc_path, fill_circle, fill_rounded_rect, rgb_color, stroke_rounded_rect};
use super::gradients::{draw_chord_ring_grad, fill_v_grad_rrect, stroke_top_rim};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AppIconStatus {
    Ok,
    Warning,
    Error,
    Active,
    Muted,
}

const fn status_dot_colors(status: AppIconStatus) -> ((u8, u8, u8), (u8, u8, u8)) {
    match status {
        AppIconStatus::Ok => ((0x30, 0xD1, 0x58), (0x24, 0xB4, 0x4B)),
        AppIconStatus::Warning => ((0xFF, 0x9F, 0x0A), (0xE0, 0x86, 0x00)),
        AppIconStatus::Error => ((0xFF, 0x45, 0x3A), (0xD9, 0x32, 0x28)),
        AppIconStatus::Active => ((0x38, 0x98, 0xFF), (0x00, 0x7A, 0xFF)),
        AppIconStatus::Muted => ((0x8E, 0x8E, 0x93), (0x6E, 0x6E, 0x73)),
    }
}

fn stroke_arc_solid(pm: &mut PixmapMut<'_>, arc: [f32; 6], color: Color) {
    let [cx, cy, r, start_deg, sweep_deg, width] = arc;
    let Some(path) = arc_path(cx, cy, r, start_deg, sweep_deg) else {
        return;
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    paint.set_color(color);
    let stroke = Stroke {
        width,
        line_cap: LineCap::Round,
        ..Stroke::default()
    };
    pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

/// Draw Obsidian Gauge icon in physical pixels (`<= 26px` uses solid optical-16 profile).
#[inline(never)]
pub fn draw_app_icon(
    pm: &mut PixmapMut<'_>,
    x_px: f32,
    y_px: f32,
    size_px: f32,
    status: AppIconStatus,
) {
    if !(x_px.is_finite() && y_px.is_finite() && size_px.is_finite() && size_px >= 4.0) {
        return;
    }
    let white = Color::from_rgba8(0xF8, 0xFA, 0xFC, 255);
    let rim = Color::from_rgba8(0x7E, 0x87, 0x99, 255);
    let (dot_top, dot_bot) = status_dot_colors(status);

    if size_px <= 26.0 {
        let u = size_px / 16.0;
        let pad = 1.0_f32.max(u) + 0.2;
        let inner = (size_px - pad * 2.0).max(2.0);
        let rad = 3.6 * (inner / 14.0);
        let body = Color::from_rgba8(0x22, 0x25, 0x2D, 255);
        fill_rounded_rect(pm, x_px + pad, y_px + pad, inner, inner, rad, body);
        stroke_rounded_rect(
            pm,
            x_px + pad,
            y_px + pad,
            inner,
            inner,
            rad,
            (1.0 * u).max(1.0),
            rim,
        );
        let arc_col = Color::from_rgba8(0x38, 0x98, 0xFF, 255);
        stroke_arc_solid(
            pm,
            [
                x_px + 8.0 * u,
                y_px + 8.0 * u,
                4.4 * u,
                135.0,
                210.0,
                (1.8 * u).max(1.2),
            ],
            arc_col,
        );
        fill_rounded_rect(
            pm,
            x_px + 5.4 * u,
            y_px + 5.5 * u,
            5.2 * u,
            1.6 * u,
            0.8 * u,
            white,
        );
        fill_rounded_rect(
            pm,
            x_px + 7.2 * u,
            y_px + 6.3 * u,
            1.6 * u,
            4.4 * u,
            0.8 * u,
            white,
        );
        fill_circle(
            pm,
            x_px + 8.0 * u,
            y_px + 12.1 * u,
            (1.05 * u).max(0.9),
            rgb_color(dot_top, 255),
        );
        return;
    }

    let u = size_px / 1024.0;
    let x0 = x_px + 100.0 * u;
    let y0 = y_px + 100.0 * u;
    let box_sz = 824.0 * u;
    let rad = 198.0 * u;
    fill_v_grad_rrect(
        pm,
        [x0, y0, box_sz, box_sz, rad],
        Color::from_rgba8(0x2E, 0x31, 0x3A, 255),
        Color::from_rgba8(0x18, 0x1A, 0x20, 255),
    );
    let sw = (12.0 * u).max(1.0);
    stroke_rounded_rect(pm, x0, y0, box_sz, box_sz, rad, sw, rim);
    if size_px >= 32.0 {
        stroke_top_rim(
            pm,
            x0,
            y0 + (sw * 0.5).max(1.0),
            box_sz,
            rad,
            Color::from_rgba8(255, 255, 255, 71),
        );
    }
    let arc_w = (76.0 * u).max(1.8);
    let (cx, cy, ar) = (x_px + 512.0 * u, y_px + 512.0 * u, 236.0 * u);
    stroke_arc_solid(
        pm,
        [cx, cy, ar, 135.0, 270.0, arc_w],
        Color::from_rgba8(0x35, 0x39, 0x45, 255),
    );
    draw_chord_ring_grad(
        pm,
        [cx, cy, ar, 135.0, 210.0, arc_w],
        [(0x00, 0x7A, 0xFF), (0x6B, 0xB6, 0xFF)],
    );
    fill_rounded_rect(
        pm,
        x_px + 398.0 * u,
        y_px + 396.0 * u,
        228.0 * u,
        68.0 * u,
        34.0 * u,
        white,
    );
    fill_rounded_rect(
        pm,
        x_px + 478.0 * u,
        y_px + 430.0 * u,
        68.0 * u,
        214.0 * u,
        34.0 * u,
        white,
    );
    let (dcx, dcy, dr) = (x_px + 512.0 * u, y_px + 748.0 * u, (38.0 * u).max(1.2));
    if dr >= 2.0 {
        fill_v_grad_rrect(
            pm,
            [dcx - dr, dcy - dr, dr * 2.0, dr * 2.0, dr],
            rgb_color(dot_top, 255),
            rgb_color(dot_bot, 255),
        );
    } else {
        fill_circle(pm, dcx, dcy, dr, rgb_color(dot_top, 255));
    }
}

/// Draw Obsidian Gauge icon using logical `dp` coordinates multiplied by DPI `scale`.
#[inline(never)]
pub fn draw_app_icon_dp(
    pm: &mut PixmapMut<'_>,
    x_dp: f32,
    y_dp: f32,
    size_dp: f32,
    scale: f32,
    status: AppIconStatus,
) {
    draw_app_icon(pm, x_dp * scale, y_dp * scale, size_dp * scale, status);
}

#[cfg(test)]
#[path = "app_icon_tests.rs"]
mod tests;
