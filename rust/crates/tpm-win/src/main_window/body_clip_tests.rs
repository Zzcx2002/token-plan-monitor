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
    let mut texts = vec![
        mk("full", 172.0),
        mk("descender_clip", 178.0),
        mk("sheared", 182.0),
    ];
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
fn atomic_row_bottom_clip_preserves_heights() -> Result<(), &'static str> {
    use crate::main_window::overview_agents::render_agent_panel;
    use crate::main_window::settings::page_hookup_batch::render_hookup_batch_card;
    use crate::main_window::settings::page_metered_adv::render_metered_advanced_sections;
    use crate::main_window::settings::SettingsState;
    use crate::main_window::tab_overview::OverviewTabState;
    use crate::render::brand_icons::BrandIconPool;
    use crate::state::fixture_m3_view_state;

    let pal = resolve_palette(true);
    let icons = BrandIconPool::global();
    let mut pm = Pixmap::new(720, 640).ok_or("Pixmap::new")?;

    // 1. page_metered_adv: expanded pipeline log-source row crossing vp_bot.
    let mut mst = SettingsState::default();
    mst.expanded_sections.insert("metered:pipeline".into());
    let (mut t_full, mut h_full, mut e_full) = (Vec::new(), Vec::new(), Vec::new());
    let full_h = render_metered_advanced_sections(
        &mut pm.as_mut(),
        &mut t_full,
        &mut h_full,
        &mut e_full,
        &mst,
        None,
        Some(icons),
        true,
        16.0,
        40.0,
        640.0,
        40.0,
        620.0,
        1.0,
        pal,
    );
    let log_hit = h_full
        .iter()
        .find(|r| matches!(r.action, HitAction::SettingsToggleLogSource(_)))
        .ok_or("no log hit")?;
    let cut_y = log_hit.y + 12.0;
    pm.fill(tiny_skia::Color::TRANSPARENT);
    let (mut t_cut, mut h_cut, mut e_cut) = (Vec::new(), Vec::new(), Vec::new());
    let cut_h = render_metered_advanced_sections(
        &mut pm.as_mut(),
        &mut t_cut,
        &mut h_cut,
        &mut e_cut,
        &mst,
        None,
        Some(icons),
        true,
        16.0,
        40.0,
        640.0,
        40.0,
        cut_y,
        1.0,
        pal,
    );
    assert!((cut_h - full_h).abs() < 0.01);
    assert!(!h_cut.iter().any(|r| (r.y - log_hit.y).abs() < 0.1
        && matches!(r.action, HitAction::SettingsToggleLogSource(_))));
    let band_ink = ((cut_y.ceil() as u32)..((log_hit.y + 24.0).ceil() as u32).min(640)).any(|y| {
        (24..640u32).any(|x| {
            pm.pixel(x, y)
                .is_some_and(|p| p.alpha() > 0 && p.red() != 20)
        })
    });
    assert!(
        !band_ink
            || h_cut.iter().all(|r| r.y + r.h <= cut_y + 1.0
                || !matches!(r.action, HitAction::SettingsToggleLogSource(_)))
    );

    // 2. page_hookup_batch: CLI row crossing vp_bot.
    let hst = SettingsState::default();
    let (mut bt_f, mut bh_f) = (Vec::new(), Vec::new());
    let b_full_h = render_hookup_batch_card(
        &mut pm.as_mut(),
        &mut bt_f,
        &mut bh_f,
        &hst,
        Some(icons),
        true,
        16.0,
        40.0,
        640.0,
        620.0,
        1.0,
        pal,
    );
    let row_hit = bh_f
        .iter()
        .find(|r| matches!(r.action, HitAction::SettingsToggleBatchCli(_)))
        .ok_or("no batch hit")?;
    let b_cut = row_hit.y + 12.0;
    let (mut bt_c, mut bh_c) = (Vec::new(), Vec::new());
    let b_cut_h = render_hookup_batch_card(
        &mut pm.as_mut(),
        &mut bt_c,
        &mut bh_c,
        &hst,
        Some(icons),
        true,
        16.0,
        40.0,
        640.0,
        b_cut,
        1.0,
        pal,
    );
    assert!((b_cut_h - b_full_h).abs() < 0.01);
    assert!(!bh_c.iter().any(|r| (r.y - row_hit.y).abs() < 0.1));
    assert!(!bt_c
        .iter()
        .any(|t| t.y >= row_hit.y && t.y < row_hit.y + 32.0));

    // 3. overview_agents: parent & "展开其余" rows crossing vp_bot.
    let st = fixture_m3_view_state(true);
    let ov = OverviewTabState::default();
    let (mut ot_f, mut oh_f) = (Vec::new(), Vec::new());
    let o_full_h = render_agent_panel(
        &mut pm.as_mut(),
        &mut ot_f,
        &mut oh_f,
        &st,
        &ov,
        icons,
        16.0,
        40.0,
        640.0,
        40.0,
        620.0,
        1.0,
        pal,
    );
    let first_grp_y = oh_f
        .iter()
        .find(|r| matches!(r.action, HitAction::ToggleGroupCollapse(_)))
        .map(|r| r.y - 4.0)
        .ok_or("no grp")?;
    let (mut ot_c, mut oh_c) = (Vec::new(), Vec::new());
    let o_cut_h = render_agent_panel(
        &mut pm.as_mut(),
        &mut ot_c,
        &mut oh_c,
        &st,
        &ov,
        icons,
        16.0,
        40.0,
        640.0,
        40.0,
        first_grp_y + 16.0,
        1.0,
        pal,
    );
    assert!((o_cut_h - o_full_h).abs() < 0.01);
    assert!(!oh_c
        .iter()
        .any(|r| r.y >= first_grp_y && matches!(r.action, HitAction::ToggleGroupCollapse(_))));
    assert!(!ot_c.iter().any(|t| t.y >= first_grp_y));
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

#[test]
fn clip_body_buffers_clamps_max_w_safely_for_left_right_and_center() -> Result<(), &'static str> {
    let mut pm = Pixmap::new(320, 120).ok_or("Pixmap::new failed")?;
    let pal = resolve_palette(true);
    let mk = |text: &str, x: f32, max_w: f32, centered: bool| TextBufItem {
        text: text.to_string(),
        x,
        y: 48.0,
        max_w,
        max_h: 16.0,
        role: TextRole::Body,
        font_dp: 12.0,
        rgb: (255, 255, 255),
        centered,
    };
    let mut texts = vec![
        mk("left_overflow", 180.0, 200.0, false),
        mk("right_fits", 244.0, 42.0, false),
        mk("center_fits", 120.0, 80.0, true),
        mk("center_overflow", 220.0, 140.0, true),
    ];
    let mut hits = Vec::new();
    clip_body_buffers(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        56.0,
        300.0,
        120.0,
        32.0,
        110.0,
        1.0,
        pal,
    );
    assert_eq!(texts.len(), 4);
    assert!((texts[0].max_w - 120.0).abs() < 0.01);
    assert!((texts[1].max_w - 42.0).abs() < 0.01);
    assert!((texts[2].max_w - 80.0).abs() < 0.01);
    assert!((texts[3].max_w - 80.0).abs() < 0.01);
    Ok(())
}
