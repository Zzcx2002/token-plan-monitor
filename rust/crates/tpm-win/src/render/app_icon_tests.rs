use super::*;
use std::fs;
use std::path::Path;
use tiny_skia::Pixmap;

fn rel_luminance(rgb: (u8, u8, u8)) -> f64 {
    let ch = |c: u8| {
        let s = f64::from(c) / 255.0;
        if s <= 0.03928 {
            s / 12.92
        } else {
            ((s + 0.055) / 1.055).powf(2.4)
        }
    };
    0.2126 * ch(rgb.0) + 0.7152 * ch(rgb.1) + 0.0722 * ch(rgb.2)
}

fn contrast_ratio(a: (u8, u8, u8), b: (u8, u8, u8)) -> f64 {
    let (la, lb) = (rel_luminance(a), rel_luminance(b));
    (la.max(lb) + 0.05) / (la.min(lb) + 0.05)
}

fn parse_rgb(hex: &str) -> (u8, u8, u8) {
    let s = hex.trim_start_matches('#');
    let v = u32::from_str_radix(s, 16).unwrap_or(0);
    (
        ((v >> 16) & 0xFF) as u8,
        ((v >> 8) & 0xFF) as u8,
        (v & 0xFF) as u8,
    )
}

fn blend_rgb(fg: (u8, u8, u8), bg: (u8, u8, u8), alpha: f64) -> (u8, u8, u8) {
    let mix =
        |f: u8, b: u8| ((f64::from(f) * alpha) + (f64::from(b) * (1.0 - alpha))).round() as u8;
    (mix(fg.0, bg.0), mix(fg.1, bg.1), mix(fg.2, bg.2))
}

fn decode_png_rgba(path: &Path) -> Result<(u32, u32, Vec<u8>), String> {
    let bytes = fs::read(path).map_err(|e| format!("read {}: {e}", path.display()))?;
    let mut decoder = png::Decoder::new(bytes.as_slice());
    decoder.set_transformations(png::Transformations::normalize_to_color8());
    let mut reader = decoder
        .read_info()
        .map_err(|e| format!("png header {}: {e}", path.display()))?;
    let mut buf = vec![0u8; reader.output_buffer_size()];
    let info = reader
        .next_frame(&mut buf)
        .map_err(|e| format!("png frame {}: {e}", path.display()))?;
    if info.color_type != png::ColorType::Rgba {
        return Err(format!(
            "{}: expected RGBA, got {:?}",
            path.display(),
            info.color_type
        ));
    }
    Ok((info.width, info.height, buf[..info.buffer_size()].to_vec()))
}

