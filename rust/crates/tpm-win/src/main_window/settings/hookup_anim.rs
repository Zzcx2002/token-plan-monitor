#![forbid(unsafe_code)]

//! Hookup animation timestamps (`160ms`/`120ms` dropdown + `220ms` emerald pulse via `0x3044`)
//! and 9-point catalog fetch invalidation helpers extracted from `hookup_drafts.rs`.

use std::path::Path;
use std::time::{Duration, Instant};

use tpm_core::presentation::motion::{EaseKind, SpringPreset, SpringTrack};

use crate::main_window::settings::hookup_drafts::reload_cached_or_static_models;
use crate::main_window::settings::SettingsState;

/// Interruptible velocity-carrying Hookup dropdown spring (`k=420.0, c=41.0, ζ≈1.0`).
pub const PRESET_HOOKUP_DROPDOWN: SpringPreset = SpringPreset {
    stiffness: 420.0,
    damping: 41.0,
    eps_pos: 0.002,
    eps_vel: 0.01,
};

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct HookupAnim {
    spring: SpringTrack,
    target_open: bool,
}

impl HookupAnim {
    pub const fn new(initial: f32, target_open: bool) -> Self {
        Self {
            spring: SpringTrack::new(initial),
            target_open,
        }
    }

    pub const fn value(&self) -> f32 {
        self.spring.value()
    }

    #[cfg(test)]
    pub const fn velocity(&self) -> f32 {
        self.spring.velocity()
    }

    pub const fn is_active(&self) -> bool {
        self.spring.is_active()
    }

    pub fn retarget(&mut self, open: bool, instant: bool) -> bool {
        self.target_open = open;
        self.spring
            .set_target(if open { 1.0 } else { 0.0 }, instant)
    }

    pub fn step(&mut self, dt_s: f32) -> bool {
        self.spring.step(dt_s, PRESET_HOOKUP_DROPDOWN)
    }
}

impl SettingsState {
    pub fn with_reduced_motion(reduce: bool) -> Self {
        Self {
            prefers_reduced_motion: reduce,
            ..Self::default()
        }
    }

    fn instant_hookup_motion(&self) -> bool {
        self.prefers_reduced_motion
            || cfg!(feature = "ui-snapshot")
            || crate::win32_sys::window::no_activate_test_mode()
    }

    pub fn set_hookup_model_dropdown(&mut self, open: bool) {
        if self.hookup_model_dropdown_open == open {
            return;
        }
        let was_open = self.hookup_model_dropdown_open;
        self.hookup_model_dropdown_open = open;
        if self.instant_hookup_motion() {
            self.hookup_dropdown_anim = None;
            return;
        }
        let mut anim = self
            .hookup_dropdown_anim
            .unwrap_or_else(|| HookupAnim::new(if was_open { 1.0 } else { 0.0 }, was_open));
        anim.retarget(open, false);
        self.hookup_dropdown_anim = if anim.is_active() { Some(anim) } else { None };
    }

    /// Velocity-carrying spring progress for Hookup dropdown (reuses `0x3044` timer).
    pub fn dropdown_progress(&self) -> f32 {
        let target = if self.hookup_model_dropdown_open {
            1.0
        } else {
            0.0
        };
        if self.instant_hookup_motion() {
            return target;
        }
        self.hookup_dropdown_anim
            .map_or(target, |a| a.value().clamp(0.0, 1.0))
    }

    pub fn step_hookup_anim(&mut self, dt_s: f32) -> bool {
        if self.instant_hookup_motion() {
            self.hookup_dropdown_anim = None;
            return false;
        }
        if let Some(mut anim) = self.hookup_dropdown_anim {
            if !anim.step(dt_s) {
                self.hookup_dropdown_anim = None;
            } else {
                self.hookup_dropdown_anim = Some(anim);
            }
        }
        self.has_active_hookup_anim()
    }

    pub fn trigger_hookup_success_pulse(&mut self) {
        self.hookup_success_pulse_at = if self.instant_hookup_motion() {
            None
        } else {
            Some(Instant::now())
        };
    }

    /// `220ms` emerald border pulse with `EaseKind::Exit` decay (flat stroke lerp, no radial glow).
    pub fn success_pulse_t(&self) -> f32 {
        if self.instant_hookup_motion() {
            return 0.0;
        }
        let Some(started) = self.hookup_success_pulse_at else {
            return 0.0;
        };
        let ms = started.elapsed().as_secs_f32() * 1000.0;
        if ms >= 220.0 {
            0.0
        } else {
            (1.0 - EaseKind::Exit.sample((ms / 220.0).clamp(0.0, 1.0))).clamp(0.0, 1.0)
        }
    }

    pub fn has_active_hookup_anim(&self) -> bool {
        if self.instant_hookup_motion() {
            return false;
        }
        let dd_active = self.hookup_dropdown_anim.is_some_and(|a| a.is_active());
        let pulse_active = self
            .hookup_success_pulse_at
            .is_some_and(|s| s.elapsed() < Duration::from_millis(220));
        dd_active || pulse_active
    }

    /// Unified window-hide cleanup: cancel pending fetches, zero transient secrets,
    /// re-lock revealed fields, cancel inline secret-clear confirm, and drop batch journal.
    pub fn on_window_hide(&mut self) {
        self.invalidate_hookup_models_fetch(None);
        self.acc_key.clear();
        self.acc_sk.clear();
        self.met_edit_key.clear();
        self.hookup_api_key.clear();
        self.revealed_fields.clear();
        self.vault_status.cancel_clear();
        self.hookup_claude_baseline = None;
        self.hookup_batch.clear_journal_and_banner();
    }

    /// Unified 9-point catalog fetch invalidation preserving `CON-2` monotonic generation guard.
    pub fn invalidate_hookup_models_fetch(&mut self, data_dir: Option<&Path>) {
        self.hookup_models_gen = self.hookup_models_gen.saturating_add(1);
        self.hookup_models_in_flight = false;
        self.hookup_plan_agreement_required = false;
        self.hookup_model_dropdown_open = false;
        self.hookup_dropdown_anim = None;
        self.hookup_mixed_models_expanded = false;
        self.hookup_confirm = None;
        reload_cached_or_static_models(self, data_dir);
    }
}

#[cfg(test)]
mod tests {
    use crate::main_window::settings::vault_status::ClearSecretTarget;
    use crate::main_window::settings::{
        SettingsState, EDIT_ACC_KEY, EDIT_ACC_SK, EDIT_HOOK_KEY, EDIT_MET_KEY,
    };

    #[test]
    fn on_window_hide_clears_all_sensitive_drafts_reveals_and_pending_clear() {
        let mut st = SettingsState {
            acc_key: "ak-draft".to_string(),
            acc_sk: "sk-draft".to_string(),
            met_edit_key: "met-draft".to_string(),
            hookup_api_key: "hook-draft".to_string(),
            ..SettingsState::default()
        };
        for id in [EDIT_ACC_KEY, EDIT_ACC_SK, EDIT_MET_KEY, EDIT_HOOK_KEY] {
            st.revealed_fields.insert(id);
        }
        st.vault_status
            .arm_clear(ClearSecretTarget::MeteredAccount {
                account_id: "m1".to_string(),
            });
        st.on_window_hide();
        assert!(st.acc_key.is_empty());
        assert!(st.acc_sk.is_empty());
        assert!(st.met_edit_key.is_empty());
        assert!(st.hookup_api_key.is_empty());
        assert!(st.revealed_fields.is_empty());
        assert!(st.vault_status.pending_clear_slot.is_none());
    }
}
