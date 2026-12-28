#![forbid(unsafe_code)]

//! Minimal wireframe menu icon glyphs (`MenuIconKind`) with optical stroke scaling
//! `(size * 0.085).clamp(1.1, 2.4)` and round caps/joins.

use std::f32::consts::PI;
use tiny_skia::{Color, LineCap, LineJoin, Paint, PathBuilder, PixmapMut, Stroke, Transform};

use super::canvas::{arc_path, fill_circle, rounded_rect_path};
use super::icons::stroke_line;

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MenuIconKind {
    Refresh,
    Details,
    Metered,
    History,
    Card,
    Island,
    Pin,
    Hide,
    Settings,
    Tune,
    Switch,
    Snap,
    Link,
    Exit,
}

/// Optical wireframe stroke width scaled linearly with icon size (`[1.1, 2.4]` px).
pub(crate) fn optical_stroke_w(size: f32) -> f32 {
    (size * 0.085).clamp(1.1, 2.4)
}

fn stroke_round_rrect(pixmap: &mut PixmapMut<'_>, rect: [f32; 5], sw: f32, color: Color) {
    let [x, y, w, h, radius] = rect;
    let inset = sw * 0.5;
    let Some(path) = rounded_rect_path(
        x + inset,
        y + inset,
        (w - sw).max(0.5),
        (h - sw).max(0.5),
        (radius - inset).max(0.0),
    ) else {
        return;
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    paint.set_color(color);
    let stroke = Stroke {
        width: sw,
        line_cap: LineCap::Round,
        line_join: LineJoin::Round,
        ..Stroke::default()
    };
    pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

fn draw_refresh_menu_icon(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size: f32,
    sw: f32,
    color: Color,
) {
    let r = size * 0.36;
    if let Some(path) = arc_path(cx, cy, r, -42.0, 286.0) {
        let mut paint = Paint {
            anti_alias: true,
            ..Paint::default()
        };
        paint.set_color(color);
        let stroke = Stroke {
            width: sw,
            line_cap: LineCap::Round,
            line_join: LineJoin::Round,
            ..Stroke::default()
        };
        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
    let (sy, sx) = (-42.0_f32 * PI / 180.0).sin_cos();
    let (ax, ay) = (cx + r * sx, cy + r * sy);
    let (tx, ty) = (-sy, sx);
    let head = size * 0.24;
    let wing = size * 0.16;
    let mut pb = PathBuilder::new();
    pb.move_to(ax + tx * head * 0.55, ay + ty * head * 0.55);
    pb.line_to(
        ax - tx * head * 0.45 + sx * wing,
        ay - ty * head * 0.45 + sy * wing,
    );
    pb.line_to(
        ax - tx * head * 0.45 - sx * wing,
        ay - ty * head * 0.45 - sy * wing,
    );
    pb.close();
    if let Some(path) = pb.finish() {
        let mut paint = Paint {
            anti_alias: true,
            ..Paint::default()
        };
        paint.set_color(color);
        pixmap.fill_path(
            &path,
            &paint,
            tiny_skia::FillRule::Winding,
            Transform::identity(),
            None,
        );
    }
}

/// Draw a distinct wireframe menu icon centered at `(cx, cy)` with unified optical strokes.
#[allow(dead_code)]
pub fn draw_menu_icon(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size: f32,
    kind: MenuIconKind,
    color: Color,
) {
    let sw = optical_stroke_w(size);
    match kind {
        MenuIconKind::Refresh => draw_refresh_menu_icon(pixmap, cx, cy, size, sw, color),
        MenuIconKind::Settings | MenuIconKind::Tune => {
            let r_mid = size * 0.28;
            let r_tip = size * 0.39;
            for i in 0..6 {
                let a = (i as f32) * std::f32::consts::FRAC_PI_3;
                let (sy, sx) = a.sin_cos();
                stroke_line(
                    pixmap,
                    &[
                        (cx + sx * r_mid * 0.85, cy + sy * r_mid * 0.85),
                        (cx + sx * r_tip, cy + sy * r_tip),
                    ],
                    sw,
                    color,
                );
            }
            stroke_round_rrect(
                pixmap,
                [cx - r_mid, cy - r_mid, r_mid * 2.0, r_mid * 2.0, r_mid],
                sw,
                color,
            );
            stroke_round_rrect(
                pixmap,
                [
                    cx - size * 0.10,
                    cy - size * 0.10,
                    size * 0.20,
                    size * 0.20,
                    size * 0.10,
                ],
                sw,
                color,
            );
        }
        MenuIconKind::Exit => {
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.28, cy - size * 0.28),
                    (cx + size * 0.28, cy + size * 0.28),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.28, cy - size * 0.28),
                    (cx - size * 0.28, cy + size * 0.28),
                ],
                sw,
                color,
            );
        }
        MenuIconKind::Details => {
            stroke_round_rrect(
                pixmap,
                [
                    cx - size * 0.30,
                    cy - size * 0.34,
                    size * 0.60,
                    size * 0.68,
                    size * 0.10,
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.16, cy - size * 0.10),
                    (cx + size * 0.16, cy - size * 0.10),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.16, cy + size * 0.12),
                    (cx + size * 0.10, cy + size * 0.12),
                ],
                sw,
                color,
            );
        }
        MenuIconKind::Metered => {
            let base_y = cy + size * 0.28;
            stroke_line(
                pixmap,
                &[(cx - size * 0.34, base_y), (cx + size * 0.34, base_y)],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.22, base_y),
                    (cx - size * 0.22, cy + size * 0.04),
                ],
                sw,
                color,
            );
            stroke_line(pixmap, &[(cx, base_y), (cx, cy - size * 0.28)], sw, color);
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.22, base_y),
                    (cx + size * 0.22, cy - size * 0.10),
                ],
                sw,
                color,
            );
        }
        MenuIconKind::History => {
            stroke_round_rrect(
                pixmap,
                [
                    cx - size * 0.34,
                    cy - size * 0.34,
                    size * 0.68,
                    size * 0.68,
                    size * 0.34,
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx, cy - size * 0.20),
                    (cx, cy),
                    (cx + size * 0.16, cy + size * 0.10),
                ],
                sw,
                color,
            );
        }
        MenuIconKind::Card => {
            stroke_round_rrect(
                pixmap,
                [
                    cx - size * 0.36,
                    cy - size * 0.26,
                    size * 0.72,
                    size * 0.52,
                    size * 0.12,
                ],
                sw,
                color,
            );
            fill_circle(pixmap, cx - size * 0.16, cy, size * 0.09, color);
            stroke_line(pixmap, &[(cx, cy), (cx + size * 0.22, cy)], sw, color);
        }
        MenuIconKind::Island => {
            stroke_round_rrect(
                pixmap,
                [
                    cx - size * 0.40,
                    cy - size * 0.18,
                    size * 0.80,
                    size * 0.36,
                    size * 0.18,
                ],
                sw,
                color,
            );
            fill_circle(pixmap, cx - size * 0.18, cy, size * 0.07, color);
        }
        MenuIconKind::Pin => {
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.18, cy - size * 0.30),
                    (cx + size * 0.18, cy - size * 0.30),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.24, cy + size * 0.02),
                    (cx + size * 0.24, cy + size * 0.02),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.12, cy - size * 0.30),
                    (cx - size * 0.12, cy + size * 0.02),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.12, cy - size * 0.30),
                    (cx + size * 0.12, cy + size * 0.02),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[(cx, cy + size * 0.02), (cx, cy + size * 0.34)],
                sw,
                color,
            );
        }
        MenuIconKind::Hide => {
            stroke_round_rrect(
                pixmap,
                [
                    cx - size * 0.34,
                    cy - size * 0.18,
                    size * 0.68,
                    size * 0.36,
                    size * 0.18,
                ],
                sw,
                color,
            );
            fill_circle(pixmap, cx, cy, size * 0.08, color);
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.30, cy + size * 0.26),
                    (cx + size * 0.30, cy - size * 0.26),
                ],
                sw,
                color,
            );
        }
        MenuIconKind::Switch => {
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.30, cy - size * 0.12),
                    (cx + size * 0.28, cy - size * 0.12),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.14, cy - size * 0.24),
                    (cx + size * 0.28, cy - size * 0.12),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.30, cy + size * 0.12),
                    (cx - size * 0.28, cy + size * 0.12),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.14, cy + size * 0.24),
                    (cx - size * 0.28, cy + size * 0.12),
                ],
                sw,
                color,
            );
        }
        MenuIconKind::Snap => {
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.32, cy - size * 0.26),
                    (cx + size * 0.32, cy - size * 0.26),
                ],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[(cx, cy + size * 0.30), (cx, cy - size * 0.10)],
                sw,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.16, cy + size * 0.04),
                    (cx, cy - size * 0.10),
                    (cx + size * 0.16, cy + size * 0.04),
                ],
                sw,
                color,
            );
        }
        MenuIconKind::Link => draw_link_icon(pixmap, cx, cy, size, sw, color),
    }
}