#[test]
fn d46_wcag_light_body_dark_arc_glyph_and_soft_bevel_bounds() -> Result<(), String> {
    // Light body contrast >= 9.5:1 across all light backgrounds.
    for body_hex in ["#343A46", "#1E222B", "#2E3440", "#1F232C"] {
        let body = parse_rgb(body_hex);
        for bg_hex in ["#FFFFFF", "#F2F2F5", "#ECEEF2"] {
            let cr = contrast_ratio(body, parse_rgb(bg_hex));
            assert!(
                cr >= 9.5,
                "light body {body_hex} vs {bg_hex} CR={cr:.2}:1 < 9.5:1"
            );
        }
    }

    let dark_bgs = ["#18191D", "#1C1C1E", "#14161B"];
    // Dark arc (>= 5.0:1) using active arc midpoint / end / optical blue.
    for arc_hex in ["#4098F9", "#63B3FF", "#3898FF"] {
        let arc = parse_rgb(arc_hex);
        for bg_hex in dark_bgs {
            let cr = contrast_ratio(arc, parse_rgb(bg_hex));
            assert!(
                cr >= 5.0,
                "dark arc {arc_hex} vs {bg_hex} CR={cr:.2}:1 < 5.0:1"
            );
        }
    }

    // White "T" glyph >= 15.0:1 on all dark surfaces and master dark body stop.
    let glyph = parse_rgb("#F8FAFC");
    for bg_hex in ["#18191D", "#1C1C1E", "#14161B", "#1E222B"] {
        let cr = contrast_ratio(glyph, parse_rgb(bg_hex));
        assert!(
            cr >= 15.0,
            "glyph #F8FAFC vs {bg_hex} CR={cr:.2}:1 < 15.0:1"
        );
    }

    // Dark outer micro-bevel <= 2.2:1 (both analytical blend over bg and rendered perimeter mean).
    for bg_hex in dark_bgs {
        let bg = parse_rgb(bg_hex);
        let bevel_direct = blend_rgb((255, 255, 255), bg, 51.0 / 255.0);
        let direct_cr = contrast_ratio(bevel_direct, bg);
        assert!(
            direct_cr <= 2.2,
            "bevel top direct vs {bg_hex} CR={direct_cr:.2}:1 > 2.2:1"
        );

        for sz in [24u32, 64u32] {
            let mut pm = Pixmap::new(sz, sz).ok_or("Pixmap::new failed")?;
            pm.fill(Color::from_rgba8(bg.0, bg.1, bg.2, 255));
            draw_app_icon(&mut pm.as_mut(), 0.0, 0.0, sz as f32, AppIconStatus::Ok);
            let pad = if sz <= 26 {
                (0.8 * sz as f32 / 16.0).round() as u32
            } else {
                (52.0 * sz as f32 / 1024.0).round() as u32
            };
            let hi = sz - 1 - pad;
            let sample_cr = |x: u32, y: u32| -> Result<f64, String> {
                let p = pm.pixel(x, y).ok_or("edge pixel out of bounds")?;
                Ok(contrast_ratio((p.red(), p.green(), p.blue()), bg))
            };
            let mid = sz / 2;
            let top_cr = sample_cr(mid, pad)?;
            let bot_cr = sample_cr(mid, hi)?;
            let left_cr = sample_cr(pad, mid)?;
            let right_cr = sample_cr(hi, mid)?;
            let mean_cr = (top_cr + bot_cr + left_cr + right_cr) * 0.25;
            assert!(
                mean_cr <= 2.2,
                "sz={sz} vs {bg_hex} perimeter mean CR={mean_cr:.2}:1 > 2.2:1"
            );
            assert!(
                left_cr <= 2.2 && right_cr <= 2.2 && bot_cr <= 2.2,
                "sz={sz} vs {bg_hex} side/bot bevel too bright: L={left_cr:.2} R={right_cr:.2} B={bot_cr:.2}"
            );
        }
    }
    Ok(())
}

#[test]
fn d46_bevel_stroke_and_transparent_margin_invariants() -> Result<(), String> {
    assert!((app_icon_bevel_stroke_px(16.0) - 0.85).abs() < 1e-4);
    assert!(app_icon_bevel_stroke_px(20.0) <= 1.0);
    assert!(app_icon_bevel_stroke_px(24.0) <= 1.0);

    for sz in [16u32, 20, 24, 32, 48, 64, 128] {
        let mut pm = Pixmap::new(sz, sz).ok_or("Pixmap::new failed")?;
        draw_app_icon(&mut pm.as_mut(), 0.0, 0.0, sz as f32, AppIconStatus::Ok);
        let (mut min_x, mut max_x, mut min_y, mut max_y) = (sz, 0u32, sz, 0u32);
        for y in 0..sz {
            for x in 0..sz {
                if pm.pixel(x, y).is_some_and(|p| p.alpha() >= 128) {
                    min_x = min_x.min(x);
                    max_x = max_x.max(x);
                    min_y = min_y.min(y);
                    max_y = max_y.max(y);
                }
            }
        }
        let max_margin = (f64::from(sz) * 0.06).ceil() as u32;
        let right_margin = sz - 1 - max_x;
        let bot_margin = sz - 1 - max_y;
        assert!(
            min_x <= max_margin
                && right_margin <= max_margin
                && min_y <= max_margin
                && bot_margin <= max_margin,
            "sz={sz} margins ({min_x},{min_y},{right_margin},{bot_margin}) > {max_margin}"
        );
        if sz >= 32 {
            for i in 0..sz {
                assert_eq!(pm.pixel(i, 0).map(|p| p.alpha()), Some(0));
                assert_eq!(pm.pixel(i, sz - 1).map(|p| p.alpha()), Some(0));
                assert_eq!(pm.pixel(0, i).map(|p| p.alpha()), Some(0));
                assert_eq!(pm.pixel(sz - 1, i).map(|p| p.alpha()), Some(0));
            }
        }
        // Both optical and master profiles use a vertical 2-stop gradient body.
        let top_y = (f32::from(sz as u16) * 0.14).round() as u32;
        let bot_y = (f32::from(sz as u16) * 0.86).round() as u32;
        let sample_x = (f32::from(sz as u16) * 0.78).round() as u32;
        let top = pm.pixel(sample_x, top_y).ok_or("missing top body pixel")?;
        let bot = pm.pixel(sample_x, bot_y).ok_or("missing bot body pixel")?;
        let top_luma = u16::from(top.red()) + u16::from(top.green()) + u16::from(top.blue());
        let bot_luma = u16::from(bot.red()) + u16::from(bot.green()) + u16::from(bot.blue());
        assert!(
            top_luma > bot_luma,
            "sz={sz} expected vertical gradient top_luma={top_luma} > bot_luma={bot_luma}"
        );
    }
    Ok(())
}

