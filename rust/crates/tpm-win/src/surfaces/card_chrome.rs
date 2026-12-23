#![forbid(unsafe_code)]

//! Chrome layout & header rendering for `DesktopCardSurface`.
//! Strictly ZERO min/max/close buttons — retains drag zone, refresh dot, pills, and theme toggle.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{chrome_button_size, SemanticPalette};

use super::card_render::TextRow;
use super::{hex_rgb, hex_rgba};
use crate::render::canvas::{draw_titlebar_controls, fill_circle, fill_rounded_rect, ControlState};
use crate::render::icons::draw_refresh_icon;
use crate::state::{CardPlanMode, CardStyle, CardTabMode, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct CardChromeLayout {
    pub dot_cx: f64,
    pub dot_cy: f64,
    pub pill_x: f64,
    pub pill_y: f64,
    pub pill_w: f64,
    pub pill_h: f64,
    pub style_x: f64,
    pub style_w: f64,
    pub pager_x: f64,
    pub pager_w: f64,
    pub theme_left: f64,
    pub theme_right: f64,
    pub footer_top: f64,
}

pub(crate) fn card_chrome_layout(w_dp: f64, h_dp: f64, _scale: f64) -> CardChromeLayout {
    let m = chrome_button_size(w_dp);
    let pill_w = if w_dp <= 336.0 { 64.0 } else { 74.0 };
    let pill_x = 32.0;
    let style_x = pill_x + pill_w + 6.0;
    let style_w = 24.0;
    let pager_x = style_x + style_w + 6.0;
    let pager_w = 56.0;
    // Matches `draw_titlebar_controls` with `show_min_max = false, show_close = false` (flush right).
    let theme_right = w_dp - 4.0;
    let theme_left = theme_right - m.theme_width_dp as f64;
    CardChromeLayout {
        dot_cx: 15.0,
        dot_cy: 16.0,
        pill_x,
        pill_y: 6.0,
        pill_w,
        pill_h: 20.0,
        style_x,
        style_w,
        pager_x,
        pager_w,
        theme_left,
        theme_right,
        footer_top: (h_dp - 24.0).max(34.0),
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_card_header_chrome(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    g: &CardChromeLayout,
    state: &ViewState,
    pal: &SemanticPalette,
    is_dark: bool,
    w_px: u32,
    s: f32,
    hovered_refresh: bool,
    hovered_theme: bool,
) -> bool {
    let text_rgb = hex_rgb(pal.text);
    let status_hex = match state.worst_quota_tone() {
        "error" => pal.error,
        "warning" => pal.warning,
        _ => pal.success,
    };
    if hovered_refresh || state.is_refreshing {
        fill_rounded_rect(
            view,
            6.0 * s,
            7.0 * s,
            18.0 * s,
            18.0 * s,
            5.0 * s,
            hex_rgba(pal.hover, 255),
        );
        draw_refresh_icon(
            view,
            g.dot_cx as f32 * s,
            g.dot_cy as f32 * s,
            12.0 * s,
            hex_rgba(pal.text, 255),
        );
    } else {
        fill_circle(
            view,
            g.dot_cx as f32 * s,
            g.dot_cy as f32 * s,
            3.8 * s,
            hex_rgba(status_hex, 255),
        );
    }
    let (px, py, pw, ph) = (
        g.pill_x as f32,
        g.pill_y as f32,
        g.pill_w as f32,
        g.pill_h as f32,
    );
    fill_rounded_rect(
        view,
        px * s,
        py * s,
        pw * s,
        ph * s,
        10.0 * s,
        hex_rgba(pal.seg_track, 255),
    );
    let thumb_x = if state.card_tab_mode == CardTabMode::Plans {
        px + 2.0
    } else {
        px + pw * 0.5
    };
    fill_rounded_rect(
        view,
        thumb_x * s,
        (py + 2.0) * s,
        (pw * 0.5 - 2.0) * s,
        (ph - 4.0) * s,
        8.0 * s,
        hex_rgba(pal.seg_thumb, 255),
    );
    text_items.push((
        "套餐".to_string(),
        px + 5.0,
        py + 3.0,
        pw * 0.5 - 4.0,
        TextRole::Body,
        11.0,
        text_rgb,
    ));
    text_items.push((
        "按量".to_string(),
        px + pw * 0.5 + 3.0,
        py + 3.0,
        pw * 0.5 - 4.0,
        TextRole::Body,
        11.0,
        text_rgb,
    ));
    fill_rounded_rect(
        view,
        g.style_x as f32 * s,
        py * s,
        g.style_w as f32 * s,
        ph * s,
        6.0 * s,
        hex_rgba(pal.seg_track, 255),
    );
    text_items.push((
        if state.card_style == CardStyle::Ring {
            "环"
        } else {
            "条"
        }
        .to_string(),
        g.style_x as f32 + 6.0,
        py + 3.0,
        g.style_w as f32 - 6.0,
        TextRole::Body,
        10.5,
        text_rgb,
    ));
    let has_pager = state.card_tab_mode == CardTabMode::Plans
        && state.card_plan_mode == CardPlanMode::Single
        && state.accounts.len() > 1
        && g.pager_x + g.pager_w < g.theme_left - 4.0;
    if has_pager {
        fill_rounded_rect(
            view,
            g.pager_x as f32 * s,
            py * s,
            g.pager_w as f32 * s,
            ph * s,
            6.0 * s,
            hex_rgba(pal.seg_track, 255),
        );
        let idx = state.active_plan_index.min(state.accounts.len() - 1) + 1;
        let p_mid_y = (py + ph * 0.5) * s;
        crate::render::icons::draw_chevron(
            view,
            (g.pager_x as f32 + 9.0) * s,
            p_mid_y,
            7.0 * s,
            false,
            hex_rgba(pal.text_secondary, 255),
        );
        crate::render::icons::draw_chevron(
            view,
            (g.pager_x as f32 + g.pager_w as f32 - 9.0) * s,
            p_mid_y,
            7.0 * s,
            true,
            hex_rgba(pal.text_secondary, 255),
        );
        text_items.push((
            format!("{idx}/{}", state.accounts.len()),
            g.pager_x as f32 + 15.0,
            py + 3.0,
            (g.pager_w as f32 - 30.0).max(16.0),
            TextRole::Numeric,
            10.5,
            hex_rgb(pal.text_secondary),
        ));
    }
    let theme_state = if hovered_theme {
        ControlState::Hover
    } else {
        ControlState::Normal
    };
    draw_titlebar_controls(
        view,
        w_px as f32,
        s,
        pal,
        is_dark,
        false,
        false,
        ControlState::Normal,
        ControlState::Normal,
        ControlState::Normal,
        theme_state,
    );
    has_pager
}
