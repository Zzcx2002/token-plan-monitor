#![forbid(unsafe_code)]

//! Real 5-CLI disk hookup status badge probe & config directory opener.

use std::path::{Path, PathBuf};

use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::settings::hookup_batch_state::BatchCliProbe;
use crate::main_window::settings::hookup_paths::{user_home, HookupEnv};
use crate::main_window::settings::SettingsState;

pub const HOOKUP_CLIS: [(&str, &str); 5] = [
    ("claude", "Claude Code"),
    ("codex", "Codex"),
    ("hermes", "Hermes"),
    ("openclaw", "OpenClaw"),
    ("opencode", "OpenCode"),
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
            api_modes: &["responses", "chat"],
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
        "opencode" => CliCapabilities {
            id: "opencode",
            display_name: "OpenCode",
            has_restore: true,
            has_reasoning_effort: false,
            api_modes: &["openai-completions", "openai-responses"],
            auth_styles: &["api_key", "env_key"],
            primary_btn: "写入 OpenCode 配置",
            restore_btn: "恢复 OpenCode 默认",
        },
        _ => CliCapabilities {
            id: "claude",
            display_name: "Claude Code",
            has_restore: true,
            has_reasoning_effort: false,
            api_modes: &[],
            auth_styles: &[],
            primary_btn: "写入 Claude 配置",
            restore_btn: "恢复 Claude 默认",
        },
    }
}

/// Resolve Hermes config path respecting `$HERMES_HOME` then `%LOCALAPPDATA%\hermes\config.yaml` (`P0-6`/`B-10`).
#[cfg(test)]
pub fn resolve_hermes_config_path_env(home: &Path) -> PathBuf {
    HookupEnv::from_process().hermes_config_path(home)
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
    HookupEnv::from_process().cli_primary_path(cli_id, &user_home())
}

/// Probe disk state using explicit `home` and `env`, distinguishing `"未安装"` vs `"原生默认"`.
pub fn probe_cli_hookup_badge_with_env(cli_id: &str, home: &Path, env: &HookupEnv) -> String {
    let path = env.cli_primary_path(cli_id, home);
    if !path.is_file() {
        return if env.is_cli_installed(cli_id, home) {
            "原生默认".to_string()
        } else {
            "未安装".to_string()
        };
    }
    let Ok(text) = std::fs::read_to_string(&path) else {
        return "无法读取".to_string();
    };
    let lower = text.to_ascii_lowercase();
    let has_tpm = lower.contains("tokenplanmonitor")
        || lower.contains("token-plan-monitor")
        || lower.contains("tpm-win")
        || lower.contains("tpm-volcengine")
        || lower.contains("tpm-bailian")
        || lower.contains("tpm-mimo")
        || lower.contains("tpm-custom");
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

/// Probe real disk state for a CLI config file and return an honest status badge label.
pub fn probe_cli_hookup_badge(cli_id: &str) -> String {
    let env = HookupEnv::from_process();
    probe_cli_hookup_badge_with_env(cli_id, &user_home(), &env)
}

/// Probe all 5 CLIs in canonical order using explicit `home` and `env`.
pub fn probe_all_batch_clis_with_env(home: &Path, env: &HookupEnv) -> Vec<BatchCliProbe> {
    HOOKUP_CLIS
        .iter()
        .map(|&(id, label)| BatchCliProbe {
            cli_id: id,
            cli_label: label,
            installed: env.is_cli_installed(id, home),
            resolved_path: env.cli_primary_path(id, home),
            status_badge: probe_cli_hookup_badge_with_env(id, home, env),
        })
        .collect()
}

/// Friendly Chinese/short label for raw API protocol enums.
pub fn friendly_api_mode(raw: &str) -> &'static str {
    match raw {
        "chat" | "chat_completions" | "openai-completions" => "Chat",
        "responses" | "codex_responses" | "openai-responses" => "Responses",
        "anthropic_messages" | "anthropic-messages" => "Anthropic",
        _ => "默认",
    }
}

