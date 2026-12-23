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

pub(crate) use super::card_render::{format_reset_after, normalize_reset_label};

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

/// Draw a brand icon or a clean generic vector fallback circle when missing.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_brand_or_fallback(
    view: &mut PixmapMut<'_>,
    icons: &crate::render::brand_icons::BrandIconPool,
    brand_id: &str,
    is_dark: bool,
    x_px: f32,
    y_px: f32,
    size_px: f32,
    fallback_col: tiny_skia::Color,
) {
    if let Some(canon) = tpm_core::presentation::brand::canonical_brand_icon_id(brand_id) {
        if icons.draw_into(view, canon, is_dark, x_px, y_px, size_px) {
            return;
        }
    }
    let r = size_px * 0.42;
    let cx = x_px + size_px * 0.5;
    let cy = y_px + size_px * 0.5;
    stroke_rounded_rect(view, cx - r, cy - r, r * 2.0, r * 2.0, r, 1.2, fallback_col);
    fill_circle(view, cx, cy, (r * 0.34).max(1.2), fallback_col);
}

/// Draw desktop card Ring mode using `adaptive_ring_card_layout` (`slot_top`/`slot_height`),
/// `14dp` brand icon (generic fallback), and `+N 窗口` pill when exceeding ring cap.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_ring_card_body(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    acc: &crate::state::PlanAccountView,
    icons: &crate::render::brand_icons::BrandIconPool,
    pal: &SemanticPalette,
    is_dark: bool,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    show_agents: bool,
    s: f32,
) {
    use crate::main_window::controls::estimate_text_width_dp;
    use crate::render::canvas::draw_quota_ring;
    use tpm_core::presentation::{adaptive_ring_card_layout, display_remaining, headroom_level};

    let text_rgb = hex_rgb(pal.text);
    let sec_rgb = hex_rgb(pal.text_secondary);
    let muted_rgb = hex_rgb(pal.muted);
    let max_rings = if w_dp >= 360.0 { 3 } else { 2 };
    let vis_rings = acc.windows.len().min(max_rings);
    let extra_win = acc.windows.len().saturating_sub(vis_rings);
    let has_any_risk = acc
        .windows
        .iter()
        .take(vis_rings)
        .any(|w| w.tone == "warning" || w.tone == "error" || !w.risk.is_empty());
    let layout = adaptive_ring_card_layout(
        w_dp,
        h_dp,
        vis_rings.max(1),
        true,
        show_agents,
        has_any_risk,
    );
    let hdr_y = layout.slot_top as f32 + 1.0;
    draw_brand_or_fallback(
        view,
        icons,
        &acc.brand_id,
        is_dark,
        (pad_dp + 4.0) * s,
        hdr_y * s,
        14.0 * s,
        hex_rgba(pal.muted, 220),
    );
    let pill_reserve = if extra_win > 0 { 54.0 } else { 0.0 };
    let hdr_name = if acc.is_stale {
        format!("{} (旧)", acc.name)
    } else {
        acc.name.clone()
    };
    let hdr_w = (w_dp as f32 - pad_dp * 2.0 - 26.0 - pill_reserve).max(40.0);
    text_items.push((
        fit_dp(&hdr_name, hdr_w, 10.5),
        pad_dp + 22.0,
        hdr_y,
        hdr_w,
        TextRole::BodyBold,
        10.5,
        if acc.is_stale {
            hex_rgb(pal.warning)
        } else {
            sec_rgb
        },
    ));
    if extra_win > 0 {
        let ptxt = format!("+{extra_win} 窗口");
        let pw = (estimate_text_width_dp(&ptxt, 9.5) + 12.0).clamp(40.0, 58.0);
        let px = w_dp as f32 - pad_dp - pw - 2.0;
        fill_rounded_rect(
            view,
            px * s,
            hdr_y * s,
            pw * s,
            15.0 * s,
            7.5 * s,
            hex_rgba(pal.well_inset, 255),
        );
        text_items.push((
            ptxt,
            px + 6.0,
            hdr_y + 1.0,
            pw - 10.0,
            TextRole::NumericBold,
            9.5,
            muted_rgb,
        ));
    }
    if acc.windows.is_empty() {
        let msg = acc
            .last_error
            .clone()
            .unwrap_or_else(|| "暂无窗口配额数据".to_string());
        text_items.push((
            msg,
            pad_dp + 4.0,
            layout.slot_top as f32 + layout.slot_height as f32 * 0.42,
            w_dp as f32 - pad_dp * 2.0 - 8.0,
            TextRole::Body,
            11.0,
            if acc.last_error.is_some() {
                hex_rgb(pal.error)
            } else {
                muted_rgb
            },
        ));
    }
    let total = vis_rings.max(1);
    let diam_dp = layout.diameter as f32;
    let cy_dp = layout.slot_top as f32 + 18.0 + diam_dp * 0.5;
    for (i, wq) in acc.windows.iter().take(vis_rings).enumerate() {
        let cx_dp = if total == 1 {
            (w_dp * 0.5) as f32
        } else {
            layout.centers.get(i).copied().unwrap_or(w_dp * 0.5) as f32
        };
        let rem = display_remaining(wq.used_percent);
        let lvl = headroom_level(wq.used_percent, &wq.tone, &wq.risk, wq.threshold_percent);
        draw_quota_ring(
            view,
            cx_dp * s,
            cy_dp * s,
            diam_dp * s,
            (diam_dp * 0.088).max(4.0) * s,
            rem,
            wq.threshold_percent,
            lvl,
            pal,
        );
        let reset_after = format_reset_after(&wq.reset_label);
        let reset_txt = if reset_after.is_empty() {
            wq.label.clone()
        } else {
            format!("{} · {reset_after}", wq.label)
        };
        let pct_txt = format!("{rem:.0}%");
        let pct_w = estimate_text_width_dp(&pct_txt, 12.0).max(24.0);
        text_items.push((
            pct_txt,
            cx_dp - pct_w * 0.5,
            cy_dp - 8.0,
            pct_w + 4.0,
            TextRole::NumericBold,
            12.0,
            text_rgb,
        ));
        let rst_w =
            estimate_text_width_dp(&reset_txt, 9.5).clamp(48.0, (w_dp as f32 / total as f32) - 8.0);
        text_items.push((
            fit_dp(&reset_txt, rst_w, 9.5),
            (cx_dp - rst_w * 0.5).max(pad_dp),
            cy_dp + diam_dp * 0.5 + 4.0,
            rst_w,
            TextRole::Body,
            9.5,
            muted_rgb,
        ));
    }
}

