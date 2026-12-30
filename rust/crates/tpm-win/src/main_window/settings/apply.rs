#![forbid(unsafe_code)]

//! Safe action dispatch for Settings pages 1–4 (`WinVaultKeyring` + atomic JSON persistence).
//! 4-CLI hookup apply/restore lives in `apply_hookup.rs` (re-exported here).
//!
//! Security invariants:
//! - Credentials strictly saved to `WinVaultKeyring` (ZERO plaintext fallback).
//! - Vault and atomic JSON write errors are ALWAYS surfaced in `st.status_feedback`.

use std::path::Path;

use tpm_core::schema::agents::CustomAgentSpec;
use tpm_core::schema::config::{ConfigFile, PlanAccountConfig};
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::{read_json_value, write_schema_json};
use tpm_core::vault::slots::Credentials as VaultCredentials;
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

pub use crate::main_window::settings::apply_claude_hook::{
    confirm_fetch_models_action, confirm_install_claude_hook, remove_claude_hook_action,
};
use crate::main_window::settings::page_metered::LOG_SOURCES;
use crate::main_window::settings::SettingsState;
use crate::win32_sys::clipboard::set_clipboard_text;
use crate::win32_sys::confirm_dialog::{confirm_modal, spec_confirm_delete_plan_account};
use crate::win32_sys::dynload::Hwnd;
use crate::win32_sys::startup::set_launch_at_startup;

pub(super) fn user_home() -> std::path::PathBuf {
    std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| std::path::PathBuf::from("."))
}

#[inline(never)]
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
    let mut opt = Some(save_cred);
    save_plan_account_dyn(st, data_dir, &mut |p, ak, sk, id| match opt.take() {
        Some(f) => f(p, ak, sk, id),
        None => Err("duplicate save".to_string()),
    })
}

type SaveCredFn<'a> = &'a mut dyn FnMut(&str, &str, &str, &str) -> Result<(), String>;

#[inline(never)]
fn save_plan_account_dyn(
    st: &mut SettingsState,
    data_dir: &Path,
    save_cred: SaveCredFn<'_>,
) -> bool {
    if !st.validate_account_for_save() {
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
        let default_id = crate::render::layout_kit::concat2("default_", &st.acc_provider);
        if cfg
            .settings
            .accounts
            .iter()
            .any(|a| a.account_id == default_id)
        {
            let suffix = uuid::Uuid::new_v4().simple().to_string();
            crate::render::layout_kit::concat3(&st.acc_provider, "_", &suffix[..8])
        } else {
            default_id
        }
    };
    let mut extra = existing.map(|e| e.extra.clone()).unwrap_or_default();
    let base_url = st.acc_base_url.trim();
    if base_url.is_empty() {
        extra.remove("base_url");
    } else {
        extra.insert(
            "base_url".to_string(),
            serde_json::Value::String(base_url.to_string()),
        );
    }
    if let Ok(interval) = st.acc_poll_interval.trim().parse::<u32>() {
        extra.insert(
            "poll_interval_seconds".to_string(),
            serde_json::Value::from(interval.max(15)),
        );
    }
    extra.insert(
        "notify_enabled".to_string(),
        serde_json::Value::Bool(st.acc_notify_enabled),
    );
    if let Some(clean_tier) =
        tpm_core::providers::models::sanitize_plan_tier_override(&st.acc_tier_override)
    {
        extra.insert(
            "plan_tier_override".to_string(),
            serde_json::Value::String(clean_tier),
        );
    } else {
        extra.remove("plan_tier_override");
    }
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
    let plan_scope = match crate::main_window::settings::security::normalize_plan_scope(
        &st.acc_provider,
        &st.acc_plan_scope,
    ) {
        Ok(sc) if !st.acc_plan_scope.trim().is_empty() => sc.to_string(),
        _ => existing
            .map(|e| e.plan_scope.clone())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "all".to_string()),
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
            st.status_feedback = Some((
                crate::render::layout_kit::concat2(
                    "保存凭据至 Windows 凭据管理器失败：",
                    &e.to_string(),
                ),
                true,
            ));
            return false;
        }
    }
    if let Err(e) = write_schema_json(&data_dir.join("config.json"), &cfg, true) {
        st.status_feedback = Some((
            crate::render::layout_kit::concat2("保存套餐配置失败：", &e.to_string()),
            true,
        ));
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
    st.revealed_fields.clear();
    st.vault_status.cancel_clear();
    st.invalidate_connectivity_test(false);
    st.refresh_plan_vault_status_prod();
    st.status_feedback = Some(("账号配置与凭据已安全保存。".to_string(), false));
    true
}

