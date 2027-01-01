#![forbid(unsafe_code)]

use super::*;
use crate::main_window::settings::dispatch::dispatch_settings_hit;
use crate::main_window::settings::page_hookup_models::{
    catalog_meta_height, draw_catalog_meta_and_dropdown_with_progress,
};
use crate::main_window::settings::SettingsState;
use crate::main_window::sidebar_anim::SidebarState;
use crate::state_m3::MainTab;
use crate::win32_sys::dwrite::DWriteEngine;
use tiny_skia::Pixmap;
use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
use tpm_core::presentation::resolve_palette;

fn pixel_bgra(dib: &DibSurface, x: u32, y: u32) -> [u8; 4] {
    let off = y as usize * dib.stride_bytes() + x as usize * 4;
    let p = dib.pixels();
    [p[off], p[off + 1], p[off + 2], p[off + 3]]
}

#[test]
fn two_pass_dib_blocks_base_text_bleed_and_preserves_outside_rb() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    let (w, h, scale) = (320u32, 240u32, 1.0_f32);
    let dwrite = DWriteEngine::try_new().ok();
    let icons = BrandIconPool::global();
    for is_dark in [false, true] {
        let palette = resolve_palette(is_dark);
        let active_pal = crate::render::palette_presets::resolve_palette_preset(
            is_dark,
            crate::render::palette_presets::active_frame_palette(),
        );
        let (er, eg, eb) = tpm_core::presentation::parse_hex_rgb(active_pal.card_elevated)
            .ok_or("card_elevated hex")?;
        let expected_interior = [eb, eg, er, 0xFF];
        let mut dib = DibSurface::new(w, h)?;
        let (cw, ch) = dib.capacity();
        // Fill with asymmetric color (R=220, G=60, B=20) so any R<->B flip fails loudly.
        {
            let mut pmut = dib_pixmap_mut(&mut dib)?;
            let mut paint = tiny_skia::Paint::default();
            paint.set_color(rgb_color((220, 60, 20), 255));
            paint.anti_alias = false;
            if let Some(r) = tiny_skia::Rect::from_xywh(0.0, 0.0, cw as f32, ch as f32) {
                pmut.fill_rect(r, &paint, tiny_skia::Transform::identity(), None);
            }
        }
        dib.swizzle_rgba_to_bgra_in_place();
        let mut base_texts = Vec::new();
        for row in 0..4 {
            push_text(
                &mut base_texts,
                "MMMMMMMMMMMMMM",
                40.0,
                50.0 + row as f32 * 18.0,
                220.0,
                16.0,
                TextRole::BodyBold,
                12.0,
                "#FF0000",
            );
        }
        crate::main_window::chrome::set_body_clip_bottom(h as f32);
        crate::main_window::chrome::draw_main_texts(&mut dib, &base_texts, dwrite.as_ref(), scale);

        // Non-vacuous check: Pass 1 must actually have painted red text pixels outside popup.
        let mut pass1_red_outside = 0usize;
        for py in 50..120 {
            for px in (40..52).chain(230..255) {
                let p = pixel_bgra(&dib, px, py);
                if p != [20, 60, 220, 255] && p[2] > 180 {
                    pass1_red_outside += 1;
                }
            }
        }
        assert!(
            pass1_red_outside > 0,
            "dark={is_dark}: Pass 1 painted zero red text pixels outside popup"
        );

        let shell = ShellLayout::compute(w as f32, h as f32, 56.0, 56.0, MainTab::Overview);
        let queue = OverlayQueue {
            vp_top: 32.0,
            vp_bot: h as f32 - 8.0,
            win_w: w as f32,
            select_popups: vec![SelectPopupSpec {
                x: 60.0,
                anchor_top: 20.0,
                anchor_bottom: 48.0,
                w: 160.0,
                items: vec![
                    (String::new(), false, HitAction::SelectPlan(Some(0))),
                    (String::new(), false, HitAction::SelectPlan(Some(1))),
                ],
                brand_ids: Vec::new(),
                is_dark,
            }],
            rail_tooltip: None,
            export_toast: None,
        };
        let layout = layout_overlays(&queue, &shell, scale, 0.0);
        let (rx0, ry0, rw, rh) = layout.swizzle_bbox_px(w, h, scale);
        let mut overlay_texts = Vec::new();
        let mut hits = Vec::new();
        render_overlays_pass2(
            &mut dib,
            &layout,
            &mut overlay_texts,
            &mut hits,
            icons,
            dwrite.as_ref(),
            None,
            h as f32,
            scale,
            palette,
        )?;

        // Backdrop HitAction::None must precede option row hits.
        assert_eq!(hits.first().map(|r| &r.action), Some(&HitAction::None));
        assert!(hits.first().is_some_and(|r| r.tooltip.is_none()));
        assert!(hits.len() == 3);

        // Interior pixels must equal pure opaque L3 fill with ZERO base text bleed-through.
        for py in 54..104 {
            for px in 70..200 {
                assert_eq!(
                    pixel_bgra(&dib, px, py),
                    expected_interior,
                    "dark={is_dark} bleed at ({px},{py})"
                );
            }
        }
        // Pixels strictly outside shadow-padded bbox must preserve exact BGRA [20, 60, 220, 255].
        let mut checked = 0usize;
        for py in 0..h {
            for px in 0..w {
                let inside = px >= rx0 && px < rx0 + rw && py >= ry0 && py < ry0 + rh;
                if !inside && !((50..126).contains(&py) && (40..260).contains(&px)) {
                    assert_eq!(
                        pixel_bgra(&dib, px, py),
                        [20, 60, 220, 255],
                        "dark={is_dark} R/B corruption at ({px},{py})"
                    );
                    checked += 1;
                }
            }
        }
        assert!(checked > 10_000);

        // L2: verify non-empty Pass 2 overlay text actually renders on top of interior fill.
        let text_queue = OverlayQueue {
            vp_top: 32.0,
            vp_bot: h as f32 - 8.0,
            win_w: w as f32,
            select_popups: vec![SelectPopupSpec {
                x: 60.0,
                anchor_top: 20.0,
                anchor_bottom: 48.0,
                w: 160.0,
                items: vec![(
                    "Option Alpha".to_string(),
                    false,
                    HitAction::SelectPlan(Some(0)),
                )],
                brand_ids: Vec::new(),
                is_dark,
            }],
            rail_tooltip: None,
            export_toast: None,
        };
        let text_layout = layout_overlays(&text_queue, &shell, scale, 0.0);
        let mut ov_texts = Vec::new();
        let mut ov_hits = Vec::new();
        render_overlays_pass2(
            &mut dib,
            &text_layout,
            &mut ov_texts,
            &mut ov_hits,
            icons,
            dwrite.as_ref(),
            None,
            h as f32,
            scale,
            palette,
        )?;
        assert!(ov_texts.iter().any(|t| t.text.contains("Option Alpha")));
        let mut painted_glyph = false;
        for py in 54..76 {
            for px in 70..190 {
                if pixel_bgra(&dib, px, py) != expected_interior {
                    painted_glyph = true;
                    break;
                }
            }
        }
        assert!(
            painted_glyph,
            "dark={is_dark}: Pass 2 text drew zero pixels"
        );
    }
    Ok(())
}

