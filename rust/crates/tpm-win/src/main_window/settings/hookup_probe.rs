#![forbid(unsafe_code)]

//! Real 9-CLI disk hookup status badge probe & config directory opener.

#[cfg(test)]
use std::path::Path;
use std::path::PathBuf;

use tpm_core::hookup::targets::{CliTarget, HOOKUP_TARGETS};
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::settings::hookup_paths::{user_home, HookupEnv};
use crate::main_window::settings::SettingsState;

#[cfg_attr(not(test), allow(dead_code))]
pub const HOOKUP_CLIS: [(&str, &str); 9] = [
    (HOOKUP_TARGETS[0].id, HOOKUP_TARGETS[0].display_name),
    (HOOKUP_TARGETS[1].id, HOOKUP_TARGETS[1].display_name),
    (HOOKUP_TARGETS[2].id, HOOKUP_TARGETS[2].display_name),
    (HOOKUP_TARGETS[3].id, HOOKUP_TARGETS[3].display_name),
    (HOOKUP_TARGETS[4].id, HOOKUP_TARGETS[4].display_name),
    (HOOKUP_TARGETS[5].id, HOOKUP_TARGETS[5].display_name),
    (HOOKUP_TARGETS[6].id, HOOKUP_TARGETS[6].display_name),
    (HOOKUP_TARGETS[7].id, HOOKUP_TARGETS[7].display_name),
    (HOOKUP_TARGETS[8].id, HOOKUP_TARGETS[8].display_name),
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
    pub brand_icon: &'static str,
    pub has_restore: bool,
    pub has_reasoning_effort: bool,
    pub api_modes: &'static [&'static str],
    pub auth_styles: &'static [&'static str],
    pub primary_btn: &'static str,
    pub restore_btn: &'static str,
}

