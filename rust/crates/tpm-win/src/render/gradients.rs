#![forbid(unsafe_code)]
#![allow(dead_code)]

//! 2-stop `LinearGradient` helpers for soft cards, top rims, and dual-arc rings.

use std::f32::consts::PI;
use tiny_skia::{
    Color, FillRule, GradientStop, LineCap, LinearGradient, Paint, PathBuilder, PixmapMut, Point,
    Shader, SpreadMode, Stroke, Transform,
};
use tpm_core::presentation::mix_rgb;

use super::canvas::{arc_path, fill_circle, fill_rounded_rect, rgb_color, rounded_rect_path};

fn grad(p0: Point, p1: Point, c0: Color, c1: Color) -> Option<Shader<'static>> {
    let stops = vec![GradientStop::new(0.0, c0), GradientStop::new(1.0, c1)];
    LinearGradient::new(p0, p1, stops, SpreadMode::Pad, Transform::identity())
}

fn grad_paint(p0: Point, p1: Point, c0: Color, c1: Color) -> Paint<'static> {
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    match grad(p0, p1, c0, c1) {
        Some(shader) => paint.shader = shader,
        None => paint.set_color(c0),
    }
    paint
}

fn fill_g(pm: &mut PixmapMut<'_>, r: [f32; 5], p1: Point, c: [Color; 2]) {
    if r[2] <= 0.0 || r[3] <= 0.0 {
        return;
    }
    let Some(path) = rounded_rect_path(r[0], r[1], r[2], r[3], r[4]) else {
        return;
    };
    let p = grad_paint(Point::from_xy(r[0], r[1]), p1, c[0], c[1]);
    pm.fill_path(&path, &p, FillRule::Winding, Transform::identity(), None);
}

#[inline(never)]
pub fn fill_v_grad_rrect(pm: &mut PixmapMut<'_>, r: [f32; 5], top: Color, bot: Color) {
    fill_g(pm, r, Point::from_xy(r[0], r[1] + r[3]), [top, bot]);
}

#[inline(never)]
pub fn fill_h_grad_rrect(pm: &mut PixmapMut<'_>, r: [f32; 5], left: Color, right: Color) {
    fill_g(pm, r, Point::from_xy(r[0] + r[2], r[1]), [left, right]);
}

#[inline(never)]
pub fn fill_diag_grad_rrect(pm: &mut PixmapMut<'_>, r: [f32; 5], start: Color, end: Color) {
    let p1 = Point::from_xy(r[0] + r[2], r[1] + r[3]);
    fill_g(pm, r, p1, [start, end]);
}

#[inline(never)]
pub fn stroke_top_rim(pm: &mut PixmapMut<'_>, x: f32, y: f32, w: f32, r: f32, color: Color) {
    if w <= r * 2.0 {
        return;
    }
    let mut pb = PathBuilder::new();
    pb.move_to(x + r, y + 0.5);
    pb.line_to(x + w - r, y + 0.5);
    if let Some(path) = pb.finish() {
        let (mut p, s) = (Paint::default(), Stroke::default());
        p.set_color(color);
        pm.stroke_path(&path, &p, &s, Transform::identity(), None);
    }
}

#[inline(never)]
pub fn draw_soft_card(
    pm: &mut PixmapMut<'_>,
    r: [f32; 5],
    fill: [Color; 2],
    border: [Color; 2],
    is_dark: bool,
) {
    let [x, y, w, h, rad] = r;
    if w <= 1.0 || h <= 1.0 {
        return;
    }
    let inner_r = (rad - 0.5).max(0.0);
    let Some(path) = rounded_rect_path(x + 0.5, y + 0.5, w - 1.0, h - 1.0, inner_r) else {
        return;
    };
    if !is_dark {
        let shadow = Color::from_rgba8(20, 23, 31, 11);
        fill_rounded_rect(pm, x, y + 1.0, w, h, rad, shadow);
    }
    let (p0, p1) = (Point::from_xy(x, y), Point::from_xy(x, y + h));
    let fp = grad_paint(p0, p1, fill[0], fill[1]);
    pm.fill_path(&path, &fp, FillRule::Winding, Transform::identity(), None);
    let bp = grad_paint(p0, p1, border[0], border[1]);
    pm.stroke_path(&path, &bp, &Stroke::default(), Transform::identity(), None);
}

fn stroke_arc(pm: &mut PixmapMut<'_>, arc: [f32; 6], c: [Color; 2], cap: LineCap) {
    let [cx, cy, r, a0, sw, stroke_w] = arc;
    let Some(path) = arc_path(cx, cy, r, a0, sw) else {
        return;
    };
    let (s0, c0) = (a0 * PI / 180.0).sin_cos();
    let (s1, c1) = ((a0 + sw) * PI / 180.0).sin_cos();
    let p0 = Point::from_xy(cx + r * c0, cy + r * s0);
    let p1 = Point::from_xy(cx + r * c1, cy + r * s1);
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    let d2 = (p1.x - p0.x).powi(2) + (p1.y - p0.y).powi(2);
    match (d2 >= 0.25).then(|| grad(p0, p1, c[0], c[1])).flatten() {
        Some(shader) => paint.shader = shader,
        None => paint.set_color(c[1]),
    }
    let stroke = Stroke {
        width: stroke_w,
        line_cap: cap,
        ..Stroke::default()
    };
    pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

/// Stroke an arc with chord-aligned 2-stop `LinearGradient` (`> 180°` splits into two half-arcs).
/// `arc = [cx, cy, r, start_deg, sweep_deg, stroke_w]`.
#[inline(never)]
pub fn draw_chord_ring_grad(pm: &mut PixmapMut<'_>, arc: [f32; 6], colors: [(u8, u8, u8); 2]) {
    let [cx, cy, r, start_deg, sweep_deg, stroke_w] = arc;
    let [start_rgb, end_rgb] = colors;
    let abs_sw = sweep_deg.abs();
    if r <= 0.0 || abs_sw < 0.1 {
        return;
    }
    if abs_sw <= 180.0 {
        let cols = [rgb_color(start_rgb, 255), rgb_color(end_rgb, 255)];
        stroke_arc(pm, arc, cols, LineCap::Round);
        return;
    }
    let half = 180.0_f32.copysign(sweep_deg);
    let mid_rgb = mix_rgb(start_rgb, end_rgb, (180.0 / abs_sw).clamp(0.0, 1.0));
    let pt = |d: f32| {
        let (s, c) = (d * PI / 180.0).sin_cos();
        (cx + r * c, cy + r * s)
    };
    for (deg, rgb) in [
        (start_deg, start_rgb),
        (start_deg + half, mid_rgb),
        (start_deg + sweep_deg, end_rgb),
    ] {
        let (px, py) = pt(deg);
        fill_circle(pm, px, py, stroke_w * 0.5, rgb_color(rgb, 255));
    }
    let c1 = [rgb_color(start_rgb, 255), rgb_color(mid_rgb, 255)];
    let c2 = [rgb_color(mid_rgb, 255), rgb_color(end_rgb, 255)];
    let a1 = [cx, cy, r, start_deg, half, stroke_w];
    let a2 = [cx, cy, r, start_deg + half, sweep_deg - half, stroke_w];
    stroke_arc(pm, a1, c1, LineCap::Butt);
    stroke_arc(pm, a2, c2, LineCap::Butt);
}

#[cfg(test)]
#[path = "gradients_tests.rs"]
mod tests;
