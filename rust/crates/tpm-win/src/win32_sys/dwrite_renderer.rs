//! DirectWrite font fallback builder helpers and minimal COM `IDWriteTextRenderer`
//! callbacks for ClearType (opaque DIB) and Grayscale premultiplied-alpha (layered overlay).

use std::ffi::c_void;
use std::ptr;

use super::dwrite_com::{
    ComPtr, CreateAlphaTextureFn, CreateGlyphRunAnalysisFn, DWriteFontFeature, DWriteMatrix,
    DWriteUnicodeRange, DrawGlyphRunBitmapFn, DrawInlineObjectFn, GetAlphaTextureBoundsFn,
    TextRendererVtbl, DWRITE_FONT_FEATURE_TAG_TABULAR_FIGURES, DWRITE_MEASURING_MODE_NATURAL,
    DWRITE_RENDERING_MODE_NATURAL, DWRITE_TEXTURE_CLEARTYPE_3X1,
};
use super::dynload::{Guid, Hresult, Rect};
use super::to_wide_nul;

pub(crate) fn build_ui_fallback(factory2: &ComPtr) -> Option<ComPtr> {
    let builder = create_fallback_builder(factory2)?;
    let latin_range = [DWriteUnicodeRange {
        first: 0x0000,
        last: 0x20FF,
    }];
    let latin_name = to_wide_nul("Segoe UI");
    add_fallback_mapping(
        &builder,
        &latin_range,
        &[latin_name.as_ptr()],
        Some("en-US"),
    );

    let cjk_range = [DWriteUnicodeRange {
        first: 0x2100,
        last: 0x10_FFFF,
    }];
    let cjk_name = to_wide_nul("Microsoft YaHei UI");
    let sym_name = to_wide_nul("Segoe UI Symbol");
    let emoji_name = to_wide_nul("Segoe UI Emoji");
    let fluent_name = to_wide_nul("Segoe Fluent Icons");
    let mdl2_name = to_wide_nul("Segoe MDL2 Assets");
    add_fallback_mapping(
        &builder,
        &cjk_range,
        &[
            cjk_name.as_ptr(),
            sym_name.as_ptr(),
            emoji_name.as_ptr(),
            fluent_name.as_ptr(),
            mdl2_name.as_ptr(),
        ],
        Some("zh-CN"),
    );

    if let Some(sys_fb) = get_system_font_fallback(factory2) {
        append_fallback_mappings(&builder, &sys_fb);
    }
    finalize_fallback(&builder)
}

pub(crate) fn build_mono_fallback(factory2: &ComPtr) -> Option<ComPtr> {
    let builder = create_fallback_builder(factory2)?;
    let all_range = [DWriteUnicodeRange {
        first: 0x0000,
        last: 0x10_FFFF,
    }];
    let f1 = to_wide_nul("Cascadia Mono");
    let f2 = to_wide_nul("Consolas");
    let f3 = to_wide_nul("Microsoft YaHei UI");
    let f4 = to_wide_nul("Segoe UI Symbol");
    let f5 = to_wide_nul("Segoe UI Emoji");
    add_fallback_mapping(
        &builder,
        &all_range,
        &[
            f1.as_ptr(),
            f2.as_ptr(),
            f3.as_ptr(),
            f4.as_ptr(),
            f5.as_ptr(),
        ],
        None,
    );
    finalize_fallback(&builder)
}

fn create_fallback_builder(factory2: &ComPtr) -> Option<ComPtr> {
    let mut raw: *mut c_void = ptr::null_mut();
    // `CreateFontFallbackBuilder` is slot 27 on IDWriteFactory2.
    // SAFETY: Matches `IDWriteFactory2::CreateFontFallbackBuilder`.
    let hr = unsafe {
        let f: unsafe extern "system" fn(*mut c_void, *mut *mut c_void) -> Hresult =
            factory2.method(27);
        f(factory2.as_ptr(), &mut raw)
    };
    if hr < 0 {
        None
    } else {
        // SAFETY: Transfers ownership on success.
        unsafe { ComPtr::from_raw(raw) }
    }
}

