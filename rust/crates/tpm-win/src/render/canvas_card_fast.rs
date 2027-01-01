#![forbid(unsafe_code)]

//! Pixel-exact (`tiny-skia-0.11.4` `lowp`) 9-slice cached fill-only fast path for `canvas::draw_card`.
//! Avoids rasterizing the full opaque card interior via `SuperBlitter` in debug builds while leaving
//! `stroke_path` (`hairline_aa`) untouched so overlapping corner pixels stay bit-for-bit identical.

use std::cell::RefCell;

use tiny_skia::{Color, FillRule, Mask, PixmapMut, Transform};

use crate::render::canvas::rounded_rect_path;

const CARD_TEMPLATE_CACHE_CAP: usize = 16;

#[derive(Debug, Clone, Copy)]
struct FillSolid {
    r: u16,
    g: u16,
    b: u16,
    a: u16,
    opaque_rgba: [u8; 4],
}

impl FillSolid {
    fn from_opaque(color: Color) -> Self {
        let pc = color.premultiply();
        let u = pc.to_color_u8();
        Self {
            r: (pc.red() * 255.0 + 0.5) as u16,
            g: (pc.green() * 255.0 + 0.5) as u16,
            b: (pc.blue() * 255.0 + 0.5) as u16,
            a: (pc.alpha() * 255.0 + 0.5) as u16,
            opaque_rgba: [u.red(), u.green(), u.blue(), u.alpha()],
        }
    }
}

/// Exact match to `tiny-skia-0.11.4/src/pipeline/lowp.rs:828` (`div255`).
#[inline(always)]
const fn tiny_div255(v: u16) -> u16 {
    (v + 255) >> 8
}

#[inline(always)]
fn blend_opaque_fill_px(dst: &mut [u8], fc: u8, fill: FillSolid) {
    if fc == 0 {
        return;
    }
    if fc == 255 {
        dst.copy_from_slice(&fill.opaque_rgba);
        return;
    }
    // Opaque uniform color uses BlendMode::Source + Lerp1Float.
    let c = u16::from(fc);
    let inv = 255 - c;
    dst[0] = tiny_div255(u16::from(dst[0]) * inv + fill.r * c) as u8;
    dst[1] = tiny_div255(u16::from(dst[1]) * inv + fill.g * c) as u8;
    dst[2] = tiny_div255(u16::from(dst[2]) * inv + fill.b * c) as u8;
    dst[3] = tiny_div255(u16::from(dst[3]) * inv + fill.a * c) as u8;
}

