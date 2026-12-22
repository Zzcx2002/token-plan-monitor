#![forbid(unsafe_code)]

//! Tab 2 (`Token 统计`) renderer (charts live in `tokens_charts.rs`).

use std::time::Instant;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_card_well, draw_fluent_select, draw_fluent_select_popup,
    draw_segmented_bar, estimate_text_width_dp, fit_dp, format_safe_csv, format_tokens_compact,
    push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_overview::draw_brand_icon;
use crate::main_window::tokens_charts::{
    dim_palette, draw_four_segment_bar, render_model_share_card, render_sparkline_card,
};
use crate::main_window::tokens_kpi::render_token_kpis;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{draw_card, fill_circle, hex_color};
use crate::render::icons::stroke_line;
use crate::state::ViewState;
use crate::state_m3::{
    SparklineMode, TokenDims, TokenModelRow, TokenRange, TokenSort, TOKEN_SOURCES,
};
use crate::win32_sys::dwrite::TextRole;

pub struct TokensTabState {
    pub range: TokenRange,
    pub source_id: String,
    pub model_filter: Option<String>,
    pub sort: TokenSort,
    pub sparkline_mode: SparklineMode,
    pub source_dropdown_open: bool,
    pub model_dropdown_open: bool,
    pub copied_until: Option<Instant>,
    pub hover_x_dp: Option<f32>,
    pub session_baseline: std::collections::BTreeMap<String, TokenDims>,
}

impl Default for TokensTabState {
    fn default() -> Self {
        Self {
            range: TokenRange::Today,
            source_id: "all".to_string(),
            model_filter: None,
            sort: TokenSort::Total,
            sparkline_mode: SparklineMode::Dimension,
            source_dropdown_open: false,
            model_dropdown_open: false,
            copied_until: None,
            hover_x_dp: None,
            session_baseline: std::collections::BTreeMap::new(),
        }
    }
}

impl TokensTabState {
    pub fn is_copied(&self, now: Instant) -> bool {
        self.copied_until.is_some_and(|t| now < t)
    }

    pub fn filtered_models<'a>(&self, all: &'a [TokenModelRow]) -> Vec<&'a TokenModelRow> {
        let mut rows: Vec<&'a TokenModelRow> = all
            .iter()
            .filter(|m| self.source_id == "all" || m.source_id == self.source_id)
            .filter(|m| {
                self.model_filter
                    .as_deref()
                    .is_none_or(|f| m.model_key == f)
            })
            .collect();
        match self.sort {
            TokenSort::Total => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.total())),
            TokenSort::Input => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.input)),
            TokenSort::Output => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.total_output())),
            TokenSort::CacheRead => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.cache_read)),
            TokenSort::Recent => rows.sort_by_key(|a| std::cmp::Reverse(a.recent_epoch)),
        }
        rows
    }

    pub fn export_csv(&self, state: &ViewState) -> String {
        let empty: &[TokenModelRow] = &[];
        let all = state
            .m3
            .as_ref()
            .map(|m| m.token_stats.models.as_slice())
            .unwrap_or(empty);
        let rows: Vec<Vec<String>> = self
            .filtered_models(all)
            .into_iter()
            .map(|m| {
                vec![
                    m.display_name.clone(),
                    m.source_label.clone(),
                    m.requests.to_string(),
                    m.dims.input.to_string(),
                    m.dims.cache_read.to_string(),
                    m.dims.cache_write.to_string(),
                    m.dims.pure_output.to_string(),
                    m.dims.reasoning.to_string(),
                    m.dims.total().to_string(),
                ]
            })
            .collect();
        format_safe_csv(
            &[
                "模型",
                "来源",
                "请求数",
                "输入",
                "缓存读",
                "缓存写",
                "纯输出",
                "推理",
                "总量",
            ],
            &rows,
        )
    }

    pub fn summary_text(&self, state: &ViewState) -> String {
        let empty: &[TokenModelRow] = &[];
        let all = state
            .m3
            .as_ref()
            .map(|m| m.token_stats.models.as_slice())
            .unwrap_or(empty);
        let sum = subtract_baseline(&self.filtered_models(all), self);
        format!(
            "Token 统计 ({}) — 总计 {} | 输入 {} | 输出 {} (推理 {}) | 缓存读 {} (命中 {:.1}%) | 缓存写 {}",
            self.range.label(), format_tokens_compact(sum.total()), format_tokens_compact(sum.input),
            format_tokens_compact(sum.total_output()), format_tokens_compact(sum.reasoning),
            format_tokens_compact(sum.cache_read), sum.cache_hit_rate(), format_tokens_compact(sum.cache_write),
        )
    }
}

