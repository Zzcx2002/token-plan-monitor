#![forbid(unsafe_code)]

//! Wave R11 Token Stats Bento bottom attribution detail card（严格输入 / 输出 / 缓存读三类口径）
//! with clickable cross-filter rows and preserved summary / CSV export actions.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::bento_tokens::row_dims;
use crate::main_window::controls::{
    draw_action_button, fit_dp, format_tokens_compact, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::tokens_legends::fold_three_dims;
use crate::render::canvas::fill_rounded_rect;
use crate::render::palette_presets::resolve_soft_tint;
use crate::render::surface_tokens::rgba_color;
use crate::state::ViewState;
use crate::state_dashboard::PaletteId;
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_attribution_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ts: &TokensTabState,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
) -> f32 {
    let empty = Vec::new();
    let filtered = state
        .m3
        .as_ref()
        .map(|m| ts.filtered_models_for_stats(&m.token_stats))
        .unwrap_or(empty);
    let shown = filtered.len().min(12);
    let card_h = 74.0 + shown.max(1) as f32 * 27.0 + 28.0;
    draw_bento_card(
        pm, origin_x, y, content_w, card_h, scale, is_dark, pid, false, palette,
    );
    push_text(
        texts,
        "模型归因明细",
        origin_x + 14.0,
        y + 11.0,
        (content_w - 190.0).max(60.0),
        18.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + content_w - 166.0,
        y + 8.0,
        74.0,
        24.0,
        scale,
        "复制摘要",
        false,
        HitAction::CopyTokenSummary,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + content_w - 84.0,
        y + 8.0,
        72.0,
        24.0,
        scale,
        "导出 CSV",
        false,
        HitAction::ExportTokenCsv,
        palette,
    );

    let cols_x = [
        origin_x + 14.0,
        origin_x + content_w * 0.27,
        origin_x + content_w * 0.43,
        origin_x + content_w * 0.56,
        origin_x + content_w * 0.69,
        origin_x + content_w * 0.83,
    ];
    let cols_w = [
        (content_w * 0.12).max(40.0),
        (content_w * 0.13).max(40.0),
        (content_w * 0.12).max(36.0),
        (content_w * 0.12).max(36.0),
        (content_w * 0.12).max(36.0),
        (content_w * 0.13).max(36.0),
    ];
    let headers = ["模型", "来源", "输入", "输出", "缓存读", "合计"];
    for (i, h) in headers.iter().enumerate() {
        push_text(
            texts,
            *h,
            cols_x[i],
            y + 38.0,
            cols_w[i],
            15.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
    }

    if shown == 0 {
        push_text(
            texts,
            "当前筛选范围内无 Token 用量记录",
            origin_x + 14.0,
            y + 62.0,
            (content_w - 28.0).max(60.0),
            18.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
    }

    let soft_bg = rgba_color(resolve_soft_tint(is_dark, pid));
    for (ri, r) in filtered.iter().take(shown).enumerate() {
        let ry = y + 56.0 + ri as f32 * 27.0;
        let selected = ts.model_filter.as_deref() == Some(r.model_key.as_str());
        if selected {
            fill_rounded_rect(
                pm,
                (origin_x + 8.0) * scale,
                (ry - 2.0) * scale,
                (content_w - 16.0).max(20.0) * scale,
                26.0 * scale,
                6.0 * scale,
                soft_bg,
            );
        }
        let dims = row_dims(r.dims, ts, &r.model_key);
        let (di, do_, dc) = fold_three_dims(dims);
        let vals = [
            fit_dp(&r.display_name, cols_w[0], 10.0),
            fit_dp(&r.source_label, cols_w[1], 10.0),
            format_tokens_compact(di),
            format_tokens_compact(do_),
            format_tokens_compact(dc),
            format_tokens_compact(di + do_ + dc),
        ];
        for (ci, val) in vals.into_iter().enumerate() {
            push_text(
                texts,
                fit_dp(&val, cols_w[ci], 10.0),
                cols_x[ci],
                ry + 3.0,
                cols_w[ci],
                16.0,
                if ci == 0 {
                    TextRole::Body
                } else {
                    TextRole::Numeric
                },
                10.0,
                if selected {
                    palette.text
                } else {
                    palette.text_secondary
                },
            );
        }
        hits.push(HitRegion {
            x: origin_x + 8.0,
            y: ry - 2.0,
            w: (content_w - 16.0).max(20.0),
            h: 27.0,
            action: HitAction::ToggleTokenCrossFilter(Some(r.model_key.clone())),
            tooltip: Some(vec![
                format!("模型 {} · 来源 {}", r.display_name, r.source_label),
                "点击交叉筛选此模型，再次点击取消".to_string(),
            ]),
        });
    }

    push_text(
        texts,
        fit_dp(&ts.summary_text(state), (content_w - 28.0).max(60.0), 10.0),
        origin_x + 14.0,
        y + card_h - 24.0,
        (content_w - 28.0).max(60.0),
        16.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );

    y + card_h + 12.0
}
