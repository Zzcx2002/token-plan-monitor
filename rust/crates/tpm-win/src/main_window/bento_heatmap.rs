#![forbid(unsafe_code)]

//! Wave R12A Token Stats bottom 12-week daily activity heatmap (`D-60b`).
//! Default collapsed (`0.00ms` grid work, zero cell loop); expanded `12x7 = 84` cells:
//! - `BeforeCollection` draws subtle dashed/light empty outlines
//! - Hovered cell draws `100%` + `1.5px` focus ring, siblings dimmed to `58%` (`alpha = 148`)
//! - Right side shows 4-metric summary (`活跃天数 / 最长连续 / 单日峰值 / 日均 Token`).

use std::cell::Cell;

use tiny_skia::{Color, Paint, PixmapMut, Rect, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::controls::{
    draw_action_button, fit_dp, format_tokens_compact, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::palette_presets::resolve_heatmap_colors;
use crate::state_dashboard::{DashboardViewData, HeatmapDayCell, HeatmapTier};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const HEATMAP_COLS: usize = 12;
pub(crate) const HEATMAP_ROWS: usize = 7;
pub(crate) const HEATMAP_CELL_DP: f32 = 10.0;
pub(crate) const HEATMAP_GAP_DP: f32 = 3.0;
pub(crate) const HEATMAP_RADIUS_DP: f32 = 2.5;
pub(crate) const HEATMAP_BEFORE_NOTE: &str = "早于数据起始日的格子留空显示";

/// Place heatmap hover tooltip cleanly above the card header, aligned left of right-side legend/summary.
#[inline]
pub(crate) fn heatmap_tooltip_anchor_above(gx: f32, header_bottom: f32) -> (f32, f32) {
    ((gx - 12.0).max(8.0), header_bottom + 8.0)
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

pub(crate) fn tier_color_hex(tier: HeatmapTier, hm: &[&'static str; 5]) -> Option<&'static str> {
    match tier {
        HeatmapTier::BeforeCollection => None,
        HeatmapTier::Zero => Some(hm[0]),
        HeatmapTier::Level1 => Some(hm[1]),
        HeatmapTier::Level2 => Some(hm[2]),
        HeatmapTier::Level3 => Some(hm[3]),
        HeatmapTier::Level4 => Some(hm[4]),
    }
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
    let card_h = 164.0;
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
            &hm,
            scale,
            palette,
        );
    }

    let grid_w =
        HEATMAP_COLS as f32 * HEATMAP_CELL_DP + (HEATMAP_COLS as f32 - 1.0) * HEATMAP_GAP_DP;
    let rx = gx + grid_w + 24.0;
    let rw = (origin_x + content_w - 16.0 - rx).max(80.0);
    push_text(
        texts,
        "低",
        rx,
        header_bottom + 12.0,
        18.0,
        14.0,
        TextRole::BodyMedium,
        11.0,
        palette.muted,
    );
    for (ti, hex) in hm.iter().enumerate() {
        let sx = rx + 22.0 + ti as f32 * 15.0;
        fill_rounded_rect(
            pm,
            sx * scale,
            (header_bottom + 14.0) * scale,
            HEATMAP_CELL_DP * scale,
            HEATMAP_CELL_DP * scale,
            HEATMAP_RADIUS_DP * scale,
            hex_color(hex, 255),
        );
    }
    push_text(
        texts,
        "高",
        rx + 100.0,
        header_bottom + 12.0,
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

/// Fast non-AA dashed empty cell outline (8 tiny integer-aligned `fill_rect` dashes).
fn draw_dashed_empty_cell(pm: &mut PixmapMut<'_>, rect: [f32; 4], scale: f32, color: Color) {
    let x = (rect[0] * scale).round();
    let y = (rect[1] * scale).round();
    let w = (rect[2] * scale).round().max(4.0);
    let h = (rect[3] * scale).round().max(4.0);
    let t = (1.0 * scale).round().max(1.0);
    let dash = (w * 0.34).round().max(2.0);
    let mut paint = Paint {
        anti_alias: false,
        ..Paint::default()
    };
    paint.set_color(color);
    let segs = [
        (x, y, dash, t),
        (x + w - dash, y, dash, t),
        (x, y + h - t, dash, t),
        (x + w - dash, y + h - t, dash, t),
        (x, y, t, dash),
        (x, y + h - dash, t, dash),
        (x + w - t, y, t, dash),
        (x + w - t, y + h - dash, t, dash),
    ];
    for (sx, sy, sw, sh) in segs {
        if let Some(r) = Rect::from_xywh(sx, sy, sw, sh) {
            pm.fill_rect(r, &paint, Transform::identity(), None);
        }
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
    hm: &[&'static str; 5],
    scale: f32,
    palette: &SemanticPalette,
) {
    let (y0, m0, d0) = cell.ymd;
    let date_lbl = if y0 > 0 {
        format!("{:04}-{:02}-{:02}", y0, m0, d0)
    } else {
        "日期待定".to_string()
    };
    let is_hovered = hover_idx == Some(idx);
    let dim_alpha: u8 = match hover_idx {
        Some(hi) if hi != idx => 148,
        _ => 255,
    };
    let tooltip = if let Some(hex) = tier_color_hex(cell.tier, hm) {
        fill_rounded_rect(
            pm,
            rect[0] * scale,
            rect[1] * scale,
            rect[2] * scale,
            rect[3] * scale,
            HEATMAP_RADIUS_DP * scale,
            hex_color(hex, dim_alpha),
        );
        let cost_v = if cell.cost_f64.is_finite() {
            cell.cost_f64
        } else {
            0.0
        };
        vec![
            date_lbl,
            format!(
                "Token {} · 花费 ¥{:.2}",
                format_tokens_compact(cell.total_tokens),
                cost_v
            ),
            format!("请求数 {} 次", cell.requests),
        ]
    } else {
        // Fast non-AA dashed outline for `BeforeCollection` cells.
        draw_dashed_empty_cell(
            pm,
            rect,
            scale,
            hex_color(palette.muted, if is_hovered { 255 } else { 140 }),
        );
        vec![date_lbl, "采集开始前暂无记录".to_string()]
    };
    if is_hovered {
        stroke_rounded_rect(
            pm,
            rect[0] * scale,
            rect[1] * scale,
            rect[2] * scale,
            rect[3] * scale,
            HEATMAP_RADIUS_DP * scale,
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
