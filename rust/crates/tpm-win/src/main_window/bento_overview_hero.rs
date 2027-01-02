#![forbid(unsafe_code)]

//! Wave R12A Dashboard v2 left Hero card (`配额健康脉冲`):
//! - Fixes `alert_color` decoupling and pulse-card minimum-window color mismatch (`54%` vs `72%`).
//! - `74dp` chord-gradient radial gauge ring (zero radial gradient).
//! - Health summary pill + 3-node nearest-reset countdown timeline (replacing duplicate bars).

use rust_decimal::prelude::ToPrimitive;
use tiny_skia::{LineCap, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::{headroom_level, parse_hex_rgb, SemanticPalette};

use crate::main_window::bento_overview::{bento_grid_cols, draw_bento_card, BENTO_GAP_DP};
pub(crate) use crate::main_window::bento_overview_hero_right::{
    render_bento_hero_right, reset_countdown_secs, resolve_today_cost, shortest_reset_label,
};
use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, push_text, push_text_centered, HitAction, HitRegion,
    TextBufItem,
};
use crate::render::canvas::{fill_circle, fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::gradients::draw_chord_ring_grad;
use crate::render::palette_presets::{resolve_quota_window_color, resolve_tier_badge_colors};
use crate::state::{AgentPhase, PlanAccountView, ViewState, WindowQuotaView};
use crate::state_dashboard::PaletteId;
use crate::win32_sys::dwrite::TextRole;

pub(crate) const HERO_CARD_H_DP: f32 = 176.0;

/// Threshold-aligned theme-adapted alert color (`< 15%` red, `< 30%` amber, healthy = `accent_link`).
pub(crate) fn alert_color(rem: Option<f64>, tone: &str, palette: &SemanticPalette) -> &'static str {
    if rem.is_none() {
        palette.muted
    } else if tone.eq_ignore_ascii_case("error") || rem.is_some_and(|r| r < 15.0) {
        palette.error
    } else if tone.eq_ignore_ascii_case("warning") || rem.is_some_and(|r| r < 30.0) {
        palette.warning
    } else {
        palette.accent_link
    }
}

/// Return `(window_idx, window, remaining_pct)` for the account's lowest remaining window.
pub(crate) fn lowest_window_for_account(
    acc: &PlanAccountView,
) -> Option<(usize, &WindowQuotaView, f64)> {
    let mut best: Option<(usize, &WindowQuotaView, f64)> = None;
    for (i, w) in acc.windows.iter().enumerate() {
        let rem = (100.0 - w.used_percent).clamp(0.0, 100.0);
        if best.as_ref().is_none_or(|(_, _, br)| rem < *br) {
            best = Some((i, w, rem));
        }
    }
    best
}

/// Resolve the pulse-card tone hex from the account's MINIMUM remaining window (NOT `windows.first()`).
pub(crate) fn pulse_account_tone_hex(
    is_dark: bool,
    pid: PaletteId,
    acc: &PlanAccountView,
    palette: &SemanticPalette,
) -> &'static str {
    match lowest_window_for_account(acc) {
        Some((idx, w, rem)) => {
            resolve_quota_window_color(is_dark, pid, &w.label, idx, rem, &w.tone, &w.risk, palette)
        }
        None => palette.muted,
    }
}

pub(crate) struct HeroVals {
    pub lowest_rem: Option<f64>,
    pub lowest_title: String,
    pub lowest_bar_hex: &'static str,
    pub reset_label: String,
    pub alert_hex: &'static str,
    pub today_cost: rust_decimal::Decimal,
    pub budget: Option<rust_decimal::Decimal>,
    pub budget_pct: Option<f32>,
    pub active_a: u16,
    pub approval_a: u16,
    pub active_s: u16,
    pub total_a: u16,
}

