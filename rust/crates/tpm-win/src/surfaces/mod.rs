#![forbid(unsafe_code)]

//! Shared zero-GDI rendering context and 4 resident M2-B micro-surfaces.
//! All surfaces share a single `DWriteEngine` and `BrandIconPool`,
//! and release backing `DibSurface`/`Pixmap` buffers immediately when hidden.

pub mod card;
mod card_chips;
pub(crate) mod card_chrome;
mod card_render;
pub mod hover_preview;
mod hover_render;
pub mod island;
pub mod island_geom;
pub mod island_menu;
mod island_render;
mod island_render_expanded;
mod island_snap;
pub mod layered_shadow;
pub mod menu;
mod menu_input;
mod menu_render;
#[cfg(feature = "ui-snapshot")]
pub(crate) mod snapshot_hooks;
pub mod tray;

use std::cell::{Cell, RefCell};
use std::rc::Weak;

use tiny_skia::Pixmap;
use tpm_core::presentation::parse_hex_rgb;

use crate::render::brand_icons::BrandIconPool;
use crate::win32_sys::dib::{align_up_64, DibSurface};
use crate::win32_sys::dwrite::{text_box_max_h_dp, DWriteEngine, TextDrawItem, TextRole};
use crate::win32_sys::window::Win32Window;
use crate::win32_sys::window_proc_paint::PaintBacking;

pub(super) type TextRow = (String, f32, f32, f32, TextRole, f32, (u8, u8, u8));

/// Shared rendering resources reused across every micro-surface to keep `Private WS <= 12 MB`.
pub struct SharedRenderer {
    pub dwrite: Option<DWriteEngine>,
    #[cfg(feature = "bench-harness")]
    pub engine_name: &'static str,
    pub icons: &'static BrandIconPool,
    pub(super) scratch_pm: RefCell<Option<Pixmap>>,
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
            scratch_pm: RefCell::new(None),
        }
    }
}

/// Optional backing `DibSurface` + `Pixmap` pair released cleanly whenever a surface hides.
pub struct SurfaceBacking {
    buf: Option<(DibSurface, Pixmap)>,
    dib_only: Option<DibSurface>,
    shrink_hits: u8,
    paint_slot: Option<Weak<Cell<PaintBacking>>>,
    pub active_w: u32,
    pub active_h: u32,
}

impl Default for SurfaceBacking {
    fn default() -> Self {
        Self::new()
    }
}

impl Drop for SurfaceBacking {
    fn drop(&mut self) {
        self.clear_paint_slot();
    }
}

#[cfg(test)]
pub(crate) struct RowAlphaStats {
    pub(crate) width: u32,
    pub(crate) top_opaque: usize,
    pub(crate) bottom_opaque: usize,
    pub(crate) top_center_rgb: (u8, u8, u8),
    pub(crate) bottom_center_rgb: (u8, u8, u8),
}

impl SurfaceBacking {
    pub const fn new() -> Self {
        Self {
            buf: None,
            dib_only: None,
            shrink_hits: 0,
            paint_slot: None,
            active_w: 0,
            active_h: 0,
        }
    }

    pub(super) fn active_dib(&self) -> Option<&DibSurface> {
        self.dib_only
            .as_ref()
            .or_else(|| self.buf.as_ref().map(|(d, _)| d))
    }

    fn clear_paint_slot(&self) {
        if let Some(slot) = self.paint_slot.as_ref().and_then(Weak::upgrade) {
            slot.set(PaintBacking::default());
        }
    }

    /// Publish active DIB reference into `win`'s `WM_PAINT` backing slot.
    pub fn sync_paint_backing(&mut self, win: &Win32Window) {
        if self.paint_slot.is_none() {
            self.paint_slot = win.paint_slot_weak();
        }
        if let Some(dib) = self.active_dib() {
            win.set_paint_backing(dib.hdc(), self.active_w as i32, self.active_h as i32);
        } else {
            win.set_paint_backing(std::ptr::null_mut(), 0, 0);
        }
    }

