#![forbid(unsafe_code)]

//! Shared zero-GDI rendering context and 4 resident M2-B micro-surfaces.
//! All surfaces share a single `DWriteEngine` and `BrandIconPool`,
//! and release backing `DibSurface`/`Pixmap` buffers immediately when hidden.

mod backing;
pub mod card;
pub(crate) mod card_chips;
pub(crate) mod card_chrome;
pub(crate) mod card_chrome_rings;
pub(crate) mod card_render;
pub(crate) mod card_tooltip;
pub mod hover_preview;
pub(crate) mod hover_render;
mod hover_sections;
pub mod island;
pub mod island_geom;
pub mod island_menu;
pub(crate) mod island_pulse_dirty;
mod island_render;
mod island_render_collapsed;
mod island_render_expanded;
mod island_snap;
pub(crate) mod island_title;
pub(crate) mod layered_popup_fade;
pub mod layered_shadow;
pub mod menu;
mod menu_input;
mod menu_render;
pub(crate) mod menu_summary;
#[cfg(feature = "ui-snapshot")]
pub(crate) mod snapshot_hooks;
mod surface_chrome;
pub mod tray;

#[cfg(test)]
pub(crate) use self::backing::validate_layered_frame;
#[cfg(test)]
pub(crate) use self::island_geom::island_summary_pill;
#[cfg(test)]
pub(crate) use self::island_snap::visible_rows_with_groups_keyed;
pub(crate) use backing::dib_pixmap_mut;
#[cfg(test)]
pub(crate) use backing::RowAlphaStats;
pub use backing::SurfaceBacking;

use tiny_skia::PixmapMut;
use tpm_core::presentation::parse_hex_rgb;

use crate::render::brand_icons::BrandIconPool;
use crate::win32_sys::dib::DibSurface;
use crate::win32_sys::dwrite::{text_box_max_h_dp, DWriteEngine, TextDrawItem, TextRole};

pub(crate) type TextRow = (String, f32, f32, f32, TextRole, f32, (u8, u8, u8));

/// Shared rendering resources reused across every micro-surface to keep `Private WS <= 12 MB`.
pub struct SharedRenderer {
    pub dwrite: Option<DWriteEngine>,
    #[cfg(feature = "bench-harness")]
    pub engine_name: &'static str,
    pub icons: &'static BrandIconPool,
    /// Single shared `48×48×4 = 9,216 B` micro-buffer for `R10E` dirty-rect phase icon ticks.
    pub phase_micro_buf:
        std::cell::RefCell<Box<[u8; crate::render::agent_phase_anim::MICRO_BUF_BYTES]>>,
}

impl SharedRenderer {
    pub fn new() -> Self {
        let (dwrite, _engine_name) = match DWriteEngine::try_new() {
            Ok(dw) => (Some(dw), "gdi_dib_dwrite"),
            Err(_) => (None, "gdi_dib_gdi"),
        };
        Self {
            dwrite,
            #[cfg(feature = "bench-harness")]
            engine_name: _engine_name,
            icons: BrandIconPool::global(),
            phase_micro_buf: std::cell::RefCell::new(Box::new(
                [0u8; crate::render::agent_phase_anim::MICRO_BUF_BYTES],
            )),
        }
    }
}

/// Fill the active `(w, h)` rows of a strided premultiplied RGBA `PixmapMut` with a solid color.
pub fn fill_active_rect(pm: &mut PixmapMut<'_>, w: u32, h: u32, rgb: (u8, u8, u8)) {
    let stride = pm.width() as usize * 4;
    let active_bytes = (w.min(pm.width()) as usize) * 4;
    let rows = h.min(pm.height()) as usize;
    if active_bytes == 0 || rows == 0 {
        return;
    }
    let data = pm.data_mut();
    let (first, rest) = data.split_at_mut(stride.min(data.len()));
    let px = [rgb.0, rgb.1, rgb.2, 255];
    let pair = [rgb.0, rgb.1, rgb.2, 255, rgb.0, rgb.1, rgb.2, 255];
    let (pairs, rem) = first[..active_bytes].as_chunks_mut::<8>();
    for chunk in pairs {
        *chunk = pair;
    }
    if rem.len() == 4 {
        rem.copy_from_slice(&px);
    }
    let src = &first[..active_bytes];
    for dst in rest.chunks_mut(stride).take(rows - 1) {
        if dst.len() >= active_bytes {
            dst[..active_bytes].copy_from_slice(src);
        }
    }
}

