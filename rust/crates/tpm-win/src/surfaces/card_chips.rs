#![forbid(unsafe_code)]

//! Footer Agent chips, shared card layout/mode helpers, and `L1`/`L2` card surface primitives
//! (extracted to keep every `card*.rs` comfortably under `600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::layout::{card_min_size_dp, CardLayoutMode, CardLayoutSpec};
use tpm_core::presentation::{HeadroomLevel, SemanticPalette};

use super::{hex_rgb, hex_rgba, TextRow};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
use crate::render::canvas::{draw_card, fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::draw_phase_icon;
use crate::render::layout_kit::{
    draw_hairline, draw_resolved_icon_dp, mix_rgb, phase_visual, IconRef, TypeTier,
};
use crate::state::{
    CardMeteredMode, CardPlanMode, CardStyle, CardTabMode, PlanAccountView, ViewState,
    WindowQuotaView,
};
use crate::win32_sys::dwrite::{text_box_max_h_dp, DWriteEngine, TextDrawItem, TextRole};

/// Inner module radius strictly `<= 8dp` Win11 outer frame (`D-31`).
pub(super) const CARD_INNER_RADIUS_DP: f32 = 6.0;

/// Record row index into `centered_mask` bitmask and append `row`.
#[inline]
pub(super) fn push_centered(text_items: &mut Vec<TextRow>, centered_mask: &mut u64, row: TextRow) {
    let idx = text_items.len();
    if idx < 64 {
        *centered_mask |= 1u64 << idx;
    }
    text_items.push(row);
}

/// Real quota risk check — excludes `""` and `"ok"` so normal rings keep full diameter.
#[inline]
pub(crate) fn window_has_real_risk(w: &WindowQuotaView) -> bool {
    w.tone == "warning"
        || w.tone == "error"
        || (!w.risk.is_empty() && !w.risk.eq_ignore_ascii_case("ok"))
}

#[inline]
pub(crate) fn card_has_agents(state: &ViewState) -> bool {
    state.agent_enabled && state.agent_show_on_card && !state.agents.is_empty()
}

pub(crate) fn card_layout_mode_for(state: &ViewState) -> CardLayoutMode {
    match state.card_tab_mode {
        CardTabMode::Plans => {
            if state.accounts.is_empty() {
                CardLayoutMode::Empty
            } else if state.card_plan_mode == CardPlanMode::Stacked && state.accounts.len() > 1 {
                CardLayoutMode::StackedPlans {
                    count: state.accounts.len(),
                }
            } else if let Some(acc) = state.active_plan() {
                if state.card_style == CardStyle::Ring {
                    CardLayoutMode::Ring {
                        windows: acc.windows.len(),
                        has_risk: acc.windows.iter().any(window_has_real_risk),
                    }
                } else {
                    CardLayoutMode::Bar {
                        windows: acc.windows.len(),
                    }
                }
            } else {
                CardLayoutMode::Empty
            }
        }
        CardTabMode::Metered => {
            if !state.metered.enabled {
                CardLayoutMode::Empty
            } else if state.card_metered_mode == CardMeteredMode::Stacked {
                CardLayoutMode::StackedMetered {
                    count: state.metered.accounts.len(),
                }
            } else {
                CardLayoutMode::MeteredSummary
            }
        }
    }
}

pub(crate) fn card_min_size_for(state: &ViewState) -> CardLayoutSpec {
    card_min_size_dp(card_layout_mode_for(state), card_has_agents(state))
}

#[inline]
pub(crate) const fn is_single_card_mode(mode: CardLayoutMode) -> bool {
    !matches!(
        mode,
        CardLayoutMode::StackedPlans { .. } | CardLayoutMode::StackedMetered { .. }
    )
}

/// Preserve user-dragged single-card height across stacked mode round-trips (`_single_card_height`).
pub(crate) fn resolve_mode_transition_height(
    cur_h_dp: f64,
    req_min_h_dp: f64,
    prev_single: bool,
    now_single: bool,
    single_saved: &mut Option<f64>,
) -> f64 {
    if prev_single && !now_single {
        *single_saved = Some(cur_h_dp);
        cur_h_dp.max(req_min_h_dp)
    } else if !prev_single && now_single {
        single_saved.take().unwrap_or(cur_h_dp).max(req_min_h_dp)
    } else {
        cur_h_dp.max(req_min_h_dp)
    }
}

pub(super) fn flush_text_rows_centered(
    dib: &mut crate::win32_sys::dib::DibSurface,
    dw: Option<&DWriteEngine>,
    rows: &[TextRow],
    centered_mask: u64,
    scale: f32,
) {
    if let Some(dw) = dw {
        let draw_list: Vec<TextDrawItem<'_>> = rows
            .iter()
            .enumerate()
            .map(|(i, (t, x, y, mw, role, fp, rgb))| TextDrawItem {
                text: t,
                x: *x,
                y: *y,
                max_w: *mw,
                max_h: text_box_max_h_dp(*fp),
                role: *role,
                font_px: *fp,
                rgb: *rgb,
                centered: i < 64 && ((centered_mask >> i) & 1) != 0,
            })
            .collect();
        let _ = dw.draw_text_cleartype_batch_dpi(dib, &draw_list, scale);
    } else {
        super::flush_text_rows(dib, None, rows, scale);
    }
}

/// Draw a filled+stroked rounded box (`1px` border, `0` shadow).
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_bordered_box(
    view: &mut PixmapMut<'_>,
    x_dp: f32,
    y_dp: f32,
    w_dp: f32,
    h_dp: f32,
    r_dp: f32,
    fill: tiny_skia::Color,
    border: tiny_skia::Color,
    s: f32,
) {
    fill_rounded_rect(view, x_dp * s, y_dp * s, w_dp * s, h_dp * s, r_dp * s, fill);
    stroke_rounded_rect(
        view,
        x_dp * s,
        y_dp * s,
        w_dp * s,
        h_dp * s,
        r_dp * s,
        1.0,
        border,
    );
}

/// `L1 Module` card (`pal.card` + `1px` border, `r = 6dp`; dark strictly `0` shadow via `draw_card`).
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_l1_module(
    view: &mut PixmapMut<'_>,
    x_dp: f32,
    y_dp: f32,
    w_dp: f32,
    h_dp: f32,
    pal: &SemanticPalette,
    is_dark: bool,
    s: f32,
) {
    let border_hex = if is_dark {
        pal.border
    } else {
        pal.border_subtle
    };
    draw_card(
        view,
        x_dp * s,
        y_dp * s,
        w_dp * s,
        h_dp * s,
        CARD_INNER_RADIUS_DP * s,
        hex_rgba(pal.card, 255),
        hex_rgba(border_hex, 255),
    );
}

/// `L1 Active` slot matching semantic `tone` soft fill + `mix_rgb(border, tone, 0.35|0.40)`.
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_l1_active_slot(
    view: &mut PixmapMut<'_>,
    x_dp: f32,
    y_dp: f32,
    w_dp: f32,
    h_dp: f32,
    lvl: HeadroomLevel,
    pal: &SemanticPalette,
    is_dark: bool,
    s: f32,
) {
    let (fill_hex, tone_hex) = match lvl {
        HeadroomLevel::Critical => (pal.status_error_tint, pal.status_error_dot),
        HeadroomLevel::Tight => (pal.status_warning_tint, pal.status_warning_dot),
        HeadroomLevel::Abundant | HeadroomLevel::Steady => {
            (pal.hud_slot_active, pal.status_info_dot)
        }
    };
    let (br, bg, bb) = hex_rgb(if is_dark {
        pal.border
    } else {
        pal.border_subtle
    });
    let (tr, tg, tb) = hex_rgb(tone_hex);
    let [mr, mg, mb] = mix_rgb(
        [br, bg, bb],
        [tr, tg, tb],
        if is_dark { 0.40 } else { 0.35 },
    );
    draw_card(
        view,
        x_dp * s,
        y_dp * s,
        w_dp * s,
        h_dp * s,
        CARD_INNER_RADIUS_DP * s,
        hex_rgba(fill_hex, 255),
        tiny_skia::Color::from_rgba8(mr, mg, mb, 255),
    );
}

/// Shared `18dp` account subheader (`y = 34..52`) for Bar and Ring modes.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_card_account_subheader(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    acc: &PlanAccountView,
    icons: &crate::render::brand_icons::BrandIconPool,
    pal: &SemanticPalette,
    is_dark: bool,
    w_dp: f64,
    pad_dp: f32,
    extra_win: usize,
    s: f32,
) {
    let hdr_y = 34.0;
    draw_resolved_icon_dp(
        view,
        icons,
        IconRef::resolve(&acc.brand_id),
        pad_dp,
        hdr_y + 2.0,
        14.0,
        s,
        is_dark,
    );
    let meta_dp = TypeTier::Meta.font_dp();
    let title_dp = TypeTier::Title.font_dp();
    let pill_reserve = if extra_win > 0 { 54.0 } else { 0.0 };
    let hdr_name = if acc.is_stale {
        let mut s = acc.name.clone();
        s.push_str(" (旧)");
        s
    } else {
        acc.name.clone()
    };
    let name_w = (w_dp as f32 - pad_dp * 2.0 - 20.0 - pill_reserve).max(40.0);
    text_items.push((
        fit_dp(&hdr_name, name_w, title_dp),
        pad_dp + 18.0,
        hdr_y + 1.0,
        name_w,
        TextRole::BodyBold,
        title_dp,
        if acc.is_stale {
            hex_rgb(pal.warning)
        } else {
            hex_rgb(pal.text)
        },
    ));
    if extra_win > 0 {
        let ptxt = format!("+{extra_win} 窗口");
        let pw = (estimate_text_width_dp(&ptxt, meta_dp) + 12.0).clamp(40.0, 56.0);
        let px = w_dp as f32 - pad_dp - pw;
        draw_bordered_box(
            view,
            px,
            hdr_y + 1.5,
            pw,
            15.0,
            CARD_INNER_RADIUS_DP,
            hex_rgba(pal.well_inset, 255),
            hex_rgba(pal.seam, 255),
            s,
        );
        push_centered(
            text_items,
            centered_mask,
            (
                ptxt,
                px,
                hdr_y + 2.0,
                pw,
                TextRole::Body,
                meta_dp,
                hex_rgb(pal.muted),
            ),
        );
    }
}

