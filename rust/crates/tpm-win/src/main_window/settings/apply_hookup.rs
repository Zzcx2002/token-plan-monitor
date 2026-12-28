#![forbid(unsafe_code)]

//! Safe 5-CLI TOCTOU-guarded hookup execution, Claude 3-way restore, and
//! ephemeral `plan_inference:*` Vault key reuse (zero plaintext leak, zero bypasses).

use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

#[cfg(test)]
use crate::main_window::settings::security::{is_official_mimo_https, safe_url_origin};
#[cfg(test)]
use crate::main_window::settings::{EDIT_HOOK_BASE_URL, EDIT_HOOK_KEY};
use tpm_core::atomic_io::{guard_safe_config_path, read_file_bounded, MAX_CONFIG_FILE_BYTES};
use tpm_core::hookup::claude_code::{
    apply_claude_request, mark_onboarding_completed, parse_settings_document,
    resolve_onboarding_path, ClaudeApplyRequest,
};
use tpm_core::hookup::claude_restore::ClaudeManagedBaseline;
use tpm_core::hookup::codex_cli::{apply_codex_request, CodexApplyRequest};
use tpm_core::hookup::hermes_cli::{apply_hermes_config, hermes_provider_slug, HermesApplyRequest};
use tpm_core::hookup::matrix::PlanScopeKind;
use tpm_core::hookup::openclaw_cli::{openclaw_provider_id, OpenClawApplyRequest, OpenClawPaths};
use tpm_core::hookup::openclaw_io::{apply_openclaw_config_checked, OpenClawExpectedVersions};
#[cfg(test)]
use tpm_core::vault::slots::{guard_mimo_metered_key, guard_mimo_plan_key};
use tpm_core::vault::WinVaultKeyring;

use crate::main_window::settings::apply_hookup_batch::execute_hookup_batch_confirm_dyn;
#[cfg(test)]
pub use crate::main_window::settings::apply_hookup_batch::execute_hookup_batch_undo_with;
pub use crate::main_window::settings::apply_hookup_batch::{
    execute_hookup_batch_undo_action, prepare_hookup_batch_confirm_with,
};
#[cfg(test)]
pub use crate::main_window::settings::apply_hookup_batch_undo::execute_hookup_batch_undo_with_zcode_probe;
use crate::main_window::settings::apply_hookup_batch_undo::{run_cli_restore, run_opencode_apply};
use crate::main_window::settings::apply_hookup_ext::{
    account_plan_scope_for, load_hookup_key_from_vault, save_hookup_key_to_vault,
};
use crate::main_window::settings::apply_hookup_preview::is_claude_doc_tpm_managed;
pub use crate::main_window::settings::apply_hookup_preview::{
    prepare_hookup_apply_confirm_with, prepare_hookup_restore_confirm,
};
use crate::main_window::settings::hookup_drafts::{persist_hookup_prefs, resolve_plan_scope_kind};
use crate::main_window::settings::hookup_paths::{resolve_home, HookupEnv};
use crate::main_window::settings::page_hookup_confirm::{
    can_confirm_hookup_apply, HookupConfirmState,
};
use crate::main_window::settings::SettingsState;
use crate::render::layout_kit::{concat2, concat3};

pub fn resolve_openclaw_agent_id(st: &SettingsState) -> &str {
    let trimmed = st.hookup_openclaw_agent_id.trim();
    if trimmed.is_empty() {
        "default"
    } else {
        trimmed
    }
}

#[cfg(test)]
pub fn resolve_openclaw_paths_for_state(
    st: &SettingsState,
    home: &Path,
) -> Result<OpenClawPaths, String> {
    HookupEnv::empty().openclaw_paths(home, resolve_openclaw_agent_id(st))
}

pub(super) fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

pub(super) fn auth_style_for(auth: &str, fallback: &str) -> String {
    if auth == "env_key" {
        "env_key"
    } else {
        fallback
    }
    .to_string()
}

#[cfg(test)]
pub fn build_openclaw_apply_request(
    st: &SettingsState,
    eff_url: String,
    effective_key: String,
) -> OpenClawApplyRequest {
    let pid = openclaw_provider_id(&st.hookup_provider);
    OpenClawApplyRequest {
        provider: st.hookup_provider.clone(),
        provider_id: pid.to_string(),
        provider_name: st.hookup_provider.clone(),
        base_url: eff_url,
        model: st.hookup_model.clone(),
        api: st.hookup_api_mode.clone(),
        auth_style: auth_style_for(&st.hookup_auth_style, "api_key"),
        api_key: effective_key,
        env_key: st.hookup_env_key.clone(),
        agent_id: resolve_openclaw_agent_id(st).to_string(),
        rewritten_from: None,
        base_url_verified: false,
    }
}

