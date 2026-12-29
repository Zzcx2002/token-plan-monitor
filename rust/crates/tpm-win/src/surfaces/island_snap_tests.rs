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

#[test]
fn dynamic_width_growth_reclamps_right_edge_at_200pct_dpi() {
    use crate::surfaces::island::clamp_island_frame_pos;
    use crate::surfaces::layered_shadow::{pad_px as shadow_pad_px, ISLAND_SHADOW_PAD_DP};
    let work = (0, 0, 2940, 1750);
    let scale = 2.0;
    let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, scale);
    let p_248_to_328 = clamp_island_frame_pos(
        (2444, 0),
        (dp_to_px(328.0, scale), dp_to_px(34.0, scale)),
        work,
    );
    assert_eq!(p_248_to_328, (2284, 0));
    assert_eq!(
        window_pos_from_content(p_248_to_328, pad),
        (2284 - pad, -pad)
    );
    let p_132_to_176 = anchored_toggle_pos(
        (2940 - dp_to_px(132.0, scale), 0),
        dp_to_px(132.0, scale),
        dp_to_px(176.0, scale),
        dp_to_px(28.0, scale),
        work,
    );
    assert_eq!(p_132_to_176.0 + dp_to_px(176.0, scale), work.2);
}

#[test]
fn morph_tracker_is_copy_compact_and_handles_two_stage_and_reversal() {
    use crate::surfaces::island::{IslandMorphTracker, MorphStage, ISLAND_MORPH_FADE_IN_START};
    assert!(std::mem::size_of::<IslandMorphTracker>() <= 120);
    let mut tr = IslandMorphTracker::new();
    tr.start_morph((132.0, 28.0), (392.0, 180.0), true, false);
    assert!(tr.is_morphing());
    assert_eq!(tr.morph_stage(), MorphStage::Crossfade(0.0));
    let (mut max_v, mut saw_mid, mut saw_full) = (0.0_f32, false, false);
    for _ in 0..120 {
        let (_, active) = tr.step(0.015);
        max_v = max_v.max(tr.morph_value());
        let a = tr.content_alpha();
        if active && tr.morph_value() > ISLAND_MORPH_FADE_IN_START && a > 0.01 && a < 0.99 {
            saw_mid = true;
        }
        if active && tr.morph_value() >= 0.85 {
            assert_eq!(tr.morph_stage(), MorphStage::Settled);
            saw_full = true;
        }
        if !active {
            break;
        }
    }
    assert!(saw_mid && saw_full && !tr.is_morphing() && max_v > 1.0 && max_v < 1.06);
    tr.start_morph((392.0, 180.0), (132.0, 28.0), false, false);
    assert!(matches!(tr.morph_stage(), MorphStage::Crossfade(a) if a >= 0.99));
    let mut min_v = 1.0_f32;
    let mut held_while_fading = false;
    for _ in 0..120 {
        let (_, active) = tr.step(0.015);
        let v = tr.morph_value();
        let (w, _, _) = tr.interpolated_size_dp();
        if v >= 0.65 && tr.content_alpha() < 0.99 {
            assert!(
                (w - 392.0).abs() < 0.5,
                "shell must hold while fading out: w={w}, v={v}"
            );
            held_while_fading = true;
        }
        min_v = min_v.min(v);
        if !active {
            break;
        }
    }
    assert!(held_while_fading && !tr.is_morphing() && min_v >= -0.005);
    tr.start_morph((132.0, 28.0), (392.0, 180.0), true, false);
    tr.step(0.030);
    let v_before = tr.morph_velocity();
    tr.start_morph((392.0, 180.0), (132.0, 28.0), false, false);
    assert_eq!(tr.morph_velocity(), v_before);
    tr.start_morph((132.0, 28.0), (392.0, 180.0), true, true);
    assert!(!tr.is_morphing() && tr.morph_stage() == MorphStage::Settled);
}

