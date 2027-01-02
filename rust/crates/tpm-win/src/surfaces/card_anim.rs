#![forbid(unsafe_code)]

//! Zero-heap `Copy` animation state and pose for `DesktopCardSurface` (`0x512`).

use tpm_core::presentation::display_remaining;
use tpm_core::presentation::motion::{EaseKind, SpringPreset, SpringTrack};

use crate::state::{CardPlanMode, CardTabMode, ViewState};

/// Single demand-driven card animation timer (absorbs legacy `0x511` spinner).
pub const CARD_ANIM_TIMER_ID: usize = 0x512;
pub const CARD_ANIM_TICK_MS: u32 = 15;

/// Critically damped segmented-thumb spring (`k=510, ζ=1.0`; outer-frame height spring retired in R10E-1).
pub const PRESET_CARD_THUMB_HEIGHT: SpringPreset = SpringPreset {
    stiffness: 510.0,
    damping: 45.17,
    eps_pos: 0.002,
    eps_vel: 0.01,
};

/// Critically damped quota bar/ring value spring (`k=310, ζ=1.0`, ~220–240ms, zero bounce).
pub const PRESET_CARD_QUOTA: SpringPreset = SpringPreset {
    stiffness: 310.0,
    damping: 35.21,
    eps_pos: 0.05,
    eps_vel: 0.1,
};

pub const HOVER_IN_S: f32 = 0.090;
pub const HOVER_OUT_S: f32 = 0.140;
pub const PRESS_OUT_S: f32 = 0.125;
pub const SPINNER_DEG_PER_S: f32 = 420.0;
pub const CARD_SPINNER_TAIL_S: f32 = 0.120;
pub const CARD_PLAN_FADE_S: f32 = 0.140;
pub const CONFIRM_PULSE_S: f32 = 0.220;
const MAX_DT_S: f32 = 0.05;
const SUBSTEP_S: f32 = 0.008;
const QUOTA_DELTA_THRESHOLD: f32 = 0.5;
const FLAG_SEEDED: u8 = 1 << 0;
const FLAG_RESIZING: u8 = 1 << 1;
const FLAG_REFRESHING: u8 = 1 << 2;

#[path = "card_anim_trackers.rs"]
mod trackers;
pub(crate) use self::trackers::{CardControlId, HoverTracker, PressTracker};

/// Complete zero-heap animation state stored directly in `DesktopCardSurface` (`<= 120 B`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct CardAnimState {
    thumb: SpringTrack,
    height_dp: f32,
    quota_val: [f32; 4],
    quota_vel: [f32; 4],
    quota_tgt: [f32; 4],
    pub(crate) hover: HoverTracker,
    pub(crate) press: PressTracker,
    spinner_deg: f32,
    spin_tail_t: f32,
    plan_fade_t: f32,
    confirm_t: f32,
    quota_active_mask: u8,
    flags: u8,
}

const _: () = assert!(std::mem::size_of::<CardAnimState>() <= 120);

fn state_thumb_target(state: &ViewState) -> f32 {
    if state.card_tab_mode == CardTabMode::Plans {
        0.0
    } else {
        1.0
    }
}

fn state_quota_targets(state: &ViewState) -> [f32; 4] {
    let mut out = [0.0_f32; 4];
    if state.card_tab_mode != CardTabMode::Plans {
        return out;
    }
    if state.card_plan_mode == CardPlanMode::Stacked && state.accounts.len() > 1 {
        for (i, acc) in state.accounts.iter().take(4).enumerate() {
            if let Some(wq) = acc.windows.first() {
                out[i] = display_remaining(wq.used_percent).clamp(0.0, 100.0) as f32;
            }
        }
    } else if let Some(acc) = state.active_plan() {
        for (i, wq) in acc.windows.iter().take(4).enumerate() {
            out[i] = display_remaining(wq.used_percent).clamp(0.0, 100.0) as f32;
        }
    }
    out
}

