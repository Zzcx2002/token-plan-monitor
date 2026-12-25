use super::*;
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

#[test]
fn rim_stroke_meets_wcag_3_to_1_on_all_four_surfaces() {
    let rim = parse_rgb("#7E8799");
    for bg_hex in ["#F2F2F5", "#EEEEEE", "#1C1C1E", "#14161B"] {
        let cr = contrast_ratio(rim, parse_rgb(bg_hex));
        assert!(
            cr >= 3.0,
            "rim #7E8799 vs {bg_hex} contrast {cr:.2}:1 < 3.0:1"
        );
    }
}

#[test]
fn optical_16_branch_keeps_1px_breathing_border_and_solid_fill() -> Result<(), String> {
    for sz in [14u32, 16, 20, 24, 26] {
        let mut pm = Pixmap::new(sz, sz).ok_or("Pixmap::new failed")?;
        draw_app_icon(&mut pm.as_mut(), 0.0, 0.0, sz as f32, AppIconStatus::Ok);
        for x in 0..sz {
            assert_eq!(
                pm.pixel(x, 0).map(|p| p.alpha()),
                Some(0),
                "sz={sz} top x={x}"
            );
            assert_eq!(
                pm.pixel(x, sz - 1).map(|p| p.alpha()),
                Some(0),
                "sz={sz} bot x={x}"
            );
        }
        for y in 0..sz {
            assert_eq!(
                pm.pixel(0, y).map(|p| p.alpha()),
                Some(0),
                "sz={sz} left y={y}"
            );
            assert_eq!(
                pm.pixel(sz - 1, y).map(|p| p.alpha()),
                Some(0),
                "sz={sz} right y={y}"
            );
        }
        let u = sz as f32 / 16.0;
        let t = pm
            .pixel((11.5 * u) as u32, (10.0 * u) as u32)
            .ok_or("missing right fill pixel")?;
        let b = pm
            .pixel((11.0 * u) as u32, (11.5 * u) as u32)
            .ok_or("missing bot fill pixel")?;
        assert_eq!((t.red(), t.green(), t.blue()), (0x22, 0x25, 0x2D));
        assert_eq!((b.red(), b.green(), b.blue()), (0x22, 0x25, 0x2D));
    }
    Ok(())
}

#[test]
fn full_branch_uses_gradient_body_and_specular_rim_only_at_32px() -> Result<(), String> {
    let sample_pair = |sz: u32| -> Result<[[u8; 3]; 2], String> {
        let mut pm = Pixmap::new(sz, sz).ok_or("Pixmap::new failed")?;
        draw_app_icon(&mut pm.as_mut(), 0.0, 0.0, sz as f32, AppIconStatus::Ok);
        let u = sz as f32 / 1024.0;
        let top = pm
            .pixel(sz / 2, (200.0 * u).round() as u32)
            .ok_or("missing top gradient pixel")?;
        let bot = pm
            .pixel(sz / 2, (850.0 * u).round() as u32)
            .ok_or("missing bot gradient pixel")?;
        Ok([
            [top.red(), top.green(), top.blue()],
            [bot.red(), bot.green(), bot.blue()],
        ])
    };
    for sz in [28u32, 32, 48, 64] {
        let [top, bot] = sample_pair(sz)?;
        assert!(
            top[0] > bot[0] && top[1] > bot[1] && top[2] > bot[2],
            "sz={sz} expected vertical gradient top={top:?} > bot={bot:?}"
        );
    }

    // Specular rim activates strictly at size_px >= 32.0: row y=4 is blended white over #2E313A
    // on 32px, whereas 31px omits `stroke_top_rim` and stays dark obsidian below its rim stroke.
    let mut pm31 = Pixmap::new(64, 64).ok_or("Pixmap::new failed")?;
    let mut pm32 = Pixmap::new(64, 64).ok_or("Pixmap::new failed")?;
    draw_app_icon(&mut pm31.as_mut(), 0.0, 0.0, 31.0, AppIconStatus::Ok);
    draw_app_icon(&mut pm32.as_mut(), 0.0, 0.0, 32.0, AppIconStatus::Ok);
    let luma = |p: tiny_skia::PremultipliedColorU8| -> u16 {
        u16::from(p.red()) + u16::from(p.green()) + u16::from(p.blue())
    };
    let spec32 = pm32.pixel(16, 4).ok_or("missing 32px spec pixel")?;
    let below32 = pm32.pixel(16, 5).ok_or("missing 32px below pixel")?;
    let spec31 = pm31.pixel(15, 4).ok_or("missing 31px interior pixel")?;
    assert!(
        luma(spec32) > luma(below32) && luma(spec32) > luma(spec31),
        "expected 32px specular rim ({}) > below32 ({}) and 31px ({})",
        luma(spec32),
        luma(below32),
        luma(spec31)
    );
    Ok(())
}

#[test]
fn all_five_statuses_render_distinct_6oclock_dots_without_occluding_t() -> Result<(), String> {
    let statuses = [
        AppIconStatus::Ok,
        AppIconStatus::Warning,
        AppIconStatus::Error,
        AppIconStatus::Active,
        AppIconStatus::Muted,
    ];
    for sz in [16u32, 32u32, 64u32] {
        let mut seen = Vec::new();
        let mut ref_t: Option<(u8, u8, u8)> = None;
        for status in statuses {
            let (top, bot) = status_dot_colors(status);
            let expected = if sz > 26 && (38.0 * sz as f32 / 1024.0).max(1.2) >= 2.0 {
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
                    (12.1 * u) as u32,
                )
            } else {
                let u = sz as f32 / 1024.0;
                (
                    (512.0 * u) as u32,
                    (520.0 * u) as u32,
                    (512.0 * u) as u32,
                    (748.0 * u) as u32,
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
