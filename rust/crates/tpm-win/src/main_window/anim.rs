#![forbid(unsafe_code)]

//! Zero-heap `Copy` animation state and unified `0x3044` timing rules for `MainWindowSurface`.
//! Strictly `<= 120` bytes per surface (no `HashMap`, no `Vec`, no heap allocations).

use std::cell::Cell;

use tpm_core::presentation::motion::{EaseKind, SpringPreset, SpringTrack, PRESET_THUMB_HEIGHT};

pub(crate) use crate::main_window::controls::hit_action_key;
use crate::main_window::controls::HitAction;
pub(crate) use crate::main_window::{seg_group_of, track_sub_transition};

pub const HOVER_IN_S: f32 = 0.055;
pub const HOVER_OUT_S: f32 = 0.115;
pub const PRESS_REBOUND: SpringPreset = SpringPreset {
    stiffness: 2000.0,
    damping: 89.44,
    eps_pos: 0.025,
    eps_vel: 1.0,
};
pub const TOGGLE_DUR_S: f32 = 0.170;
pub const NAV_SPRING: SpringPreset = PRESET_THUMB_HEIGHT;

const SCROLLBAR_IN_S: f32 = 0.090;
const SCROLLBAR_OUT_S: f32 = 0.130;
const BIT_SB_HOV: u8 = 1 << 0;
const BIT_NAV_INIT: u8 = 1 << 1;
const BIT_REDUCE_MOTION: u8 = 1 << 2;
const BIT_TIMER_ARMED: u8 = 1 << 3;

pub(crate) fn anim_timer_period_ms(scale: f32) -> u32 {
    if scale >= 1.75 {
        33
    } else {
        16
    }
}

pub(crate) fn press_inset_px(press_t: f32, scale: f32) -> f32 {
    (press_t.clamp(0.0, 1.0) * scale.max(0.5)).round()
}

pub(crate) fn should_snap_instant(reduce_motion: bool) -> bool {
    cfg!(feature = "ui-snapshot")
        || reduce_motion
        || crate::win32_sys::window::no_activate_test_mode()
}

/// Unified animation constants and `Copy` trackers (keys live in `controls.rs`).

#[derive(Debug, Clone, Copy, Default)]
struct TrackSlot {
    key: u32,
    progress: f32,
    forward: bool,
}

#[derive(Debug, Clone, Copy, Default)]
struct SlotPair([TrackSlot; 2]);

impl SlotPair {
    const fn empty() -> Self {
        Self(
            [TrackSlot {
                key: 0,
                progress: 0.0,
                forward: false,
            }; 2],
        )
    }

    fn is_active(&self) -> bool {
        self.0.iter().any(|s| {
            s.key != 0 && ((s.forward && s.progress < 1.0) || (!s.forward && s.progress > 0.0))
        })
    }

    fn step(&mut self, dt_s: f32, in_s: f32, out_s: f32, clear_on_zero: bool) {
        let dt = dt_s.clamp(0.0, 0.05);
        for s in &mut self.0 {
            if s.key == 0 {
                continue;
            }
            if s.forward {
                s.progress = (s.progress + dt / in_s).min(1.0);
            } else {
                s.progress = (s.progress - dt / out_s).max(0.0);
                if clear_on_zero && s.progress <= 0.0 {
                    *s = TrackSlot::default();
                }
            }
        }
    }

    fn snap_all(&mut self, clear_reversed: bool) {
        for s in &mut self.0 {
            if s.key != 0 && (s.forward || !clear_reversed) {
                s.progress = if s.forward { 1.0 } else { 0.0 };
            } else {
                *s = TrackSlot::default();
            }
        }
    }

