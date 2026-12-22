#![forbid(unsafe_code)]

//! Virtualized collapsible data table (`28dp` rows, `min(8, rows)` viewport, zebra `hud_slot`,
//! sortable headers) + `UTF-8-SIG` formula-safe CSV/JSON exports for Tab 3 (`用量历史`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, fit_dp, format_safe_csv, format_tokens_compact, push_text, HitAction,
    HitRegion, TextBufItem,
};
use crate::main_window::tab_history::{
    HistoryTabState, TABLE_MAX_VISIBLE_ROWS, TABLE_ROW_HEIGHT_DP,
};
use crate::render::canvas::{draw_card, fill_rounded_rect, hex_color};
use crate::state::ViewState;
use crate::state_m3::{HistoryMode, HistoryViewData};
use crate::win32_sys::dwrite::TextRole;

pub(super) fn export_history_csv(ht: &HistoryTabState, state: &ViewState) -> String {
    let Some(h) = state.m3.as_ref().map(|m| &m.history) else {
        return "\u{FEFF}".to_string();
    };
    match ht.mode {
        HistoryMode::Plans => {
            let mut rows = Vec::new();
            for cyc in &h.cycles {
                for s in &cyc.samples {
                    rows.push(vec![
                        s.timestamp_label.clone(),
                        format!("{:.1}", s.remaining_pct),
                        format!("{:.1}", s.used_pct),
                        s.absolute_label.clone().unwrap_or_default(),
                    ]);
                }
            }
            format_safe_csv(&["时间", "剩余 %", "已用 %", "绝对值"], &rows)
        }
        HistoryMode::Metered => {
            let rows: Vec<Vec<String>> = h
                .metered_points
                .iter()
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
            format_safe_csv(&["时间", "口径", "花费", "Tokens", "缓存命中"], &rows)
        }
    }
}

