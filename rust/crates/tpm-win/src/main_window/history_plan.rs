#![forbid(unsafe_code)]

//! Plan history area/line chart rendering and dropdown popups
//! (extracted from `tab_history.rs` to keep both files well under 520 LOC).

use tiny_skia::{FillRule, LineCap, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_fluent_select_popup, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::history_table::HistoryTabState;
use crate::render::canvas::{fill_circle, hex_color};
use crate::state::ViewState;
use crate::state_m3::{HistoryCycle, HistoryMode, HistorySample, HistoryViewData, MeteredMetric};
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_plan_cycles_and_last_dot(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    active_cycles: &[HistoryCycle],
    filtered_plan: &[&HistorySample],
    hover_x_dp: Option<f32>,
    plot_x: f32,
    plot_y: f32,
    plot_w: f32,
    plot_h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let mut snap_points: Vec<(f32, f32)> = Vec::new();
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
        let lbl_y = (ly - 20.0).max(plot_y);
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
        filtered_plan,
        &snap_points,
        hover_x_dp,
        plot_x,
        plot_y,
        plot_w,
        plot_h,
        scale,
        palette,
    );
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_history_popups(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    history: &HistoryViewData,
    ht: &HistoryTabState,
    icons: &crate::render::brand_icons::BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    content_w: f32,
    metric_dd_x: f32,
    metric_dd_y: f32,
    metric_dd_w: f32,
    acc_opts_len: usize,
    plans_acc_inline: bool,
    scale: f32,
    palette: &SemanticPalette,
) {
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
            None,
            palette,
        );
    }

    if ht.account_dropdown_open && acc_opts_len > 1 {
        crate::main_window::history_filters::draw_history_account_popup_for_layout(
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
            plans_acc_inline,
            scale,
            palette,
        );
    }
}
