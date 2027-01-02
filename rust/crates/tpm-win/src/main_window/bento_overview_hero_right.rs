#![forbid(unsafe_code)]

//! Wave R12A Dashboard v2 right Hero card (`今日消费与 Agent 态势`):
//! `T1` today spend + same-tone `缓存已省` badge, daily budget bar with 24h pace tick,
//! `D-28` 3-category Token micro-bar + `tok/s`, and 3 clickable Agent status badges.

use chrono::Timelike;
use rust_decimal::Decimal;
use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::bento_overview_hero::{HeroVals, HERO_CARD_H_DP};
use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, format_tokens_compact, push_text, push_text_centered,
    HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tokens_legends::fold_three_dims;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::icons::draw_chevron_horizontal;
use crate::render::palette_presets::{
    resolve_soft_tint, resolve_tier_badge_colors, resolve_token_trend_colors,
};
use crate::render::surface_tokens::rgba_color;
use crate::state::ViewState;
use crate::state_dashboard::PaletteId;
use crate::state_m3::MainTab;
use crate::win32_sys::dwrite::TextRole;

/// Parse a reset countdown label into remaining seconds.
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

/// Return the shortest valid reset countdown label across accounts and hero summary.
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

/// Resolve today spend from hero, 24h window, or metered fallback.
pub(crate) fn resolve_today_cost(state: &ViewState) -> Decimal {
    let dash = state.m3.as_ref().map(|m| &m.dashboard);
    dash.and_then(|d| {
        let h = d.hero.today_cost;
        (h > Decimal::ZERO).then_some(h)
    })
    .or_else(|| {
        dash.map(|d| d.windows[0].cost)
            .filter(|c| *c > Decimal::ZERO)
    })
    .or_else(|| {
        let c = state.metered.today_cost;
        (c > Decimal::ZERO).then_some(c)
    })
    .unwrap_or(Decimal::ZERO)
}

