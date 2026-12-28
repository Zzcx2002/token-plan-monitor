//! RAII 32bpp top-down premultiplied BGRA `CreateDIBSection` surface.
//!
//! Features:
//! - 64px-bucketed backing allocation so incremental resizes reuse the same DIB.
//! - Overflow-checked dimension validation (`1..=16384` and checked byte size).
//! - Auto-vectorizable row-by-row premultiplied RGBA -> BGRA swizzle.
//! - Alpha-preserving `gdi_dib_gdi` layered text fallback (`ANTIALIASED_QUALITY`,
//!   white-on-black scratch DIB -> premultiplied `src-over` composite).

use std::ffi::c_void;
use std::ptr;

use super::dynload::{
    gdi32, user32, BitmapInfo, BitmapInfoHeader, BlendFunction, Hbitmap, Hdc, Hgdiobj, Hwnd, Point,
    Size,
};

const BI_RGB: u32 = 0;
const DIB_RGB_COLORS: u32 = 0;
const SRCCOPY: u32 = 0x00CC_0020;
const ULW_ALPHA: u32 = 0x0000_0002;
const AC_SRC_OVER: u8 = 0x00;
const AC_SRC_ALPHA: u8 = 0x01;

pub const MAX_DIB_DIM: u32 = 16_384;
const BUCKET_PX: u32 = 64;

/// Validate DIB dimensions against zero, `MAX_DIB_DIM`, `i32::MAX`, and byte-size overflow.
pub fn validate_dib_dimensions(width: u32, height: u32) -> Result<(u32, u32, usize), String> {
    if width == 0 || height == 0 {
        return Err("DIB dimensions must be non-zero".to_string());
    }
    if width > MAX_DIB_DIM || height > MAX_DIB_DIM {
        return Err(format!("DIB dimension exceeds {MAX_DIB_DIM}"));
    }
    if width > i32::MAX as u32 || height > i32::MAX as u32 {
        return Err("DIB dimension exceeds i32::MAX".to_string());
    }
    let byte_len = (width as usize)
        .checked_mul(height as usize)
        .and_then(|px| px.checked_mul(4))
        .ok_or_else(|| "DIB byte size overflow".to_string())?;
    if byte_len > i32::MAX as usize {
        return Err("DIB byte size exceeds i32::MAX".to_string());
    }
    Ok((width, height, byte_len))
}

#[inline]
pub const fn align_up_64(dim: u32) -> u32 {
    let aligned = dim.saturating_add(BUCKET_PX - 1) & !(BUCKET_PX - 1);
    if aligned == 0 {
        BUCKET_PX
    } else if aligned > MAX_DIB_DIM {
        MAX_DIB_DIM
    } else {
        aligned
    }
}

/// RAII 32bpp premultiplied BGRA DIB surface backed by a single memory DC + bucketed bitmap.
pub struct DibSurface {
    hdc: Hdc,
    hbitmap: Hbitmap,
    prev_obj: Hgdiobj,
    bits: *mut u8,
    width: u32,
    height: u32,
    cap_width: u32,
    cap_height: u32,
}

impl DibSurface {
    pub fn new(width: u32, height: u32) -> Result<Self, String> {
        let (w, h, _) = validate_dib_dimensions(width, height)?;
        let cw = align_up_64(w);
        let ch = align_up_64(h);
        let _ = validate_dib_dimensions(cw, ch)?;
        let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
        // SAFETY: `CreateCompatibleDC(NULL)` creates a screen-compatible memory DC.
        let hdc = unsafe { (gdi.create_compatible_dc)(ptr::null_mut()) };
        if hdc.is_null() {
            return Err("CreateCompatibleDC failed".to_string());
        }
        let (hbitmap, bits) = match create_dib(hdc, cw, ch) {
            Ok(pair) => pair,
            Err(err) => {
                // SAFETY: `hdc` was just created by `CreateCompatibleDC`.
                unsafe {
                    (gdi.delete_dc)(hdc);
                }
                return Err(err);
            }
        };
        // SAFETY: Selects our freshly created `hbitmap` into our owned memory `hdc`.
        let prev_obj = unsafe { (gdi.select_object)(hdc, hbitmap) };
        Ok(Self {
            hdc,
            hbitmap,
            prev_obj,
            bits,
            width: w,
            height: h,
            cap_width: cw,
            cap_height: ch,
        })
    }

