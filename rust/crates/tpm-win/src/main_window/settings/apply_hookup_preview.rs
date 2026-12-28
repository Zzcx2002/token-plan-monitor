#![forbid(unsafe_code)]

//! Read-only pre-apply diff preview & restore confirmation builder split from `apply_hookup.rs`.

use std::path::{Path, PathBuf};

use tpm_core::hookup::claude_code::normalize_claude_base_url;
use tpm_core::hookup::codex_cli::normalize_codex_base_url;
use tpm_core::hookup::diff_preview::{
    build_dry_run_preview, inspect_existing_cli_state, inspect_optional_json_object,
    mask_secret_for_display, ExistingCliSnapshot, PreviewEntryInput, BACKUP_POLICY_LABEL,
};
use tpm_core::hookup::hermes_cli::normalize_hermes_base_url;
use tpm_core::hookup::kimi_cli::normalize_kimi_base_url;
use tpm_core::hookup::matrix::{
    canonicalize_plan_base_url, evaluate_quota_guard, lookup_plan_cli_route, QuotaGuardInput,
    QuotaGuardVerdict,
};
use tpm_core::hookup::minimax_cli::normalize_minimax_base_url;
use tpm_core::hookup::openclaw_cli::normalize_openclaw_base_url;
use tpm_core::hookup::opencode_cli::normalize_opencode_base_url;
use tpm_core::hookup::qwen_cli::normalize_qwen_base_url;
use tpm_core::hookup::zcode_cli::normalize_zcode_base_url;
use tpm_core::hookup::zcode_probe::{probe_zcode_running, ZCODE_RUNNING_BLOCK_MSG};

use crate::main_window::settings::apply_hookup::{
    resolve_effective_hookup_url, resolve_openclaw_agent_id, resolve_target_path, target_cli_strict,
};
use crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind;
use crate::main_window::settings::hookup_paths::{resolve_home, HookupEnv};
use crate::main_window::settings::hookup_probe::cli_capabilities;
use crate::main_window::settings::page_hookup_confirm::{
    from_preview_entry, HookupApplyConfirmState, HookupConfirmState, HookupRestoreConfirmState,
};
use crate::main_window::settings::security::is_non_official_https;
use crate::main_window::settings::SettingsState;

fn normalize_url_for_cli(
    cli: &str,
    raw: &str,
    provider: &str,
    api_mode: &str,
) -> Result<String, String> {
    match cli {
        "claude" => normalize_claude_base_url(raw, provider).map(|(u, _)| u),
        "codex" => normalize_codex_base_url(raw, provider).map(|(u, _)| u),
        "hermes" => normalize_hermes_base_url(raw, provider, api_mode).map(|(u, _)| u),
        "openclaw" => normalize_openclaw_base_url(raw, provider, api_mode).map(|(u, _)| u),
        "opencode" => normalize_opencode_base_url(raw, provider).map(|(u, _)| u),
        "kimi_code" => normalize_kimi_base_url(raw, provider, api_mode).map(|(u, _)| u),
        "zcode" => normalize_zcode_base_url(raw, provider, api_mode).map(|(u, _)| u),
        "minimax_code" => normalize_minimax_base_url(raw, provider, api_mode).map(|(u, _)| u),
        "qwen_code" => normalize_qwen_base_url(raw, provider, api_mode).map(|(u, _)| u),
        other => return Err(format!("未知的接入目标：{other}")),
    }
    .map_err(|e| e.to_user_zh())
}

fn inspect_openclaw_sidecars(
    st: &SettingsState,
    home: &Path,
    env: &HookupEnv,
) -> Result<(Option<String>, Option<String>), String> {
    let paths = env.openclaw_paths(home, resolve_openclaw_agent_id(st))?;
    let auth =
        inspect_optional_json_object(&paths.auth_profiles_path, "OpenClaw auth-profiles.json")
            .map_err(|e| e.to_user_zh())?;
    let models = inspect_optional_json_object(&paths.models_path, "OpenClaw models.json")
        .map_err(|e| e.to_user_zh())?;
    Ok((Some(auth), Some(models)))
}

