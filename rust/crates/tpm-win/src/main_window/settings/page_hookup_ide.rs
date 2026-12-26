#![forbid(unsafe_code)]

//! Collapsed read-only copy guide for closed-source IDEs (`Cursor` / `Windsurf` / `Trae` / `Qoder`).
//! Invariant (`D-40`): NEVER modifies private IDE configs, NEVER creates proxies, and
//! NEVER copies plaintext API keys.

use tiny_skia::PixmapMut;
use tpm_core::hookup::matrix::lookup_plan_cli_route;
use tpm_core::presentation::brand::canonical_brand_icon_id;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{draw_collapsible_guide, draw_collapsible_header};
use crate::main_window::settings::hookup_drafts::{resolve_plan_region, resolve_plan_scope_kind};
use crate::main_window::settings::SettingsState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::win32_sys::dwrite::TextRole;

pub const CLOSED_SOURCE_IDES: [(&str, &str); 4] = [
    ("cursor", "Cursor"),
    ("windsurf", "Windsurf"),
    ("trae", "Trae"),
    ("qoder", "Qoder"),
];

/// Return the canonical official OpenAI Plan Base URL for read-only IDE copy (empty outside Plan mode).
pub fn resolve_ide_copy_base_url(st: &SettingsState) -> String {
    if let Some(scope) = resolve_plan_scope_kind(st) {
        if let Some(spec) = lookup_plan_cli_route(scope, "codex") {
            let region = resolve_plan_region(st, scope);
            if let Ok(url) = tpm_core::hookup::matrix::resolve_route_base_url(spec, &region) {
                return url;
            }
        }
    }
    String::new()
}

/// Return the non-secret model ID for read-only IDE copy.
pub fn resolve_ide_copy_model(st: &SettingsState) -> &str {
    st.hookup_model.trim()
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_closed_ide_section(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    st: &SettingsState,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let start_y = y;
    let expanded = st.is_expanded("hookup:closed_ide");
    y = draw_collapsible_header(
        pm,
        texts,
        hits,
        "hookup:closed_ide",
        origin_x,
        y,
        content_w,
        "闭源 IDE 手动接入（只读复制）",
        Some("Cursor · Windsurf · Trae · Qoder"),
        None,
        expanded,
        scale,
        palette,
    );
    if !expanded {
        return y - start_y;
    }

    let guide_top = y;
    let gx = origin_x + 22.0;
    let gw = (content_w - 26.0).max(180.0);

    // Read-only compliance notice (zero private config writes, zero key copy).
    fill_rounded_rect(
        pm,
        gx * scale,
        y * scale,
        gw * scale,
        30.0 * scale,
        8.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    stroke_rounded_rect(
        pm,
        gx * scale,
        y * scale,
        gw * scale,
        30.0 * scale,
        8.0 * scale,
        1.0,
        hex_color(palette.border_subtle, 255),
    );
    push_text(
        texts,
        fit_dp(
            "仅复制官方专属端点与模型 ID；绝不修改 IDE 私有配置、不建反代、不复制明文密钥。",
            gw - 20.0,
            11.0,
        ),
        gx + 10.0,
        y + 8.0,
        gw - 20.0,
        15.0,
        TextRole::Body,
        11.0,
        palette.text_secondary,
    );
    y += 38.0;

    // 4 IDE pills with canonical brand icons.
    let pill_gap = 8.0;
    let pill_w = ((gw - pill_gap * 3.0) / 4.0).max(60.0);
    for (idx, (id, lbl)) in CLOSED_SOURCE_IDES.iter().enumerate() {
        let px = gx + idx as f32 * (pill_w + pill_gap);
        fill_rounded_rect(
            pm,
            px * scale,
            y * scale,
            pill_w * scale,
            24.0 * scale,
            12.0 * scale,
            hex_color(palette.card, 255),
        );
        stroke_rounded_rect(
            pm,
            px * scale,
            y * scale,
            pill_w * scale,
            24.0 * scale,
            12.0 * scale,
            1.0,
            hex_color(palette.border, 255),
        );
        let mut tx = px + 10.0;
        if let Some(pool) = icons {
            let icon_id = canonical_brand_icon_id(id).unwrap_or(id);
            if is_dark && *id == "qoder" {
                fill_rounded_rect(
                    pm,
                    (px + 7.0) * scale,
                    (y + 4.0) * scale,
                    16.0 * scale,
                    16.0 * scale,
                    4.0 * scale,
                    crate::render::surface_tokens::rgba_color(
                        crate::render::surface_tokens::QODER_DARK_BACKING,
                    ),
                );
            }
            draw_resolved_icon_dp(
                pm,
                pool,
                IconRef::resolve(icon_id),
                px + 8.0,
                y + 5.0,
                14.0,
                scale,
                is_dark,
            );
            tx = px + 26.0;
        }
        push_text(
            texts,
            *lbl,
            tx,
            y + 5.0,
            (pill_w - (tx - px) - 6.0).max(20.0),
            14.0,
            TextRole::BodyBold,
            11.0,
            palette.text,
        );
    }
    y += 32.0;

    let copy_url = resolve_ide_copy_base_url(st);
    let url_disp = if copy_url.is_empty() {
        "请先选择火山方舟、阿里云百炼或小米 MiMo 套餐"
    } else {
        copy_url.as_str()
    };
    push_text(
        texts,
        "官方端点",
        gx,
        y + 4.0,
        62.0,
        15.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    push_text(
        texts,
        url_disp.to_string(),
        gx + 64.0,
        y + 4.0,
        (gw - 64.0).max(120.0),
        15.0,
        TextRole::Numeric,
        11.0,
        palette.text,
    );
    y += 22.0;

    let copy_model = resolve_ide_copy_model(st);
    let model_disp = if copy_model.is_empty() {
        "未选择模型".to_string()
    } else {
        copy_model.replace('_', "-")
    };
    push_text(
        texts,
        "模型 ID",
        gx,
        y + 4.0,
        62.0,
        15.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    push_text(
        texts,
        fit_dp(&model_disp, (gw - 64.0).max(120.0), 11.0),
        gx + 64.0,
        y + 4.0,
        (gw - 64.0).max(120.0),
        15.0,
        TextRole::Numeric,
        11.0,
        palette.text,
    );
    y += 26.0;

    draw_action_button(
        pm,
        texts,
        hits,
        gx,
        y,
        120.0,
        26.0,
        scale,
        "复制官方端点",
        false,
        HitAction::SettingsCopyIdeBaseUrl,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        gx + 130.0,
        y,
        112.0,
        26.0,
        scale,
        "复制模型 ID",
        false,
        HitAction::SettingsCopyIdeModel,
        palette,
    );
    y += 34.0;
    draw_collapsible_guide(pm, origin_x, guide_top, y, scale, palette);
    y - start_y
}
