#![forbid(unsafe_code)]

//! Overview multi-row quota ring grid and narrow-window `SegmentedBar -> FluentSelect` rule.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{headroom_level, SemanticPalette};

use crate::main_window::controls::{estimate_text_width_dp, fit_dp, push_text, TextBufItem};
use crate::render::canvas::hex_color;
use crate::state::WindowQuotaView;
use crate::surfaces::card_chrome::normalize_reset_label;
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
fn draw_overview_quota_ring(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    diameter: f32,
    stroke_w: f32,
    rem: f64,
    threshold_pct: f64,
    lvl: tpm_core::presentation::HeadroomLevel,
    palette: &SemanticPalette,
) {
    let r = ((diameter - stroke_w) * 0.5).max(4.0);
    let trough_hex = if rem <= 0.0 {
        palette.depleted_trough
    } else {
        palette.trough
    };
    if let Some(bg) = tiny_skia::PathBuilder::from_circle(cx, cy, r) {
        let mut paint = tiny_skia::Paint {
            anti_alias: true,
            ..tiny_skia::Paint::default()
        };
        paint.set_color(hex_color(trough_hex, 255));
        let stroke = tiny_skia::Stroke {
            width: stroke_w,
            ..tiny_skia::Stroke::default()
        };
        pm.stroke_path(&bg, &paint, &stroke, tiny_skia::Transform::identity(), None);
    }
    let pct = rem.clamp(0.0, 100.0) as f32;
    if pct > 0.2 {
        let (s_hex, e_hex) = tpm_core::presentation::palette::headroom_palette(palette, lvl);
        let s_rgb = tpm_core::presentation::parse_hex_rgb(s_hex).unwrap_or((0, 122, 255));
        let e_rgb = tpm_core::presentation::parse_hex_rgb(e_hex).unwrap_or((64, 156, 255));
        crate::render::gradients::draw_chord_ring_grad(
            pm,
            [cx, cy, r, -90.0, pct * 3.6, stroke_w],
            [s_rgb, e_rgb],
        );
    }
    if threshold_pct > 0.0 && threshold_pct < 100.0 {
        let angle = (-90.0 + threshold_pct as f32 * 3.6) * std::f32::consts::PI / 180.0;
        let (sy, sx) = angle.sin_cos();
        let (inner, outer) = (r - stroke_w * 0.52, r + stroke_w * 0.52);
        let mut pb = tiny_skia::PathBuilder::new();
        pb.move_to(cx + inner * sx, cy + inner * sy);
        pb.line_to(cx + outer * sx, cy + outer * sy);
        if let Some(tick) = pb.finish() {
            let mut paint = tiny_skia::Paint {
                anti_alias: true,
                ..tiny_skia::Paint::default()
            };
            paint.set_color(hex_color(
                tpm_core::presentation::palette::headroom_threshold_color(
                    palette,
                    rem,
                    threshold_pct,
                ),
                255,
            ));
            let stroke = tiny_skia::Stroke {
                width: 1.3,
                line_cap: tiny_skia::LineCap::Round,
                ..tiny_skia::Stroke::default()
            };
            pm.stroke_path(
                &tick,
                &paint,
                &stroke,
                tiny_skia::Transform::identity(),
                None,
            );
        }
    }
}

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

pub(crate) fn ring_pct_font_dp(diameter: f32) -> f32 {
    (diameter * 0.22).round().clamp(12.0, 14.0)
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
    let pct_font = ring_pct_font_dp(m.diameter);
    let pct_line_h = pct_font + 4.0;
    for (wi, w) in windows.iter().enumerate() {
        let col = wi % m.cols;
        let row = wi / m.cols;
        let rem = (100.0 - w.used_percent).clamp(0.0, 100.0);
        let lvl = headroom_level(w.used_percent, &w.tone, &w.risk, w.threshold_percent);
        let cx = origin_x + 14.0 + m.col_w * (col as f32 + 0.5);
        let cy = grid_top_y + row as f32 * m.row_h + m.diameter * 0.5 + 4.0;
        draw_overview_quota_ring(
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
        let lbl = fit_dp(&raw_lbl, (m.col_w - 8.0).max(24.0), 11.0);
        let lw = estimate_text_width_dp(&lbl, 11.0).min((m.col_w - 8.0).max(24.0));
        push_text(
            texts,
            lbl,
            cx - lw * 0.5,
            cy + m.diameter * 0.5 + 6.0,
            (m.col_w - 8.0).max(24.0),
            16.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
    }
}

#[cfg(test)]
#[path = "overview_rings_tests.rs"]
mod tests;
