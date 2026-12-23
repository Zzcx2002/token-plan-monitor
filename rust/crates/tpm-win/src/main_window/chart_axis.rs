#![forbid(unsafe_code)]

//! Shared non-overlapping X-axis tick selector, FX display converter (`≈`),
//! and numeric timestamp sort key parser for Token Stats & History charts.

use rust_decimal::Decimal;

use crate::main_window::controls::estimate_text_width_dp;

pub(crate) const DEFAULT_USD_TO_CNY_STR: &str = "7.25";
pub(crate) const DEFAULT_MIN_EDGE_GAP_DP: f32 = 12.0;

/// Convert a monetary `Decimal` between USD (`"$"`) and CNY (`"¥"`) using real FX rate.
/// Returns `(converted_amount, display_symbol, is_fx_approx)`.
pub(crate) fn convert_display_amount(
    amount: Decimal,
    from_symbol: &str,
    want_usd: bool,
) -> (Decimal, &'static str, bool) {
    let rate =
        Decimal::from_str_exact(DEFAULT_USD_TO_CNY_STR).unwrap_or_else(|_| Decimal::new(725, 2));
    let from_is_usd = from_symbol.trim() == "$";
    if want_usd && !from_is_usd {
        (amount / rate, "$", true)
    } else if !want_usd && from_is_usd {
        (amount * rate, "¥", true)
    } else if want_usd {
        (amount, "$", false)
    } else {
        (amount, "¥", false)
    }
}

/// Format model cost aligned to the active Token range/source and display currency.
pub(crate) fn format_scoped_model_cost(
    state: &crate::state::ViewState,
    ts: &crate::main_window::tab_tokens::TokensTabState,
    model_key: &str,
    scoped_tokens: u64,
) -> String {
    state
        .m3
        .as_ref()
        .and_then(|d| d.metered_models.iter().find(|mm| mm.model_key == model_key))
        .filter(|mm| mm.tokens > 0 && scoped_tokens > 0)
        .map(|mm| {
            let scaled = if scoped_tokens == mm.tokens && ts.source_id == "all" {
                mm.cost
            } else {
                mm.cost * Decimal::from(scoped_tokens) / Decimal::from(mm.tokens)
            };
            let est = ts.range != crate::state_m3::TokenRange::Days90 || ts.source_id != "all";
            format!(
                " · {}",
                format_display_cost(scaled, &state.metered.currency_symbol, ts.currency_usd, est)
            )
        })
        .unwrap_or_default()
}

/// Build `(x, width, options)` for the active Token source/model dropdown popup clamped to `content_w`.
pub(crate) fn build_token_dropdown_popup(
    ts: &crate::main_window::tab_tokens::TokensTabState,
    all_models: &[crate::state_m3::TokenModelRow],
    origin_x: f32,
    content_w: f32,
    sel_w: f32,
) -> (
    f32,
    f32,
    Vec<(String, bool, crate::main_window::controls::HitAction)>,
) {
    use crate::main_window::controls::HitAction;
    if ts.source_dropdown_open {
        let opts = crate::state_m3::TOKEN_SOURCES
            .iter()
            .map(|(id, lbl)| {
                (
                    (*lbl).to_string(),
                    ts.source_id == *id,
                    HitAction::SelectTokenSource((*id).into()),
                )
            })
            .collect();
        return (origin_x, sel_w.max(140.0).min(content_w.max(80.0)), opts);
    }
    let mut opts = vec![(
        "全部模型".to_string(),
        ts.model_filter.is_none(),
        HitAction::SelectTokenModel(None),
    )];
    for m in all_models {
        opts.push((
            m.display_name.clone(),
            ts.model_filter.as_deref() == Some(m.model_key.as_str()),
            HitAction::SelectTokenModel(Some(m.model_key.clone())),
        ));
    }
    let pop_x = origin_x + sel_w + 6.0;
    let pop_w = (origin_x + content_w - pop_x)
        .max(96.0)
        .min(sel_w.max(160.0));
    (pop_x, pop_w, opts)
}

/// Format a monetary amount with real USD/CNY conversion and mandatory `≈` prefix when converted.
pub(crate) fn format_display_cost(
    amount: Decimal,
    from_symbol: &str,
    want_usd: bool,
    estimated: bool,
) -> String {
    let (converted, sym, approx) = convert_display_amount(amount, from_symbol, want_usd);
    crate::surfaces::format_cost(sym, converted, estimated || approx)
}

