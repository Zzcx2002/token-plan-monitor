#![forbid(unsafe_code)]

use super::*;
use tpm_core::presentation::resolve_palette;

#[test]
fn content_pad_vflow_and_phase_visual() {
    assert!((Space::CONTENT_PAD_X_DP - 16.0).abs() < f32::EPSILON);
    assert_eq!(
        (
            Space::NAV_H,
            Space::CONTROL_H,
            Space::FILTER_H,
            Space::PILL_H,
            Space::CARD_R
        ),
        (32.0, 28.0, 24.0, 18.0, 12.0)
    );
    let mut flow = VFlow::new(0.0, 100.0, 200.0);
    assert_eq!(flow.alloc(90.0, 10.0), None);
    assert_eq!(flow.alloc(40.0, 10.0), Some(100.0));
    assert_eq!(flow.alloc(80.0, 10.0), Some(150.0));
    assert_eq!(flow.alloc(40.0, 10.0), None);
    assert!((flow.elapsed_from(0.0) - 290.0).abs() < 1e-4);
    let pal = resolve_palette(true);
    assert_eq!(phase_visual(AgentPhase::Idle, pal).label, "等待中");
    assert_eq!(phase_visual(AgentPhase::Waiting, pal).label, "等待中");
    assert_eq!(phase_visual(AgentPhase::Running, pal).label, "执行中");
    assert_eq!(
        phase_visual(AgentPhase::WaitingApproval, pal).label,
        "等待审批"
    );
    assert_eq!(phase_visual(AgentPhase::Completed, pal).label, "已完成");
    assert_eq!(
        (
            TypeTier::HeroBar.font_dp(),
            TypeTier::HeroRing.font_dp(),
            TypeTier::HeroRingCompact.font_dp(),
            TypeTier::HeroMetered.font_dp(),
            TypeTier::Title.font_dp(),
            TypeTier::Body.font_dp(),
            TypeTier::Meta.font_dp(),
        ),
        (18.0, 15.0, 14.0, 14.0, 12.0, 11.0, 10.0)
    );
    assert!((nested_radius_dp(20.0, 12.0) - 8.0).abs() < f32::EPSILON);
    assert!((nested_radius_dp(6.0, 4.0) - 4.0).abs() < f32::EPSILON);
    assert_eq!(mix_rgb([0, 100, 200], [100, 200, 200], 0.5), [50, 150, 200]);
    assert_eq!(
        hex_rgba("#14161B", 255),
        Color::from_rgba8(0x14, 0x16, 0x1B, 255)
    );
    let _ = (
        SurfaceTier::Canvas,
        SurfaceTier::Module,
        SurfaceTier::Inset,
        SurfaceTier::Pill,
    );
}

#[test]
fn draw_switch_pill_t_endpoints_and_midpoint() -> Result<(), &'static str> {
    use tiny_skia::Pixmap;
    let off = Color::from_rgba8(0x64, 0x6E, 0x82, 255);
    let on = Color::from_rgba8(0x00, 0x7A, 0xFF, 255);
    let knob = Color::from_rgba8(255, 255, 255, 255);
    let draw_ref = |flag: bool, tr: Color| -> Result<Pixmap, &'static str> {
        let mut pm = Pixmap::new(40, 22).ok_or("Pixmap::new failed")?;
        let mut v = pm.as_mut();
        draw_switch_pill(&mut v, 1.0, 1.0, 38.0, 20.0, 3.0, flag, tr, knob, None);
        Ok(pm)
    };
    let draw_t = |t: f32| -> Result<Pixmap, &'static str> {
        let mut pm = Pixmap::new(40, 22).ok_or("Pixmap::new failed")?;
        let mut v = pm.as_mut();
        draw_switch_pill_t(&mut v, 1.0, 1.0, 38.0, 20.0, 3.0, t, off, on, knob, None);
        Ok(pm)
    };
    let (ref_off, ref_on) = (draw_ref(false, off)?, draw_ref(true, on)?);
    let (t0, t_neg, t_mid) = (draw_t(0.0)?, draw_t(-0.25)?, draw_t(0.5)?);
    let (t1, t_over) = (draw_t(1.0)?, draw_t(1.25)?);
    assert_eq!(t0.data(), ref_off.data());
    assert_eq!(t_neg.data(), ref_off.data());
    assert_eq!(t1.data(), ref_on.data());
    assert_eq!(t_over.data(), ref_on.data());
    assert!(t_mid.data() != ref_off.data() && t_mid.data() != ref_on.data());
    let knob_cx = |pm: &Pixmap| -> f32 {
        let (mut sx, mut cnt) = (0.0_f32, 0.0_f32);
        for y in 0..pm.height() {
            for x in 0..pm.width() {
                if let Some(p) = pm.pixel(x, y) {
                    if p.red() > 240 && p.green() > 240 && p.blue() > 240 && p.alpha() > 240 {
                        sx += x as f32;
                        cnt += 1.0;
                    }
                }
            }
        }
        sx / cnt.max(1.0)
    };
    let (cx0, cx_mid, cx1) = (knob_cx(&t0), knob_cx(&t_mid), knob_cx(&t1));
    assert!(
        cx0 < cx_mid && cx_mid < cx1,
        "cx0={cx0} mid={cx_mid} cx1={cx1}"
    );
    let exp = mix_rgb([0x64, 0x6E, 0x82], [0x00, 0x7A, 0xFF], 0.5);
    let px = t_mid.pixel(3, 11).ok_or("track pixel missing")?;
    assert_eq!([px.red(), px.green(), px.blue()], exp);
    Ok(())
}

