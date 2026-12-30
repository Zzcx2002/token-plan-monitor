//! Minimal `#[repr(C)]` COM ABI definitions for pure `dwrite.dll` (verified against
//! Windows SDK 10.0.26100.0 `dwrite.h` and `dwrite_2.h`).

use std::ffi::c_void;

use super::dynload::{Guid, Hdc, Hresult, Rect};

pub const DWRITE_FACTORY_TYPE_SHARED: u32 = 0;
pub const DWRITE_FONT_WEIGHT_NORMAL: u32 = 400;
pub const DWRITE_FONT_WEIGHT_MEDIUM: u32 = 500;
pub const DWRITE_FONT_WEIGHT_SEMI_BOLD: u32 = 600;
pub const DWRITE_FONT_WEIGHT_BOLD: u32 = 700;
pub const DWRITE_FONT_STYLE_NORMAL: u32 = 0;
pub const DWRITE_FONT_STRETCH_NORMAL: u32 = 5;
pub const DWRITE_WORD_WRAPPING_NO_WRAP: u32 = 1;
pub const DWRITE_TEXT_ALIGNMENT_CENTER: u32 = 2;
pub const DWRITE_MEASURING_MODE_NATURAL: u32 = 0;
pub const DWRITE_RENDERING_MODE_NATURAL: u32 = 4;
pub const DWRITE_TEXTURE_CLEARTYPE_3X1: u32 = 1;

/// OpenType `tnum` (tabular figures) tag (`DWRITE_MAKE_OPENTYPE_TAG('t','n','u','m')`).
pub const DWRITE_FONT_FEATURE_TAG_TABULAR_FIGURES: u32 = u32::from_le_bytes(*b"tnum");

pub const IID_IDWRITE_FACTORY: Guid = Guid {
    data1: 0xB859_EE5A,
    data2: 0xD838,
    data3: 0x4B5B,
    data4: [0xA2, 0xE8, 0x1A, 0xDC, 0x7D, 0x93, 0xDB, 0x48],
};

pub const IID_IDWRITE_FACTORY2: Guid = Guid {
    data1: 0x0439_FC60,
    data2: 0xCA44,
    data3: 0x4994,
    data4: [0x8D, 0xEE, 0x3A, 0x9A, 0xF7, 0xB7, 0x32, 0xEC],
};

pub const IID_IDWRITE_TEXT_FORMAT1: Guid = Guid {
    data1: 0x5F17_4B49,
    data2: 0x0D8B,
    data3: 0x4CFB,
    data4: [0x8B, 0xCA, 0xF1, 0xCC, 0xE9, 0xD0, 0x6C, 0x67],
};

/// `IDWriteTextLayout1` (`dwrite_1.h:1802`, `9064D822-80A7-465C-A986-DF65F78B8FEB`).
pub const IID_IDWRITE_TEXT_LAYOUT1: Guid = Guid {
    data1: 0x9064_D822,
    data2: 0x80A7,
    data3: 0x465C,
    data4: [0xA9, 0x86, 0xDF, 0x65, 0xF7, 0x8B, 0x8F, 0xEB],
};

