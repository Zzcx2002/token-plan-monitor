#![forbid(unsafe_code)]

//! Main Window wheel inertia spring (`k=380.0, c=39.0, ζ=1.0`) and boundary `rubberband(0.55)`.
//! Strictly disabled on `EDIT`-hosting pages (`Settings` / `Hookup`) and snapped on
//! tab switch, subtab switch, hide, scrollbar drag, resize, or `reduced_motion`.

use tpm_core::presentation::motion::{SpringPreset, SpringTrack};

/// Critically damped scroll inertia spring (`k = 380.0`, `c = 39.0`, `ζ = 1.0`).
pub const PRESET_SCROLL: SpringPreset = SpringPreset {
    stiffness: 380.0,
    damping: 39.0,
    eps_pos: 0.25,
    eps_vel: 1.5,
};

pub const RUBBERBAND_COEFF: f32 = 0.55;
pub const RUBBERBAND_MAX_DP: f32 = 42.0;
pub const WHEEL_STEP_DP: f32 = 44.0;
const INIT_FRAME_DT_S: f32 = 0.015;

/// Asymptotic rubberband pull offset (`c = 0.55`, bounded strictly within `(-max_dp, max_dp)`).
#[inline]
pub fn rubberband_offset(overshoot_dp: f32, max_dp: f32) -> f32 {
    if !overshoot_dp.is_finite() || !max_dp.is_finite() || max_dp <= 1e-4 {
        return 0.0;
    }
    let d = overshoot_dp.abs();
    if d <= 1e-4 {
        return 0.0;
    }
    let pull = (d * RUBBERBAND_COEFF * max_dp) / (max_dp + RUBBERBAND_COEFF * d);
    pull.copysign(overshoot_dp)
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ScrollAnimState {
    track: SpringTrack,
}

impl Default for ScrollAnimState {
    fn default() -> Self {
        Self::new()
    }
}

impl ScrollAnimState {
    pub const fn new() -> Self {
        Self {
            track: SpringTrack::new(0.0),
        }
    }

    #[inline]
    pub const fn value(&self) -> f32 {
        self.track.value()
    }

    #[inline]
    #[allow(dead_code)]
    pub const fn target(&self) -> f32 {
        self.track.target()
    }

    #[inline]
    #[allow(dead_code)]
    pub const fn velocity(&self) -> f32 {
        self.track.velocity()
    }

    #[inline]
    pub const fn is_active(&self) -> bool {
        self.track.is_active()
    }

    #[inline]
    pub fn snap(&mut self, pos: f32) {
        self.track.snap(pos);
    }

    /// Apply a (possibly coalesced) wheel delta linearly and advance one frame for zero lag.
    pub fn on_wheel(
        &mut self,
        delta: i16,
        max_scroll: f32,
        allow_rubberband: bool,
        instant: bool,
    ) -> f32 {
        let max_s = max_scroll.max(0.0);
        let step_dp = -(f32::from(delta) / 120.0) * WHEEL_STEP_DP;
        if instant {
            let next = (self.track.target() + step_dp).clamp(0.0, max_s);
            self.track.snap(next);
            return next;
        }
        let cur_val = self.track.value();
        let raw = self.track.target() + step_dp;
        if raw < 0.0 {
            if allow_rubberband && cur_val <= 0.5 {
                let pull = rubberband_offset(-cur_val - step_dp, RUBBERBAND_MAX_DP);
                self.track.snap(-pull.max(0.0));
                self.track.set_target(0.0, false);
            } else {
                self.track.set_target(0.0, false);
                self.track.step(INIT_FRAME_DT_S, PRESET_SCROLL);
            }
        } else if raw > max_s {
            if allow_rubberband && cur_val >= max_s - 0.5 {
                let pull = rubberband_offset(cur_val + step_dp - max_s, RUBBERBAND_MAX_DP);
                self.track.snap(max_s + pull.max(0.0));
                self.track.set_target(max_s, false);
            } else {
                self.track.set_target(max_s, false);
                self.track.step(INIT_FRAME_DT_S, PRESET_SCROLL);
            }
        } else {
            self.track.set_target(raw, false);
            self.track.step(INIT_FRAME_DT_S, PRESET_SCROLL);
        }
        self.track.value()
    }

    /// Advance scroll spring by `dt_s`; returns `true` while still moving.
    pub fn step(&mut self, dt_s: f32, max_scroll: f32, allow_rubberband: bool) -> bool {
        let max_s = max_scroll.max(0.0);
        let clamped_t = self.track.target().clamp(0.0, max_s);
        if (clamped_t - self.track.target()).abs() > 1e-4 {
            self.track.set_target(clamped_t, false);
        }
        let active = self.track.step(dt_s, PRESET_SCROLL);
        if !allow_rubberband {
            let v = self.track.value();
            if v < 0.0 || v > max_s {
                self.track.snap(v.clamp(0.0, max_s));
                return false;
            }
        }
        active
    }
}
