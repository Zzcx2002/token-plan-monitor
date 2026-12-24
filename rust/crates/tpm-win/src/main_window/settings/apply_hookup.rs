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
    apply_hermes_config, hermes_provider_slug, resolve_hermes_config_path, restore_hermes_default,
    HermesApplyRequest,
};
use tpm_core::hookup::openclaw_cli::{
    openclaw_provider_id, resolve_openclaw_paths, OpenClawApplyRequest,
};
use tpm_core::hookup::openclaw_io::{apply_openclaw_config, restore_openclaw_default};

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

const OPENCLAW_DEFAULT_AGENT_ID: &str = "main";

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

/// Resolve the target `xiaomi_mimo` plan account ID (selected -> first enabled -> legacy `None`).
pub fn resolve_mimo_plan_account_id(st: &SettingsState) -> Option<String> {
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

/// Confirm dialogs #1, #2, #4 + real comment-preserving `tpm_core::hookup::*` writers.
#[inline(never)]
pub fn apply_hookup_action(st: &mut SettingsState, data_dir: &Path, owner: Hwnd) {
    if !st.validate_hookup_key() {
        return;
    }
    let effective_key = match load_mimo_hookup_key(st) {
        Ok(k) => k,
        Err(msg) => {
            st.hookup_feedback = Some((msg, true));
            return;
        }
    };
    let st_effective_url = resolve_effective_hookup_url(st);
    let home = user_home();
    let ts = now_secs();
    let caps = cli_capabilities(&st.hookup_cli);
    let non_official = is_non_official_https(&st_effective_url);
    let mimo_label = resolve_mimo_plan_account_id(st)
        .and_then(|id| st.plan_accounts.iter().find(|a| a.account_id == id))
        .map(|a| {
            if a.label.trim().is_empty() {
                "小米 MiMo".to_string()
            } else {
                format!("小米 MiMo · {}", a.label.trim())
            }
        })
        .unwrap_or_else(|| "小米 MiMo".to_string());
    let reuse_disclosure = mimo_reuse_disclosure(st, &mimo_label, &st_effective_url);
    let reuse_cleared_suffix = "（出于安全，已自动关闭监控 Key 复用）";

    match st.hookup_cli.as_str() {
        "claude" => {
            let path = resolve_settings_path(None, &home);
            let mut changes = vec![
                format!("provider={}", st.hookup_provider),
                format!("ANTHROPIC_BASE_URL={st_effective_url}"),
                format!("model={}", st.hookup_model),
            ];
            if let Some(ref note) = reuse_disclosure {
                changes.push(note.clone());
            }
            if non_official {
                let mut warned = changes.clone();
                warned.push("警告：非官方 HTTPS 或明文 HTTP 地址，请确认可信！".to_string());
                if !confirm_modal(
                    owner,
                    &spec_confirm_claude_write(&path.display().to_string(), &warned),
                ) {
                    st.hookup_feedback = Some(("已取消写入".to_string(), false));
                    return;
                }
            } else if !confirm_modal(
                owner,
                &spec_confirm_claude_write(&path.display().to_string(), &changes),
            ) {
                st.hookup_feedback = Some(("已取消写入".to_string(), false));
                return;
            }
            let req = ClaudeApplyRequest {
                provider: st.hookup_provider.clone(),
                base_url: st_effective_url.clone(),
                model: st.hookup_model.clone(),
                api_key: effective_key,
                rewritten_from: None,
                base_url_verified: true,
                auto_mode_model: st.hookup_auto_mode_model.trim().to_string(),
                auto_mode_model_lightweight: false,
                subagent_model: st.hookup_subagent_model.trim().to_string(),
            };
            match apply_claude_request(data_dir, &req, &path, ts, None) {
                Ok(_) => {
                    let was_reuse = st.hookup_reuse_mimo_key;
                    st.hookup_reuse_mimo_key = false;
                    st.hookup_status_badge = "已切源".to_string();
                    let tail = if was_reuse { reuse_cleared_suffix } else { "" };
                    st.hookup_feedback = Some((format!("已写入 Claude Code 配置。{tail}"), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "codex" => {
            let path = resolve_codex_config_path(None, &home);
            let reuse_note = reuse_disclosure.clone();
            let wire_api = resolve_codex_wire_api(&st.hookup_provider, &st.hookup_base_url);
            let mut changes = vec![
                format!("model_provider=tpm-{}", st.hookup_provider),
                format!("base_url={st_effective_url}"),
                format!("wire_api={wire_api}"),
                format!("model={}", st.hookup_model),
            ];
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
                st.hookup_feedback = Some(("已取消写入".to_string(), false));
                return;
            }
            let req = CodexApplyRequest {
                provider: st.hookup_provider.clone(),
                provider_id: format!("tpm-{}", st.hookup_provider),
                provider_name: st.hookup_provider.clone(),
                base_url: st_effective_url.clone(),
                model: st.hookup_model.clone(),
                wire_api,
                auth_style: if st.hookup_auth_style == "env_key" {
                    "env_key".to_string()
                } else {
                    "bearer".to_string()
                },
                api_key: effective_key,
                env_key: st.hookup_env_key.clone(),
                reasoning_effort: st.hookup_reasoning_effort.clone(),
                rewritten_from: None,
                base_url_verified: true,
            };
            match apply_codex_request(data_dir, &path, &req, ts, None) {
                Ok(_) => {
                    let was_reuse = st.hookup_reuse_mimo_key;
                    st.hookup_reuse_mimo_key = false;
                    let prov_label =
                        crate::main_window::settings::friendly_provider_label(&st.hookup_provider);
                    st.hookup_status_badge = format!("已托管 · {prov_label}");
                    let tail = if was_reuse { reuse_cleared_suffix } else { "" };
                    st.hookup_feedback = Some((format!("已写入 Codex 配置。{tail}"), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "hermes" => {
            let local_app = std::env::var("LOCALAPPDATA").ok();
            let path = resolve_hermes_config_path(None, local_app.as_deref(), &home, cfg!(windows));
            let slug = hermes_provider_slug(&st.hookup_provider);
            let mut changes = vec![
                format!("provider={slug}"),
                format!("base_url={st_effective_url}"),
                format!("model={}", st.hookup_model),
                format!("api_mode={}", st.hookup_api_mode),
            ];
            if let Some(ref note) = reuse_disclosure {
                changes.push(note.clone());
            }
            if !confirm_modal(
                owner,
                &spec_confirm_hookup_write(
                    caps.display_name,
                    &path.display().to_string(),
                    non_official,
                    &changes,
                ),
            ) {
                st.hookup_feedback = Some(("已取消写入".to_string(), false));
                return;
            }
            let req = HermesApplyRequest {
                provider: st.hookup_provider.clone(),
                slug: slug.to_string(),
                provider_name: st.hookup_provider.clone(),
                base_url: st_effective_url.clone(),
                model: st.hookup_model.clone(),
                api_mode: st.hookup_api_mode.clone(),
                auth_style: if st.hookup_auth_style == "env_key" {
                    "env_key".to_string()
                } else {
                    "api_key".to_string()
                },
                api_key: effective_key,
                env_key: st.hookup_env_key.clone(),
                reasoning_effort: st.hookup_reasoning_effort.clone(),
                rewritten_from: None,
                base_url_verified: true,
            };
            match apply_hermes_config(data_dir, &path, &req, ts, None) {
                Ok(_) => {
                    let was_reuse = st.hookup_reuse_mimo_key;
                    st.hookup_reuse_mimo_key = false;
                    st.hookup_status_badge = format!("已托管 · {slug}");
                    let tail = if was_reuse { reuse_cleared_suffix } else { "" };
                    st.hookup_feedback = Some((format!("已写入 Hermes 配置。{tail}"), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "openclaw" => {
            let paths =
                match resolve_openclaw_paths(None, None, None, &home, OPENCLAW_DEFAULT_AGENT_ID) {
                    Ok(p) => p,
                    Err(e) => {
                        st.hookup_feedback = Some((e.to_string(), true));
                        return;
                    }
                };
            let pid = openclaw_provider_id(&st.hookup_provider);
            let mut changes = vec![
                format!("provider={pid}"),
                format!("base_url={st_effective_url}"),
                format!("model={}", st.hookup_model),
                format!("api={}", st.hookup_api_mode),
            ];
            if let Some(ref note) = reuse_disclosure {
                changes.push(note.clone());
            }
            if !confirm_modal(
                owner,
                &spec_confirm_hookup_write(
                    caps.display_name,
                    &paths.config_path.display().to_string(),
                    non_official,
                    &changes,
                ),
            ) {
                st.hookup_feedback = Some(("已取消写入".to_string(), false));
                return;
            }
            let req = OpenClawApplyRequest {
                provider: st.hookup_provider.clone(),
                provider_id: pid.to_string(),
                provider_name: st.hookup_provider.clone(),
                base_url: st_effective_url.clone(),
                model: st.hookup_model.clone(),
                api: st.hookup_api_mode.clone(),
                auth_style: if st.hookup_auth_style == "env_key" {
                    "env_key".to_string()
                } else {
                    "api_key".to_string()
                },
                api_key: effective_key,
                env_key: st.hookup_env_key.clone(),
                agent_id: OPENCLAW_DEFAULT_AGENT_ID.to_string(),
                rewritten_from: None,
                base_url_verified: true,
            };
            match apply_openclaw_config(data_dir, &paths, &req, ts, None) {
                Ok(_) => {
                    let was_reuse = st.hookup_reuse_mimo_key;
                    st.hookup_reuse_mimo_key = false;
                    st.hookup_status_badge = format!("已托管 · {pid}");
                    let tail = if was_reuse { reuse_cleared_suffix } else { "" };
                    st.hookup_feedback = Some((format!("已写入 OpenClaw 配置。{tail}"), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        _ => {}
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
                Ok(_) => {
                    st.hookup_status_badge = "原生默认".to_string();
                    st.hookup_feedback = Some(("已恢复 Codex OpenAI 默认。".to_string(), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "hermes" => {
            let local_app = std::env::var("LOCALAPPDATA").ok();
            let path = resolve_hermes_config_path(None, local_app.as_deref(), &home, cfg!(windows));
            if !confirm_modal(
                owner,
                &spec_confirm_hookup_restore("Hermes", &path.display().to_string()),
            ) {
                st.hookup_feedback = Some(("已取消恢复".to_string(), false));
                return;
            }
            match restore_hermes_default(data_dir, &path, ts, None) {
                Ok(_) => {
                    st.hookup_status_badge = "原生默认".to_string();
                    st.hookup_feedback = Some(("已恢复 Hermes 默认。".to_string(), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "openclaw" => {
            let paths =
                match resolve_openclaw_paths(None, None, None, &home, OPENCLAW_DEFAULT_AGENT_ID) {
                    Ok(p) => p,
                    Err(e) => {
                        st.hookup_feedback = Some((e.to_string(), true));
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
                Ok(_) => {
                    st.hookup_status_badge = "原生默认".to_string();
                    st.hookup_feedback = Some(("已恢复 OpenClaw 默认。".to_string(), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        _ => {}
    }
}