#[inline(never)]
pub fn delete_plan_account_action(st: &mut SettingsState, data_dir: &Path, owner: Hwnd) -> bool {
    let Some(target) = st.plan_accounts.get(st.selected_plan_idx).cloned() else {
        st.status_feedback = Some(("未选中可删除的套餐账号。".to_string(), true));
        return false;
    };
    if !confirm_modal(
        owner,
        &spec_confirm_delete_plan_account(
            &crate::main_window::settings::friendly_provider_label(&target.provider),
            &target.label,
        ),
    ) {
        st.status_feedback = Some(("已取消删除".to_string(), false));
        return false;
    }
    let ok = delete_plan_account_with(st, data_dir, |prov, id| {
        if !crate::main_window::settings::vault_status::can_touch_real_vault() {
            return Ok(());
        }
        let vault = CredentialVault::new(WinVaultKeyring::production());
        let include_legacy = id == crate::render::layout_kit::concat2("default_", prov);
        vault
            .delete_plan_credentials(prov, id, include_legacy)
            .map_err(|e| e.to_string())?;
        vault
            .delete_plan_inference_keys(prov, id)
            .map_err(|e| e.to_string())?;
        Ok(())
    });
    st.revealed_fields.clear();
    st.vault_status.cancel_clear();
    st.refresh_plan_vault_status_prod();
    st.refresh_hookup_vault_status_prod();
    ok
}

#[cfg(test)]
pub fn delete_plan_account_with_vault(
    st: &mut SettingsState,
    data_dir: &Path,
    vault: &dyn tpm_core::vault::SecretBackend,
) -> bool {
    let ok = delete_plan_account_with(st, data_dir, |prov, id| {
        let cv = CredentialVault::new(vault);
        let include_legacy = id == crate::render::layout_kit::concat2("default_", prov);
        cv.delete_plan_credentials(prov, id, include_legacy)
            .map_err(|e| e.to_string())?;
        cv.delete_plan_inference_keys(prov, id)
            .map_err(|e| e.to_string())
    });
    st.revealed_fields.clear();
    st.vault_status.cancel_clear();
    st.refresh_plan_vault_status_with(vault);
    st.refresh_hookup_vault_status_with(vault);
    ok
}

pub fn delete_plan_account_with<F>(st: &mut SettingsState, data_dir: &Path, delete_cred: F) -> bool
where
    F: FnOnce(&str, &str) -> Result<(), String>,
{
    let mut opt = Some(delete_cred);
    delete_plan_account_dyn(st, data_dir, &mut |p, id| match opt.take() {
        Some(f) => f(p, id),
        None => Err("duplicate delete".to_string()),
    })
}

#[inline(never)]
fn delete_plan_account_dyn(
    st: &mut SettingsState,
    data_dir: &Path,
    delete_cred: &mut dyn FnMut(&str, &str) -> Result<(), String>,
) -> bool {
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
        st.status_feedback = Some((
            crate::render::layout_kit::concat2("删除账号更新配置失败：", &e.to_string()),
            true,
        ));
        return false;
    }
    st.plan_accounts = cfg.settings.accounts;
    st.selected_plan_idx = st.selected_plan_idx.saturating_sub(1);
    if st.hookup_plan_account_id.as_deref() == Some(target.account_id.as_str()) {
        st.hookup_plan_account_id = None;
    }
    st.sync_selected_plan_or_reset();
    st.invalidate_connectivity_test(false);
    st.hookup_batch.clear_journal_and_banner();
    if let Err(e) = delete_cred(&target.provider, &target.account_id) {
        st.status_feedback = Some((
            crate::render::layout_kit::concat2("账号已移除，但清理凭据失败：", &e.to_string()),
            true,
        ));
        return false;
    }
    st.status_feedback = Some(("已删除套餐账号并清理凭据。".to_string(), false));
    true
}

#[inline(never)]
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
    let ok = crate::main_window::settings::page_metered_crud::commit_metered_prefs(
        st, &mut prefs, data_dir,
    );
    if ok {
        st.revealed_fields.clear();
        st.vault_status.cancel_clear();
        st.refresh_metered_vault_status_prod();
    }
    ok
}

