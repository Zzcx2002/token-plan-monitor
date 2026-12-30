#![forbid(unsafe_code)]

//! Wave R11 Token Stats bottom 12-week daily activity heatmap (`D-55a`).
//! Default collapsed (`0.00ms` grid work, zero cell loop); expanded `12x7 = 84` cells
//! with 5-tier `hm[0..4]` palette colors and Pass-2 `overlay.rs` tooltip hit regions.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::controls::{
    draw_action_button, fit_dp, format_tokens_compact, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{fill_rounded_rect, hex_color};
use crate::render::palette_presets::resolve_heatmap_colors;
use crate::state_dashboard::{DashboardViewData, HeatmapDayCell, HeatmapTier};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const HEATMAP_COLS: usize = 12;
pub(crate) const HEATMAP_ROWS: usize = 7;
pub(crate) const HEATMAP_CELL_DP: f32 = 10.0;
pub(crate) const HEATMAP_GAP_DP: f32 = 3.0;
pub(crate) const HEATMAP_RADIUS_DP: f32 = 2.5;
pub(crate) const HEATMAP_BEFORE_NOTE: &str = "早于数据起始日的格子留空显示";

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
        18.0,
        TextRole::BodyBold,
        12.0,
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
    for (idx, cell) in dash.heatmap.iter().take(total_cells).enumerate() {
        let col = idx / HEATMAP_ROWS;
        let row = idx % HEATMAP_ROWS;
        draw_heatmap_cell(
            pm,
            hits,
            cell,
            idx,
            heatmap_cell_rect(col, row, gx, gy),
            &hm,
            scale,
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
        header_bottom + 14.0,
        18.0,
        14.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );
    for (ti, hex) in hm.iter().enumerate() {
        let sx = rx + 22.0 + ti as f32 * 15.0;
        fill_rounded_rect(
            pm,
            sx * scale,
            (header_bottom + 16.0) * scale,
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
        header_bottom + 14.0,
        18.0,
        14.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );
    let start_lbl = dash
        .earliest_day
        .map(|(y0, m0, d0)| format!("数据起始 {:04}-{:02}-{:02}", y0, m0, d0))
        .unwrap_or_else(|| "数据起始 待采集".to_string());
    push_text(
        texts,
        start_lbl,
        rx,
        header_bottom + 40.0,
        rw,
        16.0,
        TextRole::Body,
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
        header_bottom + 62.0,
        rw,
        16.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );
    push_text(
        texts,
        fit_dp(HEATMAP_BEFORE_NOTE, rw, 10.0),
        rx,
        header_bottom + 82.0,
        rw,
        16.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );

    header_bottom + card_h + 12.0
}

fn draw_heatmap_cell(
    pm: &mut PixmapMut<'_>,
    hits: &mut Vec<HitRegion>,
    cell: &HeatmapDayCell,
    _idx: usize,
    rect: [f32; 4],
    hm: &[&'static str; 5],
    scale: f32,
) {
    let (y0, m0, d0) = cell.ymd;
    let date_lbl = if y0 > 0 {
        format!("{:04}-{:02}-{:02}", y0, m0, d0)
    } else {
        "日期待定".to_string()
    };
    let tooltip = if let Some(hex) = tier_color_hex(cell.tier, hm) {
        fill_rounded_rect(
            pm,
            rect[0] * scale,
            rect[1] * scale,
            rect[2] * scale,
            rect[3] * scale,
            HEATMAP_RADIUS_DP * scale,
            hex_color(hex, 255),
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
        ]
    } else {
        vec![date_lbl, "采集开始前暂无记录".to_string()]
    };
    hits.push(HitRegion {
        x: rect[0],
        y: rect[1],
        w: rect[2],
        h: rect[3],
        action: HitAction::None,
        tooltip: Some(tooltip),
    });
}
