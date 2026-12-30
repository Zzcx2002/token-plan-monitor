#![forbid(unsafe_code)]

//! Token Stats chart components (`ModelShareBar`, `FourSegmentTokenBar`,
//! `LiveTokenSparkline`, `CacheHitRingBadge`) extracted to keep `tab_tokens.rs <= 500 LOC`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::controls::{
    draw_segmented_bar, fit_dp, format_tokens_compact, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
pub(super) use crate::main_window::tokens_legends::{draw_cache_hit_ring, fold_three_dims};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, rgb_color};
use crate::render::icons::stroke_line;
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::state::ViewState;
use crate::state_m3::{model_palette_slot, SparklineMode, TokenDims, TokenModelRow};
use crate::win32_sys::dwrite::TextRole;

pub(super) fn dim_palette(p: &SemanticPalette) -> [&'static str; 3] {
    [p.metered_official, p.metered_estimate, p.metered_cache]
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
#[inline(never)]
pub(super) fn render_sparkline_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ts: &TokensTabState,
    icons: &BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    y: f32,
    content_w: f32,
    body_y: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let dim_cols = dim_palette(palette);
    let mod_cols = model_palette(palette);
    let plot_x = origin_x + 6.0;
    let plot_y = y + 44.0;
    let plot_w = content_w - 12.0;
    let plot_h = 72.0;
    // Pre-layout adaptive multi-row flex-wrap model legend (max 2 rows + "+N" overflow badge).
    let active_models = state
        .m3
        .as_ref()
        .map(|m| ts.filtered_models_for_stats(&m.token_stats))
        .unwrap_or_default();
    let mut legend_items: Vec<(f32, f32, f32, String, &str, &str)> = Vec::new();
    let mut overflow_badge: Option<(f32, f32, f32, String)> = None;
    let mut legend_rows = 1usize;
    if ts.sparkline_mode == SparklineMode::Model && !active_models.is_empty() {
        let color_map = build_model_color_map(&active_models);
        let row_h = 15.0_f32;
        let max_rows = 2usize;
        let base_lx = origin_x + 12.0;
        let base_ly = plot_y + plot_h + 19.0;
        let max_lx = origin_x + content_w - 12.0;
        let mut lx = base_lx;
        let mut ly = base_ly;
        let mut row = 0usize;
        let mut placed = 0usize;
        for m in &active_models {
            let slot = color_map
                .get(m.model_key.as_str())
                .copied()
                .unwrap_or_else(|| model_palette_slot(&m.model_key));
            let lbl = fit_dp(&m.display_name, (plot_w * 0.48).clamp(96.0, 140.0), 10.0);
            let lw = crate::main_window::controls::estimate_text_width_dp(&lbl, 10.0);
            let item_w = 24.0 + lw + 4.0;
            if lx > base_lx && lx + item_w > max_lx {
                if row + 1 >= max_rows {
                    break;
                }
                row += 1;
                lx = base_lx;
                ly += row_h;
            }
            legend_items.push((lx, ly, lw, lbl, mod_cols[slot], m.brand_id.as_str()));
            lx += item_w + 6.0;
            placed += 1;
        }
        if active_models.len() > placed {
            let extra = format!("+{}", active_models.len() - placed);
            let ew = crate::main_window::controls::estimate_text_width_dp(&extra, 10.0);
            if lx + ew + 4.0 > max_lx && !legend_items.is_empty() {
                if let Some((last_x, last_y, ..)) = legend_items.pop() {
                    let next_extra = format!("+{}", active_models.len() - (placed - 1));
                    let next_ew =
                        crate::main_window::controls::estimate_text_width_dp(&next_extra, 10.0);
                    overflow_badge = Some((last_x, last_y, next_ew, next_extra));
                }
            } else {
                overflow_badge = Some((lx, ly, ew, extra));
            }
        }
        legend_rows = row + 1;
    }
    let spark_h = 160.0_f32 + (legend_rows.saturating_sub(1) as f32) * 15.0;
    let mut flow = crate::render::layout_kit::VFlow::new(y, body_y - 1.0, viewport_bottom);
    if flow.alloc(spark_h, 10.0).is_none() {
        return spark_h + 10.0;
    }
    crate::main_window::controls::draw_inset_group_card(
        pm, origin_x, y, content_w, spark_h, scale, palette,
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
        26.0,
        8.0,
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
        None,
        palette,
    );
    if let Some(m3) = state.m3.as_ref() {
        let all_buckets = m3.token_stats.buckets.as_slice();
        let keep_n = match ts.range {
            crate::state_m3::TokenRange::Today => {
                if all_buckets.iter().any(|b| b.label.contains(':')) {
                    all_buckets.len().min(24)
                } else {
                    1
                }
            }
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
        let is_session = ts.range == crate::state_m3::TokenRange::Session;
        let total_raw: u64 = m3.token_stats.models.iter().map(|m| m.dims.total()).sum();
        let total_base: u64 = if !is_session || ts.session_baseline.is_empty() {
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
        let base_ratio = if is_session && !ts.session_baseline.is_empty() && total_raw > 0 {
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
        let bw = if n == 1 {
            (plot_w * 0.25).clamp(24.0, 48.0)
        } else {
            (step - gap_b).max(1.0)
        };
        for (i, b) in buckets.iter().enumerate() {
            let bx = if n == 1 {
                plot_x + (plot_w - bw) * 0.5
            } else {
                plot_x + i as f32 * step
            };
            let mut cur_y = plot_y + plot_h;
            let b_raw_tot = b.dims.total().max(1) as f32;
            let filt_ratio = if has_filter {
                bucket_scale(b) as f32 / b_raw_tot
            } else {
                base_ratio
            };
            let (d_in, d_out, d_cr) = fold_three_dims(b.dims);
            match ts.sparkline_mode {
                SparklineMode::Dimension => {
                    let vals = [d_in, d_out, d_cr];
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
                w: if n == 1 { bw } else { step },
                h: plot_h,
                action: HitAction::None,
                tooltip: Some(vec![
                    b.label.clone(),
                    format!("总计 {} Token", format_tokens_compact(b.dims.total())),
                    format!(
                        "输入 {} · 输出 {} · 缓存读 {}",
                        format_tokens_compact(d_in),
                        format_tokens_compact(d_out),
                        format_tokens_compact(d_cr)
                    ),
                ]),
            });
        }
        // Top-left backed max_txt pill anchored clear of centered single bucket bar.
        let max_txt = format_tokens_compact(max_v as u64);
        let mw =
            (crate::main_window::controls::estimate_text_width_dp(&max_txt, 10.0) + 10.0).max(28.0);
        let pill_x = plot_x + 2.0;
        let pill_y = y + 27.0;
        fill_rounded_rect(
            pm,
            pill_x * scale,
            pill_y * scale,
            mw * scale,
            14.0 * scale,
            4.0 * scale,
            hex_color(palette.well_inset, 238),
        );
        push_text(
            texts,
            max_txt,
            pill_x + 5.0,
            pill_y + 0.5,
            mw - 6.0,
            13.0,
            TextRole::Numeric,
            10.0,
            palette.muted,
        );
        // Non-overlapping adaptive X ticks
        let labels: Vec<String> = buckets.iter().map(|b| b.label.clone()).collect();
        let ticks = crate::main_window::tab_tokens::chart_axis::select_non_overlapping_x_ticks(
            &labels,
            plot_x,
            plot_w,
            10.0,
            crate::main_window::tab_tokens::chart_axis::DEFAULT_MIN_EDGE_GAP_DP,
        );
        for tk in ticks {
            push_text(
                texts,
                tk.label,
                tk.x_dp,
                plot_y + plot_h + 3.0,
                tk.w_dp + 4.0,
                15.0,
                TextRole::Numeric,
                10.0,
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
        // Dimension legend lives once in `render_model_share_card` (no duplicate row).
        // Model mode renders true multi-row flex-wrapped items with 12dp brand icons + "+N" badge.
        if ts.sparkline_mode == SparklineMode::Model {
            for (lx, ly, lw, lbl, col_hex, brand_id) in legend_items {
                fill_rounded_rect(
                    pm,
                    lx * scale,
                    (ly + 3.0) * scale,
                    4.0 * scale,
                    7.0 * scale,
                    2.0 * scale,
                    hex_color(col_hex, 255),
                );
                draw_resolved_icon_dp(
                    pm,
                    icons,
                    IconRef::resolve(brand_id),
                    lx + 9.0,
                    ly + 0.5,
                    12.0,
                    scale,
                    is_dark,
                );
                push_text(
                    texts,
                    lbl,
                    lx + 24.0,
                    ly,
                    lw + 4.0,
                    15.0,
                    TextRole::SubheadLatin,
                    10.0,
                    palette.muted,
                );
            }
            if let Some((ox, oy, ow, extra)) = overflow_badge {
                fill_rounded_rect(
                    pm,
                    ox * scale,
                    oy * scale,
                    (ow + 6.0) * scale,
                    15.0 * scale,
                    4.0 * scale,
                    hex_color(palette.well_inset, 255),
                );
                push_text(
                    texts,
                    extra,
                    ox + 3.0,
                    oy,
                    ow + 4.0,
                    15.0,
                    TextRole::Numeric,
                    10.0,
                    palette.muted,
                );
            }
        }
    }
    spark_h + 10.0
}
