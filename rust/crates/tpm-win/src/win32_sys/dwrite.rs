//! Pure `dwrite.dll` text engine:
//! - Shared `IDWriteFactory` + custom `IDWriteFontFallbackBuilder`
//!   (`< 0x2100`: `Segoe UI + tnum`, `>= 0x2100`: `Microsoft YaHei UI`,
//!   `subhead_latin`: `Segoe UI Semibold`, `mono`: `Cascadia Mono -> Consolas -> Microsoft YaHei UI`).
//! - Bounded LRU `IDWriteTextLayout` cache (cap `256`) keyed by `(text, role, font_dip, max_w_q, max_h_q, dpi_q)`.
//! - Opaque DIB path: batched tight-rect `IDWriteBitmapRenderTarget::DrawGlyphRun` (ClearType).
//! - Layered transparent overlay path: `IDWriteGlyphRunAnalysis::CreateAlphaTexture` (Grayscale premul alpha).

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::ffi::c_void;
use std::ptr;

use super::dib::DibSurface;
use super::dwrite_com::{
    ComPtr, CreateBitmapRenderTargetFn, DWriteTextRange, DWRITE_FACTORY_TYPE_SHARED,
    DWRITE_FONT_STRETCH_NORMAL, DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_WEIGHT_BOLD,
    DWRITE_FONT_WEIGHT_NORMAL, DWRITE_FONT_WEIGHT_SEMI_BOLD, DWRITE_WORD_WRAPPING_NO_WRAP,
    IID_IDWRITE_FACTORY, IID_IDWRITE_FACTORY2, IID_IDWRITE_TEXT_FORMAT1,
};
use super::dwrite_renderer::{
    build_mono_fallback, build_ui_fallback, create_rendering_params, create_tnum_typography,
    get_gdi_interop, ClearTypeCtx, GrayscaleCtx, TextRendererObj, CLEARTYPE_RENDERER_VTBL,
    GRAYSCALE_RENDERER_VTBL,
};
use super::dynload::{dwrite_lib, gdi32, Hdc, Hresult};
use super::{rgb_to_colorref, to_wide_nul};

pub(super) use super::dwrite_com::{quantize_dpi, quantize_layout_dim};
pub(crate) use super::dwrite_com::{TextDrawItem, TextRole};

const SRCCOPY: u32 = 0x00CC_0020;
pub(super) const MAX_LAYOUT_CACHE_ENTRIES: usize = 256;

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub(super) struct LayoutCacheKey {
    pub(super) text: String,
    pub(super) role: TextRole,
    pub(super) font_dip_bits: u32,
    pub(super) max_w_q: u32,
    pub(super) max_h_q: u32,
    pub(super) dpi_q: u32,
}

pub(super) struct CachedLayout {
    layout: ComPtr,
    last_used: u64,
}

pub use super::dwrite_renderer::latin_tnum_ranges;

/// Shared DirectWrite renderer (zero `d2d1`/`d3d11`/`dxgi` dependency).
pub struct DWriteEngine {
    factory: ComPtr,
    rendering_params: ComPtr,
    gdi_interop: ComPtr,
    typography_tnum: ComPtr,
    fallback_ui: Option<ComPtr>,
    fallback_mono: Option<ComPtr>,
    format_cache: RefCell<HashMap<(TextRole, u32), ComPtr>>,
    pub(super) layout_cache: RefCell<HashMap<LayoutCacheKey, CachedLayout>>,
    lru_clock: Cell<u64>,
    bitmap_rt: RefCell<Option<(ComPtr, u32, u32)>>,
    alpha_scratch: RefCell<Vec<u8>>,
}

