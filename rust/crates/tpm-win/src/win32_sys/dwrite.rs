//! Pure `dwrite.dll` text engine:
//! - Shared `IDWriteFactory` + custom `IDWriteFontFallbackBuilder`
//!   (`< 0x2100`: `Segoe UI + tnum`, `>= 0x2100`: `Microsoft YaHei UI`,
//!   `subhead_latin`: `Segoe UI Semibold`, `mono`: `Cascadia Mono -> Consolas -> Microsoft YaHei UI`).
//! - Cached `IDWriteTextFormat` instances keyed by `(TextRole, font_px.to_bits())`.
//! - Opaque DIB path: batched `IDWriteBitmapRenderTarget::DrawGlyphRun` (ClearType).
//! - Layered transparent overlay path: `IDWriteGlyphRunAnalysis::CreateAlphaTexture`
//!   (Grayscale premultiplied alpha) with a reusable scratch buffer.
//! - Returns `Err` if `DWriteCreateFactory` fails so callers fall back to `gdi_dib_gdi`.

use std::cell::RefCell;
use std::collections::HashMap;
use std::ffi::c_void;
use std::ptr;

use super::dib::DibSurface;
use super::dwrite_com::{
    ComPtr, CreateBitmapRenderTargetFn, DWriteFontFeature, DWriteTextRange,
    DWRITE_FACTORY_TYPE_SHARED, DWRITE_FONT_FEATURE_TAG_TABULAR_FIGURES,
    DWRITE_FONT_STRETCH_NORMAL, DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_WEIGHT_BOLD,
    DWRITE_FONT_WEIGHT_NORMAL, DWRITE_FONT_WEIGHT_SEMI_BOLD, DWRITE_WORD_WRAPPING_NO_WRAP,
    IID_IDWRITE_FACTORY, IID_IDWRITE_FACTORY2, IID_IDWRITE_TEXT_FORMAT1,
};
use super::dwrite_renderer::{
    build_mono_fallback, build_ui_fallback, ClearTypeCtx, GrayscaleCtx, TextRendererObj,
    CLEARTYPE_RENDERER_VTBL, GRAYSCALE_RENDERER_VTBL,
};
use super::dynload::{dwrite_lib, gdi32, Hdc, Hresult};
use super::{rgb_to_colorref, to_wide_nul};

const SRCCOPY: u32 = 0x00CC_0020;

/// Semantic text role matching `win32_ui_parity_spec.md` §2.2.
#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum TextRole {
    Body,
    BodyBold,
    SubheadLatin,
    Numeric,
    NumericBold,
    Mono,
}

/// One text draw call for batched ClearType rendering onto an opaque DIB.
#[derive(Clone, Copy)]
pub struct TextDrawItem<'a> {
    pub text: &'a str,
    pub x: f32,
    pub y: f32,
    pub max_w: f32,
    pub max_h: f32,
    pub role: TextRole,
    pub font_px: f32,
    pub rgb: (u8, u8, u8),
}

type LayoutCacheKey = (String, TextRole, u32);
const MAX_LAYOUT_CACHE_ENTRIES: usize = 128;

