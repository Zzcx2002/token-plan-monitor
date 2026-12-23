#![forbid(unsafe_code)]

//! Body rendering helpers for `DesktopCardSurface` (split to keep `card.rs <= 600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::{
    adaptive_ring_card_layout, display_remaining, headroom_level, stacked_card_min_height,
    SemanticPalette, CARD_BAR_HEIGHT,
};

use super::{hex_rgb, hex_rgba, SharedRenderer};
use crate::render::canvas::{draw_card, draw_progress_bar, draw_quota_ring};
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
    let footer_dp = if state.agents.is_empty() { 18.0 } else { 32.0 };
    let body_top_dp = 34.0;
    let body_h_dp = (h_dp - 34.0 - footer_dp).max(40.0) as f32;
    let pad_dp = 12.0;

    match state.card_tab_mode {
        CardTabMode::Plans => {
            if state.card_plan_mode == CardPlanMode::Stacked && state.accounts.len() > 1 {
                let min_h =
                    stacked_card_min_height(state.accounts.len(), 4, 34, 6, 34, 22, 16, 124);
                let eff_body_h = body_h_dp.max((min_h as f32 - 34.0 - footer_dp as f32).max(40.0));
                let count = state.accounts.len().min(4);
                let row_h_dp = ((eff_body_h - 6.0) / count as f32).clamp(26.0, 40.0);
                for (i, acc) in state.accounts.iter().take(4).enumerate() {
                    let ry_dp = body_top_dp + i as f32 * row_h_dp;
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
                    let used = acc.windows.first().map(|x| x.used_percent).unwrap_or(0.0);
                    let rem = display_remaining(used);
                    let lvl = headroom_level(used, &acc.tone, "", 10.0);
                    draw_progress_bar(
                        view,
                        (pad_dp + 100.0) * s,
                        (ry_dp + row_h_dp * 0.5 - 4.0) * s,
                        (w_dp as f32 - pad_dp * 2.0 - 148.0).max(40.0) * s,
                        (CARD_BAR_HEIGHT as f32) * s,
                        rem,
                        10.0,
                        lvl,
                        pal,
                    );
                    text_items.push((
                        acc.name.clone(),
                        pad_dp + 28.0,
                        ry_dp + 5.0,
                        72.0,
                        TextRole::BodyBold,
                        11.0,
                        text_rgb,
                    ));
                    text_items.push((
                        format!("{rem:.0}%"),
                        w_dp as f32 - pad_dp - 42.0,
                        ry_dp + 5.0,
                        38.0,
                        TextRole::NumericBold,
                        12.0,
                        text_rgb,
                    ));
                }
            } else if let Some(acc) = state.active_plan() {
                if state.card_style == CardStyle::Ring {
                    let layout = adaptive_ring_card_layout(
                        w_dp,
                        h_dp,
                        acc.windows.len().max(1),
                        true,
                        false,
                        false,
                    );
                    for (i, wq) in acc.windows.iter().take(2).enumerate() {
                        let cx_dp = layout.centers.get(i).copied().unwrap_or(w_dp * 0.5) as f32;
                        let cy_dp = body_top_dp + body_h_dp * 0.48;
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
                            wq.label.clone(),
                            cx_dp - 10.0,
                            cy_dp + diam_dp * 0.34,
                            30.0,
                            TextRole::Body,
                            10.5,
                            muted_rgb,
                        ));
                    }
                } else {
                    let n = acc.windows.len().clamp(1, 2);
                    let gutter_dp = 8.0;
                    let slot_w_dp =
                        (w_dp as f32 - pad_dp * 2.0 - gutter_dp * (n as f32 - 1.0)) / n as f32;
                    let active_slot = lowest_headroom_index(&acc.windows);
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
                            (body_top_dp + body_h_dp - 20.0) * s,
                            (slot_w_dp - 20.0).max(20.0) * s,
                            (CARD_BAR_HEIGHT as f32) * s,
                            rem,
                            wq.threshold_percent,
                            lvl,
                            pal,
                        );
                        text_items.push((
                            format!("{} · {}", acc.name, wq.label),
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
                        text_items.push((
                            wq.reset_label.clone(),
                            sx_dp + slot_w_dp - 58.0,
                            body_top_dp + 30.0,
                            52.0,
                            TextRole::Numeric,
                            10.5,
                            muted_rgb,
                        ));
                    }
                }
            }
        }
        CardTabMode::Metered => {
            let m = &state.metered;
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
            text_items.push((
                format!(
                    "今日 {}{}  ·  {:.1}k tok  ·  {:.1} tok/s",
                    m.currency_symbol,
                    m.today_cost,
                    m.today_tokens as f64 / 1000.0,
                    m.live_tok_s
                ),
                pad_dp + 10.0,
                body_top_dp + 6.0,
                w_dp as f32 - pad_dp * 2.0 - 20.0,
                TextRole::NumericBold,
                12.0,
                text_rgb,
            ));
            if state.card_metered_mode == CardMeteredMode::Stacked {
                let row_top_dp = body_top_dp + 32.0;
                for (i, ma) in m.accounts.iter().take(4).enumerate() {
                    let ry_dp = row_top_dp + i as f32 * 24.0;
                    if ry_dp + 20.0 > h_dp as f32 - footer_dp as f32 {
                        break;
                    }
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
                        ry_dp + 3.0,
                        90.0,
                        TextRole::Body,
                        11.0,
                        sec_rgb,
                    ));
                    text_items.push((
                        format!(
                            "{}{} · {:.1} tok/s",
                            m.currency_symbol, ma.today_cost, ma.live_tok_s
                        ),
                        w_dp as f32 - pad_dp - 120.0,
                        ry_dp + 3.0,
                        114.0,
                        TextRole::Numeric,
                        11.0,
                        text_rgb,
                    ));
                }
            }
        }
    }

    let fy_dp = h_dp as f32 - 22.0;
    let bg_color = hex_rgba(pal.surface, 255);
    if !state.agent_enabled || !state.agent_show_on_card {
        // Agent footer disabled by user preference.
    } else if let Some(first_agent) = state.agents.first() {
        let (kind, col) = match first_agent.phase {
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
            AgentPhase::Error => (PhaseIconKind::Error, hex_rgba(pal.status_error_dot, 255)),
            AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
        };
        draw_phase_icon(
            view,
            (pad_dp + 8.0) * s,
            (fy_dp + 8.0) * s,
            10.0 * s,
            kind,
            col,
            bg_color,
        );
        text_items.push((
            format!(
                "{} · {} 个会话",
                first_agent.title,
                state.agents.len() + state.agent_overflow
            ),
            pad_dp + 20.0,
            fy_dp + 1.0,
            w_dp as f32 - pad_dp * 2.0 - 80.0,
            TextRole::Body,
            11.0,
            muted_rgb,
        ));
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
