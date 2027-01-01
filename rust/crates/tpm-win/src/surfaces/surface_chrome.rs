#![forbid(unsafe_code)]

//! Shared Apple HIG softening primitives for the non-main micro-surfaces (`DesktopCard`,
//! `DynamicIsland`, `HoverPreview`, `TrayMenu`, `IslandMenu`).

use tiny_skia::{Color, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::{
    headroom_palette, headroom_threshold_color, resolve_palette, HeadroomLevel, SemanticPalette,
};

use super::island_menu::{
    menu_height_dp, row_top_dp, IslandMenuAction, MENU_W_DP, PAD_DP, RADIUS_DP, ROW_H_DP,
    ROW_RADIUS_DP, SEP_AFTER_IDX, SEP_H_DP,
};
use super::layered_shadow::{
    draw_layered_shadow, pad_px as shadow_pad_px, popup_shadow_spec, POPUP_SHADOW_PAD_DP,
};
use super::{
    clear_active_rect, dp_to_px, flush_text_rows_alpha, hex_rgb, hex_rgba, SharedRenderer,
    SurfaceBacking, TextRow,
};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::gradients::{fill_h_grad_rrect, fill_v_grad_rrect};
use crate::render::icons::draw_checkmark;
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::{Win32Window, WindowSpec};

/// Soft DWM window frame border RGB for `DesktopCard` (HC uses solid `#5E626E`/`#8E94A4`).
#[inline]
pub(super) fn card_outer_border_rgb(is_dark: bool) -> (u8, u8, u8) {
    crate::render::palette_presets::resolve_card_outer_border_rgb(
        is_dark,
        crate::render::palette_presets::active_frame_palette(),
    )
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

/// Single outer border token for elevated non-main popups (solid HC border when `PaletteId::Hc`).
#[inline]
pub(super) fn soft_surface_border(is_dark: bool) -> Color {
    if crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc
    {
        return if is_dark {
            Color::from_rgba8(0x8E, 0x94, 0xA4, 255)
        } else {
            Color::from_rgba8(0x5E, 0x62, 0x6E, 255)
        };
    }
    if is_dark {
        Color::from_rgba8(255, 255, 255, 23)
    } else {
        Color::from_rgba8(15, 23, 42, 20)
    }
}

/// Soft hairline separator token (solid HC divider when `PaletteId::Hc`).
#[inline]
pub(super) fn soft_hairline_color(is_dark: bool, strong: bool) -> Color {
    if crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc
    {
        return if is_dark {
            Color::from_rgba8(0x8E, 0x94, 0xA4, 255)
        } else {
            Color::from_rgba8(0x5E, 0x62, 0x6E, 255)
        };
    }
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

pub(super) fn render_island_menu_backing(
    backing: &mut SurfaceBacking,
    items: &[(IslandMenuAction, String, bool)],
    hover_idx: Option<usize>,
    pressed_idx: Option<usize>,
    scale: f64,
    state: &ViewState,
    renderer: &SharedRenderer,
) -> Result<i32, String> {
    let is_dark = state.effective_is_dark();
    let pid = crate::render::palette_presets::palette_id_for_state(state);
    let _palette_guard = crate::render::palette_presets::PaletteFrameGuard::enter(pid);
    let pal = crate::render::palette_presets::resolve_palette_preset(is_dark, pid);
    let s = scale as f32;
    let h_dp = menu_height_dp(items.len());
    let cw = dp_to_px(MENU_W_DP, scale) as u32;
    let ch = dp_to_px(h_dp, scale) as u32;
    let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, scale);
    let pf = pad as f32;
    let pdp = pf / s;
    let w = cw + (pad as u32) * 2;
    let h = ch + (pad as u32) * 2;
    let radius = RADIUS_DP as f32 * s;
    backing.with_single_buffer(
        w,
        h,
        |mut view| {
            clear_active_rect(&mut view, w, h);
            draw_layered_shadow(
                &mut view,
                cw,
                ch,
                pad,
                radius,
                s,
                popup_shadow_spec(is_dark),
            );
            fill_v_grad_rrect(
                &mut view,
                [pf, pf, cw as f32, ch as f32, radius],
                hex_rgba(pal.card_top, 255),
                hex_rgba(pal.card_bottom, 255),
            );
            stroke_rounded_rect(
                &mut view,
                pf,
                pf,
                cw as f32,
                ch as f32,
                radius,
                1.0,
                soft_surface_border(is_dark),
            );
            if items.len() > SEP_AFTER_IDX + 1 {
                let sy = (PAD_DP + (SEP_AFTER_IDX + 1) as f64 * ROW_H_DP + SEP_H_DP * 0.5) as f32;
                draw_inset_hairline_px(
                    &mut view,
                    pf + 10.0 * s,
                    pf + sy * s,
                    cw as f32 - 20.0 * s,
                    is_dark,
                    true,
                );
            }
            let mut text_items: Vec<TextRow> = Vec::with_capacity(items.len());
            for (i, (_, label, checked)) in items.iter().enumerate() {
                let ry = row_top_dp(i) as f32;
                if pressed_idx == Some(i) || hover_idx == Some(i) {
                    let is_press = pressed_idx == Some(i);
                    let hc = if is_press {
                        if is_dark {
                            Color::from_rgba8(0x42, 0x46, 0x54, 255)
                        } else {
                            hex_rgba(pal.pressed, 255)
                        }
                    } else if is_dark {
                        Color::from_rgba8(0x34, 0x37, 0x42, 255)
                    } else {
                        hex_rgba(pal.hover, 255)
                    };
                    let ins = if is_press { 0.5 } else { 0.0 };
                    fill_rounded_rect(
                        &mut view,
                        pf + PAD_DP as f32 * s + ins,
                        pf + ry * s + ins,
                        (MENU_W_DP - PAD_DP * 2.0) as f32 * s - ins * 2.0,
                        ROW_H_DP as f32 * s - ins * 2.0,
                        ROW_RADIUS_DP * s,
                        hc,
                    );
                }
                if *checked {
                    draw_checkmark(
                        &mut view,
                        pf + (MENU_W_DP as f32 - 18.0) * s,
                        pf + (ry + ROW_H_DP as f32 * 0.5) * s,
                        10.0 * s,
                        hex_rgba(pal.accent, 255),
                    );
                }
                text_items.push((
                    label.clone(),
                    pdp + 12.0,
                    pdp + ry + 6.0,
                    MENU_W_DP as f32 - 38.0,
                    TextRole::Body,
                    11.0,
                    hex_rgb(pal.text),
                ));
            }
            text_items
        },
        |dib, text_items| {
            flush_text_rows_alpha(dib, renderer.dwrite.as_ref(), &text_items, 20.0, 0, s);
        },
    )?;
    Ok(pad)
}
