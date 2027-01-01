#![forbid(unsafe_code)]

//! Inline `key_pool_hint` banner, scope-aware API key placeholders, and
//! `hookup_probe_auth` red block banner (`AC-H1-01` / `AC-H1-02` / `§2.2`).

use tiny_skia::PixmapMut;
use tpm_core::hookup::matrix::lookup_plan_cli_route;
use tpm_core::hookup::resolve_context::key_placeholder_for_scope;

use crate::main_window::controls::{push_text, TextBufItem};
use crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind;
use crate::main_window::settings::page_hookup_confirm_draw::wrap_zh_lines_dp;
use crate::main_window::settings::SettingsState;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::palette_presets::active_frame_palette;
use crate::state_dashboard::PaletteId;
use crate::win32_sys::dwrite::TextRole;

pub const BANNER_RADIUS_DP: f32 = 6.0;
pub const BANNER_PAD_X_DP: f32 = 10.0;
pub const BANNER_PAD_Y_DP: f32 = 6.0;
pub const BANNER_LINE_H_DP: f32 = 15.0;
pub const BANNER_FONT_DP: f32 = 11.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct InlineBannerColors {
    pub fg: &'static str,
    pub bg: &'static str,
    pub border: Option<&'static str>,
}

/// Exact `§2.2` color tokens for inline `key_pool_hint` banner across Std/HC Light/Dark.
pub const fn key_pool_hint_colors(is_dark: bool, is_hc: bool) -> InlineBannerColors {
    match (is_dark, is_hc) {
        (false, false) => InlineBannerColors {
            fg: "#1E3A8A",
            bg: "#EFF4FF",
            border: None,
        },
        (true, false) => InlineBannerColors {
            fg: "#BFDBFE",
            bg: "#1A2438",
            border: None,
        },
        (false, true) => InlineBannerColors {
            fg: "#083EA0",
            bg: "#EEF2FA",
            border: Some("#083EA0"),
        },
        (true, true) => InlineBannerColors {
            fg: "#B8E0FF",
            bg: "#141B29",
            border: Some("#B8E0FF"),
        },
    }
}

/// Exact `§2.2` color tokens for inline `401`/`403` probe block banner across Std/HC Light/Dark.
pub const fn probe_auth_block_colors(is_dark: bool, is_hc: bool) -> InlineBannerColors {
    match (is_dark, is_hc) {
        (false, false) => InlineBannerColors {
            fg: "#B91C1C",
            bg: "#FEF2F2",
            border: None,
        },
        (true, false) => InlineBannerColors {
            fg: "#FCA5A5",
            bg: "#2D1719",
            border: None,
        },
        (false, true) => InlineBannerColors {
            fg: "#7F1D1D",
            bg: "#FEF2F2",
            border: Some("#7F1D1D"),
        },
        (true, true) => InlineBannerColors {
            fg: "#FECACA",
            bg: "#2A1214",
            border: Some("#FECACA"),
        },
    }
}

pub fn is_current_palette_hc() -> bool {
    active_frame_palette() == PaletteId::Hc
}

pub fn inline_banner_height(w: f32, text: &str) -> f32 {
    if text.trim().is_empty() {
        return 0.0;
    }
    let avail = (w - BANNER_PAD_X_DP * 2.0).max(80.0);
    let lines = wrap_zh_lines_dp(text, avail, BANNER_FONT_DP);
    BANNER_PAD_Y_DP * 2.0 + lines.len().max(1) as f32 * BANNER_LINE_H_DP
}

#[allow(clippy::too_many_arguments)]
fn draw_inline_banner(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    text: &str,
    colors: InlineBannerColors,
    role: TextRole,
    scale: f32,
) -> f32 {
    if text.trim().is_empty() {
        return 0.0;
    }
    let avail = (w - BANNER_PAD_X_DP * 2.0).max(80.0);
    let lines = wrap_zh_lines_dp(text, avail, BANNER_FONT_DP);
    let h = BANNER_PAD_Y_DP * 2.0 + lines.len().max(1) as f32 * BANNER_LINE_H_DP;
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        BANNER_RADIUS_DP * scale,
        hex_color(colors.bg, 255),
    );
    if let Some(border_hex) = colors.border {
        stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            w * scale,
            h * scale,
            BANNER_RADIUS_DP * scale,
            1.0,
            hex_color(border_hex, 255),
        );
    }
    for (i, line) in lines.iter().enumerate() {
        push_text(
            texts,
            line,
            x + BANNER_PAD_X_DP,
            y + BANNER_PAD_Y_DP + i as f32 * BANNER_LINE_H_DP,
            avail,
            BANNER_LINE_H_DP,
            role,
            BANNER_FONT_DP,
            colors.fg,
        );
    }
    h
}

#[allow(clippy::too_many_arguments)]
pub fn draw_key_pool_hint_banner(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    hint: &str,
    is_dark: bool,
    is_hc: bool,
    scale: f32,
) -> f32 {
    draw_inline_banner(
        pm,
        texts,
        x,
        y,
        w,
        hint,
        key_pool_hint_colors(is_dark, is_hc),
        TextRole::Body,
        scale,
    )
}

#[allow(clippy::too_many_arguments)]
pub fn draw_probe_auth_block_banner(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    message_zh: &str,
    is_dark: bool,
    is_hc: bool,
    scale: f32,
) -> f32 {
    draw_inline_banner(
        pm,
        texts,
        x,
        y,
        w,
        message_zh,
        probe_auth_block_colors(is_dark, is_hc),
        TextRole::BodyBold,
        scale,
    )
}

