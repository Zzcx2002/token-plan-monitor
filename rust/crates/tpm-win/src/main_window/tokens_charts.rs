#![forbid(unsafe_code)]

//! Token Stats chart components (`ModelShareBar`, `FourSegmentTokenBar`,
//! `LiveTokenSparkline`, `CacheHitRingBadge`) extracted to keep `tab_tokens.rs <= 500 LOC`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::controls::{
    draw_segmented_bar, fit_dp, format_tokens_compact, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
pub(super) use crate::main_window::tokens_legends::{
    draw_cache_hit_ring, draw_dim_legend, draw_four_segment_bar,
};
use crate::render::canvas::{draw_card, fill_circle, fill_rounded_rect, hex_color, rgb_color};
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

pub(super) use crate::main_window::tokens_share::render_model_share_card;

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
    let spark_h = 152.0_f32;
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
        let all_buckets = m3.token_stats.buckets.as_slice();
        let keep_n = match ts.range {
            crate::state_m3::TokenRange::Today => 1,
            crate::state_m3::TokenRange::Days7 => 7,
            crate::state_m3::TokenRange::Days30 => 30,
            crate::state_m3::TokenRange::Days90 => 90,
            crate::state_m3::TokenRange::Session => all_buckets.len(),
        };
        let buckets = &all_buckets[all_buckets.len().saturating_sub(keep_n)..];
        let n = buckets.len().max(1);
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
            let raw = if has_filter
                || (ts.sparkline_mode == SparklineMode::Model && !b.by_model.is_empty())
            {
                b.by_model
                    .iter()
                    .filter(|(mk, _)| !has_filter || active_keys.contains(mk.as_str()))
                    .map(|(_, v)| *v)
                    .sum::<u64>()
            } else {
                b.dims.total()
            };
            (raw as f32 * base_ratio).round() as u64
        };
        let max_v = buckets.iter().map(bucket_scale).max().unwrap_or(1).max(1) as f32;
        // Baseline + dashed 50% reference line
        stroke_line(
            pm,
            &[
                (plot_x * scale, (plot_y + plot_h) * scale),
                ((plot_x + plot_w) * scale, (plot_y + plot_h) * scale),
            ],
            1.0,
            hex_color(palette.chart_grid, 255),
        );
        crate::main_window::controls::draw_dashed_line(
            pm,
            plot_x * scale,
            (plot_y + plot_h * 0.5) * scale,
            (plot_x + plot_w) * scale,
            (plot_y + plot_h * 0.5) * scale,
            1.0,
            [3.0 * scale, 3.0 * scale],
            hex_color(palette.chart_grid, 255),
        );
        let step = plot_w / n as f32;
        let gap_b = if step <= 2.0 {
            0.0
        } else {
            (step * 0.22).clamp(1.0, 4.0)
        };
        let bw = (step - gap_b).max(1.0);
        for (i, b) in buckets.iter().enumerate() {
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
        // Top-left backed max_txt pill
        let max_txt = format_tokens_compact(max_v as u64);
        let mw =
            (crate::main_window::controls::estimate_text_width_dp(&max_txt, 9.5) + 10.0).max(28.0);
        fill_rounded_rect(
            pm,
            (plot_x + 2.0) * scale,
            (plot_y + 2.0) * scale,
            mw * scale,
            15.0 * scale,
            4.0 * scale,
            hex_color(palette.well_inset, 230),
        );
        push_text(
            texts,
            max_txt,
            plot_x + 7.0,
            plot_y + 3.0,
            mw - 6.0,
            13.0,
            TextRole::Numeric,
            9.5,
            palette.muted,
        );
        // Non-overlapping adaptive X ticks
        let labels: Vec<String> = buckets.iter().map(|b| b.label.clone()).collect();
        let ticks = crate::main_window::tab_tokens::chart_axis::select_non_overlapping_x_ticks(
            &labels,
            plot_x,
            plot_w,
            9.5,
            crate::main_window::tab_tokens::chart_axis::DEFAULT_MIN_EDGE_GAP_DP,
        );
        for tk in ticks {
            push_text(
                texts,
                tk.label,
                tk.x_dp,
                plot_y + plot_h + 3.0,
                tk.w_dp + 4.0,
                14.0,
                TextRole::Numeric,
                9.5,
                palette.muted,
            );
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
        if ts.sparkline_mode == SparklineMode::Dimension {
            draw_dim_legend(
                pm,
                texts,
                origin_x + 12.0,
                plot_y + plot_h + 19.0,
                content_w - 24.0,
                scale,
                &dim_cols,
                palette,
            );
        } else {
            let mut lx = origin_x + 12.0;
            let ly = plot_y + plot_h + 19.0;
            let max_lx = origin_x + content_w - 12.0;
            let shown = active_models.len().min(4);
            for m in active_models.iter().take(shown) {
                let slot = color_map
                    .get(m.model_key.as_str())
                    .copied()
                    .unwrap_or_else(|| model_palette_slot(&m.model_key));
                let lbl = fit_dp(&m.display_name, 92.0, 9.5);
                let lw = crate::main_window::controls::estimate_text_width_dp(&lbl, 9.5);
                if lx + 12.0 + lw > max_lx {
                    break;
                }
                fill_circle(
                    pm,
                    (lx + 3.5) * scale,
                    (ly + 6.5) * scale,
                    3.0 * scale,
                    hex_color(mod_cols[slot], 255),
                );
                push_text(
                    texts,
                    lbl,
                    lx + 10.0,
                    ly,
                    lw + 4.0,
                    13.0,
                    TextRole::SubheadLatin,
                    9.5,
                    palette.muted,
                );
                lx += 16.0 + lw;
            }
            if active_models.len() > shown {
                let extra = format!("+{}", active_models.len() - shown);
                let ew = crate::main_window::controls::estimate_text_width_dp(&extra, 9.5);
                if lx + ew <= max_lx {
                    push_text(
                        texts,
                        extra,
                        lx,
                        ly,
                        ew + 4.0,
                        13.0,
                        TextRole::Numeric,
                        9.5,
                        palette.muted,
                    );
                }
            }
        }
    }
    spark_h + 10.0
}
