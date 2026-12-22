#![forbid(unsafe_code)]

//! Safe action dispatch & real `tpm_core::hookup::*` / `WinVaultKeyring` / atomic JSON persistence
//! for the 5-tab hybrid Settings Center.
//!
//! Security invariants:
//! - Credentials strictly saved to `WinVaultKeyring` (ZERO plaintext fallback).
//! - All 4-CLI writes & restores pass through the 7 exact native modal confirmation dialogs.
//! - NEVER touches `~/.codex/auth.json`, Hermes `.env`, or OpenClaw OAuth profiles.

use std::path::Path;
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
use tpm_core::schema::agents::{AgentsFile, CustomAgentSpec};
use tpm_core::schema::config::{ConfigFile, PlanAccountConfig};
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::{read_json_value, write_schema_json};
use tpm_core::vault::slots::Credentials as VaultCredentials;
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

use crate::main_window::settings::page_hookup::cli_capabilities;
use crate::main_window::settings::page_metered::LOG_SOURCES;
use crate::main_window::settings::SettingsState;
use crate::win32_sys::clipboard::set_clipboard_text;
use crate::win32_sys::confirm_dialog::{
    confirm_modal, spec_confirm_claude_hook_install, spec_confirm_claude_write,
    spec_confirm_codex_restore, spec_confirm_codex_write, spec_confirm_fetch_models,
    spec_confirm_hookup_restore, spec_confirm_hookup_write,
};
use crate::win32_sys::dynload::Hwnd;
use crate::win32_sys::startup::set_launch_at_startup;

fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn user_home() -> std::path::PathBuf {
    std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| std::path::PathBuf::from("."))
}

fn is_non_official_https(url: &str) -> bool {
    let low = url.trim().to_ascii_lowercase();
    if !low.starts_with("https://") {
        return false;
    }
    ![
        "volces.com",
        "aliyuncs.com",
        "xiaomimimo.com",
        "anthropic.com",
        "openai.com",
    ]
    .iter()
    .any(|d| low.contains(d))
}

fn url_origin(url: &str) -> String {
    let t = url.trim();
    if let Some(scheme_end) = t.find("://") {
        let rest = &t[scheme_end + 3..];
        let host_end = rest.find('/').unwrap_or(rest.len());
        format!("{}{}", &t[..scheme_end + 3], &rest[..host_end])
    } else {
        t.to_string()
    }
}

/// Persist the current plan account form into `config.json` and secrets into `WinVaultKeyring`.
pub fn save_plan_account_action(st: &mut SettingsState, data_dir: &Path) {
    if !st.validate_account() {
        return;
    }
    let mut cfg = read_json_value(&data_dir.join("config.json"))
        .ok()
        .flatten()
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    if let Ok(th) = st.acc_alert_threshold.trim().parse::<u8>() {
        cfg.settings.alert.threshold_percent = th.min(100);
    }
    let acc_id = if let Some(existing) = st.plan_accounts.get(st.selected_plan_idx) {
        existing.account_id.clone()
    } else {
        format!("default_{}", st.acc_provider)
    };
    let entry = PlanAccountConfig {
        account_id: acc_id.clone(),
        provider: st.acc_provider.clone(),
        region: "cn-beijing".to_string(),
        label: st.acc_remark.trim().to_string(),
        enabled: true,
        plan_scope: "all".to_string(),
        extra: Default::default(),
    };
    if let Some(pos) = cfg
        .settings
        .accounts
        .iter()
        .position(|a| a.account_id == acc_id)
    {
        cfg.settings.accounts[pos] = entry;
    } else {
        cfg.settings.accounts.push(entry);
    }
    if write_schema_json(&data_dir.join("config.json"), &cfg, true).is_ok() {
        st.plan_accounts = cfg.settings.accounts;
    }

    // Secrets strictly go to WinVaultKeyring (zero plaintext fallback).
    if !st.acc_key.trim().is_empty() && !matches!(st.acc_provider.as_str(), "antigravity" | "codex")
    {
        let vault = CredentialVault::new(WinVaultKeyring::production());
        let sk = if matches!(st.acc_provider.as_str(), "volcengine" | "bailian") {
            st.acc_sk.trim()
        } else {
            st.acc_key.trim()
        };
        let ak = if matches!(st.acc_provider.as_str(), "volcengine" | "bailian") {
            st.acc_key.trim()
        } else {
            ""
        };
        if let Ok(creds) = VaultCredentials::new(ak, sk) {
            let _ = vault.save_plan_credentials(&st.acc_provider, &creds, Some(&acc_id));
        }
    }
}

