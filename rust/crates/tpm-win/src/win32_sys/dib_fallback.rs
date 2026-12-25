//! Alpha-preserving and opaque GDI text fallback renderers for `DibSurface`.

use super::dib::DibSurface;
use super::dynload::{gdi32, Size};
use super::{rgb_to_colorref, to_wide_nul};

const TRANSPARENT: i32 = 1;
const FW_NORMAL: i32 = 400;
const FW_BOLD: i32 = 700;
const DEFAULT_CHARSET: u32 = 1;
const ANTIALIASED_QUALITY: u32 = 4;
const CLEARTYPE_QUALITY: u32 = 5;

impl DibSurface {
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
            let prev = (gdi.select_object)(self.hdc(), font);
            (gdi.set_bk_mode)(self.hdc(), TRANSPARENT);
            (gdi.set_text_color)(self.hdc(), rgb_to_colorref(rgb));
            (gdi.text_out_w)(self.hdc(), x, y, wide.as_ptr(), wide.len() as i32);
            (gdi.select_object)(self.hdc(), prev);
            (gdi.delete_object)(font);
            (gdi.gdi_flush)();
        }
    }

    /// Alpha-preserving layered fallback text renderer (`gdi_dib_gdi` for `ULW_ALPHA`).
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
        if wide.is_empty() || x >= self.width() as i32 || y >= self.height() as i32 {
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

        let max_w = (self.width() as i32 - x.max(0)).max(1) as u32;
        let max_h = (self.height() as i32 - y.max(0)).max(1) as u32;
        let mut extent = Size::default();
        // SAFETY: Selects `font` into `self.hdc()`, queries extent, then restores original object.
        unsafe {
            let prev = (gdi.select_object)(self.hdc(), font);
            let _ = (gdi.get_text_extent_point32_w)(
                self.hdc(),
                wide.as_ptr(),
                wide.len() as i32,
                &mut extent,
            );
            (gdi.select_object)(self.hdc(), prev);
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
            let prev = (gdi.select_object)(scratch.hdc(), font);
            (gdi.set_bk_mode)(scratch.hdc(), TRANSPARENT);
            (gdi.set_text_color)(scratch.hdc(), rgb_to_colorref((255, 255, 255)));
            (gdi.text_out_w)(scratch.hdc(), 0, 0, wide.as_ptr(), wide.len() as i32);
            (gdi.select_object)(scratch.hdc(), prev);
            (gdi.delete_object)(font);
            (gdi.gdi_flush)();
        }

        composite_coverage_premul_bgra(self, &scratch, x, y, rgba);
        Ok(())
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::win32_sys::dib::{align_up_64, validate_dib_dimensions, MAX_DIB_DIM};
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
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let mut dib = DibSurface::new(380, 520)?;
        let cap0 = dib.capacity();
        assert_eq!(cap0, (384, 576));
        dib.resize(384, 560)?;
        assert_eq!(dib.capacity(), cap0);
        assert_eq!((dib.width(), dib.height()), (384, 560));
        dib.resize(400, 560)?;
        assert_eq!(dib.capacity(), (448, 576));
        Ok(())
    }

    #[test]
    fn gdi_fallback_text_alpha_preserves_premul_and_zero_gdi_leak() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let mut dib = DibSurface::new(220, 48)?;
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