impl CardAnimState {
    pub(crate) const fn new(initial_height_dp: f32) -> Self {
        Self {
            thumb: SpringTrack::new(0.0),
            height_dp: initial_height_dp,
            quota_val: [0.0; 4],
            quota_vel: [0.0; 4],
            quota_tgt: [0.0; 4],
            hover: HoverTracker::new(),
            press: PressTracker::new(),
            spinner_deg: 0.0,
            spin_tail_t: 0.0,
            plan_fade_t: 1.0,
            confirm_t: 0.0,
            quota_active_mask: 0,
            flags: 0,
        }
    }

    pub(crate) fn snap_from_state(&mut self, state: &ViewState, height_dp: f32) {
        self.thumb.snap(state_thumb_target(state));
        self.height_dp = height_dp;
        let q = state_quota_targets(state);
        self.quota_val = q;
        self.quota_tgt = q;
        self.quota_vel = [0.0; 4];
        self.quota_active_mask = 0;
        self.hover.snap_clear();
        self.press.cancel();
        self.spinner_deg = 0.0;
        self.spin_tail_t = 0.0;
        self.plan_fade_t = 1.0;
        self.confirm_t = 0.0;
        self.flags = FLAG_SEEDED
            | if state.is_refreshing {
                FLAG_REFRESHING
            } else {
                0
            };
    }

    pub(crate) fn snap_all(&mut self) {
        self.thumb.snap(self.thumb.target());
        self.quota_val = self.quota_tgt;
        self.quota_vel = [0.0; 4];
        self.quota_active_mask = 0;
        self.hover.snap_clear();
        self.press.cancel();
        self.confirm_t = 0.0;
        self.flags &= !FLAG_REFRESHING;
        self.spinner_deg = 0.0;
        self.spin_tail_t = 0.0;
        self.plan_fade_t = 1.0;
    }

    pub(crate) fn snap_height(&mut self, h_dp: f32) {
        self.height_dp = h_dp;
    }

    pub(crate) const fn is_resizing(&self) -> bool {
        (self.flags & FLAG_RESIZING) != 0
    }

    pub(crate) const fn is_refreshing(&self) -> bool {
        (self.flags & FLAG_REFRESHING) != 0
    }

    pub(crate) fn set_resizing(&mut self, resizing: bool, cur_h_dp: f32) {
        self.flags = if resizing {
            self.flags | FLAG_RESIZING
        } else {
            self.flags & !FLAG_RESIZING
        };
        self.height_dp = cur_h_dp;
    }

    pub(crate) fn trigger_plan_crossfade(&mut self, instant: bool) {
        self.plan_fade_t = if instant { 1.0 } else { 0.0 };
    }

    pub(crate) fn set_refreshing(&mut self, active: bool, instant: bool) -> bool {
        let was = self.is_refreshing();
        if active {
            self.flags |= FLAG_REFRESHING;
            self.spin_tail_t = 0.0;
        } else {
            self.flags &= !FLAG_REFRESHING;
            if was && !instant {
                self.spin_tail_t = 1.0;
                self.confirm_t = 1.0;
                return true;
            }
            if instant {
                self.spinner_deg = 0.0;
                self.spin_tail_t = 0.0;
                self.confirm_t = 0.0;
            }
        }
        was != active
    }

    pub(crate) const fn current_height_dp(&self) -> f32 {
        self.height_dp
    }

    pub(crate) const fn target_height_dp(&self) -> f32 {
        self.height_dp
    }

    pub(crate) const fn height_active(&self) -> bool {
        false
    }

    #[cfg(test)]
    pub(crate) const fn quota_active(&self) -> bool {
        self.quota_active_mask != 0
    }

