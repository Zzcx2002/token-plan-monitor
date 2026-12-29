#![forbid(unsafe_code)]

//! Wave R11 Overview Bento top Hero dual cards (`D-55a`):
//! left `配额健康脉冲`, right `今日消费与 Agent 态势` with clickable jump badges.

use rust_decimal::prelude::ToPrimitive;
use tiny_skia::PixmapMut;
use tpm_core::presentation::{headroom_level, SemanticPalette};

use crate::main_window::bento_overview::{bento_grid_cols, draw_bento_card, BENTO_GAP_DP};
use crate::main_window::controls::{
    fit_dp, push_text, push_text_centered, HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{fill_circle, fill_rounded_rect, hex_color};
use crate::render::palette_presets::resolve_soft_tint;
use crate::state::ViewState;
use crate::state_dashboard::PaletteId;
use crate::win32_sys::dwrite::TextRole;

pub(crate) const HERO_CARD_H_DP: f32 = 176.0;

pub(crate) fn alert_color(rem: Option<f64>, tone: &str, palette: &SemanticPalette) -> &'static str {
    if rem.is_none() {
        palette.muted
    } else if tone.eq_ignore_ascii_case("error") || rem.is_some_and(|r| r < 15.0) {
        palette.error
    } else if tone.eq_ignore_ascii_case("warning") || rem.is_some_and(|r| r < 35.0) {
        palette.warning
    } else {
        palette.success
    }
}

pub(crate) fn reset_countdown_secs(raw: &str) -> Option<i64> {
    let s = raw.trim();
    if s.is_empty() || s == "—" {
        return None;
    }
    if s == crate::collector_plan_view::RESET_SOON_LABEL {
        return Some(0);
    }
    if s == crate::collector_plan_view::RESET_PENDING_LABEL
        || s == crate::collector_plan_view::RESET_PENDING_LONG
    {
        return None;
    }
    let s = s.strip_suffix("后重置").map_or(s, str::trim_end);
    let mut total: i64 = 0;
    let mut num: i64 = 0;
    let mut has_digit = false;
    let mut units = 0usize;
    let mut chars = s.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch.is_ascii_digit() {
            num = num
                .saturating_mul(10)
                .saturating_add(i64::from(ch as u8 - b'0'));
            has_digit = true;
            continue;
        }
        if ch.is_whitespace() || ch == '<' {
            continue;
        }
        if !has_digit {
            return None;
        }
        let mult: i64 = match ch {
            'd' | 'D' | '天' => 86_400,
            'h' | 'H' | '时' => 3_600,
            '小' if chars.peek() == Some(&'时') => {
                chars.next();
                3_600
            }
            '分' if chars.peek() == Some(&'钟') => {
                chars.next();
                60
            }
            'm' | 'M' | '分' => 60,
            's' | 'S' | '秒' => 1,
            _ => return None,
        };
        total = total.saturating_add(num.saturating_mul(mult));
        num = 0;
        has_digit = false;
        units += 1;
    }
    (units > 0 && !has_digit).then_some(total)
}

pub(crate) fn shortest_reset_label(state: &ViewState) -> String {
    let is_valid = |s: &str| {
        !s.is_empty()
            && s != "—"
            && s != crate::collector_plan_view::RESET_PENDING_LABEL
            && s != crate::collector_plan_view::RESET_PENDING_LONG
    };
    let mut best: Option<(i64, &str)> = None;
    let win_labels = state
        .accounts
        .iter()
        .flat_map(|a| a.windows.iter())
        .map(|w| w.reset_label.trim())
        .filter(|s| is_valid(s));
    let hero_label = state
        .m3
        .as_ref()
        .map(|m| m.dashboard.hero.nearest_reset_label.trim())
        .filter(|s| is_valid(s));
    for s in win_labels.chain(hero_label) {
        let key = reset_countdown_secs(s).unwrap_or(i64::MAX);
        if best.as_ref().is_none_or(|(bk, _)| key < *bk) {
            best = Some((key, s));
        }
    }
    best.map(|(_, s)| s.to_string()).unwrap_or_default()
}

pub(crate) fn resolve_today_cost(state: &ViewState) -> rust_decimal::Decimal {
    let dash = state.m3.as_ref().map(|m| &m.dashboard);
    dash.and_then(|d| {
        let h = d.hero.today_cost;
        (h > rust_decimal::Decimal::ZERO).then_some(h)
    })
    .or_else(|| {
        dash.map(|d| d.windows[0].cost)
            .filter(|c| *c > rust_decimal::Decimal::ZERO)
    })
    .or_else(|| {
        let c = state.metered.today_cost;
        (c > rust_decimal::Decimal::ZERO).then_some(c)
    })
    .unwrap_or(rust_decimal::Decimal::ZERO)
}