pub fn cli_capabilities(cli_id: &str) -> CliCapabilities {
    let spec = CliTarget::from_id(cli_id)
        .unwrap_or(CliTarget::Claude)
        .spec();
    let (api_modes, auth_styles) = if spec.target == CliTarget::Claude {
        (&[][..], &[][..])
    } else {
        (spec.allowed_api_modes, spec.allowed_auth_styles)
    };
    CliCapabilities {
        id: spec.id,
        display_name: spec.display_name,
        brand_icon: spec.brand_icon,
        has_restore: true,
        has_reasoning_effort: spec.supports_reasoning_effort,
        api_modes,
        auth_styles,
        primary_btn: spec.primary_button_label,
        restore_btn: spec.restore_button_label,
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

/// Probe disk state using explicit `home` and `env`, delegating to `tpm_core::hookup::probe`.
pub use tpm_core::hookup::probe::{
    probe_all_batch_clis_with_env, probe_cli_hookup_badge, probe_cli_hookup_badge_with_env,
};

/// Friendly Chinese/short label for raw API protocol enums.
pub fn friendly_api_mode(raw: &str) -> &'static str {
    match raw {
        "openai"
        | "chat"
        | "chat_completions"
        | "openai-completions"
        | "openai-chat-completions" => "Chat",
        "responses" | "codex_responses" | "openai-responses" | "openai_responses" => "Responses",
        "anthropic" | "anthropic_messages" | "anthropic-messages" => "Anthropic",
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

/// Height consumed by Zone 1 inline plan account/scope rows (no outer card chrome).
pub(super) fn hookup_zone1_picker_height(st: &SettingsState) -> f32 {
    let eligible = hookup_eligible_plan_accounts(st);
    let has_accounts = st.hookup_source_kind == "plan" && !eligible.is_empty();
    let has_scope = st.hookup_source_kind == "plan"
        && matches!(st.hookup_provider.as_str(), "volcengine" | "bailian");
    let has_bailian_ep = st.hookup_source_kind == "plan"
        && crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind(st)
            == Some(tpm_core::hookup::matrix::PlanScopeKind::BailianCoding);
    (if has_accounts { 28.0 } else { 0.0 })
        + (if has_scope { 30.0 } else { 0.0 })
        + (if has_bailian_ep { 48.0 } else { 0.0 })
}

/// Cardless account/scope/OpenClaw picker rows embedded directly inside Zone 1 or drawer.
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_hookup_context_pickers_inner(
    pm: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<crate::main_window::controls::TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    st: &crate::main_window::settings::SettingsState,
    icons: Option<&crate::render::brand_icons::BrandIconPool>,
    is_dark: bool,
    ix: f32,
    y: f32,
    iw: f32,
    show_openclaw: bool,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) -> f32 {
    use crate::main_window::controls::{
        draw_segmented_bar, estimate_text_width_dp, fit_dp, push_text, HitAction,
    };
    use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
    use crate::win32_sys::dwrite::TextRole;

    let eligible = hookup_eligible_plan_accounts(st);
    let has_accounts = st.hookup_source_kind == "plan" && !eligible.is_empty();
    let has_scope = st.hookup_source_kind == "plan"
        && matches!(st.hookup_provider.as_str(), "volcengine" | "bailian");
    let has_openclaw = show_openclaw && st.hookup_cli == "openclaw";
    let mut fy = y;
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
        } else if eligible.len() >= 4 {
            let active_global = active_hookup_plan_picker_index(st, &eligible);
            let cur_lbl = eligible
                .get(active_global)
                .map(|(_, a)| {
                    if a.label.trim().is_empty() {
                        crate::main_window::settings::friendly_provider_label(&a.provider)
                    } else {
                        a.label.clone()
                    }
                })
                .unwrap_or_else(|| "选择套餐账号".to_string());
            let sel_w = (iw - 64.0).clamp(160.0, 260.0);
            crate::main_window::controls::draw_fluent_select(
                pm,
                texts,
                hits,
                ix + 64.0,
                fy,
                sel_w,
                26.0,
                scale,
                &cur_lbl,
                None,
                st.hookup_batch.account_dropdown_open,
                false,
                HitAction::SettingsToggleHookupAccountDropdown,
                palette,
            );
            if st.hookup_batch.account_dropdown_open {
                let opts: Vec<(String, bool, HitAction)> = eligible
                    .iter()
                    .enumerate()
                    .map(|(pos, (orig_idx, a))| {
                        let lbl = if a.label.trim().is_empty() {
                            crate::main_window::settings::friendly_provider_label(&a.provider)
                        } else {
                            a.label.clone()
                        };
                        (
                            lbl,
                            pos == active_global,
                            HitAction::SettingsSelectHookupPlanAccount(*orig_idx),
                        )
                    })
                    .collect();
                crate::main_window::overlay::enqueue_or_draw_select_popup(
                    pm,
                    texts,
                    hits,
                    ix + 64.0,
                    fy,
                    fy + 28.0,
                    sel_w,
                    scale,
                    &opts,
                    None,
                    palette,
                );
            }
            fy += 28.0;
        } else {
            let active_global = active_hookup_plan_picker_index(st, &eligible);
            let opts: Vec<(String, HitAction)> = eligible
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
                active_global,
                None,
                None,
                palette,
            );
            fy += 28.0;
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
    if st.hookup_source_kind == "plan"
        && crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind(st)
            == Some(tpm_core::hookup::matrix::PlanScopeKind::BailianCoding)
    {
        let norm_ep = tpm_core::hookup::matrix::normalize_bailian_coding_endpoint(
            &st.hookup_bailian_coding_endpoint,
        )
        .unwrap_or(tpm_core::hookup::matrix::BAILIAN_CODING_ENDPOINT_CN);
        let ep_idx = usize::from(norm_ep == tpm_core::hookup::matrix::BAILIAN_CODING_ENDPOINT_INTL);
        push_text(
            texts,
            "接入节点",
            ix,
            fy + 4.0,
            60.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        draw_segmented_bar(
            pm,
            texts,
            hits,
            ix + 64.0,
            fy,
            (iw - 64.0).clamp(160.0, 220.0),
            24.0,
            12.0,
            scale,
            &[
                (
                    "国内站",
                    HitAction::SettingsSelectBailianCodingEndpoint(
                        tpm_core::hookup::matrix::BAILIAN_CODING_ENDPOINT_CN.to_string(),
                    ),
                ),
                (
                    "国际站",
                    HitAction::SettingsSelectBailianCodingEndpoint(
                        tpm_core::hookup::matrix::BAILIAN_CODING_ENDPOINT_INTL.to_string(),
                    ),
                ),
            ],
            ep_idx,
            None,
            None,
            palette,
        );
        push_text(
            texts,
            fit_dp(
                tpm_core::hookup::matrix::BAILIAN_CODING_QUOTA_BEIJING_ONLY_HINT,
                (iw - 64.0).max(120.0),
                10.0,
            ),
            ix + 64.0,
            fy + 27.0,
            (iw - 64.0).max(120.0),
            15.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
        fy += 48.0;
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
        let idx = usize::from(
            st.hookup_openclaw_agent_id.trim().is_empty()
                || st.hookup_openclaw_agent_id
                    == tpm_core::hookup::openclaw_cli::DEFAULT_OPENCLAW_AGENT_ID,
        );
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
        fy += 28.0;
    }
    fy - y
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
