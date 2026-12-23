#![forbid(unsafe_code)]

//! Unified 5-Tab Hybrid Settings Center (`tiny-skia` + native borderless Win32 `EDIT`).
//! Exact sub-tabs & order:
//! `套餐` (`account`) / `按量` (`metered`) / `偏好` (`preferences`) / `Agent 监控` (`agents`) / `Agent 接入` (`claude`).

pub mod apply;
pub mod apply_hookup;
#[cfg(all(test, windows))]
mod apply_tests;
pub mod async_ops;
pub mod components;
pub mod dispatch;
pub mod hookup_probe;
mod hydrate;
pub mod page_account;
pub mod page_agents;
mod page_agents_widgets;
pub mod page_hookup;
pub(crate) mod page_hookup_adv;
mod page_hookup_models;
pub mod page_metered;
pub(crate) mod page_metered_adv;
pub mod page_metered_crud;
pub mod page_prefs;
pub mod security;

use std::collections::{HashMap, HashSet};
use std::time::{Duration, Instant};

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;
use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::schema::metered::MeteredAccountConfig;
use tpm_core::vault::slots::guard_mimo_plan_key;

use crate::main_window::controls::{HitRegion, TextBufItem};
use crate::main_window::settings::page_account::render_account_page;
use crate::main_window::settings::page_agents::render_agents_page;
use crate::main_window::settings::page_hookup::render_hookup_page;
use crate::main_window::settings::page_metered::render_metered_page;
use crate::main_window::settings::page_prefs::render_prefs_page;
use crate::render::brand_icons::BrandIconPool;
use crate::state::ViewState;
use crate::win32_sys::edit_host::EditFieldSpec;

pub const SETTINGS_SUBTABS: [&str; 5] = ["套餐", "按量", "偏好", "Agent 监控", "Agent 接入"];
pub const SHAKE_DURATION_MS: u64 = 220;

// Native Win32 EDIT control IDs.
pub const EDIT_ACC_REMARK: u16 = 1001;
pub const EDIT_ACC_KEY: u16 = 1002;
pub const EDIT_ACC_SK: u16 = 1003;
pub const EDIT_ACC_BASE_URL: u16 = 1004;
pub const EDIT_ACC_INTERVAL: u16 = 1005;
pub const EDIT_ACC_THRESH: u16 = 1006;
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
    pub acc_notify_enabled: bool,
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
    pub hookup_subagent_model: String,
    pub hookup_auto_mode_model: String,
    pub hookup_env_key: String,
    pub hookup_openclaw_agent_id: String,
    pub hookup_status_badge: String,
    pub hookup_feedback: Option<(String, bool)>,
    pub hookup_fetched_models: Vec<String>,
    pub hookup_models_gen: u64,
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
            acc_notify_enabled: true,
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
            agent_island_show_idle: false,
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
            hookup_cli: "claude".to_string(),
            hookup_provider: "volcengine".to_string(),
            hookup_source_kind: "manual".to_string(),
            hookup_reuse_mimo_key: false,
            hookup_model: String::new(),
            hookup_api_key: String::new(),
            hookup_base_url: String::new(),
            hookup_api_mode: "chat_completions".to_string(),
            hookup_auth_style: "api_key".to_string(),
            hookup_reasoning_effort: String::new(),
            hookup_region_override: String::new(),
            hookup_subagent_model: String::new(),
            hookup_auto_mode_model: String::new(),
            hookup_env_key: String::new(),
            hookup_openclaw_agent_id: "default".to_string(),
            hookup_status_badge: crate::main_window::settings::hookup_probe::probe_cli_hookup_badge(
                "claude",
            ),
            hookup_feedback: None,
            hookup_fetched_models: Vec::new(),
            hookup_models_gen: 0,
            status_feedback: None,
            pending_focus_field: None,
        }
    }
}

impl SettingsState {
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

