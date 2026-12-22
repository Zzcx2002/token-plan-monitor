#![forbid(unsafe_code)]

//! Bounded event queue and sanitized overflow spool (`events.log` +
//! `events.log.1` rotation) with `event_id`-based idempotent replay.
//!
//! Security invariant: ONLY structured `MeteredLedgerEvent` metadata lines are
//! persisted. HTTP request/response bodies and headers are NEVER written.

use std::collections::{HashSet, VecDeque};
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use crate::atomic_io::is_unsafe_path;
use crate::schema::metered_ledger::MeteredLedgerEvent;

pub const MAX_EVENT_QUEUE_SIZE: usize = 4096;
pub const MAX_SPOOL_BYTES: u64 = 10 * 1024 * 1024;
pub const MAX_SEEN_IDS: usize = 8192;
pub const SPOOL_FILE_NAME: &str = "events.log";
pub const SPOOL_ROTATED_FILE_NAME: &str = "events.log.1";
pub const REPLAY_BATCH_SIZE: usize = 64;

/// Callback invoked with batches of structured ledger events.
/// Returns `true` if all events in the batch were accepted/persisted.
pub type EventBatchSink = Arc<dyn Fn(&[MeteredLedgerEvent]) -> bool + Send + Sync + 'static>;

/// Overflow spool manager backed by `events.log` and `events.log.1`.
#[derive(Debug, Clone)]
pub struct EventSpool {
    dir: Option<PathBuf>,
    max_bytes: u64,
    state: Arc<Mutex<SpoolState>>,
}

#[derive(Debug, Default)]
struct SpoolState {
    seen_set: HashSet<String>,
    seen_order: VecDeque<String>,
}

impl SpoolState {
    fn contains(&self, id: &str) -> bool {
        self.seen_set.contains(id)
    }

    fn record(&mut self, id: String) {
        if self.seen_set.contains(&id) {
            return;
        }
        while self.seen_order.len() >= MAX_SEEN_IDS {
            if let Some(oldest) = self.seen_order.pop_front() {
                self.seen_set.remove(&oldest);
            }
        }
        self.seen_set.insert(id.clone());
        self.seen_order.push_back(id);
    }

    #[cfg(test)]
    fn len(&self) -> usize {
        self.seen_set.len()
    }
}

impl EventSpool {
    pub fn new(dir: Option<PathBuf>) -> Self {
        Self::with_max_bytes(dir, MAX_SPOOL_BYTES)
    }

    pub fn with_max_bytes(dir: Option<PathBuf>, max_bytes: u64) -> Self {
        Self {
            dir,
            max_bytes: max_bytes.max(1),
            state: Arc::new(Mutex::new(SpoolState::default())),
        }
    }

    pub fn dir(&self) -> Option<&Path> {
        self.dir.as_deref()
    }

    /// Return `true` if either `events.log.1` or `events.log` currently exists.
    pub fn has_spooled_files(&self) -> bool {
        let Some(dir) = &self.dir else {
            return false;
        };
        dir.join(SPOOL_ROTATED_FILE_NAME).exists() || dir.join(SPOOL_FILE_NAME).exists()
    }

    /// Persist a single sanitized `MeteredLedgerEvent` line to `events.log`,
    /// rotating to `events.log.1` once the active file exceeds `max_bytes`.
    /// Rejects symlinks and Windows unsafe reparse points, and refuses
    /// unbounded append if rotation fails while the file still exceeds `max_bytes`.
    pub fn spool_event(&self, event: &MeteredLedgerEvent) -> bool {
        let Some(dir) = &self.dir else {
            return false;
        };
        let Ok(line) = serde_json::to_string(event) else {
            return false;
        };
        let Ok(_guard) = self.state.lock() else {
            return false;
        };
        if is_unsafe_path(dir) {
            return false;
        }
        if fs::create_dir_all(dir).is_err() || is_unsafe_path(dir) {
            return false;
        }
        let path = dir.join(SPOOL_FILE_NAME);
        let rotated = dir.join(SPOOL_ROTATED_FILE_NAME);
        if is_unsafe_path(&path) || is_unsafe_path(&rotated) {
            return false;
        }
        let should_rotate = fs::symlink_metadata(&path)
            .map(|m| m.is_file() && m.len() > self.max_bytes)
            .unwrap_or(false);
        if should_rotate && fs::rename(&path, &rotated).is_err() {
            let still_oversized = fs::symlink_metadata(&path)
                .map(|m| m.len() > self.max_bytes)
                .unwrap_or(true);
            if still_oversized {
                return false;
            }
        }
        if is_unsafe_path(&path) {
            return false;
        }
        let Ok(mut file) = OpenOptions::new().create(true).append(true).open(&path) else {
            return false;
        };
        file.write_all(line.as_bytes()).is_ok() && file.write_all(b"\n").is_ok()
    }