    pub(crate) fn sync_from_state(
        &mut self,
        state: &ViewState,
        target_h_dp: f32,
        instant: bool,
    ) -> bool {
        if (self.flags & FLAG_SEEDED) == 0 {
            self.snap_from_state(state, target_h_dp);
            return false;
        }
        let mut active = self.thumb.set_target(state_thumb_target(state), instant);
        // R10E-1 (A2/C-02): DesktopCard outer-frame height spring retired; atomic SetWindowPos.
        self.height_dp = target_h_dp;
        if state.card_tab_mode != CardTabMode::Plans {
            self.quota_val = self.quota_tgt;
            self.quota_vel = [0.0; 4];
            self.quota_active_mask = 0;
        } else {
            for (i, &target) in state_quota_targets(state).iter().enumerate() {
                let bit = 1u8 << i;
                if instant {
                    self.quota_val[i] = target;
                    self.quota_tgt[i] = target;
                    self.quota_vel[i] = 0.0;
                    self.quota_active_mask &= !bit;
                } else if (target - self.quota_tgt[i]).abs() >= QUOTA_DELTA_THRESHOLD
                    || (self.quota_active_mask & bit) != 0
                {
                    self.quota_tgt[i] = target;
                    if (self.quota_val[i] - target).abs() > PRESET_CARD_QUOTA.eps_pos
                        || self.quota_vel[i].abs() > PRESET_CARD_QUOTA.eps_vel
                    {
                        self.quota_active_mask |= bit;
                        active = true;
                    }
                } else {
                    self.quota_val[i] = target;
                    self.quota_tgt[i] = target;
                }
            }
        }
        active |= self.set_refreshing(state.is_refreshing, instant);
        active || self.needs_tick()
    }

    pub(crate) fn step(&mut self, dt_s: f32) -> bool {
        if !dt_s.is_finite() || dt_s <= 0.0 {
            return self.needs_tick();
        }
        let dt = dt_s.min(MAX_DT_S);
        let mut moving = self.thumb.is_active() && self.thumb.step(dt, PRESET_CARD_THUMB_HEIGHT);
        for i in 0..4 {
            let bit = 1u8 << i;
            if (self.quota_active_mask & bit) == 0 {
                continue;
            }
            let (mut rem, tgt) = (dt, self.quota_tgt[i]);
            while rem > 0.0 {
                let h = rem.min(SUBSTEP_S);
                let a = -PRESET_CARD_QUOTA.stiffness * (self.quota_val[i] - tgt)
                    - PRESET_CARD_QUOTA.damping * self.quota_vel[i];
                self.quota_vel[i] += a * h;
                self.quota_val[i] += self.quota_vel[i] * h;
                rem -= h;
            }
            self.quota_val[i] = self.quota_val[i].clamp(0.0, 100.0);
            if (self.quota_val[i] - tgt).abs() <= PRESET_CARD_QUOTA.eps_pos
                && self.quota_vel[i].abs() <= PRESET_CARD_QUOTA.eps_vel
            {
                self.quota_val[i] = tgt;
                self.quota_vel[i] = 0.0;
                self.quota_active_mask &= !bit;
            } else {
                moving = true;
            }
        }
        moving |= self.hover.step(dt);
        moving |= self.press.step(dt);
        if self.is_refreshing() {
            self.spinner_deg = (self.spinner_deg + SPINNER_DEG_PER_S * dt) % 360.0;
            moving = true;
        } else if self.spin_tail_t > 0.0 {
            let decay = 1.0 - EaseKind::Exit.sample(1.0 - self.spin_tail_t);
            self.spinner_deg = (self.spinner_deg + SPINNER_DEG_PER_S * decay * dt) % 360.0;
            self.spin_tail_t = (self.spin_tail_t - dt / CARD_SPINNER_TAIL_S).max(0.0);
            if self.spin_tail_t == 0.0 {
                self.spinner_deg = 0.0;
            } else {
                moving = true;
            }
        }
        if self.plan_fade_t < 1.0 {
            self.plan_fade_t = (self.plan_fade_t + dt / CARD_PLAN_FADE_S).min(1.0);
            moving |= self.plan_fade_t < 1.0;
        }
        if self.confirm_t > 0.0 {
            self.confirm_t = (self.confirm_t - dt / CONFIRM_PULSE_S).max(0.0);
            moving |= self.confirm_t > 0.0;
        }
        moving
    }

