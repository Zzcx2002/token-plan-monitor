#![forbid(unsafe_code)]

//! Titlebar/navigation rendering and sanitized config export snapshot for `MainWindowSurface`.

use std::cell::Cell;
use std::path::Path;

use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_segmented_bar, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::SettingsState;
use crate::render::canvas::{draw_titlebar_controls, fill_rounded_rect, hex_color, ControlState};
use crate::render::icons::{draw_chrome_glyph, ChromeGlyphKind};
use crate::state_m3::MainTab;
use crate::win32_sys::dwrite::TextRole;

thread_local! {
    static LAST_VIEWPORT_BOTTOM_DP: Cell<f32> = const { Cell::new(f32::INFINITY) };
}

struct ViewportClipGuard(f32);

impl ViewportClipGuard {
    fn take() -> Self {
        Self(LAST_VIEWPORT_BOTTOM_DP.with(|c| c.replace(f32::INFINITY)))
    }
}

impl Drop for ViewportClipGuard {
    fn drop(&mut self) {
        LAST_VIEWPORT_BOTTOM_DP.with(|c| c.set(f32::INFINITY));
    }
}

pub(super) fn set_body_clip_bottom(viewport_bottom_dp: f32) {
    LAST_VIEWPORT_BOTTOM_DP.with(|c| c.set(viewport_bottom_dp));
}

