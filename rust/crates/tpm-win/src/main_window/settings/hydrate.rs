#![forbid(unsafe_code)]

//! Settings state hydration & validation helpers extracted from `settings/mod.rs`.

use std::path::Path;

use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::settings::security::has_tpm_claude_hook;
use crate::main_window::settings::SettingsState;

impl SettingsState {
    /// Load settings snapshot from `data_dir` tolerantly (never reads secrets from plaintext JSON).
    pub fn hydrate_from_data_dir(&mut self, data_dir: &Path) {
        self.launch_at_startup = crate::win32_sys::startup::is_launch_at_startup_enabled();
        if let Ok(Some(v)) = tpm_core::schema::read_json_value(&data_dir.join("config.json")) {
            let cfg = tpm_core::schema::config::ConfigFile::from_json_tolerant(&v);
            self.plan_accounts = cfg.settings.accounts;
            self.acc_alert_threshold = cfg.settings.alert.threshold_percent.to_string();
            if let Some(first) = self.plan_accounts.get(self.selected_plan_idx).cloned() {
                self.sync_plan_account_fields(&first);
            }
            if let Some(days) = cfg
                .settings
                .extra
                .get("retention_days")
                .or_else(|| cfg.extra.get("retention_days"))
                .and_then(serde_json::Value::as_u64)
            {
                self.prefs_retention_days = (days.clamp(7, 365)).to_string();
            }
            self.prefs_refresh_minutes = cfg.settings.refresh_minutes.clamp(5, 1440).to_string();
        }
        if let Ok(Some(v)) = tpm_core::schema::read_json_value(&data_dir.join("metered.json")) {
            let m = tpm_core::schema::metered::MeteredPreferences::from_json_tolerant(&v);
            self.metered_accounts = m.accounts;
            self.met_proxy_enabled = m.proxy.enabled;
            self.met_proxy_port = m.proxy.port.to_string();
            self.met_include_usage = m.proxy.inject_stream_usage;
            self.met_https_proxy = m
                .extra
                .get("https_proxy")
                .and_then(serde_json::Value::as_str)
                .unwrap_or_default()
                .to_string();
            self.met_orca_enabled = m.log_reader.orca_enabled;
            self.met_fx_enabled = m.fx.enabled;
            if let Some(r) = m.fx.rates.get("USD") {
                self.met_fx_usd = r.clone();
            }
            if let Some(acc) = self.metered_accounts.get(self.selected_metered_idx) {
                self.met_allow_unauth_passthrough = acc.allow_unauthenticated_passthrough;
                self.met_balance_alert_threshold =
                    acc.balance_alert_threshold.clone().unwrap_or_default();
            }
            self.met_alert_enabled = m.alert_enabled;
            self.met_log_sources = [
                m.log_reader.claude_enabled,
                m.log_reader.codex_enabled,
                m.log_reader.antigravity_enabled,
                m.log_reader.mimocode_enabled,
                m.log_reader.opencode_enabled,
                m.log_reader.hermes_enabled,
                m.log_reader.openclaw_enabled,
            ];
            if let Some(s) = m
                .extra
                .get("default_daily_budget")
                .and_then(serde_json::Value::as_str)
            {
                self.met_daily_budget = s.to_string();
            }
            if let Some(s) = m
                .extra
                .get("default_monthly_budget")
                .and_then(serde_json::Value::as_str)
            {
                self.met_monthly_budget = s.to_string();
            }
            if let Some(s) = m
                .extra
                .get("default_spike_10m_threshold")
                .and_then(serde_json::Value::as_str)
            {
                self.met_spike_10m = s.to_string();
            }
        }
        if let Ok(Some(v)) = tpm_core::schema::read_json_value(&data_dir.join("widget.json")) {
            let wf = tpm_core::schema::config::WidgetFile::from_json_tolerant(&v);
            self.default_show_card = wf.widget.visible;
        }
        if let Ok(Some(v)) = tpm_core::schema::read_json_value(&data_dir.join("agents.json")) {
            let (a, _) = tpm_core::schema::agents::AgentsFile::from_json_with_migration(&v);
            self.agent_enabled = a.agents.enabled;
            self.agent_show_island = a.agents.show_floating_island;
            self.agent_show_on_card = a.agents.show_on_card;
            self.agent_notify_complete = a.agents.notify_on_complete;
            self.agent_notify_subagent = a.agents.notify_on_subagent_complete;
            self.agent_notify_approval = a.agents.notify_on_approval;
            self.agent_island_show_idle = a.agents.island_show_idle;
            self.agent_cooldown_secs = a.agents.notify_cooldown_seconds.to_string();
            self.agent_monitor_orca = a.agents.monitor_orca_sessions;
            self.agent_custom_keywords = a
                .agents
                .custom_agents
                .iter()
                .map(|c| c.pattern.as_str())
                .collect::<Vec<_>>()
                .join(", ");
            if !a.agents.enabled_agents.is_empty() {
                self.enabled_agents = a.agents.enabled_agents.into_iter().collect();
            }
        }
        if let Some(home) = std::env::var_os("USERPROFILE")
            .or_else(|| std::env::var_os("HOME"))
            .map(std::path::PathBuf::from)
        {
            let claude_path = tpm_core::hookup::claude_code::resolve_settings_path(None, &home);
            self.claude_hook_installed = has_tpm_claude_hook(&claude_path);
        }
    }

