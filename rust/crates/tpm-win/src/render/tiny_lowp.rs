#![forbid(unsafe_code)]

//! Shared pixel-exact (`tiny-skia-0.11.4` `lowp`) primitives and cache bounds
//! reused by `bento_heatmap_fast.rs` and `canvas_card_fast.rs` (`DC-5`).

use tiny_skia::Color;

/// Maximum cached rounded-rect dimension or card corner radius (px).
pub(crate) const TINY_LOWP_MAX_DIM: f32 = 128.0;
/// Maximum absolute coordinate or card extent for `lowp` fast paths (prevents `i32` overflow).
pub(crate) const TINY_LOWP_MAX_COORD: f32 = 65536.0;
/// Maximum target pixmap dimension allowed for cached fast paths.
pub(crate) const TINY_LOWP_MAX_PM_DIM: u32 = 8192;

/// Pre-converted solid color matching `tiny-skia-0.11.4` `lowp` `UniformColorCtx` & `memset2d_color`.
#[derive(Debug, Clone, Copy)]
pub(crate) struct TinySolid {
    pub(crate) r: u16,
    pub(crate) g: u16,
    pub(crate) b: u16,
    pub(crate) a: u16,
    pub(crate) opaque_rgba: Option<[u8; 4]>,
}

impl TinySolid {
    pub(crate) fn from_color(color: Color) -> Self {
        let pc = color.premultiply();
        let opaque_rgba = color.is_opaque().then(|| {
            let u = pc.to_color_u8();
            [u.red(), u.green(), u.blue(), u.alpha()]
        });
        Self {
            r: (pc.red() * 255.0 + 0.5) as u16,
            g: (pc.green() * 255.0 + 0.5) as u16,
            b: (pc.blue() * 255.0 + 0.5) as u16,
            a: (pc.alpha() * 255.0 + 0.5) as u16,
            opaque_rgba,
        }
    }
}

/// Exact match to `tiny-skia-0.11.4/src/pipeline/lowp.rs:828` (`div255`).
#[inline(always)]
pub(crate) const fn tiny_div255(v: u16) -> u16 {
    (v + 255) >> 8
}

/// Bounds check for cached rounded-rect AA masks (`w, h <= 128.0`, `|x|, |y| <= 65536.0`).
#[inline]
pub(crate) fn in_bounds_rrect(
    px_x: f32,
    px_y: f32,
    w: f32,
    h: f32,
    r: f32,
    pm_w: u32,
    pm_h: u32,
) -> bool {
    px_x.is_finite()
        && px_y.is_finite()
        && w.is_finite()
        && h.is_finite()
        && r.is_finite()
        && w > 0.0
        && h > 0.0
        && w <= TINY_LOWP_MAX_DIM
        && h <= TINY_LOWP_MAX_DIM
        && px_x.abs() <= TINY_LOWP_MAX_COORD
        && px_y.abs() <= TINY_LOWP_MAX_COORD
        && r > 0.01
        && pm_w < TINY_LOWP_MAX_PM_DIM
        && pm_h < TINY_LOWP_MAX_PM_DIM
}

/// Bounds check for 9-slice opaque card fills (`r_in <= 128.0`, `|x|, |y|, w, h <= 65536.0`).
#[inline]
pub(crate) fn in_bounds_card(
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    r_in: f32,
    pm_w: u32,
    pm_h: u32,
) -> bool {
    x.is_finite()
        && y.is_finite()
        && w.is_finite()
        && h.is_finite()
        && r_in.is_finite()
        && x.fract() == 0.0
        && y.fract() == 0.0
        && w.fract() == 0.0
        && h.fract() == 0.0
        && x.abs() <= TINY_LOWP_MAX_COORD
        && y.abs() <= TINY_LOWP_MAX_COORD
        && w <= TINY_LOWP_MAX_COORD
        && h <= TINY_LOWP_MAX_COORD
        && r_in > 0.01
        && r_in <= TINY_LOWP_MAX_DIM
        && r_in <= ((w - 1.0) * 0.5).min((h - 1.0) * 0.5)
        && pm_w < TINY_LOWP_MAX_PM_DIM
        && pm_h < TINY_LOWP_MAX_PM_DIM
}

/// Blend an opaque uniform color with coverage `cv` (`BlendMode::Source + Lerp1Float`).
#[inline(always)]
pub(crate) fn blend_opaque_px(dst: &mut [u8], cv: u8, op_px: [u8; 4], solid: TinySolid) {
    if cv == 0 {
        return;
    }
    if cv == 255 {
        dst.copy_from_slice(&op_px);
        return;
    }
    let c = u16::from(cv);
    let inv = 255 - c;
    dst[0] = tiny_div255(u16::from(dst[0]) * inv + solid.r * c) as u8;
    dst[1] = tiny_div255(u16::from(dst[1]) * inv + solid.g * c) as u8;
    dst[2] = tiny_div255(u16::from(dst[2]) * inv + solid.b * c) as u8;
    dst[3] = tiny_div255(u16::from(dst[3]) * inv + solid.a * c) as u8;
}