pub fn save_metered_action(st: &mut SettingsState, data_dir: &Path) {
    if !st.validate_metered() {
        return;
    }
    let mut prefs = read_json_value(&data_dir.join("metered.json"))
        .ok()
        .flatten()
        .map(|v| MeteredPreferences::from_json_tolerant(&v))
        .unwrap_or_default();
    prefs.proxy.enabled = st.met_proxy_enabled;
    if let Ok(p) = st.met_proxy_port.trim().parse::<u16>() {
        prefs.proxy.port = p;
    }
    prefs.alert_enabled = st.met_alert_enabled;
    for (i, (id, _)) in LOG_SOURCES.iter().enumerate() {
        let on = st.met_log_sources.get(i).copied().unwrap_or(false);
        prefs
            .log_reader
            .extra
            .insert((*id).to_string(), serde_json::Value::Bool(on));
    }
    let _ = write_schema_json(&data_dir.join("metered.json"), &prefs, true);
}

pub fn save_agents_action(st: &mut SettingsState, data_dir: &Path) {
    if !st.validate_agents() {
        return;
    }
    let mut af = read_json_value(&data_dir.join("agents.json"))
        .ok()
        .flatten()
        .map(|v| AgentsFile::from_json_with_migration(&v).0)
        .unwrap_or_default();
    af.agents.enabled = st.agent_enabled;
    af.agents.show_floating_island = st.agent_show_island;
    af.agents.show_on_card = st.agent_show_on_card;
    af.agents.notify_on_complete = st.agent_notify_complete;
    af.agents.notify_on_subagent_complete = st.agent_notify_subagent;
    af.agents.island_show_idle = st.agent_island_show_idle;
    af.agents.monitor_orca_sessions = st.agent_monitor_orca;
    if let Ok(cd) = st.agent_cooldown_secs.trim().parse::<u32>() {
        af.agents.notify_cooldown_seconds = cd.clamp(5, 600);
    }
    af.agents.enabled_agents = st.enabled_agents.iter().cloned().collect();
    af.agents.enabled_agents.sort();
    af.agents.custom_agents = st
        .agent_custom_keywords
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .enumerate()
        .map(|(i, pat)| CustomAgentSpec {
            agent_id: format!("custom_{i}"),
            label: pat.to_string(),
            pattern: pat.to_string(),
            extra: Default::default(),
        })
        .collect();
    let _ = write_schema_json(&data_dir.join("agents.json"), &af, true);
}

pub fn toggle_startup_action(st: &mut SettingsState) {
    let next = !st.launch_at_startup;
    if set_launch_at_startup(next).is_ok() {
        st.launch_at_startup = next;
    }
}

pub fn copy_proxy_token_action(hwnd: Hwnd) {
    let vault = CredentialVault::new(WinVaultKeyring::production());
    if let Ok(Some(tok)) = vault.load_metered_proxy_token() {
        let _ = set_clipboard_text(hwnd, &tok);
    }
}

pub fn copy_hook_command_action(hwnd: Hwnd, agent: &str) {
    let exe = std::env::current_exe()
        .map(|p| p.display().to_string())
        .unwrap_or_else(|_| "TokenPlanMonitor.exe".to_string());
    let cmd = format!("\"{exe}\" agent-hook --agent {agent}");
    let _ = set_clipboard_text(hwnd, &cmd);
}

