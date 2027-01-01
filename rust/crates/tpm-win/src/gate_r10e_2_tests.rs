#![forbid(unsafe_code)]

//! Wave R10E-2 gate tests covering `M-05..M-11`, `AC-R10E-06..08`, Truth Table rows 9–12,
//! `UpdateLayeredWindowInfo` ABI & fallback, `dib.blit_rect_to(null)`, and all 5 `size_of` limits.

use std::mem::{align_of, size_of};

use tpm_core::presentation::motion::EaseKind;

use crate::main_window::anim::{
    press_inset_px, supports_hover_press, MainAnimState, HOVER_IN_S, HOVER_OUT_S, PRESS_REBOUND,
};
use crate::main_window::controls::HitAction;
use crate::main_window::overlay_anim::{
    select_reveal_rect, OverlayAnimState, HOVER_TIP_IN_S, HOVER_TIP_SLIDE_DP, SELECT_CLOSE_S,
    SELECT_OPEN_S, TOAST_IN_S, TOAST_OUT_S, TOAST_SLIDE_DP,
};
use crate::main_window::overview_quota_anim::{OverviewQuotaAnimState, QUOTA_DELTA_THRESHOLD};
use crate::main_window::scroll_anim::{
    rubberband_offset, ScrollAnimState, PRESET_SCROLL, RUBBERBAND_COEFF, RUBBERBAND_MAX_DP,
    WHEEL_STEP_DP,
};
use crate::main_window::settings::{
    validation_shake_offset_dp, HookupAnim, PRESET_HOOKUP_DROPDOWN, SHAKE_DURATION_MS,
};
use crate::main_window::sidebar_anim::{SidebarState, SIDEBAR_WIDTH_SPRING, SPINNER_TAIL_S};
use crate::state::fixture_view_state;
use crate::surfaces::card::card_anim::{
    CardAnimState, CARD_PLAN_FADE_S, CARD_SPINNER_TAIL_S, PRESET_CARD_QUOTA,
};
use crate::surfaces::island::{
    flick_decay_factor, project_flick_delta_px, IslandMorphTracker, IslandSurface,
    FLICK_DECEL_PER_MS,
};
use crate::surfaces::island_menu::IslandMenuSurface;
use crate::surfaces::menu::{FluentMenuSurface, MenuAlign};
use crate::surfaces::validate_layered_frame;
use crate::surfaces::SharedRenderer;
use crate::win32_sys::dib::{clamp_dirty_rect, DibSurface};
use crate::win32_sys::dynload::UpdateLayeredWindowInfo;

#[test]
fn r10e2_size_of_and_align_invariants() {
    assert_eq!(size_of::<MainAnimState>(), 116);
    assert!(size_of::<MainAnimState>() <= 120);
    assert_eq!(size_of::<SidebarState>(), 48);
    assert_eq!(align_of::<SidebarState>(), 4);
    assert!(size_of::<CardAnimState>() <= 120);
    assert!(size_of::<IslandMorphTracker>() <= 120);
    #[cfg(target_pointer_width = "64")]
    assert_eq!(size_of::<UpdateLayeredWindowInfo>(), 80);
    #[cfg(target_pointer_width = "32")]
    assert_eq!(size_of::<UpdateLayeredWindowInfo>(), 40);
}

