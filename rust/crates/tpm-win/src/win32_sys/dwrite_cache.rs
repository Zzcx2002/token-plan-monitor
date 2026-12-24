//! DirectWrite `IDWriteTextFormat` and bounded LRU `IDWriteTextLayout` cache
//! (extracted from `dwrite.rs` to keep both files well under 520 LOC).

use std::ffi::c_void;
use std::ptr;

use super::dwrite::{DWriteEngine, MAX_LAYOUT_CACHE_ENTRIES};
use super::dwrite_com::{
    quantize_dpi, quantize_layout_dim, CachedLayout, ComPtr, DWriteTextRange, LayoutCacheKey,
    TextRole, DWRITE_FONT_STRETCH_NORMAL, DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_WEIGHT_BOLD,
    DWRITE_FONT_WEIGHT_NORMAL, DWRITE_FONT_WEIGHT_SEMI_BOLD, DWRITE_WORD_WRAPPING_NO_WRAP,
    IID_IDWRITE_TEXT_FORMAT1,
};
use super::dwrite_renderer::latin_tnum_ranges;
use super::dynload::Hresult;
use super::to_wide_nul;

impl DWriteEngine {
    pub(super) fn get_or_create_format(
        &self,
        role: TextRole,
        font_dip: f32,
    ) -> Result<ComPtr, String> {
        let size = font_dip.max(6.0);
        let key = (role, size.to_bits());
        if let Some(cached) = self.format_cache.borrow().get(&key) {
            if let Some(cloned) = Self::clone_com(cached) {
                return Ok(cloned);
            }
        }
        let (family, weight, use_mono) = match role {
            TextRole::Body => ("Segoe UI", DWRITE_FONT_WEIGHT_NORMAL, false),
            TextRole::BodyBold => ("Segoe UI", DWRITE_FONT_WEIGHT_BOLD, false),
            TextRole::SubheadLatin => ("Segoe UI Semibold", DWRITE_FONT_WEIGHT_SEMI_BOLD, false),
            TextRole::Numeric => ("Segoe UI", DWRITE_FONT_WEIGHT_NORMAL, false),
            TextRole::NumericBold => ("Segoe UI", DWRITE_FONT_WEIGHT_BOLD, false),
            TextRole::Mono => ("Cascadia Mono", DWRITE_FONT_WEIGHT_NORMAL, true),
        };
        let fam_w = to_wide_nul(family);
        let loc_w = to_wide_nul("zh-CN");
        let mut raw_fmt: *mut c_void = ptr::null_mut();
        // SAFETY: Slot 15 matches `IDWriteFactory::CreateTextFormat`.
        let hr_fmt = unsafe {
            let f: unsafe extern "system" fn(
                *mut c_void,
                *const u16,
                *mut c_void,
                u32,
                u32,
                u32,
                f32,
                *const u16,
                *mut *mut c_void,
            ) -> Hresult = self.factory.method(15);
            f(
                self.factory.as_ptr(),
                fam_w.as_ptr(),
                ptr::null_mut(),
                weight,
                DWRITE_FONT_STYLE_NORMAL,
                DWRITE_FONT_STRETCH_NORMAL,
                size,
                loc_w.as_ptr(),
                &mut raw_fmt,
            )
        };
        if hr_fmt < 0 {
            return Err("CreateTextFormat failed".to_string());
        }
        // SAFETY: Transfers ownership of `raw_fmt`.
        let fmt = unsafe { ComPtr::from_raw(raw_fmt) }
            .ok_or_else(|| "CreateTextFormat returned null".to_string())?;
        // SAFETY: Slot 5 (`SetWordWrapping`) disables wrapping for crisp single-line HUD layout.
        unsafe {
            let f: unsafe extern "system" fn(*mut c_void, u32) -> Hresult = fmt.method(5);
            let _ = f(fmt.as_ptr(), DWRITE_WORD_WRAPPING_NO_WRAP);
        }
        super::dwrite_com::apply_ellipsis_trimming(&self.factory, &fmt);
        let fallback = if use_mono {
            self.fallback_mono.as_ref()
        } else {
            self.fallback_ui.as_ref()
        };
        if let Some(fb) = fallback {
            if let Some(fmt1) = fmt.query_interface(&IID_IDWRITE_TEXT_FORMAT1) {
                // SAFETY: Slot 34 matches `IDWriteTextFormat1::SetFontFallback`.
                unsafe {
                    let f: unsafe extern "system" fn(*mut c_void, *mut c_void) -> Hresult =
                        fmt1.method(34);
                    let _ = f(fmt1.as_ptr(), fb.as_ptr());
                }
            }
        }
        if let Some(cached) = Self::clone_com(&fmt) {
            let mut cache = self.format_cache.borrow_mut();
            if cache.len() < 64 {
                cache.insert(key, cached);
            }
        }
        Ok(fmt)
    }