/// Local 24h elapsed fraction `[0.0, 1.0]` used for the daily budget pace tick.
pub(crate) fn current_day_pace_fraction() -> f32 {
    let now = chrono::Local::now();
    let secs = now.num_seconds_from_midnight() as f32;
    (secs / 86_400.0).clamp(0.0, 1.0)
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_bento_hero_right(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    hv: &HeroVals,
    is_dark: bool,
    pid: PaletteId,
    rx: f32,
    ry: f32,
    col_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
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
        ry + 11.0,
        (col_w - 118.0).max(100.0),
        19.0,
        TextRole::TitleSemiBold,
        14.0,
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
        HitAction::SwitchTab(MainTab::Tokens),
        palette,
    );

    let sym = state.metered.currency_symbol.as_str();
    let cost_str = crate::surfaces::format_cost(sym, hv.today_cost, true);
    let cost_w = estimate_text_width_dp(&cost_str, 28.0).min((col_w - 32.0).max(80.0));
    push_text(
        texts,
        fit_dp(&cost_str, (col_w - 32.0).max(80.0), 28.0),
        rx + 14.0,
        ry + 33.0,
        (col_w - 32.0).max(80.0),
        32.0,
        TextRole::MetricHero,
        28.0,
        palette.text,
    );

    // Same-tone light-bg `缓存已省` badge beside T1 spend when cache savings > 0.
    let saved = state
        .m3
        .as_ref()
        .map(|m| {
            let h = m.dashboard.hero.today_cache_saved;
            if h > Decimal::ZERO {
                h
            } else {
                m.dashboard.windows[0].cache_saved_cost
            }
        })
        .unwrap_or(Decimal::ZERO);
    if saved > Decimal::ZERO {
        let lbl = format!(
            "缓存已省 {}",
            crate::surfaces::format_cost(sym, saved, true)
        );
        let bw = (estimate_text_width_dp(&lbl, 11.0) + 14.0).min((col_w - cost_w - 36.0).max(0.0));
        if bw >= 56.0 {
            let bx = rx + 14.0 + cost_w + 10.0;
            let by = ry + 41.0;
            let (bg, fg, bdr) = resolve_tier_badge_colors(is_dark, pid);
            fill_rounded_rect(
                pm,
                bx * scale,
                by * scale,
                bw * scale,
                19.0 * scale,
                9.5 * scale,
                hex_color(bg, 255),
            );
            if let Some(bh) = bdr {
                stroke_rounded_rect(
                    pm,
                    bx * scale,
                    by * scale,
                    bw * scale,
                    19.0 * scale,
                    9.5 * scale,
                    1.0,
                    hex_color(bh, 255),
                );
            }
            push_text_centered(
                texts,
                fit_dp(&lbl, bw - 8.0, 11.0),
                bx + 4.0,
                by + 2.0,
                bw - 8.0,
                15.0,
                TextRole::BodyMedium,
                11.0,
                fg,
            );
        }
    }

    // Daily budget bar + 24h time pace marker.
    let pace = current_day_pace_fraction();
    let pace_pct = pace * 100.0;
    let budget_txt = if let (Some(p), Some(b)) = (hv.budget_pct, hv.budget) {
        let pace_state = if p > pace_pct + 5.0 {
            "偏快"
        } else {
            "低于匀速节奏"
        };
        fit_dp(
            &format!(
                "日预算已用 {p:.1}% · 预算 {} · {pace_state}",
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
        ry + 69.0,
        (col_w - 28.0).max(80.0),
        16.0,
        TextRole::BodyMedium,
        11.0,
        palette.muted,
    );
    let track_w = (col_w - 28.0).max(40.0);
    let bar_y = ry + 88.0;
    fill_rounded_rect(
        pm,
        (rx + 14.0) * scale,
        bar_y * scale,
        track_w * scale,
        5.0 * scale,
        2.5 * scale,
        hex_color(palette.well_inset, 255),
    );
    if let Some(p) = hv.budget_pct {
        let fw = (p.clamp(0.0, 100.0) / 100.0) * track_w;
        let fill_hex = if p >= 100.0 {
            palette.headroom_critical
        } else if p >= 80.0 {
            palette.headroom_tight
        } else {
            palette.accent
        };
        if fw > 0.5 {
            fill_rounded_rect(
                pm,
                (rx + 14.0) * scale,
                bar_y * scale,
                fw * scale,
                5.0 * scale,
                2.5 * scale,
                hex_color(fill_hex, 255),
            );
        }
        // 24h pace vertical tick.
        let tick_x = rx + 14.0 + track_w * pace;
        fill_rounded_rect(
            pm,
            (tick_x - 0.75) * scale,
            (bar_y - 2.0) * scale,
            1.5 * scale,
            9.0 * scale,
            0.5 * scale,
            hex_color(palette.text, 230),
        );
    }

    // D-28 3-category Token micro-bar (`输入 / 输出 / 缓存读` ONLY) + live `tok/s`.
    let raw_dims = if state.metered.today_dims.total() > 0 {
        state.metered.today_dims
    } else {
        state
            .m3
            .as_ref()
            .map(|m| m.dashboard.windows[0].dims)
            .unwrap_or_default()
    };
    let (di, do_, dc) = fold_three_dims(raw_dims);
    let d_sum = di.saturating_add(do_).saturating_add(dc);
    let c = resolve_token_trend_colors(is_dark, pid);
    let mb_y = ry + 100.0;
    fill_rounded_rect(
        pm,
        (rx + 14.0) * scale,
        mb_y * scale,
        track_w * scale,
        5.0 * scale,
        2.5 * scale,
        hex_color(palette.well_inset, 255),
    );
    if d_sum > 0 {
        let mut sx = rx + 14.0;
        for (val, hex) in [(di, c[0]), (do_, c[1]), (dc, c[2])] {
            let sw = (val as f64 / d_sum as f64 * track_w as f64) as f32;
            if sw > 0.5 {
                fill_rounded_rect(
                    pm,
                    sx * scale,
                    mb_y * scale,
                    sw * scale,
                    5.0 * scale,
                    1.5 * scale,
                    hex_color(hex, 255),
                );
                sx += sw;
            }
        }
    }
    let tok_cap = if state.metered.live_tok_s > 0.0 && state.metered.live_tok_s.is_finite() {
        format!(
            "输入 {} · 输出 {} · 缓存读 {} · {:.1} tok/s",
            format_tokens_compact(di),
            format_tokens_compact(do_),
            format_tokens_compact(dc),
            state.metered.live_tok_s
        )
    } else {
        format!(
            "输入 {} · 输出 {} · 缓存读 {}",
            format_tokens_compact(di),
            format_tokens_compact(do_),
            format_tokens_compact(dc)
        )
    };
    push_text(
        texts,
        fit_dp(&tok_cap, track_w, 11.0),
        rx + 14.0,
        ry + 108.0,
        track_w,
        15.0,
        TextRole::BodyMedium,
        11.0,
        palette.muted,
    );

    hits.push(HitRegion {
        x: rx + 10.0,
        y: ry + 34.0,
        w: (col_w - 20.0).max(40.0),
        h: 58.0,
        action: HitAction::SwitchTab(MainTab::Tokens),
        tooltip: Some(vec!["前往 Token 统计查看花费明细".to_string()]),
    });

    // 3 clickable Agent status badges with vector chevrons.
    let soft_bg = rgba_color(resolve_soft_tint(is_dark, pid));
    let bw = ((col_w - 40.0) / 3.0).max(52.0);
    let badge_specs = [
        (format!("执行中 {}", hv.active_a), false),
        (format!("待审批 {}", hv.approval_a), hv.approval_a > 0),
        (format!("子代理 {}", hv.active_s), false),
    ];
    for (bi, (lbl, is_warn)) in badge_specs.iter().enumerate() {
        let bx = rx + 14.0 + bi as f32 * (bw + 6.0);
        let bg = if *is_warn {
            hex_color(palette.status_warning_tint, 255)
        } else if hv.total_a > 0 {
            soft_bg
        } else {
            hex_color(palette.well_inset, 255)
        };
        let fg = if *is_warn {
            palette.status_warning_text
        } else {
            palette.text
        };
        fill_rounded_rect(
            pm,
            bx * scale,
            (ry + 132.0) * scale,
            bw * scale,
            30.0 * scale,
            8.0 * scale,
            bg,
        );
        if pid == PaletteId::Hc {
            stroke_rounded_rect(
                pm,
                bx * scale,
                (ry + 132.0) * scale,
                bw * scale,
                30.0 * scale,
                8.0 * scale,
                1.0,
                hex_color(palette.border, 255),
            );
        }
        push_text_centered(
            texts,
            fit_dp(lbl, (bw - 18.0).max(24.0), 11.0),
            bx + 4.0,
            ry + 139.0,
            (bw - 18.0).max(24.0),
            16.0,
            TextRole::BodyMedium,
            11.0,
            fg,
        );
        draw_chevron_horizontal(
            pm,
            (bx + bw - 9.0) * scale,
            (ry + 147.0) * scale,
            7.0 * scale,
            true,
            hex_color(fg, 255),
        );
        hits.push(HitRegion {
            x: bx,
            y: ry + 132.0,
            w: bw,
            h: 30.0,
            action: HitAction::OpenAgentsSettings,
            tooltip: Some(vec!["打开 Agent 面板查看详情".to_string()]),
        });
    }
}
