#![forbid(unsafe_code)]

//! Tab 3 (`用量历史`) renderer (`HistoryChart` with honest reset cycle breaks,
//! `MeteredChartCanvas` in `history_metered.rs`, collapsible virtualized table in `history_table.rs`).

use tiny_skia::{FillRule, LineCap, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_dashed_line, draw_fluent_select, draw_fluent_select_popup, draw_segmented_bar, push_text,
    HitAction, HitRegion, TextBufItem,
};
use crate::main_window::history_metered::render_metered_chart;
use crate::main_window::history_table::render_history_table;
use crate::render::canvas::{draw_card, fill_circle, hex_color};
use crate::render::icons::stroke_line;
use crate::state::ViewState;
use crate::state_m3::{HistoryMode, HistoryRange, MeteredMetric};
use crate::win32_sys::dwrite::TextRole;

pub const PLOT_HEIGHT_DP: f32 = 160.0;
pub const MAX_RESET_MARKS: usize = 24;
pub const RESET_CAPTION_MIN_GAP_DP: f32 = 44.0;
pub const TABLE_ROW_HEIGHT_DP: f32 = 28.0;
pub const TABLE_MAX_VISIBLE_ROWS: usize = 8;

pub use crate::main_window::history_table::HistoryTabState;
pub(super) use crate::main_window::history_table::{filter_metered_points, filter_plan_samples};

