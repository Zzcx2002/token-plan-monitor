#![forbid(unsafe_code)]
#![allow(dead_code)] // Wired in R9-1a

//! Pure zero-Win32, zero-heap `SidebarState` FSM (`48 B`, `align_of == 4`) for Wave R9/R10E
//! sidebar hysteresis, velocity-carrying width spring (`k=480, c=43.8`), refresh spin/tail/pulse,
//! theme icon pop, section accordion, and Rail tooltip timing.

use tpm_core::presentation::motion::{EaseKind, SpringPreset};

pub const SIDEBAR_EXPANDED_DP: f32 = 184.0;
pub const SIDEBAR_RAIL_DP: f32 = 56.0;
pub const SIDEBAR_AUTO_COLLAPSE_DP: f32 = 800.0;
pub const SIDEBAR_AUTO_RESTORE_DP: f32 = 840.0;
pub const TOOLTIP_DELAY_MS: u16 = 350;
pub const TOOLTIP_WARMUP_MS: u64 = 400;
pub const TOOLTIP_NONE: u8 = u8::MAX;
pub const SIDEBAR_WIDTH_SPRING: SpringPreset = SpringPreset {
    stiffness: 480.0,
    damping: 43.8,
    eps_pos: 0.15,
    eps_vel: 1.0,
};
pub const SPINNER_TAIL_S: f32 = 0.120;
const REFRESH_PULSE_S: f32 = 0.220;
const SPRING_SUBSTEP_S: f32 = 0.008;

const F_USER_COL: u8 = 1 << 0;
const F_EFF_COL: u8 = 1 << 1;
const F_WAS_REF: u8 = 1 << 2;
const F_EDITS_DEF: u8 = 1 << 3;
const F_SEC_EXP: u8 = 1 << 4;
const F_SPIN: u8 = 1 << 5;
const F_WIDTH_ANIM: u8 = 1 << 6;

#[repr(u8)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TooltipPhase {
    Idle = 0,
    PendingDelay = 1,
    FadingIn = 2,
    Showing = 3,
    FadingOut = 4,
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
    width_dp: f32,
    width_vel: f32,
    pub(crate) spinner_deg: f32,
    pub(crate) refresh_pulse_t: f32,
    pub(crate) sec_anim_key: u32,
    tooltip_alpha: f32,
    width_to_q4: u16,
    tab_enter_q16: u16,
    theme_scale_q16: u16,
    sec_anim_q16: u16,
    refresh_pulse_q16: u16,
    spin_tail_q16: u16,
    pub(crate) tooltip_delay_ms: u16,
    pre_transition_focus: u16,
    flags: u8,
    tab_enter_dir: i8,
    tooltip_item_idx: u8,
    tooltip_phase: u8,
    pub(crate) focus_slot: u8,
}

const _: () =
    assert!(std::mem::size_of::<SidebarState>() == 48 && std::mem::align_of::<SidebarState>() == 4);

fn to_q4(dp: f32) -> u16 {
    (dp.max(0.0) * 4.0).round().clamp(0.0, f32::from(u16::MAX)) as u16
}
fn q16_to_f(q: u16) -> f32 {
    f32::from(q) / f32::from(u16::MAX)
}
fn f_to_q16(v: f32) -> u16 {
    (v.clamp(0.0, 1.0) * f32::from(u16::MAX)).round() as u16
}
fn adv_q16(q: &mut u16, dt: f32, dur: f32) -> bool {
    if *q == u16::MAX {
        return false;
    }
    let next = (q16_to_f(*q) + dt / dur).min(1.0);
    *q = f_to_q16(next);
    *q == u16::MAX
}