    /// Resize the logical active region, reusing the 64px-bucketed backing DIB whenever it fits.
    pub fn resize(&mut self, width: u32, height: u32) -> Result<(), String> {
        let (w, h, _) = validate_dib_dimensions(width, height)?;
        if w <= self.cap_width && h <= self.cap_height {
            self.width = w;
            self.height = h;
            return Ok(());
        }
        let cw = align_up_64(w).max(self.cap_width);
        let ch = align_up_64(h).max(self.cap_height);
        let _ = validate_dib_dimensions(cw, ch)?;
        let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
        let (new_bmp, new_bits) = create_dib(self.hdc, cw, ch)?;
        // SAFETY: Swaps the active bitmap out of `self.hdc` before deleting the old one.
        unsafe {
            (gdi.select_object)(self.hdc, new_bmp);
            if !self.hbitmap.is_null() {
                (gdi.delete_object)(self.hbitmap);
            }
        }
        self.hbitmap = new_bmp;
        self.bits = new_bits;
        self.width = w;
        self.height = h;
        self.cap_width = cw;
        self.cap_height = ch;
        Ok(())
    }

    pub const fn width(&self) -> u32 {
        self.width
    }

    pub const fn height(&self) -> u32 {
        self.height
    }

    pub const fn capacity(&self) -> (u32, u32) {
        (self.cap_width, self.cap_height)
    }

    pub const fn stride_bytes(&self) -> usize {
        self.cap_width as usize * 4
    }

    pub const fn hdc(&self) -> Hdc {
        self.hdc
    }

    #[allow(dead_code)]
    pub const fn hbitmap(&self) -> Hbitmap {
        self.hbitmap
    }

    fn backing_len(&self) -> usize {
        (self.cap_width as usize)
            .saturating_mul(self.cap_height as usize)
            .saturating_mul(4)
    }

    #[allow(dead_code)]
    pub fn pixels(&self) -> &[u8] {
        // SAFETY: `self.bits` points to `cap_width * cap_height * 4` valid DIB bytes owned by `self`.
        unsafe { std::slice::from_raw_parts(self.bits, self.backing_len()) }
    }

    pub fn pixels_mut(&mut self) -> &mut [u8] {
        // SAFETY: `self.bits` points to `cap_width * cap_height * 4` valid writable DIB bytes owned by `self`.
        unsafe { std::slice::from_raw_parts_mut(self.bits, self.backing_len()) }
    }

    /// Copy `tiny-skia` premultiplied RGBA pixels into this premultiplied BGRA DIB.
    #[allow(dead_code)]
    pub fn copy_from_rgba_premul(&mut self, rgba: &[u8]) {
        self.copy_from_rgba_premul_strided(rgba, self.width, self.width, self.height);
    }

    /// Flush queued GDI operations (e.g. async `BitBlt` / `TextOutW`) before CPU pixel writes.
    pub fn gdi_flush(&self) {
        if let Some(gdi) = gdi32() {
            // SAFETY: `GdiFlush` flushes the calling thread's GDI command batch; safe anytime.
            unsafe {
                let _ = (gdi.gdi_flush)();
            }
        }
    }

    /// Swizzle the active `(width, height)` rectangle in-place from premultiplied RGBA to BGRA.
    pub fn swizzle_rgba_to_bgra_in_place(&mut self) {
        let row_bytes = self.width as usize * 4;
        let h = self.height as usize;
        let stride = self.stride_bytes();
        let dst = self.pixels_mut();
        for row in 0..h {
            let off = row * stride;
            if off + row_bytes > dst.len() {
                break;
            }
            swizzle_rgba_bgra_in_place_row(&mut dst[off..off + row_bytes]);
        }
    }