/// Scope-aware API Key placeholder for Hookup (`tpm-core` single source of truth).
pub fn hookup_key_placeholder(st: &SettingsState) -> &'static str {
    if st.hookup_source_kind == "proxy" {
        return "代理模式下无需填写上游密钥";
    }
    if let Some(scope) = resolve_plan_scope_kind(st) {
        return key_placeholder_for_scope(scope);
    }
    match st.hookup_provider.as_str() {
        "xiaomi_mimo" => "tp- / ttp- / tpp-...",
        "volcengine" => "UUID / ARK Key（方舟 API Key）",
        "bailian" => "请输入百炼对应密钥池 API Key",
        _ => "请输入对应服务商 API Key",
    }
}

/// Scope-aware inline `key_pool_hint` string for Hookup.
pub fn hookup_key_pool_hint(st: &SettingsState) -> String {
    if st.hookup_source_kind == "proxy" {
        return "本地按量代理模式下上游密钥由按量凭据槽注入，不读取套餐密钥池。".to_string();
    }
    if let Some(scope) = resolve_plan_scope_kind(st) {
        if let Some(spec) = lookup_plan_cli_route(scope, &st.hookup_cli)
            .or_else(|| lookup_plan_cli_route(scope, "claude"))
        {
            if !spec.key_pool_hint.trim().is_empty() {
                return spec.key_pool_hint.to_string();
            }
        }
    }
    match st.hookup_provider.as_str() {
        "xiaomi_mimo" => {
            "MiMo Token Plan 与按量 API Key 独立隔离，请使用 tp-/ttp-/tpp- 前缀密钥。".to_string()
        }
        "volcengine" => {
            "请填写与当前套餐范围匹配的方舟推理 API Key（UUID / ARK Key），与控制台 AK/SK 独立。"
                .to_string()
        }
        "bailian" => {
            "百炼 Coding Plan（sk-sp-...）与 Token Plan 密钥池独立，请勿混用。".to_string()
        }
        _ => "请填写与当前自定义 Base URL 匹配的 API Key；写入前将执行只读鉴权预检。".to_string(),
    }
}

/// Scope-aware API Key placeholder for Settings -> Plan Account editor.
pub fn account_key_placeholder(provider: &str, is_sk: bool) -> &'static str {
    if is_sk {
        return "Secret Access Key（仅存凭据库）";
    }
    match provider {
        "xiaomi_mimo" => {
            key_placeholder_for_scope(tpm_core::hookup::matrix::PlanScopeKind::MimoToken)
        }
        "volcengine" | "bailian" => "Access Key ID（仅存凭据库）",
        _ => "请输入对应服务商 API Key",
    }
}

/// Inline `key_pool_hint` string for Settings -> Plan Account editor.
pub fn account_key_pool_hint(st: &SettingsState) -> String {
    match st.acc_provider.as_str() {
        "xiaomi_mimo" => {
            "监控与 Token Plan 接入独立隔离；请使用 tp- / ttp- / tpp- 专属密钥，勿填按量 Key。"
                .to_string()
        }
        "volcengine" => {
            "此处 AK/SK 仅用于配额监控；Agent 接入页需另填套餐专属推理 API Key（UUID / ARK Key），勿填控制台监控 AK/SK。"
                .to_string()
        }
        "bailian" => {
            "此处 AK/SK 仅用于配额监控；Coding Plan 接入需使用 sk-sp-... 专属密钥，与 Token Plan 独立隔离。"
                .to_string()
        }
        _ => String::new(),
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_hookup_top_banners(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    st: &SettingsState,
    icons: Option<&crate::render::brand_icons::BrandIconPool>,
    is_dark: bool,
    x: f32,
    mut y: f32,
    w: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) -> f32 {
    use crate::main_window::settings::components::draw_feedback_banner;
    use crate::main_window::settings::page_hookup_batch_banner::draw_hookup_batch_banner;
    use crate::main_window::settings::page_hookup_confirm_draw::draw_alert_strip;
    use tpm_core::hookup::matrix::PLAN_AGREEMENT_REQUIRED_NOTICE;
    let start_y = y;
    if st.hookup_batch.banner.is_some() {
        y += draw_hookup_batch_banner(pm, texts, hits, st, icons, is_dark, x, y, w, scale, palette)
            + if st.hookup_feedback.is_some() {
                8.0
            } else {
                10.0
            };
    }
    if let Some((msg, is_err)) = st.hookup_feedback.as_ref() {
        y += draw_feedback_banner(pm, texts, x, y, w, msg, *is_err, scale, palette) + 10.0;
    }
    if let Some(warn) = st.hookup_prefs_warning_zh.as_deref() {
        y += draw_alert_strip(pm, texts, x, y, w, warn, false, scale, palette) + 10.0;
    }
    if st.hookup_plan_agreement_required {
        y += draw_alert_strip(
            pm,
            texts,
            x,
            y,
            w,
            PLAN_AGREEMENT_REQUIRED_NOTICE,
            false,
            scale,
            palette,
        ) + 10.0;
    }
    y - start_y
}

/// Provider-aware placeholder for Metered account editor (zero generic hardcoded `"sk-..."`).
pub fn metered_key_placeholder(label_or_url: &str) -> &'static str {
    let lower = label_or_url.to_ascii_lowercase();
    if lower.contains("mimo") || lower.contains("xiaomi") {
        "请输入 MiMo 按量 API Key（勿填 tp- 套餐 Key）"
    } else if lower.contains("bailian") || lower.contains("dashscope") {
        "请输入百炼按量 API Key（勿填 sk-sp- 套餐 Key）"
    } else if lower.contains("volc") || lower.contains("ark") {
        "请输入方舟按量 ARK API Key"
    } else {
        "请输入对应服务商 API Key"
    }
}