    fn hover_set(&mut self, key: u32, instant: bool) -> bool {
        if key == 0 {
            return self.hover_clear(instant);
        }
        let (mut dirty, mut found) = (false, false);
        for s in &mut self.0 {
            if s.key == key {
                found = true;
                if !s.forward || (instant && s.progress < 1.0) {
                    s.forward = true;
                    if instant {
                        s.progress = 1.0;
                    }
                    dirty = true;
                }
            } else if s.key != 0 && (s.forward || instant) {
                if instant {
                    *s = TrackSlot::default();
                } else {
                    s.forward = false;
                }
                dirty = true;
            }
        }
        if !found {
            let pick = usize::from(
                self.0[0].key != 0
                    && (self.0[1].key == 0 || self.0[1].progress < self.0[0].progress),
            );
            self.0[pick] = TrackSlot {
                key,
                progress: if instant { 1.0 } else { 0.0 },
                forward: true,
            };
            dirty = true;
        }
        dirty
    }

    fn hover_clear(&mut self, instant: bool) -> bool {
        let mut dirty = false;
        for s in &mut self.0 {
            if s.key != 0 && (instant || s.forward) {
                if instant {
                    *s = TrackSlot::default();
                } else {
                    s.forward = false;
                }
                dirty = true;
            }
        }
        dirty
    }

    fn hover_val(&self, key: u32) -> f32 {
        self.0
            .iter()
            .find(|s| key != 0 && s.key == key)
            .map_or(0.0, |s| {
                let p = s.progress.clamp(0.0, 1.0);
                if s.forward {
                    EaseKind::Enter.sample(p)
                } else {
                    1.0 - EaseKind::Exit.sample(1.0 - p)
                }
            })
    }

    fn toggle_set(&mut self, key: u32, checked: bool, instant: bool) -> bool {
        if key == 0 {
            return false;
        }
        let target = if checked { 1.0 } else { 0.0 };
        if let Some(s) = self.0.iter_mut().find(|s| s.key == key) {
            let changed = s.forward != checked || (s.progress - target).abs() > 1e-4;
            s.forward = checked;
            if instant {
                s.progress = target;
            }
            return changed;
        }
        let pick = usize::from(self.0[0].key != 0 && self.0[1].key == 0);
        self.0[pick] = TrackSlot {
            key,
            progress: if instant { target } else { 1.0 - target },
            forward: checked,
        };
        true
    }

    fn toggle_val(&self, key: u32, fallback_checked: bool) -> f32 {
        self.0
            .iter()
            .find(|s| s.key == key)
            .map_or(if fallback_checked { 1.0 } else { 0.0 }, |s| {
                EaseKind::Move.sample(s.progress.clamp(0.0, 1.0))
            })
    }
}

#[derive(Debug, Clone, Copy)]
struct PressSlot {
    spring: SpringTrack,
    key: u32,
    held: bool,
}

impl PressSlot {
    const fn empty() -> Self {
        Self {
            spring: SpringTrack::new(0.0),
            key: 0,
            held: false,
        }
    }
    fn value(&self, key: u32) -> f32 {
        if key != 0 && self.key == key {
            self.spring.value().clamp(0.0, 1.0)
        } else {
            0.0
        }
    }
    fn is_active(&self) -> bool {
        !self.held && self.key != 0 && self.spring.is_active()
    }
}

/// Complete zero-heap animation state embedded in `MainWindowSurface` (`116 B <= 120 B`).
#[derive(Debug, Clone, Copy)]
pub struct MainAnimState {
    hover: SlotPair,
    press: PressSlot,
    toggles: SlotPair,
    nav_thumb: SpringTrack,
    sub_thumb: SpringTrack,
    sub_group_key: u32,
    scrollbar_t: f32,
    timer_period_ms: u16,
    flags: u8,
}

impl MainAnimState {
    pub const fn new(reduce_motion: bool) -> Self {
        Self {
            hover: SlotPair::empty(),
            press: PressSlot::empty(),
            toggles: SlotPair::empty(),
            nav_thumb: SpringTrack::new(0.0),
            sub_thumb: SpringTrack::new(0.0),
            sub_group_key: 0,
            scrollbar_t: 0.0,
            timer_period_ms: 0,
            flags: if reduce_motion { BIT_REDUCE_MOTION } else { 0 },
        }
    }

