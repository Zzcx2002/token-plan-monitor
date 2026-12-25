#![forbid(unsafe_code)]

use super::*;
use tiny_skia::Pixmap;

#[test]
fn gradients_and_rings_render_cleanly() {
    let Some(mut pm) = Pixmap::new(80, 80) else {
        panic!("Pixmap::new failed");
    };
    let (hi, lo) = (
        Color::from_rgba8(240, 240, 240, 255),
        Color::from_rgba8(40, 40, 40, 255),
    );
    fill_v_grad_rrect(&mut pm.as_mut(), [0.0, 0.0, 64.0, 64.0, 8.0], hi, lo);
    assert!(pm.pixel(32, 4).is_some_and(|p| p.red() > 200));
    assert!(pm.pixel(32, 59).is_some_and(|p| p.red() < 80));
    pm.fill(Color::TRANSPARENT);
    fill_h_grad_rrect(&mut pm.as_mut(), [0.0, 0.0, 64.0, 32.0, 4.0], hi, lo);
    assert!(pm.pixel(4, 16).is_some_and(|p| p.red() > 200));
    assert!(pm.pixel(59, 16).is_some_and(|p| p.red() < 80));
    pm.fill(Color::TRANSPARENT);
    fill_diag_grad_rrect(&mut pm.as_mut(), [0.0, 0.0, 64.0, 64.0, 4.0], hi, lo);
    assert!(pm.pixel(6, 6).is_some_and(|p| p.red() > 190));
    assert!(pm.pixel(57, 57).is_some_and(|p| p.red() < 90));
    pm.fill(Color::TRANSPARENT);
    stroke_top_rim(&mut pm.as_mut(), 4.0, 1.0, 56.0, 8.0, Color::WHITE);
    assert!(pm.pixel(32, 1).is_some_and(|p| p.alpha() > 0));
    assert!(pm.pixel(32, 5).is_some_and(|p| p.alpha() == 0));
    pm.fill(Color::TRANSPARENT);
    draw_soft_card(
        &mut pm.as_mut(),
        [4.0, 4.0, 56.0, 56.0, 10.0],
        [hi, lo],
        [hi, lo],
        true,
    );
    assert!(pm.pixel(32, 10).is_some_and(|p| p.alpha() == 255));
    pm.fill(Color::TRANSPARENT);
    draw_chord_ring_grad(
        &mut pm.as_mut(),
        [40.0, 40.0, 24.0, -90.0, 120.0, 6.0],
        [(0, 255, 0), (0, 0, 255)],
    );
    assert!(pm
        .pixel(40, 16)
        .is_some_and(|p| p.alpha() > 200 && p.green() > p.blue()));
    pm.fill(Color::TRANSPARENT);
    draw_chord_ring_grad(
        &mut pm.as_mut(),
        [40.0, 40.0, 24.0, -90.0, 300.0, 6.0],
        [(255, 0, 0), (0, 0, 255)],
    );
    assert!(pm
        .pixel(40, 16)
        .is_some_and(|p| p.alpha() > 200 && p.red() > 180));
    assert!(pm
        .pixel(40, 64)
        .is_some_and(|p| p.alpha() > 200 && p.blue() > 60 && p.red() > 60));
    assert!(pm
        .pixel(19, 28)
        .is_some_and(|p| p.alpha() > 200 && p.blue() > 180));
}

#[test]
fn pill_fractional_y_and_non_finite_inputs_never_panic() {
    let Some(mut pm) = Pixmap::new(160, 160) else {
        panic!("Pixmap::new failed");
    };
    let (hi, lo) = (
        Color::from_rgba8(240, 240, 240, 255),
        Color::from_rgba8(40, 40, 40, 255),
    );
    fast::stroke_v_grad_rrect_fast(
        &mut pm.as_mut(),
        [4.0, 112.76667_f32, 120.0, 17.0, 8.5],
        hi,
        lo,
    );
    let y_base = 110.0_f32;
    for delta in 1..=25_i32 {
        let scroll_y = (delta as f32 / 120.0) * 44.0;
        let card_y = y_base - scroll_y + 3.0;
        draw_soft_card(
            &mut pm.as_mut(),
            [4.0, card_y, 120.0, 18.0, 9.0],
            [hi, lo],
            [hi, lo],
            true,
        );
        fast::stroke_v_grad_rrect_fast(
            &mut pm.as_mut(),
            [4.5, card_y + 0.5, 119.0, 17.0, 8.5],
            hi,
            lo,
        );
    }
    for bad in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY] {
        for idx in 0..5 {
            let mut r = [4.0, 4.0, 40.0, 20.0, 6.0];
            r[idx] = bad;
            fill_v_grad_rrect(&mut pm.as_mut(), r, hi, lo);
            fill_h_grad_rrect(&mut pm.as_mut(), r, hi, lo);
            fill_diag_grad_rrect(&mut pm.as_mut(), r, hi, lo);
            draw_soft_card(&mut pm.as_mut(), r, [hi, lo], [hi, lo], false);
            fast::stroke_v_grad_rrect_fast(&mut pm.as_mut(), r, hi, lo);
            if idx < 4 {
                stroke_top_rim(&mut pm.as_mut(), r[0], r[1], r[2], r[3], hi);
            }
        }
    }
}

