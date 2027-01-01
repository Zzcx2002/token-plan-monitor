#![forbid(unsafe_code)]

//! Wave R12A Token Stats Bento attribution detail card (strict `输入 / 输出 / 缓存读` D-28):
//! - Responsive `>= 780dp` **9 columns** (`模型 / 来源 / 请求数 / 输入 / 输出 / 缓存读 / 命中率 / 估算花费 / 占比与合计`)
//! - `< 780dp` **6 columns** (`模型 / 来源 / 输入 / 输出 / 缓存读 / 合计`)
//! - Clickable sortable column headers with vector chevron indicators and row hover wash.

use std::collections::BTreeMap;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::bento_tokens::row_dims;
use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, format_tokens_compact, push_text, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::tokens_legends::fold_three_dims;
use crate::render::canvas::{fill_rounded_rect, hex_color};
use crate::render::icons::draw_chevron_vertical;
use crate::render::palette_presets::resolve_soft_tint;
use crate::render::surface_tokens::rgba_color;
use crate::state::ViewState;
use crate::state_dashboard::{DashboardViewData, PaletteId};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const ATTRIBUTION_9COL_MIN_W_DP: f32 = 780.0;

#[inline]
pub(crate) fn attribution_table_col_count(content_w: f32) -> usize {
    if content_w >= ATTRIBUTION_9COL_MIN_W_DP {
        9
    } else {
        6
    }
}

struct TableRow<'a> {
    model_key: &'a str,
    display_name: &'a str,
    source_label: &'a str,
    requests: u64,
    di: u64,
    do_: u64,
    dc: u64,
    total: u64,
    hit_rate: f64,
    cost_f64: f64,
    share_pct: f64,
}