#[cfg(test)]
pub fn resolve_mimo_plan_account_id(st: &SettingsState) -> Option<String> {
    if let Some(id) = st.hookup_plan_account_id.as_deref() {
        if st
            .plan_accounts
            .iter()
            .any(|a| a.account_id == id && a.provider == "xiaomi_mimo")
        {
            return Some(id.to_string());
        }
    }
    if let Some(sel) = st.plan_accounts.get(st.selected_plan_idx) {
        if sel.provider == "xiaomi_mimo" {
            return Some(sel.account_id.clone());
        }
    }
    st.plan_accounts
        .iter()
        .find(|a| a.provider == "xiaomi_mimo" && a.enabled)
        .map(|a| a.account_id.clone())
}

#[cfg(test)]
pub fn resolve_hookup_api_key_with<F>(
    st: &SettingsState,
    load_mimo_key: F,
) -> Result<String, String>
where
    F: FnOnce() -> Result<Option<String>, String>,
{
    if st.hookup_provider == "xiaomi_mimo" && st.hookup_reuse_mimo_key {
        if !is_official_mimo_https(&st.hookup_base_url) {
            return Err("拒绝在非小米官方套餐 HTTPS 域名复用 MiMo 监控 Key。".to_string());
        }
        let key = load_mimo_key()?.ok_or_else(|| {
            "未在 Windows 凭据管理器中找到小米 MiMo 监控 Key，请先在套餐页配置或手动填写。"
                .to_string()
        })?;
        return Ok(key);
    }
    Ok(st.hookup_api_key.clone())
}

#[cfg(test)]
pub fn validate_hookup_key_with<F>(st: &mut SettingsState, load_mimo_key: F) -> bool
where
    F: FnOnce() -> Result<Option<String>, String>,
{
    if st.hookup_provider != "xiaomi_mimo" {
        return true;
    }
    if st.hookup_reuse_mimo_key {
        if !is_official_mimo_https(&st.hookup_base_url) {
            st.raise_validation_error(
                EDIT_HOOK_BASE_URL,
                "拒绝在非小米官方套餐 HTTPS 域名复用 MiMo 监控 Key。",
            );
            return false;
        }
        let key = match load_mimo_key() {
            Ok(Some(k)) if !k.trim().is_empty() => k,
            Ok(_) => {
                st.raise_validation_error(EDIT_HOOK_KEY, "未找到小米 MiMo 监控 Key。");
                return false;
            }
            Err(e) => {
                st.raise_validation_error(EDIT_HOOK_KEY, format!("读取 MiMo 监控 Key 失败：{e}"));
                return false;
            }
        };
        let check = if st.hookup_source_kind == "proxy" {
            guard_mimo_metered_key(&key)
        } else {
            guard_mimo_plan_key(&key)
        };
        if let Err(e) = check {
            st.raise_validation_error(EDIT_HOOK_KEY, e.to_string());
            return false;
        }
        return true;
    }
    if !st.hookup_api_key.trim().is_empty() {
        let check = if st.hookup_source_kind == "proxy" {
            guard_mimo_metered_key(&st.hookup_api_key)
        } else {
            guard_mimo_plan_key(&st.hookup_api_key)
        };
        if let Err(e) = check {
            st.raise_validation_error(EDIT_HOOK_KEY, e.to_string());
            return false;
        }
    }
    true
}

pub(crate) fn resolve_effective_hookup_url(st: &SettingsState) -> String {
    if !st.hookup_region_override.is_empty() && st.hookup_provider == "xiaomi_mimo" {
        let scope = resolve_plan_scope_kind(st)
            .map(PlanScopeKind::plan_type_str)
            .unwrap_or("token_plan");
        return crate::main_window::settings::page_hookup_adv::effective_hookup_base_url_for_mode(
            &st.hookup_provider,
            &st.hookup_cli,
            &st.hookup_api_mode,
            scope,
            &st.hookup_region_override,
            &st.hookup_base_url,
        );
    }
    st.hookup_base_url.clone()
}

