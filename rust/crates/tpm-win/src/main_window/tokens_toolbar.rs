#![forbid(unsafe_code)]

//! Token Stats toolbar and dropdown popup renderer
//! (extracted from `tab_tokens.rs` in Wave R11 pre-split).

use std::time::Instant;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_fluent_select, draw_segmented_bar, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::{chart_axis, TokensTabState};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::hex_color;
use crate::state_m3::{TokenModelRow, TokenRange, TokenSort, TOKEN_SOURCES};

pub(crate) struct TokensToolbarLayout {
    pub y_after: f32,
    pub tb_h: f32,
    pub sel_w: f32,
    pub src_dd_y: f32,
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_tokens_toolbar(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    ts: &TokensTabState,
    all_models: &[TokenModelRow],
    icons: &BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
    now: Instant,
) -> TokensToolbarLayout {
    // Compact <= 2-row toolbar:
    // Row 1: Range SegmentedBar + currency / copy / export actions.
    let tb_h = if content_w < 460.0 { 26.0 } else { 28.0 };
    let actions_w = 212.0_f32;
    let range_w = (content_w - actions_w - 8.0).max(240.0).min(content_w);
    let range_items: Vec<(&str, HitAction)> = TokenRange::ALL
        .iter()
        .map(|r| (r.label(), HitAction::SelectTokenRange(*r)))
        .collect();
    let range_idx = TokenRange::ALL
        .iter()
        .position(|r| *r == ts.range)
        .unwrap_or(1);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        y,
        range_w,
        tb_h,
        8.0,
        scale,
        &range_items,
        range_idx,
        None,
        None,
        palette,
    );
    let mut bx = origin_x + content_w;
    bx -= 70.0;
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        70.0,
        tb_h,
        scale,
        "导出 CSV",
        false,
        HitAction::ExportTokenCsv,
        palette,
    );
    bx -= 78.0;
    let copied = ts.is_copied(now);
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        70.0,
        tb_h,
        scale,
        if copied {
            "  已复制"
        } else {
            "复制摘要"
        },
        copied,
        HitAction::CopyTokenSummary,
        palette,
    );
    if copied {
        crate::render::icons::draw_checkmark(
            pm,
            (bx + 12.0) * scale,
            (y + tb_h * 0.5) * scale,
            9.0 * scale,
            hex_color(palette.button_text, 255),
        );
    }
    bx -= 56.0;
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        48.0,
        tb_h,
        scale,
        if ts.currency_usd { "USD" } else { "CNY" },
        ts.currency_usd,
        HitAction::ToggleTokenCurrency,
        palette,
    );
    y += tb_h + 6.0;

    // Row 2: Source select (14dp icon) + Model select (14dp icon) + Sort SegmentedBar (+ optional reset).
    let sel_w = ((content_w - 248.0) * 0.5).clamp(96.0, 146.0);
    let src_label = TOKEN_SOURCES
        .iter()
        .find(|(id, _)| *id == ts.source_id)
        .map(|(_, l)| *l)
        .unwrap_or("全部来源");
    let src_dd_y = y;
    let src_icon = (ts.source_id != "all").then_some((icons, is_dark, ts.source_id.as_str()));
    draw_fluent_select(
        pm,
        texts,
        hits,
        origin_x,
        y,
        sel_w,
        tb_h,
        scale,
        src_label,
        src_icon,
        ts.source_dropdown_open,
        false,
        HitAction::ToggleTokenSourceDropdown,
        palette,
    );
    let selected_model_brand = ts.model_filter.as_deref().and_then(|k| {
        all_models
            .iter()
            .find(|m| m.model_key == k)
            .map(|m| m.brand_id.as_str())
    });
    let model_label = ts
        .model_filter
        .as_deref()
        .map(|k| {
            let formatted = tpm_core::presentation::brand::format_model_display_name(k);
            if formatted.is_empty() {
                k.to_string()
            } else {
                formatted
            }
        })
        .unwrap_or_else(|| "全部模型".to_string());
    let model_icon = selected_model_brand.map(|bid| (icons, is_dark, bid));
    draw_fluent_select(
        pm,
        texts,
        hits,
        origin_x + sel_w + 8.0,
        y,
        sel_w,
        tb_h,
        scale,
        &model_label,
        model_icon,
        ts.model_dropdown_open,
        false,
        HitAction::ToggleTokenModelDropdown,
        palette,
    );
    let sort_x = origin_x + sel_w * 2.0 + 16.0;
    let sort_w = (origin_x + content_w - sort_x).max(120.0);
    let sort_items: Vec<(&str, HitAction)> = TokenSort::ALL
        .iter()
        .map(|s| (s.label(), HitAction::SelectTokenSort(*s)))
        .collect();
    let sort_idx = TokenSort::ALL
        .iter()
        .position(|s| *s == ts.sort)
        .unwrap_or(0);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        sort_x,
        y,
        sort_w,
        tb_h,
        8.0,
        scale,
        &sort_items,
        sort_idx,
        None,
        None,
        palette,
    );
    y += tb_h + 6.0;
    if ts.range == TokenRange::Session || ts.model_filter.is_some() || ts.source_id != "all" {
        y = crate::main_window::tokens_kpi::draw_token_filter_reset_buttons(
            pm,
            texts,
            hits,
            ts,
            origin_x,
            content_w,
            origin_x + content_w,
            y,
            scale,
            palette,
        ) + 30.0;
    }

    TokensToolbarLayout {
        y_after: y,
        tb_h,
        sel_w,
        src_dd_y,
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn enqueue_tokens_dropdown_popup(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    ts: &TokensTabState,
    all_models: &[TokenModelRow],
    icons: &BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    content_w: f32,
    toolbar: &TokensToolbarLayout,
    scale: f32,
    palette: &SemanticPalette,
) {
    if !ts.source_dropdown_open && !ts.model_dropdown_open {
        return;
    }
    let (pop_x, pop_w, opts) =
        chart_axis::build_token_dropdown_popup(ts, all_models, origin_x, content_w, toolbar.sel_w);
    let pop_icons: Vec<&str> = if ts.source_dropdown_open {
        TOKEN_SOURCES
            .iter()
            .map(|(id, _)| if *id == "all" { "" } else { *id })
            .collect()
    } else {
        let mut ids = Vec::with_capacity(all_models.len() + 1);
        ids.push("");
        for m in all_models {
            ids.push(m.brand_id.as_str());
        }
        ids
    };
    crate::main_window::overlay::enqueue_or_draw_select_popup(
        pm,
        texts,
        hits,
        pop_x,
        toolbar.src_dd_y,
        toolbar.src_dd_y + toolbar.tb_h + 2.0,
        pop_w,
        scale,
        &opts,
        Some((icons, is_dark, &pop_icons)),
        palette,
    );
}
