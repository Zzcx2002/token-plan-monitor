#![forbid(unsafe_code)]

//! Pure layout, geometry, chrome metrics, and magnetic island snap physics.
//! Mirrors `core/appearance.py`, `core/island_snap.py`, and `ui_tk/window_chrome.py`.

pub const OUTER_PADDING: i32 = 16;
pub const SECTION_GAP: i32 = 10;
pub const CARD_BAR_HEIGHT: i32 = 6;
pub const DETAIL_BAR_HEIGHT: i32 = 7;
pub const POPUP_BAR_HEIGHT: i32 = 5;

pub const CARD_DEFAULT_WIDTH: i32 = 384;
pub const CARD_DEFAULT_HEIGHT: i32 = 133;
pub const CARD_MIN_WIDTH: i32 = 320;
pub const CARD_MIN_HEIGHT: i32 = 133;

pub const RING_CARD_MIN_HEIGHT: i32 = 168;
pub const CARD_RING_SIZE: i32 = 66;
pub const CARD_RING_STROKE: i32 = 4;
pub const RING_CARD_MARGIN: i32 = 16;
pub const RING_CARD_FOOTER_INSET: i32 = 8;
pub const RING_ACTION_HEIGHT: i32 = 32;
pub const RING_DETAIL_MAX_HEIGHT: i32 = 420;
pub const RING_DETAIL_DYNAMIC_CAP: i32 = 780;

pub const ISLAND_COLLAPSED_HEIGHT_DP: i32 = 32;
pub const ISLAND_COLLAPSED_MIN_WIDTH_DP: i32 = 168;
pub const ISLAND_COLLAPSED_MAX_WIDTH_DP: i32 = 328;
pub const ISLAND_COLLAPSED_TOKEN_MAX_WIDTH_DP: i32 = 372;
pub const ISLAND_EXPANDED_MIN_WIDTH_DP: i32 = 360;
pub const ISLAND_EXPANDED_MAX_WIDTH_DP: i32 = 480;
pub const ISLAND_MAX_ROWS_FLOOR: usize = 6;
pub const ISLAND_MAX_ROWS_CAP: usize = 14;

pub const ISLAND_TOP_MARGIN_DP: i32 = 10;
pub const SNAP_ENTER_DX_DP: f64 = 56.0;
pub const SNAP_ENTER_DY_DP: f64 = 44.0;
pub const SNAP_EXIT_DX_DP: f64 = 76.0;
pub const SNAP_EXIT_DY_DP: f64 = 62.0;
pub const SNAP_PULL_FACTOR: f64 = 0.20;

pub const CHROME_EDGE_LIP_PX: i32 = 2;
pub const THEME_BUTTON_WIDTH_DP: i32 = 28;
pub const THEME_BUTTON_HEIGHT_DP: i32 = 26;
pub const THEME_BUTTON_RADIUS_DP: i32 = 4;

/// Adaptive titlebar caption control dimensions (Track 2 spec).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ChromeControlMetrics {
    pub width_dp: i32,
    pub height_dp: i32,
    pub edge_lip_px: i32,
    pub theme_width_dp: i32,
    pub theme_height_dp: i32,
    pub theme_radius_dp: i32,
}

/// Regular `46×32dp`; compact `38×30dp` when window logical width `< 420dp`.
pub const fn chrome_button_size(window_width_dp: f64) -> ChromeControlMetrics {
    let (width_dp, height_dp) = if window_width_dp < 420.0 {
        (38, 30)
    } else {
        (46, 32)
    };
    ChromeControlMetrics {
        width_dp,
        height_dp,
        edge_lip_px: CHROME_EDGE_LIP_PX,
        theme_width_dp: THEME_BUTTON_WIDTH_DP,
        theme_height_dp: THEME_BUTTON_HEIGHT_DP,
        theme_radius_dp: THEME_BUTTON_RADIUS_DP,
    }
}

/// 8-way resize hit-test margins scaled by monitor DPI.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ResizeHitMetrics {
    pub edge_px: i32,
    pub corner_px: i32,
}

pub fn resize_hit_metrics(scale: f64) -> ResizeHitMetrics {
    let s = scale.max(0.75);
    ResizeHitMetrics {
        edge_px: (7.0 * s).round().max(6.0) as i32,
        corner_px: (18.0 * s).round().max(16.0) as i32,
    }
}

/// Adaptive ring-mode main window height ceiling `min(780, work_h - 120)` in pixels.
pub fn dynamic_ring_detail_max_height(work_h: f64, scale: f64) -> i32 {
    let s = scale.max(0.5);
    let work_dp = work_h / s;
    let cap_dp =
        (RING_DETAIL_DYNAMIC_CAP as f64).min((RING_DETAIL_MAX_HEIGHT as f64).max(work_dp - 120.0));
    (cap_dp * s).round() as i32
}