#[cfg(test)]
pub(crate) fn mimo_reuse_disclosure(
    st: &SettingsState,
    mimo_label: &str,
    effective_url: &str,
) -> Option<String> {
    st.hookup_reuse_mimo_key.then(|| {
        tpm_core::hookup::presets::mimo_reuse_confirm_line(
            mimo_label,
            &safe_url_origin(effective_url),
        )
    })
}

pub(crate) fn target_cli_strict(cli: &str) -> Result<&'static str, String> {
    tpm_core::hookup::targets::CliTarget::from_id(cli)
        .map(tpm_core::hookup::targets::CliTarget::as_str)
        .ok_or_else(|| format!("未知的接入目标：{cli}"))
}

pub(crate) fn resolve_target_path(
    st: &SettingsState,
    cli: &str,
    home: &Path,
    env: &HookupEnv,
) -> Result<(PathBuf, Option<OpenClawPaths>), String> {
    env.resolve_target_path(cli, home, resolve_openclaw_agent_id(st))
}

pub fn execute_hookup_confirm_with<FL, FS>(
    st: &mut SettingsState,
    data_dir: &Path,
    home_override: Option<&Path>,
    load_inf_key: FL,
    save_inf_key: FS,
) -> bool
where
    FL: FnOnce(&str, Option<&str>) -> Result<Option<String>, String>,
    FS: FnOnce(&str, Option<&str>, &str) -> Result<(), String>,
{
    let mut load_opt = Some(load_inf_key);
    let mut save_opt = Some(save_inf_key);
    execute_hookup_confirm_dyn(
        st,
        data_dir,
        home_override,
        &mut |p, a| match load_opt.take() {
            Some(f) => f(p, a),
            None => Ok(None),
        },
        &mut |p, a, k| match save_opt.take() {
            Some(f) => f(p, a, k),
            None => Ok(()),
        },
    )
}

pub(crate) type LoadInfKeyFn<'a> =
    dyn FnMut(&str, Option<&str>) -> Result<Option<String>, String> + 'a;
pub(crate) type SaveInfKeyFn<'a> = dyn FnMut(&str, Option<&str>, &str) -> Result<(), String> + 'a;

