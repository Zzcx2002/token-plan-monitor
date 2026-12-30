#![forbid(unsafe_code)]

//! Tab 2 (`Token 统计`) renderer (charts live in `tokens_charts.rs`).

#[path = "chart_axis.rs"]
pub(crate) mod chart_axis;

use std::time::Instant;

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{draw_inset_group_card, push_text, HitRegion, TextBufItem};
use crate::main_window::tokens_charts::{
    dim_palette, render_model_share_card, render_sparkline_card,
};
use crate::main_window::tokens_kpi::render_token_kpis;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::hex_color;
use crate::render::surface_tokens::rgba_color;
use crate::state::ViewState;
use crate::state_m3::{SparklineMode, TokenDims, TokenModelRow, TokenRange, TokenSort};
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
    pub hover_pos_dp: Option<(f32, f32)>,
    pub kpi_hover: Option<(u8, f32)>,
    pub hover_share_key: Option<String>,
    pub hover_heatmap_idx: Option<usize>,
    pub hover_table_row: Option<usize>,
    pub share_by_source: bool,
    pub table_sort_col: u8,
    pub table_sort_asc: bool,
    pub heatmap_expanded: bool,
    pub kpi_card_rects: std::cell::Cell<[[f32; 4]; 4]>,
    pub heatmap_grid_origin: std::cell::Cell<Option<(f32, f32)>>,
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
            hover_pos_dp: None,
            kpi_hover: None,
            hover_share_key: None,
            hover_heatmap_idx: None,
            hover_table_row: None,
            share_by_source: false,
            table_sort_col: 8,
            table_sort_asc: false,
            heatmap_expanded: false,
            kpi_card_rects: std::cell::Cell::new([[0.0; 4]; 4]),
            heatmap_grid_origin: std::cell::Cell::new(None),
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
        let base = (self.range == TokenRange::Session && !self.session_baseline.is_empty())
            .then_some(&self.session_baseline);
        crate::main_window::tokens_kpi::sort_token_rows_with_baseline(rows, self.sort, base);
    }

    pub fn export_csv(&self, state: &ViewState) -> String {
        let rows = state
            .m3
            .as_ref()
            .map(|m| self.filtered_models_for_stats(&m.token_stats))
            .unwrap_or_default();
        let base = (self.range == TokenRange::Session && !self.session_baseline.is_empty())
            .then_some(&self.session_baseline);
        crate::main_window::tokens_kpi::export_tokens_csv_with_baseline(&rows, base)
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

/// Subtle post-refresh numeric tint (Motion #10, 220ms linear decay, zero layout shift).
/// Returns exact `base` when `pulse_t <= 0.0` (or `NaN`); clamps `pulse_t` to `0.0..=1.0`,
/// blends RGB gently toward `accent`, and preserves `base.alpha()`.
pub(crate) fn pulse_numeric_color(base: Color, accent: Color, pulse_t: f32) -> Color {
    if pulse_t.is_nan() || pulse_t <= 0.0 {
        return base;
    }
    const MAX_TINT: f32 = 0.32;
    let w = pulse_t.clamp(0.0, 1.0) * MAX_TINT;
    let lerp = |a: f32, b: f32| (a + (b - a) * w).clamp(0.0, 1.0);
    Color::from_rgba(
        lerp(base.red(), accent.red()),
        lerp(base.green(), accent.green()),
        lerp(base.blue(), accent.blue()),
        base.alpha(),
    )
    .unwrap_or(base)
}

/// Apply `pulse_numeric_color` in-place to `Numeric` / `NumericBold` text items only,
/// preserving exact coordinates, box sizes, font sizes, and `tnum` `TextRole`.
pub(crate) fn apply_numeric_pulse(items: &mut [TextBufItem], accent_hex: &str, pulse_t: f32) {
    if pulse_t.is_nan() || pulse_t <= 0.0 {
        return;
    }
    let accent = hex_color(accent_hex, 255);
    for item in items {
        if !matches!(
            item.role,
            TextRole::Numeric | TextRole::NumericBold | TextRole::MetricHero | TextRole::MetricKpi
        ) {
            continue;
        }
        let (r, g, b) = item.rgb;
        let tinted = pulse_numeric_color(rgba_color([r, g, b, 255]), accent, pulse_t);
        item.rgb = (
            (tinted.red() * 255.0).round().clamp(0.0, 255.0) as u8,
            (tinted.green() * 255.0).round().clamp(0.0, 255.0) as u8,
            (tinted.blue() * 255.0).round().clamp(0.0, 255.0) as u8,
        );
    }
}

#[cfg(feature = "ui-snapshot")]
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
    viewport_bottom: f32,
    scroll_y: f32,
    scale: f32,
    palette: &SemanticPalette,
    now: Instant,
) -> f32 {
    render_tokens_tab_with_pulse(
        pm,
        texts,
        hits,
        state,
        ts,
        icons,
        origin_x,
        start_y,
        content_w,
        viewport_bottom,
        scroll_y,
        scale,
        palette,
        now,
        0.0,
    )
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_tokens_tab_with_pulse(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ts: &TokensTabState,
    icons: &BrandIconPool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_bottom: f32,
    scroll_y: f32,
    scale: f32,
    palette: &SemanticPalette,
    now: Instant,
    refresh_pulse_t: f32,
) -> f32 {
    let mut y = start_y - scroll_y;
    let is_dark = state.effective_is_dark();
    let empty_models: &[TokenModelRow] = &[];
    let all_models = state
        .m3
        .as_ref()
        .map(|m| m.token_stats.models.as_slice())
        .unwrap_or(empty_models);

    let density = state
        .m3
        .as_ref()
        .map(|m| m.dashboard.ui_prefs.density)
        .unwrap_or_default();
    let toolbar = crate::main_window::tokens_toolbar::render_tokens_toolbar(
        pm, texts, hits, ts, all_models, icons, is_dark, origin_x, y, content_w, scale, palette,
        now, density,
    );
    y = toolbar.y_after;

    let use_bento = density.effective_bento(content_w);
    let (origin_x, content_w) = if use_bento {
        crate::main_window::sidebar_layout::responsive_column(
            origin_x,
            content_w,
            crate::main_window::sidebar_layout::DASHBOARD_MAX_W_DP,
        )
    } else {
        (origin_x, content_w)
    };

    let next_y = if use_bento {
        let _rp = crate::main_window::anim_keys::FrameRefreshPulseGuard::enter(refresh_pulse_t);
        crate::main_window::bento_tokens::render_bento_tokens(
            pm,
            texts,
            hits,
            state,
            ts,
            icons,
            is_dark,
            origin_x,
            y,
            content_w,
            start_y,
            viewport_bottom,
            scale,
            palette,
        )
    } else {
        render_tokens_classic_body(
            pm,
            texts,
            hits,
            state,
            ts,
            icons,
            is_dark,
            origin_x,
            y,
            content_w,
            start_y,
            viewport_bottom,
            scale,
            palette,
            refresh_pulse_t,
        )
    };

    crate::main_window::tokens_toolbar::enqueue_tokens_dropdown_popup(
        pm, texts, hits, ts, all_models, icons, is_dark, origin_x, content_w, &toolbar, scale,
        palette,
    );

    (next_y + scroll_y) - start_y
}

#[allow(clippy::too_many_arguments)]
fn render_tokens_classic_body(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ts: &TokensTabState,
    icons: &BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    start_y: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
    refresh_pulse_t: f32,
) -> f32 {
    let filtered = state
        .m3
        .as_ref()
        .map(|m| ts.filtered_models_for_stats(&m.token_stats))
        .unwrap_or_default();
    let sum = subtract_baseline(&filtered, ts);
    let dim_cols = dim_palette(palette);

    let delta = state
        .m3
        .as_ref()
        .map(|m| m.token_stats.delta_tokens)
        .unwrap_or(0);
    let kpi_start = texts.len();
    y += render_token_kpis(
        pm,
        texts,
        sum,
        delta,
        origin_x,
        y,
        content_w,
        start_y,
        viewport_bottom,
        scale,
        palette,
    );
    apply_numeric_pulse(&mut texts[kpi_start..], palette.accent, refresh_pulse_t);

    y += render_model_share_card(
        pm,
        texts,
        hits,
        &filtered,
        sum,
        ts,
        icons,
        is_dark,
        origin_x,
        y,
        content_w,
        start_y,
        viewport_bottom,
        scale,
        palette,
    );
    y += render_sparkline_card(
        pm,
        texts,
        hits,
        state,
        ts,
        icons,
        is_dark,
        origin_x,
        y,
        content_w,
        start_y,
        viewport_bottom,
        scale,
        palette,
    );

    let mut card_flow = crate::render::layout_kit::VFlow::new(y, start_y - 1.0, viewport_bottom);
    if filtered.is_empty() {
        if let Some(top) = card_flow.alloc(56.0, 8.0) {
            draw_inset_group_card(pm, origin_x, top, content_w, 56.0, scale, palette);
            push_text(
                texts,
                "当前筛选范围内无 Token 用量记录",
                origin_x + 14.0,
                top + 19.0,
                content_w - 28.0,
                19.0,
                TextRole::Body,
                13.0,
                palette.muted,
            );
        }
    }

    for m in filtered {
        let Some(card_top) = card_flow.alloc(92.0, 8.0) else {
            continue;
        };
        let m_dims = if ts.range == TokenRange::Session {
            crate::main_window::tokens_charts::subtract_token_baseline(
                m.dims,
                ts.session_baseline.get(&m.model_key),
            )
        } else {
            m.dims
        };
        let focused = ts.model_filter.as_deref() == Some(m.model_key.as_str());
        let req_cost =
            chart_axis::format_scoped_model_cost(state, ts, &m.model_key, m_dims.total());
        let _ = crate::main_window::tokens_legends::render_token_model_card(
            pm, texts, hits, m, m_dims, &req_cost, focused, icons, is_dark, origin_x, card_top,
            content_w, scale, &dim_cols, palette,
        );
    }
    card_flow.y
}
