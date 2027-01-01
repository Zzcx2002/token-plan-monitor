#![forbid(unsafe_code)]

//! M3-A view models for the 4-Tab Main Window, Overview groups/breakdown,
//! Token Stats charts, and History charts/virtualized table.

use rust_decimal::Decimal;

use crate::runtime::state::{AgentPhase, AgentRowView};

pub const MAIN_INITIAL_WIDTH_DP: f64 = 920.0;
pub const MAIN_INITIAL_HEIGHT_DP: f64 = 640.0;

pub const POPUP_MAX_DEFAULT_GROUPS: usize = 24;
pub const POPUP_MAX_DEFAULT_SUBAGENTS: usize = 12;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum MainTab {
    Overview,
    Tokens,
    History,
    Hookup,
    Settings,
}

impl MainTab {
    pub const ALL: [Self; 5] = [
        Self::Overview,
        Self::Tokens,
        Self::History,
        Self::Hookup,
        Self::Settings,
    ];

    pub const fn id(self) -> &'static str {
        match self {
            Self::Overview => "overview",
            Self::Tokens => "tokens",
            Self::History => "history",
            Self::Hookup => "hookup",
            Self::Settings => "settings",
        }
    }

    pub const fn label(self) -> &'static str {
        match self {
            Self::Overview => "概览",
            Self::Tokens => "Token 统计",
            Self::History => "用量历史",
            Self::Hookup => "Agent 接入",
            Self::Settings => "设置",
        }
    }

    /// Exact `MAIN_VIEW_MINIMUMS` in logical `dp` (Wave R9 frozen spec).
    pub const fn min_size_dp(self) -> (f64, f64) {
        match self {
            Self::Overview => (420.0, 340.0),
            Self::Tokens => (540.0, 440.0),
            Self::History => (540.0, 420.0),
            Self::Hookup => (640.0, 340.0),
            Self::Settings => (640.0, 340.0),
        }
    }
}

