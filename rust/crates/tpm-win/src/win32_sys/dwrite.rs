//! Pure `dwrite.dll` text engine:
//! - Shared `IDWriteFactory` + custom `IDWriteFontFallbackBuilder`
//!   (`< 0x2100`: `Segoe UI + tnum`, `>= 0x2100`: `Microsoft YaHei UI`,
//!   `subhead_latin`: `Segoe UI` SemiBold `600`, `mono`: `Cascadia Mono -> Consolas -> Microsoft YaHei UI`).
//! - Bounded O(1) LRU `IDWriteTextLayout` cache (cap `512`) keyed by `(text, role, font_dip, max_w_q, max_h_q, dpi_q)`.
//! - Opaque DIB path: batched tight-rect `IDWriteBitmapRenderTarget::DrawGlyphRun` (ClearType).
//! - Layered transparent overlay path: `IDWriteGlyphRunAnalysis::CreateAlphaTexture` (Grayscale premul alpha).

use std::cell::RefCell;
use std::collections::HashMap;
use std::ffi::c_void;
use std::ptr;

use super::dib::DibSurface;
use super::dwrite_com::{
    ComPtr, CreateBitmapRenderTargetFn, DWRITE_FACTORY_TYPE_SHARED, IID_IDWRITE_FACTORY,
    IID_IDWRITE_FACTORY2,
};
pub(super) use super::dwrite_grayscale::GrayscaleCtx;
use super::dwrite_grayscale::GRAYSCALE_RENDERER_VTBL;
use super::dwrite_renderer::{
    build_mono_fallback, build_ui_fallback, create_rendering_params, create_tnum_typography,
    get_gdi_interop, ClearTypeCtx, TextRendererObj, CLEARTYPE_RENDERER_VTBL,
};
use super::dynload::{dwrite_lib, gdi32, Hdc, Hresult};
use super::rgb_to_colorref;

#[cfg(test)]
pub(super) use super::dwrite_cache::LayoutCacheKey;
#[cfg(test)]
pub(super) use super::dwrite_com::{quantize_dpi, quantize_layout_dim};
pub(crate) use super::dwrite_com::{TextDrawItem, TextRole};

const SRCCOPY: u32 = 0x00CC_0020;
pub(super) const MAX_LAYOUT_CACHE_ENTRIES: usize = 512;

#[cfg(test)]
pub use super::dwrite_renderer::latin_tnum_ranges;

#[cfg(all(test, feature = "ui-snapshot"))]
thread_local! {
    static TEST_TEXT_CAPTURE: RefCell<Option<Vec<String>>> = const { RefCell::new(None) };
}

#[cfg(all(test, feature = "ui-snapshot"))]
pub(crate) fn begin_test_text_capture() {
    TEST_TEXT_CAPTURE.with(|c| {
        *c.borrow_mut() = Some(Vec::new());
    });
}

#[cfg(all(test, feature = "ui-snapshot"))]
pub(crate) fn take_test_text_capture() -> Vec<String> {
    TEST_TEXT_CAPTURE
        .with(|c| c.borrow_mut().take())
        .unwrap_or_default()
}

#[cfg(all(test, feature = "ui-snapshot"))]
fn record_test_text(text: &str) {
    if !text.is_empty() {
        TEST_TEXT_CAPTURE.with(|c| {
            if let Some(buf) = c.borrow_mut().as_mut() {
                buf.push(text.to_string());
            }
        });
    }
}