/// Open the parent directory of a CLI config file in Windows Explorer (best-effort).
pub fn open_cli_config_dir(cli_id: &str) -> Result<PathBuf, String> {
    let path = cli_config_path(cli_id);
    let dir = path.parent().map(PathBuf::from).unwrap_or_else(user_home);
    if !dir.exists() {
        std::fs::create_dir_all(&dir)
            .map_err(|_| "创建配置目录失败，请检查目录权限后重试".to_string())?;
    }
    #[cfg(windows)]
    {
        std::process::Command::new("explorer.exe")
            .arg(&dir)
            .spawn()
            .map_err(|_| "打开配置目录失败，请手动前往该目录查看".to_string())?;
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
    icons: Option<&crate::render::brand_icons::BrandIconPool>,
    is_dark: bool,
    x: f32,
    y: f32,
    w: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) -> f32 {
    use crate::main_window::controls::{
        draw_segmented_bar, estimate_text_width_dp, fit_dp, push_text, HitAction,
    };
    use crate::main_window::settings::surface_chrome::draw_settings_group_card;
    use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
    use crate::win32_sys::dwrite::TextRole;

    let eligible = hookup_eligible_plan_accounts(st);
    let has_accounts = st.hookup_source_kind == "plan" && !eligible.is_empty();
    let has_scope = st.hookup_source_kind == "plan"
        && matches!(st.hookup_provider.as_str(), "volcengine" | "bailian");
    let has_openclaw = st.hookup_cli == "openclaw";
    if !has_accounts && !has_scope && !has_openclaw {
        return 0.0;
    }

    let mut inner_h = 0.0_f32;
    if has_accounts {
        inner_h += if eligible.len() == 1 {
            28.0
        } else {
            eligible.chunks(4).count() as f32 * 28.0 + 2.0
        };
    }
    if has_scope {
        inner_h += 30.0;
    }
    if has_openclaw {
        inner_h += 28.0;
    }
    let card_h = 10.0 + inner_h + 6.0;
    draw_settings_group_card(pm, x, y, w, card_h, false, scale, is_dark, palette);

    let ix = x + 14.0;
    let iw = (w - 28.0).max(160.0);
    let mut fy = y + 10.0;
    if has_accounts {
        push_text(
            texts,
            "关联账号",
            ix,
            fy + 4.0,
            60.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        if eligible.len() == 1 {
            let (_, a) = eligible[0];
            let lbl = if a.label.trim().is_empty() {
                crate::main_window::settings::friendly_provider_label(&a.provider)
            } else {
                a.label.clone()
            };
            let soft = SoftMainTokens::resolve(is_dark);
            let icon_pad = if icons.is_some() { 20.0 } else { 0.0 };
            let cap_w = (estimate_text_width_dp(&lbl, 11.0) + 22.0 + icon_pad)
                .clamp(96.0, (iw - 64.0).clamp(96.0, 220.0));
            crate::render::canvas::fill_rounded_rect(
                pm,
                (ix + 64.0) * scale,
                fy * scale,
                cap_w * scale,
                24.0 * scale,
                12.0 * scale,
                rgba_color(soft.card_well_bg),
            );
            if let Some(pool) = icons {
                crate::render::layout_kit::draw_resolved_icon_dp(
                    pm,
                    pool,
                    crate::render::layout_kit::IconRef::resolve(&a.provider),
                    ix + 74.0,
                    fy + 5.0,
                    14.0,
                    scale,
                    is_dark,
                );
            }
            push_text(
                texts,
                fit_dp(&lbl, cap_w - 18.0 - icon_pad, 11.0),
                ix + 74.0 + icon_pad,
                fy + 4.0,
                cap_w - 18.0 - icon_pad,
                16.0,
                TextRole::BodyBold,
                11.0,
                palette.text,
            );
            fy += 28.0;
        } else {
            let active_global = active_hookup_plan_picker_index(st, &eligible);
            // Render ALL eligible accounts in rows of 4 (zero `.take(4)` truncation).
            for (row_idx, chunk) in eligible.chunks(4).enumerate() {
                let row_start = row_idx * 4;
                let row_active =
                    if active_global >= row_start && active_global < row_start + chunk.len() {
                        active_global - row_start
                    } else {
                        usize::MAX
                    };
                let opts: Vec<(String, HitAction)> = chunk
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
                    ix + 64.0,
                    fy,
                    (iw - 64.0).max(160.0),
                    24.0,
                    12.0,
                    scale,
                    &refs,
                    row_active,
                    None,
                    None,
                    palette,
                );
                fy += 28.0;
            }
            fy += 2.0;
        }
    }
    if has_scope {
        let active_scope = crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind(st);
        let scope_opts: &[(&str, &str)] = if st.hookup_provider == "volcengine" {
            &[("Coding Plan", "coding_plan"), ("Agent Plan", "agent_plan")]
        } else {
            &[("Coding Plan", "coding_plan"), ("Token Plan", "token_plan")]
        };
        let sc_items: Vec<(&str, HitAction)> = scope_opts
            .iter()
            .map(|(lbl, val)| {
                (
                    *lbl,
                    HitAction::SettingsSelectHookupPlanScope((*val).to_string()),
                )
            })
            .collect();
        let sc_idx = active_scope
            .and_then(|s| {
                scope_opts
                    .iter()
                    .position(|(_, val)| *val == s.plan_type_str())
            })
            .unwrap_or(0);
        push_text(
            texts,
            "套餐类型",
            ix,
            fy + 4.0,
            60.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let bar_w = if st.hookup_provider == "volcengine" {
            (iw - 196.0).clamp(150.0, 220.0)
        } else {
            (iw - 64.0).clamp(160.0, 240.0)
        };
        draw_segmented_bar(
            pm,
            texts,
            hits,
            ix + 64.0,
            fy,
            bar_w,
            24.0,
            12.0,
            scale,
            &sc_items,
            sc_idx,
            None,
            None,
            palette,
        );
        if st.hookup_provider == "volcengine" {
            let is_team = active_scope.is_some_and(|s| s.is_team());
            let tx = ix + 64.0 + bar_w + 12.0;
            let tw = (iw - (tx - ix)).max(88.0);
            crate::main_window::settings::components::draw_checkbox(
                pm,
                texts,
                hits,
                tx,
                fy,
                tw,
                "企业版席位",
                is_team,
                HitAction::SettingsToggleHookupTeamPlan,
                scale,
                palette,
            );
        }
        fy += 30.0;
    }
    if has_openclaw {
        push_text(
            texts,
            "代理槽位",
            ix,
            fy + 4.0,
            60.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let def_lbl = tpm_core::presentation::labels::openclaw_agent_slot_label("default");
        let main_lbl = tpm_core::presentation::labels::openclaw_agent_slot_label("main");
        let ids = [
            (
                def_lbl.as_str(),
                HitAction::SettingsSelectHookupOpenclawAgent("default".to_string()),
            ),
            (
                main_lbl.as_str(),
                HitAction::SettingsSelectHookupOpenclawAgent("main".to_string()),
            ),
        ];
        let idx = usize::from(st.hookup_openclaw_agent_id == "main");
        draw_segmented_bar(
            pm,
            texts,
            hits,
            ix + 64.0,
            fy,
            160.0_f32.min((iw - 64.0).max(120.0)),
            24.0,
            12.0,
            scale,
            &ids,
            idx,
            None,
            None,
            palette,
        );
    }
    card_h + 6.0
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
