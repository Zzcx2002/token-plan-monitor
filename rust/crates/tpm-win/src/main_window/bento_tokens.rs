#![forbid(unsafe_code)]

//! Wave R11 Token Stats Bento dashboard (`D-55a`): 4 KPI tiles with sparklines,
//! `62% / 38%` trend + share split, volatile cross-filter bar, attribution table,
//! preserved summary/CSV export, and default-collapsed 12-week heatmap.

use rust_decimal::Decimal;
use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_heatmap::render_bento_heatmap_with_currency;
use crate::main_window::bento_tokens_kpi::render_kpi_grid;
use crate::main_window::bento_tokens_share::{display_label_for_key, render_bento_share_card};
use crate::main_window::bento_tokens_table::render_attribution_card;
use crate::main_window::bento_tokens_trend::{
    build_trend_buckets, render_bento_trend, TrendBucket, TREND_CARD_H_DP,
};
use crate::main_window::controls::{
    fit_dp, format_tokens_compact, push_text, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::render::brand_icons::BrandIconPool;
use crate::state::ViewState;
use crate::state_dashboard::{DashboardViewData, MiniSparkline};
use crate::state_m3::{TokenDims, TokenRange};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const KPI_GAP_DP: f32 = 10.0;
pub(crate) const SPLIT_GAP_DP: f32 = 12.0;
pub(crate) const KPI_CARD_H_DP: f32 = 116.0;
pub(crate) const KPI_COLS_MIN_W_DP: f32 = 640.0;
pub(crate) const KPI_2COL_MIN_W_DP: f32 = 480.0;
pub(crate) const SPLIT_2COL_MIN_W_DP: f32 = 700.0;

#[inline]
pub(crate) fn kpi_cols(content_w: f32) -> usize {
    if content_w >= KPI_COLS_MIN_W_DP {
        4
    } else if content_w >= KPI_2COL_MIN_W_DP {
        2
    } else {
        1
    }
}

#[inline]
pub(crate) fn split_62_38(content_w: f32) -> (f32, f32) {
    if content_w >= SPLIT_2COL_MIN_W_DP {
        let lw = ((content_w - SPLIT_GAP_DP) * 0.62).max(1.0);
        (lw, (content_w - SPLIT_GAP_DP - lw).max(1.0))
    } else {
        (content_w, content_w)
    }
}

pub(crate) fn format_delta_label(delta: Option<f32>) -> String {
    match delta.filter(|d| d.is_finite()) {
        Some(d) => format!("{:+.1}%", d),
        None => "—".to_string(),
    }
}

pub(crate) fn spark_total_segments(sparks: &[MiniSparkline]) -> usize {
    sparks
        .iter()
        .map(|s| usize::from(s.len).saturating_sub(1))
        .sum()
}

pub(crate) fn row_dims(dims: TokenDims, ts: &TokensTabState, key: &str) -> TokenDims {
    if ts.range != TokenRange::Session || ts.session_baseline.is_empty() {
        return dims;
    }
    let b = ts.session_baseline.get(key).copied().unwrap_or_default();
    TokenDims {
        input: dims.input.saturating_sub(b.input),
        cache_read: dims.cache_read.saturating_sub(b.cache_read),
        cache_write: dims.cache_write.saturating_sub(b.cache_write),
        pure_output: dims.pure_output.saturating_sub(b.pure_output),
        reasoning: dims.reasoning.saturating_sub(b.reasoning),
    }
}

fn add_dims(acc: &mut TokenDims, d: TokenDims) {
    acc.input = acc.input.saturating_add(d.input);
    acc.cache_read = acc.cache_read.saturating_add(d.cache_read);
    acc.cache_write = acc.cache_write.saturating_add(d.cache_write);
    acc.pure_output = acc.pure_output.saturating_add(d.pure_output);
    acc.reasoning = acc.reasoning.saturating_add(d.reasoning);
}

fn decimal_from_f64(v: f64) -> Decimal {
    if v.is_finite() {
        format!("{v:.4}").parse::<Decimal>().unwrap_or_default()
    } else {
        Decimal::ZERO
    }
}

#[derive(Debug, Clone)]
pub(crate) struct KpiTileData {
    pub title: &'static str,
    pub value: String,
    pub delta: String,
    pub has_delta: bool,
    pub sub: String,
    pub sub_compact: Option<String>,
    pub spark: MiniSparkline,
}

pub(crate) fn build_kpi_tiles(
    state: &ViewState,
    ts: &TokensTabState,
    dash: &DashboardViewData,
    trend: &[TrendBucket],
) -> [KpiTileData; 4] {
    let wi = match ts.range {
        TokenRange::Today => Some(0),
        TokenRange::Days7 => Some(1),
        TokenRange::Days30 => Some(2),
        TokenRange::Days90 => Some(3),
        TokenRange::Session => None,
    };
    let win = wi.and_then(|i| dash.windows.get(i));
    let filtered = state
        .m3
        .as_ref()
        .map(|m| ts.filtered_models_for_stats(&m.token_stats))
        .unwrap_or_default();
    let filtered_active =
        ts.model_filter.is_some() || (!ts.source_id.is_empty() && ts.source_id != "all");

    let mut sum_dims = TokenDims::default();
    let mut sum_req = 0u64;
    for r in &filtered {
        add_dims(&mut sum_dims, row_dims(r.dims, ts, &r.model_key));
        sum_req = sum_req.saturating_add(r.requests);
    }

    let total_tokens = if !filtered_active {
        if let Some(w) = win.filter(|w| w.total_tokens > 0) {
            w.total_tokens
        } else if sum_dims.total() > 0 {
            sum_dims.total()
        } else {
            win.map(|w| w.total_tokens).unwrap_or(0)
        }
    } else {
        sum_dims.total()
    };
    let dims_for_hit = if total_tokens > 0
        && sum_dims.total() > 0
        && (filtered_active || win.is_none_or(|w| w.total_tokens == 0))
    {
        sum_dims
    } else {
        win.map(|w| w.dims).unwrap_or(sum_dims)
    };
    let hit_rate = dims_for_hit.cache_hit_rate();

    let cross = dash.cross_filter(ts.range, &ts.source_id, ts.model_filter.as_deref());
    let cost = if !filtered_active {
        win.map(|w| w.cost).unwrap_or_default()
    } else if cross.cost_f64 > 0.0 {
        decimal_from_f64(cross.cost_f64)
    } else {
        Decimal::ZERO
    };
    let requests = if !filtered_active {
        let wr = win.map(|w| w.requests).unwrap_or(0);
        if wr > 0 {
            wr
        } else {
            sum_req
        }
    } else if sum_req > 0 {
        sum_req
    } else {
        cross.requests
    };

    let (active_models, active_sources) =
        if !filtered_active && win.is_some_and(|w| w.active_models > 0) {
            (
                usize::from(win.map(|w| w.active_models).unwrap_or(0)),
                usize::from(win.map(|w| w.active_sources).unwrap_or(0)),
            )
        } else {
            let mut srcs: Vec<&str> = filtered.iter().map(|r| r.source_id.as_str()).collect();
            srcs.sort_unstable();
            srcs.dedup();
            (filtered.len(), srcs.len())
        };

    let delta_of = |d: Option<f32>| {
        if filtered_active || ts.range == TokenRange::Session {
            None
        } else {
            d.filter(|v| v.is_finite())
        }
    };
    let d_tok = delta_of(win.and_then(|w| w.tokens_delta_pct));
    let d_cost = delta_of(win.and_then(|w| w.cost_delta_pct));
    let d_hit = delta_of(win.and_then(|w| w.cache_hit_delta_pct));
    let d_mod = delta_of(win.and_then(|w| w.active_models_delta_pct));

    let trend_totals: Vec<f64> = trend.iter().map(|b| b.total() as f64).collect();
    let spark_of = |primary: Option<MiniSparkline>, fallback: &MiniSparkline| {
        if filtered_active {
            *fallback
        } else {
            primary.filter(|s| s.len >= 2).unwrap_or(*fallback)
        }
    };
    let trend_spark = MiniSparkline::from_raw(&trend_totals);
    let cost_spark_fallback = if cross.series_len >= 2 {
        MiniSparkline::from_raw(&cross.series_cost[..usize::from(cross.series_len)])
    } else {
        trend_spark
    };
    let cache_spark_fallback = if filtered_active {
        trend_spark
    } else {
        win.map(|w| w.spark_activity).unwrap_or_default()
    };

    let sym = state.metered.currency_symbol.as_str();
    let fmt_cost = |val: Decimal| {
        crate::main_window::tab_tokens::chart_axis::format_display_cost_with_rate(
            val,
            sym,
            ts.currency_usd,
            false,
            state.metered.usd_to_cny_rate,
        )
    };
    let cost_sub = if filtered_active {
        if let Some(b) = dash
            .hero
            .effective_daily_budget
            .filter(|b| *b > Decimal::ZERO)
        {
            use rust_decimal::prelude::ToPrimitive;
            let p = ((cost / b) * Decimal::from(100))
                .to_f64()
                .unwrap_or(0.0)
                .clamp(0.0, 999.9);
            format!("占日预算 {p:.1}%")
        } else {
            "当前筛选估算".to_string()
        }
    } else if let Some(p) = dash.hero.daily_budget_pct.filter(|p| p.is_finite()) {
        format!("日预算已用 {p:.1}%")
    } else if win.is_some_and(|w| w.daily_avg_cost > Decimal::ZERO) {
        let avg = win.map(|w| w.daily_avg_cost).unwrap_or_default();
        format!("日均 {}", fmt_cost(avg))
    } else {
        "日预算未设置".to_string()
    };
    let saved_cost = if filtered_active {
        decimal_from_f64(cross.cache_saved_f64)
    } else {
        win.map(|w| w.cache_saved_cost)
            .filter(|c| *c > Decimal::ZERO)
            .unwrap_or_else(|| decimal_from_f64(cross.cache_saved_f64))
    };
    let avg_tok_sub = match total_tokens.checked_div(requests) {
        Some(avg) => format!("均值 {} / 请求 · {requests} 次", format_tokens_compact(avg)),
        None => "0 次请求".to_string(),
    };
    let peak_label = trend
        .iter()
        .max_by_key(|b| b.total())
        .filter(|b| b.total() > 0)
        .map(|b| b.label.as_str());
    let active_sub = match peak_label {
        Some(lbl) => format!("峰值 {lbl} · 去重统计"),
        None => "当前范围去重统计".to_string(),
    };

    [
        KpiTileData {
            title: "总 Token",
            value: format_tokens_compact(total_tokens),
            delta: format_delta_label(d_tok),
            has_delta: d_tok.is_some(),
            sub: avg_tok_sub,
            sub_compact: None,
            spark: spark_of(win.map(|w| w.spark_tokens), &trend_spark),
        },
        KpiTileData {
            title: "估算花费",
            value: fmt_cost(cost),
            delta: format_delta_label(d_cost),
            has_delta: d_cost.is_some(),
            sub: cost_sub,
            sub_compact: None,
            spark: spark_of(win.map(|w| w.spark_cost), &cost_spark_fallback),
        },
        KpiTileData {
            title: "缓存命中率",
            value: format!("{hit_rate:.1}%"),
            delta: format_delta_label(d_hit),
            has_delta: d_hit.is_some(),
            sub: format!(
                "缓存读 {} · 节省 {}",
                format_tokens_compact(dims_for_hit.cache_read),
                fmt_cost(saved_cost)
            ),
            sub_compact: Some(format!(
                "读 {} · 省 {}",
                format_tokens_compact(dims_for_hit.cache_read),
                fmt_cost(saved_cost)
            )),
            spark: spark_of(win.map(|w| w.spark_cache_hit), &cache_spark_fallback),
        },
        KpiTileData {
            title: "活跃模型 / 来源",
            value: format!("{active_models} / {active_sources}"),
            delta: format_delta_label(d_mod),
            has_delta: d_mod.is_some(),
            sub: active_sub,
            sub_compact: None,
            spark: spark_of(win.map(|w| w.spark_activity), &trend_spark),
        },
    ]
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_bento_tokens(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ts: &TokensTabState,
    _icons: &BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    _start_y: f32,
    _viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let default_dash = DashboardViewData::default();
    let dash = state
        .m3
        .as_ref()
        .map(|m| &m.dashboard)
        .unwrap_or(&default_dash);
    let pid = dash.ui_prefs.palette;
    let default_stats = crate::state_m3::TokenStatsViewData::default();
    let stats = state
        .m3
        .as_ref()
        .map(|m| &m.token_stats)
        .unwrap_or(&default_stats);

    let trend = build_trend_buckets(dash, ts, stats);
    let tiles = build_kpi_tiles(state, ts, dash, &trend);
    let kpi_start = texts.len();
    y = render_kpi_grid(
        pm, texts, hits, ts, &tiles, origin_x, y, content_w, scale, is_dark, pid, palette,
    );
    crate::main_window::tab_tokens::apply_numeric_pulse(
        &mut texts[kpi_start..],
        palette.accent,
        crate::main_window::anim_keys::frame_refresh_pulse(),
    );

    let (lw, rw) = split_62_38(content_w);
    if content_w >= SPLIT_2COL_MIN_W_DP {
        render_bento_trend(
            pm,
            texts,
            hits,
            &trend,
            origin_x,
            y,
            lw,
            scale,
            is_dark,
            pid,
            palette,
            ts.hover_x_dp,
            ts.range,
        );
        render_bento_share_card(
            pm,
            texts,
            hits,
            state,
            dash,
            ts,
            origin_x + lw + SPLIT_GAP_DP,
            y,
            rw,
            scale,
            is_dark,
            pid,
            palette,
        );
        y += TREND_CARD_H_DP + SPLIT_GAP_DP;
    } else {
        y = render_bento_trend(
            pm,
            texts,
            hits,
            &trend,
            origin_x,
            y,
            lw,
            scale,
            is_dark,
            pid,
            palette,
            ts.hover_x_dp,
            ts.range,
        ) + 10.0;
        y = render_bento_share_card(
            pm, texts, hits, state, dash, ts, origin_x, y, rw, scale, is_dark, pid, palette,
        ) + SPLIT_GAP_DP;
    }

    if let Some(key) = ts.model_filter.as_deref() {
        let label = display_label_for_key(state, dash, key);
        push_text(
            texts,
            "交叉筛选：",
            origin_x + 2.0,
            y + 5.0,
            68.0,
            17.0,
            TextRole::BodyMedium,
            11.0,
            palette.accent_link,
        );
        push_text(
            texts,
            fit_dp(
                &format!("{label} · 再次点击对应项或顶部“返回全部”取消"),
                (content_w - 76.0).max(40.0),
                11.0,
            ),
            origin_x + 68.0,
            y + 5.0,
            (content_w - 76.0).max(40.0),
            17.0,
            TextRole::Body,
            11.0,
            palette.text,
        );
    } else {
        push_text(
            texts,
            "点击占比项或下方明细行可交叉筛选，再次点击取消",
            origin_x + 2.0,
            y + 6.0,
            (content_w - 20.0).max(60.0),
            16.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
    }
    y += 32.0;

    y = render_attribution_card(
        pm, texts, hits, state, ts, origin_x, y, content_w, scale, is_dark, pid, palette,
    );

    render_bento_heatmap_with_currency(
        pm,
        texts,
        hits,
        dash,
        ts.heatmap_expanded,
        ts.hover_heatmap_idx,
        Some(&ts.heatmap_grid_origin),
        origin_x,
        y,
        content_w,
        is_dark,
        scale,
        palette,
        &state.metered.currency_symbol,
        ts.currency_usd,
        state.metered.usd_to_cny_rate,
    )
}
