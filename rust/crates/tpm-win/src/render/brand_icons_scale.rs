#![forbid(unsafe_code)]

//! Symmetric premultiplied area-box downsampler and dark-mode badge helper for `openclaw`
//! (extracted from `brand_icons.rs` to keep it `<= 600 LOC`).

use tiny_skia::{Color, Pixmap, PixmapMut, PixmapPaint, Transform};

use super::canvas::{fill_rounded_rect, stroke_rounded_rect};

/// Premultiplied area-box downsampler preserving horizontal symmetry (e.g. `openclaw` pupils at `16dp`).
pub(super) fn downsample_box_premul(src: &Pixmap, dst_w: u32, dst_h: u32) -> Option<Pixmap> {
    let sw = src.width();
    let sh = src.height();
    let dw = dst_w.max(1);
    let dh = dst_h.max(1);
    if sw == 0 || sh == 0 {
        return None;
    }
    let mut out = Pixmap::new(dw, dh)?;
    let sdata = src.data();
    let odata = out.data_mut();
    let rx = sw as f32 / dw as f32;
    let ry = sh as f32 / dh as f32;
    for y in 0..dh {
        let y0 = (y as f32 * ry).floor() as u32;
        let y1 = (((y + 1) as f32 * ry).ceil() as u32).clamp(y0 + 1, sh);
        for x in 0..dw {
            let x0 = (x as f32 * rx).floor() as u32;
            let x1 = (((x + 1) as f32 * rx).ceil() as u32).clamp(x0 + 1, sw);
            let mut sum = [0.0_f32; 4];
            let mut w_tot = 0.0_f32;
            for sy in y0..y1 {
                let wy =
                    ((sy + 1) as f32).min((y + 1) as f32 * ry) - (sy as f32).max(y as f32 * ry);
                if wy <= 0.0 {
                    continue;
                }
                for sx in x0..x1 {
                    let wx =
                        ((sx + 1) as f32).min((x + 1) as f32 * rx) - (sx as f32).max(x as f32 * rx);
                    if wx <= 0.0 {
                        continue;
                    }
                    let w = wx * wy;
                    let idx = ((sy * sw + sx) * 4) as usize;
                    for c in 0..4 {
                        sum[c] += sdata[idx + c] as f32 * w;
                    }
                    w_tot += w;
                }
            }
            if w_tot > 0.0 {
                let oi = ((y * dw + x) * 4) as usize;
                let a = (sum[3] / w_tot).round().clamp(0.0, 255.0) as u8;
                odata[oi] = (sum[0] / w_tot).round().clamp(0.0, a as f32) as u8;
                odata[oi + 1] = (sum[1] / w_tot).round().clamp(0.0, a as f32) as u8;
                odata[oi + 2] = (sum[2] / w_tot).round().clamp(0.0, a as f32) as u8;
                odata[oi + 3] = a;
            }
        }
    }
    Some(out)
}

/// Draw `openclaw` with symmetric area-box downsampling and optional dark-mode rounded backing.
pub(super) fn draw_openclaw_into(
    dst: &mut PixmapMut<'_>,
    src: &Pixmap,
    is_dark: bool,
    x: f32,
    y: f32,
    size: f32,
) {
    let paint = PixmapPaint {
        opacity: 1.0,
        blend_mode: tiny_skia::BlendMode::SourceOver,
        quality: tiny_skia::FilterQuality::Bilinear,
    };
    let (inner, off) = if is_dark {
        let pad = 0.5;
        let radius = (size * 0.28).round();
        fill_rounded_rect(
            dst,
            x + pad,
            y + pad,
            size - pad * 2.0,
            size - pad * 2.0,
            radius,
            Color::from_rgba8(255, 255, 255, 36),
        );
        stroke_rounded_rect(
            dst,
            x + pad,
            y + pad,
            size - pad * 2.0,
            size - pad * 2.0,
            radius,
            1.0,
            Color::from_rgba8(255, 255, 255, 46),
        );
        let inn = size * 0.80;
        (inn, (size - inn) * 0.5)
    } else {
        (size, 0.0)
    };
    let dst_px = (inner.round() as u32).max(1);
    if src.width() >= dst_px.saturating_mul(2) {
        if let Some(down) = downsample_box_premul(src, dst_px, dst_px) {
            let blit = PixmapPaint {
                opacity: 1.0,
                blend_mode: tiny_skia::BlendMode::SourceOver,
                quality: tiny_skia::FilterQuality::Nearest,
            };
            dst.draw_pixmap(
                (x + off).round() as i32,
                (y + off).round() as i32,
                down.as_ref(),
                &blit,
                Transform::identity(),
                None,
            );
            return;
        }
    }
    dst.draw_pixmap(
        0,
        0,
        src.as_ref(),
        &paint,
        Transform::from_scale(inner / src.width() as f32, inner / src.height() as f32)
            .post_translate(x + off, y + off),
        None,
    );
}
