#![forbid(unsafe_code)]

//! Settings Page 5 — **`Agent 接入` (`claude`)**:
//! - Top 4-CLI switcher (`Claude Code` / `Codex` / `Hermes` / `OpenClaw`) + status badge
//! - Exact capability matrix (`win32_ui_parity_spec.md` §4.4 F):
//!   * NO Restore Default button on Claude
//!   * `reasoning_effort` (`""`/`low`/`medium`/`high`) on Codex & Hermes ONLY
//!   * `api_modes` / `auth_styles` on Hermes & OpenClaw (`bearer`/`env_key` on Codex)
//! - `HookupSourceBar` (Row 1 provider + Row 2 `"配置来源"` manual/plan/proxy; MiMo official
//!   `"复用监控 API Key"` with strict `tp-` vs `sk-` guard)
//! - Real `tpm_core::hookup::*` comment-preserving writers gated by all 7 exact native confirmations.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_segmented_bar, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    draw_badge_pill, draw_checkbox, draw_collapsible_guide, draw_collapsible_header,
    draw_edit_field, draw_feedback_banner, BadgeTone,
};
use crate::main_window::settings::{
    SettingsState, EDIT_HOOK_BASE_URL, EDIT_HOOK_ENV_KEY, EDIT_HOOK_KEY, EDIT_HOOK_MODEL,
};
use crate::render::canvas::{draw_card, hex_color};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

pub const HOOKUP_CLIS: [(&str, &str); 4] = [
    ("claude", "Claude Code"),
    ("codex", "Codex"),
    ("hermes", "Hermes"),
    ("openclaw", "OpenClaw"),
];

pub const HOOKUP_PROVIDERS: [(&str, &str); 4] = [
    ("volcengine", "火山方舟"),
    ("bailian", "阿里百炼"),
    ("xiaomi_mimo", "小米 MiMo"),
    ("custom", "自定义"),
];

/// Exact 4-CLI capability matrix matching `win32_ui_parity_spec.md` §4.4 F.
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
            has_restore: false, // Claude strictly omits Restore Default
            has_reasoning_effort: false,
            api_modes: &[],
            auth_styles: &[],
            primary_btn: "写入 Claude 配置",
            restore_btn: "",
        },
    }
}

