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

#[test]
fn settings_tab_edit_culling_matches_shell_clip_bounds() -> Result<(), &'static str> {
    use crate::main_window::settings::{render_settings_tab, SettingsState};
    use crate::main_window::sidebar_layout::ShellLayout;
    use crate::state::fixture_view_state;
    use crate::state_m3::MainTab;

    let shell = ShellLayout::compute(760.0, 560.0, 196.0, 196.0, MainTab::Settings);
    let vh = (shell.viewport_bottom - shell.body_y).max(40.0);
    assert!((shell.body_y + SETTINGS_SUBTAB_BAR_H_DP - shell.clip_top).abs() < 0.01);
    assert!((shell.body_y + vh - shell.viewport_bottom).abs() < 0.01);

    let mut pm = Pixmap::new(760, 560).ok_or("Pixmap::new failed")?;
    let pal = resolve_palette(true);
    let state = fixture_view_state(true, false);
    let st = SettingsState::default();
    let render_at = |pm: &mut Pixmap, scroll_y: f32| {
        let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
        render_settings_tab(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &mut edits,
            &state,
            &st,
            None,
            shell.content_x,
            shell.body_y,
            shell.content_w,
            scroll_y,
            vh,
            1.0,
            pal,
        );
        edits
    };

    let base_edits = render_at(&mut pm, 0.0);
    let first = base_edits.first().ok_or("expected settings edit fields")?;
    let (first_id, first_y0, first_h) =
        (first.id, first.y_px as f32 - 5.0, first.h_px as f32 + 10.0);

    // Top field sitting in [clip_top, clip_top + 6) MUST stay visible (catches +8dp vp_top shift).
    let top_scroll = (first_y0 - (shell.clip_top + 2.0)).max(0.0);
    let top_edits = render_at(&mut pm, top_scroll);
    assert!(
        top_edits.iter().any(|e| e.id == first_id && e.visible),
        "first edit {first_id} prematurely culled at scroll_y={top_scroll}"
    );
    for e in top_edits.iter().filter(|e| e.visible) {
        let fy = e.y_px as f32 - 5.0;
        let fh = e.h_px as f32 + 10.0;
        assert!(fy >= shell.clip_top - 1.0);
        assert!(fy + fh <= shell.viewport_bottom + 1.0);
    }

    // Bottom field extending into (viewport_bottom, viewport_bottom + 7] MUST be culled.
    let short_h = (first_y0 + first_h + 4.0).min(shell.win_h);
    let short = ShellLayout::compute(760.0, short_h, 196.0, 196.0, MainTab::Settings);
    let short_vh = (short.viewport_bottom - short.body_y).max(40.0);
    let bot_scroll = (first_y0 + first_h) - (short.viewport_bottom + 3.0);
    assert!(
        bot_scroll >= 0.0,
        "expected positive bot_scroll={bot_scroll}"
    );
    let (mut t2, mut h2, mut bot_edits) = (Vec::new(), Vec::new(), Vec::new());
    render_settings_tab(
        &mut pm.as_mut(),
        &mut t2,
        &mut h2,
        &mut bot_edits,
        &state,
        &st,
        None,
        short.content_x,
        short.body_y,
        short.content_w,
        bot_scroll,
        short_vh,
        1.0,
        pal,
    );
    assert!(
        !bot_edits.iter().any(|e| e.id == first_id && e.visible),
        "first edit {first_id} bled past viewport_bottom at scroll_y={bot_scroll}"
    );
    for e in bot_edits.iter().filter(|e| e.visible) {
        let fy = e.y_px as f32 - 5.0;
        let fh = e.h_px as f32 + 10.0;
        assert!(fy >= short.clip_top - 1.0);
        assert!(fy + fh <= short.viewport_bottom + 1.0);
    }
    Ok(())
}
