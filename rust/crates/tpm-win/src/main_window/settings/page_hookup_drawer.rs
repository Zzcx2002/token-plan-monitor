#![forbid(unsafe_code)]

//! Default-collapsed inline "微调/还原" drawer extracted from page_hookup_targets.rs.
//! Strictly hides env_key on zcode and minimax_code (FR-COMP-08).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_segmented_bar, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{draw_checkbox, draw_edit_field};
use crate::main_window::settings::hookup_batch_state::CliDrawerOverride;
use crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind;
use crate::main_window::settings::hookup_probe::{
    cli_capabilities, cli_config_path, friendly_api_mode,
};
use crate::main_window::settings::page_hookup_confirm_draw::{
    alert_strip_height, wrap_zh_lines_dp,
};
use crate::main_window::settings::{
    SettingsState, EDIT_HOOK_AUTO_MODE_MODEL, EDIT_HOOK_CLI_MODEL_OVERRIDE, EDIT_HOOK_ENV_KEY,
    EDIT_HOOK_SUBAGENT_MODEL,
};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;
use tpm_core::hookup::zcode_probe::ZCODE_RUNNING_BLOCK_MSG;

pub(super) fn drawer_estimated_height(st: &SettingsState, cli_id: &str, iw: f32) -> f32 {
    let caps = cli_capabilities(cli_id);
    let ovr = st.hookup_batch.cli_overrides.get(cli_id);
    let model_ovr_on = ovr.is_some_and(|o| o.model_override.is_some());
    let mut h = 10.0 + 18.0 + 26.0; // padding + path + override checkbox
    if model_ovr_on {
        h += 53.0;
    } else {
        h += 18.0;
    }
    if !caps.api_modes.is_empty() {
        h += 32.0;
    }
    if caps.auth_styles.len() > 1 {
        h += 32.0;
    }
    if caps.has_reasoning_effort {
        h += 32.0;
    }
    if cli_id == "claude" {
        h += 53.0;
    }
    if caps.auth_styles.contains(&"env_key") {
        h += 53.0;
    }
    if cli_id == "openclaw" {
        h += 32.0;
    }
    if st.hookup_provider == "bailian"
        && st.hookup_api_mode.contains("responses")
        && cli_id != "claude"
        && resolve_plan_scope_kind(st)
            == Some(tpm_core::hookup::matrix::PlanScopeKind::BailianCoding)
    {
        h += 18.0;
    }
    let _ = iw;
    h + 36.0 + 8.0
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_target_drawer(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    cli_id: &'static str,
    x: f32,
    y: f32,
    w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    is_dark: bool,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let caps = cli_capabilities(cli_id);
    let ovr = st.hookup_batch.cli_overrides.get(cli_id);
    let drawer_h = drawer_estimated_height(st, cli_id, w - 24.0);
    let soft = SoftMainTokens::resolve(is_dark);
    if y + drawer_h >= viewport_top - 4.0 && y <= viewport_bot + 4.0 {
        fill_rounded_rect(
            pm,
            x * scale,
            y * scale,
            w * scale,
            drawer_h * scale,
            10.0 * scale,
            rgba_color(soft.card_well_bg),
        );
    }
    let gx = x + 12.0;
    let gw = (w - 24.0).max(160.0);
    let mut dy = y + 10.0;

    let path_str = st
        .hookup_batch
        .probe_for(cli_id)
        .map(|p| p.resolved_path.display().to_string())
        .unwrap_or_else(|| cli_config_path(cli_id).display().to_string());
    push_text(
        texts,
        fit_dp(&format!("配置路径：{path_str}"), gw, 11.0),
        gx,
        dy,
        gw,
        15.0,
        TextRole::Numeric,
        11.0,
        palette.muted,
    );
    dy += 18.0;

    let model_ovr_opt = ovr.and_then(|o| o.model_override.as_deref());
    dy += draw_checkbox(
        pm,
        texts,
        hits,
        gx,
        dy,
        gw,
        "覆写默认模型",
        model_ovr_opt.is_some(),
        HitAction::SettingsToggleCliModelOverride(cli_id.to_string()),
        scale,
        palette,
    ) + 2.0;
    if let Some(ovr_model) = model_ovr_opt {
        dy += draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_HOOK_CLI_MODEL_OVERRIDE,
            "单端覆写模型 ID",
            ovr_model,
            "例如：ark-code-latest",
            gx,
            dy,
            gw,
            false,
            false,
            None,
            0.0,
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
    } else {
        let inherit_lbl = if st.hookup_model.trim().is_empty() {
            "继承顶部统一模型（待选择）".to_string()
        } else {
            format!("继承顶部统一模型：{}", st.hookup_model.trim())
        };
        push_text(
            texts,
            fit_dp(&inherit_lbl, gw, 11.0),
            gx + 22.0,
            dy,
            (gw - 22.0).max(80.0),
            15.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        dy += 18.0;
    }

    if !caps.api_modes.is_empty() {
        push_text(
            texts,
            "协议模式",
            gx,
            dy + 4.0,
            62.0,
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
        let route = resolve_plan_scope_kind(st)
            .and_then(|s| tpm_core::hookup::matrix::lookup_plan_cli_route(s, cli_id));
        let spec = tpm_core::hookup::targets::CliTarget::from_id(cli_id)
            .map(tpm_core::hookup::targets::CliTarget::spec);
        let cur_mode = ovr
            .and_then(|o| o.api_mode.as_deref())
            .or_else(|| route.map(|r| r.api_mode))
            .or_else(|| spec.map(|s| s.default_api_mode))
            .unwrap_or_else(|| caps.api_modes.first().copied().unwrap_or(""));
        let m_idx = caps
            .api_modes
            .iter()
            .position(|m| *m == cur_mode)
            .unwrap_or(0);
        draw_segmented_bar(
            pm,
            texts,
            hits,
            gx + 64.0,
            dy,
            (gw - 64.0).max(150.0),
            24.0,
            12.0,
            scale,
            &m_items,
            m_idx,
            None,
            None,
            palette,
        );
        dy += 32.0;
    }

    // Strictly hide env_key on zcode and minimax_code (allowed_auth_styles == ["api_key"]).
    if caps.auth_styles.len() > 1 {
        push_text(
            texts,
            "认证方式",
            gx,
            dy + 4.0,
            62.0,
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
            .map(|(l, a)| (l.as_str(), a.clone()))
            .collect();
        let route = resolve_plan_scope_kind(st)
            .and_then(|s| tpm_core::hookup::matrix::lookup_plan_cli_route(s, cli_id));
        let spec = tpm_core::hookup::targets::CliTarget::from_id(cli_id)
            .map(tpm_core::hookup::targets::CliTarget::spec);
        let cur_auth = ovr
            .and_then(|o| o.auth_style.as_deref())
            .or_else(|| route.map(|r| r.auth_style))
            .or_else(|| spec.map(|s| s.default_auth_style))
            .unwrap_or("api_key");
        let a_idx = caps
            .auth_styles
            .iter()
            .position(|a| *a == cur_auth)
            .unwrap_or(0);
        draw_segmented_bar(
            pm,
            texts,
            hits,
            gx + 64.0,
            dy,
            (gw - 64.0).max(150.0),
            24.0,
            12.0,
            scale,
            &a_items,
            a_idx,
            None,
            None,
            palette,
        );
        dy += 32.0;
    }

    if caps.has_reasoning_effort {
        push_text(
            texts,
            "思考强度",
            gx,
            dy + 4.0,
            62.0,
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
        let cur_eff = ovr
            .and_then(|o| o.reasoning_effort.as_deref())
            .unwrap_or("");
        let e_idx = EFFORTS.iter().position(|(v, _)| *v == cur_eff).unwrap_or(0);
        draw_segmented_bar(
            pm,
            texts,
            hits,
            gx + 64.0,
            dy,
            (gw - 64.0).max(150.0),
            24.0,
            12.0,
            scale,
            &e_items,
            e_idx,
            None,
            None,
            palette,
        );
        dy += 32.0;
    }

    if cli_id == "claude" {
        let half = (gw - 10.0) * 0.5;
        let sub_val = ovr.and_then(|o| o.subagent_model.as_deref()).unwrap_or("");
        let auto_val = ovr.and_then(|o| o.auto_mode_model.as_deref()).unwrap_or("");
        let h1 = draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_HOOK_SUBAGENT_MODEL,
            "子代理模型（可选）",
            sub_val,
            "留空跟随主模型",
            gx,
            dy,
            half,
            false,
            false,
            None,
            0.0,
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
            auto_val,
            "留空跟随主模型",
            gx + half + 10.0,
            dy,
            half,
            false,
            false,
            None,
            0.0,
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        dy += h1.max(h2);
    }

    if caps.auth_styles.contains(&"env_key") {
        let env_val = ovr.and_then(|o| o.env_key.as_deref()).unwrap_or("");
        dy += draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_HOOK_ENV_KEY,
            "环境变量名（环境变量密钥模式）",
            env_val,
            "OPENAI_API_KEY",
            gx,
            dy,
            gw,
            false,
            false,
            None,
            0.0,
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
    }

    if cli_id == "openclaw" {
        push_text(
            texts,
            "代理槽位",
            gx,
            dy + 4.0,
            62.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let def_lbl = tpm_core::presentation::labels::openclaw_agent_slot_label("default");
        let main_lbl = tpm_core::presentation::labels::openclaw_agent_slot_label("main");
        let cur_oc = ovr
            .and_then(|o| o.openclaw_agent_id.as_deref())
            .unwrap_or(&st.hookup_openclaw_agent_id);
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
        draw_segmented_bar(
            pm,
            texts,
            hits,
            gx + 64.0,
            dy,
            160.0_f32.min((gw - 64.0).max(120.0)),
            24.0,
            12.0,
            scale,
            &ids,
            usize::from(
                cur_oc.trim().is_empty()
                    || cur_oc == tpm_core::hookup::openclaw_cli::DEFAULT_OPENCLAW_AGENT_ID,
            ),
            None,
            None,
            palette,
        );
        dy += 32.0;
    }

    let mut ax = gx;
    draw_action_button(
        pm,
        texts,
        hits,
        ax,
        dy + 2.0,
        96.0,
        26.0,
        scale,
        "打开配置目录",
        false,
        HitAction::SettingsOpenHookupConfigDir,
        palette,
    );
    ax += 104.0;
    if caps.has_restore {
        draw_action_button(
            pm,
            texts,
            hits,
            ax,
            dy + 2.0,
            116.0,
            26.0,
            scale,
            "恢复默认配置",
            false,
            HitAction::SettingsRestoreHookup,
            palette,
        );
        ax += 124.0;
    }
    if ovr.is_some_and(CliDrawerOverride::is_active) && ax + 78.0 <= gx + gw {
        draw_action_button(
            pm,
            texts,
            hits,
            ax,
            dy + 2.0,
            78.0,
            26.0,
            scale,
            "恢复继承",
            false,
            HitAction::SettingsClearCliOverride(cli_id.to_string()),
            palette,
        );
    }
    drawer_h
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_zcode_warning_strip(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    ix: f32,
    y: f32,
    iw: f32,
    is_dark: bool,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let soft = SoftMainTokens::resolve(is_dark);
    let btn_w = 72.0;
    let text_w = (iw - btn_w - 28.0).max(120.0);
    let lines = wrap_zh_lines_dp(ZCODE_RUNNING_BLOCK_MSG, text_w, 11.0);
    let h =
        (lines.len() as f32 * 15.0 + 16.0).max(alert_strip_height(text_w, ZCODE_RUNNING_BLOCK_MSG));
    fill_rounded_rect(
        pm,
        ix * scale,
        y * scale,
        iw * scale,
        h * scale,
        8.0 * scale,
        hex_color(palette.status_warning_tint, 255),
    );
    stroke_rounded_rect(
        pm,
        ix * scale,
        y * scale,
        iw * scale,
        h * scale,
        8.0 * scale,
        1.0,
        rgba_color(soft.warning_border),
    );
    let ty = y + (h - lines.len() as f32 * 15.0) * 0.5;
    for (i, line) in lines.iter().enumerate() {
        push_text(
            texts,
            line.as_str(),
            ix + 10.0,
            ty + i as f32 * 15.0,
            text_w,
            15.0,
            TextRole::Body,
            11.0,
            palette.status_warning_text,
        );
    }
    draw_action_button(
        pm,
        texts,
        hits,
        ix + iw - btn_w - 8.0,
        y + (h - 24.0) * 0.5,
        btn_w,
        24.0,
        scale,
        "重新检测",
        false,
        HitAction::SettingsReprobeZcode,
        palette,
    );
    h
}