#[test]
fn stroke_v_grad_subpixel_vertical_border_symmetry_and_sub1px_fill() {
    let Some(mut pm) = Pixmap::new(220, 48) else {
        panic!("Pixmap::new failed");
    };
    let white = Color::WHITE;
    fast::stroke_v_grad_rrect_fast(
        &mut pm.as_mut(),
        [19.5, 8.0, 141.875, 28.0, 6.0],
        white,
        white,
    );
    let a160 = pm.pixel(160, 20).map_or(0, |p| i32::from(p.alpha()));
    let a161 = pm.pixel(161, 20).map_or(0, |p| i32::from(p.alpha()));
    assert!((29..=35).contains(&a160), "a160={a160}");
    assert!((220..=226).contains(&a161), "a161={a161}");
    assert!((254..=256).contains(&(a160 + a161)), "sum={}", a160 + a161);

    pm.fill(Color::TRANSPARENT);
    fast::stroke_v_grad_rrect_fast(
        &mut pm.as_mut(),
        [19.5, 8.0, 179.5, 28.0, 6.0],
        white,
        white,
    );
    let a18 = pm.pixel(18, 20).map_or(0, |p| i32::from(p.alpha()));
    let a19 = pm.pixel(19, 20).map_or(0, |p| i32::from(p.alpha()));
    let a20 = pm.pixel(20, 20).map_or(0, |p| i32::from(p.alpha()));
    let a198 = pm.pixel(198, 20).map_or(0, |p| i32::from(p.alpha()));
    let a199 = pm.pixel(199, 20).map_or(0, |p| i32::from(p.alpha()));
    assert_eq!(a19, 255);
    assert!((127..=129).contains(&a198), "a198={a198}");
    assert!((127..=129).contains(&a199), "a199={a199}");
    assert!(((a18 + a19 + a20) - (a198 + a199)).abs() <= 2);

    pm.fill(Color::TRANSPARENT);
    fill_v_grad_rrect(&mut pm.as_mut(), [10.2, 4.0, 0.5, 20.0, 0.0], white, white);
    let a10 = pm.pixel(10, 12).map_or(0, |p| i32::from(p.alpha()));
    assert!((126..=130).contains(&a10), "sub-1px a10={a10}");
}

#[test]
fn premultiplied_alpha_gradient_matches_exact_premul() {
    let Some(mut pm) = Pixmap::new(120, 120) else {
        panic!("Pixmap::new failed");
    };
    pm.fill(Color::WHITE);
    let top = Color::from_rgba8(0xD0, 0xD5, 0xDD, 255);
    let bot = Color::from_rgba8(15, 23, 42, 34);
    fill_v_grad_rrect(&mut pm.as_mut(), [4.0, 0.0, 40.0, 100.0, 0.0], top, bot);
    fast::stroke_v_grad_rrect_fast(&mut pm.as_mut(), [60.5, 0.0, 40.0, 100.0, 4.0], top, bot);
    let p0 = [208.0_f32, 213.0, 221.0, 255.0];
    let p1 = [
        15.0_f32 * 34.0 / 255.0,
        23.0 * 34.0 / 255.0,
        42.0 * 34.0 / 255.0,
        34.0,
    ];
    for yi in [25_u32, 50, 75] {
        let t = (yi as f32 + 0.5) / 100.0;
        let pt = [
            p0[0] * (1.0 - t) + p1[0] * t,
            p0[1] * (1.0 - t) + p1[1] * t,
            p0[2] * (1.0 - t) + p1[2] * t,
            p0[3] * (1.0 - t) + p1[3] * t,
        ];
        let inv = 1.0 - pt[3] / 255.0;
        let exp = [
            (pt[0] + 255.0 * inv).round() as i32,
            (pt[1] + 255.0 * inv).round() as i32,
            (pt[2] + 255.0 * inv).round() as i32,
        ];
        for (label, x) in [("fill", 20_u32), ("stroke", 60)] {
            let Some(px) = pm.pixel(x, yi) else {
                panic!("missing {label} pixel ({x}, {yi})");
            };
            for (ch, (got, want)) in [px.red(), px.green(), px.blue()]
                .into_iter()
                .zip(exp)
                .enumerate()
            {
                assert!(
                    (i32::from(got) - want).abs() <= 2,
                    "{label} yi={yi} ch={ch}: got={got} want={want}"
                );
            }
        }
    }
}
