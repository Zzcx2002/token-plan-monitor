#![forbid(unsafe_code)]

//! Chrome layout & header rendering for `DesktopCardSurface`.
//! Strictly ZERO min/max/close buttons — retains drag zone, refresh dot, pills, and theme toggle.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{chrome_button_size, SemanticPalette};

use super::{hex_rgb, hex_rgba, TextRow};
use crate::main_window::controls::fit_dp;
use crate::render::canvas::{
    draw_theme_button_only, fill_circle, fill_rounded_rect, stroke_rounded_rect, ControlState,
};
use crate::render::icons::{draw_phase_icon, draw_refresh_icon, draw_spinner_frame, PhaseIconKind};
use crate::state::{AgentPhase, CardPlanMode, CardStyle, CardTabMode, ViewState};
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
    let pill_w = if w_dp <= 336.0 { 70.0 } else { 82.0 };
    let pill_x = 32.0;
    let style_x = pill_x + pill_w + 6.0;
    let style_w = 24.0;
    let pager_x = style_x + style_w + 6.0;
    let pager_w = 56.0;
    // Matches `draw_theme_button_only` (flush right with 4dp margin).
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

/// Normalize `WindowQuotaView.reset_label` (which may or may not include `"重置"` / `"后重置"`).
pub(crate) fn normalize_reset_label(raw: &str) -> &str {
    let s = raw.trim();
    let s = s.strip_prefix("重置").map_or(s, str::trim_start);
    let s = s.strip_suffix("后重置").map_or(s, str::trim_end);
    s.trim()
}

/// Format a normalized `"{dur} 后重置"` suffix, or empty string when absent.
pub(crate) fn format_reset_after(raw: &str) -> String {
    let clean = normalize_reset_label(raw);
    if clean.is_empty() {
        String::new()
    } else {
        format!("{clean} 后重置")
    }
}