fn protocol_label(cli: &str, api_mode: &str) -> &'static str {
    if cli == "claude" || api_mode.contains("anthropic") {
        "Anthropic"
    } else if api_mode.contains("responses") {
        "OpenAI Responses"
    } else {
        "OpenAI Chat"
    }
}

/// Build an inline diff/compliance confirm state (ZERO disk writes, ZERO plaintext leak).
pub fn prepare_hookup_apply_confirm_with<F>(
    st: &mut SettingsState,
    home_override: Option<&Path>,
    load_inf_key: F,
) -> Option<HookupConfirmState>
where
    F: FnOnce(&str, Option<&str>) -> Result<Option<String>, String>,
{
    let mut opt = Some(load_inf_key);
    prepare_hookup_apply_confirm_dyn(st, home_override, &mut |p, a| match opt.take() {
        Some(f) => f(p, a),
        None => Ok(None),
    })
}

#[inline(never)]
fn prepare_hookup_apply_confirm_dyn(
    st: &mut SettingsState,
    home_override: Option<&Path>,
    load_inf_key: &mut crate::main_window::settings::apply_hookup::LoadInfKeyFn<'_>,
) -> Option<HookupConfirmState> {
    let cli = match target_cli_strict(&st.hookup_cli) {
        Ok(c) => c,
        Err(e) => {
            st.hookup_feedback = Some((e, true));
            return None;
        }
    };
    let caps = cli_capabilities(cli);
    let env = HookupEnv::for_home(home_override);
    let home = resolve_home(home_override);
    let (resolved_path, _) = match resolve_target_path(st, cli, &home, &env) {
        Ok(p) => p,
        Err(e) => {
            st.hookup_feedback = Some((e, true));
            return None;
        }
    };
    let mut hard_blocked_reason: Option<String> = None;
    if cli == "zcode" && zcode_blocked_for_ui(st, &resolved_path) {
        hard_blocked_reason = Some(ZCODE_RUNNING_BLOCK_MSG.to_string());
    }
    let eff_url = resolve_effective_hookup_url(st);

    let snap = match inspect_existing_cli_state(cli, &resolved_path) {
        Ok(s) => s,
        Err(e) => {
            hard_blocked_reason = Some(e.to_user_zh());
            ExistingCliSnapshot {
                exists: resolved_path.exists(),
                digest: String::new(),
                old_model: None,
                old_base_url: None,
            }
        }
    };
    let (exp_auth_digest, exp_models_digest) = if cli == "openclaw" {
        match inspect_openclaw_sidecars(st, &home, &env) {
            Ok(pair) => pair,
            Err(e) => {
                if hard_blocked_reason.is_none() {
                    hard_blocked_reason = Some(e);
                }
                (None, None)
            }
        }
    } else {
        (None, None)
    };

    // Project active drawer overrides (`M-4`) without mutating global `st.hookup_*`.
    let ovr = st.hookup_batch.cli_overrides.get(cli);
    let eff_model = ovr
        .and_then(|o| o.model_override.as_deref())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(&st.hookup_model);
    let eff_api_mode = ovr
        .and_then(|o| o.api_mode.as_deref())
        .unwrap_or(&st.hookup_api_mode);
    let eff_auth_style = ovr
        .and_then(|o| o.auth_style.as_deref())
        .unwrap_or(&st.hookup_auth_style);
    let eff_env_key = ovr
        .and_then(|o| o.env_key.as_deref())
        .unwrap_or(&st.hookup_env_key);
    let eff_reasoning = ovr
        .and_then(|o| o.reasoning_effort.as_deref())
        .unwrap_or(&st.hookup_reasoning_effort);
    let eff_subagent = ovr
        .and_then(|o| o.subagent_model.as_deref())
        .unwrap_or(&st.hookup_subagent_model);
    let eff_auto_mode = ovr
        .and_then(|o| o.auto_mode_model.as_deref())
        .unwrap_or(&st.hookup_auto_mode_model);
    let eff_oc_agent = ovr
        .and_then(|o| o.openclaw_agent_id.as_deref())
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| resolve_openclaw_agent_id(st))
        .to_string();

    // Ephemerally check Vault key for Plan (all 3 official providers) or Manual mode (NEVER proxy or EDIT_HOOK_KEY).
    let manual_key = st.hookup_api_key.trim();
    let can_load_vault = (st.hookup_source_kind == "plan"
        && matches!(
            st.hookup_provider.as_str(),
            "volcengine" | "bailian" | "xiaomi_mimo"
        )
        && !is_non_official_https(&eff_url))
        || st.hookup_source_kind == "manual";
    let (ephemeral_key, key_source_note) = if eff_auth_style == "env_key" {
        (String::new(), "环境变量引用")
    } else if !manual_key.is_empty() {
        (manual_key.to_string(), "当前输入密钥")
    } else if can_load_vault {
        match load_inf_key(&st.hookup_provider, st.hookup_plan_account_id.as_deref()) {
            Ok(Some(k)) if !k.trim().is_empty() => (k, "已存推理密钥（瞬时读取）"),
            _ => (String::new(), "未填写密钥"),
        }
    } else {
        (String::new(), "未填写密钥")
    };

    let plan_scope_opt = (st.hookup_source_kind == "plan")
        .then(|| resolve_plan_scope_kind(st))
        .flatten();
    let canonical_url = if st.hookup_source_kind == "plan" {
        match canonicalize_plan_base_url(&eff_url) {
            Ok(u) => u,
            Err(e) => {
                if hard_blocked_reason.is_none() {
                    hard_blocked_reason = Some(e.to_user_zh());
                }
                eff_url.trim().to_string()
            }
        }
    } else {
        match normalize_url_for_cli(cli, &eff_url, &st.hookup_provider, eff_api_mode) {
            Ok(u) => u,
            Err(e) => {
                if hard_blocked_reason.is_none() {
                    hard_blocked_reason = Some(e);
                }
                eff_url.trim().to_string()
            }
        }
    };
    let normalized_url =
        if hard_blocked_reason.is_none() && !(plan_scope_opt.is_some() && cli == "claude") {
            match normalize_url_for_cli(cli, &canonical_url, &st.hookup_provider, eff_api_mode) {
                Ok(u) => u,
                Err(e) => {
                    hard_blocked_reason = Some(e);
                    canonical_url
                }
            }
        } else {
            canonical_url
        };

    let non_official = is_non_official_https(&normalized_url);
    let known_ids: Vec<String> = st
        .hookup_catalog_models
        .iter()
        .map(|m| m.id.clone())
        .collect();
    let allowlist_opt = (!known_ids.is_empty()).then_some(known_ids.as_slice());

    let apply_eff = |c: &mut HookupApplyConfirmState| {
        c.eff_api_mode = eff_api_mode.to_string();
        c.eff_auth_style = eff_auth_style.to_string();
        c.eff_env_key = eff_env_key.to_string();
        c.eff_reasoning_effort = eff_reasoning.to_string();
        c.eff_subagent_model = eff_subagent.to_string();
        c.eff_auto_mode_model = eff_auto_mode.to_string();
        c.eff_openclaw_agent_id = eff_oc_agent.clone();
        c.new_model = eff_model.to_string();
        c.protocol_label = protocol_label(cli, eff_api_mode);
        c.save_inference_key = st.hookup_save_inference_key && st.hookup_source_kind != "proxy";
    };

    if let Some(scope) = plan_scope_opt {
        let verdict = evaluate_quota_guard(&QuotaGuardInput {
            plan_scope: scope,
            cli_target: cli,
            base_url: &normalized_url,
            api_mode: eff_api_mode,
            auth_style: eff_auth_style,
            api_key: &ephemeral_key,
            env_key: eff_env_key,
            model: eff_model,
            known_allowlist: allowlist_opt,
            custom_headers: &[],
            plan_agreement_required: st.hookup_plan_agreement_required,
        });
        if hard_blocked_reason.is_none() {
            if let QuotaGuardVerdict::Block(ref reason) = verdict {
                hard_blocked_reason = Some(reason.clone());
            }
        }
        if hard_blocked_reason.is_none() {
            if let Ok(preview) = build_dry_run_preview(
                scope,
                &[PreviewEntryInput {
                    cli_target: cli,
                    resolved_path: &resolved_path,
                    snapshot: &snap,
                    normalized_base_url: &normalized_url,
                    api_mode: eff_api_mode,
                    new_model: eff_model,
                    api_key: &ephemeral_key,
                    verdict: &verdict,
                }],
            ) {
                if let Some(entry) = preview.entries.first() {
                    let is_personal =
                        lookup_plan_cli_route(scope, cli).is_some_and(|s| s.is_personal_data_auth);
                    let mut c = from_preview_entry(
                        entry,
                        caps.display_name,
                        snap.digest,
                        exp_auth_digest,
                        exp_models_digest,
                        key_source_note,
                        is_personal,
                        !non_official,
                        st,
                        eff_oc_agent.clone(),
                    );
                    apply_eff(&mut c);
                    return Some(HookupConfirmState::Apply(Box::new(c)));
                }
            }
        }
        let mut c = blocked_or_fallback_state(
            cli,
            caps.display_name,
            resolved_path,
            snap,
            exp_auth_digest,
            exp_models_digest,
            normalized_url,
            "已硬阻断",
            &ephemeral_key,
            key_source_note,
            !scope.is_team(),
            !non_official,
            hard_blocked_reason,
            st,
        );
        apply_eff(&mut c);
        return Some(HookupConfirmState::Apply(Box::new(c)));
    }

    let billing = if st.hookup_source_kind == "proxy" {
        "本地计量代理"
    } else {
        "自定义直连"
    };
    if hard_blocked_reason.is_none()
        && eff_auth_style != "env_key"
        && ephemeral_key.trim().is_empty()
    {
        hard_blocked_reason = Some("请先填写推理 API Key。".to_string());
    }
    let mut c = blocked_or_fallback_state(
        cli,
        caps.display_name,
        resolved_path,
        snap,
        exp_auth_digest,
        exp_models_digest,
        normalized_url,
        billing,
        &ephemeral_key,
        key_source_note,
        true,
        !non_official,
        hard_blocked_reason,
        st,
    );
    apply_eff(&mut c);
    Some(HookupConfirmState::Apply(Box::new(c)))
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
fn blocked_or_fallback_state(
    cli: &'static str,
    cli_label: &'static str,
    resolved_path: PathBuf,
    snap: ExistingCliSnapshot,
    expected_auth_digest: Option<String>,
    expected_models_digest: Option<String>,
    canonical_base_url: String,
    billing_attribution: &'static str,
    ephemeral_key: &str,
    key_source_note: &'static str,
    is_personal_data_auth: bool,
    base_url_verified: bool,
    hard_blocked_reason: Option<String>,
    st: &SettingsState,
) -> HookupApplyConfirmState {
    HookupApplyConfirmState {
        cli_target: cli,
        cli_label,
        resolved_path,
        will_create: !snap.exists,
        expected_digest: snap.digest,
        expected_auth_digest,
        expected_models_digest,
        protocol_label: protocol_label(cli, &st.hookup_api_mode),
        canonical_base_url,
        billing_attribution,
        old_model: snap.old_model,
        new_model: st.hookup_model.clone(),
        masked_key: mask_secret_for_display(ephemeral_key),
        key_source_note,
        backup_policy: BACKUP_POLICY_LABEL,
        is_personal_data_auth,
        out_of_allowlist: false,
        base_url_verified,
        hard_blocked_reason,
        interactive_checked: false,
        out_of_allowlist_checked: false,
        unofficial_domain_checked: false,
        in_progress: false,
        eff_provider: st.hookup_provider.clone(),
        eff_api_mode: st.hookup_api_mode.clone(),
        eff_auth_style: st.hookup_auth_style.clone(),
        eff_env_key: st.hookup_env_key.clone(),
        eff_reasoning_effort: st.hookup_reasoning_effort.clone(),
        eff_subagent_model: st.hookup_subagent_model.clone(),
        eff_auto_mode_model: st.hookup_auto_mode_model.clone(),
        eff_openclaw_agent_id: resolve_openclaw_agent_id(st).to_string(),
        save_inference_key: st.hookup_save_inference_key && st.hookup_source_kind != "proxy",
    }
}