/// Atomically update `widget.json` `visible` flag while preserving all unknown keys (`P1-11`).
#[inline(never)]
pub fn persist_default_show_card(data_dir: &Path, visible: bool) -> Result<(), String> {
    let mut widget_obj = read_json_value(&data_dir.join("widget.json"))
        .ok()
        .flatten()
        .and_then(|v| v.as_object().cloned())
        .unwrap_or_default();
    widget_obj
        .entry("schema_version".to_string())
        .or_insert_with(|| serde_json::Value::from(tpm_core::schema::config::SCHEMA_VERSION));
    let w_entry = widget_obj
        .entry("widget".to_string())
        .or_insert_with(|| serde_json::Value::Object(serde_json::Map::new()));
    if let Some(wm) = w_entry.as_object_mut() {
        wm.insert("visible".to_string(), serde_json::Value::Bool(visible));
    }
    write_schema_json(
        &data_dir.join("widget.json"),
        &serde_json::Value::Object(widget_obj),
        true,
    )
    .map_err(|e| crate::render::layout_kit::concat2("保存悬浮卡配置失败：", &e.to_string()))
}

/// Atomically persist `widget.json` (`visible`) and `config.json` (`retention_days`),
/// preserving unknown keys. `retention_days` is never written to `appearance.json`.
#[inline(never)]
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
    if let Err(msg) = persist_default_show_card(data_dir, st.default_show_card) {
        st.status_feedback = Some((msg, true));
        return false;
    }
    let mut cfg = read_json_value(&data_dir.join("config.json"))
        .ok()
        .flatten()
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    cfg.settings.extra.insert(
        "retention_days".to_string(),
        serde_json::Value::from(retention_days),
    );
    if let Some(mins) = refresh_minutes {
        cfg.settings.refresh_minutes = mins;
    }
    if let Err(e) = write_schema_json(&data_dir.join("config.json"), &cfg, true) {
        st.status_feedback = Some((
            crate::render::layout_kit::concat2("保存偏好配置失败：", &e.to_string()),
            true,
        ));
        return false;
    }
    st.status_feedback = Some(("偏好设置已保存。".to_string(), false));
    true
}

#[inline(never)]
pub fn save_agents_action(st: &mut SettingsState, data_dir: &Path) -> bool {
    if !st.validate_agents() {
        return false;
    }
    let res = crate::state_load::update_agents_file_locked(data_dir, |af| {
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
        tpm_core::small_sort::sort_by(&mut af.agents.enabled_agents, |a, b| a.cmp(b));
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
                    agent_id: {
                        let mut id = String::from("custom_");
                        crate::render::layout_kit::push_u64_dec(&mut id, i as u64);
                        id
                    },
                    label: pat.to_string(),
                    pattern: pat.to_string(),
                    extra: Default::default(),
                });
            }
        }
        af.agents.custom_agents = next_custom;
    });
    match res {
        Ok(_) => {
            st.status_feedback = Some(("Agent 监控设置已保存。".to_string(), false));
            true
        }
        Err(e) => {
            st.status_feedback = Some((
                crate::render::layout_kit::concat2("保存 Agent 监控配置失败：", &e),
                true,
            ));
            false
        }
    }
}

#[inline(never)]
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
        Err(e) => {
            st.status_feedback = Some((
                crate::render::layout_kit::concat2("更新开机自启动失败：", &e.to_string()),
                true,
            ))
        }
    }
}

#[inline(never)]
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

#[inline(never)]
pub fn copy_hook_command_action(st: &mut SettingsState, hwnd: Hwnd, agent: &str) {
    let exe = std::env::current_exe()
        .map(|p| p.display().to_string())
        .unwrap_or_else(|_| "TokenPlanMonitor.exe".to_string());
    let cmd = format!("\"{exe}\" agent-hook --agent {agent}");
    if set_clipboard_text(hwnd, &cmd).is_ok() {
        let label = crate::main_window::settings::friendly_provider_label(agent);
        st.status_feedback = Some((
            crate::render::layout_kit::concat3("已复制 ", &label, " Hook 命令。"),
            false,
        ));
    } else {
        st.status_feedback = Some(("写入剪贴板失败。".to_string(), true));
    }
}