pub(super) fn export_history_json(ht: &HistoryTabState, state: &ViewState) -> String {
    let Some(h) = state.m3.as_ref().map(|m| &m.history) else {
        return "[]".to_string();
    };
    let val = match ht.mode {
        HistoryMode::Plans => serde_json::Value::Array(
            h.cycles
                .iter()
                .flat_map(|c| c.samples.iter())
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
            h.metered_points
                .iter()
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

#[allow(clippy::too_many_arguments)]
pub(super) fn render_history_table(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    history: &HistoryViewData,
    ht: &HistoryTabState,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let start_y = y;
    let tbl_lbl = if ht.table_open {
        "收起数据列表"
    } else {
        "数据列表"
    };
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x,
        y,
        108.0,
        26.0,
        scale,
        tbl_lbl,
        ht.table_open,
        HitAction::ToggleHistoryTable,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + content_w - 156.0,
        y,
        74.0,
        26.0,
        scale,
        "导出 CSV",
        false,
        HitAction::ExportHistoryCsv,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + content_w - 76.0,
        y,
        76.0,
        26.0,
        scale,
        "导出 JSON",
        false,
        HitAction::ExportHistoryJson,
        palette,
    );
    y += 32.0;

    if !ht.table_open {
        return y - start_y;
    }

    let mut rows: Vec<Vec<String>> = match ht.mode {
        HistoryMode::Plans => {
            let mut list: Vec<(usize, &crate::state_m3::HistorySample)> = history
                .cycles
                .iter()
                .flat_map(|c| c.samples.iter())
                .enumerate()
                .collect();
            sort_plan_rows(&mut list, ht.sort_col, ht.sort_asc);
            list.into_iter()
                .map(|(_, s)| {
                    vec![
                        s.timestamp_label.clone(),
                        format!("{:.1}%", s.remaining_pct),
                        format!("{:.1}%", s.used_pct),
                        s.absolute_label.clone().unwrap_or_else(|| "—".to_string()),
                    ]
                })
                .collect()
        }
        HistoryMode::Metered => {
            let mut list: Vec<&crate::state_m3::MeteredHistoryPoint> =
                history.metered_points.iter().collect();
            sort_metered_rows(&mut list, ht.sort_col, ht.sort_asc);
            list.into_iter()
                .map(|p| {
                    vec![
                        p.bucket.clone(),
                        if p.is_official { "官方" } else { "估算" }.to_string(),
                        format!("{}{}", history.currency_symbol, p.cost_dec),
                        format_tokens_compact(p.dims.total()),
                        format!("{:.1}%", p.cache_rate_pct),
                    ]
                })
                .collect()
        }
    };
    let _ = &mut rows;
    let headers: &[&str] = match ht.mode {
        HistoryMode::Plans => &["时间", "剩余 %", "已用 %", "绝对值"],
        HistoryMode::Metered => &["时间", "口径", "花费", "Tokens", "缓存命中"],
    };
    let vis_rows = rows.len().min(TABLE_MAX_VISIBLE_ROWS);
    let th = TABLE_ROW_HEIGHT_DP * (vis_rows as f32 + 1.0);
    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        th * scale,
        10.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    fill_rounded_rect(
        pm,
        (origin_x + 1.0) * scale,
        (y + 1.0) * scale,
        (content_w - 2.0) * scale,
        (TABLE_ROW_HEIGHT_DP - 1.0) * scale,
        9.0 * scale,
        hex_color(palette.hud_slot, 255),
    );
    let col_w = content_w / headers.len() as f32;
    for (ci, h) in headers.iter().enumerate() {
        let cx = origin_x + ci as f32 * col_w;
        push_text(
            texts,
            fit_dp(h, col_w - 10.0, 11.5),
            cx + 10.0,
            y + 6.0,
            col_w - 12.0,
            16.0,
            TextRole::BodyBold,
            11.5,
            palette.text_secondary,
        );
        hits.push(HitRegion {
            x: cx,
            y,
            w: col_w,
            h: TABLE_ROW_HEIGHT_DP,
            action: HitAction::SortHistoryTable(ci),
            tooltip: None,
        });
    }
    let start = ht.table_scroll_row.min(rows.len().saturating_sub(vis_rows));
    for (vi, row) in rows.iter().skip(start).take(vis_rows).enumerate() {
        let ry = y + (vi + 1) as f32 * TABLE_ROW_HEIGHT_DP;
        if vi % 2 == 1 {
            fill_rounded_rect(
                pm,
                (origin_x + 1.0) * scale,
                ry * scale,
                (content_w - 2.0) * scale,
                TABLE_ROW_HEIGHT_DP * scale,
                0.0,
                hex_color(palette.hud_slot, 255),
            );
        }
        for (ci, cell) in row.iter().enumerate() {
            let cx = origin_x + ci as f32 * col_w;
            push_text(
                texts,
                fit_dp(cell, col_w - 12.0, 11.5),
                cx + 10.0,
                ry + 6.0,
                col_w - 12.0,
                16.0,
                TextRole::Numeric,
                11.5,
                palette.text,
            );
        }
    }
    y + th + 10.0 - start_y
}

fn sort_plan_rows(list: &mut [(usize, &crate::state_m3::HistorySample)], col: usize, asc: bool) {
    list.sort_by(|a, b| {
        let ord = match col {
            1 => a.1.remaining_pct.total_cmp(&b.1.remaining_pct),
            2 => a.1.used_pct.total_cmp(&b.1.used_pct),
            3 => {
                a.1.absolute_label
                    .as_deref()
                    .unwrap_or("")
                    .cmp(b.1.absolute_label.as_deref().unwrap_or(""))
            }
            _ => {
                a.1.timestamp_label
                    .cmp(&b.1.timestamp_label)
                    .then(a.0.cmp(&b.0))
            }
        };
        if asc {
            ord
        } else {
            ord.reverse()
        }
    });
}

fn sort_metered_rows(list: &mut [&crate::state_m3::MeteredHistoryPoint], col: usize, asc: bool) {
    list.sort_by(|a, b| {
        let ord = match col {
            1 => a.is_official.cmp(&b.is_official),
            2 => a.cost_dec.cmp(&b.cost_dec),
            3 => a.dims.total().cmp(&b.dims.total()),
            4 => a.cache_rate_pct.total_cmp(&b.cache_rate_pct),
            _ => a.bucket.cmp(&b.bucket),
        };
        if asc {
            ord
        } else {
            ord.reverse()
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state_m3::{HistorySample, MeteredHistoryPoint, TokenDims};
    use rust_decimal::Decimal;

    #[test]
    fn typed_sorting_orders_percentages_and_costs_numerically() {
        let s1 = HistorySample {
            timestamp_label: "a".into(),
            x_norm: 0.0,
            remaining_pct: 5.0,
            used_pct: 95.0,
            absolute_label: None,
        };
        let s2 = HistorySample {
            timestamp_label: "b".into(),
            x_norm: 0.5,
            remaining_pct: 100.0,
            used_pct: 0.0,
            absolute_label: None,
        };
        let s3 = HistorySample {
            timestamp_label: "c".into(),
            x_norm: 1.0,
            remaining_pct: 20.0,
            used_pct: 80.0,
            absolute_label: None,
        };
        let mut plans = vec![(0, &s1), (1, &s2), (2, &s3)];
        sort_plan_rows(&mut plans, 1, false);
        assert_eq!(
            plans.iter().map(|p| p.1.remaining_pct).collect::<Vec<_>>(),
            vec![100.0, 20.0, 5.0]
        );

        let p1 = MeteredHistoryPoint {
            bucket: "1".into(),
            is_official: true,
            cost: 2.5,
            cost_dec: Decimal::from_i128_with_scale(250, 2),
            dims: TokenDims::default(),
            cache_rate_pct: 10.0,
        };
        let p2 = MeteredHistoryPoint {
            bucket: "2".into(),
            is_official: false,
            cost: 12.0,
            cost_dec: Decimal::from_i128_with_scale(1200, 2),
            dims: TokenDims::default(),
            cache_rate_pct: 90.0,
        };
        let mut met = vec![&p1, &p2];
        sort_metered_rows(&mut met, 2, false);
        assert_eq!(met[0].cost_dec, Decimal::from_i128_with_scale(1200, 2));
        assert_eq!(met[1].cost_dec, Decimal::from_i128_with_scale(250, 2));
    }
}