/// Compact window display label (`"5h 窗口"` -> `"5h"`, `"本周窗口"` -> `"周"`).
pub(crate) fn short_window_label(label: &str) -> String {
    let s = label.trim();
    if s.contains('周') || s.contains("7d") || s.contains("7D") {
        "周".to_string()
    } else if s.contains('月') || s.contains("30d") {
        "月".to_string()
    } else if let Some(rest) = s.strip_suffix("窗口") {
        rest.trim().to_string()
    } else {
        s.to_string()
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
    spinner_frame: usize,
    reduce_motion: bool,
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
            4.0 * s,
            5.0 * s,
            22.0 * s,
            22.0 * s,
            5.0 * s,
            hex_rgba(pal.hover, 255),
        );
        if state.is_refreshing && !reduce_motion {
            draw_spinner_frame(
                view,
                g.dot_cx as f32 * s,
                g.dot_cy as f32 * s,
                12.5 * s,
                spinner_frame,
                hex_rgba(pal.accent, 255),
            );
        } else {
            draw_refresh_icon(
                view,
                g.dot_cx as f32 * s,
                g.dot_cy as f32 * s,
                12.5 * s,
                hex_rgba(pal.text, 255),
            );
        }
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
        px + pw * 0.5 + 1.0
    };
    fill_rounded_rect(
        view,
        thumb_x * s,
        (py + 2.0) * s,
        (pw * 0.5 - 3.0) * s,
        (ph - 4.0) * s,
        8.0 * s,
        hex_rgba(pal.seg_thumb, 255),
    );
    text_items.push((
        "套餐".to_string(),
        px + 9.0,
        py + 3.0,
        pw * 0.5 - 6.0,
        TextRole::Body,
        11.0,
        text_rgb,
    ));
    text_items.push((
        "按量".to_string(),
        px + pw * 0.5 + 8.0,
        py + 3.0,
        pw * 0.5 - 6.0,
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
        crate::render::icons::draw_chevron_horizontal(
            view,
            (g.pager_x as f32 + 9.0) * s,
            p_mid_y,
            7.0 * s,
            false,
            hex_rgba(pal.text_secondary, 255),
        );
        crate::render::icons::draw_chevron_horizontal(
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
    let m = chrome_button_size((w_px as f32 / s.max(0.5)) as f64);
    draw_theme_button_only(
        view,
        w_px as f32,
        m.height_dp as f32 * s,
        w_px as f32,
        s,
        pal,
        is_dark,
        theme_state,
    );
    has_pager
}

/// Footer Agent chips with light-mode `pal.card` + `1px border_subtle`, `fit_dp` clip, and `+N`.
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_agent_chips_footer(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    state: &ViewState,
    pal: &SemanticPalette,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    s: f32,
) {
    let muted_rgb = hex_rgb(pal.muted);
    let fy_dp = h_dp as f32 - 24.0;
    let avail_w = (w_dp as f32 - pad_dp * 2.0).max(60.0);
    let gap = 5.0;
    let max_fit = ((avail_w + gap) / 76.0).floor().clamp(1.0, 5.0) as usize;
    let has_overflow = state.agents.len() > max_fit;
    let plus_w = if has_overflow { 28.0 + gap } else { 0.0 };
    let chip_count = if has_overflow {
        max_fit.saturating_sub(1).max(1)
    } else {
        state.agents.len().min(max_fit)
    };
    let chip_row_w = (avail_w - plus_w).max(48.0);
    let chip_w =
        (chip_row_w - gap * chip_count.saturating_sub(1) as f32) / chip_count.max(1) as f32;
    let chip_bg = if pal.name == "light" {
        pal.card
    } else {
        pal.hud_slot
    };
    let chip_border = hex_rgba(pal.border_subtle, 255);
    for (i, ag) in state.agents.iter().take(chip_count).enumerate() {
        let cx = pad_dp + i as f32 * (chip_w + gap);
        fill_rounded_rect(
            view,
            cx * s,
            fy_dp * s,
            chip_w * s,
            18.0 * s,
            5.0 * s,
            hex_rgba(chip_bg, 255),
        );
        stroke_rounded_rect(
            view,
            cx * s,
            fy_dp * s,
            chip_w * s,
            18.0 * s,
            5.0 * s,
            1.0,
            chip_border,
        );
        let (kind, col) = match ag.phase {
            AgentPhase::Waiting => (
                PhaseIconKind::Waiting,
                hex_rgba(pal.status_waiting_dot, 255),
            ),
            AgentPhase::WaitingApproval => (
                PhaseIconKind::WaitingApproval,
                hex_rgba(pal.status_warning_dot, 255),
            ),
            AgentPhase::Running => (PhaseIconKind::Running, hex_rgba(pal.status_info_dot, 255)),
            AgentPhase::Completed => (PhaseIconKind::Completed, hex_rgba(pal.status_ok_dot, 255)),
            AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
        };
        draw_phase_icon(
            view,
            (cx + 8.0) * s,
            (fy_dp + 9.0) * s,
            8.0 * s,
            kind,
            col,
            hex_rgba(chip_bg, 255),
        );
        let orca_reserve = if ag.is_orca { 13.0 } else { 0.0 };
        let inner_w = (chip_w - 20.0 - orca_reserve).max(12.0);
        text_items.push((
            fit_dp(&ag.title, inner_w, 9.5),
            cx + 15.0,
            fy_dp + 2.0,
            inner_w,
            TextRole::Body,
            9.5,
            muted_rgb,
        ));
        if ag.is_orca {
            let ox = cx + chip_w - 13.0;
            let _ = crate::render::brand_icons::BrandIconPool::global().draw_into(
                view,
                "orca",
                pal.name != "light",
                ox * s,
                (fy_dp + 4.5) * s,
                9.0 * s,
            );
        }
    }
    let overflow = state.agents.len().saturating_sub(chip_count);
    if overflow > 0 {
        let ox = pad_dp + chip_count as f32 * (chip_w + gap);
        fill_rounded_rect(
            view,
            ox * s,
            fy_dp * s,
            28.0 * s,
            18.0 * s,
            5.0 * s,
            hex_rgba(chip_bg, 255),
        );
        stroke_rounded_rect(
            view,
            ox * s,
            fy_dp * s,
            28.0 * s,
            18.0 * s,
            5.0 * s,
            1.0,
            chip_border,
        );
        text_items.push((
            format!("+{overflow}"),
            ox + 4.0,
            fy_dp + 2.0,
            20.0,
            TextRole::NumericBold,
            9.5,
            muted_rgb,
        ));
    }
}