/// Footer Agent chips (`min_w = 88dp`, `12dp` brand icon + `is_orca`, overflow `+N`).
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
    let max_fit = ((avail_w + gap) / (88.0 + gap)).floor().clamp(1.0, 5.0) as usize;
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
    let icons = crate::render::brand_icons::BrandIconPool::global();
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
            (cx + 7.0) * s,
            (fy_dp + 9.0) * s,
            7.5 * s,
            kind,
            col,
            hex_rgba(chip_bg, 255),
        );
        draw_brand_or_fallback(
            view,
            icons,
            &ag.brand_id,
            pal.name != "light",
            (cx + 13.0) * s,
            (fy_dp + 3.0) * s,
            12.0 * s,
            hex_rgba(pal.muted, 220),
        );
        let orca_reserve = if ag.is_orca { 13.0 } else { 0.0 };
        let inner_w = (chip_w - 31.0 - orca_reserve).max(12.0);
        text_items.push((
            fit_dp(&ag.title, inner_w, 9.5),
            cx + 28.0,
            fy_dp + 2.0,
            inner_w,
            TextRole::Body,
            9.5,
            muted_rgb,
        ));
        if ag.is_orca {
            if let Some(oid) = tpm_core::presentation::brand::canonical_brand_icon_id("orca") {
                let ox = cx + chip_w - 13.0;
                let _ = icons.draw_into(
                    view,
                    oid,
                    pal.name != "light",
                    ox * s,
                    (fy_dp + 4.5) * s,
                    9.0 * s,
                );
            }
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
