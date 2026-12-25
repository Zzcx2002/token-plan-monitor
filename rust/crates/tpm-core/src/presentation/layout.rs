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
pub const CARD_MIN_HEIGHT: i32 = 124;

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
        let (cx, cy) = clamp_island_position(raw_x, raw_y, w, h, work_area);
        (cx, cy, 0.0)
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

/// Responsive width density tier for the desktop widget card (`D-30`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardDensity {
    Compact,
    Standard,
    Spacious,
}

/// Desktop card layout mode driving dynamic `MinTrack` and overflow math (`D-30`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardLayoutMode {
    Bar { windows: usize },
    Ring { windows: usize, has_risk: bool },
    StackedPlans { count: usize },
    StackedMetered { count: usize },
    MeteredSummary,
    Empty,
}

/// Computed minimum dimensions, width density, and visible row budget for a desktop card.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CardLayoutSpec {
    pub min_w_dp: f64,
    pub min_h_dp: f64,
    pub density: CardDensity,
    pub visible_rows: usize,
    pub overflow_count: usize,
    pub footer_h_dp: f64,
}

const fn card_density_for_width(w_dp: f64) -> CardDensity {
    if w_dp < 348.0 {
        CardDensity::Compact
    } else if w_dp < 440.0 {
        CardDensity::Standard
    } else {
        CardDensity::Spacious
    }
}

fn fit_rows(count: usize, avail_dp: f64, row_dp: f64, gap_dp: f64, cap: usize) -> (usize, usize) {
    let calc = |b: f64| {
        if b < row_dp {
            0
        } else {
            (((b + gap_dp) / (row_dp + gap_dp)).floor() as usize).min(cap)
        }
    };
    if count <= calc(avail_dp) {
        (count, 0)
    } else {
        let vis = calc((avail_dp - 16.0).max(0.0)).min(count.saturating_sub(1));
        (vis, count.saturating_sub(vis))
    }
}

/// Single source of truth for desktop card minimum dimensions (`D-30`).
pub fn card_min_size_dp(mode: CardLayoutMode, has_agents: bool) -> CardLayoutSpec {
    let footer_h_dp = if has_agents { 30.0 } else { 8.0 };
    let res = if has_agents { 34.0 } else { 12.0 };
    let (min_h_dp, visible_rows, overflow_count) = match mode {
        CardLayoutMode::Bar { windows } => (
            if has_agents { 148.0 } else { 124.0 },
            windows.min(2),
            windows.saturating_sub(2),
        ),
        CardLayoutMode::Empty => (if has_agents { 148.0 } else { 124.0 }, 0, 0),
        CardLayoutMode::Ring { windows, .. } => (
            if has_agents { 192.0 } else { 168.0 },
            windows.min(2),
            windows.saturating_sub(2),
        ),
        CardLayoutMode::StackedPlans { count } => {
            let n = count.min(4);
            let ov = if count > 4 { 16.0 } else { 0.0 };
            let raw = 34.0 + (n as f64) * 32.0 + (n.saturating_sub(1) as f64) * 6.0 + ov + res;
            (
                raw.max(if has_agents { 138.0 } else { 124.0 }),
                n,
                count.saturating_sub(n),
            )
        }
        CardLayoutMode::StackedMetered { count } => {
            let m = count.min(4);
            let raw = 62.0 + (m as f64) * 24.0 + if count > 4 { 16.0 } else { 0.0 } + res;
            (raw.max(CARD_MIN_HEIGHT as f64), m, count.saturating_sub(m))
        }
        CardLayoutMode::MeteredSummary => (if has_agents { 138.0 } else { 124.0 }, 0, 0),
    };
    CardLayoutSpec {
        min_w_dp: CARD_MIN_WIDTH as f64,
        min_h_dp,
        density: CardDensity::Compact,
        visible_rows,
        overflow_count,
        footer_h_dp,
    }
}

/// Compute responsive density and overflow-safe visible row budget for `(w_dp, h_dp)`.
pub fn compute_card_layout_spec(
    mode: CardLayoutMode,
    has_agents: bool,
    w_dp: f64,
    h_dp: f64,
) -> CardLayoutSpec {
    let mut spec = card_min_size_dp(mode, has_agents);
    spec.density = card_density_for_width(w_dp);
    let res = if has_agents { 34.0 } else { 12.0 };
    let (vis, ov) = match mode {
        CardLayoutMode::Bar { windows } => (windows.min(2), windows.saturating_sub(2)),
        CardLayoutMode::Ring { windows, .. } => {
            let cap = if w_dp < 360.0 {
                2
            } else if w_dp < 460.0 {
                3
            } else {
                4
            };
            (windows.min(cap), windows.saturating_sub(cap))
        }
        CardLayoutMode::StackedPlans { count } => {
            fit_rows(count, (h_dp - 34.0 - res).max(0.0), 32.0, 6.0, 4)
        }
        CardLayoutMode::StackedMetered { count } => {
            fit_rows(count, (h_dp - 62.0 - res).max(0.0), 24.0, 0.0, 6)
        }
        CardLayoutMode::MeteredSummary | CardLayoutMode::Empty => (0, 0),
    };
    spec.visible_rows = vis;
    spec.overflow_count = ov;
    spec
}

