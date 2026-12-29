use super::{TooltipPhase::*, *};
use std::mem::{align_of, size_of};
fn steps(s: &mut SidebarState, n: usize) {
    for _ in 0..n {
        s.step(0.05, 50);
    }
}
fn tog(w: f32, mx: f32, u: bool, e: bool, exp: Option<f32>) {
    let o = SidebarState::new(true, w).toggle_user_collapsed(w, mx, false, true);
    assert!(o.user_collapsed == u && o.effective_collapsed == e && o.widen_window_to_dp == exp);
}

#[test]
fn layout_and_hysteresis_truth_table() {
    let (t, f) = (true, false);
    assert!(size_of::<SidebarState>() <= 48 && align_of::<SidebarState>() == 4);
    let mut s = SidebarState::new(f, 920.0);
    let _copy: SidebarState = s;
    assert!(!_copy.has_active_anim() && s.width_dp() == 184.0);
    s.focus_slot = 3;
    let ws = [920u16, 840, 839, 800, 799, 760, 800, 839, 840];
    for (w, bits) in ws.into_iter().zip([0u8, 0, 0, 0, 3, 1, 1, 1, 2]) {
        let chg = s.sync_window_width(f32::from(w), f, t);
        assert_eq!(chg, bits & 2 != 0, "w={w}");
        assert!(s.effective_collapsed() == (bits & 1 != 0) && !s.user_collapsed());
    }
    let mut u = SidebarState::new(t, 920.0);
    for w in [920.0, 760.0, 860.0] {
        assert!(!u.sync_window_width(w, f, t) && u.user_collapsed() && u.effective_collapsed());
    }
    let o = s.toggle_user_collapsed(920.0, 1920.0, f, t);
    assert!(o.user_collapsed && o.effective_collapsed && o.widen_window_to_dp.is_none());
    let o2 = s.toggle_user_collapsed(760.0, 1920.0, f, t);
    assert_eq!(o2.widen_window_to_dp, Some(840.0));
    assert!(!o2.user_collapsed && !o2.effective_collapsed && s.focus_slot == 3);
    tog(760.0, 820.0, f, f, Some(820.0));
    tog(760.0, 780.0, f, t, None);
    tog(810.0, 1920.0, f, f, None);
}

#[test]
fn retarget_tab_spin_pulse_theme_and_section() {
    let mut s = SidebarState::new(false, 920.0);
    assert!(s.sync_window_width(760.0, false, false) && s.edits_deferred());
    s.step(0.05, 50);
    let mid = s.width_dp();
    assert!(mid < 184.0 && mid > 56.0 && s.sync_window_width(900.0, false, false));
    assert!((s.width_dp() - mid).abs() <= 0.25);
    steps(&mut s, 12);
    assert!(!s.is_width_animating() && !s.edits_deferred() && s.width_dp() == 184.0);
    assert!(s.sync_window_width(760.0, true, false) && !s.is_width_animating());
    assert!(!s.edits_deferred() && s.width_dp() == 56.0);
    assert!(s.begin_tab_enter(0, 2, true, Some(42), false) && s.tab_enter_offset_dp() > 0.0);
    assert_eq!(s.pre_transition_focus(), Some(42));
    steps(&mut s, 3);
    assert!(s.tab_enter_offset_dp() == 0.0 && !s.edits_deferred());
    assert_eq!(s.take_pre_transition_focus(), Some(42));
    assert_eq!(s.take_pre_transition_focus(), None);
    assert!(s.begin_tab_enter(3, 1, false, None, false) && s.tab_enter_offset_dp() < 0.0);
    s.snap_all();
    assert!(!s.sync_refreshing(false, false, false) && s.sync_refreshing(true, false, false));
    s.step(0.05, 50);
    assert!((s.spinner_deg - 21.0).abs() < 0.01);
    steps(&mut s, 20);
    assert!(s.spinner_deg < 360.0 && s.sync_refreshing(false, false, false));
    assert_eq!(s.refresh_pulse_t, 1.0);
    assert!(s.show_spinner() && s.spin_tail_t() == 1.0);
    steps(&mut s, 5);
    assert_eq!(s.refresh_pulse_t, 0.0);
    assert!(!s.show_spinner() && s.spinner_deg == 0.0);
    s.sync_refreshing(true, false, false);
    assert!(!s.sync_refreshing(false, true, false) && s.refresh_pulse_t == 0.0);
    s.trigger_theme_icon_pop(false);
    assert!((s.theme_icon_scale() - 0.82).abs() < 1e-4);
    steps(&mut s, 4);
    assert_eq!(s.theme_icon_scale(), 1.0);
    s.trigger_section_anim(7, true, false);
    assert!(!s.is_sec_settled() && !s.is_section_settled(7) && s.is_section_settled(8));
    steps(&mut s, 4);
    assert!(s.is_sec_settled() && s.section_open_t(7, true) == 1.0);
    s.trigger_section_anim(7, false, false);
    steps(&mut s, 3);
    assert!(s.is_sec_settled() && s.section_open_t(7, false) == 0.0);
}

