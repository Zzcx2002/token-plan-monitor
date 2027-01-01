#![forbid(unsafe_code)]

//! Settings Page 3 — **`偏好` (`preferences`)**:
//! L1: Theme (`跟随系统`/`浅色`/`深色`), launch at startup (HKCU Run), default view/card toggle,
//!     card mode (条形/环形) & topmost.
//! L2: `prefs:advanced` (opacity/details, tray tooltip strategy, retention days, export config).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_segmented_bar, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    draw_collapsible_guide, draw_collapsible_header, draw_edit_field_with_label_w,
    draw_toggle_switch,
};
use crate::main_window::settings::surface_chrome::{draw_inset_hairline, draw_settings_group_card};
use crate::main_window::settings::{
    SettingsState, EDIT_PREFS_REFRESH_MINUTES, EDIT_PREFS_RETENTION,
};
use crate::render::app_icon::{draw_app_icon_dp, AppIconStatus};
use crate::state::{CardStyle, ViewState};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

/// Build idempotent `"悬浮卡形态"` segment actions: active segment is a no-op (`HitAction::None`).
pub(super) fn card_style_segment_actions(current: CardStyle) -> [(&'static str, HitAction); 2] {
    match current {
        CardStyle::Bar => [
            ("条形进度", HitAction::None),
            ("环形进度", HitAction::ToggleCardStyle),
        ],
        CardStyle::Ring => [
            ("条形进度", HitAction::ToggleCardStyle),
            ("环形进度", HitAction::None),
        ],
    }
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn render_prefs_page(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    view_state: &ViewState,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y;

    let is_dark = view_state.effective_is_dark();
    let card_h = 188.0;
    draw_settings_group_card(
        pm, origin_x, y, content_w, card_h, false, scale, is_dark, palette,
    );
    let ix = origin_x + 14.0;
    let iw = content_w - 28.0;
    let mut fy = y + 12.0;

    push_text(
        texts,
        "主题模式",
        ix,
        fy + 2.0,
        100.0,
        16.0,
        TextRole::Body,
        12.0,
        palette.text,
    );
    let theme_items = [
        (
            "跟随系统",
            HitAction::SettingsSetTheme("system".to_string()),
        ),
        ("浅色", HitAction::SettingsSetTheme("light".to_string())),
        ("深色", HitAction::SettingsSetTheme("dark".to_string())),
    ];
    let t_idx = match view_state.theme_pref.as_str() {
        "light" => 1,
        "dark" => 2,
        _ => 0,
    };
    let theme_w = (iw - 100.0).clamp(180.0, 260.0);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        ix + iw - theme_w,
        fy - 2.0,
        theme_w,
        26.0,
        13.0,
        scale,
        &theme_items,
        t_idx,
        None,
        None,
        palette,
    );
    fy += 34.0;
    draw_inset_hairline(pm, origin_x, fy - 3.0, content_w, 14.0, scale, palette);

    fy += draw_toggle_switch(
        pm,
        texts,
        hits,
        ix,
        fy,
        iw,
        "开机自动启动",
        st.launch_at_startup,
        HitAction::SettingsToggleStartup,
        scale,
        palette,
    ) + 4.0;
    draw_inset_hairline(pm, origin_x, fy - 2.0, content_w, 14.0, scale, palette);
    fy += draw_toggle_switch(
        pm,
        texts,
        hits,
        ix,
        fy,
        iw,
        "桌面悬浮配额卡置顶显示",
        view_state.top_most,
        HitAction::ToggleTopmost,
        scale,
        palette,
    ) + 4.0;
    draw_inset_hairline(pm, origin_x, fy - 2.0, content_w, 14.0, scale, palette);
    fy += draw_toggle_switch(
        pm,
        texts,
        hits,
        ix,
        fy,
        iw,
        "显示桌面悬浮卡",
        st.default_show_card,
        HitAction::SettingsToggleDefaultCard,
        scale,
        palette,
    ) + 8.0;
    draw_inset_hairline(pm, origin_x, fy - 4.0, content_w, 14.0, scale, palette);

    push_text(
        texts,
        "悬浮卡形态",
        ix,
        fy + 5.0,
        100.0,
        16.0,
        TextRole::Body,
        12.0,
        palette.text,
    );
    let style_items = card_style_segment_actions(view_state.card_style);
    let style_idx = match view_state.card_style {
        CardStyle::Bar => 0,
        CardStyle::Ring => 1,
    };
    let style_w = (iw - 100.0).clamp(140.0, 200.0);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        ix + iw - style_w,
        fy - 1.0,
        style_w,
        26.0,
        13.0,
        scale,
        &style_items,
        style_idx,
        None,
        None,
        palette,
    );

    y += card_h + 10.0;

    let ui_prefs = view_state
        .m3
        .as_ref()
        .map(|m| m.dashboard.ui_prefs)
        .unwrap_or_default();
    let narrow_palette_wrap = iw < 648.0;
    let dash_card_h = if narrow_palette_wrap { 158.0 } else { 126.0 };
    draw_settings_group_card(
        pm,
        origin_x,
        y,
        content_w,
        dash_card_h,
        false,
        scale,
        is_dark,
        palette,
    );
    push_text(
        texts,
        "看板布局",
        ix,
        y + 16.0,
        90.0,
        16.0,
        TextRole::Body,
        12.0,
        palette.text,
    );
    let density_items = [
        (
            crate::state_dashboard::DashboardDensity::Bento.label(),
            HitAction::SelectDashboardDensity(crate::state_dashboard::DashboardDensity::Bento),
        ),
        (
            crate::state_dashboard::DashboardDensity::Classic.label(),
            HitAction::SelectDashboardDensity(crate::state_dashboard::DashboardDensity::Classic),
        ),
    ];
    let d_idx = usize::from(ui_prefs.density == crate::state_dashboard::DashboardDensity::Classic);
    let d_w = (iw - 104.0).clamp(160.0, 230.0);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        ix + iw - d_w,
        y + 11.0,
        d_w,
        26.0,
        13.0,
        scale,
        &density_items,
        d_idx,
        None,
        None,
        palette,
    );
    push_text(
        texts,
        "配色主题",
        ix,
        y + 56.0,
        70.0,
        16.0,
        TextRole::Body,
        12.0,
        palette.text,
    );
    let chart_cols =
        crate::render::palette_presets::resolve_chart_colors(is_dark, ui_prefs.palette);
    let mut sx = ix + 72.0;
    for hex in chart_cols {
        crate::render::canvas::fill_rounded_rect(
            pm,
            sx * scale,
            (y + 60.0) * scale,
            12.0 * scale,
            8.0 * scale,
            4.0 * scale,
            crate::render::canvas::hex_color(hex, 255),
        );
        sx += 16.0;
    }
    let (grid_w, gx0, grid_y0) = if narrow_palette_wrap {
        (iw.clamp(180.0, 492.0), ix, y + 82.0)
    } else {
        let gw = (iw - 104.0).clamp(180.0, 492.0);
        (gw, ix + iw - gw, y + 50.0)
    };
    let btn_w = ((grid_w - 16.0) / 3.0).max(56.0);
    for (i, pid) in crate::state_dashboard::PaletteId::ALL.iter().enumerate() {
        let col = (i % 3) as f32;
        let row = (i / 3) as f32;
        draw_action_button(
            pm,
            texts,
            hits,
            gx0 + col * (btn_w + 8.0),
            grid_y0 + row * 34.0,
            btn_w,
            28.0,
            scale,
            pid.label(),
            ui_prefs.palette == *pid,
            HitAction::SelectColorPalette(*pid),
            palette,
        );
    }
    y += dash_card_h + 10.0;

    // Tidy bottom save bar aligned cleanly with card outer edges.
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + content_w - 116.0,
        y,
        116.0,
        28.0,
        scale,
        "保存偏好设置",
        true,
        HitAction::SettingsSavePrefs,
        palette,
    );
    y += 38.0;

    // L2 `prefs:advanced`
    let expanded = st.is_expanded("prefs:advanced");
    let body_y = draw_collapsible_header(
        pm,
        texts,
        hits,
        "prefs:advanced",
        origin_x,
        y,
        content_w,
        "高级偏好",
        Some("轮询间隔 · 保留天数 · 配置导出"),
        None,
        expanded,
        scale,
        palette,
    );
    y = body_y;
    if expanded {
        let _defer_edits =
            crate::main_window::tokens_share::SectionEditDeferGuard::enter("prefs:advanced");
        let guide_top = y;
        let gx = origin_x + 22.0;
        let label_w = (content_w - 26.0).max(120.0);
        y += draw_edit_field_with_label_w(
            pm,
            texts,
            hits,
            edits,
            EDIT_PREFS_REFRESH_MINUTES,
            "云端套餐轮询间隔（分钟，5–1440）",
            &st.prefs_refresh_minutes,
            "15",
            gx,
            y,
            120.0,
            label_w,
            false,
            false,
            st.field_error(EDIT_PREFS_REFRESH_MINUTES),
            st.shake_for(EDIT_PREFS_REFRESH_MINUTES),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        y += draw_edit_field_with_label_w(
            pm,
            texts,
            hits,
            edits,
            EDIT_PREFS_RETENTION,
            "历史数据保留天数（7–365）",
            &st.prefs_retention_days,
            "90",
            gx,
            y,
            120.0,
            label_w,
            false,
            false,
            st.field_error(EDIT_PREFS_RETENTION),
            st.shake_for(EDIT_PREFS_RETENTION),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        draw_action_button(
            pm,
            texts,
            hits,
            gx,
            y + 2.0,
            106.0,
            26.0,
            scale,
            "导出脱敏配置",
            false,
            HitAction::SettingsExportConfig,
            palette,
        );
        y += 36.0;
        draw_collapsible_guide(pm, origin_x, guide_top, y, scale, palette);
    }

    y += 12.0;
    let about_h = 56.0_f32;
    draw_settings_group_card(
        pm, origin_x, y, content_w, about_h, false, scale, is_dark, palette,
    );
    draw_app_icon_dp(
        pm,
        origin_x + 12.0,
        y + 10.0,
        36.0,
        scale,
        AppIconStatus::Ok,
    );
    let ax = origin_x + 60.0;
    push_text(
        texts,
        "Token Plan Monitor",
        ax,
        y + 10.0,
        (content_w - 122.0).max(120.0),
        20.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    push_text(
        texts,
        concat!("v", env!("CARGO_PKG_VERSION")),
        origin_x + content_w - 56.0,
        y + 12.0,
        44.0,
        18.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    push_text(
        texts,
        "开源 · 本地优先 · 零遥测",
        ax,
        y + 31.0,
        (content_w - 72.0).max(120.0),
        18.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    y += about_h;

    y - start_y + 12.0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn card_style_segmented_bar_is_idempotent() {
        let bar = card_style_segment_actions(CardStyle::Bar);
        assert_eq!(bar[0].1, HitAction::None);
        assert_eq!(bar[1].1, HitAction::ToggleCardStyle);
        let ring = card_style_segment_actions(CardStyle::Ring);
        assert_eq!(ring[0].1, HitAction::ToggleCardStyle);
        assert_eq!(ring[1].1, HitAction::None);
    }
}
