#![forbid(unsafe_code)]

//! `TokenIslandSummary` builder and O(1) incremental today accumulator
//! (`TodayTokenAccumulator`) eliminating Python's per-tick full-history rescan.

use std::collections::{HashMap, VecDeque};

use chrono::{DateTime, Duration, NaiveDate, Utc};

use crate::metered::datetime_from_iso;
use crate::metered::reconciler::{fixed_offset_from_sec, MeteredViewState};
use crate::metered::token_stats::{
    aggregate_models, canonical_model_key, collect_entries, normalize_breakdown,
    pick_preferred_display, short_model_label, NormalizedEntry, TokenDimensionCounts,
    LIVE_ACTIVE_WINDOW_SECONDS, LIVE_RATE_WINDOW_SECONDS,
};
use crate::schema::metered_ledger::MeteredLedgerEvent;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TokenIslandModelRow {
    pub model: String,
    pub short_label: String,
    pub total_tokens: i64,
    pub input_tokens: i64,
    pub output_tokens: i64,
    pub cache_tokens: i64,
    pub is_active: bool,
    pub recent_delta: i64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct TokenIslandSummary {
    pub today_total: i64,
    pub session_total: i64,
    pub live_tokens_per_min: i64,
    pub recent_delta: i64,
    pub active_model: Option<String>,
    pub active_model_short: String,
    pub cache_hit_ratio: f64,
    pub is_live: bool,
    pub has_data: bool,
    pub top_models: Vec<TokenIslandModelRow>,
}

/// Build compact today + session + Top-3 per-model summary for Agent Island.
pub fn build_token_island_summary(
    state: &MeteredViewState,
    now: DateTime<Utc>,
    session_started_at: Option<DateTime<Utc>>,
    tz_offset_sec: i32,
) -> TokenIslandSummary {
    let tz = fixed_offset_from_sec(tz_offset_sec);
    let local_today = now.with_timezone(&tz).date_naive();
    let mut utc_cutoff = now - Duration::days(2);
    if let Some(sess) = session_started_at {
        if sess < utc_cutoff {
            utc_cutoff = sess - Duration::seconds(1);
        }
    }
    let (entries, _) = collect_entries(state, tz_offset_sec, now, local_today, Some(utc_cutoff));
    let today_entries: Vec<NormalizedEntry> = entries
        .iter()
        .filter(|e| e.local_date == local_today)
        .cloned()
        .collect();
    let (today_totals, mut today_models) = aggregate_models(&today_entries, now, "total", 15.0);
    let sess_total = match session_started_at {
        Some(sess) => entries
            .iter()
            .filter(|e| e.is_live_stream && e.timestamp >= sess)
            .map(|e| e.usage.total_tokens())
            .sum(),
        None => today_totals.total_tokens(),
    };

    let one_min_ago = now - Duration::seconds(LIVE_RATE_WINDOW_SECONDS);
    let active_cutoff = now - Duration::seconds(LIVE_ACTIVE_WINDOW_SECONDS);
    let recent_cutoff = now - Duration::seconds(15);

    let live_entries: Vec<&NormalizedEntry> = entries.iter().filter(|e| e.is_live_stream).collect();
    let live_tpm: i64 = live_entries
        .iter()
        .filter(|e| e.timestamp >= one_min_ago)
        .map(|e| e.usage.total_tokens())
        .sum();
    let recent_delta: i64 = live_entries
        .iter()
        .filter(|e| e.timestamp >= recent_cutoff)
        .map(|e| e.usage.total_tokens())
        .sum();
    let latest_live = live_entries.iter().copied().max_by_key(|e| e.timestamp);
    let is_live = latest_live.is_some_and(|e| e.timestamp >= active_cutoff);
    let active_model = if is_live {
        latest_live.map(|e| e.model.clone())
    } else {
        None
    };

    today_models.sort_by(|a, b| {
        let aa = if a.is_active { 0u8 } else { 1u8 };
        let ab = if b.is_active { 0u8 } else { 1u8 };
        aa.cmp(&ab)
            .then(b.usage.total_tokens().cmp(&a.usage.total_tokens()))
            .then(a.model_key.cmp(&b.model_key))
    });
    let top_models = today_models
        .into_iter()
        .take(3)
        .map(|m| TokenIslandModelRow {
            model: m.model,
            short_label: m.short_label,
            total_tokens: m.usage.total_tokens(),
            input_tokens: m.usage.input_tokens,
            output_tokens: m.usage.output_tokens,
            cache_tokens: m.usage.cache_total_tokens(),
            is_active: m.is_active,
            recent_delta: m.recent_delta_tokens,
        })
        .collect();

    let active_model_short = active_model
        .as_deref()
        .map(|m| short_model_label(m, 12))
        .unwrap_or_default();

    TokenIslandSummary {
        today_total: today_totals.total_tokens(),
        session_total: sess_total,
        live_tokens_per_min: live_tpm,
        recent_delta,
        active_model,
        active_model_short,
        cache_hit_ratio: today_totals.cache_hit_ratio(),
        is_live,
        has_data: today_totals.total_tokens() > 0,
        top_models,
    }
}

#[derive(Debug, Clone)]
struct TodayModelAcc {
    display_model: String,
    usage: TokenDimensionCounts,
    last_live_ts: Option<DateTime<Utc>>,
}

/// O(1) per-event incremental accumulator for today's [`TokenIslandSummary`].
///
/// Eliminates Python's per-tick full-history rescan while producing field-for-field
/// identical output to [`build_token_island_summary`].
#[derive(Debug, Clone)]
pub struct TodayTokenAccumulator {
    local_today: NaiveDate,
    tz_offset_sec: i32,
    session_started_at: Option<DateTime<Utc>>,
    today_totals: TokenDimensionCounts,
    session_total: i64,
    by_model: HashMap<String, TodayModelAcc>,
    recent_window: VecDeque<(DateTime<Utc>, String, i64)>,
    latest_live: Option<(DateTime<Utc>, String)>,
}

impl TodayTokenAccumulator {
    pub fn new(
        now: DateTime<Utc>,
        session_started_at: Option<DateTime<Utc>>,
        tz_offset_sec: i32,
    ) -> Self {
        let local_today = now
            .with_timezone(&fixed_offset_from_sec(tz_offset_sec))
            .date_naive();
        Self {
            local_today,
            tz_offset_sec,
            session_started_at,
            today_totals: TokenDimensionCounts::default(),
            session_total: 0,
            by_model: HashMap::new(),
            recent_window: VecDeque::new(),
            latest_live: None,
        }
    }

    pub const fn local_today(&self) -> NaiveDate {
        self.local_today
    }

    /// Ingest one live [`MeteredLedgerEvent`] in O(1) time.
    pub fn push_event(&mut self, ev: &MeteredLedgerEvent) {
        let ts = datetime_from_iso(&ev.t).unwrap_or(DateTime::<Utc>::UNIX_EPOCH);
        let usage = normalize_breakdown(&ev.usage);
        let total_tok = usage.total_tokens();
        let mkey = canonical_model_key(&ev.model);
        let local_d = ts
            .with_timezone(&fixed_offset_from_sec(self.tz_offset_sec))
            .date_naive();

        if let Some(sess) = self.session_started_at {
            if ts >= sess {
                self.session_total += total_tok;
            }
        }
        if local_d == self.local_today {
            self.today_totals = self.today_totals.add(usage);
            let acc = self
                .by_model
                .entry(mkey.clone())
                .or_insert_with(|| TodayModelAcc {
                    display_model: ev.model.clone(),
                    usage: TokenDimensionCounts::default(),
                    last_live_ts: None,
                });
            acc.usage = acc.usage.add(usage);
            if pick_preferred_display(Some(&acc.display_model), &ev.model) {
                acc.display_model = ev.model.clone();
            }
            if acc.last_live_ts.is_none_or(|prev| ts > prev) {
                acc.last_live_ts = Some(ts);
            }
        }

        let replace_latest = match &self.latest_live {
            None => true,
            Some((prev_ts, _)) => ts > *prev_ts,
        };
        if replace_latest {
            self.latest_live = Some((ts, ev.model.clone()));
        }

        self.recent_window.push_back((ts, mkey, total_tok));
    }

    /// Snapshot the current [`TokenIslandSummary`] at `now`.
    pub fn summary(&mut self, now: DateTime<Utc>) -> TokenIslandSummary {
        let one_min_ago = now - Duration::seconds(LIVE_RATE_WINDOW_SECONDS);
        let active_cutoff = now - Duration::seconds(LIVE_ACTIVE_WINDOW_SECONDS);
        let recent_cutoff = now - Duration::seconds(15);

        while let Some((ts, _, _)) = self.recent_window.front() {
            if *ts < one_min_ago {
                self.recent_window.pop_front();
            } else {
                break;
            }
        }

        let mut live_tpm: i64 = 0;
        let mut recent_delta: i64 = 0;
        let mut recent_by_model: HashMap<&str, i64> = HashMap::new();
        for (ts, mkey, tok) in &self.recent_window {
            if *ts >= one_min_ago {
                live_tpm += *tok;
            }
            if *ts >= recent_cutoff {
                recent_delta += *tok;
                *recent_by_model.entry(mkey.as_str()).or_insert(0) += *tok;
            }
        }

        let is_live = self
            .latest_live
            .as_ref()
            .is_some_and(|(ts, _)| *ts >= active_cutoff);
        let active_model = if is_live {
            self.latest_live.as_ref().map(|(_, m)| m.clone())
        } else {
            None
        };

        let mut ranked: Vec<(&str, &TodayModelAcc, bool)> = self
            .by_model
            .iter()
            .map(|(mk, acc)| {
                let active = acc.last_live_ts.is_some_and(|t| t >= active_cutoff);
                (mk.as_str(), acc, active)
            })
            .collect();
        ranked.sort_by(|a, b| {
            let aa = if a.2 { 0u8 } else { 1u8 };
            let ab = if b.2 { 0u8 } else { 1u8 };
            aa.cmp(&ab)
                .then(b.1.usage.total_tokens().cmp(&a.1.usage.total_tokens()))
                .then(a.0.cmp(b.0))
        });

        let top_models = ranked
            .into_iter()
            .take(3)
            .map(|(mk, acc, active)| TokenIslandModelRow {
                model: acc.display_model.clone(),
                short_label: short_model_label(&acc.display_model, 18),
                total_tokens: acc.usage.total_tokens(),
                input_tokens: acc.usage.input_tokens,
                output_tokens: acc.usage.output_tokens,
                cache_tokens: acc.usage.cache_total_tokens(),
                is_active: active,
                recent_delta: recent_by_model.get(mk).copied().unwrap_or(0),
            })
            .collect();

        let sess_total = if self.session_started_at.is_some() {
            self.session_total
        } else {
            self.today_totals.total_tokens()
        };
        let active_model_short = active_model
            .as_deref()
            .map(|m| short_model_label(m, 12))
            .unwrap_or_default();

        TokenIslandSummary {
            today_total: self.today_totals.total_tokens(),
            session_total: sess_total,
            live_tokens_per_min: live_tpm,
            recent_delta,
            active_model,
            active_model_short,
            cache_hit_ratio: self.today_totals.cache_hit_ratio(),
            is_live,
            has_data: self.today_totals.total_tokens() > 0,
            top_models,
        }
    }
}
