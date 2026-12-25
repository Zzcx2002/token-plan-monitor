#![forbid(unsafe_code)]

//! Direct premultiplied-RGBA rounded-rect gradient and soft-card scanline fast paths.

use tiny_skia::{Color, PixmapMut};

struct RRectBounds {
    x: f32,
    y: f32,
    x1: f32,
    y1: f32,
    r: f32,
    ix0: usize,
    iy0: usize,
    ix1: usize,
    iy1: usize,
    mid_x0: usize,
    mid_x1: usize,
    inner_x0: usize,
    inner_x1: usize,
    inner_y0: f32,
    inner_y1: f32,
    stride: usize,
}

fn rrect_bounds(pm: &PixmapMut<'_>, rect: [f32; 5]) -> Option<RRectBounds> {
    let [x, y, w, h, rad] = rect;
    if !(x.is_finite()
        && y.is_finite()
        && w.is_finite()
        && h.is_finite()
        && rad.is_finite()
        && w > 0.0
        && h > 0.0)
    {
        return None;
    }
    let (x1, y1) = (x + w, y + h);
    if !x1.is_finite() || !y1.is_finite() {
        return None;
    }
    let r = rad.clamp(0.0, (w * 0.5).min(h * 0.5));
    let (pm_w, pm_h) = (pm.width() as usize, pm.height() as usize);
    let ix0 = x.floor().max(0.0) as usize;
    let iy0 = y.floor().max(0.0) as usize;
    let ix1 = x1.ceil().min(pm_w as f32).max(0.0) as usize;
    let iy1 = y1.ceil().min(pm_h as f32).max(0.0) as usize;
    if ix0 >= ix1 || iy0 >= iy1 {
        return None;
    }
    let mid_x0 = x.ceil().max(ix0 as f32).min(ix1 as f32) as usize;
    let mid_x1 = x1.floor().min(ix1 as f32).max(mid_x0 as f32) as usize;
    let inner_x0 = (x + r).ceil().max(ix0 as f32).min(ix1 as f32) as usize;
    let inner_x1 = (x1 - r).floor().min(ix1 as f32).max(inner_x0 as f32) as usize;
    Some(RRectBounds {
        x,
        y,
        x1,
        y1,
        r,
        ix0,
        iy0,
        ix1,
        iy1,
        mid_x0,
        mid_x1,
        inner_x0,
        inner_x1,
        inner_y0: (y + r).ceil(),
        inner_y1: (y1 - r).floor(),
        stride: pm_w * 4,
    })
}

#[inline(always)]
const fn div255(x: u32) -> u32 {
    let t = x + 128;
    (t + (t >> 8)) >> 8
}

fn premul_u8(c: Color) -> (u8, u8, u8, u8) {
    let u = c.premultiply().to_color_u8();
    (u.red(), u.green(), u.blue(), u.alpha())
}

#[inline(always)]
fn blend_px_premul(data: &mut [u8], off: usize, sr: u32, sg: u32, sb: u32, sa: u32) {
    if sa == 0 {
        return;
    }
    let inv = 255 - sa;
    data[off] = (sr + div255(u32::from(data[off]) * inv)).min(255) as u8;
    data[off + 1] = (sg + div255(u32::from(data[off + 1]) * inv)).min(255) as u8;
    data[off + 2] = (sb + div255(u32::from(data[off + 2]) * inv)).min(255) as u8;
    data[off + 3] = (sa + div255(u32::from(data[off + 3]) * inv)).min(255) as u8;
}

fn blend_px_premul_cov(data: &mut [u8], off: usize, pm: (u8, u8, u8, u8), cov: u32) {
    if cov == 0 || pm.3 == 0 {
        return;
    }
    if cov >= 255 {
        if pm.3 == 255 {
            data[off..off + 4].copy_from_slice(&[pm.0, pm.1, pm.2, 255]);
        } else {
            blend_px_premul(
                data,
                off,
                u32::from(pm.0),
                u32::from(pm.1),
                u32::from(pm.2),
                u32::from(pm.3),
            );
        }
        return;
    }
    let sa = div255(u32::from(pm.3) * cov);
    if sa == 0 {
        return;
    }
    blend_px_premul(
        data,
        off,
        div255(u32::from(pm.0) * cov),
        div255(u32::from(pm.1) * cov),
        div255(u32::from(pm.2) * cov),
        sa,
    );
}

