#![forbid(unsafe_code)]

//! Overview multi-row quota ring grid and narrow-window `SegmentedBar -> FluentSelect` rule.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{headroom_level, SemanticPalette};

use crate::main_window::controls::{estimate_text_width_dp, fit_dp, push_text, TextBufItem};
use crate::render::canvas::draw_quota_ring;
use crate::state::WindowQuotaView;
use crate::surfaces::card_chrome::normalize_reset_label;
use crate::win32_sys::dwrite::TextRole;

pub(crate) const MIN_SEGMENT_WIDTH_DP: f32 = 88.0;

/// Switch plan switcher from `SegmentedBar` to `FluentSelect` when `accounts > 4`
/// or per-segment width falls below `88.0dp` (including the `"全部"` segment).
pub(crate) fn should_use_plan_select(account_count: usize, content_w: f32) -> bool {
    if account_count > 4 {
        return true;
    }
    let seg_count = (account_count + 1).max(1) as f32;
    let inner_w = (content_w - 6.0).max(1.0);
    (inner_w / seg_count) < MIN_SEGMENT_WIDTH_DP
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct RingGridMetrics {
    pub cols: usize,
    pub rows: usize,
    pub col_w: f32,
    pub diameter: f32,
    pub row_h: f32,
    pub card_h: f32,
}

pub(crate) fn compute_ring_grid(
    content_w: f32,
    win_count: usize,
    banner_h: f32,
) -> RingGridMetrics {
    let n = win_count.max(1);
    let inner_w = (content_w - 28.0).max(80.0);
    let cols = if win_count <= 2 {
        n
    } else if win_count == 4 {
        if inner_w >= 448.0 {
            4
        } else {
            2
        }
    } else {
        (inner_w / 112.0).floor().clamp(1.0, 3.0) as usize
    };
    let col_w = inner_w / cols as f32;
    let diameter = (col_w * 0.48).clamp(52.0, 64.0);
    let row_h = diameter + 38.0;
    let rows = n.div_ceil(cols);
    let card_h = 40.0 + banner_h + rows as f32 * row_h + 8.0;
    RingGridMetrics {
        cols,
        rows,
        col_w,
        diameter,
        row_h,
        card_h,
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_ring_grid(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    windows: &[WindowQuotaView],
    origin_x: f32,
    card_y: f32,
    banner_h: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let m = compute_ring_grid(content_w, windows.len(), banner_h);
    let grid_top_y = card_y + 40.0 + banner_h;
    let pct_font = (m.diameter * 0.22).clamp(11.5, 14.5);
    let pct_line_h = pct_font + 4.0;
    for (wi, w) in windows.iter().enumerate() {
        let col = wi % m.cols;
        let row = wi / m.cols;
        let rem = (100.0 - w.used_percent).clamp(0.0, 100.0);
        let lvl = headroom_level(w.used_percent, &w.tone, &w.risk, w.threshold_percent);
        let cx = origin_x + 14.0 + m.col_w * (col as f32 + 0.5);
        let cy = grid_top_y + row as f32 * m.row_h + m.diameter * 0.5 + 4.0;
        draw_quota_ring(
            pm,
            cx * scale,
            cy * scale,
            m.diameter * scale,
            5.0 * scale,
            rem,
            w.threshold_percent,
            lvl,
            palette,
        );
        let pct_str = crate::render::layout_kit::format_pct_rounded(rem);
        let pw = estimate_text_width_dp(&pct_str, pct_font);
        push_text(
            texts,
            pct_str,
            cx - pw * 0.5,
            cy - pct_line_h * 0.5,
            pw + 4.0,
            pct_line_h,
            TextRole::NumericBold,
            pct_font,
            palette.text,
        );
        let clean_r = normalize_reset_label(&w.reset_label);
        let raw_lbl = if clean_r.is_empty() {
            w.label.clone()
        } else {
            crate::render::layout_kit::concat3(&w.label, " · ", clean_r)
        };
        let lbl = fit_dp(&raw_lbl, (m.col_w - 8.0).max(24.0), 10.5);
        let lw = estimate_text_width_dp(&lbl, 10.5).min((m.col_w - 8.0).max(24.0));
        push_text(
            texts,
            lbl,
            cx - lw * 0.5,
            cy + m.diameter * 0.5 + 6.0,
            (m.col_w - 8.0).max(24.0),
            16.0,
            TextRole::Numeric,
            10.5,
            palette.muted,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn narrow_window_segmented_bar_fallback_boundary() {
        let pad = 2.0 * crate::render::layout_kit::Space::CONTENT_PAD_X_DP;
        assert!((crate::render::layout_kit::Space::CONTENT_PAD_X_DP - 16.0).abs() < f32::EPSILON);
        assert!((pad - 32.0).abs() < f32::EPSILON);
        // Exact CONTENT_PAD_X_DP = 16.0 transition boundary:
        // 471dp -> content_w 439dp (< 440dp); 472dp -> content_w 440dp (== 5 * 88dp).
        assert!(((471.0 - pad) - 439.0).abs() < f32::EPSILON);
        assert!(((472.0 - pad) - 440.0).abs() < f32::EPSILON);
        assert!(should_use_plan_select(4, 471.0 - pad)); // 433 / 5 = 86.6 < 88.0
        assert!(should_use_plan_select(4, 472.0 - pad)); // 434 / 5 = 86.8 < 88.0
                                                         // With 6dp inner SegmentedBar padding, 4-account flip occurs at 477dp vs 478dp.
        assert!(should_use_plan_select(4, 477.0 - pad)); // 439 / 5 = 87.8 < 88.0
        assert!(!should_use_plan_select(4, 478.0 - pad)); // 440 / 5 = 88.0 >= 88.0
                                                          // Window widths 479 / 480 / 481dp with 2 * CONTENT_PAD_X_DP = 32dp padding -> content_w 447 / 448 / 449dp.
        assert!(!should_use_plan_select(4, 479.0 - pad)); // 441 / 5 = 88.2 >= 88.0
        assert!(!should_use_plan_select(4, 480.0 - pad)); // 442 / 5 = 88.4 >= 88.0
        assert!(!should_use_plan_select(4, 481.0 - pad)); // 443 / 5 = 88.6 >= 88.0
        assert!(should_use_plan_select(4, 445.0)); // 439 / 5 = 87.8 < 88.0
                                                   // 5+ accounts ALWAYS fall back to FluentSelect across 479 / 480 / 481dp
        for w in [479.0, 480.0, 481.0] {
            assert!(should_use_plan_select(5, w - pad));
            assert!(should_use_plan_select(6, w - pad));
            // 4 rings in narrow windows stay symmetric 2x2 (no 3+1 orphan).
            let g4 = compute_ring_grid(w - pad, 4, 0.0);
            assert_eq!((g4.cols, g4.rows), (2, 2));
        }
        // Wide window lays out 4 rings in symmetric 4x1.
        let g4_wide = compute_ring_grid(520.0, 4, 0.0);
        assert_eq!((g4_wide.cols, g4_wide.rows), (4, 1));
    }

    #[test]
    fn ring_grid_respects_banner_h_and_multi_row_clamping() {
        let two = compute_ring_grid(520.0, 2, 20.0);
        assert_eq!(two.cols, 2);
        assert_eq!(two.rows, 1);
        assert!(two.diameter >= 52.0 && two.diameter <= 64.0);
        assert!((two.row_h - (two.diameter + 38.0)).abs() < 1e-4);

        let five = compute_ring_grid(400.0, 5, 20.0);
        assert_eq!(five.cols, 3); // (400-28)/112 = 3.32 -> 3
        assert_eq!(five.rows, 2);
        let no_banner = compute_ring_grid(400.0, 5, 0.0);
        assert!((five.card_h - no_banner.card_h - 20.0).abs() < 1e-4);
    }
}
