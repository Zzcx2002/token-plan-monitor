#![forbid(unsafe_code)]

//! Wave R10E-2 Round-2 blind review regression tests (`F-01..F-07`).

use std::time::Instant;

use crate::main_window::controls::HitAction;
use crate::main_window::overlay::{LaidOutSelectPopup, OverlayLayout, SelectPopupSpec};
use crate::main_window::scroll_anim::{ScrollAnimState, RUBBERBAND_MAX_DP, WHEEL_STEP_DP};
use crate::main_window::MainWindowSurface;
use crate::state::{fixture_view_state, AppPersistence};
use crate::surfaces::island::IslandSurface;
use crate::surfaces::island_menu::IslandMenuSurface;
use crate::surfaces::{SharedRenderer, SurfaceBacking};
use crate::win32_sys::events::WindowEvent;

#[test]
fn r10e2_f01_island_press_clears_on_drag_cancel_threshold_and_leave() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let ren = SharedRenderer::new();
    let state = fixture_view_state(true, false);
    let mut island = IslandSurface::new(200, 20, true, false)?;

    // on_drag_cancel returns previous pressed value so CaptureChanged knows to re-render.
    island.on_mouse_down(&state, &ren);
    assert!(island.is_pressed());
    assert!(island.on_drag_cancel());
    assert!(!island.is_pressed());
    assert!(!island.on_drag_cancel());

    // clear_press (used on MouseLeave when not dragging and on drag-threshold) clears pressed.
    island.on_mouse_down(&state, &ren);
    assert!(island.is_pressed());
    island.clear_press(&state, &ren);
    assert!(!island.is_pressed());

    // Drag start then cancel clears both dragging and pressed.
    island.on_mouse_down(&state, &ren);
    island.on_drag_start();
    assert!(island.is_dragging());
    assert!(island.on_drag_cancel());
    assert!(!island.is_dragging() && !island.is_pressed());
    Ok(())
}

#[test]
fn r10e2_f02_scroll_y_reset_and_auto_scroll_do_not_revert_on_anim_tick() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let ren = SharedRenderer::new();
    let state = fixture_view_state(true, false);
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;

    // HookupMenuTarget resets both scroll_y and scroll_anim together.
    mw.set_scroll_pair_for_test(180.0, 180.0);
    let _ = mw.apply_hit_for_test(
        HitAction::HookupMenuTarget(0, "claude".to_string()),
        &state,
        &ren,
    );
    assert_eq!(mw.scroll_pair_for_test(), (0.0, 0.0));
    mw.on_anim_timer(&state, &ren);
    assert_eq!(mw.scroll_pair_for_test().0, 0.0);

    // select_settings_subtab keeps scroll_y and scroll_anim snapped at 0.0.
    mw.set_scroll_pair_for_test(140.0, 140.0);
    mw.select_settings_subtab(1, &state, &ren)?;
    assert_eq!(mw.scroll_pair_for_test(), (0.0, 0.0));
    mw.on_anim_timer(&state, &ren);
    assert_eq!(mw.scroll_pair_for_test().0, 0.0);
    mw.hide();
    Ok(())
}

#[test]
fn r10e2_f03_scroll_anim_mid_scroll_boundary_no_teleport_and_edge_rubberband() {
    let mut s = ScrollAnimState::new();
    // Drive near max_s while live value is still far from the edge.
    let max_s = 500.0;
    for _ in 0..11 {
        s.on_wheel(-120, max_s, true, false);
    }
    let val_before = s.value();
    assert!(
        val_before < max_s - 50.0,
        "expected mid-scroll value, got {val_before}"
    );
    // Crossing max_s mid-scroll must NOT teleport to max_s or max_s + pull.
    let val_after = s.on_wheel(-120, max_s, true, false);
    assert!(
        val_after < max_s && (val_after - val_before) < WHEEL_STEP_DP,
        "mid-scroll teleported: before={val_before} after={val_after}"
    );
    assert!((s.target() - max_s).abs() < 1e-3);

    // At the top edge (value <= 0.5), upward wheel engages asymptotic rubberband.
    let mut top = ScrollAnimState::new();
    let v_top = top.on_wheel(120, max_s, true, false);
    assert!(v_top < 0.0 && v_top > -RUBBERBAND_MAX_DP);

    // At the bottom edge (value >= max_s - 0.5), downward wheel engages rubberband.
    let mut bot = ScrollAnimState::new();
    bot.snap(max_s);
    let v_bot = bot.on_wheel(-120, max_s, true, false);
    assert!(v_bot > max_s && v_bot < max_s + RUBBERBAND_MAX_DP);

    // Mid-scroll crossing < 0.0 smoothly clamps target to 0.0 without teleporting.
    let mut mid_up = ScrollAnimState::new();
    mid_up.snap(200.0);
    for _ in 0..4 {
        mid_up.on_wheel(120, max_s, true, false);
    }
    let vu_before = mid_up.value();
    assert!(vu_before > 20.0);
    let vu_after = mid_up.on_wheel(120, max_s, true, false);
    assert!(vu_after > 0.0 && (vu_before - vu_after) < WHEEL_STEP_DP);
    assert_eq!(mid_up.target(), 0.0);
}