fn lerp_u8_fp(a: u8, b: u8, tf: i32) -> u8 {
    ((i32::from(a) * (65536 - tf) + i32::from(b) * tf + 32768) >> 16).clamp(0, 255) as u8
}

fn lerp_rgba_fp(c0: (u8, u8, u8, u8), c1: (u8, u8, u8, u8), tf: i32) -> (u8, u8, u8, u8) {
    (
        lerp_u8_fp(c0.0, c1.0, tf),
        lerp_u8_fp(c0.1, c1.1, tf),
        lerp_u8_fp(c0.2, c1.2, tf),
        lerp_u8_fp(c0.3, c1.3, tf),
    )
}

fn rrect_cov(px: f32, py: f32, b: &RRectBounds) -> f32 {
    let cx = if px < b.x + b.r {
        b.x + b.r
    } else if px > b.x1 - b.r {
        b.x1 - b.r
    } else {
        return (px - b.x)
            .min(b.x1 - px)
            .min(py - b.y)
            .min(b.y1 - py)
            .clamp(-0.5, 0.5)
            + 0.5;
    };
    let cy = if py < b.y + b.r {
        b.y + b.r
    } else if py > b.y1 - b.r {
        b.y1 - b.r
    } else {
        return (px - b.x).min(b.x1 - px).clamp(-0.5, 0.5) + 0.5;
    };
    let (dx, dy) = (px - cx, py - cy);
    (0.5 - ((dx * dx + dy * dy).sqrt() - b.r)).clamp(0.0, 1.0)
}

fn fill_opaque_span(data: &mut [u8], off: usize, count: usize, rgb: (u8, u8, u8)) {
    let end = off + count * 4;
    if count == 0 || end > data.len() {
        return;
    }
    let pair = [rgb.0, rgb.1, rgb.2, 255, rgb.0, rgb.1, rgb.2, 255];
    let (pairs, rem) = data[off..end].as_chunks_mut::<8>();
    for chunk in pairs {
        *chunk = pair;
    }
    if rem.len() == 4 {
        rem.copy_from_slice(&pair[..4]);
    }
}

fn blend_cov_px(
    data: &mut [u8],
    off: usize,
    xi: usize,
    py: f32,
    b: &RRectBounds,
    pm: (u8, u8, u8, u8),
) {
    if pm.3 > 0 {
        let cov = (rrect_cov(xi as f32 + 0.5, py, b) * 255.0).round() as u32;
        blend_px_premul_cov(data, off, pm, cov);
    }
}

