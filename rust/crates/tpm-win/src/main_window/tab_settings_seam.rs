#![forbid(unsafe_code)]

//! Tab 4 (`设置`) M3-B mount seam showing the exact 5 sub-tab header bar
//! (`套餐` / `按量` / `偏好` / `Agent 监控` / `Agent 接入`), `proxy_error` banner when present,
//! and quick appearance toggles wired to live state.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_segmented_bar, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{draw_card, hex_color};
use crate::state::{CardStyle, ViewState};
use crate::win32_sys::dwrite::TextRole;

pub const SETTINGS_SUBTABS: [&str; 5] = ["套餐", "按量", "偏好", "Agent 监控", "Agent 接入"];

#[allow(clippy::too_many_arguments)]
pub fn render_settings_seam(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    active_subtab: usize,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y;
    let items: Vec<(&str, HitAction)> = SETTINGS_SUBTABS
        .iter()
        .enumerate()
        .map(|(i, s)| (*s, HitAction::SelectSettingsSubtab(i)))
        .collect();
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        y,
        content_w,
        30.0,
        8.0,
        scale,
        &items,
        active_subtab.min(4),
        None,
        palette,
    );
    y += 40.0;

    // `proxy_error` alert banner surfaced directly if loopback proxy failed to bind.
    if let Some(err) = state.m3.as_ref().and_then(|m| m.proxy_error.as_deref()) {
        draw_card(
            pm,
            origin_x * scale,
            y * scale,
            content_w * scale,
            40.0 * scale,
            10.0 * scale,
            hex_color(palette.danger_bg, 255),
            hex_color(palette.danger_border, 255),
        );
        push_text(
            texts,
            fit_dp(&format!("本地代理启动失败：{err}"), content_w - 24.0, 12.0),
            origin_x + 12.0,
            y + 11.0,
            content_w - 24.0,
            18.0,
            TextRole::BodyBold,
            12.0,
            palette.danger_text,
        );
        y += 50.0;
    }

    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        120.0 * scale,
        14.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    let sub_name = SETTINGS_SUBTABS
        .get(active_subtab)
        .copied()
        .unwrap_or("套餐");
    push_text(
        texts,
        format!("设置 · {sub_name}"),
        origin_x + 16.0,
        y + 14.0,
        content_w - 32.0,
        20.0,
        TextRole::BodyBold,
        14.0,
        palette.text,
    );
    push_text(
        texts,
        "M3-B 表单挂载位：原生 Win32 EDIT 与 4-CLI 切源面板将在此页签接入。",
        origin_x + 16.0,
        y + 42.0,
        content_w - 32.0,
        18.0,
        TextRole::Body,
        12.0,
        palette.muted,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + 16.0,
        y + 74.0,
        126.0,
        28.0,
        scale,
        match state.card_style {
            CardStyle::Bar => "浮卡形态：条形",
            CardStyle::Ring => "浮卡形态：环形",
        },
        false,
        HitAction::ToggleCardStyle,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + 150.0,
        y + 74.0,
        126.0,
        28.0,
        scale,
        if state.top_most {
            "置顶：已开启"
        } else {
            "置顶：已关闭"
        },
        state.top_most,
        HitAction::ToggleTopmost,
        palette,
    );
    y + 132.0 - start_y
}
