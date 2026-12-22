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
use super::{rgb_to_colorref, to_wide_nul};

const BI_RGB: u32 = 0;
const DIB_RGB_COLORS: u32 = 0;
const SRCCOPY: u32 = 0x00CC_0020;
const ULW_ALPHA: u32 = 0x0000_0002;
const AC_SRC_OVER: u8 = 0x00;
const AC_SRC_ALPHA: u8 = 0x01;
const TRANSPARENT: i32 = 1;
const FW_NORMAL: i32 = 400;
const FW_BOLD: i32 = 700;
const DEFAULT_CHARSET: u32 = 1;
const ANTIALIASED_QUALITY: u32 = 4;
const CLEARTYPE_QUALITY: u32 = 5;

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

    #[allow(dead_code)]
    pub const fn capacity(&self) -> (u32, u32) {
        (self.cap_width, self.cap_height)
    }

    pub const fn stride_bytes(&self) -> usize {
        self.cap_width as usize * 4
    }

    pub const fn hdc(&self) -> Hdc {
        self.hdc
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

    /// Copy an active `(active_w, active_h)` rectangle from a strided RGBA buffer into BGRA DIB.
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
            Err("UpdateLayeredWindow(ULW_ALPHA) failed".to_string())
        } else {
            Ok(())
        }
    }

    /// Opaque fallback text renderer (`gdi_dib_gdi`) used when `DWriteCreateFactory` fails.
    pub fn draw_gdi_fallback_text(
        &mut self,
        text: &str,
        x: i32,
        y: i32,
        font_px: i32,
        rgb: (u8, u8, u8),
        bold: bool,
    ) {
        let Some(gdi) = gdi32() else {
            return;
        };
        let face = to_wide_nul("Microsoft YaHei UI");
        let wide: Vec<u16> = text.encode_utf16().collect();
        if wide.is_empty() {
            return;
        }
        // SAFETY: Creates and immediately restores/deletes a temporary HFONT inside `self.hdc`.
        unsafe {
            let font = (gdi.create_font_w)(
                -font_px.max(8),
                0,
                0,
                0,
                if bold { FW_BOLD } else { FW_NORMAL },
                0,
                0,
                0,
                DEFAULT_CHARSET,
                0,
                0,
                CLEARTYPE_QUALITY,
                0,
                face.as_ptr(),
            );
            if font.is_null() {
                return;
            }
            let prev = (gdi.select_object)(self.hdc, font);
            (gdi.set_bk_mode)(self.hdc, TRANSPARENT);
            (gdi.set_text_color)(self.hdc, rgb_to_colorref(rgb));
            (gdi.text_out_w)(self.hdc, x, y, wide.as_ptr(), wide.len() as i32);
            (gdi.select_object)(self.hdc, prev);
            (gdi.delete_object)(font);
            (gdi.gdi_flush)();
        }
    }

    /// Alpha-preserving layered fallback text renderer (`gdi_dib_gdi` for `ULW_ALPHA`).
    ///
    /// Draws white text with `ANTIALIASED_QUALITY` onto a black-filled scratch 32bpp DIB,
    /// extracts grayscale coverage per pixel, and performs premultiplied `src-over` compositing
    /// onto `self` without zeroing destination alpha.
    pub fn draw_gdi_fallback_text_alpha(
        &mut self,
        text: &str,
        x: i32,
        y: i32,
        font_px: i32,
        rgba: (u8, u8, u8, u8),
        bold: bool,
    ) -> Result<(), String> {
        let wide: Vec<u16> = text.encode_utf16().collect();
        if wide.is_empty() || x >= self.width as i32 || y >= self.height as i32 {
            return Ok(());
        }
        let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
        let face = to_wide_nul("Microsoft YaHei UI");
        let fpx = font_px.max(8);
        // SAFETY: Temporary HFONT created and deleted strictly within this function.
        let font = unsafe {
            (gdi.create_font_w)(
                -fpx,
                0,
                0,
                0,
                if bold { FW_BOLD } else { FW_NORMAL },
                0,
                0,
                0,
                DEFAULT_CHARSET,
                0,
                0,
                ANTIALIASED_QUALITY,
                0,
                face.as_ptr(),
            )
        };
        if font.is_null() {
            return Err("CreateFontW failed".to_string());
        }

        let max_w = (self.width as i32 - x.max(0)).max(1) as u32;
        let max_h = (self.height as i32 - y.max(0)).max(1) as u32;
        let mut extent = Size::default();
        // SAFETY: Selects `font` into `self.hdc`, queries extent, then restores original object.
        unsafe {
            let prev = (gdi.select_object)(self.hdc, font);
            let _ = (gdi.get_text_extent_point32_w)(
                self.hdc,
                wide.as_ptr(),
                wide.len() as i32,
                &mut extent,
            );
            (gdi.select_object)(self.hdc, prev);
        }
        let sw = (extent.cx.max(fpx) as u32).saturating_add(4).min(max_w);
        let sh = (extent.cy.max(fpx) as u32).saturating_add(4).min(max_h);

        let mut scratch = match DibSurface::new(sw, sh) {
            Ok(s) => s,
            Err(err) => {
                // SAFETY: Deletes `font` on error return.
                unsafe {
                    (gdi.delete_object)(font);
                }
                return Err(err);
            }
        };
        scratch.pixels_mut().fill(0);
        // SAFETY: Draws white antialiased text onto black scratch DIB, restores and deletes `font`.
        unsafe {
            let prev = (gdi.select_object)(scratch.hdc, font);
            (gdi.set_bk_mode)(scratch.hdc, TRANSPARENT);
            (gdi.set_text_color)(scratch.hdc, rgb_to_colorref((255, 255, 255)));
            (gdi.text_out_w)(scratch.hdc, 0, 0, wide.as_ptr(), wide.len() as i32);
            (gdi.select_object)(scratch.hdc, prev);
            (gdi.delete_object)(font);
            (gdi.gdi_flush)();
        }

        composite_coverage_premul_bgra(self, &scratch, x, y, rgba);
        Ok(())
    }
}

