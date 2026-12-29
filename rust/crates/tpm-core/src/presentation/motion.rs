#![forbid(unsafe_code)]

//! Pure timing, cubic-bezier easing, and `SharedPulseClock` (30 ms / 32 Hz monotonic phase) state machine.
//! Mirrors `src/token_plan_monitor/ui_tk/motion_core.py` with Track 2 light-weight cadence.

use std::f64::consts::PI;

pub const DUR_TOOLTIP: u64 = 95;
pub const DUR_HOVER: u64 = 100;
pub const DUR_FAST: u64 = 120;
pub const DUR_HOVER_EXIT: u64 = 140;
pub const DUR_EXIT: u64 = 140;
pub const DUR_PRESS: u64 = 140;
pub const DUR_STANDARD: u64 = 180;
pub const DUR_MOVE: u64 = 220;
pub const DUR_DATA: u64 = 260;
pub const DUR_PULSE: u64 = 1200;

/// Production cadence for Rust native runtime (`30 ms` requested -> `31.25 ms / 32.0 Hz`).
pub const PULSE_INTERVAL_MS: u64 = 30;

/// Evaluate a unit cubic-bezier easing curve at normalized `t` in `[0.0, 1.0]`.
pub fn cubic_bezier(x1: f64, y1: f64, x2: f64, y2: f64, t: f64) -> f64 {
    if t <= 0.0 {
        return 0.0;
    }
    if t >= 1.0 {
        return 1.0;
    }
    let cx = 3.0 * x1;
    let bx = 3.0 * (x2 - x1) - cx;
    let ax = 1.0 - cx - bx;

    let cy = 3.0 * y1;
    let by = 3.0 * (y2 - y1) - cy;
    let ay = 1.0 - cy - by;

    let sample_x = |u: f64| ((ax * u + bx) * u + cx) * u;
    let sample_dx = |u: f64| (3.0 * ax * u + 2.0 * bx) * u + cx;
    let sample_y = |u: f64| ((ay * u + by) * u + cy) * u;

    let mut u = t;
    for _ in 0..5 {
        let err = sample_x(u) - t;
        if err.abs() < 1e-6 {
            return sample_y(u);
        }
        let dx = sample_dx(u);
        if dx.abs() < 1e-6 {
            break;
        }
        u -= err / dx;
    }
    let (mut lo, mut hi) = (0.0, 1.0);
    u = t;
    for _ in 0..12 {
        let x = sample_x(u);
        if (x - t).abs() < 1e-6 {
            break;
        }
        if x < t {
            lo = u;
        } else {
            hi = u;
        }
        u = 0.5 * (lo + hi);
    }
    sample_y(u)
}

pub fn ease_enter(t: f64) -> f64 {
    cubic_bezier(0.22, 1.0, 0.36, 1.0, t)
}

pub fn ease_exit(t: f64) -> f64 {
    cubic_bezier(0.32, 0.72, 0.0, 1.0, t)
}

pub fn ease_move(t: f64) -> f64 {
    cubic_bezier(0.25, 1.0, 0.5, 1.0, t)
}

pub fn ease_press(t: f64) -> f64 {
    cubic_bezier(0.25, 0.46, 0.45, 0.94, t)
}

pub fn ease_snap(t: f64) -> f64 {
    cubic_bezier(0.18, 1.04, 0.32, 1.0, t)
}

pub fn ease_in_out(t: f64) -> f64 {
    let clamped = t.clamp(0.0, 1.0);
    0.5 * (1.0 - (PI * clamped).cos())
}

/// Pure, timer-free `SharedPulseClock` state machine (`30 ms / 32 Hz monotonic phase`).
///
/// Stops automatically when:
/// - there are zero active subscribers,
/// - the surface is hidden,
/// - live window resizing is active, or
/// - `reduce_motion` is enabled (snaps immediately to `1.0`).
#[derive(Debug, Clone, PartialEq)]
pub struct SharedPulseClock {
    subscribers: usize,
    window_visible: bool,
    resizing: bool,
    reduce_motion: bool,
    period_ms: u64,
    interval_ms: u64,
    last_tick_ms: Option<u64>,
    phase: f32,
}

impl Default for SharedPulseClock {
    fn default() -> Self {
        Self::new()
    }
}

impl SharedPulseClock {
    pub const fn new() -> Self {
        Self {
            subscribers: 0,
            window_visible: true,
            resizing: false,
            reduce_motion: false,
            period_ms: DUR_PULSE,
            interval_ms: PULSE_INTERVAL_MS,
            last_tick_ms: None,
            phase: 0.0,
        }
    }