impl SidebarState {
    pub fn new(user_collapsed: bool, initial_win_w_dp: f32) -> Self {
        let eff = user_collapsed || initial_win_w_dp < SIDEBAR_AUTO_COLLAPSE_DP;
        let w_dp = if eff { 56.0 } else { 184.0 };
        Self {
            width_dp: w_dp,
            width_vel: 0.0,
            spinner_deg: 0.0,
            refresh_pulse_t: 0.0,
            sec_anim_key: 0,
            tooltip_alpha: 0.0,
            width_to_q4: to_q4(w_dp),
            tab_enter_q16: u16::MAX,
            theme_scale_q16: u16::MAX,
            sec_anim_q16: u16::MAX,
            refresh_pulse_q16: 0,
            spin_tail_q16: 0,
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
        self.flags = if on {
            self.flags | bit
        } else {
            self.flags & !bit
        };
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
    pub const fn show_spinner(&self) -> bool {
        self.is_spinning() || self.spin_tail_q16 > 0
    }
    #[cfg(test)]
    pub const fn spin_tail_t(&self) -> f32 {
        self.spin_tail_q16 as f32 / u16::MAX as f32
    }
    #[cfg(test)]
    pub const fn width_vel_dp_s(&self) -> f32 {
        self.width_vel
    }
    pub fn is_sec_settled(&self) -> bool {
        self.sec_anim_q16 == u16::MAX
    }
    pub fn is_section_settled(&self, k: u32) -> bool {
        self.sec_anim_key != k || self.sec_anim_q16 == u16::MAX
    }
    pub const fn tooltip_phase(&self) -> TooltipPhase {
        use TooltipPhase::*;
        [Idle, PendingDelay, FadingIn, Showing, FadingOut]
            [(self.tooltip_phase * (self.tooltip_phase < 5) as u8) as usize]
    }
    pub fn tooltip_item_idx(&self) -> Option<u8> {
        (self.tooltip_item_idx != TOOLTIP_NONE).then_some(self.tooltip_item_idx)
    }
    pub const fn is_width_animating(&self) -> bool {
        (self.flags & F_WIDTH_ANIM) != 0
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
    pub const fn width_dp(&self) -> f32 {
        self.width_dp
    }
    fn sync_edits_deferred(&mut self) {
        if !self.is_width_animating() && self.tab_enter_q16 == u16::MAX {
            self.set_flag(F_EDITS_DEF, false);
        }
    }
    fn begin_width(&mut self, dp: f32, edit_focus: bool, instant: bool) {
        let to_q = to_q4(dp);
        let to_dp = f32::from(to_q) * 0.25;
        let snap = instant || edit_focus;
        self.width_to_q4 = to_q;
        if snap {
            self.width_dp = to_dp;
            self.width_vel = 0.0;
            self.set_flag(F_WIDTH_ANIM, false);
            self.sync_edits_deferred();
        } else {
            // Preserve live width_dp & width_vel for velocity-carrying spring retarget.
            self.set_flag(F_WIDTH_ANIM, true);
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
    pub fn toggle_user_collapsed(&mut self, w: f32, mx: f32, ef: bool, i: bool) -> ToggleOutcome {
        let mut widen = None;
        if !self.effective_collapsed() {
            self.flags |= F_USER_COL | F_EFF_COL;
            self.begin_width(SIDEBAR_RAIL_DP, ef, i);
        } else {
            self.set_flag(F_USER_COL, false);
            widen = (w < SIDEBAR_AUTO_COLLAPSE_DP)
                .then(|| SIDEBAR_AUTO_RESTORE_DP.min(mx))
                .filter(|&t| t >= SIDEBAR_AUTO_COLLAPSE_DP);
            if w >= SIDEBAR_AUTO_COLLAPSE_DP || widen.is_some() {
                self.set_flag(F_EFF_COL, false);
                self.cancel_tooltip();
                self.begin_width(SIDEBAR_EXPANDED_DP, ef, i);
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
        e: bool,
        k: Option<u16>,
        i: bool,
    ) -> bool {
        if f == t {
            return false;
        }
        self.tab_enter_q16 = if i { u16::MAX } else { 0 };
        self.tab_enter_dir = if i { 0 } else { i8::from(t > f) * 2 - 1 };
        if i {
            self.sync_edits_deferred();
        } else if e {
            self.defer_edits(k);
        }
        !i
    }
    pub fn tab_enter_offset_dp(&self) -> f32 {
        if self.tab_enter_q16 == u16::MAX || self.tab_enter_dir == 0 {
            return 0.0;
        }
        let ease = 1.0 - EaseKind::Enter.sample(q16_to_f(self.tab_enter_q16));
        f32::from(self.tab_enter_dir) * 6.0 * ease
    }
    /// Sync refresh spinner (`420 deg/s`), `120ms` tail decel, and `220ms` `EaseKind::Exit` pulse.
    pub fn sync_refreshing(&mut self, refreshing: bool, err: bool, inst: bool) -> bool {
        let was = (self.flags & F_WAS_REF) != 0;
        self.set_flag(F_WAS_REF, refreshing);
        self.set_flag(F_SPIN, refreshing && !inst);
        if refreshing {
            self.spin_tail_q16 = 0;
        } else if inst || err {
            self.spinner_deg = 0.0;
            self.spin_tail_q16 = 0;
        } else if was {
            self.spin_tail_q16 = u16::MAX;
        }
        if refreshing || err || inst {
            self.refresh_pulse_q16 = 0;
            self.refresh_pulse_t = 0.0;
        } else if was {
            self.refresh_pulse_q16 = u16::MAX;
            self.refresh_pulse_t = 1.0;
        }
        self.show_spinner() || self.refresh_pulse_t > 0.0
    }
    pub fn trigger_theme_icon_pop(&mut self, inst: bool) {
        self.theme_scale_q16 = if inst { u16::MAX } else { 0 };
    }
    pub fn theme_icon_scale(&self) -> f32 {
        if self.theme_scale_q16 == u16::MAX {
            return 1.0;
        }
        0.82 + 0.18 * EaseKind::Enter.sample(q16_to_f(self.theme_scale_q16))
    }
    pub fn trigger_section_anim(&mut self, key: u32, expanding: bool, inst: bool) {
        self.set_flag(F_SEC_EXP, expanding);
        let done = key == 0 || inst;
        self.sec_anim_key = if done { 0 } else { key };
        self.sec_anim_q16 = if done { u16::MAX } else { 0 };
    }
    pub fn section_open_t(&self, key: u32, expanded: bool) -> f32 {
        if self.sec_anim_key != key || self.sec_anim_q16 == u16::MAX {
            return f32::from(u8::from(expanded));
        }
        let p = q16_to_f(self.sec_anim_q16);
        if (self.flags & F_SEC_EXP) != 0 {
            EaseKind::Enter.sample(p)
        } else {
            1.0 - EaseKind::Exit.sample(p)
        }
    }
    fn set_tooltip(&mut self, idx: u8, ph: TooltipPhase, delay: u16, alpha: f32) {
        (self.tooltip_item_idx, self.tooltip_phase) = (idx, ph as u8);
        (self.tooltip_delay_ms, self.tooltip_alpha) = (delay, alpha);
    }
    pub fn on_rail_hover_enter(&mut self, idx: u8, warmup: bool, inst: bool) {
        use TooltipPhase::*;
        if idx == TOOLTIP_NONE {
            return self.cancel_tooltip();
        }
        let ph = self.tooltip_phase();
        if self.tooltip_item_idx == idx
            && (ph == Showing || (!inst && matches!(ph, PendingDelay | FadingIn)))
        {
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
        if ph == PendingDelay || (ph != Idle && (inst || self.tooltip_alpha <= 0.0)) {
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
        if self.is_width_animating() {
            let tgt = self.target_width_dp();
            let mut rem = dt;
            while rem > 0.0 {
                let h = rem.min(SPRING_SUBSTEP_S);
                let acc = -SIDEBAR_WIDTH_SPRING.stiffness * (self.width_dp - tgt)
                    - SIDEBAR_WIDTH_SPRING.damping * self.width_vel;
                self.width_vel += acc * h;
                self.width_dp += self.width_vel * h;
                rem -= h;
            }
            if (self.width_dp - tgt).abs() <= SIDEBAR_WIDTH_SPRING.eps_pos
                && self.width_vel.abs() <= SIDEBAR_WIDTH_SPRING.eps_vel
            {
                self.width_dp = tgt;
                self.width_vel = 0.0;
                self.set_flag(F_WIDTH_ANIM, false);
            }
        }
        if adv_q16(&mut self.tab_enter_q16, dt, 0.110) {
            self.tab_enter_dir = 0;
        }
        self.sync_edits_deferred();
        if self.is_spinning() {
            self.spinner_deg = (self.spinner_deg + 420.0 * dt).rem_euclid(360.0);
        } else if self.spin_tail_q16 > 0 {
            let rem = (q16_to_f(self.spin_tail_q16) - dt / SPINNER_TAIL_S).max(0.0);
            let elapsed = 1.0 - rem;
            let spd = 420.0 * (1.0 - EaseKind::Exit.sample(elapsed));
            self.spinner_deg = (self.spinner_deg + spd * dt).rem_euclid(360.0);
            self.spin_tail_q16 = f_to_q16(rem);
            if self.spin_tail_q16 == 0 {
                self.spinner_deg = 0.0;
            }
        }
        if self.refresh_pulse_q16 > 0 {
            let rem = (q16_to_f(self.refresh_pulse_q16) - dt / REFRESH_PULSE_S).max(0.0);
            self.refresh_pulse_q16 = f_to_q16(rem);
            self.refresh_pulse_t = if rem <= 0.0 {
                0.0
            } else {
                (1.0 - EaseKind::Exit.sample(1.0 - rem)).clamp(0.0, 1.0)
            };
        }
        adv_q16(&mut self.theme_scale_q16, dt, 0.180);
        let sd = [0.12, 0.16][usize::from(self.flags & F_SEC_EXP != 0)];
        if adv_q16(&mut self.sec_anim_q16, dt, sd) {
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
            FadingIn
                if {
                    self.tooltip_alpha = (self.tooltip_alpha + dt / 0.125).min(1.0);
                    self.tooltip_alpha >= 1.0
                } =>
            {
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
        let cont = self.is_width_animating()
            || self.tab_enter_q16 < u16::MAX
            || self.show_spinner()
            || self.refresh_pulse_t > 0.0
            || self.theme_scale_q16 < u16::MAX
            || self.sec_anim_q16 < u16::MAX
            || matches!(ph, FadingIn | FadingOut);
        if cont {
            Some(base_ms.max(10))
        } else {
            (ph == PendingDelay).then(|| self.tooltip_delay_ms.clamp(16, TOOLTIP_DELAY_MS))
        }
    }
    pub fn has_active_anim(&self) -> bool {
        self.desired_timer_period_ms(16).is_some()
    }
    fn reset_tracks(&mut self) {
        self.width_dp = self.target_width_dp();
        self.width_vel = 0.0;
        self.set_flag(F_WIDTH_ANIM, false);
        (self.tab_enter_q16, self.tab_enter_dir) = (u16::MAX, 0);
        (self.spinner_deg, self.refresh_pulse_t, self.theme_scale_q16) = (0.0, 0.0, u16::MAX);
        (self.refresh_pulse_q16, self.spin_tail_q16) = (0, 0);
        (self.sec_anim_key, self.sec_anim_q16) = (0, u16::MAX);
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
#[path = "sidebar_anim_tests.rs"]
mod tests;
