#![forbid(unsafe_code)]

//! Unified 4-subtab Settings Center (`套餐`/`按量`/`偏好`/`Agent 监控`) + `Agent 接入`.

pub mod agents_r12b_state;
pub mod apply;
mod apply_claude_hook;
pub mod apply_hookup;
mod apply_hookup_batch;
mod apply_hookup_batch_undo;
mod apply_hookup_ext;
mod apply_hookup_preview;
pub mod apply_hookup_probe_gate;
#[cfg(all(test, windows))]
mod apply_tests;
pub mod async_ops;
pub mod components;
pub mod connectivity;
pub mod dispatch;
mod dispatch_hookup;
mod hookup_anim;
#[cfg(test)]
pub(crate) use self::hookup_anim::{HookupAnim, PRESET_HOOKUP_DROPDOWN};
pub mod hookup_batch_state;
pub mod hookup_drafts;
pub mod hookup_paths;
pub mod hookup_prefs_io;
pub mod hookup_probe;
mod hydrate;
pub mod page_account;
mod page_account_adv;
pub mod page_agents;
mod page_agents_installed;
mod page_agents_widgets;
pub mod page_hookup;
pub(crate) mod page_hookup_adv;
pub(crate) mod page_hookup_banners;
#[cfg_attr(not(test), allow(dead_code))]
pub(crate) mod page_hookup_batch;
mod page_hookup_batch_banner;
pub mod page_hookup_confirm;
mod page_hookup_confirm_batch;
mod page_hookup_confirm_draw;
#[cfg(test)]
pub(crate) use page_hookup_confirm_draw::wrap_zh_lines_dp;
mod page_hookup_confirm_state;
pub mod page_hookup_ide;
pub(super) mod page_hookup_models;
pub(crate) mod page_hookup_targets;
pub mod page_metered;
pub(crate) mod page_metered_adv;
pub mod page_metered_crud;
pub mod page_prefs;
#[cfg(test)]
mod r12b_agents_tests;
#[cfg(test)]
mod r7_lane_d_tests;
#[cfg(test)]
mod r7_lane_d_ui_tests;
#[cfg(test)]
mod r8_2_ui_tests;
#[cfg(test)]
mod r8_blind_review_extra_tests;
#[cfg(test)]
mod r8_blind_review_tests;
#[cfg(test)]
mod r8_lane_ui_extra_tests;
#[cfg(test)]
mod r8_lane_ui_tests;
#[cfg(test)]
mod r9_1b1_tests;
pub mod security;
mod surface_chrome;
mod validation;
pub(crate) mod vault_status;

use std::collections::{HashMap, HashSet};
use std::time::{Duration, Instant};

use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::schema::metered::MeteredAccountConfig;
use tpm_core::vault::slots::guard_mimo_plan_key;

pub use crate::main_window::settings::page_hookup::render_hookup_page;

pub const SETTINGS_SUBTABS: [&str; 4] = ["套餐", "按量", "偏好", "Agent 监控"];
pub const SHAKE_DURATION_MS: u64 = 260;

/// Damped sine validation shake (`5.0 * e^(-9.5t) * sin(2π * 5.5t)`, strictly `0.0` under `reduced_motion`).
pub fn validation_shake_offset_dp(elapsed_s: f32, reduce_motion: bool) -> f32 {
    if reduce_motion
        || !elapsed_s.is_finite()
        || elapsed_s < 0.0
        || elapsed_s >= SHAKE_DURATION_MS as f32 / 1000.0
    {
        return 0.0;
    }
    5.0 * (-9.5 * elapsed_s).exp() * (std::f32::consts::TAU * 5.5 * elapsed_s).sin()
}