    pub const fn reduce_motion(&self) -> bool {
        (self.flags & BIT_REDUCE_MOTION) != 0
    }
    pub const fn timer_armed(&self) -> bool {
        (self.flags & BIT_TIMER_ARMED) != 0
    }
    pub const fn timer_period_ms(&self) -> u32 {
        self.timer_period_ms as u32
    }

    pub fn set_reduce_motion(&mut self, reduce: bool) {
        if reduce {
            self.flags |= BIT_REDUCE_MOTION;
            self.snap_all();
        } else {
            self.flags &= !BIT_REDUCE_MOTION;
        }
    }

    pub fn set_timer_state(&mut self, armed: bool, period_ms: u32) {
        if armed {
            self.flags |= BIT_TIMER_ARMED;
            self.timer_period_ms = period_ms.min(u16::MAX as u32) as u16;
        } else {
            self.flags &= !BIT_TIMER_ARMED;
            self.timer_period_ms = 0;
        }
    }

    pub fn set_hover(&mut self, key: u32, instant: bool) -> bool {
        self.hover.hover_set(key, instant)
    }
    pub fn clear_hover(&mut self, instant: bool) -> bool {
        self.hover.hover_clear(instant)
    }

    pub fn on_press(&mut self, key: u32) {
        if key != 0 {
            self.press = PressSlot {
                spring: SpringTrack::new(1.0),
                key,
                held: true,
            };
        }
    }

    pub fn on_release(&mut self, instant: bool) {
        self.press.held = false;
        if self.press.key == 0 {
            self.press.spring.snap(0.0);
            return;
        }
        self.press.spring.set_target(0.0, instant);
        if instant {
            self.press.key = 0;
        }
    }

    #[allow(dead_code)] // Exposed for R7-2 / Lane D ToggleSwitch wiring
    pub fn set_toggle(&mut self, key: u32, checked: bool, instant: bool) -> bool {
        self.toggles.toggle_set(key, checked, instant)
    }

    #[allow(dead_code)] // Exposed for R7-2 / Lane D ToggleSwitch wiring
    pub fn toggle_t(&self, key: u32, fallback_checked: bool) -> f32 {
        self.toggles.toggle_val(key, fallback_checked)
    }

    pub fn set_nav_target(&mut self, tab_idx: usize, instant: bool) -> bool {
        let target = tab_idx as f32;
        if (self.flags & BIT_NAV_INIT) == 0 || instant {
            self.flags |= BIT_NAV_INIT;
            let changed = (self.nav_thumb.value() - target).abs() > 1e-4;
            self.nav_thumb.snap(target);
            return changed;
        }
        self.nav_thumb.set_target(target, false)
    }

    pub fn nav_thumb_pos(&self, active_idx: usize) -> f32 {
        if (self.flags & BIT_NAV_INIT) == 0 {
            active_idx as f32
        } else {
            self.nav_thumb.value()
        }
    }

    pub fn set_sub_target(
        &mut self,
        group_key: u32,
        prev_idx: usize,
        next_idx: usize,
        instant: bool,
    ) -> bool {
        if prev_idx == next_idx || instant {
            self.sub_group_key = 0;
            self.sub_thumb.snap(next_idx as f32);
            return prev_idx != next_idx;
        }
        if self.sub_group_key != group_key {
            self.sub_group_key = group_key;
            self.sub_thumb.snap(prev_idx as f32);
        }
        self.sub_thumb.set_target(next_idx as f32, false)
    }

    pub fn sub_thumb_pos(&self, group_key: u32, active_idx: usize) -> Option<f32> {
        if self.sub_group_key != group_key {
            return None;
        }
        Some(if self.sub_thumb.is_active() {
            self.sub_thumb.value()
        } else {
            active_idx as f32
        })
    }

