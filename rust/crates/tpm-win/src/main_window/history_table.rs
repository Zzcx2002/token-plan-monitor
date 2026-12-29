#![forbid(unsafe_code)]

//! Virtualized collapsible data table (`28dp` rows, `min(8, rows)` viewport, zebra `hud_slot`,
//! weighted right-aligned numeric columns, `▲`/`▼` sort arrows, `1-8 / N` pagination indicator)
//! + range-filtered `UTF-8-SIG` formula-safe CSV/JSON exports for Tab 3 (`用量历史`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_inset_group_card, draw_seam, estimate_text_width_dp, fit_dp,
    format_tokens_compact, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_history::{TABLE_MAX_VISIBLE_ROWS, TABLE_ROW_HEIGHT_DP};
use crate::render::canvas::{fill_rounded_rect, hex_color};
use crate::state::ViewState;
use crate::state_m3::{HistoryMode, HistoryRange, HistoryViewData, MeteredMetric};

pub type ScopedHistoryKey = (HistoryMode, Option<String>, Option<String>, u64);

pub struct HistoryTabState {
    pub mode: HistoryMode,
    pub range: HistoryRange,
    pub window_kind: u8, // 0=all, 1=5h, 2=7d
    pub currency_usd: bool,
    pub metric: MeteredMetric,
    pub metric_dropdown_open: bool,
    pub account_filter: Option<String>,
    pub metered_account_filter: Option<String>,
    pub account_dropdown_open: bool,
    pub table_open: bool,
    pub sort_col: usize,
    pub sort_asc: bool,
    pub table_scroll_row: usize,
    pub table_bounds_y: Option<(f32, f32)>,
    pub hover_x_dp: Option<f32>,
    /// Cached account-scoped `HistoryViewData` keyed by `(mode, plan_filter, metered_filter, cycles_len, metered_len)`.
    pub cached_scoped_key: Option<ScopedHistoryKey>,
    pub cached_scoped_data: Option<std::sync::Arc<HistoryViewData>>,
}

impl Default for HistoryTabState {
    fn default() -> Self {
        Self {
            mode: HistoryMode::Plans,
            range: HistoryRange::Days7,
            window_kind: 0,
            currency_usd: false,
            metric: MeteredMetric::Cost,
            metric_dropdown_open: false,
            account_filter: None,
            metered_account_filter: None,
            account_dropdown_open: false,
            table_open: true,
            sort_col: 0,
            sort_asc: true,
            table_scroll_row: 0,
            table_bounds_y: None,
            hover_x_dp: None,
            cached_scoped_key: None,
            cached_scoped_data: None,
        }
    }
}

impl HistoryTabState {
    pub fn export_csv(&self, state: &ViewState) -> String {
        export_history_csv(self, state)
    }

    pub fn export_json(&self, state: &ViewState) -> String {
        export_history_json(self, state)
    }
}

