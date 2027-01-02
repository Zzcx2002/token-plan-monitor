#![forbid(unsafe_code)]

//! Shared fade animation, timer lifecycle, vertical shift, and `ULW` present logic
//! for the 3 layered popup surfaces (`HoverPreviewSurface`, `FluentMenuSurface`,
//! `IslandMenuSurface`). Guarantees `0.00%` idle (`KillTimer` immediately on settle)
//! and `Reduce Motion` (`0ms` instant settle).

use std::time::Instant;

use tpm_core::presentation::{EaseKind, Tween1D};

use super::layered_shadow::{
    pad_px as shadow_pad_px, window_pos_from_content, POPUP_SHADOW_PAD_DP,
};
use super::SurfaceBacking;
use crate::win32_sys::window::Win32Window;

/// Immutable animation timings and identifiers for a layered popup surface.
#[derive(Debug, Clone, Copy)]
pub(crate) struct LayeredPopupFadeConfig {
    pub(crate) timer_id: usize,
    pub(crate) tick_ms: u32,
    pub(crate) shift_dp: f32,
    pub(crate) fade_in_s: f32,
    pub(crate) fade_out_s: f32,
    pub(crate) log_tag: &'static str,
}

/// Outcome returned by [`LayeredPopupFade::step_timer`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum FadeStepOutcome {
    ShouldHide,
    PresentAndContinue,
    PresentAndSettled,
}

/// Outcome returned by [`LayeredPopupFade::set_reduce_motion`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum ReduceMotionOutcome {
    NoOp,
    ShouldHide,
    SnapAndPresent,
}

/// Shared fade state and timer controller for layered popup surfaces.
#[derive(Debug, Clone, Copy)]
pub(crate) struct LayeredPopupFade {
    pub(crate) alpha: Tween1D,
    pub(crate) fading_out: bool,
    pub(crate) shift_dir_y: i8,
    anim_timer_armed: bool,
    last_anim_tick: Option<Instant>,
    reduce_motion: bool,
    #[cfg(test)]
    pub(crate) allow_motion_in_test: bool,
    cfg: LayeredPopupFadeConfig,
}

impl LayeredPopupFade {
    pub(crate) const fn new(cfg: LayeredPopupFadeConfig, shift_dir_y: i8) -> Self {
        Self {
            alpha: Tween1D::new(0.0),
            fading_out: false,
            shift_dir_y,
            anim_timer_armed: false,
            last_anim_tick: None,
            reduce_motion: false,
            #[cfg(test)]
            allow_motion_in_test: false,
            cfg,
        }
    }

    pub(crate) fn motion_bypass(&self) -> bool {
        #[cfg(test)]
        if self.allow_motion_in_test && !self.reduce_motion {
            return false;
        }
        self.reduce_motion
            || cfg!(feature = "ui-snapshot")
            || crate::win32_sys::window::no_activate_test_mode()
    }

    pub(crate) fn kill_timer(&mut self, win: Option<&Win32Window>) {
        if self.anim_timer_armed {
            if let Some(w) = win {
                w.kill_timer(self.cfg.timer_id);
            }
            self.anim_timer_armed = false;
            self.last_anim_tick = None;
        }
    }

    pub(crate) fn arm_timer(&mut self, win: Option<&Win32Window>, visible: bool) {
        if !self.anim_timer_armed && visible && !self.motion_bypass() {
            if let Some(w) = win {
                w.set_timer(self.cfg.timer_id, self.cfg.tick_ms);
                self.anim_timer_armed = true;
                self.last_anim_tick = Some(Instant::now());
            }
        }
    }

    #[cfg(test)]
    pub(crate) const fn is_timer_armed(&self) -> bool {
        self.anim_timer_armed
    }

    pub(crate) fn current_shift_pos(&self, pos: (i32, i32), scale: f64) -> (i32, i32) {
        let t = (1.0 - self.alpha.value()).clamp(0.0, 1.0);
        let dy =
            (t * self.cfg.shift_dp * scale as f32 * f32::from(self.shift_dir_y)).round() as i32;
        (pos.0, pos.1 + dy)
    }

    pub(crate) fn present_pos(&self, pos: (i32, i32), scale: f64) -> (i32, i32) {
        if self.alpha.is_active() {
            self.current_shift_pos(pos, scale)
        } else {
            pos
        }
    }

    pub(crate) fn active_opacity(&self) -> u8 {
        if self.alpha.is_active() {
            (self.alpha.value() * 255.0).round().clamp(1.0, 255.0) as u8
        } else {
            255
        }
    }