#[inline(never)]
fn run_cli_apply(
    st: &mut SettingsState,
    data_dir: &Path,
    home: &Path,
    env: &HookupEnv,
    ts: f64,
    c: &crate::main_window::settings::page_hookup_confirm::HookupApplyConfirmState,
    effective_key: &str,
) -> Result<(), String> {
    let expected = Some(c.expected_digest.as_str());
    let verified = c.base_url_verified || c.unofficial_domain_checked;
    match c.cli_target {
        "claude" => {
            let candidate_baseline = if st.hookup_claude_baseline.is_none() {
                if c.resolved_path.exists() {
                    guard_safe_config_path(&c.resolved_path)
                        .and_then(|()| read_file_bounded(&c.resolved_path, MAX_CONFIG_FILE_BYTES))
                        .ok()
                        .and_then(|b| String::from_utf8(b).ok())
                        .and_then(|s| {
                            parse_settings_document(s.strip_prefix('\u{feff}').unwrap_or(&s), false)
                                .ok()
                        })
                        .filter(|doc| !is_claude_doc_tpm_managed(doc))
                        .map(|doc| ClaudeManagedBaseline::capture(Some(&doc)))
                } else {
                    Some(ClaudeManagedBaseline::capture(None))
                }
            } else {
                None
            };
            let req = ClaudeApplyRequest {
                provider: c.eff_provider.clone(),
                base_url: c.canonical_base_url.clone(),
                model: c.new_model.clone(),
                api_key: effective_key.to_string(),
                rewritten_from: None,
                base_url_verified: verified,
                auto_mode_model: c.eff_auto_mode_model.clone(),
                auto_mode_model_lightweight: false,
                subagent_model: c.eff_subagent_model.clone(),
            };
            let res = apply_claude_request(data_dir, &req, &c.resolved_path, ts, expected)
                .map(|_| ())
                .map_err(|e| e.to_user_zh());
            if res.is_ok() {
                if st.hookup_claude_baseline.is_none() {
                    st.hookup_claude_baseline = candidate_baseline;
                }
                let _ = mark_onboarding_completed(data_dir, &resolve_onboarding_path(home), ts);
            }
            res
        }
        "codex" => {
            let provider_id = match c.eff_provider.as_str() {
                "xiaomi_mimo" => "tpm-mimo".to_string(),
                other => concat2("tpm-", other),
            };
            let req = CodexApplyRequest {
                provider: c.eff_provider.clone(),
                provider_id,
                provider_name: c.eff_provider.clone(),
                base_url: c.canonical_base_url.clone(),
                model: c.new_model.clone(),
                wire_api: c.eff_api_mode.clone(),
                auth_style: auth_style_for(&c.eff_auth_style, "bearer"),
                api_key: effective_key.to_string(),
                env_key: c.eff_env_key.clone(),
                reasoning_effort: c.eff_reasoning_effort.clone(),
                rewritten_from: None,
                base_url_verified: verified,
            };
            apply_codex_request(data_dir, &c.resolved_path, &req, ts, expected)
                .map(|_| ())
                .map_err(|e| e.to_user_zh())
        }
        "hermes" => {
            let slug = hermes_provider_slug(&c.eff_provider);
            let req = HermesApplyRequest {
                provider: c.eff_provider.clone(),
                slug: slug.to_string(),
                provider_name: c.eff_provider.clone(),
                base_url: c.canonical_base_url.clone(),
                model: c.new_model.clone(),
                api_mode: c.eff_api_mode.clone(),
                auth_style: auth_style_for(&c.eff_auth_style, "api_key"),
                api_key: effective_key.to_string(),
                env_key: c.eff_env_key.clone(),
                reasoning_effort: c.eff_reasoning_effort.clone(),
                rewritten_from: None,
                base_url_verified: verified,
            };
            apply_hermes_config(data_dir, &c.resolved_path, &req, ts, expected)
                .map(|_| ())
                .map_err(|e| e.to_user_zh())
        }
        "openclaw" => {
            let paths = env.openclaw_paths(home, &c.eff_openclaw_agent_id)?;
            let req = OpenClawApplyRequest {
                provider: c.eff_provider.clone(),
                provider_id: openclaw_provider_id(&c.eff_provider).to_string(),
                provider_name: c.eff_provider.clone(),
                base_url: c.canonical_base_url.clone(),
                model: c.new_model.clone(),
                api: c.eff_api_mode.clone(),
                auth_style: auth_style_for(&c.eff_auth_style, "api_key"),
                api_key: effective_key.to_string(),
                env_key: c.eff_env_key.clone(),
                agent_id: c.eff_openclaw_agent_id.clone(),
                rewritten_from: None,
                base_url_verified: verified,
            };
            apply_openclaw_config_checked(
                data_dir,
                &paths,
                &req,
                ts,
                OpenClawExpectedVersions {
                    config: expected,
                    auth_profiles: c.expected_auth_digest.as_deref(),
                    models: c.expected_models_digest.as_deref(),
                },
            )
            .map(|_| ())
            .map_err(|e| e.to_user_zh())
        }
        "opencode" => run_opencode_apply(data_dir, ts, c, effective_key),
        "kimi_code" | "zcode" | "minimax_code" | "qwen_code" => {
            crate::main_window::settings::apply_hookup_ext::run_ext_cli_apply(
                data_dir,
                ts,
                c,
                effective_key,
                st.hookup_batch.zcode_running,
            )
        }
        other => Err(format!("未知的接入目标：{other}")),
    }
}

