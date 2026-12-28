#![forbid(unsafe_code)]

//! Claude Code Hook confirm/install/remove & model-fetch confirmation dialogs
//! (extracted from `settings/apply.rs` to keep both files well under 520 LOC).

use std::path::{Path, PathBuf};

use super::apply::user_home;
use super::hookup_paths::HookupEnv;
use super::security::{
    install_claude_hook_file_in, is_non_official_https, remove_claude_hook_file_in, safe_url_origin,
};
use super::{AgentProbeEntry, SettingsState};
use crate::win32_sys::confirm_dialog::{
    confirm_modal, spec_confirm_claude_hook_install, spec_confirm_fetch_models, ConfirmDialogSpec,
};
use crate::win32_sys::dynload::Hwnd;

/// Confirmation dialog before modifying/removing TPM entries from `~/.claude/settings.json` (`B-21`).
pub fn spec_confirm_claude_hook_remove(settings_path: &str) -> ConfirmDialogSpec {
    ConfirmDialogSpec {
        title: "移除 Claude Code Hook？".to_string(),
        body: format!(
            "将修改 {settings_path}，仅移除 TokenPlanMonitor 写入的 Hook 条目，保留您的其他配置与自定义 Hook。"
        ),
        warning: true,
    }
}

#[inline(never)]
fn confirm_install_claude_hook_dyn(
    st: &mut SettingsState,
    data_dir: Option<&Path>,
    home_override: Option<&Path>,
    confirm: &mut dyn FnMut(&ConfirmDialogSpec) -> bool,
) -> bool {
    let home = home_override.map(PathBuf::from).unwrap_or_else(user_home);
    let path = HookupEnv::for_home(home_override).claude_settings_path(&home);
    let exe = std::env::current_exe()
        .map(|p| p.display().to_string())
        .unwrap_or_else(|_| "TokenPlanMonitor.exe".to_string());
    let cmd = format!("\"{exe}\" agent-hook --agent claude_code");
    let spec = spec_confirm_claude_hook_install(
        &path.display().to_string(),
        &[format!(
            "hooks.UserPromptSubmit/Stop/Notification 指向 {cmd}"
        )],
    );
    if !confirm(&spec) {
        st.status_feedback = Some(("已取消安装".to_string(), false));
        return false;
    }
    match install_claude_hook_file_in(data_dir, &path, &cmd) {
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
            true
        }
        Err(e) => {
            st.status_feedback = Some((e, true));
            false
        }
    }
}

#[cfg(test)]
pub fn confirm_install_claude_hook_with<FC>(
    st: &mut SettingsState,
    data_dir: Option<&Path>,
    home_override: Option<&Path>,
    confirm: FC,
) -> bool
where
    FC: FnOnce(&ConfirmDialogSpec) -> bool,
{
    let mut c_opt = Some(confirm);
    confirm_install_claude_hook_dyn(st, data_dir, home_override, &mut |spec| {
        c_opt.take().is_some_and(|f| f(spec))
    })
}

/// Confirm dialog #7 — genuinely install Claude Code Hook into `settings.json` (atomic merge).
#[inline(never)]
pub fn confirm_install_claude_hook(st: &mut SettingsState, data_dir: Option<&Path>, owner: Hwnd) {
    let _ =
        confirm_install_claude_hook_dyn(st, data_dir, None, &mut |spec| confirm_modal(owner, spec));
}

/// Testable Claude Code Hook removal gated by explicit user confirmation (`B-21`).
#[cfg(test)]
pub fn remove_claude_hook_with<FC, FR>(st: &mut SettingsState, confirm: FC, remove_file: FR) -> bool
where
    FC: FnOnce(&ConfirmDialogSpec) -> bool,
    FR: FnOnce(&Path) -> Result<usize, String>,
{
    let mut c_opt = Some(confirm);
    let mut r_opt = Some(remove_file);
    remove_claude_hook_dyn(
        st,
        None,
        &mut |spec| c_opt.take().is_some_and(|f| f(spec)),
        &mut |p| match r_opt.take() {
            Some(f) => f(p),
            None => Err("duplicate remove".to_string()),
        },
    )
}

#[cfg(test)]
pub fn remove_claude_hook_in_with<FC>(
    st: &mut SettingsState,
    data_dir: Option<&Path>,
    home_override: Option<&Path>,
    confirm: FC,
) -> bool
where
    FC: FnOnce(&ConfirmDialogSpec) -> bool,
{
    let mut c_opt = Some(confirm);
    remove_claude_hook_dyn(
        st,
        home_override,
        &mut |spec| c_opt.take().is_some_and(|f| f(spec)),
        &mut |p| remove_claude_hook_file_in(data_dir, p),
    )
}