fn add_fallback_mapping(
    builder: &ComPtr,
    ranges: &[DWriteUnicodeRange],
    families: &[*const u16],
    locale: Option<&str>,
) {
    let loc_w = locale.map(to_wide_nul);
    let loc_ptr = loc_w.as_ref().map_or(ptr::null(), |v| v.as_ptr());
    // `AddMapping` is slot 3 on IDWriteFontFallbackBuilder.
    // SAFETY: All slice and string pointers live across the synchronous call.
    let hr = unsafe {
        let f: unsafe extern "system" fn(
            *mut c_void,
            *const DWriteUnicodeRange,
            u32,
            *const *const u16,
            u32,
            *mut c_void,
            *const u16,
            *const u16,
            f32,
        ) -> Hresult = builder.method(3);
        f(
            builder.as_ptr(),
            ranges.as_ptr(),
            ranges.len() as u32,
            families.as_ptr(),
            families.len() as u32,
            ptr::null_mut(),
            loc_ptr,
            ptr::null(),
            1.0,
        )
    };
    if hr < 0 {
        crate::logging::log_warn(
            "dwrite",
            &format!(
                "IDWriteFontFallbackBuilder::AddMapping failed: 0x{:08X}",
                hr as u32
            ),
        );
    }
}

fn get_system_font_fallback(factory2: &ComPtr) -> Option<ComPtr> {
    let mut raw: *mut c_void = ptr::null_mut();
    // `GetSystemFontFallback` is slot 26 on IDWriteFactory2 (per SDK dwrite_2.h).
    // SAFETY: Matches `IDWriteFactory2::GetSystemFontFallback`.
    let hr = unsafe {
        let f: unsafe extern "system" fn(*mut c_void, *mut *mut c_void) -> Hresult =
            factory2.method(26);
        f(factory2.as_ptr(), &mut raw)
    };
    if hr < 0 {
        None
    } else {
        // SAFETY: Transfers ownership on success.
        unsafe { ComPtr::from_raw(raw) }
    }
}

fn append_fallback_mappings(builder: &ComPtr, fallback: &ComPtr) {
    // `AddMappings` is slot 4 on IDWriteFontFallbackBuilder (per SDK dwrite_2.h).
    // SAFETY: `fallback` is a valid `IDWriteFontFallback` alive for the call.
    let hr = unsafe {
        let f: unsafe extern "system" fn(*mut c_void, *mut c_void) -> Hresult = builder.method(4);
        f(builder.as_ptr(), fallback.as_ptr())
    };
    if hr < 0 {
        crate::logging::log_warn(
            "dwrite",
            &format!(
                "IDWriteFontFallbackBuilder::AddMappings failed: 0x{:08X}",
                hr as u32
            ),
        );
    }
}

fn finalize_fallback(builder: &ComPtr) -> Option<ComPtr> {
    let mut raw: *mut c_void = ptr::null_mut();
    // `CreateFontFallback` is slot 5 on IDWriteFontFallbackBuilder.
    // SAFETY: Matches `IDWriteFontFallbackBuilder::CreateFontFallback`.
    let hr = unsafe {
        let f: unsafe extern "system" fn(*mut c_void, *mut *mut c_void) -> Hresult =
            builder.method(5);
        f(builder.as_ptr(), &mut raw)
    };
    if hr < 0 {
        None
    } else {
        // SAFETY: Transfers ownership on success.
        unsafe { ComPtr::from_raw(raw) }
    }
}

#[repr(C)]
pub(crate) struct TextRendererObj {
    pub(crate) vtbl: *const TextRendererVtbl,
    pub(crate) ctx: *mut c_void,
    pub(crate) pixels_per_dip: f32,
    pub(crate) in_inline: u8,
}

pub(crate) struct ClearTypeCtx {
    pub(crate) rt_ptr: *mut c_void,
    pub(crate) rendering_params: *mut c_void,
    pub(crate) colorref: u32,
}