/// Shared DirectWrite renderer (zero `d2d1`/`d3d11`/`dxgi` dependency).
pub struct DWriteEngine {
    factory: ComPtr,
    rendering_params: ComPtr,
    gdi_interop: ComPtr,
    typography_tnum: ComPtr,
    fallback_ui: Option<ComPtr>,
    fallback_mono: Option<ComPtr>,
    format_cache: RefCell<HashMap<(TextRole, u32), ComPtr>>,
    layout_cache: RefCell<HashMap<LayoutCacheKey, ComPtr>>,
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
            bitmap_rt: RefCell::new(None),
            alpha_scratch: RefCell::new(Vec::with_capacity(4096)),
        })
    }

    fn get_or_create_format(&self, role: TextRole, font_px: f32) -> Result<(ComPtr, bool), String> {
        let size = font_px.max(6.0);
        let key = (role, size.to_bits());
        let (family, weight, use_tnum, use_mono) = match role {
            TextRole::Body => ("Segoe UI", DWRITE_FONT_WEIGHT_NORMAL, false, false),
            TextRole::BodyBold => ("Segoe UI", DWRITE_FONT_WEIGHT_BOLD, false, false),
            TextRole::SubheadLatin => (
                "Segoe UI Semibold",
                DWRITE_FONT_WEIGHT_SEMI_BOLD,
                false,
                false,
            ),
            TextRole::Numeric => ("Segoe UI", DWRITE_FONT_WEIGHT_NORMAL, true, false),
            TextRole::NumericBold => ("Segoe UI", DWRITE_FONT_WEIGHT_BOLD, true, false),
            TextRole::Mono => ("Cascadia Mono", DWRITE_FONT_WEIGHT_NORMAL, false, true),
        };
        if let Some(cached) = self.format_cache.borrow().get(&key) {
            // SAFETY: `AddRef` is slot 1 on every COM interface; returns an owned clone.
            unsafe {
                let add_ref: unsafe extern "system" fn(*mut c_void) -> u32 = cached.method(1);
                add_ref(cached.as_ptr());
                if let Some(cloned) = ComPtr::from_raw(cached.as_ptr()) {
                    return Ok((cloned, use_tnum));
                }
            }
        }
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
        // SAFETY: Slot 5 (`SetWordWrapping`) disables wrapping for crisp HUD layout.
        unsafe {
            let f: unsafe extern "system" fn(*mut c_void, u32) -> Hresult = fmt.method(5);
            let _ = f(fmt.as_ptr(), DWRITE_WORD_WRAPPING_NO_WRAP);
        }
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
        // SAFETY: `AddRef` gives the cache its own refcount alongside the returned `ComPtr`.
        unsafe {
            let add_ref: unsafe extern "system" fn(*mut c_void) -> u32 = fmt.method(1);
            add_ref(fmt.as_ptr());
            if let Some(cached) = ComPtr::from_raw(fmt.as_ptr()) {
                let mut cache = self.format_cache.borrow_mut();
                if cache.len() < 64 {
                    cache.insert(key, cached);
                }
            }
        }
        Ok((fmt, use_tnum))
    }

    fn create_layout(
        &self,
        text: &str,
        role: TextRole,
        font_px: f32,
        max_w: f32,
        max_h: f32,
    ) -> Result<ComPtr, String> {
        let clamped_w = max_w.max(1.0);
        let key = (text.to_string(), role, font_px.max(6.0).to_bits());
        if let Some(cached) = self.layout_cache.borrow().get(&key) {
            // SAFETY: `AddRef` is slot 1 on every COM interface; returns an owned clone.
            unsafe {
                let add_ref: unsafe extern "system" fn(*mut c_void) -> u32 = cached.method(1);
                add_ref(cached.as_ptr());
                if let Some(cloned) = ComPtr::from_raw(cached.as_ptr()) {
                    return Ok(cloned);
                }
            }
        }
        let (fmt, use_tnum) = self.get_or_create_format(role, font_px)?;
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
                max_h.max(1.0),
                &mut raw_layout,
            )
        };
        if hr_lay < 0 {
            return Err("CreateTextLayout failed".to_string());
        }
        // SAFETY: Transfers ownership of `raw_layout`.
        let layout = unsafe { ComPtr::from_raw(raw_layout) }
            .ok_or_else(|| "CreateTextLayout returned null".to_string())?;

        if use_tnum && !utf16.is_empty() {
            let range = DWriteTextRange {
                start_position: 0,
                length: utf16.len() as u32,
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
        let mut cache = self.layout_cache.borrow_mut();
        if cache.len() < MAX_LAYOUT_CACHE_ENTRIES {
            // SAFETY: `AddRef` gives the cache its own refcount alongside the returned `ComPtr`.
            unsafe {
                let add_ref: unsafe extern "system" fn(*mut c_void) -> u32 = layout.method(1);
                add_ref(layout.as_ptr());
                if let Some(cached) = ComPtr::from_raw(layout.as_ptr()) {
                    cache.insert(key, cached);
                }
            }
        }
        Ok(layout)
    }

    fn ensure_bitmap_rt(&self, src_hdc: Hdc, width: u32, height: u32) -> Result<Hdc, String> {
        let mut slot = self.bitmap_rt.borrow_mut();
        let need_new = slot
            .as_ref()
            .is_none_or(|(_, w, h)| *w < width || *h < height);
        if need_new {
            let (tw, th) = (width.max(420), height.max(600));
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
    pub fn draw_text_cleartype_batch(
        &self,
        dib: &mut DibSurface,
        items: &[TextDrawItem<'_>],
    ) -> Result<(), String> {
        if items.is_empty() {
            return Ok(());
        }
        let gdi = gdi32().ok_or_else(|| "gdi32 unavailable".to_string())?;
        let (dw, dh) = (dib.width() as i32, dib.height() as i32);
        let (mut min_x, mut min_y) = (dw, dh);
        let (mut max_x, mut max_y) = (0i32, 0i32);
        for item in items {
            if item.text.is_empty() {
                continue;
            }
            min_x = min_x.min((item.x.floor() as i32).max(0));
            min_y = min_y.min((item.y.floor() as i32).max(0));
            max_x = max_x.max(((item.x + item.max_w).ceil() as i32).min(dw));
            max_y = max_y.max(((item.y + item.max_h).ceil() as i32).min(dh));
        }
        if max_x <= min_x || max_y <= min_y {
            return Ok(());
        }
        let (bw, bh) = (max_x - min_x, max_y - min_y);
        let rt_dc = self.ensure_bitmap_rt(dib.hdc(), bw as u32, bh as u32)?;
        // SAFETY: Single tight-rect background copy covering all text items.
        unsafe {
            (gdi.bit_blt)(rt_dc, 0, 0, bw, bh, dib.hdc(), min_x, min_y, SRCCOPY);
        }
        let rt_ptr = self
            .bitmap_rt
            .borrow()
            .as_ref()
            .map_or(ptr::null_mut(), |(rt, _, _)| rt.as_ptr());

        for item in items {
            if item.text.is_empty() {
                continue;
            }
            let Ok(layout) =
                self.create_layout(item.text, item.role, item.font_px, item.max_w, item.max_h)
            else {
                continue;
            };
            let mut ctx = ClearTypeCtx {
                rt_ptr,
                rendering_params: self.rendering_params.as_ptr(),
                colorref: rgb_to_colorref(item.rgb),
            };
            let mut renderer = TextRendererObj {
                vtbl: &CLEARTYPE_RENDERER_VTBL,
                ctx: (&mut ctx as *mut ClearTypeCtx).cast::<c_void>(),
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
                    item.x - min_x as f32,
                    item.y - min_y as f32,
                );
            }
        }
        // SAFETY: Single tight-rect blit back into `dib` (opaque HWND ignores alpha byte).
        unsafe {
            (gdi.bit_blt)(dib.hdc(), min_x, min_y, bw, bh, rt_dc, 0, 0, SRCCOPY);
        }
        Ok(())
    }

    /// Draw Grayscale premultiplied-alpha text into a `tiny-skia` RGBA buffer via
    /// `IDWriteGlyphRunAnalysis::CreateAlphaTexture` (for `UpdateLayeredWindow` overlays).
    #[allow(clippy::too_many_arguments)]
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
        font_px: f32,
        rgba: (u8, u8, u8, u8),
    ) -> Result<(), String> {
        if text.is_empty() || width == 0 || height == 0 {
            return Ok(());
        }
        let layout = self.create_layout(text, role, font_px, max_w, max_h)?;
        let mut scratch = self.alpha_scratch.borrow_mut();
        let mut ctx = GrayscaleCtx {
            factory_ptr: self.factory.as_ptr(),
            pixels_rgba,
            alpha_scratch: &mut scratch,
            width,
            height,
            color: rgba,
        };
        let mut renderer = TextRendererObj {
            vtbl: &GRAYSCALE_RENDERER_VTBL,
            ctx: (&mut ctx as *mut GrayscaleCtx<'_>).cast::<c_void>(),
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

fn create_rendering_params(factory: &ComPtr) -> Result<ComPtr, String> {
    let mut raw: *mut c_void = ptr::null_mut();
    // SAFETY: Slot 10 matches `IDWriteFactory::CreateRenderingParams`.
    let hr = unsafe {
        let f: unsafe extern "system" fn(*mut c_void, *mut *mut c_void) -> Hresult =
            factory.method(10);
        f(factory.as_ptr(), &mut raw)
    };
    // SAFETY: Transfers ownership on success.
    (hr >= 0)
        .then(|| unsafe { ComPtr::from_raw(raw) })
        .flatten()
        .ok_or_else(|| "CreateRenderingParams failed".to_string())
}

fn get_gdi_interop(factory: &ComPtr) -> Result<ComPtr, String> {
    let mut raw: *mut c_void = ptr::null_mut();
    // SAFETY: Slot 17 matches `IDWriteFactory::GetGdiInterop`.
    let hr = unsafe {
        let f: unsafe extern "system" fn(*mut c_void, *mut *mut c_void) -> Hresult =
            factory.method(17);
        f(factory.as_ptr(), &mut raw)
    };
    // SAFETY: Transfers ownership on success.
    (hr >= 0)
        .then(|| unsafe { ComPtr::from_raw(raw) })
        .flatten()
        .ok_or_else(|| "GetGdiInterop failed".to_string())
}

fn create_tnum_typography(factory: &ComPtr) -> Result<ComPtr, String> {
    let mut raw: *mut c_void = ptr::null_mut();
    // SAFETY: Slot 16 matches `IDWriteFactory::CreateTypography`.
    let hr = unsafe {
        let f: unsafe extern "system" fn(*mut c_void, *mut *mut c_void) -> Hresult =
            factory.method(16);
        f(factory.as_ptr(), &mut raw)
    };
    // SAFETY: Transfers ownership on success.
    let typo = (hr >= 0)
        .then(|| unsafe { ComPtr::from_raw(raw) })
        .flatten()
        .ok_or_else(|| "CreateTypography failed".to_string())?;
    let tnum = DWriteFontFeature {
        name_tag: DWRITE_FONT_FEATURE_TAG_TABULAR_FIGURES,
        parameter: 1,
    };
    // SAFETY: Slot 3 matches `IDWriteTypography::AddFontFeature`.
    unsafe {
        let f: unsafe extern "system" fn(*mut c_void, DWriteFontFeature) -> Hresult =
            typo.method(3);
        let _ = f(typo.as_ptr(), tnum);
    }
    Ok(typo)
}