    pub fn subscribe(&mut self) {
        self.subscribers = self.subscribers.saturating_add(1);
    }

    pub fn unsubscribe(&mut self) {
        self.subscribers = self.subscribers.saturating_sub(1);
        if self.subscribers == 0 {
            self.last_tick_ms = None;
            self.phase = 0.0;
        }
    }

    pub fn set_window_visible(&mut self, visible: bool) {
        self.window_visible = visible;
        if !visible {
            self.last_tick_ms = None;
        }
    }

    pub fn set_resizing(&mut self, resizing: bool) {
        self.resizing = resizing;
        if resizing {
            self.last_tick_ms = None;
        }
    }

    pub fn set_reduce_motion(&mut self, reduce_motion: bool) {
        self.reduce_motion = reduce_motion;
        if reduce_motion {
            self.last_tick_ms = None;
            self.phase = 1.0;
        }
    }

    pub const fn is_running(&self) -> bool {
        self.subscribers > 0 && self.window_visible && !self.resizing && !self.reduce_motion
    }

    pub const fn phase(&self) -> f32 {
        self.phase
    }

    pub const fn interval_ms(&self) -> u64 {
        self.interval_ms
    }

    /// Return milliseconds until the next scheduled tick, or `None` when stopped.
    pub fn next_tick_ms(&self, now_ms: u64) -> Option<u64> {
        if !self.is_running() {
            return None;
        }
        match self.last_tick_ms {
            None => Some(self.interval_ms),
            Some(prev) => {
                let elapsed = now_ms.saturating_sub(prev);
                Some(self.interval_ms.saturating_sub(elapsed))
            }
        }
    }

    /// Advance the clock to `now_ms`. Returns `Some(phase)` in `[0.0, 1.0]` when a frame is due.
    pub fn advance_to(&mut self, now_ms: u64) -> Option<f32> {
        if !self.is_running() {
            return None;
        }
        if let Some(prev) = self.last_tick_ms {
            if now_ms.saturating_sub(prev) < self.interval_ms {
                return None;
            }
        }
        self.last_tick_ms = Some(now_ms);
        let p = self.period_ms.max(1);
        let u = (now_ms % p) as f64 / p as f64;
        self.phase = u as f32;
        Some(self.phase)
    }
}

/// Pure `f32` easing curve selector delegating to the shared cubic-bezier curves.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EaseKind {
    Linear,
    Enter,
    Exit,
    Move,
    Press,
    Snap,
}

impl EaseKind {
    pub fn sample(self, t: f32) -> f32 {
        let u = f64::from(t.clamp(0.0, 1.0));
        match self {
            Self::Linear => u as f32,
            Self::Enter => ease_enter(u) as f32,
            Self::Exit => ease_exit(u) as f32,
            Self::Move => ease_move(u) as f32,
            Self::Press => ease_press(u) as f32,
            Self::Snap => ease_snap(u) as f32,
        }
    }
}

/// Spring parameters (`mass = 1.0`, critically damped when `damping = 2 * sqrt(stiffness)`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SpringPreset {
    pub stiffness: f32,
    pub damping: f32,
    pub eps_pos: f32,
    pub eps_vel: f32,
}

/// Fixed-duration tween preset.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TweenPreset {
    pub duration_s: f32,
    pub ease: EaseKind,
}

pub const PRESET_ISLAND_OPEN: SpringPreset = SpringPreset {
    stiffness: 340.0,
    damping: 29.0,
    eps_pos: 0.002,
    eps_vel: 0.01,
};
pub const PRESET_ISLAND_CLOSE: SpringPreset = SpringPreset {
    stiffness: 560.0,
    damping: 47.3,
    eps_pos: 0.002,
    eps_vel: 0.01,
};
pub const PRESET_THUMB_HEIGHT: SpringPreset = SpringPreset {
    stiffness: 520.0,
    damping: 46.0,
    eps_pos: 0.002,
    eps_vel: 0.01,
};
pub const PRESET_QUOTA_COUNTER: SpringPreset = SpringPreset {
    stiffness: 280.0,
    damping: 34.0,
    eps_pos: 0.02,
    eps_vel: 0.05,
};
pub const PRESET_HOVER_IN: TweenPreset = TweenPreset {
    duration_s: 0.090,
    ease: EaseKind::Enter,
};
pub const PRESET_HOVER_OUT: TweenPreset = TweenPreset {
    duration_s: 0.130,
    ease: EaseKind::Exit,
};

