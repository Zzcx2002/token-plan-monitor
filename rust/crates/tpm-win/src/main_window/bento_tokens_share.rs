#![forbid(unsafe_code)]

//! Wave R12A Token Stats Bento right-hand share card:
//! - `按模型 / 按来源` toggle (`HitAction::ToggleTokenShareMode`)
//! - Segmented share bar (`c[0..5]`) + clickable Top 5 list with bidirectional highlight/dimming (`58%`).

use std::collections::BTreeMap;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::bento_tokens_trend::TREND_CARD_H_DP;
use crate::main_window::controls::{
    draw_segmented_bar, estimate_text_width_dp, fit_dp, format_tokens_compact, push_text,
    HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::tokens_legends::compute_share_bar_widths;
use crate::render::canvas::{fill_circle, fill_rounded_rect, hex_color};
use crate::render::palette_presets::{resolve_chart_colors, resolve_soft_tint};
use crate::render::surface_tokens::rgba_color;
use crate::state::ViewState;
use crate::state_dashboard::{DashboardViewData, PaletteId};
use crate::state_m3::TokenRange;
use crate::win32_sys::dwrite::TextRole;

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct ModelShareEntry {
    pub model_key: String,
    pub label: String,
    pub tokens: u64,
}

fn clean_model_label(state: &ViewState, fallback: &str) -> String {
    let pick = state
        .m3
        .as_ref()
        .and_then(|m| {
            m.token_stats
                .models
                .iter()
                .find(|r| r.model_key == fallback || r.display_name == fallback)
        })
        .map(|r| r.display_name.as_str())
        .filter(|s| !s.trim().is_empty())
        .unwrap_or(fallback);
    let s = pick.trim();
    if s.is_empty() || s.contains('_') {
        "已选模型".to_string()
    } else {
        s.to_string()
    }
}

pub(crate) fn display_label_for_key(
    state: &ViewState,
    dash: &DashboardViewData,
    key: &str,
) -> String {
    if let Some(m) = state
        .m3
        .as_ref()
        .and_then(|m3| m3.token_stats.models.iter().find(|r| r.model_key == key))
    {
        return clean_model_label(state, &m.display_name);
    }
    if let Some(d) = dash.model_dict.iter().find(|d| d.model_key == key) {
        return clean_model_label(state, &d.display_name);
    }
    "已选模型".to_string()
}

pub(crate) fn top_model_shares(
    state: &ViewState,
    _dash: &DashboardViewData,
    ts: &TokensTabState,
    limit: usize,
) -> Vec<ModelShareEntry> {
    let mut agg: BTreeMap<String, (String, u64)> = BTreeMap::new();
    if let Some(m3) = state.m3.as_ref() {
        let stats = &m3.token_stats;
        let slice = if stats.has_windowed_models {
            match ts.range {
                TokenRange::Today => &stats.models_by_range[0],
                TokenRange::Days7 => &stats.models_by_range[1],
                TokenRange::Days30 => &stats.models_by_range[2],
                TokenRange::Days90 => &stats.models_by_range[3],
                TokenRange::Session => &stats.models,
            }
        } else {
            &stats.models
        };
        for r in slice {
            if !ts.source_id.is_empty() && ts.source_id != "all" && r.source_id != ts.source_id {
                continue;
            }
            let dims = crate::main_window::bento_tokens::row_dims(r.dims, ts, &r.model_key);
            let label = clean_model_label(state, &r.display_name);
            let e = agg.entry(r.model_key.clone()).or_insert((label, 0));
            e.1 = e.1.saturating_add(dims.total());
        }
    }
    let mut list: Vec<ModelShareEntry> = agg
        .into_iter()
        .map(|(model_key, (label, tokens))| ModelShareEntry {
            model_key,
            label,
            tokens,
        })
        .collect();
    list.sort_by(|a, b| b.tokens.cmp(&a.tokens).then_with(|| a.label.cmp(&b.label)));
    list.truncate(limit);
    list
}

pub(crate) fn top_source_shares(
    state: &ViewState,
    ts: &TokensTabState,
    limit: usize,
) -> Vec<ModelShareEntry> {
    let mut agg: BTreeMap<String, (String, u64)> = BTreeMap::new();
    if let Some(m3) = state.m3.as_ref() {
        let stats = &m3.token_stats;
        let slice = if stats.has_windowed_models {
            match ts.range {
                TokenRange::Today => &stats.models_by_range[0],
                TokenRange::Days7 => &stats.models_by_range[1],
                TokenRange::Days30 => &stats.models_by_range[2],
                TokenRange::Days90 => &stats.models_by_range[3],
                TokenRange::Session => &stats.models,
            }
        } else {
            &stats.models
        };
        for r in slice {
            let dims = crate::main_window::bento_tokens::row_dims(r.dims, ts, &r.model_key);
            let label = if r.source_label.trim().is_empty() {
                "其他来源".to_string()
            } else {
                r.source_label.clone()
            };
            let e = agg.entry(r.source_id.clone()).or_insert((label, 0));
            e.1 = e.1.saturating_add(dims.total());
        }
    }
    let mut list: Vec<ModelShareEntry> = agg
        .into_iter()
        .map(|(model_key, (label, tokens))| ModelShareEntry {
            model_key,
            label,
            tokens,
        })
        .collect();
    list.sort_by(|a, b| b.tokens.cmp(&a.tokens).then_with(|| a.label.cmp(&b.label)));
    list.truncate(limit);
    list
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_bento_share_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    dash: &DashboardViewData,
    ts: &TokensTabState,
    origin_x: f32,
    y: f32,
    w: f32,
    scale: f32,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
) -> f32 {
    draw_bento_card(
        pm,
        origin_x,
        y,
        w,
        TREND_CARD_H_DP,
        scale,
        is_dark,
        pid,
        false,
        palette,
    );
    let title = if ts.share_by_source {
        "来源占比 Top 5"
    } else {
        "模型占比 Top 5"
    };
    push_text(
        texts,
        title,
        origin_x + 14.0,
        y + 9.0,
        (w - 130.0).max(70.0),
        19.0,
        TextRole::TitleSemiBold,
        14.0,
        palette.text,
    );
    let tog_w = 104.0_f32.min((w * 0.48).max(76.0));
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x + w - tog_w - 10.0,
        y + 7.0,
        tog_w,
        24.0,
        7.0,
        scale,
        &[
            ("按模型", HitAction::ToggleTokenShareMode(false)),
            ("按来源", HitAction::ToggleTokenShareMode(true)),
        ],
        usize::from(ts.share_by_source),
        None,
        None,
        palette,
    );

    let entries = if ts.share_by_source {
        top_source_shares(state, ts, 5)
    } else {
        top_model_shares(state, dash, ts, 5)
    };
    let focus_key = ts.hover_share_key.as_deref().or(if ts.share_by_source {
        (ts.source_id != "all" && !ts.source_id.is_empty()).then_some(ts.source_id.as_str())
    } else {
        ts.model_filter.as_deref()
    });

    let bar_x = origin_x + 14.0;
    let bar_y = y + 36.0;
    let bar_w = (w - 28.0).max(40.0);
    let c = resolve_chart_colors(is_dark, pid);
    fill_rounded_rect(
        pm,
        bar_x * scale,
        bar_y * scale,
        bar_w * scale,
        12.0 * scale,
        6.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    let totals: Vec<u64> = entries.iter().map(|e| e.tokens).collect();
    let widths = compute_share_bar_widths(&totals, bar_w);
    let sum_all: u64 = totals.iter().sum();
    let mut sx = bar_x;
    for (i, e) in entries.iter().enumerate() {
        let sw = widths.get(i).copied().unwrap_or(0.0);
        let is_focused = focus_key.is_none_or(|fk| fk == e.model_key);
        let seg_alpha: u8 = if is_focused { 255 } else { 148 };
        let action = if ts.share_by_source {
            let next = if ts.source_id == e.model_key {
                "all".to_string()
            } else {
                e.model_key.clone()
            };
            HitAction::SelectTokenSource(next)
        } else {
            HitAction::ToggleTokenCrossFilter(Some(e.model_key.clone()))
        };
        if sw > 0.0 {
            fill_rounded_rect(
                pm,
                sx * scale,
                bar_y * scale,
                sw * scale,
                12.0 * scale,
                2.0 * scale,
                hex_color(c[i % c.len()], seg_alpha),
            );
            hits.push(HitRegion {
                x: sx,
                y: bar_y - 6.0,
                w: sw.max(24.0),
                h: 24.0,
                action,
                tooltip: Some(vec![
                    format!("{} · {}", e.label, format_tokens_compact(e.tokens)),
                    "点击交叉筛选此项".to_string(),
                ]),
            });
        }
        sx += sw;
    }

    if entries.is_empty() {
        push_text(
            texts,
            "当前范围暂无占比数据",
            origin_x + 14.0,
            y + 96.0,
            (w - 28.0).max(60.0),
            18.0,
            TextRole::Body,
            12.0,
            palette.muted,
        );
        return y + TREND_CARD_H_DP;
    }

    let soft_bg = rgba_color(resolve_soft_tint(is_dark, pid));
    for (i, e) in entries.iter().enumerate() {
        let ry = y + 56.0 + i as f32 * 33.0;
        let selected = if ts.share_by_source {
            ts.source_id == e.model_key
        } else {
            ts.model_filter.as_deref() == Some(e.model_key.as_str())
        };
        let is_focused = focus_key.is_none_or(|fk| fk == e.model_key);
        let hovered = ts.hover_share_key.as_deref() == Some(e.model_key.as_str());
        if selected || hovered {
            fill_rounded_rect(
                pm,
                (origin_x + 10.0) * scale,
                ry * scale,
                (w - 20.0).max(20.0) * scale,
                30.0 * scale,
                7.0 * scale,
                if selected {
                    soft_bg
                } else {
                    hex_color(palette.hover, 255)
                },
            );
        }
        fill_circle(
            pm,
            (origin_x + 21.0) * scale,
            (ry + 15.0) * scale,
            3.5 * scale,
            hex_color(c[i % c.len()], if is_focused { 255 } else { 148 }),
        );
        let tok_str = format_tokens_compact(e.tokens);
        let pct_str = if sum_all > 0 {
            format!("{:.1}%", e.tokens as f64 / sum_all as f64 * 100.0)
        } else {
            String::new()
        };
        let (tok_w, pct_w) = (48.0_f32, if pct_str.is_empty() { 0.0 } else { 40.0 });
        let right_gap = if pct_w > 0.0 { 6.0 } else { 0.0 };
        let val_block = tok_w + right_gap + pct_w;
        let label_max_w = ((w - 46.0) - val_block - 8.0).max(36.0);
        push_text(
            texts,
            fit_dp(&e.label, label_max_w, 12.0),
            origin_x + 30.0,
            ry + 7.0,
            label_max_w,
            17.0,
            if selected {
                TextRole::BodyMedium
            } else {
                TextRole::Body
            },
            12.0,
            if selected {
                palette.text
            } else if is_focused {
                palette.text_secondary
            } else {
                palette.muted
            },
        );
        let pct_x = origin_x + w - 14.0 - pct_w;
        let tok_x = pct_x - right_gap - tok_w;
        let tok_tw = estimate_text_width_dp(&tok_str, 12.0).min(tok_w);
        push_text(
            texts,
            tok_str,
            tok_x + (tok_w - tok_tw).max(0.0),
            ry + 7.0,
            tok_w,
            16.0,
            TextRole::BodyMedium,
            12.0,
            if selected {
                palette.accent_link
            } else if is_focused {
                palette.text
            } else {
                palette.muted
            },
        );
        if !pct_str.is_empty() {
            let pct_tw = estimate_text_width_dp(&pct_str, 10.0).min(pct_w);
            push_text(
                texts,
                pct_str,
                pct_x + (pct_w - pct_tw).max(0.0),
                ry + 8.0,
                pct_w,
                16.0,
                TextRole::Numeric,
                10.0,
                if selected {
                    palette.accent_link
                } else {
                    palette.muted
                },
            );
        }
        let action = if ts.share_by_source {
            let next = if ts.source_id == e.model_key {
                "all".to_string()
            } else {
                e.model_key.clone()
            };
            HitAction::SelectTokenSource(next)
        } else {
            HitAction::ToggleTokenCrossFilter(Some(e.model_key.clone()))
        };
        hits.push(HitRegion {
            x: origin_x + 10.0,
            y: ry,
            w: (w - 20.0).max(20.0),
            h: 30.0,
            action,
            tooltip: Some(vec![
                format!("按 {} 交叉筛选", e.label),
                "再次点击取消筛选".to_string(),
            ]),
        });
    }

    y + TREND_CARD_H_DP
}
