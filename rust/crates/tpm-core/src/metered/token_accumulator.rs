#![forbid(unsafe_code)]

//! `TokenIslandSummary` builder and O(1) incremental today accumulator
//! (`TodayTokenAccumulator`) eliminating Python's per-tick full-history rescan.

use std::collections::HashMap;

use chrono::{DateTime, Duration, NaiveDate, Utc};

use crate::metered::datetime_from_iso;
use crate::metered::reconciler::{fixed_offset_from_sec, MeteredViewState};
use crate::metered::token_stats::{
    aggregate_models, canonical_model_key, collect_entries, normalize_breakdown,
    pick_preferred_display, short_model_label, NormalizedEntry, TokenDimensionCounts,
    LIVE_ACTIVE_WINDOW_SECONDS, LIVE_RATE_WINDOW_SECONDS,
};
use crate::metered::token_types::latest_entry_first_max;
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
    let latest_live = latest_entry_first_max(&live_entries);
    let is_live = latest_live.is_some_and(|e| e.timestamp >= active_cutoff);
    let active_model = if is_live {
        latest_live.map(|e| e.model.clone())
    } else {
        None
    };

    crate::small_sort::sort_by(&mut today_models, |a, b| {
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
    event_count: usize,
}

#[derive(Debug, Clone)]
struct StoredLiveEvent {
    seq: u64,
    ts: DateTime<Utc>,
    local_date: NaiveDate,
    source: String,
    model_key: String,
    display_model: String,
    usage: TokenDimensionCounts,
    total_tokens: i64,
    raw_output_tokens: i64,
    raw_total_tokens: i64,
}

#[derive(Debug, Clone)]
struct RecentWindowEntry {
    seq: u64,
    ts: DateTime<Utc>,
    local_date: NaiveDate,
    model_key: String,
    total_tokens: i64,
}

/// O(1) amortized incremental accumulator for today's [`TokenIslandSummary`].
///
/// Mirrors [`build_token_island_summary`] semantics including Pass-1 `event_id`
/// dedup/upgrade, midnight rollover, cross-midnight `recent_by_model` filtering,
/// out-of-order window retention, and strict-`>` first-max tie breaking.
#[derive(Debug, Clone)]
pub struct TodayTokenAccumulator {
    local_today: NaiveDate,
    tz_offset_sec: i32,
    session_started_at: Option<DateTime<Utc>>,
    today_totals: TokenDimensionCounts,
    session_total: i64,
    by_model: HashMap<String, TodayModelAcc>,
    seen: HashMap<String, StoredLiveEvent>,
    recent_window: Vec<RecentWindowEntry>,
    latest_live: Option<(DateTime<Utc>, u64, String)>,
    next_seq: u64,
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
            seen: HashMap::new(),
            recent_window: Vec::new(),
            latest_live: None,
            next_seq: 0,
        }
    }

    pub const fn local_today(&self) -> NaiveDate {
        self.local_today
    }

    fn local_date_of(&self, ts: DateTime<Utc>) -> NaiveDate {
        ts.with_timezone(&fixed_offset_from_sec(self.tz_offset_sec))
            .date_naive()
    }

    fn rollover_to(&mut self, new_today: NaiveDate) {
        self.local_today = new_today;
        self.today_totals = TokenDimensionCounts::default();
        self.by_model.clear();
        for ev in self.seen.values() {
            if ev.local_date == new_today {
                Self::apply_today_add(&mut self.today_totals, &mut self.by_model, ev);
            }
        }
    }

    fn apply_today_add(
        today_totals: &mut TokenDimensionCounts,
        by_model: &mut HashMap<String, TodayModelAcc>,
        ev: &StoredLiveEvent,
    ) {
        *today_totals = today_totals.add(ev.usage);
        let acc = by_model
            .entry(ev.model_key.clone())
            .or_insert_with(|| TodayModelAcc {
                display_model: ev.display_model.clone(),
                usage: TokenDimensionCounts::default(),
                last_live_ts: None,
                event_count: 0,
            });
        acc.usage = acc.usage.add(ev.usage);
        acc.event_count += 1;
        if pick_preferred_display(Some(&acc.display_model), &ev.display_model) {
            acc.display_model = ev.display_model.clone();
        }
        if acc.last_live_ts.is_none_or(|prev| ev.ts > prev) {
            acc.last_live_ts = Some(ev.ts);
        }
    }

    fn recompute_model_meta(&mut self, mkey: &str) {
        let Some(acc) = self.by_model.get_mut(mkey) else {
            return;
        };
        let mut display: Option<String> = None;
        let mut last_ts: Option<DateTime<Utc>> = None;
        for ev in self.seen.values() {
            if ev.local_date == self.local_today && ev.model_key == mkey {
                if pick_preferred_display(display.as_ref(), &ev.display_model) {
                    display = Some(ev.display_model.clone());
                }
                if last_ts.is_none_or(|prev| ev.ts > prev) {
                    last_ts = Some(ev.ts);
                }
            }
        }
        if let Some(d) = display {
            acc.display_model = d;
        }
        acc.last_live_ts = last_ts;
    }

    fn recompute_latest_live(&mut self) {
        let mut best: Option<(DateTime<Utc>, u64, String)> = None;
        for ev in self.seen.values() {
            let take = match &best {
                None => true,
                Some((prev_ts, prev_seq, _)) => {
                    ev.ts > *prev_ts || (ev.ts == *prev_ts && ev.seq < *prev_seq)
                }
            };
            if take {
                best = Some((ev.ts, ev.seq, ev.display_model.clone()));
            }
        }
        self.latest_live = best;
    }

    /// Ingest one live [`MeteredLedgerEvent`] with Pass-1 `event_id` dedup/upgrade.
    pub fn push_event(&mut self, ev: &MeteredLedgerEvent) {
        let ts = datetime_from_iso(&ev.t).unwrap_or(DateTime::<Utc>::UNIX_EPOCH);
        let usage = normalize_breakdown(&ev.usage);
        let total_tok = usage.total_tokens();
        let mkey = canonical_model_key(&ev.model);
        let local_d = self.local_date_of(ts);
        let raw_out = ev.usage.output_tokens;
        let raw_total = ev.usage.total_tokens();

        if local_d > self.local_today {
            self.rollover_to(local_d);
        }

        let mut old_meta: Option<(String, String, DateTime<Utc>, NaiveDate)> = None;
        let seq = match self.seen.get(&ev.id) {
            Some(existing) => {
                let replace = (existing.source != "local_proxy" && ev.source == "local_proxy")
                    || (existing.source == ev.source
                        && (raw_out, raw_total)
                            > (existing.raw_output_tokens, existing.raw_total_tokens));
                if !replace {
                    return;
                }
                let prev = existing.clone();
                if self.session_started_at.is_some_and(|sess| prev.ts >= sess) {
                    self.session_total = self.session_total.saturating_sub(prev.total_tokens);
                }
                if prev.local_date == self.local_today {
                    self.today_totals = self.today_totals.sub(prev.usage);
                    let mut remove_model = false;
                    if let Some(acc) = self.by_model.get_mut(&prev.model_key) {
                        acc.usage = acc.usage.sub(prev.usage);
                        acc.event_count = acc.event_count.saturating_sub(1);
                        remove_model = acc.event_count == 0;
                    }
                    if remove_model {
                        self.by_model.remove(&prev.model_key);
                    }
                }
                self.recent_window.retain(|entry| entry.seq != prev.seq);
                old_meta = Some((prev.model_key, prev.display_model, prev.ts, prev.local_date));
                prev.seq
            }
            None => {
                let s = self.next_seq;
                self.next_seq = self.next_seq.wrapping_add(1);
                s
            }
        };

        let stored = StoredLiveEvent {
            seq,
            ts,
            local_date: local_d,
            source: ev.source.clone(),
            model_key: mkey.clone(),
            display_model: ev.model.clone(),
            usage,
            total_tokens: total_tok,
            raw_output_tokens: raw_out,
            raw_total_tokens: raw_total,
        };

        if self.session_started_at.is_some_and(|sess| ts >= sess) {
            self.session_total += total_tok;
        }
        if local_d == self.local_today {
            Self::apply_today_add(&mut self.today_totals, &mut self.by_model, &stored);
        }

        let upgraded_meta_changed = old_meta.as_ref().is_some_and(|(omk, odisp, ots, od)| {
            *omk != mkey || *odisp != ev.model || *ots != ts || *od != local_d
        });
        self.seen.insert(ev.id.clone(), stored);
        self.recent_window.push(RecentWindowEntry {
            seq,
            ts,
            local_date: local_d,
            model_key: mkey.clone(),
            total_tokens: total_tok,
        });

        if let Some((old_mkey, _, _, _)) = old_meta {
            if upgraded_meta_changed {
                if old_mkey != mkey {
                    self.recompute_model_meta(&old_mkey);
                }
                self.recompute_model_meta(&mkey);
                self.recompute_latest_live();
            }
        } else {
            let replace_latest = match &self.latest_live {
                None => true,
                Some((prev_ts, prev_seq, _)) => {
                    ts > *prev_ts || (ts == *prev_ts && seq < *prev_seq)
                }
            };
            if replace_latest {
                self.latest_live = Some((ts, seq, ev.model.clone()));
            }
        }
    }

    /// Snapshot the current [`TokenIslandSummary`] at `now`.
    pub fn summary(&mut self, now: DateTime<Utc>) -> TokenIslandSummary {
        let now_local_date = self.local_date_of(now);
        if now_local_date != self.local_today {
            self.rollover_to(now_local_date);
        }

        let one_min_ago = now - Duration::seconds(LIVE_RATE_WINDOW_SECONDS);
        let active_cutoff = now - Duration::seconds(LIVE_ACTIVE_WINDOW_SECONDS);
        let recent_cutoff = now - Duration::seconds(15);

        self.recent_window.retain(|e| e.ts >= one_min_ago);
        let min_keep_ts = match self.session_started_at {
            Some(sess) if sess < one_min_ago => sess,
            _ => one_min_ago,
        };
        self.seen
            .retain(|_, e| e.local_date == self.local_today || e.ts >= min_keep_ts);

        let mut live_tpm: i64 = 0;
        let mut recent_delta: i64 = 0;
        let mut recent_by_model: HashMap<&str, i64> = HashMap::new();
        for entry in &self.recent_window {
            if entry.ts >= one_min_ago {
                live_tpm += entry.total_tokens;
            }
            if entry.ts >= recent_cutoff {
                recent_delta += entry.total_tokens;
                if entry.local_date == self.local_today {
                    *recent_by_model.entry(entry.model_key.as_str()).or_insert(0) +=
                        entry.total_tokens;
                }
            }
        }

        let is_live = self
            .latest_live
            .as_ref()
            .is_some_and(|(ts, _, _)| *ts >= active_cutoff);
        let active_model = if is_live {
            self.latest_live.as_ref().map(|(_, _, m)| m.clone())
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
        crate::small_sort::sort_by(&mut ranked, |a, b| {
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