// Native Win32 EDIT control IDs.
pub const EDIT_ACC_REMARK: u16 = 1001;
pub const EDIT_ACC_KEY: u16 = 1002;
pub const EDIT_ACC_SK: u16 = 1003;
pub const EDIT_ACC_BASE_URL: u16 = 1004;
pub const EDIT_ACC_INTERVAL: u16 = 1005;
pub const EDIT_ACC_THRESH: u16 = 1006;
pub const EDIT_ACC_TIER_OVERRIDE: u16 = 1007;
pub const EDIT_MET_PORT: u16 = 2001;
pub const EDIT_MET_BUDGET_DAY: u16 = 2002;
pub const EDIT_MET_BUDGET_MON: u16 = 2003;
pub const EDIT_MET_SPIKE: u16 = 2004;
pub const EDIT_MET_LABEL: u16 = 2005;
pub const EDIT_MET_BASE_URL: u16 = 2006;
pub const EDIT_MET_KEY: u16 = 2007;
pub const EDIT_MET_BALANCE_ALERT: u16 = 2008;
pub const EDIT_MET_FX_USD: u16 = 2009;
pub const EDIT_PREFS_RETENTION: u16 = 3001;
pub const EDIT_PREFS_REFRESH_MINUTES: u16 = 3002;
pub const EDIT_AGENT_COOLDOWN: u16 = 4001;
pub const EDIT_AGENT_KEYWORDS: u16 = 4002;
pub const EDIT_HOOK_MODEL: u16 = 5001;
pub const EDIT_HOOK_KEY: u16 = 5002;
pub const EDIT_HOOK_BASE_URL: u16 = 5003;
pub const EDIT_HOOK_ENV_KEY: u16 = 5004;
pub const EDIT_HOOK_SUBAGENT_MODEL: u16 = 5005;
pub const EDIT_HOOK_AUTO_MODE_MODEL: u16 = 5006;
pub const EDIT_HOOK_CLI_MODEL_OVERRIDE: u16 = 5007;

#[derive(Debug, Clone)]
pub struct AgentProbeEntry {
    pub detected: bool,
    pub channel: String,
}

#[derive(Debug, Clone)]
pub struct ValidationErrorState {
    pub field_id: u16,
    pub message: String,
    pub started_at: Instant,
}

