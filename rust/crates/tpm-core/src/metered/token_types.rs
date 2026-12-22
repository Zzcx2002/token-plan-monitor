#![forbid(unsafe_code)]

//! Core data types, normalization, and filter helpers for per-model token stats.

use chrono::{DateTime, NaiveDate, Utc};

use crate::metered::model_display::format_short_model_label;
use crate::metered::readers::log_source_key_by_account_id;
use crate::metered::reconciler::system_local_offset_sec;
use crate::schema::metered_ledger::{MeteredLedgerEvent, TokenUsageBreakdown};

pub const TOKEN_RANGE_KEYS: &[&str] = &["session", "today", "7d", "30d", "90d"];
pub const TOKEN_SORT_KEYS: &[&str] = &["total", "input", "output", "cache_read", "recent"];
pub const TOKEN_SOURCE_KEYS: &[&str] = &[
    "all",
    "claude_code",
    "codex",
    "antigravity",
    "mimo_code",
    "opencode",
    "hermes",
    "openclaw",
    "orca",
    "local_proxy",
    "official_bill",
];

pub const LIVE_ACTIVE_WINDOW_SECONDS: i64 = 20;
pub const LIVE_RATE_WINDOW_SECONDS: i64 = 60;

pub fn classify_event_source(event: &MeteredLedgerEvent) -> &'static str {
    log_source_key_by_account_id(&event.account_id).unwrap_or("local_proxy")
}

pub fn entry_matches_source(source: &str, host: Option<&str>, source_filter: &str) -> bool {
    if source_filter == "all" {
        return true;
    }
    if source_filter == "orca" {
        return host == Some("orca");
    }
    source == source_filter
}

/// Normalized non-overlapping token counts preserving exact conservation.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct TokenDimensionCounts {
    pub input_tokens: i64,
    pub pure_output_tokens: i64,
    pub reasoning_tokens: i64,
    pub output_tokens: i64,
    pub cache_read_tokens: i64,
    pub cache_write_tokens: i64,
    pub requests: i64,
}

impl TokenDimensionCounts {
    pub const fn total_tokens(self) -> i64 {
        self.input_tokens
            + self.pure_output_tokens
            + self.reasoning_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
    }

    pub const fn cache_total_tokens(self) -> i64 {
        self.cache_read_tokens + self.cache_write_tokens
    }

    pub fn cache_hit_ratio(self) -> f64 {
        let denom = self.input_tokens + self.cache_read_tokens + self.cache_write_tokens;
        if denom > 0 {
            self.cache_read_tokens as f64 / denom as f64
        } else {
            0.0
        }
    }

    pub const fn add(self, other: Self) -> Self {
        Self {
            input_tokens: self.input_tokens + other.input_tokens,
            pure_output_tokens: self.pure_output_tokens + other.pure_output_tokens,
            reasoning_tokens: self.reasoning_tokens + other.reasoning_tokens,
            output_tokens: self.output_tokens + other.output_tokens,
            cache_read_tokens: self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens: self.cache_write_tokens + other.cache_write_tokens,
            requests: self.requests + other.requests,
        }
    }

    pub const fn sub(self, other: Self) -> Self {
        Self {
            input_tokens: self.input_tokens.saturating_sub(other.input_tokens),
            pure_output_tokens: self
                .pure_output_tokens
                .saturating_sub(other.pure_output_tokens),
            reasoning_tokens: self.reasoning_tokens.saturating_sub(other.reasoning_tokens),
            output_tokens: self.output_tokens.saturating_sub(other.output_tokens),
            cache_read_tokens: self
                .cache_read_tokens
                .saturating_sub(other.cache_read_tokens),
            cache_write_tokens: self
                .cache_write_tokens
                .saturating_sub(other.cache_write_tokens),
            requests: self.requests.saturating_sub(other.requests),
        }
    }
}