#[allow(clippy::too_many_arguments)]
pub fn render_hookup_page(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y;
    let caps = cli_capabilities(&st.hookup_cli);

    // Top 4-CLI switcher + status pill
    let cli_items: Vec<(&str, HitAction)> = HOOKUP_CLIS
        .iter()
        .map(|(id, lbl)| (*lbl, HitAction::SettingsSelectHookupCli((*id).to_string())))
        .collect();
    let cli_idx = HOOKUP_CLIS
        .iter()
        .position(|(id, _)| *id == st.hookup_cli)
        .unwrap_or(0);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        y,
        (content_w - 110.0).max(260.0),
        30.0,
        8.0,
        scale,
        &cli_items,
        cli_idx,
        None,
        palette,
    );
    draw_badge_pill(
        pm,
        texts,
        origin_x + content_w - 100.0,
        y + 5.0,
        &st.hookup_status_badge,
        BadgeTone::Info,
        scale,
        palette,
    );
    y += 40.0;

    if let Some((msg, is_err)) = st.hookup_feedback.as_ref() {
        y += draw_feedback_banner(
            pm, texts, origin_x, y, content_w, msg, *is_err, scale, palette,
        ) + 10.0;
    }

    // HookupSourceBar (Row 1 provider + Row 2 "配置来源")
    let has_mimo_reuse = st.hookup_provider == "xiaomi_mimo";
    let sb_h = if has_mimo_reuse { 102.0 } else { 76.0 };
    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        sb_h * scale,
        12.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    let ix = origin_x + 14.0;
    let iw = content_w - 28.0;
    push_text(
        texts,
        "服务商",
        ix,
        y + 14.0,
        62.0,
        16.0,
        TextRole::Body,
        11.5,
        palette.muted,
    );
    let prov_items: Vec<(&str, HitAction)> = HOOKUP_PROVIDERS
        .iter()
        .map(|(id, lbl)| {
            (
                *lbl,
                HitAction::SettingsSelectHookupProvider((*id).to_string()),
            )
        })
        .collect();
    let prov_idx = HOOKUP_PROVIDERS
        .iter()
        .position(|(id, _)| *id == st.hookup_provider)
        .unwrap_or(0);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        ix + 64.0,
        y + 10.0,
        (iw - 64.0).max(160.0),
        26.0,
        7.0,
        scale,
        &prov_items,
        prov_idx,
        None,
        palette,
    );
    push_text(
        texts,
        "配置来源",
        ix,
        y + 46.0,
        62.0,
        16.0,
        TextRole::Body,
        11.5,
        palette.muted,
    );
    let src_items = [
        (
            "手动填写",
            HitAction::SettingsSelectHookupSource("manual".to_string()),
        ),
        (
            "套餐账号",
            HitAction::SettingsSelectHookupSource("plan".to_string()),
        ),
        (
            "本地代理",
            HitAction::SettingsSelectHookupSource("proxy".to_string()),
        ),
    ];
    let src_idx = match st.hookup_source_kind.as_str() {
        "plan" => 1,
        "proxy" => 2,
        _ => 0,
    };
    draw_segmented_bar(
        pm,
        texts,
        hits,
        ix + 64.0,
        y + 42.0,
        (iw - 64.0).max(160.0),
        26.0,
        7.0,
        scale,
        &src_items,
        src_idx,
        None,
        palette,
    );
    if has_mimo_reuse {
        draw_checkbox(
            pm,
            texts,
            hits,
            ix + 64.0,
            y + 74.0,
            iw - 64.0,
            "复用监控 API Key（严格校验 tp- / ttp- 前缀，拒绝 sk-）",
            st.hookup_reuse_mimo_key,
            HitAction::SettingsToggleMimoReuse,
            scale,
            palette,
        );
    }
    y += sb_h + 12.0;

    // L1 Core Hookup Form (dynamic card height so validation errors / model chips never overflow).
    let form_y = y;
    let err_extra = [EDIT_HOOK_MODEL, EDIT_HOOK_KEY, EDIT_HOOK_BASE_URL]
        .iter()
        .filter(|id| st.field_error(**id).is_some())
        .count() as f32
        * 18.0;
    let chips_h = crate::main_window::settings::page_hookup_models::fetched_model_chips_height(
        &st.hookup_fetched_models,
    );
    let form_h = 224.0 + err_extra + chips_h;
    draw_card(
        pm,
        origin_x * scale,
        form_y * scale,
        content_w * scale,
        form_h * scale,
        12.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    let mut fy = form_y + 12.0;
    let model_h = draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_HOOK_MODEL,
        "模型 ID",
        &st.hookup_model,
        "例如：claude-sonnet-4-6 / gpt-5",
        ix,
        fy,
        (iw - 98.0).max(120.0),
        false,
        false,
        st.field_error(EDIT_HOOK_MODEL),
        st.shake_for(EDIT_HOOK_MODEL),
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        ix + iw - 90.0,
        fy + 18.0,
        90.0,
        29.0,
        scale,
        "刷新模型",
        false,
        HitAction::SettingsFetchHookupModels,
        palette,
    );
    fy += model_h;
    fy += crate::main_window::settings::page_hookup_models::draw_fetched_model_chips(
        pm, texts, hits, st, ix, fy, iw, scale, palette,
    );
    fy += draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_HOOK_KEY,
        "推理 API Key（仅传给 CLI 写入确认，不写入 auth.json / .env / OAuth）",
        &st.hookup_api_key,
        if st.hookup_provider == "xiaomi_mimo" {
            "tp-..."
        } else {
            "sk-..."
        },
        ix,
        fy,
        iw,
        true,
        st.is_revealed(EDIT_HOOK_KEY),
        st.field_error(EDIT_HOOK_KEY),
        st.shake_for(EDIT_HOOK_KEY),
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );
    fy += draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_HOOK_BASE_URL,
        "Base URL",
        &st.hookup_base_url,
        "https://...",
        ix,
        fy,
        iw,
        false,
        false,
        st.field_error(EDIT_HOOK_BASE_URL),
        st.shake_for(EDIT_HOOK_BASE_URL),
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );

    draw_action_button(
        pm,
        texts,
        hits,
        ix,
        fy + 6.0,
        142.0,
        28.0,
        scale,
        caps.primary_btn,
        true,
        HitAction::SettingsApplyHookup,
        palette,
    );
    if caps.has_restore {
        draw_action_button(
            pm,
            texts,
            hits,
            ix + 150.0,
            fy + 6.0,
            142.0,
            28.0,
            scale,
            caps.restore_btn,
            false,
            HitAction::SettingsRestoreHookup,
            palette,
        );
    }
    y = form_y + form_h + 12.0;

    // L2 CLI Advanced parameters (`api_modes`, `auth_styles`, `reasoning_effort`, `env_key`)
    let adv_exp = st.is_expanded("hookup:advanced");
    let body_y = draw_collapsible_header(
        pm,
        texts,
        hits,
        "hookup:advanced",
        origin_x,
        y,
        content_w,
        "协议、认证与思考强度参数",
        Some(caps.display_name),
        None,
        adv_exp,
        scale,
        palette,
    );
    y = body_y;
    if adv_exp {
        let guide_top = y;
        let gx = origin_x + 22.0;
        let gw = content_w - 26.0;
        if !caps.api_modes.is_empty() {
            push_text(
                texts,
                "协议模式",
                gx,
                y + 4.0,
                68.0,
                16.0,
                TextRole::Body,
                11.5,
                palette.muted,
            );
            let m_items: Vec<(&str, HitAction)> = caps
                .api_modes
                .iter()
                .map(|m| (*m, HitAction::SettingsSelectHookupApiMode((*m).to_string())))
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
                6.0,
                scale,
                &m_items,
                m_idx,
                None,
                palette,
            );
            y += 34.0;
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
                11.5,
                palette.muted,
            );
            let a_items: Vec<(&str, HitAction)> = caps
                .auth_styles
                .iter()
                .map(|a| {
                    (
                        *a,
                        HitAction::SettingsSelectHookupAuthStyle((*a).to_string()),
                    )
                })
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
                6.0,
                scale,
                &a_items,
                a_idx,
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
                11.5,
                palette.muted,
            );
            const EFFORTS: [(&str, &str); 4] = [
                ("", "默认"),
                ("low", "low"),
                ("medium", "medium"),
                ("high", "high"),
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
                6.0,
                scale,
                &e_items,
                e_idx,
                None,
                palette,
            );
            y += 34.0;
        }
        y += draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_HOOK_ENV_KEY,
            "环境变量名（env_key 模式）",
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
        draw_collapsible_guide(pm, origin_x, guide_top, y, scale, palette);
    }

    y - start_y + 12.0
}
