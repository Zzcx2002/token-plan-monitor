#![forbid(unsafe_code)]

use super::*;
use crate::main_window::controls::HitAction;
use crate::win32_sys::dwrite::TextRole;
use tiny_skia::Pixmap;
use tpm_core::presentation::resolve_palette;

#[test]
fn clip_body_buffers_drops_scrolled_text_hits_and_clears_pixels() -> Result<(), &'static str> {
    let mut pm = Pixmap::new(200, 200).ok_or("Pixmap::new failed")?;
    let pal = resolve_palette(true);
    let mut pmut = pm.as_mut();
    // Paint bright red inside titlebar area [0..50) to simulate scroll bleed.
    let mut paint = tiny_skia::Paint::default();
    paint.set_color(hex_color("#FF0000", 255));
    if let Some(r) = Rect::from_xywh(0.0, 10.0, 100.0, 20.0) {
        pmut.fill_rect(r, &paint, tiny_skia::Transform::identity(), None);
    }
    let mut texts = vec![
        TextBufItem {
            text: "above".to_string(),
            x: 10.0,
            y: 12.0,
            max_w: 80.0,
            max_h: 16.0,
            role: TextRole::Body,
            font_dp: 12.0,
            rgb: (255, 255, 255),
            centered: false,
        },
        TextBufItem {
            text: "inside".to_string(),
            x: 10.0,
            y: 80.0,
            max_w: 80.0,
            max_h: 16.0,
            role: TextRole::Body,
            font_dp: 12.0,
            rgb: (255, 255, 255),
            centered: false,
        },
        TextBufItem {
            text: "below".to_string(),
            x: 10.0,
            y: 195.0,
            max_w: 80.0,
            max_h: 16.0,
            role: TextRole::Body,
            font_dp: 12.0,
            rgb: (255, 255, 255),
            centered: false,
        },
    ];
    let mut hits = vec![
        HitRegion {
            x: 0.0,
            y: 10.0,
            w: 80.0,
            h: 20.0,
            action: HitAction::SettingsSavePrefs,
            tooltip: None,
        },
        HitRegion {
            x: 0.0,
            y: 60.0,
            w: 80.0,
            h: 30.0,
            action: HitAction::SettingsSaveMetered,
            tooltip: None,
        },
    ];
    clip_body_buffers(
        &mut pmut, &mut texts, &mut hits, 0.0, 200.0, 200.0, 70.0, 190.0, 1.0, pal,
    );
    assert_eq!(texts.len(), 1);
    assert_eq!(texts[0].text, "inside");
    assert_eq!(hits.len(), 1);
    assert_eq!(hits[0].y, 70.0);
    // Pixel at (20, 20) must be cleared back to surface color, not red.
    let idx = (20 * 200 + 20) * 4;
    assert_ne!(pm.data()[idx], 255);
    assert!(!is_edit_field_visible(
        40.0, 120.0, 100.0, 29.0, 56.0, 640.0, 32.0, 600.0
    ));
    assert!(is_edit_field_visible(
        72.0, 120.0, 100.0, 29.0, 56.0, 640.0, 32.0, 600.0
    ));
    assert!(!is_edit_field_visible(
        540.0, 120.0, 100.0, 29.0, 56.0, 640.0, 32.0, 600.0
    ));
    Ok(())
}

#[test]
fn clip_body_buffers_drops_partial_bottom_line_zero_shear() -> Result<(), &'static str> {
    let mut pm = Pixmap::new(200, 220).ok_or("Pixmap::new failed")?;
    let pal = resolve_palette(false);
    let mk = |text: &str, y: f32| TextBufItem {
        text: text.to_string(),
        x: 10.0,
        y,
        max_w: 100.0,
        max_h: 16.0,
        role: TextRole::Body,
        font_dp: 12.0,
        rgb: (0, 0, 0),
        centered: false,
    };
    let mut texts = vec![mk("full", 178.0), mk("sheared", 182.0)];
    let mut hits = Vec::new();
    clip_body_buffers(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        0.0,
        200.0,
        220.0,
        32.0,
        190.0,
        1.0,
        pal,
    );
    assert_eq!(texts.len(), 1);
    assert_eq!(texts[0].text, "full");
    Ok(())
}