/// Fill `count` opaque RGBA pixels starting at `off` via exponential `copy_within` doubling.
#[inline]
fn fill_solid_span_fast(data: &mut [u8], off: usize, count: usize, px: [u8; 4]) {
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

struct FillTemplate {
    r_in_bits: u32,
    pad: usize,
    tw: usize,
    fill_cov: Vec<u8>,
}

thread_local! {
    static FILL_TEMPLATE_CACHE: RefCell<Vec<FillTemplate>> = const { RefCell::new(Vec::new()) };
}

fn build_fill_template(r_in: f32, pad: usize) -> Option<FillTemplate> {
    let tw = pad * 2 + 2;
    let dim = tw as u32;
    let path = rounded_rect_path(0.5, 0.5, (tw - 1) as f32, (tw - 1) as f32, r_in)?;
    let mut mask = Mask::new(dim, dim)?;
    mask.fill_path(&path, FillRule::Winding, true, Transform::identity());
    Some(FillTemplate {
        r_in_bits: r_in.to_bits(),
        pad,
        tw,
        fill_cov: mask.data().to_vec(),
    })
}

#[allow(clippy::too_many_arguments)]
fn stamp_fill_template(
    data: &mut [u8],
    pm_w: usize,
    pm_h: usize,
    ix: i32,
    iy: i32,
    iw: i32,
    ih: i32,
    tpl: &FillTemplate,
    fill: FillSolid,
) {
    let cx0 = ix.max(0);
    let cy0 = iy.max(0);
    let cx1 = (ix + iw).min(pm_w as i32);
    let cy1 = (iy + ih).min(pm_h as i32);
    if cx0 >= cx1 || cy0 >= cy1 {
        return;
    }
    let stride = pm_w * 4;
    let pad = tpl.pad;
    let pad_i = pad as i32;
    let tw = tpl.tw;
    let mid_x0 = cx0.max(ix + pad_i);
    let mid_x1 = cx1.min(ix + iw - pad_i);
    let left_end = cx1.min(ix + pad_i);
    let right_start = cx0.max(ix + iw - pad_i);

    let mid_fc = tpl.fill_cov[pad * tw + pad];
    let mut cached_mid_row: Option<(usize, usize)> = None;

    for y in cy0..cy1 {
        let dy = y - iy;
        let is_mid_y = dy >= pad_i && dy < ih - pad_i;
        let ty = if dy < pad_i {
            dy as usize
        } else if dy >= ih - pad_i {
            tw - (ih - dy) as usize
        } else {
            pad
        };
        let row_t_off = ty * tw;
        let dst_row_base = y as usize * stride;

        for x in cx0..left_end {
            let tx = (x - ix) as usize;
            let off = dst_row_base + x as usize * 4;
            blend_opaque_fill_px(&mut data[off..off + 4], tpl.fill_cov[row_t_off + tx], fill);
        }

        if mid_x0 < mid_x1 {
            let off = dst_row_base + mid_x0 as usize * 4;
            let span_px = (mid_x1 - mid_x0) as usize;
            let span_bytes = span_px * 4;
            let fc = tpl.fill_cov[row_t_off + pad];
            if is_mid_y && mid_fc == 255 {
                if let Some((src_off, src_bytes)) = cached_mid_row {
                    data.copy_within(src_off..src_off + src_bytes, off);
                } else {
                    fill_solid_span_fast(data, off, span_px, fill.opaque_rgba);
                    cached_mid_row = Some((off, span_bytes));
                }
            } else if fc == 255 {
                fill_solid_span_fast(data, off, span_px, fill.opaque_rgba);
            } else if fc > 0 {
                for dst in data[off..off + span_bytes].as_chunks_mut::<4>().0 {
                    blend_opaque_fill_px(dst, fc, fill);
                }
            }
        }

        for x in right_start..cx1 {
            let tx = tw - (iw - (x - ix)) as usize;
            let off = dst_row_base + x as usize * 4;
            blend_opaque_fill_px(&mut data[off..off + 4], tpl.fill_cov[row_t_off + tx], fill);
        }
    }
}

/// Fast 9-slice opaque interior fill matching `draw_card`'s `fill_path` bit-for-bit.
/// Returns `false` when parameters are outside the verified integer-aligned opaque-fill domain.
pub(crate) fn try_fill_card_fast(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    radius: f32,
    fill: Color,
) -> bool {
    if !(x.is_finite()
        && y.is_finite()
        && w.is_finite()
        && h.is_finite()
        && radius.is_finite()
        && x.fract() == 0.0
        && y.fract() == 0.0
        && w.fract() == 0.0
        && h.fract() == 0.0
        && x.abs() <= 65536.0
        && y.abs() <= 65536.0
        && w <= 65536.0
        && h <= 65536.0
        && fill.is_opaque()
        && pm.width() < 8192
        && pm.height() < 8192)
    {
        return false;
    }
    let r_in = (radius - 0.5).max(0.0);
    if r_in <= 0.01 || r_in > 128.0 || r_in > ((w - 1.0) * 0.5).min((h - 1.0) * 0.5) {
        return false;
    }
    let pad = (r_in.ceil() as i32 + 2).max(2);
    let (ix, iy, iw, ih) = (x as i32, y as i32, w as i32, h as i32);
    if iw < 2 * pad + 2 || ih < 2 * pad + 2 {
        return false;
    }
    let fill_s = FillSolid::from_opaque(fill);
    let (pm_w, pm_h) = (pm.width() as usize, pm.height() as usize);
    let key = r_in.to_bits();
    FILL_TEMPLATE_CACHE.with(|cache| {
        let mut list = cache.borrow_mut();
        if let Some(tpl) = list.iter().find(|t| t.r_in_bits == key) {
            stamp_fill_template(pm.data_mut(), pm_w, pm_h, ix, iy, iw, ih, tpl, fill_s);
            return true;
        }
        let Some(tpl) = build_fill_template(r_in, pad as usize) else {
            return false;
        };
        stamp_fill_template(pm.data_mut(), pm_w, pm_h, ix, iy, iw, ih, &tpl, fill_s);
        if list.len() >= CARD_TEMPLATE_CACHE_CAP {
            list.remove(0);
        }
        list.push(tpl);
        true
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use tiny_skia::{Paint, Pixmap, Stroke};

    #[allow(clippy::too_many_arguments)]
    fn draw_card_ref(
        pm: &mut PixmapMut<'_>,
        x: f32,
        y: f32,
        w: f32,
        h: f32,
        radius: f32,
        fill: Color,
        border: Option<Color>,
    ) {
        let Some(path) =
            rounded_rect_path(x + 0.5, y + 0.5, w - 1.0, h - 1.0, (radius - 0.5).max(0.0))
        else {
            return;
        };
        let mut paint = Paint {
            anti_alias: true,
            ..Paint::default()
        };
        paint.set_color(fill);
        pm.fill_path(
            &path,
            &paint,
            FillRule::Winding,
            Transform::identity(),
            None,
        );
        if let Some(b) = border {
            paint.set_color(b);
            let stroke = Stroke {
                width: 1.0,
                ..Stroke::default()
            };
            pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
        }
    }

    fn first_diffs(a: &[u8], b: &[u8], pw: u32) -> Vec<(u32, u32, [u8; 4], [u8; 4])> {
        let mut out = Vec::new();
        for (i, (pa, pb)) in a
            .as_chunks::<4>()
            .0
            .iter()
            .zip(b.as_chunks::<4>().0.iter())
            .enumerate()
        {
            if pa != pb {
                out.push((
                    i as u32 % pw,
                    i as u32 / pw,
                    [pa[0], pa[1], pa[2], pa[3]],
                    [pb[0], pb[1], pb[2], pb[3]],
                ));
                if out.len() >= 8 {
                    break;
                }
            }
        }
        out
    }

    #[test]
    fn card_fast_exact_zero_byte_diff() -> Result<(), String> {
        let fills = [
            Color::from_rgba8(24, 27, 34, 255),
            Color::from_rgba8(255, 255, 255, 255),
        ];
        let borders = [
            Color::from_rgba8(64, 72, 88, 255),
            Color::from_rgba8(20, 24, 32, 38),
        ];
        for (w, h) in [(92.0_f32, 26.0_f32), (832.0, 164.0)] {
            for radius in [6.0_f32, 8.0, 10.0, 12.0] {
                for fill in fills {
                    for x in [0.0_f32, 16.0, 72.0, 224.0, 512.0] {
                        let y = 100.0_f32;
                        let pw = (x + w + 16.0) as u32;
                        let ph = (y + h + 16.0) as u32;
                        let bg = Color::from_rgba8(18, 20, 25, 255);
                        let mut pm_ref = Pixmap::new(pw, ph).ok_or("pm_ref")?;
                        let mut pm_fast = Pixmap::new(pw, ph).ok_or("pm_fast")?;
                        pm_ref.fill(bg);
                        pm_fast.fill(bg);
                        draw_card_ref(&mut pm_ref.as_mut(), x, y, w, h, radius, fill, None);
                        let ok =
                            try_fill_card_fast(&mut pm_fast.as_mut(), x, y, w, h, radius, fill);
                        let r_in = (radius - 0.5).max(0.0);
                        let pad = (r_in.ceil() as i32 + 2).max(2);
                        if (h as i32) < 2 * pad + 2 {
                            assert!(!ok, "expected fallback for {w}x{h} r={radius}");
                            continue;
                        }
                        if !ok {
                            return Err(format!("expected fast path for {w}x{h} r={radius}"));
                        }
                        if pm_ref.data() != pm_fast.data() {
                            return Err(format!(
                                "fill mismatch x={x} w={w} h={h} r={radius} diffs={:?}",
                                first_diffs(pm_ref.data(), pm_fast.data(), pw)
                            ));
                        }
                        for border in borders {
                            let mut pm_r2 = Pixmap::new(pw, ph).ok_or("pm_r2")?;
                            let mut pm_f2 = Pixmap::new(pw, ph).ok_or("pm_f2")?;
                            pm_r2.fill(bg);
                            pm_f2.fill(bg);
                            draw_card_ref(
                                &mut pm_r2.as_mut(),
                                x,
                                y,
                                w,
                                h,
                                radius,
                                fill,
                                Some(border),
                            );
                            crate::render::canvas::draw_card(
                                &mut pm_f2.as_mut(),
                                x,
                                y,
                                w,
                                h,
                                radius,
                                fill,
                                border,
                            );
                            // Light fill adds shadow in draw_card; compare fill+stroke only on dark fill.
                            if fill == fills[0] && pm_r2.data() != pm_f2.data() {
                                return Err(format!(
                                    "draw_card mismatch x={x} w={w} h={h} r={radius} diffs={:?}",
                                    first_diffs(pm_r2.data(), pm_f2.data(), pw)
                                ));
                            }
                        }
                    }
                }
            }
        }
        for radius in [16.0_f32, 24.0] {
            for x in [16.0_f32, 812.0, 1200.0] {
                for y in [0.0_f32, 16.0, 134.0, 400.0] {
                    let (w, h) = (120.0_f32, 64.0_f32);
                    let mut pm_ref = Pixmap::new(1400, 500).ok_or("pm_ref")?;
                    let mut pm_fast = Pixmap::new(1400, 500).ok_or("pm_fast")?;
                    pm_ref.fill(Color::from_rgba8(245, 247, 250, 255));
                    pm_fast.fill(Color::from_rgba8(245, 247, 250, 255));
                    let fill = Color::from_rgba8(255, 255, 255, 255);
                    draw_card_ref(&mut pm_ref.as_mut(), x, y, w, h, radius, fill, None);
                    if !try_fill_card_fast(&mut pm_fast.as_mut(), x, y, w, h, radius, fill) {
                        return Err(format!("expected fast path x={x} y={y} r={radius}"));
                    }
                    if pm_ref.data() != pm_fast.data() {
                        return Err(format!(
                            "fill mismatch x={x} y={y} r={radius} diffs={:?}",
                            first_diffs(pm_ref.data(), pm_fast.data(), 1400)
                        ));
                    }
                }
            }
        }
        Ok(())
    }
}