pub struct SettingsState {
    pub active_subtab: usize,
    pub expanded_sections: HashSet<String>,
    pub revealed_fields: HashSet<u16>,
    pub validation_error: Option<ValidationErrorState>,
    pub prefers_reduced_motion: bool,
    // Page 1 — Account
    pub plan_accounts: Vec<PlanAccountConfig>,
    pub selected_plan_idx: usize,
    pub acc_provider: String,
    pub acc_region: String,
    pub acc_plan_scope: String,
    pub acc_remark: String,
    pub acc_key: String,
    pub acc_sk: String,
    pub acc_base_url: String,
    pub acc_poll_interval: String,
    pub acc_alert_threshold: String,
    pub acc_tier_override: String,
    pub acc_notify_enabled: bool,
    pub acc_connectivity_gen: u64,
    // Page 2 — Metered
    pub metered_accounts: Vec<MeteredAccountConfig>,
    pub selected_metered_idx: usize,
    pub met_edit_label: String,
    pub met_edit_base_url: String,
    pub met_edit_key: String,
    pub met_edit_currency: String,
    pub met_proxy_enabled: bool,
    pub met_proxy_port: String,
    pub met_include_usage: bool,
    pub met_proxy_respect_env_proxy: bool,
    pub met_allow_unauth_passthrough: bool,
    pub met_log_sources: [bool; 7],
    pub met_orca_enabled: bool,
    pub met_daily_budget: String,
    pub met_monthly_budget: String,
    pub met_spike_10m: String,
    pub met_balance_alert_threshold: String,
    pub met_fx_enabled: bool,
    pub met_fx_usd: String,
    pub met_alert_enabled: bool,
    // Page 3 — Preferences
    pub launch_at_startup: bool,
    pub default_show_card: bool,
    pub prefs_retention_days: String,
    pub prefs_refresh_minutes: String,
    // Page 4 — Agents
    pub agent_enabled: bool,
    pub agent_show_island: bool,
    pub agent_show_on_card: bool,
    pub agent_notify_complete: bool,
    pub agent_notify_subagent: bool,
    pub agent_notify_approval: bool,
    pub agent_island_show_idle: bool,
    pub agent_cooldown_secs: String,
    pub agent_monitor_orca: bool,
    pub agent_custom_keywords: String,
    pub enabled_agents: HashSet<String>,
    pub agent_probe_cache: HashMap<String, AgentProbeEntry>,
    pub probe_gen: u64,
    pub probe_in_flight: bool,
    pub probe_last_at: Option<Instant>,
    pub claude_hook_installed: bool,
    pub antigravity_hook_installed: bool,
    pub agents_r12b: agents_r12b_state::AgentsR12bUiState,
    // Page 5 — 4-CLI Hookup
    pub hookup_cli: String,
    pub hookup_provider: String,
    pub hookup_source_kind: String,
    pub hookup_reuse_mimo_key: bool,
    pub hookup_model: String,
    pub hookup_api_key: String,
    pub hookup_base_url: String,
    pub hookup_api_mode: String,
    pub hookup_auth_style: String,
    pub hookup_reasoning_effort: String,
    pub hookup_region_override: String,
    pub hookup_bailian_coding_endpoint: String,
    pub hookup_subagent_model: String,
    pub hookup_auto_mode_model: String,
    pub hookup_env_key: String,
    pub hookup_openclaw_agent_id: String,
    pub hookup_plan_account_id: Option<String>,
    pub hookup_plan_scope_override: String,
    pub hookup_plan_is_team: bool,
    pub hookup_save_inference_key: bool,
    pub hookup_key_row_collapsed: bool,
    pub vault_status: vault_status::SecretPresenceCache,
    pub hookup_drafts: Vec<hookup_drafts::HookupDraft>,
    pub hookup_prefs_claude: serde_json::Map<String, serde_json::Value>,
    pub hookup_prefs_codex: serde_json::Map<String, serde_json::Value>,
    pub hookup_prefs_generic: serde_json::Map<String, serde_json::Value>,
    pub hookup_prefs_warning_zh: Option<String>,
    pub hookup_status_badge: String,
    pub hookup_feedback: Option<(String, bool)>,
    pub hookup_catalog_models: Vec<tpm_core::hookup::catalog_parse::CatalogModelEntry>,
    pub hookup_models_source: tpm_core::hookup::catalog_parse::ModelListSource,
    pub hookup_models_source_badge: &'static str,
    pub hookup_models_cache_stale: bool,
    pub hookup_models_in_flight: bool,
    pub hookup_models_gen: u64,
    pub hookup_plan_agreement_required: bool,
    pub hookup_model_dropdown_open: bool,
    pub hookup_mixed_models_expanded: bool,
    pub hookup_dd_scroll_y: std::cell::Cell<f32>,
    pub hookup_dd_scroll_gen: std::cell::Cell<u64>,
    pub hookup_dd_well_rect_dp: std::cell::Cell<Option<[f32; 4]>>,
    pub hookup_dd_max_scroll: std::cell::Cell<f32>,
    pub hookup_dropdown_anim: Option<hookup_anim::HookupAnim>,
    pub hookup_success_pulse_at: Option<Instant>,
    pub hookup_confirm: Option<page_hookup_confirm::HookupConfirmState>,
    pub hookup_batch: hookup_batch_state::HookupBatchUiState,
    pub hookup_claude_baseline: Option<tpm_core::hookup::claude_restore::ClaudeManagedBaseline>,
    pub hookup_probe_auth_gen: u64,
    pub hookup_probe_auth_in_flight: bool,
    pub hookup_probe_auth_result: Option<tpm_core::hookup::probe_auth::HookupProbeAuthResponse>,
    pub hookup_skip_probe_auth: bool,
    pub status_feedback: Option<(String, bool)>,
    pub pending_focus_field: Option<u16>,
}