/// Fill the top 32dp solid lock band (`0..lock_px`) of a surface `PixmapMut`.
pub fn fill_top_band(pm: &mut PixmapMut<'_>, w: u32, h: u32, s: f32, rgb: (u8, u8, u8)) {
    fill_active_rect(pm, w, (32.0 * s).round().clamp(1.0, h as f32) as u32, rgb);
}

/// Fast opaque vertical 2-stop gradient over rows `y0..h` (`x in 0..w`), leaving `0..y0` untouched.
/// Reuses `copy_within` across identical quantized RGB rows (98%+ of L0 canvas rows).
pub fn fill_v_grad_rows(
    pm: &mut tiny_skia::PixmapMut<'_>,
    w: u32,
    y0: u32,
    h: u32,
    top: (u8, u8, u8),
    bot: (u8, u8, u8),
) {
    let pm_w = pm.width() as usize;
    let pm_h = pm.height();
    let active_bytes = (w.min(pm.width()) as usize) * 4;
    let y_start = y0.min(pm_h);
    let y_end = h.min(pm_h);
    if active_bytes == 0 || y_start >= y_end {
        return;
    }
    let rows = (y_end - y_start) as usize;
    let denom = (rows.saturating_sub(1)).max(1) as f32;
    let stride = pm_w * 4;
    let data = pm.data_mut();
    let mut prev_rgb: Option<(u8, u8, u8)> = None;
    let mut prev_off = 0usize;
    for i in 0..rows {
        let t = i as f32 / denom;
        let rgb = (
            (f32::from(top.0) + (f32::from(bot.0) - f32::from(top.0)) * t).round() as u8,
            (f32::from(top.1) + (f32::from(bot.1) - f32::from(top.1)) * t).round() as u8,
            (f32::from(top.2) + (f32::from(bot.2) - f32::from(top.2)) * t).round() as u8,
        );
        let off = (y_start as usize + i) * stride;
        if off + active_bytes > data.len() {
            break;
        }
        if prev_rgb == Some(rgb) {
            data.copy_within(prev_off..prev_off + active_bytes, off);
        } else {
            let px = [rgb.0, rgb.1, rgb.2, 255];
            let pair = [rgb.0, rgb.1, rgb.2, 255, rgb.0, rgb.1, rgb.2, 255];
            let (pairs, rem) = data[off..off + active_bytes].as_chunks_mut::<8>();
            for chunk in pairs {
                *chunk = pair;
            }
            if rem.len() == 4 {
                rem.copy_from_slice(&px);
            }
            prev_rgb = Some(rgb);
            prev_off = off;
        }
    }
}

