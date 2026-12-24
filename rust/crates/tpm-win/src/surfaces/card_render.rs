#![forbid(unsafe_code)]

//! Body rendering helpers for `DesktopCardSurface` (split to keep `card.rs <= 600 LOC`).

#[path = "card_render_metered.rs"]
mod card_render_metered;

use std::borrow::Cow;
use tiny_skia::PixmapMut;
use tpm_core::presentation::layout::{compute_card_layout_spec, CardDensity, CardLayoutMode};
use tpm_core::presentation::{display_remaining, headroom_level, SemanticPalette, CARD_BAR_HEIGHT};

use super::card::CardHitAction;
use super::card_chips::{
    draw_agent_chips_footer, draw_card_account_subheader, draw_l1_active_slot, draw_l1_module,
    push_centered,
};
use super::card_chrome::draw_ring_card_body;
use super::{hex_rgb, trailing_text_x, SharedRenderer, TextRow};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
use crate::render::canvas::draw_progress_bar;
use crate::render::layout_kit::{format_pct_rounded, push_u64_dec, TypeTier};
use crate::state::{CardPlanMode, CardStyle, CardTabMode, PlanAccountView, ViewState};
use crate::win32_sys::dwrite::TextRole;

const HERO_BAR_KPI_H_DP: f32 = 20.0;

/// Normalize `WindowQuotaView.reset_label` (may or may not include `"重置"` / `"后重置"`).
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
        let mut out = clean.to_string();
        out.push_str(" 后重置");
        out
    }
}

/// Compact window display label (`"5h 窗口"` -> `"5h"`, `"本周窗口"` -> `"周"`).
pub(crate) fn short_window_label(label: &str) -> Cow<'_, str> {
    let s = label.trim();
    if s.contains('周') || s.contains("7d") || s.contains("7D") {
        Cow::Borrowed("周")
    } else if s.contains('月') || s.contains("30d") {
        Cow::Borrowed("月")
    } else if let Some(rest) = s.strip_suffix("窗口") {
        Cow::Borrowed(rest.trim())
    } else {
        Cow::Borrowed(s)
    }
}

pub(crate) fn display_window_label(label: &str, compact: bool) -> String {
    if compact {
        return short_window_label(label).into_owned();
    }
    let s = label.trim();
    if s.contains('周') || s.eq_ignore_ascii_case("7d") {
        "本周窗口".to_string()
    } else if s.contains('月') || s.eq_ignore_ascii_case("30d") {
        "本月窗口".to_string()
    } else if s.contains("窗口") {
        s.to_string()
    } else {
        let mut out = s.to_string();
        out.push_str(" 窗口");
        out
    }
}

/// Return the index of the most constrained / lowest-headroom window slot.
pub(crate) fn lowest_headroom_index(windows: &[crate::state::WindowQuotaView]) -> usize {
    let mut best_idx = 0usize;
    let mut best_key = (2u8, f64::INFINITY);
    for (i, w) in windows.iter().enumerate() {
        let tone_rank = match w.tone.as_str() {
            "error" => 0u8,
            "warning" => 1u8,
            _ => 2u8,
        };
        let key = (tone_rank, display_remaining(w.used_percent));
        if key < best_key {
            best_key = key;
            best_idx = i;
        }
    }
    best_idx
}

/// Pure vertical Bar slot layout (`(label_y, pct_y, bar_y, show_compact_reset)`).
pub(crate) fn bar_slot_vertical_geom(slot_top: f32, slot_h: f32) -> (f32, f32, f32, bool) {
    let tall = slot_h >= 82.0;
    let label_y = if tall { slot_top + 8.0 } else { slot_top + 5.0 };
    let pct_y = if tall {
        slot_top + 28.0
    } else {
        slot_top + 19.0
    };
    let bar_y = if tall {
        slot_top + slot_h - 18.0
    } else {
        slot_top + slot_h - 14.0
    };
    let show_compact_reset = bar_y - (pct_y + HERO_BAR_KPI_H_DP) >= 15.0;
    (label_y, pct_y, bar_y, show_compact_reset)
}