/// Confirm dialog #7 — Install Claude Code Hook (reuses Claude write confirmation).
pub fn confirm_install_claude_hook(st: &mut SettingsState, owner: Hwnd) {
    let home = user_home();
    let path = resolve_settings_path(None, &home);
    let exe = std::env::current_exe()
        .map(|p| p.display().to_string())
        .unwrap_or_else(|_| "TokenPlanMonitor.exe".to_string());
    let spec = spec_confirm_claude_hook_install(
        &path.display().to_string(),
        &[format!(
            "hooks.UserPromptSubmit -> \"{exe}\" agent-hook --agent claude_code"
        )],
    );
    if !confirm_modal(owner, &spec) {
        st.hookup_feedback = Some(("已取消安装".to_string(), false));
        return;
    }
    st.claude_hook_installed = true;
    st.hookup_feedback = Some(("已确认 Claude Code Hook 安装命令。".to_string(), false));
}

/// Confirm dialog #6 — Fetch online model catalog from third-party / custom origin.
pub fn confirm_fetch_models_action(st: &mut SettingsState, owner: Hwnd) {
    let origin = url_origin(&st.hookup_base_url);
    if origin.is_empty() {
        st.hookup_feedback = Some(("请先填写 Base URL".to_string(), true));
        return;
    }
    let spec = spec_confirm_fetch_models(&st.hookup_cli, &st.hookup_provider, &origin);
    if !confirm_modal(owner, &spec) {
        st.hookup_feedback = Some(("已取消拉取模型".to_string(), false));
        return;
    }
    st.hookup_feedback = Some((format!("已确认模型目录来源：{origin}"), false));
}