/// Direct 1-row premultiplied RGBA Source-Over mirrored horizontal fading line (`0 -> peak -> 0`).
pub fn blend_h_fading_line(
    pm: &mut tiny_skia::PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    rgb: (u8, u8, u8),
    peak: u8,
) {
    if w <= 2.0 || peak == 0 {
        return;
    }
    let yi = y.round() as i32;
    if yi < 0 || yi >= pm.height() as i32 {
        return;
    }
    let pm_w = pm.width() as usize;
    let x0 = x.floor().max(0.0) as usize;
    let x1 = (x + w).ceil().min(pm_w as f32) as usize;
    if x0 >= x1 {
        return;
    }
    let half = w * 0.5;
    let right_span = (w - half).max(1e-4);
    let row_off = yi as usize * pm_w * 4;
    let data = pm.data_mut();
    for xi in x0..x1 {
        let u = (xi as f32 + 0.5 - x).clamp(0.0, w);
        let t = if u <= half {
            u / half
        } else {
            (w - u) / right_span
        };
        let sa = (f32::from(peak) * t).round().clamp(0.0, 255.0) as u32;
        if sa == 0 {
            continue;
        }
        let off = row_off + xi * 4;
        if off + 4 > data.len() {
            break;
        }
        let sr = (u32::from(rgb.0) * sa + 127) / 255;
        let sg = (u32::from(rgb.1) * sa + 127) / 255;
        let sb = (u32::from(rgb.2) * sa + 127) / 255;
        let inv = 255 - sa;
        data[off] = (sr + (u32::from(data[off]) * inv + 127) / 255).min(255) as u8;
        data[off + 1] = (sg + (u32::from(data[off + 1]) * inv + 127) / 255).min(255) as u8;
        data[off + 2] = (sb + (u32::from(data[off + 2]) * inv + 127) / 255).min(255) as u8;
        data[off + 3] = (sa + (u32::from(data[off + 3]) * inv + 127) / 255).min(255) as u8;
    }
}

/// Zero the active `(w, h)` rows of a strided premultiplied RGBA `PixmapMut`.
pub fn clear_active_rect(pm: &mut PixmapMut<'_>, w: u32, h: u32) {
    let stride = pm.width() as usize * 4;
    let row_bytes = (w.min(pm.width()) as usize) * 4;
    let rows = h.min(pm.height()) as usize;
    let data = pm.data_mut();
    for r in 0..rows {
        let start = r * stride;
        data[start..start + row_bytes].fill(0);
    }
}

pub fn hex_rgb(hex: &str) -> (u8, u8, u8) {
    parse_hex_rgb(hex).unwrap_or((128, 128, 128))
}

pub use crate::render::canvas::hex_color as hex_rgba;

pub fn dpi_scale_from(dpi: u32) -> f64 {
    (dpi as f64 / 96.0).max(0.75)
}

pub fn dp_to_px(dp: f64, scale: f64) -> i32 {
    (dp * scale).round().max(1.0) as i32
}

#[inline]
const fn is_bold_role(role: TextRole) -> bool {
    matches!(
        role,
        TextRole::BodyBold
            | TextRole::NumericBold
            | TextRole::SubheadLatin
            | TextRole::MetricHero
            | TextRole::MetricKpi
            | TextRole::TitleSemiBold
    )
}

/// Flush ClearType text rows into an already-blitted opaque `DibSurface`.
#[inline(never)]
pub(super) fn flush_text_rows(
    dib: &mut DibSurface,
    dw: Option<&DWriteEngine>,
    rows: &[TextRow],
    centered_mask: u64,
    scale: f32,
) {
    if let Some(dw) = dw {
        let _ = dw.draw_text_cleartype_batch_indexed_dpi(
            dib,
            rows.len(),
            &|i| {
                let (t, x, y, mw, role, fp, rgb) = &rows[i];
                TextDrawItem {
                    text: t,
                    x: *x,
                    y: *y,
                    max_w: *mw,
                    max_h: text_box_max_h_dp(*fp),
                    role: *role,
                    font_px: *fp,
                    rgb: *rgb,
                    centered: i < 64 && ((centered_mask >> i) & 1) != 0,
                }
            },
            scale,
            f32::INFINITY,
        );
    } else {
        for (text, x, y, _, role, fp, rgb) in rows {
            dib.draw_gdi_fallback_text(
                text,
                (*x * scale) as i32,
                (*y * scale) as i32,
                (*fp * scale).round() as i32,
                *rgb,
                is_bold_role(*role),
            );
        }
    }
}