pub(crate) struct GrayscaleCtx<'a> {
    pub(crate) factory_ptr: *mut c_void,
    pub(crate) pixels_rgba: &'a mut [u8],
    pub(crate) alpha_scratch: &'a mut Vec<u8>,
    pub(crate) width: u32,
    pub(crate) height: u32,
    pub(crate) pixels_per_dip: f32,
    pub(crate) color: (u8, u8, u8, u8),
    pub(crate) clip_x_min: i32,
    pub(crate) clip_x_max: i32,
    pub(crate) clip_y_min: i32,
    pub(crate) clip_y_max: i32,
}

unsafe extern "system" fn tr_qi(
    _this: *mut c_void,
    _iid: *const Guid,
    out: *mut *mut c_void,
) -> Hresult {
    if !out.is_null() {
        // SAFETY: Output pointer checked non-null.
        unsafe { *out = ptr::null_mut() };
    }
    -2147467262 // E_NOINTERFACE
}
unsafe extern "system" fn tr_ref(_this: *mut c_void) -> u32 {
    1
}
unsafe extern "system" fn tr_snap_disabled(
    _this: *mut c_void,
    _ctx: *mut c_void,
    out: *mut i32,
) -> Hresult {
    if !out.is_null() {
        // SAFETY: Output pointer checked non-null.
        unsafe { *out = 0 };
    }
    0
}
unsafe extern "system" fn tr_transform(
    _this: *mut c_void,
    _ctx: *mut c_void,
    out: *mut DWriteMatrix,
) -> Hresult {
    if !out.is_null() {
        // SAFETY: Output pointer checked non-null.
        unsafe { *out = DWriteMatrix::IDENTITY };
    }
    0
}
unsafe extern "system" fn tr_ppd(this: *mut c_void, _ctx: *mut c_void, out: *mut f32) -> Hresult {
    if !out.is_null() {
        let ppd = if this.is_null() {
            1.0
        } else {
            // SAFETY: `this` is a live `TextRendererObj` during `IDWriteTextLayout::Draw`.
            unsafe { (*this.cast::<TextRendererObj>()).pixels_per_dip.max(0.5) }
        };
        // SAFETY: Output pointer checked non-null.
        unsafe { *out = ppd };
    }
    0
}
unsafe extern "system" fn tr_noop_deco(
    _this: *mut c_void,
    _ctx: *mut c_void,
    _ox: f32,
    _oy: f32,
    _d: *const c_void,
    _eff: *mut c_void,
) -> Hresult {
    0
}
unsafe extern "system" fn tr_draw_inline_object(
    this: *mut c_void,
    client_ctx: *mut c_void,
    origin_x: f32,
    origin_y: f32,
    inline_obj: *mut c_void,
    is_sideways: i32,
    is_rtl: i32,
    effect: *mut c_void,
) -> Hresult {
    if this.is_null() || inline_obj.is_null() {
        return 0;
    }
    // SAFETY: Uses direct raw-pointer field reads/writes (no live `&mut TextRendererObj`
    // reference held across the re-entrant COM call), preventing aliasing UB under
    // Stacked/Tree Borrows when `inline_obj->Draw` calls back into `this` via
    // `DrawGlyphRun`. `this` stays live on the caller's stack for the entire synchronous
    // `IDWriteTextLayout::Draw` call, and `inline_obj` is borrowed from DirectWrite
    // (must NOT be Released). Slot 3 matches `IDWriteInlineObject::Draw`.
    unsafe {
        let ptr = this.cast::<TextRendererObj>();
        let in_inline_ptr = std::ptr::addr_of_mut!((*ptr).in_inline);
        if *in_inline_ptr != 0 {
            return 0;
        }
        *in_inline_ptr = 1;
        #[cfg(test)]
        super::dwrite_com::INLINE_DRAW_HITS.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let vtbl = *(inline_obj.cast::<*const *const c_void>());
        let draw_fn: DrawInlineObjectFn = std::mem::transmute_copy(&*vtbl.add(3));
        let hr = draw_fn(
            inline_obj,
            client_ctx,
            this,
            origin_x,
            origin_y,
            is_sideways,
            is_rtl,
            effect,
        );
        *in_inline_ptr = 0;
        hr
    }
}