#[test]
fn d46_svg_and_png_assets_have_zero_shadow_zero_steel_rim_and_margin_le_6pct() -> Result<(), String>
{
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
    let master_svg = fs::read_to_string(root.join("assets/brand/app_icon_master.svg"))
        .map_err(|e| e.to_string())?;
    let optical_svg = fs::read_to_string(root.join("assets/brand/app_icon_optical_16.svg"))
        .map_err(|e| e.to_string())?;
    let rs_src = include_str!("app_icon.rs");
    let radial = concat!("radial", "gradient");
    let steel = concat!("#7e", "8799");
    let shadow = concat!("fedrop", "shadow");
    for (label, text) in [
        ("app_icon_master.svg", master_svg.as_str()),
        ("app_icon_optical_16.svg", optical_svg.as_str()),
        ("app_icon.rs", rs_src),
    ] {
        let lower = text.to_ascii_lowercase();
        assert!(!lower.contains(steel), "{label} still contains steel rim");
        assert!(
            !lower.contains(shadow),
            "{label} still contains baked shadow filter"
        );
        assert!(
            !lower.contains("specleft") && !lower.contains("specright"),
            "{label} still contains x=512 split specular line"
        );
        assert!(!lower.contains(radial), "{label} must not use radial grad");
    }

    for (rel, exp_sz) in [
        ("assets/app.png", 512u32),
        ("assets/brand/app_icon_1024.png", 1024u32),
    ] {
        let (w, h, data) = decode_png_rgba(&root.join(rel))?;
        assert_eq!((w, h), (exp_sz, exp_sz), "{rel} wrong dimensions");
        let (mut min_x, mut max_x, mut min_y, mut max_y) = (w, 0u32, h, 0u32);
        for y in 0..h {
            for x in 0..w {
                let a = data[((y * w + x) * 4 + 3) as usize];
                if a >= 128 {
                    min_x = min_x.min(x);
                    max_x = max_x.max(x);
                    min_y = min_y.min(y);
                    max_y = max_y.max(y);
                }
            }
        }
        let max_m = (f64::from(exp_sz) * 0.06).ceil() as u32;
        assert!(
            min_x <= max_m
                && (w - 1 - max_x) <= max_m
                && min_y <= max_m
                && (h - 1 - max_y) <= max_m,
            "{rel} margins ({min_x},{min_y},{},{}) > {max_m}",
            w - 1 - max_x,
            h - 1 - max_y
        );
        // Zero baked drop shadow bleed outside the squircle body.
        let top_shadow_a = data[((4 * w + w / 2) * 4 + 3) as usize];
        let bot_shadow_a = data[(((h - 5) * w + w / 2) * 4 + 3) as usize];
        assert_eq!(top_shadow_a, 0, "{rel} baked shadow bleed at top");
        assert_eq!(bot_shadow_a, 0, "{rel} baked shadow bleed at bottom");
    }
    Ok(())
}

