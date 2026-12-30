#![forbid(unsafe_code)]

//! Symmetric premultiplied area-box downsampler and borderless circular badge helper
//! (extracted from `brand_icons.rs` to keep it `<= 600 LOC`).

use tiny_skia::{Color, Pixmap, PixmapMut, PixmapPaint, Transform};

use super::canvas::fill_rounded_rect;

pub(super) struct EmbeddedBrandIcon {
    pub(super) key: &'static str,
    pub(super) png_bytes: &'static [u8],
}

pub(super) const EMBEDDED_ICONS: &[EmbeddedBrandIcon] = &[
    EmbeddedBrandIcon {
        key: "antigravity",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/antigravity.png"),
    },
    EmbeddedBrandIcon {
        key: "bailian",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/bailian.png"),
    },
    EmbeddedBrandIcon {
        key: "claude",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/claude.png"),
    },
    EmbeddedBrandIcon {
        key: "claude_code",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/claude_code.png"),
    },
    EmbeddedBrandIcon {
        key: "cline",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/cline.png"),
    },
    EmbeddedBrandIcon {
        key: "cline_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/cline_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "codex",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/codex.png"),
    },
    EmbeddedBrandIcon {
        key: "codex_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/codex_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "cursor",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/cursor.png"),
    },
    EmbeddedBrandIcon {
        key: "cursor_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/cursor_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "deepseek",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/deepseek.png"),
    },
    EmbeddedBrandIcon {
        key: "doubao",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/doubao.png"),
    },
    EmbeddedBrandIcon {
        key: "gemini",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/gemini.png"),
    },
    EmbeddedBrandIcon {
        key: "gemini_cli",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/gemini_cli.png"),
    },
    EmbeddedBrandIcon {
        key: "gemini_cli_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/gemini_cli_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "github_copilot",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/github_copilot.png"),
    },
    EmbeddedBrandIcon {
        key: "github_copilot_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/github_copilot_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "glm",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/glm.png"),
    },
    EmbeddedBrandIcon {
        key: "hermes",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/hermes.png"),
    },
    EmbeddedBrandIcon {
        key: "hermes_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/hermes_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "kimi",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/kimi.png"),
    },
    EmbeddedBrandIcon {
        key: "kimi_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/kimi_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "kiro",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/kiro.png"),
    },
    EmbeddedBrandIcon {
        key: "kiro_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/kiro_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "minimax",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/minimax.png"),
    },
    EmbeddedBrandIcon {
        key: "openai",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/openai.png"),
    },
    EmbeddedBrandIcon {
        key: "openai_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/openai_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "openclaw",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/openclaw.png"),
    },
    EmbeddedBrandIcon {
        key: "openclaw_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/openclaw_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "opencode",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/opencode.png"),
    },
    EmbeddedBrandIcon {
        key: "opencode_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/opencode_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "orca",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/orca.png"),
    },
    EmbeddedBrandIcon {
        key: "orca_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/orca_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "qoder",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/qoder.png"),
    },
    EmbeddedBrandIcon {
        key: "qoder_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/qoder_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "qwen",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/qwen.png"),
    },
    EmbeddedBrandIcon {
        key: "qwen_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/qwen_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "roo_code",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/roo_code.png"),
    },
    EmbeddedBrandIcon {
        key: "roo_code_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/roo_code_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "trae",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/trae.png"),
    },
    EmbeddedBrandIcon {
        key: "trae_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/trae_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "volcengine",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/volcengine.png"),
    },
    EmbeddedBrandIcon {
        key: "windsurf",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/windsurf.png"),
    },
    EmbeddedBrandIcon {
        key: "windsurf_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/windsurf_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "xiaomi_mimo",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/xiaomi_mimo.png"),
    },
    EmbeddedBrandIcon {
        key: "xiaomi_mimo_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/xiaomi_mimo_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "zcode",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/zcode.png"),
    },
    EmbeddedBrandIcon {
        key: "zcode_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/zcode_dark.png"),
    },
];

/// Explicit `tpm-win` alias overrides reusing `deepseek.png` for `dsh`.
pub(super) fn brand_icon_alias_override(id: &str) -> Option<&'static str> {
    match id.trim().to_ascii_lowercase().as_str() {
        "dsh" | "deepseek_harness" | "deepseek-harness" | "local_dsh_log" => Some("deepseek"),
        _ => None,
    }
}