#[test]
fn select_popup_flips_upward_clamps_224dp_and_scrolls() {
    let (rect, first, vis, max_s, sc) = layout_select_popup(
        100.0, 480.0, 508.0, 180.0, 20, 32.0, 520.0, 920.0, 0.0, 56.0,
    );
    assert_eq!(rect[3], SELECT_POPUP_MAX_H_DP);
    assert!(
        rect[1] + rect[3] <= 480.0 - 2.0 + 0.01 && rect[1] >= 36.0,
        "popup should flip above anchor: {rect:?}"
    );
    assert_eq!((first, vis), (0, 7));
    assert_eq!(max_s, 13.0 * SELECT_POPUP_ROW_H_DP);
    assert_eq!(sc, 0.0);

    let (_, first2, _, _, sc2) = layout_select_popup(
        100.0, 480.0, 508.0, 180.0, 20, 32.0, 520.0, 920.0, 9999.0, 56.0,
    );
    assert_eq!(sc2, max_s);
    assert_eq!(first2, 13);
}

#[test]
fn topmost_hit_none_backdrop_blocks_underlying_tooltip() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mut mw = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;
    mw.hits.push(HitRegion {
        x: 50.0,
        y: 50.0,
        w: 100.0,
        h: 40.0,
        action: HitAction::RefreshNow,
        tooltip: Some(vec!["underlying".to_string()]),
    });
    mw.hits.push(HitRegion {
        x: 50.0,
        y: 50.0,
        w: 100.0,
        h: 40.0,
        action: HitAction::None,
        tooltip: None,
    });
    let top_tip = mw
        .hits
        .iter()
        .rev()
        .find(|r| r.contains(80.0, 70.0))
        .and_then(|r| r.tooltip.as_deref());
    assert!(top_tip.is_none());
    let dirty = crate::main_window::action_types::update_hover_state(
        &mut mw,
        80.0,
        70.0,
        Some((10.0, 10.0)),
    );
    assert!(!dirty);
    assert!(mw.history.hover_x_dp.is_none() && mw.tokens.hover_x_dp.is_none());
    mw.hide();
    Ok(())
}