    pub(crate) fn present_frame(
        &self,
        backing: &SurfaceBacking,
        win: &Win32Window,
        pos: (i32, i32),
        scale: f64,
        guard_zero_alpha: bool,
    ) {
        let raw = (self.alpha.value() * 255.0).round();
        if guard_zero_alpha && raw < 1.0 {
            return;
        }
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, scale);
        let alpha = raw.clamp(1.0, 255.0) as u8;
        if let Err(err) = backing.present_layered(
            win,
            window_pos_from_content(self.current_shift_pos(pos, scale), pad),
            alpha,
        ) {
            crate::logging::log_warn_rate_limited(
                self.cfg.log_tag,
                "present_fade_err",
                std::time::Duration::from_secs(30),
                &err,
            );
        }
    }

    pub(crate) fn set_reduce_motion(
        &mut self,
        win: Option<&Win32Window>,
        visible: bool,
        reduce: bool,
        hide_when_fading_out: bool,
    ) -> ReduceMotionOutcome {
        self.reduce_motion = reduce;
        if !reduce {
            return ReduceMotionOutcome::NoOp;
        }
        self.kill_timer(win);
        if !visible {
            return ReduceMotionOutcome::NoOp;
        }
        if hide_when_fading_out && self.fading_out {
            ReduceMotionOutcome::ShouldHide
        } else {
            self.alpha.snap(1.0);
            ReduceMotionOutcome::SnapAndPresent
        }
    }

    /// Initialize fade-in state for opening a popup; returns `(initial_opacity, instant)`.
    pub(crate) fn prepare_show(&mut self, shift_dir_y: i8, start_alpha: Option<f32>) -> (u8, bool) {
        self.shift_dir_y = shift_dir_y;
        self.fading_out = false;
        if self.motion_bypass() {
            self.alpha.snap(1.0);
            return (255, true);
        }
        let a = start_alpha.unwrap_or(0.06).clamp(0.06, 1.0);
        self.alpha.snap(a);
        self.alpha
            .animate_to(1.0, self.cfg.fade_in_s, EaseKind::Enter, false);
        let init_u8 = if start_alpha.is_some() {
            (a * 255.0).round().clamp(1.0, 255.0) as u8
        } else {
            16
        };
        (init_u8, false)
    }

    /// Start fade-out; returns `true` when caller should immediately hide (`0ms`).
    pub(crate) fn begin_fade_out(
        &mut self,
        win: Option<&Win32Window>,
        visible: bool,
        ignore_if_already_fading: bool,
    ) -> bool {
        if !visible || self.motion_bypass() {
            return true;
        }
        if ignore_if_already_fading && self.fading_out {
            return false;
        }
        self.fading_out = true;
        self.alpha
            .animate_to(0.0, self.cfg.fade_out_s, EaseKind::Exit, false);
        self.arm_timer(win, true);
        false
    }

    pub(crate) fn reverse_fade_in(&mut self, win: Option<&Win32Window>, visible: bool) -> bool {
        if !self.fading_out {
            return false;
        }
        self.fading_out = false;
        let instant = self.motion_bypass();
        self.alpha
            .animate_to(1.0, self.cfg.fade_in_s, EaseKind::Enter, instant);
        if !instant {
            self.arm_timer(win, visible);
        }
        instant
    }

    pub(crate) fn step_timer(
        &mut self,
        win: Option<&Win32Window>,
        visible: bool,
        guard_zero_alpha: bool,
    ) -> FadeStepOutcome {
        if !visible {
            self.kill_timer(win);
            return FadeStepOutcome::ShouldHide;
        }
        let now = Instant::now();
        let dt_s = self
            .last_anim_tick
            .map_or(0.016, |p| now.saturating_duration_since(p).as_secs_f32());
        self.last_anim_tick = Some(now);
        let active = self.alpha.step(dt_s.clamp(0.001, 0.05));
        if self.fading_out {
            let done = if guard_zero_alpha {
                !active || (self.alpha.value() * 255.0).round() < 1.0
            } else {
                self.alpha.value() <= 0.01
            };
            if done {
                return FadeStepOutcome::ShouldHide;
            }
        }
        if active {
            FadeStepOutcome::PresentAndContinue
        } else {
            self.kill_timer(win);
            FadeStepOutcome::PresentAndSettled
        }
    }

    pub(crate) fn reset_hidden(&mut self, win: Option<&Win32Window>) {
        self.kill_timer(win);
        self.fading_out = false;
        self.alpha.snap(0.0);
    }

    #[cfg(test)]
    pub(crate) fn backdate_tick(&mut self, ms: u64) {
        self.last_anim_tick = Some(Instant::now() - std::time::Duration::from_millis(ms));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const CFG: LayeredPopupFadeConfig = LayeredPopupFadeConfig {
        timer_id: 0x605,
        tick_ms: 15,
        shift_dp: 4.0,
        fade_in_s: 0.110,
        fade_out_s: 0.085,
        log_tag: "test_popup",
    };

    #[test]
    fn reduce_motion_snaps_instantly_and_fade_out_hides_immediately() {
        let mut f = LayeredPopupFade::new(CFG, 1);
        f.allow_motion_in_test = true;
        assert_eq!(f.prepare_show(1, None), (16, false));
        assert_eq!(
            f.set_reduce_motion(None, true, true, true),
            ReduceMotionOutcome::SnapAndPresent
        );
        assert!((f.alpha.value() - 1.0).abs() < 1e-5);
        assert!(f.begin_fade_out(None, true, true));
    }

    #[test]
    fn fade_settle_transitions_to_settled_and_clears_state() {
        let mut f = LayeredPopupFade::new(CFG, -1);
        f.allow_motion_in_test = true;
        let _ = f.prepare_show(-1, None);
        for _ in 0..20 {
            f.backdate_tick(50);
            if f.step_timer(None, true, true) == FadeStepOutcome::PresentAndSettled {
                break;
            }
        }
        assert!(!f.is_timer_armed());
        assert!((f.alpha.value() - 1.0).abs() < 1e-3);
        assert!(!f.begin_fade_out(None, true, true));
        let mut hid = false;
        for _ in 0..20 {
            f.backdate_tick(50);
            if f.step_timer(None, true, true) == FadeStepOutcome::ShouldHide {
                hid = true;
                break;
            }
        }
        assert!(hid);
        f.reset_hidden(None);
        assert!(!f.fading_out && f.alpha.value() == 0.0);
    }
}