    #[cfg(any(test, feature = "bench-harness"))]
    pub const fn is_allocated(&self) -> bool {
        self.buf.is_some() || self.dib_only.is_some()
    }

    /// Free backing DIB and Pixmap buffers immediately (used on hide/dismiss).
    pub fn release(&mut self) {
        self.clear_paint_slot();
        self.buf = None;
        self.dib_only = None;
        self.shrink_hits = 0;
        self.active_w = 0;
        self.active_h = 0;
    }

    /// Hide `win` if currently visible, clear `visible`, and release backing buffers immediately.
    pub fn hide_surface(&mut self, win: &Win32Window, visible: &mut bool) {
        if *visible {
            win.hide();
            *visible = false;
        }
        self.release();
    }

    /// Ensure backing buffers fit `(width, height)` using 128px growth bucketing on resize
    /// to avoid repeated DIB/Pixmap reallocations during live drag sweeps.
    pub fn ensure(
        &mut self,
        width: u32,
        height: u32,
    ) -> Result<(&mut DibSurface, &mut Pixmap), String> {
        let w = width.max(1);
        let h = height.max(1);
        if self.buf.is_none() {
            let dib = DibSurface::new(w, h)?;
            let cw = align_up_64(w);
            let ch = align_up_64(h);
            let pm = Pixmap::new(cw, ch).ok_or_else(|| "Pixmap::new failed".to_string())?;
            self.buf = Some((dib, pm));
        } else if let Some((dib, pm)) = self.buf.as_mut() {
            let (cur_w, cur_h) = dib.capacity();
            if w > cur_w || h > cur_h {
                if let Some(slot) = self.paint_slot.as_ref().and_then(Weak::upgrade) {
                    slot.set(PaintBacking::default());
                }
                let gw = w.max(cur_w).saturating_add(127) & !127;
                let gh = h.max(cur_h).saturating_add(127) & !127;
                dib.resize(gw, gh)?;
                if gw > pm.width() || gh > pm.height() {
                    *pm = Pixmap::new(gw.max(pm.width()), gh.max(pm.height()))
                        .ok_or_else(|| "Pixmap resize failed".to_string())?;
                }
            }
            dib.resize(w, h)?;
        }
        self.active_w = w;
        self.active_h = h;
        let Some((dib, pm)) = self.buf.as_mut() else {
            return Err("backing buffer unavailable".to_string());
        };
        Ok((dib, pm))
    }

    /// Render into an owned `DibSurface` using `renderer`'s single shared scratch `Pixmap`.
    /// Cuts steady concurrent micro-surface RAM by avoiding per-window duplicate RGBA buffers.
    pub(super) fn with_scratch<R>(
        &mut self,
        renderer: &SharedRenderer,
        width: u32,
        height: u32,
        f: impl FnOnce(&mut DibSurface, &mut Pixmap) -> R,
    ) -> Result<R, String> {
        let w = width.max(1);
        let h = height.max(1);
        self.buf = None;
        if self.dib_only.is_none() {
            self.dib_only = Some(DibSurface::new(w, h)?);
        } else if let Some(dib) = self.dib_only.as_mut() {
            let (cur_w, cur_h) = dib.capacity();
            if w > cur_w || h > cur_h {
                self.shrink_hits = 0;
                if let Some(slot) = self.paint_slot.as_ref().and_then(Weak::upgrade) {
                    slot.set(PaintBacking::default());
                }
                let gw = w.max(cur_w).saturating_add(127) & !127;
                let gh = h.max(cur_h).saturating_add(127) & !127;
                dib.resize(gw, gh)?;
            } else if (w as u64) * (h as u64) * 3 < (cur_w as u64) * (cur_h as u64) {
                self.shrink_hits = self.shrink_hits.saturating_add(1);
                if self.shrink_hits >= 16 {
                    self.shrink_hits = 0;
                    if let Some(slot) = self.paint_slot.as_ref().and_then(Weak::upgrade) {
                        slot.set(PaintBacking::default());
                    }
                    self.dib_only = Some(DibSurface::new(w, h)?);
                }
            } else {
                self.shrink_hits = 0;
            }
            if let Some(dib) = self.dib_only.as_mut() {
                dib.resize(w, h)?;
            }
        }
        self.active_w = w;
        self.active_h = h;
        let mut scratch = renderer
            .scratch_pm
            .try_borrow_mut()
            .map_err(|_| "scratch pixmap already borrowed".to_string())?;
        let need_alloc = scratch
            .as_ref()
            .is_none_or(|p| p.width() < w || p.height() < h);
        if need_alloc {
            let (cur_pw, cur_ph) = scratch.as_ref().map_or((0, 0), |p| (p.width(), p.height()));
            let pw = if cur_pw == 0 {
                align_up_64(w)
            } else {
                w.max(cur_pw).saturating_add(127) & !127
            };
            let ph = if cur_ph == 0 {
                align_up_64(h)
            } else {
                h.max(cur_ph).saturating_add(127) & !127
            };
            *scratch =
                Some(Pixmap::new(pw, ph).ok_or_else(|| "scratch Pixmap::new failed".to_string())?);
        }
        let Some(dib) = self.dib_only.as_mut() else {
            return Err("backing DIB unavailable".to_string());
        };
        let Some(pm) = scratch.as_mut() else {
            return Err("scratch pixmap unavailable".to_string());
        };
        Ok(f(dib, pm))
    }