fn resolve_hero_vals(
    state: &ViewState,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
) -> HeroVals {
    let dash = state.m3.as_ref().map(|m| &m.dashboard);
    let hero = dash.map(|d| &d.hero);
    let mut lowest: Option<(f64, String, &'static str, &str)> = None;
    for acc in &state.accounts {
        if let Some((idx, w, rem)) = lowest_window_for_account(acc) {
            let bhex = resolve_quota_window_color(
                is_dark, pid, &w.label, idx, rem, &w.tone, &w.risk, palette,
            );
            if lowest.as_ref().is_none_or(|(cur, _, _, _)| rem < *cur) {
                lowest = Some((
                    rem,
                    format!("{} · {}", acc.name, w.label),
                    bhex,
                    w.tone.as_str(),
                ));
            }
        }
    }
    let (lowest_rem, lowest_title, lowest_bar_hex, lowest_tone) = match lowest {
        Some((rem, title, bhex, wt)) => (Some(rem), title, bhex, wt),
        None if state.accounts.is_empty()
            && hero.and_then(|h| h.lowest_remaining_pct).is_none() =>
        {
            (None, "暂无套餐配额".to_string(), palette.trough, "")
        }
        None => {
            let title = hero
                .filter(|h| !h.lowest_account_name.is_empty())
                .map(|h| format!("{} · {}", h.lowest_account_name, h.lowest_window_label))
                .unwrap_or_else(|| "未配置套餐".to_string());
            let rem = hero.and_then(|h| h.lowest_remaining_pct);
            let tone = hero.map(|h| h.lowest_tone.as_str()).unwrap_or("");
            let bhex = resolve_quota_window_color(
                is_dark,
                pid,
                "",
                0,
                rem.unwrap_or(100.0),
                tone,
                "",
                palette,
            );
            (rem, title, bhex, tone)
        }
    };
    let mut active_a = hero.map(|h| h.active_agent_count).unwrap_or(0);
    let mut active_s = hero.map(|h| h.active_subagent_count).unwrap_or(0);
    let mut total_a = hero.map(|h| h.total_agent_count).unwrap_or(0);
    let mut approval_a = 0u16;
    if let Some(m3) = state.m3.as_ref() {
        for g in m3.agent_groups.iter().filter(|g| !g.is_orphan) {
            if g.parent.phase == AgentPhase::WaitingApproval {
                approval_a = approval_a.saturating_add(1);
            }
            for s in &g.subagents {
                if s.phase == AgentPhase::WaitingApproval {
                    approval_a = approval_a.saturating_add(1);
                }
            }
        }
        if total_a == 0 {
            if !m3.agent_groups.is_empty() {
                let (mut pa, mut sa, mut tot) = (0u16, 0u16, 0u16);
                for g in m3.agent_groups.iter().filter(|g| !g.is_orphan) {
                    tot = tot.saturating_add(1);
                    if g.parent.phase.is_pulsing() {
                        pa = pa.saturating_add(1);
                    }
                    for s in &g.subagents {
                        tot = tot.saturating_add(1);
                        if s.phase.is_pulsing() {
                            sa = sa.saturating_add(1);
                        }
                    }
                }
                active_a = pa;
                active_s = sa;
                total_a = tot;
            } else if !state.agents.is_empty() {
                for a in &state.agents {
                    total_a = total_a.saturating_add(1);
                    if a.phase == AgentPhase::WaitingApproval {
                        approval_a = approval_a.saturating_add(1);
                    }
                    if a.phase.is_pulsing() {
                        if a.is_subagent {
                            active_s = active_s.saturating_add(1);
                        } else {
                            active_a = active_a.saturating_add(1);
                        }
                    }
                }
            }
        }
    }
    let today_cost = resolve_today_cost(state);
    let budget = hero.and_then(|h| h.effective_daily_budget);
    let budget_pct = hero
        .and_then(|h| h.daily_budget_pct)
        .filter(|p| p.is_finite())
        .or_else(|| {
            budget.and_then(|b| {
                let bf = b.to_f64()?;
                let cf = today_cost.to_f64()?;
                (bf > 0.0 && cf.is_finite()).then_some((cf / bf * 100.0) as f32)
            })
        })
        .filter(|p: &f32| p.is_finite());
    HeroVals {
        lowest_rem,
        lowest_title,
        lowest_bar_hex,
        reset_label: shortest_reset_label(state),
        alert_hex: alert_color(lowest_rem, lowest_tone, palette),
        today_cost,
        budget,
        budget_pct,
        active_a,
        approval_a,
        active_s,
        total_a,
    }
}

#[allow(clippy::too_many_arguments)]
fn draw_radial_gauge(
    pm: &mut PixmapMut<'_>,
    cx_dp: f32,
    cy_dp: f32,
    diam_dp: f32,
    rem_opt: Option<f64>,
    bar_hex: &str,
    scale: f32,
    palette: &SemanticPalette,
) {
    let sw = 7.0_f32 * scale;
    let r = ((diam_dp * scale - sw) * 0.5).max(8.0);
    let (cx, cy) = (cx_dp * scale, cy_dp * scale);
    if let Some(bg) = PathBuilder::from_circle(cx, cy, r) {
        let mut p = Paint {
            anti_alias: true,
            ..Paint::default()
        };
        p.set_color(hex_color(palette.trough, 255));
        let st = Stroke {
            width: sw,
            line_cap: LineCap::Butt,
            ..Stroke::default()
        };
        pm.stroke_path(&bg, &p, &st, Transform::identity(), None);
    }
    if let Some(rem) = rem_opt {
        let pct = rem.clamp(0.0, 100.0) as f32;
        if pct > 0.2 {
            let rgb = parse_hex_rgb(bar_hex).unwrap_or((0, 96, 209));
            let srgb = tpm_core::presentation::mix_rgb(rgb, (0, 0, 0), 0.12);
            draw_chord_ring_grad(pm, [cx, cy, r, -90.0, pct * 3.6, sw], [srgb, rgb]);
        }
        let (sy, sx) = ((-90.0 + 30.0 * 3.6_f32) * std::f32::consts::PI / 180.0).sin_cos();
        let mut pb = PathBuilder::new();
        pb.move_to(cx + (r - sw * 0.55) * sx, cy + (r - sw * 0.55) * sy);
        pb.line_to(cx + (r + sw * 0.55) * sx, cy + (r + sw * 0.55) * sy);
        if let Some(tick) = pb.finish() {
            let mut p = Paint {
                anti_alias: true,
                ..Paint::default()
            };
            p.set_color(hex_color(palette.headroom_threshold, 255));
            let st = Stroke {
                width: 1.5,
                line_cap: LineCap::Round,
                ..Stroke::default()
            };
            pm.stroke_path(&tick, &p, &st, Transform::identity(), None);
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_bento_hero(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    is_dark: bool,
    pid: PaletteId,
    x: f32,
    y: f32,
    cw: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let hv = resolve_hero_vals(state, is_dark, pid, palette);
    let cols = bento_grid_cols(cw);
    let col_w = if cols == 2 {
        (cw - BENTO_GAP_DP) * 0.5
    } else {
        cw
    };
    let (lx, rx, ly, ry) = if cols == 2 {
        (x, x + col_w + BENTO_GAP_DP, y, y)
    } else {
        (x, x, y, y + HERO_CARD_H_DP + 10.0)
    };

    draw_bento_card(
        pm,
        lx,
        ly,
        col_w,
        HERO_CARD_H_DP,
        scale,
        is_dark,
        pid,
        false,
        palette,
    );
    push_text(
        texts,
        "配额健康脉冲",
        lx + 14.0,
        ly + 11.0,
        col_w - 28.0,
        19.0,
        TextRole::TitleSemiBold,
        14.0,
        palette.text,
    );

    // 74dp radial gauge ring (chord segments, zero radial gradient).
    let diam = 74.0_f32;
    let gcx = lx + 14.0 + diam * 0.5;
    let gcy = ly + 70.0;
    draw_radial_gauge(
        pm,
        gcx,
        gcy,
        diam,
        hv.lowest_rem,
        hv.lowest_bar_hex,
        scale,
        palette,
    );
    let rem_str = hv
        .lowest_rem
        .map(|r| format!("{r:.0}%"))
        .unwrap_or_else(|| "—".to_string());
    push_text_centered(
        texts,
        &rem_str,
        lx + 14.0,
        gcy - 17.0,
        diam,
        24.0,
        TextRole::MetricKpi,
        22.0,
        hv.alert_hex,
    );
    push_text_centered(
        texts,
        "最低余量",
        lx + 14.0,
        gcy + 10.0,
        diam,
        14.0,
        TextRole::BodyMedium,
        10.0,
        palette.muted,
    );

    // Health summary pill + lowest title + nearest reset countdown.
    let (mut ok_c, mut steady_c, mut warn_c) = (0usize, 0usize, 0usize);
    for acc in &state.accounts {
        if let Some((_, w, rem)) = lowest_window_for_account(acc) {
            match headroom_level(w.used_percent, &w.tone, &w.risk, w.threshold_percent) {
                tpm_core::presentation::HeadroomLevel::Abundant if rem >= 60.0 => ok_c += 1,
                tpm_core::presentation::HeadroomLevel::Steady if rem >= 30.0 => steady_c += 1,
                _ => warn_c += 1,
            }
        }
    }
    let rx_info = lx + 102.0;
    let side_w = (col_w - 116.0).max(40.0);
    let summary_lbl = if state.accounts.is_empty() {
        "暂无已配置套餐".to_string()
    } else {
        format!(
            "{} 套餐 · {ok_c} 充沛 · {steady_c} 关注 · {warn_c} 预警",
            state.accounts.len()
        )
    };
    let pill_w = (estimate_text_width_dp(&summary_lbl, 11.0) + 14.0).min(side_w);
    let (pbg, pfg, pbdr) = resolve_tier_badge_colors(is_dark, pid);
    fill_rounded_rect(
        pm,
        rx_info * scale,
        (ly + 36.0) * scale,
        pill_w * scale,
        20.0 * scale,
        10.0 * scale,
        hex_color(pbg, 255),
    );
    if let Some(bh) = pbdr {
        stroke_rounded_rect(
            pm,
            rx_info * scale,
            (ly + 36.0) * scale,
            pill_w * scale,
            20.0 * scale,
            10.0 * scale,
            1.0,
            hex_color(bh, 255),
        );
    }
    push_text_centered(
        texts,
        fit_dp(&summary_lbl, (pill_w - 8.0).max(20.0), 11.0),
        rx_info + 4.0,
        ly + 38.0,
        (pill_w - 8.0).max(20.0),
        16.0,
        TextRole::BodyMedium,
        11.0,
        pfg,
    );

    push_text(
        texts,
        fit_dp(&hv.lowest_title, side_w, 12.0),
        rx_info,
        ly + 63.0,
        side_w,
        17.0,
        TextRole::BodyMedium,
        12.0,
        palette.text_secondary,
    );
    let reset_txt = if hv.reset_label.is_empty() {
        if hv.lowest_rem.is_some() {
            "最近重置 · 暂无倒计时".to_string()
        } else {
            "最近重置 · —".to_string()
        }
    } else {
        fit_dp(&format!("最近重置 · {}", hv.reset_label), side_w, 11.0)
    };
    push_text(
        texts,
        reset_txt,
        rx_info,
        ly + 82.0,
        side_w,
        16.0,
        TextRole::BodyMedium,
        11.0,
        palette.muted,
    );

    // 3-node nearest-reset countdown timeline (hidden when no accounts exist, `HIG-44`).
    if !state.accounts.is_empty() {
        let (tl_y, tl_x0, tl_w) = (ly + 126.0, lx + 12.0, (col_w - 24.0).max(60.0));
        fill_rounded_rect(
            pm,
            tl_x0 * scale,
            tl_y * scale,
            tl_w * scale,
            2.0 * scale,
            scale,
            hex_color(palette.seam, 255),
        );
        let mut nodes: Vec<(i64, usize, f64, &'static str, String)> = state
            .accounts
            .iter()
            .enumerate()
            .filter_map(|(idx, acc)| {
                let (_, w, rem) = lowest_window_for_account(acc)?;
                let secs = reset_countdown_secs(&w.reset_label).unwrap_or(i64::MAX);
                let tone_hex = pulse_account_tone_hex(is_dark, pid, acc, palette);
                let rst = w.reset_label.trim();
                let rst = if rst.is_empty() || rst == "—" {
                    "待定"
                } else {
                    rst
                };
                Some((secs, idx, rem, tone_hex, rst.to_string()))
            })
            .collect();
        nodes.sort_by_key(|n| (n.0, n.1));
        nodes.truncate(3);
        let slot_w = tl_w / nodes.len().max(1) as f32;
        for (ni, &(_, idx, rem, tone_hex, ref rst)) in nodes.iter().enumerate() {
            let acc = &state.accounts[idx];
            let nx = tl_x0 + (ni as f32 + 0.5) * slot_w;
            fill_circle(
                pm,
                nx * scale,
                (tl_y + 1.0) * scale,
                6.0 * scale,
                hex_color(palette.card, 255),
            );
            fill_circle(
                pm,
                nx * scale,
                (tl_y + 1.0) * scale,
                4.5 * scale,
                hex_color(tone_hex, 255),
            );
            let lbl_w = slot_w.max(54.0);
            let lbl_dp = if nodes.len() >= 3 && slot_w < 140.0 {
                10.0
            } else {
                11.0
            };
            let (lx_n, mw) = (nx - lbl_w * 0.5, lbl_w - 2.0);
            push_text_centered(
                texts,
                fit_dp(&acc.name, mw, lbl_dp),
                lx_n,
                tl_y + 9.0,
                lbl_w,
                15.0,
                TextRole::BodyMedium,
                lbl_dp,
                palette.text_secondary,
            );
            push_text_centered(
                texts,
                fit_dp(&format!("{rst} · {rem:.0}%"), mw, lbl_dp),
                lx_n,
                tl_y + 24.0,
                lbl_w,
                15.0,
                TextRole::BodyMedium,
                lbl_dp,
                palette.muted,
            );
            hits.push(HitRegion {
                x: lx_n,
                y: tl_y - 10.0,
                w: lbl_w,
                h: 48.0,
                action: HitAction::DrillDownPlanHistory(acc.id.clone()),
                tooltip: Some(vec![
                    format!("{} · 最低剩余 {rem:.0}%", acc.name),
                    format!("重置：{rst} · 点击查看用量历史"),
                ]),
            });
        }
    }

    render_bento_hero_right(
        pm, texts, hits, state, &hv, is_dark, pid, rx, ry, col_w, scale, palette,
    );

    if cols == 2 {
        HERO_CARD_H_DP + 12.0
    } else {
        HERO_CARD_H_DP * 2.0 + 22.0
    }
}