/// Multi-account `FluentSelect` trigger for History (`P2-7`), shown only when `accounts.len() > 1`.
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_history_account_select(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    history: &HistoryViewData,
    ht: &HistoryTabState,
    icons: &crate::render::brand_icons::BrandIconPool,
    is_dark: bool,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let opts =
        crate::main_window::history_filters::history_account_options(state, history, ht.mode);
    let active = crate::main_window::history_filters::active_account_filter(ht);
    let lbl = active
        .and_then(|id| opts.iter().find(|(oid, _)| oid == id))
        .map(|(_, name)| name.as_str())
        .unwrap_or("全部账号");
    let leading_brand = active.and_then(|id| match ht.mode {
        HistoryMode::Plans => state
            .accounts
            .iter()
            .find(|a| a.id == id)
            .map(|a| a.brand_id.as_str()),
        HistoryMode::Metered => Some(id),
    });
    let icon_ctx = leading_brand.map(|bid| (icons, is_dark, bid));
    crate::main_window::controls::draw_fluent_select(
        pm,
        texts,
        hits,
        x,
        y,
        w,
        h,
        scale,
        &fit_dp(lbl, (w - 42.0).max(40.0), 11.0),
        icon_ctx,
        ht.account_dropdown_open,
        false,
        HitAction::ToggleHistoryAccountDropdown,
        palette,
    );
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_history_account_popup(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    history: &HistoryViewData,
    ht: &HistoryTabState,
    icons: &crate::render::brand_icons::BrandIconPool,
    is_dark: bool,
    x: f32,
    y: f32,
    w: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let all_opts =
        crate::main_window::history_filters::history_account_options(state, history, ht.mode);
    let active = crate::main_window::history_filters::active_account_filter(ht);
    let mut opts = vec![(
        "全部账号".to_string(),
        active.is_none(),
        HitAction::SelectHistoryAccount(None),
    )];
    let mut brand_ids: Vec<&str> = Vec::with_capacity(all_opts.len() + 1);
    brand_ids.push("");
    for (oid, name) in &all_opts {
        let bid = match ht.mode {
            HistoryMode::Plans => state
                .accounts
                .iter()
                .find(|a| a.id == *oid)
                .map(|a| a.brand_id.as_str())
                .unwrap_or(""),
            HistoryMode::Metered => oid.as_str(),
        };
        brand_ids.push(bid);
        opts.push((
            fit_dp(name, (w - 44.0).max(60.0), 11.0),
            active == Some(oid.as_str()),
            HitAction::SelectHistoryAccount(Some(oid.clone())),
        ));
    }
    crate::main_window::overlay::enqueue_or_draw_select_popup(
        pm,
        texts,
        hits,
        x,
        y - 28.0,
        y,
        w,
        scale,
        &opts,
        Some((icons, is_dark, &brand_ids)),
        palette,
    );
}

pub(super) fn range_sample_limit(range: HistoryRange) -> usize {
    match range {
        HistoryRange::Hours24 => 24,
        HistoryRange::Days7 => 64,
        HistoryRange::Days30 => 180,
        HistoryRange::Days90 => 540,
    }
}

pub(super) fn filter_plan_samples(
    h: &HistoryViewData,
    range: HistoryRange,
) -> Vec<&crate::state_m3::HistorySample> {
    let all: Vec<&crate::state_m3::HistorySample> =
        h.cycles.iter().flat_map(|c| c.samples.iter()).collect();
    let lim = match range {
        HistoryRange::Hours24 => 6,
        HistoryRange::Days7 => 24,
        HistoryRange::Days30 => 90,
        HistoryRange::Days90 => all.len(),
    };
    let skip = all.len().saturating_sub(lim);
    all.into_iter().skip(skip).collect()
}

pub(super) fn filter_metered_points(
    h: &HistoryViewData,
    range: HistoryRange,
) -> Vec<&crate::state_m3::MeteredHistoryPoint> {
    let lim = range_sample_limit(range);
    h.metered_points
        .iter()
        .skip(h.metered_points.len().saturating_sub(lim))
        .collect()
}
use crate::win32_sys::dwrite::TextRole;

pub(super) use crate::main_window::history_plan::{
    export_history_csv, export_history_json, filter_plan_cycles, filter_plan_samples_for_window,
};

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_history_table(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    history: &HistoryViewData,
    ht: &mut HistoryTabState,
    usd_to_cny_rate: Option<rust_decimal::Decimal>,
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
        104.0,
        26.0,
        scale,
        tbl_lbl,
        false,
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
        ht.table_bounds_y = None;
        return y - start_y;
    }

    let rows: Vec<Vec<String>> = match ht.mode {
        HistoryMode::Plans => {
            let mut list: Vec<(usize, &crate::state_m3::HistorySample)> =
                filter_plan_samples_for_window(history, ht.range, ht.window_kind)
                    .into_iter()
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
            let mut list = filter_metered_points(history, ht.range);
            sort_metered_rows(&mut list, ht.sort_col, ht.sort_asc);
            list.into_iter()
                .map(|p| {
                    vec![
                        p.bucket.clone(),
                        if p.is_official { "官方" } else { "估算" }.to_string(),
                        crate::main_window::tab_tokens::chart_axis::format_display_cost_with_rate(
                            p.cost_dec,
                            &history.currency_symbol,
                            ht.currency_usd,
                            !p.is_official,
                            usd_to_cny_rate,
                        ),
                        format_tokens_compact(p.dims.total()),
                        format!("{:.1}%", p.cache_rate_pct),
                    ]
                })
                .collect()
        }
    };
    let (headers, weights, right_align): (&[&str], &[f32], &[bool]) = match ht.mode {
        HistoryMode::Plans => (
            &["时间", "剩余 %", "已用 %", "绝对值"],
            &[0.34, 0.20, 0.20, 0.26],
            &[false, true, true, true],
        ),
        HistoryMode::Metered => (
            &["时间", "口径", "花费", "Token", "缓存命中"],
            &[0.26, 0.14, 0.20, 0.22, 0.18],
            &[false, false, true, true, true],
        ),
    };
    let total_rows = rows.len();
    let vis_rows = total_rows.min(TABLE_MAX_VISIBLE_ROWS);
    let th = TABLE_ROW_HEIGHT_DP * (vis_rows as f32 + 1.0) + 8.0;
    ht.table_bounds_y = Some((y, y + th));
    draw_inset_group_card(pm, origin_x, y, content_w, th, scale, palette);
    fill_rounded_rect(
        pm,
        (origin_x + 1.0) * scale,
        (y + 1.0) * scale,
        (content_w - 2.0) * scale,
        (TABLE_ROW_HEIGHT_DP - 1.0) * scale,
        11.0 * scale,
        hex_color(palette.hud_slot, 255),
    );
    draw_seam(
        pm,
        origin_x + 10.0,
        y + TABLE_ROW_HEIGHT_DP,
        content_w - 20.0,
        scale,
        palette,
    );
    let mut cx = origin_x;
    for (ci, h) in headers.iter().enumerate() {
        let cw = content_w * weights[ci];
        let is_sorted = ht.sort_col == ci;
        let arrow_pad = if is_sorted { 12.0 } else { 0.0 };
        let fit = fit_dp(h, cw - 8.0 - arrow_pad, 11.0);
        let tw = estimate_text_width_dp(&fit, 11.0);
        let tx = if right_align[ci] {
            (cx + cw - tw - 7.0 - arrow_pad).max(cx + 4.0)
        } else {
            cx + 7.0
        };
        if is_sorted {
            let ax = if right_align[ci] {
                cx + cw - 10.0
            } else {
                (tx + tw + 8.0).min(cx + cw - 8.0)
            };
            crate::render::icons::draw_chevron_vertical(
                pm,
                ax * scale,
                (y + 14.0) * scale,
                8.0 * scale,
                ht.sort_asc,
                hex_color(palette.text_secondary, 255),
            );
        }
        push_text(
            texts,
            fit,
            tx,
            y + 6.0,
            cw - 12.0,
            16.0,
            TextRole::BodyBold,
            11.0,
            palette.text_secondary,
        );
        let row_act = HitAction::SortHistoryTable(ci);
        let (ht_hov, pt_prs) = crate::main_window::anim::frame_hover_press(&row_act);
        if ht_hov > 0.01 || pt_prs > 0.01 {
            let a = (52.0 * ht_hov + 38.0 * pt_prs).round().clamp(1.0, 120.0) as u8;
            fill_rounded_rect(
                pm,
                (cx + 2.0) * scale,
                (y + 3.0) * scale,
                (cw - 4.0) * scale,
                (TABLE_ROW_HEIGHT_DP - 6.0) * scale,
                6.0 * scale,
                hex_color(palette.well_inset, a),
            );
        }
        hits.push(HitRegion {
            x: cx,
            y,
            w: cw,
            h: TABLE_ROW_HEIGHT_DP,
            action: row_act,
            tooltip: None,
        });
        cx += cw;
    }
    let start = ht.table_scroll_row.min(total_rows.saturating_sub(vis_rows));
    for (vi, row) in rows.iter().skip(start).take(vis_rows).enumerate() {
        let ry = y + (vi + 1) as f32 * TABLE_ROW_HEIGHT_DP;
        if vi % 2 == 1 {
            let slot_rgba = hex_color(palette.hud_slot, 255);
            if vi + 1 == vis_rows {
                let h = (TABLE_ROW_HEIGHT_DP - 1.0).max(1.0);
                let r = 11.0_f32.min(h * 0.5);
                fill_rounded_rect(
                    pm,
                    (origin_x + 1.0) * scale,
                    ry * scale,
                    (content_w - 2.0) * scale,
                    h * scale,
                    r * scale,
                    slot_rgba,
                );
                fill_rounded_rect(
                    pm,
                    (origin_x + 1.0) * scale,
                    ry * scale,
                    (content_w - 2.0) * scale,
                    r * scale,
                    0.0,
                    slot_rgba,
                );
            } else {
                fill_rounded_rect(
                    pm,
                    (origin_x + 1.0) * scale,
                    ry * scale,
                    (content_w - 2.0) * scale,
                    TABLE_ROW_HEIGHT_DP * scale,
                    0.0,
                    slot_rgba,
                );
            }
        }
        let mut rcx = origin_x;
        for (ci, cell) in row.iter().enumerate() {
            let cw = content_w * weights[ci];
            let fit = fit_dp(cell, cw - 8.0, 11.0);
            let tw = estimate_text_width_dp(&fit, 11.0);
            let tx = if right_align[ci] {
                (rcx + cw - tw - 7.0).max(rcx + 4.0)
            } else {
                rcx + 7.0
            };
            push_text(
                texts,
                fit,
                tx,
                ry + 6.0,
                cw - 12.0,
                16.0,
                TextRole::Numeric,
                11.0,
                palette.text,
            );
            rcx += cw;
        }
    }
    // Pagination indicator (`1-8 / N`).
    if total_rows > 0 {
        let from = start + 1;
        let to = (start + vis_rows).min(total_rows);
        push_text(
            texts,
            format!("{from}-{to} / {total_rows}"),
            origin_x + content_w - 92.0,
            y + th + 3.0,
            90.0,
            14.0,
            TextRole::Numeric,
            10.0,
            palette.muted,
        );
    }
    y + th + 20.0 - start_y
}

pub(super) use crate::main_window::history_filters::{sort_metered_rows, sort_plan_rows};
