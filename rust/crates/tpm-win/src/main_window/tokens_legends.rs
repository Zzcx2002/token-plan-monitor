#![forbid(unsafe_code)]

//! Token Stats legend, 4-segment bar, and cache-hit ring helpers
//! extracted to keep `tokens_charts.rs <= 600 LOC`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{estimate_text_width_dp, push_text, TextBufItem};
use crate::render::canvas::{arc_path, fill_circle, fill_rounded_rect, hex_color};
use crate::state_m3::TokenDims;
use crate::win32_sys::dwrite::TextRole;

pub(super) const DIM_LABELS: [&str; 5] = ["输入", "缓存读", "缓存写", "输出", "推理"];

/// Draw a compact horizontal legend row for the 5 token dimensions.
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_dim_legend(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    max_w: f32,
    scale: f32,
    colors: &[&str; 5],
    palette: &SemanticPalette,
) {
    let mut cx = x;
    let mut cy = y;
    for (i, label) in DIM_LABELS.iter().enumerate() {
        let lw = estimate_text_width_dp(label, 9.5) + 16.0;
        if cx > x && cx + lw > x + max_w {
            cx = x;
            cy += 13.0;
        }
        fill_circle(
            pm,
            (cx + 3.0) * scale,
            (cy + 6.0) * scale,
            2.5 * scale,
            hex_color(colors[i], 255),
        );
        push_text(
            texts,
            *label,
            cx + 8.0,
            cy + 0.5,
            lw - 8.0,
            12.0,
            TextRole::Body,
            9.5,
            palette.muted,
        );
        cx += lw + 4.0;
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_four_segment_bar(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    dims: TokenDims,
    scale: f32,
    colors: &[&str; 5],
    palette: &SemanticPalette,
) {
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        (h * 0.5) * scale,
        hex_color(palette.trough, 255),
    );
    let total = dims.total().max(1) as f32;
    let vals = [
        dims.input,
        dims.cache_read,
        dims.cache_write,
        dims.pure_output,
        dims.reasoning,
    ];
    let mut sx = x;
    for (i, v) in vals.into_iter().enumerate() {
        if v == 0 {
            continue;
        }
        let sw = (v as f32 / total * w).max(1.5).min((x + w - sx).max(0.0));
        fill_rounded_rect(
            pm,
            sx * scale,
            y * scale,
            sw * scale,
            h * scale,
            2.0 * scale,
            hex_color(colors[i], 255),
        );
        sx += sw;
    }
}

pub(super) fn draw_cache_hit_ring(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    dia: f32,
    stroke_w: f32,
    pct: f64,
    palette: &SemanticPalette,
) {
    let r = (dia - stroke_w) * 0.5;
    let mut paint = tiny_skia::Paint {
        anti_alias: true,
        ..tiny_skia::Paint::default()
    };
    let stroke = tiny_skia::Stroke {
        width: stroke_w,
        line_cap: tiny_skia::LineCap::Round,
        ..tiny_skia::Stroke::default()
    };
    if let Some(bg) = arc_path(cx, cy, r, 0.0, 359.8) {
        paint.set_color(hex_color(palette.trough, 255));
        pm.stroke_path(&bg, &paint, &stroke, tiny_skia::Transform::identity(), None);
    }
    let sweep = (pct.clamp(0.0, 100.0) * 3.598) as f32;
    if sweep > 1.0 {
        if let Some(fg) = arc_path(cx, cy, r, -90.0, sweep) {
            paint.set_color(hex_color(palette.metered_cache, 255));
            pm.stroke_path(&fg, &paint, &stroke, tiny_skia::Transform::identity(), None);
        }
    }
}

/// Compute clamped segment widths so summed widths NEVER exceed `bar_w`
/// even under skewed ratios or single-model filters.
pub fn compute_share_bar_widths(totals: &[u64], bar_w: f32) -> Vec<f32> {
    if totals.is_empty() || bar_w <= 0.0 {
        return Vec::new();
    }
    let sum: u64 = totals.iter().copied().sum();
    if sum == 0 {
        return vec![0.0; totals.len()];
    }
    let mut out = Vec::with_capacity(totals.len());
    let mut used = 0.0_f32;
    for &t in totals {
        let frac = (t as f32 / sum as f32).clamp(0.0, 1.0);
        let remain = (bar_w - used).max(0.0);
        let w = (frac * bar_w).clamp(0.0, remain);
        out.push(w);
        used += w;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn share_bar_widths_never_exceed_bar_w() {
        let bar_w = 300.0_f32;
        let single = compute_share_bar_widths(&[500], bar_w);
        assert_eq!(single.len(), 1);
        assert!((single[0] - bar_w).abs() < 0.01);

        let skewed = compute_share_bar_widths(&[1_000_000, 1, 1, 1, 1, 1], bar_w);
        let sum: f32 = skewed.iter().sum();
        assert!(sum <= bar_w + 0.001, "sum {sum} exceeded bar_w {bar_w}");

        let empty = compute_share_bar_widths(&[], bar_w);
        assert!(empty.is_empty());

        let zeros = compute_share_bar_widths(&[0, 0], bar_w);
        assert_eq!(zeros, vec![0.0, 0.0]);
    }
}