#[allow(clippy::too_many_arguments)]
pub fn render_history_tab(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ht: &mut HistoryTabState,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    scroll_y: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y - scroll_y;

    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        y,
        108.0,
        28.0,
        8.0,
        scale,
        &[
            ("套餐", HitAction::SelectHistoryMode(HistoryMode::Plans)),
            ("按量", HitAction::SelectHistoryMode(HistoryMode::Metered)),
        ],
        if ht.mode == HistoryMode::Plans { 0 } else { 1 },
        None,
        palette,
    );
    let range_items: Vec<(&str, HitAction)> = HistoryRange::ALL
        .iter()
        .map(|r| (r.label(), HitAction::SelectHistoryRange(*r)))
        .collect();
    let r_idx = HistoryRange::ALL
        .iter()
        .position(|r| *r == ht.range)
        .unwrap_or(1);
    let rw = if ht.mode == HistoryMode::Metered {
        (content_w - 118.0 - 96.0).clamp(120.0, 240.0)
    } else {
        (content_w - 118.0 - 54.0).clamp(120.0, 240.0)
    };
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x + 116.0,
        y,
        rw,
        28.0,
        8.0,
        scale,
        &range_items,
        r_idx,
        None,
        palette,
    );
    let metric_dd_x = origin_x + 116.0 + rw + 6.0;
    let metric_dd_w = (origin_x + content_w - metric_dd_x).max(0.0);
    let metric_dd_y = y;
    if ht.mode == HistoryMode::Metered && metric_dd_w >= 68.0 {
        draw_fluent_select(
            pm,
            texts,
            hits,
            metric_dd_x,
            y,
            metric_dd_w,
            28.0,
            scale,
            ht.metric.label(),
            ht.metric_dropdown_open,
            false,
            HitAction::ToggleHistoryMetricDropdown,
            palette,
        );
    } else if ht.mode == HistoryMode::Plans {
        let rx = origin_x + content_w - 56.0;
        if state.accounts.len() > 1 && rx - metric_dd_x >= 118.0 {
            let aw = (rx - metric_dd_x - 6.0).clamp(112.0, 180.0);
            crate::main_window::history_table::draw_history_account_select(
                pm,
                texts,
                hits,
                state,
                ht,
                metric_dd_x,
                y,
                aw,
                28.0,
                scale,
                palette,
            );
        }
        crate::main_window::controls::draw_action_button(
            pm,
            texts,
            hits,
            rx,
            y,
            56.0,
            28.0,
            scale,
            "刷新",
            false,
            HitAction::RefreshNow,
            palette,
        );
    }
    y += 34.0;
    if ht.mode == HistoryMode::Plans {
        draw_segmented_bar(
            pm,
            texts,
            hits,
            origin_x,
            y,
            168.0,
            22.0,
            6.0,
            scale,
            &[
                ("全部窗口", HitAction::SelectHistoryWindowKind(0)),
                ("5h", HitAction::SelectHistoryWindowKind(1)),
                ("7d", HitAction::SelectHistoryWindowKind(2)),
            ],
            ht.window_kind as usize,
            None,
            palette,
        );
        y += 28.0;
    } else {
        crate::main_window::controls::draw_action_button(
            pm,
            texts,
            hits,
            origin_x,
            y,
            84.0,
            22.0,
            scale,
            if ht.currency_usd {
                "币种: USD"
            } else {
                "币种: CNY"
            },
            ht.currency_usd,
            HitAction::ToggleHistoryCurrency,
            palette,
        );
        crate::main_window::controls::draw_action_button(
            pm,
            texts,
            hits,
            origin_x + 90.0,
            y,
            56.0,
            22.0,
            scale,
            "刷新",
            false,
            HitAction::RefreshNow,
            palette,
        );
        if state.accounts.len() > 1 && content_w >= 310.0 {
            crate::main_window::history_table::draw_history_account_select(
                pm,
                texts,
                hits,
                state,
                ht,
                origin_x + 152.0,
                y,
                156.0,
                22.0,
                scale,
                palette,
            );
        }
        y += 28.0;
    }

    let Some(history) = state.m3.as_ref().map(|m| &m.history) else {
        draw_card(
            pm,
            origin_x * scale,
            y * scale,
            content_w * scale,
            80.0 * scale,
            12.0 * scale,
            hex_color(palette.card, 255),
            hex_color(palette.border, 255),
        );
        push_text(
            texts,
            "暂无历史采样数据",
            origin_x + 16.0,
            y + 30.0,
            content_w - 32.0,
            20.0,
            TextRole::Body,
            13.0,
            palette.muted,
        );
        return 120.0;
    };

    if ht.mode == HistoryMode::Plans {
        let filtered_plan = filter_plan_samples(history, ht.range);
        let filtered_cycles = crate::main_window::history_table::filter_plan_cycles(
            history,
            &filtered_plan,
            ht.window_kind,
        );
        let active_cycles: &[crate::state_m3::HistoryCycle] =
            if filtered_cycles.is_empty() && ht.window_kind == 0 {
                &history.cycles
            } else {
                &filtered_cycles
            };
        let cur_rem = active_cycles
            .last()
            .and_then(|c| c.samples.last())
            .map(|s| s.remaining_pct)
            .unwrap_or(0.0);
        let peak_used = active_cycles
            .iter()
            .flat_map(|c| c.samples.iter())
            .map(|s| s.used_pct)
            .fold(0.0_f64, f64::max);
        let kw = (content_w - 16.0) / 3.0;
        let kpis = [
            ("当前余量", format!("{cur_rem:.0}%")),
            ("峰值已用", format!("{peak_used:.0}%")),
            (
                "重置次数",
                active_cycles.len().saturating_sub(1).to_string(),
            ),
        ];
        for (i, (k, v)) in kpis.iter().enumerate() {
            let kx = origin_x + i as f32 * (kw + 8.0);
            draw_card(
                pm,
                kx * scale,
                y * scale,
                kw * scale,
                56.0 * scale,
                12.0 * scale,
                hex_color(palette.card, 255),
                hex_color(palette.border, 255),
            );
            push_text(
                texts,
                *k,
                kx + 12.0,
                y + 8.0,
                kw - 24.0,
                14.0,
                TextRole::Body,
                11.0,
                palette.muted,
            );
            push_text(
                texts,
                v,
                kx + 12.0,
                y + 25.0,
                kw - 24.0,
                22.0,
                TextRole::NumericBold,
                18.0,
                palette.text,
            );
        }
        y += 66.0;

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
        let plot_x = origin_x + 36.0;
        let plot_y = y + 12.0;
        let plot_w = (content_w - 50.0).max(80.0);
        let plot_h = PLOT_HEIGHT_DP;

        for pct in [0, 25, 50, 75, 100] {
            let gy = plot_y + plot_h * (1.0 - pct as f32 / 100.0);
            stroke_line(
                pm,
                &[
                    (plot_x * scale, gy * scale),
                    ((plot_x + plot_w) * scale, gy * scale),
                ],
                1.0,
                hex_color(palette.chart_grid, 255),
            );
            push_text(
                texts,
                format!("{pct}%"),
                origin_x + 6.0,
                gy - 6.0,
                28.0,
                12.0,
                TextRole::Numeric,
                10.0,
                palette.muted,
            );
        }

        let mut last_cap_x = -1000.0_f32;
        for &rx_norm in history.reset_marks_x.iter().take(MAX_RESET_MARKS) {
            let rx = plot_x + (rx_norm.clamp(0.0, 1.0) as f32) * plot_w;
            stroke_line(
                pm,
                &[
                    (rx * scale, plot_y * scale),
                    (rx * scale, (plot_y + plot_h) * scale),
                ],
                1.0,
                hex_color(palette.chart_grid, 255),
            );
            if rx - last_cap_x >= RESET_CAPTION_MIN_GAP_DP {
                push_text(
                    texts,
                    "重置",
                    rx + 3.0,
                    plot_y + 2.0,
                    34.0,
                    13.0,
                    TextRole::Body,
                    10.0,
                    palette.muted,
                );
                last_cap_x = rx;
            }
        }

        let thresh_y =
            plot_y + plot_h * (1.0 - history.threshold_pct.clamp(0.0, 100.0) as f32 / 100.0);
        draw_dashed_line(
            pm,
            plot_x * scale,
            thresh_y * scale,
            (plot_x + plot_w) * scale,
            thresh_y * scale,
            1.0,
            [5.0 * scale, 4.0 * scale],
            hex_color(palette.warning, 255),
        );
        push_text(
            texts,
            format!("告警线 · 剩余 {:.0}%", history.threshold_pct),
            plot_x + 6.0,
            (thresh_y - 14.0).max(plot_y + 2.0),
            130.0,
            13.0,
            TextRole::Body,
            10.0,
            palette.warning,
        );

        let mut snap_points: Vec<(f32, f32)> = Vec::new();
        // Honest reset cycle breaks: draw each filtered `HistoryCycle` independently!
        for cyc in active_cycles {
            if cyc.samples.len() == 1 {
                let s = &cyc.samples[0];
                let sx = plot_x + (s.x_norm.clamp(0.0, 1.0) as f32) * plot_w;
                let sy = plot_y + plot_h * (1.0 - s.remaining_pct.clamp(0.0, 100.0) as f32 / 100.0);
                fill_circle(
                    pm,
                    sx * scale,
                    sy * scale,
                    4.0 * scale,
                    hex_color(palette.accent, 255),
                );
                snap_points.push((sx, sy));
                continue;
            }
            if cyc.samples.is_empty() {
                continue;
            }
            let mut area_pb = PathBuilder::new();
            let mut line_pb = PathBuilder::new();
            for (i, s) in cyc.samples.iter().enumerate() {
                let sx = plot_x + (s.x_norm.clamp(0.0, 1.0) as f32) * plot_w;
                let sy = plot_y + plot_h * (1.0 - s.remaining_pct.clamp(0.0, 100.0) as f32 / 100.0);
                snap_points.push((sx, sy));
                if i == 0 {
                    area_pb.move_to(sx * scale, (plot_y + plot_h) * scale);
                    area_pb.line_to(sx * scale, sy * scale);
                    line_pb.move_to(sx * scale, sy * scale);
                } else {
                    area_pb.line_to(sx * scale, sy * scale);
                    line_pb.line_to(sx * scale, sy * scale);
                }
                if i + 1 == cyc.samples.len() {
                    area_pb.line_to(sx * scale, (plot_y + plot_h) * scale);
                    area_pb.close();
                }
                let mut lines = vec![
                    s.timestamp_label.clone(),
                    format!("剩余 {:.1}% · 已用 {:.1}%", s.remaining_pct, s.used_pct),
                ];
                if let Some(ref abs) = s.absolute_label {
                    lines.push(abs.clone());
                }
                hits.push(HitRegion {
                    x: sx - 8.0,
                    y: plot_y,
                    w: 16.0,
                    h: plot_h,
                    action: HitAction::None,
                    tooltip: Some(lines),
                });
            }
            if let Some(ap) = area_pb.finish() {
                let mut paint = Paint::default();
                paint.set_color(hex_color(palette.chart_area, 180));
                pm.fill_path(&ap, &paint, FillRule::Winding, Transform::identity(), None);
            }
            if let Some(lp) = line_pb.finish() {
                let mut paint = Paint {
                    anti_alias: true,
                    ..Paint::default()
                };
                paint.set_color(hex_color(palette.accent, 255));
                let stroke = Stroke {
                    width: 2.0 * scale,
                    line_cap: LineCap::Round,
                    ..Stroke::default()
                };
                pm.stroke_path(&lp, &paint, &stroke, Transform::identity(), None);
            }
        }

        if let Some(last) = active_cycles.last().and_then(|c| c.samples.last()) {
            let lx = plot_x + (last.x_norm.clamp(0.0, 1.0) as f32) * plot_w;
            let ly = plot_y + plot_h * (1.0 - last.remaining_pct.clamp(0.0, 100.0) as f32 / 100.0);
            fill_circle(
                pm,
                lx * scale,
                ly * scale,
                6.0 * scale,
                hex_color(palette.card, 255),
            );
            fill_circle(
                pm,
                lx * scale,
                ly * scale,
                4.0 * scale,
                hex_color(palette.accent, 255),
            );
            let lbl_y = if (ly - thresh_y).abs() < 16.0 {
                (ly - 22.0).max(plot_y)
            } else {
                (ly - 16.0).max(plot_y)
            };
            push_text(
                texts,
                format!("{:.0}%", last.remaining_pct),
                (lx - 26.0).max(plot_x),
                lbl_y,
                34.0,
                14.0,
                TextRole::NumericBold,
                11.0,
                palette.accent,
            );
        }
        crate::main_window::history_metered::draw_plan_x_ticks_and_crosshair(
            pm,
            texts,
            &filtered_plan,
            &snap_points,
            ht.hover_x_dp,
            plot_x,
            plot_y,
            plot_w,
            plot_h,
            scale,
            palette,
        );
        y += chart_h + 10.0;
    } else {
        let pts = filter_metered_points(history, ht.range);
        y += render_metered_chart(
            pm, texts, hits, history, &pts, ht, origin_x, y, content_w, scale, palette,
        );
    }

    y += render_history_table(
        pm, texts, hits, history, ht, origin_x, y, content_w, scale, palette,
    );

    if ht.metric_dropdown_open && ht.mode == HistoryMode::Metered && metric_dd_w >= 68.0 {
        let opts: Vec<(String, bool, HitAction)> = MeteredMetric::ALL
            .iter()
            .map(|m| {
                (
                    m.label().to_string(),
                    ht.metric == *m,
                    HitAction::SelectHistoryMetric(*m),
                )
            })
            .collect();
        let mw = metric_dd_w.max(120.0);
        let mx = metric_dd_x.min(origin_x + content_w - mw);
        draw_fluent_select_popup(
            pm,
            texts,
            hits,
            mx,
            metric_dd_y + 30.0,
            mw,
            scale,
            &opts,
            palette,
        );
    }

    if ht.account_dropdown_open && state.accounts.len() > 1 {
        let (ax, ay, aw) = match ht.mode {
            HistoryMode::Plans => (
                metric_dd_x,
                metric_dd_y + 30.0,
                (origin_x + content_w - 62.0 - metric_dd_x).clamp(112.0, 180.0),
            ),
            HistoryMode::Metered => (origin_x + 152.0, metric_dd_y + 58.0, 156.0),
        };
        crate::main_window::history_table::draw_history_account_popup(
            pm, texts, hits, state, ht, ax, ay, aw, scale, palette,
        );
    }
    (y + scroll_y) - start_y
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::fixture_m3_view_state;

    #[test]
    fn history_keeps_independent_reset_cycles_and_exports_safe_csv_json() {
        let state = fixture_m3_view_state(true);
        let cycles = state
            .m3
            .as_ref()
            .map(|m| m.history.cycles.len())
            .unwrap_or(0);
        assert!(cycles >= 2, "reset cycles must stay split independently");
        let mut ht = HistoryTabState::default();
        let plan_csv = ht.export_csv(&state);
        assert!(plan_csv.starts_with('\u{FEFF}'));
        ht.mode = HistoryMode::Metered;
        let met_json = ht.export_json(&state);
        assert!(met_json.contains("\"official\""));
        assert!(met_json.contains("\"estimated\""));
    }
}