#[test]
fn all_five_statuses_render_distinct_6oclock_dots_without_occluding_t() -> Result<(), String> {
    // Verify master rendered vertical gap between "T" stem bottom and 6 o'clock dot top >= 60/1024.
    let mut pm256 = Pixmap::new(256, 256).ok_or("Pixmap::new(256) failed")?;
    draw_app_icon(&mut pm256.as_mut(), 0.0, 0.0, 256.0, AppIconStatus::Ok);
    let mut t_bot = 0u32;
    let mut dot_top = 256u32;
    for y in 120..220 {
        if let Some(p) = pm256.pixel(128, y) {
            if p.red() > 230 && p.green() > 230 && p.blue() > 230 {
                t_bot = y;
            }
            if p.green() > 160 && p.red() < 100 && p.blue() < 120 {
                dot_top = dot_top.min(y);
            }
        }
    }
    assert!(
        dot_top.saturating_sub(t_bot) * 4 >= 60,
        "master T-to-dot gap too small: t_bot={t_bot}, dot_top={dot_top}"
    );
    let statuses = [
        AppIconStatus::Ok,
        AppIconStatus::Warning,
        AppIconStatus::Error,
        AppIconStatus::Active,
        AppIconStatus::Muted,
    ];
    for sz in [16u32, 24u32, 32u32, 64u32] {
        let mut seen = Vec::new();
        let mut ref_t: Option<(u8, u8, u8)> = None;
        for status in statuses {
            let (top, bot) = status_dot_colors(status);
            let expected = if sz > 26 && (42.0 * sz as f32 / 1024.0).max(1.2) >= 2.0 {
                (
                    ((u16::from(top.0) + u16::from(bot.0)) / 2) as u8,
                    ((u16::from(top.1) + u16::from(bot.1)) / 2) as u8,
                    ((u16::from(top.2) + u16::from(bot.2)) / 2) as u8,
                )
            } else {
                top
            };
            let mut pm = Pixmap::new(sz, sz).ok_or("Pixmap::new failed")?;
            draw_app_icon(&mut pm.as_mut(), 0.0, 0.0, sz as f32, status);
            let (tx, ty, dx, dy) = if sz <= 26 {
                let u = sz as f32 / 16.0;
                (
                    (8.0 * u) as u32,
                    (8.0 * u) as u32,
                    (8.0 * u) as u32,
                    (12.6 * u) as u32,
                )
            } else {
                let u = sz as f32 / 1024.0;
                (
                    (512.0 * u) as u32,
                    (520.0 * u) as u32,
                    (512.0 * u) as u32,
                    (754.0 * u) as u32,
                )
            };
            let t_px = pm.pixel(tx, ty).ok_or("missing T stem pixel")?;
            let t_rgb = (t_px.red(), t_px.green(), t_px.blue());
            if sz <= 26 {
                assert!(
                    t_rgb.0 >= 190 && t_rgb.1 >= 190 && t_rgb.2 >= 190,
                    "sz={sz} {status:?} dim T stem {t_rgb:?}"
                );
            } else {
                assert_eq!(
                    t_rgb,
                    (0xF8, 0xFA, 0xFC),
                    "sz={sz} {status:?} occluded T stem"
                );
            }
            if let Some(prev) = ref_t {
                assert_eq!(t_rgb, prev, "sz={sz} {status:?} changed T stem pixel");
            } else {
                ref_t = Some(t_rgb);
            }
            let d_px = pm.pixel(dx, dy).ok_or("missing dot pixel")?;
            let got = (d_px.red(), d_px.green(), d_px.blue());
            assert!(
                (i16::from(got.0) - i16::from(expected.0)).abs() <= 20
                    && (i16::from(got.1) - i16::from(expected.1)).abs() <= 20
                    && (i16::from(got.2) - i16::from(expected.2)).abs() <= 20,
                "sz={sz} {status:?} dot={got:?} expected~={expected:?}"
            );
            assert!(!seen.contains(&got), "sz={sz} duplicate dot color {got:?}");
            seen.push(got);
        }
    }
    Ok(())
}
