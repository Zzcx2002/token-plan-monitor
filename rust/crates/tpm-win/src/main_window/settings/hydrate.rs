#![forbid(unsafe_code)]

//! Settings state hydration & validation helpers extracted from `settings/mod.rs`.

use std::path::Path;

use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::schema::metered::MeteredAccountConfig;

use crate::main_window::settings::security::{has_tpm_antigravity_hook, has_tpm_claude_hook};
use crate::main_window::settings::{
    friendly_provider_label, hookup_drafts, hookup_probe, SettingsState,
};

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
            self.met_proxy_respect_env_proxy = m.proxy_respect_env_proxy;
            self.met_orca_enabled = m.log_reader.orca_enabled;
            self.met_fx_enabled = m.fx.enabled;
            if let Some(r) = m.fx.rates.get("USD") {
                self.met_fx_usd = r.clone();
            }
            if self.metered_accounts.is_empty() {
                self.selected_metered_idx = 0;
                self.reset_metered_account_fields();
            } else {
                if self.selected_metered_idx >= self.metered_accounts.len() {
                    self.selected_metered_idx = 0;
                }
                if let Some(acc) = self
                    .metered_accounts
                    .get(self.selected_metered_idx)
                    .cloned()
                {
                    self.sync_metered_account_fields(&acc);
                }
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
        match tpm_core::schema::read_json_value(&data_dir.join("agents.json")) {
            Ok(Some(v)) => {
                let (a, _) = tpm_core::schema::agents::AgentsFile::from_json_with_migration(&v);
                self.agent_enabled = a.agents.enabled;
                self.agent_show_island = a.agents.show_floating_island;
                self.agent_show_on_card = a.agents.show_on_card;
                self.agent_notify_complete = a.agents.notify_on_complete;
                self.agent_notify_subagent = a.agents.notify_on_subagent_complete;
                self.agent_notify_approval = a.agents.notify_on_approval;
                // D-34: default `true` only when `island_show_idle` is absent on disk.
                let explicit_idle = v
                    .get("agents")
                    .and_then(serde_json::Value::as_object)
                    .and_then(|o| o.get("island_show_idle"))
                    .and_then(serde_json::Value::as_bool);
                self.agent_island_show_idle = explicit_idle.unwrap_or(true);
                self.agent_cooldown_secs = a.agents.notify_cooldown_seconds.to_string();
                self.agent_monitor_orca = a.agents.monitor_orca_sessions;
                self.agent_custom_keywords = a
                    .agents
                    .custom_agents
                    .iter()
                    .map(|c| c.pattern.as_str())
                    .collect::<Vec<_>>()
                    .join(", ");
                let explicit_enabled = v
                    .get("agents")
                    .and_then(serde_json::Value::as_object)
                    .and_then(|o| o.get("enabled_agents"))
                    .is_some_and(serde_json::Value::is_array);
                if explicit_enabled || !a.agents.enabled_agents.is_empty() {
                    self.enabled_agents = a.agents.enabled_agents.into_iter().collect();
                }
            }
            _ => {
                self.agent_island_show_idle = true;
            }
        }
        if let Some(home) = std::env::var_os("USERPROFILE")
            .or_else(|| std::env::var_os("HOME"))
            .map(std::path::PathBuf::from)
        {
            let env = crate::main_window::settings::hookup_paths::HookupEnv::from_process();
            let claude_path = env.claude_settings_path(&home);
            self.claude_hook_installed = has_tpm_claude_hook(&claude_path);
            let agy_path = home.join(".gemini").join("config").join("hooks.json");
            self.antigravity_hook_installed = has_tpm_antigravity_hook(&agy_path);
        }
        hookup_drafts::hydrate_hookup_prefs(self, data_dir);
        hookup_drafts::reload_cached_or_static_models(self, Some(data_dir));
        self.refresh_batch_cli_probes(None);
        self.refresh_all_vault_status_prod();
    }

    /// Re-hydrate currently selected plan account, or reset editor fields when none remain (`P1-9`).
    pub fn sync_selected_plan_or_reset(&mut self) {
        if self.plan_accounts.is_empty() {
            self.selected_plan_idx = 0;
            self.acc_region =
                tpm_core::schema::config::default_region_for_provider(&self.acc_provider)
                    .to_string();
            self.acc_plan_scope = "all".to_string();
            self.acc_remark.clear();
            self.acc_key.clear();
            self.acc_sk.clear();
            self.acc_base_url.clear();
            self.acc_poll_interval = "60".to_string();
            self.acc_tier_override.clear();
            self.acc_notify_enabled = true;
            return;
        }
        self.selected_plan_idx = self.selected_plan_idx.min(self.plan_accounts.len() - 1);
        if let Some(acc) = self.plan_accounts.get(self.selected_plan_idx).cloned() {
            self.sync_plan_account_fields(&acc);
        }
    }

    /// Populate metered account editor fields (`acc.base_url` first, fallback `extra["base_url"]`, `B-05`).
    pub fn sync_metered_account_fields(&mut self, acc: &MeteredAccountConfig) {
        self.met_edit_label = acc.label.clone();
        self.met_edit_base_url = if !acc.base_url.trim().is_empty() {
            acc.base_url.clone()
        } else {
            acc.extra
                .get("base_url")
                .and_then(serde_json::Value::as_str)
                .unwrap_or_default()
                .to_string()
        };
        self.met_edit_key.clear();
        self.met_edit_currency = if acc.currency == "USD" { "USD" } else { "CNY" }.to_string();
        self.met_allow_unauth_passthrough = acc.allow_unauthenticated_passthrough;
        self.met_balance_alert_threshold = acc.balance_alert_threshold.clone().unwrap_or_default();
    }

    /// Reset metered editor fields to safe defaults (`B-05`: disables unauth passthrough).
    pub fn reset_metered_account_fields(&mut self) {
        self.met_edit_label.clear();
        self.met_edit_base_url.clear();
        self.met_edit_key.clear();
        self.met_edit_currency = "CNY".to_string();
        self.met_allow_unauth_passthrough = false;
        self.met_balance_alert_threshold.clear();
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
        self.acc_tier_override = acc
            .extra
            .get("plan_tier_override")
            .and_then(serde_json::Value::as_str)
            .unwrap_or_default()
            .to_string();
    }

    /// Forward push from Overview `"接入 Agent ▾"` or Page 1 `"应用到 CLI"`.
    pub fn apply_plan_to_hookup(
        &mut self,
        provider: &str,
        cli_id: Option<&str>,
        data_dir: Option<&std::path::Path>,
    ) {
        hookup_drafts::save_current_hookup_draft(self);
        self.hookup_api_key.clear();
        self.revealed_fields.clear();
        self.vault_status.cancel_clear();
        self.hookup_batch.account_dropdown_open = false;
        self.hookup_batch.clear_overrides();
        if let Some(cli) = cli_id {
            if cli == "batch" {
                self.hookup_batch.expanded_drawer_cli = None;
            } else if tpm_core::hookup::targets::CliTarget::from_id(cli).is_some() {
                self.hookup_cli = cli.to_string();
                self.hookup_batch.selected_clis.insert(cli.to_string());
                self.hookup_batch.selection_initialized = true;
            }
        }
        self.hookup_status_badge = hookup_probe::probe_cli_hookup_badge(&self.hookup_cli);
        self.hookup_provider = match provider {
            "volcengine" | "bailian" | "xiaomi_mimo" => provider.to_string(),
            _ => "custom".to_string(),
        };
        self.hookup_reuse_mimo_key = false;
        self.hookup_region_override.clear();
        self.hookup_source_kind = "plan".to_string();
        let keeps_selected = self.hookup_plan_account_id.as_deref().is_some_and(|id| {
            self.plan_accounts.iter().any(|a| {
                a.account_id == id
                    && a.provider == self.hookup_provider
                    && hookup_probe::is_hookup_eligible_provider(&a.provider)
            })
        });
        if !keeps_selected {
            self.hookup_plan_account_id = self
                .plan_accounts
                .iter()
                .find(|a| {
                    a.provider == self.hookup_provider
                        && a.enabled
                        && hookup_probe::is_hookup_eligible_provider(&a.provider)
                })
                .or_else(|| {
                    self.plan_accounts.iter().find(|a| {
                        a.provider == self.hookup_provider
                            && hookup_probe::is_hookup_eligible_provider(&a.provider)
                    })
                })
                .map(|a| a.account_id.clone());
        }
        let chosen_account_id = self.hookup_plan_account_id.clone();
        hookup_drafts::seed_hookup_fields_for_context(self, None, data_dir);
        if chosen_account_id.is_some() {
            self.hookup_plan_account_id = chosen_account_id;
        }
        self.hookup_base_url = hookup_drafts::derive_hookup_url_from_matrix(self);
        self.invalidate_hookup_models_fetch(data_dir);
        self.hookup_batch.clear_journal_and_banner();
        self.refresh_hookup_vault_status_prod();
        let prov_label = friendly_provider_label(&self.hookup_provider);
        self.hookup_feedback = Some((
            format!("已预填 {prov_label} 套餐来源，请确认后写入。"),
            false,
        ));
    }

    /// Forward push bound to a specific plan account (`P1-6` / Wave R8 matrix routing).
    pub fn apply_plan_account_to_hookup(
        &mut self,
        acc: &PlanAccountConfig,
        cli_id: Option<&str>,
        data_dir: Option<&std::path::Path>,
    ) {
        hookup_drafts::save_current_hookup_draft(self);
        self.hookup_api_key.clear();
        self.revealed_fields.clear();
        self.vault_status.cancel_clear();
        self.hookup_batch.account_dropdown_open = false;
        self.hookup_batch.clear_overrides();
        let new_account_id = Some(acc.account_id.clone());
        let new_scope_override = match acc.plan_scope.as_str() {
            "agent_plan" | "agent_plan_team" => "agent_plan".to_string(),
            "coding_plan" | "coding_plan_team" => "coding_plan".to_string(),
            "token_plan" => "token_plan".to_string(),
            _ => String::new(),
        };
        let new_is_team = hookup_drafts::is_account_team(acc);
        let new_region_override =
            if acc.provider == "xiaomi_mimo" && matches!(acc.region.as_str(), "sgp" | "ams") {
                acc.region.clone()
            } else {
                String::new()
            };
        self.hookup_plan_account_id = new_account_id.clone();
        self.hookup_plan_scope_override = new_scope_override.clone();
        self.hookup_plan_is_team = new_is_team;
        if let Some(cli) = cli_id {
            if cli == "batch" {
                self.hookup_batch.expanded_drawer_cli = None;
            } else if tpm_core::hookup::targets::CliTarget::from_id(cli).is_some() {
                self.hookup_cli = cli.to_string();
                self.hookup_batch.selected_clis.insert(cli.to_string());
                self.hookup_batch.selection_initialized = true;
            }
        }
        self.hookup_status_badge = hookup_probe::probe_cli_hookup_badge(&self.hookup_cli);
        self.hookup_provider = match acc.provider.as_str() {
            "volcengine" | "bailian" | "xiaomi_mimo" => acc.provider.clone(),
            _ => "custom".to_string(),
        };
        self.hookup_reuse_mimo_key = false;
        self.hookup_source_kind = "plan".to_string();
        self.hookup_region_override = new_region_override.clone();
        hookup_drafts::seed_hookup_fields_for_context(self, None, data_dir);
        // Preserve newly chosen account binding across seed (H-2).
        self.hookup_plan_account_id = new_account_id;
        self.hookup_plan_scope_override = new_scope_override;
        self.hookup_plan_is_team = new_is_team;
        self.hookup_region_override = new_region_override;
        self.hookup_base_url = hookup_drafts::derive_hookup_url_from_matrix(self);
        hookup_drafts::save_current_hookup_draft(self);
        self.invalidate_hookup_models_fetch(data_dir);
        self.hookup_batch.clear_journal_and_banner();
        self.refresh_hookup_vault_status_prod();
        let prov_label = friendly_provider_label(&self.hookup_provider);
        self.hookup_feedback = Some((
            format!("已预填 {prov_label} 套餐来源，请确认后写入。"),
            false,
        ));
    }
}