#[inline(never)]
fn execute_hookup_confirm_dyn(
    st: &mut SettingsState,
    data_dir: &Path,
    home_override: Option<&Path>,
    load_inf_key: &mut LoadInfKeyFn<'_>,
    save_inf_key: &mut SaveInfKeyFn<'_>,
) -> bool {
    let Some(confirm) = st.hookup_confirm.take() else {
        return false;
    };
    let env = HookupEnv::for_home(home_override);
    let home = resolve_home(home_override);
    let ts = now_secs();
    match confirm {
        HookupConfirmState::Apply(c) => {
            if !can_confirm_hookup_apply(&c) {
                st.hookup_confirm = Some(HookupConfirmState::Apply(c));
                st.hookup_feedback = Some(("请先完成合规风险勾选后再确认写入。".to_string(), true));
                return false;
            }
            let effective_key = if c.eff_auth_style == "env_key" {
                String::new()
            } else if !st.hookup_api_key.trim().is_empty() {
                st.hookup_api_key.trim().to_string()
            } else if st.hookup_source_kind == "plan"
                && matches!(c.eff_provider.as_str(), "volcengine" | "bailian")
                && c.base_url_verified
            {
                load_inf_key(&c.eff_provider, st.hookup_plan_account_id.as_deref())
                    .ok()
                    .flatten()
                    .unwrap_or_default()
            } else {
                String::new()
            };
            match run_cli_apply(st, data_dir, &home, &env, ts, &c, &effective_key) {
                Ok(()) => {
                    if c.save_inference_key
                        && c.base_url_verified
                        && !effective_key.trim().is_empty()
                    {
                        let _ = save_inf_key(
                            &c.eff_provider,
                            st.hookup_plan_account_id.as_deref(),
                            &effective_key,
                        );
                    }
                    let _ = persist_hookup_prefs(st, data_dir);
                    st.hookup_api_key.clear();
                    st.revealed_fields.clear();
                    st.vault_status.cancel_clear();
                    st.hookup_batch.clear_journal_and_banner();
                    st.hookup_confirm = None;
                    st.refresh_batch_cli_probes(home_override);
                    st.refresh_hookup_vault_status_prod();
                    st.hookup_status_badge = "TPM 已接管".to_string();
                    st.hookup_feedback =
                        Some((concat3("已安全写入 ", c.cli_label, " 配置。"), false));
                    st.trigger_hookup_success_pulse();
                    true
                }
                Err(e) => {
                    st.hookup_confirm = Some(HookupConfirmState::Apply(c));
                    st.hookup_feedback = Some((e, true));
                    false
                }
            }
        }
        HookupConfirmState::Restore(r) => {
            if r.hard_blocked_reason.is_some() {
                st.hookup_confirm = Some(HookupConfirmState::Restore(r));
                return false;
            }
            match run_cli_restore(st, data_dir, &home, &env, ts, &r) {
                Ok(()) => {
                    if r.cli_target == "claude" {
                        st.hookup_claude_baseline = None;
                    }
                    st.hookup_batch.clear_journal_and_banner();
                    st.hookup_confirm = None;
                    st.refresh_batch_cli_probes(home_override);
                    st.hookup_status_badge = "原生默认".to_string();
                    st.hookup_feedback =
                        Some((concat3("已恢复 ", r.cli_label, " 默认配置。"), false));
                    st.trigger_hookup_success_pulse();
                    true
                }
                Err(e) => {
                    st.hookup_confirm = Some(HookupConfirmState::Restore(r));
                    st.hookup_feedback = Some((e, true));
                    false
                }
            }
        }
        HookupConfirmState::Batch(b) => execute_hookup_batch_confirm_dyn(
            st,
            data_dir,
            home_override,
            *b,
            load_inf_key,
            save_inf_key,
        ),
    }
}

pub fn execute_hookup_confirm_with_vault(
    st: &mut SettingsState,
    data_dir: &Path,
    home_override: Option<&Path>,
    vault: &dyn tpm_core::vault::SecretBackend,
) -> bool {
    let snap = SettingsState {
        hookup_source_kind: st.hookup_source_kind.clone(),
        hookup_base_url: st.hookup_base_url.clone(),
        hookup_provider: st.hookup_provider.clone(),
        hookup_plan_account_id: st.hookup_plan_account_id.clone(),
        hookup_plan_scope_override: st.hookup_plan_scope_override.clone(),
        hookup_plan_is_team: st.hookup_plan_is_team,
        plan_accounts: st.plan_accounts.clone(),
        ..SettingsState::default()
    };
    let _ = account_plan_scope_for(&snap);
    let ok = execute_hookup_confirm_dyn(
        st,
        data_dir,
        home_override,
        &mut |p, a| load_hookup_key_from_vault(&snap, vault, p, a),
        &mut |p, a, k| save_hookup_key_to_vault(&snap, vault, p, a, k),
    );
    if ok {
        st.refresh_hookup_vault_status_with(vault);
    }
    ok
}

pub fn execute_hookup_confirm_action(st: &mut SettingsState, data_dir: &Path) -> bool {
    if crate::main_window::settings::vault_status::can_touch_real_vault() {
        let kr = WinVaultKeyring::production();
        execute_hookup_confirm_with_vault(st, data_dir, None, &kr)
    } else {
        execute_hookup_confirm_with(st, data_dir, None, |_, _| Ok(None), |_, _, _| Ok(()))
    }
}