fn sum_dims(rows: &[&TokenModelRow]) -> TokenDims {
    rows.iter().fold(TokenDims::default(), |mut o, r| {
        o.input = o.input.saturating_add(r.dims.input);
        o.cache_read = o.cache_read.saturating_add(r.dims.cache_read);
        o.cache_write = o.cache_write.saturating_add(r.dims.cache_write);
        o.pure_output = o.pure_output.saturating_add(r.dims.pure_output);
        o.reasoning = o.reasoning.saturating_add(r.dims.reasoning);
        o
    })
}
fn subtract_baseline(rows: &[&TokenModelRow], ts: &TokensTabState) -> TokenDims {
    let raw = sum_dims(rows);
    if ts.range != TokenRange::Session || ts.session_baseline.is_empty() {
        return raw;
    }
    rows.iter().fold(TokenDims::default(), |mut o, r| {
        let b = ts
            .session_baseline
            .get(&r.model_key)
            .copied()
            .unwrap_or_default();
        o.input = o.input.saturating_add(r.dims.input.saturating_sub(b.input));
        o.cache_read = o
            .cache_read
            .saturating_add(r.dims.cache_read.saturating_sub(b.cache_read));
        o.cache_write = o
            .cache_write
            .saturating_add(r.dims.cache_write.saturating_sub(b.cache_write));
        o.pure_output = o
            .pure_output
            .saturating_add(r.dims.pure_output.saturating_sub(b.pure_output));
        o.reasoning = o
            .reasoning
            .saturating_add(r.dims.reasoning.saturating_sub(b.reasoning));
        o
    })
}

