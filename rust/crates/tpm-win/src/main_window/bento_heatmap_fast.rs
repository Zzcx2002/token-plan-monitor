#![forbid(unsafe_code)]

//! Pixel-exact (`tiny-skia-0.11.4` `lowp`) fast paths for the expanded 84-cell heatmap:
//! - Direct integer-rect dashed outlines for `BeforeCollection` cells (no per-dash pipeline build)
//! - Thread-local `Mask` cache for repeated rounded-rect cells and legend swatches
//! - Allocation-minimal ASCII formatters avoiding `core::fmt` inside the 84-cell loop.

use std::cell::RefCell;

use tiny_skia::{Color, FillRule, Mask, PixmapMut, Transform};

use crate::render::canvas::{fill_rounded_rect, rounded_rect_path};

const RRECT_MASK_CACHE_CAP: usize = 16;

/// Pre-converted solid color matching `tiny-skia-0.11.4` `lowp` `UniformColorCtx` & `memset2d_color`.
#[derive(Debug, Clone, Copy)]
pub(crate) struct TinySolid {
    r: u16,
    g: u16,
    b: u16,
    a: u16,
    opaque_rgba: Option<[u8; 4]>,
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
const fn tiny_div255(v: u16) -> u16 {
    (v + 255) >> 8
}

#[derive(Debug, Clone, Copy)]
pub(crate) struct DashedCellGeom {
    w: i32,
    h: i32,
    t: i32,
    dash: i32,
}

impl DashedCellGeom {
    pub(crate) fn new(cell_dp: f32, scale: f32) -> Self {
        let w_f = (cell_dp * scale).round().max(4.0);
        let t = (1.0 * scale).round().max(1.0) as i32;
        let dash = (w_f * 0.34).round().max(2.0) as i32;
        let w = w_f as i32;
        Self { w, h: w, t, dash }
    }
}

#[allow(clippy::too_many_arguments)]
#[inline]
fn fill_int_rect_exact(
    data: &mut [u8],
    pm_w: usize,
    pm_h: usize,
    x0: i32,
    y0: i32,
    x1: i32,
    y1: i32,
    solid: TinySolid,
) {
    if solid.a == 0 {
        return;
    }
    let cx0 = x0.clamp(0, pm_w as i32) as usize;
    let cy0 = y0.clamp(0, pm_h as i32) as usize;
    let cx1 = x1.clamp(0, pm_w as i32) as usize;
    let cy1 = y1.clamp(0, pm_h as i32) as usize;
    if cx0 >= cx1 || cy0 >= cy1 {
        return;
    }
    let stride = pm_w * 4;
    let row_bytes = (cx1 - cx0) * 4;
    if let Some(px) = solid.opaque_rgba {
        for y in cy0..cy1 {
            let off = y * stride + cx0 * 4;
            for dst in data[off..off + row_bytes].as_chunks_mut::<4>().0 {
                *dst = px;
            }
        }
        return;
    }
    let inv = 255 - solid.a;
    for y in cy0..cy1 {
        let off = y * stride + cx0 * 4;
        for dst in data[off..off + row_bytes].as_chunks_mut::<4>().0 {
            dst[0] = (solid.r + tiny_div255(u16::from(dst[0]) * inv)) as u8;
            dst[1] = (solid.g + tiny_div255(u16::from(dst[1]) * inv)) as u8;
            dst[2] = (solid.b + tiny_div255(u16::from(dst[2]) * inv)) as u8;
            dst[3] = (solid.a + tiny_div255(u16::from(dst[3]) * inv)) as u8;
        }
    }
}

/// Draw the 8 integer-aligned dashed outline rects in identical order to the original loop
/// (preserving corner double-blending for translucent colors).
pub(crate) fn draw_dashed_empty_cell_fast(
    pm: &mut PixmapMut<'_>,
    x_dp: f32,
    y_dp: f32,
    scale: f32,
    geom: DashedCellGeom,
    solid: TinySolid,
) {
    let x = (x_dp * scale).round() as i32;
    let y = (y_dp * scale).round() as i32;
    let (w, h, t, dash) = (geom.w, geom.h, geom.t, geom.dash);
    let (pm_w, pm_h) = (pm.width() as usize, pm.height() as usize);
    let data = pm.data_mut();
    let segs = [
        (x, y, x + dash, y + t),
        (x + w - dash, y, x + w, y + t),
        (x, y + h - t, x + dash, y + h),
        (x + w - dash, y + h - t, x + w, y + h),
        (x, y, x + t, y + dash),
        (x, y + h - dash, x + t, y + h),
        (x + w - t, y, x + w, y + dash),
        (x + w - t, y + h - dash, x + w, y + h),
    ];
    for (x0, y0, x1, y1) in segs {
        fill_int_rect_exact(data, pm_w, pm_h, x0, y0, x1, y1, solid);
    }
}

struct CachedRRectMask {
    key: [u32; 5],
    mw: usize,
    mh: usize,
    cov: Vec<u8>,
}

thread_local! {
    static RRECT_MASK_CACHE: RefCell<Vec<CachedRRectMask>> = const { RefCell::new(Vec::new()) };
}

fn build_rrect_mask(fx: f32, fy: f32, w: f32, h: f32, r: f32) -> Option<(usize, usize, Vec<u8>)> {
    let mw = (fx + w).ceil().max(1.0) as u32;
    let mh = (fy + h).ceil().max(1.0) as u32;
    let mut mask = Mask::new(mw, mh)?;
    let path = rounded_rect_path(fx, fy, w, h, r)?;
    mask.fill_path(&path, FillRule::Winding, true, Transform::identity());
    Some((mw as usize, mh as usize, mask.data().to_vec()))
}

#[allow(clippy::too_many_arguments)]
#[inline]
fn stamp_mask_exact(
    data: &mut [u8],
    pm_w: usize,
    pm_h: usize,
    ix: i32,
    iy: i32,
    mw: usize,
    mh: usize,
    cov: &[u8],
    solid: TinySolid,
) {
    if solid.a == 0 {
        return;
    }
    let (pm_wi, pm_hi) = (pm_w as i32, pm_h as i32);
    let (mw_i, mh_i) = (mw as i32, mh as i32);
    if ix + mw_i <= 0 || iy + mh_i <= 0 || ix >= pm_wi || iy >= pm_hi {
        return;
    }
    let x_start = (-ix).max(0) as usize;
    let x_end = (pm_wi - ix).min(mw_i).max(0) as usize;
    let y_start = (-iy).max(0) as usize;
    let y_end = (pm_hi - iy).min(mh_i).max(0) as usize;
    if x_start >= x_end || y_start >= y_end {
        return;
    }
    let stride = pm_w * 4;
    let span_px = x_end - x_start;
    if let Some(op_px) = solid.opaque_rgba {
        for my in y_start..y_end {
            let dst_x = (iy + my as i32) as usize * stride + (ix + x_start as i32) as usize * 4;
            let cov_row = &cov[my * mw + x_start..my * mw + x_end];
            let dst_row = &mut data[dst_x..dst_x + span_px * 4];
            for (dst, &cv) in dst_row
                .as_chunks_mut::<4>()
                .0
                .iter_mut()
                .zip(cov_row.iter())
            {
                if cv == 0 {
                    continue;
                }
                if cv == 255 {
                    *dst = op_px;
                } else {
                    // Opaque uniform color uses BlendMode::Source + Lerp1Float.
                    let c = u16::from(cv);
                    let inv = 255 - c;
                    dst[0] = tiny_div255(u16::from(dst[0]) * inv + solid.r * c) as u8;
                    dst[1] = tiny_div255(u16::from(dst[1]) * inv + solid.g * c) as u8;
                    dst[2] = tiny_div255(u16::from(dst[2]) * inv + solid.b * c) as u8;
                    dst[3] = tiny_div255(u16::from(dst[3]) * inv + solid.a * c) as u8;
                }
            }
        }
        return;
    }
    let full_inv = 255 - solid.a;
    for my in y_start..y_end {
        let dst_x = (iy + my as i32) as usize * stride + (ix + x_start as i32) as usize * 4;
        let cov_row = &cov[my * mw + x_start..my * mw + x_end];
        let dst_row = &mut data[dst_x..dst_x + span_px * 4];
        for (dst, &cv) in dst_row
            .as_chunks_mut::<4>()
            .0
            .iter_mut()
            .zip(cov_row.iter())
        {
            if cv == 0 {
                continue;
            }
            if cv == 255 {
                dst[0] = (solid.r + tiny_div255(u16::from(dst[0]) * full_inv)) as u8;
                dst[1] = (solid.g + tiny_div255(u16::from(dst[1]) * full_inv)) as u8;
                dst[2] = (solid.b + tiny_div255(u16::from(dst[2]) * full_inv)) as u8;
                dst[3] = (solid.a + tiny_div255(u16::from(dst[3]) * full_inv)) as u8;
            } else {
                // Translucent uniform color uses Scale1Float + SourceOver.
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
    }
}

/// Fill a rounded rectangle using a cached AA coverage mask with pixel-exact `tiny-skia` blending.
#[allow(clippy::too_many_arguments)]
pub(crate) fn fill_cached_rrect_exact(
    pm: &mut PixmapMut<'_>,
    px_x: f32,
    px_y: f32,
    w: f32,
    h: f32,
    r: f32,
    color: Color,
    solid: TinySolid,
) {
    if !(px_x.is_finite()
        && px_y.is_finite()
        && w.is_finite()
        && h.is_finite()
        && r.is_finite()
        && w > 0.0
        && h > 0.0
        && w <= 128.0
        && h <= 128.0
        && px_x.abs() <= 65536.0
        && px_y.abs() <= 65536.0
        && r > 0.01
        && pm.width() < 8192
        && pm.height() < 8192)
    {
        fill_rounded_rect(pm, px_x, px_y, w, h, r, color);
        return;
    }
    let ix = px_x.floor() as i32;
    let iy = px_y.floor() as i32;
    let fx = px_x - ix as f32;
    let fy = px_y - iy as f32;
    let key = [
        fx.to_bits(),
        fy.to_bits(),
        w.to_bits(),
        h.to_bits(),
        r.to_bits(),
    ];
    let (pm_w, pm_h) = (pm.width() as usize, pm.height() as usize);
    let hit = RRECT_MASK_CACHE.with(|cache| {
        let mut list = cache.borrow_mut();
        if let Some(entry) = list.iter().find(|e| e.key == key) {
            stamp_mask_exact(
                pm.data_mut(),
                pm_w,
                pm_h,
                ix,
                iy,
                entry.mw,
                entry.mh,
                &entry.cov,
                solid,
            );
            return true;
        }
        let Some((mw, mh, cov)) = build_rrect_mask(fx, fy, w, h, r) else {
            return false;
        };
        stamp_mask_exact(pm.data_mut(), pm_w, pm_h, ix, iy, mw, mh, &cov, solid);
        if list.len() >= RRECT_MASK_CACHE_CAP {
            list.remove(0);
        }
        list.push(CachedRRectMask { key, mw, mh, cov });
        true
    });
    if !hit {
        fill_rounded_rect(pm, px_x, px_y, w, h, r, color);
    }
}

pub(crate) fn format_ymd(y: i32, m: u32, d: u32) -> String {
    if (1..=9999).contains(&y) && m <= 99 && d <= 99 {
        let y = y as u32;
        let buf = [
            b'0' + (y / 1000) as u8,
            b'0' + ((y / 100) % 10) as u8,
            b'0' + ((y / 10) % 10) as u8,
            b'0' + (y % 10) as u8,
            b'-',
            b'0' + (m / 10) as u8,
            b'0' + (m % 10) as u8,
            b'-',
            b'0' + (d / 10) as u8,
            b'0' + (d % 10) as u8,
        ];
        let mut s = String::with_capacity(10);
        for b in buf {
            s.push(b as char);
        }
        s
    } else if y > 0 {
        format!("{:04}-{:02}-{:02}", y, m, d)
    } else {
        "日期待定".to_string()
    }
}

pub(crate) fn format_requests(mut n: u64) -> String {
    let mut digits = [0u8; 20];
    let mut pos = digits.len();
    if n == 0 {
        pos -= 1;
        digits[pos] = b'0';
    } else {
        while n > 0 {
            pos -= 1;
            digits[pos] = b'0' + (n % 10) as u8;
            n /= 10;
        }
    }
    let mut s = String::with_capacity(14 + (digits.len() - pos));
    s.push_str("请求数 ");
    for &b in &digits[pos..] {
        s.push(b as char);
    }
    s.push_str(" 次");
    s
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::main_window::bento_heatmap::{
        heatmap_cell_rect, HEATMAP_CELL_DP, HEATMAP_COLS, HEATMAP_RADIUS_DP, HEATMAP_ROWS,
    };
    use tiny_skia::{Paint, Pixmap, Rect};

    fn draw_dashed_ref(pm: &mut PixmapMut<'_>, rect: [f32; 4], scale: f32, color: Color) {
        let x = (rect[0] * scale).round();
        let y = (rect[1] * scale).round();
        let w = (rect[2] * scale).round().max(4.0);
        let h = (rect[3] * scale).round().max(4.0);
        let t = (1.0 * scale).round().max(1.0);
        let dash = (w * 0.34).round().max(2.0);
        let mut paint = Paint {
            anti_alias: false,
            ..Paint::default()
        };
        paint.set_color(color);
        let segs = [
            (x, y, dash, t),
            (x + w - dash, y, dash, t),
            (x, y + h - t, dash, t),
            (x + w - dash, y + h - t, dash, t),
            (x, y, t, dash),
            (x, y + h - dash, t, dash),
            (x + w - t, y, t, dash),
            (x + w - t, y + h - dash, t, dash),
        ];
        for (sx, sy, sw, sh) in segs {
            if let Some(r) = Rect::from_xywh(sx, sy, sw, sh) {
                pm.fill_rect(r, &paint, Transform::identity(), None);
            }
        }
    }

    #[test]
    fn dashed_empty_cell_exact_zero_byte_diff() -> Result<(), String> {
        for bg in [
            Color::from_rgba8(24, 26, 32, 255),
            Color::from_rgba8(252, 253, 255, 255),
        ] {
            for scale in [1.0_f32, 1.25, 1.5, 1.75, 2.0] {
                for alpha in [140u8, 255] {
                    let color = Color::from_rgba8(130, 140, 155, alpha);
                    let solid = TinySolid::from_color(color);
                    let geom = DashedCellGeom::new(HEATMAP_CELL_DP, scale);
                    let mut pm_ref = Pixmap::new(128, 128).ok_or("pm_ref")?;
                    let mut pm_fast = Pixmap::new(128, 128).ok_or("pm_fast")?;
                    pm_ref.fill(bg);
                    pm_fast.fill(bg);
                    for (x, y) in [(16.0_f32, 14.0_f32), (29.0, 27.0), (42.0, 40.0)] {
                        draw_dashed_ref(&mut pm_ref.as_mut(), [x, y, 10.0, 10.0], scale, color);
                        draw_dashed_empty_cell_fast(
                            &mut pm_fast.as_mut(),
                            x,
                            y,
                            scale,
                            geom,
                            solid,
                        );
                    }
                    assert_eq!(
                        pm_ref.data(),
                        pm_fast.data(),
                        "dashed mismatch bg={bg:?} scale={scale} alpha={alpha}"
                    );
                }
            }
        }
        Ok(())
    }

    #[test]
    fn cached_rrect_exact_zero_byte_diff_all_cells_and_scales() -> Result<(), String> {
        for origin_x in [16.0_f32, 72.0, 224.0] {
            for scale in [1.0_f32, 1.25, 1.5, 1.75, 2.0] {
                for alpha in [255u8, 148] {
                    let color = Color::from_rgba8(20, 160, 140, alpha);
                    let solid = TinySolid::from_color(color);
                    let bg = Color::from_rgba8(24, 28, 36, 255);
                    let mut pm_ref = Pixmap::new(1200, 600).ok_or("pm_ref")?;
                    let mut pm_fast = Pixmap::new(1200, 600).ok_or("pm_fast")?;
                    pm_ref.fill(bg);
                    pm_fast.fill(bg);
                    let gx = origin_x + 16.0;
                    let gy = 148.0;
                    let w = HEATMAP_CELL_DP * scale;
                    let r = HEATMAP_RADIUS_DP * scale;
                    for idx in 0..(HEATMAP_COLS * HEATMAP_ROWS) {
                        let rect =
                            heatmap_cell_rect(idx / HEATMAP_ROWS, idx % HEATMAP_ROWS, gx, gy);
                        fill_rounded_rect(
                            &mut pm_ref.as_mut(),
                            rect[0] * scale,
                            rect[1] * scale,
                            w,
                            w,
                            r,
                            color,
                        );
                        fill_cached_rrect_exact(
                            &mut pm_fast.as_mut(),
                            rect[0] * scale,
                            rect[1] * scale,
                            w,
                            w,
                            r,
                            color,
                            solid,
                        );
                    }
                    let rx = gx + 12.0 * 10.0 + 11.0 * 3.0 + 24.0;
                    for ti in 0..5usize {
                        let sx = rx + 22.0 + ti as f32 * 15.0;
                        fill_rounded_rect(
                            &mut pm_ref.as_mut(),
                            sx * scale,
                            gy * scale,
                            w,
                            w,
                            r,
                            color,
                        );
                        fill_cached_rrect_exact(
                            &mut pm_fast.as_mut(),
                            sx * scale,
                            gy * scale,
                            w,
                            w,
                            r,
                            color,
                            solid,
                        );
                    }
                    assert_eq!(
                        pm_ref.data(),
                        pm_fast.data(),
                        "rrect mismatch origin_x={origin_x} scale={scale} alpha={alpha}"
                    );
                }
            }
        }
        Ok(())
    }

    #[test]
    fn fast_formatters_match_std_format() {
        for (y, m, d) in [(2026, 12, 1), (2025, 1, 9), (99, 10, 31), (0, 1, 1)] {
            let expected = if y > 0 {
                format!("{:04}-{:02}-{:02}", y, m, d)
            } else {
                "日期待定".to_string()
            };
            assert_eq!(format_ymd(y, m, d), expected);
        }
        for n in [0u64, 1, 10, 999, 123_456, u64::MAX] {
            assert_eq!(format_requests(n), format!("请求数 {} 次", n));
        }
    }
}