#[inline(never)]
pub(super) fn fill_v_grad_rrect_fast(
    pm: &mut PixmapMut<'_>,
    rect: [f32; 5],
    top: Color,
    bot: Color,
) {
    let Some(b) = rrect_bounds(pm, rect) else {
        return;
    };
    let (p0, p1) = (premul_u8(top), premul_u8(bot));
    let both_opaque = p0.3 == 255 && p1.3 == 255;
    let inv_h = 65536.0 / rect[3].max(1e-4);
    let left_cov = if b.ix0 < b.mid_x0 {
        (((b.ix0 as f32 + 1.0).min(b.x1) - b.x).clamp(0.0, 1.0) * 255.0).round() as u32
    } else {
        0
    };
    let right_cov = if b.mid_x1 < b.ix1 {
        ((b.x1 - b.mid_x1 as f32).clamp(0.0, 1.0) * 255.0).round() as u32
    } else {
        0
    };
    let mid_bytes = (b.mid_x1 - b.mid_x0) * 4;
    let data = pm.data_mut();
    let mut prev_mid: Option<((u8, u8, u8), usize)> = None;

    for yi in b.iy0..b.iy1 {
        let py = yi as f32 + 0.5;
        let pc = lerp_rgba_fp(
            p0,
            p1,
            (((py - b.y) * inv_h).round() as i32).clamp(0, 65536),
        );
        if pc.3 == 0 {
            continue;
        }
        let rgb = (pc.0, pc.1, pc.2);
        let row_off = yi * b.stride;
        let in_mid_y = py >= b.inner_y0 && py <= b.inner_y1;
        if in_mid_y && both_opaque {
            if b.ix0 < b.mid_x0 {
                blend_px_premul_cov(data, row_off + b.ix0 * 4, pc, left_cov);
            }
            if mid_bytes > 0 {
                let off = row_off + b.mid_x0 * 4;
                if let Some((prgb, poff)) = prev_mid {
                    if prgb == rgb && off + mid_bytes <= data.len() {
                        data.copy_within(poff..poff + mid_bytes, off);
                    } else {
                        fill_opaque_span(data, off, b.mid_x1 - b.mid_x0, rgb);
                        prev_mid = Some((rgb, off));
                    }
                } else {
                    fill_opaque_span(data, off, b.mid_x1 - b.mid_x0, rgb);
                    prev_mid = Some((rgb, off));
                }
            }
            if b.mid_x1 < b.ix1 {
                blend_px_premul_cov(data, row_off + b.mid_x1 * 4, pc, right_cov);
            }
            continue;
        }
        let (le, rs) = if in_mid_y {
            (b.mid_x0, b.mid_x1)
        } else {
            (b.inner_x0, b.inner_x1)
        };
        for xi in b.ix0..le {
            blend_cov_px(data, row_off + xi * 4, xi, py, &b, pc);
        }
        if le < rs {
            let ycov = if in_mid_y {
                255u32
            } else {
                (((py - b.y).min(b.y1 - py).min(0.5) + 0.5).clamp(0.0, 1.0) * 255.0).round() as u32
            };
            if ycov >= 255 && pc.3 == 255 {
                fill_opaque_span(data, row_off + le * 4, rs - le, rgb);
            } else if ycov > 0 {
                let (sr, sg, sb, sa) = if ycov >= 255 {
                    (
                        u32::from(pc.0),
                        u32::from(pc.1),
                        u32::from(pc.2),
                        u32::from(pc.3),
                    )
                } else {
                    (
                        div255(u32::from(pc.0) * ycov),
                        div255(u32::from(pc.1) * ycov),
                        div255(u32::from(pc.2) * ycov),
                        div255(u32::from(pc.3) * ycov),
                    )
                };
                if sa > 0 {
                    for xi in le..rs {
                        blend_px_premul(data, row_off + xi * 4, sr, sg, sb, sa);
                    }
                }
            }
        }
        for xi in rs..b.ix1 {
            blend_cov_px(data, row_off + xi * 4, xi, py, &b, pc);
        }
    }
}

#[inline(never)]
pub(super) fn fill_h_grad_rrect_fast(
    pm: &mut PixmapMut<'_>,
    rect: [f32; 5],
    left: Color,
    right: Color,
) {
    let Some(b) = rrect_bounds(pm, rect) else {
        return;
    };
    let (p0, p1) = (premul_u8(left), premul_u8(right));
    let both_opaque = p0.3 == 255 && p1.3 == 255;
    let inv_w = 1.0 / rect[2].max(1e-4);
    let dt_x = (inv_w * 65536.0).round() as i32;
    let t0_fp = ((b.ix0 as f32 + 0.5 - b.x) * inv_w * 65536.0).round() as i32;
    let mid_bytes = (b.mid_x1 - b.mid_x0) * 4;
    let mut cached_mid_row: Option<usize> = None;
    let data = pm.data_mut();

    for yi in b.iy0..b.iy1 {
        let py = yi as f32 + 0.5;
        let row_off = yi * b.stride;
        let in_mid_y = py >= b.inner_y0 && py <= b.inner_y1;
        let (le, rs) = if in_mid_y {
            (b.mid_x0, b.mid_x1)
        } else {
            (b.inner_x0, b.inner_x1)
        };
        let mut t_fp = t0_fp;
        for xi in b.ix0..le {
            blend_cov_px(
                data,
                row_off + xi * 4,
                xi,
                py,
                &b,
                lerp_rgba_fp(p0, p1, t_fp.clamp(0, 65536)),
            );
            t_fp += dt_x;
        }
        if le < rs {
            if in_mid_y && both_opaque {
                let off = row_off + b.mid_x0 * 4;
                if let Some(src) = cached_mid_row {
                    if off + mid_bytes <= data.len() {
                        data.copy_within(src..src + mid_bytes, off);
                    }
                } else {
                    for xi in le..rs {
                        let pc = lerp_rgba_fp(p0, p1, t_fp.clamp(0, 65536));
                        data[row_off + xi * 4..row_off + xi * 4 + 4]
                            .copy_from_slice(&[pc.0, pc.1, pc.2, 255]);
                        t_fp += dt_x;
                    }
                    cached_mid_row = Some(off);
                }
                t_fp = t0_fp + ((rs - b.ix0) as i32) * dt_x;
            } else {
                let ycov = if in_mid_y {
                    255u32
                } else {
                    (((py - b.y).min(b.y1 - py).min(0.5) + 0.5).clamp(0.0, 1.0) * 255.0).round()
                        as u32
                };
                for xi in le..rs {
                    let pc = lerp_rgba_fp(p0, p1, t_fp.clamp(0, 65536));
                    blend_px_premul_cov(data, row_off + xi * 4, pc, ycov);
                    t_fp += dt_x;
                }
            }
        }
        for xi in rs..b.ix1 {
            blend_cov_px(
                data,
                row_off + xi * 4,
                xi,
                py,
                &b,
                lerp_rgba_fp(p0, p1, t_fp.clamp(0, 65536)),
            );
            t_fp += dt_x;
        }
    }
}

