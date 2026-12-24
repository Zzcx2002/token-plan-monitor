#![forbid(unsafe_code)]

//! Tab 3 (`用量历史`) renderer (`HistoryChart` with honest reset cycle breaks,
//! `MeteredChartCanvas` in `history_metered.rs`, collapsible virtualized table in `history_table.rs`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_dashed_line, draw_fluent_select, draw_segmented_bar, push_text, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::history_metered::render_metered_chart;
use crate::main_window::history_table::render_history_table;
use crate::render::canvas::{draw_card, hex_color};
use crate::render::icons::stroke_line;
use crate::state::ViewState;
use crate::state_m3::HistoryMode;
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
    icons: &crate::render::brand_icons::BrandIconPool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_bottom: f32,
    scroll_y: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y - scroll_y;
    let is_dark = state.effective_is_dark();

    let (metric_dd_x, metric_dd_w) =
        crate::main_window::history_filters::draw_history_mode_and_range_bars(
            pm, texts, hits, ht, origin_x, y, content_w, scale, palette,
        );
    let metric_dd_y = y;
    let empty_h = crate::state_m3::HistoryViewData::default();
    let raw_history = state.m3.as_ref().map(|m| &m.history).unwrap_or(&empty_h);
    crate::main_window::history_filters::sanitize_history_account_filters(state, raw_history, ht);
    let acc_opts_len =
        crate::main_window::history_filters::history_account_options(state, raw_history, ht.mode)
            .len();
    let scoped_arc = crate::main_window::history_filters::scope_history_cached(raw_history, ht);
    let history: &crate::state_m3::HistoryViewData = scoped_arc.as_deref().unwrap_or(raw_history);
    let plans_acc_inline = ht.mode == HistoryMode::Plans
        && acc_opts_len > 1
        && (origin_x + content_w - 56.0) - metric_dd_x >= 118.0;
    let plans_acc_row2 = ht.mode == HistoryMode::Plans && acc_opts_len > 1 && !plans_acc_inline;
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
            None,
            ht.metric_dropdown_open,
            false,
            HitAction::ToggleHistoryMetricDropdown,
            palette,
        );
    } else if ht.mode == HistoryMode::Plans {
        let rx = origin_x + content_w - 56.0;
        if plans_acc_inline {
            let aw = (rx - metric_dd_x - 6.0).clamp(112.0, 180.0);
            crate::main_window::history_table::draw_history_account_select(
                pm,
                texts,
                hits,
                state,
                history,
                ht,
                icons,
                is_dark,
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
                ("全部", HitAction::SelectHistoryWindowKind(0)),
                ("5h", HitAction::SelectHistoryWindowKind(1)),
                ("7d", HitAction::SelectHistoryWindowKind(2)),
            ],
            ht.window_kind as usize,
            None,
            None,
            palette,
        );
        if plans_acc_row2 {
            let aw = (content_w - 174.0).clamp(112.0, 180.0);
            crate::main_window::history_table::draw_history_account_select(
                pm,
                texts,
                hits,
                state,
                history,
                ht,
                icons,
                is_dark,
                origin_x + 174.0,
                y,
                aw,
                22.0,
                scale,
                palette,
            );
        }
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
                "币种：USD"
            } else {
                "币种：CNY"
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
        if acc_opts_len > 1 && content_w >= 310.0 {
            crate::main_window::history_table::draw_history_account_select(
                pm,
                texts,
                hits,
                state,
                history,
                ht,
                icons,
                is_dark,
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

    if state.m3.is_none() {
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
    }

    let mut flow = crate::render::layout_kit::VFlow::new(y, start_y - 1.0, viewport_bottom);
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
        if let Some(kpi_top) = flow.alloc(56.0, 10.0) {
            for (i, (k, v)) in kpis.iter().enumerate() {
                let kx = origin_x + i as f32 * (kw + 8.0);
                draw_card(
                    pm,
                    kx * scale,
                    kpi_top * scale,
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
                    kpi_top + 8.0,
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
                    kpi_top + 25.0,
                    kw - 24.0,
                    22.0,
                    TextRole::NumericBold,
                    18.0,
                    palette.text,
                );
            }
        }

        let chart_h = PLOT_HEIGHT_DP + 42.0;
        if let Some(chart_top) = flow.alloc(chart_h, 10.0) {
            draw_card(
                pm,
                origin_x * scale,
                chart_top * scale,
                content_w * scale,
                chart_h * scale,
                12.0 * scale,
                hex_color(palette.card, 255),
                hex_color(palette.border, 255),
            );
            let plot_x = origin_x + 36.0;
            // Extra 8dp headroom keeps "重置" pills strictly above the 100% curve.
            let plot_y = chart_top + 20.0;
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

            let mut reset_cap_xs = Vec::new();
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
                    reset_cap_xs.push(rx);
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
            let thresh_lbl = format!("告警线 · 剩余 {:.0}%", history.threshold_pct);
            let thresh_w =
                (crate::main_window::controls::estimate_text_width_dp(&thresh_lbl, 10.0) + 8.0)
                    .clamp(68.0, 136.0);
            let thresh_ly = (thresh_y - 15.0).max(plot_y + 2.0);
            crate::render::canvas::fill_rounded_rect(
                pm,
                (plot_x + 4.0) * scale,
                thresh_ly * scale,
                thresh_w * scale,
                14.0 * scale,
                3.0 * scale,
                hex_color(palette.card, 232),
            );
            push_text(
                texts,
                thresh_lbl,
                plot_x + 8.0,
                thresh_ly + 1.0,
                thresh_w - 4.0,
                13.0,
                TextRole::Body,
                10.0,
                palette.warning,
            );

            // Honest reset cycle breaks: draw each filtered `HistoryCycle` independently!
            crate::main_window::history_plan::draw_plan_cycles_and_last_dot(
                pm,
                texts,
                hits,
                active_cycles,
                &filtered_plan,
                ht.hover_x_dp,
                plot_x,
                plot_y,
                plot_w,
                plot_h,
                scale,
                palette,
            );

            // Draw "重置" pills AFTER curves, parked strictly above plot_y inside card padding.
            for rx in reset_cap_xs {
                let pill_w = 28.0_f32;
                let pill_x =
                    (rx - pill_w * 0.5).clamp(plot_x, (plot_x + plot_w - pill_w).max(plot_x));
                let pill_y = chart_top + 3.0;
                crate::render::canvas::fill_rounded_rect(
                    pm,
                    pill_x * scale,
                    pill_y * scale,
                    pill_w * scale,
                    13.5 * scale,
                    3.0 * scale,
                    hex_color(palette.card, 255),
                );
                push_text(
                    texts,
                    "重置",
                    pill_x + 3.0,
                    pill_y + 0.5,
                    pill_w - 2.0,
                    12.5,
                    TextRole::Body,
                    10.0,
                    palette.muted,
                );
            }
        }
    } else {
        let metered_h = PLOT_HEIGHT_DP + 38.0;
        if let Some(chart_top) = flow.alloc(metered_h, 10.0) {
            let pts = filter_metered_points(history, ht.range);
            let _ = render_metered_chart(
                pm,
                texts,
                hits,
                history,
                &pts,
                ht,
                state.metered.usd_to_cny_rate,
                origin_x,
                chart_top,
                content_w,
                scale,
                palette,
            );
        }
    }

    let est_rows = match ht.mode {
        HistoryMode::Plans => filter_plan_samples(history, ht.range).len(),
        HistoryMode::Metered => filter_metered_points(history, ht.range).len(),
    };
    let est_table_h = 32.0
        + if ht.table_open {
            TABLE_ROW_HEIGHT_DP * (est_rows.min(TABLE_MAX_VISIBLE_ROWS) as f32 + 1.0) + 20.0
        } else {
            0.0
        };
    if let Some(tbl_top) = flow.alloc(est_table_h, 0.0) {
        let _ = render_history_table(
            pm,
            texts,
            hits,
            history,
            ht,
            state.metered.usd_to_cny_rate,
            origin_x,
            tbl_top,
            content_w,
            scale,
            palette,
        );
    } else {
        ht.table_bounds_y = None;
    }
    y = flow.y;

    crate::main_window::history_plan::draw_history_popups(
        pm,
        texts,
        hits,
        state,
        history,
        ht,
        icons,
        is_dark,
        origin_x,
        content_w,
        metric_dd_x,
        metric_dd_y,
        metric_dd_w,
        acc_opts_len,
        plans_acc_inline,
        scale,
        palette,
    );
    (y + scroll_y) - start_y
}
