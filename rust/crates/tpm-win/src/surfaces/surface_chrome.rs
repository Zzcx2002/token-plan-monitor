#![forbid(unsafe_code)]

//! Shared Apple HIG softening primitives for the non-main micro-surfaces (`DesktopCard`,
//! `DynamicIsland`, `HoverPreview`, `TrayMenu`, `IslandMenu`).

use tiny_skia::{Color, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::{
    headroom_palette, headroom_threshold_color, resolve_palette, HeadroomLevel, SemanticPalette,
};

use super::{dp_to_px, hex_rgb, hex_rgba};
use crate::render::canvas::fill_rounded_rect;
use crate::render::gradients::{fill_h_grad_rrect, fill_v_grad_rrect};
use crate::win32_sys::window::{Win32Window, WindowSpec};

/// Soft DWM window frame border RGB for `DesktopCard` (`#2B2D34` D / `#DCE0E7` L).
#[inline]
pub(super) const fn card_outer_border_rgb(is_dark: bool) -> (u8, u8, u8) {
    if is_dark {
        (0x2B, 0x2D, 0x34)
    } else {
        (0xDC, 0xE0, 0xE7)
    }
}

/// Create the opaque `DesktopCard` Win32 window with softened DWM border RGB.
pub(super) fn create_card_window(
    x: i32,
    y: i32,
    w: f64,
    h: f64,
    is_dark: bool,
    topmost: bool,
) -> Result<(Win32Window, f64, i32, i32), String> {
    let pal = resolve_palette(is_dark);
    let win = Win32Window::create_with_topmost(
        &WindowSpec {
            title: "Token Plan Monitor Card",
            x,
            y,
            width: w as i32,
            height: h as i32,
            layered: false,
            tool_window: true,
            resizable: true,
            is_dark,
            surface_rgb: hex_rgb(pal.surface),
            border_rgb: card_outer_border_rgb(is_dark),
            small_round: false,
        },
        topmost,
    )?;
    let sc = win.dpi_scale();
    let (w_px, h_px) = (dp_to_px(w, sc), dp_to_px(h, sc));
    if (sc - 1.0).abs() > 0.01 {
        win.resize(w_px, h_px);
    }
    Ok((win, sc, w_px, h_px))
}

/// Single soft outer border token for elevated non-main popups (`rgba(15,23,42,0.08)` L / `rgba(255,255,255,0.09)` D).
#[inline]
pub(super) fn soft_surface_border(is_dark: bool) -> Color {
    if is_dark {
        Color::from_rgba8(255, 255, 255, 23)
    } else {
        Color::from_rgba8(15, 23, 42, 20)
    }
}

/// Soft hairline separator token (`0.05` subtle / `0.06` structural).
#[inline]
pub(super) fn soft_hairline_color(is_dark: bool, strong: bool) -> Color {
    let a = if strong { 15 } else { 13 };
    if is_dark {
        Color::from_rgba8(255, 255, 255, a)
    } else {
        Color::from_rgba8(15, 23, 42, a)
    }
}

/// Draw a physical `1px`-snapped horizontal inset hairline in DIPs (`(y * scale).round() + 0.5`).
#[inline(never)]
#[allow(dead_code)]
pub(super) fn draw_inset_hairline(
    pm: &mut PixmapMut<'_>,
    x_dp: f32,
    y_dp: f32,
    w_dp: f32,
    inset_dp: f32,
    scale: f32,
    is_dark: bool,
) {
    let x0 = (x_dp + inset_dp) * scale;
    let w_px = (w_dp - inset_dp * 2.0) * scale;
    draw_inset_hairline_px(pm, x0, y_dp * scale, w_px, is_dark, false);
}

/// Draw a physical `1px`-snapped horizontal hairline in pixel coordinates (`y.round() + 0.5`).
#[inline(never)]
pub(super) fn draw_inset_hairline_px(
    pm: &mut PixmapMut<'_>,
    x0_px: f32,
    y_px: f32,
    w_px: f32,
    is_dark: bool,
    strong: bool,
) {
    if w_px <= 1.0 || !x0_px.is_finite() || !y_px.is_finite() {
        return;
    }
    let y_snap = y_px.round() + 0.5;
    let mut pb = PathBuilder::new();
    pb.move_to(x0_px, y_snap);
    pb.line_to(x0_px + w_px, y_snap);
    let Some(path) = pb.finish() else {
        return;
    };
    let mut paint = Paint {
        anti_alias: false,
        ..Paint::default()
    };
    paint.set_color(soft_hairline_color(is_dark, strong));
    pm.stroke_path(
        &path,
        &paint,
        &Stroke {
            width: 1.0,
            ..Stroke::default()
        },
        Transform::identity(),
        None,
    );
}

/// Blend a single-row white top specular rim that fades smoothly into rounded corners (no abrupt cutoff).
#[inline(never)]
pub(super) fn stroke_smooth_top_rim(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    r: f32,
    peak_alpha: u8,
) {
    if w <= 4.0 || peak_alpha == 0 || !x.is_finite() || !y.is_finite() || !r.is_finite() {
        return;
    }
    let yi = (y + 1.0).round() as i32;
    if yi < 0 || yi >= pm.height() as i32 {
        return;
    }
    let dy = 1.0_f32.min(r.max(0.0));
    let corner_dx = if r > 0.5 {
        (r - (2.0 * r * dy - dy * dy).max(0.0).sqrt()).max(0.0)
    } else {
        0.0
    };
    let start = x + corner_dx + 0.5;
    let end = x + w - corner_dx - 0.5;
    let span = end - start;
    if span <= 2.0 {
        return;
    }
    let fade = (r * 0.9 + 8.0).min(span * 0.45);
    let pm_w = pm.width() as usize;
    let x0 = start.floor().max(0.0) as usize;
    let x1 = end.ceil().min(pm_w as f32).max(0.0) as usize;
    let row_off = yi as usize * pm_w * 4;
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
        let sa = (f32::from(peak_alpha) * smooth).round().clamp(0.0, 255.0) as u32;
        if sa == 0 {
            continue;
        }
        let off = row_off + xi * 4;
        if off + 4 > data.len() {
            break;
        }
        let inv = 255 - sa;
        data[off] = (sa + (u32::from(data[off]) * inv + 127) / 255).min(255) as u8;
        data[off + 1] = (sa + (u32::from(data[off + 1]) * inv + 127) / 255).min(255) as u8;
        data[off + 2] = (sa + (u32::from(data[off + 2]) * inv + 127) / 255).min(255) as u8;
        data[off + 3] = (sa + (u32::from(data[off + 3]) * inv + 127) / 255).min(255) as u8;
    }
}

