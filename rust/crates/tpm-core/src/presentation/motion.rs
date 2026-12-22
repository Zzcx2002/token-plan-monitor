#![forbid(unsafe_code)]

//! Pure timing, cubic-bezier easing, and `SharedPulseClock` (125 ms / 8 Hz) state machine.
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
pub const DUR_PULSE: u64 = 1100;

/// Production cadence for Rust native runtime (`125 ms` = `8 Hz`).
pub const PULSE_INTERVAL_MS: u64 = 125;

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

/// Pure, timer-free `SharedPulseClock` state machine (`125 ms / 8 Hz`).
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
        let cycle = (now_ms % self.period_ms.max(1)) as f64 / self.period_ms.max(1) as f64;
        self.phase = ease_in_out(if cycle <= 0.5 {
            cycle * 2.0
        } else {
            (1.0 - cycle) * 2.0
        }) as f32;
        Some(self.phase)
    }
}