pub(super) fn decode_png_premul(bytes: &[u8]) -> Option<Pixmap> {
    let mut decoder = png::Decoder::new(bytes);
    decoder.set_transformations(png::Transformations::normalize_to_color8());
    let mut reader = decoder.read_info().ok()?;
    let mut buf = vec![0u8; reader.output_buffer_size()];
    let info = reader.next_frame(&mut buf).ok()?;
    let data = &buf[..info.buffer_size()];
    let mut pm = Pixmap::new(info.width, info.height)?;
    let out = pm.data_mut();
    match info.color_type {
        png::ColorType::Rgba => {
            for (d, s) in out
                .as_chunks_mut::<4>()
                .0
                .iter_mut()
                .zip(data.as_chunks::<4>().0.iter())
            {
                let a = s[3] as u16;
                d[0] = ((s[0] as u16 * a + 127) / 255) as u8;
                d[1] = ((s[1] as u16 * a + 127) / 255) as u8;
                d[2] = ((s[2] as u16 * a + 127) / 255) as u8;
                d[3] = s[3];
            }
        }
        png::ColorType::Rgb => {
            for (d, s) in out
                .as_chunks_mut::<4>()
                .0
                .iter_mut()
                .zip(data.as_chunks::<3>().0.iter())
            {
                d[0] = s[0];
                d[1] = s[1];
                d[2] = s[2];
                d[3] = 255;
            }
        }
        png::ColorType::GrayscaleAlpha => {
            for (d, s) in out
                .as_chunks_mut::<4>()
                .0
                .iter_mut()
                .zip(data.as_chunks::<2>().0.iter())
            {
                let a = s[1] as u16;
                let g = ((s[0] as u16 * a + 127) / 255) as u8;
                d[0] = g;
                d[1] = g;
                d[2] = g;
                d[3] = s[1];
            }
        }
        png::ColorType::Grayscale => {
            for (d, &g) in out.as_chunks_mut::<4>().0.iter_mut().zip(data.iter()) {
                d[0] = g;
                d[1] = g;
                d[2] = g;
                d[3] = 255;
            }
        }
        png::ColorType::Indexed => return None,
    }
    Some(pm)
}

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

