#![forbid(unsafe_code)]

//! Real comment-preserving 4-CLI hookup apply/restore actions gated by native modal dialogs.

use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use tpm_core::hookup::claude_code::{
    apply_claude_request, resolve_settings_path, ClaudeApplyRequest,
};
use tpm_core::hookup::codex_cli::{
    apply_codex_request, resolve_codex_config_path, restore_codex_openai_default, CodexApplyRequest,
};
use tpm_core::hookup::hermes_cli::{
    apply_hermes_config, hermes_provider_slug, restore_hermes_default, HermesApplyRequest,
};
use tpm_core::hookup::openclaw_cli::{
    openclaw_provider_id, resolve_openclaw_paths, OpenClawApplyRequest, OpenClawPaths,
};
use tpm_core::hookup::openclaw_io::{apply_openclaw_config, restore_openclaw_default};

use crate::main_window::settings::hookup_probe::resolve_hermes_config_path_env;
use crate::main_window::settings::page_hookup::cli_capabilities;
use crate::main_window::settings::security::{
    is_non_official_https, is_official_mimo_https, safe_url_origin,
};
use crate::main_window::settings::{SettingsState, EDIT_HOOK_BASE_URL, EDIT_HOOK_KEY};
use crate::win32_sys::confirm_dialog::{
    confirm_modal, spec_confirm_claude_write, spec_confirm_codex_restore, spec_confirm_codex_write,
    spec_confirm_hookup_restore, spec_confirm_hookup_write,
};
use crate::win32_sys::dynload::Hwnd;
use tpm_core::vault::slots::{guard_mimo_metered_key, guard_mimo_plan_key};

/// Resolve the configured OpenClaw Agent ID from UI state (never hardcoded to `"main"`, `B-04`).
pub fn resolve_openclaw_agent_id(st: &SettingsState) -> &str {
    let trimmed = st.hookup_openclaw_agent_id.trim();
    if trimmed.is_empty() {
        "default"
    } else {
        trimmed
    }
}

/// Resolve OpenClaw file paths using `st.hookup_openclaw_agent_id` (`B-04`).
pub fn resolve_openclaw_paths_for_state(
    st: &SettingsState,
    home: &Path,
) -> Result<OpenClawPaths, String> {
    resolve_openclaw_paths(None, None, None, home, resolve_openclaw_agent_id(st))
        .map_err(|e| e.to_string())
}

/// Build an [`OpenClawApplyRequest`] using `st.hookup_openclaw_agent_id` (`B-04`).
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
        auth_style: auth_style_for(st, "api_key"),
        api_key: effective_key,
        env_key: st.hookup_env_key.clone(),
        agent_id: resolve_openclaw_agent_id(st).to_string(),
        rewritten_from: None,
        base_url_verified: true,
    }
}

fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn user_home() -> PathBuf {
    std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

/// Resolve effective hookup API key (reading MiMo key from `WinVaultKeyring` only on official MiMo HTTPS).
pub fn resolve_hookup_api_key_with<F>(
    st: &SettingsState,
    load_mimo_key: F,
) -> Result<String, String>
where
    F: FnOnce() -> Result<Option<String>, String>,
{
    if st.hookup_provider == "xiaomi_mimo" && st.hookup_reuse_mimo_key {
        if !is_official_mimo_https(&st.hookup_base_url) {
            return Err("拒绝在非小米官方 HTTPS 域名复用 MiMo 监控 Key。".to_string());
        }
        let key = load_mimo_key()?.ok_or_else(|| {
            "未在 Windows 凭据管理器中找到小米 MiMo 监控 Key，请先在套餐页配置或手动填写。"
                .to_string()
        })?;
        return Ok(key);
    }
    Ok(st.hookup_api_key.clone())
}

fn resolve_codex_wire_api(provider: &str, base_url: &str) -> String {
    let plan_type = if base_url.to_ascii_lowercase().contains("coding") {
        "coding_plan"
    } else {
        "token_plan"
    };
    tpm_core::providers::registry::get_provider(provider)
        .map(|spec| spec.default_codex_wire_api(plan_type).to_string())
        .unwrap_or_else(|_| "responses".to_string())
}

/// Resolve the target `xiaomi_mimo` plan account ID (`hookup_plan_account_id` -> selected -> first enabled).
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

/// Resolve effective hookup API key from `WinVaultKeyring` (when MiMo reuse is enabled).
pub fn load_mimo_hookup_key(st: &SettingsState) -> Result<String, String> {
    let mimo_account_id = resolve_mimo_plan_account_id(st);
    resolve_hookup_api_key_with(st, || {
        let vault =
            tpm_core::vault::CredentialVault::new(tpm_core::vault::WinVaultKeyring::production());
        vault
            .load_plan_credentials("xiaomi_mimo", mimo_account_id.as_deref())
            .map(|opt| opt.map(|c| c.secret_access_key))
            .map_err(|e| e.to_string())
    })
}

/// Validate hookup key & MiMo reuse guard without ever skipping official-domain or Vault checks.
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
                "拒绝在非小米官方 HTTPS 域名复用 MiMo 监控 Key。",
            );
            return false;
        }
        let key = match load_mimo_key() {
            Ok(Some(k)) if !k.trim().is_empty() => k,
            Ok(_) => {
                st.raise_validation_error(
                    EDIT_HOOK_KEY,
                    "未在 Windows 凭据管理器中找到小米 MiMo 监控 Key，请先在套餐页配置或手动填写。",
                );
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

/// Resolve effective hookup Base URL after applying any `xiaomi_mimo` region override.
pub(crate) fn resolve_effective_hookup_url(st: &SettingsState) -> String {
    if !st.hookup_region_override.is_empty() && st.hookup_provider == "xiaomi_mimo" {
        return crate::main_window::settings::page_hookup_adv::effective_hookup_base_url(
            &st.hookup_provider,
            &st.hookup_region_override,
            &st.hookup_base_url,
        );
    }
    st.hookup_base_url.clone()
}

/// Build the MiMo key-reuse confirmation disclosure line for the effective target origin.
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

#[inline(never)]
fn finish_hookup_apply(st: &mut SettingsState, badge: String, cli_label: &str) {
    let was_reuse = st.hookup_reuse_mimo_key;
    st.hookup_reuse_mimo_key = false;
    st.hookup_status_badge = badge;
    let tail = if was_reuse {
        "（出于安全，已自动关闭监控 Key 复用）"
    } else {
        ""
    };
    st.hookup_feedback = Some((format!("已写入 {cli_label} 配置。{tail}"), false));
}

#[inline(never)]
fn finish_hookup_restore(st: &mut SettingsState, cli_label: &str) {
    st.hookup_status_badge = "原生默认".to_string();
    st.hookup_feedback = Some((format!("已恢复 {cli_label} 默认。"), false));
}

#[inline(never)]
fn set_hookup_feedback(st: &mut SettingsState, msg: String, is_err: bool) {
    st.hookup_feedback = Some((msg, is_err));
}

#[inline(never)]
fn kv_line(k: &str, v: &str) -> String {
    let mut s = String::with_capacity(k.len() + 1 + v.len());
    s.push_str(k);
    s.push('=');
    s.push_str(v);
    s
}

#[inline(never)]
fn build_hookup_changes(
    prov_k: &str,
    prov_v: &str,
    url_k: &str,
    url_v: &str,
    model: &str,
    extra: Option<(&str, &str)>,
    reuse_note: Option<&str>,
) -> Vec<String> {
    let mut v = Vec::with_capacity(6);
    v.push(kv_line(prov_k, prov_v));
    v.push(kv_line(url_k, url_v));
    if let Some((ek, ev)) = extra {
        v.push(kv_line(ek, ev));
    }
    v.push(kv_line("model", model));
    if let Some(note) = reuse_note {
        v.push(note.to_string());
    }
    v
}

#[inline(never)]
fn resolve_mimo_label(st: &SettingsState) -> String {
    resolve_mimo_plan_account_id(st)
        .and_then(|id| st.plan_accounts.iter().find(|a| a.account_id == id))
        .map(|a| {
            let trimmed = a.label.trim();
            if trimmed.is_empty() {
                "小米 MiMo".to_string()
            } else {
                format!("小米 MiMo · {trimmed}")
            }
        })
        .unwrap_or_else(|| "小米 MiMo".to_string())
}

fn auth_style_for(st: &SettingsState, fallback: &str) -> String {
    if st.hookup_auth_style == "env_key" {
        "env_key"
    } else {
        fallback
    }
    .to_string()
}

/// Confirm dialogs #1, #2, #4 + real comment-preserving `tpm_core::hookup::*` writers.
#[inline(never)]
pub fn apply_hookup_action(st: &mut SettingsState, data_dir: &Path, owner: Hwnd) {
    if !st.validate_hookup_key() {
        return;
    }
    let effective_key = match load_mimo_hookup_key(st) {
        Ok(k) => k,
        Err(msg) => return set_hookup_feedback(st, msg, true),
    };
    let eff_url = resolve_effective_hookup_url(st);
    let home = user_home();
    let ts = now_secs();
    let caps = cli_capabilities(&st.hookup_cli);
    let non_official = is_non_official_https(&eff_url);
    let mimo_label = resolve_mimo_label(st);
    let reuse_note = mimo_reuse_disclosure(st, &mimo_label, &eff_url);
    let res: Result<Option<String>, String> = match st.hookup_cli.as_str() {
        "claude" => {
            let path = resolve_settings_path(None, &home);
            let mut changes = build_hookup_changes(
                "provider",
                &st.hookup_provider,
                "ANTHROPIC_BASE_URL",
                &eff_url,
                &st.hookup_model,
                None,
                reuse_note.as_deref(),
            );
            if non_official {
                changes.push("警告：非官方 HTTPS 或明文 HTTP 地址，请确认可信！".to_string());
            }
            if !confirm_modal(
                owner,
                &spec_confirm_claude_write(&path.display().to_string(), &changes),
            ) {
                return set_hookup_feedback(st, "已取消写入".to_string(), false);
            }
            let req = ClaudeApplyRequest {
                provider: st.hookup_provider.clone(),
                base_url: eff_url,
                model: st.hookup_model.clone(),
                api_key: effective_key,
                rewritten_from: None,
                base_url_verified: true,
                auto_mode_model: st.hookup_auto_mode_model.trim().to_string(),
                auto_mode_model_lightweight: false,
                subagent_model: st.hookup_subagent_model.trim().to_string(),
            };
            apply_claude_request(data_dir, &req, &path, ts, None)
                .map(|_| Some("已切源".to_string()))
                .map_err(|e| e.to_string())
        }
        "codex" => {
            let path = resolve_codex_config_path(None, &home);
            let wire_api = resolve_codex_wire_api(&st.hookup_provider, &eff_url);
            let mut prov_id = String::from("tpm-");
            prov_id.push_str(&st.hookup_provider);
            let mut changes = build_hookup_changes(
                "model_provider",
                &prov_id,
                "base_url",
                &eff_url,
                &st.hookup_model,
                Some(("wire_api", &wire_api)),
                None,
            );
            if non_official {
                changes.push("警告：非官方 HTTPS 或明文 HTTP 地址，请确认可信！".to_string());
            }
            if !confirm_modal(
                owner,
                &spec_confirm_codex_write(
                    &path.display().to_string(),
                    reuse_note.as_deref(),
                    &changes,
                ),
            ) {
                return set_hookup_feedback(st, "已取消写入".to_string(), false);
            }
            let req = CodexApplyRequest {
                provider: st.hookup_provider.clone(),
                provider_id: prov_id,
                provider_name: st.hookup_provider.clone(),
                base_url: eff_url,
                model: st.hookup_model.clone(),
                wire_api,
                auth_style: auth_style_for(st, "bearer"),
                api_key: effective_key,
                env_key: st.hookup_env_key.clone(),
                reasoning_effort: st.hookup_reasoning_effort.clone(),
                rewritten_from: None,
                base_url_verified: true,
            };
            apply_codex_request(data_dir, &path, &req, ts, None)
                .map(|_| None)
                .map_err(|e| e.to_string())
        }
        "hermes" => {
            let path = resolve_hermes_config_path_env(&home);
            let slug = hermes_provider_slug(&st.hookup_provider);
            let changes = build_hookup_changes(
                "provider",
                slug,
                "base_url",
                &eff_url,
                &st.hookup_model,
                Some(("api_mode", &st.hookup_api_mode)),
                reuse_note.as_deref(),
            );
            if !confirm_modal(
                owner,
                &spec_confirm_hookup_write(
                    caps.display_name,
                    &path.display().to_string(),
                    non_official,
                    &changes,
                ),
            ) {
                return set_hookup_feedback(st, "已取消写入".to_string(), false);
            }
            let req = HermesApplyRequest {
                provider: st.hookup_provider.clone(),
                slug: slug.to_string(),
                provider_name: st.hookup_provider.clone(),
                base_url: eff_url,
                model: st.hookup_model.clone(),
                api_mode: st.hookup_api_mode.clone(),
                auth_style: auth_style_for(st, "api_key"),
                api_key: effective_key,
                env_key: st.hookup_env_key.clone(),
                reasoning_effort: st.hookup_reasoning_effort.clone(),
                rewritten_from: None,
                base_url_verified: true,
            };
            apply_hermes_config(data_dir, &path, &req, ts, None)
                .map(|_| None)
                .map_err(|e| e.to_string())
        }
        "openclaw" => {
            let paths = match resolve_openclaw_paths_for_state(st, &home) {
                Ok(p) => p,
                Err(e) => return set_hookup_feedback(st, e, true),
            };
            let pid = openclaw_provider_id(&st.hookup_provider);
            let changes = build_hookup_changes(
                "provider",
                pid,
                "base_url",
                &eff_url,
                &st.hookup_model,
                Some(("api", &st.hookup_api_mode)),
                reuse_note.as_deref(),
            );
            if !confirm_modal(
                owner,
                &spec_confirm_hookup_write(
                    caps.display_name,
                    &paths.config_path.display().to_string(),
                    non_official,
                    &changes,
                ),
            ) {
                return set_hookup_feedback(st, "已取消写入".to_string(), false);
            }
            let req = build_openclaw_apply_request(st, eff_url, effective_key);
            apply_openclaw_config(data_dir, &paths, &req, ts, None)
                .map(|_| None)
                .map_err(|e| e.to_string())
        }
        _ => return,
    };
    match res {
        Ok(badge) => {
            let label = match st.hookup_cli.as_str() {
                "claude" => "Claude Code",
                "codex" => "Codex",
                "hermes" => "Hermes",
                _ => "OpenClaw",
            };
            let b = badge.unwrap_or_else(|| format_hookup_managed_status(&st.hookup_provider));
            finish_hookup_apply(st, b, label);
        }
        Err(e) => set_hookup_feedback(st, e, true),
    }
}

/// Confirm dialogs #3 & #5 + real restore defaults (Claude omitted by matrix).
#[inline(never)]
pub fn restore_hookup_action(st: &mut SettingsState, data_dir: &Path, owner: Hwnd) {
    let home = user_home();
    let ts = now_secs();
    match st.hookup_cli.as_str() {
        "codex" => {
            let path = resolve_codex_config_path(None, &home);
            if !confirm_modal(
                owner,
                &spec_confirm_codex_restore(&path.display().to_string()),
            ) {
                st.hookup_feedback = Some(("已取消恢复".to_string(), false));
                return;
            }
            match restore_codex_openai_default(data_dir, &path, ts, None) {
                Ok(_) => finish_hookup_restore(st, "Codex OpenAI"),
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "hermes" => {
            let path = resolve_hermes_config_path_env(&home);
            if !confirm_modal(
                owner,
                &spec_confirm_hookup_restore("Hermes", &path.display().to_string()),
            ) {
                st.hookup_feedback = Some(("已取消恢复".to_string(), false));
                return;
            }
            match restore_hermes_default(data_dir, &path, ts, None) {
                Ok(_) => finish_hookup_restore(st, "Hermes"),
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "openclaw" => {
            let paths = match resolve_openclaw_paths_for_state(st, &home) {
                Ok(p) => p,
                Err(e) => {
                    st.hookup_feedback = Some((e, true));
                    return;
                }
            };
            if !confirm_modal(
                owner,
                &spec_confirm_hookup_restore("OpenClaw", &paths.config_path.display().to_string()),
            ) {
                st.hookup_feedback = Some(("已取消恢复".to_string(), false));
                return;
            }
            match restore_openclaw_default(data_dir, &paths, ts, None) {
                Ok(_) => finish_hookup_restore(st, "OpenClaw"),
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        _ => {}
    }
}

fn format_hookup_managed_status(provider: &str) -> String {
    let prov_label = crate::main_window::settings::friendly_provider_label(provider);
    format!("已托管 · {prov_label}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hookup_managed_status_uses_friendly_label_without_underscores() {
        for id in ["xiaomi_mimo", "volcengine", "bailian", "custom_provider"] {
            let s = format_hookup_managed_status(id);
            assert!(s.starts_with("已托管 · "), "unexpected status: {s}");
            assert!(!s.contains('_'), "raw underscore leaked for {id}: {s}");
        }
    }
}