struct HeroVals {
    lowest_rem: Option<f64>,
    lowest_title: String,
    reset_label: String,
    alert_hex: &'static str,
    today_cost: rust_decimal::Decimal,
    budget: Option<rust_decimal::Decimal>,
    budget_pct: Option<f32>,
    active_a: u16,
    active_s: u16,
    total_a: u16,
}

fn resolve_hero_vals(state: &ViewState, palette: &SemanticPalette) -> HeroVals {
    let dash = state.m3.as_ref().map(|m| &m.dashboard);
    let hero = dash.map(|d| &d.hero);
    let mut lowest: Option<(f64, String, String)> = None;
    for acc in &state.accounts {
        for w in &acc.windows {
            let rem = (100.0 - w.used_percent).clamp(0.0, 100.0);
            if lowest.as_ref().is_none_or(|(cur, _, _)| rem < *cur) {
                lowest = Some((rem, acc.name.clone(), w.label.clone()));
            }
        }
    }
    let (lowest_rem, lowest_title) = match lowest {
        Some((rem, aname, wl)) => (Some(rem), format!("{aname} · {wl}")),
        None if state.accounts.is_empty()
            && hero.and_then(|h| h.lowest_remaining_pct).is_none() =>
        {
            (None, "暂无套餐配额".to_string())
        }
        None => {
            let title = hero
                .filter(|h| !h.lowest_account_name.is_empty())
                .map(|h| format!("{} · {}", h.lowest_account_name, h.lowest_window_label))
                .unwrap_or_else(|| "未配置套餐".to_string());
            (hero.and_then(|h| h.lowest_remaining_pct), title)
        }
    };
    let reset_raw = shortest_reset_label(state);
    let tone = hero.map(|h| h.lowest_tone.as_str()).unwrap_or("");
    let mut active_a = hero.map(|h| h.active_agent_count).unwrap_or(0);
    let mut active_s = hero.map(|h| h.active_subagent_count).unwrap_or(0);
    let mut total_a = hero.map(|h| h.total_agent_count).unwrap_or(0);
    if total_a == 0 {
        if let Some(m3) = state.m3.as_ref() {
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
        reset_label: reset_raw,
        alert_hex: alert_color(lowest_rem, tone, palette),
        today_cost,
        budget,
        budget_pct,
        active_a,
        active_s,
        total_a,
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
    let hv = resolve_hero_vals(state, palette);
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
        ly + 12.0,
        col_w - 28.0,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    let rem_str = hv
        .lowest_rem
        .map(|r| format!("{r:.1}%"))
        .unwrap_or_else(|| "—".to_string());
    push_text(
        texts,
        rem_str,
        lx + 14.0,
        ly + 32.0,
        106.0,
        28.0,
        TextRole::NumericBold,
        22.0,
        hv.alert_hex,
    );
    if hv.lowest_rem.is_some() {
        fill_circle(
            pm,
            (lx + 126.0) * scale,
            (ly + 45.0) * scale,
            4.5 * scale,
            hex_color(hv.alert_hex, 255),
        );
    }
    push_text(
        texts,
        "最低余量",
        lx + 14.0,
        ly + 62.0,
        90.0,
        14.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );
    let side_w = (col_w - 152.0).max(40.0);
    push_text(
        texts,
        fit_dp(&hv.lowest_title, side_w, 11.0),
        lx + 138.0,
        ly + 38.0,
        side_w,
        16.0,
        TextRole::Body,
        11.0,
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
        lx + 138.0,
        ly + 58.0,
        side_w,
        16.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );

    let min_rem_of = |idx: usize| -> f64 {
        state.accounts[idx]
            .windows
            .iter()
            .map(|w| (100.0 - w.used_percent).clamp(0.0, 100.0))
            .fold(100.0_f64, f64::min)
    };
    let mut accs: Vec<usize> = (0..state.accounts.len()).collect();
    tpm_core::small_sort::sort_by(&mut accs, |&a, &b| {
        min_rem_of(a).total_cmp(&min_rem_of(b)).then(a.cmp(&b))
    });
    let label_w = (col_w * 0.36).clamp(108.0, 140.0);
    for (row, &idx) in accs.iter().take(3).enumerate() {
        let acc = &state.accounts[idx];
        let ry_row = ly + 88.0 + row as f32 * 26.0;
        let rem = min_rem_of(idx);
        let thr = acc
            .windows
            .first()
            .map(|w| w.threshold_percent)
            .unwrap_or(20.0);
        let lvl = acc
            .windows
            .first()
            .map(|w| headroom_level(w.used_percent, &w.tone, &w.risk, w.threshold_percent))
            .unwrap_or(tpm_core::presentation::HeadroomLevel::Abundant);
        push_text(
            texts,
            fit_dp(&acc.name, label_w, 10.0),
            lx + 14.0,
            ry_row - 2.0,
            label_w,
            15.0,
            TextRole::Body,
            10.0,
            palette.text_secondary,
        );
        let bw = (col_w - label_w - 84.0).max(40.0);
        crate::render::canvas::draw_progress_bar(
            pm,
            (lx + label_w + 22.0) * scale,
            (ry_row + 2.0) * scale,
            bw * scale,
            5.0 * scale,
            rem,
            thr,
            lvl,
            palette,
        );
        push_text(
            texts,
            format!("{rem:.0}%"),
            lx + col_w - 54.0,
            ry_row - 3.0,
            40.0,
            15.0,
            TextRole::Numeric,
            10.0,
            palette.text_secondary,
        );
    }

    draw_bento_card(
        pm,
        rx,
        ry,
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
        "今日消费与 Agent 态势",
        rx + 14.0,
        ry + 12.0,
        (col_w - 118.0).max(100.0),
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    crate::main_window::controls::draw_action_button(
        pm,
        texts,
        hits,
        rx + col_w - 90.0,
        ry + 9.0,
        76.0,
        22.0,
        scale,
        "查看明细",
        true,
        HitAction::SwitchTab(crate::state_m3::MainTab::Tokens),
        palette,
    );
    let sym = state.metered.currency_symbol.as_str();
    push_text(
        texts,
        crate::surfaces::format_cost(sym, hv.today_cost, true),
        rx + 14.0,
        ry + 32.0,
        (col_w - 28.0).max(80.0),
        28.0,
        TextRole::NumericBold,
        22.0,
        palette.text,
    );
    let budget_txt = if let (Some(p), Some(b)) = (hv.budget_pct, hv.budget) {
        fit_dp(
            &format!(
                "日预算已用 {p:.1}% · 预算 {}",
                crate::surfaces::format_cost(sym, b, false)
            ),
            (col_w - 28.0).max(80.0),
            11.0,
        )
    } else {
        "未设置日预算 · 今日实时估算".to_string()
    };
    push_text(
        texts,
        budget_txt,
        rx + 14.0,
        ry + 65.0,
        (col_w - 28.0).max(80.0),
        16.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    let track_w = col_w - 28.0;
    fill_rounded_rect(
        pm,
        (rx + 14.0) * scale,
        (ry + 85.0) * scale,
        track_w * scale,
        5.0 * scale,
        2.5 * scale,
        hex_color(palette.well_inset, 255),
    );
    if let Some(p) = hv.budget_pct {
        let fw = (p.clamp(0.0, 100.0) / 100.0) * track_w;
        if fw > 0.5 {
            fill_rounded_rect(
                pm,
                (rx + 14.0) * scale,
                (ry + 85.0) * scale,
                fw * scale,
                5.0 * scale,
                2.5 * scale,
                hex_color(palette.accent, 255),
            );
        }
    }
    hits.push(HitRegion {
        x: rx + 10.0,
        y: ry + 34.0,
        w: (col_w - 20.0).max(40.0),
        h: 56.0,
        action: HitAction::SwitchTab(crate::state_m3::MainTab::Tokens),
        tooltip: Some(vec!["前往 Token 统计查看花费明细".to_string()]),
    });

    let soft_bg = crate::render::surface_tokens::rgba_color(resolve_soft_tint(is_dark, pid));
    let bw = ((col_w - 38.0) * 0.5).max(60.0);
    let badge_labels = [
        format!("活跃 Agent {}", hv.active_a),
        format!("Subagent {}", hv.active_s),
    ];
    for (bi, lbl) in badge_labels.iter().enumerate() {
        let bx = rx + 14.0 + bi as f32 * (bw + 10.0);
        fill_rounded_rect(
            pm,
            bx * scale,
            (ry + 104.0) * scale,
            bw * scale,
            34.0 * scale,
            9.0 * scale,
            if hv.total_a > 0 {
                soft_bg
            } else {
                hex_color(palette.well_inset, 255)
            },
        );
        push_text_centered(
            texts,
            lbl,
            bx + 4.0,
            ry + 113.0,
            (bw - 8.0).max(40.0),
            16.0,
            TextRole::BodyBold,
            11.0,
            palette.text,
        );
        hits.push(HitRegion {
            x: bx,
            y: ry + 104.0,
            w: bw,
            h: 34.0,
            action: HitAction::OpenAgentsSettings,
            tooltip: Some(vec!["打开 Agent 面板查看详情".to_string()]),
        });
    }
    push_text(
        texts,
        format!("会话总数 {} · 点击徽章直达 Agent 面板", hv.total_a),
        rx + 14.0,
        ry + 148.0,
        (col_w - 28.0).max(80.0),
        15.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );

    if cols == 2 {
        HERO_CARD_H_DP + 12.0
    } else {
        HERO_CARD_H_DP * 2.0 + 22.0
    }
}