#[test]
fn pulse_subscription_leak_visibility_hysteresis_and_island_menu_contract() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let active = crate::state::fixture_view_state(true, false);
    let mut idle = (*active).clone();
    idle.agents.clear();
    idle.agent_island_show_idle = false;

    let mut island = IslandSurface::new(200, 10, true, false)?;
    island.show(&active, &renderer)?;
    assert!(island.is_os_visible());
    assert!(island.pulse_subscribed());
    island.set_reduce_motion(true, &active);
    island.sync_pulse_timer(&active);
    assert!(!island.timer_armed());
    island.hide();
    assert!(!island.pulse_subscribed());

    // Visibility hysteresis: empty frames stay visible until streak >= 2 AND grace >= 35s.
    island.show(&active, &renderer)?;
    let t0 = Instant::now();
    assert!(island.evaluate_visibility_at(&idle, t0));
    assert!(island.evaluate_visibility_at(&idle, t0 + Duration::from_secs(1)));
    assert!(!island.evaluate_visibility_at(&idle, t0 + Duration::from_secs(36)));
    island.set_manual_show_override(true);
    assert!(island.evaluate_visibility_at(&idle, t0 + Duration::from_secs(40)));
    island.clear_manual_hide_if_cfg_changed_with_idle(true, true, false);
    island.clear_manual_hide_if_cfg_changed_with_idle(true, true, true);
    assert!(!island.is_manual_show_override());

    // Menu-open suppresses on_hover_leave and collapse clears pinned.
    island.set_expanded(true, &active, &renderer)?;
    island.toggle_pin();
    assert!(island.is_pinned());
    island.set_menu_open(true);
    island.on_hover_leave();
    assert!(!island.collapse_timer_armed);
    island.set_menu_open(false);
    island.set_expanded(false, &active, &renderer)?;
    assert!(!island.is_pinned());

    // IslandMenu keyboard nav & AppPersistence sync.
    let mut imenu = crate::surfaces::island_menu::IslandMenuSurface::new();
    imenu.show_at((240, 60), &island, &active, &renderer)?;
    assert!(island.is_menu_open());
    imenu.on_key(0x28); // VK_DOWN
    assert_eq!(imenu.hover_idx(), Some(0));
    imenu.on_key(0x23); // VK_END
    assert_eq!(imenu.hover_idx(), Some(4));
    imenu.on_key(0x24); // VK_HOME
    assert_eq!(imenu.hover_idx(), Some(0));
    imenu.on_key(0x1B); // VK_ESCAPE
    assert!(!imenu.is_visible());
    island.set_menu_open(false);
    let tmp_dir = std::env::temp_dir().join(format!("tpm-lane-b-persist-{}", std::process::id()));
    let _ = std::fs::create_dir_all(&tmp_dir);
    let mut p = crate::state::AppPersistence::load(&tmp_dir);
    crate::surfaces::island_menu::sync_island_ui_state_to_persistence(&mut p, true, true, t0);
    assert_eq!(
        p.appearance
            .extra
            .get("island_pinned")
            .and_then(|v| v.as_bool()),
        Some(true)
    );
    assert!(p
        .flush_if_due(t0 + Duration::from_millis(300))
        .is_ok_and(|flushed| flushed));
    let _ = std::fs::remove_dir_all(&tmp_dir);

    // Duplicate parent title disambiguation keeps groups distinct.
    let mut d1 = active.agents[0].clone();
    d1.title = "Dup".to_string();
    d1.is_subagent = false;
    let mut s1 = active.agents[0].clone();
    s1.is_subagent = true;
    let mut d2 = d1.clone();
    d2.is_subagent = false;
    let mut collapsed = std::collections::BTreeSet::new();
    collapsed.insert("Dup#2".to_string());
    let group_rows = [d1, s1.clone(), d2, s1];
    let rows = visible_rows_with_groups(&group_rows, &collapsed);
    assert_eq!(rows.len(), 3);

    island.hide();
    Ok(())
}

#[test]
fn unified_motion_timer_and_reduce_motion_snap_redraw() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let active = crate::state::fixture_view_state(true, false);
    let mut island = IslandSurface::new(200, 20, true, false)?;
    island.allow_motion_in_test = true;
    island.show(&active, &renderer)?;
    island.set_expanded(true, &active, &renderer)?;
    assert!(island.motion_timer_armed());
    island.on_drag_start();
    assert!(!island.expand_timer_armed && !island.collapse_timer_armed);
    island.set_reduce_motion(true, &active);
    assert!(!island.motion_timer_armed());
    let work = island.current_work_area();
    let (wp, _) = island.content_size_px();
    island.move_with_snap((work.0 + work.2 - wp) / 2, work.1 + 12, work, true);
    assert!(island.take_snap_redraw_pending());
    island.hide();
    assert!(!island.motion_timer_armed());
    Ok(())
}