#[test]
fn rail_tooltip_alpha_threshold_and_slide() -> Result<(), &'static str> {
    let shell = ShellLayout::compute(760.0, 620.0, 56.0, 56.0, MainTab::Overview);
    let mut sb_full = SidebarState::new(true, 760.0);
    sb_full.on_rail_hover_enter(1, false, true);
    let full = layout_rail_tooltip(&shell, &sb_full).ok_or("missing full tooltip")?;
    assert_eq!(full.label, "Token 统计");

    // Step FadingIn across 0.35 threshold and confirm <= 2dp Y slide.
    let mut sb = SidebarState::new(true, 760.0);
    sb.on_rail_hover_enter(1, true, false);
    sb.step(0.005, 5);
    let a_low = sb.tooltip_alpha();
    assert!(
        a_low > 0.0 && a_low < 0.35,
        "expected low alpha, got {a_low}"
    );
    assert!(layout_rail_tooltip(&shell, &sb).is_none());

    sb.step(0.025, 25);
    let a_mid = sb.tooltip_alpha();
    assert!(
        (0.35..1.0).contains(&a_mid),
        "expected mid alpha, got {a_mid}"
    );
    let mid = layout_rail_tooltip(&shell, &sb).ok_or("missing mid-fade tooltip")?;
    let dy = mid.rect[1] - full.rect[1];
    assert!(
        dy > 0.0 && dy <= RAIL_TOOLTIP_SLIDE_DP,
        "unexpected dy={dy}"
    );
    Ok(())
}

#[test]
fn hookup_dropdown_caps_224dp_and_clips_rows_during_anim() -> Result<(), String> {
    let mut pm = Pixmap::new(760, 700).ok_or("Pixmap::new failed")?;
    let models: Vec<CatalogModelEntry> = (0..20)
        .map(|i| CatalogModelEntry {
            id: format!("model-{i:02}"),
            label: format!("model-{i:02}"),
            lightweight: false,
            multiplier: None,
        })
        .collect();
    let mut st = SettingsState {
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_model_dropdown_open: true,
        hookup_models_source: ModelListSource::LiveOnline,
        hookup_catalog_models: models,
        ..SettingsState::default()
    };
    let h = catalog_meta_height(&st);
    assert!(
        h <= 24.0 + 224.0 + 6.0 + 0.01,
        "height {h} exceeded 224dp cap"
    );

    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let _ = draw_catalog_meta_and_dropdown_with_progress(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        None,
        false,
        16.0,
        16.0,
        640.0,
        1.0,
        resolve_palette(false),
        1.0,
    );
    let well = st.hookup_dd_well_rect_dp.get().ok_or("missing well rect")?;
    assert!((well[3] - 224.0).abs() < 0.5);
    assert!(st.hookup_dd_max_scroll.get() > 0.0);
    for hr in &hits {
        assert!(hr.y >= well[1] && hr.y + hr.h <= well[1] + well[3] + 0.5);
    }

    // M2: explicit progress `0.4` bypasses instant_hookup_motion() and clips hits.
    let (mut sb_texts, mut sb_hits) = (Vec::new(), Vec::new());
    let _ = draw_catalog_meta_and_dropdown_with_progress(
        &mut pm.as_mut(),
        &mut sb_texts,
        &mut sb_hits,
        &st,
        None,
        false,
        16.0,
        16.0,
        640.0,
        1.0,
        resolve_palette(false),
        0.4,
    );
    let mid_well = st.hookup_dd_well_rect_dp.get().ok_or("missing mid well")?;
    assert!(
        mid_well[3] < 120.0,
        "expected mid_well < 120dp: {mid_well:?}"
    );
    assert!(
        sb_hits.len() < hits.len(),
        "expected fewer hits at prog=0.4"
    );
    for hr in &sb_hits {
        assert!(
            hr.y >= mid_well[1] && hr.y + hr.h <= mid_well[1] + mid_well[3] + 0.5,
            "mid-anim hit leaked: {hr:?} outside {mid_well:?}"
        );
    }

    // M1 regression: expanded mixed models at `prog = 0.18` shows warning header without footer.
    st.hookup_mixed_models_expanded = true;
    let (mut ov_texts, mut ov_hits) = (Vec::new(), Vec::new());
    let _ = draw_catalog_meta_and_dropdown_with_progress(
        &mut pm.as_mut(),
        &mut ov_texts,
        &mut ov_hits,
        &st,
        None,
        false,
        16.0,
        16.0,
        640.0,
        1.0,
        resolve_palette(false),
        0.18,
    );
    assert!(ov_texts.iter().any(|t| t.text.contains("混排或扩展模型")));
    assert!(!ov_hits
        .iter()
        .any(|r| r.action == HitAction::SettingsToggleHookupMixedModels));
    Ok(())
}

