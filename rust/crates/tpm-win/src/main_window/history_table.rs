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
        HistoryMode::Plans => history
            .cycles
            .iter()
            .flat_map(|c| c.samples.iter())
            .map(|s| {
                vec![
                    s.timestamp_label.clone(),
                    format!("{:.1}%", s.remaining_pct),
                    format!("{:.1}%", s.used_pct),
                    s.absolute_label.clone().unwrap_or_else(|| "—".to_string()),
                ]
            })
            .collect(),
        HistoryMode::Metered => history
            .metered_points
            .iter()
            .map(|p| {
                vec![
                    p.bucket.clone(),
                    if p.is_official { "官方" } else { "估算" }.to_string(),
                    format!("{}{}", history.currency_symbol, p.cost_dec),
                    format_tokens_compact(p.dims.total()),
                    format!("{:.1}%", p.cache_rate_pct),
                ]
            })
            .collect(),
    };
    let col_idx = ht.sort_col;
    rows.sort_by(|a, b| {
        let av = a.get(col_idx).map(String::as_str).unwrap_or("");
        let bv = b.get(col_idx).map(String::as_str).unwrap_or("");
        if ht.sort_asc {
            av.cmp(bv)
        } else {
            bv.cmp(av)
        }
    });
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