pub fn ancestor_section_for(field_id: u16) -> Option<&'static str> {
    use crate::main_window::settings::*;
    match field_id {
        EDIT_ACC_BASE_URL | EDIT_ACC_INTERVAL | EDIT_ACC_THRESH => Some("account:advanced"),
        EDIT_MET_PORT => Some("metered:pipeline"),
        EDIT_MET_BUDGET_DAY
        | EDIT_MET_BUDGET_MON
        | EDIT_MET_SPIKE
        | EDIT_MET_BALANCE_ALERT
        | EDIT_MET_FX_USD => Some("metered:budgets"),
        EDIT_PREFS_RETENTION | EDIT_PREFS_REFRESH_MINUTES => Some("prefs:advanced"),
        EDIT_AGENT_COOLDOWN => Some("agents:notif"),
        EDIT_AGENT_KEYWORDS => Some("agents:extended"),
        EDIT_ACC_TIER_OVERRIDE => Some("account:advanced"),
        EDIT_HOOK_ENV_KEY
        | EDIT_HOOK_SUBAGENT_MODEL
        | EDIT_HOOK_AUTO_MODE_MODEL
        | EDIT_HOOK_CLI_MODEL_OVERRIDE => Some("hookup:advanced"),
        _ => None,
    }
}

#[allow(clippy::too_many_arguments)]
pub fn render_settings_tab(
    pm: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<crate::main_window::controls::TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    edits: &mut Vec<crate::win32_sys::edit_host::EditFieldSpec>,
    state: &crate::state::ViewState,
    st: &SettingsState,
    icons: Option<&crate::render::brand_icons::BrandIconPool>,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    scroll_y: f32,
    viewport_h: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) -> f32 {
    use crate::main_window::settings::page_account::render_account_page;
    use crate::main_window::settings::page_agents::render_agents_page;
    use crate::main_window::settings::page_metered::render_metered_page;
    use crate::main_window::settings::page_prefs::render_prefs_page;

    let vp_top = start_y + crate::main_window::body_clip::SETTINGS_SUBTAB_BAR_H_DP;
    let vp_bot = start_y + viewport_h;
    let mut body_y = vp_top - scroll_y;
    let is_dark = state.effective_is_dark();
    let proxy_err = state.m3.as_ref().and_then(|m| m.proxy_error.as_deref());
    let (origin_x, form_w) = crate::main_window::sidebar_layout::responsive_column(
        origin_x,
        content_w,
        crate::main_window::sidebar_layout::SETTINGS_MAX_W_DP,
    );
    let mut banner_h = 0.0;
    if let Some((msg, is_err)) = st.status_feedback.as_ref() {
        let bh = crate::main_window::settings::components::draw_feedback_banner(
            pm, texts, origin_x, body_y, form_w, msg, *is_err, scale, palette,
        );
        body_y += bh + 8.0;
        banner_h = bh + 8.0;
    }

    let page_h = match st.active_subtab.min(3) {
        0 => render_account_page(
            pm, texts, hits, edits, st, icons, is_dark, origin_x, body_y, form_w, vp_top, vp_bot,
            scale, palette,
        ),
        1 => render_metered_page(
            pm, texts, hits, edits, st, proxy_err, icons, is_dark, origin_x, body_y, form_w,
            vp_top, vp_bot, scale, palette,
        ),
        2 => render_prefs_page(
            pm, texts, hits, edits, st, state, origin_x, body_y, form_w, vp_top, vp_bot, scale,
            palette,
        ),
        _ => render_agents_page(
            pm,
            texts,
            hits,
            edits,
            st,
            &state.agents,
            icons,
            is_dark,
            origin_x,
            body_y,
            form_w,
            vp_top,
            vp_bot,
            scale,
            palette,
        ),
    };
    crate::main_window::body_clip::SETTINGS_SUBTAB_BAR_H_DP + banner_h + page_h
}
