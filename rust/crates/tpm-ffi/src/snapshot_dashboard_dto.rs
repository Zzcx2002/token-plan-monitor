#![forbid(unsafe_code)]

//! Direct-stream strongly-typed DTO serializers for `m3`, `m3.dashboard`,
//! `config_settings`, and `metered_prefs` (`DC-4`, `D1-P1-03`).
//! Eliminates intermediate `serde_json::Value` DOM trees in snapshot pulls.

use std::collections::BTreeMap;

use tpm_core::__serde::Serialize;
use tpm_core::runtime::state_dashboard::{
    DailyModelSourceCell, DashboardViewData, HeatmapDayCell, HeatmapTier, HeroDashboardSummary,
    HourlyModelSourceCell, HourlyPointView, MiniSparkline, ModelDictEntry, SourceDictEntry,
    WindowKpiSummary, MAX_SPARKLINE_POINTS,
};
use tpm_core::runtime::state_m3::{
    HistoryCycle, HistorySample, M3ViewData, MeteredHistoryPoint, MeteredModelRowView, TokenDims,
    TokenModelRow,
};

use crate::snapshot_dto::{agent_group_dto, non_empty_opt, AgentGroupDto};

pub(crate) fn finite_f64(v: f64) -> f64 {
    if v.is_finite() {
        v
    } else {
        0.0
    }
}

pub(crate) fn finite_f32(v: f32) -> f32 {
    if v.is_finite() {
        v
    } else {
        0.0
    }
}

pub(crate) fn finite_opt_f64(v: Option<f64>) -> Option<f64> {
    v.filter(|x| x.is_finite())
}

pub(crate) fn finite_opt_f32(v: Option<f32>) -> Option<f32> {
    v.filter(|x| x.is_finite())
}

fn format_ymd(ymd: (i32, u32, u32)) -> String {
    if ymd == (0, 0, 0) {
        String::new()
    } else {
        format!("{:04}-{:02}-{:02}", ymd.0, ymd.1, ymd.2)
    }
}

fn heatmap_tier_slug(tier: HeatmapTier) -> &'static str {
    match tier {
        HeatmapTier::BeforeCollection => "BeforeCollection",
        HeatmapTier::Zero => "Zero",
        HeatmapTier::Level1 => "Level1",
        HeatmapTier::Level2 => "Level2",
        HeatmapTier::Level3 => "Level3",
        HeatmapTier::Level4 => "Level4",
    }
}

fn spark_slice(s: &MiniSparkline) -> Vec<f32> {
    let len = usize::from(s.len).min(MAX_SPARKLINE_POINTS);
    s.points[..len].iter().copied().map(finite_f32).collect()
}

/// Strict D-28 3-category display fields (`input`, `output`, `cache_read`).
#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
pub(crate) struct TokenDims3Dto {
    pub(crate) input: u64,
    pub(crate) output: u64,
    pub(crate) cache_read: u64,
}

impl From<TokenDims> for TokenDims3Dto {
    fn from(d: TokenDims) -> Self {
        Self {
            input: d.input.saturating_add(d.cache_write),
            output: d.total_output(),
            cache_read: d.cache_read,
        }
    }
}

/// Strict D-28 3-category display fields plus total (`input`, `output`, `cache_read`, `total`).
#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
pub(crate) struct DashboardTokenDimsDto {
    input: u64,
    output: u64,
    cache_read: u64,
    total: u64,
}

