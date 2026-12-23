//! Minimal `#[repr(C)]` COM ABI definitions for pure `dwrite.dll` (verified against
//! Windows SDK 10.0.26100.0 `dwrite.h` and `dwrite_2.h`).

use std::ffi::c_void;

use super::dynload::{Guid, Hdc, Hresult, Rect};

pub const DWRITE_FACTORY_TYPE_SHARED: u32 = 0;
pub const DWRITE_FONT_WEIGHT_NORMAL: u32 = 400;
pub const DWRITE_FONT_WEIGHT_SEMI_BOLD: u32 = 600;
pub const DWRITE_FONT_WEIGHT_BOLD: u32 = 700;
pub const DWRITE_FONT_STYLE_NORMAL: u32 = 0;
pub const DWRITE_FONT_STRETCH_NORMAL: u32 = 5;
pub const DWRITE_WORD_WRAPPING_NO_WRAP: u32 = 1;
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
}
