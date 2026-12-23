#![forbid(unsafe_code)]

//! Safe action dispatch for Settings pages 1–4 (`WinVaultKeyring` + atomic JSON persistence).
//! 4-CLI hookup apply/restore lives in `apply_hookup.rs` (re-exported here).
//!
//! Security invariants:
//! - Credentials strictly saved to `WinVaultKeyring` (ZERO plaintext fallback).
//! - Vault and atomic JSON write errors are ALWAYS surfaced in `st.status_feedback`.

use std::path::Path;

use tpm_core::hookup::claude_code::resolve_settings_path;
use tpm_core::schema::agents::{AgentsFile, CustomAgentSpec};
use tpm_core::schema::config::{ConfigFile, PlanAccountConfig};
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::{read_json_value, write_schema_json};
use tpm_core::vault::slots::Credentials as VaultCredentials;
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

pub use crate::main_window::settings::apply_hookup::{apply_hookup_action, restore_hookup_action};
use crate::main_window::settings::page_metered::LOG_SOURCES;
use crate::main_window::settings::security::{
    install_claude_hook_file, is_non_official_https, remove_claude_hook_file, safe_url_origin,
};
use crate::main_window::settings::{AgentProbeEntry, SettingsState};
use crate::win32_sys::clipboard::set_clipboard_text;
use crate::win32_sys::confirm_dialog::{
    confirm_modal, spec_confirm_claude_hook_install, spec_confirm_delete_plan_account,
    spec_confirm_fetch_models,
};
use crate::win32_sys::dynload::Hwnd;
use crate::win32_sys::startup::set_launch_at_startup;

fn user_home() -> std::path::PathBuf {
    std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| std::path::PathBuf::from("."))
}

pub fn save_plan_account_action(st: &mut SettingsState, data_dir: &Path) -> bool {
    save_plan_account_with(st, data_dir, |prov, ak, sk, id| {
        let vault = CredentialVault::new(WinVaultKeyring::production());
        let creds = VaultCredentials::new(ak, sk).map_err(|e| e.to_string())?;
        vault
            .save_plan_credentials(prov, &creds, Some(id))
            .map_err(|e| e.to_string())
    })
}

pub fn save_plan_account_with<F>(st: &mut SettingsState, data_dir: &Path, save_cred: F) -> bool
where
    F: FnOnce(&str, &str, &str, &str) -> Result<(), String>,
{
    if !st.validate_account() {
        return false;
    }
    let mut cfg = read_json_value(&data_dir.join("config.json"))
        .ok()
        .flatten()
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    if let Ok(th) = st.acc_alert_threshold.trim().parse::<u8>() {
        cfg.settings.alert.threshold_percent = th.min(100);
    }
    let existing = st.plan_accounts.get(st.selected_plan_idx);
    let acc_id = if let Some(ex) = existing {
        ex.account_id.clone()
    } else {
        let default_id = format!("default_{}", st.acc_provider);
        if cfg
            .settings
            .accounts
            .iter()
            .any(|a| a.account_id == default_id)
        {
            let suffix = uuid::Uuid::new_v4().simple().to_string();
            format!("{}_{}", st.acc_provider, &suffix[..8])
        } else {
            default_id
        }
    };
    let mut extra = existing.map(|e| e.extra.clone()).unwrap_or_default();
    let base_url = st.acc_base_url.trim();
    if base_url.is_empty() {
        extra.remove("base_url");
    } else {
        extra.insert("base_url".to_string(), serde_json::json!(base_url));
    }
    if let Ok(interval) = st.acc_poll_interval.trim().parse::<u32>() {
        extra.insert(
            "poll_interval_seconds".to_string(),
            serde_json::json!(interval.max(15)),
        );
    }
    extra.insert(
        "notify_enabled".to_string(),
        serde_json::Value::Bool(st.acc_notify_enabled),
    );
    let region = if !st.acc_region.trim().is_empty() {
        st.acc_region.trim().to_string()
    } else {
        existing
            .map(|e| e.region.clone())
            .filter(|r| !r.is_empty())
            .unwrap_or_else(|| {
                tpm_core::schema::config::default_region_for_provider(&st.acc_provider).to_string()
            })
    };
    let plan_scope = if !st.acc_plan_scope.trim().is_empty() {
        st.acc_plan_scope.trim().to_string()
    } else {
        existing
            .map(|e| e.plan_scope.clone())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "all".to_string())
    };
    let enabled = existing.map(|e| e.enabled).unwrap_or(true);
    let entry = PlanAccountConfig {
        account_id: acc_id.clone(),
        provider: st.acc_provider.clone(),
        region,
        label: st.acc_remark.trim().to_string(),
        enabled,
        plan_scope,
        extra,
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

    // Secrets strictly go to WinVaultKeyring BEFORE committing config.json (zero orphan account).
    if !st.acc_key.trim().is_empty() && !matches!(st.acc_provider.as_str(), "antigravity" | "codex")
    {
        let (ak, sk) = if matches!(st.acc_provider.as_str(), "volcengine" | "bailian") {
            (st.acc_key.trim(), st.acc_sk.trim())
        } else {
            // Single-key providers (e.g. xiaomi_mimo) store the key in `secret_access_key`
            // with a non-empty marker in `access_key_id` so Credentials::new succeeds.
            ("token_plan", st.acc_key.trim())
        };
        if let Err(e) = save_cred(&st.acc_provider, ak, sk, &acc_id) {
            st.status_feedback = Some((format!("保存凭据至 Windows 凭据管理器失败：{e}"), true));
            return false;
        }
    }
    if let Err(e) = write_schema_json(&data_dir.join("config.json"), &cfg, true) {
        st.status_feedback = Some((format!("保存 config.json 失败：{e}"), true));
        return false;
    }
    if let Some(pos) = cfg
        .settings
        .accounts
        .iter()
        .position(|a| a.account_id == acc_id)
    {
        st.selected_plan_idx = pos;
    }
    st.plan_accounts = cfg.settings.accounts;
    st.acc_key.clear();
    st.acc_sk.clear();
    st.status_feedback = Some(("账号配置与凭据已安全保存。".to_string(), false));
    true
}

