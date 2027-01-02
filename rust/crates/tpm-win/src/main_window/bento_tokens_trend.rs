#![forbid(unsafe_code)]

//! Wave R11 Token Stats Bento trend card: 3-category stacked bars (`输入 / 输出 / 缓存读`),
//! `[4.0dp, 3.0dp]` dashed mean RuleMark, wide X ticks `clamp(2, 12)`, and in-canvas hover crosshair.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::controls::{
    draw_dashed_line, estimate_text_width_dp, format_tokens_compact, push_text, HitAction,
    HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::chart_axis::{format_axis_label, XTick};
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::tokens_legends::fold_three_dims;
use crate::render::canvas::{fill_circle, fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::icons::stroke_line;
use crate::state_dashboard::{DashboardViewData, PaletteId};
use crate::state_m3::{TokenRange, TokenStatsViewData};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const RULE_DASH_DP: [f32; 2] = [4.0, 3.0];
pub(crate) const TREND_CARD_H_DP: f32 = 236.0;

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct TrendBucket {
    pub label: String,
    pub input: u64,
    pub output: u64,
    pub cache_read: u64,
}

impl TrendBucket {
    pub(crate) fn total(&self) -> u64 {
        self.input
            .saturating_add(self.output)
            .saturating_add(self.cache_read)
    }
}

fn clean_bucket_label(raw: &str, idx: usize) -> String {
    let s = raw.trim();
    if let Some((_, hm)) = s.split_once('T') {
        if hm.len() >= 5 {
            return hm[..5].to_string();
        }
    }
    let lbl = format_axis_label(s, 1);
    if lbl.is_empty() || lbl.len() > 10 || lbl.contains('_') {
        format!("{:02}", idx + 1)
    } else {
        lbl
    }
}

pub(crate) fn build_trend_buckets(
    dash: &DashboardViewData,
    ts: &TokensTabState,
    stats: &TokenStatsViewData,
) -> Vec<TrendBucket> {
    if ts.range == TokenRange::Session {
        return Vec::new();
    }
    let src_idx = if ts.source_id.is_empty() || ts.source_id == "all" {
        None
    } else {
        dash.source_dict
            .iter()
            .position(|s| s.source_id == ts.source_id)
            .map(|i| i as u8)
    };
    let model_idx = ts.model_filter.as_deref().and_then(|k| {
        dash.model_dict
            .iter()
            .position(|m| m.model_key == k)
            .map(|i| i as u16)
    });
    let has_filter = src_idx.is_some() || ts.model_filter.is_some();

    if ts.range == TokenRange::Today {
        let mut acc = [TokenBucketAcc::default(); 24];
        for c in &dash.hourly_cells {
            if src_idx.is_some_and(|s| c.source_idx != s)
                || model_idx.is_some_and(|m| c.model_idx != m)
            {
                continue;
            }
            let (di, do_, dc) = fold_three_dims(c.dims);
            let slot = &mut acc[usize::from(c.hour.min(23))];
            slot.0 += di;
            slot.1 += do_;
            slot.2 += dc;
        }
        let sum: u64 = acc.iter().map(|a| a.0 + a.1 + a.2).sum();
        if sum == 0 && !has_filter && dash.today_hourly.iter().any(|p| p.dims.total() > 0) {
            return dash
                .today_hourly
                .iter()
                .enumerate()
                .map(|(h, p)| {
                    let (di, do_, dc) = fold_three_dims(p.dims);
                    TrendBucket {
                        label: format!("{:02}:00", h),
                        input: di,
                        output: do_,
                        cache_read: dc,
                    }
                })
                .collect();
        }
        if sum == 0 && !has_filter && !stats.buckets.is_empty() {
            let n = stats.buckets.len().min(24);
            return (0..n)
                .map(|i| {
                    let b = &stats.buckets[i * stats.buckets.len() / n];
                    let (di, do_, dc) = fold_three_dims(b.dims);
                    TrendBucket {
                        label: clean_bucket_label(&b.label, i),
                        input: di,
                        output: do_,
                        cache_read: dc,
                    }
                })
                .collect();
        }
        return acc
            .iter()
            .enumerate()
            .map(|(h, (di, do_, dc))| TrendBucket {
                label: format!("{:02}:00", h),
                input: *di,
                output: *do_,
                cache_read: *dc,
            })
            .collect();
    }

    let span: usize = match ts.range {
        TokenRange::Days7 => 7,
        TokenRange::Days30 => 30,
        TokenRange::Days90 => 90,
        TokenRange::Today | TokenRange::Session => 1,
    };
    let series_len = span.min(24);
    let mut acc = [TokenBucketAcc::default(); 24];
    for c in &dash.daily_cells {
        let off = usize::from(c.day_offset);
        if off >= span
            || src_idx.is_some_and(|s| c.source_idx != s)
            || model_idx.is_some_and(|m| c.model_idx != m)
        {
            continue;
        }
        let chrono_idx = span - 1 - off;
        let b = (chrono_idx * series_len) / span;
        let (di, do_, dc) = fold_three_dims(c.dims);
        acc[b].0 += di;
        acc[b].1 += do_;
        acc[b].2 += dc;
    }
    let sum: u64 = acc.iter().map(|a| a.0 + a.1 + a.2).sum();
    if sum == 0 && !has_filter && !stats.buckets.is_empty() {
        let n = stats.buckets.len().min(24);
        return (0..n)
            .map(|i| {
                let b = &stats.buckets[i * stats.buckets.len() / n];
                let (di, do_, dc) = fold_three_dims(b.dims);
                TrendBucket {
                    label: clean_bucket_label(&b.label, i),
                    input: di,
                    output: do_,
                    cache_read: dc,
                }
            })
            .collect();
    }
    (0..series_len)
        .map(|b| {
            let chrono_day = (b + 1) * span / series_len;
            let (di, do_, dc) = acc[b];
            TrendBucket {
                label: format!("{:02}日", chrono_day),
                input: di,
                output: do_,
                cache_read: dc,
            }
        })
        .collect()
}

type TokenBucketAcc = (u64, u64, u64);

#[inline]
pub(crate) fn wide_tick_target(plot_w: f32, n_labels: usize) -> usize {
    if n_labels == 0 {
        return 0;
    }
    ((plot_w / 44.0).round() as usize)
        .clamp(2, 12)
        .min(n_labels.max(1))
}

pub(crate) fn select_wide_ticks(labels: &[String], plot_x: f32, plot_w: f32) -> Vec<XTick> {
    let n = labels.len();
    if n == 0 {
        return Vec::new();
    }
    let plot_right = plot_x + plot_w.max(1.0);
    let target = wide_tick_target(plot_w, n);
    for k in (2..=target.max(2)).rev() {
        let k = k.min(n);
        let mut ticks = Vec::with_capacity(k);
        for j in 0..k {
            let idx = if k <= 1 {
                0
            } else {
                (j * (n - 1) + (k - 1) / 2) / (k - 1)
            };
            if ticks.last().is_some_and(|prev: &XTick| prev.index == idx) {
                continue;
            }
            let cx = plot_x + (idx as f32 + 0.5) * plot_w / n as f32;
            let w_dp = labels[idx].chars().count() as f32 * 6.2 + 4.0;
            let x_dp = if j == 0 {
                plot_x
            } else if j + 1 == k {
                (plot_right - w_dp).max(plot_x)
            } else {
                (cx - w_dp * 0.5).clamp(plot_x, (plot_right - w_dp).max(plot_x))
            };
            ticks.push(XTick {
                index: idx,
                label: labels[idx].clone(),
                x_dp,
                w_dp,
            });
        }
        let fits = ticks
            .windows(2)
            .all(|pair| pair[0].x_dp + pair[0].w_dp + 8.0 <= pair[1].x_dp)
            && ticks.first().is_none_or(|t| t.x_dp >= plot_x - 0.5)
            && ticks
                .last()
                .is_none_or(|t| t.x_dp + t.w_dp <= plot_right + 0.5);
        if ticks.len() >= 2 && fits {
            return ticks;
        }
        if n == 1 {
            break;
        }
    }
    if n == 1 {
        let w_dp = labels[0].chars().count() as f32 * 6.2 + 4.0;
        return vec![XTick {
            index: 0,
            label: labels[0].clone(),
            x_dp: (plot_x + (plot_w - w_dp) * 0.5).max(plot_x),
            w_dp,
        }];
    }
    let w0 = labels[0].chars().count() as f32 * 6.2 + 4.0;
    let w1 = labels[n - 1].chars().count() as f32 * 6.2 + 4.0;
    vec![
        XTick {
            index: 0,
            label: labels[0].clone(),
            x_dp: plot_x,
            w_dp: w0,
        },
        XTick {
            index: n - 1,
            label: labels[n - 1].clone(),
            x_dp: (plot_right - w1).max(plot_x + w0 + 8.0),
            w_dp: w1,
        },
    ]
}

#[inline]
pub(crate) fn trend_plot_geom(origin_x: f32, w: f32) -> (f32, f32) {
    (origin_x + 14.0, (w - 28.0).max(40.0))
}

#[inline]
pub(crate) fn trend_hover_bucket_index(
    hx: f32,
    plot_x: f32,
    plot_w: f32,
    n: usize,
) -> Option<usize> {
    if n == 0 || !hx.is_finite() || hx < plot_x || hx > plot_x + plot_w {
        return None;
    }
    let slot = plot_w / n as f32;
    Some((((hx - plot_x) / slot).floor() as isize).clamp(0, n as isize - 1) as usize)
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_bento_trend(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    buckets: &[TrendBucket],
    origin_x: f32,
    y: f32,
    w: f32,
    scale: f32,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
    hover_x_dp: Option<f32>,
    range: TokenRange,
) -> f32 {
    draw_bento_card(
        pm,
        origin_x,
        y,
        w,
        TREND_CARD_H_DP,
        scale,
        is_dark,
        pid,
        false,
        palette,
    );
    push_text(
        texts,
        "Token 用量趋势",
        origin_x + 14.0,
        y + 9.0,
        (w * 0.45).max(80.0),
        19.0,
        TextRole::TitleSemiBold,
        14.0,
        palette.text,
    );
    let c = crate::render::palette_presets::resolve_token_trend_colors(is_dark, pid);
    let legend_labels = ["输入", "输出", "缓存读"];
    let legend_w = 186.0_f32.min(w * 0.5);
    let mut lx = (origin_x + w - legend_w - 12.0).max(origin_x + w * 0.42);
    for (li, lbl) in legend_labels.iter().enumerate() {
        fill_circle(
            pm,
            (lx + 4.0) * scale,
            (y + 18.0) * scale,
            3.0 * scale,
            hex_color(c[li], 255),
        );
        push_text(
            texts,
            *lbl,
            lx + 11.0,
            y + 10.0,
            42.0,
            16.0,
            TextRole::BodyMedium,
            11.0,
            palette.text_secondary,
        );
        lx += 58.0;
    }

    let (plot_x, plot_w) = trend_plot_geom(origin_x, w);
    // D-28 3-category proportional micro-bar (`输入 / 输出 / 缓存读` ONLY).
    let (sum_in, sum_out, sum_cr) = buckets.iter().fold((0u64, 0u64, 0u64), |a, b| {
        (
            a.0.saturating_add(b.input),
            a.1.saturating_add(b.output),
            a.2.saturating_add(b.cache_read),
        )
    });
    let sum_3 = sum_in.saturating_add(sum_out).saturating_add(sum_cr);
    fill_rounded_rect(
        pm,
        plot_x * scale,
        (y + 30.0) * scale,
        plot_w * scale,
        4.0 * scale,
        2.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    if sum_3 > 0 {
        let mut mx = plot_x;
        for (val, hex) in [(sum_in, c[0]), (sum_out, c[1]), (sum_cr, c[2])] {
            let sw = (val as f64 / sum_3 as f64 * plot_w as f64) as f32;
            if sw > 0.5 {
                fill_rounded_rect(
                    pm,
                    mx * scale,
                    (y + 30.0) * scale,
                    sw * scale,
                    4.0 * scale,
                    1.5 * scale,
                    hex_color(hex, 255),
                );
                mx += sw;
            }
        }
    }
    let plot_y = y + 40.0;
    let plot_h = 130.0;
    let plot_bottom = plot_y + plot_h;
    fill_rounded_rect(
        pm,
        plot_x * scale,
        plot_bottom * scale,
        plot_w * scale,
        1.0 * scale,
        0.5 * scale,
        hex_color(palette.seam, 255),
    );

    let n = buckets.len();
    let max_total = buckets.iter().map(TrendBucket::total).max().unwrap_or(0);
    let denom = max_total.max(1) as f64;
    let mean = if n > 0 {
        buckets.iter().map(TrendBucket::total).sum::<u64>() as f64 / n as f64
    } else {
        0.0
    };

    if n == 0 || max_total == 0 {
        push_text(
            texts,
            if range == TokenRange::Session {
                "会话范围无分时趋势，累计用量见下方明细"
            } else {
                "当前范围暂无 Token 用量趋势数据"
            },
            plot_x,
            plot_y + 54.0,
            plot_w,
            18.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        return y + TREND_CARD_H_DP;
    }

    let slot = plot_w / n as f32;
    let bar_w = (slot * 0.68).clamp(2.0, 22.0);
    let hovered_bi = hover_x_dp.and_then(|hx| trend_hover_bucket_index(hx, plot_x, plot_w, n));
    for (i, b) in buckets.iter().enumerate() {
        let mut cur_bottom = plot_bottom;
        let segs = [(b.input, c[0]), (b.output, c[1]), (b.cache_read, c[2])];
        let bar_alpha: u8 = match hovered_bi {
            Some(bi) if bi != i => 148,
            _ => 255,
        };
        for (val, hex) in segs {
            let seg_h = (val as f64 / denom * plot_h as f64) as f32;
            if seg_h > 0.05 {
                let top = (cur_bottom - seg_h).max(plot_y);
                fill_rounded_rect(
                    pm,
                    (plot_x + i as f32 * slot + (slot - bar_w) * 0.5) * scale,
                    top * scale,
                    bar_w * scale,
                    (cur_bottom - top).max(0.5) * scale,
                    1.0 * scale,
                    hex_color(hex, bar_alpha),
                );
                cur_bottom = top;
            }
        }
        let col_x = plot_x + i as f32 * slot;
        hits.push(HitRegion {
            x: col_x,
            y: plot_y,
            w: slot,
            h: plot_h + 18.0,
            action: HitAction::None,
            tooltip: Some(vec![
                format!("时段 {}", b.label),
                format!(
                    "输入 {} · 输出 {}",
                    format_tokens_compact(b.input),
                    format_tokens_compact(b.output)
                ),
                format!(
                    "缓存读 {} · 合计 {}",
                    format_tokens_compact(b.cache_read),
                    format_tokens_compact(b.total())
                ),
            ]),
        });
    }

    if mean > 0.0 {
        let my = (plot_bottom - (mean / denom * plot_h as f64) as f32).clamp(plot_y, plot_bottom);
        draw_dashed_line(
            pm,
            plot_x * scale,
            my * scale,
            (plot_x + plot_w) * scale,
            my * scale,
            1.0 * scale,
            [RULE_DASH_DP[0] * scale, RULE_DASH_DP[1] * scale],
            hex_color(palette.accent, 235),
        );
        let mean_lbl = format!("均值 {}", format_tokens_compact(mean.round() as u64));
        let pill_w = (estimate_text_width_dp(&mean_lbl, 10.0) + 10.0).clamp(58.0, 140.0);
        let hdr_x = origin_x + w - legend_w - 12.0 - pill_w - 10.0;
        let (px, ly) = if hdr_x >= origin_x + 118.0 {
            (hdr_x, y + 11.0)
        } else {
            let py = if my - 19.0 >= plot_y + 2.0 {
                my - 19.0
            } else {
                (my + 4.0).min(plot_bottom - 16.0)
            };
            (plot_x + plot_w - pill_w - 4.0, py)
        };
        let sb = crate::render::surface_tokens::rgba_color(
            crate::render::surface_tokens::SoftMainTokens::resolve(is_dark).border,
        );
        fill_rounded_rect(
            pm,
            px * scale,
            ly * scale,
            pill_w * scale,
            14.0 * scale,
            3.0 * scale,
            hex_color(palette.card, 255),
        );
        stroke_rounded_rect(
            pm,
            px * scale,
            ly * scale,
            pill_w * scale,
            14.0 * scale,
            3.0 * scale,
            1.0,
            sb,
        );
        push_text(
            texts,
            mean_lbl,
            px + 5.0,
            ly,
            (pill_w - 8.0).max(20.0),
            13.0,
            TextRole::Numeric,
            10.0,
            palette.accent_link,
        );
    }

    let labels: Vec<String> = buckets.iter().map(|b| b.label.clone()).collect();
    for t in select_wide_ticks(&labels, plot_x, plot_w) {
        push_text(
            texts,
            t.label,
            t.x_dp,
            plot_bottom + 6.0,
            t.w_dp + 6.0,
            14.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
    }

    if let Some(bi) = hovered_bi {
        // Snap crosshair and tracking dot to exact center of hovered bar `bi`.
        let bar_cx = plot_x + (bi as f32 + 0.5) * slot;
        let b_total = buckets[bi].total() as f64 / denom * plot_h as f64;
        let cy = (plot_bottom - b_total as f32).clamp(plot_y, plot_bottom);
        stroke_line(
            pm,
            &[
                (bar_cx * scale, plot_y * scale),
                (bar_cx * scale, plot_bottom * scale),
            ],
            1.0 * scale,
            hex_color(palette.text_secondary, 220),
        );
        draw_dashed_line(
            pm,
            plot_x * scale,
            cy * scale,
            (plot_x + plot_w) * scale,
            cy * scale,
            1.0 * scale,
            [2.0 * scale, 2.0 * scale],
            hex_color(palette.accent, 210),
        );
        fill_circle(
            pm,
            bar_cx * scale,
            cy * scale,
            3.0 * scale,
            hex_color(c[0], 255),
        );
    }

    y + TREND_CARD_H_DP
}
