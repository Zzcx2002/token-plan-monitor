#![forbid(unsafe_code)]

//! Wave R11 Token Stats Bento right-hand share card: segmented share bar (`c1..c5`)
//! plus clickable Top N list driving volatile cross-filter.

use std::collections::BTreeMap;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::draw_bento_card;
use crate::main_window::bento_tokens_trend::TREND_CARD_H_DP;
use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, format_tokens_compact, push_text, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::tokens_legends::compute_share_bar_widths;
use crate::render::canvas::{fill_circle, fill_rounded_rect, hex_color};
use crate::render::palette_presets::resolve_chart_colors;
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
    dash: &DashboardViewData,
    ts: &TokensTabState,
    limit: usize,
) -> Vec<ModelShareEntry> {
    let cross = dash.cross_filter(ts.range, &ts.source_id, None);
    let mut out: Vec<ModelShareEntry> = Vec::new();
    if !cross.by_model.is_empty() && ts.range != TokenRange::Session {
        let mut rows = cross.by_model;
        rows.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
        for (idx, tok, _) in rows.into_iter().take(limit) {
            let Some(dict) = dash.model_dict.get(usize::from(idx)) else {
                continue;
            };
            let label = display_label_for_key(state, dash, &dict.model_key);
            out.push(ModelShareEntry {
                model_key: dict.model_key.clone(),
                label,
                tokens: tok,
            });
        }
        if !out.is_empty() {
            return out;
        }
    }
    let mut agg: BTreeMap<String, (String, u64)> = BTreeMap::new();
    if let Some(m3) = state.m3.as_ref() {
        for r in &m3.token_stats.models {
            if !ts.source_id.is_empty() && ts.source_id != "all" && r.source_id != ts.source_id {
                continue;
            }
            let label = clean_model_label(state, &r.display_name);
            let e = agg.entry(r.model_key.clone()).or_insert((label, 0));
            e.1 = e.1.saturating_add(r.dims.total());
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
    push_text(
        texts,
        "模型占比 Top 5",
        origin_x + 14.0,
        y + 10.0,
        (w * 0.6).max(80.0),
        18.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    push_text(
        texts,
        "点击筛选",
        origin_x + w - 68.0,
        y + 12.0,
        54.0,
        16.0,
        TextRole::Body,
        10.0,
        palette.muted,
    );

    let entries = top_model_shares(state, dash, ts, 5);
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
        if sw > 0.0 {
            fill_rounded_rect(
                pm,
                sx * scale,
                bar_y * scale,
                sw * scale,
                12.0 * scale,
                2.0 * scale,
                hex_color(c[i % c.len()], 255),
            );
            hits.push(HitRegion {
                x: sx,
                y: bar_y - 3.0,
                w: sw.max(4.0),
                h: 18.0,
                action: HitAction::ToggleTokenCrossFilter(Some(e.model_key.clone())),
                tooltip: Some(vec![
                    format!("{} · {}", e.label, format_tokens_compact(e.tokens)),
                    "点击交叉筛选此模型".to_string(),
                ]),
            });
        }
        sx += sw;
    }

    if entries.is_empty() {
        push_text(
            texts,
            "当前范围暂无模型占比数据",
            origin_x + 14.0,
            y + 96.0,
            (w - 28.0).max(60.0),
            18.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        return y + TREND_CARD_H_DP;
    }

    let soft_bg = rgba_color(crate::render::palette_presets::resolve_soft_tint(
        is_dark, pid,
    ));
    for (i, e) in entries.iter().enumerate() {
        let ry = y + 56.0 + i as f32 * 33.0;
        let selected = ts.model_filter.as_deref() == Some(e.model_key.as_str());
        if selected {
            fill_rounded_rect(
                pm,
                (origin_x + 10.0) * scale,
                ry * scale,
                (w - 20.0).max(20.0) * scale,
                30.0 * scale,
                7.0 * scale,
                soft_bg,
            );
        }
        fill_circle(
            pm,
            (origin_x + 21.0) * scale,
            (ry + 15.0) * scale,
            3.5 * scale,
            hex_color(c[i % c.len()], 255),
        );
        let val_str = if sum_all > 0 {
            format!(
                "{} {:.1}%",
                format_tokens_compact(e.tokens),
                e.tokens as f64 / sum_all as f64 * 100.0
            )
        } else {
            format_tokens_compact(e.tokens)
        };
        let vw = estimate_text_width_dp(&val_str, 10.0).min(w * 0.45);
        let label_max_w = ((w - 48.0) - vw - 14.0).max(36.0);
        push_text(
            texts,
            fit_dp(&e.label, label_max_w, 11.0),
            origin_x + 30.0,
            ry + 7.0,
            label_max_w,
            17.0,
            TextRole::Body,
            11.0,
            if selected {
                palette.text
            } else {
                palette.text_secondary
            },
        );
        push_text(
            texts,
            val_str,
            (origin_x + w - 16.0 - vw).max(origin_x + 32.0 + label_max_w),
            ry + 7.5,
            vw + 4.0,
            16.0,
            TextRole::Numeric,
            10.0,
            if selected {
                palette.accent
            } else {
                palette.muted
            },
        );
        hits.push(HitRegion {
            x: origin_x + 10.0,
            y: ry,
            w: (w - 20.0).max(20.0),
            h: 30.0,
            action: HitAction::ToggleTokenCrossFilter(Some(e.model_key.clone())),
            tooltip: Some(vec![
                format!("按 {} 交叉筛选", e.label),
                "再次点击取消筛选".to_string(),
            ]),
        });
    }

    y + TREND_CARD_H_DP
}