    #[cfg(test)]
    pub(crate) fn top_bottom_row_alpha_stats(&self) -> Option<RowAlphaStats> {
        let dib = self.active_dib()?;
        let w = self.active_w as usize;
        let h = self.active_h as usize;
        if w == 0 || h == 0 {
            return None;
        }
        let stride = dib.stride_bytes();
        let px = dib.pixels();
        let row_alphas_ff = |y: usize| -> usize {
            let off = y * stride;
            px[off..off + w * 4]
                .as_chunks::<4>()
                .0
                .iter()
                .filter(|c| c[3] == 0xFF)
                .count()
        };
        let top_opaque = row_alphas_ff(0);
        let bottom_opaque = row_alphas_ff(h - 1);
        let sample_rgb = |y: usize| -> (u8, u8, u8) {
            let off = y * stride + (w / 2) * 4;
            (px[off + 2], px[off + 1], px[off]) // BGRA -> RGB
        };
        Some(RowAlphaStats {
            width: self.active_w,
            top_opaque,
            bottom_opaque,
            top_center_rgb: sample_rgb(0),
            bottom_center_rgb: sample_rgb(h - 1),
        })
    }

    #[cfg(test)]
    pub(crate) fn outer_ring_max_alpha(&self) -> Option<u8> {
        let dib = self.active_dib()?;
        let w = self.active_w as usize;
        let h = self.active_h as usize;
        if w == 0 || h == 0 {
            return None;
        }
        let stride = dib.stride_bytes();
        let px = dib.pixels();
        let mut mx = 0u8;
        for x in 0..w {
            mx = mx.max(px[x * 4 + 3]);
            mx = mx.max(px[(h - 1) * stride + x * 4 + 3]);
        }
        for y in 0..h {
            mx = mx.max(px[y * stride + 3]);
            mx = mx.max(px[y * stride + (w - 1) * 4 + 3]);
        }
        Some(mx)
    }

    pub fn dib_mut(&mut self) -> Option<(&mut DibSurface, &mut Pixmap)> {
        self.buf.as_mut().map(|(d, p)| (d, p))
    }

    pub fn present_opaque(&mut self, win: &Win32Window) -> Result<(), String> {
        self.sync_paint_backing(win);
        let Some(dib) = self.active_dib() else {
            return Ok(());
        };
        if let Some(dc) = win.get_dc() {
            let res = dib.blit_to(dc, 0, 0);
            win.release_dc(dc);
            res?;
            win.validate_full();
        }
        Ok(())
    }

    pub fn present_layered(
        &self,
        win: &Win32Window,
        pos: (i32, i32),
        opacity: u8,
    ) -> Result<(), String> {
        let Some(dib) = self.active_dib() else {
            return Ok(());
        };
        dib.update_layered(win.hwnd(), pos, opacity)
    }
}

