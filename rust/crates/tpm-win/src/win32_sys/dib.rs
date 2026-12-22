//! RAII 32bpp top-down premultiplied BGRA `CreateDIBSection` surface.
//! Zero GDI leaks across resize and drop.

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
const CLEARTYPE_QUALITY: u32 = 5;

/// RAII 32bpp premultiplied BGRA DIB surface backed by a single memory DC + bitmap.
pub struct DibSurface {
    hdc: Hdc,
    hbitmap: Hbitmap,
    prev_obj: Hgdiobj,
    bits: *mut u8,
    width: u32,
    height: u32,
}

impl DibSurface {
    pub fn new(width: u32, height: u32) -> Result<Self, String> {
        let w = width.max(1);
        let h = height.max(1);
        let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
        // SAFETY: `CreateCompatibleDC(NULL)` creates a screen-compatible memory DC.
        let hdc = unsafe { (gdi.create_compatible_dc)(ptr::null_mut()) };
        if hdc.is_null() {
            return Err("CreateCompatibleDC failed".to_string());
        }
        let (hbitmap, bits) = match create_dib(hdc, w, h) {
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
        })
    }

    pub fn resize(&mut self, width: u32, height: u32) -> Result<(), String> {
        let w = width.max(1);
        let h = height.max(1);
        if self.width == w && self.height == h {
            return Ok(());
        }
        let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
        let (new_bmp, new_bits) = create_dib(self.hdc, w, h)?;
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
        Ok(())
    }

    pub const fn width(&self) -> u32 {
        self.width
    }

    pub const fn height(&self) -> u32 {
        self.height
    }

    pub const fn hdc(&self) -> Hdc {
        self.hdc
    }

    #[allow(dead_code)]
    pub fn pixels(&self) -> &[u8] {
        let len = (self.width as usize)
            .saturating_mul(self.height as usize)
            .saturating_mul(4);
        // SAFETY: `self.bits` points to `width * height * 4` valid DIB bytes owned by `self`.
        unsafe { std::slice::from_raw_parts(self.bits, len) }
    }

    pub fn pixels_mut(&mut self) -> &mut [u8] {
        let len = (self.width as usize)
            .saturating_mul(self.height as usize)
            .saturating_mul(4);
        // SAFETY: `self.bits` points to `width * height * 4` valid writable DIB bytes owned by `self`.
        unsafe { std::slice::from_raw_parts_mut(self.bits, len) }
    }

    /// Copy `tiny-skia` premultiplied RGBA pixels into this premultiplied BGRA DIB.
    pub fn copy_from_rgba_premul(&mut self, rgba: &[u8]) {
        let dst = self.pixels_mut();
        let copy_len = dst.len().min(rgba.len()) & !3;
        for (d, s) in dst[..copy_len]
            .as_chunks_mut::<4>()
            .0
            .iter_mut()
            .zip(rgba[..copy_len].as_chunks::<4>().0.iter())
        {
            let v = u32::from_ne_bytes(*s);
            let swizzled =
                (v & 0xFF00_FF00) | ((v & 0x00FF_0000) >> 16) | ((v & 0x0000_00FF) << 16);
            *d = swizzled.to_ne_bytes();
        }
    }

    /// Present an opaque surface with a single `BitBlt(SRCCOPY)`.
    pub fn blit_to(&self, dst_dc: Hdc, dst_x: i32, dst_y: i32) -> Result<(), String> {
        let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
        // SAFETY: `self.hdc` holds a valid bitmap of `(width, height)` and `dst_dc` is provided by caller.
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

    /// Present a per-pixel alpha transparent overlay via `UpdateLayeredWindow(ULW_ALPHA)`.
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

    /// Automatic fallback text renderer (`gdi_dib_gdi`) used when `DWriteCreateFactory` fails.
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
    let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
    let info = BitmapInfo {
        bmi_header: BitmapInfoHeader {
            bi_size: std::mem::size_of::<BitmapInfoHeader>() as u32,
            bi_width: width as i32,
            bi_height: -(height as i32), // top-down
            bi_planes: 1,
            bi_bit_count: 32,
            bi_compression: BI_RGB,
            ..BitmapInfoHeader::default()
        },
        bmi_colors: [Default::default()],
    };
    let mut bits: *mut c_void = ptr::null_mut();
    // SAFETY: `hdc` is valid, `info` specifies a 32bpp top-down RGB DIB, and `bits` receives
    // the kernel-managed pixel pointer owned by the returned `HBITMAP`.
    let hbitmap = unsafe {
        (gdi.create_dib_section)(hdc, &info, DIB_RGB_COLORS, &mut bits, ptr::null_mut(), 0)
    };
    if hbitmap.is_null() || bits.is_null() {
        return Err("CreateDIBSection(32bpp) failed".to_string());
    }
    Ok((hbitmap, bits.cast::<u8>()))
}
