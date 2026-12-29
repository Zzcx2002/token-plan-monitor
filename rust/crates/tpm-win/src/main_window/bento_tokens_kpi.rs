#![forbid(unsafe_code)]

//! Wave R11 Token Stats Bento KPI tile renderer (4 cards, `1.5dp` sparklines, delta em-dash).

use tiny_skia::{Color, LineCap, LineJoin, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::bento_tokens::{
    kpi_cols, spark_total_segments, KpiTileData, KPI_CARD_H_DP, KPI_GAP_DP,
};
use crate::main_window::controls::{fit_dp, push_text, TextBufItem};
use crate::render::canvas::hex_color;
use crate::render::palette_presets::resolve_chart_colors;
use crate::state_dashboard::{MiniSparkline, PaletteId};
use crate::win32_sys::dwrite::TextRole;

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
    let n = usize::from(spark.len).min(spark.points.len());
    if n < 2 {
        return;
    }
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
    tiles: &[KpiTileData; 4],
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
) -> f32 {
    let sparks: [crate::state_dashboard::MiniSparkline; 4] =
        std::array::from_fn(|i| tiles[i].spark);
    debug_assert!(spark_total_segments(&sparks) <= 96);
    let cols = kpi_cols(content_w);
    let rows = 4_usize.div_ceil(cols);
    let card_w = (content_w - (cols as f32 - 1.0) * KPI_GAP_DP) / cols as f32;
    let c = resolve_chart_colors(is_dark, pid);
    let c1 = hex_color(c[0], 255);

    for (i, t) in tiles.iter().enumerate() {
        let r = i / cols;
        let cidx = i % cols;
        let cx = origin_x + cidx as f32 * (card_w + KPI_GAP_DP);
        let cy = y + r as f32 * (KPI_CARD_H_DP + KPI_GAP_DP);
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
            TextRole::Body,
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
            10.0,
            if t.has_delta {
                palette.text_secondary
            } else {
                palette.muted
            },
        );
        push_text(
            texts,
            fit_dp(&t.value, card_w - 24.0, 20.0),
            cx + 12.0,
            cy + 29.0,
            (card_w - 24.0).max(40.0),
            26.0,
            TextRole::NumericBold,
            20.0,
            palette.text,
        );
        push_text(
            texts,
            fit_dp(&t.sub, card_w - 24.0, 10.0),
            cx + 12.0,
            cy + 58.0,
            (card_w - 24.0).max(40.0),
            15.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
        draw_sparkline(
            pm,
            &t.spark,
            cx + 12.0,
            cy + 80.0,
            (card_w - 24.0).max(20.0),
            24.0,
            scale,
            c1,
        );
    }

    y + rows as f32 * (KPI_CARD_H_DP + KPI_GAP_DP)
}
