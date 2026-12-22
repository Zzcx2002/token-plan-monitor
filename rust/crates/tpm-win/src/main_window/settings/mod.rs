#![forbid(unsafe_code)]

//! Unified 5-Tab Hybrid Settings Center (`tiny-skia + taffy` + native borderless Win32 `EDIT`).
//! Exact sub-tabs & order:
//! `套餐` (`account`) / `按量` (`metered`) / `偏好` (`preferences`) / `Agent 监控` (`agents`) / `Agent 接入` (`claude`).

pub mod apply;
pub mod components;
pub mod dispatch;
pub mod page_account;
pub mod page_agents;
mod page_agents_widgets;
pub mod page_hookup;
pub mod page_metered;
pub mod page_prefs;

use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::time::{Duration, Instant};

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;
use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::schema::metered::MeteredAccountConfig;
use tpm_core::vault::slots::{guard_mimo_metered_key, guard_mimo_plan_key};

use crate::main_window::controls::{draw_segmented_bar, HitAction, HitRegion, TextBufItem};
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
pub const EDIT_PREFS_RETENTION: u16 = 3001;
pub const EDIT_AGENT_COOLDOWN: u16 = 4001;
pub const EDIT_AGENT_KEYWORDS: u16 = 4002;
pub const EDIT_HOOK_MODEL: u16 = 5001;
pub const EDIT_HOOK_KEY: u16 = 5002;
pub const EDIT_HOOK_BASE_URL: u16 = 5003;
pub const EDIT_HOOK_ENV_KEY: u16 = 5004;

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
    pub acc_remark: String,
    pub acc_key: String,
    pub acc_sk: String,
    pub acc_base_url: String,
    pub acc_poll_interval: String,
    pub acc_alert_threshold: String,
    pub acc_notify_enabled: bool,
    // Page 2 — Metered
    pub metered_accounts: Vec<MeteredAccountConfig>,
    pub met_proxy_enabled: bool,
    pub met_proxy_port: String,
    pub met_log_sources: [bool; 7],
    pub met_daily_budget: String,
    pub met_monthly_budget: String,
    pub met_spike_10m: String,
    pub met_alert_enabled: bool,
    // Page 3 — Preferences
    pub launch_at_startup: bool,
    pub default_show_card: bool,
    pub prefs_retention_days: String,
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
    pub hookup_env_key: String,
    pub hookup_status_badge: String,
    pub hookup_feedback: Option<(String, bool)>,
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
            acc_remark: String::new(),
            acc_key: String::new(),
            acc_sk: String::new(),
            acc_base_url: String::new(),
            acc_poll_interval: "60".to_string(),
            acc_alert_threshold: "10".to_string(),
            acc_notify_enabled: true,
            metered_accounts: Vec::new(),
            met_proxy_enabled: false,
            met_proxy_port: "18789".to_string(),
            met_log_sources: [true; 7],
            met_daily_budget: "50".to_string(),
            met_monthly_budget: "500".to_string(),
            met_spike_10m: "15".to_string(),
            met_alert_enabled: true,
            launch_at_startup: false,
            default_show_card: true,
            prefs_retention_days: "90".to_string(),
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
            hookup_env_key: String::new(),
            hookup_status_badge: "原生默认".to_string(),
            hookup_feedback: None,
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

    #[allow(dead_code)]
    pub fn is_shake_active(&self) -> bool {
        !self.prefers_reduced_motion
            && self
                .validation_error
                .as_ref()
                .is_some_and(|e| e.started_at.elapsed() < Duration::from_millis(SHAKE_DURATION_MS))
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
            EDIT_PREFS_RETENTION => self.prefs_retention_days = value,
            EDIT_AGENT_COOLDOWN => self.agent_cooldown_secs = value,
            EDIT_AGENT_KEYWORDS => self.agent_custom_keywords = value,
            EDIT_HOOK_MODEL => self.hookup_model = value,
            EDIT_HOOK_KEY => self.hookup_api_key = value,
            EDIT_HOOK_BASE_URL => self.hookup_base_url = value,
            EDIT_HOOK_ENV_KEY => self.hookup_env_key = value,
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

    /// Validate MiMo `tp-` vs `sk-` guard before writing hookup config.
    pub fn validate_hookup_key(&mut self) -> bool {
        if self.hookup_provider == "xiaomi_mimo"
            && !self.hookup_reuse_mimo_key
            && !self.hookup_api_key.trim().is_empty()
        {
            if self.hookup_source_kind == "proxy" {
                if let Err(e) = guard_mimo_metered_key(&self.hookup_api_key) {
                    self.raise_validation_error(EDIT_HOOK_KEY, e.to_string());
                    return false;
                }
            } else if let Err(e) = guard_mimo_plan_key(&self.hookup_api_key) {
                self.raise_validation_error(EDIT_HOOK_KEY, e.to_string());
                return false;
            }
        }
        true
    }

    /// Apply async agent probe result ONLY if generation matches (monotonic guard).
    #[allow(dead_code)]
    pub fn apply_probe_results(&mut self, gen: u64, results: HashMap<String, AgentProbeEntry>) {
        if gen == self.probe_gen {
            self.agent_probe_cache = results;
            self.probe_in_flight = false;
        }
    }

    /// Load settings snapshot from `data_dir` tolerantly (never reads secrets from plaintext JSON).
    pub fn hydrate_from_data_dir(&mut self, data_dir: &Path) {
        self.launch_at_startup = crate::win32_sys::startup::is_launch_at_startup_enabled();
        if let Ok(Some(v)) = tpm_core::schema::read_json_value(&data_dir.join("config.json")) {
            let cfg = tpm_core::schema::config::ConfigFile::from_json_tolerant(&v);
            self.plan_accounts = cfg.settings.accounts;
            self.acc_alert_threshold = cfg.settings.alert.threshold_percent.to_string();
        }
        if let Ok(Some(v)) = tpm_core::schema::read_json_value(&data_dir.join("metered.json")) {
            let m = tpm_core::schema::metered::MeteredPreferences::from_json_tolerant(&v);
            self.metered_accounts = m.accounts;
            self.met_proxy_enabled = m.proxy.enabled;
            self.met_proxy_port = m.proxy.port.to_string();
            self.met_alert_enabled = m.alert_enabled;
        }
        if let Ok(Some(v)) = tpm_core::schema::read_json_value(&data_dir.join("agents.json")) {
            let (a, _) = tpm_core::schema::agents::AgentsFile::from_json_with_migration(&v);
            self.agent_enabled = a.agents.enabled;
            self.agent_show_island = a.agents.show_floating_island;
            self.agent_show_on_card = a.agents.show_on_card;
            self.agent_notify_complete = a.agents.notify_on_complete;
            self.agent_notify_subagent = a.agents.notify_on_subagent_complete;
            self.agent_island_show_idle = a.agents.island_show_idle;
            self.agent_cooldown_secs = a.agents.notify_cooldown_seconds.to_string();
            self.agent_monitor_orca = a.agents.monitor_orca_sessions;
            if !a.agents.enabled_agents.is_empty() {
                self.enabled_agents = a.agents.enabled_agents.into_iter().collect();
            }
        }
    }
}

