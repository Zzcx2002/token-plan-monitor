#![forbid(unsafe_code)]

//! Single-target apply & restore adapters for the 4 R10B-1 verified CLIs
//! (`kimi_code`, `zcode`, `minimax_code`, `qwen_code`), enforcing `D-49`.

use std::path::Path;

use tpm_core::hookup::kimi_cli::{
    apply_kimi_config, kimi_provider_id, restore_kimi_default, KimiApplyRequest,
};
use tpm_core::hookup::minimax_cli::{
    apply_minimax_config, minimax_provider_id, restore_minimax_default, MiniMaxApplyRequest,
};
use tpm_core::hookup::qwen_cli::{
    apply_qwen_config, qwen_provider_id, restore_qwen_default, QwenApplyRequest,
};
use tpm_core::hookup::zcode_cli::{
    apply_zcode_config_with_probe, restore_zcode_default_with_probe, zcode_provider_id,
    ZCodeApplyRequest,
};
use tpm_core::hookup::zcode_probe::{probe_zcode_running, ZCodeProbeResult};

use crate::main_window::settings::apply_hookup::auth_style_for;
use crate::main_window::settings::friendly_provider_label;
use crate::main_window::settings::page_hookup_confirm::{
    HookupApplyConfirmState, HookupRestoreConfirmState,
};

fn zcode_probe_for_ui(
    path: &Path,
    ui_running: bool,
) -> tpm_core::error::CoreResult<ZCodeProbeResult> {
    if ui_running {
        return Ok(ZCodeProbeResult {
            running: true,
            matched_pids: Vec::new(),
            matched_labels: Vec::new(),
            lock_dir_present: false,
        });
    }
    if cfg!(test)
        || cfg!(feature = "ui-snapshot")
        || crate::win32_sys::window::no_activate_test_mode()
    {
        return Ok(ZCodeProbeResult {
            running: false,
            matched_pids: Vec::new(),
            matched_labels: Vec::new(),
            lock_dir_present: false,
        });
    }
    probe_zcode_running(Some(path))
}

#[inline(never)]
pub(super) fn run_ext_cli_apply(
    data_dir: &Path,
    ts: f64,
    c: &HookupApplyConfirmState,
    effective_key: &str,
    zcode_ui_running: bool,
) -> Result<(), String> {
    let expected = Some(c.expected_digest.as_str());
    let verified = c.base_url_verified || c.unofficial_domain_checked;
    let pname = friendly_provider_label(&c.eff_provider);
    match c.cli_target {
        "kimi_code" => {
            let req = KimiApplyRequest {
                provider: c.eff_provider.clone(),
                provider_id: kimi_provider_id(&c.eff_provider).to_string(),
                provider_name: pname,
                base_url: c.canonical_base_url.clone(),
                model: c.new_model.clone(),
                api_mode: c.eff_api_mode.clone(),
                auth_style: auth_style_for(&c.eff_auth_style, "api_key"),
                api_key: effective_key.to_string(),
                env_key: c.eff_env_key.clone(),
                max_context_size: None,
                base_url_verified: verified,
            };
            apply_kimi_config(data_dir, &c.resolved_path, &req, ts, expected)
                .map(|_| ())
                .map_err(|e| e.to_user_zh())
        }
        "zcode" => {
            let req = ZCodeApplyRequest {
                provider: c.eff_provider.clone(),
                provider_id: zcode_provider_id(&c.eff_provider).to_string(),
                provider_name: pname,
                base_url: c.canonical_base_url.clone(),
                model: c.new_model.clone(),
                api_mode: c.eff_api_mode.clone(),
                auth_style: "api_key".to_string(),
                api_key: effective_key.to_string(),
                base_url_verified: verified,
            };
            apply_zcode_config_with_probe(data_dir, &c.resolved_path, &req, ts, expected, || {
                zcode_probe_for_ui(&c.resolved_path, zcode_ui_running)
            })
            .map(|_| ())
            .map_err(|e| e.to_user_zh())
        }
        "minimax_code" => {
            let req = MiniMaxApplyRequest {
                provider: c.eff_provider.clone(),
                provider_id: minimax_provider_id(&c.eff_provider).to_string(),
                provider_name: pname,
                base_url: c.canonical_base_url.clone(),
                model: c.new_model.clone(),
                api_mode: c.eff_api_mode.clone(),
                auth_style: "api_key".to_string(),
                api_key: effective_key.to_string(),
                base_url_verified: verified,
            };
            apply_minimax_config(data_dir, &c.resolved_path, &req, ts, expected)
                .map(|_| ())
                .map_err(|e| e.to_user_zh())
        }
        "qwen_code" => {
            let req = QwenApplyRequest {
                provider: c.eff_provider.clone(),
                provider_id: qwen_provider_id(&c.eff_provider).to_string(),
                provider_name: pname,
                base_url: c.canonical_base_url.clone(),
                model: c.new_model.clone(),
                api_mode: c.eff_api_mode.clone(),
                auth_style: auth_style_for(&c.eff_auth_style, "api_key"),
                api_key: effective_key.to_string(),
                env_key: c.eff_env_key.clone(),
                base_url_verified: verified,
            };
            apply_qwen_config(data_dir, &c.resolved_path, &req, ts, expected)
                .map(|_| ())
                .map_err(|e| e.to_user_zh())
        }
        other => Err(format!("未知的接入目标：{other}")),
    }
}