/// Card-local 2-stop soft progress bar with softened quartile ticks (`0.12` L / `0.10` D).
#[inline(never)]
pub(super) fn draw_card_progress_bar(
    v: &mut PixmapMut<'_>,
    rect: [f32; 4],
    rem_pct: f64,
    thresh_pct: f64,
    level: HeadroomLevel,
    pal: &SemanticPalette,
    is_dark: bool,
) {
    let [x, y, w, h] = rect;
    if w <= 1.0 || h <= 1.0 {
        return;
    }
    let radius = h * 0.5;
    if rem_pct <= 0.0 {
        fill_rounded_rect(v, x, y, w, h, radius, hex_rgba(pal.depleted_trough, 255));
    } else {
        let (t0, t1) = if is_dark {
            (
                Color::from_rgba8(0x1E, 0x22, 0x2B, 255),
                Color::from_rgba8(0x2A, 0x2F, 0x3B, 255),
            )
        } else {
            (
                Color::from_rgba8(0xD9, 0xE0, 0xEC, 255),
                Color::from_rgba8(0xE5, 0xEA, 0xF2, 255),
            )
        };
        fill_v_grad_rrect(v, [x, y, w, h, radius], t0, t1);
    }

    let mut tp = Paint::default();
    tp.set_color(if is_dark {
        Color::from_rgba8(255, 255, 255, 26)
    } else {
        Color::from_rgba8(15, 23, 42, 31)
    });
    let (ty, th) = (y.round() + 1.0, (h.round() - 2.0).max(1.0));
    for frac in [0.25_f32, 0.50, 0.75] {
        if let Some(r) = tiny_skia::Rect::from_xywh((x + w * frac).round(), ty, 1.0, th) {
            v.fill_rect(r, &tp, Transform::identity(), None);
        }
    }

    let fw = (w * (rem_pct.clamp(0.0, 100.0) / 100.0) as f32).max(0.0);
    if fw >= 1.5 {
        let (sh, eh) = headroom_palette(pal, level);
        let fr = radius.min(fw * 0.5);
        fill_h_grad_rrect(v, [x, y, fw, h, fr], hex_rgba(sh, 255), hex_rgba(eh, 255));
        let sheen_h = (h * 0.55).max(1.0);
        fill_v_grad_rrect(
            v,
            [x, y, fw, sheen_h, fr.min(sheen_h * 0.5)],
            Color::from_rgba8(255, 255, 255, if is_dark { 42 } else { 56 }),
            Color::from_rgba8(255, 255, 255, 0),
        );
        let gw = (h * 1.4).min(fw);
        if gw >= 1.5 {
            fill_h_grad_rrect(
                v,
                [x + fw - gw, y, gw, h, radius.min(gw * 0.5)],
                Color::from_rgba8(255, 255, 255, 0),
                Color::from_rgba8(255, 255, 255, 88),
            );
        }
    }
    if thresh_pct > 0.0 && thresh_pct < 100.0 {
        let tx = x + w * (thresh_pct as f32 / 100.0);
        let mut pb = PathBuilder::new();
        pb.move_to(tx, y - 1.5);
        pb.line_to(tx, y + h + 1.5);
        if let Some(line) = pb.finish() {
            let mut p = Paint {
                anti_alias: true,
                ..Paint::default()
            };
            p.set_color(hex_rgba(
                headroom_threshold_color(pal, rem_pct, thresh_pct),
                255,
            ));
            v.stroke_path(
                &line,
                &p,
                &Stroke {
                    width: 1.3,
                    ..Stroke::default()
                },
                Transform::identity(),
                None,
            );
        }
    }
}
