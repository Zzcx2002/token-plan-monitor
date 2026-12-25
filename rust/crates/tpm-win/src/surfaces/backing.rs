#![forbid(unsafe_code)]

//! Backing `DibSurface` / `Pixmap` management with de-monomorphized scratch allocation
//! and O(1) layered-surface alpha/opacity guards.

use std::cell::{Cell, RefMut};
use std::rc::Weak;

use tiny_skia::Pixmap;

use super::SharedRenderer;
use crate::win32_sys::dib::{align_up_64, DibSurface};
use crate::win32_sys::window::Win32Window;
use crate::win32_sys::window_proc_paint::PaintBacking;

#[cfg(test)]
pub(crate) struct RowAlphaStats {
    pub(crate) width: u32,
    pub(crate) top_opaque: usize,
    pub(crate) bottom_opaque: usize,
    pub(crate) top_center_rgb: (u8, u8, u8),
    pub(crate) bottom_center_rgb: (u8, u8, u8),
}

/// O(1) 5-point interior alpha guard to reject completely transparent layered frames.
pub(crate) fn has_nonzero_alpha_5pt(pixels: &[u8], stride_bytes: usize, w: u32, h: u32) -> bool {
    if w == 0 || h == 0 || stride_bytes < (w as usize) * 4 {
        return false;
    }
    let wu = w as usize;
    let hu = h as usize;
    let pts = [
        (wu / 2, hu / 2),
        (wu / 3, hu / 2),
        ((wu * 2) / 3, hu / 2),
        (wu / 2, hu / 3),
        (wu / 2, (hu * 2) / 3),
    ];
    for (x, y) in pts {
        let cx = x.min(wu - 1);
        let cy = y.min(hu - 1);
        if pixels
            .get(cy.saturating_mul(stride_bytes) + cx * 4 + 3)
            .copied()
            .unwrap_or(0)
            > 0
        {
            return true;
        }
    }
    false
}

pub(crate) fn validate_layered_frame(
    opacity: u8,
    pixels: &[u8],
    stride_bytes: usize,
    w: u32,
    h: u32,
) -> Result<(), String> {
    if opacity == 0 {
        return Err("present_layered rejected opacity == 0".to_string());
    }
    if !has_nonzero_alpha_5pt(pixels, stride_bytes, w, h) {
        return Err("present_layered rejected transparent frame (5-point alpha == 0)".to_string());
    }
    Ok(())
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

    /// Ensure backing buffers fit `(width, height)` using 128px growth bucketing on resize.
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
                let gw = if w > cur_w {
                    w.max(cur_w.saturating_add(192)).saturating_add(127) & !127
                } else {
                    cur_w
                };
                let gh = if h > cur_h {
                    h.max(cur_h.saturating_add(192)).saturating_add(127) & !127
                } else {
                    cur_h
                };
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

    /// Non-generic scratch allocation kernel so `with_scratch` avoids per-closure monomorphization bloat.
    #[inline(never)]
    pub(super) fn prepare_scratch<'a>(
        &'a mut self,
        renderer: &'a SharedRenderer,
        width: u32,
        height: u32,
    ) -> Result<(&'a mut DibSurface, RefMut<'a, Option<Pixmap>>), String> {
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
        Ok((dib, scratch))
    }

    /// Render into an owned `DibSurface` using `renderer`'s single shared scratch `Pixmap`.
    pub(super) fn with_scratch<R>(
        &mut self,
        renderer: &SharedRenderer,
        width: u32,
        height: u32,
        f: impl FnOnce(&mut DibSurface, &mut Pixmap) -> R,
    ) -> Result<R, String> {
        let (dib, mut scratch) = self.prepare_scratch(renderer, width, height)?;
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
        if opacity == 0 {
            return Err("present_layered rejected opacity == 0".to_string());
        }
        let Some(dib) = self.active_dib() else {
            return Err("present_layered called without active DIB".to_string());
        };
        validate_layered_frame(
            opacity,
            dib.pixels(),
            dib.stride_bytes(),
            self.active_w,
            self.active_h,
        )?;
        dib.update_layered(win.hwnd(), pos, opacity)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn layered_frame_guard_rejects_zero_opacity_and_transparent_frames() {
        let mut buf = vec![0u8; 16 * 16 * 4];
        assert!(validate_layered_frame(0, &buf, 64, 16, 16).is_err());
        assert!(validate_layered_frame(255, &buf, 64, 16, 16).is_err());
        assert!(validate_layered_frame(255, &buf, 64, 0, 0).is_err());

        // Center pixel alpha > 0 passes.
        buf[(8 * 16 + 8) * 4 + 3] = 200;
        assert!(validate_layered_frame(255, &buf, 64, 16, 16).is_ok());

        // Inner quadrant point alpha > 0 passes even when center is 0.
        buf[(8 * 16 + 8) * 4 + 3] = 0;
        buf[(8 * 16 + 5) * 4 + 3] = 1;
        assert!(validate_layered_frame(128, &buf, 64, 16, 16).is_ok());

        // 1x1 edge case never panics.
        let one_px = [0u8, 0, 0, 255];
        assert!(validate_layered_frame(255, &one_px, 4, 1, 1).is_ok());
        assert!(validate_layered_frame(255, &[0u8; 4], 4, 1, 1).is_err());
    }
}
