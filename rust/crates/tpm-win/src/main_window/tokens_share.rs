#![forbid(unsafe_code)]

//! Token Stats model-share card renderer
//! (extracted from `tokens_charts.rs` to keep both files well under 520 LOC).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    fit_dp, format_tokens_compact, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::tokens_charts::{build_model_color_map, dim_palette, model_palette};
use crate::main_window::tokens_legends::{
    compute_share_bar_widths, draw_dim_legend, draw_four_segment_bar,
};
use crate::render::canvas::{draw_card, fill_circle, fill_rounded_rect, hex_color};
use crate::state_m3::{model_palette_slot, TokenDims, TokenModelRow};
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
pub(super) fn render_model_share_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    models: &[&TokenModelRow],
    sum: TokenDims,
    ts: &TokensTabState,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let dim_cols = dim_palette(palette);
    let mod_cols = model_palette(palette);
    let lcols = if content_w >= 420.0 { 3usize } else { 2usize };
    let shown_count = models.len().min(6);
    let legend_rows = if shown_count == 0 {
        0usize
    } else {
        shown_count.div_ceil(lcols)
    };
    let bar_y = y + 44.0 + legend_rows as f32 * 14.0 + if legend_rows > 0 { 8.0 } else { 0.0 };
    let legend_y = bar_y + 12.0;
    let share_card_h = (legend_y - y) + 18.0;
    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        share_card_h * scale,
        12.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    push_text(
        texts,
        "模型占比与 5 维构成",
        origin_x + 12.0,
        y + 8.0,
        200.0,
        16.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    let bar_x = origin_x + 12.0;
    let bar_w = content_w - 24.0;
    fill_rounded_rect(
        pm,
        bar_x * scale,
        (y + 29.0) * scale,
        bar_w * scale,
        10.0 * scale,
        5.0 * scale,
        hex_color(palette.trough, 255),
    );
    let shown: Vec<&TokenModelRow> = models.iter().copied().take(6).collect();
    let color_map = build_model_color_map(&shown);
    let total_shown: u64 = shown.iter().map(|m| m.dims.total()).sum();
    let widths = compute_share_bar_widths(
        &shown.iter().map(|m| m.dims.total()).collect::<Vec<_>>(),
        bar_w,
    );
    let _ = sum;
    let mut sx = bar_x;
    for (m, sw) in shown.into_iter().zip(widths) {
        if sw <= 0.1 {
            continue;
        }
        let frac = if total_shown == 0 {
            0.0
        } else {
            (m.dims.total() as f32 / total_shown as f32).clamp(0.0, 1.0)
        };
        let is_dimmed = ts
            .model_filter
            .as_deref()
            .is_some_and(|f| f != m.model_key.as_str());
        let alpha = if is_dimmed { 96 } else { 255 };
        let slot = color_map
            .get(m.model_key.as_str())
            .copied()
            .unwrap_or_else(|| model_palette_slot(&m.model_key));
        let col = mod_cols[slot];
        fill_rounded_rect(
            pm,
            sx * scale,
            (y + 29.0) * scale,
            sw * scale,
            10.0 * scale,
            3.0 * scale,
            hex_color(col, alpha),
        );
        let next_filter = if ts.model_filter.as_deref() == Some(m.model_key.as_str()) {
            None
        } else {
            Some(m.model_key.clone())
        };
        hits.push(HitRegion {
            x: sx,
            y: y + 27.0,
            w: sw,
            h: 14.0,
            action: HitAction::SelectTokenModel(next_filter),
            tooltip: Some(vec![
                m.display_name.clone(),
                format!(
                    "{} Tokens ({:.1}%)",
                    format_tokens_compact(m.dims.total()),
                    frac * 100.0
                ),
            ]),
        });
        sx += sw;
    }

    let lcol_w = bar_w / lcols as f32;
    for (i, m) in models.iter().take(6).enumerate() {
        let lx = bar_x + (i % lcols) as f32 * lcol_w;
        let ly = y + 44.0 + (i / lcols) as f32 * 14.0;
        let slot = color_map
            .get(m.model_key.as_str())
            .copied()
            .unwrap_or_else(|| model_palette_slot(&m.model_key));
        let col = mod_cols[slot];
        fill_circle(
            pm,
            (lx + 4.0) * scale,
            (ly + 6.0) * scale,
            3.5 * scale,
            hex_color(col, 255),
        );
        push_text(
            texts,
            fit_dp(&m.display_name, lcol_w - 16.0, 10.5),
            lx + 11.0,
            ly,
            lcol_w - 14.0,
            14.0,
            TextRole::Body,
            10.5,
            palette.text_secondary,
        );
        let next_filter = if ts.model_filter.as_deref() == Some(m.model_key.as_str()) {
            None
        } else {
            Some(m.model_key.clone())
        };
        hits.push(HitRegion {
            x: lx,
            y: ly,
            w: lcol_w - 4.0,
            h: 14.0,
            action: HitAction::SelectTokenModel(next_filter),
            tooltip: None,
        });
    }
    draw_four_segment_bar(pm, bar_x, bar_y, bar_w, 8.0, sum, scale, &dim_cols, palette);
    draw_dim_legend(pm, texts, bar_x, legend_y, bar_w, scale, &dim_cols, palette);
    share_card_h + 10.0
}
