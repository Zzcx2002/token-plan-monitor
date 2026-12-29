#![forbid(unsafe_code)]

//! `MeteredChartCanvas` (`cost` official solid vs estimated dashed box + optional daily budget,
//! `tokens` 4-layer stacked, `cache_rate` area + line + 3dp dots, Y/X axis ticks, budget label,
//! hover `(2,2)` dashed crosshair & tooltips for ALL 3 metrics).

use tiny_skia::{FillRule, LineCap, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_dashed_line, draw_dashed_rounded_rect, draw_inset_group_card, format_tokens_compact,
    push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_history::{HistoryTabState, PLOT_HEIGHT_DP};
use crate::render::canvas::{fill_circle, fill_rounded_rect, hex_color};
use crate::render::icons::stroke_line;
use crate::state_m3::{HistoryViewData, MeteredHistoryPoint, MeteredMetric};
use crate::win32_sys::dwrite::TextRole;

/// Compute responsive Metered History bar width clamped to `[3.0, 52.0]` dp.
pub(crate) fn metered_history_bar_w(plot_w: f32, n: usize) -> f32 {
    (plot_w / n.max(1) as f32 * 0.66).clamp(3.0, 52.0)
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_metered_chart(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    history: &HistoryViewData,
    pts: &[&MeteredHistoryPoint],
    ht: &HistoryTabState,
    usd_to_cny_rate: Option<rust_decimal::Decimal>,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let chart_h = PLOT_HEIGHT_DP + 38.0;
    draw_inset_group_card(pm, origin_x, y, content_w, chart_h, scale, palette);
    let plot_x = origin_x + 44.0;
    let plot_y = y + 12.0;
    let plot_w = (content_w - 58.0).max(80.0);
    let plot_h = PLOT_HEIGHT_DP;
    let n = pts.len().max(1);
    let step = plot_w / n as f32;
    let bar_w = metered_history_bar_w(plot_w, n);
    let (fx_one, sym, fx_approx) =
        crate::main_window::tab_tokens::chart_axis::convert_display_amount_with_rate(
            rust_decimal::Decimal::ONE,
            &history.currency_symbol,
            ht.currency_usd,
            usd_to_cny_rate,
        );
    let fx_f64 = fx_one.to_string().parse::<f64>().unwrap_or(1.0);
    let approx_pfx = if fx_approx { "≈" } else { "" };

    for frac in [0.0_f32, 0.5, 1.0] {
        let gy = plot_y + plot_h * (1.0 - frac);
        stroke_line(
            pm,
            &[
                (plot_x * scale, gy * scale),
                ((plot_x + plot_w) * scale, gy * scale),
            ],
            1.0,
            hex_color(palette.chart_grid, 255),
        );
    }

    let y_tick = |frac: f32, label: String, texts: &mut Vec<TextBufItem>| {
        let gy = plot_y + plot_h * (1.0 - frac);
        push_text(
            texts,
            label,
            origin_x + 4.0,
            gy - 6.0,
            38.0,
            12.0,
            TextRole::Numeric,
            10.0,
            palette.muted,
        );
    };

    match ht.metric {
        MeteredMetric::Cost => {
            let conv_budget = history.daily_budget.map(|b| b * fx_f64);
            let max_c = pts
                .iter()
                .map(|p| p.cost * fx_f64)
                .chain(conv_budget.filter(|&b| b > 0.0))
                .fold(1.0_f64, f64::max) as f32;
            y_tick(0.0, format!("{approx_pfx}{sym}0"), texts);
            y_tick(0.5, format!("{approx_pfx}{sym}{:.1}", max_c * 0.5), texts);
            y_tick(1.0, format!("{approx_pfx}{sym}{:.1}", max_c), texts);
            for (i, p) in pts.iter().enumerate() {
                let bh = ((p.cost * fx_f64) as f32 / max_c * plot_h).max(2.0);
                let bx = plot_x + i as f32 * step + (step - bar_w) * 0.5;
                let by = plot_y + plot_h - bh;
                if p.is_official {
                    fill_rounded_rect(
                        pm,
                        bx * scale,
                        by * scale,
                        bar_w * scale,
                        bh * scale,
                        2.0 * scale,
                        hex_color(palette.metered_official, 255),
                    );
                } else {
                    draw_dashed_rounded_rect(
                        pm,
                        bx * scale,
                        by * scale,
                        bar_w * scale,
                        bh * scale,
                        2.0 * scale,
                        1.0,
                        [3.0 * scale, 2.0 * scale],
                        hex_color(palette.metered_estimate_tint, 255),
                        hex_color(palette.metered_estimate, 255),
                    );
                }
                hits.push(HitRegion {
                    x: plot_x + i as f32 * step,
                    y: plot_y,
                    w: step,
                    h: plot_h,
                    action: HitAction::None,
                    tooltip: Some(vec![
                        p.bucket.clone(),
                        format!(
                            "{} · {}",
                            if p.is_official {
                                "官方账单"
                            } else {
                                "实时估算"
                            },
                            crate::main_window::tab_tokens::chart_axis::format_display_cost_with_rate(
                                p.cost_dec,
                                &history.currency_symbol,
                                ht.currency_usd,
                                !p.is_official,
                                usd_to_cny_rate,
                            )
                        ),
                    ]),
                });
            }
            if let Some(budget) = conv_budget.filter(|&b| b > 0.0) {
                let by = plot_y + plot_h * (1.0 - (budget as f32 / max_c).clamp(0.0, 1.0));
                draw_dashed_line(
                    pm,
                    plot_x * scale,
                    by * scale,
                    (plot_x + plot_w) * scale,
                    by * scale,
                    1.0,
                    [4.0 * scale, 3.0 * scale],
                    hex_color(palette.warning, 255),
                );
                let budget_lbl = format!("日预算 {approx_pfx}{sym}{budget:.0}");
                let budget_w =
                    (crate::main_window::controls::estimate_text_width_dp(&budget_lbl, 10.0) + 8.0)
                        .clamp(58.0, 128.0);
                let budget_ly = if by - 19.0 >= plot_y + 2.0 {
                    by - 19.0
                } else {
                    (by + 4.0).min(plot_y + plot_h - 16.0)
                };
                fill_rounded_rect(
                    pm,
                    (plot_x + 4.0) * scale,
                    budget_ly * scale,
                    budget_w * scale,
                    14.0 * scale,
                    3.0 * scale,
                    hex_color(palette.card, 255),
                );
                push_text(
                    texts,
                    budget_lbl,
                    plot_x + 8.0,
                    budget_ly,
                    budget_w - 4.0,
                    13.0,
                    TextRole::Numeric,
                    10.0,
                    palette.warning,
                );
            }
        }
        MeteredMetric::Tokens => {
            let max_t = pts.iter().map(|p| p.dims.total()).max().unwrap_or(1).max(1) as f32;
            y_tick(0.0, "0".to_string(), texts);
            y_tick(0.5, format_tokens_compact((max_t * 0.5) as u64), texts);
            y_tick(1.0, format_tokens_compact(max_t as u64), texts);
            let cols = [
                palette.metered_official,
                palette.metered_estimate,
                palette.metered_cache,
            ];
            for (i, p) in pts.iter().enumerate() {
                let bx = plot_x + i as f32 * step + (step - bar_w) * 0.5;
                let mut cy = plot_y + plot_h;
                let (d_in, d_out, d_cr) =
                    crate::main_window::tokens_legends::fold_three_dims(p.dims);
                let layers = [d_in, d_out, d_cr];
                for (li, v) in layers.into_iter().enumerate() {
                    let sh = v as f32 / max_t * plot_h;
                    if sh >= 0.5 {
                        cy -= sh;
                        fill_rounded_rect(
                            pm,
                            bx * scale,
                            cy * scale,
                            bar_w * scale,
                            sh * scale,
                            1.5 * scale,
                            hex_color(cols[li], 255),
                        );
                    }
                }
                let out_line = if p.dims.reasoning > 0 {
                    format!(
                        "输入 {} · 输出 {}（含推理 {}）· 缓存读 {}",
                        format_tokens_compact(d_in),
                        format_tokens_compact(d_out),
                        format_tokens_compact(p.dims.reasoning),
                        format_tokens_compact(d_cr)
                    )
                } else {
                    format!(
                        "输入 {} · 输出 {} · 缓存读 {}",
                        format_tokens_compact(d_in),
                        format_tokens_compact(d_out),
                        format_tokens_compact(d_cr)
                    )
                };
                hits.push(HitRegion {
                    x: plot_x + i as f32 * step,
                    y: plot_y,
                    w: step,
                    h: plot_h,
                    action: HitAction::None,
                    tooltip: Some(vec![
                        p.bucket.clone(),
                        format!("总计 {} Token", format_tokens_compact(p.dims.total())),
                        out_line,
                    ]),
                });
            }
        }
        MeteredMetric::CacheRate => {
            y_tick(0.0, "0%".to_string(), texts);
            y_tick(0.5, "50%".to_string(), texts);
            y_tick(1.0, "100%".to_string(), texts);
            if pts.len() >= 2 {
                let mut area_pb = PathBuilder::new();
                let mut line_pb = PathBuilder::new();
                for (i, p) in pts.iter().enumerate() {
                    let px = plot_x + i as f32 * step + step * 0.5;
                    let py =
                        plot_y + plot_h * (1.0 - p.cache_rate_pct.clamp(0.0, 100.0) as f32 / 100.0);
                    if i == 0 {
                        area_pb.move_to(px * scale, (plot_y + plot_h) * scale);
                        area_pb.line_to(px * scale, py * scale);
                        line_pb.move_to(px * scale, py * scale);
                    } else {
                        area_pb.line_to(px * scale, py * scale);
                        line_pb.line_to(px * scale, py * scale);
                    }
                    if i + 1 == pts.len() {
                        area_pb.line_to(px * scale, (plot_y + plot_h) * scale);
                        area_pb.close();
                    }
                }
                if let Some(ap) = area_pb.finish() {
                    let mut paint = Paint::default();
                    paint.set_color(hex_color(palette.metered_cache_tint, 210));
                    pm.fill_path(&ap, &paint, FillRule::Winding, Transform::identity(), None);
                }
                if let Some(lp) = line_pb.finish() {
                    let mut paint = Paint {
                        anti_alias: true,
                        ..Paint::default()
                    };
                    paint.set_color(hex_color(palette.metered_cache, 255));
                    let stroke = Stroke {
                        width: 2.0 * scale,
                        line_cap: LineCap::Round,
                        ..Stroke::default()
                    };
                    pm.stroke_path(&lp, &paint, &stroke, Transform::identity(), None);
                }
            }
            for (i, p) in pts.iter().enumerate() {
                let px = plot_x + i as f32 * step + step * 0.5;
                let py =
                    plot_y + plot_h * (1.0 - p.cache_rate_pct.clamp(0.0, 100.0) as f32 / 100.0);
                fill_circle(
                    pm,
                    px * scale,
                    py * scale,
                    3.0 * scale,
                    hex_color(palette.metered_cache, 255),
                );
                hits.push(HitRegion {
                    x: plot_x + i as f32 * step,
                    y: plot_y,
                    w: step,
                    h: plot_h,
                    action: HitAction::None,
                    tooltip: Some(vec![
                        p.bucket.clone(),
                        format!("缓存命中率 {:.1}%", p.cache_rate_pct),
                    ]),
                });
            }
        }
    }

    // Non-overlapping adaptive X-axis ticks anchored to `[plot_x, plot_x + plot_w]`.
    if !pts.is_empty() {
        let labels: Vec<String> = pts.iter().map(|p| p.bucket.clone()).collect();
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
                plot_y + plot_h + 6.0,
                tk.w_dp + 4.0,
                14.0,
                TextRole::Numeric,
                10.0,
                palette.muted,
            );
        }
    }

    if let Some(hx) = ht.hover_x_dp {
        if hx >= plot_x && hx <= plot_x + plot_w && !pts.is_empty() {
            let idx = (((hx - plot_x) / step).floor() as usize).min(pts.len() - 1);
            let sx = plot_x + idx as f32 * step + step * 0.5;
            draw_dashed_line(
                pm,
                sx * scale,
                plot_y * scale,
                sx * scale,
                (plot_y + plot_h) * scale,
                1.0,
                [2.0 * scale, 2.0 * scale],
                hex_color(palette.muted, 255),
            );
        }
    }
    chart_h + 10.0
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_plan_x_ticks_and_crosshair(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    filtered_plan: &[&crate::state_m3::HistorySample],
    snap_points: &[(f32, f32)],
    hover_x_dp: Option<f32>,
    plot_x: f32,
    plot_y: f32,
    plot_w: f32,
    plot_h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    if !filtered_plan.is_empty() {
        let labels: Vec<String> = filtered_plan
            .iter()
            .map(|s| s.timestamp_label.clone())
            .collect();
        let xs_norm: Vec<f32> = filtered_plan
            .iter()
            .map(|s| s.x_norm.clamp(0.0, 1.0) as f32)
            .collect();
        let ticks = crate::main_window::tab_tokens::chart_axis::select_non_overlapping_x_ticks_at_x(
            &labels,
            &xs_norm,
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
                plot_y + plot_h + 6.0,
                tk.w_dp + 4.0,
                14.0,
                TextRole::Numeric,
                10.0,
                palette.muted,
            );
        }
    }
    if let Some(hx) = hover_x_dp {
        if hx >= plot_x && hx <= plot_x + plot_w {
            let snap_x = snap_points
                .iter()
                .min_by(|a, b| (a.0 - hx).abs().total_cmp(&(b.0 - hx).abs()))
                .map(|p| p.0)
                .unwrap_or(hx);
            crate::render::icons::stroke_line(
                pm,
                &[
                    (snap_x * scale, plot_y * scale),
                    (snap_x * scale, (plot_y + plot_h) * scale),
                ],
                1.0,
                hex_color(palette.muted, 255),
            );
        }
    }
}
