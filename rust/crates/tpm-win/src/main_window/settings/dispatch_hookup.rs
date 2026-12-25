#![forbid(unsafe_code)]

//! Hookup sub-tab dispatch & connectivity test preflight extracted from `settings/dispatch.rs`.

use std::path::Path;

use tpm_core::vault::slots::guard_mimo_plan_key;

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply::{
    apply_hookup_action, confirm_fetch_models_action, restore_hookup_action,
};
use crate::main_window::settings::connectivity::{
    spawn_connectivity_test_async, ConnectivityProbeRequest,
};
use crate::main_window::settings::dispatch::SettingsEffect;
use crate::main_window::settings::hookup_probe::{
    hookup_eligible_plan_accounts, is_hookup_eligible_provider,
};
use crate::main_window::settings::security::{normalize_plan_scope, validate_plan_base_url};
use crate::main_window::settings::{
    friendly_provider_label, SettingsState, EDIT_ACC_BASE_URL, EDIT_ACC_KEY, EDIT_ACC_SK,
    EDIT_HOOK_KEY,
};
use crate::win32_sys::dynload::Hwnd;

/// Pre-flight validation and single-shot async dispatch for `"测试连通性"` (`P0-7`/`B-07`/`B-08`).
pub(super) fn handle_test_connectivity(st: &mut SettingsState, owner: Hwnd) {
    if let Err(msg) = validate_plan_base_url(&st.acc_provider, &st.acc_base_url) {
        st.raise_validation_error(EDIT_ACC_BASE_URL, msg);
        return;
    }
    let scope = match normalize_plan_scope(&st.acc_provider, &st.acc_plan_scope) {
        Ok(s) => s,
        Err(msg) => {
            st.status_feedback = Some((msg, true));
            return;
        }
    };
    let saved_account_id = st
        .plan_accounts
        .get(st.selected_plan_idx)
        .filter(|a| a.provider == st.acc_provider)
        .map(|a| a.account_id.clone());
    let ak_empty = st.acc_key.trim().is_empty();
    let sk_empty = st.acc_sk.trim().is_empty();
    match st.acc_provider.as_str() {
        "volcengine" | "bailian" => {
            if ak_empty && !sk_empty {
                st.raise_validation_error(
                    EDIT_ACC_KEY,
                    "填写 Secret Access Key 时必须同时填写 Access Key ID",
                );
                return;
            }
            if !ak_empty && sk_empty {
                st.raise_validation_error(
                    EDIT_ACC_SK,
                    "填写 Access Key ID 时必须同时填写 Secret Access Key",
                );
                return;
            }
            if ak_empty && saved_account_id.is_none() {
                st.status_feedback = Some((
                    "请先填写 Access Key ID 和 Secret Access Key 再测试连通性。".to_string(),
                    true,
                ));
                return;
            }
        }
        "xiaomi_mimo" => {
            if !ak_empty {
                if let Err(e) = guard_mimo_plan_key(&st.acc_key) {
                    st.raise_validation_error(EDIT_ACC_KEY, e.to_string());
                    return;
                }
            } else if saved_account_id.is_none() {
                st.status_feedback = Some(("请先填写 API Key 再测试连通性。".to_string(), true));
                return;
            }
        }
        "antigravity" | "codex" => {}
        _ => {
            st.status_feedback = Some(("暂不支持测试该服务商连通性。".to_string(), true));
            return;
        }
    }
    st.acc_connectivity_gen = st.acc_connectivity_gen.saturating_add(1);
    let label = friendly_provider_label(&st.acc_provider);
    st.status_feedback = Some((format!("正在测试 {label} 连通性…"), false));
    let req = ConnectivityProbeRequest {
        provider: st.acc_provider.clone(),
        region: st.acc_region.clone(),
        plan_scope: scope.to_string(),
        base_url: st.acc_base_url.trim().to_string(),
        saved_account_id,
        draft_ak: st.acc_key.trim().to_string(),
        draft_sk: st.acc_sk.trim().to_string(),
    };
    spawn_connectivity_test_async(st.acc_connectivity_gen, req, owner as usize);
}

/// Dispatch all Settings Page 5 (`Agent 接入`) hit actions, bumping `hookup_models_gen` on changes.
pub(super) fn dispatch_hookup_hit(
    st: &mut SettingsState,
    hit: &HitAction,
    data_dir: Option<&Path>,
    owner: Hwnd,
) -> Option<SettingsEffect> {
    let eff = match hit {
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
            st.bump_hookup_models_gen();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupProvider(p) => {
            st.hookup_provider = p.clone();
            st.hookup_reuse_mimo_key = false;
            st.hookup_region_override.clear();
            st.hookup_base_url =
                crate::main_window::settings::default_endpoint_for_provider(p).to_string();
            if st.hookup_source_kind == "plan" {
                let matched = {
                    let eligible = hookup_eligible_plan_accounts(st);
                    eligible
                        .iter()
                        .find(|(_, a)| a.provider == *p && a.enabled)
                        .or_else(|| eligible.iter().find(|(_, a)| a.provider == *p))
                        .map(|(_, a)| a.account_id.clone())
                };
                st.hookup_plan_account_id = matched;
            } else {
                st.hookup_plan_account_id = None;
            }
            st.bump_hookup_models_gen();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupSource(s) => {
            st.hookup_source_kind = s.clone();
            if s == "proxy" {
                let port = st.met_proxy_port.trim();
                let default_port = tpm_core::schema::metered::DEFAULT_PROXY_PORT.to_string();
                let p = if port.is_empty() { &default_port } else { port };
                st.hookup_plan_account_id = None;
                st.hookup_base_url = format!("http://127.0.0.1:{p}");
                st.hookup_reuse_mimo_key = false;
                st.bump_hookup_models_gen();
                st.hookup_feedback =
                    Some((format!("已填入本地代理地址：{}", st.hookup_base_url), false));
            } else if s == "plan" {
                let target = {
                    let eligible = hookup_eligible_plan_accounts(st);
                    st.hookup_plan_account_id
                        .as_deref()
                        .and_then(|id| eligible.iter().find(|(_, a)| a.account_id == id))
                        .or_else(|| {
                            eligible
                                .iter()
                                .find(|(idx, _)| *idx == st.selected_plan_idx)
                        })
                        .or_else(|| eligible.first())
                        .map(|(_, acc)| (*acc).clone())
                };
                if let Some(acc) = target {
                    let cli = st.hookup_cli.clone();
                    st.apply_plan_account_to_hookup(&acc, Some(&cli));
                } else {
                    st.hookup_plan_account_id = None;
                    st.bump_hookup_models_gen();
                }
            } else {
                st.hookup_plan_account_id = None;
                st.bump_hookup_models_gen();
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupPlanAccount(i) => {
            if let Some(acc) = st
                .plan_accounts
                .get(*i)
                .filter(|a| is_hookup_eligible_provider(&a.provider))
                .cloned()
            {
                let cli = st.hookup_cli.clone();
                st.apply_plan_account_to_hookup(&acc, Some(&cli));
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
                .is_some_and(|e| e.field_id == EDIT_HOOK_KEY)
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
            st.bump_hookup_models_gen();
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
            st.bump_hookup_models_gen();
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
