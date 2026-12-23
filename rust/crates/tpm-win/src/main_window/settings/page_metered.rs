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
use crate::main_window::settings::components::{
    draw_badge_pill, draw_checkbox, draw_collapsible_guide, draw_collapsible_header,
    draw_edit_field, draw_feedback_banner, draw_toggle_switch, BadgeTone,
};
use crate::main_window::settings::{
    SettingsState, EDIT_MET_BUDGET_DAY, EDIT_MET_BUDGET_MON, EDIT_MET_PORT, EDIT_MET_SPIKE,
};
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
                let _ = pool.draw_into(
                    pm,
                    &acc.provider,
                    is_dark,
                    (origin_x + 12.0) * scale,
                    (y + 13.0) * scale,
                    20.0 * scale,
                );
            }
            let title = if acc.label.trim().is_empty() {
                acc.provider.as_str()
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

    // L2 `metered:pipeline` — forced auto-expand + "代理启动失败" warning pill when proxy_error exists
    let pipe_expanded = proxy_error.is_some() || st.is_expanded("metered:pipeline");
    let pipe_badge = proxy_error.map(|_| ("代理启动失败", BadgeTone::Warning));
    let body_y = draw_collapsible_header(
        pm,
        texts,
        hits,
        "metered:pipeline",
        origin_x,
        y,
        content_w,
        "数据采集管道",
        Some("本地代理 + 7 个日志源"),
        pipe_badge,
        pipe_expanded,
        scale,
        palette,
    );
    y = body_y;
    if pipe_expanded {
        let guide_top = y;
        let gx = origin_x + 22.0;
        let gw = content_w - 26.0;
        y += draw_toggle_switch(
            pm,
            texts,
            hits,
            gx,
            y,
            gw,
            "启用本地 HTTP 代理（127.0.0.1 回环）",
            st.met_proxy_enabled,
            HitAction::SettingsToggleProxy,
            scale,
            palette,
        ) + 4.0;
        let port_h = draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_MET_PORT,
            "代理端口（1024–65535）",
            &st.met_proxy_port,
            "18765",
            gx,
            y,
            160.0,
            false,
            false,
            st.field_error(EDIT_MET_PORT),
            st.shake_for(EDIT_MET_PORT),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        draw_action_button(
            pm,
            texts,
            hits,
            gx + 174.0,
            y + 18.0,
            110.0,
            29.0,
            scale,
            "复制代理令牌",
            false,
            HitAction::SettingsCopyProxyToken,
            palette,
        );
        y += port_h + 4.0;

        push_text(
            texts,
            "被动本地日志源（7 项）",
            gx,
            y,
            gw,
            16.0,
            TextRole::BodyBold,
            11.5,
            palette.text,
        );
        y += 20.0;
        let col_w = (gw - 12.0) * 0.5;
        for (i, (id, lbl)) in LOG_SOURCES.iter().enumerate() {
            let cx = if i % 2 == 0 { gx } else { gx + col_w + 12.0 };
            let checked = st.met_log_sources.get(i).copied().unwrap_or(false);
            draw_checkbox(
                pm,
                texts,
                hits,
                cx,
                y,
                col_w,
                lbl,
                checked,
                HitAction::SettingsToggleLogSource((*id).to_string()),
                scale,
                palette,
            );
            if i % 2 == 1 || i + 1 == LOG_SOURCES.len() {
                y += 26.0;
            }
        }
        y += 4.0;
        draw_collapsible_guide(pm, origin_x, guide_top, y, scale, palette);
    }

    // L2 `metered:budgets`
    let bud_expanded = st.is_expanded("metered:budgets");
    let body_y = draw_collapsible_header(
        pm,
        texts,
        hits,
        "metered:budgets",
        origin_x,
        y + 4.0,
        content_w,
        "预算与汇率告警",
        Some("日/月预算 · 10m 飙升阈值"),
        None,
        bud_expanded,
        scale,
        palette,
    );
    y = body_y;
    if bud_expanded {
        let guide_top = y;
        let gx = origin_x + 22.0;
        let gw = content_w - 26.0;
        let col3 = (gw - 20.0) / 3.0;
        let h1 = draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_MET_BUDGET_DAY,
            "默认日预算",
            &st.met_daily_budget,
            "50",
            gx,
            y,
            col3,
            false,
            false,
            st.field_error(EDIT_MET_BUDGET_DAY),
            st.shake_for(EDIT_MET_BUDGET_DAY),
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
            EDIT_MET_BUDGET_MON,
            "默认月预算",
            &st.met_monthly_budget,
            "500",
            gx + col3 + 10.0,
            y,
            col3,
            false,
            false,
            st.field_error(EDIT_MET_BUDGET_MON),
            st.shake_for(EDIT_MET_BUDGET_MON),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        let h3 = draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_MET_SPIKE,
            "10 分钟飙升阈值",
            &st.met_spike_10m,
            "15",
            gx + 2.0 * (col3 + 10.0),
            y,
            col3,
            false,
            false,
            st.field_error(EDIT_MET_SPIKE),
            st.shake_for(EDIT_MET_SPIKE),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        y += h1.max(h2).max(h3);
        y += draw_toggle_switch(
            pm,
            texts,
            hits,
            gx,
            y,
            gw,
            "启用预算与消费飙升告警",
            st.met_alert_enabled,
            HitAction::SettingsToggleMeteredAlert,
            scale,
            palette,
        ) + 6.0;
        draw_collapsible_guide(pm, origin_x, guide_top, y, scale, palette);
    }

    y - start_y + 12.0
}
