#![forbid(unsafe_code)]

//! Token Stats chart components (`ModelShareBar`, `FourSegmentTokenBar`,
//! `LiveTokenSparkline`, `CacheHitRingBadge`) extracted to keep `tab_tokens.rs <= 500 LOC`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::controls::{
    draw_segmented_bar, fit_dp, format_tokens_compact, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::render::canvas::{
    arc_path, draw_card, fill_circle, fill_rounded_rect, hex_color, rgb_color,
};
use crate::render::icons::stroke_line;
use crate::state::ViewState;
use crate::state_m3::{model_palette_slot, SparklineMode, TokenDims, TokenModelRow};
use crate::win32_sys::dwrite::TextRole;

pub(super) fn dim_palette(p: &SemanticPalette) -> [&'static str; 5] {
    [
        p.metered_official,
        p.metered_cache,
        p.metered_points,
        p.metered_estimate,
        p.metered_reasoning,
    ]
}

pub(super) fn model_palette(p: &SemanticPalette) -> [&'static str; 8] {
    [
        p.metered_official,
        p.metered_cache,
        p.metered_reasoning,
        p.metered_estimate,
        p.metered_points,
        p.accent_link,
        p.status_waiting_dot,
        p.status_error_dot,
    ]
}

/// Assign collision-free sequential color slots (`0..8`) across visible models.
pub(super) fn build_model_color_map<'a>(
    models: &[&'a TokenModelRow],
) -> std::collections::HashMap<&'a str, usize> {
    let mut map = std::collections::HashMap::with_capacity(models.len());
    for (i, m) in models.iter().enumerate() {
        map.insert(m.model_key.as_str(), i % 8);
    }
    map
}