/// Blend a translucent uniform color with coverage `cv` (`Scale1Float + SourceOver`).
#[inline(always)]
pub(crate) fn blend_translucent_px(dst: &mut [u8], cv: u8, solid: TinySolid, full_inv: u16) {
    if cv == 0 {
        return;
    }
    if cv == 255 {
        dst[0] = (solid.r + tiny_div255(u16::from(dst[0]) * full_inv)) as u8;
        dst[1] = (solid.g + tiny_div255(u16::from(dst[1]) * full_inv)) as u8;
        dst[2] = (solid.b + tiny_div255(u16::from(dst[2]) * full_inv)) as u8;
        dst[3] = (solid.a + tiny_div255(u16::from(dst[3]) * full_inv)) as u8;
    } else {
        let c = u16::from(cv);
        let sr = tiny_div255(solid.r * c);
        let sg = tiny_div255(solid.g * c);
        let sb = tiny_div255(solid.b * c);
        let sa = tiny_div255(solid.a * c);
        let inv = 255 - sa;
        dst[0] = (sr + tiny_div255(u16::from(dst[0]) * inv)) as u8;
        dst[1] = (sg + tiny_div255(u16::from(dst[1]) * inv)) as u8;
        dst[2] = (sb + tiny_div255(u16::from(dst[2]) * inv)) as u8;
        dst[3] = (sa + tiny_div255(u16::from(dst[3]) * inv)) as u8;
    }
}

/// Fill `count` opaque RGBA pixels starting at `off` via exponential `copy_within` doubling.
#[inline]
pub(crate) fn fill_solid_span_fast(data: &mut [u8], off: usize, count: usize, px: [u8; 4]) {
    if count == 0 {
        return;
    }
    let total = count * 4;
    if off + total > data.len() {
        return;
    }
    data[off..off + 4].copy_from_slice(&px);
    let mut filled = 4usize;
    while filled < total {
        let chunk = filled.min(total - filled);
        data.copy_within(off..off + chunk, off + filled);
        filled += chunk;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::main_window::bento_heatmap_fast::fill_cached_rrect_exact;
    use crate::render::canvas::fill_rounded_rect;
    use crate::render::canvas_card_fast::try_fill_card_fast;
    use tiny_skia::Pixmap;

    #[test]
    fn bounds_reject_oversized_dimensions_coords_and_non_finite() {
        assert!(in_bounds_rrect(10.0, 20.0, 128.0, 128.0, 3.0, 512, 512));
        assert!(!in_bounds_rrect(10.0, 20.0, 128.5, 16.0, 3.0, 512, 512));
        assert!(!in_bounds_rrect(65537.0, 0.0, 12.0, 12.0, 3.0, 512, 512));
        assert!(!in_bounds_rrect(f32::NAN, 0.0, 12.0, 12.0, 3.0, 512, 512));
        assert!(in_bounds_card(0.0, 0.0, 300.0, 300.0, 128.0, 512, 512));
        assert!(!in_bounds_card(0.0, 0.0, 300.0, 300.0, 128.5, 512, 512));
        assert!(!in_bounds_card(0.0, 0.0, 70000.0, 300.0, 10.0, 512, 512));
        assert!(!in_bounds_card(
            f32::INFINITY,
            0.0,
            100.0,
            100.0,
            10.0,
            512,
            512
        ));
    }

    #[test]
    fn fast_rrect_and_card_match_tiny_skia_with_zero_px_diff() -> Result<(), &'static str> {
        let mut pm_ref = Pixmap::new(64, 64).ok_or("pm_ref")?;
        let mut pm_fast = Pixmap::new(64, 64).ok_or("pm_fast")?;
        let col = Color::from_rgba8(0x25, 0x63, 0xEB, 0xB8);
        fill_rounded_rect(&mut pm_ref.as_mut(), 7.25, 9.75, 22.0, 22.0, 4.5, col);
        fill_cached_rrect_exact(
            &mut pm_fast.as_mut(),
            7.25,
            9.75,
            22.0,
            22.0,
            4.5,
            col,
            TinySolid::from_color(col),
        );
        assert_eq!(pm_ref.data(), pm_fast.data());

        let mut oversize = Pixmap::new(200, 200).ok_or("oversize")?;
        assert!(!try_fill_card_fast(
            &mut oversize.as_mut(),
            0.0,
            0.0,
            200.0,
            200.0,
            132.0,
            Color::from_rgba8(10, 20, 30, 255),
        ));
        Ok(())
    }
}