/// Ceil-rounded pixel minimum track size preventing subpixel underflow across DPIs.
pub fn card_min_track_px(min_dp: f64, scale: f64) -> i32 {
    (min_dp * scale).ceil() as i32
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::schema::WidgetPreferences;

    fn check(mode: CardLayoutMode, has_agents: bool, n: usize, exp_h: f64, fh: f64) {
        let ms = card_min_size_dp(mode, has_agents);
        assert_eq!(
            (ms.min_w_dp, ms.min_h_dp, ms.footer_h_dp),
            (320.0, exp_h, fh)
        );
        for s in [1.0, 1.25, 1.5, 2.0] {
            assert!((card_min_track_px(ms.min_w_dp, s) as f64) >= ms.min_w_dp * s - 1e-9);
            assert!((card_min_track_px(ms.min_h_dp, s) as f64) >= ms.min_h_dp * s - 1e-9);
        }
        for w in [320.0, 348.0, 440.0] {
            let t = compute_card_layout_spec(mode, has_agents, w, 124.0);
            if matches!(mode, CardLayoutMode::MeteredSummary | CardLayoutMode::Empty) {
                assert_eq!((t.visible_rows, t.overflow_count), (0, 0));
            } else {
                assert_eq!(t.visible_rows + t.overflow_count, n);
                assert!(n <= t.visible_rows || t.overflow_count > 0);
            }
        }
    }

    #[test]
    fn card_min_sizes_dp_dpi_matrix_and_overflow_invariants() {
        use CardLayoutMode::*;
        let p0 = [124.0, 124.0, 124.0, 154.0, 192.0, 208.0, 208.0];
        let p1 = [138.0, 138.0, 138.0, 176.0, 214.0, 230.0, 230.0];
        let m0 = [124.0, 124.0, 124.0, 146.0, 170.0, 186.0, 186.0];
        let m1 = [124.0, 124.0, 144.0, 168.0, 192.0, 208.0, 208.0];
        for (a, fh, bh, rh, sh, pl, mt) in [
            (false, 8.0, 124.0, 168.0, 124.0, p0, m0),
            (true, 30.0, 148.0, 192.0, 138.0, p1, m1),
        ] {
            for n in 0..=6usize {
                check(Bar { windows: n }, a, n, bh, fh);
                check(
                    Ring {
                        windows: n,
                        has_risk: n % 2 == 1,
                    },
                    a,
                    n,
                    rh,
                    fh,
                );
                check(StackedPlans { count: n }, a, n, pl[n], fh);
                check(StackedMetered { count: n }, a, n, mt[n], fh);
                check(MeteredSummary, a, n, sh, fh);
                check(Empty, a, n, bh, fh);
            }
        }
        assert_eq!(card_density_for_width(347.9), CardDensity::Compact);
        assert_eq!(card_density_for_width(348.0), CardDensity::Standard);
        assert_eq!(card_density_for_width(439.9), CardDensity::Standard);
        assert_eq!(card_density_for_width(440.0), CardDensity::Spacious);
        let po = compute_card_layout_spec(StackedPlans { count: 3 }, false, 320.0, 124.0);
        let mo = compute_card_layout_spec(StackedMetered { count: 3 }, false, 320.0, 124.0);
        assert_eq!(
            (
                po.visible_rows,
                po.overflow_count,
                mo.visible_rows,
                mo.overflow_count
            ),
            (1, 2, 1, 2)
        );
    }

    #[test]
    fn widget_preferences_height_124_round_trips() -> Result<(), serde_json::Error> {
        let j = serde_json::json!({ "width": 320, "height": 124 });
        let p = WidgetPreferences::from_json_tolerant(Some(&j));
        let r = WidgetPreferences::from_json_tolerant(Some(&serde_json::to_value(&p)?));
        assert_eq!((p.width, p.height, r.width, r.height), (320, 124, 320, 124));
        Ok(())
    }

    #[test]
    fn evaluate_top_center_snap_clamps_unsnapped_coordinates_to_work_area() {
        let primary = (0, 0, 2560, 1380);
        let oob = evaluate_top_center_snap(-200, 1600, 320, 40, 320, primary, 1.0, false, true);
        assert!(!oob.engaged);
        assert_eq!((oob.display_x, oob.display_y), (0, 1340));
        let secondary = (2560, -8, 4000, 2492);
        let neg = evaluate_top_center_snap(4500, -100, 400, 44, 400, secondary, 1.25, false, false);
        assert!(!neg.engaged);
        assert_eq!((neg.display_x, neg.display_y), (3600, -8));
    }
}
