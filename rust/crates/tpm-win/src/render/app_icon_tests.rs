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

fn alpha_bbox(w: u32, h: u32, rgba: &[u8]) -> Option<(u32, u32, u32, u32)> {
    let (mut min_x, mut min_y, mut max_x, mut max_y) = (w, h, 0u32, 0u32);
    let mut found = false;
    for y in 0..h {
        for x in 0..w {
            if rgba[((y * w + x) * 4 + 3) as usize] > 0 {
                found = true;
                min_x = min_x.min(x);
                min_y = min_y.min(y);
                max_x = max_x.max(x + 1);
                max_y = max_y.max(y + 1);
            }
        }
    }
    found.then_some((min_x, min_y, max_x, max_y))
}

fn edge_max_alpha(w: u32, h: u32, rgba: &[u8]) -> u8 {
    let mut m = 0u8;
    for x in 0..w {
        m = m.max(rgba[(x * 4 + 3) as usize]);
        m = m.max(rgba[(((h - 1) * w + x) * 4 + 3) as usize]);
    }
    for y in 0..h {
        m = m.max(rgba[((y * w) * 4 + 3) as usize]);
        m = m.max(rgba[((y * w + w - 1) * 4 + 3) as usize]);
    }
    m
}

fn assert_svg_e_glass_redlines(label: &str, text: &str) {
    let lower = text.to_ascii_lowercase();
    for banned in [
        "stroke=",
        "stroke:",
        "radialgradient",
        "<filter",
        "fedropshadow",
        "<mask",
        "<clippath",
        "#7e8799",
        "specleft",
        "specright",
    ] {
        assert!(
            !lower.contains(banned),
            "{label} contains forbidden {banned}"
        );
    }
    assert!(!text.contains('\u{2192}'), "{label} contains U+2192");
    let mut rest = text;
    let mut grad_count = 0usize;
    while let Some(pos) = rest.find("<linearGradient") {
        grad_count += 1;
        let after = &rest[pos..];
        let Some(end) = after.find("</linearGradient>") else {
            panic!("{label} unclosed linearGradient #{grad_count}");
        };
        let block = &after[..end];
        let stops = block.matches("<stop ").count();
        assert_eq!(
            stops, 2,
            "{label} linearGradient #{grad_count} stops={stops}"
        );
        rest = &after[end + "</linearGradient>".len()..];
    }
}

#[test]
fn d64f_four_surface_borderless_and_mono_contrast_bounds() {
    for (hex, bg, min_cr) in [
        ("#2080C9", "#F2F2F5", 3.5),
        ("#1577B0", "#F2F2F5", 4.0),
        ("#2080C9", "#FFFFFF", 3.8),
        ("#1577B0", "#FFFFFF", 4.4),
        ("#2080C9", "#1C1C1E", 3.48),
        ("#1577B0", "#1C1C1E", 3.1),
        ("#2080C9", "#14161B", 3.70),
        ("#1577B0", "#14161B", 3.60),
        ("#3681CE", "#14161B", 4.40),
        ("#1F7CAC", "#14161B", 3.85),
        ("#F2FCFF", "#14161B", 17.0),
        ("#9CEDFB", "#14161B", 13.5),
        ("#14161B", "#FFFFFF", 18.0),
        ("#14161B", "#F2F2F5", 16.0),
        ("#F4F6FA", "#1C1C1E", 15.7),
        ("#F4F6FA", "#14161B", 16.7),
    ] {
        let cr = contrast_ratio(parse_rgb(hex), parse_rgb(bg));
        assert!(cr >= min_cr, "{hex} vs {bg}: CR={cr:.2} < {min_cr:.2}");
    }
}

#[test]
fn d64f_render_bbox_edge_alpha_and_variant_separation() -> Result<(), String> {
    for sz in [16u32, 20, 24, 32, 48, 64, 128, 256] {
        let mut pm = Pixmap::new(sz, sz).ok_or("Pixmap::new")?;
        draw_app_icon(&mut pm.as_mut(), 0.0, 0.0, sz as f32, AppIconStatus::Ok);
        assert_eq!(edge_max_alpha(sz, sz, pm.data()), 0, "sz={sz} edge alpha");
        let bbox = alpha_bbox(sz, sz, pm.data()).ok_or("blank icon")?;
        if sz == 256 {
            assert_eq!(bbox, (22, 22, 234, 234), "256px bbox={bbox:?}");
        } else if sz == 16 {
            assert_eq!(bbox, (1, 1, 15, 15), "16px bbox={bbox:?}");
        }
        // Center of frosted "T" stem stays bright across every size.
        let mid = sz / 2;
        let t = pm.pixel(mid, mid).ok_or("missing T pixel")?;
        assert!(
            t.red() >= 200 && t.green() >= 220 && t.blue() >= 235,
            "sz={sz} center T dim: ({},{},{})",
            t.red(),
            t.green(),
            t.blue()
        );
        // Upper liquid-glass dome region is brighter than lower base.
        let sx = (sz as f32 * 0.78).round() as u32;
        let top = pm
            .pixel(sx, (sz as f32 * 0.16).round() as u32)
            .ok_or("top")?;
        let bot = pm
            .pixel(sx, (sz as f32 * 0.84).round() as u32)
            .ok_or("bot")?;
        let top_sum = u16::from(top.red()) + u16::from(top.green()) + u16::from(top.blue());
        let bot_sum = u16::from(bot.red()) + u16::from(bot.green()) + u16::from(bot.blue());
        assert!(
            top_sum > bot_sum,
            "sz={sz} dome {top_sum} <= base {bot_sum}"
        );
    }

    let mut light = Pixmap::new(64, 64).ok_or("light pm")?;
    let mut deep = Pixmap::new(64, 64).ok_or("deep pm")?;
    draw_app_icon_variant(
        &mut light.as_mut(),
        0.0,
        0.0,
        64.0,
        AppIconVariant::ClearLight,
    );
    draw_app_icon_variant(&mut deep.as_mut(), 0.0, 0.0, 64.0, AppIconVariant::Deep);
    let lp = light.pixel(14, 34).ok_or("light px")?;
    let dp = deep.pixel(14, 34).ok_or("deep px")?;
    assert!(
        lp.green() > dp.green() + 30,
        "ClearLight and Deep must differ"
    );
    Ok(())
}