#[repr(C)]
#[derive(Clone, Copy)]
pub struct DWriteUnicodeRange {
    pub first: u32,
    pub last: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct DWriteFontFeature {
    pub name_tag: u32,
    pub parameter: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct DWriteTextRange {
    pub start_position: u32,
    pub length: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct DWriteMatrix {
    pub m11: f32,
    pub m12: f32,
    pub m21: f32,
    pub m22: f32,
    pub dx: f32,
    pub dy: f32,
}

impl DWriteMatrix {
    pub const IDENTITY: Self = Self {
        m11: 1.0,
        m12: 0.0,
        m21: 0.0,
        m22: 1.0,
        dx: 0.0,
        dy: 0.0,
    };
}

/// Minimal RAII wrapper for a raw COM interface pointer.
pub struct ComPtr(*mut c_void);

impl ComPtr {
    /// Wrap a non-null owned COM pointer.
    ///
    /// # Safety
    /// Caller transfers one reference count owned by `self`.
    pub const unsafe fn from_raw(ptr: *mut c_void) -> Option<Self> {
        if ptr.is_null() {
            None
        } else {
            Some(Self(ptr))
        }
    }

    pub const fn as_ptr(&self) -> *mut c_void {
        self.0
    }

    /// Read a vtable entry at `index` and cast to `F`.
    ///
    /// # Safety
    /// `self.0` must point to a valid COM object whose vtable contains `index` with ABI `F`.
    pub unsafe fn method<F: Copy>(&self, index: usize) -> F {
        // SAFETY: Valid COM objects start with a pointer to their vtable array.
        unsafe {
            let vtbl = *(self.0.cast::<*const *const c_void>());
            let fn_ptr = *vtbl.add(index);
            std::mem::transmute_copy::<*const c_void, F>(&fn_ptr)
        }
    }

    pub fn query_interface(&self, iid: &Guid) -> Option<Self> {
        let mut out: *mut c_void = std::ptr::null_mut();
        // SAFETY: `IUnknown::QueryInterface` is slot 0 on every COM interface.
        let hr = unsafe {
            let qi: unsafe extern "system" fn(
                *mut c_void,
                *const Guid,
                *mut *mut c_void,
            ) -> Hresult = self.method(0);
            qi(self.0, iid, &mut out)
        };
        if hr < 0 || out.is_null() {
            None
        } else {
            // SAFETY: Successful `QueryInterface` transfers one owned refcount.
            unsafe { Self::from_raw(out) }
        }
    }
}

impl Drop for ComPtr {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: `IUnknown::Release` is slot 2; called once when `ComPtr` drops.
            unsafe {
                let release: unsafe extern "system" fn(*mut c_void) -> u32 = self.method(2);
                release(self.0);
            }
            self.0 = std::ptr::null_mut();
        }
    }
}

/// Exact vtable layout matching `IDWriteTextRenderer` (10 slots).
#[repr(C)]
pub struct TextRendererVtbl {
    pub query_interface:
        unsafe extern "system" fn(*mut c_void, *const Guid, *mut *mut c_void) -> Hresult,
    pub add_ref: unsafe extern "system" fn(*mut c_void) -> u32,
    pub release: unsafe extern "system" fn(*mut c_void) -> u32,
    pub is_pixel_snapping_disabled:
        unsafe extern "system" fn(*mut c_void, *mut c_void, *mut i32) -> Hresult,
    pub get_current_transform:
        unsafe extern "system" fn(*mut c_void, *mut c_void, *mut DWriteMatrix) -> Hresult,
    pub get_pixels_per_dip:
        unsafe extern "system" fn(*mut c_void, *mut c_void, *mut f32) -> Hresult,
    pub draw_glyph_run: unsafe extern "system" fn(
        *mut c_void,
        *mut c_void,
        f32,
        f32,
        u32,
        *const c_void,
        *const c_void,
        *mut c_void,
    ) -> Hresult,
    pub draw_underline: unsafe extern "system" fn(
        *mut c_void,
        *mut c_void,
        f32,
        f32,
        *const c_void,
        *mut c_void,
    ) -> Hresult,
    pub draw_strikethrough: unsafe extern "system" fn(
        *mut c_void,
        *mut c_void,
        f32,
        f32,
        *const c_void,
        *mut c_void,
    ) -> Hresult,
    pub draw_inline_object: unsafe extern "system" fn(
        *mut c_void,
        *mut c_void,
        f32,
        f32,
        *mut c_void,
        i32,
        i32,
        *mut c_void,
    ) -> Hresult,
}

pub type CreateBitmapRenderTargetFn =
    unsafe extern "system" fn(*mut c_void, Hdc, u32, u32, *mut *mut c_void) -> Hresult;
pub type DrawGlyphRunBitmapFn = unsafe extern "system" fn(
    *mut c_void,
    f32,
    f32,
    u32,
    *const c_void,
    *mut c_void,
    u32,
    *mut Rect,
) -> Hresult;
pub type CreateGlyphRunAnalysisFn = unsafe extern "system" fn(
    *mut c_void,
    *const c_void,
    f32,
    *const DWriteMatrix,
    u32,
    u32,
    f32,
    f32,
    *mut *mut c_void,
) -> Hresult;
pub type GetAlphaTextureBoundsFn =
    unsafe extern "system" fn(*mut c_void, u32, *mut Rect) -> Hresult;
pub type CreateAlphaTextureFn =
    unsafe extern "system" fn(*mut c_void, u32, *const Rect, *mut u8, u32) -> Hresult;
pub type DrawInlineObjectFn = unsafe extern "system" fn(
    *mut c_void,
    *mut c_void,
    *mut c_void,
    f32,
    f32,
    i32,
    i32,
    *mut c_void,
) -> Hresult;

#[repr(C)]
struct DWriteTrimming {
    granularity: u32,
    delimiter: u32,
    delimiter_count: u32,
}

const DWRITE_TRIMMING_GRANULARITY_CHARACTER: u32 = 1;

/// Enable native DirectWrite ellipsis trimming (`…`) on `fmt`.
///
/// `IDWriteTextFormat` vtable layout (Windows SDK `dwrite.h`):
/// - `0`: `IUnknown::QueryInterface`
/// - `1`: `IUnknown::AddRef`
/// - `2`: `IUnknown::Release`
/// - `3`: `IDWriteTextFormat::SetTextAlignment`
/// - `4`: `IDWriteTextFormat::SetParagraphAlignment`
/// - `5`: `IDWriteTextFormat::SetWordWrapping`
/// - `6`: `IDWriteTextFormat::SetReadingDirection`
/// - `7`: `IDWriteTextFormat::SetFlowDirection`
/// - `8`: `IDWriteTextFormat::SetIncrementalTabStop`
/// - `9`: `IDWriteTextFormat::SetTrimming`
pub(crate) fn apply_ellipsis_trimming(factory: &ComPtr, fmt: &ComPtr) {
    let mut raw_sign: *mut c_void = std::ptr::null_mut();
    // SAFETY: Slot 20 matches `IDWriteFactory::CreateEllipsisTrimmingSign`.
    let hr = unsafe {
        let f: unsafe extern "system" fn(*mut c_void, *mut c_void, *mut *mut c_void) -> Hresult =
            factory.method(20);
        f(factory.as_ptr(), fmt.as_ptr(), &mut raw_sign)
    };
    if hr < 0 || raw_sign.is_null() {
        crate::logging::log_warn(
            "dwrite",
            &format!("CreateEllipsisTrimmingSign failed: 0x{:08X}", hr as u32),
        );
        return;
    }
    // SAFETY: Transfers ownership of the COM trimming sign returned by DirectWrite.
    let Some(sign) = (unsafe { ComPtr::from_raw(raw_sign) }) else {
        return;
    };
    let trimming = DWriteTrimming {
        granularity: DWRITE_TRIMMING_GRANULARITY_CHARACTER,
        delimiter: 0,
        delimiter_count: 0,
    };
    // SAFETY: Slot 9 matches `IDWriteTextFormat::SetTrimming` (slots 0..=9 verified above;
    // slot 8 is `SetIncrementalTabStop`). `trimming` and `sign` remain alive for the call.
    let hr_trim = unsafe {
        let f: unsafe extern "system" fn(
            *mut c_void,
            *const DWriteTrimming,
            *mut c_void,
        ) -> Hresult = fmt.method(9);
        f(fmt.as_ptr(), &trimming, sign.as_ptr())
    };
    if hr_trim < 0 {
        crate::logging::log_warn(
            "dwrite",
            &format!(
                "IDWriteTextFormat::SetTrimming failed: 0x{:08X}",
                hr_trim as u32
            ),
        );
    }
}

pub(super) fn quantize_layout_dim(dim: f32) -> u32 {
    let clamped = dim.max(1.0);
    // 16-DIP quantization absorbs tiny drag increments while separating distinct widths.
    ((clamped / 16.0).ceil() as u32).saturating_mul(16)
}

pub(super) fn quantize_dpi(pixels_per_dip: f32) -> u32 {
    (pixels_per_dip.max(0.5) * 96.0).round() as u32
}

#[cfg(test)]
pub(super) static INLINE_DRAW_HITS: std::sync::atomic::AtomicUsize =
    std::sync::atomic::AtomicUsize::new(0);

/// RAII guard for paired `SaveDC` -> `IntersectClipRect` -> `RestoreDC` on a GDI memory DC.
pub(crate) struct GdiClipGuard {
    hdc: Hdc,
    saved: i32,
}

impl GdiClipGuard {
    /// Save `hdc` and intersect its clip region with `[left, right) x [top, bottom)`.
    /// Returns `None` if clipping failed or yielded an empty region (`NULLREGION`/`ERROR`).
    pub(crate) fn intersect(
        hdc: Hdc,
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    ) -> Option<Self> {
        let gdi = super::dynload::gdi32()?;
        if hdc.is_null() || right <= left || bottom <= top {
            return None;
        }
        // SAFETY: `hdc` is a valid GDI DC for the lifetime of this guard.
        let saved = unsafe { (gdi.save_dc)(hdc) };
        if saved == 0 {
            return None;
        }
        let guard = Self { hdc, saved };
        // SAFETY: `hdc` is valid and will be restored by `guard`'s `Drop`.
        let rgn = unsafe { (gdi.intersect_clip_rect)(hdc, left, top, right, bottom) };
        // `ERROR` = 0, `NULLREGION` = 1.
        if rgn == 0 || rgn == 1 {
            return None;
        }
        Some(guard)
    }
}

impl Drop for GdiClipGuard {
    fn drop(&mut self) {
        if self.saved != 0 && !self.hdc.is_null() {
            if let Some(gdi) = super::dynload::gdi32() {
                // SAFETY: Matches the exact `saved` token returned by `SaveDC` on `self.hdc`.
                unsafe {
                    let _ = (gdi.restore_dc)(self.hdc, self.saved);
                }
            }
        }
    }
}

/// Semantic text role matching `win32_ui_parity_spec.md` §2.2 & Wave R12A 5-step type scale.
#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum TextRole {
    Body,
    BodyMedium,
    BodyBold,
    TitleSemiBold,
    SubheadLatin,
    Numeric,
    NumericBold,
    MetricHero,
    MetricKpi,
    Mono,
}