/// Fill the active `(w, h)` rows of a strided premultiplied RGBA `Pixmap` with a solid color.
pub fn fill_active_rect(pm: &mut Pixmap, w: u32, h: u32, rgb: (u8, u8, u8)) {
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

/// Zero the active `(w, h)` rows of a strided premultiplied RGBA `Pixmap`.
pub fn clear_active_rect(pm: &mut Pixmap, w: u32, h: u32) {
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

pub use crate::render::layout_kit::hex_rgba;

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
        TextRole::BodyBold | TextRole::NumericBold | TextRole::SubheadLatin
    )
}

/// Flush ClearType text rows into an already-blitted opaque `DibSurface`.
pub(super) fn flush_text_rows(
    dib: &mut DibSurface,
    dw: Option<&DWriteEngine>,
    rows: &[TextRow],
    scale: f32,
) {
    if let Some(dw) = dw {
        let draw_list: Vec<TextDrawItem<'_>> = rows
            .iter()
            .map(|(t, x, y, mw, role, fp, rgb)| TextDrawItem {
                text: t,
                x: *x,
                y: *y,
                max_w: *mw,
                max_h: text_box_max_h_dp(*fp),
                role: *role,
                font_px: *fp,
                rgb: *rgb,
                centered: false,
            })
            .collect();
        let _ = dw.draw_text_cleartype_batch_dpi(dib, &draw_list, scale);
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

/// Flush grayscale text rows into a premultiplied-alpha `Pixmap` and sync active `(w, h)` to `dib`.
#[inline]
#[allow(clippy::too_many_arguments)]
pub(super) fn flush_text_rows_alpha(
    dib: &mut DibSurface,
    pm: &mut Pixmap,
    w: u32,
    h: u32,
    dw: Option<&DWriteEngine>,
    rows: &[TextRow],
    max_h: f32,
    scale: f32,
) {
    flush_text_rows_alpha_centered(dib, pm, w, h, dw, rows, max_h, 0, scale);
}

/// Flush grayscale text rows with a `centered_mask` bitmask (bit `i` = row `i`) and dynamic `max_h`.
#[allow(clippy::too_many_arguments)]
pub(super) fn flush_text_rows_alpha_centered(
    dib: &mut DibSurface,
    pm: &mut Pixmap,
    w: u32,
    h: u32,
    dw: Option<&DWriteEngine>,
    rows: &[TextRow],
    max_h: f32,
    centered_mask: u64,
    scale: f32,
) {
    let (pw, ph) = (pm.width(), pm.height());
    if let Some(dw) = dw {
        for (i, (text, x, y, mw, role, font_px, rgb)) in rows.iter().enumerate() {
            let is_centered = i < 64 && ((centered_mask >> i) & 1) != 0;
            let row_max_h = text_box_max_h_dp(*font_px).max(max_h);
            let _ = dw.draw_text_grayscale_aligned_dpi(
                pm.data_mut(),
                pw,
                ph,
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
        dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
    } else {
        dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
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
pub fn format_int_commas(n: u64) -> String {
    let s = n.to_string();
    let bytes = s.as_bytes();
    let len = bytes.len();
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
pub fn format_cost(sym: &str, amount: rust_decimal::Decimal, estimated: bool) -> String {
    let rounded = amount.round_dp(2);
    let neg = rounded.is_sign_negative();
    let abs = rounded.abs();
    let raw = format!("{abs:.2}");
    let (int_part, frac_part) = raw.split_once('.').unwrap_or((raw.as_str(), "00"));
    let int_fmt = match int_part.parse::<u64>() {
        Ok(v) => format_int_commas(v),
        Err(_) => int_part.to_string(),
    };
    let prefix = if estimated { "≈" } else { "" };
    let sign = if neg && abs != rust_decimal::Decimal::ZERO {
        "-"
    } else {
        ""
    };
    format!("{prefix}{sign}{sym}{int_fmt}.{frac_part}")
}