#[inline(never)]
pub(super) fn fill_diag_grad_rrect_fast(
    pm: &mut PixmapMut<'_>,
    rect: [f32; 5],
    start: Color,
    end: Color,
) {
    let Some(b) = rrect_bounds(pm, rect) else {
        return;
    };
    let (p0, p1) = (premul_u8(start), premul_u8(end));
    let denom = (rect[2] * rect[2] + rect[3] * rect[3]).max(1e-4);
    let (wx, hy) = (rect[2] / denom, rect[3] / denom);
    let dt_x = (wx * 65536.0).round() as i32;
    let data = pm.data_mut();

    for yi in b.iy0..b.iy1 {
        let py = yi as f32 + 0.5;
        let ty = (py - b.y) * hy;
        if p0.3 >= p1.3 && ty >= 1.0 && p1.3 == 0 {
            continue;
        }
        let row_off = yi * b.stride;
        let in_mid_y = py >= b.inner_y0 && py <= b.inner_y1;
        let mut t_fp = (((b.ix0 as f32 + 0.5 - b.x) * wx + ty) * 65536.0).round() as i32;
        for xi in b.ix0..b.ix1 {
            if p1.3 == 0 && t_fp >= 65536 && dt_x > 0 {
                break;
            }
            let pc = lerp_rgba_fp(p0, p1, t_fp.clamp(0, 65536));
            if pc.3 > 0 {
                let cov = if in_mid_y && xi >= b.mid_x0 && xi < b.mid_x1 {
                    255u32
                } else {
                    (rrect_cov(xi as f32 + 0.5, py, &b) * 255.0).round() as u32
                };
                blend_px_premul_cov(data, row_off + xi * 4, pc, cov);
            }
            t_fp += dt_x;
        }
    }
}

#[inline(never)]
pub(super) fn stroke_top_rim_fast(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    r: f32,
    color: Color,
) {
    if !(x.is_finite()
        && y.is_finite()
        && w.is_finite()
        && r.is_finite()
        && r >= 0.0
        && w > r * 2.0)
    {
        return;
    }
    let pc = premul_u8(color);
    let yi = (y + 0.5).floor() as i32;
    let (pm_w, pm_h) = (pm.width() as usize, pm.height() as i32);
    if pc.3 == 0 || yi < 0 || yi >= pm_h {
        return;
    }
    let (ix0, ix1) = (
        (x + r).floor().max(0.0) as usize,
        (x + w - r).ceil().min(pm_w as f32).max(0.0) as usize,
    );
    let row_off = yi as usize * pm_w * 4;
    let (sr, sg, sb, sa) = (
        u32::from(pc.0),
        u32::from(pc.1),
        u32::from(pc.2),
        u32::from(pc.3),
    );
    let data = pm.data_mut();
    for xi in ix0..ix1 {
        blend_px_premul(data, row_off + xi * 4, sr, sg, sb, sa);
    }
}

fn v_edge_cols(edge: f32, pm_w: usize) -> [(usize, u32); 2] {
    let c0 = (edge - 0.5).floor() as i32;
    let mk = |c: i32| {
        if c < 0 || c >= pm_w as i32 {
            (0, 0)
        } else {
            let cov =
                ((1.0 - (c as f32 + 0.5 - edge).abs()).clamp(0.0, 1.0) * 255.0).round() as u32;
            (c as usize, cov)
        }
    };
    [mk(c0), mk(c0 + 1)]
}