/// Crisp diagonal linear chain-link glyph using optical stroke width.
fn draw_link_icon(pixmap: &mut PixmapMut<'_>, cx: f32, cy: f32, size: f32, sw: f32, color: Color) {
    let r = size * 0.17;
    let k = 0.552_284_8 * r;
    let inner = size * 0.08;
    let outer = size * 0.23;
    let bar = size * 0.15;
    let mut pb = PathBuilder::new();
    pb.move_to(cx - inner, cy - r);
    pb.line_to(cx - outer, cy - r);
    pb.cubic_to(
        cx - outer - k,
        cy - r,
        cx - outer - r,
        cy - k,
        cx - outer - r,
        cy,
    );
    pb.cubic_to(
        cx - outer - r,
        cy + k,
        cx - outer - k,
        cy + r,
        cx - outer,
        cy + r,
    );
    pb.line_to(cx - inner, cy + r);
    pb.move_to(cx + inner, cy - r);
    pb.line_to(cx + outer, cy - r);
    pb.cubic_to(
        cx + outer + k,
        cy - r,
        cx + outer + r,
        cy - k,
        cx + outer + r,
        cy,
    );
    pb.cubic_to(
        cx + outer + r,
        cy + k,
        cx + outer + k,
        cy + r,
        cx + outer,
        cy + r,
    );
    pb.line_to(cx + inner, cy + r);
    pb.move_to(cx - bar, cy);
    pb.line_to(cx + bar, cy);
    if let Some(path) = pb.finish() {
        let mut paint = Paint {
            anti_alias: true,
            ..Paint::default()
        };
        paint.set_color(color);
        let stroke = Stroke {
            width: sw,
            line_cap: LineCap::Round,
            line_join: LineJoin::Round,
            ..Stroke::default()
        };
        let xf = Transform::from_rotate_at(-45.0, cx, cy);
        pixmap.stroke_path(&path, &paint, &stroke, xf, None);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;
    use tiny_skia::Pixmap;

    #[test]
    fn optical_stroke_width_clamps_expected_range() {
        assert!((optical_stroke_w(10.0) - 1.1).abs() < 1e-4);
        assert!((optical_stroke_w(16.0) - 1.36).abs() < 1e-4);
        assert!((optical_stroke_w(24.0) - 2.04).abs() < 1e-4);
        assert!((optical_stroke_w(32.0) - 2.4).abs() < 1e-4);
    }

    #[test]
    fn all_menu_icon_variants_render_non_empty_and_distinct() -> Result<(), &'static str> {
        let kinds = [
            MenuIconKind::Details,
            MenuIconKind::Metered,
            MenuIconKind::History,
            MenuIconKind::Card,
            MenuIconKind::Island,
            MenuIconKind::Pin,
            MenuIconKind::Hide,
            MenuIconKind::Switch,
            MenuIconKind::Snap,
            MenuIconKind::Link,
            MenuIconKind::Refresh,
            MenuIconKind::Settings,
            MenuIconKind::Exit,
        ];
        for sz in [16u32, 20, 24, 32] {
            let mut seen = HashSet::new();
            for kind in kinds {
                let mut pm = Pixmap::new(sz, sz).ok_or("Pixmap::new failed")?;
                let mut view = pm.as_mut();
                let c = sz as f32 * 0.5;
                draw_menu_icon(&mut view, c, c, sz as f32 * 0.85, kind, Color::WHITE);
                let non_empty = pm.data().as_chunks::<4>().0.iter().any(|px| px[3] > 0);
                assert!(non_empty, "icon {kind:?} sz={sz} rendered empty");
                assert!(
                    seen.insert(pm.data().to_vec()),
                    "duplicate glyph for {kind:?} sz={sz}"
                );
            }
        }
        Ok(())
    }
}