/// Responsive HUD ring layout geometry shared across Windows and macOS.
#[derive(Debug, Clone, PartialEq)]
pub struct AdaptiveRingCardLayout {
    pub slot_top: f64,
    pub slot_height: f64,
    pub column_width: f64,
    pub centers: Vec<f64>,
    pub diameter: f64,
    pub stroke: f64,
    pub label_height: f64,
    pub gap_top_label: f64,
    pub risk_height: f64,
    pub footer_center: f64,
}

pub fn adaptive_ring_card_layout(
    width: f64,
    height: f64,
    count: usize,
    has_footer: bool,
    show_agents: bool,
    has_any_risk: bool,
) -> AdaptiveRingCardLayout {
    let margin = RING_CARD_MARGIN as f64;
    let gutter = 8.0;
    let slot_top = 34.0_f64;
    let agent_reserve = if show_agents { 26.0 } else { 0.0 };
    let bottom_pad = (if has_footer { 44.0 } else { 12.0 }) + agent_reserve;
    let slot_bottom = (slot_top + 90.0).max(height - bottom_pad);
    let slot_height = slot_bottom - slot_top;

    let n = count.max(1);
    let (column_width, start_x) = if n == 1 {
        let cw = 220.0_f64.min((width - 2.0 * margin).max(80.0));
        (cw, (width - cw) / 2.0)
    } else {
        let cw = ((width - 2.0 * margin - (n - 1) as f64 * gutter) / n as f64).max(72.0);
        (cw, margin)
    };
    let centers = (0..count)
        .map(|idx| start_x + column_width / 2.0 + idx as f64 * (column_width + gutter))
        .collect();

    let label_height = 15.0;
    let gap_top_label = 5.0;
    let risk_height = if has_any_risk { 16.0 } else { 0.0 };
    let max_d_h = slot_height - 14.0 - label_height - gap_top_label - risk_height;
    let max_d_w = column_width - 16.0;
    let diameter = max_d_h.min(max_d_w).round().clamp(52.0, 74.0);
    let stroke = (diameter * 0.088).round().max(4.0);
    let footer_center = height - RING_CARD_FOOTER_INSET as f64 - RING_ACTION_HEIGHT as f64 / 2.0;

    AdaptiveRingCardLayout {
        slot_top,
        slot_height,
        column_width,
        centers,
        diameter,
        stroke,
        label_height,
        gap_top_label,
        risk_height,
        footer_center,
    }
}

/// Minimum desktop card height for stacked multi-plan or multi-metered rows.
#[allow(clippy::too_many_arguments)]
pub fn stacked_card_min_height(
    item_count: usize,
    max_visible: usize,
    row_height: i32,
    row_gap: i32,
    header_height: i32,
    footer_height: i32,
    extra_caption_height: i32,
    min_height: i32,
) -> i32 {
    let visible = item_count.clamp(1, max_visible.max(1));
    let overflow_h = if item_count > max_visible {
        extra_caption_height
    } else {
        0
    };
    let rows_h = visible as i32 * row_height + (visible as i32 - 1).max(0) * row_gap + overflow_h;
    (header_height + rows_h + footer_height + 8).max(min_height)
}

/// Agent Island dynamic visible row budget `clamp(6, 14, floor((work_h_dp - 320) / 50))`.
pub fn island_max_rows(work_h_dp: f64) -> usize {
    let raw = ((work_h_dp - 320.0) / 50.0).floor() as isize;
    raw.clamp(ISLAND_MAX_ROWS_FLOOR as isize, ISLAND_MAX_ROWS_CAP as isize) as usize
}

/// Result of evaluating magnetic top-center snap for a dragged island position.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SnapEvaluation {
    pub engaged: bool,
    pub display_x: i32,
    pub display_y: i32,
    pub dock_x: i32,
    pub dock_y: i32,
    pub dock_cx: f64,
    pub compact_dock_x: i32,
    pub is_primary: bool,
    pub strength: f64,
}

/// Clamp top-left window coordinates `(x, y)` into `work_area = (left, top, right, bottom)`.
pub fn clamp_island_position(
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    work_area: (i32, i32, i32, i32),
) -> (i32, i32) {
    let (left, top, right, bottom) = work_area;
    let cx = x.clamp(left, left.max(right - w));
    let cy = y.clamp(top, top.max(bottom - h));
    (cx, cy)
}

