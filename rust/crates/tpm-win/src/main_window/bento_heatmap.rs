#![forbid(unsafe_code)]

//! Wave R12A Token Stats bottom 12-week daily activity heatmap (`D-60b`).
//! Default collapsed (`0.00ms` grid work, zero cell loop); expanded `12x7 = 84` cells:
//! - `BeforeCollection` draws subtle dashed/light empty outlines
//! - Hovered cell draws `100%` + `1.5px` focus ring, siblings dimmed to `58%` (`alpha = 148`)
//! - Right side shows 4-metric summary (`活跃天数 / 最长连续 / 单日峰值 / 日均 Token`).

use std::cell::Cell;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_heatmap_fast::{
    draw_dashed_empty_cell_fast, fill_cached_rrect_exact, format_requests, format_ymd,
    DashedCellGeom, TinySolid,
};
use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::controls::{
    draw_action_button, estimate_text_width_dp, fit_dp, format_tokens_compact, push_text,
    HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{hex_color, stroke_rounded_rect};
use crate::render::palette_presets::resolve_heatmap_colors;
use crate::state_dashboard::{DashboardViewData, HeatmapDayCell, HeatmapTier};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const HEATMAP_COLS: usize = 12;
pub(crate) const HEATMAP_ROWS: usize = 7;
pub(crate) const HEATMAP_CELL_DP: f32 = 10.0;
pub(crate) const HEATMAP_GAP_DP: f32 = 3.0;
pub(crate) const HEATMAP_RADIUS_DP: f32 = 2.5;
pub(crate) const HEATMAP_BEFORE_NOTE: &str = "早于数据起始日的格子以虚线占位";
pub(crate) const HEATMAP_GRID_W_DP: f32 =
    HEATMAP_COLS as f32 * HEATMAP_CELL_DP + (HEATMAP_COLS as f32 - 1.0) * HEATMAP_GAP_DP;
pub(crate) const HEATMAP_RIGHT_COL_OFFSET_DP: f32 = HEATMAP_GRID_W_DP + 30.0;
pub(crate) const HEATMAP_CARD_H_DP: f32 = 172.0;
pub(crate) const HEATMAP_TOOLTIP_RIGHT_MARGIN_DP: f32 = 8.0;

/// Place heatmap hover tooltip in the clean `70dp` band below the `12x7` grid,
/// clear of the attribution summary line, `"近 12 周活跃热力"` header, grid, and right column.
#[cfg(any(test, feature = "ui-snapshot"))]
#[inline]
pub(crate) fn heatmap_tooltip_anchor_above(gx: f32, header_bottom: f32) -> (f32, f32) {
    ((gx - 12.0).max(8.0), header_bottom + 172.0)
}

/// Align heatmap hover tooltip horizontally with the hovered cell, clamped left of the right column.
pub(crate) fn heatmap_tooltip_anchor_for_cell(
    gx: f32,
    header_bottom: f32,
    hover_idx: usize,
    lines: &[String],
) -> (f32, f32) {
    let col = (hover_idx / HEATMAP_ROWS).min(HEATMAP_COLS.saturating_sub(1));
    let cell_x = gx + col as f32 * (HEATMAP_CELL_DP + HEATMAP_GAP_DP);
    let tw = lines
        .iter()
        .map(|l| estimate_text_width_dp(l, 11.0))
        .fold(40.0_f32, f32::max)
        + 16.0;
    let max_tx = (gx + HEATMAP_RIGHT_COL_OFFSET_DP - HEATMAP_TOOLTIP_RIGHT_MARGIN_DP - tw).max(gx);
    let desired_tx = cell_x.clamp(gx, max_tx);
    ((desired_tx - 12.0).max(8.0), header_bottom + 172.0)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct HeatmapStats {
    pub active_days: usize,
    pub longest_streak: usize,
    pub peak_tokens: u64,
    pub avg_daily_tokens: u64,
}

pub(crate) fn compute_heatmap_stats(cells: &[HeatmapDayCell]) -> HeatmapStats {
    let mut active_days = 0usize;
    let mut collected_days = 0usize;
    let mut cur_streak = 0usize;
    let mut longest_streak = 0usize;
    let mut peak_tokens = 0u64;
    let mut total_tokens = 0u64;
    for c in cells {
        if c.tier == HeatmapTier::BeforeCollection {
            cur_streak = 0;
            continue;
        }
        collected_days += 1;
        total_tokens = total_tokens.saturating_add(c.total_tokens);
        if c.total_tokens > peak_tokens {
            peak_tokens = c.total_tokens;
        }
        if c.total_tokens > 0 {
            active_days += 1;
            cur_streak += 1;
            if cur_streak > longest_streak {
                longest_streak = cur_streak;
            }
        } else {
            cur_streak = 0;
        }
    }
    let avg_daily_tokens = if collected_days > 0 {
        total_tokens / collected_days as u64
    } else {
        0
    };
    HeatmapStats {
        active_days,
        longest_streak,
        peak_tokens,
        avg_daily_tokens,
    }
}

#[cfg(test)]
pub(crate) fn tier_color_hex(tier: HeatmapTier, hm: &[&'static str; 5]) -> Option<&'static str> {
    tier_index(tier).map(|i| hm[i])
}

#[inline]
pub(crate) fn heatmap_drawn_cells(expanded: bool) -> usize {
    if expanded {
        HEATMAP_COLS * HEATMAP_ROWS
    } else {
        0
    }
}

#[inline]
pub(crate) fn heatmap_cell_rect(col: usize, row: usize, gx: f32, gy: f32) -> [f32; 4] {
    [
        gx + col as f32 * (HEATMAP_CELL_DP + HEATMAP_GAP_DP),
        gy + row as f32 * (HEATMAP_CELL_DP + HEATMAP_GAP_DP),
        HEATMAP_CELL_DP,
        HEATMAP_CELL_DP,
    ]
}

#[cfg(test)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn render_bento_heatmap(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    dash: &DashboardViewData,
    expanded: bool,
    hover_idx: Option<usize>,
    grid_origin_out: Option<&Cell<Option<(f32, f32)>>>,
    origin_x: f32,
    y: f32,
    content_w: f32,
    is_dark: bool,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    render_bento_heatmap_with_currency(
        pm,
        texts,
        hits,
        dash,
        expanded,
        hover_idx,
        grid_origin_out,
        origin_x,
        y,
        content_w,
        is_dark,
        scale,
        palette,
        "¥",
        false,
        None,
    )
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_bento_heatmap_with_currency(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    dash: &DashboardViewData,
    expanded: bool,
    hover_idx: Option<usize>,
    grid_origin_out: Option<&Cell<Option<(f32, f32)>>>,
    origin_x: f32,
    y: f32,
    content_w: f32,
    is_dark: bool,
    scale: f32,
    palette: &SemanticPalette,
    currency_symbol: &str,
    currency_usd: bool,
    usd_to_cny_rate: Option<rust_decimal::Decimal>,
) -> f32 {
    push_text(
        texts,
        "近 12 周活跃热力",
        origin_x + 2.0,
        y + 5.0,
        150.0,
        19.0,
        TextRole::TitleSemiBold,
        14.0,
        palette.text,
    );
    let btn_w = 92.0;
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + content_w - btn_w,
        y,
        btn_w,
        26.0,
        scale,
        if expanded {
            "收起热力图"
        } else {
            "展开热力图"
        },
        expanded,
        HitAction::ToggleHeatmapExpanded,
        palette,
    );
    let header_bottom = y + 34.0;
    let total_cells = heatmap_drawn_cells(expanded);
    if total_cells == 0 {
        if let Some(cell) = grid_origin_out {
            cell.set(None);
        }
        return header_bottom;
    }

    let pid = dash.ui_prefs.palette;
    let hm = resolve_heatmap_colors(is_dark, pid);
    let card_h = HEATMAP_CARD_H_DP;
    draw_bento_card(
        pm,
        origin_x,
        header_bottom,
        content_w,
        card_h,
        scale,
        is_dark,
        pid,
        false,
        palette,
    );
    let gx = origin_x + 16.0;
    let gy = header_bottom + 14.0;
    if let Some(cell) = grid_origin_out {
        cell.set(Some((gx, gy)));
    }
    hits.reserve(total_cells);
    texts.reserve(12);
    let hm_colors_full = hm.map(|hex| hex_color(hex, 255));
    let hm_solids_full = hm_colors_full.map(TinySolid::from_color);
    let (hm_colors_dim, hm_solids_dim) = if hover_idx.is_some() {
        let cols = hm.map(|hex| hex_color(hex, 148));
        (cols, cols.map(TinySolid::from_color))
    } else {
        (hm_colors_full, hm_solids_full)
    };
    let muted_rest_solid = TinySolid::from_color(hex_color(palette.muted, 140));
    let muted_hover_solid = TinySolid::from_color(hex_color(palette.muted, 255));
    let dashed_geom = DashedCellGeom::new(HEATMAP_CELL_DP, scale);
    let cell_px = HEATMAP_CELL_DP * scale;
    let radius_px = HEATMAP_RADIUS_DP * scale;
    for (idx, cell) in dash.heatmap.iter().take(total_cells).enumerate() {
        let col = idx / HEATMAP_ROWS;
        let row = idx % HEATMAP_ROWS;
        draw_heatmap_cell(
            pm,
            hits,
            cell,
            idx,
            hover_idx,
            heatmap_cell_rect(col, row, gx, gy),
            &hm_colors_full,
            &hm_solids_full,
            &hm_colors_dim,
            &hm_solids_dim,
            muted_rest_solid,
            muted_hover_solid,
            dashed_geom,
            cell_px,
            radius_px,
            scale,
            palette,
            currency_symbol,
            currency_usd,
            usd_to_cny_rate,
        );
    }

    let rx = gx + HEATMAP_RIGHT_COL_OFFSET_DP;
    let rw = (origin_x + content_w - 16.0 - rx).max(80.0);
    let (sw_step, sw_w, sw_x0, hi_dx, leg_y) = if rw >= 120.0 {
        (15.0_f32, cell_px, 22.0_f32, 100.0_f32, header_bottom + 12.0)
    } else {
        (
            9.0_f32,
            (7.0 * scale).min(cell_px),
            18.0_f32,
            18.0 + 5.0 * 9.0 + 3.0,
            header_bottom + 12.0,
        )
    };
    let sw_r = radius_px.min(sw_w * 0.35);
    push_text(
        texts,
        "低",
        rx,
        leg_y,
        18.0,
        14.0,
        TextRole::BodyMedium,
        11.0,
        palette.muted,
    );
    for ti in 0..hm.len() {
        let sx = rx + sw_x0 + ti as f32 * sw_step;
        fill_cached_rrect_exact(
            pm,
            sx * scale,
            (leg_y + 2.0) * scale,
            sw_w,
            sw_w,
            sw_r,
            hm_colors_full[ti],
            hm_solids_full[ti],
        );
    }
    push_text(
        texts,
        "高",
        rx + hi_dx,
        leg_y,
        18.0,
        14.0,
        TextRole::BodyMedium,
        11.0,
        palette.muted,
    );

    // 4-metric summary (`活跃天数 / 最长连续 / 单日峰值 / 日均 Token`).
    let stats = compute_heatmap_stats(&dash.heatmap);
    let m_items = [
        ("活跃天数", format!("{} 天", stats.active_days)),
        ("最长连续", format!("{} 天", stats.longest_streak)),
        ("单日峰值", format_tokens_compact(stats.peak_tokens)),
        ("日均 Token", format_tokens_compact(stats.avg_daily_tokens)),
    ];
    let mw = (rw / 2.0).clamp(58.0, 148.0);
    for (mi, (lbl, val)) in m_items.iter().enumerate() {
        let mx = rx + (mi % 2) as f32 * mw;
        let my = header_bottom + 36.0 + (mi / 2) as f32 * 30.0;
        push_text(
            texts,
            *lbl,
            mx,
            my,
            mw - 6.0,
            13.0,
            TextRole::BodyMedium,
            10.0,
            palette.muted,
        );
        push_text(
            texts,
            fit_dp(val, mw - 6.0, 12.0),
            mx,
            my + 13.0,
            mw - 6.0,
            15.0,
            TextRole::NumericBold,
            12.0,
            palette.text,
        );
    }

    let start_lbl = dash
        .earliest_day
        .map(|(y0, m0, d0)| format!("数据起始 {:04}-{:02}-{:02}", y0, m0, d0))
        .unwrap_or_else(|| "数据起始 待采集".to_string());
    push_text(
        texts,
        start_lbl,
        rx,
        header_bottom + 100.0,
        rw,
        15.0,
        TextRole::BodyMedium,
        11.0,
        palette.text_secondary,
    );
    push_text(
        texts,
        if is_dark {
            "颜色越亮表示当日 Token 用量越高"
        } else {
            "颜色越深表示当日 Token 用量越高"
        },
        rx,
        header_bottom + 118.0,
        rw,
        15.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );
    push_text(
        texts,
        fit_dp(HEATMAP_BEFORE_NOTE, rw, 10.0),
        rx,
        header_bottom + 135.0,
        rw,
        15.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );

    header_bottom + card_h + 12.0
}

#[inline]
fn tier_index(tier: HeatmapTier) -> Option<usize> {
    match tier {
        HeatmapTier::BeforeCollection => None,
        HeatmapTier::Zero => Some(0),
        HeatmapTier::Level1 => Some(1),
        HeatmapTier::Level2 => Some(2),
        HeatmapTier::Level3 => Some(3),
        HeatmapTier::Level4 => Some(4),
    }
}

#[allow(clippy::too_many_arguments)]
fn draw_heatmap_cell(
    pm: &mut PixmapMut<'_>,
    hits: &mut Vec<HitRegion>,
    cell: &HeatmapDayCell,
    idx: usize,
    hover_idx: Option<usize>,
    rect: [f32; 4],
    hm_colors_full: &[tiny_skia::Color; 5],
    hm_solids_full: &[TinySolid; 5],
    hm_colors_dim: &[tiny_skia::Color; 5],
    hm_solids_dim: &[TinySolid; 5],
    muted_rest_solid: TinySolid,
    muted_hover_solid: TinySolid,
    dashed_geom: DashedCellGeom,
    cell_px: f32,
    radius_px: f32,
    scale: f32,
    palette: &SemanticPalette,
    currency_symbol: &str,
    currency_usd: bool,
    usd_to_cny_rate: Option<rust_decimal::Decimal>,
) {
    let (y0, m0, d0) = cell.ymd;
    let date_lbl = format_ymd(y0, m0, d0);
    let is_hovered = hover_idx == Some(idx);
    let dimmed = matches!(hover_idx, Some(hi) if hi != idx);
    let tooltip = if let Some(ti) = tier_index(cell.tier) {
        let (color, solid) = if dimmed {
            (hm_colors_dim[ti], hm_solids_dim[ti])
        } else {
            (hm_colors_full[ti], hm_solids_full[ti])
        };
        fill_cached_rrect_exact(
            pm,
            rect[0] * scale,
            rect[1] * scale,
            cell_px,
            cell_px,
            radius_px,
            color,
            solid,
        );
        let cost_v = if cell.cost_f64.is_finite() {
            cell.cost_f64
        } else {
            0.0
        };
        let cost_lbl = crate::main_window::tab_tokens::chart_axis::format_display_cost_with_rate(
            rust_decimal::Decimal::from_f64_retain(cost_v).unwrap_or_default(),
            currency_symbol,
            currency_usd,
            false,
            usd_to_cny_rate,
        );
        vec![
            date_lbl,
            format!(
                "Token {} · 花费 {cost_lbl}",
                format_tokens_compact(cell.total_tokens)
            ),
            format_requests(cell.requests),
        ]
    } else {
        draw_dashed_empty_cell_fast(
            pm,
            rect[0],
            rect[1],
            scale,
            dashed_geom,
            if is_hovered {
                muted_hover_solid
            } else {
                muted_rest_solid
            },
        );
        vec![date_lbl, "采集开始前暂无记录".to_string()]
    };
    if is_hovered {
        stroke_rounded_rect(
            pm,
            rect[0] * scale,
            rect[1] * scale,
            cell_px,
            cell_px,
            radius_px,
            1.5,
            hex_color(palette.accent, 255),
        );
    }
    hits.push(HitRegion {
        x: rect[0],
        y: rect[1],
        w: rect[2],
        h: rect[3],
        action: HitAction::None,
        tooltip: Some(tooltip),
    });
}