/// Normalize a [`TokenUsageBreakdown`] into non-overlapping [`TokenDimensionCounts`].
pub fn normalize_breakdown(usage: &TokenUsageBreakdown) -> TokenDimensionCounts {
    let in_tok = usage.input_tokens.max(0);
    let raw_out = usage.output_tokens.max(0);
    let cache_read = usage.cache_read_tokens.max(0);
    let cache_write = usage.cache_write_tokens.max(0);
    let reasoning = usage.reasoning_tokens.max(0);
    let reqs = usage.requests.max(0);

    let (pure_out, total_out) = if usage.reasoning_included_in_output == Some(true)
        || (usage.reasoning_included_in_output.is_none() && reasoning > 0 && reasoning <= raw_out)
    {
        let pure = (raw_out - reasoning).max(0);
        (pure, pure + reasoning)
    } else {
        (raw_out, raw_out + reasoning)
    };
    TokenDimensionCounts {
        input_tokens: in_tok,
        pure_output_tokens: pure_out,
        reasoning_tokens: reasoning,
        output_tokens: total_out,
        cache_read_tokens: cache_read,
        cache_write_tokens: cache_write,
        requests: reqs,
    }
}

pub fn canonical_model_key(model: &str) -> String {
    let cleaned = model.trim().to_ascii_lowercase();
    if cleaned.is_empty() {
        "unknown".to_string()
    } else {
        cleaned
    }
}

pub fn short_model_label(model: &str, max_len: usize) -> String {
    format_short_model_label(model, max_len)
}

#[derive(Debug, Clone, PartialEq)]
pub struct ModelTokenStats {
    pub model: String,
    pub model_key: String,
    pub short_label: String,
    pub sources: Vec<String>,
    pub usage: TokenDimensionCounts,
    pub share_of_total: f64,
    pub last_event_at: Option<DateTime<Utc>>,
    pub is_active: bool,
    pub recent_delta_tokens: i64,
    pub hosts: Vec<String>,
    pub display_name: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct TokenActivityBucket {
    pub label: String,
    pub start_at: DateTime<Utc>,
    pub end_at: DateTime<Utc>,
    pub usage: TokenDimensionCounts,
    pub by_model: Vec<(String, TokenDimensionCounts)>,
    pub is_current: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct TokenStatsSnapshot {
    pub range_key: String,
    pub source_filter: String,
    pub model_filter: Option<String>,
    pub sort_key: String,
    pub generated_at: DateTime<Utc>,
    pub session_started_at: DateTime<Utc>,
    pub totals: TokenDimensionCounts,
    pub all_totals: TokenDimensionCounts,
    pub models: Vec<ModelTokenStats>,
    pub all_models: Vec<ModelTokenStats>,
    pub buckets: Vec<TokenActivityBucket>,
    pub live_tokens_per_min: i64,
    pub live_active: bool,
    pub active_model: Option<String>,
    pub recent_delta_tokens: i64,
    pub available_sources: Vec<String>,
    pub available_models: Vec<String>,
    pub has_any_data: bool,
    pub log_reader_active: bool,
    pub proxy_running: bool,
}

#[derive(Debug, Clone)]
pub struct TokenStatsOptions {
    pub range_key: String,
    pub source_filter: String,
    pub model_filter: Option<String>,
    pub sort_key: String,
    pub now: DateTime<Utc>,
    pub session_started_at: Option<DateTime<Utc>>,
    pub recent_window_sec: f64,
    pub tz_offset_sec: i32,
}

impl Default for TokenStatsOptions {
    fn default() -> Self {
        Self {
            range_key: "today".to_string(),
            source_filter: "all".to_string(),
            model_filter: None,
            sort_key: "total".to_string(),
            now: Utc::now(),
            session_started_at: None,
            recent_window_sec: 15.0,
            tz_offset_sec: system_local_offset_sec(),
        }
    }
}

#[derive(Debug, Clone)]
pub(crate) struct NormalizedEntry {
    pub model: String,
    pub model_key: String,
    pub source: &'static str,
    pub timestamp: DateTime<Utc>,
    pub local_date: NaiveDate,
    pub usage: TokenDimensionCounts,
    pub is_live_stream: bool,
    pub host: Option<String>,
}

pub(crate) fn pick_preferred_display(prev: Option<&String>, candidate: &str) -> bool {
    match prev {
        None => true,
        Some(p) => {
            let clen = candidate.chars().count();
            let plen = p.chars().count();
            clen > plen || (clen == plen && candidate < p.as_str())
        }
    }
}

/// Return the first entry with the maximum timestamp (parity with Python `max()`).
pub(crate) fn latest_entry_first_max<'a>(
    entries: &[&'a NormalizedEntry],
) -> Option<&'a NormalizedEntry> {
    let mut best: Option<&'a NormalizedEntry> = None;
    for &entry in entries {
        if best.is_none_or(|prev| entry.timestamp > prev.timestamp) {
            best = Some(entry);
        }
    }
    best
}