unsafe extern "system" fn tr_draw_glyph_cleartype(
    this: *mut c_void,
    _client_ctx: *mut c_void,
    baseline_x: f32,
    baseline_y: f32,
    measuring_mode: u32,
    glyph_run: *const c_void,
    _desc: *const c_void,
    _effect: *mut c_void,
) -> Hresult {
    // SAFETY: `this` is a live `TextRendererObj` pointing to `ClearTypeCtx` during `Draw`.
    unsafe {
        let obj = &*this.cast::<TextRendererObj>();
        let ctx = &*obj.ctx.cast::<ClearTypeCtx>();
        if ctx.rt_ptr.is_null() || glyph_run.is_null() {
            return 0;
        }
        let vtbl = *(ctx.rt_ptr.cast::<*const *const c_void>());
        let draw_fn: DrawGlyphRunBitmapFn = std::mem::transmute_copy(&*vtbl.add(3));
        let mut dirty = Rect::default();
        draw_fn(
            ctx.rt_ptr,
            baseline_x,
            baseline_y,
            measuring_mode,
            glyph_run,
            ctx.rendering_params,
            ctx.colorref,
            &mut dirty,
        )
    }
}

unsafe extern "system" fn tr_draw_glyph_grayscale(
    this: *mut c_void,
    _client_ctx: *mut c_void,
    baseline_x: f32,
    baseline_y: f32,
    _measuring_mode: u32,
    glyph_run: *const c_void,
    _desc: *const c_void,
    _effect: *mut c_void,
) -> Hresult {
    // SAFETY: `this` is a live `TextRendererObj` pointing to `GrayscaleCtx` during `Draw`.
    unsafe {
        let obj = &*this.cast::<TextRendererObj>();
        let ctx = &mut *obj.ctx.cast::<GrayscaleCtx<'_>>();
        if ctx.factory_ptr.is_null() || glyph_run.is_null() {
            return 0;
        }
        let f_vtbl = *(ctx.factory_ptr.cast::<*const *const c_void>());
        let create_analysis: CreateGlyphRunAnalysisFn = std::mem::transmute_copy(&*f_vtbl.add(23));
        let mut raw_analysis: *mut c_void = ptr::null_mut();
        let hr = create_analysis(
            ctx.factory_ptr,
            glyph_run,
            ctx.pixels_per_dip.max(0.5),
            ptr::null(),
            DWRITE_RENDERING_MODE_NATURAL,
            DWRITE_MEASURING_MODE_NATURAL,
            baseline_x,
            baseline_y,
            &mut raw_analysis,
        );
        if hr < 0 || raw_analysis.is_null() {
            return hr;
        }
        let Some(analysis) = ComPtr::from_raw(raw_analysis) else {
            return 0;
        };
        let mut bounds = Rect::default();
        let get_bounds: GetAlphaTextureBoundsFn = analysis.method(3);
        if get_bounds(analysis.as_ptr(), DWRITE_TEXTURE_CLEARTYPE_3X1, &mut bounds) < 0 {
            return 0;
        }
        let (tw, th) = (bounds.right - bounds.left, bounds.bottom - bounds.top);
        if tw <= 0 || th <= 0 {
            return 0;
        }
        let buf_len = (tw as usize).saturating_mul(th as usize).saturating_mul(3);
        ctx.alpha_scratch.resize(buf_len, 0);
        let create_tex: CreateAlphaTextureFn = analysis.method(4);
        if create_tex(
            analysis.as_ptr(),
            DWRITE_TEXTURE_CLEARTYPE_3X1,
            &bounds,
            ctx.alpha_scratch.as_mut_ptr(),
            buf_len as u32,
        ) < 0
        {
            return 0;
        }
        blend_grayscale_premul(
            ctx.pixels_rgba,
            ctx.width,
            ctx.height,
            ctx.color,
            bounds,
            tw as usize,
            th as usize,
            ctx.alpha_scratch,
            (
                ctx.clip_x_min,
                ctx.clip_x_max,
                ctx.clip_y_min,
                ctx.clip_y_max,
            ),
        );
        0
    }
}

