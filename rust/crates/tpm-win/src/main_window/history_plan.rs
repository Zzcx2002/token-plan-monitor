#![forbid(unsafe_code)]

//! Plan history area/line chart rendering and dropdown popups
//! (extracted from `tab_history.rs` to keep both files well under 520 LOC).

use tiny_skia::{FillRule, LineCap, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{push_text, HitAction, HitRegion, TextBufItem};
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
            palette.accent_link,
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
        let tb_h = if content_w < 460.0 { 26.0 } else { 28.0 };
        crate::main_window::overlay::enqueue_or_draw_select_popup(
            pm,
            texts,
            hits,
            mx,
            metric_dd_y,
            metric_dd_y + tb_h + 2.0,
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

pub(super) fn sample_matches_window_kind(s: &HistorySample, window_kind: u8) -> bool {
    let ts = s.timestamp_label.to_ascii_lowercase();
    let ab = s
        .absolute_label
        .as_deref()
        .unwrap_or("")
        .to_ascii_lowercase();
    match window_kind {
        1 => {
            ts.contains("5h") || ab.contains("5h") || ab.contains("5 小时") || ab.contains("5小时")
        }
        2 => {
            ts.contains("7d")
                || ab.contains("7d")
                || ab.contains("7 天")
                || ab.contains("7天")
                || ab.contains("weekly")
        }
        _ => true,
    }
}

/// Filter plan samples by range AND `window_kind` (`0=all, 1=5h, 2=7d`) matching chart logic.
pub(super) fn filter_plan_samples_for_window(
    h: &HistoryViewData,
    range: crate::state_m3::HistoryRange,
    window_kind: u8,
) -> Vec<&HistorySample> {
    let filtered = crate::main_window::history_table::filter_plan_samples(h, range);
    if window_kind == 0 {
        return filtered;
    }
    let has_any_window_tag = filtered
        .iter()
        .any(|s| sample_matches_window_kind(s, 1) || sample_matches_window_kind(s, 2));
    if !has_any_window_tag {
        return filtered;
    }
    filtered
        .into_iter()
        .filter(|s| sample_matches_window_kind(s, window_kind))
        .collect()
}

pub(super) fn filter_plan_cycles(
    h: &HistoryViewData,
    filtered: &[&HistorySample],
    window_kind: u8,
) -> Vec<HistoryCycle> {
    let mut keep = std::collections::HashSet::with_capacity(filtered.len());
    for s in filtered {
        keep.insert(*s as *const _);
    }
    let has_any_window_tag = window_kind != 0
        && filtered
            .iter()
            .any(|s| sample_matches_window_kind(s, 1) || sample_matches_window_kind(s, 2));
    h.cycles
        .iter()
        .filter_map(|c| {
            let samples: Vec<_> = c
                .samples
                .iter()
                .filter(|s| keep.contains(&(*s as *const _)))
                .filter(|s| !has_any_window_tag || sample_matches_window_kind(s, window_kind))
                .cloned()
                .collect();
            (!samples.is_empty()).then_some(HistoryCycle {
                account_id: c.account_id.clone(),
                samples,
            })
        })
        .collect()
}

pub(super) fn export_history_csv(ht: &HistoryTabState, state: &ViewState) -> String {
    let Some(raw_h) = state.m3.as_ref().map(|m| &m.history) else {
        return "\u{FEFF}".to_string();
    };
    let scoped = crate::main_window::history_filters::scope_history(raw_h, ht);
    let h = scoped.as_ref();
    match ht.mode {
        HistoryMode::Plans => {
            let rows: Vec<Vec<String>> =
                filter_plan_samples_for_window(h, ht.range, ht.window_kind)
                    .into_iter()
                    .map(|s| {
                        vec![
                            s.timestamp_label.clone(),
                            format!("{:.1}", s.remaining_pct),
                            format!("{:.1}", s.used_pct),
                            s.absolute_label.clone().unwrap_or_default(),
                        ]
                    })
                    .collect();
            crate::main_window::controls::format_safe_csv(
                &["时间", "剩余 %", "已用 %", "绝对值"],
                &rows,
            )
        }
        HistoryMode::Metered => {
            let rows: Vec<Vec<String>> =
                crate::main_window::history_table::filter_metered_points(h, ht.range)
                    .into_iter()
                    .map(|p| {
                        vec![
                            p.bucket.clone(),
                            if p.is_official { "官方" } else { "估算" }.to_string(),
                            p.cost_dec.to_string(),
                            p.dims.total().to_string(),
                            format!("{:.1}", p.cache_rate_pct),
                        ]
                    })
                    .collect();
            crate::main_window::controls::format_safe_csv(
                &["时间", "口径", "花费", "Token", "缓存命中"],
                &rows,
            )
        }
    }
}

pub(super) fn export_history_json(ht: &HistoryTabState, state: &ViewState) -> String {
    let Some(raw_h) = state.m3.as_ref().map(|m| &m.history) else {
        return "[]".to_string();
    };
    let scoped = crate::main_window::history_filters::scope_history(raw_h, ht);
    let h = scoped.as_ref();
    let val = match ht.mode {
        HistoryMode::Plans => serde_json::Value::Array(
            filter_plan_samples_for_window(h, ht.range, ht.window_kind)
                .into_iter()
                .map(|s| {
                    serde_json::json!({
                        "time": s.timestamp_label,
                        "remaining_pct": s.remaining_pct,
                        "used_pct": s.used_pct,
                        "absolute": s.absolute_label,
                    })
                })
                .collect(),
        ),
        HistoryMode::Metered => serde_json::Value::Array(
            crate::main_window::history_table::filter_metered_points(h, ht.range)
                .into_iter()
                .map(|p| {
                    serde_json::json!({
                        "bucket": p.bucket,
                        "source": if p.is_official { "official" } else { "estimated" },
                        "cost": p.cost_dec.to_string(),
                        "tokens": p.dims.total(),
                        "cache_rate_pct": p.cache_rate_pct,
                    })
                })
                .collect(),
        ),
    };
    serde_json::to_string_pretty(&val).unwrap_or_else(|_| "[]".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn select_history_mode_clamps_sort_col_and_wheel_respects_filtered_count() -> Result<(), String>
    {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let (r, mut st) = (
            crate::surfaces::SharedRenderer::new(),
            (*crate::state::fixture_m3_view_state(true)).clone(),
        );
        if let Some(m3) = st.m3.as_mut().map(std::sync::Arc::make_mut) {
            m3.history.cycles = vec![HistoryCycle {
                account_id: Some("p_a".to_string()),
                samples: (0..12)
                    .map(|i| HistorySample {
                        timestamp_label: format!("{i:02}:00"),
                        x_norm: i as f64 / 11.0,
                        remaining_pct: 80.0,
                        used_pct: 20.0,
                        absolute_label: None,
                    })
                    .collect(),
            }];
            m3.history.cycles.push(HistoryCycle {
                account_id: Some("p_b".to_string()),
                samples: vec![HistorySample {
                    timestamp_label: "12:00".to_string(),
                    x_norm: 0.0,
                    remaining_pct: 50.0,
                    used_pct: 50.0,
                    absolute_label: None,
                }],
            });
        }
        let mut mw = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;
        mw.history.mode = HistoryMode::Metered;
        mw.history.sort_col = 4;
        mw.history.account_dropdown_open = true;
        let _ = crate::main_window::actions::apply_hit_action(
            &mut mw,
            HitAction::SelectHistoryMode(HistoryMode::Plans),
            0.0,
            &st,
            &r,
        );
        assert_eq!(mw.history.sort_col, 3);
        assert!(!mw.history.account_dropdown_open);

        // Filtered p_b has only 1 row (<= 8) even though unfiltered total is 13 (> 8).
        mw.history.range = crate::state_m3::HistoryRange::Days90;
        mw.history.account_filter = Some("p_b".to_string());
        mw.history.table_bounds_y = Some((0.0, 500.0));
        assert!(!crate::main_window::body_clip::try_scroll_history_table(
            &mut mw, -120, 0.0, &st,
        ));
        mw.hide();
        Ok(())
    }
}
