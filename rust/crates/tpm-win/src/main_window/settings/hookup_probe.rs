#![forbid(unsafe_code)]

//! Real 4-CLI disk hookup status badge probe & config directory opener.

use std::path::{Path, PathBuf};

use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::settings::SettingsState;

fn user_home() -> PathBuf {
    std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

pub const HOOKUP_CLIS: [(&str, &str); 4] = [
    ("claude", "Claude Code"),
    ("codex", "Codex"),
    ("hermes", "Hermes"),
    ("openclaw", "OpenClaw"),
];

pub const HOOKUP_PROVIDERS: [(&str, &str); 4] = [
    ("volcengine", "火山方舟"),
    ("bailian", "阿里云百炼"),
    ("xiaomi_mimo", "小米 MiMo"),
    ("custom", "自定义"),
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CliCapabilities {
    pub id: &'static str,
    pub display_name: &'static str,
    pub has_restore: bool,
    pub has_reasoning_effort: bool,
    pub api_modes: &'static [&'static str],
    pub auth_styles: &'static [&'static str],
    pub primary_btn: &'static str,
    pub restore_btn: &'static str,
}

pub fn cli_capabilities(cli_id: &str) -> CliCapabilities {
    match cli_id {
        "codex" => CliCapabilities {
            id: "codex",
            display_name: "Codex",
            has_restore: true,
            has_reasoning_effort: true,
            api_modes: &[],
            auth_styles: &["bearer", "env_key"],
            primary_btn: "写入 Codex 配置",
            restore_btn: "恢复 OpenAI 默认",
        },
        "hermes" => CliCapabilities {
            id: "hermes",
            display_name: "Hermes",
            has_restore: true,
            has_reasoning_effort: true,
            api_modes: &["chat_completions", "codex_responses", "anthropic_messages"],
            auth_styles: &["api_key", "env_key"],
            primary_btn: "写入 Hermes 配置",
            restore_btn: "恢复 Hermes 默认",
        },
        "openclaw" => CliCapabilities {
            id: "openclaw",
            display_name: "OpenClaw",
            has_restore: true,
            has_reasoning_effort: false,
            api_modes: &[
                "openai-completions",
                "openai-responses",
                "anthropic-messages",
            ],
            auth_styles: &["api_key", "env_key"],
            primary_btn: "写入 OpenClaw 配置",
            restore_btn: "恢复 OpenClaw 默认",
        },
        _ => CliCapabilities {
            id: "claude",
            display_name: "Claude Code",
            has_restore: false,
            has_reasoning_effort: false,
            api_modes: &[],
            auth_styles: &[],
            primary_btn: "写入 Claude 配置",
            restore_btn: "",
        },
    }
}

/// Resolve Hermes config path respecting `$HERMES_HOME` then `%LOCALAPPDATA%\hermes\config.yaml` (`P0-6`/`B-10`).
pub fn resolve_hermes_config_path_env(home: &Path) -> PathBuf {
    let hermes_home = std::env::var("HERMES_HOME").ok();
    let local_app = std::env::var("LOCALAPPDATA").ok();
    tpm_core::hookup::hermes_cli::resolve_hermes_config_path(
        hermes_home.as_deref(),
        local_app.as_deref(),
        home,
        cfg!(windows),
    )
}

/// Returns `false` for local-only monitor providers without external CLI hookup endpoints (`P1-6`).
pub fn is_hookup_eligible_provider(provider: &str) -> bool {
    !matches!(provider, "antigravity" | "codex")
}

/// Return `(original_plan_index, account)` entries eligible for external CLI hookup (`P1-6`).
pub fn hookup_eligible_plan_accounts(st: &SettingsState) -> Vec<(usize, &PlanAccountConfig)> {
    st.plan_accounts
        .iter()
        .enumerate()
        .filter(|(_, a)| is_hookup_eligible_provider(&a.provider))
        .collect()
}

/// Compute active segment index inside `eligible` matching `hookup_plan_account_id` (`P1-6`).
pub fn active_hookup_plan_picker_index(
    st: &SettingsState,
    eligible: &[(usize, &PlanAccountConfig)],
) -> usize {
    if let Some(id) = st.hookup_plan_account_id.as_deref() {
        if let Some(pos) = eligible.iter().position(|(_, a)| a.account_id == id) {
            return pos;
        }
    }
    eligible
        .iter()
        .position(|(orig_idx, _)| *orig_idx == st.selected_plan_idx)
        .unwrap_or(0)
}

/// Resolve the primary config file path for a given hookup CLI.
pub fn cli_config_path(cli_id: &str) -> PathBuf {
    let home = user_home();
    match cli_id {
        "codex" => home.join(".codex").join("config.toml"),
        "hermes" => resolve_hermes_config_path_env(&home),
        "openclaw" => home.join(".openclaw").join("openclaw.json"),
        _ => tpm_core::hookup::claude_code::resolve_settings_path(None, &home),
    }
}