pub fn delete_plan_account_action(st: &mut SettingsState, data_dir: &Path, owner: Hwnd) -> bool {
    let Some(target) = st.plan_accounts.get(st.selected_plan_idx).cloned() else {
        st.status_feedback = Some(("未选中可删除的套餐账号。".to_string(), true));
        return false;
    };
    if !confirm_modal(
        owner,
        &spec_confirm_delete_plan_account(&target.provider, &target.label),
    ) {
        st.status_feedback = Some(("已取消删除".to_string(), false));
        return false;
    }
    delete_plan_account_with(st, data_dir, |prov, id| {
        let vault = CredentialVault::new(WinVaultKeyring::production());
        let include_legacy = id == format!("default_{prov}");
        vault
            .delete_plan_credentials(prov, id, include_legacy)
            .map_err(|e| e.to_string())
    })
}

pub fn delete_plan_account_with<F>(st: &mut SettingsState, data_dir: &Path, delete_cred: F) -> bool
where
    F: FnOnce(&str, &str) -> Result<(), String>,
{
    let Some(target) = st.plan_accounts.get(st.selected_plan_idx).cloned() else {
        st.status_feedback = Some(("未选中可删除的套餐账号。".to_string(), true));
        return false;
    };
    let mut cfg = read_json_value(&data_dir.join("config.json"))
        .ok()
        .flatten()
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    cfg.settings
        .accounts
        .retain(|a| a.account_id != target.account_id);
    if let Err(e) = write_schema_json(&data_dir.join("config.json"), &cfg, true) {
        st.status_feedback = Some((format!("删除账号更新 config.json 失败：{e}"), true));
        return false;
    }
    st.plan_accounts = cfg.settings.accounts;
    st.selected_plan_idx = st.selected_plan_idx.saturating_sub(1);
    if let Err(e) = delete_cred(&target.provider, &target.account_id) {
        st.status_feedback = Some((format!("账号已移除，但清理凭据失败：{e}"), true));
        return false;
    }
    st.status_feedback = Some(("已删除套餐账号并清理凭据。".to_string(), false));
    true
}

