#![forbid(unsafe_code)]

//! Settings Page 5 L2 (`hookup:advanced`) extracted from `page_hookup.rs` (`M-17`).
//! Adds `subagent_model`, `auto_mode_model`, region override, and target config path preview.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_segmented_bar, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    draw_collapsible_guide, draw_collapsible_header, draw_edit_field,
};
use crate::main_window::settings::hookup_probe::{
    cli_config_path, friendly_api_mode, CliCapabilities,
};
use crate::main_window::settings::{
    SettingsState, EDIT_HOOK_AUTO_MODE_MODEL, EDIT_HOOK_ENV_KEY, EDIT_HOOK_SUBAGENT_MODEL,
};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

pub const HOOKUP_REGION_OVERRIDES: [(&str, &str); 4] = [
    ("", "默认"),
    ("cn", "中国"),
    ("sgp", "新加坡"),
    ("ams", "阿姆斯特丹"),
];

/// Regional override options restricted to providers with real regional endpoints (`M-2`).
pub fn region_overrides_for_provider(provider: &str) -> &'static [(&'static str, &'static str)] {
    match provider {
        "xiaomi_mimo" => &HOOKUP_REGION_OVERRIDES,
        _ => &[],
    }
}

/// Resolve effective Base URL for `(provider, region_override)` via `matrix` (mode-aware).
pub fn effective_hookup_base_url_for_mode(
    provider: &str,
    cli_id: &str,
    api_mode: &str,
    plan_scope: &str,
    region_override: &str,
    fallback: &str,
) -> String {
    let scope_str = match plan_scope {
        "agent_plan" | "agent" => "agent_plan",
        "coding_plan" | "coding" => "coding_plan",
        "token_plan" | "token" => "token_plan",
        _ => match provider {
            "volcengine" | "bailian" => "coding_plan",
            "xiaomi_mimo" => "token_plan",
            _ => return fallback.to_string(),
        },
    };
    if let Some(scope) =
        tpm_core::hookup::matrix::PlanScopeKind::from_provider_and_scope(provider, scope_str, false)
    {
        if let Some(spec) = tpm_core::hookup::matrix::lookup_plan_cli_route(scope, cli_id) {
            let region = if region_override.is_empty() {
                scope.default_region()
            } else {
                region_override
            };
            if let Ok(url) =
                tpm_core::hookup::matrix::resolve_route_base_url_for_mode(spec, region, api_mode)
            {
                return url;
            }
        }
    }
    fallback.to_string()
}