#[test]
fn r10e2_f04_hover_tooltip_offset_recorded_before_bbox_and_rects() {
    let lines = vec!["Quota tooltip".to_string()];
    let mut base = OverlayLayout::default();
    let mut shifted = OverlayLayout::default();
    let p0 = base.push_hover_tooltip(&lines, 120.0, 120.0, 800.0, 600.0, 1.0);
    let p1 = shifted.push_hover_tooltip_offset(&lines, 120.0, 120.0, 800.0, 600.0, 1.0, 3.0);
    let (r0, r1) = (p0, p1);
    assert!(r0.is_some() && r1.is_some());
    if let (Some(b0), Some(b1)) = (r0, r1) {
        assert_eq!(b1[1], b0[1] + 3);
    }
    let ht_y = shifted.hover_tooltip.as_ref().map(|h| h.rect[1]);
    let bbox_y = shifted.bbox_dp.map(|b| b[1]);
    assert_eq!(ht_y, bbox_y);
    assert_eq!(shifted.overlay_rects_px.len(), 1);
    assert_eq!(Some(shifted.overlay_rects_px[0]), p1);
}

#[test]
fn r10e2_f05_select_cache_cleared_on_nav_resize_and_non_interactive_ignored() -> Result<(), String>
{
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let ren = SharedRenderer::new();
    let state = fixture_view_state(true, false);
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;

    let mk_popup = |interactive: bool| LaidOutSelectPopup {
        rect: [20.0, 40.0, 120.0, 60.0],
        first_row: 0,
        visible_rows: 2,
        max_scroll: 40.0,
        scroll_y: 0.0,
        spec: SelectPopupSpec {
            x: 20.0,
            anchor_top: 12.0,
            anchor_bottom: 38.0,
            w: 120.0,
            items: vec![("A".to_string(), false, HitAction::None)],
            brand_ids: vec![String::new()],
            is_dark: true,
        },
        reveal_rect: None,
        interactive,
    };

    // Non-interactive closing popup never captures hit or wheel events.
    let mut lay = OverlayLayout::default();
    lay.select_popups.push(mk_popup(false));
    assert!(!lay.hit_contains_popup(50.0, 60.0));
    assert!(lay.primary_select_scroll_info().is_none());
    lay.select_popups[0].interactive = true;
    assert!(lay.hit_contains_popup(50.0, 60.0));
    assert!(lay.primary_select_scroll_info().is_some());

    // Tab switch, subtab switch, and resize clear overlay_anim.last_popup.
    mw.seed_select_cache_for_test(mk_popup(true));
    assert!(mw.has_select_cache_for_test());
    mw.switch_tab(crate::state_m3::MainTab::Tokens, &state, &ren)?;
    assert!(!mw.has_select_cache_for_test());

    mw.seed_select_cache_for_test(mk_popup(true));
    mw.select_settings_subtab(2, &state, &ren)?;
    assert!(!mw.has_select_cache_for_test());

    mw.seed_select_cache_for_test(mk_popup(true));
    mw.on_size_for_test(960, 680, &state, &ren);
    assert!(!mw.has_select_cache_for_test());
    mw.hide();
    Ok(())
}