    /// Populate non-secret plan account editor fields and clear secret inputs.
    pub fn sync_plan_account_fields(&mut self, acc: &PlanAccountConfig) {
        self.acc_provider = acc.provider.clone();
        self.acc_region = if acc.region.is_empty() {
            tpm_core::schema::config::default_region_for_provider(&acc.provider).to_string()
        } else {
            acc.region.clone()
        };
        self.acc_plan_scope = if acc.plan_scope.is_empty() {
            "all".to_string()
        } else {
            acc.plan_scope.clone()
        };
        self.acc_remark = acc.label.clone();
        self.acc_key.clear();
        self.acc_sk.clear();
        self.acc_base_url = acc
            .extra
            .get("base_url")
            .and_then(serde_json::Value::as_str)
            .unwrap_or_default()
            .to_string();
        self.acc_poll_interval = acc
            .extra
            .get("poll_interval_seconds")
            .and_then(serde_json::Value::as_u64)
            .map(|v| v.to_string())
            .unwrap_or_else(|| "60".to_string());
        self.acc_notify_enabled = acc
            .extra
            .get("notify_enabled")
            .and_then(serde_json::Value::as_bool)
            .unwrap_or(true);
    }
}

pub fn ancestor_section_for(field_id: u16) -> Option<&'static str> {
    use crate::main_window::settings::*;
    match field_id {
        EDIT_ACC_BASE_URL | EDIT_ACC_INTERVAL | EDIT_ACC_THRESH => Some("account:advanced"),
        EDIT_MET_PORT | EDIT_MET_HTTPS_PROXY => Some("metered:pipeline"),
        EDIT_MET_BUDGET_DAY
        | EDIT_MET_BUDGET_MON
        | EDIT_MET_SPIKE
        | EDIT_MET_BALANCE_ALERT
        | EDIT_MET_FX_USD => Some("metered:budgets"),
        EDIT_PREFS_RETENTION | EDIT_PREFS_REFRESH_MINUTES => Some("prefs:advanced"),
        EDIT_AGENT_COOLDOWN => Some("agents:notif"),
        EDIT_AGENT_KEYWORDS => Some("agents:extended"),
        EDIT_HOOK_ENV_KEY | EDIT_HOOK_SUBAGENT_MODEL | EDIT_HOOK_AUTO_MODE_MODEL => {
            Some("hookup:advanced")
        }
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