/// Apply optical tracking via `IDWriteTextLayout1::SetCharacterSpacing` (slot 69, verified
/// against Windows SDK 10.0.26100.0 `dwrite.h` + `dwrite_1.h:1844`).
pub(super) fn apply_character_spacing(
    layout: &ComPtr,
    role: TextRole,
    font_dip: f32,
    utf16_len: u32,
) {
    let tracking_em = match role {
        TextRole::MetricHero => -0.022_f32,
        TextRole::MetricKpi => -0.015_f32,
        TextRole::TitleSemiBold => -0.008_f32,
        TextRole::BodyMedium if font_dip <= 11.5 => 0.012_f32,
        _ => 0.0,
    };
    if tracking_em == 0.0 || utf16_len == 0 {
        return;
    }
    let Some(layout1) = layout.query_interface(&IID_IDWRITE_TEXT_LAYOUT1) else {
        return;
    };
    let trailing = font_dip * tracking_em;
    let range = DWriteTextRange {
        start_position: 0,
        length: utf16_len,
    };
    // SAFETY: Verified vtable layout: `IUnknown(3) + IDWriteTextFormat(25) + IDWriteTextLayout(39)
    // + SetPairKerning(67) + GetPairKerning(68) + SetCharacterSpacing(69)`.
    unsafe {
        let f: unsafe extern "system" fn(*mut c_void, f32, f32, f32, DWriteTextRange) -> Hresult =
            layout1.method(69);
        let _ = f(layout1.as_ptr(), 0.0, trailing, 0.0, range);
    }
}