/// Footer Agent chips (`fy_dp = (h - 24).max(34)`, `chip_h = 20dp`, `min_w = 72/88dp`, `+N`).
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_agent_chips_footer(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    state: &ViewState,
    pal: &SemanticPalette,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    s: f32,
) {
    let muted_rgb = hex_rgb(pal.muted);
    let fy_dp = (h_dp as f32 - 24.0).max(34.0);
    if fy_dp >= 38.0 {
        draw_hairline(
            view,
            pad_dp,
            w_dp as f32 - pad_dp,
            fy_dp - 4.0,
            s,
            hex_rgba(pal.seam, 255),
        );
    }
    let avail_w = (w_dp as f32 - pad_dp * 2.0).max(60.0);
    let gap = 5.0;
    let min_chip_w = if w_dp < 348.0 { 72.0 } else { 88.0 };
    let max_fit = ((avail_w + gap) / (min_chip_w + gap))
        .floor()
        .clamp(1.0, 5.0) as usize;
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
    let chip_h = 20.0;
    let is_light = pal.name == "light";
    let chip_fill = hex_rgba(
        if is_light {
            pal.card
        } else {
            pal.card_elevated
        },
        255,
    );
    let chip_border = hex_rgba(
        if is_light {
            pal.border_subtle
        } else {
            pal.sec_btn_border
        },
        255,
    );
    let meta_dp = TypeTier::Meta.font_dp();
    let icons = crate::render::brand_icons::BrandIconPool::global();
    for (i, ag) in state.agents.iter().take(chip_count).enumerate() {
        let cx = pad_dp + i as f32 * (chip_w + gap);
        draw_bordered_box(
            view,
            cx,
            fy_dp,
            chip_w,
            chip_h,
            5.0,
            chip_fill,
            chip_border,
            s,
        );
        let pv = phase_visual(ag.phase, pal);
        draw_phase_icon(
            view,
            (cx + 7.0) * s,
            (fy_dp + chip_h * 0.5) * s,
            7.5 * s,
            pv.icon,
            hex_rgba(pv.color_hex, 255),
            chip_fill,
        );
        draw_resolved_icon_dp(
            view,
            icons,
            IconRef::resolve(&ag.brand_id),
            cx + 13.0,
            fy_dp + (chip_h - 12.0) * 0.5,
            12.0,
            s,
            !is_light,
        );
        let orca_reserve = if ag.is_orca { 13.0 } else { 0.0 };
        let inner_w = (chip_w - 31.0 - orca_reserve).max(12.0);
        text_items.push((
            fit_dp(&ag.title, inner_w, meta_dp),
            cx + 28.0,
            fy_dp + 3.0,
            inner_w,
            TextRole::Body,
            meta_dp,
            muted_rgb,
        ));
        if ag.is_orca {
            draw_resolved_icon_dp(
                view,
                icons,
                IconRef::Brand("orca"),
                cx + chip_w - 13.0,
                fy_dp + (chip_h - 9.0) * 0.5,
                9.0,
                s,
                !is_light,
            );
        }
    }
    let overflow = state.agents.len().saturating_sub(chip_count);
    if overflow > 0 {
        let ox = pad_dp + chip_count as f32 * (chip_w + gap);
        draw_bordered_box(
            view,
            ox,
            fy_dp,
            28.0,
            chip_h,
            5.0,
            chip_fill,
            chip_border,
            s,
        );
        push_centered(
            text_items,
            centered_mask,
            (
                format!("+{overflow}"),
                ox + 2.0,
                fy_dp + 3.0,
                24.0,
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

    #[test]
    fn risk_check_and_single_card_height_restore() {
        let mk = |tone: &str, risk: &str| WindowQuotaView {
            label: "5h".to_string(),
            used_percent: 30.0,
            tone: tone.to_string(),
            risk: risk.to_string(),
            threshold_percent: 10.0,
            reset_label: String::new(),
        };
        assert!(!window_has_real_risk(&mk("ok", "")));
        assert!(!window_has_real_risk(&mk("ok", "ok")));
        assert!(!window_has_real_risk(&mk("ok", "OK")));
        assert!(window_has_real_risk(&mk("ok", "warn")));
        assert!(window_has_real_risk(&mk("ok", "crit")));
        assert!(window_has_real_risk(&mk("warning", "")));
        assert!(window_has_real_risk(&mk("error", "ok")));

        // Normal single (148) -> stacked (214) -> restore single (148).
        let mut saved = None;
        assert_eq!(
            resolve_mode_transition_height(148.0, 214.0, true, false, &mut saved),
            214.0
        );
        assert_eq!(saved, Some(148.0));
        assert_eq!(
            resolve_mode_transition_height(214.0, 148.0, false, true, &mut saved),
            148.0
        );
        assert_eq!(saved, None);
        // User-dragged tall single (240) -> stacked (214) -> never shrinks on restore (240).
        assert_eq!(
            resolve_mode_transition_height(240.0, 214.0, true, false, &mut saved),
            240.0
        );
        assert_eq!(
            resolve_mode_transition_height(240.0, 148.0, false, true, &mut saved),
            240.0
        );
        // Mode grow on single (Bar 148 -> Ring 192).
        assert_eq!(
            resolve_mode_transition_height(148.0, 192.0, true, true, &mut saved),
            192.0
        );
    }
}