#[test]
fn r10e2_m05_scroll_spring_rubberband_and_coalesce() {
    assert!((PRESET_SCROLL.stiffness - 380.0).abs() < 1e-4);
    assert!((PRESET_SCROLL.damping - 39.0).abs() < 1e-4);
    assert!((RUBBERBAND_COEFF - 0.55).abs() < 1e-4);

    // Monotonic asymptotic rubberband strictly bounded by RUBBERBAND_MAX_DP.
    let p1 = rubberband_offset(10.0, RUBBERBAND_MAX_DP);
    let p2 = rubberband_offset(100.0, RUBBERBAND_MAX_DP);
    let p3 = rubberband_offset(10_000.0, RUBBERBAND_MAX_DP);
    assert!(p1 > 0.0 && p2 > p1 && p3 > p2 && p3 < RUBBERBAND_MAX_DP);
    assert_eq!(rubberband_offset(f32::NAN, RUBBERBAND_MAX_DP), 0.0);

    // Truth Table row 9: coalesced delta equals linear sum target, settles without overshoot.
    let mut s_coal = ScrollAnimState::new();
    let mut s_seq = ScrollAnimState::new();
    s_coal.on_wheel(-360, 400.0, true, false);
    for _ in 0..3 {
        s_seq.on_wheel(-120, 400.0, true, false);
    }
    assert!((s_coal.target() - 3.0 * WHEEL_STEP_DP).abs() < 1e-3);
    assert!((s_seq.target() - s_coal.target()).abs() < 1e-3);
    for _ in 0..40 {
        s_coal.step(0.015, 400.0, true);
    }
    assert!(!s_coal.is_active());
    assert!((s_coal.value() - 3.0 * WHEEL_STEP_DP).abs() <= PRESET_SCROLL.eps_pos + 1e-3);

    // EDIT-hosting pages disable rubberband strictly to [0, max_scroll].
    let mut s_edit = ScrollAnimState::new();
    let v_top = s_edit.on_wheel(240, 200.0, false, false);
    assert_eq!(v_top, 0.0);
    assert!(!s_edit.is_active());

    // Allowed rubberband pulls past 0 then rebounds cleanly to 0.
    let v_rb = s_edit.on_wheel(240, 200.0, true, false);
    assert!(v_rb < 0.0 && v_rb > -RUBBERBAND_MAX_DP);
    for _ in 0..60 {
        s_edit.step(0.015, 200.0, true);
    }
    assert!((s_edit.value() - 0.0).abs() <= PRESET_SCROLL.eps_pos + 1e-3);

    // Instant snap bypass.
    let mut s_inst = ScrollAnimState::new();
    let v_inst = s_inst.on_wheel(-120, 300.0, true, true);
    assert!((v_inst - WHEEL_STEP_DP).abs() < 1e-3);
    assert!(!s_inst.is_active());
}

#[test]
fn r10e2_m06_hover_press_whitelist_and_immediate_press() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert!(supports_hover_press(
        &HitAction::SettingsToggleAccountNotify
    ));
    assert!(supports_hover_press(&HitAction::SettingsToggleStartup));
    assert!(supports_hover_press(&HitAction::SettingsToggleSection(
        "prefs".to_string()
    )));
    assert!(supports_hover_press(&HitAction::JumpModelTokens(
        "gpt-5".to_string()
    )));
    assert!(supports_hover_press(&HitAction::SortHistoryTable(1)));
    // F-08: unconsumed entries removed so they do not arm a dead 64Hz timer.
    assert!(!supports_hover_press(&HitAction::ToggleSubagentExpand(
        "g1".to_string()
    )));
    assert!(!supports_hover_press(&HitAction::SettingsToggleReveal(1)));
    assert!(!supports_hover_press(
        &HitAction::SettingsSelectPlanAccount(0)
    ));
    assert!(!supports_hover_press(
        &HitAction::SettingsSelectMeteredAccount(0)
    ));
    assert!((HOVER_IN_S - 0.090).abs() < 1e-5);

    let ren = SharedRenderer::new();
    let state = (*fixture_view_state(true, false)).clone();

    // FluentMenu immediate press state on an actual item row (below summary card).
    let mut menu = FluentMenuSurface::new(true)?;
    menu.show_at(
        (400, 600),
        (0, 0, 1920, 1040),
        &state,
        true,
        true,
        &ren,
        false,
        MenuAlign::RightAbove,
    )?;
    let m_pad = menu.shadow_pad_px();
    let m_scale = menu.scale();
    let m_row_x = m_pad + (40.0 * m_scale).round() as i32;
    let m_row_y = m_pad + ((6.0 + 64.0 + 8.0 + 14.5) * m_scale).round() as i32;
    menu.on_mouse_down(m_row_x, m_row_y, &state, &ren);
    assert!(menu.pressed_idx().is_some());
    menu.on_mouse_leave(&state, &ren);
    assert_eq!(menu.pressed_idx(), None);
    menu.on_mouse_down(m_row_x, m_row_y, &state, &ren);
    assert!(menu.pressed_idx().is_some());
    let _ = menu.on_click(m_row_x, m_row_y);
    assert_eq!(menu.pressed_idx(), None);
    menu.hide();

    // Island & IslandMenu immediate press state on an actual menu item row.
    let mut island = IslandSurface::new(200, 20, true, false)?;
    island.on_mouse_down(&state, &ren);
    assert!(island.is_pressed());
    island.clear_press(&state, &ren);
    assert!(!island.is_pressed());
    island.on_mouse_down(&state, &ren);
    assert!(island.on_drag_cancel());
    assert!(!island.is_pressed());
    assert!(!island.on_drag_cancel());

    let mut imenu = IslandMenuSurface::new();
    imenu.show_at((260, 40), &island, &state, &ren)?;
    let im_pad = imenu.shadow_pad_px();
    let im_scale = imenu.scale();
    let im_row_x = im_pad + (40.0 * im_scale).round() as i32;
    let im_row_y = im_pad + ((6.0 + 14.0) * im_scale).round() as i32;
    imenu.on_mouse_down(im_row_x, im_row_y, &state, &ren);
    assert_eq!(imenu.pressed_idx(), Some(0));
    imenu.on_mouse_leave(&state, &ren);
    assert_eq!(imenu.pressed_idx(), None);
    imenu.on_mouse_down(im_row_x, im_row_y, &state, &ren);
    assert_eq!(imenu.pressed_idx(), Some(0));
    let _ = imenu.on_click(im_row_x, im_row_y);
    assert_eq!(imenu.pressed_idx(), None);
    imenu.hide();
    Ok(())
}