const MAX_FRAME_DT_S: f32 = 0.05;
const SPRING_SUBSTEP_S: f32 = 0.008;

/// 1D damped spring (`Copy`, zero allocation) with sub-stepped semi-implicit Euler integration.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SpringTrack {
    value: f32,
    velocity: f32,
    target: f32,
    settled: bool,
}

impl SpringTrack {
    pub const fn new(initial: f32) -> Self {
        Self {
            value: initial,
            velocity: 0.0,
            target: initial,
            settled: true,
        }
    }

    pub const fn value(&self) -> f32 {
        self.value
    }

    pub const fn velocity(&self) -> f32 {
        self.velocity
    }

    pub const fn target(&self) -> f32 {
        self.target
    }

    pub const fn is_active(&self) -> bool {
        !self.settled
    }

    pub fn snap(&mut self, value: f32) {
        self.value = value;
        self.target = value;
        self.velocity = 0.0;
        self.settled = true;
    }

    /// Retarget spring while preserving current velocity; snaps immediately under `reduce_motion`.
    pub fn set_target(&mut self, target: f32, reduce_motion: bool) -> bool {
        if reduce_motion {
            let changed = (self.value - target).abs() > 1e-6
                || (self.target - target).abs() > 1e-6
                || !self.settled;
            self.snap(target);
            return changed;
        }
        self.target = target;
        if (self.value - target).abs() <= 1e-6 && self.velocity.abs() <= 1e-6 {
            self.snap(target);
            return false;
        }
        self.settled = false;
        true
    }

    /// Advance by `dt_s` (clamped to `<= 0.05 s`, sub-stepped `<= 0.008 s`). Returns `true` if still active.
    pub fn step(&mut self, dt_s: f32, preset: SpringPreset) -> bool {
        if self.settled || !dt_s.is_finite() || dt_s <= 0.0 {
            return !self.settled;
        }
        let mut rem = dt_s.min(MAX_FRAME_DT_S);
        while rem > 0.0 {
            let h = rem.min(SPRING_SUBSTEP_S);
            let accel =
                -preset.stiffness * (self.value - self.target) - preset.damping * self.velocity;
            self.velocity += accel * h;
            self.value += self.velocity * h;
            rem -= h;
        }
        if (self.value - self.target).abs() <= preset.eps_pos
            && self.velocity.abs() <= preset.eps_vel
        {
            self.snap(self.target);
        }
        !self.settled
    }
}

/// 1D eased tween (`Copy`, zero allocation) that retargets seamlessly from its live value.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Tween1D {
    from: f32,
    to: f32,
    elapsed_s: f32,
    duration_s: f32,
    ease: EaseKind,
    value: f32,
    settled: bool,
}

impl Tween1D {
    pub const fn new(initial: f32) -> Self {
        Self {
            from: initial,
            to: initial,
            elapsed_s: 0.0,
            duration_s: 0.0,
            ease: EaseKind::Linear,
            value: initial,
            settled: true,
        }
    }

    pub const fn value(&self) -> f32 {
        self.value
    }

    pub const fn target(&self) -> f32 {
        self.to
    }

    pub const fn is_active(&self) -> bool {
        !self.settled
    }

    pub fn snap(&mut self, value: f32) {
        self.from = value;
        self.to = value;
        self.elapsed_s = 0.0;
        self.duration_s = 0.0;
        self.value = value;
        self.settled = true;
    }

    pub fn animate_to(
        &mut self,
        target: f32,
        duration_s: f32,
        ease: EaseKind,
        reduce_motion: bool,
    ) -> bool {
        if reduce_motion || !duration_s.is_finite() || duration_s <= 0.0 {
            let changed = (self.value - target).abs() > 1e-6 || !self.settled;
            self.snap(target);
            return changed;
        }
        if (self.to - target).abs() <= 1e-6 && !self.settled {
            return true;
        }
        if (self.value - target).abs() <= 1e-6 {
            self.snap(target);
            return false;
        }
        self.from = self.value;
        self.to = target;
        self.elapsed_s = 0.0;
        self.duration_s = duration_s;
        self.ease = ease;
        self.settled = false;
        true
    }

    pub fn animate_preset(
        &mut self,
        target: f32,
        preset: TweenPreset,
        reduce_motion: bool,
    ) -> bool {
        self.animate_to(target, preset.duration_s, preset.ease, reduce_motion)
    }