pub(super) fn draw_main_texts(
    dib: &mut crate::win32_sys::dib::DibSurface,
    texts: &[TextBufItem],
    dwrite: Option<&crate::win32_sys::dwrite::DWriteEngine>,
    scale: f32,
) {
    let clip_guard = ViewportClipGuard::take();
    let clip_bot_dp = clip_guard.0;
    if let Some(dw) = dwrite {
        let _ = dw.draw_text_cleartype_batch_indexed_dpi(
            dib,
            texts.len(),
            &|i| TextBufItem::as_draw_item(&texts[i]),
            scale,
            clip_bot_dp,
        );
    } else {
        for item in texts {
            let bold = matches!(
                item.role,
                TextRole::BodyBold | TextRole::NumericBold | TextRole::SubheadLatin
            );
            dib.draw_gdi_fallback_text(
                &item.text,
                (item.x * scale).round() as i32,
                (item.y * scale).round() as i32,
                (item.font_dp * scale).round() as i32,
                item.rgb,
                bold,
            );
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_export_toast_opt(
    pmut: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    fb: Option<&(String, bool, std::time::Instant)>,
    now: std::time::Instant,
    w_dp: f32,
    h_dp: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let Some((msg, is_err, until)) = fb else {
        return;
    };
    if now >= *until {
        return;
    }
    let tw = (w_dp - 48.0).clamp(160.0, 460.0);
    let tx = (w_dp - tw) * 0.5;
    let ty = (h_dp - 42.0).max(60.0);
    let bg = palette.card;
    let bd = if *is_err {
        palette.error
    } else {
        palette.accent
    };
    fill_rounded_rect(
        pmut,
        tx * scale,
        ty * scale,
        tw * scale,
        28.0 * scale,
        8.0 * scale,
        hex_color(bg, 255),
    );
    crate::render::canvas::stroke_rounded_rect(
        pmut,
        tx * scale,
        ty * scale,
        tw * scale,
        28.0 * scale,
        8.0 * scale,
        1.0,
        hex_color(bd, 255),
    );
    push_text(
        texts,
        crate::main_window::controls::fit_dp(msg, tw - 20.0, 11.5),
        tx + 10.0,
        ty + 6.0,
        tw - 20.0,
        16.0,
        TextRole::Body,
        11.5,
        if *is_err { palette.error } else { palette.text },
    );
}

/// Build a sanitized JSON configuration snapshot (ZERO API keys / tokens / passwords).
pub(super) fn build_sanitized_export_json(st: &SettingsState, data_dir: Option<&Path>) -> String {
    let plan_accounts: Vec<serde_json::Value> = st
        .plan_accounts
        .iter()
        .map(|a| {
            serde_json::json!({
                "account_id": a.account_id,
                "provider": a.provider,
                "region": a.region,
                "label": a.label,
                "enabled": a.enabled,
                "plan_scope": a.plan_scope,
            })
        })
        .collect();
    let metered_accounts: Vec<serde_json::Value> = st
        .metered_accounts
        .iter()
        .map(|a| {
            serde_json::json!({
                "account_id": a.account_id,
                "provider": a.provider,
                "label": a.label,
                "enabled": a.enabled,
                "currency": a.currency,
                "daily_budget": a.daily_budget,
                "monthly_budget": a.monthly_budget,
                "spike_10m_threshold": a.spike_10m_threshold,
            })
        })
        .collect();
    let theme = data_dir
        .and_then(|d| {
            tpm_core::schema::read_json_value(&d.join("appearance.json"))
                .ok()
                .flatten()
        })
        .and_then(|v| {
            v.get("theme")
                .and_then(serde_json::Value::as_str)
                .map(str::to_string)
        })
        .unwrap_or_else(|| "system".to_string());
    serde_json::to_string_pretty(&serde_json::json!({
        "schema_version": 1,
        "sanitized": true,
        "appearance": {
            "theme": theme,
            "retention_days": st.prefs_retention_days,
            "default_show_card": st.default_show_card,
        },
        "plan_accounts": plan_accounts,
        "metered": {
            "proxy_enabled": st.met_proxy_enabled,
            "proxy_port": st.met_proxy_port,
            "alert_enabled": st.met_alert_enabled,
            "default_daily_budget": st.met_daily_budget,
            "default_monthly_budget": st.met_monthly_budget,
            "default_spike_10m_threshold": st.met_spike_10m,
            "log_sources": st.met_log_sources,
            "accounts": metered_accounts,
        },
        "agents": {
            "enabled": st.agent_enabled,
            "show_floating_island": st.agent_show_island,
            "show_on_card": st.agent_show_on_card,
            "island_show_idle": st.agent_island_show_idle,
            "notify_on_complete": st.agent_notify_complete,
            "notify_on_subagent_complete": st.agent_notify_subagent,
            "notify_on_approval": st.agent_notify_approval,
            "notify_cooldown_seconds": st.agent_cooldown_secs,
            "monitor_orca_sessions": st.agent_monitor_orca,
            "enabled_agents": st.enabled_agents.iter().collect::<Vec<_>>(),
        },
    }))
    .unwrap_or_else(|_| "{}".to_string())
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_titlebar_and_nav(
    pmut: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    width_dp: f64,
    w_dp: f32,
    scale: f32,
    palette: &SemanticPalette,
    is_dark: bool,
    active_tab: MainTab,
    min_state: ControlState,
    max_state: ControlState,
    close_state: ControlState,
    theme_state: ControlState,
    is_maximized: bool,
) -> (f32, f32) {
    let cm = tpm_core::presentation::chrome_button_size(width_dp);
    let bw = cm.width_dp as f32;
    let bh = cm.height_dp as f32;
    let body_y = bh + 48.0;
    // Top [0..body_y] is already filled with 100% opaque `palette.surface` by `clip_body_buffers`;
    // paint crisp 1px bottom divider line so scrolled body content never bleeds through.
    if let Some(div) =
        tiny_skia::Rect::from_xywh(0.0, (body_y * scale - 1.0).max(0.0), w_dp * scale, 1.0)
    {
        let mut p = tiny_skia::Paint::default();
        p.set_color(hex_color(palette.border_subtle, 255));
        pmut.fill_rect(div, &p, tiny_skia::Transform::identity(), None);
    }
    draw_titlebar_controls(
        pmut,
        w_dp * scale,
        scale,
        palette,
        is_dark,
        true,
        true,
        min_state,
        max_state,
        close_state,
        theme_state,
    );
    if is_maximized {
        let bx = w_dp - 2.0 * bw;
        let bg = match max_state {
            ControlState::Pressed => palette.pressed,
            ControlState::Hover => palette.hover,
            ControlState::Normal => palette.surface,
        };
        fill_rounded_rect(
            pmut,
            bx * scale,
            0.0,
            bw * scale,
            bh * scale,
            0.0,
            hex_color(bg, 255),
        );
        draw_chrome_glyph(
            pmut,
            (bx + bw * 0.5) * scale,
            bh * 0.5 * scale,
            10.0 * scale,
            ChromeGlyphKind::Restore,
            hex_color(palette.text, 255),
        );
    }
    let chrome_regions = [
        (w_dp - bw, 0.0, bw, bh, HitAction::ChromeClose),
        (w_dp - 2.0 * bw, 0.0, bw, bh, HitAction::ChromeMaximize),
        (w_dp - 3.0 * bw, 0.0, bw, bh, HitAction::ChromeMinimize),
        (
            w_dp - 3.0 * bw - cm.theme_width_dp as f32 - 4.0,
            (bh - cm.theme_height_dp as f32) * 0.5,
            cm.theme_width_dp as f32,
            cm.theme_height_dp as f32,
            HitAction::ChromeTheme,
        ),
    ];
    for (cx, cy, cw, ch, act) in chrome_regions {
        hits.push(HitRegion {
            x: cx,
            y: cy,
            w: cw,
            h: ch,
            action: act,
            tooltip: None,
        });
    }
    let icon_sz = if bh <= 30.5 { 16.0_f32 } else { 18.0_f32 };
    let icon_y = ((bh - icon_sz) * 0.5).round();
    crate::render::app_icon::draw_app_icon_dp(
        pmut,
        14.0,
        icon_y,
        icon_sz,
        scale,
        crate::render::app_icon::AppIconStatus::Ok,
    );
    let title_x = 14.0 + icon_sz + 8.0;
    let title_w = (w_dp - 3.0 * bw - cm.theme_width_dp as f32 - title_x - 12.0).max(80.0);
    push_text(
        texts,
        "Token Plan Monitor",
        title_x,
        (bh - 18.0) * 0.5,
        title_w,
        18.0,
        TextRole::SubheadLatin,
        13.0,
        palette.text,
    );
    let nav_y = bh + 6.0;
    let nav_items: Vec<(&str, HitAction)> = MainTab::ALL
        .iter()
        .map(|t| (t.label(), HitAction::SwitchTab(*t)))
        .collect();
    let active_idx = MainTab::ALL
        .iter()
        .position(|t| *t == active_tab)
        .unwrap_or(0);
    draw_segmented_bar(
        pmut,
        texts,
        hits,
        16.0,
        nav_y,
        (w_dp - 32.0).max(160.0),
        32.0,
        16.0,
        scale,
        &nav_items,
        active_idx,
        None,
        None,
        palette,
    );
    (nav_y + 42.0, (w_dp - 36.0).max(180.0))
}

/// Draw an in-surface `HoverTooltip` (`card` bg, `border_subtle`, `4dp` radius, zero extra HWND).
#[allow(clippy::too_many_arguments)]
pub fn draw_hover_tooltip(
    pm: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    lines: &[String],
    anchor_x: f32,
    anchor_y: f32,
    win_w: f32,
    win_h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    if lines.is_empty() {
        return;
    }
    let (pad_x, pad_y, line_h) = (8.0_f32, 6.0_f32, 15.0_f32);
    let max_lw = lines
        .iter()
        .map(|l| crate::main_window::controls::estimate_text_width_dp(l, 11.0))
        .fold(40.0_f32, f32::max);
    let tw = (max_lw + pad_x * 2.0).min((win_w - 16.0).max(80.0));
    let th = lines.len() as f32 * line_h + pad_y * 2.0;
    let tx = if anchor_x + 12.0 + tw > win_w - 8.0 {
        (anchor_x - tw - 12.0).max(8.0)
    } else {
        anchor_x + 12.0
    };
    let ty = if anchor_y - th - 10.0 < 8.0 {
        (anchor_y + 14.0).min((win_h - th - 8.0).max(8.0))
    } else {
        anchor_y - th - 10.0
    };
    crate::main_window::controls::draw_popup_shadow(
        pm,
        [tx, ty, tw, th],
        4.0,
        scale,
        palette.name == "dark",
    );
    crate::render::canvas::draw_card(
        pm,
        tx * scale,
        ty * scale,
        tw * scale,
        th * scale,
        4.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border_subtle, 255),
    );
    for (i, line) in lines.iter().enumerate() {
        let color = if i == 0 { palette.text } else { palette.muted };
        let role = if i == 0 {
            TextRole::BodyBold
        } else {
            TextRole::Numeric
        };
        push_text(
            texts,
            crate::main_window::controls::fit_dp(line, tw - pad_x * 2.0, 11.0),
            tx + pad_x,
            ty + pad_y + i as f32 * line_h,
            tw - pad_x * 2.0,
            line_h,
            role,
            11.0,
            color,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rust_decimal::Decimal;

    #[test]
    fn sanitized_export_strips_secrets_and_includes_sections() {
        let mut st = SettingsState {
            acc_key: "tp-MUST-NOT-APPEAR".to_string(),
            met_edit_key: "sk-MUST-NOT-APPEAR".to_string(),
            met_edit_label: "DeepSeek".to_string(),
            met_edit_base_url: "https://api.deepseek.com".to_string(),
            ..SettingsState::default()
        };
        let mut prefs = tpm_core::schema::metered::MeteredPreferences::default();
        crate::main_window::settings::page_metered_crud::upsert_metered_account_with(
            &mut st,
            &mut prefs,
            |_| Ok(None),
            |_, _, _| Ok(()),
        )
        .unwrap_or(None);
        assert_eq!(prefs.accounts.len(), 1);
        let out = build_sanitized_export_json(&st, None);
        assert!(out.contains("\"sanitized\": true"));
        assert!(out.contains("\"metered\""));
        assert!(out.contains("\"agents\""));
        assert!(!out.contains("tp-MUST-NOT-APPEAR"));
        assert!(!out.contains("sk-MUST-NOT-APPEAR"));
    }

    #[test]
    fn format_cost_tooltip_and_compact_billion_work() {
        assert_eq!(
            crate::surfaces::format_cost("¥", Decimal::from_i128_with_scale(123456, 2), false),
            "¥1,234.56"
        );
        assert_eq!(
            crate::surfaces::format_cost("$", Decimal::from_i128_with_scale(50, 2), true),
            "≈$0.50"
        );
        assert_eq!(
            crate::main_window::controls::format_tokens_compact(2_500_000_000),
            "2.50B"
        );
        let st = crate::state::fixture_view_state(true, false);
        let tip = crate::surfaces::tray::format_tray_tooltip(&st);
        assert!(tip.encode_utf16().count() <= 127);
        assert!(tip.contains("Claude Pro"));
        assert!(tip.contains("Agent"));
    }

    #[test]
    fn token_and_history_range_filters_narrow_results() {
        let mut st = (*crate::state::fixture_m3_view_state(true)).clone();
        let m3 = st.m3.as_mut().map(std::sync::Arc::make_mut);
        if let Some(d) = m3 {
            let now_ep = chrono::Utc::now().timestamp();
            d.token_stats.models[0].recent_epoch = now_ep;
            d.token_stats.models[1].recent_epoch = now_ep - 10 * 86_400;
            d.token_stats.models[2].recent_epoch = 0;
            let mut ts = crate::main_window::tab_tokens::TokensTabState {
                range: crate::state_m3::TokenRange::Today,
                ..Default::default()
            };
            let today = ts.filtered_models(&d.token_stats.models);
            assert!(today.iter().any(|m| m.model_key == "claude-opus-4-6"));
            assert!(!today.iter().any(|m| m.model_key == "gpt-5.3-codex"));
            assert!(!today
                .iter()
                .any(|m| m.model_key == d.token_stats.models[2].model_key));
            ts.range = crate::state_m3::TokenRange::Days30;
            assert!(ts.filtered_models(&d.token_stats.models).len() >= 2);
            let h24 = crate::main_window::history_table::filter_plan_samples(
                &d.history,
                crate::state_m3::HistoryRange::Hours24,
            );
            assert!(h24.len() <= 6);
        }
    }

    #[test]
    fn island_auto_visibility_tracks_idle_and_enabled_flags() -> Result<(), String> {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = crate::surfaces::SharedRenderer::new();
        let mut island = crate::surfaces::island::IslandSurface::new(20, 20, true, true)?;
        let mut st = (*crate::state::fixture_view_state(true, false)).clone();
        crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
        assert!(island.is_visible());
        // First empty frame with unchanged agent_island_show_idle=false holds anti-vanish hysteresis.
        st.agents.clear();
        crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
        assert!(island.is_visible());
        st.agent_island_show_idle = true;
        crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
        assert!(island.is_visible());
        // Config toggle true -> false bypasses hysteresis and hides immediately.
        st.agent_island_show_idle = false;
        crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
        assert!(!island.is_visible());
        st.agent_island_show_idle = true;
        crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
        assert!(island.is_visible());
        st.agent_show_island = false;
        crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
        assert!(!island.is_visible());
        Ok(())
    }

    #[test]
    fn main_close_hides_to_tray_and_collapsible_uses_vector_arrow() -> Result<(), String> {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = crate::surfaces::SharedRenderer::new();
        let st = crate::state::fixture_m3_view_state(true);
        let mut mw = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;
        mw.open_tab(MainTab::Overview, None, &st, &renderer)?;
        let act = crate::main_window::actions::apply_hit_action(
            &mut mw,
            HitAction::ChromeClose,
            10.0,
            &st,
            &renderer,
        );
        assert_eq!(act, crate::main_window::MainWindowAction::Hide);
        mw.hide();
        assert!(!mw.is_visible());

        // Collapsible header must emit zero tofu-prone Unicode arrows in text items.
        let mut pm = tiny_skia::Pixmap::new(400, 60).ok_or("Pixmap failed")?;
        let mut texts = Vec::new();
        let mut hits = Vec::new();
        let pal = tpm_core::presentation::resolve_palette(true);
        crate::main_window::settings::components::draw_collapsible_header(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            "account:advanced",
            0.0,
            0.0,
            320.0,
            "高级项",
            None,
            None,
            false,
            1.0,
            pal,
        );
        assert!(texts
            .iter()
            .all(|t| !t.text.contains('▸') && !t.text.contains('▾')));

        // Tray menu RightAbove anchor follows cursor near bottom-right taskbar corner.
        let mut menu = crate::surfaces::menu::FluentMenuSurface::new(true)?;
        menu.show_at(
            (1860, 1020),
            (0, 0, 1920, 1040),
            &st,
            true,
            true,
            &renderer,
            false,
            crate::surfaces::menu::MenuAlign::RightAbove,
        )?;
        assert!(menu.is_visible());
        assert!(menu.pos().0 < 1860 && menu.pos().1 < 1020);
        menu.hide();
        Ok(())
    }
}
