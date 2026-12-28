#![forbid(unsafe_code)]

//! Hookup animation timestamps (`160ms`/`120ms` dropdown + `220ms` emerald pulse via `0x3044`)
//! and 9-point catalog fetch invalidation helpers extracted from `hookup_drafts.rs`.

use std::path::Path;
use std::time::{Duration, Instant};

use crate::main_window::settings::hookup_drafts::reload_cached_or_static_models;
use crate::main_window::settings::SettingsState;

// Hosted here during Wave R10B-0b to keep settings/mod.rs strictly 0 diff during Wave R10A;
// R10B-2 moves this declaration to settings/mod.rs.
#[path = "vault_status.rs"]
pub(crate) mod vault_status;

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
        let start = self.dropdown_progress();
        self.hookup_model_dropdown_open = open;
        self.hookup_dropdown_anim = if self.instant_hookup_motion() {
            None
        } else {
            Some((Instant::now(), open, start))
        };
    }

    /// 160ms expand / 120ms collapse progress (reuses main window `0x3044` timer).
    pub fn dropdown_progress(&self) -> f32 {
        let target = if self.hookup_model_dropdown_open {
            1.0
        } else {
            0.0
        };
        if self.instant_hookup_motion() {
            return target;
        }
        let Some((started, opening, from)) = self.hookup_dropdown_anim else {
            return target;
        };
        let dur_ms = if opening { 160.0 } else { 120.0 };
        let t = (started.elapsed().as_secs_f32() * 1000.0 / dur_ms).clamp(0.0, 1.0);
        let eased = if opening {
            tpm_core::presentation::motion::EaseKind::Enter.sample(t)
        } else {
            tpm_core::presentation::motion::EaseKind::Exit.sample(t)
        };
        from + (target - from) * eased
    }

    pub fn trigger_hookup_success_pulse(&mut self) {
        self.hookup_success_pulse_at = if self.instant_hookup_motion() {
            None
        } else {
            Some(Instant::now())
        };
    }

    /// 220ms emerald border pulse (flat stroke lerp, no radial glow).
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
            (1.0 - ms / 220.0).clamp(0.0, 1.0)
        }
    }

    pub fn has_active_hookup_anim(&self) -> bool {
        if self.instant_hookup_motion() {
            return false;
        }
        let dd_active = self
            .hookup_dropdown_anim
            .is_some_and(|(started, opening, _)| {
                let dur = if opening { 160 } else { 120 };
                started.elapsed() < Duration::from_millis(dur)
            });
        let pulse_active = self
            .hookup_success_pulse_at
            .is_some_and(|s| s.elapsed() < Duration::from_millis(220));
        dd_active || pulse_active
    }

    /// Unified window-hide cleanup: cancel pending fetches, zero transient secrets,
    /// re-lock revealed fields, and drop batch journal.
    pub fn on_window_hide(&mut self) {
        self.invalidate_hookup_models_fetch(None);
        self.acc_key.clear();
        self.acc_sk.clear();
        self.met_edit_key.clear();
        self.hookup_api_key.clear();
        self.revealed_fields.clear();
        self.hookup_claude_baseline = None;
        self.hookup_batch.clear_journal_and_banner();
    }

    /// Window-hide cleanup that also cancels any armed inline 2-step secret clear confirmation.
    #[allow(dead_code)] // Wired in R10B-2
    pub fn on_window_hide_with_vault_status(
        &mut self,
        cache: &mut vault_status::SecretPresenceCache,
    ) {
        self.on_window_hide();
        cache.cancel_clear();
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
    use super::vault_status::{ClearSecretTarget, SecretPresenceCache};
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
        st.on_window_hide();
        assert!(st.acc_key.is_empty());
        assert!(st.acc_sk.is_empty());
        assert!(st.met_edit_key.is_empty());
        assert!(st.hookup_api_key.is_empty());
        assert!(st.revealed_fields.is_empty());

        let mut cache = SecretPresenceCache::default();
        cache.arm_clear(ClearSecretTarget::MeteredAccount {
            account_id: "m1".to_string(),
        });
        st.acc_key = "ak-again".to_string();
        st.revealed_fields.insert(EDIT_HOOK_KEY);
        st.on_window_hide_with_vault_status(&mut cache);
        assert!(st.acc_key.is_empty());
        assert!(st.revealed_fields.is_empty());
        assert!(cache.pending_clear_slot.is_none());
    }
}