#[allow(clippy::too_many_arguments)]
pub fn render_tokens_tab(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ts: &TokensTabState,
    icons: &BrandIconPool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    scroll_y: f32,
    scale: f32,
    palette: &SemanticPalette,
    now: Instant,
) -> f32 {
    let mut y = start_y - scroll_y;
    let is_dark = state.effective_is_dark();
    let empty_models: &[TokenModelRow] = &[];
    let all_models = state
        .m3
        .as_ref()
        .map(|m| m.token_stats.models.as_slice())
        .unwrap_or(empty_models);
    let filtered = ts.filtered_models(all_models);
    let sum = subtract_baseline(&filtered, ts);
    let dim_cols = dim_palette(palette);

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
        content_w,
        28.0,
        8.0,
        scale,
        &range_items,
        range_idx,
        None,
        palette,
    );
    y += 34.0;

    let sel_w = ((content_w - 236.0) * 0.5).clamp(96.0, 160.0);
    let src_label = TOKEN_SOURCES
        .iter()
        .find(|(id, _)| *id == ts.source_id)
        .map(|(_, l)| *l)
        .unwrap_or("全部来源");
    let src_dd_y = y;
    draw_fluent_select(
        pm,
        texts,
        hits,
        origin_x,
        y,
        sel_w,
        26.0,
        scale,
        src_label,
        ts.source_dropdown_open,
        false,
        HitAction::ToggleTokenSourceDropdown,
        palette,
    );
    let model_label = ts.model_filter.as_deref().unwrap_or("全部模型");
    draw_fluent_select(
        pm,
        texts,
        hits,
        origin_x + sel_w + 6.0,
        y,
        sel_w,
        26.0,
        scale,
        model_label,
        ts.model_dropdown_open,
        false,
        HitAction::ToggleTokenModelDropdown,
        palette,
    );
    let mut bx = origin_x + content_w;
    bx -= 74.0;
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        74.0,
        26.0,
        scale,
        "导出 CSV",
        false,
        HitAction::ExportTokenCsv,
        palette,
    );
    bx -= 80.0;
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        74.0,
        26.0,
        scale,
        if ts.is_copied(now) {
            "✓ 已复制"
        } else {
            "复制摘要"
        },
        ts.is_copied(now),
        HitAction::CopyTokenSummary,
        palette,
    );
    if ts.range == TokenRange::Session {
        bx -= 72.0;
        draw_action_button(
            pm,
            texts,
            hits,
            bx,
            y,
            66.0,
            26.0,
            scale,
            "重置会话",
            false,
            HitAction::ResetTokenSession,
            palette,
        );
    } else if ts.model_filter.is_some() {
        bx -= 72.0;
        draw_action_button(
            pm,
            texts,
            hits,
            bx,
            y,
            66.0,
            26.0,
            scale,
            "返回全部",
            true,
            HitAction::ClearTokenModelFilter,
            palette,
        );
    }
    y += 32.0;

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
        origin_x,
        y,
        content_w,
        24.0,
        7.0,
        scale,
        &sort_items,
        sort_idx,
        None,
        palette,
    );
    y += 32.0;

    let delta = state
        .m3
        .as_ref()
        .map(|m| m.token_stats.delta_tokens)
        .unwrap_or(0);
    y += render_token_kpis(
        pm, texts, sum, delta, origin_x, y, content_w, scale, palette,
    );

    y += render_model_share_card(
        pm, texts, hits, all_models, sum, ts, origin_x, y, content_w, scale, palette,
    );
    y += render_sparkline_card(
        pm, texts, hits, state, ts, origin_x, y, content_w, scale, palette,
    );

    for m in filtered {
        let focused = ts.model_filter.as_deref() == Some(m.model_key.as_str());
        let card_h = 92.0_f32;
        draw_card(
            pm,
            origin_x * scale,
            y * scale,
            content_w * scale,
            card_h * scale,
            12.0 * scale,
            hex_color(palette.card, 255),
            hex_color(
                if focused {
                    palette.accent
                } else {
                    palette.border
                },
                255,
            ),
        );
        if m.active_live {
            fill_circle(
                pm,
                (origin_x + 16.0) * scale,
                (y + 18.0) * scale,
                4.0 * scale,
                hex_color(palette.success, 255),
            );
        }
        draw_brand_icon(
            pm,
            icons,
            &m.brand_id,
            origin_x + 26.0,
            y + 10.0,
            16.0,
            scale,
            is_dark,
        );
        push_text(
            texts,
            fit_dp(&m.display_name, content_w - 200.0, 13.5),
            origin_x + 48.0,
            y + 9.0,
            content_w - 200.0,
            18.0,
            TextRole::SubheadLatin,
            13.5,
            palette.text,
        );
        let tot_str = format_tokens_compact(m.dims.total());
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
        draw_four_segment_bar(
            pm,
            origin_x + 12.0,
            y + 34.0,
            content_w - 24.0,
            6.0,
            m.dims,
            scale,
            &dim_cols,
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
        let cw = (content_w - 24.0) / 4.0;
        let items = [
            ("输入", format_tokens_compact(m.dims.input)),
            (
                "输出",
                format!(
                    "{} ({})",
                    format_tokens_compact(m.dims.total_output()),
                    format_tokens_compact(m.dims.reasoning)
                ),
            ),
            (
                "缓存读",
                format!(
                    "{} {:.0}%",
                    format_tokens_compact(m.dims.cache_read),
                    m.dims.cache_hit_rate()
                ),
            ),
            ("缓存写", format_tokens_compact(m.dims.cache_write)),
        ];
        for (ci, (k, v)) in items.iter().enumerate() {
            let cx = origin_x + 12.0 + ci as f32 * cw;
            if ci > 0 {
                stroke_line(
                    pm,
                    &[
                        (cx * scale, (well_y + 6.0) * scale),
                        (cx * scale, (well_y + 30.0) * scale),
                    ],
                    1.0,
                    hex_color(palette.seam, 255),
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
        let next_filter = if focused {
            None
        } else {
            Some(m.model_key.clone())
        };
        hits.push(HitRegion {
            x: origin_x,
            y,
            w: content_w,
            h: card_h,
            action: HitAction::SelectTokenModel(next_filter),
            tooltip: None,
        });
        y += card_h + 8.0;
    }

    if ts.source_dropdown_open {
        let opts: Vec<(String, bool, HitAction)> = TOKEN_SOURCES
            .iter()
            .map(|(id, lbl)| {
                (
                    (*lbl).to_string(),
                    ts.source_id == *id,
                    HitAction::SelectTokenSource((*id).to_string()),
                )
            })
            .collect();
        draw_fluent_select_popup(
            pm,
            texts,
            hits,
            origin_x,
            src_dd_y + 28.0,
            sel_w.max(140.0),
            scale,
            &opts,
            palette,
        );
    } else if ts.model_dropdown_open {
        let mut opts = vec![(
            "全部模型".to_string(),
            ts.model_filter.is_none(),
            HitAction::SelectTokenModel(None),
        )];
        for m in all_models {
            opts.push((
                m.display_name.clone(),
                ts.model_filter.as_deref() == Some(m.model_key.as_str()),
                HitAction::SelectTokenModel(Some(m.model_key.clone())),
            ));
        }
        draw_fluent_select_popup(
            pm,
            texts,
            hits,
            origin_x + sel_w + 6.0,
            src_dd_y + 28.0,
            sel_w.max(160.0),
            scale,
            &opts,
            palette,
        );
    }

    (y + scroll_y) - start_y
}