    /// Replay `events.log.1` then `events.log` into `sink` with `event_id`
    /// deduplication. Removes each spool file only after all of its events
    /// succeed delivery. Returns the number of newly delivered events.
    pub fn replay_with_sink(&self, sink: &EventBatchSink) -> usize {
        let Some(dir) = &self.dir else {
            return 0;
        };
        let Ok(mut state) = self.state.lock() else {
            return 0;
        };
        if is_unsafe_path(dir) {
            return 0;
        }
        let pending = [dir.join(SPOOL_ROTATED_FILE_NAME), dir.join(SPOOL_FILE_NAME)];
        let mut replayed = 0usize;
        for path in pending {
            if is_unsafe_path(&path) {
                break;
            }
            if !path.exists() {
                continue;
            }
            let Ok(file) = fs::File::open(&path) else {
                break;
            };
            let reader = BufReader::new(file);
            let mut events = Vec::new();
            let mut file_ids = Vec::new();
            let mut batch_seen = HashSet::new();
            for line_res in reader.lines() {
                let Ok(line) = line_res else {
                    break;
                };
                let trimmed = line.trim();
                if trimmed.is_empty() {
                    continue;
                }
                let Ok(ev) = serde_json::from_str::<MeteredLedgerEvent>(trimmed) else {
                    continue;
                };
                if ev.id.trim().is_empty() {
                    continue;
                }
                if state.contains(&ev.id) || !batch_seen.insert(ev.id.clone()) {
                    continue;
                }
                file_ids.push(ev.id.clone());
                events.push(ev);
            }

            let mut all_ok = true;
            for chunk in events.chunks(REPLAY_BATCH_SIZE) {
                if !sink(chunk) {
                    all_ok = false;
                    break;
                }
            }
            if !all_ok {
                break;
            }
            if fs::remove_file(&path).is_err() {
                break;
            }
            for id in file_ids {
                state.record(id);
            }
            replayed += events.len();
        }
        replayed
    }

    /// Parse and deduplicate spool lines from JSONL strings (pure helper for
    /// tests and Golden Oracle verification).
    pub fn dedup_replay_lines(lines: &[String]) -> Vec<MeteredLedgerEvent> {
        let mut seen = HashSet::new();
        let mut out = Vec::new();
        for line in lines {
            let trimmed = line.trim();
            if trimmed.is_empty() {
                continue;
            }
            let Ok(mut ev) = serde_json::from_str::<MeteredLedgerEvent>(trimmed) else {
                continue;
            };
            if ev.id.trim().is_empty() {
                continue;
            }
            ev.normalize_in_place();
            if seen.insert(ev.id.clone()) {
                out.push(ev);
            }
        }
        out
    }

    /// Record an `event_id` as already delivered so a subsequent replay skips it.
    pub fn mark_delivered(&self, event_id: &str) {
        if let Ok(mut state) = self.state.lock() {
            state.record(event_id.to_string());
        }
    }

    #[cfg(test)]
    pub(crate) fn seen_count(&self) -> usize {
        self.state.lock().map(|s| s.len()).unwrap_or(0)
    }

    #[cfg(test)]
    pub(crate) fn has_seen(&self, event_id: &str) -> bool {
        self.state
            .lock()
            .map(|s| s.contains(event_id))
            .unwrap_or(false)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::schema::metered_ledger::TokenUsageBreakdown;

    fn sample_event(id: &str) -> MeteredLedgerEvent {
        MeteredLedgerEvent {
            v: 1,
            id: id.to_string(),
            t: "2026-12-22T12:00:00Z".to_string(),
            account_id: "acct".to_string(),
            provider: "deepseek".to_string(),
            model: "deepseek-chat".to_string(),
            usage: TokenUsageBreakdown::default(),
            estimated_cost: None,
            cache_saved_cost: None,
            currency: "CNY".to_string(),
            pricing_rule_id: None,
            status_code: 200,
            latency_ms: 10,
            source: "local_proxy".to_string(),
            rid: None,
            host: None,
            extra: Default::default(),
        }
    }

    #[test]
    fn seen_ids_ring_stays_bounded_at_max_and_dedups_recent() {
        let spool = EventSpool::new(None);
        for i in 0..20_000 {
            spool.mark_delivered(&format!("px-{i}"));
        }
        assert!(spool.seen_count() <= MAX_SEEN_IDS);
        assert_eq!(spool.seen_count(), MAX_SEEN_IDS);
        assert!(!spool.has_seen("px-0"));
        assert!(!spool.has_seen("px-11807"));
        assert!(spool.has_seen("px-11808"));
        assert!(spool.has_seen("px-19999"));
    }

    #[test]
    fn spool_refuses_append_when_rotation_fails_on_oversized_file() {
        let tmp = std::env::temp_dir().join(format!("tpm-spool-rotfail-{}", uuid::Uuid::new_v4()));
        let _ = fs::create_dir_all(&tmp);
        let rotated_dir = tmp.join(SPOOL_ROTATED_FILE_NAME);
        let _ = fs::create_dir_all(rotated_dir.join("blocker"));
        let spool = EventSpool::with_max_bytes(Some(tmp.clone()), 64);
        assert!(spool.spool_event(&sample_event("px-first")));
        let size_after_first = fs::symlink_metadata(tmp.join(SPOOL_FILE_NAME))
            .map(|m| m.len())
            .unwrap_or(0);
        assert!(size_after_first > 64);
        assert!(!spool.spool_event(&sample_event("px-second")));
        let size_after_second = fs::symlink_metadata(tmp.join(SPOOL_FILE_NAME))
            .map(|m| m.len())
            .unwrap_or(0);
        assert_eq!(size_after_first, size_after_second);
        let _ = fs::remove_dir_all(&tmp);
    }

    #[cfg(windows)]
    #[test]
    fn spool_refuses_windows_junction_reparse_point() {
        use std::process::Command;
        let base = std::env::temp_dir().join(format!("tpm-spool-junc-{}", uuid::Uuid::new_v4()));
        let real_dir = base.join("real");
        let link_dir = base.join("link");
        let _ = fs::create_dir_all(&real_dir);
        let status = Command::new("cmd")
            .args([
                "/c",
                "mklink",
                "/J",
                &link_dir.to_string_lossy(),
                &real_dir.to_string_lossy(),
            ])
            .status();
        if status.is_ok_and(|s| s.success()) {
            let spool = EventSpool::new(Some(link_dir));
            assert!(!spool.spool_event(&sample_event("px-blocked")));
            let sink: EventBatchSink = Arc::new(|_| true);
            assert_eq!(spool.replay_with_sink(&sink), 0);
        }
        let _ = fs::remove_dir_all(&base);
    }
}