    /// Swizzle a sub-rectangle `(x, y, w, h)` in-place between premultiplied RGBA and BGRA.
    /// Clamps strictly to `[0..width, 0..height]`; zero-area rectangles are a no-op.
    #[allow(dead_code)]
    pub fn swizzle_rect_in_place(&mut self, x: u32, y: u32, w: u32, h: u32) {
        let x0 = x.min(self.width);
        let y0 = y.min(self.height);
        let x1 = x.saturating_add(w).min(self.width);
        let y1 = y.saturating_add(h).min(self.height);
        if x0 >= x1 || y0 >= y1 {
            return;
        }
        let stride = self.stride_bytes();
        let x0_bytes = x0 as usize * 4;
        let row_bytes = (x1 - x0) as usize * 4;
        let dst = self.pixels_mut();
        for row in y0 as usize..y1 as usize {
            let off = row * stride + x0_bytes;
            let Some(end) = off.checked_add(row_bytes) else {
                break;
            };
            if end > dst.len() {
                break;
            }
            swizzle_rgba_bgra_in_place_row(&mut dst[off..end]);
        }
    }

    /// Copy an active `(active_w, active_h)` rectangle from a strided RGBA buffer into BGRA DIB.
    #[allow(dead_code)]
    pub fn copy_from_rgba_premul_strided(
        &mut self,
        rgba: &[u8],
        src_stride_px: u32,
        active_w: u32,
        active_h: u32,
    ) {
        let w = active_w.min(self.width) as usize;
        let h = active_h.min(self.height) as usize;
        let src_stride = src_stride_px as usize * 4;
        let dst_stride = self.stride_bytes();
        let row_bytes = w * 4;
        let dst = self.pixels_mut();
        for row in 0..h {
            let s_off = row * src_stride;
            let d_off = row * dst_stride;
            if s_off + row_bytes > rgba.len() || d_off + row_bytes > dst.len() {
                break;
            }
            swizzle_rgba_bgra_row(
                &mut dst[d_off..d_off + row_bytes],
                &rgba[s_off..s_off + row_bytes],
            );
        }
    }

    /// Present the active `(width, height)` opaque region with a single `BitBlt(SRCCOPY)`.
    pub fn blit_to(&self, dst_dc: Hdc, dst_x: i32, dst_y: i32) -> Result<(), String> {
        let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
        // SAFETY: `self.hdc` holds a valid bitmap at least `(width, height)` and `dst_dc` is valid.
        let ok = unsafe {
            (gdi.bit_blt)(
                dst_dc,
                dst_x,
                dst_y,
                self.width as i32,
                self.height as i32,
                self.hdc,
                0,
                0,
                SRCCOPY,
            )
        };
        if ok == 0 {
            Err("BitBlt(SRCCOPY) failed".to_string())
        } else {
            Ok(())
        }
    }

    /// Present the active `(width, height)` transparent overlay via `UpdateLayeredWindow(ULW_ALPHA)`.
    pub fn update_layered(
        &self,
        hwnd: Hwnd,
        win_pos: (i32, i32),
        opacity: u8,
    ) -> Result<(), String> {
        let u32_api = user32().ok_or_else(|| "failed to load user32.dll".to_string())?;
        let dst_pt = Point {
            x: win_pos.0,
            y: win_pos.1,
        };
        let size = Size {
            cx: self.width as i32,
            cy: self.height as i32,
        };
        let src_pt = Point { x: 0, y: 0 };
        let blend = BlendFunction {
            blend_op: AC_SRC_OVER,
            blend_flags: 0,
            source_constant_alpha: opacity,
            alpha_format: AC_SRC_ALPHA,
        };
        // SAFETY: `hwnd` is a layered window, `self.hdc` holds a premultiplied 32bpp DIB,
        // and all stack structs remain valid for the duration of the call.
        let ok = unsafe {
            (u32_api.update_layered_window)(
                hwnd,
                ptr::null_mut(),
                &dst_pt,
                &size,
                self.hdc,
                &src_pt,
                0,
                &blend,
                ULW_ALPHA,
            )
        };
        if ok == 0 {
            Err(format!(
                "UpdateLayeredWindow(ULW_ALPHA) failed: {}",
                std::io::Error::last_os_error()
            ))
        } else {
            Ok(())
        }
    }
}