fn cost_map_by_model(dash: &DashboardViewData, ts: &TokensTabState) -> BTreeMap<String, f64> {
    let cross = dash.cross_filter(ts.range, &ts.source_id, None);
    let mut map = BTreeMap::new();
    for (midx, _tok, cost) in cross.by_model {
        if let Some(m) = dash.model_dict.get(usize::from(midx)) {
            if cost.is_finite() && cost > 0.0 {
                map.insert(m.model_key.clone(), cost);
            }
        }
    }
    map
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_attribution_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ts: &TokensTabState,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
) -> f32 {
    let empty = Vec::new();
    let filtered = state
        .m3
        .as_ref()
        .map(|m| ts.filtered_models_for_stats(&m.token_stats))
        .unwrap_or(empty);
    let default_dash = DashboardViewData::default();
    let dash = state
        .m3
        .as_ref()
        .map(|m| &m.dashboard)
        .unwrap_or(&default_dash);
    let cost_map = cost_map_by_model(dash, ts);
    let sym = state.metered.currency_symbol.as_str();

    let mut rows: Vec<TableRow<'_>> = filtered
        .iter()
        .map(|r| {
            let dims = row_dims(r.dims, ts, &r.model_key);
            let (di, do_, dc) = fold_three_dims(dims);
            let total = di.saturating_add(do_).saturating_add(dc);
            let cost_f64 = cost_map.get(&r.model_key).copied().unwrap_or(0.0);
            TableRow {
                model_key: &r.model_key,
                display_name: &r.display_name,
                source_label: &r.source_label,
                requests: r.requests,
                di,
                do_,
                dc,
                total,
                hit_rate: dims.cache_hit_rate(),
                cost_f64,
                share_pct: 0.0,
            }
        })
        .collect();
    let grand_total: u64 = rows.iter().map(|r| r.total).sum();
    if grand_total > 0 {
        for r in &mut rows {
            r.share_pct = r.total as f64 / grand_total as f64 * 100.0;
        }
    }

    let sort_col = ts.table_sort_col;
    let sort_asc = ts.table_sort_asc;
    rows.sort_by(|a, b| {
        let ord = match sort_col {
            0 => a.display_name.cmp(b.display_name),
            1 => a.source_label.cmp(b.source_label),
            2 => a.requests.cmp(&b.requests),
            3 => a.di.cmp(&b.di),
            4 => a.do_.cmp(&b.do_),
            5 => a.dc.cmp(&b.dc),
            6 => a.hit_rate.total_cmp(&b.hit_rate),
            7 => a.cost_f64.total_cmp(&b.cost_f64),
            _ => a.total.cmp(&b.total),
        };
        if sort_asc { ord } else { ord.reverse() }.then_with(|| a.model_key.cmp(b.model_key))
    });

    let shown = rows.len().min(12);
    let card_h = 76.0 + shown.max(1) as f32 * 27.0 + 28.0;
    draw_bento_card(
        pm, origin_x, y, content_w, card_h, scale, is_dark, pid, false, palette,
    );
    push_text(
        texts,
        "模型归因明细",
        origin_x + 14.0,
        y + 10.0,
        (content_w - 28.0).max(60.0),
        19.0,
        TextRole::TitleSemiBold,
        14.0,
        palette.text,
    );

    let col_count = attribution_table_col_count(content_w);
    let (col_defs, cols_x, cols_w): (Vec<(u8, &str)>, Vec<f32>, Vec<f32>) = if col_count == 9 {
        let specs: &[(u8, &str, f32, f32)] = &[
            (0, "模型", 0.00, 0.16),
            (1, "来源", 0.17, 0.11),
            (2, "请求数", 0.29, 0.08),
            (3, "输入", 0.38, 0.09),
            (4, "输出", 0.48, 0.09),
            (5, "缓存读", 0.58, 0.09),
            (6, "命中率", 0.68, 0.08),
            (7, "估算花费", 0.77, 0.10),
            (8, "占比与合计", 0.88, 0.12),
        ];
        let inner = (content_w - 28.0).max(200.0);
        (
            specs.iter().map(|&(id, l, _, _)| (id, l)).collect(),
            specs
                .iter()
                .map(|&(_, _, fx, _)| origin_x + 14.0 + inner * fx)
                .collect(),
            specs
                .iter()
                .map(|&(_, _, _, fw)| (inner * fw).max(32.0))
                .collect(),
        )
    } else {
        let specs: &[(u8, &str, f32, f32)] = &[
            (0, "模型", 0.00, 0.24),
            (1, "来源", 0.25, 0.15),
            (3, "输入", 0.41, 0.14),
            (4, "输出", 0.56, 0.13),
            (5, "缓存读", 0.70, 0.14),
            (8, "合计", 0.85, 0.15),
        ];
        let inner = (content_w - 28.0).max(160.0);
        (
            specs.iter().map(|&(id, l, _, _)| (id, l)).collect(),
            specs
                .iter()
                .map(|&(_, _, fx, _)| origin_x + 14.0 + inner * fx)
                .collect(),
            specs
                .iter()
                .map(|&(_, _, _, fw)| (inner * fw).max(32.0))
                .collect(),
        )
    };

    for (i, &(cid, label)) in col_defs.iter().enumerate() {
        let is_active_sort = sort_col == cid;
        let lbl_w = (cols_w[i] - if is_active_sort { 10.0 } else { 0.0 }).max(20.0);
        push_text(
            texts,
            fit_dp(label, lbl_w, 11.0),
            cols_x[i],
            y + 36.0,
            lbl_w,
            16.0,
            if is_active_sort {
                TextRole::BodyMedium
            } else {
                TextRole::Body
            },
            11.0,
            if is_active_sort {
                palette.accent_link
            } else {
                palette.muted
            },
        );
        if is_active_sort {
            let lw = estimate_text_width_dp(label, 11.0).min((cols_w[i] - 10.0).max(16.0));
            draw_chevron_vertical(
                pm,
                (cols_x[i] + lw + 5.0) * scale,
                (y + 44.0) * scale,
                7.0 * scale,
                sort_asc,
                hex_color(palette.accent_link, 255),
            );
        }
        hits.push(HitRegion {
            x: cols_x[i],
            y: y + 34.0,
            w: cols_w[i],
            h: 20.0,
            action: HitAction::SortTokenTableCol(cid),
            tooltip: Some(vec![format!("按“{label}”排序")]),
        });
    }

    if shown == 0 {
        push_text(
            texts,
            "当前筛选范围内无 Token 用量记录",
            origin_x + 14.0,
            y + 62.0,
            (content_w - 28.0).max(60.0),
            18.0,
            TextRole::Body,
            12.0,
            palette.muted,
        );
    }

    let soft_bg = rgba_color(resolve_soft_tint(is_dark, pid));
    for (ri, r) in rows.iter().take(shown).enumerate() {
        let ry = y + 58.0 + ri as f32 * 27.0;
        let selected = ts.model_filter.as_deref() == Some(r.model_key);
        let hovered = ts.hover_pos_dp.is_some_and(|(hx, hy)| {
            hx >= origin_x + 8.0
                && hx <= origin_x + content_w - 8.0
                && hy >= ry - 2.0
                && hy <= ry + 24.0
        });
        if selected || hovered {
            fill_rounded_rect(
                pm,
                (origin_x + 8.0) * scale,
                (ry - 2.0) * scale,
                (content_w - 16.0).max(20.0) * scale,
                26.0 * scale,
                6.0 * scale,
                if selected {
                    soft_bg
                } else {
                    hex_color(palette.hover, 255)
                },
            );
        }
        let vals: Vec<String> = if col_count == 9 {
            vec![
                fit_dp(r.display_name, cols_w[0], 11.0),
                fit_dp(r.source_label, cols_w[1], 11.0),
                r.requests.to_string(),
                format_tokens_compact(r.di),
                format_tokens_compact(r.do_),
                format_tokens_compact(r.dc),
                format!("{:.1}%", r.hit_rate),
                if r.cost_f64 > 0.0 {
                    let dec =
                        rust_decimal::Decimal::from_f64_retain(r.cost_f64).unwrap_or_default();
                    crate::main_window::tab_tokens::chart_axis::format_display_cost_with_rate(
                        dec,
                        sym,
                        ts.currency_usd,
                        false,
                        state.metered.usd_to_cny_rate,
                    )
                } else {
                    "—".to_string()
                },
                format!("{:.0}% · {}", r.share_pct, format_tokens_compact(r.total)),
            ]
        } else {
            vec![
                fit_dp(r.display_name, cols_w[0], 11.0),
                fit_dp(r.source_label, cols_w[1], 11.0),
                format_tokens_compact(r.di),
                format_tokens_compact(r.do_),
                format_tokens_compact(r.dc),
                format_tokens_compact(r.total),
            ]
        };
        for (ci, val) in vals.into_iter().enumerate() {
            push_text(
                texts,
                fit_dp(&val, cols_w[ci], 11.0),
                cols_x[ci],
                ry + 3.0,
                cols_w[ci],
                16.0,
                if ci == 0 || ci == 1 {
                    TextRole::Body
                } else {
                    TextRole::Numeric
                },
                11.0,
                if selected {
                    palette.text
                } else {
                    palette.text_secondary
                },
            );
        }
        hits.push(HitRegion {
            x: origin_x + 8.0,
            y: ry - 2.0,
            w: (content_w - 16.0).max(20.0),
            h: 27.0,
            action: HitAction::ToggleTokenCrossFilter(Some(r.model_key.to_string())),
            tooltip: Some(vec![
                format!("模型 {} · 来源 {}", r.display_name, r.source_label),
                "点击交叉筛选此模型，再次点击取消".to_string(),
            ]),
        });
    }

    push_text(
        texts,
        fit_dp(&ts.summary_text(state), (content_w - 28.0).max(60.0), 11.0),
        origin_x + 14.0,
        y + card_h - 24.0,
        (content_w - 28.0).max(60.0),
        16.0,
        TextRole::BodyMedium,
        11.0,
        palette.muted,
    );

    y + card_h + 12.0
}