impl Default for SettingsState {
    fn default() -> Self {
        let mut enabled_agents = HashSet::new();
        for id in ["claude_code", "codex", "antigravity"] {
            enabled_agents.insert(id.to_string());
        }
        Self {
            active_subtab: 0,
            expanded_sections: HashSet::new(),
            revealed_fields: HashSet::new(),
            validation_error: None,
            prefers_reduced_motion: false,
            plan_accounts: Vec::new(),
            selected_plan_idx: 0,
            acc_provider: "volcengine".to_string(),
            acc_region: "cn-beijing".to_string(),
            acc_plan_scope: "all".to_string(),
            acc_remark: String::new(),
            acc_key: String::new(),
            acc_sk: String::new(),
            acc_base_url: String::new(),
            acc_poll_interval: "60".to_string(),
            acc_alert_threshold: "10".to_string(),
            acc_tier_override: String::new(),
            acc_notify_enabled: true,
            acc_connectivity_gen: 0,
            metered_accounts: Vec::new(),
            selected_metered_idx: 0,
            met_edit_label: String::new(),
            met_edit_base_url: String::new(),
            met_edit_key: String::new(),
            met_edit_currency: "CNY".to_string(),
            met_proxy_enabled: false,
            met_proxy_port: tpm_core::schema::metered::DEFAULT_PROXY_PORT.to_string(),
            met_include_usage: true,
            met_proxy_respect_env_proxy: true,
            met_allow_unauth_passthrough: false,
            met_log_sources: [true; 7],
            met_orca_enabled: true,
            met_daily_budget: "50".to_string(),
            met_monthly_budget: "500".to_string(),
            met_spike_10m: "15".to_string(),
            met_balance_alert_threshold: String::new(),
            met_fx_enabled: false,
            met_fx_usd: "7.25".to_string(),
            met_alert_enabled: true,
            launch_at_startup: false,
            default_show_card: true,
            prefs_retention_days: "90".to_string(),
            prefs_refresh_minutes: String::new(),
            agent_enabled: true,
            agent_show_island: true,
            agent_show_on_card: true,
            agent_notify_complete: true,
            agent_notify_subagent: false,
            agent_notify_approval: true,
            agent_island_show_idle: true,
            agent_cooldown_secs: "60".to_string(),
            agent_monitor_orca: true,
            agent_custom_keywords: String::new(),
            enabled_agents,
            agent_probe_cache: HashMap::new(),
            probe_gen: 0,
            probe_in_flight: false,
            probe_last_at: None,
            claude_hook_installed: false,
            antigravity_hook_installed: false,
            agents_r12b: agents_r12b_state::AgentsR12bUiState::default(),
            hookup_cli: "claude".to_string(),
            hookup_provider: "volcengine".to_string(),
            hookup_source_kind: "manual".to_string(),
            hookup_reuse_mimo_key: false,
            hookup_model: String::new(),
            hookup_api_key: String::new(),
            hookup_base_url: String::new(),
            hookup_api_mode: "anthropic_messages".to_string(),
            hookup_auth_style: "api_key".to_string(),
            hookup_reasoning_effort: String::new(),
            hookup_region_override: String::new(),
            hookup_bailian_coding_endpoint: tpm_core::hookup::matrix::BAILIAN_CODING_ENDPOINT_CN
                .to_string(),
            hookup_subagent_model: String::new(),
            hookup_auto_mode_model: String::new(),
            hookup_env_key: String::new(),
            hookup_openclaw_agent_id: tpm_core::hookup::openclaw_cli::DEFAULT_OPENCLAW_AGENT_ID
                .to_string(),
            hookup_plan_account_id: None,
            hookup_plan_scope_override: String::new(),
            hookup_plan_is_team: false,
            hookup_save_inference_key: true,
            hookup_key_row_collapsed: false,
            vault_status: vault_status::SecretPresenceCache::default(),
            hookup_drafts: Vec::new(),
            hookup_prefs_claude: serde_json::Map::new(),
            hookup_prefs_codex: serde_json::Map::new(),
            hookup_prefs_generic: serde_json::Map::new(),
            hookup_prefs_warning_zh: None,
            hookup_status_badge: crate::main_window::settings::hookup_probe::probe_cli_hookup_badge(
                "claude",
            ),
            hookup_feedback: None,
            hookup_catalog_models: Vec::new(),
            hookup_models_source: tpm_core::hookup::catalog_parse::ModelListSource::Empty,
            hookup_models_source_badge: tpm_core::hookup::catalog_parse::ModelListSource::Empty
                .badge_label(),
            hookup_models_cache_stale: false,
            hookup_models_in_flight: false,
            hookup_models_gen: 0,
            hookup_plan_agreement_required: false,
            hookup_model_dropdown_open: false,
            hookup_mixed_models_expanded: false,
            hookup_dd_scroll_y: std::cell::Cell::new(0.0),
            hookup_dd_scroll_gen: std::cell::Cell::new(0),
            hookup_dd_well_rect_dp: std::cell::Cell::new(None),
            hookup_dd_max_scroll: std::cell::Cell::new(0.0),
            hookup_dropdown_anim: None,
            hookup_success_pulse_at: None,
            hookup_confirm: None,
            hookup_batch: hookup_batch_state::HookupBatchUiState::default(),
            hookup_claude_baseline: None,
            hookup_probe_auth_gen: 0,
            hookup_probe_auth_in_flight: false,
            hookup_probe_auth_result: None,
            hookup_skip_probe_auth: false,
            status_feedback: None,
            pending_focus_field: None,
        }
    }
}

