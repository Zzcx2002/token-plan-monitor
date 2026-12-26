#![forbid(unsafe_code)]
#![allow(dead_code)] // Wired in R9-1a

//! Pure zero-Win32, zero-heap `SidebarState` FSM (`<= 48 B`) for Wave R9 sidebar hysteresis,
//! transitions, refresh spin/pulse, theme icon pop, section accordion, and Rail tooltip timing.

use tpm_core::presentation::motion::EaseKind;

pub const SIDEBAR_EXPANDED_DP: f32 = 184.0;
pub const SIDEBAR_RAIL_DP: f32 = 56.0;
pub const SIDEBAR_AUTO_COLLAPSE_DP: f32 = 800.0;
pub const SIDEBAR_AUTO_RESTORE_DP: f32 = 840.0;
pub const TOOLTIP_DELAY_MS: u16 = 350;
pub const TOOLTIP_WARMUP_MS: u64 = 400;
pub const TOOLTIP_NONE: u8 = u8::MAX;

const F_USER_COL: u8 = 1 << 0;
const F_EFF_COL: u8 = 1 << 1;
const F_WAS_REF: u8 = 1 << 2;
const F_EDITS_DEF: u8 = 1 << 3;
const F_SEC_EXP: u8 = 1 << 4;
const F_SPIN: u8 = 1 << 5;

#[repr(u8)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TooltipPhase {
    Idle = 0,
    PendingDelay = 1,
    FadingIn = 2,
    Showing = 3,
    FadingOut = 4,
}