#[test]
fn tooltip_instant_and_on_hide() {
    let d = |s: &SidebarState| s.desired_timer_period_ms(16);
    let mut s = SidebarState::new(true, 760.0);
    assert!(d(&s).is_none());
    s.on_rail_hover_enter(1, false, false);
    assert!(s.tooltip_phase() == PendingDelay && s.tooltip_item_idx() == Some(1));
    assert_eq!(d(&s), Some(350));
    s.step(0.05, 200);
    assert!(s.tooltip_delay_ms == 150 && d(&s) == Some(150));
    s.step(0.05, 142);
    assert_eq!(d(&s), Some(16));
    s.step(0.008, 8);
    assert!(s.tooltip_phase() == FadingIn && d(&s) == Some(16));
    steps(&mut s, 3);
    assert!(s.tooltip_phase() == Showing && d(&s).is_none());
    assert!(s.on_rail_hover_leave(false) && d(&s) == Some(16));
    steps(&mut s, 2);
    assert!(s.tooltip_phase() == Idle && s.tooltip_item_idx().is_none());
    s.on_rail_hover_enter(2, true, false);
    assert!(s.tooltip_phase() == FadingIn && !s.on_rail_hover_leave(false));
    assert!(s.tooltip_phase() == Idle && d(&s).is_none() && s.tooltip_item_idx().is_none());
    s.on_rail_hover_enter(2, true, false);
    s.step(0.05, 50);
    assert!(!s.on_rail_hover_leave(false) && s.tooltip_phase() == FadingOut);
    for warm in [false, true] {
        s.cancel_tooltip();
        s.on_rail_hover_enter(3, warm, false);
        s.on_rail_hover_enter(3, false, true);
        assert!(s.tooltip_phase() == Showing && s.tooltip_alpha() == 1.0 && d(&s).is_none());
    }
    s.cancel_tooltip();
    s.on_rail_hover_enter(3, false, false);
    s.step(0.35, 350);
    assert_eq!(s.tooltip_phase(), FadingIn);
    s.cancel_tooltip();
    s.on_rail_hover_enter(4, false, false);
    s.trigger_theme_icon_pop(false);
    assert_eq!(s.desired_timer_period_ms(33), Some(33));
    let arm = |x: &mut SidebarState, inst: bool| {
        x.begin_tab_enter(0, 4, true, Some(9), inst);
        x.sync_refreshing(true, false, inst);
        x.trigger_theme_icon_pop(inst);
        x.trigger_section_anim(5, true, inst);
        x.on_rail_hover_enter(1, false, inst);
    };
    s.sync_window_width(920.0, false, true);
    arm(&mut s, true);
    assert!(!s.has_active_anim() && d(&s).is_none());
    let mut h = SidebarState::new(false, 920.0);
    h.toggle_user_collapsed(920.0, 1920.0, false, false);
    arm(&mut h, false);
    assert!(h.has_active_anim() && h.edits_deferred());
    h.on_hide();
    assert!(!h.has_active_anim() && !h.edits_deferred() && h.user_collapsed());
    assert!(h.effective_collapsed() && h.tooltip_item_idx().is_none());
    assert!(h.tooltip_phase() == Idle && h.pre_transition_focus().is_none());
    assert!(h.spinner_deg == 0.0 && h.refresh_pulse_t == 0.0 && h.tooltip_alpha() == 0.0);
}

#[test]
fn mid_flight_snap_and_partial_settle_edits_deferred() {
    let idle = |s: &SidebarState| !s.has_active_anim() && s.desired_timer_period_ms(16).is_none();
    for (ef, inst) in [(false, true), (true, false)] {
        let mut s = SidebarState::new(false, 920.0);
        assert!(s.sync_window_width(760.0, false, false) && s.edits_deferred());
        s.step(0.05, 50);
        assert!(s.sync_window_width(900.0, ef, inst) && !s.edits_deferred());
        assert!(idle(&s) && s.width_dp() == 184.0);
    }
    let mut t = SidebarState::new(false, 920.0);
    assert!(t.begin_tab_enter(0, 2, true, Some(77), false) && t.edits_deferred());
    t.step(0.05, 50);
    assert!(!t.begin_tab_enter(2, 4, true, None, true) && !t.edits_deferred() && idle(&t));
    assert!(t.tab_enter_offset_dp() == 0.0 && t.take_pre_transition_focus() == Some(77));
    for v in [true, false] {
        let mut x = SidebarState::new(false, 920.0);
        x.sync_window_width(760.0, false, false);
        x.begin_tab_enter(0, 2, true, Some(88), false);
        if v {
            x.begin_tab_enter(2, 3, true, None, true);
        } else {
            x.sync_window_width(900.0, true, false);
        }
        assert!(x.edits_deferred() && x.is_width_animating() == v);
        steps(&mut x, 12);
        assert!(!x.edits_deferred() && idle(&x) && x.take_pre_transition_focus() == Some(88));
    }
}