pub(super) fn draw_openclaw_shaped_into(
    dst: &mut PixmapMut<'_>,
    src: &Pixmap,
    is_dark: bool,
    circular: bool,
    x: f32,
    y: f32,
    size: f32,
) {
    let paint = PixmapPaint {
        opacity: 1.0,
        blend_mode: tiny_skia::BlendMode::SourceOver,
        quality: tiny_skia::FilterQuality::Bilinear,
    };
    let (inner, off) = if is_dark && circular {
        let pad = 0.5;
        let d = (size - pad * 2.0).max(1.0);
        fill_rounded_rect(
            dst,
            x + pad,
            y + pad,
            d,
            d,
            d * 0.5,
            Color::from_rgba8(255, 255, 255, 90),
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

#[cfg(test)]
mod tests {
    use super::*;

    fn srgb_lin(c: u8) -> f64 {
        let v = c as f64 / 255.0;
        if v <= 0.04045 {
            v / 12.92
        } else {
            ((v + 0.055) / 1.055).powf(2.4)
        }
    }

    fn contrast_ratio(a: (u8, u8, u8), b: (u8, u8, u8)) -> f64 {
        let lum = |c: (u8, u8, u8)| {
            0.2126 * srgb_lin(c.0) + 0.7152 * srgb_lin(c.1) + 0.0722 * srgb_lin(c.2)
        };
        let (hi, lo) = (lum(a).max(lum(b)), lum(a).min(lum(b)));
        (hi + 0.05) / (lo + 0.05)
    }

    #[test]
    fn openclaw_dark_backing_meets_wcag_3_to_1_on_l0_and_l1() {
        let Some(src) = Pixmap::new(16, 16) else {
            panic!("Pixmap::new failed");
        };
        let dark_stops = [
            tpm_core::presentation::DARK_PALETTE.island_surface,
            tpm_core::presentation::DARK_PALETTE.surface,
            "#1F2024",
            tpm_core::presentation::DARK_PALETTE.card_bottom,
            tpm_core::presentation::DARK_PALETTE.card,
            tpm_core::presentation::DARK_PALETTE.card_top,
            tpm_core::presentation::DARK_PALETTE.card_elevated,
            tpm_core::presentation::DARK_PALETTE.hover,
        ];
        for hex in dark_stops {
            let Some(bg) = tpm_core::presentation::parse_hex_rgb(hex) else {
                panic!("invalid dark stop hex: {hex}");
            };
            let Some(mut pm) = Pixmap::new(40, 40) else {
                panic!("Pixmap::new failed");
            };
            pm.fill(Color::from_rgba8(bg.0, bg.1, bg.2, 255));
            draw_openclaw_shaped_into(&mut pm.as_mut(), &src, true, true, 0.0, 0.0, 40.0);
            let sample = pm.pixel(2, 20);
            assert!(sample.is_some(), "backing sample pixel in bounds");
            if let Some(px) = sample {
                let cr = contrast_ratio((px.red(), px.green(), px.blue()), bg);
                assert!(
                    cr >= 3.024,
                    "openclaw dark backing CR={cr:.3} < 3.024 on {hex} {bg:?}"
                );
            }
        }
        // No harsh 1px outer ring: verify borderless fill alpha (~90) on a transparent canvas.
        let Some(mut pm_alpha) = Pixmap::new(40, 40) else {
            panic!("Pixmap::new failed");
        };
        draw_openclaw_shaped_into(&mut pm_alpha.as_mut(), &src, true, true, 0.0, 0.0, 40.0);
        assert_eq!(pm_alpha.pixel(0, 0).map(|p| p.alpha()), Some(0));
        if let Some(edge) = pm_alpha.pixel(20, 2) {
            assert!(
                (86..=94).contains(&edge.alpha()),
                "expected borderless circular backing alpha ~90, got {}",
                edge.alpha()
            );
        }
    }

    #[test]
    fn all_seven_plus_one_brand_icons_meet_wcag_3_to_1_on_both_themes() -> Result<(), String> {
        let pool = super::super::brand_icons::BrandIconPool::global();
        let ids = [
            "openclaw",
            "qoder",
            "qwen",
            "trae",
            "codex",
            "gemini_cli",
            "kiro",
            "volcengine",
        ];
        let light_bgs = [(255u8, 255, 255), (0xF2, 0xF2, 0xF5)];
        let dark_bgs = [(0x25u8, 0x26, 0x2B), (0x14, 0x16, 0x1B)];

        let avg_rgb_and_border = |pm: &Pixmap| -> ((u8, u8, u8), f64) {
            let (w, h) = (pm.width(), pm.height());
            let data = pm.data();
            let (mut r_sum, mut g_sum, mut b_sum, mut w_sum) = (0.0_f64, 0.0, 0.0, 0.0);
            let (mut bdr_op, mut bdr_tot) = (0u32, 0u32);
            for y in 0..h {
                for x in 0..w {
                    let i = ((y * w + x) * 4) as usize;
                    let a = data[i + 3];
                    if x == 0 || x + 1 == w || y == 0 || y + 1 == h {
                        bdr_tot += 1;
                        if a >= 64 {
                            bdr_op += 1;
                        }
                    }
                    if a >= 64 {
                        let af = f64::from(a);
                        // Un-premultiply before averaging.
                        r_sum += f64::from(data[i]) * 255.0;
                        g_sum += f64::from(data[i + 1]) * 255.0;
                        b_sum += f64::from(data[i + 2]) * 255.0;
                        w_sum += af;
                    }
                }
            }
            let avg = if w_sum > 0.0 {
                (
                    (r_sum / w_sum).round().clamp(0.0, 255.0) as u8,
                    (g_sum / w_sum).round().clamp(0.0, 255.0) as u8,
                    (b_sum / w_sum).round().clamp(0.0, 255.0) as u8,
                )
            } else {
                (0, 0, 0)
            };
            (avg, f64::from(bdr_op) / f64::from(bdr_tot.max(1)) * 100.0)
        };

        for id in ids {
            for (is_dark, bgs) in [(false, &light_bgs), (true, &dark_bgs)] {
                let pm = pool
                    .get(id, is_dark)
                    .ok_or_else(|| format!("missing icon {id} is_dark={is_dark}"))?;
                let (avg, bdr_pct) = avg_rgb_and_border(pm);
                assert!(
                    bdr_pct <= 15.0,
                    "{id} is_dark={is_dark} harsh border opaque={bdr_pct:.1}% > 15%"
                );
                for &bg in bgs {
                    let cr = contrast_ratio(avg, bg);
                    assert!(
                        cr >= 3.0,
                        "{id} is_dark={is_dark} avg={avg:?} vs {bg:?} CR={cr:.2}:1 < 3.0:1"
                    );
                }
                let mut dst = Pixmap::new(16, 16).ok_or("Pixmap::new(16,16) failed")?;
                assert!(pool.draw_into(&mut dst.as_mut(), id, is_dark, 0.0, 0.0, 16.0));
                assert_eq!(
                    dst.pixel(0, 0).map(|p| p.alpha()),
                    Some(0),
                    "{id} is_dark={is_dark} 16px corner must be transparent"
                );
                assert!(
                    dst.data().as_chunks::<4>().0.iter().any(|px| px[3] > 0),
                    "{id} is_dark={is_dark} 16px rendered empty"
                );
            }
        }
        Ok(())
    }
}
