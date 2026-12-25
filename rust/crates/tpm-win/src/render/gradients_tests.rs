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
