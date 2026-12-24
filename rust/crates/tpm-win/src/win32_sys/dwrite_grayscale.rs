//! Grayscale premultiplied-alpha DirectWrite glyph renderer for layered overlays
//! (extracted from `dwrite_renderer.rs` to keep both files under 520 LOC).

use std::ffi::c_void;
use std::ptr;

use super::dwrite_com::{
    ComPtr, CreateAlphaTextureFn, CreateGlyphRunAnalysisFn, GetAlphaTextureBoundsFn,
    TextRendererVtbl, DWRITE_MEASURING_MODE_NATURAL, DWRITE_RENDERING_MODE_NATURAL,
    DWRITE_TEXTURE_CLEARTYPE_3X1,
};
use super::dwrite_renderer::{
    tr_draw_inline_object, tr_noop_deco, tr_ppd, tr_qi, tr_ref, tr_snap_disabled, tr_transform,
    TextRendererObj,
};
use super::dynload::{Hresult, Rect};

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

/// # Safety
/// `this` must be a valid `TextRendererObj` whose `ctx` points to a live `GrayscaleCtx`
/// for the synchronous duration of `IDWriteTextLayout::Draw`, and `glyph_run` (when non-null)
/// must be a valid DirectWrite `DWRITE_GLYPH_RUN`.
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
        let Ok(buf_len_u32) = u32::try_from(buf_len) else {
            return 0;
        };
        ctx.alpha_scratch.clear();
        ctx.alpha_scratch.resize(buf_len, 0);
        let create_tex: CreateAlphaTextureFn = analysis.method(4);
        if create_tex(
            analysis.as_ptr(),
            DWRITE_TEXTURE_CLEARTYPE_3X1,
            &bounds,
            ctx.alpha_scratch.as_mut_ptr(),
            buf_len_u32,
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
            // ClearType 3x1 offsets R/B horizontally by +-1/3px, causing adjacent CJK strokes
            // to smear together when averaged; sample the centered G channel for clean grayscale.
            let cov = u32::from(alpha_rgb[ti + 1]);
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