impl DWriteEngine {
    /// Initialize shared `IDWriteFactory` via dynamic `dwrite.dll` load.
    pub fn try_new() -> Result<Self, String> {
        let lib = dwrite_lib().ok_or_else(|| "dwrite.dll unavailable".to_string())?;
        let mut raw_factory: *mut c_void = ptr::null_mut();
        // SAFETY: `DWriteCreateFactory` initializes `raw_factory` on success.
        let hr = unsafe {
            (lib.create_factory)(
                DWRITE_FACTORY_TYPE_SHARED,
                &IID_IDWRITE_FACTORY,
                &mut raw_factory,
            )
        };
        if hr < 0 {
            return Err(format!("DWriteCreateFactory failed: 0x{:08X}", hr as u32));
        }
        // SAFETY: Ownership of `raw_factory` transfers to `ComPtr`.
        let factory = unsafe { ComPtr::from_raw(raw_factory) }
            .ok_or_else(|| "DWriteCreateFactory returned null".to_string())?;

        let rendering_params = create_rendering_params(&factory)?;
        let gdi_interop = get_gdi_interop(&factory)?;
        let typography_tnum = create_tnum_typography(&factory)?;
        let factory2 = factory.query_interface(&IID_IDWRITE_FACTORY2);
        let fallback_ui = factory2.as_ref().and_then(build_ui_fallback);
        let fallback_mono = factory2.as_ref().and_then(build_mono_fallback);

        Ok(Self {
            factory,
            rendering_params,
            gdi_interop,
            typography_tnum,
            fallback_ui,
            fallback_mono,
            format_cache: RefCell::new(HashMap::new()),
            layout_cache: RefCell::new(HashMap::new()),
            lru_clock: Cell::new(0),
            bitmap_rt: RefCell::new(None),
            alpha_scratch: RefCell::new(Vec::with_capacity(4096)),
        })
    }

    fn next_stamp(&self) -> u64 {
        let next = self.lru_clock.get().wrapping_add(1);
        self.lru_clock.set(next);
        next
    }

    fn clone_com(ptr_wrap: &ComPtr) -> Option<ComPtr> {
        // SAFETY: `IUnknown::AddRef` is slot 1 on every COM interface.
        unsafe {
            let add_ref: unsafe extern "system" fn(*mut c_void) -> u32 = ptr_wrap.method(1);
            add_ref(ptr_wrap.as_ptr());
            ComPtr::from_raw(ptr_wrap.as_ptr())
        }
    }

