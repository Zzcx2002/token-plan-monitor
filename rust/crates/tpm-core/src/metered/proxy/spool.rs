#![forbid(unsafe_code)]

//! Bounded event queue and sanitized overflow spool (`events.log` +
//! `events.log.1` rotation) with `event_id`-based idempotent replay.
//!
//! Security invariant: ONLY structured `MeteredLedgerEvent` metadata lines are
//! persisted. HTTP request/response bodies and headers are NEVER written.

use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use crate::schema::metered_ledger::MeteredLedgerEvent;

pub const MAX_EVENT_QUEUE_SIZE: usize = 4096;
pub const MAX_SPOOL_BYTES: u64 = 10 * 1024 * 1024;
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
    seen_ids: HashSet<String>,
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
        if fs::create_dir_all(dir).is_err() {
            return false;
        }
        let path = dir.join(SPOOL_FILE_NAME);
        let should_rotate = fs::metadata(&path)
            .map(|m| m.len() > self.max_bytes)
            .unwrap_or(false);
        if should_rotate {
            let rotated = dir.join(SPOOL_ROTATED_FILE_NAME);
            let _ = fs::rename(&path, &rotated);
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
        let pending = [dir.join(SPOOL_ROTATED_FILE_NAME), dir.join(SPOOL_FILE_NAME)];
        let mut replayed = 0usize;
        for path in pending {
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
                if state.seen_ids.contains(&ev.id) || !batch_seen.insert(ev.id.clone()) {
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
                state.seen_ids.insert(id);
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
            state.seen_ids.insert(event_id.to_string());
        }
    }
}
