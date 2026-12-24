#![forbid(unsafe_code)]

//! Body rendering helpers for `DesktopCardSurface` (split to keep `card.rs <= 600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::{
    display_remaining, headroom_level, stacked_card_min_height, SemanticPalette, CARD_BAR_HEIGHT,
};

use super::card::CardHitAction;
use super::card_chrome::draw_ring_card_body;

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
use super::{format_cost, hex_rgb, hex_rgba, trailing_text_x, SharedRenderer, TextRow};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp, format_tokens_compact};
use crate::render::canvas::{draw_card, draw_progress_bar};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::state::{CardMeteredMode, CardPlanMode, CardStyle, CardTabMode, ViewState};
use crate::win32_sys::dwrite::TextRole;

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
        let rem = display_remaining(w.used_percent);
        let key = (tone_rank, rem);
        if key < best_key {
            best_key = key;
            best_idx = i;
        }
    }
    best_idx
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_card_body(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    row_hits: &mut Vec<(f64, f64, CardHitAction)>,
    state: &ViewState,
    renderer: &SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    w_dp: f64,
    h_dp: f64,
    s: f32,
) {
    let text_rgb = hex_rgb(pal.text);
    let muted_rgb = hex_rgb(pal.muted);
    let sec_rgb = hex_rgb(pal.text_secondary);
    let show_agents = state.agent_enabled && state.agent_show_on_card && !state.agents.is_empty();
    let footer_dp = if show_agents { 30.0 } else { 8.0 };
    let body_top_dp = 34.0;
    let body_h_dp = (h_dp - 34.0 - footer_dp).max(40.0) as f32;
    let pad_dp = 12.0;

    match state.card_tab_mode {
        CardTabMode::Plans => {
            if state.accounts.is_empty() {
                let msg = if state.is_refreshing {
                    "正在拉取套餐配额…"
                } else {
                    "暂未配置套餐账号，点击绿点刷新或打开设置添加"
                };
                text_items.push((
                    msg.to_string(),
                    pad_dp,
                    body_top_dp + body_h_dp * 0.35,
                    w_dp as f32 - pad_dp * 2.0,
                    TextRole::Body,
                    11.0,
                    muted_rgb,
                ));
            } else if state.card_plan_mode == CardPlanMode::Stacked && state.accounts.len() > 1 {
                let overflow = state.accounts.len().saturating_sub(4);
                let min_h =
                    stacked_card_min_height(state.accounts.len(), 4, 34, 6, 34, 22, 16, 124);
                let eff_body_h = body_h_dp.max((min_h as f32 - 34.0 - footer_dp as f32).max(40.0));
                let extra_h = if overflow > 0 { 16.0 } else { 0.0 };
                let count = state.accounts.len().min(4);
                let row_h_dp = ((eff_body_h - 6.0 - extra_h) / count as f32).clamp(26.0, 40.0);
                for (i, acc) in state.accounts.iter().take(4).enumerate() {
                    let ry_dp = body_top_dp + i as f32 * row_h_dp;
                    row_hits.push((
                        ry_dp as f64,
                        (ry_dp + row_h_dp - 2.0) as f64,
                        CardHitAction::PlanRow(i),
                    ));
                    draw_card(
                        view,
                        pad_dp * s,
                        ry_dp * s,
                        (w_dp as f32 - pad_dp * 2.0) * s,
                        (row_h_dp - 4.0) * s,
                        10.0 * s,
                        hex_rgba(pal.hud_slot, 255),
                        hex_rgba(pal.border_subtle, 255),
                    );
                    draw_resolved_icon_dp(
                        view,
                        renderer.icons,
                        IconRef::resolve(&acc.brand_id),
                        pad_dp + 8.0,
                        ry_dp + 6.0,
                        16.0,
                        s,
                        is_dark,
                    );
                    let wq = acc.windows.first();
                    let used = wq.map(|x| x.used_percent).unwrap_or(0.0);
                    let thresh = wq.map(|x| x.threshold_percent).unwrap_or(10.0);
                    let rem = display_remaining(used);
                    let lvl = headroom_level(
                        used,
                        &acc.tone,
                        wq.map(|x| x.risk.as_str()).unwrap_or(""),
                        thresh,
                    );
                    let name_w = (w_dp as f32 * 0.26).clamp(88.0, 108.0);
                    let summary = if let Some(err) = acc.last_error.as_deref() {
                        format!("异常 · {}", err.chars().take(5).collect::<String>())
                    } else if let Some(w2) = acc.windows.get(1) {
                        let w1_lbl = wq.map(|x| short_window_label(&x.label)).unwrap_or_default();
                        let w2_lbl = short_window_label(&w2.label);
                        format!(
                            "{w1_lbl} {rem:.0}% · {w2_lbl} {:.0}%{}",
                            display_remaining(w2.used_percent),
                            if acc.is_stale { " (旧)" } else { "" }
                        )
                    } else if let Some(w1) = wq {
                        let clean_r = normalize_reset_label(&w1.reset_label);
                        if clean_r.is_empty() {
                            format!("{rem:.0}%{}", if acc.is_stale { " (旧)" } else { "" })
                        } else {
                            format!(
                                "{} {rem:.0}% · {clean_r}{}",
                                short_window_label(&w1.label),
                                if acc.is_stale { " (旧)" } else { "" }
                            )
                        }
                    } else {
                        format!("{rem:.0}%{}", if acc.is_stale { " (旧)" } else { "" })
                    };
                    let sum_w =
                        (estimate_text_width_dp(&summary, 10.5) * 1.06 + 10.0).clamp(48.0, 152.0);
                    let bar_x = pad_dp + 28.0 + name_w + 6.0;
                    let bar_w = (w_dp as f32 - pad_dp - sum_w - 8.0 - bar_x).max(28.0);
                    draw_progress_bar(
                        view,
                        bar_x * s,
                        (ry_dp + row_h_dp * 0.5 - 3.5) * s,
                        bar_w * s,
                        (CARD_BAR_HEIGHT as f32) * s,
                        rem,
                        thresh,
                        lvl,
                        pal,
                    );
                    text_items.push((
                        fit_dp(&acc.name, name_w, 11.0),
                        pad_dp + 28.0,
                        ry_dp + (row_h_dp - 19.0) * 0.5,
                        name_w,
                        TextRole::BodyBold,
                        11.0,
                        text_rgb,
                    ));
                    let sc = if acc.last_error.is_some() {
                        hex_rgb(pal.error)
                    } else if acc.is_stale {
                        hex_rgb(pal.warning)
                    } else {
                        text_rgb
                    };
                    let sum_fit = fit_dp(&summary, sum_w, 10.5);
                    let (sx, sw) = trailing_text_x(
                        renderer.dwrite.as_ref(),
                        &sum_fit,
                        TextRole::NumericBold,
                        10.5,
                        sum_w,
                        26.0,
                        s,
                        w_dp as f32 - pad_dp - 4.0,
                    );
                    text_items.push((
                        sum_fit,
                        sx,
                        ry_dp + (row_h_dp - 18.0) * 0.5,
                        sw,
                        TextRole::NumericBold,
                        10.5,
                        sc,
                    ));
                }
                if overflow > 0 {
                    text_items.push((
                        format!("+{overflow} 个套餐账号"),
                        pad_dp + 4.0,
                        body_top_dp + count as f32 * row_h_dp,
                        w_dp as f32 - pad_dp * 2.0,
                        TextRole::Body,
                        10.0,
                        muted_rgb,
                    ));
                }
            } else if let Some(acc) = state.active_plan() {
                if state.card_style == CardStyle::Ring {
                    draw_ring_card_body(
                        view,
                        text_items,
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
                    let n = acc.windows.len().clamp(1, 2);
                    let gutter_dp = 8.0;
                    let slot_w_dp =
                        (w_dp as f32 - pad_dp * 2.0 - gutter_dp * (n as f32 - 1.0)) / n as f32;
                    let active_slot = lowest_headroom_index(&acc.windows);
                    row_hits.push((
                        body_top_dp as f64,
                        (body_top_dp + body_h_dp) as f64,
                        CardHitAction::PlanRow(state.active_plan_index),
                    ));
                    if acc.windows.is_empty() {
                        let msg = acc
                            .last_error
                            .clone()
                            .unwrap_or_else(|| "暂无窗口配额数据".to_string());
                        text_items.push((
                            format!("{} · {msg}", acc.name),
                            pad_dp + 4.0,
                            body_top_dp + body_h_dp * 0.35,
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
                    for (i, wq) in acc.windows.iter().take(2).enumerate() {
                        let sx_dp = pad_dp + i as f32 * (slot_w_dp + gutter_dp);
                        let bg = if i == active_slot {
                            pal.hud_slot_active
                        } else {
                            pal.hud_slot
                        };
                        draw_card(
                            view,
                            sx_dp * s,
                            body_top_dp * s,
                            slot_w_dp * s,
                            body_h_dp * s,
                            12.0 * s,
                            hex_rgba(bg, 255),
                            hex_rgba(pal.border_subtle, 255),
                        );
                        let rem = display_remaining(wq.used_percent);
                        let lvl = headroom_level(
                            wq.used_percent,
                            &wq.tone,
                            &wq.risk,
                            wq.threshold_percent,
                        );
                        let tall_slot = body_h_dp > 86.0;
                        let pct_y = if tall_slot {
                            body_top_dp + body_h_dp * 0.38
                        } else {
                            body_top_dp + 26.0
                        };
                        let bar_y = if tall_slot {
                            body_top_dp + body_h_dp - 22.0
                        } else {
                            body_top_dp + body_h_dp - 18.0
                        };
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
                        draw_resolved_icon_dp(
                            view,
                            renderer.icons,
                            IconRef::resolve(&acc.brand_id),
                            sx_dp + 10.0,
                            body_top_dp + 7.5,
                            14.0,
                            s,
                            is_dark,
                        );
                        let hdr = if acc.is_stale {
                            format!("{} · {} (旧)", acc.name, wq.label)
                        } else {
                            format!("{} · {}", acc.name, wq.label)
                        };
                        text_items.push((
                            fit_dp(&hdr, slot_w_dp - 38.0, 11.0),
                            sx_dp + 28.0,
                            body_top_dp + 8.0,
                            (slot_w_dp - 38.0).max(24.0),
                            TextRole::Body,
                            11.0,
                            sec_rgb,
                        ));
                        let pct_txt = format!("{rem:.0}%");
                        let pct_w = estimate_text_width_dp(&pct_txt, 16.0);
                        text_items.push((
                            pct_txt,
                            sx_dp + 10.0,
                            pct_y,
                            (slot_w_dp - 20.0).max(24.0),
                            TextRole::NumericBold,
                            16.0,
                            text_rgb,
                        ));
                        let reset_meta = format_reset_after(&wq.reset_label);
                        if !reset_meta.is_empty() {
                            if slot_w_dp < 156.0 {
                                text_items.push((
                                    fit_dp(&reset_meta, slot_w_dp - 20.0, 9.5),
                                    sx_dp + 10.0,
                                    (pct_y + 20.0).min(bar_y - 14.0),
                                    slot_w_dp - 20.0,
                                    TextRole::Numeric,
                                    9.5,
                                    muted_rgb,
                                ));
                            } else {
                                let max_rw = (slot_w_dp - 26.0 - pct_w).max(40.0);
                                let fit_reset = fit_dp(&reset_meta, max_rw, 10.0);
                                let (rx, rmw) = trailing_text_x(
                                    renderer.dwrite.as_ref(),
                                    &fit_reset,
                                    TextRole::Numeric,
                                    10.0,
                                    max_rw,
                                    20.0,
                                    s,
                                    sx_dp + slot_w_dp - 10.0,
                                );
                                text_items.push((
                                    fit_reset,
                                    rx,
                                    pct_y + 4.0,
                                    rmw,
                                    TextRole::Numeric,
                                    10.0,
                                    muted_rgb,
                                ));
                            }
                        }
                    }
                }
            }
        }
        CardTabMode::Metered => {
            let m = &state.metered;
            if !m.enabled {
                text_items.push((
                    "按量计费未启用，可在设置 / 按量中开启".to_string(),
                    pad_dp,
                    body_top_dp + body_h_dp * 0.35,
                    w_dp as f32 - pad_dp * 2.0,
                    TextRole::Body,
                    11.0,
                    muted_rgb,
                ));
            } else {
                draw_card(
                    view,
                    pad_dp * s,
                    body_top_dp * s,
                    (w_dp as f32 - pad_dp * 2.0) * s,
                    26.0 * s,
                    8.0 * s,
                    hex_rgba(pal.hud_slot, 255),
                    hex_rgba(pal.border_subtle, 255),
                );
                let cost_str = format_cost(&m.currency_symbol, m.today_cost, m.is_estimated);
                text_items.push((
                    format!(
                        "今日 {cost_str}  ·  {} Token  ·  {:.1} tok/s",
                        format_tokens_compact(m.today_tokens),
                        m.live_tok_s
                    ),
                    pad_dp + 10.0,
                    body_top_dp + 6.0,
                    w_dp as f32 - pad_dp * 2.0 - 20.0,
                    TextRole::NumericBold,
                    11.5,
                    text_rgb,
                ));
                if state.card_metered_mode == CardMeteredMode::Stacked {
                    let row_top_base = body_top_dp + 32.0;
                    let avail_h = (h_dp as f32 - footer_dp as f32 - row_top_base).max(0.0);
                    let fit_rows = (avail_h / 24.0).floor().clamp(0.0, 4.0) as usize;
                    let reserve_overflow = m.accounts.len() > fit_rows && fit_rows > 1;
                    let shown_n = if reserve_overflow {
                        fit_rows - 1
                    } else {
                        m.accounts.len().min(fit_rows)
                    };
                    let hidden = m.accounts.len().saturating_sub(shown_n);
                    let step_h = if shown_n > 0 && hidden == 0 {
                        (avail_h / shown_n as f32).clamp(24.0, 26.0)
                    } else {
                        24.0
                    };
                    let row_top_dp = row_top_base;
                    for (i, ma) in m.accounts.iter().take(shown_n).enumerate() {
                        let ry_dp = row_top_dp + i as f32 * step_h;
                        row_hits.push((
                            ry_dp as f64,
                            (ry_dp + step_h - 1.0) as f64,
                            CardHitAction::MeteredRow(i),
                        ));
                        draw_resolved_icon_dp(
                            view,
                            renderer.icons,
                            IconRef::resolve(&ma.brand_id),
                            pad_dp + 6.0,
                            ry_dp + (step_h - 14.0) * 0.5,
                            14.0,
                            s,
                            is_dark,
                        );
                        let c_str = format_cost(&m.currency_symbol, ma.today_cost, ma.is_estimated);
                        let detail = format!("{c_str} · {:.1} tok/s", ma.live_tok_s);
                        let dw = (estimate_text_width_dp(&detail, 10.5) + 6.0).clamp(48.0, 148.0);
                        let name_x = pad_dp + 24.0;
                        let name_w = (w_dp as f32 - pad_dp - dw - 12.0 - name_x).max(60.0);
                        let ty_dp = ry_dp + (step_h - 15.0) * 0.5;
                        text_items.push((
                            fit_dp(&ma.name, name_w, 10.5),
                            name_x,
                            ty_dp,
                            name_w,
                            TextRole::Body,
                            10.5,
                            sec_rgb,
                        ));
                        let det_fit = fit_dp(&detail, dw, 10.5);
                        let (dx, dmw) = trailing_text_x(
                            renderer.dwrite.as_ref(),
                            &det_fit,
                            TextRole::Numeric,
                            10.5,
                            dw,
                            26.0,
                            s,
                            w_dp as f32 - pad_dp - 4.0,
                        );
                        text_items.push((
                            det_fit,
                            dx,
                            ty_dp,
                            dmw,
                            TextRole::Numeric,
                            10.5,
                            if ma.balance_alert {
                                hex_rgb(pal.warning)
                            } else {
                                text_rgb
                            },
                        ));
                    }
                    if hidden > 0 {
                        text_items.push((
                            format!("+{hidden} 个按量账号"),
                            pad_dp + 4.0,
                            row_top_dp + shown_n as f32 * step_h + 1.0,
                            w_dp as f32 - pad_dp * 2.0,
                            TextRole::Body,
                            10.0,
                            muted_rgb,
                        ));
                    }
                }
            }
        }
    }

    if show_agents {
        super::card_chrome::draw_agent_chips_footer(
            view, text_items, state, pal, w_dp, h_dp, pad_dp, s,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::WindowQuotaView;

    #[test]
    fn lowest_headroom_index_selects_most_constrained_slot() {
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
    }
}