#[repr(C)]
#[derive(Default)]
struct DWriteTextMetrics {
    left: f32,
    top: f32,
    width: f32,
    width_including_trailing_whitespace: f32,
    height: f32,
    layout_width: f32,
    layout_height: f32,
    max_bidi_reordering_depth: u32,
    line_count: u32,
}

/// Read exact rendered text width in DIPs via `IDWriteTextLayout::GetMetrics` (slot 60).
pub(super) fn measure_layout_width(layout: &ComPtr) -> Option<f32> {
    let mut metrics = DWriteTextMetrics::default();
    // SAFETY: Verified against Windows SDK 10.0.26100.0 `dwrite.h`: `Draw` is slot 58,
    // `GetLineMetrics` is 59, and `GetMetrics` is 60 (`DWRITE_TEXT_METRICS` = 36 bytes).
    let hr = unsafe {
        let f: unsafe extern "system" fn(*mut c_void, *mut DWriteTextMetrics) -> Hresult =
            layout.method(60);
        f(layout.as_ptr(), &mut metrics)
    };
    if hr < 0 {
        crate::logging::log_warn(
            "dwrite",
            &format!("IDWriteTextLayout::GetMetrics failed: 0x{:08X}", hr as u32),
        );
        None
    } else {
        Some(metrics.width.max(0.0))
    }
}

const _: () = assert!(std::mem::size_of::<DWriteTextMetrics>() == 36);

/// One text draw call for batched ClearType rendering onto an opaque DIB (coordinates in DIPs).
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
    pub centered: bool,
}
