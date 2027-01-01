#![forbid(unsafe_code)]

//! Token Stats model-share card renderer
//! (extracted from `tokens_charts.rs` to keep both files well under 520 LOC).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_inset_group_card, estimate_text_width_dp, fit_dp, format_tokens_compact, push_text,
    HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::tokens_charts::{build_model_color_map, dim_palette, model_palette};
use crate::main_window::tokens_legends::{
    compute_share_bar_widths, draw_dim_legend, draw_three_segment_bar,
};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::state_m3::{model_palette_slot, TokenDims, TokenModelRow};
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_model_share_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    models: &[&TokenModelRow],
    sum: TokenDims,
    ts: &TokensTabState,
    icons: &BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    y: f32,
    content_w: f32,
    body_y: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let dim_cols = dim_palette(palette);
    let mod_cols = model_palette(palette);
    let bar_x = origin_x + 12.0;
    let bar_w = content_w - 24.0;
    // Measure adaptive flex-wrap rows for model share legend (eliminates 4th-model orphan row).
    let shown: Vec<&TokenModelRow> = models.iter().copied().take(6).collect();
    let mut wrap_pos: Vec<(f32, f32, f32, String)> = Vec::with_capacity(shown.len());
    let mut lx = bar_x;
    let mut ly = y + 44.0;
    let row_h = 24.0_f32;
    for m in &shown {
        let lbl = fit_dp(&m.display_name, (bar_w * 0.48).clamp(72.0, 140.0), 10.0);
        let tw = estimate_text_width_dp(&lbl, 10.0);
        let iw = (27.0 + tw + 6.0).min(bar_w);
        if lx > bar_x && lx + iw > bar_x + bar_w {
            lx = bar_x;
            ly += row_h;
        }
        wrap_pos.push((lx, ly, iw, lbl));
        lx += iw + 6.0;
    }
    let bar_y = if shown.is_empty() {
        y + 44.0
    } else {
        ly + row_h + 6.0
    };
    let legend_y = bar_y + 12.0;
    let share_card_h = (legend_y - y) + 26.0;
    let mut flow = crate::render::layout_kit::VFlow::new(y, body_y - 1.0, viewport_bottom);
    if flow.alloc(share_card_h, 10.0).is_none() {
        return share_card_h + 10.0;
    }
    draw_inset_group_card(pm, origin_x, y, content_w, share_card_h, scale, palette);
    push_text(
        texts,
        "模型占比与构成",
        origin_x + 12.0,
        y + 8.0,
        200.0,
        16.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    fill_rounded_rect(
        pm,
        bar_x * scale,
        (y + 29.0) * scale,
        bar_w * scale,
        10.0 * scale,
        5.0 * scale,
        hex_color(palette.trough, 255),
    );
    let color_map = build_model_color_map(&shown);
    let is_session = ts.range == crate::state_m3::TokenRange::Session;
    let eff_totals: Vec<u64> = shown
        .iter()
        .map(|m| {
            if is_session {
                crate::main_window::tokens_charts::subtract_token_baseline(
                    m.dims,
                    ts.session_baseline.get(&m.model_key),
                )
                .total()
            } else {
                m.dims.total()
            }
        })
        .collect();
    let total_shown: u64 = eff_totals.iter().copied().sum();
    let widths = compute_share_bar_widths(&eff_totals, bar_w);
    let _ = sum;
    let mut sx = bar_x;
    for ((m, sw), mtot) in shown.iter().copied().zip(widths).zip(eff_totals) {
        if sw <= 0.1 {
            continue;
        }
        let frac = if total_shown == 0 {
            0.0
        } else {
            (mtot as f32 / total_shown as f32).clamp(0.0, 1.0)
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
            y: y + 22.0,
            w: sw.max(24.0),
            h: 24.0,
            action: HitAction::SelectTokenModel(next_filter),
            tooltip: Some(vec![
                m.display_name.clone(),
                format!(
                    "{} Token ({:.1}%)",
                    format_tokens_compact(mtot),
                    frac * 100.0
                ),
            ]),
        });
        sx += sw;
    }

    for (m, (ix, iy, iw, lbl)) in shown.into_iter().zip(wrap_pos) {
        let slot = color_map
            .get(m.model_key.as_str())
            .copied()
            .unwrap_or_else(|| model_palette_slot(&m.model_key));
        let col = mod_cols[slot];
        fill_rounded_rect(
            pm,
            ix * scale,
            (iy + 3.5) * scale,
            4.0 * scale,
            8.0 * scale,
            2.0 * scale,
            hex_color(col, 255),
        );
        draw_resolved_icon_dp(
            pm,
            icons,
            IconRef::resolve(&m.brand_id),
            ix + 9.0,
            iy + 1.5,
            12.0,
            scale,
            is_dark,
        );
        push_text(
            texts,
            lbl,
            ix + 24.0,
            iy + 1.0,
            (iw - 24.0).max(20.0),
            14.0,
            TextRole::Body,
            10.0,
            palette.text_secondary,
        );
        let next_filter = if ts.model_filter.as_deref() == Some(m.model_key.as_str()) {
            None
        } else {
            Some(m.model_key.clone())
        };
        hits.push(HitRegion {
            x: ix,
            y: iy,
            w: iw.max(24.0),
            h: row_h,
            action: HitAction::SelectTokenModel(next_filter),
            tooltip: None,
        });
    }
    draw_three_segment_bar(pm, bar_x, bar_y, bar_w, 8.0, sum, scale, &dim_cols, palette);
    draw_dim_legend(pm, texts, bar_x, legend_y, bar_w, scale, &dim_cols, palette);
    share_card_h + 10.0
}

#[cfg(test)]
pub(crate) use crate::main_window::anim_keys::set_frame_refresh_pulse;
pub(crate) use crate::main_window::anim_keys::{
    frame_refresh_pulse, frame_section_edits_deferred, frame_section_open_t, hit_action_key,
    section_anim_key, supports_hover_press, FrameRefreshPulseGuard, SectionEditDeferGuard,
    SidebarAnimFrameGuard,
};
