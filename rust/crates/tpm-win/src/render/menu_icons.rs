#![forbid(unsafe_code)]

//! Minimal wireframe 16x16dp menu icon glyphs (`MenuIconKind`).

use tiny_skia::{Color, LineCap, LineJoin, PathBuilder, PixmapMut, Stroke, Transform};

use super::canvas::{fill_circle, stroke_rounded_rect};
use super::icons::{draw_refresh_icon, stroke_line};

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

/// Draw a distinct wireframe menu icon (`16×16dp`) centered at `(cx, cy)`.
#[allow(dead_code)]
pub fn draw_menu_icon(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size: f32,
    kind: MenuIconKind,
    color: Color,
) {
    match kind {
        MenuIconKind::Refresh => draw_refresh_icon(pixmap, cx, cy, size, color),
        MenuIconKind::Settings | MenuIconKind::Tune => {
            // Wireframe gear icon (6 teeth + ring + center hole).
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
                    (size * 0.13).max(1.6),
                    color,
                );
            }
            stroke_rounded_rect(
                pixmap,
                cx - r_mid,
                cy - r_mid,
                r_mid * 2.0,
                r_mid * 2.0,
                r_mid,
                1.3,
                color,
            );
            stroke_rounded_rect(
                pixmap,
                cx - size * 0.10,
                cy - size * 0.10,
                size * 0.20,
                size * 0.20,
                size * 0.10,
                1.1,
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
                1.4,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.28, cy - size * 0.28),
                    (cx - size * 0.28, cy + size * 0.28),
                ],
                1.4,
                color,
            );
        }
        MenuIconKind::Details => {
            stroke_rounded_rect(
                pixmap,
                cx - size * 0.30,
                cy - size * 0.34,
                size * 0.60,
                size * 0.68,
                size * 0.10,
                1.3,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.16, cy - size * 0.10),
                    (cx + size * 0.16, cy - size * 0.10),
                ],
                1.2,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.16, cy + size * 0.12),
                    (cx + size * 0.10, cy + size * 0.12),
                ],
                1.2,
                color,
            );
        }
        MenuIconKind::Metered => {
            let base_y = cy + size * 0.28;
            stroke_line(
                pixmap,
                &[(cx - size * 0.34, base_y), (cx + size * 0.34, base_y)],
                1.2,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.22, base_y),
                    (cx - size * 0.22, cy + size * 0.04),
                ],
                2.0,
                color,
            );
            stroke_line(pixmap, &[(cx, base_y), (cx, cy - size * 0.28)], 2.0, color);
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.22, base_y),
                    (cx + size * 0.22, cy - size * 0.10),
                ],
                2.0,
                color,
            );
        }
        MenuIconKind::History => {
            stroke_rounded_rect(
                pixmap,
                cx - size * 0.34,
                cy - size * 0.34,
                size * 0.68,
                size * 0.68,
                size * 0.34,
                1.3,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx, cy - size * 0.20),
                    (cx, cy),
                    (cx + size * 0.16, cy + size * 0.10),
                ],
                1.3,
                color,
            );
        }
        MenuIconKind::Card => {
            stroke_rounded_rect(
                pixmap,
                cx - size * 0.36,
                cy - size * 0.26,
                size * 0.72,
                size * 0.52,
                size * 0.12,
                1.3,
                color,
            );
            fill_circle(pixmap, cx - size * 0.16, cy, size * 0.09, color);
            stroke_line(pixmap, &[(cx, cy), (cx + size * 0.22, cy)], 1.4, color);
        }
        MenuIconKind::Island => {
            stroke_rounded_rect(
                pixmap,
                cx - size * 0.40,
                cy - size * 0.18,
                size * 0.80,
                size * 0.36,
                size * 0.18,
                1.3,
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
                1.5,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.24, cy + size * 0.02),
                    (cx + size * 0.24, cy + size * 0.02),
                ],
                1.4,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.12, cy - size * 0.30),
                    (cx - size * 0.12, cy + size * 0.02),
                ],
                1.2,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.12, cy - size * 0.30),
                    (cx + size * 0.12, cy + size * 0.02),
                ],
                1.2,
                color,
            );
            stroke_line(
                pixmap,
                &[(cx, cy + size * 0.02), (cx, cy + size * 0.34)],
                1.3,
                color,
            );
        }
        MenuIconKind::Hide => {
            stroke_rounded_rect(
                pixmap,
                cx - size * 0.34,
                cy - size * 0.18,
                size * 0.68,
                size * 0.36,
                size * 0.18,
                1.2,
                color,
            );
            fill_circle(pixmap, cx, cy, size * 0.08, color);
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.30, cy + size * 0.26),
                    (cx + size * 0.30, cy - size * 0.26),
                ],
                1.4,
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
                1.3,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.14, cy - size * 0.24),
                    (cx + size * 0.28, cy - size * 0.12),
                ],
                1.3,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx + size * 0.30, cy + size * 0.12),
                    (cx - size * 0.28, cy + size * 0.12),
                ],
                1.3,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.14, cy + size * 0.24),
                    (cx - size * 0.28, cy + size * 0.12),
                ],
                1.3,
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
                1.8,
                color,
            );
            stroke_line(
                pixmap,
                &[(cx, cy + size * 0.30), (cx, cy - size * 0.10)],
                1.4,
                color,
            );
            stroke_line(
                pixmap,
                &[
                    (cx - size * 0.16, cy + size * 0.04),
                    (cx, cy - size * 0.10),
                    (cx + size * 0.16, cy + size * 0.04),
                ],
                1.4,
                color,
            );
        }
        MenuIconKind::Link => draw_link_icon(pixmap, cx, cy, size, color),
    }
}

/// Crisp diagonal 16dp linear chain-link glyph (zero `RadialGradient`).
fn draw_link_icon(pixmap: &mut PixmapMut<'_>, cx: f32, cy: f32, size: f32, color: Color) {
    let r = size * 0.17;
    let k = 0.552_284_8 * r;
    let sw = (size * 0.088).max(1.3);
    let inner = size * 0.08;
    let outer = size * 0.23;
    let bar = size * 0.15;
    let mut pb = PathBuilder::new();
    // Left open rounded U-loop.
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
    // Right open rounded U-loop.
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
    // Center bridge segment.
    pb.move_to(cx - bar, cy);
    pb.line_to(cx + bar, cy);
    if let Some(path) = pb.finish() {
        let mut paint = tiny_skia::Paint {
            anti_alias: true,
            ..tiny_skia::Paint::default()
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
        let mut seen = HashSet::new();
        for kind in kinds {
            let mut pm = Pixmap::new(24, 24).ok_or("Pixmap::new failed")?;
            let mut view = pm.as_mut();
            draw_menu_icon(&mut view, 12.0, 12.0, 18.0, kind, Color::WHITE);
            let non_empty = pm.data().as_chunks::<4>().0.iter().any(|px| px[3] > 0);
            assert!(non_empty, "icon {kind:?} rendered empty");
            assert!(
                seen.insert(pm.data().to_vec()),
                "duplicate glyph for {kind:?}"
            );
        }
        Ok(())
    }
}