/// Format a single-line plan account summary shared by Stacked Plans and HoverPreview.
#[inline(never)]
pub(crate) fn format_plan_summary(acc: &PlanAccountView, with_window_labels: bool) -> String {
    if let Some(err) = acc.last_error.as_deref() {
        let mut s = String::from("异常 · ");
        let cap = if with_window_labels { 5 } else { 6 };
        s.extend(err.chars().take(cap));
        return s;
    }
    let wq = acc.windows.first();
    let rem = display_remaining(wq.map_or(0.0, |x| x.used_percent))
        .round()
        .max(0.0) as u64;
    let mut out = String::with_capacity(28);
    if let Some(w1) = wq.filter(|_| with_window_labels) {
        let has_w2 = acc.windows.get(1).is_some();
        let clean_r = normalize_reset_label(&w1.reset_label);
        if has_w2 || !clean_r.is_empty() {
            out.push_str(&short_window_label(&w1.label));
            out.push(' ');
        }
    }
    push_u64_dec(&mut out, rem);
    out.push('%');
    if !with_window_labels && acc.is_stale {
        out.push_str(" · 旧");
        return out;
    }
    if let Some(w2) = acc.windows.get(1) {
        out.push_str(if with_window_labels { " · " } else { " / " });
        if with_window_labels {
            out.push_str(&short_window_label(&w2.label));
            out.push(' ');
        }
        push_u64_dec(
            &mut out,
            display_remaining(w2.used_percent).round().max(0.0) as u64,
        );
        out.push('%');
    } else if let Some(w1) = wq {
        let clean_r = normalize_reset_label(&w1.reset_label);
        if !clean_r.is_empty() {
            out.push_str(" · ");
            out.push_str(clean_r);
        }
    }
    if with_window_labels && acc.is_stale {
        out.push_str(" (旧)");
    }
    out
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_card_body_centered(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    row_hits: &mut Vec<(f64, f64, CardHitAction)>,
    state: &ViewState,
    renderer: &SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    w_dp: f64,
    h_dp: f64,
    s: f32,
) {
    let show_agents = state.agent_enabled && state.agent_show_on_card && !state.agents.is_empty();
    let footer_dp = if show_agents { 30.0_f32 } else { 8.0_f32 };
    let body_top_dp = 34.0_f32;
    let body_h_dp = (h_dp as f32 - body_top_dp - footer_dp).max(40.0);
    let pad_dp = 12.0_f32;

    match state.card_tab_mode {
        CardTabMode::Plans => {
            if state.accounts.is_empty() {
                let msg = if state.is_refreshing {
                    "正在拉取套餐配额…"
                } else {
                    "暂未配置套餐账号，点击绿点刷新或打开设置添加"
                };
                let max_w = (w_dp as f32 - pad_dp * 2.0).max(40.0);
                let body_dp = TypeTier::Body.font_dp();
                push_centered(
                    text_items,
                    centered_mask,
                    (
                        fit_dp(msg, max_w, body_dp),
                        pad_dp,
                        body_top_dp + (body_h_dp - 16.0).max(0.0) * 0.5,
                        max_w,
                        TextRole::Body,
                        body_dp,
                        hex_rgb(pal.muted),
                    ),
                );
            } else if state.card_plan_mode == CardPlanMode::Stacked && state.accounts.len() > 1 {
                card_render_metered::draw_stacked_plans_body(
                    view,
                    text_items,
                    centered_mask,
                    row_hits,
                    state,
                    renderer,
                    pal,
                    is_dark,
                    w_dp,
                    h_dp,
                    pad_dp,
                    body_top_dp,
                    body_h_dp,
                    show_agents,
                    s,
                );
            } else if let Some(acc) = state.active_plan() {
                if state.card_style == CardStyle::Ring {
                    draw_ring_card_body(
                        view,
                        text_items,
                        centered_mask,
                        acc,
                        renderer.icons,
                        pal,
                        is_dark,
                        w_dp,
                        h_dp,
                        pad_dp,
                        show_agents,
                        s,
                    );
                    row_hits.push((
                        body_top_dp as f64,
                        (body_top_dp + body_h_dp) as f64,
                        CardHitAction::PlanRow(state.active_plan_index),
                    ));
                } else {
                    draw_bar_card_body(
                        view,
                        text_items,
                        centered_mask,
                        row_hits,
                        acc,
                        state.active_plan_index,
                        renderer,
                        pal,
                        is_dark,
                        w_dp,
                        h_dp,
                        pad_dp,
                        footer_dp,
                        show_agents,
                        s,
                    );
                }
            }
        }
        CardTabMode::Metered => {
            card_render_metered::draw_metered_card_body(
                view,
                text_items,
                centered_mask,
                row_hits,
                state,
                renderer,
                pal,
                is_dark,
                w_dp,
                h_dp,
                pad_dp,
                body_top_dp,
                footer_dp,
                show_agents,
                s,
            );
        }
    }

    if show_agents {
        draw_agent_chips_footer(
            view,
            text_items,
            centered_mask,
            state,
            pal,
            w_dp,
            h_dp,
            pad_dp,
            s,
        );
    }
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
fn draw_bar_card_body(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    row_hits: &mut Vec<(f64, f64, CardHitAction)>,
    acc: &PlanAccountView,
    active_plan_index: usize,
    renderer: &SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    footer_dp: f32,
    show_agents: bool,
    s: f32,
) {
    let (text_rgb, sec_rgb, muted_rgb) = (
        hex_rgb(pal.text),
        hex_rgb(pal.text_secondary),
        hex_rgb(pal.muted),
    );
    let spec = compute_card_layout_spec(
        CardLayoutMode::Bar {
            windows: acc.windows.len(),
        },
        show_agents,
        w_dp,
        h_dp,
    );
    let compact = spec.density == CardDensity::Compact;
    draw_card_account_subheader(
        view,
        text_items,
        centered_mask,
        acc,
        renderer.icons,
        pal,
        is_dark,
        w_dp,
        pad_dp,
        spec.overflow_count,
        s,
    );
    let slot_top = 52.0_f32;
    let slot_h = (h_dp as f32 - footer_dp - slot_top).clamp(54.0, 96.0);
    row_hits.push((
        34.0,
        (slot_top + slot_h) as f64,
        CardHitAction::PlanRow(active_plan_index),
    ));
    if acc.windows.is_empty() {
        let msg = acc
            .last_error
            .clone()
            .unwrap_or_else(|| "暂无窗口配额数据".to_string());
        let max_w = (w_dp as f32 - pad_dp * 2.0 - 8.0).max(40.0);
        let body_dp = TypeTier::Body.font_dp();
        let col = if acc.last_error.is_some() {
            hex_rgb(pal.error)
        } else {
            muted_rgb
        };
        push_centered(
            text_items,
            centered_mask,
            (
                fit_dp(&msg, max_w, body_dp),
                pad_dp + 4.0,
                slot_top + (slot_h - 16.0) * 0.5,
                max_w,
                TextRole::Body,
                body_dp,
                col,
            ),
        );
        return;
    }

    let n = acc.windows.len().clamp(1, 2);
    let gutter_dp = 8.0_f32;
    let slot_w_dp = (w_dp as f32 - pad_dp * 2.0 - gutter_dp * (n as f32 - 1.0)) / n as f32;
    let active_slot = lowest_headroom_index(&acc.windows);
    let (hero_dp, body_dp, meta_dp) = (
        TypeTier::HeroBar.font_dp(),
        TypeTier::Body.font_dp(),
        TypeTier::Meta.font_dp(),
    );
    let (label_y, pct_y, bar_y, show_compact_reset) = bar_slot_vertical_geom(slot_top, slot_h);

    for (i, wq) in acc.windows.iter().take(2).enumerate() {
        let sx_dp = pad_dp + i as f32 * (slot_w_dp + gutter_dp);
        let rem = display_remaining(wq.used_percent);
        let lvl = headroom_level(wq.used_percent, &wq.tone, &wq.risk, wq.threshold_percent);
        if i == active_slot {
            draw_l1_active_slot(
                view, sx_dp, slot_top, slot_w_dp, slot_h, lvl, pal, is_dark, s,
            );
        } else {
            draw_l1_module(view, sx_dp, slot_top, slot_w_dp, slot_h, pal, is_dark, s);
        }
        let lbl = display_window_label(&wq.label, compact);
        text_items.push((
            fit_dp(&lbl, slot_w_dp - 20.0, body_dp),
            sx_dp + 10.0,
            label_y,
            (slot_w_dp - 20.0).max(20.0),
            TextRole::Body,
            body_dp,
            sec_rgb,
        ));
        let pct_txt = format_pct_rounded(rem);
        let pct_w = estimate_text_width_dp(&pct_txt, hero_dp);
        text_items.push((
            pct_txt,
            sx_dp + 10.0,
            pct_y,
            (slot_w_dp - 20.0).max(24.0),
            TextRole::NumericBold,
            hero_dp,
            text_rgb,
        ));
        draw_progress_bar(
            view,
            (sx_dp + 10.0) * s,
            bar_y * s,
            (slot_w_dp - 20.0).max(20.0) * s,
            (CARD_BAR_HEIGHT as f32) * s,
            rem,
            wq.threshold_percent,
            lvl,
            pal,
        );
        let reset_meta = format_reset_after(&wq.reset_label);
        if !reset_meta.is_empty() {
            if slot_w_dp < 156.0 {
                if show_compact_reset {
                    text_items.push((
                        fit_dp(&reset_meta, slot_w_dp - 20.0, meta_dp),
                        sx_dp + 10.0,
                        pct_y + HERO_BAR_KPI_H_DP,
                        (slot_w_dp - 20.0).max(20.0),
                        TextRole::Body,
                        meta_dp,
                        muted_rgb,
                    ));
                }
            } else {
                let max_rw = (slot_w_dp - 26.0 - pct_w).max(36.0);
                let fit_reset = fit_dp(&reset_meta, max_rw, meta_dp);
                let (rx, rmw) = trailing_text_x(
                    renderer.dwrite.as_ref(),
                    &fit_reset,
                    TextRole::Body,
                    meta_dp,
                    max_rw,
                    20.0,
                    s,
                    sx_dp + slot_w_dp - 10.0,
                );
                text_items.push((
                    fit_reset,
                    rx,
                    pct_y + 6.0,
                    rmw,
                    TextRole::Body,
                    meta_dp,
                    muted_rgb,
                ));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::WindowQuotaView;

    #[test]
    fn bar_slot_and_headroom_and_labels_zero_overlap() {
        let windows = vec![
            WindowQuotaView {
                label: "5h".to_string(),
                used_percent: 25.0,
                tone: "ok".to_string(),
                risk: String::new(),
                threshold_percent: 10.0,
                reset_label: "3h".to_string(),
            },
            WindowQuotaView {
                label: "7d".to_string(),
                used_percent: 82.0,
                tone: "warning".to_string(),
                risk: String::new(),
                threshold_percent: 10.0,
                reset_label: "1d".to_string(),
            },
        ];
        assert_eq!(lowest_headroom_index(&windows), 1);
        assert_eq!(display_window_label("5h 窗口", true), "5h");
        assert_eq!(display_window_label("本周窗口", true), "周");
        assert_eq!(display_window_label("5h", false), "5h 窗口");
        assert_eq!(display_window_label("7d", false), "本周窗口");
        // 320x124 no agents -> slot_h = 64; 320x148 with agents -> slot_h = 66 (reset hidden for pace-tick clearance).
        for slot_h in [64.0_f32, 66.0_f32, 68.0_f32, 96.0_f32] {
            let (ly, py, by, show_r) = bar_slot_vertical_geom(52.0, slot_h);
            assert!(ly + 12.0 <= py && py + HERO_BAR_KPI_H_DP <= by);
            if show_r {
                assert!(by - (py + HERO_BAR_KPI_H_DP) >= 15.0);
            }
        }
        assert!(!bar_slot_vertical_geom(52.0, 64.0).3);
        assert!(!bar_slot_vertical_geom(52.0, 66.0).3);
        assert!(bar_slot_vertical_geom(52.0, 68.0).3);
    }
}
