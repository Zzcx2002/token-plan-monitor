#![forbid(unsafe_code)]

//! Token Stats legend, 4-segment bar, and cache-hit ring helpers
//! extracted to keep `tokens_charts.rs <= 600 LOC`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{estimate_text_width_dp, push_text, TextBufItem};
use crate::render::canvas::{arc_path, fill_circle, fill_rounded_rect, hex_color};
use crate::state_m3::TokenDims;
use crate::win32_sys::dwrite::TextRole;

pub(super) const DIM_LABELS: [&str; 3] = ["输入", "输出（含推理）", "缓存读"];

/// Fold `TokenDims` into the canonical 3-category UI breakdown (`D-28` / `M-R5-2`).
/// Any historical nonzero `cache_write` folds strictly into `display_in`, preserving `raw_total`.
#[inline]
pub(crate) const fn fold_three_dims(dims: TokenDims) -> (u64, u64, u64) {
    let display_in = dims.input.saturating_add(dims.cache_write);
    let display_out = dims.pure_output.saturating_add(dims.reasoning);
    let display_cache_read = dims.cache_read;
    (display_in, display_out, display_cache_read)
}

/// Draw a compact horizontal legend row for the 3 token categories (`输入 / 输出（含推理） / 缓存读`).
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_dim_legend(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    max_w: f32,
    scale: f32,
    colors: &[&str; 3],
    palette: &SemanticPalette,
) {
    let mut cx = x;
    let mut cy = y;
    for (i, label) in DIM_LABELS.iter().enumerate() {
        let lw = estimate_text_width_dp(label, 10.0) + 16.0;
        if cx > x && cx + lw > x + max_w {
            cx = x;
            cy += 15.0;
        }
        fill_circle(
            pm,
            (cx + 3.0) * scale,
            (cy + 8.0) * scale,
            2.5 * scale,
            hex_color(colors[i], 255),
        );
        push_text(
            texts,
            *label,
            cx + 8.0,
            cy + 0.5,
            lw - 8.0,
            15.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
        cx += lw + 6.0;
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_three_segment_bar(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    dims: TokenDims,
    scale: f32,
    colors: &[&str; 3],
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
    let (d_in, d_out, d_cr) = fold_three_dims(dims);
    let vals = [d_in, d_out, d_cr];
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
        let fg_rgb =
            tpm_core::presentation::parse_hex_rgb(palette.metered_cache).unwrap_or((34, 197, 94));
        let end_rgb = tpm_core::presentation::mix_rgb(fg_rgb, (255, 255, 255), 0.25);
        crate::render::gradients::draw_chord_ring_grad(
            pm,
            [cx, cy, r, -90.0, sweep, stroke_w],
            [fg_rgb, end_rgb],
        );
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

/// Render one Token Stats model card with `4dp` bottom-right live badge and 3 equal-width detail cells (`D-28`).
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn render_token_model_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    m: &crate::state_m3::TokenModelRow,
    m_dims: TokenDims,
    req_cost: &str,
    focused: bool,
    icons: &crate::render::brand_icons::BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    dim_cols: &[&str; 3],
    palette: &SemanticPalette,
) -> f32 {
    use crate::main_window::controls::{
        draw_card_well, draw_inset_group_card, draw_inset_group_card_accent, fit_dp,
        format_tokens_compact, HitAction, HitRegion,
    };
    use crate::render::icons::stroke_line;
    use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};

    let card_h = 92.0_f32;
    if focused {
        draw_inset_group_card_accent(pm, origin_x, y, content_w, card_h, scale, palette);
    } else {
        draw_inset_group_card(pm, origin_x, y, content_w, card_h, scale, palette);
    }
    let icon_x = origin_x + 12.0;
    draw_resolved_icon_dp(
        pm,
        icons,
        IconRef::resolve(&m.brand_id),
        icon_x,
        y + 10.0,
        16.0,
        scale,
        is_dark,
    );
    if m.active_live {
        fill_circle(
            pm,
            (icon_x + 14.5) * scale,
            (y + 24.5) * scale,
            4.5 * scale,
            hex_color(palette.card, 255),
        );
        crate::render::canvas::draw_status_ring(
            pm,
            (icon_x + 14.5) * scale,
            (y + 24.5) * scale,
            3.3 * scale,
            1.2 * scale,
            hex_color(palette.status_ok_dot, 255),
        );
        fill_circle(
            pm,
            (icon_x + 14.5) * scale,
            (y + 24.5) * scale,
            1.9 * scale,
            hex_color(palette.status_ok_dot, 255),
        );
        hits.push(HitRegion {
            x: icon_x + 2.0,
            y: y + 8.0,
            w: 22.0,
            h: 22.0,
            action: HitAction::None,
            tooltip: Some(vec!["实时活跃模型（近期有本地调用）".to_string()]),
        });
    }
    push_text(
        texts,
        fit_dp(
            &format!("{} · {}次{req_cost}", m.display_name, m.requests),
            content_w - 156.0,
            13.0,
        ),
        icon_x + 22.0,
        y + 9.0,
        content_w - 156.0,
        18.0,
        TextRole::SubheadLatin,
        13.0,
        palette.text,
    );
    let tot_str = format_tokens_compact(m_dims.total());
    let tw = estimate_text_width_dp(&tot_str, 15.0);
    push_text(
        texts,
        tot_str,
        origin_x + content_w - 14.0 - tw,
        y + 8.0,
        tw + 8.0,
        20.0,
        TextRole::NumericBold,
        15.0,
        palette.text,
    );
    draw_three_segment_bar(
        pm,
        origin_x + 12.0,
        y + 34.0,
        content_w - 24.0,
        6.0,
        m_dims,
        scale,
        dim_cols,
        palette,
    );
    let well_y = y + 46.0;
    draw_card_well(
        pm,
        origin_x + 12.0,
        well_y,
        content_w - 24.0,
        36.0,
        scale,
        palette,
    );
    let (d_in, d_out, d_cr) = fold_three_dims(m_dims);
    let cw = (content_w - 24.0) / 3.0;
    let items = [
        ("输入", format_tokens_compact(d_in)),
        (
            "输出（含推理）",
            if m_dims.reasoning > 0 {
                format!(
                    "{} (推理 {})",
                    format_tokens_compact(d_out),
                    format_tokens_compact(m_dims.reasoning)
                )
            } else {
                format_tokens_compact(d_out)
            },
        ),
        (
            "缓存读",
            format!(
                "{} · 命中 {:.0}%",
                format_tokens_compact(d_cr),
                m_dims.cache_hit_rate()
            ),
        ),
    ];
    for (ci, (k, v)) in items.iter().enumerate() {
        let cx = origin_x + 12.0 + ci as f32 * cw;
        if ci > 0 {
            let soft =
                crate::render::surface_tokens::SoftMainTokens::resolve(palette.name == "dark");
            stroke_line(
                pm,
                &[
                    ((cx * scale).round() + 0.5, (well_y + 6.0) * scale),
                    ((cx * scale).round() + 0.5, (well_y + 30.0) * scale),
                ],
                1.0,
                crate::render::surface_tokens::rgba_color(soft.hairline_card),
            );
        }
        push_text(
            texts,
            *k,
            cx + 8.0,
            well_y + 4.0,
            cw - 12.0,
            13.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
        push_text(
            texts,
            fit_dp(v, cw - 12.0, 11.0),
            cx + 8.0,
            well_y + 18.0,
            cw - 12.0,
            14.0,
            TextRole::NumericBold,
            11.0,
            palette.text,
        );
    }
    let next_filter = (!focused).then(|| m.model_key.clone());
    hits.push(HitRegion {
        x: origin_x,
        y,
        w: content_w,
        h: card_h,
        action: HitAction::SelectTokenModel(next_filter),
        tooltip: None,
    });
    card_h + 8.0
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

    #[test]
    fn tokens_ui_folds_nonzero_cache_write_into_input_and_preserves_total() {
        let dims = TokenDims {
            input: 120_000,
            cache_read: 410_000,
            cache_write: 45_000,
            pure_output: 38_000,
            reasoning: 22_000,
        };
        let (d_in, d_out, d_cr) = fold_three_dims(dims);
        assert_eq!(d_in, 165_000);
        assert_eq!(d_out, 60_000);
        assert_eq!(d_cr, 410_000);
        assert_eq!(d_in + d_out + d_cr, dims.total());
        let summary = crate::main_window::tokens_kpi::format_tokens_summary("今日", dims);
        assert!(summary.contains("输入 165.0K"));
        assert!(!summary.contains("缓存写"));
        assert!(!summary.contains("Tokens"));
    }
}