/// Single-word premultiplied RGBA -> BGRA scalar row swizzle (tail & non-x86_64 fallback).
#[inline(always)]
fn swizzle_rgba_bgra_scalar(dst_bgra: &mut [u8], src_rgba: &[u8]) {
    let dst_px = dst_bgra.as_chunks_mut::<4>().0;
    let src_px = src_rgba.as_chunks::<4>().0;
    for (d, s) in dst_px.iter_mut().zip(src_px.iter()) {
        let v = u32::from_ne_bytes(*s);
        *d = ((v & 0xFF00_FF00) | ((v & 0x00FF_0000) >> 16) | ((v & 0x0000_00FF) << 16))
            .to_ne_bytes();
    }
}

/// Baseline x86_64 SSE2 4-pixel-wide premultiplied RGBA -> BGRA row swizzle with scalar tail.
/// Stays vectorized even when `tpm-win` is compiled with `opt-level = "z"`.
#[cfg(target_arch = "x86_64")]
#[inline]
fn swizzle_rgba_bgra_row(dst_bgra: &mut [u8], src_rgba: &[u8]) {
    use std::arch::x86_64::{
        _mm_and_si128, _mm_loadu_si128, _mm_or_si128, _mm_set1_epi32, _mm_slli_epi32,
        _mm_srli_epi32, _mm_storeu_si128,
    };
    let n_px = dst_bgra.len().min(src_rgba.len()) / 4;
    let simd_px = n_px & !3;
    let simd_bytes = simd_px * 4;
    // SAFETY: SSE2 is baseline/mandatory on all x86_64 CPUs; pointers advance strictly within
    // `simd_bytes <= dst_bgra.len().min(src_rgba.len())`, and unaligned ops handle any alignment.
    unsafe {
        let mask_ga = _mm_set1_epi32(0xFF00_FF00u32 as i32);
        let mask_r = _mm_set1_epi32(0x0000_00FF);
        let mask_b = _mm_set1_epi32(0x00FF_0000);
        let mut s_ptr = src_rgba.as_ptr();
        let mut d_ptr = dst_bgra.as_mut_ptr();
        let end = s_ptr.add(simd_bytes);
        while s_ptr < end {
            let v = _mm_loadu_si128(s_ptr.cast());
            let ga = _mm_and_si128(v, mask_ga);
            let r = _mm_slli_epi32(_mm_and_si128(v, mask_r), 16);
            let b = _mm_srli_epi32(_mm_and_si128(v, mask_b), 16);
            _mm_storeu_si128(d_ptr.cast(), _mm_or_si128(ga, _mm_or_si128(r, b)));
            s_ptr = s_ptr.add(16);
            d_ptr = d_ptr.add(16);
        }
    }
    swizzle_rgba_bgra_scalar(
        &mut dst_bgra[simd_bytes..n_px * 4],
        &src_rgba[simd_bytes..n_px * 4],
    );
}

#[cfg(not(target_arch = "x86_64"))]
#[inline(always)]
fn swizzle_rgba_bgra_row(dst_bgra: &mut [u8], src_rgba: &[u8]) {
    swizzle_rgba_bgra_scalar(dst_bgra, src_rgba);
}

#[inline(always)]
fn swizzle_rgba_bgra_in_place_scalar(row: &mut [u8]) {
    for px in row.as_chunks_mut::<4>().0 {
        let v = u32::from_ne_bytes(*px);
        *px = ((v & 0xFF00_FF00) | ((v & 0x00FF_0000) >> 16) | ((v & 0x0000_00FF) << 16))
            .to_ne_bytes();
    }
}

