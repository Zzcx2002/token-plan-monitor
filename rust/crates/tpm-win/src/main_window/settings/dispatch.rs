#![forbid(unsafe_code)]

//! Dispatches `HitAction::Settings*` clicks to `SettingsState` and `settings::apply`.

use std::path::Path;

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply::{
    confirm_install_claude_hook, copy_hook_command_action, copy_proxy_token_action,
    delete_plan_account_action, persist_default_show_card, remove_claude_hook_action,
    save_agents_action, save_metered_action, save_plan_account_action, save_prefs_action,
    toggle_startup_action,
};
use crate::main_window::settings::dispatch_hookup::{
    dispatch_hookup_hit, handle_test_connectivity,
};
use crate::main_window::settings::page_metered::LOG_SOURCES;
use crate::main_window::settings::{
    SettingsState, EDIT_ACC_KEY, EDIT_ACC_SK, EDIT_HOOK_KEY, EDIT_MET_KEY,
};
use crate::win32_sys::dynload::Hwnd;

/// Result returned from a Settings action back to `MainWindowSurface` / `app.rs`.
#[derive(Clone)]
pub enum SettingsEffect {
    None,
    ResetScroll,
    OpenHookup,
    SetTheme(String),
    RefreshNow,
    PrefsSaved {
        default_show_card: bool,
        retention_days: u32,
    },
    ExportConfig,
    FetchModelsAsync {
        gen: u64,
        req: Box<tpm_core::hookup::catalog::CatalogFetchRequest>,
    },
    ProbeHookupAuthAsync {
        gen: u64,
        req: Box<tpm_core::hookup::probe_auth::HookupProbeAuthRequest>,
    },
    ProbeAgentsAsync {
        gen: u64,
    },
    CheckAgentUpdatesAsync {
        gen: u64,
        installed_versions: std::collections::HashMap<String, String>,
        force_refresh: bool,
    },
}

impl std::fmt::Debug for SettingsEffect {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::None => f.write_str("None"),
            Self::ResetScroll => f.write_str("ResetScroll"),
            Self::OpenHookup => f.write_str("OpenHookup"),
            Self::SetTheme(t) => f.debug_tuple("SetTheme").field(t).finish(),
            Self::RefreshNow => f.write_str("RefreshNow"),
            Self::PrefsSaved {
                default_show_card,
                retention_days,
            } => f
                .debug_struct("PrefsSaved")
                .field("default_show_card", default_show_card)
                .field("retention_days", retention_days)
                .finish(),
            Self::ExportConfig => f.write_str("ExportConfig"),
            Self::FetchModelsAsync { gen, req } => f
                .debug_struct("FetchModelsAsync")
                .field("gen", gen)
                .field("req", req)
                .finish(),
            Self::ProbeHookupAuthAsync { gen, req } => f
                .debug_struct("ProbeHookupAuthAsync")
                .field("gen", gen)
                .field("req", req)
                .finish(),
            Self::ProbeAgentsAsync { gen } => f
                .debug_struct("ProbeAgentsAsync")
                .field("gen", gen)
                .finish(),
            Self::CheckAgentUpdatesAsync {
                gen, force_refresh, ..
            } => f
                .debug_struct("CheckAgentUpdatesAsync")
                .field("gen", gen)
                .field("force_refresh", force_refresh)
                .finish(),
        }
    }
}