/// Probe real disk state for a CLI config file and return an honest status badge label.
pub fn probe_cli_hookup_badge(cli_id: &str) -> String {
    let path = cli_config_path(cli_id);
    if !path.is_file() {
        return "原生默认".to_string();
    }
    let Ok(text) = std::fs::read_to_string(&path) else {
        return "无法读取".to_string();
    };
    let lower = text.to_ascii_lowercase();
    let has_tpm = lower.contains("tokenplanmonitor")
        || lower.contains("token-plan-monitor")
        || lower.contains("tpm-win");
    let has_custom_base = lower.contains("base_url")
        || lower.contains("baseurl")
        || lower.contains("anthropic_base_url");
    if has_tpm {
        "TPM 已接管".to_string()
    } else if has_custom_base {
        "自定义端点".to_string()
    } else {
        "已检测到配置".to_string()
    }
}

/// Friendly Chinese/short label for raw API protocol enums.
pub fn friendly_api_mode(raw: &str) -> &'static str {
    match raw {
        "chat_completions" | "openai-completions" => "Chat",
        "codex_responses" | "openai-responses" => "Responses",
        "anthropic_messages" | "anthropic-messages" => "Anthropic",
        _ => "默认",
    }
}

/// Open the parent directory of a CLI config file in Windows Explorer (best-effort).
pub fn open_cli_config_dir(cli_id: &str) -> Result<PathBuf, String> {
    let path = cli_config_path(cli_id);
    let dir = path.parent().map(PathBuf::from).unwrap_or_else(user_home);
    if !dir.exists() {
        std::fs::create_dir_all(&dir).map_err(|e| format!("创建目录失败：{e}"))?;
    }
    #[cfg(windows)]
    {
        std::process::Command::new("explorer.exe")
            .arg(&dir)
            .spawn()
            .map_err(|e| format!("打开目录失败：{e}"))?;
    }
    Ok(dir)
}

/// Render optional plan-account selector (when `source_kind == "plan"`) and OpenClaw `agent_id`.
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn render_hookup_context_pickers(
    pm: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<crate::main_window::controls::TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    st: &crate::main_window::settings::SettingsState,
    x: f32,
    mut y: f32,
    w: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) -> f32 {
    use crate::main_window::controls::{draw_segmented_bar, push_text, HitAction};
    use crate::win32_sys::dwrite::TextRole;
    let start_y = y;
    let eligible = hookup_eligible_plan_accounts(st);
    if st.hookup_source_kind == "plan" && !eligible.is_empty() {
        push_text(
            texts,
            "关联账号",
            x,
            y + 4.0,
            60.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let shown: Vec<(usize, &PlanAccountConfig)> = eligible.into_iter().take(4).collect();
        let active_idx = active_hookup_plan_picker_index(st, &shown);
        let opts: Vec<(String, HitAction)> = shown
            .iter()
            .map(|(orig_idx, a)| {
                let lbl = if a.label.trim().is_empty() {
                    crate::main_window::settings::friendly_provider_label(&a.provider)
                } else {
                    a.label.clone()
                };
                (lbl, HitAction::SettingsSelectHookupPlanAccount(*orig_idx))
            })
            .collect();
        let refs: Vec<(&str, HitAction)> =
            opts.iter().map(|(s, a)| (s.as_str(), a.clone())).collect();
        draw_segmented_bar(
            pm,
            texts,
            hits,
            x + 64.0,
            y,
            (w - 64.0).max(160.0),
            24.0,
            12.0,
            scale,
            &refs,
            active_idx,
            None,
            None,
            palette,
        );
        y += 30.0;
    }
    if st.hookup_cli == "openclaw" {
        push_text(
            texts,
            "Agent ID",
            x,
            y + 4.0,
            60.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let ids = [
            (
                "default",
                HitAction::SettingsSelectHookupOpenclawAgent("default".to_string()),
            ),
            (
                "main",
                HitAction::SettingsSelectHookupOpenclawAgent("main".to_string()),
            ),
        ];
        let idx = if st.hookup_openclaw_agent_id == "main" {
            1
        } else {
            0
        };
        draw_segmented_bar(
            pm,
            texts,
            hits,
            x + 64.0,
            y,
            160.0_f32.min((w - 64.0).max(120.0)),
            24.0,
            12.0,
            scale,
            &ids,
            idx,
            None,
            None,
            palette,
        );
        y += 30.0;
    }
    y - start_y
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn friendly_api_mode_maps_all_protocols() {
        assert_eq!(friendly_api_mode("chat_completions"), "Chat");
        assert_eq!(friendly_api_mode("openai-completions"), "Chat");
        assert_eq!(friendly_api_mode("codex_responses"), "Responses");
        assert_eq!(friendly_api_mode("openai-responses"), "Responses");
        assert_eq!(friendly_api_mode("anthropic_messages"), "Anthropic");
        assert_eq!(friendly_api_mode("anthropic-messages"), "Anthropic");
    }
}