/// Baseline x86_64 SSE2 4-pixel-wide in-place premultiplied RGBA -> BGRA row swizzle.
/// Uses a single mutable pointer to guarantee zero aliasing UB under `opt-level = "z"`.
#[cfg(target_arch = "x86_64")]
#[inline]
fn swizzle_rgba_bgra_in_place_row(row: &mut [u8]) {
    use std::arch::x86_64::{
        _mm_and_si128, _mm_loadu_si128, _mm_or_si128, _mm_set1_epi32, _mm_slli_epi32,
        _mm_srli_epi32, _mm_storeu_si128,
    };
    let n_px = row.len() / 4;
    let simd_px = n_px & !3;
    let simd_bytes = simd_px * 4;
    // SAFETY: SSE2 is baseline/mandatory on all x86_64 CPUs; `ptr` advances strictly within
    // `simd_bytes <= row.len()` using a single pointer with unaligned load/store.
    unsafe {
        let mask_ga = _mm_set1_epi32(0xFF00_FF00u32 as i32);
        let mask_r = _mm_set1_epi32(0x0000_00FF);
        let mask_b = _mm_set1_epi32(0x00FF_0000);
        let mut ptr = row.as_mut_ptr();
        let end = ptr.add(simd_bytes);
        while ptr < end {
            let v = _mm_loadu_si128(ptr.cast_const().cast());
            let ga = _mm_and_si128(v, mask_ga);
            let r = _mm_slli_epi32(_mm_and_si128(v, mask_r), 16);
            let b = _mm_srli_epi32(_mm_and_si128(v, mask_b), 16);
            _mm_storeu_si128(ptr.cast(), _mm_or_si128(ga, _mm_or_si128(r, b)));
            ptr = ptr.add(16);
        }
    }
    swizzle_rgba_bgra_in_place_scalar(&mut row[simd_bytes..n_px * 4]);
}

#[cfg(not(target_arch = "x86_64"))]
#[inline(always)]
fn swizzle_rgba_bgra_in_place_row(row: &mut [u8]) {
    swizzle_rgba_bgra_in_place_scalar(row);
}

impl Drop for DibSurface {
    fn drop(&mut self) {
        let Some(gdi) = gdi32() else {
            return;
        };
        // SAFETY: Restores the original DC object, deletes the DIB bitmap, then deletes the DC.
        unsafe {
            if !self.hdc.is_null() && !self.prev_obj.is_null() {
                (gdi.select_object)(self.hdc, self.prev_obj);
            }
            if !self.hbitmap.is_null() {
                (gdi.delete_object)(self.hbitmap);
                self.hbitmap = ptr::null_mut();
            }
            if !self.hdc.is_null() {
                (gdi.delete_dc)(self.hdc);
                self.hdc = ptr::null_mut();
            }
        }
    }
}