impl PartialEq for SettingsEffect {
    fn eq(&self, other: &Self) -> bool {
        match (self, other) {
            (Self::None, Self::None)
            | (Self::ResetScroll, Self::ResetScroll)
            | (Self::OpenHookup, Self::OpenHookup)
            | (Self::RefreshNow, Self::RefreshNow)
            | (Self::ExportConfig, Self::ExportConfig) => true,
            (Self::SetTheme(a), Self::SetTheme(b)) => a == b,
            (
                Self::PrefsSaved {
                    default_show_card: d1,
                    retention_days: r1,
                },
                Self::PrefsSaved {
                    default_show_card: d2,
                    retention_days: r2,
                },
            ) => d1 == d2 && r1 == r2,
            (
                Self::FetchModelsAsync { gen: g1, req: r1 },
                Self::FetchModelsAsync { gen: g2, req: r2 },
            ) => {
                g1 == g2
                    && r1.provider == r2.provider
                    && r1.cli_id == r2.cli_id
                    && r1.api_mode == r2.api_mode
                    && r1.source_kind == r2.source_kind
                    && r1.base_url == r2.base_url
                    && r1.region == r2.region
                    && r1.plan_scope == r2.plan_scope
                    && r1.plan_account_id == r2.plan_account_id
                    && r1.running_proxy_port == r2.running_proxy_port
                    && r1.allow_unofficial_manual == r2.allow_unofficial_manual
            }
            (Self::ProbeAgentsAsync { gen: g1 }, Self::ProbeAgentsAsync { gen: g2 }) => g1 == g2,
            (
                Self::ProbeHookupAuthAsync { gen: g1, req: r1 },
                Self::ProbeHookupAuthAsync { gen: g2, req: r2 },
            ) => g1 == g2 && r1.provider == r2.provider && r1.base_url == r2.base_url,
            (
                Self::CheckAgentUpdatesAsync {
                    gen: g1,
                    force_refresh: f1,
                    ..
                },
                Self::CheckAgentUpdatesAsync {
                    gen: g2,
                    force_refresh: f2,
                    ..
                },
            ) => g1 == g2 && f1 == f2,
            _ => false,
        }
    }
}

impl Eq for SettingsEffect {}

/// Current boolean value for any Settings `ToggleSwitch` action (used to animate Motion `#8`).
pub fn settings_toggle_state(st: &SettingsState, hit: &HitAction) -> Option<bool> {
    Some(match hit {
        HitAction::SettingsToggleAccountNotify => st.acc_notify_enabled,
        HitAction::SettingsToggleProxy => st.met_proxy_enabled,
        HitAction::SettingsToggleMeteredIncludeUsage => st.met_include_usage,
        HitAction::SettingsToggleMeteredUnauthPassthrough => st.met_allow_unauth_passthrough,
        HitAction::SettingsToggleMeteredFxEnabled => st.met_fx_enabled,
        HitAction::SettingsToggleMeteredAlert => st.met_alert_enabled,
        HitAction::SettingsToggleStartup => st.launch_at_startup,
        HitAction::SettingsToggleDefaultCard => st.default_show_card,
        HitAction::SettingsToggleAgentMaster => st.agent_enabled,
        HitAction::SettingsToggleAgentIsland => st.agent_show_island,
        HitAction::SettingsToggleAgentOnCard => st.agent_show_on_card,
        HitAction::SettingsToggleAgentIdleIsland => st.agent_island_show_idle,
        HitAction::SettingsToggleAgentNotifyComplete => st.agent_notify_complete,
        HitAction::SettingsToggleAgentNotifySubagent => st.agent_notify_subagent,
        HitAction::SettingsToggleAgentNotifyApproval => st.agent_notify_approval,
        HitAction::SettingsToggleAgentOrca => st.agent_monitor_orca,
        _ => return None,
    })
}

