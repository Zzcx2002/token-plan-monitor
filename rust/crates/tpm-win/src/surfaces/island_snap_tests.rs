#![forbid(unsafe_code)]

use super::*;
use crate::app_drag::clamp_island_pos;
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::layered_shadow::{
    content_pos_from_window, window_pos_from_content, ISLAND_SHADOW_PAD_DP,
};
use crate::surfaces::SharedRenderer;
use crate::win32_sys::window_proc_nc::{
    hit_test_layered_pad, LayeredHitPad, HTCLIENT, HTTRANSPARENT,
};

#[test]
fn g1_display2_three_states_and_margin_zero() {
    let display2 = (2560, -8, 4000, 2492);
    let s = 1.25;
    assert_eq!(
        clamp_island_pos((Some(3000), Some(-5)), display2, s),
        (3000, -5)
    );
    assert_eq!(
        clamp_island_pos((Some(2600), Some(-40)), display2, s),
        (2600, -8)
    );
    let (dx, dy, cdx) = top_center_dock(310, 45, 310, display2, s);
    assert_eq!(dy, 5);
    assert_eq!(dx, cdx);
    assert_eq!(dock_persist_coords(true, cdx, dy), (None, None));
    assert_eq!(dock_persist_coords(false, cdx, dy), (Some(cdx), Some(dy)));
}

#[test]
fn g2_g3_g5_snap_lifecycle_anchor_and_layered_shadow() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let active = crate::state::fixture_view_state(true, false);

    let mut island = IslandSurface::new(200, 100, true, false)?;
    island.show(&active, &renderer)?;
    let work = island.current_work_area();
    let (cw, ch) = island.content_size_px();
    let dock_x = (work.0 + work.2 - cw) / 2;
    island.move_with_snap(dock_x + 10, work.1 + 12, work, true);
    assert!(island.is_snapped());
    assert_eq!(island.outer_ring_max_alpha(), Some(0));
    let persist = island.finish_drag_snap(&active, &renderer);
    assert!(!island.is_snapped());
    assert_eq!(persist, (None, None));
    island.force_snap_slide_for_test((dock_x, work.1 + 10));
    island.on_snap_anim_timer(&active, &renderer);
    assert!(!island.snap_anim_armed());
    assert!(!island.is_snapped());
    island.force_snap_slide_for_test((dock_x, work.1 + 10));
    island.cancel_snap_anim();
    assert!(!island.snap_anim_armed());
    assert!(!island.snap_fade_armed());
    assert!(!island.is_snapped());
    island.set_reduce_motion(true, &active);
    island.move_with_snap(dock_x + 8, work.1 + 12, work, true);
    let _ = island.finish_drag_snap(&active, &renderer);
    assert!(!island.snap_anim_armed());
    assert!(!island.snap_fade_armed());
    assert!(!island.is_snapped());
    assert_eq!(island.snap_alpha(), 0.0);

    let before_pos = island.pos();
    let (bw, _) = island.content_size_px();
    let cx_before = before_pos.0 as f64 + bw as f64 * 0.5;
    island.set_expanded(true, &active, &renderer)?;
    let after_pos = island.pos();
    let (aw, _) = island.content_size_px();
    let cx_after = after_pos.0 as f64 + aw as f64 * 0.5;
    assert!((cx_after - cx_before).abs() <= 1.0);
    assert_eq!(after_pos.1, before_pos.1);

    let pad = island.shadow_pad_px();
    assert_eq!(
        pad,
        crate::surfaces::layered_shadow::pad_px(ISLAND_SHADOW_PAD_DP, island.scale)
    );
    let wp = window_pos_from_content(after_pos, pad);
    assert_eq!(content_pos_from_window(wp, pad), after_pos);
    let cfg = LayeredHitPad {
        pad_px: pad,
        radius_px: crate::surfaces::island_geom::island_corner_radius_dp(
            true,
            ch as f32 / island.scale as f32,
        ) * island.scale as f32,
    };
    let rc = (100, 100, 100 + aw + pad * 2, 100 + ch + pad * 2);
    assert_eq!(hit_test_layered_pad(101, 101, rc, cfg), HTTRANSPARENT);
    assert_eq!(
        hit_test_layered_pad(100 + pad + aw / 2, 100 + pad + ch / 2, rc, cfg),
        HTCLIENT
    );

    island.hide();

    let mut hover = HoverPreviewSurface::new(false)?;
    hover.show_for_anchor((500, 500, 884, 668), (0, 0, 1920, 1040), &active, &renderer)?;
    assert_eq!(hover.outer_ring_max_alpha(), Some(0));
    hover.hide();
    Ok(())
}

#[test]
fn island_pulse_auto_stops_and_group_fold_works() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let active = crate::state::fixture_view_state(true, false);
    let waiting = crate::state::fixture_view_state(true, true);
    let mut island = IslandSurface::new(200, 10, true, false)?;

    island.show(&active, &renderer)?;
    assert!(island.timer_armed());
    island.set_resizing(true, &active);
    assert!(!island.timer_armed());
    island.set_resizing(false, &active);
    assert!(island.timer_armed());

    island.render(&waiting, &renderer)?;
    assert!(!island.timer_armed());

    island.set_expanded(true, &active, &renderer)?;
    assert!(island.is_expanded());
    island.toggle_pin();
    assert!(island.is_pinned());
    island.toggle_group("Claude Code");
    assert!(island.collapsed_groups.contains("Claude Code"));
    island.render(&active, &renderer)?;
    island.hide();
    assert!(!island.timer_armed());
    assert!(!island.backing_allocated());
    Ok(())
}

#[test]
fn island_magnetic_snap_engages_near_top_center() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mut island = IslandSurface::new(0, 0, true, false)?;
    let work = (0, 0, 1920, 1040);
    let (wp, _) = island.content_size_px();
    let center_x = (work.0 + work.2 - wp) / 2;
    let top_y = work.1 + (16.0 * island.scale).round() as i32;
    island.move_with_snap(center_x, top_y, work, true);
    assert!(island.is_snapped());
    island.move_with_snap(100, 500, work, true);
    assert!(!island.is_snapped());
    assert!((crate::surfaces::island::ISLAND_OUTER_RADIUS_DP - 20.0).abs() < f64::EPSILON);
    assert!(
        (crate::surfaces::island_geom::island_corner_radius_dp(false, 34.0) - 17.0).abs()
            < f32::EPSILON
    );
    Ok(())
}

#[test]
fn bezier_easing_monotonic_endpoints() {
    assert!((ease_snap(0.0) - 0.0).abs() < 1e-4);
    assert!((ease_snap(1.0) - 1.0).abs() < 1e-4);
    assert!(ease_snap(0.5) > ease_snap(0.2));
    assert!((ease_indicator(0.0) - 0.0).abs() < 1e-4);
    assert!((ease_indicator(1.0) - 1.0).abs() < 1e-4);
}