/// Auto-vectorizable premultiplied RGBA -> BGRA row swizzle.
#[inline]
fn swizzle_rgba_bgra_row(dst_bgra: &mut [u8], src_rgba: &[u8]) {
    let dst_px = dst_bgra.as_chunks_mut::<4>().0;
    let src_px = src_rgba.as_chunks::<4>().0;
    for (d, s) in dst_px.iter_mut().zip(src_px.iter()) {
        d[0] = s[2];
        d[1] = s[1];
        d[2] = s[0];
        d[3] = s[3];
    }
}

fn composite_coverage_premul_bgra(
    dst: &mut DibSurface,
    scratch: &DibSurface,
    dst_x: i32,
    dst_y: i32,
    rgba: (u8, u8, u8, u8),
) {
    let (cr, cg, cb, ca) = rgba;
    let src_a_norm = ca as f32 / 255.0;
    let (dw, dh) = (dst.width() as i32, dst.height() as i32);
    let (sw, sh) = (scratch.width() as usize, scratch.height() as usize);
    let dst_stride = dst.stride_bytes();
    let src_stride = scratch.stride_bytes();
    let src_bytes = scratch.pixels();
    let dst_bytes = dst.pixels_mut();

    for sy in 0..sh {
        let dy = dst_y + sy as i32;
        if dy < 0 || dy >= dh {
            continue;
        }
        let s_row = sy * src_stride;
        let d_row = dy as usize * dst_stride;
        for sx in 0..sw {
            let dx = dst_x + sx as i32;
            if dx < 0 || dx >= dw {
                continue;
            }
            let si = s_row + sx * 4;
            let cov = (src_bytes[si] as u32 + src_bytes[si + 1] as u32 + src_bytes[si + 2] as u32)
                .div_ceil(3)
                .min(255);
            if cov == 0 {
                continue;
            }
            let sa = (cov as f32 / 255.0) * src_a_norm;
            let inv = 1.0 - sa;
            let di = d_row + dx as usize * 4;
            let out_a = ((255.0 * sa + dst_bytes[di + 3] as f32 * inv).round()).clamp(0.0, 255.0);
            let out_b = ((cb as f32 * sa + dst_bytes[di] as f32 * inv).round()).clamp(0.0, out_a);
            let out_g =
                ((cg as f32 * sa + dst_bytes[di + 1] as f32 * inv).round()).clamp(0.0, out_a);
            let out_r =
                ((cr as f32 * sa + dst_bytes[di + 2] as f32 * inv).round()).clamp(0.0, out_a);
            dst_bytes[di] = out_b as u8;
            dst_bytes[di + 1] = out_g as u8;
            dst_bytes[di + 2] = out_r as u8;
            dst_bytes[di + 3] = out_a as u8;
        }
    }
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
    use crate::win32_sys::metrics::collect_process_metrics;

    #[test]
    fn validate_dib_dimensions_guards_zero_limit_and_overflow() {
        assert!(validate_dib_dimensions(0, 10).is_err());
        assert!(validate_dib_dimensions(10, 0).is_err());
        assert!(validate_dib_dimensions(MAX_DIB_DIM + 1, 10).is_err());
        assert!(validate_dib_dimensions(u32::MAX, 2).is_err());
        assert!(validate_dib_dimensions(16_384, 16_384).is_ok());
        assert_eq!(align_up_64(1), 64);
        assert_eq!(align_up_64(64), 64);
        assert_eq!(align_up_64(65), 128);
        assert_eq!(align_up_64(420), 448);
    }

    #[test]
    fn resize_reuses_bucketed_backing_dib() -> Result<(), String> {
        let mut dib = DibSurface::new(380, 520)?;
        let cap0 = dib.capacity();
        assert_eq!(cap0, (384, 576));
        let ptr0 = dib.bits;
        dib.resize(384, 560)?;
        assert_eq!(dib.capacity(), cap0);
        assert_eq!(dib.bits, ptr0);
        assert_eq!((dib.width(), dib.height()), (384, 560));
        dib.resize(400, 560)?;
        assert_eq!(dib.capacity(), (448, 576));
        Ok(())
    }

    #[test]
    fn gdi_fallback_text_alpha_preserves_premul_and_zero_gdi_leak() -> Result<(), String> {
        let mut dib = DibSurface::new(220, 48)?;
        // Initialize background to semi-transparent slate (premultiplied BGRA).
        for px in dib.pixels_mut().as_chunks_mut::<4>().0 {
            px[0] = 20;
            px[1] = 16;
            px[2] = 14;
            px[3] = 200;
        }
        dib.draw_gdi_fallback_text_alpha("Token · 测试 82%", 8, 8, 16, (245, 247, 250, 255), true)?;
        let pre = collect_process_metrics().gdi_objects;
        for _ in 0..8 {
            dib.draw_gdi_fallback_text_alpha(
                "Token · 测试 82%",
                8,
                8,
                16,
                (245, 247, 250, 255),
                true,
            )?;
        }
        let post = collect_process_metrics().gdi_objects;
        assert_eq!(post as i64 - pre as i64, 0, "GDI objects leaked");

        let stride = dib.stride_bytes();
        let data = dib.pixels();
        let mut non_bg = 0usize;
        let mut alpha_zero_on_text = 0usize;
        for y in 0..dib.height() as usize {
            for x in 0..dib.width() as usize {
                let i = y * stride + x * 4;
                let (b, g, r, a) = (data[i], data[i + 1], data[i + 2], data[i + 3]);
                assert!(
                    r <= a && g <= a && b <= a,
                    "premultiplied invariant violated at ({x},{y}): ({r},{g},{b},{a})"
                );
                if (b, g, r) != (20, 16, 14) {
                    non_bg += 1;
                    if a == 0 {
                        alpha_zero_on_text += 1;
                    }
                }
            }
        }
        assert!(non_bg > 0, "fallback alpha text must paint visible pixels");
        assert_eq!(alpha_zero_on_text, 0, "text pixels must never zero alpha");
        Ok(())
    }
}
