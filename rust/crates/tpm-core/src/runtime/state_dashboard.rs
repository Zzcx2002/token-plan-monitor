#![forbid(unsafe_code)]

//! Wave R11 Bento dashboard view models, persisted UI preferences (`appearance.extra`),
//! period-over-period delta math, and bounded sparse cross-filter tables.
//! Strictly zero SQLite/I/O dependencies.

use crate::schema::config::AppearancePreferences;
use rust_decimal::prelude::ToPrimitive;
use rust_decimal::Decimal;

use crate::runtime::state::{AgentRowView, PlanAccountView};
use crate::runtime::state_m3::{AgentGroupView, TokenDims, TokenRange};

pub const BENTO_MIN_CONTENT_W_DP: f32 = 580.0;
pub const MAX_SPARKLINE_POINTS: usize = 24;
pub const HEATMAP_DAYS: usize = 84;
pub const MAX_DASHBOARD_MODELS: usize = 32;
pub const MAX_MODEL_DICT: usize = 64;
pub const MAX_SOURCE_DICT: usize = 16;
pub const MAX_DAILY_CELLS: usize = 2048;
pub const MAX_HOURLY_CELLS: usize = 512;
pub const OTHER_MODEL_KEY: &str = "__other__";
pub const PREF_KEY_DASHBOARD_DENSITY: &str = "dashboard_density";
pub const PREF_KEY_COLOR_PALETTE: &str = "color_palette";

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Hash)]
pub enum DashboardDensity {
    #[default]
    Bento,
    Classic,
}

impl DashboardDensity {
    pub fn from_slug(raw: Option<&str>) -> Self {
        match raw.map(str::trim) {
            Some(s) if s.eq_ignore_ascii_case("classic") => Self::Classic,
            _ => Self::Bento,
        }
    }
    #[allow(dead_code)] // Wired in Wave R11 Stage 2
    pub const fn slug(self) -> &'static str {
        match self {
            Self::Bento => "bento",
            Self::Classic => "classic",
        }
    }
    #[allow(dead_code)] // Wired in Wave R11 Stage 2
    pub const fn label(self) -> &'static str {
        match self {
            Self::Bento => "Bento 看板",
            Self::Classic => "经典单列",
        }
    }
    /// Derive effective layout without mutating the persisted density preference.
    #[allow(dead_code)] // Wired in Wave R11 Stage 2
    pub fn effective_bento(self, content_w_dp: f32) -> bool {
        self == Self::Bento && content_w_dp >= BENTO_MIN_CONTENT_W_DP
    }
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Hash)]
pub enum PaletteId {
    #[default]
    Blue,
    Graphite,
    Indigo,
    Teal,
    Warm,
    Hc,
}

impl PaletteId {
    #[allow(dead_code)] // Wired in Wave R11 Stage 2 and tests
    pub const ALL: [Self; 6] = [
        Self::Blue,
        Self::Graphite,
        Self::Indigo,
        Self::Teal,
        Self::Warm,
        Self::Hc,
    ];
    pub fn from_slug(raw: Option<&str>) -> Self {
        match raw.map(str::trim) {
            Some(s) if s.eq_ignore_ascii_case("graphite") => Self::Graphite,
            Some(s) if s.eq_ignore_ascii_case("indigo") => Self::Indigo,
            Some(s) if s.eq_ignore_ascii_case("teal") => Self::Teal,
            Some(s) if s.eq_ignore_ascii_case("warm") => Self::Warm,
            Some(s) if s.eq_ignore_ascii_case("hc") => Self::Hc,
            _ => Self::Blue,
        }
    }
    #[allow(dead_code)] // Wired in Wave R11 Stage 2
    pub const fn slug(self) -> &'static str {
        match self {
            Self::Blue => "blue",
            Self::Graphite => "graphite",
            Self::Indigo => "indigo",
            Self::Teal => "teal",
            Self::Warm => "warm",
            Self::Hc => "hc",
        }
    }
    #[allow(dead_code)] // Wired in Wave R11 Stage 2
    pub const fn label(self) -> &'static str {
        match self {
            Self::Blue => "晴空蓝（默认）",
            Self::Graphite => "石墨极简",
            Self::Indigo => "靛蓝星夜",
            Self::Teal => "松林青碧",
            Self::Warm => "暖砂墨绿",
            Self::Hc => "无障碍高对比",
        }
    }
    pub const fn index(self) -> usize {
        match self {
            Self::Blue => 0,
            Self::Graphite => 1,
            Self::Indigo => 2,
            Self::Teal => 3,
            Self::Warm => 4,
            Self::Hc => 5,
        }
    }
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct DashboardUiPrefs {
    pub density: DashboardDensity,
    pub palette: PaletteId,
}

