#![forbid(unsafe_code)]

//! Tab 2 (`Token 统计`) renderer (charts live in `tokens_charts.rs`).

use std::time::Instant;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_card_well, draw_fluent_select, draw_fluent_select_popup,
    draw_segmented_bar, estimate_text_width_dp, fit_dp, format_tokens_compact, push_text,
    HitAction, HitRegion, TextBufItem,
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
    pub currency_usd: bool,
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
            currency_usd: false,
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
        let mut rows = crate::main_window::tokens_kpi::filter_token_models_by_range_and_source(
            all,
            self.range,
            &self.source_id,
            self.model_filter.as_deref(),
        );
        self.sort_rows(&mut rows);
        rows
    }

    pub fn filtered_models_for_stats<'a>(
        &self,
        stats: &'a crate::state_m3::TokenStatsViewData,
    ) -> Vec<&'a TokenModelRow> {
        if !stats.has_windowed_models {
            return self.filtered_models(&stats.models);
        }
        let slice = match self.range {
            TokenRange::Today => &stats.models_by_range[0],
            TokenRange::Days7 => &stats.models_by_range[1],
            TokenRange::Days30 => &stats.models_by_range[2],
            TokenRange::Days90 => &stats.models_by_range[3],
            TokenRange::Session => &stats.models,
        };
        let mut rows = crate::main_window::tokens_kpi::filter_token_models_by_source_and_model(
            slice,
            &self.source_id,
            self.model_filter.as_deref(),
        );
        self.sort_rows(&mut rows);
        rows
    }

    fn sort_rows(&self, rows: &mut [&TokenModelRow]) {
        match self.sort {
            TokenSort::Total => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.total())),
            TokenSort::Input => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.input)),
            TokenSort::Output => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.total_output())),
            TokenSort::CacheRead => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.cache_read)),
            TokenSort::Recent => rows.sort_by_key(|a| std::cmp::Reverse(a.recent_epoch)),
        }
    }

    pub fn export_csv(&self, state: &ViewState) -> String {
        let rows = state
            .m3
            .as_ref()
            .map(|m| self.filtered_models_for_stats(&m.token_stats))
            .unwrap_or_default();
        crate::main_window::tokens_kpi::export_tokens_csv(&rows)
    }

    pub fn summary_text(&self, state: &ViewState) -> String {
        let rows = state
            .m3
            .as_ref()
            .map(|m| self.filtered_models_for_stats(&m.token_stats))
            .unwrap_or_default();
        let sum = subtract_baseline(&rows, self);
        crate::main_window::tokens_kpi::format_tokens_summary(self.range.label(), sum)
    }
}

fn subtract_baseline(rows: &[&TokenModelRow], ts: &TokensTabState) -> TokenDims {
    crate::main_window::tokens_kpi::subtract_token_baseline(
        rows,
        ts.range == TokenRange::Session,
        &ts.session_baseline,
    )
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
    let filtered = state
        .m3
        .as_ref()
        .map(|m| ts.filtered_models_for_stats(&m.token_stats))
        .unwrap_or_default();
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

    let narrow = content_w < 560.0;
    let sel_w = if narrow {
        ((content_w - 6.0) * 0.5).clamp(96.0, 220.0)
    } else {
        ((content_w - 290.0) * 0.5).clamp(96.0, 160.0)
    };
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
    if narrow {
        y += 32.0;
    }
    let mut bx = origin_x + content_w;
    bx -= 70.0;
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        70.0,
        26.0,
        scale,
        "导出 CSV",
        false,
        HitAction::ExportTokenCsv,
        palette,
    );
    bx -= 76.0;
    let copied = ts.is_copied(now);
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        70.0,
        26.0,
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
            (y + 13.0) * scale,
            9.0 * scale,
            hex_color(palette.accent, 255),
        );
    }
    bx -= 54.0;
    draw_action_button(
        pm,
        texts,
        hits,
        bx,
        y,
        48.0,
        26.0,
        scale,
        if ts.currency_usd { "USD" } else { "CNY" },
        ts.currency_usd,
        HitAction::ToggleTokenCurrency,
        palette,
    );
    y = crate::main_window::tokens_kpi::draw_token_filter_reset_buttons(
        pm, texts, hits, ts, origin_x, content_w, bx, y, scale, palette,
    );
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
        pm, texts, hits, &filtered, sum, ts, origin_x, y, content_w, scale, palette,
    );
    y += render_sparkline_card(
        pm, texts, hits, state, ts, origin_x, y, content_w, scale, palette,
    );

    if filtered.is_empty() {
        draw_card(
            pm,
            origin_x * scale,
            y * scale,
            content_w * scale,
            56.0 * scale,
            12.0 * scale,
            hex_color(palette.card, 255),
            hex_color(palette.border, 255),
        );
        push_text(
            texts,
            "当前筛选范围内无 Token 用量记录",
            origin_x + 14.0,
            y + 19.0,
            content_w - 28.0,
            18.0,
            TextRole::Body,
            12.5,
            palette.muted,
        );
        y += 64.0;
    }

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
        let icon_x = if m.active_live {
            fill_circle(
                pm,
                (origin_x + 16.0) * scale,
                (y + 18.0) * scale,
                4.0 * scale,
                hex_color(palette.success, 255),
            );
            origin_x + 26.0
        } else {
            origin_x + 12.0
        };
        draw_brand_icon(
            pm,
            icons,
            &m.brand_id,
            icon_x,
            y + 10.0,
            16.0,
            scale,
            is_dark,
        );
        let sym = if ts.currency_usd {
            "$"
        } else {
            &state.metered.currency_symbol
        };
        let req_cost = state
            .m3
            .as_ref()
            .and_then(|d| {
                d.metered_models
                    .iter()
                    .find(|mm| mm.model_key == m.model_key)
            })
            .map(|mm| format!(" · {sym}{}", mm.cost.round_dp(2)))
            .unwrap_or_default();
        push_text(
            texts,
            fit_dp(
                &format!("{} · {}次{req_cost}", m.display_name, m.requests),
                content_w - 170.0,
                13.0,
            ),
            icon_x + 22.0,
            y + 9.0,
            content_w - 170.0,
            18.0,
            TextRole::SubheadLatin,
            13.0,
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