impl SettingsState {
    pub fn reset_hookup_dd_scroll(&self) {
        self.hookup_dd_scroll_y.set(0.0);
        self.hookup_dd_scroll_gen.set(self.hookup_models_gen);
    }

    pub fn is_expanded(&self, key: &str) -> bool {
        self.expanded_sections.contains(key)
    }

    pub fn toggle_section(&mut self, key: &str) {
        if !self.expanded_sections.remove(key) {
            self.expanded_sections.insert(key.to_string());
        }
        if self
            .validation_error
            .as_ref()
            .is_some_and(|e| ancestor_section_for(e.field_id) == Some(key))
        {
            self.validation_error = None;
        }
    }

    pub fn is_revealed(&self, field_id: u16) -> bool {
        self.revealed_fields.contains(&field_id)
    }

    pub fn toggle_reveal(&mut self, field_id: u16) {
        if !self.revealed_fields.remove(&field_id) {
            self.revealed_fields.insert(field_id);
        }
    }

    pub fn field_error(&self, field_id: u16) -> Option<&str> {
        self.validation_error
            .as_ref()
            .filter(|e| e.field_id == field_id)
            .map(|e| e.message.as_str())
    }

    /// `260ms` damped-sine horizontal shake (`5.0 * e^(-9.5t) * sin(2π * 5.5t)`, `0.0` if reduced motion).
    pub fn shake_for(&self, field_id: u16) -> f32 {
        let Some(err) = self.validation_error.as_ref() else {
            return 0.0;
        };
        if err.field_id != field_id {
            return 0.0;
        }
        validation_shake_offset_dp(
            err.started_at.elapsed().as_secs_f32(),
            self.prefers_reduced_motion,
        )
    }

    pub fn is_shake_active(&self) -> bool {
        !self.prefers_reduced_motion
            && self
                .validation_error
                .as_ref()
                .is_some_and(|e| e.started_at.elapsed() < Duration::from_millis(SHAKE_DURATION_MS))
    }

    pub fn needs_agent_probe(&self, ttl: Duration) -> bool {
        !self.probe_in_flight && self.probe_last_at.is_none_or(|t| t.elapsed() >= ttl)
    }

    /// Validation breakthrough: auto-expand ancestor collapsed section, record error, request focus.
    pub fn raise_validation_error(&mut self, field_id: u16, msg: impl Into<String>) {
        if let Some(sec) = ancestor_section_for(field_id) {
            self.expanded_sections.insert(sec.to_string());
        }
        self.validation_error = Some(ValidationErrorState {
            field_id,
            message: msg.into(),
            started_at: Instant::now(),
        });
        self.pending_focus_field = Some(field_id);
    }

    pub fn clear_validation_error(&mut self, field_id: u16) {
        if self
            .validation_error
            .as_ref()
            .is_some_and(|e| e.field_id == field_id)
        {
            self.validation_error = None;
        }
    }

    /// Returns the redacted `message_zh` when `hookup_probe_auth` blocked writing.
    pub fn probe_auth_blocking_message(&self) -> Option<&str> {
        self.hookup_probe_auth_result.as_ref().and_then(|r| {
            apply_hookup_probe_gate::is_probe_auth_blocking(r.status)
                .then_some(r.message_zh.as_str())
        })
    }

    /// Invalidate any in-flight plan connectivity test and optionally clear the feedback banner.
    pub fn invalidate_connectivity_test(&mut self, clear_feedback: bool) {
        self.acc_connectivity_gen = self.acc_connectivity_gen.saturating_add(1);
        if clear_feedback {
            self.status_feedback = None;
        }
    }