pub(super) fn is_claude_doc_tpm_managed(doc: &serde_json::Map<String, serde_json::Value>) -> bool {
    doc.get("env")
        .and_then(serde_json::Value::as_object)
        .and_then(|e| e.get(tpm_core::hookup::claude_code::ENV_BASE_URL))
        .and_then(serde_json::Value::as_str)
        .is_some_and(|u| {
            tpm_core::hookup::url_util::provider_for_base_url(u).is_some()
                || (u.contains("/p/") && (u.contains("127.0.0.1") || u.contains("localhost")))
        })
}

pub fn prepare_hookup_restore_confirm(
    st: &mut SettingsState,
    home_override: Option<&Path>,
) -> Option<HookupConfirmState> {
    let cli = match target_cli_strict(&st.hookup_cli) {
        Ok(c) => c,
        Err(e) => {
            st.hookup_feedback = Some((e, true));
            return None;
        }
    };
    let caps = cli_capabilities(cli);
    let env = HookupEnv::for_home(home_override);
    let home = resolve_home(home_override);
    let (resolved_path, _) = match resolve_target_path(st, cli, &home, &env) {
        Ok(p) => p,
        Err(e) => {
            st.hookup_feedback = Some((e, true));
            return None;
        }
    };
    let (digest, mut err) = match inspect_existing_cli_state(cli, &resolved_path) {
        Ok(s) => (s.digest, None),
        Err(e) => (String::new(), Some(e.to_user_zh())),
    };
    let (exp_auth_digest, exp_models_digest) = if cli == "openclaw" {
        match inspect_openclaw_sidecars(st, &home, &env) {
            Ok(pair) => pair,
            Err(e) => {
                if err.is_none() {
                    err = Some(e);
                }
                (None, None)
            }
        }
    } else {
        (None, None)
    };
    let summary = match cli {
        "claude" => "三方安全还原受管字段，保留用户自定义 Hook、权限与 MCP",
        "codex" => "移除顶层受管模型与提供方，保留其他提供方与认证文件",
        "hermes" => "仅移除 TPM 托管提供方，保留其他设置与环境变量文件",
        "openclaw" => "仅移除 TPM 托管配置，保留其他用户设置与 OAuth 凭据",
        "opencode" => "仅移除 TPM 托管提供方与受管模型，保留其他设置与 OAuth 凭据",
        "kimi_code" => "仅移除 TPM 托管模型与提供方，保留其余 config.toml 配置",
        "zcode" => "仅移除 TPM 托管条目，保留其他个人与内置服务商配置",
        "minimax_code" => "仅移除 custom_provider 中的 TPM 项，保留其余 config.yaml 设置",
        "qwen_code" => "仅移除 TPM 托管模型与隔离环境变量，保留其他 settings.json 配置",
        other => {
            st.hookup_feedback = Some((format!("未知的接入目标：{other}"), true));
            return None;
        }
    };
    if cli == "zcode" && err.is_none() && zcode_blocked_for_ui(st, &resolved_path) {
        err = Some(ZCODE_RUNNING_BLOCK_MSG.to_string());
    }
    Some(HookupConfirmState::Restore(Box::new(
        HookupRestoreConfirmState {
            cli_target: cli,
            cli_label: caps.display_name,
            resolved_path,
            expected_digest: digest,
            expected_auth_digest: exp_auth_digest,
            expected_models_digest: exp_models_digest,
            openclaw_agent_id: resolve_openclaw_agent_id(st).to_string(),
            summary,
            backup_policy: BACKUP_POLICY_LABEL,
            hard_blocked_reason: err,
            in_progress: false,
        },
    )))
}

fn zcode_blocked_for_ui(st: &SettingsState, path: &Path) -> bool {
    if st.hookup_batch.zcode_running {
        return true;
    }
    if cfg!(test)
        || cfg!(feature = "ui-snapshot")
        || crate::win32_sys::window::no_activate_test_mode()
    {
        return false;
    }
    probe_zcode_running(Some(path)).map_or(true, |r| r.running || r.lock_dir_present)
}
