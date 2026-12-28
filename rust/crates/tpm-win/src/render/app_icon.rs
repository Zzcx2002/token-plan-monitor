#![forbid(unsafe_code)]

//! Shared Soft-Bevel Obsidian Gauge (`D-46`) App Icon renderer (pure `tiny-skia`,
//! zero intermediate `Pixmap` allocation, zero baked shadow, zero steel rim).
//! Mirrors `assets/brand/app_icon_master.svg` and `assets/brand/app_icon_optical_16.svg`.

use tiny_skia::{
    Color, GradientStop, LineCap, LinearGradient, Paint, PixmapMut, Point, SpreadMode, Stroke,
    Transform,
};

use super::canvas::{arc_path, fill_circle, fill_rounded_rect, rgb_color, rounded_rect_path};
use super::gradients::{draw_chord_ring_grad, fill_v_grad_rrect};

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

/// Optical micro-bevel stroke width in physical pixels (`16px=0.85`, `20-24px<=1.0`).
pub(crate) fn app_icon_bevel_stroke_px(size_px: f32) -> f32 {
    if size_px <= 26.0 {
        if size_px <= 16.0 {
            0.85
        } else {
            (0.85 + (size_px - 16.0) * (0.15 / 8.0)).min(1.0)
        }
    } else {
        (12.0 * (size_px / 1024.0)).max(1.0)
    }
}

fn stroke_bevel_rrect(pm: &mut PixmapMut<'_>, rect: [f32; 5], stroke_w: f32) {
    let [x, y, w, h, rad] = rect;
    let inset = stroke_w * 0.5;
    let Some(path) = rounded_rect_path(
        x + inset,
        y + inset,
        (w - stroke_w).max(0.5),
        (h - stroke_w).max(0.5),
        (rad - inset).max(0.0),
    ) else {
        return;
    };
    let stops = vec![
        GradientStop::new(0.0, Color::from_rgba8(255, 255, 255, 51)),
        GradientStop::new(1.0, Color::from_rgba8(255, 255, 255, 8)),
    ];
    let Some(shader) = LinearGradient::new(
        Point::from_xy(x, y),
        Point::from_xy(x, y + h),
        stops,
        SpreadMode::Pad,
        Transform::identity(),
    ) else {
        return;
    };
    let paint = Paint {
        shader,
        anti_alias: true,
        ..Paint::default()
    };
    let stroke = Stroke {
        width: stroke_w,
        ..Stroke::default()
    };
    pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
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

/// Draw Soft-Bevel Obsidian Gauge icon in physical pixels (`<= 26px` uses optical-16 profile).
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
    let track = Color::from_rgba8(0x42, 0x4A, 0x5C, 255);
    let arc_stops = [(0x1D, 0x7C, 0xF2), (0x63, 0xB3, 0xFF)];
    let (dot_top, dot_bot) = status_dot_colors(status);
    let bevel_w = app_icon_bevel_stroke_px(size_px);

    if size_px <= 26.0 {
        let u = size_px / 16.0;
        let pad = 0.8 * u;
        let inner = 14.4 * u;
        let rad = 3.4 * u;
        let rect = [x_px + pad, y_px + pad, inner, inner, rad];
        fill_v_grad_rrect(
            pm,
            rect,
            Color::from_rgba8(0x2E, 0x34, 0x40, 255),
            Color::from_rgba8(0x1F, 0x23, 0x2C, 255),
        );
        stroke_bevel_rrect(pm, rect, bevel_w);
        let arc_w = (2.1 * u).max(1.4);
        let (cx, cy, ar) = (x_px + 8.0 * u, y_px + 8.0 * u, 4.95 * u);
        stroke_arc_solid(pm, [cx, cy, ar, 135.0, 270.0, arc_w], track);
        draw_chord_ring_grad(pm, [cx, cy, ar, 135.0, 210.0, arc_w], arc_stops);
        fill_rounded_rect(
            pm,
            x_px + 5.3 * u,
            y_px + 5.1 * u,
            5.4 * u,
            1.65 * u,
            0.825 * u,
            white,
        );
        fill_rounded_rect(
            pm,
            x_px + 7.175 * u,
            y_px + 5.9 * u,
            1.65 * u,
            4.4 * u,
            0.825 * u,
            white,
        );
        fill_circle(
            pm,
            x_px + 8.0 * u,
            y_px + 12.6 * u,
            (1.15 * u).max(0.95),
            rgb_color(dot_top, 255),
        );
        return;
    }

    let u = size_px / 1024.0;
    let rect = [
        x_px + 52.0 * u,
        y_px + 52.0 * u,
        920.0 * u,
        920.0 * u,
        212.0 * u,
    ];
    fill_v_grad_rrect(
        pm,
        rect,
        Color::from_rgba8(0x34, 0x3A, 0x46, 255),
        Color::from_rgba8(0x1E, 0x22, 0x2B, 255),
    );
    stroke_bevel_rrect(pm, rect, bevel_w);
    let arc_w = (82.0 * u).max(2.0);
    let (cx, cy, ar) = (x_px + 512.0 * u, y_px + 512.0 * u, 268.0 * u);
    stroke_arc_solid(pm, [cx, cy, ar, 135.0, 270.0, arc_w], track);
    draw_chord_ring_grad(pm, [cx, cy, ar, 135.0, 210.0, arc_w], arc_stops);
    fill_rounded_rect(
        pm,
        x_px + 386.0 * u,
        y_px + 380.0 * u,
        252.0 * u,
        74.0 * u,
        37.0 * u,
        white,
    );
    fill_rounded_rect(
        pm,
        x_px + 475.0 * u,
        y_px + 414.0 * u,
        74.0 * u,
        234.0 * u,
        37.0 * u,
        white,
    );
    let (dcx, dcy, dr) = (x_px + 512.0 * u, y_px + 754.0 * u, (42.0 * u).max(1.2));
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

/// Draw Soft-Bevel Obsidian Gauge icon using logical `dp` coordinates multiplied by DPI `scale`.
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