    pub fn step(&mut self, dt_s: f32) -> bool {
        if self.settled || !dt_s.is_finite() || dt_s <= 0.0 {
            return !self.settled;
        }
        self.elapsed_s += dt_s.min(MAX_FRAME_DT_S);
        let t = (self.elapsed_s / self.duration_s.max(1e-6)).clamp(0.0, 1.0);
        if t >= 1.0 {
            self.snap(self.to);
            return false;
        }
        let e = self.ease.sample(t);
        self.value = self.from + (self.to - self.from) * e;
        true
    }
}

/// Clamp-safe linear RGB interpolation.
pub fn lerp_rgb(a: (u8, u8, u8), b: (u8, u8, u8), t: f32) -> (u8, u8, u8) {
    super::palette::mix_rgb(a, b, t)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spring_presets_settle_and_respect_overshoot_bounds() {
        let cases = [
            ("open", PRESET_ISLAND_OPEN, 1.0_f32, true),
            ("close", PRESET_ISLAND_CLOSE, 1.0_f32, false),
            ("thumb", PRESET_THUMB_HEIGHT, 1.0_f32, false),
            ("quota", PRESET_QUOTA_COUNTER, 100.0_f32, false),
        ];
        for (name, preset, target, expect_overshoot) in cases {
            let mut s = SpringTrack::new(0.0);
            assert!(s.set_target(target, false));
            let mut max_v = 0.0_f32;
            let mut steps = 0usize;
            while s.step(0.015, preset) && steps < 200 {
                max_v = max_v.max(s.value());
                steps += 1;
            }
            assert!(!s.is_active(), "{name} failed to settle in {steps} steps");
            assert!(
                (s.value() - target).abs() < 1e-4,
                "{name} value={}",
                s.value()
            );
            if expect_overshoot {
                assert!(
                    max_v > target && max_v < target * 1.06,
                    "{name} overshoot out of bounds: {max_v}"
                );
            } else {
                assert!(
                    max_v <= target * 1.005,
                    "{name} unexpected overshoot: {max_v}"
                );
            }
        }
    }

    #[test]
    fn spring_retarget_clamps_dt_and_respects_reduce_motion() {
        let mut s = SpringTrack::new(0.0);
        s.set_target(1.0, false);
        s.step(0.030, PRESET_ISLAND_OPEN);
        let v_before = s.velocity();
        let pos_before = s.value();
        assert!(v_before > 0.0);
        s.set_target(0.4, false);
        assert_eq!(s.velocity(), v_before);
        assert_eq!(s.value(), pos_before);

        // Large dt is clamped to <= 0.05s and never produces NaN/divergence.
        let mut big = SpringTrack::new(0.0);
        big.set_target(1.0, false);
        big.step(10.0, PRESET_THUMB_HEIGHT);
        assert!(big.value().is_finite() && big.value() > 0.0 && big.value() < 1.05);

        // Reduce motion snaps immediately.
        assert!(s.set_target(0.12, true));
        assert!(!s.is_active());
        assert_eq!(s.value(), 0.12);
        assert_eq!(s.velocity(), 0.0);
    }

    #[test]
    fn tween_retarget_reduce_motion_and_lerp_rgb() {
        let mut tw = Tween1D::new(0.0);
        assert!(tw.animate_preset(1.0, PRESET_HOVER_IN, false));
        assert!(tw.step(0.045));
        let mid = tw.value();
        assert!(mid > 0.0 && mid < 1.0);
        assert!(tw.animate_preset(0.0, PRESET_HOVER_OUT, false));
        assert!((tw.value() - mid).abs() < 1e-6);
        let mut steps = 0;
        while tw.step(0.016) && steps < 40 {
            steps += 1;
        }
        assert!(!tw.is_active() && tw.value() == 0.0);
        assert!(tw.animate_to(1.0, 0.2, EaseKind::Move, true));
        assert!(!tw.is_active() && tw.value() == 1.0);
        assert_eq!(
            lerp_rgb((0, 100, 200), (100, 200, 200), -0.5),
            (0, 100, 200)
        );
        assert_eq!(
            lerp_rgb((0, 100, 200), (100, 200, 200), 1.5),
            (100, 200, 200)
        );
        assert_eq!(
            lerp_rgb((0, 100, 200), (100, 200, 200), 0.5),
            (50, 150, 200)
        );
    }
}