pub fn save_metered_action(st: &mut SettingsState, data_dir: &Path) -> bool {
    if !st.validate_metered() {
        return false;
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
    crate::main_window::settings::page_metered_adv::apply_metered_adv_fields(st, &mut prefs);
    for ui_acc in &st.metered_accounts {
        if let Some(dst) = prefs
            .accounts
            .iter_mut()
            .find(|a| a.account_id == ui_acc.account_id)
        {
            dst.enabled = ui_acc.enabled;
        }
    }
    for (i, (id, _)) in LOG_SOURCES.iter().enumerate() {
        let on = st.met_log_sources.get(i).copied().unwrap_or(false);
        match *id {
            "claude_code" => prefs.log_reader.claude_enabled = on,
            "codex" => prefs.log_reader.codex_enabled = on,
            "antigravity" => prefs.log_reader.antigravity_enabled = on,
            "mimo_code" => prefs.log_reader.mimocode_enabled = on,
            "opencode" => prefs.log_reader.opencode_enabled = on,
            "hermes" => prefs.log_reader.hermes_enabled = on,
            "openclaw" => prefs.log_reader.openclaw_enabled = on,
            _ => {}
        }
    }
    for (key, val) in [
        ("default_daily_budget", st.met_daily_budget.trim()),
        ("default_monthly_budget", st.met_monthly_budget.trim()),
        ("default_spike_10m_threshold", st.met_spike_10m.trim()),
    ] {
        if val.is_empty() {
            prefs.extra.remove(key);
        } else {
            prefs
                .extra
                .insert(key.to_string(), serde_json::Value::String(val.to_string()));
        }
    }
    crate::main_window::settings::page_metered_crud::commit_metered_prefs(st, &mut prefs, data_dir)
}

/// Atomically persist `widget.json` (`visible`) and `config.json` (`retention_days`),
/// preserving unknown keys. `retention_days` is never written to `appearance.json`.
pub fn save_prefs_action(st: &mut SettingsState, data_dir: &Path) -> bool {
    if !st.validate_prefs() {
        return false;
    }
    let refresh_minutes = if st.prefs_refresh_minutes.trim().is_empty() {
        None
    } else if let Ok(m @ 5..=1440) = st.prefs_refresh_minutes.trim().parse::<u32>() {
        Some(m)
    } else {
        st.status_feedback = Some(("刷新间隔需在 5–1440 分钟之间".to_string(), true));
        return false;
    };
    let retention_days = match st.prefs_retention_days.trim().parse::<u32>() {
        Ok(d) if (7..=365).contains(&d) => d,
        _ => {
            st.status_feedback = Some(("保留天数必须在 7–365 之间。".to_string(), true));
            return false;
        }
    };
    let mut widget_obj = read_json_value(&data_dir.join("widget.json"))
        .ok()
        .flatten()
        .and_then(|v| v.as_object().cloned())
        .unwrap_or_default();
    widget_obj
        .entry("schema_version".to_string())
        .or_insert_with(|| serde_json::json!(tpm_core::schema::config::SCHEMA_VERSION));
    let w_entry = widget_obj
        .entry("widget".to_string())
        .or_insert_with(|| serde_json::json!({}));
    if let Some(wm) = w_entry.as_object_mut() {
        wm.insert(
            "visible".to_string(),
            serde_json::Value::Bool(st.default_show_card),
        );
    }
    if let Err(e) = write_schema_json(
        &data_dir.join("widget.json"),
        &serde_json::Value::Object(widget_obj),
        true,
    ) {
        st.status_feedback = Some((format!("保存 widget.json 失败：{e}"), true));
        return false;
    }
    let mut cfg = read_json_value(&data_dir.join("config.json"))
        .ok()
        .flatten()
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    cfg.settings.extra.insert(
        "retention_days".to_string(),
        serde_json::json!(retention_days),
    );
    if let Some(mins) = refresh_minutes {
        cfg.settings.refresh_minutes = mins;
    }
    if let Err(e) = write_schema_json(&data_dir.join("config.json"), &cfg, true) {
        st.status_feedback = Some((format!("保存 config.json 失败：{e}"), true));
        return false;
    }
    st.status_feedback = Some(("偏好设置已保存。".to_string(), false));
    true
}

pub fn save_agents_action(st: &mut SettingsState, data_dir: &Path) -> bool {
    if !st.validate_agents() {
        return false;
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
    af.agents.notify_on_approval = st.agent_notify_approval;
    af.agents.island_show_idle = st.agent_island_show_idle;
    af.agents.monitor_orca_sessions = st.agent_monitor_orca;
    if let Ok(cd) = st.agent_cooldown_secs.trim().parse::<u32>() {
        af.agents.notify_cooldown_seconds = cd.clamp(5, 600);
    }
    af.agents.enabled_agents = st.enabled_agents.iter().cloned().collect();
    af.agents.enabled_agents.sort();
    let prev_custom = std::mem::take(&mut af.agents.custom_agents);
    let mut next_custom = Vec::new();
    for (i, pat) in st
        .agent_custom_keywords
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .enumerate()
    {
        if let Some(ex) = prev_custom
            .iter()
            .find(|c| c.pattern.eq_ignore_ascii_case(pat))
        {
            next_custom.push(ex.clone());
        } else {
            next_custom.push(CustomAgentSpec {
                agent_id: format!("custom_{i}"),
                label: pat.to_string(),
                pattern: pat.to_string(),
                extra: Default::default(),
            });
        }
    }
    af.agents.custom_agents = next_custom;
    match write_schema_json(&data_dir.join("agents.json"), &af, true) {
        Ok(()) => {
            st.status_feedback = Some(("Agent 监控设置已保存。".to_string(), false));
            true
        }
        Err(e) => {
            st.status_feedback = Some((format!("保存 agents.json 失败：{e}"), true));
            false
        }
    }
}

pub fn toggle_startup_action(st: &mut SettingsState) {
    let next = !st.launch_at_startup;
    match set_launch_at_startup(next) {
        Ok(()) => {
            st.launch_at_startup = next;
            st.status_feedback = Some((
                if next {
                    "已开启开机自启动。"
                } else {
                    "已关闭开机自启动。"
                }
                .to_string(),
                false,
            ));
        }
        Err(e) => st.status_feedback = Some((format!("更新开机自启动失败：{e}"), true)),
    }
}

pub fn copy_proxy_token_action(st: &mut SettingsState, hwnd: Hwnd) {
    let vault = CredentialVault::new(WinVaultKeyring::production());
    match vault.load_metered_proxy_token() {
        Ok(Some(tok)) if !tok.is_empty() => {
            if set_clipboard_text(hwnd, &tok).is_ok() {
                st.status_feedback = Some(("已复制本地代理令牌。".to_string(), false));
            } else {
                st.status_feedback = Some(("写入剪贴板失败。".to_string(), true));
            }
        }
        _ => {
            st.status_feedback = Some((
                "尚未生成本地代理令牌，请先启用并保存代理。".to_string(),
                true,
            ));
        }
    }
}

pub fn copy_hook_command_action(st: &mut SettingsState, hwnd: Hwnd, agent: &str) {
    let exe = std::env::current_exe()
        .map(|p| p.display().to_string())
        .unwrap_or_else(|_| "TokenPlanMonitor.exe".to_string());
    let cmd = format!("\"{exe}\" agent-hook --agent {agent}");
    if set_clipboard_text(hwnd, &cmd).is_ok() {
        st.status_feedback = Some((format!("已复制 {agent} Hook 命令。"), false));
    } else {
        st.status_feedback = Some(("写入剪贴板失败。".to_string(), true));
    }
}

/// Confirm dialog #7 — genuinely install Claude Code Hook into `settings.json` (atomic merge).
pub fn confirm_install_claude_hook(st: &mut SettingsState, owner: Hwnd) {
    let home = user_home();
    let path = resolve_settings_path(None, &home);
    let exe = std::env::current_exe()
        .map(|p| p.display().to_string())
        .unwrap_or_else(|_| "TokenPlanMonitor.exe".to_string());
    let cmd = format!("\"{exe}\" agent-hook --agent claude_code");
    let spec = spec_confirm_claude_hook_install(
        &path.display().to_string(),
        &[format!("hooks.UserPromptSubmit/Stop/Notification -> {cmd}")],
    );
    if !confirm_modal(owner, &spec) {
        st.status_feedback = Some(("已取消安装".to_string(), false));
        return;
    }
    match install_claude_hook_file(&path, &cmd) {
        Ok(()) => {
            st.claude_hook_installed = true;
            st.agent_probe_cache.insert(
                "claude_code".to_string(),
                AgentProbeEntry {
                    detected: true,
                    channel: "Hook".to_string(),
                },
            );
            st.status_feedback = Some(("已写入 Claude Code Hook 配置。".to_string(), false));
        }
        Err(e) => st.status_feedback = Some((e, true)),
    }
}

/// Genuinely remove TPM Claude Code Hook entries from `settings.json` (atomic merge).
pub fn remove_claude_hook_action(st: &mut SettingsState) {
    let home = user_home();
    let path = resolve_settings_path(None, &home);
    match remove_claude_hook_file(&path) {
        Ok(_) => {
            st.claude_hook_installed = false;
            if let Some(entry) = st.agent_probe_cache.get_mut("claude_code") {
                entry.channel = "进程".to_string();
            }
            st.status_feedback = Some(("已移除 Claude Code Hook 配置。".to_string(), false));
        }
        Err(e) => st.status_feedback = Some((e, true)),
    }
}

/// Confirm dialog #6 (on non-official origin) -> returns `true` when caller should launch async fetch.
pub fn confirm_fetch_models_action(st: &mut SettingsState, owner: Hwnd) -> bool {
    let origin = safe_url_origin(&st.hookup_base_url);
    if origin.is_empty() {
        st.hookup_feedback = Some(("请先填写 Base URL".to_string(), true));
        return false;
    }
    if is_non_official_https(&st.hookup_base_url) {
        let spec = spec_confirm_fetch_models(&st.hookup_cli, &st.hookup_provider, &origin);
        if !confirm_modal(owner, &spec) {
            st.hookup_feedback = Some(("已取消拉取模型".to_string(), false));
            return false;
        }
    }
    st.hookup_feedback = Some((format!("正在拉取模型列表：{origin}…"), false));
    true
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn vault_failure_surfaces_error_and_never_writes_plaintext() -> Result<(), String> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-settings-vault-err-{}",
            uuid::Uuid::new_v4().simple()
        ));
        std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        let mut st = SettingsState {
            acc_provider: "xiaomi_mimo".to_string(),
            acc_remark: "Test".to_string(),
            acc_key: "tp-secret-should-not-hit-disk".to_string(),
            ..SettingsState::default()
        };
        save_plan_account_with(&mut st, &dir, |_p, _a, _s, _i| {
            Err("vault locked".to_string())
        });
        assert!(st
            .status_feedback
            .as_ref()
            .is_some_and(|(m, err)| *err && m.contains("vault locked")));
        assert!(
            st.plan_accounts.is_empty(),
            "vault failure must not commit account to in-memory state"
        );
        assert!(
            !dir.join("config.json").exists(),
            "vault failure must not commit orphan account to config.json"
        );
        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }

    #[test]
    fn delete_plan_account_and_save_prefs_preserve_unknown_keys() -> Result<(), String> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-settings-save-{}",
            uuid::Uuid::new_v4().simple()
        ));
        std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        std::fs::write(
            dir.join("appearance.json"),
            json!({ "future_key": "keep" }).to_string(),
        )
        .map_err(|e| e.to_string())?;
        let mut st = SettingsState {
            default_show_card: false,
            prefs_retention_days: "120".to_string(),
            ..SettingsState::default()
        };
        assert!(save_prefs_action(&mut st, &dir));
        let app = read_json_value(&dir.join("appearance.json"))
            .map_err(|e| e.to_string())?
            .unwrap_or_default();
        assert_eq!(app["future_key"], "keep");
        assert!(app.get("retention_days").is_none());
        let cfg = read_json_value(&dir.join("config.json"))
            .map_err(|e| e.to_string())?
            .unwrap_or_default();
        assert_eq!(cfg["settings"]["retention_days"], 120);
        let wid = read_json_value(&dir.join("widget.json"))
            .map_err(|e| e.to_string())?
            .unwrap_or_default();
        assert_eq!(wid["widget"]["visible"], false);

        st.acc_provider = "volcengine".to_string();
        save_plan_account_with(&mut st, &dir, |_p, _a, _s, _i| Ok(()));
        assert_eq!(st.plan_accounts.len(), 1);
        let mut deleted_id = String::new();
        assert!(delete_plan_account_with(&mut st, &dir, |_p, id| {
            deleted_id = id.to_string();
            Ok(())
        }));
        assert!(st.plan_accounts.is_empty());
        assert_eq!(deleted_id, "default_volcengine");
        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }
}