#[inline(never)]
pub fn dispatch_settings_hit(
    st: &mut SettingsState,
    hit: &HitAction,
    data_dir: Option<&Path>,
    owner: Hwnd,
) -> Option<SettingsEffect> {
    let eff = match hit {
        HitAction::SelectSettingsSubtab(i) => {
            let next = (*i).min(3);
            if next != st.active_subtab {
                st.invalidate_connectivity_test(true);
                st.revealed_fields.clear();
                st.vault_status.cancel_clear();
            }
            st.active_subtab = next;
            SettingsEffect::ResetScroll
        }
        HitAction::SettingsToggleSection(key) => {
            st.toggle_section(key);
            SettingsEffect::None
        }
        HitAction::SettingsToggleReveal(id) => {
            let non_empty = match *id {
                EDIT_ACC_KEY => !st.acc_key.is_empty(),
                EDIT_ACC_SK => !st.acc_sk.is_empty(),
                EDIT_MET_KEY => !st.met_edit_key.is_empty(),
                EDIT_HOOK_KEY => !st.hookup_api_key.is_empty(),
                _ => true,
            };
            if non_empty {
                st.toggle_reveal(*id);
            }
            SettingsEffect::None
        }
        HitAction::SettingsArmClearSecret(kind) => {
            let target = match *kind {
                0 => st.plan_accounts.get(st.selected_plan_idx).map(|a| {
                    crate::main_window::settings::vault_status::ClearSecretTarget::PlanAccount {
                        provider: a.provider.clone(),
                        account_id: a.account_id.clone(),
                    }
                }),
                1 => st.metered_accounts.get(st.selected_metered_idx).map(|a| {
                    crate::main_window::settings::vault_status::ClearSecretTarget::MeteredAccount {
                        account_id: a.account_id.clone(),
                    }
                }),
                2 => crate::main_window::settings::vault_status::current_hookup_clear_target(st),
                _ => None,
            };
            if let Some(t) = target {
                st.vault_status.arm_clear(t);
            }
            SettingsEffect::None
        }
        HitAction::SettingsCancelClearSecret => {
            st.vault_status.cancel_clear();
            SettingsEffect::None
        }
        HitAction::SettingsConfirmClearSecret => {
            let _ = st.confirm_clear_secret_prod();
            SettingsEffect::None
        }
        HitAction::SettingsAddPlanAccount => {
            st.invalidate_connectivity_test(true);
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            st.selected_plan_idx = st.plan_accounts.len();
            st.acc_remark.clear();
            st.acc_key.clear();
            st.acc_sk.clear();
            st.acc_base_url.clear();
            st.acc_poll_interval = "60".to_string();
            st.acc_notify_enabled = true;
            st.refresh_plan_vault_status_prod();
            SettingsEffect::None
        }
        HitAction::SettingsSelectPlanAccount(i) => {
            if let Some(acc) = st.plan_accounts.get(*i).cloned() {
                st.invalidate_connectivity_test(true);
                st.revealed_fields.clear();
                st.vault_status.cancel_clear();
                st.selected_plan_idx = *i;
                st.sync_plan_account_fields(&acc);
                st.refresh_plan_vault_status_prod();
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectAccountProvider(p) => {
            st.invalidate_connectivity_test(true);
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            st.acc_provider = p.clone();
            st.acc_region = tpm_core::schema::config::default_region_for_provider(p).to_string();
            st.acc_plan_scope = "all".to_string();
            st.acc_key.clear();
            st.acc_sk.clear();
            st.refresh_plan_vault_status_prod();
            SettingsEffect::None
        }
        HitAction::SettingsSelectAccountRegion(r) => {
            st.invalidate_connectivity_test(false);
            st.acc_region = r.clone();
            SettingsEffect::None
        }
        HitAction::SettingsSelectAccountScope(sc) => {
            st.invalidate_connectivity_test(false);
            st.acc_plan_scope = sc.clone();
            SettingsEffect::None
        }
        HitAction::SettingsTestAccountConnectivity => {
            handle_test_connectivity(st, owner);
            SettingsEffect::None
        }
        HitAction::SettingsSaveAccount => {
            let ok = if let Some(dir) = data_dir {
                save_plan_account_action(st, dir)
            } else {
                let valid = st.validate_account_for_save();
                if valid {
                    st.revealed_fields.clear();
                    st.vault_status.cancel_clear();
                }
                valid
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
                let removed = st.plan_accounts.remove(st.selected_plan_idx);
                if st.hookup_plan_account_id.as_deref() == Some(removed.account_id.as_str()) {
                    st.hookup_plan_account_id = None;
                }
                st.selected_plan_idx = st.selected_plan_idx.saturating_sub(1);
                st.sync_selected_plan_or_reset();
                st.invalidate_connectivity_test(false);
                st.hookup_batch.clear_journal_and_banner();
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
            if let Some(acc) = st.plan_accounts.get(*i).cloned() {
                st.apply_plan_account_to_hookup(&acc, None, data_dir);
            } else {
                let prov = st.acc_provider.clone();
                st.apply_plan_to_hookup(&prov, None, data_dir);
            }
            SettingsEffect::OpenHookup
        }
        HitAction::SettingsRefreshBalances => SettingsEffect::RefreshNow,
        HitAction::SettingsAddMeteredAccount => {
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            st.selected_metered_idx = st.metered_accounts.len();
            st.reset_metered_account_fields();
            st.refresh_metered_vault_status_prod();
            SettingsEffect::None
        }
        HitAction::SettingsSelectMeteredAccount(i) => {
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            if let Some(acc) = st.metered_accounts.get(*i).cloned() {
                st.selected_metered_idx = *i;
                st.sync_metered_account_fields(&acc);
            } else {
                st.reset_metered_account_fields();
            }
            st.refresh_metered_vault_status_prod();
            SettingsEffect::None
        }
        HitAction::SettingsDeleteMeteredAccount => {
            let ok = if let Some(dir) = data_dir {
                let del =
                    crate::main_window::settings::page_metered_crud::delete_metered_account_action(
                        st, dir, owner,
                    );
                if del {
                    st.revealed_fields.clear();
                    st.vault_status.cancel_clear();
                    st.refresh_metered_vault_status_prod();
                }
                del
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
            let next = !st.default_show_card;
            if let Some(dir) = data_dir {
                if let Err(e) = persist_default_show_card(dir, next) {
                    st.status_feedback = Some((e, true));
                    return Some(SettingsEffect::None);
                }
            }
            st.default_show_card = next;
            let retention_days = st.prefs_retention_days.trim().parse::<u32>().unwrap_or(90);
            SettingsEffect::PrefsSaved {
                default_show_card: next,
                retention_days,
            }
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
            confirm_install_claude_hook(st, data_dir, owner);
            SettingsEffect::None
        }
        HitAction::SettingsRemoveClaudeHook => {
            remove_claude_hook_action(st, data_dir, owner);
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
        HitAction::SettingsCheckAgentUpdates => {
            st.agents_r12b.update_check_gen = st.agents_r12b.update_check_gen.saturating_add(1);
            st.agents_r12b.update_check_in_flight = true;
            let installed_versions = st.agents_r12b.installed_versions_map();
            SettingsEffect::CheckAgentUpdatesAsync {
                gen: st.agents_r12b.update_check_gen,
                installed_versions,
                force_refresh: false,
            }
        }
        HitAction::SettingsAgentUpdateAction(agent_id) => {
            let _ = crate::main_window::settings::agents_r12b_state::handle_agent_update_action(
                st, agent_id, owner,
            );
            SettingsEffect::None
        }
        HitAction::SettingsOnboardInstallHooks => {
            let _ = crate::main_window::settings::agents_r12b_state::confirm_and_install_l1_hooks(
                st, data_dir, owner,
            );
            SettingsEffect::None
        }
        HitAction::SettingsBringDetectedToHookup => {
            if crate::main_window::settings::agents_r12b_state::bring_detected_clis_to_hookup(
                st, None,
            ) {
                SettingsEffect::OpenHookup
            } else {
                SettingsEffect::None
            }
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
        _ => return dispatch_hookup_hit(st, hit, data_dir, owner),
    };
    Some(eff)
}

#[cfg(test)]
#[path = "dispatch_tests.rs"]
mod tests;