#[inline(never)]
fn remove_claude_hook_dyn(
    st: &mut SettingsState,
    home_override: Option<&Path>,
    confirm: &mut dyn FnMut(&ConfirmDialogSpec) -> bool,
    remove_file: &mut dyn FnMut(&Path) -> Result<usize, String>,
) -> bool {
    let home = home_override.map(PathBuf::from).unwrap_or_else(user_home);
    let path = HookupEnv::for_home(home_override).claude_settings_path(&home);
    let spec = spec_confirm_claude_hook_remove(&path.display().to_string());
    if !confirm(&spec) {
        st.status_feedback = Some(("已取消移除".to_string(), false));
        return false;
    }
    match remove_file(&path) {
        Ok(_) => {
            st.claude_hook_installed = false;
            if let Some(entry) = st.agent_probe_cache.get_mut("claude_code") {
                entry.channel = "进程".to_string();
            }
            st.status_feedback = Some(("已移除 Claude Code Hook 配置。".to_string(), false));
            true
        }
        Err(e) => {
            st.status_feedback = Some((e, true));
            false
        }
    }
}

/// Genuinely remove TPM Claude Code Hook entries from `settings.json` (atomic merge, confirmed).
#[inline(never)]
pub fn remove_claude_hook_action(st: &mut SettingsState, data_dir: Option<&Path>, owner: Hwnd) {
    let _ = remove_claude_hook_dyn(st, None, &mut |spec| confirm_modal(owner, spec), &mut |p| {
        remove_claude_hook_file_in(data_dir, p)
    });
}

/// Confirm dialog #6 (on non-official origin) -> returns `true` when caller should launch async fetch.
#[inline(never)]
pub fn confirm_fetch_models_action(st: &mut SettingsState, owner: Hwnd) -> bool {
    let origin = safe_url_origin(&st.hookup_base_url);
    if origin.is_empty() {
        st.hookup_feedback = Some(("请先填写 Base URL".to_string(), true));
        return false;
    }
    let host = super::security::parse_url_parts(&st.hookup_base_url)
        .map(|(_, h, _)| h)
        .unwrap_or_default();
    if st.hookup_source_kind != "proxy" && super::security::is_forbidden_ssrf_host(&host) {
        st.hookup_feedback = Some((
            "已拦截：禁止向本机或内网地址查询模型目录。".to_string(),
            true,
        ));
        return false;
    }
    if st.hookup_provider == "xiaomi_mimo"
        && st.hookup_reuse_mimo_key
        && !super::security::is_official_mimo_https(&st.hookup_base_url)
    {
        st.hookup_feedback = Some((
            "拒绝向非小米官方套餐 HTTPS 域名复用 MiMo 监控 Key。".to_string(),
            true,
        ));
        return false;
    }
    let label = crate::main_window::settings::friendly_provider_label(&st.hookup_provider);
    if is_non_official_https(&st.hookup_base_url) && st.hookup_source_kind != "proxy" {
        let spec = spec_confirm_fetch_models(&st.hookup_cli, &label, &origin);
        if !confirm_modal(owner, &spec) {
            st.hookup_feedback = Some(("已取消拉取模型".to_string(), false));
            return false;
        }
    }
    st.hookup_feedback = Some((format!("正在拉取 {label} 模型列表…"), false));
    true
}

#[cfg(test)]
mod tests {
    use serde_json::json;
    use tpm_core::schema::read_json_value;

    use super::super::apply::{
        delete_plan_account_with, save_plan_account_with, save_prefs_action,
    };
    use super::super::SettingsState;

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
        st.acc_key = "AKDEMO".to_string();
        st.acc_sk = "SKDEMO".to_string();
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

    #[test]
    fn h_arch_2_claude_hook_locks_land_strictly_under_data_dir() -> Result<(), String> {
        let root =
            std::env::temp_dir().join(format!("tpm-h-arch-2-{}", uuid::Uuid::new_v4().simple()));
        let home = root.join("home");
        let data = root.join("data");
        std::fs::create_dir_all(home.join(".claude")).map_err(|e| e.to_string())?;
        std::fs::create_dir_all(&data).map_err(|e| e.to_string())?;
        let settings = home.join(".claude").join("settings.json");
        std::fs::write(&settings, "{\"theme\":\"dark\"}\n").map_err(|e| e.to_string())?;

        let mut st = SettingsState::default();
        assert!(super::confirm_install_claude_hook_with(
            &mut st,
            Some(&data),
            Some(&home),
            |_| true,
        ));
        let installed = std::fs::read_to_string(&settings).map_err(|e| e.to_string())?;
        assert!(installed.contains("agent-hook --agent claude_code"));
        let locks_dir = data.join("locks");
        let has_lock = std::fs::read_dir(&locks_dir)
            .map_err(|e| e.to_string())?
            .filter_map(Result::ok)
            .any(|e| e.file_name().to_string_lossy().ends_with(".lock"));
        assert!(has_lock, "expected lock file under <data_dir>/locks/");
        assert!(!home.join(".claude").join("locks").exists());

        assert!(super::remove_claude_hook_in_with(
            &mut st,
            Some(&data),
            Some(&home),
            |_| true,
        ));
        assert!(!home.join(".claude").join("locks").exists());
        let has_lock_after = std::fs::read_dir(&locks_dir)
            .map_err(|e| e.to_string())?
            .filter_map(Result::ok)
            .any(|e| e.file_name().to_string_lossy().ends_with(".lock"));
        assert!(has_lock_after);
        let _ = std::fs::remove_dir_all(&root);
        Ok(())
    }
}