#[test]
fn r10e2_m07_symmetric_menu_fade_and_pass2_opaque_transitions() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let ren = SharedRenderer::new();
    let state = (*fixture_view_state(true, false)).clone();

    // opacity == 0 rejected defensively.
    let buf = vec![255u8; 8 * 8 * 4];
    assert!(validate_layered_frame(0, &buf, 32, 8, 8).is_err());

    // FluentMenu interruptible 85ms fade-out: full open -> mid fade -> interrupt reopen -> settle.
    let mut menu = FluentMenuSurface::new(true)?;
    menu.set_test_allow_motion(true);
    menu.show_at(
        (400, 600),
        (0, 0, 1920, 1040),
        &state,
        true,
        true,
        &ren,
        false,
        MenuAlign::RightAbove,
    )?;
    for _ in 0..4 {
        menu.advance_anim_for_test(40);
    }
    assert!((menu.fade_alpha() - 1.0).abs() < 1e-3);
    menu.begin_fade_out();
    assert!(menu.is_fading_out());
    assert!(menu.is_visible());
    menu.advance_anim_for_test(30);
    let mid_alpha = menu.fade_alpha();
    assert!(menu.is_visible() && menu.is_fading_out() && mid_alpha > 0.0 && mid_alpha < 1.0);
    // Interruptible re-open reverses fade-out from live alpha without hiding.
    menu.show_at(
        (400, 600),
        (0, 0, 1920, 1040),
        &state,
        true,
        true,
        &ren,
        false,
        MenuAlign::RightAbove,
    )?;
    assert!(!menu.is_fading_out());
    assert!(menu.is_visible());
    assert!(menu.fade_alpha() > 0.05 && menu.fade_alpha() < 1.0);
    for _ in 0..4 {
        menu.advance_anim_for_test(40);
    }
    menu.begin_fade_out();
    for _ in 0..4 {
        menu.advance_anim_for_test(35);
    }
    assert!(!menu.is_visible() && !menu.anim_timer_armed());

    // IslandMenu interruptible 85ms fade-out: full open -> mid fade -> interrupt reopen -> settle.
    let island = IslandSurface::new(200, 20, true, false)?;
    let mut imenu = IslandMenuSurface::new();
    imenu.set_test_allow_motion(true);
    imenu.show_at((260, 40), &island, &state, &ren)?;
    for _ in 0..4 {
        imenu.advance_anim_for_test(40);
    }
    assert!((imenu.fade_alpha() - 1.0).abs() < 1e-3);
    imenu.begin_fade_out();
    assert!(imenu.is_fading_out() && imenu.anim_timer_armed());
    imenu.advance_anim_for_test(30);
    let im_mid = imenu.fade_alpha();
    assert!(imenu.is_visible() && imenu.is_fading_out() && im_mid > 0.0 && im_mid < 1.0);
    imenu.show_at((260, 40), &island, &state, &ren)?;
    assert!(!imenu.is_fading_out() && imenu.is_visible());
    assert!(imenu.fade_alpha() > 0.05 && imenu.fade_alpha() < 1.0);
    for _ in 0..4 {
        imenu.advance_anim_for_test(40);
    }
    imenu.begin_fade_out();
    for _ in 0..4 {
        imenu.advance_anim_for_test(35);
    }
    assert!(!imenu.is_visible() && !imenu.anim_timer_armed());

    // Truth Table row 10–11: MainWindow Pass-2 opaque clip-reveal & Y micro-slides.
    assert!((SELECT_OPEN_S - 0.130).abs() < 1e-5);
    assert!((SELECT_CLOSE_S - 0.095).abs() < 1e-5);
    assert!((HOVER_TIP_IN_S - 0.100).abs() < 1e-5);
    assert!((TOAST_IN_S - 0.160).abs() < 1e-5);
    assert!((TOAST_OUT_S - 0.120).abs() < 1e-5);
    let r_down = select_reveal_rect([10.0, 20.0, 100.0, 80.0], false, 0.5);
    assert!((r_down[1] - 20.0).abs() < 1e-3 && (r_down[3] - 40.0).abs() < 1e-3);
    let r_up = select_reveal_rect([10.0, 20.0, 100.0, 80.0], true, 0.5);
    assert!((r_up[1] - 60.0).abs() < 1e-3 && (r_up[3] - 40.0).abs() < 1e-3);

    let mut ov = OverlayAnimState::new();
    let tip_start = ov.sync_hover_tip(Some(&["Line 1".to_string()]), false);
    assert!((tip_start - HOVER_TIP_SLIDE_DP).abs() < 1e-3);
    for _ in 0..4 {
        ov.step(0.040);
    }
    let tip_end = ov.sync_hover_tip(Some(&["Line 1".to_string()]), false);
    assert!(tip_end.abs() < 1e-3);

    ov.sync_toast_show(false);
    assert!((ov.toast_slide_y_dp() - TOAST_SLIDE_DP).abs() < 1e-3);
    for _ in 0..6 {
        ov.step(0.040);
    }
    assert!(ov.toast_slide_y_dp().abs() < 1e-3);
    ov.begin_toast_close("ok".to_string(), false, false);
    assert!(ov.toast_closing().is_some());
    for _ in 0..5 {
        ov.step(0.040);
    }
    assert!(ov.toast_closing().is_none());
    Ok(())
}

