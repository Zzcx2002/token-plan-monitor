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

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct TokensToolbarGeom {
    pub range_w: f32,
    pub sel_w: f32,
    pub sort_x: f32,
    pub sort_w: f32,
}

/// Compute non-overlapping Tokens Row 1 (`range_w <= 380dp`) and Row 2 (`sort_w <= 280dp`,
/// `sel_w` in `96..=220dp`) toolbar geometry.
pub(crate) fn compute_tokens_toolbar_geometry(origin_x: f32, content_w: f32) -> TokensToolbarGeom {
    let avail_r = (content_w - 212.0 - 8.0).max(80.0);
    let range_w = avail_r.clamp(160.0_f32.min(avail_r), 380.0).min(content_w);
    let max_sort = (content_w - 2.0 * 96.0 - 16.0).clamp(120.0, 280.0);
    let sort_w = (content_w * 0.40).clamp(140.0_f32.min(max_sort), max_sort);
    let avail_sel = ((content_w - sort_w - 16.0) * 0.5).max(80.0);
    let sel_w = avail_sel.clamp(96.0_f32.min(avail_sel), 220.0);
    let sort_x = origin_x + content_w - sort_w;
    TokensToolbarGeom {
        range_w,
        sel_w,
        sort_x,
        sort_w,
    }
}

pub(crate) fn token_range_bar_labels(range_w: f32) -> Vec<(&'static str, HitAction)> {
    let short_session = range_w / 5.0 < 56.0;
    TokenRange::ALL
        .iter()
        .map(|r| {
            let lbl = if *r == TokenRange::Session && short_session {
                "本次"
            } else {
                r.label()
            };
            (lbl, HitAction::SelectTokenRange(*r))
        })
        .collect()
}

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
    density: crate::state_dashboard::DashboardDensity,
) -> TokensToolbarLayout {
    // Compact <= 2-row toolbar:
    // Row 1: Range SegmentedBar + currency / copy / export actions.
    let tb_h = if content_w < 460.0 { 26.0 } else { 28.0 };
    let geom = compute_tokens_toolbar_geometry(origin_x, content_w);
    let mut range_w = geom.range_w;
    let use_bento = density.effective_bento(content_w);
    let has_filter = ts.model_filter.is_some() || ts.source_id != "all";
    let inline_filter_w = if use_bento && has_filter { 72.0 } else { 0.0 };
    let inline_reset_w = if use_bento && ts.range == TokenRange::Session {
        72.0
    } else {
        0.0
    };
    let show_density = content_w >= crate::state_dashboard::BENTO_MIN_CONTENT_W_DP;
    let use_full_density = content_w >= 780.0;
    let dens_w = if use_full_density {
        crate::main_window::bento_overview::DENSITY_SWITCH_W_DP
    } else {
        crate::main_window::bento_overview::DENSITY_SWITCH_COMPACT_W_DP
    };
    let (csv_w, copy_w, cur_w, btn_gap) = if use_full_density {
        (70.0_f32, 70.0_f32, 48.0_f32, 8.0_f32)
    } else {
        (62.0_f32, 62.0_f32, 42.0_f32, 4.0_f32)
    };
    let right_actions_w = csv_w + btn_gap + copy_w + btn_gap + cur_w;
    let dens_gap = if use_full_density { 8.0_f32 } else { 6.0_f32 };
    let dens_x = origin_x + content_w - right_actions_w - dens_gap - dens_w;
    if show_density {
        range_w = range_w
            .min((dens_x - dens_gap - inline_filter_w - inline_reset_w - origin_x).max(140.0));
    } else if use_bento && (inline_filter_w > 0.0 || inline_reset_w > 0.0) {
        range_w = range_w.min(
            (origin_x + content_w - 212.0 - inline_filter_w - inline_reset_w - origin_x).max(140.0),
        );
    }
    let range_items = token_range_bar_labels(range_w);
    let range_idx = TokenRange::ALL
        .iter()
        .position(|r| *r == ts.range)
        .unwrap_or(1);
    let range_h = if show_density && range_w < 312.0 {
        24.0
    } else {
        tb_h
    };
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        y + (tb_h - range_h) * 0.5,
        range_w,
        range_h,
        8.0,
        scale,
        &range_items,
        range_idx,
        None,
        None,
        palette,
    );
    // Merge `返回全部` (and Session reset) inline beside range segmented control in Bento mode (~36dp saved).
    let mut fx = origin_x + range_w + 6.0;
    if use_bento && ts.range == TokenRange::Session {
        draw_action_button(
            pm,
            texts,
            hits,
            fx,
            y,
            64.0,
            tb_h,
            scale,
            "重置会话",
            false,
            HitAction::ResetTokenSession,
            palette,
        );
        fx += 70.0;
    }
    if use_bento && has_filter {
        draw_action_button(
            pm,
            texts,
            hits,
            fx,
            y,
            64.0,
            tb_h,
            scale,
            "返回全部",
            false,
            HitAction::ClearTokenModelFilter,
            palette,
        );
    }
    let mut bx = origin_x + content_w;
    bx -= csv_w;
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        csv_w,
        tb_h,
        scale,
        "导出 CSV",
        false,
        HitAction::ExportTokenCsv,
        palette,
    );
    bx -= copy_w + btn_gap;
    let copied = ts.is_copied(now);
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        copy_w,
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
    bx -= cur_w + btn_gap;
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        cur_w,
        tb_h,
        scale,
        if ts.currency_usd { "USD" } else { "CNY" },
        ts.currency_usd,
        HitAction::ToggleTokenCurrency,
        palette,
    );
    if show_density {
        let dy = y + (tb_h - 24.0).max(0.0) * 0.5;
        if use_full_density {
            crate::main_window::bento_overview::draw_density_switcher(
                pm, texts, hits, density, dens_x, dy, 24.0, scale, palette,
            );
        } else {
            crate::main_window::bento_overview::draw_density_switcher_compact(
                pm, texts, hits, density, dens_x, dy, 24.0, scale, palette,
            );
        }
    }
    y += tb_h + 6.0;

    // Row 2: Source select (14dp icon) + Model select (14dp icon) + Sort SegmentedBar (+ optional reset).
    let sel_w = geom.sel_w;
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
    let sort_x = geom.sort_x;
    let sort_w = geom.sort_w;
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
    if !use_bento && (ts.range == TokenRange::Session || has_filter) {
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

#[cfg(test)]
mod tests {
    use super::compute_tokens_toolbar_geometry;

    #[test]
    fn tokens_toolbar_sweep_540_to_1920_has_zero_overlap() {
        for win_w in (540..=1920).step_by(20) {
            let sb_w = if win_w < 800 { 56.0_f32 } else { 184.0_f32 };
            let cw = win_w as f32 - sb_w - 32.0;
            let ox = sb_w + 16.0;
            let g = compute_tokens_toolbar_geometry(ox, cw);
            assert!(g.range_w <= 380.0);
            assert!(
                g.range_w + 8.0 + 204.0 <= cw + 0.01,
                "win_w={win_w} cw={cw}"
            );
            assert!(g.sort_w <= 280.0);
            assert!((96.0..=220.0).contains(&g.sel_w));
            assert!(
                2.0 * g.sel_w + g.sort_w + 16.0 <= cw + 0.01,
                "win_w={win_w} sel={} sort={} cw={cw}",
                g.sel_w,
                g.sort_w
            );
            assert!(ox + 2.0 * g.sel_w + 16.0 <= g.sort_x + 0.01);
        }
    }
}
