#![forbid(unsafe_code)]

//! Shared helpers and bounded memory primitives for `agent::log_watchers` (`DC-3`, `D1-P1-05`).
//!
//! Restart-time deduplication is guaranteed by `ledger/ddl.rs` `ON CONFLICT(event_id)`,
//! allowing each in-memory watcher to cap its dedup set (`<= 4,096` entries).

use std::collections::{HashSet, VecDeque};

use chrono::{DateTime, Utc};
use rusqlite::types::Value as SqlValue;
use rusqlite::Connection;
use serde_json::Value;

use crate::agent::log_watchers::cursors::{
    is_fresh_within, sql_epoch_to_utc, WATCHER_ACTIVE_LOOKBACK_SECS, WATCHER_COMPLETED_TTL_SECS,
};
use crate::agent::models::AgentSession;

pub(crate) const WATCHER_SEEN_CAP: usize = 4_096;
pub(crate) const WATCHER_SQL_EVENT_LIMIT: usize = 4_096;
pub(crate) const WATCHER_SQL_SESSION_LIMIT: usize = 1_024;
pub(crate) const WATCHER_SQL_LOOKBACK_SECS: i64 = 7 * 86_400;

/// Bounded FIFO dedup set with O(1) lookup and deterministic eviction (`<= cap`).
#[derive(Debug, Clone)]
pub(crate) struct BoundedSeenSet {
    cap: usize,
    set: HashSet<String>,
    order: VecDeque<String>,
}

impl Default for BoundedSeenSet {
    fn default() -> Self {
        Self::with_cap(WATCHER_SEEN_CAP)
    }
}

impl BoundedSeenSet {
    pub(crate) fn with_cap(cap: usize) -> Self {
        let cap = cap.max(1);
        Self {
            cap,
            set: HashSet::new(),
            order: VecDeque::new(),
        }
    }

    pub(crate) fn insert(&mut self, id: String) -> bool {
        if self.set.contains(&id) {
            return false;
        }
        while self.order.len() >= self.cap {
            if let Some(evicted) = self.order.pop_front() {
                self.set.remove(&evicted);
            }
        }
        self.set.insert(id.clone());
        self.order.push_back(id);
        true
    }

    #[cfg(test)]
    pub(crate) fn contains(&self, id: &str) -> bool {
        self.set.contains(id)
    }

    #[cfg(test)]
    pub(crate) fn len(&self) -> usize {
        self.set.len()
    }
}

pub(crate) fn sql_str(v: &SqlValue) -> String {
    match v {
        SqlValue::Text(s) => s.trim().to_string(),
        SqlValue::Integer(i) => i.to_string(),
        _ => String::new(),
    }
}

pub(crate) fn sql_i64(v: &SqlValue) -> i64 {
    match v {
        SqlValue::Integer(i) => *i,
        SqlValue::Real(f) => *f as i64,
        _ => 0,
    }
}

pub(crate) fn parse_ts_value(v: Option<&Value>, fallback: DateTime<Utc>) -> DateTime<Utc> {
    match v {
        Some(Value::Number(n)) => n.as_i64().and_then(sql_epoch_to_utc).unwrap_or(fallback),
        Some(Value::String(s)) => DateTime::parse_from_rfc3339(&s.trim().replace('Z', "+00:00"))
            .map(|dt| dt.with_timezone(&Utc))
            .ok()
            .or_else(|| s.trim().parse::<i64>().ok().and_then(sql_epoch_to_utc))
            .unwrap_or(fallback),
        _ => fallback,
    }
}

pub(crate) fn filter_active_cached<'a>(
    sessions: impl IntoIterator<Item = &'a AgentSession>,
    now: DateTime<Utc>,
) -> Vec<AgentSession> {
    sessions
        .into_iter()
        .filter(|s| {
            let ttl = if s.phase == "completed" {
                WATCHER_COMPLETED_TTL_SECS
            } else {
                WATCHER_ACTIVE_LOOKBACK_SECS
            };
            s.phase == "waiting_approval" || is_fresh_within(now, s.updated_at, ttl)
        })
        .cloned()
        .collect()
}

/// Safe lower-bound Unix seconds cutoff that preserves both second- and millisecond-epoch rows.
pub(crate) fn bounded_cutoff_secs(now: DateTime<Utc>) -> i64 {
    now.timestamp().saturating_sub(WATCHER_SQL_LOOKBACK_SECS)
}

/// Probe current `MAX(rowid)` if the table supports `rowid`; returns `None` for `WITHOUT ROWID`.
pub(crate) fn query_max_rowid(conn: &Connection, table: &str) -> Option<i64> {
    let sql = format!("SELECT MAX(rowid) FROM {table}");
    conn.query_row(&sql, [], |r| r.get::<_, Option<i64>>(0))
        .ok()
        .flatten()
}
