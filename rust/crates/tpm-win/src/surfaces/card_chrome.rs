#![forbid(unsafe_code)]

//! Chrome layout & header rendering for `DesktopCardSurface`.
//! Strictly ZERO min/max/close buttons — retains drag zone, refresh dot, pills, and theme toggle.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{chrome_button_size, SemanticPalette};

use super::card_chips::{
    draw_bordered_box, draw_card_account_subheader, draw_l1_module, push_centered,
    window_has_real_risk,
};
use super::{hex_rgb, hex_rgba, TextRow};
use crate::main_window::controls::fit_dp;
use crate::render::canvas::{draw_theme_button_only, fill_circle, fill_rounded_rect, ControlState};
use crate::render::icons::{draw_refresh_icon, draw_spinner_frame};
use crate::render::layout_kit::TypeTier;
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
    let pill_w = if w_dp <= 336.0 { 70.0 } else { 82.0 };
    let pill_x = 32.0;
    let style_x = pill_x + pill_w + 6.0;
    let style_w = 24.0;
    let pager_x = style_x + style_w + 6.0;
    // Matches `draw_theme_button_only` (flush right with 4dp margin).
    let theme_right = w_dp - 4.0;
    let theme_left = theme_right - m.theme_width_dp as f64;
    let pager_w = if w_dp < 292.0 || pager_x + 56.0 >= theme_left - 4.0 {
        36.0
    } else {
        56.0
    };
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

pub(crate) const fn ring_max_count(w_dp: f64) -> usize {
    if w_dp < 360.0 {
        2
    } else if w_dp < 460.0 {
        3
    } else {
        4
    }
}

pub(crate) use super::card_render::{format_reset_after, normalize_reset_label};

#[cfg(feature = "ui-snapshot")]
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
    let mut mask = 0u64;
    draw_card_header_chrome_centered(
        view,
        text_items,
        &mut mask,
        g,
        state,
        pal,
        is_dark,
        w_px,
        s,
        hovered_refresh,
        hovered_theme,
        spinner_frame,
        reduce_motion,
    )
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_card_header_chrome_centered(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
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
    let track_bg = hex_rgba(pal.seg_track, 255);
    let track_border = hex_rgba(pal.seg_track_border, 255);
    let thumb_bg = hex_rgba(pal.seg_thumb, 255);
    let thumb_border = hex_rgba(pal.seg_thumb_border, 255);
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
    draw_bordered_box(view, px, py, pw, ph, 6.0, track_bg, track_border, s);
    let thumb_x = if state.card_tab_mode == CardTabMode::Plans {
        px + 2.0
    } else {
        px + pw * 0.5 + 1.0
    };
    draw_bordered_box(
        view,
        thumb_x,
        py + 2.0,
        pw * 0.5 - 3.0,
        ph - 4.0,
        4.0,
        thumb_bg,
        thumb_border,
        s,
    );
    let body_dp = TypeTier::Body.font_dp();
    let meta_dp = TypeTier::Meta.font_dp();
    push_centered(
        text_items,
        centered_mask,
        (
            "套餐".to_string(),
            px + 2.0,
            py + 2.5,
            pw * 0.5 - 3.0,
            TextRole::Body,
            body_dp,
            text_rgb,
        ),
    );
    push_centered(
        text_items,
        centered_mask,
        (
            "按量".to_string(),
            px + pw * 0.5 + 1.0,
            py + 2.5,
            pw * 0.5 - 3.0,
            TextRole::Body,
            body_dp,
            text_rgb,
        ),
    );
    draw_bordered_box(
        view,
        g.style_x as f32,
        py,
        g.style_w as f32,
        ph,
        6.0,
        track_bg,
        track_border,
        s,
    );
    push_centered(
        text_items,
        centered_mask,
        (
            if state.card_style == CardStyle::Ring {
                "环"
            } else {
                "条"
            }
            .to_string(),
            g.style_x as f32,
            py + 2.5,
            g.style_w as f32,
            TextRole::Body,
            body_dp,
            text_rgb,
        ),
    );
    let can_page = state.card_tab_mode == CardTabMode::Plans
        && state.card_plan_mode == CardPlanMode::Single
        && state.accounts.len() > 1;
    let has_pager = can_page && (g.pager_x + g.pager_w <= g.theme_left - 2.0 || g.pager_w <= 36.0);
    if has_pager {
        draw_bordered_box(
            view,
            g.pager_x as f32,
            py,
            g.pager_w as f32,
            ph,
            6.0,
            track_bg,
            track_border,
            s,
        );
        let idx = state.active_plan_index.min(state.accounts.len() - 1) + 1;
        let is_compact = g.pager_w < 50.0;
        let (tx, tw) = if is_compact {
            (g.pager_x as f32, g.pager_w as f32)
        } else {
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
            (g.pager_x as f32 + 13.0, (g.pager_w as f32 - 26.0).max(16.0))
        };
        push_centered(
            text_items,
            centered_mask,
            (
                format!("{idx}/{}", state.accounts.len()),
                tx,
                py + 3.0,
                tw,
                TextRole::Numeric,
                meta_dp,
                hex_rgb(pal.text_secondary),
            ),
        );
    }
    let theme_state = if hovered_theme {
        ControlState::Hover
    } else {
        ControlState::Normal
    };
    // Lock theme button vertical center strictly at y = 16dp (aligned with dot & pill).
    draw_theme_button_only(
        view,
        w_px as f32,
        32.0 * s,
        w_px as f32,
        s,
        pal,
        is_dark,
        theme_state,
    );
    has_pager
}