/// Saturating subtraction of `session_baseline` snapshot from current `TokenDims`.
pub(super) fn subtract_token_baseline(cur: TokenDims, base: Option<&TokenDims>) -> TokenDims {
    let Some(b) = base else {
        return cur;
    };
    TokenDims {
        input: cur.input.saturating_sub(b.input),
        cache_read: cur.cache_read.saturating_sub(b.cache_read),
        cache_write: cur.cache_write.saturating_sub(b.cache_write),
        pure_output: cur.pure_output.saturating_sub(b.pure_output),
        reasoning: cur.reasoning.saturating_sub(b.reasoning),
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn render_model_share_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    models: &[&TokenModelRow],
    sum: TokenDims,
    ts: &TokensTabState,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let dim_cols = dim_palette(palette);
    let mod_cols = model_palette(palette);
    let share_card_h = 84.0_f32;
    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        share_card_h * scale,
        12.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    push_text(
        texts,
        "模型占比与 5 维构成",
        origin_x + 12.0,
        y + 8.0,
        200.0,
        16.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    let bar_x = origin_x + 12.0;
    let bar_w = content_w - 24.0;
    fill_rounded_rect(
        pm,
        bar_x * scale,
        (y + 29.0) * scale,
        bar_w * scale,
        10.0 * scale,
        5.0 * scale,
        hex_color(palette.trough, 255),
    );
    let shown: Vec<&TokenModelRow> = models.iter().copied().take(6).collect();
    let color_map = build_model_color_map(&shown);
    let total_shown: u64 = shown.iter().map(|m| m.dims.total()).sum();
    let widths = compute_share_bar_widths(
        &shown.iter().map(|m| m.dims.total()).collect::<Vec<_>>(),
        bar_w,
    );
    let _ = sum;
    let mut sx = bar_x;
    for (m, sw) in shown.into_iter().zip(widths) {
        if sw <= 0.1 {
            continue;
        }
        let frac = if total_shown == 0 {
            0.0
        } else {
            (m.dims.total() as f32 / total_shown as f32).clamp(0.0, 1.0)
        };
        let is_dimmed = ts
            .model_filter
            .as_deref()
            .is_some_and(|f| f != m.model_key.as_str());
        let alpha = if is_dimmed { 96 } else { 255 };
        let slot = color_map
            .get(m.model_key.as_str())
            .copied()
            .unwrap_or_else(|| model_palette_slot(&m.model_key));
        let col = mod_cols[slot];
        fill_rounded_rect(
            pm,
            sx * scale,
            (y + 29.0) * scale,
            sw * scale,
            10.0 * scale,
            3.0 * scale,
            hex_color(col, alpha),
        );
        let next_filter = if ts.model_filter.as_deref() == Some(m.model_key.as_str()) {
            None
        } else {
            Some(m.model_key.clone())
        };
        hits.push(HitRegion {
            x: sx,
            y: y + 27.0,
            w: sw,
            h: 14.0,
            action: HitAction::SelectTokenModel(next_filter),
            tooltip: Some(vec![
                m.display_name.clone(),
                format!(
                    "{} Tokens ({:.1}%)",
                    format_tokens_compact(m.dims.total()),
                    frac * 100.0
                ),
            ]),
        });
        sx += sw;
    }

    let lcols = if content_w >= 420.0 { 3usize } else { 2usize };
    let lcol_w = bar_w / lcols as f32;
    for (i, m) in models.iter().take(6).enumerate() {
        let lx = bar_x + (i % lcols) as f32 * lcol_w;
        let ly = y + 44.0 + (i / lcols) as f32 * 14.0;
        let slot = color_map
            .get(m.model_key.as_str())
            .copied()
            .unwrap_or_else(|| model_palette_slot(&m.model_key));
        let col = mod_cols[slot];
        fill_circle(
            pm,
            (lx + 4.0) * scale,
            (ly + 6.0) * scale,
            3.5 * scale,
            hex_color(col, 255),
        );
        push_text(
            texts,
            fit_dp(&m.display_name, lcol_w - 16.0, 10.5),
            lx + 11.0,
            ly,
            lcol_w - 14.0,
            14.0,
            TextRole::Body,
            10.5,
            palette.text_secondary,
        );
        let next_filter = if ts.model_filter.as_deref() == Some(m.model_key.as_str()) {
            None
        } else {
            Some(m.model_key.clone())
        };
        hits.push(HitRegion {
            x: lx,
            y: ly,
            w: lcol_w - 4.0,
            h: 14.0,
            action: HitAction::SelectTokenModel(next_filter),
            tooltip: None,
        });
    }
    draw_four_segment_bar(
        pm,
        bar_x,
        y + 72.0,
        bar_w,
        8.0,
        sum,
        scale,
        &dim_cols,
        palette,
    );
    share_card_h + 10.0
}

#[allow(clippy::too_many_arguments)]
pub(super) fn render_sparkline_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ts: &TokensTabState,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let dim_cols = dim_palette(palette);
    let mod_cols = model_palette(palette);
    let spark_h = 136.0_f32;
    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        spark_h * scale,
        12.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    push_text(
        texts,
        "实时 Token 趋势",
        origin_x + 12.0,
        y + 8.0,
        140.0,
        16.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x + content_w - 126.0,
        y + 5.0,
        114.0,
        22.0,
        6.0,
        scale,
        &[
            (
                "按维度",
                HitAction::ToggleSparklineMode(SparklineMode::Dimension),
            ),
            (
                "按模型",
                HitAction::ToggleSparklineMode(SparklineMode::Model),
            ),
        ],
        if ts.sparkline_mode == SparklineMode::Dimension {
            0
        } else {
            1
        },
        None,
        palette,
    );
    if let Some(m3) = state.m3.as_ref() {
        let plot_x = origin_x + 6.0;
        let plot_y = y + 32.0;
        let plot_w = content_w - 12.0;
        let plot_h = 104.0 - 24.0;
        let n = m3.token_stats.buckets.len().max(1);
        let active_models = ts.filtered_models_for_stats(&m3.token_stats);
        let color_map = build_model_color_map(&active_models);
        let has_filter = ts.source_id != "all" || ts.model_filter.is_some();
        let active_keys: std::collections::HashSet<&str> =
            active_models.iter().map(|m| m.model_key.as_str()).collect();
        let total_raw: u64 = m3.token_stats.models.iter().map(|m| m.dims.total()).sum();
        let total_base: u64 = if ts.session_baseline.is_empty() {
            0
        } else {
            m3.token_stats
                .models
                .iter()
                .map(|m| {
                    subtract_token_baseline(m.dims, ts.session_baseline.get(&m.model_key)).total()
                })
                .sum()
        };
        let base_ratio = if !ts.session_baseline.is_empty() && total_raw > 0 {
            (total_base as f32 / total_raw as f32).clamp(0.0, 1.0)
        } else {
            1.0
        };
        let bucket_scale = |b: &crate::state_m3::SparklineBucket| -> u64 {
            let raw = if has_filter {
                b.by_model
                    .iter()
                    .filter(|(mk, _)| active_keys.contains(mk.as_str()))
                    .map(|(_, v)| *v)
                    .sum::<u64>()
            } else {
                b.dims.total()
            };
            (raw as f32 * base_ratio).round() as u64
        };
        let max_v = m3
            .token_stats
            .buckets
            .iter()
            .map(bucket_scale)
            .max()
            .unwrap_or(1)
            .max(1) as f32;
        let step = plot_w / n as f32;
        let gap_b = if step <= 2.0 {
            0.0
        } else {
            (step * 0.22).clamp(1.0, 4.0)
        };
        let bw = (step - gap_b).max(1.0);
        for (i, b) in m3.token_stats.buckets.iter().enumerate() {
            let bx = plot_x + i as f32 * step;
            let mut cur_y = plot_y + plot_h;
            let b_raw_tot = b.dims.total().max(1) as f32;
            let filt_ratio = if has_filter {
                bucket_scale(b) as f32 / b_raw_tot
            } else {
                base_ratio
            };
            match ts.sparkline_mode {
                SparklineMode::Dimension => {
                    let vals = [
                        b.dims.input,
                        b.dims.cache_read,
                        b.dims.cache_write,
                        b.dims.pure_output,
                        b.dims.reasoning,
                    ];
                    for (di, v) in vals.into_iter().enumerate() {
                        let sh = ((v as f32 * filt_ratio) / max_v) * plot_h;
                        if sh >= 0.5 {
                            cur_y -= sh;
                            fill_rounded_rect(
                                pm,
                                bx * scale,
                                cur_y * scale,
                                bw * scale,
                                sh * scale,
                                1.5 * scale,
                                hex_color(dim_cols[di], 255),
                            );
                        }
                    }
                }
                SparklineMode::Model => {
                    for (mk, v) in &b.by_model {
                        if has_filter && !active_keys.contains(mk.as_str()) {
                            continue;
                        }
                        let sh = ((*v as f32 * base_ratio) / max_v) * plot_h;
                        if sh >= 0.5 {
                            cur_y -= sh;
                            let slot = color_map
                                .get(mk.as_str())
                                .copied()
                                .unwrap_or_else(|| model_palette_slot(mk));
                            fill_rounded_rect(
                                pm,
                                bx * scale,
                                cur_y * scale,
                                bw * scale,
                                sh * scale,
                                1.5 * scale,
                                hex_color(mod_cols[slot], 255),
                            );
                        }
                    }
                }
            }
            let is_last = i + 1 == n;
            let show_tick = i == 0 || is_last || (i % 4 == 0 && i + 2 < n);
            if show_tick {
                let lx = if is_last { (bx - 24.0).max(plot_x) } else { bx };
                push_text(
                    texts,
                    &b.label,
                    lx,
                    plot_y + plot_h + 3.0,
                    36.0,
                    14.0,
                    TextRole::Numeric,
                    10.0,
                    palette.muted,
                );
            }
            hits.push(HitRegion {
                x: bx,
                y: plot_y,
                w: step,
                h: plot_h,
                action: HitAction::None,
                tooltip: Some(vec![
                    b.label.clone(),
                    format!("总计 {} Tokens", format_tokens_compact(b.dims.total())),
                    format!(
                        "输入 {} · 缓存读 {}",
                        format_tokens_compact(b.dims.input),
                        format_tokens_compact(b.dims.cache_read)
                    ),
                ]),
            });
        }
        if let Some(hx) = ts.hover_x_dp {
            if hx >= plot_x && hx <= plot_x + plot_w {
                let bg = parse_hex_rgb(palette.card).unwrap_or((37, 40, 48));
                let acc = parse_hex_rgb(palette.accent).unwrap_or((64, 156, 255));
                stroke_line(
                    pm,
                    &[
                        (hx * scale, plot_y * scale),
                        (hx * scale, (plot_y + plot_h) * scale),
                    ],
                    1.0,
                    rgb_color(mix_rgb(bg, acc, 0.65), 255),
                );
            }
        }
    }
    spark_h + 10.0
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_four_segment_bar(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    dims: TokenDims,
    scale: f32,
    colors: &[&str; 5],
    palette: &SemanticPalette,
) {
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        (h * 0.5) * scale,
        hex_color(palette.trough, 255),
    );
    let total = dims.total().max(1) as f32;
    let vals = [
        dims.input,
        dims.cache_read,
        dims.cache_write,
        dims.pure_output,
        dims.reasoning,
    ];
    let mut sx = x;
    for (i, v) in vals.into_iter().enumerate() {
        if v == 0 {
            continue;
        }
        let sw = (v as f32 / total * w).max(1.5).min((x + w - sx).max(0.0));
        fill_rounded_rect(
            pm,
            sx * scale,
            y * scale,
            sw * scale,
            h * scale,
            2.0 * scale,
            hex_color(colors[i], 255),
        );
        sx += sw;
    }
}

pub(super) fn draw_cache_hit_ring(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    dia: f32,
    stroke_w: f32,
    pct: f64,
    palette: &SemanticPalette,
) {
    let r = (dia - stroke_w) * 0.5;
    let mut paint = tiny_skia::Paint {
        anti_alias: true,
        ..tiny_skia::Paint::default()
    };
    let stroke = tiny_skia::Stroke {
        width: stroke_w,
        line_cap: tiny_skia::LineCap::Round,
        ..tiny_skia::Stroke::default()
    };
    if let Some(bg) = arc_path(cx, cy, r, 0.0, 359.8) {
        paint.set_color(hex_color(palette.trough, 255));
        pm.stroke_path(&bg, &paint, &stroke, tiny_skia::Transform::identity(), None);
    }
    let sweep = (pct.clamp(0.0, 100.0) * 3.598) as f32;
    if sweep > 1.0 {
        if let Some(fg) = arc_path(cx, cy, r, -90.0, sweep) {
            paint.set_color(hex_color(palette.metered_cache, 255));
            pm.stroke_path(&fg, &paint, &stroke, tiny_skia::Transform::identity(), None);
        }
    }
}

/// Compute clamped segment widths so summed widths NEVER exceed `bar_w`
/// even under skewed ratios or single-model filters.
pub fn compute_share_bar_widths(totals: &[u64], bar_w: f32) -> Vec<f32> {
    if totals.is_empty() || bar_w <= 0.0 {
        return Vec::new();
    }
    let sum: u64 = totals.iter().copied().sum();
    if sum == 0 {
        return vec![0.0; totals.len()];
    }
    let mut out = Vec::with_capacity(totals.len());
    let mut used = 0.0_f32;
    for &t in totals {
        let frac = (t as f32 / sum as f32).clamp(0.0, 1.0);
        let remain = (bar_w - used).max(0.0);
        let w = (frac * bar_w).clamp(0.0, remain);
        out.push(w);
        used += w;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn share_bar_widths_never_exceed_bar_w() {
        let bar_w = 300.0_f32;
        let single = compute_share_bar_widths(&[500], bar_w);
        assert_eq!(single.len(), 1);
        assert!((single[0] - bar_w).abs() < 0.01);

        let skewed = compute_share_bar_widths(&[1_000_000, 1, 1, 1, 1, 1], bar_w);
        let sum: f32 = skewed.iter().sum();
        assert!(sum <= bar_w + 0.001, "sum {sum} exceeded bar_w {bar_w}");

        let empty = compute_share_bar_widths(&[], bar_w);
        assert!(empty.is_empty());

        let zeros = compute_share_bar_widths(&[0, 0], bar_w);
        assert_eq!(zeros, vec![0.0, 0.0]);
    }
}