impl From<TokenDims> for DashboardTokenDimsDto {
    fn from(d: TokenDims) -> Self {
        Self {
            input: d.input.saturating_add(d.cache_write),
            output: d.total_output(),
            cache_read: d.cache_read,
            total: d.total(),
        }
    }
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct UiPrefsDto<'a> {
    density: &'a str,
    palette: &'a str,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct HeroDashboardDto<'a> {
    #[serde(skip_serializing_if = "Option::is_none")]
    effective_daily_budget: Option<String>,
    today_cost: String,
    today_cache_saved: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    daily_budget_pct: Option<f32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    lowest_remaining_pct: Option<f64>,
    lowest_account_name: &'a str,
    lowest_window_label: &'a str,
    lowest_tone: &'a str,
    nearest_reset_label: &'a str,
    active_agent_count: u16,
    active_subagent_count: u16,
    total_agent_count: u16,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct WindowKpiDto {
    dims: DashboardTokenDimsDto,
    total_tokens: u64,
    requests: u64,
    cost: String,
    cache_saved_cost: String,
    cache_hit_rate_pct: f32,
    active_models: u16,
    active_sources: u16,
    #[serde(skip_serializing_if = "Option::is_none")]
    tokens_delta_pct: Option<f32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cost_delta_pct: Option<f32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cache_hit_delta_pct: Option<f32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    active_models_delta_pct: Option<f32>,
    daily_avg_cost: String,
    spark_tokens: Vec<f32>,
    spark_cost: Vec<f32>,
    spark_cache_hit: Vec<f32>,
    spark_activity: Vec<f32>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct HourlyPointDto {
    dims: DashboardTokenDimsDto,
    cost: String,
    cache_saved: String,
    requests: u64,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct HeatmapDayCellDto {
    date: String,
    total_tokens: u64,
    cost_f64: f64,
    requests: u64,
    tier: &'static str,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct ModelDictEntryDto<'a> {
    model_key: &'a str,
    display_name: &'a str,
    brand_id: &'a str,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct SourceDictEntryDto<'a> {
    source_id: &'a str,
    label: &'a str,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct DailyCellDto {
    day_offset: u8,
    source_idx: u8,
    model_idx: u16,
    requests: u32,
    dims: DashboardTokenDimsDto,
    cost_f64: f64,
    cache_saved_f64: f64,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct HourlyCellDto {
    hour: u8,
    source_idx: u8,
    model_idx: u16,
    requests: u32,
    dims: DashboardTokenDimsDto,
    cost_f64: f64,
    cache_saved_f64: f64,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
pub(crate) struct DashboardViewDto<'a> {
    ui_prefs: UiPrefsDto<'a>,
    hero: HeroDashboardDto<'a>,
    windows: Vec<WindowKpiDto>,
    today_hourly: Vec<HourlyPointDto>,
    #[serde(skip_serializing_if = "Option::is_none")]
    earliest_day: Option<String>,
    heatmap: Vec<HeatmapDayCellDto>,
    model_dict: Vec<ModelDictEntryDto<'a>>,
    source_dict: Vec<SourceDictEntryDto<'a>>,
    daily_cells: Vec<DailyCellDto>,
    hourly_cells: Vec<HourlyCellDto>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct MeteredModelRowDto<'a> {
    model_key: &'a str,
    display_name: &'a str,
    brand_id: &'a str,
    cost: String,
    tokens: u64,
    share_pct: f64,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct TokenModelRowDto<'a> {
    model_key: &'a str,
    display_name: &'a str,
    brand_id: &'a str,
    source_id: &'a str,
    source_label: &'a str,
    requests: u64,
    recent_epoch: i64,
    active_live: bool,
    dims: DashboardTokenDimsDto,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct SparklineBucketDto<'a> {
    label: &'a str,
    dims: TokenDims3Dto,
    #[serde(skip_serializing_if = "Option::is_none")]
    by_model: Option<&'a [(String, u64)]>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct TokenStatsDto<'a> {
    models: Vec<TokenModelRowDto<'a>>,
    models_by_range: Vec<Vec<TokenModelRowDto<'a>>>,
    has_windowed_models: bool,
    delta_tokens: u64,
    buckets: Vec<SparklineBucketDto<'a>>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct MeteredHistoryPointDto<'a> {
    bucket: &'a str,
    is_official: bool,
    cost: String,
    tokens: u64,
    cache_rate_pct: f64,
    dims: TokenDims3Dto,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct PlanCycleSampleDto<'a> {
    timestamp_label: &'a str,
    x_norm: f64,
    remaining_pct: f64,
    used_pct: f64,
    absolute_label: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct PlanCycleDto<'a> {
    account_id: Option<&'a str>,
    samples: Vec<PlanCycleSampleDto<'a>>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct HistoryDto<'a> {
    currency_symbol: &'a str,
    cycles: Vec<PlanCycleDto<'a>>,
    reset_marks_x: Vec<f64>,
    threshold_pct: f64,
    metered_points: Vec<MeteredHistoryPointDto<'a>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    metered_points_by_account: Option<BTreeMap<&'a str, Vec<MeteredHistoryPointDto<'a>>>>,
    metered_account_options: &'a [(String, String)],
    daily_budget: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    unit_label: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
pub(crate) struct M3ViewDto<'a> {
    agent_groups: Vec<AgentGroupDto<'a>>,
    island_group_keys: &'a [String],
    agent_summary_text: &'a str,
    agent_summary_tone: &'a str,
    metered_models: Vec<MeteredModelRowDto<'a>>,
    token_stats: TokenStatsDto<'a>,
    history: HistoryDto<'a>,
    proxy_error: Option<&'a str>,
    dashboard: DashboardViewDto<'a>,
}

fn hero_dto(h: &HeroDashboardSummary) -> HeroDashboardDto<'_> {
    HeroDashboardDto {
        effective_daily_budget: h.effective_daily_budget.map(|d| d.to_string()),
        today_cost: h.today_cost.to_string(),
        today_cache_saved: h.today_cache_saved.to_string(),
        daily_budget_pct: finite_opt_f32(h.daily_budget_pct),
        lowest_remaining_pct: finite_opt_f64(h.lowest_remaining_pct),
        lowest_account_name: &h.lowest_account_name,
        lowest_window_label: &h.lowest_window_label,
        lowest_tone: &h.lowest_tone,
        nearest_reset_label: &h.nearest_reset_label,
        active_agent_count: h.active_agent_count,
        active_subagent_count: h.active_subagent_count,
        total_agent_count: h.total_agent_count,
    }
}

fn window_kpi_dto(w: &WindowKpiSummary) -> WindowKpiDto {
    WindowKpiDto {
        dims: DashboardTokenDimsDto::from(w.dims),
        total_tokens: w.total_tokens,
        requests: w.requests,
        cost: w.cost.to_string(),
        cache_saved_cost: w.cache_saved_cost.to_string(),
        cache_hit_rate_pct: finite_f32(w.cache_hit_rate_pct),
        active_models: w.active_models,
        active_sources: w.active_sources,
        tokens_delta_pct: finite_opt_f32(w.tokens_delta_pct),
        cost_delta_pct: finite_opt_f32(w.cost_delta_pct),
        cache_hit_delta_pct: finite_opt_f32(w.cache_hit_delta_pct),
        active_models_delta_pct: finite_opt_f32(w.active_models_delta_pct),
        daily_avg_cost: w.daily_avg_cost.to_string(),
        spark_tokens: spark_slice(&w.spark_tokens),
        spark_cost: spark_slice(&w.spark_cost),
        spark_cache_hit: spark_slice(&w.spark_cache_hit),
        spark_activity: spark_slice(&w.spark_activity),
    }
}

fn hourly_point_dto(p: &HourlyPointView) -> HourlyPointDto {
    HourlyPointDto {
        dims: DashboardTokenDimsDto::from(p.dims),
        cost: p.cost.to_string(),
        cache_saved: p.cache_saved.to_string(),
        requests: p.requests,
    }
}

fn heatmap_cell_dto(c: &HeatmapDayCell) -> HeatmapDayCellDto {
    HeatmapDayCellDto {
        date: format_ymd(c.ymd),
        total_tokens: c.total_tokens,
        cost_f64: finite_f64(c.cost_f64),
        requests: c.requests,
        tier: heatmap_tier_slug(c.tier),
    }
}

fn daily_cell_dto(c: &DailyModelSourceCell) -> DailyCellDto {
    DailyCellDto {
        day_offset: c.day_offset,
        source_idx: c.source_idx,
        model_idx: c.model_idx,
        requests: c.requests,
        dims: DashboardTokenDimsDto::from(c.dims),
        cost_f64: finite_f64(c.cost_f64),
        cache_saved_f64: finite_f64(c.cache_saved_f64),
    }
}

fn hourly_cell_dto(c: &HourlyModelSourceCell) -> HourlyCellDto {
    HourlyCellDto {
        hour: c.hour,
        source_idx: c.source_idx,
        model_idx: c.model_idx,
        requests: c.requests,
        dims: DashboardTokenDimsDto::from(c.dims),
        cost_f64: finite_f64(c.cost_f64),
        cache_saved_f64: finite_f64(c.cache_saved_f64),
    }
}

pub(crate) fn dashboard_dto(d: &DashboardViewData) -> DashboardViewDto<'_> {
    DashboardViewDto {
        ui_prefs: UiPrefsDto {
            density: d.ui_prefs.density.slug(),
            palette: d.ui_prefs.palette.slug(),
        },
        hero: hero_dto(&d.hero),
        windows: d.windows.iter().map(window_kpi_dto).collect(),
        today_hourly: d.today_hourly.iter().map(hourly_point_dto).collect(),
        earliest_day: d.earliest_day.map(format_ymd).filter(|s| !s.is_empty()),
        heatmap: d.heatmap.iter().map(heatmap_cell_dto).collect(),
        model_dict: d
            .model_dict
            .iter()
            .map(|m: &ModelDictEntry| ModelDictEntryDto {
                model_key: &m.model_key,
                display_name: &m.display_name,
                brand_id: &m.brand_id,
            })
            .collect(),
        source_dict: d
            .source_dict
            .iter()
            .map(|s: &SourceDictEntry| SourceDictEntryDto {
                source_id: &s.source_id,
                label: &s.label,
            })
            .collect(),
        daily_cells: d.daily_cells.iter().map(daily_cell_dto).collect(),
        hourly_cells: d.hourly_cells.iter().map(hourly_cell_dto).collect(),
    }
}

fn metered_history_point_dto(p: &MeteredHistoryPoint) -> MeteredHistoryPointDto<'_> {
    MeteredHistoryPointDto {
        bucket: &p.bucket,
        is_official: p.is_official,
        cost: p.cost_dec.to_string(),
        tokens: p.dims.total(),
        cache_rate_pct: finite_f64(p.cache_rate_pct),
        dims: TokenDims3Dto::from(p.dims),
    }
}

fn token_model_row_dto(m: &TokenModelRow) -> TokenModelRowDto<'_> {
    TokenModelRowDto {
        model_key: &m.model_key,
        display_name: &m.display_name,
        brand_id: &m.brand_id,
        source_id: &m.source_id,
        source_label: &m.source_label,
        requests: m.requests,
        recent_epoch: m.recent_epoch,
        active_live: m.active_live,
        dims: DashboardTokenDimsDto::from(m.dims),
    }
}

pub(crate) fn m3_dto(m3: &M3ViewData) -> M3ViewDto<'_> {
    let ts = &m3.token_stats;
    let metered_models = m3
        .metered_models
        .iter()
        .map(|m: &MeteredModelRowView| MeteredModelRowDto {
            model_key: &m.model_key,
            display_name: &m.display_name,
            brand_id: &m.brand_id,
            cost: m.cost.to_string(),
            tokens: m.tokens,
            share_pct: finite_f64(m.share_pct),
        })
        .collect();
    let by_account = (!m3.history.metered_points_by_account.is_empty()).then(|| {
        m3.history
            .metered_points_by_account
            .iter()
            .map(|(k, pts)| {
                (
                    k.as_str(),
                    pts.iter().map(metered_history_point_dto).collect(),
                )
            })
            .collect()
    });
    let cycles = m3
        .history
        .cycles
        .iter()
        .map(|c: &HistoryCycle| PlanCycleDto {
            account_id: c.account_id.as_deref(),
            samples: c
                .samples
                .iter()
                .map(|s: &HistorySample| PlanCycleSampleDto {
                    timestamp_label: &s.timestamp_label,
                    x_norm: finite_f64(s.x_norm),
                    remaining_pct: finite_f64(s.remaining_pct),
                    used_pct: finite_f64(s.used_pct),
                    absolute_label: s.absolute_label.as_deref(),
                })
                .collect(),
        })
        .collect();
    let buckets = ts
        .buckets
        .iter()
        .map(|b| SparklineBucketDto {
            label: &b.label,
            dims: TokenDims3Dto::from(b.dims),
            by_model: (!b.by_model.is_empty()).then_some(b.by_model.as_slice()),
        })
        .collect();
    M3ViewDto {
        agent_groups: m3.agent_groups.iter().map(agent_group_dto).collect(),
        island_group_keys: &m3.island_group_keys,
        agent_summary_text: &m3.agent_summary_text,
        agent_summary_tone: &m3.agent_summary_tone,
        metered_models,
        token_stats: TokenStatsDto {
            models: ts.models.iter().map(token_model_row_dto).collect(),
            models_by_range: ts
                .models_by_range
                .iter()
                .map(|list| list.iter().map(token_model_row_dto).collect())
                .collect(),
            has_windowed_models: ts.has_windowed_models,
            delta_tokens: ts.delta_tokens,
            buckets,
        },
        history: HistoryDto {
            currency_symbol: &m3.history.currency_symbol,
            cycles,
            reset_marks_x: m3
                .history
                .reset_marks_x
                .iter()
                .copied()
                .map(finite_f64)
                .collect(),
            threshold_pct: finite_f64(m3.history.threshold_pct),
            metered_points: m3
                .history
                .metered_points
                .iter()
                .map(metered_history_point_dto)
                .collect(),
            metered_points_by_account: by_account,
            metered_account_options: &m3.history.metered_account_options,
            daily_budget: finite_opt_f64(m3.history.daily_budget),
            unit_label: non_empty_opt(Some(m3.history.unit_label.as_str())),
        },
        proxy_error: m3.proxy_error.as_deref(),
        dashboard: dashboard_dto(&m3.dashboard),
    }
}