#[test]
fn toggle_show_idle_false_hides_empty_island_immediately() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let mut idle_on = (*crate::state::fixture_view_state(true, false)).clone();
    idle_on.agents.clear();
    idle_on.agent_enabled = true;
    idle_on.agent_show_island = true;
    idle_on.agent_island_show_idle = true;
    let mut idle_off = idle_on.clone();
    idle_off.agent_island_show_idle = false;

    let mut island = IslandSurface::new(200, 20, true, false)?;
    island.reconcile_visibility(&idle_on, &renderer);
    assert!(island.is_visible());
    island.reconcile_visibility(&idle_off, &renderer);
    assert!(!island.is_visible());

    let mut island2 = IslandSurface::new(200, 20, true, false)?;
    island2.show(&idle_on, &renderer)?;
    assert!(island2.is_visible());
    let mut state_arc = std::sync::Arc::new(idle_on);
    let mut main_win = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;
    let tmp_dir = std::env::temp_dir().join(format!("tpm-lane-b-m2-{}", std::process::id()));
    let _ = std::fs::create_dir_all(&tmp_dir);
    let mut persist = |_: bool, _: bool| {};
    crate::surfaces::island_menu::apply_island_menu_action_with_persist(
        crate::surfaces::island_menu::IslandMenuAction::ToggleShowIdle,
        &mut island2,
        &mut state_arc,
        &mut main_win,
        &tmp_dir,
        &renderer,
        &mut persist,
    );
    let _ = std::fs::remove_dir_all(&tmp_dir);
    assert!(!state_arc.agent_island_show_idle);
    assert!(!island2.is_visible());
    Ok(())
}

#[test]
fn set_expanded_idempotent_toggle_pin_mid_close_and_reduce_motion_slide() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let active = crate::state::fixture_view_state(true, false);
    let mut island = IslandSurface::new(200, 20, true, false)?;
    island.allow_motion_in_test = true;
    island.show(&active, &renderer)?;
    let (cw_col, _) = island.content_size_px();
    island.set_expanded(false, &active, &renderer)?;
    assert!(!island.morph.is_morphing() && !island.motion_timer_armed());
    assert_eq!(island.content_size_px().0, cw_col);

    island.set_expanded(true, &active, &renderer)?;
    assert!(island.morph.is_morphing() && island.motion_timer_armed());
    island.set_reduce_motion(true, &active);
    island.set_reduce_motion(false, &active);
    island.set_expanded(true, &active, &renderer)?;
    assert!(!island.morph.is_morphing() && !island.motion_timer_armed());
    let (cw_exp, _) = island.content_size_px();
    assert!(cw_exp > cw_col);

    island.set_expanded(false, &active, &renderer)?;
    assert!(island.morph.is_morphing() && island.motion_timer_armed());
    island.on_motion_timer(&active, &renderer);
    island.toggle_pin();
    assert!(island.is_pinned() && island.is_expanded());
    assert!(!island.morph.is_morphing() && !island.motion_timer_armed());
    island.render(&active, &renderer)?;
    assert_eq!(island.content_size_px().0, cw_exp);

    let work = island.current_work_area();
    let target = (work.0 + 120, work.1 + 12);
    island.morph.start_slide(island.pos(), target, false);
    island.sync_motion_timer();
    assert!(island.morph.has_slide());
    island.set_reduce_motion(true, &active);
    assert_eq!(island.pos(), target);

    let mut imenu = crate::surfaces::island_menu::IslandMenuSurface::new();
    imenu.show_at((240, 60), &island, &active, &renderer)?;
    assert!(island.is_menu_open());
    imenu.on_kill_focus(&island);
    assert!(!imenu.is_visible() && !island.is_menu_open());
    island.hide();
    Ok(())
}