/// Evaluate top-center magnetic snap with hysteresis and rubber-band damping.
#[allow(clippy::too_many_arguments)]
pub fn evaluate_top_center_snap(
    raw_x: i32,
    raw_y: i32,
    w: i32,
    h: i32,
    compact_w: i32,
    work_area: (i32, i32, i32, i32),
    scale: f64,
    was_engaged: bool,
    is_primary: bool,
) -> SnapEvaluation {
    let (left, top, right, bottom) = work_area;
    let s = scale.max(0.5);
    let dock_cx = (left + right) as f64 / 2.0;
    let (dock_x, dock_y) = clamp_island_position(
        (dock_cx - w as f64 / 2.0).round() as i32,
        top + (ISLAND_TOP_MARGIN_DP as f64 * s).round() as i32,
        w,
        h,
        work_area,
    );
    let (compact_dock_x, _) = clamp_island_position(
        (dock_cx - compact_w as f64 / 2.0).round() as i32,
        dock_y,
        compact_w,
        h,
        work_area,
    );

    let raw_cx = raw_x as f64 + w as f64 / 2.0;
    let dx = (raw_cx - dock_cx).abs();
    let (max_dx, dy_limit_down, dy_limit_up) = if was_engaged {
        (SNAP_EXIT_DX_DP * s, SNAP_EXIT_DY_DP * s, 64.0 * s)
    } else {
        (SNAP_ENTER_DX_DP * s, SNAP_ENTER_DY_DP * s, 48.0 * s)
    };
    let min_y = top as f64 - dy_limit_up;
    let max_y = dock_y as f64 + dy_limit_down;
    let engaged = dx <= max_dx && (raw_y as f64) >= min_y && (raw_y as f64) <= max_y;

    let (display_x, display_y, strength) = if engaged {
        let pulled_x = (dock_x as f64 + (raw_x - dock_x) as f64 * SNAP_PULL_FACTOR).round() as i32;
        let pulled_y = (dock_y as f64 + (raw_y - dock_y) as f64 * SNAP_PULL_FACTOR).round() as i32;
        let cx = pulled_x.clamp(left, left.max(right - w));
        let cy = pulled_y.clamp(top, top.max(bottom - h));
        let nx = dx / max_dx.max(1.0);
        let ny = if raw_y >= dock_y {
            (raw_y - dock_y) as f64 / dy_limit_down.max(1.0)
        } else {
            (dock_y - raw_y) as f64 / dy_limit_up.max(1.0)
        };
        let dist = (nx * nx + ny * ny).sqrt().min(1.0);
        (cx, cy, (1.0 - 0.65 * dist).clamp(0.35, 1.0))
    } else {
        (raw_x, raw_y, 0.0)
    };

    SnapEvaluation {
        engaged,
        display_x,
        display_y,
        dock_x,
        dock_y,
        dock_cx,
        compact_dock_x,
        is_primary,
        strength,
    }
}

/// Compute clamped island top-left position from anchor, saved position, or top-center default.
#[allow(clippy::too_many_arguments)]
pub fn resolve_island_position(
    pos: (Option<i32>, Option<i32>),
    anchor_cx: Option<f64>,
    anchor_top: Option<i32>,
    use_anchor: bool,
    w: i32,
    h: i32,
    work_area: (i32, i32, i32, i32),
    scale: f64,
) -> (i32, i32) {
    let (left, top, right, _) = work_area;
    let s = scale.max(0.5);
    let (px, py) = if use_anchor {
        if let (Some(cx), Some(at)) = (anchor_cx, anchor_top) {
            ((cx - w as f64 / 2.0).round() as i32, at)
        } else if let (Some(x), Some(y)) = pos {
            (x, y)
        } else {
            (
                ((left + right - w) as f64 / 2.0).round() as i32,
                top + (ISLAND_TOP_MARGIN_DP as f64 * s).round() as i32,
            )
        }
    } else if let (Some(x), Some(y)) = pos {
        (x, y)
    } else {
        (
            ((left + right - w) as f64 / 2.0).round() as i32,
            top + (ISLAND_TOP_MARGIN_DP as f64 * s).round() as i32,
        )
    };
    clamp_island_position(px, py, w, h, work_area)
}

/// Clamp an unsnapped drop position and derive its compact-equivalent x and optional center anchor.
#[allow(clippy::too_many_arguments)]
pub fn resolve_dropped_position(
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    compact_w: i32,
    compact_h: i32,
    work_area: (i32, i32, i32, i32),
    centered_anchor: bool,
) -> (i32, i32, i32, Option<f64>, Option<i32>) {
    let (clamped_x, clamped_y) = clamp_island_position(x, y, w, h, work_area);
    let (raw_compact_x, anchor_cx, anchor_top) = if centered_anchor {
        (
            (clamped_x as f64 + (w - compact_w) as f64 / 2.0).round() as i32,
            Some(clamped_x as f64 + w as f64 / 2.0),
            Some(clamped_y),
        )
    } else {
        (clamped_x, None, None)
    };
    let (compact_x, _) =
        clamp_island_position(raw_compact_x, clamped_y, compact_w, compact_h, work_area);
    (clamped_x, clamped_y, compact_x, anchor_cx, anchor_top)
}