#[inline(never)]
pub(super) fn run_ext_cli_restore(
    data_dir: &Path,
    ts: f64,
    r: &HookupRestoreConfirmState,
    zcode_ui_running: bool,
) -> Result<(), String> {
    let expected = Some(r.expected_digest.as_str());
    match r.cli_target {
        "kimi_code" => restore_kimi_default(data_dir, &r.resolved_path, ts, expected)
            .map(|_| ())
            .map_err(|e| e.to_user_zh()),
        "zcode" => {
            restore_zcode_default_with_probe(data_dir, &r.resolved_path, ts, expected, || {
                zcode_probe_for_ui(&r.resolved_path, zcode_ui_running)
            })
            .map(|_| ())
            .map_err(|e| e.to_user_zh())
        }
        "minimax_code" => restore_minimax_default(data_dir, &r.resolved_path, ts, expected)
            .map(|_| ())
            .map_err(|e| e.to_user_zh()),
        "qwen_code" => restore_qwen_default(data_dir, &r.resolved_path, ts, expected)
            .map(|_| ())
            .map_err(|e| e.to_user_zh()),
        other => Err(format!("未知的接入目标：{other}")),
    }
}

pub(super) fn account_plan_scope_for(st: &crate::main_window::settings::SettingsState) -> String {
    st.hookup_plan_account_id
        .as_deref()
        .and_then(|id| st.plan_accounts.iter().find(|a| a.account_id == id))
        .map(|a| a.plan_scope.clone())
        .unwrap_or_else(|| "all".to_string())
}

pub(crate) fn hookup_vault_snapshot(
    st: &crate::main_window::settings::SettingsState,
) -> crate::main_window::settings::SettingsState {
    crate::main_window::settings::SettingsState {
        hookup_source_kind: st.hookup_source_kind.clone(),
        hookup_base_url: st.hookup_base_url.clone(),
        hookup_provider: st.hookup_provider.clone(),
        hookup_plan_account_id: st.hookup_plan_account_id.clone(),
        hookup_plan_scope_override: st.hookup_plan_scope_override.clone(),
        hookup_plan_is_team: st.hookup_plan_is_team,
        plan_accounts: st.plan_accounts.clone(),
        ..crate::main_window::settings::SettingsState::default()
    }
}

pub(crate) fn load_hookup_key_from_vault(
    st: &crate::main_window::settings::SettingsState,
    vault: &dyn tpm_core::vault::SecretBackend,
    provider: &str,
    account_id: Option<&str>,
) -> Result<Option<String>, String> {
    let cv = tpm_core::vault::CredentialVault::new(vault);
    if st.hookup_source_kind == "plan" {
        let Some(scope) = crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind(st)
        else {
            return Ok(None);
        };
        let acct_scope = account_plan_scope_for(st);
        let slug = crate::main_window::settings::vault_status::vault_scope_slug(scope);
        cv.load_inference_key_scoped(provider, account_id, slug, &acct_scope)
            .map_err(|e| e.to_user_zh())
    } else if st.hookup_source_kind == "manual" {
        let custom_url = (provider == "custom").then_some(st.hookup_base_url.as_str());
        cv.load_manual_hookup_key(provider, custom_url)
            .map_err(|e| e.to_user_zh())
    } else {
        Ok(None)
    }
}

pub(crate) fn save_hookup_key_to_vault(
    st: &crate::main_window::settings::SettingsState,
    vault: &dyn tpm_core::vault::SecretBackend,
    provider: &str,
    account_id: Option<&str>,
    key: &str,
) -> Result<(), String> {
    let trimmed = key.trim();
    if trimmed.is_empty() {
        return Ok(());
    }
    let cv = tpm_core::vault::CredentialVault::new(vault);
    if st.hookup_source_kind == "plan" {
        let Some(scope) = crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind(st)
        else {
            return Ok(());
        };
        let slug = crate::main_window::settings::vault_status::vault_scope_slug(scope);
        cv.save_inference_key_scoped(provider, trimmed, account_id, slug)
            .map_err(|e| e.to_user_zh())
    } else if st.hookup_source_kind == "manual" {
        let custom_url = (provider == "custom").then_some(st.hookup_base_url.as_str());
        cv.save_manual_hookup_key(provider, custom_url, trimmed)
            .map_err(|e| e.to_user_zh())
    } else {
        Ok(())
    }
}