    /// Measure exact rendered text width in DIPs via `IDWriteTextLayout::GetMetrics`.
    #[allow(clippy::too_many_arguments)]
    pub fn measure_text_width_dp(
        &self,
        text: &str,
        role: TextRole,
        font_dip: f32,
        max_w: f32,
        max_h: f32,
        ppd: f32,
    ) -> Option<f32> {
        let l = self
            .create_layout(text, role, font_dip, max_w, max_h, ppd.max(0.5))
            .ok()?;
        super::dwrite_com::measure_layout_width(&l)
    }

    pub(super) fn create_layout(
        &self,
        text: &str,
        role: TextRole,
        font_dip: f32,
        max_w: f32,
        max_h: f32,
        pixels_per_dip: f32,
    ) -> Result<ComPtr, String> {
        let clamped_w = max_w.max(1.0);
        let clamped_h = max_h.max(1.0);
        let key = LayoutCacheKey {
            text: text.to_string(),
            role,
            font_dip_bits: font_dip.max(6.0).to_bits(),
            max_w_q: quantize_layout_dim(clamped_w),
            max_h_q: quantize_layout_dim(clamped_h),
            dpi_q: quantize_dpi(pixels_per_dip),
        };
        if let Some(entry) = self.layout_cache.borrow_mut().get_mut(&key) {
            entry.last_used = self.next_stamp();
            if let Some(cloned) = Self::clone_com(&entry.layout) {
                return Ok(cloned);
            }
        }

        let fmt = self.get_or_create_format(role, font_dip)?;
        let utf16: Vec<u16> = text.encode_utf16().collect();
        let mut raw_layout: *mut c_void = ptr::null_mut();
        // SAFETY: Slot 18 matches `IDWriteFactory::CreateTextLayout`.
        let hr_lay = unsafe {
            let f: unsafe extern "system" fn(
                *mut c_void,
                *const u16,
                u32,
                *mut c_void,
                f32,
                f32,
                *mut *mut c_void,
            ) -> Hresult = self.factory.method(18);
            f(
                self.factory.as_ptr(),
                utf16.as_ptr(),
                utf16.len() as u32,
                fmt.as_ptr(),
                clamped_w,
                clamped_h,
                &mut raw_layout,
            )
        };
        if hr_lay < 0 {
            return Err("CreateTextLayout failed".to_string());
        }
        // SAFETY: Transfers ownership of `raw_layout`.
        let layout = unsafe { ComPtr::from_raw(raw_layout) }
            .ok_or_else(|| "CreateTextLayout returned null".to_string())?;

        // Apply `tnum` OpenType feature on `< 0x2100` runs for non-monospace UI roles (spec v1.1).
        if role != TextRole::Mono && !utf16.is_empty() {
            for (start, len) in latin_tnum_ranges(text) {
                let range = DWriteTextRange {
                    start_position: start,
                    length: len,
                };
                // SAFETY: Slot 40 matches `IDWriteTextLayout::SetTypography`.
                unsafe {
                    let f: unsafe extern "system" fn(
                        *mut c_void,
                        *mut c_void,
                        DWriteTextRange,
                    ) -> Hresult = layout.method(40);
                    let _ = f(layout.as_ptr(), self.typography_tnum.as_ptr(), range);
                }
            }
        }

        if let Some(cached) = Self::clone_com(&layout) {
            let stamp = self.next_stamp();
            let mut cache = self.layout_cache.borrow_mut();
            while cache.len() >= MAX_LAYOUT_CACHE_ENTRIES {
                if let Some(evict_key) = cache
                    .iter()
                    .min_by_key(|(_, e)| e.last_used)
                    .map(|(k, _)| k.clone())
                {
                    cache.remove(&evict_key);
                } else {
                    break;
                }
            }
            cache.insert(
                key,
                CachedLayout {
                    layout: cached,
                    last_used: stamp,
                },
            );
        }
        Ok(layout)
    }
}