#[test]
fn r10e2_m08_overview_quota_spring_threshold() {
    assert!((QUOTA_DELTA_THRESHOLD - 0.5).abs() < 1e-5);
    assert!((PRESET_CARD_QUOTA.stiffness - 310.0).abs() < 1e-4);
    assert!((PRESET_CARD_QUOTA.damping - 35.21).abs() < 1e-4);

    let mut st = (*fixture_view_state(true, false)).clone();
    let mut qa = OverviewQuotaAnimState::new();
    // Seed initial values silently.
    assert!(!qa.sync_from_state(&st, false));
    assert!(!qa.is_active());

    // Truth Table row 12: delta < 0.5% snaps silently without arming spring.
    let orig = st.accounts[0].windows[0].used_percent;
    st.accounts[0].windows[0].used_percent = (orig + 0.3).min(100.0);
    assert!(!qa.sync_from_state(&st, false));
    assert!(!qa.is_active());

    // Delta >= 0.5% arms PRESET_CARD_QUOTA spring and converges cleanly.
    st.accounts[0].windows[0].used_percent = (orig + 20.0).min(100.0);
    assert!(qa.sync_from_state(&st, false));
    assert!(qa.is_active());
    for _ in 0..60 {
        qa.step(0.015);
    }
    assert!(!qa.is_active());
    let expected = (100.0 - st.accounts[0].windows[0].used_percent).clamp(0.0, 100.0);
    let (v, active) = qa.value_for(
        0,
        0,
        &st.accounts[0].brand_id,
        &st.accounts[0].windows[0].label,
        -1.0,
    );
    assert!(!active && (v - expected).abs() <= 0.1);
    qa.clear();
}