#[test]
fn d64f_svg_png_and_ico_assets_meet_redlines() -> Result<(), String> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
    let master_svg = fs::read_to_string(root.join("assets/brand/app_icon_master.svg"))
        .map_err(|e| e.to_string())?;
    let opt_svg = fs::read_to_string(root.join("assets/brand/app_icon_optical_16.svg"))
        .map_err(|e| e.to_string())?;
    assert_svg_e_glass_redlines("app_icon_master.svg", &master_svg);
    assert_svg_e_glass_redlines("app_icon_optical_16.svg", &opt_svg);

    let rs_src = include_str!("app_icon.rs");
    let paths_src = include_str!("app_icon_paths.rs");
    for (label, src) in [("app_icon.rs", rs_src), ("app_icon_paths.rs", paths_src)] {
        assert!(!src.contains(".stroke_path("), "{label} uses stroke_path");
        assert!(
            !src.to_ascii_lowercase()
                .contains(concat!("radial", "gradient")),
            "{label} uses radial gradient"
        );
    }

    let mut eg_count = 0usize;
    for entry in fs::read_dir(root.join("assets/brand/e_glass")).map_err(|e| e.to_string())? {
        let p = entry.map_err(|e| e.to_string())?.path();
        if p.extension().is_some_and(|e| e == "svg") {
            eg_count += 1;
            let text = fs::read_to_string(&p).map_err(|e| e.to_string())?;
            assert_svg_e_glass_redlines(&p.display().to_string(), &text);
        }
    }
    assert_eq!(eg_count, 15);

    let mut ic_count = 0usize;
    for entry in
        fs::read_dir(root.join("macos-app/Resources/icon_composer")).map_err(|e| e.to_string())?
    {
        let p = entry.map_err(|e| e.to_string())?.path();
        if p.extension().is_some_and(|e| e == "svg") {
            ic_count += 1;
            let text = fs::read_to_string(&p).map_err(|e| e.to_string())?;
            assert_svg_e_glass_redlines(&p.display().to_string(), &text);
        }
    }
    assert_eq!(ic_count, 7);

    let p512_path = root.join("assets/app.png");
    assert!(fs::metadata(&p512_path).map_err(|e| e.to_string())?.len() <= 40960);
    for (rel, exp_sz, exp_bbox) in [
        ("assets/app.png", 512u32, (44, 44, 468, 468)),
        (
            "assets/brand/app_icon_1024.png",
            1024u32,
            (88, 88, 936, 936),
        ),
    ] {
        let (w, h, rgba) = decode_png_rgba(&root.join(rel))?;
        assert_eq!((w, h), (exp_sz, exp_sz), "{rel} dims");
        assert_eq!(edge_max_alpha(w, h, &rgba), 0, "{rel} edge alpha");
        assert_eq!(alpha_bbox(w, h, &rgba), Some(exp_bbox), "{rel} bbox");
    }

    let ico = fs::read(root.join("assets/app.ico")).map_err(|e| e.to_string())?;
    assert!(ico.len() <= 65536, "app.ico bytes={} > 65536", ico.len());
    let count = u16::from_le_bytes([ico[4], ico[5]]);
    assert_eq!(count, 9, "app.ico frame count");
    Ok(())
}

#[test]
fn d64f_tray_mono_t_has_no_frame_and_no_double_dots() -> Result<(), String> {
    for (on_dark, exp) in [
        (false, (0x14u8, 0x16u8, 0x1Bu8)),
        (true, (0xF4, 0xF6, 0xFA)),
    ] {
        let mut pm = Pixmap::new(16, 16).ok_or("mono pm")?;
        draw_tray_mono_t(&mut pm.as_mut(), 0.0, 0.0, 16.0, on_dark);
        assert_eq!(edge_max_alpha(16, 16, pm.data()), 0);
        // Corners inside canvas are transparent (no frame/squircle shell).
        for (cx, cy) in [(2, 10), (13, 10), (2, 13), (13, 13)] {
            assert_eq!(
                pm.pixel(cx, cy).map(|p| p.alpha()),
                Some(0),
                "corner ({cx},{cy})"
            );
        }
        let stem = pm.pixel(8, 8).ok_or("stem")?;
        assert_eq!(
            (stem.red(), stem.green(), stem.blue(), stem.alpha()),
            (exp.0, exp.1, exp.2, 255)
        );
        let bar = pm.pixel(4, 4).ok_or("bar")?;
        assert_eq!(
            (bar.red(), bar.green(), bar.blue(), bar.alpha()),
            (exp.0, exp.1, exp.2, 255)
        );
    }
    Ok(())
}