/// Flush grayscale text rows with a `centered_mask` bitmask (bit `i` = row `i`) and dynamic `max_h`.
#[inline(never)]
pub(super) fn flush_text_rows_alpha(
    dib: &mut DibSurface,
    dw: Option<&DWriteEngine>,
    rows: &[TextRow],
    max_h: f32,
    centered_mask: u64,
    scale: f32,
) {
    if let Some(dw) = dw {
        let (cap_w, _) = dib.capacity();
        let active_h = dib.height();
        let px = dib.pixels_mut();
        for (i, (text, x, y, mw, role, font_px, rgb)) in rows.iter().enumerate() {
            let is_centered = i < 64 && ((centered_mask >> i) & 1) != 0;
            let row_max_h = text_box_max_h_dp(*font_px).max(max_h);
            let _ = dw.draw_text_grayscale_dpi(
                px,
                cap_w,
                active_h,
                text,
                *x,
                *y,
                *mw,
                row_max_h,
                *role,
                *font_px,
                scale,
                (rgb.0, rgb.1, rgb.2, 255),
                is_centered,
            );
        }
        dib.swizzle_rgba_to_bgra_in_place();
    } else {
        dib.swizzle_rgba_to_bgra_in_place();
        for (text, x, y, _, role, font_px, rgb) in rows {
            let _ = dib.draw_gdi_fallback_text_alpha(
                text,
                (*x * scale) as i32,
                (*y * scale) as i32,
                (*font_px * scale).round() as i32,
                (rgb.0, rgb.1, rgb.2, 255),
                is_bold_role(*role),
            );
        }
    }
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn trailing_text_x(
    dw: Option<&DWriteEngine>,
    text: &str,
    role: TextRole,
    font_px: f32,
    max_w: f32,
    max_h: f32,
    scale: f32,
    right_edge_dp: f32,
) -> (f32, f32) {
    let mw = max_w.max(1.0);
    let w = dw
        .and_then(|d| d.measure_text_width_dp(text, role, font_px, mw, max_h, scale))
        .unwrap_or_else(|| crate::main_window::controls::estimate_text_width_dp(text, font_px))
        .min(mw);
    // Reuse `mw` so the subsequent draw hits the exact same `layout_cache` bucket (0 duplicate ComPtr).
    (right_edge_dp - w - 0.5, mw)
}

pub fn clamp_to_work_area(
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    work: (i32, i32, i32, i32),
    margin: i32,
) -> (i32, i32) {
    let (wl, wt, wr, wb) = work;
    let max_x = (wr - margin - w).max(wl + margin);
    let max_y = (wb - margin - h).max(wt + margin);
    (x.clamp(wl + margin, max_x), y.clamp(wt + margin, max_y))
}

/// Format an unsigned integer with ASCII thousands separators (e.g. `1,234,567`).
#[inline(never)]
pub fn format_int_commas(n: u64) -> String {
    let mut raw = String::with_capacity(20);
    crate::render::layout_kit::push_u64_dec(&mut raw, n);
    let bytes = raw.as_bytes();
    let len = bytes.len();
    if len <= 3 {
        return raw;
    }
    let mut out = String::with_capacity(len + len / 3);
    for (i, &b) in bytes.iter().enumerate() {
        if i > 0 && (len - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(b as char);
    }
    out
}

/// Format a monetary `Decimal` with 2 fractional digits, thousands separators, and optional `≈`.
#[inline(never)]
pub fn format_cost(sym: &str, amount: rust_decimal::Decimal, estimated: bool) -> String {
    let rounded = amount.round_dp(2);
    let neg = rounded.is_sign_negative();
    let abs = rounded.abs();
    let raw = format!("{abs:.2}");
    let (int_part, frac_part) = raw.split_once('.').unwrap_or((raw.as_str(), "00"));
    let mut out = String::with_capacity(sym.len() + raw.len() + 6);
    if estimated {
        out.push('≈');
    }
    if neg && abs != rust_decimal::Decimal::ZERO {
        out.push('-');
    }
    out.push_str(sym);
    match int_part.parse::<u64>() {
        Ok(v) => out.push_str(&format_int_commas(v)),
        Err(_) => out.push_str(int_part),
    }
    out.push('.');
    out.push_str(frac_part);
    out
}