#[test]
fn r10e2_m09_velocity_springs_and_spinner_tail() {
    assert!((SIDEBAR_WIDTH_SPRING.stiffness - 480.0).abs() < 1e-4);
    assert!((SIDEBAR_WIDTH_SPRING.damping - 43.8).abs() < 1e-4);
    assert!((SPINNER_TAIL_S - 0.120).abs() < 1e-5);
    assert!((PRESET_HOOKUP_DROPDOWN.stiffness - 420.0).abs() < 1e-4);
    assert!((PRESET_HOOKUP_DROPDOWN.damping - 41.0).abs() < 1e-4);

    let mut sb = SidebarState::new(false, 1280.0);
    let _ = sb.toggle_user_collapsed(1280.0, 200.0, false, false);
    assert!(sb.step(0.030, 30));
    let v_mid = sb.width_vel_dp_s();
    assert!(v_mid.abs() > 1.0);
    // Reverse mid-flight preserves non-zero velocity briefly.
    let _ = sb.toggle_user_collapsed(1280.0, 200.0, false, false);
    assert!((sb.width_vel_dp_s() - v_mid).abs() < 1e-2);

    // Spinner tail stays visible across <120ms then stops cleanly.
    assert!(sb.sync_refreshing(true, false, false));
    assert!(sb.sync_refreshing(false, false, false));
    assert!(sb.show_spinner() && sb.spin_tail_t() > 0.99);
    let _ = sb.step(0.040, 40);
    assert!(sb.show_spinner() && sb.spin_tail_t() > 0.0 && sb.spin_tail_t() < 1.0);
    for _ in 0..3 {
        let _ = sb.step(0.040, 40);
    }
    assert!(!sb.show_spinner() && sb.spin_tail_t() == 0.0);

    // HookupAnim velocity-carrying spring.
    let mut ha = HookupAnim::new(0.0, false);
    assert!(ha.retarget(true, false));
    assert!(ha.step(0.030));
    let hv = ha.velocity();
    assert!(hv > 0.1);
    assert!(ha.retarget(false, false));
    assert!((ha.velocity() - hv).abs() < 1e-3);
}

#[test]
fn r10e2_m10_shake_hover_press_rebound_and_subpixel_offset() {
    assert_eq!(SHAKE_DURATION_MS, 260);
    assert!((HOVER_IN_S - 0.090).abs() < 1e-5);
    assert!((HOVER_OUT_S - 0.140).abs() < 1e-5);
    assert!((PRESS_REBOUND.stiffness - 900.0).abs() < 1e-4);
    assert!((PRESS_REBOUND.damping - 60.0).abs() < 1e-4);
    assert_eq!(press_inset_px(0.5, 1.0), 0.5);

    // Reduced motion strictly yields 0.0px.
    assert_eq!(validation_shake_offset_dp(0.04, true), 0.0);
    assert_eq!(validation_shake_offset_dp(0.12, true), 0.0);
    // Damped sine formula match at t = 0.045s (~quarter cycle).
    let t = 0.045_f32;
    let expected = 5.0 * (-9.5 * t).exp() * (2.0 * std::f32::consts::PI * 5.5 * t).sin();
    let got = validation_shake_offset_dp(t, false);
    assert!(
        (got - expected).abs() < 1e-4,
        "got={got} expected={expected}"
    );
    assert_eq!(validation_shake_offset_dp(0.260, false), 0.0);
    assert_eq!(validation_shake_offset_dp(0.500, false), 0.0);
}