/// Resolve effective Base URL for `(provider, region_override)` (Anthropic-default compat wrapper).
#[cfg(test)]
pub fn effective_hookup_base_url(provider: &str, region_override: &str, fallback: &str) -> String {
    let default_scope = if provider == "volcengine" {
        "agent_plan"
    } else {
        ""
    };
    effective_hookup_base_url_for_mode(
        provider,
        "claude",
        "anthropic_messages",
        default_scope,
        region_override,
        fallback,
    )
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_hookup_advanced_section(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    caps: &CliCapabilities,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let start_y = y;
    let adv_exp = st.is_expanded("hookup:advanced");
    y = draw_collapsible_header(
        pm,
        texts,
        hits,
        "hookup:advanced",
        origin_x,
        y,
        content_w,
        "协议、认证、子模型与目标路径",
        Some(caps.display_name),
        None,
        adv_exp,
        scale,
        palette,
    );
    if !adv_exp {
        return y - start_y;
    }

    let _defer_edits =
        crate::main_window::tokens_share::SectionEditDeferGuard::enter("hookup:advanced");
    let guide_top = y;
    let gx = origin_x + 22.0;
    let gw = content_w - 26.0;

    // Target config file path preview
    let target_path = st
        .hookup_batch
        .probe_for(&st.hookup_cli)
        .map(|p| p.resolved_path.display().to_string())
        .unwrap_or_else(|| cli_config_path(&st.hookup_cli).display().to_string());
    push_text(
        texts,
        fit_dp(&format!("写入目标：{target_path}"), gw, 11.0),
        gx,
        y + 2.0,
        gw,
        15.0,
        TextRole::Numeric,
        11.0,
        palette.muted,
    );
    y += 20.0;

    if !caps.api_modes.is_empty() {
        push_text(
            texts,
            "协议模式",
            gx,
            y + 4.0,
            68.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let m_items: Vec<(&str, HitAction)> = caps
            .api_modes
            .iter()
            .map(|m| {
                (
                    friendly_api_mode(m),
                    HitAction::SettingsSelectHookupApiMode((*m).to_string()),
                )
            })
            .collect();
        let m_idx = caps
            .api_modes
            .iter()
            .position(|m| *m == st.hookup_api_mode)
            .unwrap_or(0);
        draw_segmented_bar(
            pm,
            texts,
            hits,
            gx + 70.0,
            y,
            (gw - 70.0).max(160.0),
            26.0,
            13.0,
            scale,
            &m_items,
            m_idx,
            None,
            None,
            palette,
        );
        y += 34.0;
        let is_bailian_responses = matches!(
            st.hookup_cli.as_str(),
            "codex" | "opencode" | "hermes" | "openclaw"
        ) && matches!(
            st.hookup_api_mode.as_str(),
            "responses" | "openai-responses"
        );
        if is_bailian_responses
            && st.hookup_provider == "bailian"
            && crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind(st)
                == Some(tpm_core::hookup::matrix::PlanScopeKind::BailianCoding)
        {
            push_text(
                texts,
                "百炼 Coding Plan 仅支持 Chat 协议，Responses 将被硬拦截。",
                gx + 70.0,
                y - 4.0,
                (gw - 70.0).max(120.0),
                15.0,
                TextRole::BodyBold,
                11.0,
                palette.danger_text,
            );
            y += 16.0;
        }
    }
    if !caps.auth_styles.is_empty() {
        push_text(
            texts,
            "认证方式",
            gx,
            y + 4.0,
            68.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let a_labels: Vec<(String, HitAction)> = caps
            .auth_styles
            .iter()
            .map(|a| {
                (
                    tpm_core::presentation::labels::auth_style_display_name(a),
                    HitAction::SettingsSelectHookupAuthStyle((*a).to_string()),
                )
            })
            .collect();
        let a_items: Vec<(&str, HitAction)> = a_labels
            .iter()
            .map(|(l, act)| (l.as_str(), act.clone()))
            .collect();
        let a_idx = caps
            .auth_styles
            .iter()
            .position(|a| *a == st.hookup_auth_style)
            .unwrap_or(0);
        draw_segmented_bar(
            pm,
            texts,
            hits,
            gx + 70.0,
            y,
            (gw - 70.0).max(160.0),
            26.0,
            13.0,
            scale,
            &a_items,
            a_idx,
            None,
            None,
            palette,
        );
        y += 34.0;
    }
    if caps.has_reasoning_effort {
        push_text(
            texts,
            "思考强度",
            gx,
            y + 4.0,
            68.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        const EFFORTS: [(&str, &str); 4] = [
            ("", "默认"),
            ("low", "低"),
            ("medium", "中"),
            ("high", "高"),
        ];
        let e_items: Vec<(&str, HitAction)> = EFFORTS
            .iter()
            .map(|(v, l)| (*l, HitAction::SettingsSelectHookupEffort((*v).to_string())))
            .collect();
        let e_idx = EFFORTS
            .iter()
            .position(|(v, _)| *v == st.hookup_reasoning_effort)
            .unwrap_or(0);
        draw_segmented_bar(
            pm,
            texts,
            hits,
            gx + 70.0,
            y,
            (gw - 70.0).max(160.0),
            26.0,
            13.0,
            scale,
            &e_items,
            e_idx,
            None,
            None,
            palette,
        );
        y += 34.0;
    }

    // Region override restricted to providers with real regional endpoints (`M-2`).
    let reg_opts = region_overrides_for_provider(&st.hookup_provider);
    if !reg_opts.is_empty() {
        push_text(
            texts,
            "区域覆写",
            gx,
            y + 4.0,
            68.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let r_items: Vec<(&str, HitAction)> = reg_opts
            .iter()
            .map(|(v, l)| (*l, HitAction::SettingsSelectHookupRegion((*v).to_string())))
            .collect();
        let r_idx = reg_opts
            .iter()
            .position(|(v, _)| *v == st.hookup_region_override)
            .unwrap_or(0);
        draw_segmented_bar(
            pm,
            texts,
            hits,
            gx + 70.0,
            y,
            (gw - 70.0).max(160.0),
            26.0,
            13.0,
            scale,
            &r_items,
            r_idx,
            None,
            None,
            palette,
        );
        y += 34.0;
    }

    if st.hookup_cli == "claude" {
        let half = (gw - 12.0) * 0.5;
        let h1 = draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_HOOK_SUBAGENT_MODEL,
            "子代理模型（可选）",
            &st.hookup_subagent_model,
            "留空跟随主模型",
            gx,
            y,
            half,
            false,
            false,
            st.field_error(EDIT_HOOK_SUBAGENT_MODEL),
            st.shake_for(EDIT_HOOK_SUBAGENT_MODEL),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        let h2 = draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_HOOK_AUTO_MODE_MODEL,
            "自动模式模型（可选）",
            &st.hookup_auto_mode_model,
            "留空跟随主模型",
            gx + half + 12.0,
            y,
            half,
            false,
            false,
            st.field_error(EDIT_HOOK_AUTO_MODE_MODEL),
            st.shake_for(EDIT_HOOK_AUTO_MODE_MODEL),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        y += h1.max(h2);
    }

    if caps.auth_styles.contains(&"env_key") {
        y += draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_HOOK_ENV_KEY,
            "环境变量名（环境变量密钥模式）",
            &st.hookup_env_key,
            "OPENAI_API_KEY",
            gx,
            y,
            gw,
            false,
            false,
            st.field_error(EDIT_HOOK_ENV_KEY),
            st.shake_for(EDIT_HOOK_ENV_KEY),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
    }
    draw_collapsible_guide(pm, origin_x, guide_top, y, scale, palette);
    y - start_y
}