#[test]
fn soft_main_tokens_contrast_and_hairline_snap() -> Result<(), &'static str> {
    use super::super::canvas_chrome::stroke_soft_top_rim;
    use super::super::surface_tokens::{
        rgb_tuple, SoftMainTokens, SOFT_MAIN_DARK, SOFT_MAIN_LIGHT,
    };
    use tiny_skia::Pixmap;
    use tpm_core::presentation::{parse_hex_rgb, DARK_PALETTE, LIGHT_PALETTE};

    let lin = |c: u8| {
        let v = f64::from(c) / 255.0;
        if v <= 0.03928 {
            v / 12.92
        } else {
            ((v + 0.055) / 1.055).powf(2.4)
        }
    };
    let lum = |rgb: (u8, u8, u8)| 0.2126 * lin(rgb.0) + 0.7152 * lin(rgb.1) + 0.0722 * lin(rgb.2);
    let cr = |a: (u8, u8, u8), b: (u8, u8, u8)| {
        let (la, lb) = (lum(a), lum(b));
        (la.max(lb) + 0.05) / (la.min(lb) + 0.05)
    };
    let blend = |fg: [u8; 4], bg: (u8, u8, u8)| {
        let a = f64::from(fg[3]) / 255.0;
        let ch = |f: u8, b: u8| (f64::from(f) * a + f64::from(b) * (1.0 - a)).round() as u8;
        (ch(fg[0], bg.0), ch(fg[1], bg.1), ch(fg[2], bg.2))
    };

    assert_eq!(SoftMainTokens::resolve(true), &SOFT_MAIN_DARK);
    assert_eq!(SoftMainTokens::resolve(false), &SOFT_MAIN_LIGHT);
    assert_ne!(
        rgb_tuple(SOFT_MAIN_LIGHT.seg_thumb_border),
        (0xCF, 0xD6, 0xE3)
    );
    let l_card = parse_hex_rgb(LIGHT_PALETTE.card).ok_or("bad light card")?;
    let l_surf = parse_hex_rgb(LIGHT_PALETTE.surface).ok_or("bad light surface")?;
    let d_card = parse_hex_rgb(DARK_PALETTE.card).ok_or("bad dark card")?;
    let d_well = rgb_tuple(SOFT_MAIN_DARK.card_well_bg);
    assert!(cr(rgb_tuple(SOFT_MAIN_LIGHT.field_outline), l_card) >= 3.9);
    assert!(cr(rgb_tuple(SOFT_MAIN_LIGHT.field_outline), l_surf) >= 3.5);
    assert!(cr(rgb_tuple(SOFT_MAIN_DARK.field_outline), d_card) >= 3.3);
    assert!(cr(rgb_tuple(SOFT_MAIN_DARK.field_outline), d_well) >= 3.5);
    assert!(cr(blend(SOFT_MAIN_LIGHT.warning_border, l_card), l_card) <= 2.2);
    assert!(cr(blend(SOFT_MAIN_DARK.warning_border, d_card), d_card) <= 2.2);
    assert!(cr(rgb_tuple(SOFT_MAIN_LIGHT.focus_ring), l_surf) >= 3.4);
    assert!(cr(rgb_tuple(SOFT_MAIN_DARK.focus_ring), d_card) >= 6.4);

    for sc in [1.0_f32, 1.25, 1.5, 2.0] {
        let mut pm = Pixmap::new(60, 40).ok_or("Pixmap::new failed")?;
        let mut v = pm.as_mut();
        draw_hairline(
            &mut v,
            4.0,
            40.0,
            10.3,
            sc,
            Color::from_rgba8(15, 23, 42, 255),
        );
        let exp_y = (10.3_f32 * sc).round() as u32;
        let rows_lit = (0..40u32)
            .filter(|&y| pm.pixel(20, y).is_some_and(|p| p.alpha() > 0))
            .count();
        assert_eq!(rows_lit, 1, "scale={sc}");
        assert!(
            pm.pixel(20, exp_y).is_some_and(|p| p.alpha() == 255),
            "scale={sc}"
        );
    }

    let mut pm = Pixmap::new(80, 30).ok_or("Pixmap::new failed")?;
    let mut v = pm.as_mut();
    stroke_soft_top_rim(
        &mut v,
        2.0,
        2.0,
        76.0,
        12.0,
        Color::from_rgba8(255, 255, 255, 200),
    );
    let mid_a = pm.pixel(40, 2).map_or(0, |p| p.alpha());
    let edge_a = pm.pixel(12, 2).map_or(0, |p| p.alpha());
    let corner_a = pm.pixel(4, 10).map_or(0, |p| p.alpha());
    assert!(
        mid_a > 150 && edge_a > 0 && edge_a < mid_a && corner_a < mid_a,
        "mid={mid_a} edge={edge_a} corner={corner_a}"
    );
    Ok(())
}
