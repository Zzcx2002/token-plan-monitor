#![forbid(unsafe_code)]

//! Dispatches `HitAction::Settings*` clicks to `SettingsState` and `settings::apply`.

use std::path::Path;

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply::{
    apply_hookup_action, confirm_fetch_models_action, confirm_install_claude_hook,
    copy_hook_command_action, copy_proxy_token_action, restore_hookup_action, save_agents_action,
    save_metered_action, save_plan_account_action, toggle_startup_action,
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
    ExportConfig,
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
            SettingsEffect::None
        }
        HitAction::SettingsSelectPlanAccount(i) => {
            if let Some(acc) = st.plan_accounts.get(*i) {
                st.selected_plan_idx = *i;
                st.acc_provider = acc.provider.clone();
                st.acc_remark = acc.label.clone();
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectAccountProvider(p) => {
            st.acc_provider = p.clone();
            SettingsEffect::None
        }
        HitAction::SettingsSaveAccount => {
            if let Some(dir) = data_dir {
                save_plan_account_action(st, dir);
            } else {
                let _ = st.validate_account();
            }
            SettingsEffect::RefreshNow
        }
        HitAction::SettingsDeletePlanAccount => {
            if st.selected_plan_idx < st.plan_accounts.len() {
                st.plan_accounts.remove(st.selected_plan_idx);
                st.selected_plan_idx = st.selected_plan_idx.saturating_sub(1);
            }
            SettingsEffect::None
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
            copy_proxy_token_action(owner);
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
        HitAction::SettingsSaveMetered => {
            if let Some(dir) = data_dir {
                save_metered_action(st, dir);
            } else {
                let _ = st.validate_metered();
            }
            SettingsEffect::RefreshNow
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
        HitAction::SettingsSavePrefs => SettingsEffect::None,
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
            st.claude_hook_installed = false;
            SettingsEffect::None
        }
        HitAction::SettingsCopyAntigravityHook => {
            copy_hook_command_action(owner, "antigravity");
            SettingsEffect::None
        }
        HitAction::SettingsCopyGenericHook => {
            copy_hook_command_action(owner, "codex");
            SettingsEffect::None
        }
        HitAction::SettingsProbeAgentsNow => {
            st.probe_gen = st.probe_gen.saturating_add(1);
            st.probe_in_flight = true;
            SettingsEffect::RefreshNow
        }
        HitAction::SettingsSaveAgents => {
            if let Some(dir) = data_dir {
                save_agents_action(st, dir);
            } else {
                let _ = st.validate_agents();
            }
            SettingsEffect::RefreshNow
        }
        HitAction::SettingsSelectHookupCli(cli) => {
            st.hookup_cli = cli.clone();
            st.hookup_feedback = None;
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupProvider(p) => {
            st.hookup_provider = p.clone();
            st.hookup_base_url =
                crate::main_window::settings::default_endpoint_for_provider(p).to_string();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupSource(s) => {
            st.hookup_source_kind = s.clone();
            SettingsEffect::None
        }
        HitAction::SettingsToggleMimoReuse => {
            st.hookup_reuse_mimo_key = !st.hookup_reuse_mimo_key;
            SettingsEffect::None
        }
        HitAction::SettingsFetchHookupModels => {
            confirm_fetch_models_action(st, owner);
            SettingsEffect::None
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
        _ => return None,
    };
    Some(eff)
}

#[cfg(test)]
mod tests {
    use crate::main_window::settings::page_hookup::cli_capabilities;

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
