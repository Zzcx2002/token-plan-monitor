#![forbid(unsafe_code)]

//! All 16 anti-aliased vector icon primitives matching `ui_tk/tk_icons.py`.

use std::f32::consts::PI;

use tiny_skia::{Color, LineCap, LineJoin, PathBuilder, PixmapMut, Stroke, Transform};

use super::canvas::{arc_path, fill_circle, fill_rounded_rect, stroke_rounded_rect};

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ThemeIconKind {
    Light,
    Dark,
    System,
}

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ChromeGlyphKind {
    Minimize,
    Maximize,
    Restore,
    Close,
}

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PhaseIconKind {
    Running,
    WaitingApproval,
    Completed,
    Waiting,
    Idle,
    Error,
}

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
    Exit,
}

fn stroke_line(pixmap: &mut PixmapMut<'_>, pts: &[(f32, f32)], width: f32, color: Color) {
    if pts.len() < 2 {
        return;
    }
    let mut pb = PathBuilder::new();
    pb.move_to(pts[0].0, pts[0].1);
    for &(x, y) in &pts[1..] {
        pb.line_to(x, y);
    }
    if let Some(path) = pb.finish() {
        let mut paint = tiny_skia::Paint::default();
        paint.set_color(color);
        paint.anti_alias = true;
        let stroke = Stroke {
            width,
            line_cap: LineCap::Round,
            line_join: LineJoin::Round,
            ..Stroke::default()
        };
        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
}

/// 1. Refresh icon (290° open arc + triangle head).
#[allow(dead_code)]
pub fn draw_refresh_icon(pixmap: &mut PixmapMut<'_>, cx: f32, cy: f32, size: f32, color: Color) {
    let r = size * 0.36;
    if let Some(path) = arc_path(cx, cy, r, -40.0, 290.0) {
        let mut paint = tiny_skia::Paint::default();
        paint.set_color(color);
        paint.anti_alias = true;
        let stroke = Stroke {
            width: (size * 0.12).max(1.2),
            line_cap: LineCap::Round,
            ..Stroke::default()
        };
        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
    let tip_angle = -40.0_f32 * PI / 180.0;
    let (sy, sx) = tip_angle.sin_cos();
    let ax = cx + r * sx;
    let ay = cy + r * sy;
    let arm = size * 0.18;
    stroke_line(
        pixmap,
        &[
            (ax - arm * 0.2, ay - arm),
            (ax, ay),
            (ax + arm * 0.9, ay - arm * 0.2),
        ],
        (size * 0.12).max(1.2),
        color,
    );
}

/// 2. Spinner frame (210° arc stepped in 24° increments).
#[allow(dead_code)]
pub fn draw_spinner_frame(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size: f32,
    frame_idx: usize,
    color: Color,
) {
    let start = (frame_idx % 15) as f32 * 24.0;
    if let Some(path) = arc_path(cx, cy, size * 0.38, start, 210.0) {
        let mut paint = tiny_skia::Paint::default();
        paint.set_color(color);
        paint.anti_alias = true;
        let stroke = Stroke {
            width: (size * 0.13).max(1.3),
            line_cap: LineCap::Round,
            ..Stroke::default()
        };
        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
}

/// 3. Theme icon (`Light` sun / `Dark` crescent / `System` split circle).
pub fn draw_theme_icon(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size: f32,
    kind: ThemeIconKind,
    color: Color,
) {
    let r = size * 0.24;
    match kind {
        ThemeIconKind::Light => {
            fill_circle(pixmap, cx, cy, r, color);
            for i in 0..8 {
                let a = (i as f32) * PI * 0.25;
                let (sy, sx) = a.sin_cos();
                stroke_line(
                    pixmap,
                    &[
                        (cx + sx * size * 0.34, cy + sy * size * 0.34),
                        (cx + sx * size * 0.46, cy + sy * size * 0.46),
                    ],
                    (size * 0.09).max(1.0),
                    color,
                );
            }
        }
        ThemeIconKind::Dark => {
            if let Some(path) = arc_path(cx, cy, size * 0.34, 40.0, 250.0) {
                let mut paint = tiny_skia::Paint::default();
                paint.set_color(color);
                paint.anti_alias = true;
                let stroke = Stroke {
                    width: (size * 0.13).max(1.4),
                    line_cap: LineCap::Round,
                    ..Stroke::default()
                };
                pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
            }
        }
        ThemeIconKind::System => {
            stroke_rounded_rect(
                pixmap,
                cx - size * 0.38,
                cy - size * 0.38,
                size * 0.76,
                size * 0.76,
                size * 0.38,
                (size * 0.09).max(1.0),
                color,
            );
            fill_rounded_rect(
                pixmap,
                cx,
                cy - size * 0.32,
                size * 0.32,
                size * 0.64,
                size * 0.16,
                color,
            );
        }
    }
}

/// 4. Agent phase icon (static hollow ring for `waiting`, no pulse).
pub fn draw_phase_icon(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size: f32,
    kind: PhaseIconKind,
    color: Color,
    cutout_bg: Color,
) {
    let r = size * 0.42;
    match kind {
        PhaseIconKind::Waiting => {
            stroke_rounded_rect(
                pixmap,
                cx - r,
                cy - r,
                r * 2.0,
                r * 2.0,
                r,
                (size * 0.16).max(1.4),
                color,
            );
        }
        PhaseIconKind::Idle => {
            stroke_rounded_rect(
                pixmap,
                cx - r,
                cy - r,
                r * 2.0,
                r * 2.0,
                r,
                (size * 0.12).max(1.1),
                color,
            );
        }
        PhaseIconKind::Completed => {
            fill_circle(pixmap, cx, cy, r, color);
            draw_checkmark(pixmap, cx, cy, size * 0.56, cutout_bg);
        }
        PhaseIconKind::WaitingApproval => {
            fill_circle(pixmap, cx, cy, r, color);
            stroke_line(
                pixmap,
                &[(cx, cy - r * 0.5), (cx, cy + r * 0.12)],
                (size * 0.14).max(1.2),
                cutout_bg,
            );
            fill_circle(pixmap, cx, cy + r * 0.46, (size * 0.09).max(0.9), cutout_bg);
        }
        PhaseIconKind::Running | PhaseIconKind::Error => {
            fill_circle(pixmap, cx, cy, r, color);
        }
    }
}

/// 5. Subagent L-branch glyph.
#[allow(dead_code)]
pub fn draw_subagent_branch(pixmap: &mut PixmapMut<'_>, x: f32, y: f32, size: f32, color: Color) {
    stroke_line(
        pixmap,
        &[
            (x, y),
            (x, y + size * 0.65),
            (x + size * 0.75, y + size * 0.65),
        ],
        1.4,
        color,
    );
}

/// 6. Chevron (`expanded == false` -> right, `true` -> down).
#[allow(dead_code)]
pub fn draw_chevron(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size: f32,
    expanded: bool,
    color: Color,
) {
    let h = size * 0.25;
    let pts = if expanded {
        [
            (cx - h, cy - h * 0.6),
            (cx, cy + h * 0.7),
            (cx + h, cy - h * 0.6),
        ]
    } else {
        [
            (cx - h * 0.6, cy - h),
            (cx + h * 0.7, cy),
            (cx - h * 0.6, cy + h),
        ]
    };
    stroke_line(pixmap, &pts, 1.5, color);
}

/// 7. Win11 titlebar chrome glyphs (`10dp` nominal, crisp `1px` line weight).
pub fn draw_chrome_glyph(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size: f32,
    kind: ChromeGlyphKind,
    color: Color,
) {
    let half = size * 0.5;
    match kind {
        ChromeGlyphKind::Minimize => {
            stroke_line(pixmap, &[(cx - half, cy), (cx + half, cy)], 1.0, color);
        }
        ChromeGlyphKind::Maximize => {
            stroke_rounded_rect(pixmap, cx - half, cy - half, size, size, 0.0, 1.0, color);
        }
        ChromeGlyphKind::Restore => {
            let s = size * 0.78;
            stroke_rounded_rect(pixmap, cx - half, cy - half + 2.0, s, s, 0.0, 1.0, color);
            stroke_line(
                pixmap,
                &[
                    (cx - half + 2.0, cy - half),
                    (cx + half, cy - half),
                    (cx + half, cy + half - 2.0),
                ],
                1.0,
                color,
            );
        }
        ChromeGlyphKind::Close => {
            stroke_line(
                pixmap,
                &[(cx - half, cy - half), (cx + half, cy + half)],
                1.1,
                color,
            );
            stroke_line(
                pixmap,
                &[(cx + half, cy - half), (cx - half, cy + half)],
                1.1,
                color,
            );
        }
    }
}

/// 8. Multi-bar capsule wave indicator.
#[allow(dead_code)]
pub fn draw_wave_bars(pixmap: &mut PixmapMut<'_>, x: f32, cy: f32, heights: &[f32], color: Color) {
    for (i, &bh) in heights.iter().enumerate() {
        let bx = x + i as f32 * 4.0;
        fill_rounded_rect(pixmap, bx, cy - bh * 0.5, 2.2, bh, 1.1, color);
    }
}

/// 9. Magnetic top snap indicator pill (`32×2.5dp`).
pub fn draw_snap_indicator(pixmap: &mut PixmapMut<'_>, cx: f32, y: f32, scale: f32, color: Color) {
    let w = 32.0 * scale;
    let h = 2.5 * scale;
    fill_rounded_rect(pixmap, cx - w * 0.5, y, w, h, h * 0.5, color);
}

/// 10. Island subagent L/T branch rail (`21dp` wide, `rail_x = 8dp`, `stroke = 1.5dp`).
pub fn draw_branch_rail(
    pixmap: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    row_h: f32,
    scale: f32,
    is_last: bool,
    color: Color,
) {
    let rail_x = x + 8.0 * scale;
    let mid_y = y + row_h * 0.5;
    let end_y = if is_last { mid_y } else { y + row_h };
    let sw = 1.5 * scale;
    stroke_line(pixmap, &[(rail_x, y), (rail_x, end_y)], sw, color);
    stroke_line(
        pixmap,
        &[(rail_x, mid_y), (x + 18.0 * scale, mid_y)],
        sw,
        color,
    );
}

/// 11. Anti-aliased solid dot.
#[allow(dead_code)]
pub fn draw_dot(pixmap: &mut PixmapMut<'_>, cx: f32, cy: f32, radius: f32, color: Color) {
    fill_circle(pixmap, cx, cy, radius, color);
}

/// 12. Expanding concentric pulse halo.
#[allow(dead_code)]
pub fn draw_ring_halo(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    base_r: f32,
    phase: f32,
    color: Color,
) {
    let p = phase.clamp(0.0, 1.0);
    let r = base_r * (1.0 + 0.8 * p);
    let alpha = ((1.0 - p) * 0.55 * 255.0).round() as u8;
    let c = Color::from_rgba8(
        (color.red() * 255.0) as u8,
        (color.green() * 255.0) as u8,
        (color.blue() * 255.0) as u8,
        alpha,
    );
    stroke_rounded_rect(pixmap, cx - r, cy - r, r * 2.0, r * 2.0, r, 1.5, c);
}

/// 13. Minimal wireframe menu icon (`16×16dp`).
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
            fill_circle(pixmap, cx, cy, size * 0.12, color);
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
        _ => {
            stroke_rounded_rect(
                pixmap,
                cx - size * 0.34,
                cy - size * 0.26,
                size * 0.68,
                size * 0.52,
                size * 0.12,
                1.3,
                color,
            );
        }
    }
}

/// 14. Toggle switch capsule.
#[allow(clippy::too_many_arguments, dead_code)]
pub fn draw_toggle_switch(
    pixmap: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    checked: bool,
    track_color: Color,
    thumb_color: Color,
) {
    fill_rounded_rect(pixmap, x, y, w, h, h * 0.5, track_color);
    let r = (h - 4.0) * 0.5;
    let cx = if checked {
        x + w - h * 0.5
    } else {
        x + h * 0.5
    };
    fill_circle(pixmap, cx, y + h * 0.5, r, thumb_color);
}

/// 15. Radio indicator.
#[allow(dead_code)]
pub fn draw_radio_indicator(
    pixmap: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    r: f32,
    selected: bool,
    color: Color,
) {
    stroke_rounded_rect(pixmap, cx - r, cy - r, r * 2.0, r * 2.0, r, 1.4, color);
    if selected {
        fill_circle(pixmap, cx, cy, r * 0.52, color);
    }
}

/// 16. Rounded-cap checkmark.
pub fn draw_checkmark(pixmap: &mut PixmapMut<'_>, cx: f32, cy: f32, size: f32, color: Color) {
    let s = size * 0.42;
    stroke_line(
        pixmap,
        &[
            (cx - s, cy + s * 0.05),
            (cx - s * 0.22, cy + s * 0.78),
            (cx + s, cy - s * 0.68),
        ],
        (size * 0.18).max(1.3),
        color,
    );
}