    pub fn set_scrollbar_hover(&mut self, hovered: bool, instant: bool) -> bool {
        let prev = (self.flags & BIT_SB_HOV) != 0;
        if hovered {
            self.flags |= BIT_SB_HOV;
        } else {
            self.flags &= !BIT_SB_HOV;
        }
        if instant {
            let next_t = if hovered { 1.0 } else { 0.0 };
            let changed = (self.scrollbar_t - next_t).abs() > 1e-4;
            self.scrollbar_t = next_t;
            return changed;
        }
        prev != hovered
    }

    pub fn scrollbar_hover_t(&self) -> f32 {
        let p = self.scrollbar_t.clamp(0.0, 1.0);
        if (self.flags & BIT_SB_HOV) != 0 {
            EaseKind::Enter.sample(p)
        } else {
            1.0 - EaseKind::Exit.sample(1.0 - p)
        }
    }

    pub fn snap_all(&mut self) {
        self.hover.snap_all(true);
        if !self.press.held {
            self.press.key = 0;
            self.press.spring.snap(0.0);
        }
        self.toggles.snap_all(false);
        self.nav_thumb.snap(self.nav_thumb.target());
        self.sub_thumb.snap(self.sub_thumb.target());
        self.sub_group_key = 0;
        self.scrollbar_t = if (self.flags & BIT_SB_HOV) != 0 {
            1.0
        } else {
            0.0
        };
    }

    pub fn is_active(&self) -> bool {
        let sb_active = if (self.flags & BIT_SB_HOV) != 0 {
            self.scrollbar_t < 1.0
        } else {
            self.scrollbar_t > 0.0
        };
        self.hover.is_active()
            || self.press.is_active()
            || self.toggles.is_active()
            || self.nav_thumb.is_active()
            || self.sub_thumb.is_active()
            || sb_active
    }

    pub fn step(&mut self, dt_s: f32) -> bool {
        let dt = dt_s.clamp(0.0, 0.05);
        self.hover.step(dt, HOVER_IN_S, HOVER_OUT_S, true);
        if !self.press.held && self.press.key != 0 && !self.press.spring.step(dt, PRESS_REBOUND) {
            self.press.key = 0;
        }
        self.toggles.step(dt, TOGGLE_DUR_S, TOGGLE_DUR_S, false);
        self.nav_thumb.step(dt, NAV_SPRING);
        if !self.sub_thumb.step(dt, NAV_SPRING) {
            self.sub_group_key = 0;
        }
        self.scrollbar_t = if (self.flags & BIT_SB_HOV) != 0 {
            (self.scrollbar_t + dt / SCROLLBAR_IN_S).min(1.0)
        } else {
            (self.scrollbar_t - dt / SCROLLBAR_OUT_S).max(0.0)
        };
        self.is_active()
    }
}

thread_local! {
    static FRAME_ANIM: Cell<Option<MainAnimState>> = const { Cell::new(None) };
}

pub(crate) struct AnimFrameGuard(Option<MainAnimState>);
impl AnimFrameGuard {
    pub(crate) fn enter(snapshot: MainAnimState) -> Self {
        Self(FRAME_ANIM.with(|c| c.replace(Some(snapshot))))
    }
}
impl Drop for AnimFrameGuard {
    fn drop(&mut self) {
        FRAME_ANIM.with(|c| c.set(self.0));
    }
}

pub(crate) fn frame_hover_press(action: &HitAction) -> (f32, f32) {
    let k = hit_action_key(action);
    if k == 0 {
        return (0.0, 0.0);
    }
    FRAME_ANIM.with(|c| {
        c.get()
            .map_or((0.0, 0.0), |st| (st.hover.hover_val(k), st.press.value(k)))
    })
}