/// Shorten date labels progressively: level 0 (`YYYY-MM-DD`) -> 1 (`MM-DD`) -> 2 (`M/D`).
pub(crate) fn format_axis_label(raw: &str, level: u8) -> String {
    let s = raw.trim();
    if level == 0 {
        return s.to_string();
    }
    let date_part = s.split('T').next().unwrap_or(s);
    let parts: Vec<&str> = date_part.split('-').collect();
    if parts.len() == 3 && parts[0].len() == 4 {
        let (m, d) = (parts[1], parts[2]);
        if level == 1 {
            return format!("{m}-{d}");
        }
        let mi = m.parse::<u32>().unwrap_or(0);
        let di = d.parse::<u32>().unwrap_or(0);
        if mi > 0 && di > 0 {
            return format!("{mi}/{di}");
        }
    }
    if level == 2 && parts.len() == 2 && parts[0].len() <= 2 && parts[1].len() <= 2 {
        let mi = parts[0].parse::<u32>().unwrap_or(0);
        let di = parts[1].parse::<u32>().unwrap_or(0);
        if mi > 0 && di > 0 {
            return format!("{mi}/{di}");
        }
    }
    s.to_string()
}

#[derive(Debug, Clone, PartialEq)]
pub(crate) struct XTick {
    pub index: usize,
    pub label: String,
    pub x_dp: f32,
    pub w_dp: f32,
}

fn layout_tick(
    index: usize,
    n: usize,
    label: String,
    center_x: f32,
    plot_left: f32,
    plot_right: f32,
    font_dp: f32,
) -> XTick {
    let w_dp = estimate_text_width_dp(&label, font_dp);
    let x_dp = if index == 0 {
        plot_left
    } else if index + 1 == n && n > 1 {
        (plot_right - w_dp).max(plot_left)
    } else {
        (center_x - w_dp * 0.5).clamp(plot_left, (plot_right - w_dp).max(plot_left))
    };
    XTick {
        index,
        label,
        x_dp,
        w_dp,
    }
}

fn ticks_fit(ticks: &[XTick], plot_left: f32, plot_right: f32, min_edge_gap_dp: f32) -> bool {
    if ticks.is_empty() {
        return true;
    }
    if ticks[0].x_dp < plot_left - 0.05 {
        return false;
    }
    let last = &ticks[ticks.len() - 1];
    if last.x_dp + last.w_dp > plot_right + 0.05 {
        return false;
    }
    ticks
        .windows(2)
        .all(|w| w[1].x_dp >= w[0].x_dp + w[0].w_dp + min_edge_gap_dp)
}

/// Select `2..=7` non-overlapping X-axis ticks over uniformly spaced buckets.
/// First tick anchors at `plot_left`, last tick right-aligns to `plot_left + plot_w`.
#[inline(never)]
pub(crate) fn select_non_overlapping_x_ticks(
    labels: &[String],
    plot_left: f32,
    plot_w: f32,
    font_dp: f32,
    min_edge_gap_dp: f32,
) -> Vec<XTick> {
    let n = labels.len();
    if n == 0 {
        return Vec::new();
    }
    let step = plot_w / n as f32;
    let xs: Vec<f32> = (0..n)
        .map(|i| (i as f32 + 0.5) * step / plot_w.max(1.0))
        .collect();
    select_non_overlapping_x_ticks_at_x(labels, &xs, plot_left, plot_w, font_dp, min_edge_gap_dp)
}

/// Select `2..=7` non-overlapping X-axis ticks using normalized X positions (`0.0..=1.0`).
#[inline(never)]
pub(crate) fn select_non_overlapping_x_ticks_at_x(
    labels: &[String],
    xs_norm: &[f32],
    plot_left: f32,
    plot_w: f32,
    font_dp: f32,
    min_edge_gap_dp: f32,
) -> Vec<XTick> {
    let n = labels.len().min(xs_norm.len());
    if n == 0 {
        return Vec::new();
    }
    let plot_right = plot_left + plot_w.max(1.0);
    if n == 1 {
        let lbl = format_axis_label(&labels[0], 0);
        return vec![layout_tick(
            0, 1, lbl, plot_left, plot_left, plot_right, font_dp,
        )];
    }

    let target_max = ((plot_w / 48.0).round() as usize + 1).clamp(2, 7).min(n);
    let max_k = if plot_w < 200.0 && target_max > 3 {
        3
    } else {
        target_max
    };

    for level in 0u8..=2u8 {
        for k in (2..=max_k).rev() {
            let mut ticks = Vec::with_capacity(k);
            for j in 0..k {
                let idx = if j == 0 {
                    0
                } else if j + 1 == k {
                    n - 1
                } else {
                    ((j * (n - 1)) + (k - 1) / 2) / (k - 1)
                };
                if let Some(prev) = ticks.last() {
                    let prev: &XTick = prev;
                    if prev.index == idx {
                        continue;
                    }
                }
                let cx = plot_left + xs_norm[idx].clamp(0.0, 1.0) * plot_w;
                let lbl = format_axis_label(&labels[idx], level);
                ticks.push(layout_tick(idx, n, lbl, cx, plot_left, plot_right, font_dp));
            }
            if ticks.len() >= 2 && ticks_fit(&ticks, plot_left, plot_right, min_edge_gap_dp) {
                return ticks;
            }
        }
    }

    // Fallback: anchored 2-tick pair at shortest format `M/D`.
    let first = layout_tick(
        0,
        n,
        format_axis_label(&labels[0], 2),
        plot_left,
        plot_left,
        plot_right,
        font_dp,
    );
    let last = layout_tick(
        n - 1,
        n,
        format_axis_label(&labels[n - 1], 2),
        plot_right,
        plot_left,
        plot_right,
        font_dp,
    );
    if last.x_dp >= first.x_dp + first.w_dp + min_edge_gap_dp {
        vec![first, last]
    } else {
        vec![first]
    }
}

