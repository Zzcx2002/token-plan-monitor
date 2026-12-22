#![forbid(unsafe_code)]

//! `MeteredChartCanvas` (`cost` official solid vs estimated dashed box + optional daily budget,
//! `tokens` 4-layer stacked, `cache_rate` area + line + 3dp dots, hover `(2,2)` dashed crosshair)
//! extracted from `tab_history.rs` to keep every file `<= 550 LOC`.

use tiny_skia::{FillRule, LineCap, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_dashed_line, draw_dashed_rounded_rect, HitAction, HitRegion,
};
use crate::main_window::tab_history::{HistoryTabState, PLOT_HEIGHT_DP};
use crate::render::canvas::{draw_card, fill_circle, fill_rounded_rect, hex_color};
use crate::render::icons::stroke_line;
use crate::state_m3::{HistoryViewData, MeteredMetric};

#[allow(clippy::too_many_arguments)]
pub(super) fn render_metered_chart(
    pm: &mut PixmapMut<'_>,
    hits: &mut Vec<HitRegion>,
    history: &HistoryViewData,
    ht: &HistoryTabState,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let chart_h = PLOT_HEIGHT_DP + 34.0;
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
    let plot_x = origin_x + 38.0;
    let plot_y = y + 12.0;
    let plot_w = (content_w - 52.0).max(80.0);
    let plot_h = PLOT_HEIGHT_DP;
    let pts = &history.metered_points;
    let n = pts.len().max(1);
    let step = plot_w / n as f32;
    let bar_w = (step * 0.66).clamp(3.0, 28.0);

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

    match ht.metric {
        MeteredMetric::Cost => {
            let max_c = pts
                .iter()
                .map(|p| p.cost)
                .chain(history.daily_budget)
                .fold(1.0_f64, f64::max) as f32;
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
                    x: bx,
                    y: plot_y,
                    w: step,
                    h: plot_h,
                    action: HitAction::None,
                    tooltip: Some(vec![
                        p.bucket.clone(),
                        format!(
                            "{} · {}{}",
                            if p.is_official {
                                "官方账单"
                            } else {
                                "实时估算"
                            },
                            history.currency_symbol,
                            p.cost_dec
                        ),
                    ]),
                });
            }
            if let Some(budget) = history.daily_budget {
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
            }
        }
        MeteredMetric::Tokens => {
            let max_t = pts.iter().map(|p| p.dims.total()).max().unwrap_or(1).max(1) as f32;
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
            }
        }
        MeteredMetric::CacheRate => {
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
            }
        }
    }
    if let Some(hx) = ht.hover_x_dp {
        if hx >= plot_x && hx <= plot_x + plot_w {
            draw_dashed_line(
                pm,
                hx * scale,
                plot_y * scale,
                hx * scale,
                (plot_y + plot_h) * scale,
                1.0,
                [2.0 * scale, 2.0 * scale],
                hex_color(palette.muted, 255),
            );
        }
    }
    chart_h + 10.0
}