pub(crate) fn frame_nav_thumb(active_idx: usize) -> f32 {
    FRAME_ANIM.with(|c| {
        c.get()
            .map_or(active_idx as f32, |st| st.nav_thumb_pos(active_idx))
    })
}

pub(crate) fn frame_sub_thumb(group_key: u32, active_idx: usize) -> Option<f32> {
    FRAME_ANIM.with(|c| {
        c.get()
            .and_then(|st| st.sub_thumb_pos(group_key, active_idx))
    })
}

pub(crate) fn frame_scrollbar_hover(fallback: bool) -> f32 {
    FRAME_ANIM.with(|c| {
        c.get().map_or(if fallback { 1.0 } else { 0.0 }, |st| {
            st.scrollbar_hover_t()
        })
    })
}

#[allow(dead_code)] // Exposed for R7-2 / Lane D ToggleSwitch wiring
pub(crate) fn frame_toggle_t(key: u32, checked: bool) -> f32 {
    FRAME_ANIM.with(|c| {
        c.get().map_or(if checked { 1.0 } else { 0.0 }, |st| {
            st.toggle_t(key, checked)
        })
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn assert_copy<T: Copy>() {}

    #[test]
    fn main_anim_state_is_copy_within_120b_and_settles() {
        assert_copy::<MainAnimState>();
        let sz = std::mem::size_of::<MainAnimState>();
        assert!(sz <= 120, "MainAnimState={sz}B > 120B");
        let mut st = MainAnimState::new(false);
        let (k_a, k_b) = (
            hit_action_key(&HitAction::RefreshNow),
            hit_action_key(&HitAction::CopyDiagnostics),
        );
        assert!(k_a != 0 && k_a != k_b);
        assert!(st.set_hover(k_a, false) && st.step(0.030));
        let mid_a = st.hover.hover_val(k_a);
        assert!(mid_a > 0.0 && mid_a < 1.0 && st.set_hover(k_b, false) && st.step(0.030));
        assert!(st.hover.hover_val(k_b) > 0.0 && st.hover.hover_val(k_a) < mid_a);
        for _ in 0..20 {
            st.step(0.016);
        }
        assert!(
            !st.hover.is_active()
                && st.hover.hover_val(k_a) == 0.0
                && st.hover.hover_val(k_b) == 1.0
        );
        st.on_press(k_a);
        assert_eq!(
            (
                st.press.value(k_a),
                press_inset_px(1.0, 1.0),
                press_inset_px(1.0, 1.5)
            ),
            (1.0, 1.0, 2.0)
        );
        assert!(!st.press.is_active());
        st.on_release(false);
        let mut steps = 0usize;
        while !st.press.held
            && st.press.key != 0
            && st.press.spring.step(0.016, PRESS_REBOUND)
            && steps < 30
        {
            steps += 1;
        }
        assert!((5..=14).contains(&steps), "rebound steps={steps}");
        assert!(st.set_toggle(7, true, false) && st.step(0.085));
        assert!(st.toggle_t(7, false) > 0.2 && st.toggle_t(7, false) < 0.9);
        for _ in 0..10 {
            st.step(0.016);
        }
        assert!(!st.toggles.is_active() && st.toggle_t(7, false) == 1.0);
        st.set_nav_target(0, true);
        assert!(st.set_nav_target(3, false));
        let mut max_nav = 0.0_f32;
        for _ in 0..40 {
            st.step(0.016);
            max_nav = max_nav.max(st.nav_thumb_pos(3));
        }
        assert!(!st.is_active() && (st.nav_thumb_pos(3) - 3.0).abs() < 1e-4 && max_nav <= 3.02);
        st.set_hover(k_a, false);
        st.set_nav_target(1, false);
        st.set_reduce_motion(true);
        assert!(!st.is_active() && st.nav_thumb_pos(1) == 1.0);
        assert_eq!(
            (anim_timer_period_ms(1.0), anim_timer_period_ms(1.75)),
            (16, 33)
        );
    }
}