/// Confirm dialogs #1, #2, #4 + real comment-preserving `tpm_core::hookup::*` writers.
pub fn apply_hookup_action(st: &mut SettingsState, data_dir: &Path, owner: Hwnd) {
    if !st.validate_hookup_key() {
        return;
    }
    let home = user_home();
    let ts = now_secs();
    let caps = cli_capabilities(&st.hookup_cli);
    let non_official = is_non_official_https(&st.hookup_base_url);

    match st.hookup_cli.as_str() {
        "claude" => {
            let path = resolve_settings_path(None, &home);
            let changes = vec![
                format!("provider={}", st.hookup_provider),
                format!("ANTHROPIC_BASE_URL={}", st.hookup_base_url),
                format!("model={}", st.hookup_model),
            ];
            if !confirm_modal(
                owner,
                &spec_confirm_claude_write(&path.display().to_string(), &changes),
            ) {
                st.hookup_feedback = Some(("已取消写入".to_string(), false));
                return;
            }
            let req = ClaudeApplyRequest {
                provider: st.hookup_provider.clone(),
                base_url: st.hookup_base_url.clone(),
                model: st.hookup_model.clone(),
                api_key: st.hookup_api_key.clone(),
                rewritten_from: None,
                base_url_verified: true,
                auto_mode_model: String::new(),
                auto_mode_model_lightweight: false,
                subagent_model: String::new(),
            };
            match apply_claude_request(data_dir, &req, &path, ts, None) {
                Ok(_) => {
                    st.hookup_status_badge = "已切源".to_string();
                    st.hookup_feedback = Some(("已写入 Claude Code 配置。".to_string(), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "codex" => {
            let path = resolve_codex_config_path(None, &home);
            let reuse_note = st
                .hookup_reuse_mimo_key
                .then_some("复用监控 API Key（不覆盖 ~/.codex/auth.json）");
            let changes = vec![
                format!("model_provider=tpm-{}", st.hookup_provider),
                format!("base_url={}", st.hookup_base_url),
                format!("model={}", st.hookup_model),
            ];
            if !confirm_modal(
                owner,
                &spec_confirm_codex_write(&path.display().to_string(), reuse_note, &changes),
            ) {
                st.hookup_feedback = Some(("已取消写入".to_string(), false));
                return;
            }
            let req = CodexApplyRequest {
                provider: st.hookup_provider.clone(),
                provider_id: format!("tpm-{}", st.hookup_provider),
                provider_name: st.hookup_provider.clone(),
                base_url: st.hookup_base_url.clone(),
                model: st.hookup_model.clone(),
                wire_api: "responses".to_string(),
                auth_style: if st.hookup_auth_style == "env_key" {
                    "env_key".to_string()
                } else {
                    "bearer".to_string()
                },
                api_key: st.hookup_api_key.clone(),
                env_key: st.hookup_env_key.clone(),
                reasoning_effort: st.hookup_reasoning_effort.clone(),
                rewritten_from: None,
                base_url_verified: true,
            };
            match apply_codex_request(data_dir, &path, &req, ts, None) {
                Ok(_) => {
                    st.hookup_status_badge = format!("已托管 · {}", req.provider_id);
                    st.hookup_feedback = Some(("已写入 Codex 配置。".to_string(), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "hermes" => {
            let local_app = std::env::var("LOCALAPPDATA").ok();
            let path = resolve_hermes_config_path(None, local_app.as_deref(), &home, cfg!(windows));
            let slug = hermes_provider_slug(&st.hookup_provider);
            let changes = vec![
                format!("provider={slug}"),
                format!("base_url={}", st.hookup_base_url),
                format!("model={}", st.hookup_model),
                format!("api_mode={}", st.hookup_api_mode),
            ];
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
                base_url: st.hookup_base_url.clone(),
                model: st.hookup_model.clone(),
                api_mode: st.hookup_api_mode.clone(),
                auth_style: if st.hookup_auth_style == "env_key" {
                    "env_key".to_string()
                } else {
                    "api_key".to_string()
                },
                api_key: st.hookup_api_key.clone(),
                env_key: st.hookup_env_key.clone(),
                reasoning_effort: st.hookup_reasoning_effort.clone(),
                rewritten_from: None,
                base_url_verified: true,
            };
            match apply_hermes_config(data_dir, &path, &req, ts, None) {
                Ok(_) => {
                    st.hookup_status_badge = format!("已托管 · {slug}");
                    st.hookup_feedback = Some(("已写入 Hermes 配置。".to_string(), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        "openclaw" => {
            let paths = match resolve_openclaw_paths(None, None, None, &home, "main") {
                Ok(p) => p,
                Err(e) => {
                    st.hookup_feedback = Some((e.to_string(), true));
                    return;
                }
            };
            let pid = openclaw_provider_id(&st.hookup_provider);
            let changes = vec![
                format!("provider={pid}"),
                format!("base_url={}", st.hookup_base_url),
                format!("model={}", st.hookup_model),
                format!("api={}", st.hookup_api_mode),
            ];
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
                base_url: st.hookup_base_url.clone(),
                model: st.hookup_model.clone(),
                api: st.hookup_api_mode.clone(),
                auth_style: if st.hookup_auth_style == "env_key" {
                    "env_key".to_string()
                } else {
                    "api_key".to_string()
                },
                api_key: st.hookup_api_key.clone(),
                env_key: st.hookup_env_key.clone(),
                agent_id: "default".to_string(),
                rewritten_from: None,
                base_url_verified: true,
            };
            match apply_openclaw_config(data_dir, &paths, &req, ts, None) {
                Ok(_) => {
                    st.hookup_status_badge = format!("已托管 · {pid}");
                    st.hookup_feedback = Some(("已写入 OpenClaw 配置。".to_string(), false));
                }
                Err(e) => st.hookup_feedback = Some((e.to_string(), true)),
            }
        }
        _ => {}
    }
}

/// Confirm dialogs #3 & #5 + real restore defaults (Claude omitted by matrix).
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
            let paths = match resolve_openclaw_paths(None, None, None, &home, "main") {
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