#[allow(clippy::too_many_arguments)]
fn blend_grayscale_premul(
    pixels_rgba: &mut [u8],
    width: u32,
    height: u32,
    color: (u8, u8, u8, u8),
    bounds: Rect,
    tw: usize,
    th: usize,
    alpha_rgb: &[u8],
    clip: (i32, i32, i32, i32),
) {
    let (cr, cg, cb, ca) = color;
    let src_a_norm = ca as f32 / 255.0;
    let (w, h) = (width as i32, height as i32);
    let x_min = clip.0.max(0);
    let x_max = clip.1.min(w);
    let y_min = clip.2.max(0);
    let y_max = clip.3.min(h);
    for ry in 0..th {
        let dy = bounds.top + ry as i32;
        if dy < y_min || dy >= y_max {
            continue;
        }
        for rx in 0..tw {
            let dx = bounds.left + rx as i32;
            if dx < x_min || dx >= x_max {
                continue;
            }
            let ti = (ry * tw + rx) * 3;
            let cov =
                (alpha_rgb[ti] as u32 + alpha_rgb[ti + 1] as u32 + alpha_rgb[ti + 2] as u32 + 1)
                    / 3;
            if cov == 0 {
                continue;
            }
            let sa = (cov as f32 / 255.0) * src_a_norm;
            let inv = 1.0 - sa;
            let di = ((dy as usize) * (width as usize) + (dx as usize)) * 4;
            let dst = &mut pixels_rgba[di..di + 4];
            dst[0] = (cr as f32 * sa + dst[0] as f32 * inv)
                .round()
                .clamp(0.0, 255.0) as u8;
            dst[1] = (cg as f32 * sa + dst[1] as f32 * inv)
                .round()
                .clamp(0.0, 255.0) as u8;
            dst[2] = (cb as f32 * sa + dst[2] as f32 * inv)
                .round()
                .clamp(0.0, 255.0) as u8;
            dst[3] = (255.0 * sa + dst[3] as f32 * inv).round().clamp(0.0, 255.0) as u8;
        }
    }
}

pub(crate) static CLEARTYPE_RENDERER_VTBL: TextRendererVtbl = TextRendererVtbl {
    query_interface: tr_qi,
    add_ref: tr_ref,
    release: tr_ref,
    is_pixel_snapping_disabled: tr_snap_disabled,
    get_current_transform: tr_transform,
    get_pixels_per_dip: tr_ppd,
    draw_glyph_run: tr_draw_glyph_cleartype,
    draw_underline: tr_noop_deco,
    draw_strikethrough: tr_noop_deco,
    draw_inline_object: tr_draw_inline_object,
};

pub(crate) static GRAYSCALE_RENDERER_VTBL: TextRendererVtbl = TextRendererVtbl {
    query_interface: tr_qi,
    add_ref: tr_ref,
    release: tr_ref,
    is_pixel_snapping_disabled: tr_snap_disabled,
    get_current_transform: tr_transform,
    get_pixels_per_dip: tr_ppd,
    draw_glyph_run: tr_draw_glyph_grayscale,
    draw_underline: tr_noop_deco,
    draw_strikethrough: tr_noop_deco,
    draw_inline_object: tr_draw_inline_object,
};

pub(super) fn create_rendering_params(factory: &ComPtr) -> Result<ComPtr, String> {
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

pub(super) fn get_gdi_interop(factory: &ComPtr) -> Result<ComPtr, String> {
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

pub(super) fn create_tnum_typography(factory: &ComPtr) -> Result<ComPtr, String> {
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

/// Return contiguous UTF-16 `(start, length)` ranges for code points `< 0x2100`
/// (Latin, digits, punctuation, `·`, `…`) where UI spec v1.1 applies `tnum`.
pub fn latin_tnum_ranges(text: &str) -> Vec<(u32, u32)> {
    let mut ranges = Vec::new();
    let mut utf16_pos = 0u32;
    let mut run_start: Option<u32> = None;
    for ch in text.chars() {
        let len = ch.len_utf16() as u32;
        if (ch as u32) < 0x2100 {
            if run_start.is_none() {
                run_start = Some(utf16_pos);
            }
        } else if let Some(start) = run_start.take() {
            ranges.push((start, utf16_pos - start));
        }
        utf16_pos = utf16_pos.saturating_add(len);
    }
    if let Some(start) = run_start {
        ranges.push((start, utf16_pos - start));
    }
    ranges
}