pub fn ancestor_section_for(field_id: u16) -> Option<&'static str> {
    match field_id {
        EDIT_ACC_BASE_URL | EDIT_ACC_INTERVAL | EDIT_ACC_THRESH => Some("account:advanced"),
        EDIT_MET_PORT => Some("metered:pipeline"),
        EDIT_MET_BUDGET_DAY | EDIT_MET_BUDGET_MON | EDIT_MET_SPIKE => Some("metered:budgets"),
        EDIT_PREFS_RETENTION => Some("prefs:advanced"),
        EDIT_AGENT_COOLDOWN => Some("agents:notif"),
        EDIT_AGENT_KEYWORDS => Some("agents:extended"),
        EDIT_HOOK_ENV_KEY => Some("hookup:advanced"),
        _ => None,
    }
}

pub fn default_endpoint_for_provider(provider: &str) -> &'static str {
    match provider {
        "volcengine" => "https://ark.cn-beijing.volces.com/api/plan",
        "bailian" => "https://coding.dashscope.aliyuncs.com/apps/anthropic",
        "xiaomi_mimo" => "https://token-plan-cn.xiaomimimo.com/anthropic",
        _ => "",
    }
}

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
    let mut y = start_y;
    let items: Vec<(&str, HitAction)> = SETTINGS_SUBTABS
        .iter()
        .enumerate()
        .map(|(i, s)| (*s, HitAction::SelectSettingsSubtab(i)))
        .collect();
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        y,
        content_w,
        30.0,
        8.0,
        scale,
        &items,
        st.active_subtab.min(4),
        None,
        palette,
    );
    y += 40.0;

    let vp_top = y;
    let vp_bot = start_y + viewport_h;
    let body_y = y - scroll_y;
    let is_dark = state.effective_is_dark();
    let proxy_err = state.m3.as_ref().and_then(|m| m.proxy_error.as_deref());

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
            pm, texts, hits, edits, st, origin_x, body_y, content_w, vp_top, vp_bot, scale, palette,
        ),
    };
    40.0 + page_h
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validation_breakthrough_expands_collapsed_section_and_sets_focus() {
        let mut st = SettingsState::default();
        assert!(!st.is_expanded("account:advanced"));
        st.acc_poll_interval = "5".to_string();
        assert!(!st.validate_account());
        assert!(st.is_expanded("account:advanced"));
        assert_eq!(st.pending_focus_field, Some(EDIT_ACC_INTERVAL));
        assert!(st.field_error(EDIT_ACC_INTERVAL).is_some());

        // Reduced motion suppresses shake offset.
        st.prefers_reduced_motion = true;
        assert_eq!(st.shake_for(EDIT_ACC_INTERVAL), 0.0);
    }

    #[test]
    fn probe_generation_guard_ignores_stale_results() {
        let mut st = SettingsState {
            probe_gen: 3,
            probe_in_flight: true,
            ..SettingsState::default()
        };
        let mut stale = HashMap::new();
        stale.insert(
            "codex".to_string(),
            AgentProbeEntry {
                detected: true,
                channel: "JSONL".to_string(),
            },
        );
        st.apply_probe_results(2, stale);
        assert!(st.probe_in_flight && !st.agent_probe_cache.contains_key("codex"));

        let mut fresh = HashMap::new();
        fresh.insert(
            "codex".to_string(),
            AgentProbeEntry {
                detected: true,
                channel: "JSONL".to_string(),
            },
        );
        st.apply_probe_results(3, fresh);
        assert!(!st.probe_in_flight && st.agent_probe_cache.contains_key("codex"));
    }

    #[test]
    fn mimo_guard_rejects_sk_key_in_plan_mode_and_tp_in_proxy_mode() {
        let mut st = SettingsState {
            hookup_provider: "xiaomi_mimo".to_string(),
            hookup_source_kind: "plan".to_string(),
            hookup_api_key: "sk-metered-123".to_string(),
            ..SettingsState::default()
        };
        assert!(!st.validate_hookup_key());

        st.hookup_source_kind = "proxy".to_string();
        st.hookup_api_key = "tp-plan-123".to_string();
        assert!(!st.validate_hookup_key());
    }
}
