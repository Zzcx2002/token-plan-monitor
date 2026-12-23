#![forbid(unsafe_code)]

//! Body rendering helpers for `DesktopCardSurface` (split to keep `card.rs <= 600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::{
    adaptive_ring_card_layout, display_remaining, headroom_level, stacked_card_min_height,
    SemanticPalette, CARD_BAR_HEIGHT,
};

use super::card::CardHitAction;
use super::{format_cost, hex_rgb, hex_rgba, SharedRenderer};
use crate::render::canvas::{draw_card, draw_progress_bar, draw_quota_ring, fill_rounded_rect};
use crate::render::icons::{draw_phase_icon, PhaseIconKind};
use crate::state::{AgentPhase, CardMeteredMode, CardPlanMode, CardStyle, CardTabMode, ViewState};
use crate::win32_sys::dwrite::TextRole;

pub(super) type TextRow = (String, f32, f32, f32, TextRole, f32, (u8, u8, u8));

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
                    renderer.icons.draw_into(
                        view,
                        &acc.brand_id,
                        is_dark,
                        (pad_dp + 8.0) * s,
                        (ry_dp + 6.0) * s,
                        16.0 * s,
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
                    draw_progress_bar(
                        view,
                        (pad_dp + 96.0) * s,
                        (ry_dp + row_h_dp * 0.5 - 3.5) * s,
                        (w_dp as f32 - pad_dp * 2.0 - 186.0).max(36.0) * s,
                        (CARD_BAR_HEIGHT as f32) * s,
                        rem,
                        thresh,
                        lvl,
                        pal,
                    );
                    text_items.push((
                        acc.name.clone(),
                        pad_dp + 28.0,
                        ry_dp + 5.0,
                        66.0,
                        TextRole::BodyBold,
                        11.0,
                        text_rgb,
                    ));
                    let summary = if let Some(err) = acc.last_error.as_deref() {
                        format!("异常 · {}", err.chars().take(5).collect::<String>())
                    } else if let Some(w2) = acc.windows.get(1) {
                        format!(
                            "{rem:.0}% / {:.0}%{}",
                            display_remaining(w2.used_percent),
                            if acc.is_stale { " 旧" } else { "" }
                        )
                    } else if let Some(w1) = wq {
                        format!("{} {rem:.0}% · {}", w1.label, w1.reset_label)
                    } else {
                        format!("{rem:.0}%")
                    };
                    let sc = if acc.last_error.is_some() {
                        hex_rgb(pal.error)
                    } else if acc.is_stale {
                        hex_rgb(pal.warning)
                    } else {
                        text_rgb
                    };
                    text_items.push((
                        summary,
                        w_dp as f32 - pad_dp - 82.0,
                        ry_dp + 5.0,
                        78.0,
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
                    text_items.push((
                        acc.name.clone(),
                        pad_dp + 4.0,
                        body_top_dp + 2.0,
                        w_dp as f32 - pad_dp * 2.0 - 8.0,
                        TextRole::BodyBold,
                        10.5,
                        sec_rgb,
                    ));
                    let layout = adaptive_ring_card_layout(
                        w_dp,
                        h_dp,
                        acc.windows.len().max(1),
                        true,
                        false,
                        false,
                    );
                    if acc.windows.is_empty() {
                        let msg = acc
                            .last_error
                            .clone()
                            .unwrap_or_else(|| "暂无窗口配额数据".to_string());
                        text_items.push((
                            msg,
                            pad_dp + 4.0,
                            body_top_dp + body_h_dp * 0.42,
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
                    let total = acc.windows.len().clamp(1, 2);
                    for (i, wq) in acc.windows.iter().take(2).enumerate() {
                        let cx_dp = if total == 1 {
                            (w_dp * 0.5) as f32
                        } else {
                            layout.centers.get(i).copied().unwrap_or(w_dp * 0.5) as f32
                        };
                        let cy_dp = body_top_dp + body_h_dp * 0.46;
                        let diam_dp = layout.diameter as f32;
                        let rem = display_remaining(wq.used_percent);
                        let lvl = headroom_level(
                            wq.used_percent,
                            &wq.tone,
                            &wq.risk,
                            wq.threshold_percent,
                        );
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
                        let reset_txt = if wq.reset_label.is_empty() {
                            wq.label.clone()
                        } else {
                            format!("{} · {} 后重置", wq.label, wq.reset_label)
                        };
                        text_items.push((
                            format!("{rem:.0}%"),
                            cx_dp - 18.0,
                            cy_dp - 9.0,
                            40.0,
                            TextRole::NumericBold,
                            12.0,
                            text_rgb,
                        ));
                        text_items.push((
                            reset_txt,
                            cx_dp - 52.0,
                            cy_dp + diam_dp * 0.34,
                            104.0,
                            TextRole::Body,
                            9.5,
                            muted_rgb,
                        ));
                    }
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
                        draw_progress_bar(
                            view,
                            (sx_dp + 10.0) * s,
                            (body_top_dp + body_h_dp - 18.0) * s,
                            (slot_w_dp - 20.0).max(20.0) * s,
                            (CARD_BAR_HEIGHT as f32) * s,
                            rem,
                            wq.threshold_percent,
                            lvl,
                            pal,
                        );
                        let hdr = if acc.is_stale {
                            format!("{} · {} (旧)", acc.name, wq.label)
                        } else {
                            format!("{} · {}", acc.name, wq.label)
                        };
                        text_items.push((
                            hdr,
                            sx_dp + 10.0,
                            body_top_dp + 8.0,
                            slot_w_dp - 20.0,
                            TextRole::Body,
                            11.0,
                            sec_rgb,
                        ));
                        text_items.push((
                            format!("{rem:.0}%"),
                            sx_dp + 10.0,
                            body_top_dp + 26.0,
                            slot_w_dp - 20.0,
                            TextRole::NumericBold,
                            16.0,
                            text_rgb,
                        ));
                        let reset_meta = if wq.reset_label.is_empty() {
                            String::new()
                        } else {
                            format!("{} 后重置", wq.reset_label)
                        };
                        text_items.push((
                            reset_meta,
                            sx_dp + (slot_w_dp - 82.0).max(40.0),
                            body_top_dp + 30.0,
                            76.0,
                            TextRole::Numeric,
                            10.0,
                            muted_rgb,
                        ));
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
                        "今日 {cost_str}  ·  {:.1}k tok  ·  {:.1} tok/s",
                        m.today_tokens as f64 / 1000.0,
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
                    let row_top_dp = body_top_dp + 32.0;
                    for (i, ma) in m.accounts.iter().take(4).enumerate() {
                        let ry_dp = row_top_dp + i as f32 * 22.0;
                        if ry_dp + 18.0 > h_dp as f32 - footer_dp as f32 {
                            break;
                        }
                        row_hits.push((
                            ry_dp as f64,
                            (ry_dp + 21.0) as f64,
                            CardHitAction::MeteredRow(i),
                        ));
                        renderer.icons.draw_into(
                            view,
                            &ma.brand_id,
                            is_dark,
                            (pad_dp + 6.0) * s,
                            (ry_dp + 3.0) * s,
                            14.0 * s,
                        );
                        text_items.push((
                            ma.name.clone(),
                            pad_dp + 24.0,
                            ry_dp + 2.0,
                            90.0,
                            TextRole::Body,
                            10.5,
                            sec_rgb,
                        ));
                        let c_str = format_cost(&m.currency_symbol, ma.today_cost, ma.is_estimated);
                        text_items.push((
                            format!("{c_str} · {:.1} tok/s", ma.live_tok_s),
                            w_dp as f32 - pad_dp - 122.0,
                            ry_dp + 2.0,
                            116.0,
                            TextRole::Numeric,
                            10.5,
                            if ma.balance_alert {
                                hex_rgb(pal.warning)
                            } else {
                                text_rgb
                            },
                        ));
                    }
                }
            }
        }
    }

    if show_agents {
        let fy_dp = h_dp as f32 - 24.0;
        let max_chips = ((w_dp as f32 - pad_dp * 2.0) / 56.0)
            .floor()
            .clamp(2.0, 6.0) as usize;
        let chip_count = state.agents.len().min(max_chips);
        let gap = 5.0;
        let chip_w = ((w_dp as f32 - pad_dp * 2.0) - gap * (chip_count.saturating_sub(1) as f32))
            / chip_count.max(1) as f32;
        for (i, ag) in state.agents.iter().take(chip_count).enumerate() {
            let cx = pad_dp + i as f32 * (chip_w + gap);
            fill_rounded_rect(
                view,
                cx * s,
                fy_dp * s,
                chip_w * s,
                18.0 * s,
                5.0 * s,
                hex_rgba(pal.hud_slot, 255),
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
                AgentPhase::Completed => {
                    (PhaseIconKind::Completed, hex_rgba(pal.status_ok_dot, 255))
                }
                AgentPhase::Error => (PhaseIconKind::Error, hex_rgba(pal.status_error_dot, 255)),
                AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
            };
            draw_phase_icon(
                view,
                (cx + 8.0) * s,
                (fy_dp + 9.0) * s,
                8.0 * s,
                kind,
                col,
                hex_rgba(pal.hud_slot, 255),
            );
            text_items.push((
                ag.title.clone(),
                cx + 15.0,
                fy_dp + 2.0,
                (chip_w - 18.0).max(16.0),
                TextRole::Body,
                9.5,
                muted_rgb,
            ));
        }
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