fn create_dib(hdc: Hdc, width: u32, height: u32) -> Result<(Hbitmap, *mut u8), String> {
    let (w, h, _) = validate_dib_dimensions(width, height)?;
    let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
    let info = BitmapInfo {
        bmi_header: BitmapInfoHeader {
            bi_size: std::mem::size_of::<BitmapInfoHeader>() as u32,
            bi_width: w as i32,
            bi_height: -(h as i32), // top-down
            bi_planes: 1,
            bi_bit_count: 32,
            bi_compression: BI_RGB,
            ..BitmapInfoHeader::default()
        },
        bmi_colors: [Default::default()],
    };
    let mut bits: *mut c_void = ptr::null_mut();
    // SAFETY: `hdc` is valid, `info` specifies a validated 32bpp top-down RGB DIB, and `bits`
    // receives the kernel-managed pixel pointer owned by the returned `HBITMAP`.
    let hbitmap = unsafe {
        (gdi.create_dib_section)(hdc, &info, DIB_RGB_COLORS, &mut bits, ptr::null_mut(), 0)
    };
    if hbitmap.is_null() || bits.is_null() {
        return Err("CreateDIBSection(32bpp) failed".to_string());
    }
    Ok((hbitmap, bits.cast::<u8>()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn swizzle_sse2_matches_scalar_for_all_tails() {
        for n_px in [0usize, 1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 63, 64, 65] {
            let src: Vec<u8> = (0..n_px * 4)
                .map(|i| ((i * 37 + 13) & 0xFF) as u8)
                .collect();
            let mut dst_simd = vec![0xAAu8; n_px * 4];
            let mut dst_scalar = vec![0xAAu8; n_px * 4];
            swizzle_rgba_bgra_row(&mut dst_simd, &src);
            swizzle_rgba_bgra_scalar(&mut dst_scalar, &src);
            assert_eq!(dst_simd, dst_scalar, "mismatch at n_px={n_px}");
        }
    }

    #[test]
    fn swizzle_in_place_sse2_matches_copy_for_all_tails() {
        for n_px in [0usize, 1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 63, 64, 65] {
            let src: Vec<u8> = (0..n_px * 4)
                .map(|i| ((i * 37 + 13) & 0xFF) as u8)
                .collect();
            let mut in_place = src.clone();
            let mut copied = vec![0xAAu8; n_px * 4];
            swizzle_rgba_bgra_in_place_row(&mut in_place);
            swizzle_rgba_bgra_row(&mut copied, &src);
            assert_eq!(in_place, copied, "in-place mismatch at n_px={n_px}");
        }
    }

    #[test]
    fn swizzle_rect_in_place_matches_full_and_preserves_outside_and_involution(
    ) -> Result<(), String> {
        let (w, h) = (37u32, 23u32);
        let mut dib = DibSurface::new(w, h)?;
        assert_eq!(dib.capacity(), (64, 64));
        let (cw, ch, stride) = (64usize, 64usize, dib.stride_bytes());
        for (row, col) in (0..ch).flat_map(|r| (0..cw).map(move |c| (r, c))) {
            let off = row * stride + col * 4;
            let r = ((row * 13 + col * 7 + 11) & 0xFF) as u8;
            let g = ((row * 5 + col * 19 + 3) & 0xFF) as u8;
            dib.pixels_mut()[off..off + 4].copy_from_slice(&[
                r,
                g,
                r.wrapping_add(97),
                ((row + col) as u8) | 0x80,
            ]);
        }
        let orig = dib.pixels().to_vec();
        let mut full_dib = DibSurface::new(w, h)?;
        full_dib.pixels_mut().copy_from_slice(&orig);
        full_dib.swizzle_rgba_to_bgra_in_place();
        let full = full_dib.pixels().to_vec();
        let active = [
            (3, 2, 13, 7),
            (1, 0, 1, 1),
            (0, 0, 4, 3),
            (30, 18, 20, 20),
            (10, 5, u32::MAX, u32::MAX),
            (0, 0, w, h),
        ];
        for (rx, ry, rw, rh) in active {
            dib.swizzle_rect_in_place(rx, ry, rw, rh);
            let (x0, y0) = (rx.min(w) as usize, ry.min(h) as usize);
            let (x1, y1) = (
                rx.saturating_add(rw).min(w) as usize,
                ry.saturating_add(rh).min(h) as usize,
            );
            for (row, col) in (0..ch).flat_map(|r| (0..cw).map(move |c| (r, c))) {
                let off = row * stride + col * 4;
                let inside = row >= y0 && row < y1 && col >= x0 && col < x1;
                let got = &dib.pixels()[off..off + 4];
                assert_eq!(
                    got,
                    &if inside { &full } else { &orig }[off..off + 4],
                    "({rx},{ry},{rw},{rh}) r={row} c={col}"
                );
                if inside {
                    assert_ne!(got, &orig[off..off + 4]);
                }
            }
            dib.swizzle_rect_in_place(rx, ry, rw, rh);
            assert_eq!(dib.pixels(), orig.as_slice(), "inv ({rx},{ry},{rw},{rh})");
        }
        let noops = [
            (5, 5, 0, 10),
            (5, 5, 10, 0),
            (0, 0, 0, 0),
            (w, 0, 10, 10),
            (100, 0, 10, 10),
            (0, h, 10, 10),
            (0, 100, 10, 10),
            (u32::MAX, 0, u32::MAX, 10),
            (0, u32::MAX, 10, u32::MAX),
        ];
        for (rx, ry, rw, rh) in noops {
            dib.swizzle_rect_in_place(rx, ry, rw, rh);
            assert_eq!(dib.pixels(), orig.as_slice(), "noop ({rx},{ry},{rw},{rh})");
        }
        Ok(())
    }
}
