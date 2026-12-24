#![forbid(unsafe_code)]

//! Settings Page 2 — **`按量` (`metered`)**:
//! L1: Top red `FeedbackBanner` when `proxy_error` present + metered account list.
//! L2: `metered:pipeline` (forced auto-expand + `"代理启动失败"` `warning` badge on `proxy_error`,
//!     proxy switch/port/token copy + 7 local log-source checkboxes) & `metered:budgets`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{draw_badge_pill, draw_feedback_banner, BadgeTone};
use crate::main_window::settings::SettingsState;
use crate::render::canvas::{draw_card, hex_color};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

pub const LOG_SOURCES: [(&str, &str); 7] = [
    ("claude_code", "Claude Code 本地日志"),
    ("codex", "Codex CLI 会话日志"),
    ("antigravity", "Antigravity 本地日志"),
    ("mimo_code", "MiMo Code SQLite"),
    ("opencode", "OpenCode SQLite"),
    ("hermes", "Hermes 会话日志"),
    ("openclaw", "OpenClaw 会话日志"),
];

#[allow(clippy::too_many_arguments)]
pub fn render_metered_page(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    proxy_error: Option<&str>,
    icons: Option<&crate::render::brand_icons::BrandIconPool>,
    is_dark: bool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y;

    // L1 Forced red FeedbackBanner when `proxy_error` is present
    if let Some(err) = proxy_error {
        y += draw_feedback_banner(
            pm,
            texts,
            origin_x,
            y,
            content_w,
            &format!("本地代理启动失败：{err}"),
            true,
            scale,
            palette,
        ) + 10.0;
    }

    push_text(
        texts,
        "按量账号",
        origin_x,
        y + 4.0,
        140.0,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + content_w - 200.0,
        y,
        106.0,
        26.0,
        scale,
        "保存按量配置",
        true,
        HitAction::SettingsSaveMetered,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + content_w - 86.0,
        y,
        86.0,
        26.0,
        scale,
        "刷新余额",
        false,
        HitAction::SettingsRefreshBalances,
        palette,
    );
    y += 32.0;

    if st.metered_accounts.is_empty() {
        draw_card(
            pm,
            origin_x * scale,
            y * scale,
            content_w * scale,
            40.0 * scale,
            10.0 * scale,
            hex_color(palette.card, 255),
            hex_color(palette.border, 255),
        );
        push_text(
            texts,
            "暂无按量账号，可在下方新增或启用本地日志采集。",
            origin_x + 14.0,
            y + 11.0,
            content_w - 28.0,
            18.0,
            TextRole::Body,
            11.5,
            palette.muted,
        );
        y += 48.0;
    } else {
        for (i, acc) in st.metered_accounts.iter().enumerate() {
            let ch = 46.0;
            draw_card(
                pm,
                origin_x * scale,
                y * scale,
                content_w * scale,
                ch * scale,
                10.0 * scale,
                hex_color(palette.card, 255),
                hex_color(palette.border, 255),
            );
            if let Some(pool) = icons {
                let icon_id = tpm_core::presentation::brand::metered_account_brand_icon(
                    &acc.provider,
                    Some(&acc.account_id),
                )
                .unwrap_or("");
                crate::main_window::tab_overview::draw_brand_icon(
                    pm,
                    pool,
                    icon_id,
                    origin_x + 12.0,
                    y + 13.0,
                    20.0,
                    scale,
                    is_dark,
                );
            }
            let title = if acc.label.trim().is_empty() {
                let n = tpm_core::presentation::brand::brand_display_name(&acc.provider);
                if !n.is_empty() {
                    n
                } else {
                    acc.provider.as_str()
                }
            } else {
                acc.label.as_str()
            };
            push_text(
                texts,
                fit_dp(title, content_w - 190.0, 12.5),
                origin_x + 40.0,
                y + 8.0,
                (content_w - 190.0).max(60.0),
                17.0,
                TextRole::BodyBold,
                12.5,
                palette.text,
            );
            let sub = format!(
                "日预算 {} · 月预算 {}",
                acc.daily_budget.as_deref().unwrap_or("—"),
                acc.monthly_budget.as_deref().unwrap_or("—")
            );
            push_text(
                texts,
                sub,
                origin_x + 40.0,
                y + 25.0,
                (content_w - 190.0).max(60.0),
                14.0,
                TextRole::Body,
                10.5,
                palette.muted,
            );
            hits.push(HitRegion {
                x: origin_x,
                y,
                w: (content_w - 170.0).max(80.0),
                h: ch,
                action: HitAction::SettingsSelectMeteredAccount(i),
                tooltip: None,
            });
            draw_badge_pill(
                pm,
                texts,
                origin_x + content_w - 134.0,
                y + 13.0,
                if acc.enabled {
                    "已启用"
                } else {
                    "已停用"
                },
                if acc.enabled {
                    BadgeTone::Success
                } else {
                    BadgeTone::Muted
                },
                scale,
                palette,
            );
            draw_action_button(
                pm,
                texts,
                hits,
                origin_x + content_w - 68.0,
                y + 10.0,
                58.0,
                26.0,
                scale,
                if acc.enabled { "停用" } else { "启用" },
                false,
                HitAction::SettingsToggleMeteredAccount(i),
                palette,
            );
            y += ch + 8.0;
        }
    }

    y += crate::main_window::settings::page_metered_crud::render_metered_editor_card(
        pm,
        texts,
        hits,
        edits,
        st,
        origin_x,
        y,
        content_w,
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );

    y += crate::main_window::settings::page_metered_adv::render_metered_advanced_sections(
        pm,
        texts,
        hits,
        edits,
        st,
        proxy_error,
        icons,
        is_dark,
        origin_x,
        y,
        content_w,
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );

    y - start_y + 12.0
}