#[test]
fn hookup_dropdown_scroll_reset_and_first_notch_up() -> Result<(), String> {
    let mut pm = Pixmap::new(760, 700).ok_or("Pixmap::new failed")?;
    let mut st = SettingsState {
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_model_dropdown_open: true,
        ..SettingsState::default()
    };
    st.hookup_dd_well_rect_dp
        .set(Some([16.0, 40.0, 300.0, 224.0]));
    st.hookup_dd_max_scroll.set(56.0);
    st.hookup_dd_scroll_gen.set(st.hookup_models_gen);
    st.hookup_dd_scroll_y.set(336.0);
    assert!(st.try_scroll_hookup_dropdown(120, Some((60.0, 80.0))));
    assert!((st.hookup_dd_scroll_y.get() - 28.0).abs() < 0.01);

    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsToggleHookupMixedModels,
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(st.hookup_dd_scroll_y.get(), 0.0);

    st.hookup_dd_scroll_y.set(84.0);
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupProvider("bailian".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(st.hookup_dd_scroll_y.get(), 0.0);

    st.hookup_model_dropdown_open = false;
    st.hookup_dd_scroll_y.set(56.0);
    let (mut t, mut h) = (Vec::new(), Vec::new());
    let _ = draw_catalog_meta_and_dropdown_with_progress(
        &mut pm.as_mut(),
        &mut t,
        &mut h,
        &st,
        None,
        false,
        16.0,
        16.0,
        640.0,
        1.0,
        resolve_palette(false),
        0.0,
    );
    assert_eq!(st.hookup_dd_scroll_y.get(), 0.0);
    Ok(())
}

#[test]
fn overlay_record_rect_fractional_dpi_no_gap() {
    let shell = ShellLayout::compute(920.0, 640.0, 56.0, 56.0, MainTab::Overview);
    let rect = [10.3_f32, 20.1, 100.3, 28.3];
    for s in [1.25_f32, 1.5] {
        let queue = OverlayQueue {
            vp_top: 32.0,
            vp_bot: 632.0,
            win_w: 920.0,
            select_popups: Vec::new(),
            rail_tooltip: Some(RailTooltipSpec { rect, label: "t" }),
            export_toast: None,
        };
        let layout = layout_overlays(&queue, &shell, s, 0.0);
        let px = layout.overlay_rects_px[0];
        assert!(px[0] <= (rect[0] * s).floor() as i32);
        assert!(px[0] + px[2] >= ((rect[0] + rect[2]) * s).ceil() as i32);
        assert!(px[1] <= (rect[1] * s).floor() as i32);
        assert!(px[1] + px[3] >= ((rect[1] + rect[3]) * s).ceil() as i32);
    }
}