    fn get_or_create_format(&self, role: TextRole, font_dip: f32) -> Result<ComPtr, String> {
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

    fn ensure_bitmap_rt(
        &self,
        src_hdc: Hdc,
        width: u32,
        height: u32,
        pixels_per_dip: f32,
    ) -> Result<Hdc, String> {
        let mut slot = self.bitmap_rt.borrow_mut();
        let need_new = slot
            .as_ref()
            .is_none_or(|(_, w, h)| *w < width || *h < height);
        if need_new {
            // Keep `bitmap_rt` compact (128px min, 128px width / 32px height bucket) so Private WS <= 10.5 MiB.
            let tw = width.max(128).saturating_add(127) & !127;
            let th = height.max(32).saturating_add(31) & !31;
            let mut raw_rt: *mut c_void = ptr::null_mut();
            // SAFETY: Slot 7 matches `IDWriteGdiInterop::CreateBitmapRenderTarget`.
            let hr = unsafe {
                let f: CreateBitmapRenderTargetFn = self.gdi_interop.method(7);
                f(self.gdi_interop.as_ptr(), src_hdc, tw, th, &mut raw_rt)
            };
            if hr < 0 {
                return Err("CreateBitmapRenderTarget failed".to_string());
            }
            // SAFETY: Transfers ownership of `raw_rt`.
            let rt = unsafe { ComPtr::from_raw(raw_rt) }
                .ok_or_else(|| "CreateBitmapRenderTarget returned null".to_string())?;
            *slot = Some((rt, tw, th));
        }
        let Some((rt, _, _)) = slot.as_ref() else {
            return Err("missing bitmap render target".to_string());
        };
        // SAFETY: Slot 6 matches `IDWriteBitmapRenderTarget::SetPixelsPerDip`.
        unsafe {
            let set_ppd: unsafe extern "system" fn(*mut c_void, f32) -> Hresult = rt.method(6);
            let _ = set_ppd(rt.as_ptr(), pixels_per_dip.max(0.5));
        }
        // SAFETY: Slot 4 matches `IDWriteBitmapRenderTarget::GetMemoryDC`.
        let rt_dc = unsafe {
            let f: unsafe extern "system" fn(*mut c_void) -> Hdc = rt.method(4);
            f(rt.as_ptr())
        };
        if rt_dc.is_null() {
            Err("GetMemoryDC returned null".to_string())
        } else {
            Ok(rt_dc)
        }
    }

    /// Draw a batch of ClearType text items onto an opaque DIB with a single tight-rect `BitBlt`.
    #[cfg(feature = "bench-harness")]
    pub fn draw_text_cleartype_batch(
        &self,
        dib: &mut DibSurface,
        items: &[TextDrawItem<'_>],
    ) -> Result<(), String> {
        self.draw_text_cleartype_batch_dpi(dib, items, 1.0)
    }

    /// DPI-aware ClearType batch draw (`font_px` / positions are logical DIPs scaled by `pixels_per_dip`).
    pub fn draw_text_cleartype_batch_dpi(
        &self,
        dib: &mut DibSurface,
        items: &[TextDrawItem<'_>],
        pixels_per_dip: f32,
    ) -> Result<(), String> {
        if items.is_empty() {
            return Ok(());
        }
        let ppd = pixels_per_dip.max(0.5);
        let gdi = gdi32().ok_or_else(|| "gdi32 unavailable".to_string())?;
        let (dw, dh) = (dib.width() as i32, dib.height() as i32);
        let (mut _min_x, mut min_y, mut _max_x, mut max_y) = (dw, dh, 0i32, 0i32);
        for item in items {
            if item.text.is_empty() {
                continue;
            }
            _min_x = _min_x.min(((item.x * ppd).floor() as i32).max(0));
            min_y = min_y.min(((item.y * ppd).floor() as i32).max(0));
            _max_x = _max_x.max((((item.x + item.max_w) * ppd).ceil() as i32).min(dw));
            max_y = max_y.max((((item.y + item.max_h) * ppd).ceil() as i32).min(dh));
        }
        if _max_x <= _min_x || max_y <= min_y {
            return Ok(());
        }
        // Batch tall windows into 64px horizontal bands with per-band tight X bounds so
        // `bitmap_rt` stays tiny & L2-resident while slashing `BitBlt` pixels by ~3-5x.
        const BAND_H: i32 = 64;
        let mut band_y = min_y;
        while band_y < max_y {
            let cur_h = (max_y - band_y).min(BAND_H);
            let band_end = band_y + cur_h;
            let (mut bmin_x, mut bmax_x) = (dw, 0i32);
            for item in items {
                if !item.text.is_empty()
                    && (item.y * ppd) < band_end as f32
                    && ((item.y + item.max_h) * ppd) > band_y as f32
                {
                    bmin_x = bmin_x.min(((item.x * ppd).floor() as i32).max(0));
                    bmax_x = bmax_x.max((((item.x + item.max_w) * ppd).ceil() as i32).min(dw));
                }
            }
            if bmax_x > bmin_x {
                let bbw = bmax_x - bmin_x;
                let rt_dc = self.ensure_bitmap_rt(dib.hdc(), bbw as u32, cur_h as u32, ppd)?;
                // SAFETY: Copies one tight horizontal band into the cached RT.
                unsafe {
                    (gdi.bit_blt)(rt_dc, 0, 0, bbw, cur_h, dib.hdc(), bmin_x, band_y, SRCCOPY);
                }
                let ox = bmin_x as f32 / ppd;
                let oy = band_y as f32 / ppd;
                for item in items {
                    if !item.text.is_empty()
                        && (item.y * ppd) < band_end as f32
                        && ((item.y + item.max_h) * ppd) > band_y as f32
                    {
                        self.draw_one_cleartype(rt_dc, (bbw, cur_h), item, (ox, oy), ppd);
                    }
                }
                // SAFETY: Blits the finished band back into `dib` (opaque HWND ignores alpha byte).
                unsafe {
                    (gdi.bit_blt)(dib.hdc(), bmin_x, band_y, bbw, cur_h, rt_dc, 0, 0, SRCCOPY);
                }
            }
            band_y = band_end;
        }
        Ok(())
    }

    fn draw_one_cleartype(
        &self,
        rt_dc: Hdc,
        band_size: (i32, i32),
        item: &TextDrawItem<'_>,
        origin: (f32, f32),
        ppd: f32,
    ) {
        let (bbw, cur_h) = band_size;
        let (ox, oy) = origin;
        let clip_l = (((item.x - ox) * ppd).floor() as i32).max(0);
        let clip_t = (((item.y - oy) * ppd).floor() as i32).max(0);
        let clip_r = (((item.x - ox + item.max_w.max(0.0)) * ppd).ceil() as i32).min(bbw);
        let clip_b = (((item.y - oy + item.max_h.max(0.0)) * ppd).ceil() as i32).min(cur_h);
        let Some(_clip) =
            super::dwrite_com::GdiClipGuard::intersect(rt_dc, clip_l, clip_t, clip_r, clip_b)
        else {
            return;
        };
        let rt_ptr = self
            .bitmap_rt
            .borrow()
            .as_ref()
            .map_or(ptr::null_mut(), |(rt, _, _)| rt.as_ptr());
        let Ok(layout) = self.create_layout(
            item.text,
            item.role,
            item.font_px,
            item.max_w,
            item.max_h,
            ppd,
        ) else {
            return;
        };
        let mut ctx = ClearTypeCtx {
            rt_ptr,
            rendering_params: self.rendering_params.as_ptr(),
            colorref: rgb_to_colorref(item.rgb),
        };
        let mut renderer = TextRendererObj {
            vtbl: &CLEARTYPE_RENDERER_VTBL,
            ctx: (&mut ctx as *mut ClearTypeCtx).cast::<c_void>(),
            pixels_per_dip: ppd,
            in_inline: 0,
        };
        // SAFETY: Slot 58 matches `IDWriteTextLayout::Draw`; `renderer` lives across the call.
        unsafe {
            let f: unsafe extern "system" fn(
                *mut c_void,
                *mut c_void,
                *mut c_void,
                f32,
                f32,
            ) -> Hresult = layout.method(58);
            let _ = f(
                layout.as_ptr(),
                ptr::null_mut(),
                (&mut renderer as *mut TextRendererObj).cast::<c_void>(),
                item.x - ox,
                item.y - oy,
            );
        }
    }

    /// Draw Grayscale premultiplied-alpha text into a `tiny-skia` RGBA buffer (`pixels_per_dip = 1.0`).
    #[allow(clippy::too_many_arguments)]
    #[cfg(feature = "bench-harness")]
    pub fn draw_text_grayscale(
        &self,
        pixels_rgba: &mut [u8],
        width: u32,
        height: u32,
        text: &str,
        x: f32,
        y: f32,
        max_w: f32,
        max_h: f32,
        role: TextRole,
        font_dip: f32,
        rgba: (u8, u8, u8, u8),
    ) -> Result<(), String> {
        self.draw_text_grayscale_dpi(
            pixels_rgba,
            width,
            height,
            text,
            x,
            y,
            max_w,
            max_h,
            role,
            font_dip,
            1.0,
            rgba,
        )
    }

    /// DPI-aware Grayscale premultiplied-alpha text rendering via `CreateAlphaTexture`.
    #[allow(clippy::too_many_arguments)]
    pub fn draw_text_grayscale_dpi(
        &self,
        pixels_rgba: &mut [u8],
        width: u32,
        height: u32,
        text: &str,
        x: f32,
        y: f32,
        max_w: f32,
        max_h: f32,
        role: TextRole,
        font_dip: f32,
        pixels_per_dip: f32,
        rgba: (u8, u8, u8, u8),
    ) -> Result<(), String> {
        if text.is_empty() || width == 0 || height == 0 {
            return Ok(());
        }
        let ppd = pixels_per_dip.max(0.5);
        let layout = self.create_layout(text, role, font_dip, max_w, max_h, ppd)?;
        let mut scratch = self.alpha_scratch.borrow_mut();
        let mut ctx = GrayscaleCtx {
            factory_ptr: self.factory.as_ptr(),
            pixels_rgba,
            alpha_scratch: &mut scratch,
            width,
            height,
            pixels_per_dip: ppd,
            color: rgba,
            clip_x_min: (x * ppd).floor() as i32,
            clip_x_max: ((x + max_w.max(0.0)) * ppd).ceil() as i32,
            clip_y_min: (y * ppd).floor() as i32,
            clip_y_max: ((y + max_h.max(0.0)) * ppd).ceil() as i32,
        };
        let mut renderer = TextRendererObj {
            vtbl: &GRAYSCALE_RENDERER_VTBL,
            ctx: (&mut ctx as *mut GrayscaleCtx<'_>).cast::<c_void>(),
            pixels_per_dip: ppd,
            in_inline: 0,
        };
        // SAFETY: `renderer` and `ctx` outlive the synchronous `IDWriteTextLayout::Draw` call.
        let hr = unsafe {
            let f: unsafe extern "system" fn(
                *mut c_void,
                *mut c_void,
                *mut c_void,
                f32,
                f32,
            ) -> Hresult = layout.method(58);
            f(
                layout.as_ptr(),
                ptr::null_mut(),
                (&mut renderer as *mut TextRendererObj).cast::<c_void>(),
                x,
                y,
            )
        };
        if hr < 0 {
            Err("IDWriteTextLayout::Draw (Grayscale) failed".to_string())
        } else {
            Ok(())
        }
    }
}