    pub(crate) const fn needs_tick(&self) -> bool {
        self.thumb.is_active()
            || self.quota_active_mask != 0
            || self.hover.is_active()
            || self.press.is_active()
            || self.is_refreshing()
            || self.spin_tail_t > 0.0
            || self.plan_fade_t < 1.0
            || self.confirm_t > 0.0
    }

    pub(crate) fn pose(&self, _state: &ViewState) -> CardAnimPose {
        let confirm_eased = if self.confirm_t > 0.0 {
            1.0 - EaseKind::Exit.sample(1.0 - self.confirm_t)
        } else {
            0.0
        };
        CardAnimPose {
            thumb_frac: self.thumb.value().clamp(0.0, 1.0),
            quota_pcts: self.quota_val,
            hover: self.hover,
            press: self.press,
            spinner_deg: self.spinner_deg,
            spin_tail_t: self.spin_tail_t,
            plan_fade_t: self.plan_fade_t,
            confirm_t: confirm_eased,
        }
    }
}

/// Immutable per-frame animation snapshot passed to card renderers (deterministic when settled).
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct CardAnimPose {
    pub(crate) thumb_frac: f32,
    pub(crate) quota_pcts: [f32; 4],
    pub(crate) hover: HoverTracker,
    pub(crate) press: PressTracker,
    pub(crate) spinner_deg: f32,
    pub(crate) spin_tail_t: f32,
    pub(crate) plan_fade_t: f32,
    pub(crate) confirm_t: f32,
}

impl CardAnimPose {
    #[cfg_attr(not(feature = "ui-snapshot"), allow(dead_code))]
    pub(crate) fn settled(state: &ViewState) -> Self {
        Self {
            thumb_frac: state_thumb_target(state),
            quota_pcts: state_quota_targets(state),
            hover: HoverTracker::new(),
            press: PressTracker::new(),
            spinner_deg: 0.0,
            spin_tail_t: 0.0,
            plan_fade_t: 1.0,
            confirm_t: 0.0,
        }
    }

    pub(crate) fn hover_t(&self, id: CardControlId) -> f32 {
        self.hover.level(id)
    }

    pub(crate) fn press_t(&self, id: CardControlId) -> f32 {
        self.press.level(id)
    }

    pub(crate) fn press_inset_px(&self, id: CardControlId, scale: f32) -> f32 {
        self.press.inset_px(id, scale)
    }

    pub(crate) fn quota_rem(&self, idx: usize, fallback: f64) -> f64 {
        self.quota_pcts
            .get(idx)
            .map_or(fallback, |&v| f64::from(v.clamp(0.0, 100.0)))
    }
}

pub(crate) fn should_snap_instant(reduce_motion: bool) -> bool {
    cfg!(feature = "ui-snapshot")
        || reduce_motion
        || crate::win32_sys::window::no_activate_test_mode()
}

pub(crate) fn compute_min_track_px(
    min_w_dp: f64,
    min_h_dp: f64,
    scale: f64,
    work: (i32, i32, i32, i32),
    relax_h_dp: Option<f64>,
    floor_h_dp: f64,
) -> (i32, i32, bool) {
    let (ww, wh) = ((work.2 - work.0).max(1), (work.3 - work.1).max(1));
    let mw = ((min_w_dp * scale).ceil() as i32).min(ww);
    match relax_h_dp.filter(|&h| h < min_h_dp) {
        Some(rh) => {
            let mh = ((rh.max(floor_h_dp) * scale).floor() as i32).clamp(1, wh);
            (mw, mh, true)
        }
        None => (mw, ((min_h_dp * scale).ceil() as i32).min(wh), false),
    }
}