/// Exact 5-phase `waiting` fallback label rule (`agent/grouping.py:67-84`).
pub fn waiting_detail_label(raw: &str, waiting_for_subagents: bool) -> String {
    let trimmed = raw.trim();
    if waiting_for_subagents || trimmed == "等待子任务" {
        return "等待子任务".to_string();
    }
    if trimmed == "等待输入" {
        return "等待输入".to_string();
    }
    if trimmed.is_empty()
        || trimmed == "等待中"
        || trimmed == "等待"
        || trimmed.eq_ignore_ascii_case("waiting")
    {
        return "等待中".to_string();
    }
    format!("等待中 · {trimmed}")
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AgentGroupView {
    pub id: String,
    pub parent: AgentRowView,
    pub collapsed_phase: AgentPhase,
    pub raw_status: String,
    pub waiting_for_subagents: bool,
    pub subagents: Vec<AgentRowView>,
    pub is_orphan: bool,
}

impl AgentGroupView {
    pub fn lead_row(&self) -> Option<&AgentRowView> {
        if self.is_orphan {
            self.subagents.first()
        } else {
            Some(&self.parent)
        }
    }

    pub fn has_active_agent(&self) -> bool {
        (!self.is_orphan && self.parent.phase.is_pulsing())
            || self.subagents.iter().any(|s| s.phase.is_pulsing())
    }

    pub fn display_status(&self) -> String {
        if self.parent.phase == AgentPhase::Waiting {
            waiting_detail_label(&self.raw_status, self.waiting_for_subagents)
        } else if !self.parent.status_text.is_empty() {
            self.parent.status_text.clone()
        } else {
            self.parent.phase.status_label().to_string()
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct MeteredModelRowView {
    pub model_key: String,
    pub display_name: String,
    pub brand_id: String,
    pub cost: Decimal,
    pub tokens: u64,
    pub share_pct: f64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TokenRange {
    Session,
    Today,
    Days7,
    Days30,
    Days90,
}

impl TokenRange {
    pub const ALL: [Self; 5] = [
        Self::Session,
        Self::Today,
        Self::Days7,
        Self::Days30,
        Self::Days90,
    ];

    pub const fn label(self) -> &'static str {
        match self {
            Self::Session => "本次会话",
            Self::Today => "今日",
            Self::Days7 => "7 天",
            Self::Days30 => "30 天",
            Self::Days90 => "90 天",
        }
    }
}

const TOKEN_SOURCES_LEN: usize = 1 + crate::metered::readers::LOG_SOURCES.len() + 3;

const fn build_token_sources() -> [(&'static str, &'static str); TOKEN_SOURCES_LEN] {
    let mut out = [("", ""); TOKEN_SOURCES_LEN];
    out[0] = ("all", "全部来源");
    let mut i = 0;
    while i < crate::metered::readers::LOG_SOURCES.len() {
        let src = crate::metered::readers::LOG_SOURCES[i];
        out[1 + i] = (src.source_key, src.label);
        i += 1;
    }
    let tail = 1 + crate::metered::readers::LOG_SOURCES.len();
    out[tail] = ("orca", "Orca");
    out[tail + 1] = ("proxy", "本地代理");
    out[tail + 2] = ("official", "官方账单");
    out
}

const TOKEN_SOURCES_DATA: [(&str, &str); TOKEN_SOURCES_LEN] = build_token_sources();

pub const TOKEN_SOURCES: &[(&str, &str)] = &TOKEN_SOURCES_DATA;

#[cfg(test)]
mod token_sources_tests {
    use super::TOKEN_SOURCES;
    use crate::metered::readers::LOG_SOURCES;

    #[test]
    fn token_sources_matches_all_16_log_sources() {
        assert_eq!(LOG_SOURCES.len(), 16);
        assert_eq!(TOKEN_SOURCES.len(), 1 + LOG_SOURCES.len() + 3);
        assert_eq!(TOKEN_SOURCES[0].0, "all");
        for spec in LOG_SOURCES {
            assert!(
                TOKEN_SOURCES
                    .iter()
                    .any(|(k, lbl)| *k == spec.source_key && *lbl == spec.label),
                "missing LOG_SOURCE {} ({}) in TOKEN_SOURCES",
                spec.source_key,
                spec.label
            );
        }
        for tail in ["orca", "proxy", "official"] {
            assert!(TOKEN_SOURCES.iter().any(|(k, _)| *k == tail));
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TokenSort {
    Total,
    Input,
    Output,
    CacheRead,
    Recent,
}

impl TokenSort {
    pub const ALL: [Self; 5] = [
        Self::Total,
        Self::Input,
        Self::Output,
        Self::CacheRead,
        Self::Recent,
    ];

    pub const fn label(self) -> &'static str {
        match self {
            Self::Total => "总计",
            Self::Input => "输入",
            Self::Output => "输出",
            Self::CacheRead => "缓存",
            Self::Recent => "最近",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SparklineMode {
    Dimension,
    Model,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct TokenDims {
    pub input: u64,
    pub cache_read: u64,
    pub cache_write: u64,
    pub pure_output: u64,
    pub reasoning: u64,
}

impl TokenDims {
    pub const fn total(self) -> u64 {
        self.input
            .saturating_add(self.cache_read)
            .saturating_add(self.cache_write)
            .saturating_add(self.pure_output)
            .saturating_add(self.reasoning)
    }

    pub const fn total_output(self) -> u64 {
        self.pure_output.saturating_add(self.reasoning)
    }

    pub fn cache_hit_rate(self) -> f64 {
        let denom = self
            .input
            .saturating_add(self.cache_read)
            .saturating_add(self.cache_write);
        if denom == 0 {
            0.0
        } else {
            (self.cache_read as f64 / denom as f64) * 100.0
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct TokenModelRow {
    pub model_key: String,
    pub display_name: String,
    pub brand_id: String,
    pub source_id: String,
    pub source_label: String,
    pub requests: u64,
    pub dims: TokenDims,
    pub recent_epoch: i64,
    pub active_live: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct SparklineBucket {
    pub label: String,
    pub dims: TokenDims,
    pub by_model: Vec<(String, u64)>,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct TokenStatsViewData {
    pub models: Vec<TokenModelRow>,
    /// Per-window model aggregates `[Today, 7d, 30d, 90d]` populated by `collector_metered`.
    pub models_by_range: [Vec<TokenModelRow>; 4],
    pub has_windowed_models: bool,
    pub buckets: Vec<SparklineBucket>,
    pub delta_tokens: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HistoryMode {
    Plans,
    Metered,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HistoryRange {
    Hours24,
    Days7,
    Days30,
    Days90,
}

impl HistoryRange {
    pub const ALL: [Self; 4] = [Self::Hours24, Self::Days7, Self::Days30, Self::Days90];

    pub const fn label(self) -> &'static str {
        match self {
            Self::Hours24 => "24 小时",
            Self::Days7 => "7 天",
            Self::Days30 => "30 天",
            Self::Days90 => "90 天",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MeteredMetric {
    Cost,
    Tokens,
    CacheRate,
}

impl MeteredMetric {
    pub const ALL: [Self; 3] = [Self::Cost, Self::Tokens, Self::CacheRate];

    pub const fn label(self) -> &'static str {
        match self {
            Self::Cost => "花费趋势",
            Self::Tokens => "Token 构成",
            Self::CacheRate => "缓存命中率",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct HistorySample {
    pub timestamp_label: String,
    pub x_norm: f64,
    pub remaining_pct: f64,
    pub used_pct: f64,
    pub absolute_label: Option<String>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct HistoryCycle {
    pub account_id: Option<String>,
    pub samples: Vec<HistorySample>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct MeteredHistoryPoint {
    pub bucket: String,
    pub is_official: bool,
    pub cost: f64,
    pub cost_dec: Decimal,
    pub dims: TokenDims,
    pub cache_rate_pct: f64,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct HistoryViewData {
    pub cycles: Vec<HistoryCycle>,
    pub reset_marks_x: Vec<f64>,
    pub threshold_pct: f64,
    pub metered_points: Vec<MeteredHistoryPoint>,
    pub metered_points_by_account: std::collections::BTreeMap<String, Vec<MeteredHistoryPoint>>,
    pub metered_account_options: Vec<(String, String)>,
    pub daily_budget: Option<f64>,
    pub currency_symbol: String,
    pub unit_label: String,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct M3ViewData {
    pub agent_groups: Vec<AgentGroupView>,
    pub island_group_keys: Vec<String>,
    pub agent_summary_text: String,
    pub agent_summary_tone: String,
    pub metered_models: Vec<MeteredModelRowView>,
    pub token_stats: TokenStatsViewData,
    pub history: HistoryViewData,
    pub proxy_error: Option<String>,
    pub dashboard: crate::runtime::state_dashboard::DashboardViewData,
}

pub fn has_active_overview_agent(state: &crate::runtime::state::ViewState) -> bool {
    state
        .m3
        .as_ref()
        .is_some_and(|m| m.agent_groups.iter().any(AgentGroupView::has_active_agent))
}

fn flat_lead_rows(agents: &[AgentRowView], skip_idle: bool) -> Vec<&AgentRowView> {
    let mut out = Vec::with_capacity(agents.len());
    let mut saw_parent = false;
    for a in agents {
        if !a.is_subagent {
            saw_parent = true;
            if (!skip_idle || a.phase != AgentPhase::Idle)
                && !(a.is_bot && a.phase == AgentPhase::Idle)
            {
                out.push(a);
            }
        } else if !saw_parent
            && (!skip_idle || a.phase != AgentPhase::Idle)
            && !(a.is_bot && a.phase == AgentPhase::Idle)
        {
            out.push(a);
        }
    }
    out
}

pub fn visible_card_agent_rows(
    state: &crate::runtime::state::ViewState,
) -> Vec<(&AgentRowView, AgentPhase)> {
    if !state.agent_enabled || !state.agent_show_on_card || state.agents.is_empty() {
        return Vec::new();
    }
    if let Some(m3) = state.m3.as_ref().filter(|m| !m.agent_groups.is_empty()) {
        return m3
            .agent_groups
            .iter()
            .filter_map(|g| {
                let r = g.lead_row()?;
                let eff_phase = if g.is_orphan {
                    r.phase
                } else {
                    g.collapsed_phase
                };
                let visible = !(r.is_bot && r.phase == AgentPhase::Idle)
                    && (state.agent_island_show_idle
                        || r.phase != AgentPhase::Idle
                        || (!g.is_orphan && g.collapsed_phase != AgentPhase::Idle));
                visible.then_some((r, eff_phase))
            })
            .collect();
    }
    flat_lead_rows(&state.agents, false)
        .into_iter()
        .map(|r| (r, r.phase))
        .collect()
}

pub fn visible_hover_agent_rows(state: &crate::runtime::state::ViewState) -> Vec<&AgentRowView> {
    if !state.agent_enabled || state.agents.is_empty() {
        return Vec::new();
    }
    if let Some(m3) = state.m3.as_ref().filter(|m| !m.agent_groups.is_empty()) {
        return m3
            .agent_groups
            .iter()
            .filter_map(|g| {
                let r = g.lead_row()?;
                let active = r.phase != AgentPhase::Idle
                    || (!g.is_orphan && g.collapsed_phase != AgentPhase::Idle);
                active.then_some(r)
            })
            .collect();
    }
    flat_lead_rows(&state.agents, true)
}

pub fn has_visible_hover_agents(state: &crate::runtime::state::ViewState) -> bool {
    !visible_hover_agent_rows(state).is_empty()
}

/// Deterministic CRC32-like palette slot (`0..5`) matching `token_presentation.py:33-40`.
pub fn model_palette_slot(model_key: &str) -> usize {
    let mut crc: u32 = 0xFFFF_FFFF;
    for &b in model_key.as_bytes() {
        crc ^= u32::from(b);
        for _ in 0..8 {
            let mask = (crc & 1).wrapping_neg();
            crc = (crc >> 1) ^ (0xEDB8_8320 & mask);
        }
    }
    ((!crc) % 5) as usize
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn main_view_minimums_match_frozen_spec() {
        assert_eq!(MainTab::ALL.len(), 5);
        assert_eq!(MAIN_INITIAL_WIDTH_DP, 920.0);
        assert_eq!(MAIN_INITIAL_HEIGHT_DP, 640.0);
        assert_eq!(MainTab::Hookup.id(), "hookup");
        assert_eq!(MainTab::Hookup.label(), "Agent 接入");
        assert_eq!(MainTab::Overview.min_size_dp(), (420.0, 340.0));
        assert_eq!(MainTab::Tokens.min_size_dp(), (540.0, 440.0));
        assert_eq!(MainTab::History.min_size_dp(), (540.0, 420.0));
        assert_eq!(MainTab::Hookup.min_size_dp(), (640.0, 340.0));
        assert_eq!(MainTab::Settings.min_size_dp(), (640.0, 340.0));
    }

    #[test]
    fn waiting_five_phase_labels_match_spec() {
        assert_eq!(waiting_detail_label("", true), "等待子任务");
        assert_eq!(waiting_detail_label("等待子任务", false), "等待子任务");
        assert_eq!(waiting_detail_label("等待输入", false), "等待输入");
        assert_eq!(waiting_detail_label("", false), "等待中");
        assert_eq!(waiting_detail_label("waiting", false), "等待中");
        assert_eq!(waiting_detail_label("等待", false), "等待中");
        assert_eq!(
            waiting_detail_label("Rate Limit", false),
            "等待中 · Rate Limit"
        );
    }

    #[test]
    fn model_palette_slot_is_deterministic_in_range() {
        let a = model_palette_slot("claude-opus-4-6");
        let b = model_palette_slot("claude-opus-4-6");
        assert_eq!(a, b);
        assert!(a < 5);
    }

    #[test]
    fn cache_hit_rate_includes_cache_write_in_denominator() {
        let d = TokenDims {
            input: 100,
            cache_read: 50,
            cache_write: 50,
            pure_output: 20,
            reasoning: 10,
        };
        assert!((d.cache_hit_rate() - 25.0).abs() < 1e-9);
        assert_eq!(d.total(), 230);
    }
}
