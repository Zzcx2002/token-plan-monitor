#![forbid(unsafe_code)]

//! `MeteredChartCanvas` (`cost` official solid vs estimated dashed box + optional daily budget,
//! `tokens` 4-layer stacked, `cache_rate` area + line + 3dp dots, Y/X axis ticks, budget label,
//! hover `(2,2)` dashed crosshair & tooltips for ALL 3 metrics).

use tiny_skia::{FillRule, LineCap, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_dashed_line, draw_dashed_rounded_rect, format_tokens_compact, push_text, HitAction,
    HitRegion, TextBufItem,
};
use crate::main_window::tab_history::{HistoryTabState, PLOT_HEIGHT_DP};
use crate::render::canvas::{draw_card, fill_circle, fill_rounded_rect, hex_color};
use crate::render::icons::stroke_line;
use crate::state_m3::{HistoryViewData, MeteredHistoryPoint, MeteredMetric};
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
pub(super) fn render_metered_chart(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    history: &HistoryViewData,
    pts: &[&MeteredHistoryPoint],
    ht: &HistoryTabState,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let chart_h = PLOT_HEIGHT_DP + 38.0;
    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        chart_h * scale,
        12.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    let plot_x = origin_x + 44.0;
    let plot_y = y + 12.0;
    let plot_w = (content_w - 58.0).max(80.0);
    let plot_h = PLOT_HEIGHT_DP;
    let n = pts.len().max(1);
    let step = plot_w / n as f32;
    let bar_w = (step * 0.66).clamp(3.0, 28.0);
    let sym = if ht.currency_usd {
        "$"
    } else {
        &history.currency_symbol
    };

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
            9.5,
            palette.muted,
        );
    };

    match ht.metric {
        MeteredMetric::Cost => {
            let max_c = pts
                .iter()
                .map(|p| p.cost)
                .chain(history.daily_budget.filter(|&b| b > 0.0))
                .fold(1.0_f64, f64::max) as f32;
            y_tick(0.0, format!("{sym}0"), texts);
            y_tick(0.5, format!("{sym}{:.1}", max_c * 0.5), texts);
            y_tick(1.0, format!("{sym}{:.1}", max_c), texts);
            for (i, p) in pts.iter().enumerate() {
                let bh = (p.cost as f32 / max_c * plot_h).max(2.0);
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
                            "{} · {sym}{}",
                            if p.is_official {
                                "官方账单"
                            } else {
                                "实时估算"
                            },
                            p.cost_dec.round_dp(2)
                        ),
                    ]),
                });
            }
            if let Some(budget) = history.daily_budget.filter(|&b| b > 0.0) {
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
                push_text(
                    texts,
                    format!("日预算 {sym}{budget:.0}"),
                    plot_x + 4.0,
                    (by - 13.0).max(plot_y + 2.0),
                    110.0,
                    13.0,
                    TextRole::Numeric,
                    9.5,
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
                palette.metered_cache,
                palette.metered_estimate,
                palette.metered_reasoning,
            ];
            for (i, p) in pts.iter().enumerate() {
                let bx = plot_x + i as f32 * step + (step - bar_w) * 0.5;
                let mut cy = plot_y + plot_h;
                let layers = [
                    p.dims.input,
                    p.dims.cache_read.saturating_add(p.dims.cache_write),
                    p.dims.pure_output,
                    p.dims.reasoning,
                ];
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
                hits.push(HitRegion {
                    x: plot_x + i as f32 * step,
                    y: plot_y,
                    w: step,
                    h: plot_h,
                    action: HitAction::None,
                    tooltip: Some(vec![
                        p.bucket.clone(),
                        format!("总计 {} Tokens", format_tokens_compact(p.dims.total())),
                        format!(
                            "输入 {} · 缓存 {}",
                            format_tokens_compact(p.dims.input),
                            format_tokens_compact(p.dims.cache_read)
                        ),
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

    // X-axis first / middle / last bucket labels.
    if !pts.is_empty() {
        let idxs: Vec<usize> = if pts.len() == 1 {
            vec![0]
        } else if pts.len() == 2 {
            vec![0, 1]
        } else {
            vec![0, pts.len() / 2, pts.len() - 1]
        };
        for idx in idxs {
            let cx = plot_x + idx as f32 * step + step * 0.5;
            let lx = if idx + 1 == pts.len() && pts.len() > 1 {
                (cx - 40.0).max(plot_x)
            } else if idx == 0 {
                plot_x
            } else {
                (cx - 20.0).max(plot_x)
            };
            push_text(
                texts,
                &pts[idx].bucket,
                lx,
                plot_y + plot_h + 6.0,
                56.0,
                14.0,
                TextRole::Numeric,
                9.5,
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
        let n = filtered_plan.len();
        let idxs: Vec<usize> = if n == 1 {
            vec![0]
        } else if n == 2 {
            vec![0, 1]
        } else {
            vec![0, n / 2, n - 1]
        };
        for idx in idxs {
            let s = filtered_plan[idx];
            let sx = plot_x + (s.x_norm.clamp(0.0, 1.0) as f32) * plot_w;
            let lx = if idx + 1 == n && n > 1 {
                (sx - 34.0).max(plot_x)
            } else if idx == 0 {
                plot_x
            } else {
                (sx - 18.0).max(plot_x)
            };
            push_text(
                texts,
                &s.timestamp_label,
                lx,
                plot_y + plot_h + 6.0,
                48.0,
                14.0,
                TextRole::Numeric,
                9.5,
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
