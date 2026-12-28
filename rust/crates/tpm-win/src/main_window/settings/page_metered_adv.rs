#![forbid(unsafe_code)]

//! Settings Page 2 L2 sections (`metered:pipeline` & `metered:budgets`), extracted from
//! `page_metered.rs` (`M-26`).
//!
//! CRITICAL SECURITY GUARDRAIL #3:
//! `allow_unauthenticated_passthrough` MUST live inside default-collapsed L2 `metered:pipeline`,
//! default `false`, with explicit warning copy explaining enabling it disables local proxy Bearer auth.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    draw_checkbox, draw_collapsible_guide, draw_collapsible_header, draw_edit_field,
    draw_toggle_switch, BadgeTone,
};
use crate::main_window::settings::page_metered::LOG_SOURCES;
use crate::main_window::settings::{
    SettingsState, EDIT_MET_BALANCE_ALERT, EDIT_MET_BUDGET_DAY, EDIT_MET_BUDGET_MON,
    EDIT_MET_FX_USD, EDIT_MET_PORT, EDIT_MET_SPIKE,
};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn render_metered_advanced_sections(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    proxy_error: Option<&str>,
    icons: Option<&crate::render::brand_icons::BrandIconPool>,
    is_dark: bool,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let start_y = y;

    // L2 `metered:pipeline` — forced auto-expand + warning pill ONLY when proxy_error exists
    let pipe_expanded = proxy_error.is_some() || st.is_expanded("metered:pipeline");
    let pipe_badge = proxy_error.map(|_| ("代理启动失败", BadgeTone::Warning));
    y = draw_collapsible_header(
        pm,
        texts,
        hits,
        "metered:pipeline",
        origin_x,
        y,
        content_w,
        "数据采集管道",
        Some("本地代理 + 7 个日志源 + Orca"),
        pipe_badge,
        pipe_expanded,
        scale,
        palette,
    );
    if pipe_expanded {
        let _defer_edits =
            crate::main_window::tokens_share::SectionEditDeferGuard::enter("metered:pipeline");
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
        push_text(
            texts,
            "代理端口（1024–65535）",
            gx,
            y,
            gw,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let port_h = draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_MET_PORT,
            "",
            &st.met_proxy_port,
            "18765",
            gx,
            y,
            120.0,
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
            gx + 132.0,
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
        if y + 28.0 <= viewport_bot {
            draw_toggle_switch(
                pm,
                texts,
                hits,
                gx,
                y,
                gw,
                "流式请求自动补全用量统计",
                st.met_include_usage,
                HitAction::SettingsToggleMeteredIncludeUsage,
                scale,
                palette,
            );
        }
        y += 32.0;
        if y + 24.0 <= viewport_bot {
            draw_checkbox(
                pm,
                texts,
                hits,
                gx,
                y,
                gw,
                "遵循系统代理环境变量",
                st.met_proxy_respect_env_proxy,
                HitAction::SettingsToggleMeteredRespectEnvProxy,
                scale,
                palette,
            );
        }
        y += 28.0;
        // CRITICAL SECURITY GUARDRAIL #3: strictly inside default-collapsed L2 `metered:pipeline`.
        if y + 28.0 <= viewport_bot {
            draw_toggle_switch(
                pm,
                texts,
                hits,
                gx,
                y,
                gw,
                "允许未鉴权透传",
                st.met_allow_unauth_passthrough,
                HitAction::SettingsToggleMeteredUnauthPassthrough,
                scale,
                palette,
            );
        }
        y += 36.0;
        if y + 14.0 <= viewport_bot {
            push_text(
                texts,
                fit_dp(
                    "安全警告：启用后将禁用当前账号的本地代理 Bearer 鉴权，仅限受信任本机调试。",
                    gw,
                    10.0,
                ),
                gx,
                y,
                gw,
                14.0,
                TextRole::Body,
                10.0,
                palette.danger_text,
            );
        }
        y += 28.0;

        if y + 16.0 <= viewport_bot {
            push_text(
                texts,
                "被动本地日志源（7 项 + Orca）",
                gx,
                y,
                gw,
                16.0,
                TextRole::BodyBold,
                11.0,
                palette.text,
            );
        }
        y += 22.0;
        let col_w = (gw - 12.0) * 0.5;
        for (i, (id, lbl)) in LOG_SOURCES.iter().enumerate() {
            let cx = if i % 2 == 0 { gx } else { gx + col_w + 12.0 };
            let checked = st.met_log_sources.get(i).copied().unwrap_or(false);
            if y + 24.0 <= viewport_bot {
                if let Some(pool) = icons {
                    crate::render::layout_kit::draw_resolved_icon_dp(
                        pm,
                        pool,
                        crate::render::layout_kit::IconRef::resolve(id),
                        cx,
                        y + 5.0,
                        14.0,
                        scale,
                        is_dark,
                    );
                }
                draw_checkbox(
                    pm,
                    texts,
                    hits,
                    cx + 22.0,
                    y,
                    (col_w - 22.0).max(40.0),
                    lbl,
                    checked,
                    HitAction::SettingsToggleLogSource((*id).to_string()),
                    scale,
                    palette,
                );
            }
            if i % 2 == 1 {
                y += 26.0;
            }
        }
        // Pair 7th log source with `Orca` checkbox in the 2-column grid.
        if y + 24.0 <= viewport_bot {
            if let Some(pool) = icons {
                crate::render::layout_kit::draw_resolved_icon_dp(
                    pm,
                    pool,
                    crate::render::layout_kit::IconRef::resolve("orca"),
                    gx + col_w + 12.0,
                    y + 5.0,
                    14.0,
                    scale,
                    is_dark,
                );
            }
            draw_checkbox(
                pm,
                texts,
                hits,
                gx + col_w + 34.0,
                y,
                (col_w - 22.0).max(40.0),
                "Orca 会话日志",
                st.met_orca_enabled,
                HitAction::SettingsToggleMeteredOrca,
                scale,
                palette,
            );
        }
        y += 30.0;
        draw_collapsible_guide(pm, origin_x, guide_top, y, scale, palette);
    }

    // L2 `metered:budgets`
    let bud_expanded = st.is_expanded("metered:budgets");
    y = draw_collapsible_header(
        pm,
        texts,
        hits,
        "metered:budgets",
        origin_x,
        y + 4.0,
        content_w,
        "预算与汇率告警",
        Some("日/月预算 · 余额告警 · FX 汇率"),
        None,
        bud_expanded,
        scale,
        palette,
    );
    if bud_expanded {
        let _defer_edits =
            crate::main_window::tokens_share::SectionEditDeferGuard::enter("metered:budgets");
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
        let half = (gw - 12.0) * 0.5;
        let hb = draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_MET_BALANCE_ALERT,
            "余额告警阈值（可选）",
            &st.met_balance_alert_threshold,
            "10",
            gx,
            y,
            half,
            false,
            false,
            st.field_error(EDIT_MET_BALANCE_ALERT),
            st.shake_for(EDIT_MET_BALANCE_ALERT),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        let hf = draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_MET_FX_USD,
            "USD 转 CNY 汇率",
            &st.met_fx_usd,
            "7.25",
            gx + half + 12.0,
            y,
            half,
            false,
            false,
            st.field_error(EDIT_MET_FX_USD),
            st.shake_for(EDIT_MET_FX_USD),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        y += hb.max(hf);
        if y + 28.0 <= viewport_bot {
            draw_toggle_switch(
                pm,
                texts,
                hits,
                gx,
                y,
                gw,
                "启用汇率换算",
                st.met_fx_enabled,
                HitAction::SettingsToggleMeteredFxEnabled,
                scale,
                palette,
            );
        }
        y += 32.0;
        if y + 28.0 <= viewport_bot {
            draw_toggle_switch(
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
            );
        }
        y += 34.0;
        draw_collapsible_guide(pm, origin_x, guide_top, y, scale, palette);
    }

    y - start_y
}

/// Validate M-26 advanced numeric fields (`balance_alert_threshold >= 0`, `fx_usd > 0`).
pub(super) fn validate_metered_adv(st: &mut SettingsState) -> bool {
    let ba = st.met_balance_alert_threshold.trim();
    if !ba.is_empty() {
        match ba.parse::<rust_decimal::Decimal>() {
            Ok(v) if v >= rust_decimal::Decimal::ZERO => {}
            _ => {
                st.raise_validation_error(EDIT_MET_BALANCE_ALERT, "余额告警阈值必须为非负数字");
                return false;
            }
        }
    }
    let fx = st.met_fx_usd.trim();
    if !fx.is_empty() {
        match fx.parse::<rust_decimal::Decimal>() {
            Ok(v) if v > rust_decimal::Decimal::ZERO => {}
            _ => {
                st.raise_validation_error(EDIT_MET_FX_USD, "汇率必须为大于 0 的数字");
                return false;
            }
        }
    }
    true
}

/// Apply all 7 M-26 advanced fields from `SettingsState` into `MeteredPreferences`.
pub fn apply_metered_adv_fields(
    st: &SettingsState,
    prefs: &mut tpm_core::schema::metered::MeteredPreferences,
) {
    prefs.proxy.inject_stream_usage = st.met_include_usage;
    prefs.proxy_respect_env_proxy = st.met_proxy_respect_env_proxy;
    prefs.log_reader.orca_enabled = st.met_orca_enabled;
    prefs.fx.enabled = st.met_fx_enabled;
    let fx_trim = st.met_fx_usd.trim();
    if fx_trim.is_empty() {
        prefs.fx.rates.remove("USD");
    } else {
        prefs
            .fx
            .rates
            .insert("USD".to_string(), fx_trim.to_string());
    }
    if let Some(acc) = prefs.accounts.get_mut(st.selected_metered_idx) {
        acc.allow_unauthenticated_passthrough = st.met_allow_unauth_passthrough;
        let ba = st.met_balance_alert_threshold.trim();
        acc.balance_alert_threshold = (!ba.is_empty()).then(|| ba.to_string());
    }
}
