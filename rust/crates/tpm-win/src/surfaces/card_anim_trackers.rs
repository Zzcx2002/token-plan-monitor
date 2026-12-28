#![forbid(unsafe_code)]

//! Hover and press trackers extracted from `card_anim.rs`.

use tpm_core::presentation::motion::{ease_enter, ease_exit};

use super::{HOVER_IN_S, HOVER_OUT_S, MAX_DT_S, PRESS_OUT_S};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub(crate) enum CardControlId {
    None = 0,
    Refresh,
    ThemeToggle,
    ModePlans,
    ModeMetered,
    ToggleStyle,
    PrevPlan,
    NextPlan,
    AgentFooter,
    PlanRow0,
    PlanRow1,
    PlanRow2,
    PlanRow3,
    PlanOverflow,
    MeteredSummary,
    MeteredRow0,
    MeteredRow1,
    MeteredRow2,
    MeteredRow3,
    MeteredOverflow,
}

impl CardControlId {
    pub(crate) const fn plan_row(i: usize) -> Self {
        match i {
            0 => Self::PlanRow0,
            1 => Self::PlanRow1,
            2 => Self::PlanRow2,
            _ => Self::PlanRow3,
        }
    }

    pub(crate) const fn metered_row(i: usize) -> Self {
        match i {
            0 => Self::MeteredRow0,
            1 => Self::MeteredRow1,
            2 => Self::MeteredRow2,
            _ => Self::MeteredRow3,
        }
    }
}

/// 2-slot interruptible hover tracker (55ms fast-in / 120ms soft-out).
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct HoverTracker {
    active_t: f32,
    prev_t: f32,
    active: CardControlId,
    prev: CardControlId,
}

impl HoverTracker {
    pub(crate) const fn new() -> Self {
        Self {
            active_t: 0.0,
            prev_t: 0.0,
            active: CardControlId::None,
            prev: CardControlId::None,
        }
    }

    pub(crate) fn set_target(&mut self, id: CardControlId, instant: bool) -> bool {
        if id == self.active {
            if instant && id != CardControlId::None && self.active_t < 1.0 {
                self.active_t = 1.0;
                self.prev = CardControlId::None;
                self.prev_t = 0.0;
                return true;
            }
            return false;
        }
        if instant {
            self.prev = CardControlId::None;
            self.prev_t = 0.0;
            self.active = id;
            self.active_t = if id == CardControlId::None { 0.0 } else { 1.0 };
            return true;
        }
        if id == self.prev && id != CardControlId::None {
            std::mem::swap(&mut self.active, &mut self.prev);
            std::mem::swap(&mut self.active_t, &mut self.prev_t);
            return true;
        }
        if self.active != CardControlId::None && self.active_t > 0.0 {
            self.prev = self.active;
            self.prev_t = self.active_t;
        }
        self.active = id;
        self.active_t = 0.0;
        true
    }

    pub(crate) fn clear(&mut self, instant: bool) -> bool {
        self.set_target(CardControlId::None, instant)
    }

    pub(crate) fn snap_clear(&mut self) {
        *self = Self::new();
    }

    pub(crate) fn step(&mut self, dt_s: f32) -> bool {
        let dt = dt_s.clamp(0.0, MAX_DT_S);
        let mut moving = false;
        if self.active != CardControlId::None && self.active_t < 1.0 {
            self.active_t = (self.active_t + dt / HOVER_IN_S).min(1.0);
            moving |= self.active_t < 1.0;
        }
        if self.prev != CardControlId::None && self.prev_t > 0.0 {
            self.prev_t = (self.prev_t - dt / HOVER_OUT_S).max(0.0);
            if self.prev_t <= 0.0 {
                self.prev = CardControlId::None;
            } else {
                moving = true;
            }
        }
        moving
    }

    pub(crate) fn level(&self, id: CardControlId) -> f32 {
        if id == CardControlId::None {
            0.0
        } else if id == self.active {
            ease_enter(f64::from(self.active_t.clamp(0.0, 1.0))) as f32
        } else if id == self.prev {
            ease_exit(f64::from(self.prev_t.clamp(0.0, 1.0))) as f32
        } else {
            0.0
        }
    }

    pub(crate) const fn is_active(&self) -> bool {
        (!matches!(self.active, CardControlId::None) && self.active_t < 1.0)
            || (!matches!(self.prev, CardControlId::None) && self.prev_t > 0.0)
    }
}

/// 1-slot press tracker (`0ms` instant down, `125ms` rebound, integer micro-inset).
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct PressTracker {
    t: f32,
    id: CardControlId,
    held: bool,
}

impl PressTracker {
    pub(crate) const fn new() -> Self {
        Self {
            t: 0.0,
            id: CardControlId::None,
            held: false,
        }
    }

    pub(crate) fn press_down(&mut self, id: CardControlId) -> bool {
        if id == CardControlId::None {
            return self.cancel();
        }
        let changed = self.id != id || !self.held || self.t < 1.0;
        self.id = id;
        self.t = 1.0;
        self.held = true;
        changed
    }

    pub(crate) fn press_up(&mut self, instant: bool) -> bool {
        if !self.held {
            return instant && self.cancel();
        }
        self.held = false;
        if instant {
            self.t = 0.0;
            self.id = CardControlId::None;
        }
        true
    }

    pub(crate) fn cancel(&mut self) -> bool {
        let changed = self.held || self.t > 0.0 || self.id != CardControlId::None;
        *self = Self::new();
        changed
    }

    pub(crate) fn step(&mut self, dt_s: f32) -> bool {
        if self.held || self.t <= 0.0 {
            return false;
        }
        self.t = (self.t - dt_s.clamp(0.0, MAX_DT_S) / PRESS_OUT_S).max(0.0);
        if self.t <= 0.0 {
            self.id = CardControlId::None;
            false
        } else {
            true
        }
    }

    pub(crate) fn level(&self, id: CardControlId) -> f32 {
        if id == CardControlId::None || id != self.id || self.t <= 0.0 {
            0.0
        } else if self.held {
            1.0
        } else {
            ease_exit(f64::from(self.t.clamp(0.0, 1.0))) as f32
        }
    }

    pub(crate) fn inset_px(&self, id: CardControlId, scale: f32) -> f32 {
        (self.level(id) * scale).round()
    }

    pub(crate) const fn is_active(&self) -> bool {
        !self.held && self.t > 0.0
    }
}