impl TooltipPhase {
    const fn from_u8(v: u8) -> Self {
        match v {
            1 => Self::PendingDelay,
            2 => Self::FadingIn,
            3 => Self::Showing,
            4 => Self::FadingOut,
            _ => Self::Idle,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ToggleOutcome {
    pub user_collapsed: bool,
    pub effective_collapsed: bool,
    pub widen_window_to_dp: Option<f32>,
}

/// Zero-heap `Copy` sidebar animation and hysteresis FSM (`size_of == 48 B`, `align_of == 4`).
#[derive(Clone, Copy, Debug)]
pub struct SidebarState {
    width_t: f32,
    tab_enter_t: f32,
    pub(crate) spinner_deg: f32,
    pub(crate) refresh_pulse_t: f32,
    theme_scale_t: f32,
    tooltip_alpha: f32,
    pub(crate) sec_anim_key: u32,
    sec_anim_t: f32,
    width_from_q4: u16,
    width_to_q4: u16,
    pub(crate) tooltip_delay_ms: u16,
    pre_transition_focus: u16,
    flags: u8,
    tab_enter_dir: i8,
    tooltip_item_idx: u8,
    tooltip_phase: u8,
    pub(crate) focus_slot: u8,
}

fn to_q4(dp: f32) -> u16 {
    (dp.max(0.0) * 4.0).round().clamp(0.0, f32::from(u16::MAX)) as u16
}
fn adv(v: &mut f32, dt: f32, dur: f32) -> bool {
    if *v >= 1.0 {
        return false;
    }
    *v = (*v + dt / dur).min(1.0);
    *v >= 1.0
}

impl SidebarState {
    pub fn new(user_collapsed: bool, initial_win_w_dp: f32) -> Self {
        let eff = user_collapsed || initial_win_w_dp < SIDEBAR_AUTO_COLLAPSE_DP;
        let w = to_q4(if eff {
            SIDEBAR_RAIL_DP
        } else {
            SIDEBAR_EXPANDED_DP
        });
        Self {
            width_t: 1.0,
            tab_enter_t: 1.0,
            spinner_deg: 0.0,
            refresh_pulse_t: 0.0,
            theme_scale_t: 1.0,
            tooltip_alpha: 0.0,
            sec_anim_key: 0,
            sec_anim_t: 1.0,
            width_from_q4: w,
            width_to_q4: w,
            tooltip_delay_ms: 0,
            pre_transition_focus: 0,
            flags: (u8::from(user_collapsed) * F_USER_COL) | (u8::from(eff) * F_EFF_COL),
            tab_enter_dir: 0,
            tooltip_item_idx: TOOLTIP_NONE,
            tooltip_phase: 0,
            focus_slot: 0,
        }
    }
    fn set_flag(&mut self, bit: u8, on: bool) {
        if on {
            self.flags |= bit;
        } else {
            self.flags &= !bit;
        }
    }
    pub const fn user_collapsed(&self) -> bool {
        (self.flags & F_USER_COL) != 0
    }
    pub const fn effective_collapsed(&self) -> bool {
        (self.flags & F_EFF_COL) != 0
    }
    pub const fn edits_deferred(&self) -> bool {
        (self.flags & F_EDITS_DEF) != 0
    }
    pub const fn is_spinning(&self) -> bool {
        (self.flags & F_SPIN) != 0
    }
    pub fn is_sec_settled(&self) -> bool {
        self.sec_anim_t >= 1.0
    }
    pub fn is_section_settled(&self, k: u32) -> bool {
        self.sec_anim_key != k || self.sec_anim_t >= 1.0
    }
    pub const fn tooltip_phase(&self) -> TooltipPhase {
        TooltipPhase::from_u8(self.tooltip_phase)
    }
    pub fn tooltip_item_idx(&self) -> Option<u8> {
        (self.tooltip_item_idx != TOOLTIP_NONE).then_some(self.tooltip_item_idx)
    }
    pub fn is_width_animating(&self) -> bool {
        self.width_t < 1.0
    }
    pub fn target_width_dp(&self) -> f32 {
        f32::from(self.width_to_q4) * 0.25
    }
    pub fn pre_transition_focus(&self) -> Option<u16> {
        (self.pre_transition_focus != 0).then_some(self.pre_transition_focus)
    }
    pub fn take_pre_transition_focus(&mut self) -> Option<u16> {
        let v = std::mem::take(&mut self.pre_transition_focus);
        (v != 0).then_some(v)
    }
    pub fn width_dp(&self) -> f32 {
        if self.width_t >= 1.0 {
            return self.target_width_dp();
        }
        let (a, b) = (f32::from(self.width_from_q4) * 0.25, self.target_width_dp());
        a + (b - a) * EaseKind::Move.sample(self.width_t.clamp(0.0, 1.0))
    }
    fn begin_width(&mut self, dp: f32, edit_focus: bool, instant: bool) {
        let to = to_q4(dp);
        if instant || edit_focus {
            self.width_from_q4 = to;
            self.width_to_q4 = to;
            self.width_t = 1.0;
        } else {
            self.width_from_q4 = to_q4(self.width_dp());
            self.width_to_q4 = to;
            self.width_t = 0.0;
            self.set_flag(F_EDITS_DEF, true);
        }
    }
    pub fn defer_edits(&mut self, focused_edit_id: Option<u16>) {
        self.set_flag(F_EDITS_DEF, true);
        if self.pre_transition_focus == 0 {
            self.pre_transition_focus = focused_edit_id.unwrap_or(0);
        }
    }
    /// Update effective collapse state from window width without mutating `user_collapsed`.
    pub fn sync_window_width(&mut self, w: f32, edit_focus: bool, instant: bool) -> bool {
        let next = self.user_collapsed()
            || w < SIDEBAR_AUTO_COLLAPSE_DP
            || (w < SIDEBAR_AUTO_RESTORE_DP && self.effective_collapsed());
        if next == self.effective_collapsed() {
            return false;
        }
        self.set_flag(F_EFF_COL, next);
        if !next {
            self.cancel_tooltip();
        }
        self.begin_width(if next { 56.0 } else { 184.0 }, edit_focus, instant);
        true
    }
    /// Toggle user collapse preference while preserving `focus_slot`.
    pub fn toggle_user_collapsed(
        &mut self,
        w: f32,
        mx: f32,
        ef: bool,
        inst: bool,
    ) -> ToggleOutcome {
        let mut widen = None;
        if !self.effective_collapsed() {
            self.flags |= F_USER_COL | F_EFF_COL;
            self.begin_width(SIDEBAR_RAIL_DP, ef, inst);
        } else {
            self.set_flag(F_USER_COL, false);
            widen = (w < SIDEBAR_AUTO_COLLAPSE_DP).then(|| SIDEBAR_AUTO_RESTORE_DP.min(mx));
            if !widen.is_some_and(|t| t < SIDEBAR_AUTO_COLLAPSE_DP) {
                self.set_flag(F_EFF_COL, false);
                self.cancel_tooltip();
                self.begin_width(SIDEBAR_EXPANDED_DP, ef, inst);
            } else {
                widen = None;
            }
        }
        ToggleOutcome {
            user_collapsed: self.user_collapsed(),
            effective_collapsed: self.effective_collapsed(),
            widen_window_to_dp: widen,
        }
    }
    /// Start L1 vertical micro-slide (`110ms`, `+-6dp`). Returns `true` when animation started.
    pub fn begin_tab_enter(
        &mut self,
        f: usize,
        t: usize,
        ed: bool,
        id: Option<u16>,
        i: bool,
    ) -> bool {
        if f == t {
            return false;
        }
        self.tab_enter_t = f32::from(u8::from(i));
        self.tab_enter_dir = if i {
            0
        } else if t > f {
            1
        } else {
            -1
        };
        if !i && ed {
            self.defer_edits(id);
        }
        !i
    }
    pub fn tab_enter_offset_dp(&self) -> f32 {
        if self.tab_enter_t >= 1.0 || self.tab_enter_dir == 0 {
            return 0.0;
        }
        let ease = 1.0 - EaseKind::Enter.sample(self.tab_enter_t.clamp(0.0, 1.0));
        f32::from(self.tab_enter_dir) * 6.0 * ease
    }
    /// Sync refresh spinner (`420 deg/s`) and clean-finish `220ms` pulse.
    pub fn sync_refreshing(&mut self, refreshing: bool, err: bool, inst: bool) -> bool {
        let was = (self.flags & F_WAS_REF) != 0;
        self.set_flag(F_WAS_REF, refreshing);
        self.set_flag(F_SPIN, refreshing && !inst);
        if refreshing {
            self.refresh_pulse_t = 0.0;
            if inst {
                self.spinner_deg = 0.0;
            }
        } else {
            self.spinner_deg = 0.0;
            if was && !err && !inst {
                self.refresh_pulse_t = 1.0;
            } else if err || inst {
                self.refresh_pulse_t = 0.0;
            }
        }
        self.is_spinning() || self.refresh_pulse_t > 0.0
    }
    pub fn trigger_theme_icon_pop(&mut self, inst: bool) {
        self.theme_scale_t = f32::from(u8::from(inst));
    }
    pub fn theme_icon_scale(&self) -> f32 {
        if self.theme_scale_t >= 1.0 {
            return 1.0;
        }
        0.82 + 0.18 * EaseKind::Enter.sample(self.theme_scale_t.clamp(0.0, 1.0))
    }
    pub fn trigger_section_anim(&mut self, key: u32, expanding: bool, inst: bool) {
        self.set_flag(F_SEC_EXP, expanding);
        let done = key == 0 || inst;
        self.sec_anim_key = if done { 0 } else { key };
        self.sec_anim_t = f32::from(u8::from(done));
    }
    pub fn section_open_t(&self, key: u32, expanded: bool) -> f32 {
        if self.sec_anim_key != key || self.sec_anim_t >= 1.0 {
            return f32::from(u8::from(expanded));
        }
        let p = self.sec_anim_t.clamp(0.0, 1.0);
        if (self.flags & F_SEC_EXP) != 0 {
            EaseKind::Enter.sample(p)
        } else {
            1.0 - EaseKind::Exit.sample(p)
        }
    }
    fn set_tooltip(&mut self, idx: u8, ph: TooltipPhase, delay: u16, alpha: f32) {
        self.tooltip_item_idx = idx;
        self.tooltip_phase = ph as u8;
        self.tooltip_delay_ms = delay;
        self.tooltip_alpha = alpha;
    }
    pub fn on_rail_hover_enter(&mut self, idx: u8, warmup: bool, inst: bool) {
        use TooltipPhase::*;
        if idx == TOOLTIP_NONE {
            return self.cancel_tooltip();
        }
        let ph = self.tooltip_phase();
        if self.tooltip_item_idx == idx && matches!(ph, PendingDelay | FadingIn | Showing) {
            return;
        }
        if inst {
            self.set_tooltip(idx, Showing, 0, 1.0);
        } else if warmup || matches!(ph, FadingIn | Showing) {
            let a = if self.tooltip_item_idx == idx && ph == FadingOut {
                self.tooltip_alpha
            } else {
                0.0
            };
            self.set_tooltip(idx, FadingIn, 0, a);
        } else {
            self.set_tooltip(idx, PendingDelay, TOOLTIP_DELAY_MS, 0.0);
        }
    }
    /// Leave Rail tooltip hover. Returns `true` iff caller should arm `400ms` warmup window.
    pub fn on_rail_hover_leave(&mut self, inst: bool) -> bool {
        use TooltipPhase::*;
        let ph = self.tooltip_phase();
        if ph == PendingDelay || (inst && ph != Idle) {
            self.cancel_tooltip();
        } else if ph != Idle {
            self.tooltip_phase = FadingOut as u8;
            self.tooltip_delay_ms = 0;
        }
        ph == Showing
    }
    pub fn cancel_tooltip(&mut self) {
        self.set_tooltip(TOOLTIP_NONE, TooltipPhase::Idle, 0, 0.0);
    }
    pub fn tooltip_alpha(&self) -> f32 {
        use TooltipPhase::*;
        match self.tooltip_phase() {
            Idle | PendingDelay => 0.0,
            FadingIn => EaseKind::Enter.sample(self.tooltip_alpha.clamp(0.0, 1.0)),
            Showing => 1.0,
            FadingOut => 1.0 - EaseKind::Exit.sample(1.0 - self.tooltip_alpha.clamp(0.0, 1.0)),
        }
    }
    /// Advance active tracks. `dt_s` clamps to `0.05s`; `PendingDelay` uses unclamped `raw_dt_ms`.
    pub fn step(&mut self, dt_s: f32, raw_dt_ms: u32) -> bool {
        use TooltipPhase::*;
        let dt = dt_s.clamp(0.0, 0.05);
        if adv(&mut self.width_t, dt, 0.140) {
            self.width_from_q4 = self.width_to_q4;
        }
        if adv(&mut self.tab_enter_t, dt, 0.110) {
            self.tab_enter_dir = 0;
        }
        if self.width_t >= 1.0 && self.tab_enter_t >= 1.0 {
            self.set_flag(F_EDITS_DEF, false);
        }
        if self.is_spinning() {
            self.spinner_deg = (self.spinner_deg + 420.0 * dt).rem_euclid(360.0);
        }
        if self.refresh_pulse_t > 0.0 {
            self.refresh_pulse_t = (self.refresh_pulse_t - dt / 0.220).max(0.0);
        }
        adv(&mut self.theme_scale_t, dt, 0.180);
        let sd = if self.flags & F_SEC_EXP != 0 {
            0.160
        } else {
            0.120
        };
        if adv(&mut self.sec_anim_t, dt, sd) {
            self.sec_anim_key = 0;
        }
        match self.tooltip_phase() {
            PendingDelay => {
                let d = raw_dt_ms.min(u32::from(u16::MAX)) as u16;
                self.tooltip_delay_ms = self.tooltip_delay_ms.saturating_sub(d);
                if self.tooltip_delay_ms == 0 {
                    self.tooltip_phase = FadingIn as u8;
                    self.tooltip_alpha = 0.0;
                }
            }
            FadingIn if adv(&mut self.tooltip_alpha, dt, 0.125) => {
                self.tooltip_phase = Showing as u8
            }
            FadingOut => {
                self.tooltip_alpha = (self.tooltip_alpha - dt / 0.095).max(0.0);
                if self.tooltip_alpha <= 0.0 {
                    self.cancel_tooltip();
                }
            }
            _ => {}
        }
        self.has_active_anim()
    }
    /// Return required `0x3044` period, or `None` when settled / `Showing` so timer is killed.
    pub fn desired_timer_period_ms(&self, base_ms: u16) -> Option<u16> {
        use TooltipPhase::*;
        let ph = self.tooltip_phase();
        let cont = self.width_t < 1.0
            || self.tab_enter_t < 1.0
            || self.is_spinning()
            || self.refresh_pulse_t > 0.0
            || self.theme_scale_t < 1.0
            || self.sec_anim_t < 1.0
            || matches!(ph, FadingIn | FadingOut);
        if cont {
            Some(base_ms.max(16))
        } else {
            (ph == PendingDelay).then(|| self.tooltip_delay_ms.clamp(16, TOOLTIP_DELAY_MS))
        }
    }
    pub fn has_active_anim(&self) -> bool {
        self.desired_timer_period_ms(16).is_some()
    }
    fn reset_tracks(&mut self) {
        self.width_from_q4 = self.width_to_q4;
        self.width_t = 1.0;
        self.tab_enter_t = 1.0;
        self.tab_enter_dir = 0;
        self.spinner_deg = 0.0;
        self.refresh_pulse_t = 0.0;
        self.theme_scale_t = 1.0;
        self.sec_anim_key = 0;
        self.sec_anim_t = 1.0;
    }
    pub fn snap_all(&mut self) {
        use TooltipPhase::*;
        self.reset_tracks();
        self.flags &= !(F_SPIN | F_EDITS_DEF | F_SEC_EXP);
        match self.tooltip_phase() {
            FadingIn => self.set_tooltip(self.tooltip_item_idx, Showing, 0, 1.0),
            PendingDelay | FadingOut => self.cancel_tooltip(),
            _ => {}
        }
    }
    /// Unconditionally stop all animations and clear deferred edits on window hide.
    pub fn on_hide(&mut self) {
        self.reset_tracks();
        self.pre_transition_focus = 0;
        self.cancel_tooltip();
        self.flags &= !(F_WAS_REF | F_SPIN | F_EDITS_DEF | F_SEC_EXP);
    }
}

#[cfg(test)]
mod tests {
    use super::{TooltipPhase::*, *};
    use std::mem::{align_of, size_of};
    fn steps(s: &mut SidebarState, n: usize) {
        for _ in 0..n {
            s.step(0.05, 50);
        }
    }
    fn tog(w: f32, mx: f32) -> (bool, bool, Option<f32>) {
        let mut s = SidebarState::new(true, w);
        let o = s.toggle_user_collapsed(w, mx, false, true);
        (
            o.user_collapsed,
            o.effective_collapsed,
            o.widen_window_to_dp,
        )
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
            assert_eq!(
                s.sync_window_width(f32::from(w), f, t),
                bits & 2 != 0,
                "w={w}"
            );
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
        assert_eq!(tog(760.0, 820.0), (f, f, Some(820.0)));
        assert_eq!(tog(760.0, 780.0), (f, t, None));
        assert_eq!(tog(810.0, 1920.0), (f, f, None));
    }

    #[test]
    fn retarget_tab_spin_pulse_theme_and_section() {
        let mut s = SidebarState::new(false, 920.0);
        assert!(s.sync_window_width(760.0, false, false) && s.edits_deferred());
        s.step(0.05, 50);
        let mid = s.width_dp();
        assert!(mid < 184.0 && mid > 56.0 && s.sync_window_width(900.0, false, false));
        assert!((s.width_dp() - mid).abs() <= 0.25);
        steps(&mut s, 4);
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
        steps(&mut s, 5);
        assert_eq!(s.refresh_pulse_t, 0.0);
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
        let mut s = SidebarState::new(true, 760.0);
        assert_eq!(s.desired_timer_period_ms(16), None);
        s.on_rail_hover_enter(1, false, false);
        assert!(s.tooltip_phase() == PendingDelay && s.tooltip_item_idx() == Some(1));
        assert_eq!(s.desired_timer_period_ms(16), Some(350));
        s.step(0.05, 200);
        assert!(s.tooltip_delay_ms == 150 && s.desired_timer_period_ms(16) == Some(150));
        s.step(0.05, 142);
        assert_eq!(s.desired_timer_period_ms(16), Some(16));
        s.step(0.008, 8);
        assert!(s.tooltip_phase() == FadingIn && s.desired_timer_period_ms(16) == Some(16));
        steps(&mut s, 3);
        assert!(s.tooltip_phase() == Showing && s.desired_timer_period_ms(16).is_none());
        assert!(s.on_rail_hover_leave(false) && s.desired_timer_period_ms(16) == Some(16));
        steps(&mut s, 2);
        assert!(s.tooltip_phase() == Idle && s.tooltip_item_idx().is_none());
        s.on_rail_hover_enter(2, true, false);
        assert!(s.tooltip_phase() == FadingIn && !s.on_rail_hover_leave(false));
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
        assert!(!s.has_active_anim() && s.desired_timer_period_ms(16).is_none());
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
}