/// Draw desktop card Ring mode inside a unified `L1` container (`r = 6dp`)
/// with shared `18dp` account subheader, `has_footer = false`, and direct `layout.stroke`.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_ring_card_body(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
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
    use crate::render::canvas::draw_quota_ring;
    use tpm_core::presentation::{adaptive_ring_card_layout, display_remaining, headroom_level};

    let text_rgb = hex_rgb(pal.text);
    let muted_rgb = hex_rgb(pal.muted);
    let max_rings = ring_max_count(w_dp);
    let vis_rings = acc.windows.len().min(max_rings);
    let extra_win = acc.windows.len().saturating_sub(vis_rings);
    let has_any_risk = acc.windows.iter().take(vis_rings).any(window_has_real_risk);
    let layout = adaptive_ring_card_layout(
        w_dp,
        h_dp,
        vis_rings.max(1),
        false,
        show_agents,
        has_any_risk,
    );
    draw_card_account_subheader(
        view,
        text_items,
        centered_mask,
        acc,
        icons,
        pal,
        is_dark,
        w_dp,
        pad_dp,
        extra_win,
        s,
    );
    let footer_dp = if show_agents { 30.0 } else { 8.0 };
    let container_y = 52.0;
    let container_w = (w_dp as f32 - pad_dp * 2.0).max(80.0);
    let container_h = (h_dp as f32 - footer_dp - container_y).max(60.0);
    draw_l1_module(
        view,
        pad_dp,
        container_y,
        container_w,
        container_h,
        pal,
        is_dark,
        s,
    );
    if acc.windows.is_empty() {
        let msg = acc
            .last_error
            .clone()
            .unwrap_or_else(|| "暂无窗口配额数据".to_string());
        push_centered(
            text_items,
            centered_mask,
            (
                fit_dp(&msg, container_w - 16.0, TypeTier::Body.font_dp()),
                pad_dp + 8.0,
                container_y + (container_h - 16.0) * 0.5,
                container_w - 16.0,
                TextRole::Body,
                TypeTier::Body.font_dp(),
                if acc.last_error.is_some() {
                    hex_rgb(pal.error)
                } else {
                    muted_rgb
                },
            ),
        );
        return;
    }

    let total = vis_rings.max(1);
    let diam_dp = (container_h - 32.0)
        .clamp(52.0, 74.0)
        .min(layout.diameter as f32);
    let stroke_px = layout.stroke as f32 * s;
    let kpi_dp = if diam_dp < 56.0 {
        TypeTier::HeroRingCompact.font_dp()
    } else {
        TypeTier::HeroRing.font_dp()
    };
    let meta_dp = TypeTier::Meta.font_dp();
    let cy_dp = container_y + ((container_h - 18.0 - diam_dp) * 0.5).max(6.0) + diam_dp * 0.5;
    let col_w = (container_w - 8.0) / total as f32;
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
            stroke_px,
            rem,
            wq.threshold_percent,
            lvl,
            pal,
        );
        let pct_txt = format!("{rem:.0}%");
        push_centered(
            text_items,
            centered_mask,
            (
                pct_txt,
                cx_dp - diam_dp * 0.5,
                cy_dp - kpi_dp * 0.66,
                diam_dp,
                TextRole::NumericBold,
                kpi_dp,
                text_rgb,
            ),
        );
        let reset_after = format_reset_after(&wq.reset_label);
        let reset_txt = if reset_after.is_empty() {
            wq.label.clone()
        } else {
            let mut s = wq.label.clone();
            s.push_str(" · ");
            s.push_str(&reset_after);
            s
        };
        let rst_w = (col_w - 4.0).max(48.0);
        let rx = (cx_dp - rst_w * 0.5).clamp(pad_dp + 2.0, pad_dp + container_w - rst_w - 2.0);
        push_centered(
            text_items,
            centered_mask,
            (
                fit_dp(&reset_txt, rst_w, meta_dp),
                rx,
                cy_dp + diam_dp * 0.5 + 4.0,
                rst_w,
                TextRole::Body,
                meta_dp,
                muted_rgb,
            ),
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tpm_core::presentation::adaptive_ring_card_layout;

    #[test]
    fn ring_caps_and_ok_risk_restores_full_diameter() {
        assert_eq!(
            (
                ring_max_count(320.0),
                ring_max_count(360.0),
                ring_max_count(459.0),
                ring_max_count(460.0)
            ),
            (2, 3, 3, 4)
        );
        // With has_footer=false & no real risk, 320x168 and 320x192+agents keep diameter >= 66dp.
        let l168 = adaptive_ring_card_layout(320.0, 168.0, 2, false, false, false);
        let l192 = adaptive_ring_card_layout(320.0, 192.0, 2, false, true, false);
        assert!(l168.diameter >= 66.0 && l192.diameter >= 66.0);
        let l3 = adaptive_ring_card_layout(380.0, 192.0, 3, false, true, false);
        assert_eq!(l3.centers.len(), 3);
        assert!(l3.stroke >= 4.0);
        // Header footer_top clamp invariant.
        assert!(card_chrome_layout(320.0, 40.0, 1.0).footer_top >= 34.0);
        assert_eq!(card_chrome_layout(280.0, 148.0, 1.0).pager_w, 36.0);
    }
}