    /// 220ms horizontal shake `[±4, ±2, 0]` (strictly 0 when `prefers_reduced_motion` is true).
    pub fn shake_for(&self, field_id: u16) -> f32 {
        if self.prefers_reduced_motion {
            return 0.0;
        }
        let Some(err) = self.validation_error.as_ref() else {
            return 0.0;
        };
        if err.field_id != field_id {
            return 0.0;
        }
        let ms = err.started_at.elapsed().as_millis() as u64;
        if ms >= SHAKE_DURATION_MS {
            return 0.0;
        }
        match ms / 44 {
            0 => 4.0,
            1 => -4.0,
            2 => 2.0,
            3 => -2.0,
            _ => 0.0,
        }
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

    pub fn update_edit_value(&mut self, id: u16, value: String) {
        self.clear_validation_error(id);
        match id {
            EDIT_ACC_REMARK => self.acc_remark = value,
            EDIT_ACC_KEY => self.acc_key = value,
            EDIT_ACC_SK => self.acc_sk = value,
            EDIT_ACC_BASE_URL => self.acc_base_url = value,
            EDIT_ACC_INTERVAL => self.acc_poll_interval = value,
            EDIT_ACC_THRESH => self.acc_alert_threshold = value,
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
            EDIT_HOOK_KEY => self.hookup_api_key = value,
            EDIT_HOOK_BASE_URL => {
                self.hookup_base_url = value;
                if !security::is_official_mimo_https(&self.hookup_base_url) {
                    self.hookup_reuse_mimo_key = false;
                }
            }
            EDIT_HOOK_ENV_KEY => self.hookup_env_key = value,
            EDIT_HOOK_SUBAGENT_MODEL => self.hookup_subagent_model = value,
            EDIT_HOOK_AUTO_MODE_MODEL => self.hookup_auto_mode_model = value,
            _ => {}
        }
    }

    /// Forward push from Overview `"接入 Agent ▾"` or Page 1 `"应用到 CLI ▾"`.
    pub fn apply_plan_to_hookup(&mut self, provider: &str, cli_id: Option<&str>) {
        self.active_subtab = 4; // Page 5 (`Agent 接入`)
        if let Some(cli) = cli_id {
            self.hookup_cli = cli.to_string();
        }
        self.hookup_provider = match provider {
            "volcengine" | "bailian" | "xiaomi_mimo" => provider.to_string(),
            _ => "custom".to_string(),
        };
        if self.hookup_provider != "xiaomi_mimo" {
            self.hookup_reuse_mimo_key = false;
        }
        self.hookup_source_kind = "plan".to_string();
        self.hookup_base_url = default_endpoint_for_provider(&self.hookup_provider).to_string();
        self.hookup_feedback = Some((
            format!("已预填 {} 套餐来源，请确认后写入。", self.hookup_provider),
            false,
        ));
    }

    /// Validate account fields; returns `true` if valid, else triggers validation breakthrough.
    pub fn validate_account(&mut self) -> bool {
        let interval = self.acc_poll_interval.trim().parse::<u32>().unwrap_or(0);
        if interval < 15 {
            self.raise_validation_error(EDIT_ACC_INTERVAL, "轮询间隔必须 >= 15 秒");
            return false;
        }
        let thresh = self
            .acc_alert_threshold
            .trim()
            .parse::<u32>()
            .unwrap_or(999);
        if thresh > 100 {
            self.raise_validation_error(EDIT_ACC_THRESH, "告警阈值必须在 0–100% 之间");
            return false;
        }
        if self.acc_provider == "xiaomi_mimo" && !self.acc_key.trim().is_empty() {
            if let Err(e) = guard_mimo_plan_key(&self.acc_key) {
                self.raise_validation_error(EDIT_ACC_KEY, e.to_string());
                return false;
            }
        }
        true
    }

    /// Validate metered proxy port & budgets.
    pub fn validate_metered(&mut self) -> bool {
        let port = self.met_proxy_port.trim().parse::<u32>().unwrap_or(0);
        if !(1024..=65535).contains(&port) {
            self.raise_validation_error(EDIT_MET_PORT, "代理端口必须在 1024–65535 之间");
            return false;
        }
        let checks = [
            (EDIT_MET_BUDGET_DAY, self.met_daily_budget.clone(), "日预算"),
            (
                EDIT_MET_BUDGET_MON,
                self.met_monthly_budget.clone(),
                "月预算",
            ),
            (
                EDIT_MET_SPIKE,
                self.met_spike_10m.clone(),
                "10 分钟飙升阈值",
            ),
        ];
        for (field_id, raw, label) in checks {
            let trimmed = raw.trim();
            if !trimmed.is_empty() {
                match trimmed.parse::<rust_decimal::Decimal>() {
                    Ok(v) if v >= rust_decimal::Decimal::ZERO => {}
                    _ => {
                        self.raise_validation_error(field_id, format!("{label}必须为非负数字"));
                        return false;
                    }
                }
            }
        }
        crate::main_window::settings::page_metered_adv::validate_metered_adv(self)
    }

    /// Validate preferences retention days (`7..=365`) and metered refresh minutes (`5..=1440`).
    pub fn validate_prefs(&mut self) -> bool {
        let raw_mins = self.prefs_refresh_minutes.trim();
        if !raw_mins.is_empty() {
            let mins = raw_mins.parse::<u32>().unwrap_or(0);
            if !(5..=1440).contains(&mins) {
                self.raise_validation_error(
                    EDIT_PREFS_REFRESH_MINUTES,
                    "刷新间隔需在 5–1440 分钟之间",
                );
                return false;
            }
        }
        let days = self.prefs_retention_days.trim().parse::<u32>().unwrap_or(0);
        if !(7..=365).contains(&days) {
            self.raise_validation_error(EDIT_PREFS_RETENTION, "保留天数必须在 7–365 之间");
            return false;
        }
        true
    }

    /// Validate agent cooldown (`5–600s`).
    pub fn validate_agents(&mut self) -> bool {
        let cd = self.agent_cooldown_secs.trim().parse::<u32>().unwrap_or(0);
        if !(5..=600).contains(&cd) {
            self.raise_validation_error(EDIT_AGENT_COOLDOWN, "通知冷却时间必须在 5–600 秒之间");
            return false;
        }
        true
    }

    /// Validate MiMo `tp-` vs `sk-` guard and MiMo Vault reuse before writing hookup config.
    pub fn validate_hookup_key(&mut self) -> bool {
        let mimo_account_id = apply_hookup::resolve_mimo_plan_account_id(self);
        apply_hookup::validate_hookup_key_with(self, || {
            let vault = tpm_core::vault::CredentialVault::new(
                tpm_core::vault::WinVaultKeyring::production(),
            );
            vault
                .load_plan_credentials("xiaomi_mimo", mimo_account_id.as_deref())
                .map(|opt| opt.map(|c| c.secret_access_key))
                .map_err(|e| e.to_string())
        })
    }

    /// Apply async agent probe result ONLY if generation matches (monotonic guard).
    pub fn apply_probe_results(&mut self, gen: u64, results: HashMap<String, AgentProbeEntry>) {
        if gen == self.probe_gen {
            self.agent_probe_cache = results;
            self.probe_in_flight = false;
            self.probe_last_at = Some(Instant::now());
        }
    }
}

pub use crate::main_window::settings::hydrate::{
    ancestor_section_for, default_endpoint_for_provider,
};

#[allow(clippy::too_many_arguments)]
pub fn render_settings_tab(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    state: &ViewState,
    st: &SettingsState,
    icons: Option<&BrandIconPool>,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    scroll_y: f32,
    viewport_h: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    // Sticky subtab bar is drawn by `body_clip::draw_settings_subtab_bar` AFTER clipping.
    let vp_top = start_y + crate::main_window::body_clip::SETTINGS_SUBTAB_BAR_H_DP;
    let vp_bot = start_y + viewport_h;
    let mut body_y = vp_top - scroll_y;
    let is_dark = state.effective_is_dark();
    let proxy_err = state.m3.as_ref().and_then(|m| m.proxy_error.as_deref());
    let mut banner_h = 0.0;
    if st.active_subtab != 4 {
        if let Some((msg, is_err)) = st.status_feedback.as_ref() {
            let bh = crate::main_window::settings::components::draw_feedback_banner(
                pm, texts, origin_x, body_y, content_w, msg, *is_err, scale, palette,
            );
            body_y += bh + 8.0;
            banner_h = bh + 8.0;
        }
    }

    let page_h = match st.active_subtab.min(4) {
        0 => render_account_page(
            pm, texts, hits, edits, st, icons, is_dark, origin_x, body_y, content_w, vp_top,
            vp_bot, scale, palette,
        ),
        1 => render_metered_page(
            pm, texts, hits, edits, st, proxy_err, icons, is_dark, origin_x, body_y, content_w,
            vp_top, vp_bot, scale, palette,
        ),
        2 => render_prefs_page(
            pm, texts, hits, edits, st, state, origin_x, body_y, content_w, vp_top, vp_bot, scale,
            palette,
        ),
        3 => render_agents_page(
            pm, texts, hits, edits, st, icons, is_dark, origin_x, body_y, content_w, vp_top,
            vp_bot, scale, palette,
        ),
        _ => render_hookup_page(
            pm, texts, hits, edits, st, icons, is_dark, origin_x, body_y, content_w, vp_top,
            vp_bot, scale, palette,
        ),
    };
    crate::main_window::body_clip::SETTINGS_SUBTAB_BAR_H_DP + banner_h + page_h
}