impl DashboardUiPrefs {
    pub fn from_appearance(appearance: &AppearancePreferences) -> Self {
        let density_raw = appearance
            .extra
            .get(PREF_KEY_DASHBOARD_DENSITY)
            .and_then(serde_json::Value::as_str);
        let palette_raw = appearance
            .extra
            .get(PREF_KEY_COLOR_PALETTE)
            .and_then(serde_json::Value::as_str);
        Self {
            density: DashboardDensity::from_slug(density_raw),
            palette: PaletteId::from_slug(palette_raw),
        }
    }
}

/// Strictly returns `None` when prior coverage is missing, values are non-finite,
/// or `prev <= 0.0` so UI renders a muted em-dash instead of fabricated percentages.
pub fn compute_period_delta_pct(cur: f64, prev: f64, has_prev_coverage: bool) -> Option<f32> {
    if !has_prev_coverage || !cur.is_finite() || !prev.is_finite() || prev <= 0.0 {
        return None;
    }
    let pct = ((cur - prev) / prev) * 100.0;
    pct.is_finite().then_some(pct as f32)
}

#[allow(dead_code)] // Wired in Wave R11 Stage 2
pub fn compute_window_delta_pct(
    range: TokenRange,
    cur: f64,
    prev: f64,
    has_prev_coverage: bool,
) -> Option<f32> {
    if range == TokenRange::Session {
        return None;
    }
    compute_period_delta_pct(cur, prev, has_prev_coverage)
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MiniSparkline {
    pub points: [f32; MAX_SPARKLINE_POINTS],
    pub len: u8,
}

impl Default for MiniSparkline {
    fn default() -> Self {
        Self {
            points: [0.0; MAX_SPARKLINE_POINTS],
            len: 0,
        }
    }
}

impl MiniSparkline {
    pub fn from_raw(values: &[f64]) -> Self {
        if values.is_empty() {
            return Self::default();
        }
        let mut binned = [0.0_f64; MAX_SPARKLINE_POINTS];
        let out_len = values.len().min(MAX_SPARKLINE_POINTS);
        if values.len() <= MAX_SPARKLINE_POINTS {
            for (i, &v) in values.iter().enumerate() {
                binned[i] = if v.is_finite() && v > 0.0 { v } else { 0.0 };
            }
        } else {
            let n = values.len();
            for (i, slot) in binned.iter_mut().enumerate().take(out_len) {
                let start = (i * n) / out_len;
                let end = (((i + 1) * n) / out_len).max(start + 1).min(n);
                let mut sum = 0.0_f64;
                for &v in &values[start..end] {
                    if v.is_finite() && v > 0.0 {
                        sum += v;
                    }
                }
                *slot = sum / (end - start) as f64;
            }
        }
        let max_v = binned[..out_len]
            .iter()
            .copied()
            .fold(0.0_f64, |acc, v| acc.max(v));
        let mut points = [0.0_f32; MAX_SPARKLINE_POINTS];
        if max_v > 0.0 {
            for i in 0..out_len {
                points[i] = (binned[i] / max_v).clamp(0.0, 1.0) as f32;
            }
        }
        Self {
            points,
            len: out_len as u8,
        }
    }
}

#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct HourlyPointView {
    pub dims: TokenDims,
    pub cost: Decimal,
    pub cache_saved: Decimal,
    pub requests: u64,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct WindowKpiSummary {
    pub dims: TokenDims,
    pub total_tokens: u64,
    pub requests: u64,
    pub cost: Decimal,
    pub cache_saved_cost: Decimal,
    pub cache_hit_rate_pct: f32,
    pub active_models: u16,
    pub active_sources: u16,
    pub tokens_delta_pct: Option<f32>,
    pub cost_delta_pct: Option<f32>,
    pub cache_hit_delta_pct: Option<f32>,
    pub active_models_delta_pct: Option<f32>,
    pub daily_avg_cost: Decimal,
    pub spark_tokens: MiniSparkline,
    pub spark_cost: MiniSparkline,
    pub spark_cache_hit: MiniSparkline,
    pub spark_activity: MiniSparkline,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum HeatmapTier {
    #[default]
    BeforeCollection,
    Zero,
    Level1,
    Level2,
    Level3,
    Level4,
}

#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct HeatmapDayCell {
    pub ymd: (i32, u32, u32),
    pub total_tokens: u64,
    pub cost_f64: f64,
    pub requests: u64,
    pub tier: HeatmapTier,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct HeroDashboardSummary {
    pub effective_daily_budget: Option<Decimal>,
    pub today_cost: Decimal,
    pub today_cache_saved: Decimal,
    pub daily_budget_pct: Option<f32>,
    pub lowest_remaining_pct: Option<f64>,
    pub lowest_account_name: String,
    pub lowest_window_label: String,
    pub lowest_tone: String,
    pub nearest_reset_label: String,
    pub active_agent_count: u16,
    pub active_subagent_count: u16,
    pub total_agent_count: u16,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ModelDictEntry {
    pub model_key: String,
    pub display_name: String,
    pub brand_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SourceDictEntry {
    pub source_id: String,
    pub label: String,
}

/// Exact 64-byte sparse daily cross-filter cell.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct DailyModelSourceCell {
    pub day_offset: u8,
    pub source_idx: u8,
    pub model_idx: u16,
    pub requests: u32,
    pub dims: TokenDims,
    pub cost_f64: f64,
    pub cache_saved_f64: f64,
}

/// Exact 64-byte sparse hourly cross-filter cell for Today (0..24h).
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct HourlyModelSourceCell {
    pub hour: u8,
    pub source_idx: u8,
    pub model_idx: u16,
    pub requests: u32,
    pub dims: TokenDims,
    pub cost_f64: f64,
    pub cache_saved_f64: f64,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct CrossFilterResult {
    pub dims: TokenDims,
    pub requests: u64,
    pub cost_f64: f64,
    pub cache_saved_f64: f64,
    pub cache_hit_rate_pct: f32,
    pub series_tokens: [u64; MAX_SPARKLINE_POINTS],
    pub series_cost: [f64; MAX_SPARKLINE_POINTS],
    pub series_len: u8,
    pub spark_tokens: MiniSparkline,
    pub by_model: Vec<(u16, u64, f64)>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct DashboardViewData {
    pub ui_prefs: DashboardUiPrefs,
    pub hero: HeroDashboardSummary,
    pub windows: [WindowKpiSummary; 4],
    pub today_hourly: [HourlyPointView; 24],
    pub earliest_day: Option<(i32, u32, u32)>,
    pub heatmap: [HeatmapDayCell; HEATMAP_DAYS],
    pub model_dict: Vec<ModelDictEntry>,
    pub source_dict: Vec<SourceDictEntry>,
    pub daily_cells: Vec<DailyModelSourceCell>,
    pub hourly_cells: Vec<HourlyModelSourceCell>,
}

impl Default for DashboardViewData {
    fn default() -> Self {
        Self {
            ui_prefs: DashboardUiPrefs::default(),
            hero: HeroDashboardSummary::default(),
            windows: std::array::from_fn(|_| WindowKpiSummary::default()),
            today_hourly: [HourlyPointView::default(); 24],
            earliest_day: None,
            heatmap: [HeatmapDayCell::default(); HEATMAP_DAYS],
            model_dict: Vec::new(),
            source_dict: Vec::new(),
            daily_cells: Vec::new(),
            hourly_cells: Vec::new(),
        }
    }
}

fn add_dims(dst: &mut TokenDims, src: TokenDims) {
    dst.input = dst.input.saturating_add(src.input);
    dst.cache_read = dst.cache_read.saturating_add(src.cache_read);
    dst.cache_write = dst.cache_write.saturating_add(src.cache_write);
    dst.pure_output = dst.pure_output.saturating_add(src.pure_output);
    dst.reasoning = dst.reasoning.saturating_add(src.reasoning);
}

impl DashboardViewData {
    pub fn from_appearance(appearance: &AppearancePreferences) -> Self {
        Self {
            ui_prefs: DashboardUiPrefs::from_appearance(appearance),
            ..Self::default()
        }
    }

    #[allow(dead_code)] // Wired in Wave R11 Stage 2
    pub fn effective_bento(&self, content_w_dp: f32) -> bool {
        self.ui_prefs.density.effective_bento(content_w_dp)
    }

    pub fn populate_hero_runtime(
        &mut self,
        accounts: &[PlanAccountView],
        groups: &[AgentGroupView],
        agents: &[AgentRowView],
    ) {
        let mut lowest: Option<(f64, &str, &str, &str)> = None;
        let mut nearest_reset = String::new();
        for acc in accounts {
            for w in &acc.windows {
                let rem = (100.0 - w.used_percent).clamp(0.0, 100.0);
                if lowest.is_none_or(|(cur, _, _, _)| rem < cur) {
                    lowest = Some((rem, &acc.name, &w.label, &w.tone));
                }
                let rl = w.reset_label.trim();
                if nearest_reset.is_empty() && !rl.is_empty() && rl != "—" {
                    nearest_reset = rl.to_string();
                }
            }
        }
        if let Some((rem, name, win, tone)) = lowest {
            self.hero.lowest_remaining_pct = Some(rem);
            self.hero.lowest_account_name = name.to_string();
            self.hero.lowest_window_label = win.to_string();
            self.hero.lowest_tone = tone.to_string();
        } else {
            self.hero.lowest_remaining_pct = None;
            self.hero.lowest_account_name.clear();
            self.hero.lowest_window_label.clear();
            self.hero.lowest_tone = "unconfigured".to_string();
        }
        self.hero.nearest_reset_label = nearest_reset;

        let (mut active_parents, mut active_subs, mut total) = (0usize, 0usize, 0usize);
        if !groups.is_empty() {
            for g in groups {
                if !g.is_orphan {
                    total += 1;
                    if g.parent.phase.is_pulsing() {
                        active_parents += 1;
                    }
                }
                for s in &g.subagents {
                    total += 1;
                    if s.phase.is_pulsing() {
                        active_subs += 1;
                    }
                }
            }
        } else {
            for a in agents {
                total += 1;
                if a.phase.is_pulsing() {
                    if a.is_subagent {
                        active_subs += 1;
                    } else {
                        active_parents += 1;
                    }
                }
            }
        }
        self.hero.active_agent_count = active_parents.min(u16::MAX as usize) as u16;
        self.hero.active_subagent_count = active_subs.min(u16::MAX as usize) as u16;
        self.hero.total_agent_count = total.min(u16::MAX as usize) as u16;
        if let (Some(b), Some(bf)) = (
            self.hero.effective_daily_budget,
            self.hero.effective_daily_budget.and_then(|d| d.to_f64()),
        ) {
            if b > Decimal::ZERO && bf > 0.0 {
                let pct = self.hero.today_cost.to_f64().unwrap_or(0.0) / bf * 100.0;
                self.hero.daily_budget_pct = pct.is_finite().then_some(pct as f32);
            }
        }
    }

    /// Pure-memory linear scan cross-filter (`< 0.03 ms` at hard-capped 2048 cells).
    #[allow(dead_code)] // Wired in Wave R11 Stage 2
    pub fn cross_filter(
        &self,
        range: TokenRange,
        source_id: &str,
        model_key: Option<&str>,
    ) -> CrossFilterResult {
        let mut res = CrossFilterResult::default();
        if range == TokenRange::Session {
            return res;
        }
        let src_match = if source_id.is_empty() || source_id == "all" {
            None
        } else {
            match self
                .source_dict
                .iter()
                .position(|s| s.source_id == source_id)
            {
                Some(i) => Some(i as u8),
                None => return res,
            }
        };
        let model_match = match model_key.filter(|k| !k.is_empty()) {
            None => None,
            Some(k) => match self.model_dict.iter().position(|m| m.model_key == k) {
                Some(i) => Some(i as u16),
                None => return res,
            },
        };

        let mut model_totals: std::collections::BTreeMap<u16, (u64, f64)> =
            std::collections::BTreeMap::new();
        let mut accum =
            |bucket_idx: usize, m_idx: u16, req: u32, dims: TokenDims, cost: f64, saved: f64| {
                add_dims(&mut res.dims, dims);
                let tok = dims.total();
                res.requests = res.requests.saturating_add(u64::from(req));
                let safe_cost = if cost.is_finite() { cost } else { 0.0 };
                let safe_saved = if saved.is_finite() { saved } else { 0.0 };
                res.cost_f64 += safe_cost;
                res.cache_saved_f64 += safe_saved;
                let b = bucket_idx.min(MAX_SPARKLINE_POINTS - 1);
                res.series_tokens[b] = res.series_tokens[b].saturating_add(tok);
                res.series_cost[b] += safe_cost;
                let entry = model_totals.entry(m_idx).or_insert((0, 0.0));
                entry.0 = entry.0.saturating_add(tok);
                entry.1 += safe_cost;
            };

        if range == TokenRange::Today {
            res.series_len = 24;
            for c in &self.hourly_cells {
                if src_match.is_some_and(|s| c.source_idx != s)
                    || model_match.is_some_and(|m| c.model_idx != m)
                {
                    continue;
                }
                accum(
                    usize::from(c.hour.min(23)),
                    c.model_idx,
                    c.requests,
                    c.dims,
                    c.cost_f64,
                    c.cache_saved_f64,
                );
            }
        } else {
            let span: usize = match range {
                TokenRange::Days7 => 7,
                TokenRange::Days30 => 30,
                TokenRange::Days90 => 90,
                TokenRange::Session | TokenRange::Today => 1,
            };
            let series_len = span.min(MAX_SPARKLINE_POINTS);
            res.series_len = series_len as u8;
            for c in &self.daily_cells {
                let off = usize::from(c.day_offset);
                if off >= span
                    || src_match.is_some_and(|s| c.source_idx != s)
                    || model_match.is_some_and(|m| c.model_idx != m)
                {
                    continue;
                }
                let chrono_idx = span - 1 - off;
                let bucket_idx = (chrono_idx * series_len) / span;
                accum(
                    bucket_idx,
                    c.model_idx,
                    c.requests,
                    c.dims,
                    c.cost_f64,
                    c.cache_saved_f64,
                );
            }
        }

        res.cache_hit_rate_pct = res.dims.cache_hit_rate() as f32;
        let raw_tok: [f64; MAX_SPARKLINE_POINTS] = res.series_tokens.map(|v| v as f64);
        res.spark_tokens = MiniSparkline::from_raw(&raw_tok[..usize::from(res.series_len)]);
        res.by_model = model_totals
            .into_iter()
            .map(|(m, (t, c))| (m, t, c))
            .collect();
        crate::small_sort::sort_by(&mut res.by_model, |a, b| {
            b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0))
        });
        res
    }
}

#[cfg(test)]
#[path = "state_dashboard_tests.rs"]
mod tests;
