#![forbid(unsafe_code)]

//! Wave R12A Token Stats Bento KPI tile renderer:
//! - 4 sparklines bound to `Tone-1 / Tone-2 / Tone-3 / c4` (no longer all `c[0]`)
//! - Skips line rendering when constant zero (`max <= min`)
//! - `T2` KPI value (`22dp` SemiBold) + `T5` captions (`11dp` Medium)
//! - Interactive point scrubbing (`kpi_hover: Option<(u8, f32)>`) with vertical rule & dot.

use tiny_skia::{Color, LineCap, LineJoin, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::bento_tokens::{
    kpi_cols, spark_total_segments, KpiTileData, KPI_CARD_H_DP, KPI_GAP_DP,
};
use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::render::canvas::{fill_circle, hex_color};
use crate::render::icons::stroke_line;
use crate::render::palette_presets::resolve_chart_colors;
use crate::state_dashboard::{MiniSparkline, PaletteId};
use crate::win32_sys::dwrite::TextRole;

/// Returns `true` when the sparkline has non-constant finite variation (`max > min`).
pub(crate) fn sparkline_has_variation(spark: &MiniSparkline) -> bool {
    let n = usize::from(spark.len).min(spark.points.len());
    if n < 2 {
        return false;
    }
    let (mut min_v, mut max_v) = (f32::INFINITY, f32::NEG_INFINITY);
    for &p in spark.points.iter().take(n) {
        let v = if p.is_finite() { p } else { 0.0 };
        min_v = min_v.min(v);
        max_v = max_v.max(v);
    }
    max_v > min_v + 1e-6
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_sparkline(
    pm: &mut PixmapMut<'_>,
    spark: &MiniSparkline,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    color: Color,
) {
    if !sparkline_has_variation(spark) {
        return;
    }
    let n = usize::from(spark.len).min(spark.points.len());
    let mut pb = PathBuilder::new();
    for (i, &p) in spark.points.iter().take(n).enumerate() {
        let norm = if p.is_finite() {
            p.clamp(0.0, 1.0)
        } else {
            0.0
        };
        let px = (x + i as f32 * w / (n - 1) as f32) * scale;
        let py = (y + h - norm * h) * scale;
        if i == 0 {
            pb.move_to(px, py);
        } else {
            pb.line_to(px, py);
        }
    }
    if let Some(path) = pb.finish() {
        let mut paint = Paint::default();
        paint.set_color(color);
        paint.anti_alias = true;
        let stroke = Stroke {
            width: 1.5 * scale,
            line_cap: LineCap::Round,
            line_join: LineJoin::Round,
            ..Stroke::default()
        };
        pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_kpi_grid(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    ts: &TokensTabState,
    tiles: &[KpiTileData; 4],
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
) -> f32 {
    let sparks: [MiniSparkline; 4] = std::array::from_fn(|i| tiles[i].spark);
    debug_assert!(spark_total_segments(&sparks) <= 96);
    let cols = kpi_cols(content_w);
    let rows = 4_usize.div_ceil(cols);
    let card_w = (content_w - (cols as f32 - 1.0) * KPI_GAP_DP) / cols as f32;
    let c = resolve_chart_colors(is_dark, pid);
    let mut rects = [[0.0_f32; 4]; 4];

    for (i, t) in tiles.iter().enumerate() {
        let r = i / cols;
        let cidx = i % cols;
        let cx = origin_x + cidx as f32 * (card_w + KPI_GAP_DP);
        let cy = y + r as f32 * (KPI_CARD_H_DP + KPI_GAP_DP);
        rects[i] = [cx, cy, card_w, KPI_CARD_H_DP];
        let tile_color_hex = c[i % 4];
        let tile_color = hex_color(tile_color_hex, 255);

        draw_bento_card(
            pm,
            cx,
            cy,
            card_w,
            KPI_CARD_H_DP,
            scale,
            is_dark,
            pid,
            false,
            palette,
        );
        push_text(
            texts,
            t.title,
            cx + 12.0,
            cy + 10.0,
            (card_w * 0.66).max(40.0),
            16.0,
            TextRole::BodyMedium,
            11.0,
            palette.muted,
        );
        let dw = 52.0_f32.min(card_w * 0.34);
        push_text(
            texts,
            &t.delta,
            (cx + card_w - 12.0 - dw).max(cx + card_w * 0.6),
            cy + 10.0,
            dw,
            16.0,
            TextRole::Numeric,
            11.0,
            if t.has_delta {
                palette.text_secondary
            } else {
                palette.muted
            },
        );
        push_text(
            texts,
            fit_dp(&t.value, card_w - 24.0, 22.0),
            cx + 12.0,
            cy + 28.0,
            (card_w - 24.0).max(40.0),
            27.0,
            TextRole::MetricKpi,
            22.0,
            palette.text,
        );
        let sub_max_w = (card_w - 24.0).max(40.0);
        let sub_src = match t.sub_compact.as_deref() {
            Some(compact) if estimate_text_width_dp(&t.sub, 11.0) > sub_max_w => compact,
            _ => t.sub.as_str(),
        };
        push_text(
            texts,
            fit_dp(sub_src, sub_max_w, 11.0),
            cx + 12.0,
            cy + 58.0,
            sub_max_w,
            16.0,
            TextRole::BodyMedium,
            11.0,
            palette.muted,
        );

        let (sx, sy, sw, sh) = (cx + 12.0, cy + 80.0, (card_w - 24.0).max(20.0), 24.0);
        draw_sparkline(pm, &t.spark, sx, sy, sw, sh, scale, tile_color);

        let n = usize::from(t.spark.len).min(t.spark.points.len());
        let mut tip_lines = vec![format!("{} · {}", t.title, t.value), t.sub.clone()];
        if let Some((hi, frac)) = ts.kpi_hover {
            if hi as usize == i && n >= 2 && sparkline_has_variation(&t.spark) {
                let pi = ((frac.clamp(0.0, 1.0) * (n - 1) as f32).round() as usize).min(n - 1);
                let norm = t.spark.points[pi].clamp(0.0, 1.0);
                let px = sx + pi as f32 * sw / (n - 1) as f32;
                let py = sy + sh - norm * sh;
                stroke_line(
                    pm,
                    &[(px * scale, sy * scale), (px * scale, (sy + sh) * scale)],
                    1.0 * scale,
                    hex_color(palette.text_secondary, 170),
                );
                fill_circle(pm, px * scale, py * scale, 3.0 * scale, tile_color);
                tip_lines.push(format!(
                    "采样点 #{} · 相对强度 {:.0}%",
                    pi + 1,
                    norm * 100.0
                ));
            }
        }
        hits.push(HitRegion {
            x: cx,
            y: cy,
            w: card_w,
            h: KPI_CARD_H_DP,
            action: HitAction::None,
            tooltip: Some(tip_lines),
        });
    }
    ts.kpi_card_rects.set(rects);

    y + rows as f32 * (KPI_CARD_H_DP + KPI_GAP_DP)
}
