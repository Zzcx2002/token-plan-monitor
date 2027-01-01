#![forbid(unsafe_code)]

//! Non-color vector status shape cues (`HIG-42`): diamond (error), triangle (warning),
//! hollow ring (unconfigured / refreshing).

use tiny_skia::{Color, FillRule, Paint, PathBuilder, PixmapMut, Stroke, Transform};

/// Draw a 45-degree solid diamond status indicator (non-color cue for error states, `HIG-42`).
pub fn draw_status_diamond(pm: &mut PixmapMut<'_>, cx: f32, cy: f32, r: f32, color: Color) {
    let mut pb = PathBuilder::new();
    pb.move_to(cx, cy - r);
    pb.line_to(cx + r, cy);
    pb.line_to(cx, cy + r);
    pb.line_to(cx - r, cy);
    pb.close();
    if let Some(path) = pb.finish() {
        let mut paint = Paint {
            anti_alias: true,
            ..Paint::default()
        };
        paint.set_color(color);
        pm.fill_path(
            &path,
            &paint,
            FillRule::Winding,
            Transform::identity(),
            None,
        );
    }
}

/// Draw an upward solid triangle status indicator (non-color cue for warning states, `HIG-42`).
pub fn draw_status_triangle(pm: &mut PixmapMut<'_>, cx: f32, cy: f32, r: f32, color: Color) {
    let mut pb = PathBuilder::new();
    pb.move_to(cx, cy - r);
    pb.line_to(cx + r, cy + r * 0.85);
    pb.line_to(cx - r, cy + r * 0.85);
    pb.close();
    if let Some(path) = pb.finish() {
        let mut paint = Paint {
            anti_alias: true,
            ..Paint::default()
        };
        paint.set_color(color);
        pm.fill_path(
            &path,
            &paint,
            FillRule::Winding,
            Transform::identity(),
            None,
        );
    }
}

/// Draw a hollow circle ring status indicator (non-color cue for unconfigured/refreshing, `HIG-42`).
pub fn draw_status_ring(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    r: f32,
    stroke_w: f32,
    color: Color,
) {
    if let Some(path) = PathBuilder::from_circle(cx, cy, r) {
        let mut paint = Paint {
            anti_alias: true,
            ..Paint::default()
        };
        paint.set_color(color);
        let stroke = Stroke {
            width: stroke_w.max(1.0),
            ..Stroke::default()
        };
        pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
}