    pub fn update_edit_value(&mut self, id: u16, value: String) {
        self.clear_validation_error(id);
        if value.is_empty()
            && matches!(
                id,
                EDIT_ACC_KEY | EDIT_ACC_SK | EDIT_MET_KEY | EDIT_HOOK_KEY
            )
        {
            self.revealed_fields.remove(&id);
        }
        match id {
            EDIT_ACC_REMARK => self.acc_remark = value,
            EDIT_ACC_KEY => {
                self.acc_key = value;
                self.invalidate_connectivity_test(false);
            }
            EDIT_ACC_SK => {
                self.acc_sk = value;
                self.invalidate_connectivity_test(false);
            }
            EDIT_ACC_BASE_URL => {
                self.acc_base_url = value;
                self.invalidate_connectivity_test(false);
            }
            EDIT_ACC_INTERVAL => self.acc_poll_interval = value,
            EDIT_ACC_THRESH => self.acc_alert_threshold = value,
            EDIT_ACC_TIER_OVERRIDE => self.acc_tier_override = value,
            EDIT_MET_PORT => self.met_proxy_port = value,
            EDIT_MET_BUDGET_DAY => self.met_daily_budget = value,
            EDIT_MET_BUDGET_MON => self.met_monthly_budget = value,
            EDIT_MET_SPIKE => self.met_spike_10m = value,
            EDIT_MET_LABEL => self.met_edit_label = value,
            EDIT_MET_BASE_URL => self.met_edit_base_url = value,
            EDIT_MET_KEY => self.met_edit_key = value,
            EDIT_MET_BALANCE_ALERT => self.met_balance_alert_threshold = value,
            EDIT_MET_FX_USD => self.met_fx_usd = value,
            EDIT_PREFS_RETENTION => self.prefs_retention_days = value,
            EDIT_PREFS_REFRESH_MINUTES => self.prefs_refresh_minutes = value,
            EDIT_AGENT_COOLDOWN => self.agent_cooldown_secs = value,
            EDIT_AGENT_KEYWORDS => self.agent_custom_keywords = value,
            EDIT_HOOK_MODEL => self.hookup_model = value,
            EDIT_HOOK_KEY => {
                self.hookup_api_key = value;
                self.hookup_probe_auth_result = None;
            }
            EDIT_HOOK_BASE_URL => {
                self.hookup_base_url = value;
                self.hookup_probe_auth_result = None;
                if !security::is_official_mimo_https(&self.hookup_base_url) {
                    self.hookup_reuse_mimo_key = false;
                }
                self.invalidate_hookup_models_fetch(None);
                self.reset_hookup_dd_scroll();
            }
            EDIT_HOOK_ENV_KEY => {
                if let Some(cli) = self.hookup_batch.expanded_drawer_cli.clone() {
                    let e = self.hookup_batch.cli_overrides.entry(cli).or_default();
                    e.env_key = (!value.trim().is_empty()).then(|| value.clone());
                }
                self.hookup_env_key = value;
            }
            EDIT_HOOK_SUBAGENT_MODEL => {
                if let Some(cli) = self.hookup_batch.expanded_drawer_cli.clone() {
                    let e = self.hookup_batch.cli_overrides.entry(cli).or_default();
                    e.subagent_model = (!value.trim().is_empty()).then(|| value.clone());
                }
                self.hookup_subagent_model = value;
            }
            EDIT_HOOK_AUTO_MODE_MODEL => {
                if let Some(cli) = self.hookup_batch.expanded_drawer_cli.clone() {
                    let e = self.hookup_batch.cli_overrides.entry(cli).or_default();
                    e.auto_mode_model = (!value.trim().is_empty()).then(|| value.clone());
                }
                self.hookup_auto_mode_model = value;
            }
            EDIT_HOOK_CLI_MODEL_OVERRIDE => {
                if let Some(cli) = self.hookup_batch.expanded_drawer_cli.clone() {
                    let entry = self.hookup_batch.cli_overrides.entry(cli).or_default();
                    entry.model_override = Some(value);
                }
            }
            _ => {}
        }
    }
}

pub(crate) fn friendly_provider_label(id: &str) -> String {
    let bn = tpm_core::presentation::brand::brand_display_name(id);
    if !bn.is_empty() && !bn.contains('_') {
        bn.to_string()
    } else {
        tpm_core::presentation::labels::sanitize_display_label(id)
    }
}

pub use crate::main_window::settings::hydrate::{ancestor_section_for, render_settings_tab};