#[test]
fn r10e2_f06_island_menu_deactivate_fades_out_and_close_hides() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let ren = SharedRenderer::new();
    let mut state = fixture_view_state(true, false);
    let mut island = IslandSurface::new(200, 20, true, false)?;
    let mut main_win = MainWindowSurface::new(40, 40, None, true)?;
    let dir = std::env::temp_dir().join(format!("tpm-r10e2-f06-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    let mut persistence = AppPersistence::load(&dir);
    let mailbox = std::sync::Arc::new(crate::state::SharedStateHandle::new());
    let mut collector = crate::collector::BackgroundCollector::start(dir.clone(), 0, mailbox, true);
    let mut imenu = IslandMenuSurface::new();
    imenu.set_test_allow_motion(true);
    imenu.show_at((260, 40), &island, &state, &ren)?;
    for _ in 0..4 {
        imenu.advance_anim_for_test(40);
    }
    let Some(hk) = imenu.hwnd_key() else {
        return Err("expected island menu hwnd".to_string());
    };
    let consumed = crate::surfaces::island_menu::handle_island_menu_event(
        &mut imenu,
        hk,
        &WindowEvent::Activate { active: false },
        &mut island,
        &mut state,
        &mut main_win,
        &mut persistence,
        &collector,
        &dir,
        &ren,
        Instant::now(),
    );
    assert!(consumed);
    assert!(imenu.is_visible() && imenu.is_fading_out());
    imenu.advance_anim_for_test(30);
    let a = imenu.fade_alpha();
    assert!(imenu.is_visible() && a > 0.0 && a < 1.0);
    for _ in 0..4 {
        imenu.advance_anim_for_test(35);
    }
    assert!(!imenu.is_visible() && !imenu.anim_timer_armed());

    // WindowEvent::Close hides immediately without fade-out.
    imenu.show_at((260, 40), &island, &state, &ren)?;
    let Some(hk2) = imenu.hwnd_key() else {
        return Err("expected island menu hwnd".to_string());
    };
    let _ = crate::surfaces::island_menu::handle_island_menu_event(
        &mut imenu,
        hk2,
        &WindowEvent::Close,
        &mut island,
        &mut state,
        &mut main_win,
        &mut persistence,
        &collector,
        &dir,
        &ren,
        Instant::now(),
    );
    assert!(!imenu.is_visible());
    collector.stop_and_join();
    main_win.hide();
    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn r10e2_f07_backing_cache_invalidated_on_shrink_and_error() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    let layered =
        crate::win32_sys::window::Win32Window::create(&crate::win32_sys::window::WindowSpec {
            title: "r10e2_f07_layered",
            x: -2000,
            y: -2000,
            width: 256,
            height: 256,
            layered: true,
            tool_window: true,
            resizable: false,
            is_dark: true,
            surface_rgb: (20, 22, 27),
            border_rgb: (50, 54, 64),
            small_round: false,
        })?;
    let non_layered =
        crate::win32_sys::window::Win32Window::create(&crate::win32_sys::window::WindowSpec {
            title: "r10e2_f07_opaque",
            x: -2000,
            y: -2000,
            width: 16,
            height: 16,
            layered: false,
            tool_window: true,
            resizable: false,
            is_dark: true,
            surface_rgb: (20, 22, 27),
            border_rgb: (50, 54, 64),
            small_round: false,
        })?;

    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(256, 256)?;
    for px in dib.pixels_mut().as_chunks_mut::<4>().0 {
        *px = [180, 180, 180, 255];
    }
    backing.present_layered(&layered, (-2000, -2000), 255)?;
    assert!(backing.has_cached_layered_frame());

    // Trigger shrink_hits >= 16 shrinkable DIB recreation -> cache must clear.
    for _ in 0..16 {
        backing.shrink_probe_for_test(16, 16)?;
    }
    assert!(!backing.has_cached_layered_frame());

    // Seed cache again, then fail present_layered on non-layered HWND -> cache must clear.
    let d1 = backing.ensure_dib(16, 16)?;
    for px in d1.pixels_mut().as_chunks_mut::<4>().0 {
        *px = [180, 180, 180, 255];
    }
    backing.present_layered(&layered, (-2000, -2000), 255)?;
    assert!(backing.has_cached_layered_frame());
    let err1 = backing.present_layered(&non_layered, (-2000, -2000), 255);
    assert!(err1.is_err());
    assert!(!backing.has_cached_layered_frame());

    // Seed cache again, then fail present_layered_dirty on non-layered HWND -> cache must clear.
    let d2 = backing.ensure_dib(16, 16)?;
    for px in d2.pixels_mut().as_chunks_mut::<4>().0 {
        *px = [180, 180, 180, 255];
    }
    backing.present_layered(&layered, (-2000, -2000), 255)?;
    assert!(backing.has_cached_layered_frame());
    let err2 = backing.present_layered_dirty(&non_layered, (-2000, -2000), 255, [0, 0, 8, 8]);
    assert!(err2.is_err());
    assert!(!backing.has_cached_layered_frame());
    Ok(())
}