/// Shared DirectWrite renderer (zero `d2d1`/`d3d11`/`dxgi` dependency).
pub struct DWriteEngine {
    pub(super) factory: ComPtr,
    rendering_params: ComPtr,
    gdi_interop: ComPtr,
    pub(super) typography_tnum: ComPtr,
    pub(super) fallback_ui: Option<ComPtr>,
    pub(super) fallback_mono: Option<ComPtr>,
    pub(super) format_cache: RefCell<HashMap<(TextRole, u32, bool), ComPtr>>,
    pub(super) layout_cache: RefCell<super::dwrite_cache::LayoutLruCache>,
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
            layout_cache: RefCell::new(super::dwrite_cache::LayoutLruCache::new(
                MAX_LAYOUT_CACHE_ENTRIES,
            )),
            bitmap_rt: RefCell::new(None),
            alpha_scratch: RefCell::new(Vec::with_capacity(4096)),
        })
    }

    pub(super) fn clone_com(ptr_wrap: &ComPtr) -> Option<ComPtr> {
        // SAFETY: `IUnknown::AddRef` is slot 1 on every COM interface.
        unsafe {
            let add_ref: unsafe extern "system" fn(*mut c_void) -> u32 = ptr_wrap.method(1);
            add_ref(ptr_wrap.as_ptr());
            ComPtr::from_raw(ptr_wrap.as_ptr())
        }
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
        self.draw_text_cleartype_batch_mapped_dpi(dib, items, |i| *i, pixels_per_dip, f32::INFINITY)
    }

    /// Zero-allocation ClearType batch draw with an optional viewport bottom clip (in DIPs).
    pub(crate) fn draw_text_cleartype_batch_mapped_dpi<T>(
        &self,
        dib: &mut DibSurface,
        items: &[T],
        map: impl Fn(&T) -> TextDrawItem<'_>,
        pixels_per_dip: f32,
        clip_bot_dp: f32,
    ) -> Result<(), String> {
        if items.is_empty() {
            return Ok(());
        }
        #[cfg(all(test, feature = "ui-snapshot"))]
        for raw in items {
            record_test_text(map(raw).text);
        }
        let ppd = pixels_per_dip.max(0.5);
        let gdi = gdi32().ok_or_else(|| "gdi32 unavailable".to_string())?;
        let (dw, dh) = (dib.width() as i32, dib.height() as i32);
        let max_y_clip = if clip_bot_dp.is_finite() {
            ((clip_bot_dp * ppd).ceil() as i32).min(dh)
        } else {
            dh
        };
        let (mut _min_x, mut min_y, mut _max_x, mut max_y) = (dw, dh, 0i32, 0i32);
        for raw in items {
            let item = map(raw);
            if item.text.is_empty() {
                continue;
            }
            _min_x = _min_x.min(((item.x * ppd).floor() as i32).max(0));
            min_y = min_y.min(((item.y * ppd).floor() as i32).max(0));
            _max_x = _max_x.max((((item.x + item.max_w) * ppd).ceil() as i32).min(dw));
            max_y = max_y.max((((item.y + item.max_h) * ppd).ceil() as i32).min(max_y_clip));
        }
        if _max_x <= _min_x || max_y <= min_y {
            return Ok(());
        }
        // Batch tall windows into 64px horizontal bands with tight X bounds so `bitmap_rt` stays L2-resident.
        const BAND_H: i32 = 64;
        let mut band_y = min_y;
        while band_y < max_y {
            let cur_h = (max_y - band_y).min(BAND_H);
            let band_end = band_y + cur_h;
            let (mut bmin_x, mut bmax_x) = (dw, 0i32);
            for raw in items {
                let item = map(raw);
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
                for raw in items {
                    let item = map(raw);
                    if !item.text.is_empty()
                        && (item.y * ppd) < band_end as f32
                        && ((item.y + item.max_h) * ppd) > band_y as f32
                    {
                        self.draw_one_cleartype(
                            rt_dc,
                            (bbw, cur_h),
                            &item,
                            (ox, oy),
                            ppd,
                            clip_bot_dp,
                        );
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
        clip_bot_dp: f32,
    ) {
        let (bbw, cur_h) = band_size;
        let (ox, oy) = origin;
        let clip_l = (((item.x - ox) * ppd).floor() as i32).max(0);
        let clip_t = (((item.y - oy) * ppd).floor() as i32).max(0);
        let clip_r = (((item.x - ox + item.max_w.max(0.0)) * ppd).ceil() as i32).min(bbw);
        let item_bot_px = ((item.y - oy + item.max_h.max(0.0)) * ppd).ceil() as i32;
        let vp_bot_px = if clip_bot_dp.is_finite() {
            ((clip_bot_dp - oy) * ppd).ceil() as i32
        } else {
            cur_h
        };
        let clip_b = item_bot_px.min(vp_bot_px).min(cur_h);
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
            item.centered,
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

    // SAFETY: Queries DirectWrite; `font_dip` scaled by `pixels_per_dip`.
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
    #[inline]
    #[allow(clippy::too_many_arguments, dead_code)]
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
        self.draw_text_grayscale_aligned_dpi(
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
            pixels_per_dip,
            rgba,
            false,
        )
    }

    /// DPI-aware Grayscale premultiplied-alpha text rendering with native horizontal centering.
    #[inline(never)]
    #[allow(clippy::too_many_arguments)]
    pub fn draw_text_grayscale_aligned_dpi(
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
        centered: bool,
    ) -> Result<(), String> {
        if text.is_empty() || width == 0 || height == 0 {
            return Ok(());
        }
        #[cfg(all(test, feature = "ui-snapshot"))]
        record_test_text(text);
        let ppd = pixels_per_dip.max(0.5);
        let layout = self.create_layout(text, role, font_dip, max_w, max_h, ppd, centered)?;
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

/// Dynamic DirectWrite text box height in DIPs preventing Hero font clipping.
#[inline]
pub fn text_box_max_h_dp(font_dp: f32) -> f32 {
    (font_dp * 1.45).ceil().max(18.0)
}