/// Parse date/time strings (`YYYY-MM-DD`, `MM-DD`, `HH:MM`, ISO-8601) into a numeric sort key.
pub(crate) fn parse_timestamp_sort_key(raw: &str) -> i64 {
    let s = raw.trim();
    if let Ok(dt) = chrono::DateTime::parse_from_rfc3339(s) {
        return dt.timestamp();
    }
    if let Ok(nd) = chrono::NaiveDate::parse_from_str(s, "%Y-%m-%d") {
        return nd
            .and_hms_opt(0, 0, 0)
            .map(|dt| dt.and_utc().timestamp())
            .unwrap_or(0);
    }
    let date_time: Vec<&str> = s.split(['T', ' ']).collect();
    if date_time.len() == 2 {
        let d: Vec<i64> = date_time[0]
            .split(['-', '/'])
            .filter_map(|p| p.parse().ok())
            .collect();
        let t: Vec<i64> = date_time[1]
            .trim_end_matches('Z')
            .split(':')
            .filter_map(|p| p.parse().ok())
            .collect();
        if d.len() == 3 && t.len() >= 2 {
            let sec = t.get(2).copied().unwrap_or(0);
            return chrono::NaiveDate::from_ymd_opt(d[0] as i32, d[1] as u32, d[2] as u32)
                .and_then(|nd| nd.and_hms_opt(t[0] as u32, t[1] as u32, sec as u32))
                .map(|dt| dt.and_utc().timestamp())
                .unwrap_or(0);
        }
    }
    // `M/D` or `MM-DD`
    if let Some((a, b)) = s.split_once('-').or_else(|| s.split_once('/')) {
        if let (Ok(m), Ok(d)) = (a.parse::<i64>(), b.parse::<i64>()) {
            return m * 86_400 * 32 + d * 86_400;
        }
    }
    // `HH:MM` or `HH:MM:SS`
    let t: Vec<i64> = s.split(':').filter_map(|p| p.parse().ok()).collect();
    if t.len() >= 2 {
        return t[0] * 3600 + t[1] * 60 + t.get(2).copied().unwrap_or(0);
    }
    0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn x_ticks_stress_360_to_1200_zero_collision_and_no_right_overflow() {
        for bucket_count in [87usize, 96usize] {
            let labels: Vec<String> = (0..bucket_count)
                .map(|i| {
                    let m = 9 + (i / 30);
                    let d = (i % 30) + 1;
                    format!("2026-{m:02}-{d:02}")
                })
                .collect();
            for plot_w in [
                302.0_f32, 360.0, 422.0, 480.0, 542.0, 600.0, 768.0, 960.0, 1200.0,
            ] {
                let plot_left = 44.0;
                let ticks = select_non_overlapping_x_ticks(&labels, plot_left, plot_w, 9.5, 12.0);
                assert!(
                    (2..=7).contains(&ticks.len()),
                    "count={} plot_w={plot_w} buckets={bucket_count}",
                    ticks.len()
                );
                assert!((ticks[0].x_dp - plot_left).abs() < 0.01);
                let last = &ticks[ticks.len() - 1];
                assert!(
                    last.x_dp + last.w_dp <= plot_left + plot_w + 0.05,
                    "right overflow at plot_w={plot_w}: {} > {}",
                    last.x_dp + last.w_dp,
                    plot_left + plot_w
                );
                for pair in ticks.windows(2) {
                    let gap = pair[1].x_dp - (pair[0].x_dp + pair[0].w_dp);
                    assert!(
                        gap >= 12.0 - 0.01,
                        "collision gap={gap} at plot_w={plot_w} buckets={bucket_count}"
                    );
                }
            }
        }
        // Narrow history plot (<200dp): verify zero collision at 120dp and 2-tick fallback at 90dp.
        let narrow_labels = vec![
            "2026-10-01".to_string(),
            "2026-11-15".to_string(),
            "2026-12-23".to_string(),
        ];
        let narrow_120 = select_non_overlapping_x_ticks(&narrow_labels, 44.0, 120.0, 9.5, 12.0);
        assert!(narrow_120.len() >= 2 && narrow_120.len() <= 3);
        assert!(
            narrow_120[narrow_120.len() - 1].x_dp + narrow_120[narrow_120.len() - 1].w_dp <= 164.05
        );
        for pair in narrow_120.windows(2) {
            assert!(pair[1].x_dp - (pair[0].x_dp + pair[0].w_dp) >= 12.0 - 0.01);
        }
        let narrow_90 = select_non_overlapping_x_ticks(&narrow_labels, 44.0, 90.0, 9.5, 12.0);
        assert_eq!(narrow_90.len(), 2);
        assert!(narrow_90[1].x_dp + narrow_90[1].w_dp <= 134.05);
    }

    #[test]
    fn fx_conversion_uses_real_rate_and_approx_prefix() {
        let cny = Decimal::new(7250, 2); // ¥72.50
        let usd_fmt = format_display_cost(cny, "¥", true, false);
        assert_eq!(usd_fmt, "≈$10.00");

        let usd = Decimal::new(1000, 2); // $10.00
        let cny_fmt = format_display_cost(usd, "$", false, false);
        assert_eq!(cny_fmt, "≈¥72.50");

        assert_eq!(format_display_cost(cny, "¥", false, false), "¥72.50");
        assert_eq!(format_display_cost(usd, "$", true, false), "$10.00");
    }

    #[test]
    fn timestamp_sort_key_orders_numerically() {
        assert!(parse_timestamp_sort_key("2026-12-2") < parse_timestamp_sort_key("2026-12-10"));
        assert!(parse_timestamp_sort_key("9/5") < parse_timestamp_sort_key("10/1"));
        assert!(parse_timestamp_sort_key("8:05") < parse_timestamp_sort_key("12:00"));
        assert!(
            parse_timestamp_sort_key("2026-12-01T08:00:00Z")
                < parse_timestamp_sort_key("2026-12-02T01:00:00Z")
        );
    }

    #[test]
    fn history_window_filter_and_numeric_sort_work() {
        use crate::main_window::history_table::{filter_plan_cycles, sort_metered_rows};
        use crate::state_m3::{
            HistoryCycle, HistorySample, HistoryViewData, MeteredHistoryPoint, TokenDims,
        };
        let mk = |ts: &str, abs: Option<&str>| HistorySample {
            timestamp_label: ts.into(),
            x_norm: 0.0,
            remaining_pct: 50.0,
            used_pct: 50.0,
            absolute_label: abs.map(Into::into),
        };
        let tagged = HistoryViewData {
            cycles: vec![HistoryCycle {
                account_id: Some("a".into()),
                samples: vec![
                    mk("10:00", Some("5h · 10/100")),
                    mk("11:00", Some("7d · 20/100")),
                ],
            }],
            ..Default::default()
        };
        let all_t: Vec<_> = tagged.cycles.iter().flat_map(|c| &c.samples).collect();
        assert_eq!(filter_plan_cycles(&tagged, &all_t, 1)[0].samples.len(), 1);
        assert_eq!(filter_plan_cycles(&tagged, &all_t, 2)[0].samples.len(), 1);
        let untagged = HistoryViewData {
            cycles: vec![HistoryCycle {
                account_id: Some("a".into()),
                samples: vec![mk("08:00", None), mk("09:00", None)],
            }],
            ..Default::default()
        };
        let all_u: Vec<_> = untagged.cycles.iter().flat_map(|c| &c.samples).collect();
        assert_eq!(filter_plan_cycles(&untagged, &all_u, 1)[0].samples.len(), 2);
        assert_eq!(filter_plan_cycles(&untagged, &all_u, 2)[0].samples.len(), 2);
        let p_old = MeteredHistoryPoint {
            bucket: "2026-12-2".into(),
            is_official: false,
            cost: 1.0,
            cost_dec: Decimal::ONE,
            dims: TokenDims::default(),
            cache_rate_pct: 0.0,
        };
        let p_new = MeteredHistoryPoint {
            bucket: "2026-12-10".into(),
            ..p_old.clone()
        };
        let mut list = vec![&p_new, &p_old];
        sort_metered_rows(&mut list, 0, true);
        assert_eq!(
            (list[0].bucket.as_str(), list[1].bucket.as_str()),
            ("2026-12-2", "2026-12-10")
        );
    }
}
