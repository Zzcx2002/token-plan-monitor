#![forbid(unsafe_code)]

//! Dispatches `HitAction::Settings*` clicks to `SettingsState` and `settings::apply`.

use std::path::Path;

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply::{
    apply_hookup_action, confirm_fetch_models_action, confirm_install_claude_hook,
    copy_hook_command_action, copy_proxy_token_action, delete_plan_account_action,
    remove_claude_hook_action, restore_hookup_action, save_agents_action, save_metered_action,
    save_plan_account_action, save_prefs_action, toggle_startup_action,
};
use crate::main_window::settings::page_metered::LOG_SOURCES;
use crate::main_window::settings::SettingsState;
use crate::win32_sys::dynload::Hwnd;

/// Result returned from a Settings action back to `MainWindowSurface` / `app.rs`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SettingsEffect {
    None,
    ResetScroll,
    SetTheme(String),
    RefreshNow,
    PrefsSaved {
        default_show_card: bool,
        retention_days: u32,
    },
    ExportConfig,
    FetchModelsAsync {
        gen: u64,
        base_url: String,
        api_key: String,
    },
    ProbeAgentsAsync {
        gen: u64,
    },
}

pub fn dispatch_settings_hit(
    st: &mut SettingsState,
    hit: &HitAction,
    data_dir: Option<&Path>,
    owner: Hwnd,
) -> Option<SettingsEffect> {
    let eff = match hit {
        HitAction::SelectSettingsSubtab(i) => {
            st.active_subtab = (*i).min(4);
            SettingsEffect::ResetScroll
        }
        HitAction::SettingsToggleSection(key) => {
            st.toggle_section(key);
            SettingsEffect::None
        }
        HitAction::SettingsToggleReveal(id) => {
            st.toggle_reveal(*id);
            SettingsEffect::None
        }
        HitAction::SettingsAddPlanAccount => {
            st.selected_plan_idx = st.plan_accounts.len();
            st.acc_remark.clear();
            st.acc_key.clear();
            st.acc_sk.clear();
            st.acc_base_url.clear();
            st.acc_poll_interval = "60".to_string();
            st.acc_notify_enabled = true;
            SettingsEffect::None
        }
        HitAction::SettingsSelectPlanAccount(i) => {
            if let Some(acc) = st.plan_accounts.get(*i).cloned() {
                st.selected_plan_idx = *i;
                st.sync_plan_account_fields(&acc);
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectAccountProvider(p) => {
            st.acc_provider = p.clone();
            st.acc_region = tpm_core::schema::config::default_region_for_provider(p).to_string();
            st.acc_key.clear();
            st.acc_sk.clear();
            SettingsEffect::None
        }
        HitAction::SettingsSelectAccountRegion(r) => {
            st.acc_region = r.clone();
            SettingsEffect::None
        }
        HitAction::SettingsSelectAccountScope(sc) => {
            st.acc_plan_scope = sc.clone();
            SettingsEffect::None
        }
        HitAction::SettingsTestAccountConnectivity => {
            let local = matches!(st.acc_provider.as_str(), "antigravity" | "codex");
            if !local
                && st.acc_key.trim().is_empty()
                && st.selected_plan_idx >= st.plan_accounts.len()
            {
                st.status_feedback = Some(("请先填写 API Key 再测试连通性。".to_string(), true));
            } else {
                st.status_feedback = Some((format!("正在测试 {} 连通性…", st.acc_provider), false));
                return Some(SettingsEffect::RefreshNow);
            }
            SettingsEffect::None
        }
        HitAction::SettingsSaveAccount => {
            let ok = if let Some(dir) = data_dir {
                save_plan_account_action(st, dir)
            } else {
                st.validate_account()
            };
            if ok {
                SettingsEffect::RefreshNow
            } else {
                SettingsEffect::None
            }
        }
        HitAction::SettingsDeletePlanAccount => {
            let ok = if let Some(dir) = data_dir {
                delete_plan_account_action(st, dir, owner)
            } else if st.selected_plan_idx < st.plan_accounts.len() {
                st.plan_accounts.remove(st.selected_plan_idx);
                st.selected_plan_idx = st.selected_plan_idx.saturating_sub(1);
                true
            } else {
                false
            };
            if ok {
                SettingsEffect::RefreshNow
            } else {
                SettingsEffect::None
            }
        }
        HitAction::SettingsToggleAccountNotify => {
            st.acc_notify_enabled = !st.acc_notify_enabled;
            SettingsEffect::None
        }
        HitAction::SettingsPushPlanToHookup(i) => {
            let prov = st
                .plan_accounts
                .get(*i)
                .map(|a| a.provider.clone())
                .unwrap_or_else(|| st.acc_provider.clone());
            st.apply_plan_to_hookup(&prov, None);
            SettingsEffect::ResetScroll
        }
        HitAction::SettingsRefreshBalances => SettingsEffect::RefreshNow,
        HitAction::SettingsAddMeteredAccount => {
            st.selected_metered_idx = st.metered_accounts.len();
            st.met_edit_label.clear();
            st.met_edit_base_url.clear();
            st.met_edit_key.clear();
            st.met_edit_currency = "CNY".to_string();
            st.met_allow_unauth_passthrough = false;
            st.met_balance_alert_threshold.clear();
            SettingsEffect::None
        }
        HitAction::SettingsSelectMeteredAccount(i) => {
            if let Some(acc) = st.metered_accounts.get(*i) {
                st.selected_metered_idx = *i;
                st.met_edit_label = acc.label.clone();
                st.met_edit_base_url = acc
                    .extra
                    .get("base_url")
                    .and_then(serde_json::Value::as_str)
                    .unwrap_or_default()
                    .to_string();
                st.met_edit_key.clear();
                st.met_edit_currency =
                    if acc.currency == "USD" { "USD" } else { "CNY" }.to_string();
                st.met_allow_unauth_passthrough = acc.allow_unauthenticated_passthrough;
                st.met_balance_alert_threshold =
                    acc.balance_alert_threshold.clone().unwrap_or_default();
            }
            SettingsEffect::None
        }
        HitAction::SettingsDeleteMeteredAccount => {
            let ok = if let Some(dir) = data_dir {
                crate::main_window::settings::page_metered_crud::delete_metered_account_action(
                    st, dir, owner,
                )
            } else {
                false
            };
            if ok {
                SettingsEffect::RefreshNow
            } else {
                SettingsEffect::None
            }
        }
        HitAction::SettingsToggleMeteredCurrency => {
            st.met_edit_currency = if st.met_edit_currency == "USD" {
                "CNY"
            } else {
                "USD"
            }
            .to_string();
            SettingsEffect::None
        }
        HitAction::SettingsToggleMeteredAccount(i) => {
            if let Some(acc) = st.metered_accounts.get_mut(*i) {
                acc.enabled = !acc.enabled;
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleProxy => {
            st.met_proxy_enabled = !st.met_proxy_enabled;
            SettingsEffect::None
        }
        HitAction::SettingsCopyProxyToken => {
            copy_proxy_token_action(st, owner);
            SettingsEffect::None
        }
        HitAction::SettingsToggleLogSource(id) => {
            if let Some(pos) = LOG_SOURCES.iter().position(|(s, _)| s == id) {
                if let Some(slot) = st.met_log_sources.get_mut(pos) {
                    *slot = !*slot;
                }
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleMeteredAlert => {
            st.met_alert_enabled = !st.met_alert_enabled;
            SettingsEffect::None
        }
        HitAction::SettingsToggleMeteredOrca => {
            st.met_orca_enabled = !st.met_orca_enabled;
            SettingsEffect::None
        }
        HitAction::SettingsToggleMeteredFxEnabled => {
            st.met_fx_enabled = !st.met_fx_enabled;
            SettingsEffect::None
        }
        HitAction::SettingsToggleMeteredIncludeUsage => {
            st.met_include_usage = !st.met_include_usage;
            SettingsEffect::None
        }
        HitAction::SettingsToggleMeteredRespectEnvProxy => {
            st.met_proxy_respect_env_proxy = !st.met_proxy_respect_env_proxy;
            SettingsEffect::None
        }
        HitAction::SettingsToggleMeteredUnauthPassthrough => {
            st.met_allow_unauth_passthrough = !st.met_allow_unauth_passthrough;
            SettingsEffect::None
        }
        HitAction::SettingsSaveMetered => {
            let ok = if let Some(dir) = data_dir {
                save_metered_action(st, dir)
            } else {
                st.validate_metered()
            };
            if ok {
                SettingsEffect::RefreshNow
            } else {
                SettingsEffect::None
            }
        }
        HitAction::SettingsSetTheme(pref) => SettingsEffect::SetTheme(pref.clone()),
        HitAction::SettingsToggleStartup => {
            toggle_startup_action(st);
            SettingsEffect::None
        }
        HitAction::SettingsToggleDefaultCard => {
            st.default_show_card = !st.default_show_card;
            SettingsEffect::None
        }
        HitAction::SettingsSavePrefs => {
            let ok = if let Some(dir) = data_dir {
                save_prefs_action(st, dir)
            } else {
                st.validate_prefs()
            };
            if ok {
                let retention_days = st.prefs_retention_days.trim().parse::<u32>().unwrap_or(90);
                SettingsEffect::PrefsSaved {
                    default_show_card: st.default_show_card,
                    retention_days,
                }
            } else {
                SettingsEffect::None
            }
        }
        HitAction::SettingsExportConfig => SettingsEffect::ExportConfig,
        HitAction::SettingsToggleAgentMaster => {
            st.agent_enabled = !st.agent_enabled;
            SettingsEffect::None
        }
        HitAction::SettingsToggleAgentIsland => {
            st.agent_show_island = !st.agent_show_island;
            SettingsEffect::None
        }
        HitAction::SettingsToggleAgentOnCard => {
            st.agent_show_on_card = !st.agent_show_on_card;
            SettingsEffect::None
        }
        HitAction::SettingsToggleAgentItem(id) => {
            if !st.enabled_agents.remove(id) {
                st.enabled_agents.insert(id.clone());
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleAgentNotifyComplete => {
            st.agent_notify_complete = !st.agent_notify_complete;
            SettingsEffect::None
        }
        HitAction::SettingsToggleAgentNotifySubagent => {
            st.agent_notify_subagent = !st.agent_notify_subagent;
            SettingsEffect::None
        }
        HitAction::SettingsToggleAgentNotifyApproval => {
            st.agent_notify_approval = !st.agent_notify_approval;
            SettingsEffect::None
        }
        HitAction::SettingsToggleAgentIdleIsland => {
            st.agent_island_show_idle = !st.agent_island_show_idle;
            SettingsEffect::None
        }
        HitAction::SettingsToggleAgentOrca => {
            st.agent_monitor_orca = !st.agent_monitor_orca;
            SettingsEffect::None
        }
        HitAction::SettingsInstallClaudeHook => {
            confirm_install_claude_hook(st, owner);
            SettingsEffect::None
        }
        HitAction::SettingsRemoveClaudeHook => {
            remove_claude_hook_action(st);
            SettingsEffect::None
        }
        HitAction::SettingsCopyAntigravityHook => {
            copy_hook_command_action(st, owner, "antigravity");
            SettingsEffect::None
        }
        HitAction::SettingsCopyGenericHook => {
            copy_hook_command_action(st, owner, "codex");
            SettingsEffect::None
        }
        HitAction::SettingsProbeAgentsNow => {
            st.probe_gen = st.probe_gen.saturating_add(1);
            st.probe_in_flight = true;
            SettingsEffect::ProbeAgentsAsync { gen: st.probe_gen }
        }
        HitAction::SettingsSaveAgents => {
            let ok = if let Some(dir) = data_dir {
                save_agents_action(st, dir)
            } else {
                st.validate_agents()
            };
            if ok {
                SettingsEffect::RefreshNow
            } else {
                SettingsEffect::None
            }
        }
        HitAction::SettingsSelectHookupCli(cli) => {
            st.hookup_cli = cli.clone();
            st.hookup_status_badge =
                crate::main_window::settings::hookup_probe::probe_cli_hookup_badge(cli);
            st.hookup_feedback = None;
            let caps = crate::main_window::settings::page_hookup::cli_capabilities(cli);
            if !caps.api_modes.is_empty() && !caps.api_modes.contains(&st.hookup_api_mode.as_str())
            {
                st.hookup_api_mode = caps.api_modes[0].to_string();
            }
            if !caps.auth_styles.is_empty()
                && !caps.auth_styles.contains(&st.hookup_auth_style.as_str())
            {
                st.hookup_auth_style = caps.auth_styles[0].to_string();
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupProvider(p) => {
            st.hookup_provider = p.clone();
            st.hookup_reuse_mimo_key = false;
            st.hookup_region_override.clear();
            st.hookup_base_url =
                crate::main_window::settings::default_endpoint_for_provider(p).to_string();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupSource(s) => {
            st.hookup_source_kind = s.clone();
            if s == "proxy" {
                let port = st.met_proxy_port.trim();
                let default_port = tpm_core::schema::metered::DEFAULT_PROXY_PORT.to_string();
                let p = if port.is_empty() { &default_port } else { port };
                st.hookup_base_url = format!("http://127.0.0.1:{p}");
                st.hookup_reuse_mimo_key = false;
                st.hookup_feedback =
                    Some((format!("已填入本地代理地址：{}", st.hookup_base_url), false));
            } else if s == "plan" {
                if let Some(acc) = st.plan_accounts.first().cloned() {
                    st.apply_plan_to_hookup(&acc.provider, Some(&st.hookup_cli.clone()));
                }
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupPlanAccount(i) => {
            if let Some(acc) = st.plan_accounts.get(*i).cloned() {
                st.apply_plan_to_hookup(&acc.provider, Some(&st.hookup_cli.clone()));
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupOpenclawAgent(id) => {
            st.hookup_openclaw_agent_id = id.clone();
            SettingsEffect::None
        }
        HitAction::SettingsOpenHookupConfigDir => {
            match crate::main_window::settings::hookup_probe::open_cli_config_dir(&st.hookup_cli) {
                Ok(dir) => {
                    st.hookup_feedback = Some((format!("已打开配置目录：{}", dir.display()), false))
                }
                Err(e) => st.hookup_feedback = Some((e, true)),
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleMimoReuse => {
            st.hookup_reuse_mimo_key = !st.hookup_reuse_mimo_key;
            if st
                .validation_error
                .as_ref()
                .is_some_and(|e| e.field_id == crate::main_window::settings::EDIT_HOOK_KEY)
            {
                st.validation_error = None;
            }
            SettingsEffect::None
        }
        HitAction::SettingsFetchHookupModels => {
            let api_key = match crate::main_window::settings::apply_hookup::load_mimo_hookup_key(st)
            {
                Ok(k) => k,
                Err(msg) => {
                    st.hookup_feedback = Some((msg, true));
                    return Some(SettingsEffect::None);
                }
            };
            if confirm_fetch_models_action(st, owner) {
                st.hookup_models_gen = st.hookup_models_gen.saturating_add(1);
                SettingsEffect::FetchModelsAsync {
                    gen: st.hookup_models_gen,
                    base_url: st.hookup_base_url.clone(),
                    api_key,
                }
            } else {
                SettingsEffect::None
            }
        }
        HitAction::SettingsApplyHookup => {
            if let Some(dir) = data_dir {
                apply_hookup_action(st, dir, owner);
            } else {
                let _ = st.validate_hookup_key();
            }
            SettingsEffect::None
        }
        HitAction::SettingsRestoreHookup => {
            if let Some(dir) = data_dir {
                restore_hookup_action(st, dir, owner);
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupApiMode(m) => {
            st.hookup_api_mode = m.clone();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupAuthStyle(a) => {
            st.hookup_auth_style = a.clone();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupEffort(e) => {
            st.hookup_reasoning_effort = e.clone();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupRegion(r) => {
            st.hookup_region_override = r.clone();
            st.hookup_base_url =
                crate::main_window::settings::page_hookup_adv::effective_hookup_base_url(
                    &st.hookup_provider,
                    r,
                    &st.hookup_base_url,
                );
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupModel(m) => {
            st.hookup_model = m.clone();
            SettingsEffect::None
        }
        _ => return None,
    };
    Some(eff)
}

#[cfg(test)]
mod tests {
    use std::collections::HashMap;

    use crate::main_window::settings::page_hookup::cli_capabilities;
    use crate::main_window::settings::{AgentProbeEntry, SettingsState, EDIT_ACC_INTERVAL};

    #[test]
    fn validation_breakthrough_expands_collapsed_section_and_sets_focus() {
        let mut st = SettingsState::default();
        assert!(!st.is_expanded("account:advanced"));
        st.acc_poll_interval = "5".to_string();
        assert!(!st.validate_account());
        assert!(st.is_expanded("account:advanced"));
        assert_eq!(st.pending_focus_field, Some(EDIT_ACC_INTERVAL));
        assert!(st.field_error(EDIT_ACC_INTERVAL).is_some());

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

    #[test]
    fn capability_matrix_matches_frozen_spec() {
        let claude = cli_capabilities("claude");
        assert!(!claude.has_restore, "Claude must omit Restore Default");
        assert!(!claude.has_reasoning_effort);

        let codex = cli_capabilities("codex");
        assert!(codex.has_restore && codex.has_reasoning_effort);
        assert_eq!(codex.restore_btn, "恢复 OpenAI 默认");

        let hermes = cli_capabilities("hermes");
        assert!(hermes.has_restore && hermes.has_reasoning_effort);
        assert_eq!(hermes.api_modes.len(), 3);
        assert_eq!(hermes.auth_styles, &["api_key", "env_key"]);

        let openclaw = cli_capabilities("openclaw");
        assert!(openclaw.has_restore && !openclaw.has_reasoning_effort);
        assert_eq!(openclaw.api_modes.len(), 3);
    }
}