#[test]
fn r10e2_m11_flick_card_tail_and_plan_crossfade() {
    assert!((FLICK_DECEL_PER_MS - 0.99).abs() < 1e-5);
    assert!(flick_decay_factor(0.05) < flick_decay_factor(0.01));
    assert!((project_flick_delta_px((10_000.0, -10_000.0)).0 - 280.0).abs() < 1e-3);
    assert!((project_flick_delta_px((10_000.0, -10_000.0)).1 + 280.0).abs() < 1e-3);

    let mut m_no = IslandMorphTracker::new();
    let mut m_vel = IslandMorphTracker::new();
    m_no.start_slide_with_vel((100, 100), (200, 100), (0.0, 0.0), false);
    m_vel.start_slide_with_vel((100, 100), (200, 100), (1500.0, 0.0), false);
    let (p_no, _) = m_no.step(0.040);
    let (p_vel, _) = m_vel.step(0.040);
    assert!(matches!((p_vel, p_no), (Some(pv), Some(pn)) if pv.0 > pn.0));
    let mut final_pos = None;
    for _ in 0..20 {
        let (p, active) = m_vel.step(0.015);
        if p.is_some() {
            final_pos = p;
        }
        if !active {
            break;
        }
    }
    assert_eq!(final_pos, Some((200, 100)));

    // Card 120ms spinner tail + 140ms wheel plan crossfade.
    assert!((CARD_SPINNER_TAIL_S - 0.120).abs() < 1e-5);
    assert!((CARD_PLAN_FADE_S - 0.140).abs() < 1e-5);
    let st = fixture_view_state(true, false);
    let mut ca = CardAnimState::new(168.0);
    ca.snap_from_state(&st, 168.0);
    assert!(ca.set_refreshing(true, false));
    assert!(ca.step(0.050));
    let deg_before = ca.pose(&st).spinner_deg;
    assert!(deg_before > 0.0);
    assert!(ca.set_refreshing(false, false));
    assert!(ca.pose(&st).spin_tail_t > 0.99);
    assert!(ca.step(0.040));
    let p_mid = ca.pose(&st);
    assert!(p_mid.spinner_deg > deg_before && p_mid.spin_tail_t > 0.0);
    for _ in 0..10 {
        ca.step(0.020);
    }
    let p_done = ca.pose(&st);
    assert_eq!(p_done.spin_tail_t, 0.0);
    assert_eq!(p_done.spinner_deg, 0.0);

    ca.trigger_plan_crossfade(false);
    assert_eq!(ca.pose(&st).plan_fade_t, 0.0);
    ca.step(0.035);
    ca.step(0.035);
    assert!(ca.pose(&st).plan_fade_t > 0.4 && ca.pose(&st).plan_fade_t < 0.6);
    ca.trigger_plan_crossfade(true);
    assert_eq!(ca.pose(&st).plan_fade_t, 1.0);
    // EaseKind::Exit used for confirm_t is non-linear.
    assert!(EaseKind::Exit.sample(0.5) > 0.5);
}

#[test]
fn r10e2_m11_ulw_indirect_clamp_fallback_and_dib_null_guard() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    assert!(clamp_dirty_rect([10, 10, 10, 20], 100, 100).is_none());
    assert!(clamp_dirty_rect([50, 50, 20, 80], 100, 100).is_none());
    assert!(clamp_dirty_rect([-10, -10, 0, 0], 100, 100).is_none());
    assert!(clamp_dirty_rect([10, 10, 30, 30], 0, 100).is_none());
    let rc = clamp_dirty_rect([-5, 10, 150, 80], 100, 100).ok_or("expected clamped rect")?;
    assert_eq!((rc.left, rc.top, rc.right, rc.bottom), (0, 10, 100, 80));

    let dib = DibSurface::new(16, 16)?;
    // Defensive null dst_dc guard.
    assert!(dib.blit_rect_to(std::ptr::null_mut(), 0, 0, 8, 8).is_ok());

    // Without matching full frame or valid dirty rect, update_layered_dirty safely falls back.
    let win =
        crate::win32_sys::window::Win32Window::create(&crate::win32_sys::window::WindowSpec {
            title: "r10e2_ulw_test",
            x: -2000,
            y: -2000,
            width: 16,
            height: 16,
            layered: true,
            tool_window: true,
            resizable: false,
            is_dark: true,
            surface_rgb: (20, 22, 27),
            border_rgb: (50, 54, 64),
            small_round: false,
        })?;
    let used = dib.update_layered_dirty(win.hwnd(), (-2000, -2000), 255, [0, 0, 8, 8], false)?;
    assert!(!used);
    let used_empty =
        dib.update_layered_dirty(win.hwnd(), (-2000, -2000), 255, [8, 8, 8, 8], true)?;
    assert!(!used_empty);

    // Full present_layered -> matching present_layered_dirty exercises UpdateLayeredWindowIndirect.
    let mut backing = crate::surfaces::SurfaceBacking::new();
    let bdib = backing.ensure_dib(16, 16)?;
    for px in bdib.pixels_mut().as_chunks_mut::<4>().0 {
        *px = [180, 180, 180, 255];
    }
    backing.present_layered(&win, (-2000, -2000), 255)?;
    assert!(backing.has_cached_layered_frame());
    let used_indirect = backing.present_layered_dirty(&win, (-2000, -2000), 255, [2, 2, 10, 10])?;
    let sym_available = crate::win32_sys::dynload::user32()
        .is_some_and(|u| u.update_layered_window_indirect.is_some());
    assert_eq!(used_indirect, sym_available);
    Ok(())
}