#[inline(never)]
pub(super) fn stroke_v_grad_rrect_fast(
    pm: &mut PixmapMut<'_>,
    rect: [f32; 5],
    top: Color,
    bot: Color,
) {
    let [x, y, w, h, rad] = rect;
    if !(x.is_finite()
        && y.is_finite()
        && w.is_finite()
        && h.is_finite()
        && rad.is_finite()
        && w > 1.0
        && h > 1.0)
    {
        return;
    }
    let (x1, y1) = (x + w, y + h);
    if !x1.is_finite() || !y1.is_finite() {
        return;
    }
    let r = rad.clamp(0.0, (w * 0.5).min(h * 0.5));
    let (pm_w, pm_h) = (pm.width() as usize, pm.height() as usize);
    let (ix0, iy0) = (
        (x - 0.5).floor().max(0.0) as usize,
        (y - 0.5).floor().max(0.0) as usize,
    );
    let (ix1, iy1) = (
        (x1 + 0.5).ceil().min(pm_w as f32).max(0.0) as usize,
        (y1 + 0.5).ceil().min(pm_h as f32).max(0.0) as usize,
    );
    if ix0 >= ix1 || iy0 >= iy1 {
        return;
    }
    let (p0, p1) = (premul_u8(top), premul_u8(bot));
    let (inv_h, cx0, cx1) = (
        65536.0 / h.max(1e-4),
        (x + r).ceil().max(ix0 as f32).min(ix1 as f32) as usize,
        (x1 - r).floor().min(ix1 as f32).max(ix0 as f32) as usize,
    );
    let y_lo = y + r;
    let y_hi = (y1 - r).max(y_lo);
    let (cy0, cy1) = (y_lo.ceil(), y_hi.floor());
    let [l0, mut l1] = v_edge_cols(x, pm_w);
    let [mut r0, r1] = v_edge_cols(x1, pm_w);
    if l1.1 > 0 && r0.1 > 0 && l1.0 == r0.0 {
        l1.1 = (l1.1 + r0.1).min(255);
        r0.1 = 0;
    }
    let v_cols = [l0, l1, r0, r1];
    let (r_min, r_max) = ((r - 1.2).max(0.0), r + 1.2);
    let (r_min_sq, r_max_sq, stride) = (r_min * r_min, r_max * r_max, pm_w * 4);
    let cx1 = cx1.max(cx0);
    let data = pm.data_mut();

    for yi in iy0..iy1 {
        let py = yi as f32 + 0.5;
        let pc = lerp_rgba_fp(p0, p1, (((py - y) * inv_h).round() as i32).clamp(0, 65536));
        if pc.3 == 0 {
            continue;
        }
        let row_off = yi * stride;
        if py >= cy0 && py <= cy1 {
            for &(col, cov) in &v_cols {
                if cov > 0 {
                    blend_px_premul_cov(data, row_off + col * 4, pc, cov);
                }
            }
            continue;
        }
        let dy = py - py.clamp(y_lo, y_hi);
        let dy2 = dy * dy;
        for (range, cx_ref) in [(ix0..cx0, x + r), (cx1..ix1, x1 - r)] {
            for xi in range {
                let dx = xi as f32 + 0.5 - cx_ref;
                let d2 = dx * dx + dy2;
                if d2 >= r_min_sq && d2 <= r_max_sq {
                    let cov =
                        ((1.0 - (d2.sqrt() - r).abs()).clamp(0.0, 1.0) * 255.0).round() as u32;
                    blend_px_premul_cov(data, row_off + xi * 4, pc, cov);
                }
            }
        }
        if (py - y).abs() <= 1.0 || (y1 - py).abs() <= 1.0 {
            let cov = ((1.0 - (py - y).min(y1 - py).abs()).clamp(0.0, 1.0) * 255.0).round() as u32;
            let sa = div255(u32::from(pc.3) * cov);
            if sa > 0 {
                let (sr, sg, sb) = (
                    div255(u32::from(pc.0) * cov),
                    div255(u32::from(pc.1) * cov),
                    div255(u32::from(pc.2) * cov),
                );
                for xi in cx0..cx1 {
                    blend_px_premul(data, row_off + xi * 4, sr, sg, sb, sa);
                }
            }
        }
    }
}
