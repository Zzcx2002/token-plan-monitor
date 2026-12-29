#![forbid(unsafe_code)]

//! Unified single-buffer `DibSurface` backing management with de-monomorphized allocation
//! and O(1) layered-surface alpha/opacity guards.

use std::cell::Cell;
use std::rc::Weak;

use tiny_skia::PixmapMut;

use crate::win32_sys::dib::DibSurface;
use crate::win32_sys::window::Win32Window;
use crate::win32_sys::window_proc_paint::PaintBacking;

/// View `dib`'s full capacity backing buffer directly as a premultiplied RGBA `PixmapMut`.
#[inline(never)]
pub(crate) fn dib_pixmap_mut(dib: &mut DibSurface) -> Result<PixmapMut<'_>, String> {
    let (cw, ch) = dib.capacity();
    PixmapMut::from_bytes(dib.pixels_mut(), cw, ch)
        .ok_or_else(|| "PixmapMut::from_bytes failed".to_string())
}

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

/// High-watermark threshold above which post-resize backing shrink reclaims excess DIB memory.
pub(crate) const HIGH_WATERMARK_SHRINK_BYTES: u64 = 8 * 1024 * 1024;

type LayeredFrameKey = ((i32, i32), u32, u32, u8);

/// Optional single-buffer `DibSurface` released cleanly whenever a surface hides.
pub struct SurfaceBacking {
    dib: Option<DibSurface>,
    shrink_hits: u8,
    paint_slot: Option<Weak<Cell<PaintBacking>>>,
    last_layered_frame: Cell<Option<LayeredFrameKey>>,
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
            dib: None,
            shrink_hits: 0,
            paint_slot: None,
            last_layered_frame: Cell::new(None),
            active_w: 0,
            active_h: 0,
        }
    }

    pub(super) fn active_dib(&self) -> Option<&DibSurface> {
        self.dib.as_ref()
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
        self.dib.is_some()
    }

    /// Free the backing DIB immediately (used on hide/dismiss).
    pub fn release(&mut self) {
        self.clear_paint_slot();
        self.dib = None;
        self.shrink_hits = 0;
        self.last_layered_frame.set(None);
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

    /// Non-generic single-buffer DIB allocation kernel avoiding per-closure monomorphization bloat.
    #[inline(never)]
    fn prepare_dib(
        &mut self,
        width: u32,
        height: u32,
        shrinkable: bool,
    ) -> Result<&mut DibSurface, String> {
        let w = width.max(1);
        let h = height.max(1);
        match self.dib.as_ref().map(DibSurface::capacity) {
            None => {
                self.shrink_hits = 0;
                self.last_layered_frame.set(None);
                self.dib = Some(DibSurface::new(w, h)?);
            }
            Some((cur_w, cur_h)) => {
                if w > cur_w || h > cur_h {
                    self.shrink_hits = 0;
                    self.last_layered_frame.set(None);
                    self.clear_paint_slot();
                    let (gw, gh) = if shrinkable {
                        (
                            w.max(cur_w).saturating_add(127) & !127,
                            h.max(cur_h).saturating_add(127) & !127,
                        )
                    } else {
                        (
                            if w > cur_w {
                                w.max(cur_w.saturating_add(192)).saturating_add(127) & !127
                            } else {
                                cur_w
                            },
                            if h > cur_h {
                                h.max(cur_h.saturating_add(192)).saturating_add(127) & !127
                            } else {
                                cur_h
                            },
                        )
                    };
                    if let Some(dib) = self.dib.as_mut() {
                        dib.resize(gw, gh)?;
                    }
                } else if shrinkable
                    && (w as u64) * (h as u64) * 3 < (cur_w as u64) * (cur_h as u64)
                {
                    self.shrink_hits = self.shrink_hits.saturating_add(1);
                    if self.shrink_hits >= 16 {
                        self.shrink_hits = 0;
                        self.last_layered_frame.set(None);
                        self.clear_paint_slot();
                        self.dib = Some(DibSurface::new(w, h)?);
                    }
                } else {
                    self.shrink_hits = 0;
                }
                if let Some(dib) = self.dib.as_mut() {
                    dib.resize(w, h)?;
                }
            }
        }
        self.active_w = w;
        self.active_h = h;
        let Some(dib) = self.dib.as_mut() else {
            return Err("backing DIB unavailable".to_string());
        };
        dib.gdi_flush();
        Ok(dib)
    }

    /// Ensure the single-buffer backing DIB fits `(width, height)` (`+192/128px` grow, no shrink).
    pub fn ensure_dib(&mut self, width: u32, height: u32) -> Result<&mut DibSurface, String> {
        self.prepare_dib(width, height, false)
    }

    /// Reclaim oversized backing DIB after `WM_EXITSIZEMOVE` when capacity area is at least `2x`
    /// the needed area and backing size exceeds `8 MiB` (`+0 GDI` via `SelectObject` swap).
    pub fn maybe_shrink_after_resize(
        &mut self,
        needed_w: u32,
        needed_h: u32,
    ) -> Result<bool, String> {
        let w = needed_w.max(1);
        let h = needed_h.max(1);
        let Some((cap_w, cap_h)) = self.dib.as_ref().map(DibSurface::capacity) else {
            return Ok(false);
        };
        let backing_area = u64::from(cap_w).saturating_mul(u64::from(cap_h));
        let needed_area = u64::from(w).saturating_mul(u64::from(h));
        let backing_bytes = backing_area.saturating_mul(4);
        if backing_area < needed_area.saturating_mul(2)
            || backing_bytes <= HIGH_WATERMARK_SHRINK_BYTES
        {
            return Ok(false);
        }
        self.shrink_hits = 0;
        self.last_layered_frame.set(None);
        self.clear_paint_slot();
        if let Some(dib) = self.dib.as_mut() {
            dib.shrink_to(w, h)?;
        }
        self.active_w = w;
        self.active_h = h;
        Ok(true)
    }

    /// Render RGBA vector passes directly into the owned `DibSurface`, then finish on `&mut DibSurface`.
    pub(super) fn with_single_buffer<T, R>(
        &mut self,
        width: u32,
        height: u32,
        draw_rgba: impl FnOnce(PixmapMut<'_>) -> T,
        finish: impl FnOnce(&mut DibSurface, T) -> R,
    ) -> Result<R, String> {
        let dib = self.prepare_dib(width, height, true)?;
        let token = draw_rgba(dib_pixmap_mut(dib)?);
        Ok(finish(dib, token))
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

    pub fn dib_mut(&mut self) -> Option<&mut DibSurface> {
        self.dib.as_mut()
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
        if let Err(err) = dib.update_layered(win.hwnd(), pos, opacity) {
            self.last_layered_frame.set(None);
            return Err(err);
        }
        self.last_layered_frame
            .set(Some((pos, self.active_w, self.active_h, opacity)));
        Ok(())
    }

    /// Present a dirty sub-rect using `UpdateLayeredWindowIndirect` when `(pos, w, h, opacity)`
    /// matches the previous full frame; seamlessly falls back to full `update_layered` otherwise.
    pub fn present_layered_dirty(
        &self,
        win: &Win32Window,
        pos: (i32, i32),
        opacity: u8,
        dirty_rect: [i32; 4],
    ) -> Result<bool, String> {
        if opacity == 0 {
            return Err("present_layered_dirty rejected opacity == 0".to_string());
        }
        let Some(dib) = self.active_dib() else {
            return Err("present_layered_dirty called without active DIB".to_string());
        };
        validate_layered_frame(
            opacity,
            dib.pixels(),
            dib.stride_bytes(),
            self.active_w,
            self.active_h,
        )?;
        let matches =
            self.last_layered_frame.get() == Some((pos, self.active_w, self.active_h, opacity));
        let used_indirect =
            match dib.update_layered_dirty(win.hwnd(), pos, opacity, dirty_rect, matches) {
                Ok(used) => used,
                Err(err) => {
                    self.last_layered_frame.set(None);
                    return Err(err);
                }
            };
        self.last_layered_frame
            .set(Some((pos, self.active_w, self.active_h, opacity)));
        Ok(used_indirect)
    }

    #[cfg(test)]
    pub(crate) fn has_cached_layered_frame(&self) -> bool {
        self.last_layered_frame.get().is_some()
    }

    #[cfg(test)]
    pub(crate) fn shrink_probe_for_test(&mut self, w: u32, h: u32) -> Result<(), String> {
        self.prepare_dib(w, h, true).map(|_| ())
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

    #[test]
    fn high_watermark_dib_shrink_preserves_gdi_count_and_no_drag_shrink() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let mut backing = SurfaceBacking::new();
        {
            let dib = backing.ensure_dib(1600, 1400)?;
            let (cw, ch) = dib.capacity();
            assert!((cw as u64) * (ch as u64) * 4 > HIGH_WATERMARK_SHRINK_BYTES);
        }
        let gdi_before = crate::win32_sys::metrics::gui_object_counts().0;
        let big_cap = backing
            .active_dib()
            .ok_or_else(|| "missing backing DIB".to_string())?
            .capacity();

        // During drag, `ensure_dib` uses `shrinkable = false` and never shrinks.
        let _ = backing.ensure_dib(800, 600)?;
        let drag_cap = backing
            .active_dib()
            .ok_or_else(|| "missing backing DIB after drag".to_string())?
            .capacity();
        assert_eq!(drag_cap, big_cap);

        // Post-exit shrink swaps out old bitmap via SelectObject and deletes it (+0 GDI).
        assert!(backing.maybe_shrink_after_resize(800, 600)?);
        let shrunk_cap = backing
            .active_dib()
            .ok_or_else(|| "missing backing DIB after shrink".to_string())?
            .capacity();
        assert_eq!(shrunk_cap, (832, 640));
        let gdi_after = crate::win32_sys::metrics::gui_object_counts().0;
        assert!(
            gdi_after <= gdi_before,
            "GDI leak on DIB shrink: before={gdi_before} after={gdi_after}"
        );
        Ok(())
    }
}
