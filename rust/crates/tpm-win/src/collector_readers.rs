#![forbid(unsafe_code)]

//! Passive incremental local agent token-log reader wiring for `tpm-win`.
//!
//! Coordinates all 7 read-only readers from `tpm_core::metered::readers`:
//! - JSONL (4): Claude Code, Codex, Antigravity, OpenClaw
//! - Read-only SQLite (3): MiMo Code, OpenCode, Hermes
//!
//! Persists cursors atomically to `metered/log_cursors.json` (`v, cursors,
//! sqlite_cursors, hermes_cursors`) only when cursors advance and after
//! `upsert_events_dual_write` succeeds, and rolls back in-memory cursors on
//! persist failure. Missing or locked directories/SQLite files never panic.

#[path = "collector_roots.rs"]
mod collector_roots;
#[path = "collector_watchers.rs"]
pub(crate) mod collector_watchers;

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Instant;

use chrono::{DateTime, Utc};
use serde_json::Value;
use tpm_core::atomic_io::{atomic_write_bytes, is_unsafe_path};
use tpm_core::ledger::dual_write::upsert_events_dual_write;
use tpm_core::ledger::{compute_events_dir_fingerprint, MeteredLedger};
use tpm_core::metered::pricing::PriceRule;
use tpm_core::metered::readers::hermes_reader::HermesSqliteTokenReader;
use tpm_core::metered::readers::jsonl_reader::{JsonlLogKind, JsonlLogReader, MAX_TRACKED_CURSORS};
use tpm_core::metered::readers::sqlite_reader::{SqliteAgentKind, SqliteSessionTokenReader};
use tpm_core::metered::readers::{file_mtime_ns_and_size, norm_path_key, OrcaHintIndex};
use tpm_core::schema::metered::{
    HermesCursorEntry, JsonlCursorEntry, LogCursorsFile, MeteredLogReaderConfig,
    MeteredPricingFile, SqliteCursorEntry,
};
use tpm_core::schema::metered_ledger::MeteredLedgerEvent;

use self::collector_roots::discover_default_roots_cached;
use self::collector_watchers::RootWatcherSet;
use crate::collector::collector_perf::{
    log_err_display, root_activity_sig, OrcaSqliteCache, RootScanTierState,
};

/// Explicit scan roots (allows deterministic isolated tests without touching host home dirs).
#[derive(Debug, Clone, Default)]
pub struct LocalLogRoots {
    pub claude_roots: Vec<(PathBuf, bool)>,
    pub codex_roots: Vec<(PathBuf, bool)>,
    pub antigravity_roots: Vec<(PathBuf, bool)>,
    pub openclaw_roots: Vec<(PathBuf, bool)>,
    pub mimocode_dbs: Vec<(PathBuf, bool)>,
    pub opencode_dbs: Vec<(PathBuf, bool)>,
    pub hermes_dbs: Vec<(PathBuf, bool)>,
    pub orca_index: Option<OrcaHintIndex>,
}

/// Summary of one incremental passive log poll cycle.
#[derive(Debug, Clone, Default)]
pub struct ReaderPollOutcome {
    pub events_written: usize,
    #[cfg(test)]
    pub cursors_saved: bool,
    pub new_events_fingerprint: Option<String>,
    pub ledger_error: bool,
}

/// Persistent incremental state across background collector cycles.
pub struct LocalLogReaderState {
    cursor_path: PathBuf,
    pricing_path: PathBuf,
    jsonl: JsonlLogReader,
    sqlite: SqliteSessionTokenReader,
    hermes: HermesSqliteTokenReader,
    extra_top: BTreeMap<String, Value>,
    loaded: bool,
    last_pricing_sig: Option<(i64, u64)>,
    pricing_overrides: Vec<PriceRule>,
    tier_state: RootScanTierState,
    root_watchers: RootWatcherSet,
    #[cfg(test)]
    pub(crate) last_roots_scanned: usize,
}

impl LocalLogReaderState {
    pub fn new(data_dir: &Path) -> Self {
        Self {
            cursor_path: data_dir.join("metered").join("log_cursors.json"),
            pricing_path: data_dir.join("metered_pricing.json"),
            jsonl: JsonlLogReader::new(),
            sqlite: SqliteSessionTokenReader::new(),
            hermes: HermesSqliteTokenReader::new(),
            extra_top: BTreeMap::new(),
            loaded: false,
            last_pricing_sig: None,
            pricing_overrides: Vec::new(),
            tier_state: RootScanTierState::new(),
            root_watchers: RootWatcherSet::new(),
            #[cfg(test)]
            last_roots_scanned: 0,
        }
    }

    #[cfg(test)]
    pub(crate) fn watched_root_count(&self) -> usize {
        self.root_watchers.watcher_count()
    }

    #[inline(never)]
    pub fn ensure_loaded(&mut self) {
        if self.loaded {
            return;
        }
        if is_unsafe_path(&self.cursor_path) {
            self.loaded = true;
            return;
        }
        let bytes = match fs::read(&self.cursor_path) {
            Ok(b) => b,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                self.loaded = true;
                return;
            }
            Err(_) => {
                // Transient IO/lock error: keep `loaded = false` so next cycle retries.
                return;
            }
        };
        self.loaded = true;
        let Ok(raw_val) = serde_json::from_slice::<Value>(&bytes) else {
            return;
        };
        let Some(obj) = raw_val.as_object() else {
            return;
        };
        if let Some(entries_val) = obj.get("cursors").and_then(Value::as_object) {
            let parsed = entries_val
                .iter()
                .filter_map(|(k, v)| {
                    serde_json::from_value::<JsonlCursorEntry>(v.clone())
                        .ok()
                        .map(|e| (k.clone(), e))
                })
                .collect();
            self.jsonl.load_cursors(&parsed);
        }
        if let Some(sq) = obj.get("sqlite_cursors") {
            self.sqlite.load_cursors(sq);
        }
        if let Some(hm) = obj.get("hermes_cursors") {
            self.hermes.load_cursors(hm);
        }
        for (k, v) in obj {
            if !matches!(
                k.as_str(),
                "v" | "cursors" | "sqlite_cursors" | "hermes_cursors"
            ) {
                self.extra_top.insert(k.clone(), v.clone());
            }
        }
    }

    fn refresh_pricing_overrides(&mut self) {
        let sig = file_mtime_ns_and_size(&self.pricing_path);
        if sig == self.last_pricing_sig {
            return;
        }
        self.last_pricing_sig = sig;
        self.pricing_overrides.clear();
        if sig.is_none() {
            return;
        }
        let Ok(bytes) = fs::read(&self.pricing_path) else {
            return;
        };
        let Ok(file) = serde_json::from_slice::<MeteredPricingFile>(&bytes) else {
            return;
        };
        for rule in &file.rules {
            if let Ok(parsed) = PriceRule::from_schema(rule) {
                self.pricing_overrides.push(parsed);
            }
        }
    }

    /// Poll all enabled default host roots + optional Orca roots, dual-write new events,
    /// and save `metered/log_cursors.json` atomically only when cursors advance.
    #[allow(dead_code)]
    pub fn poll_and_persist(
        &mut self,
        data_dir: &Path,
        cfg: &MeteredLogReaderConfig,
        ledger: &mut MeteredLedger,
        local_proxy_ports: &[u16],
        now: DateTime<Utc>,
    ) -> ReaderPollOutcome {
        let mut orca_cache = OrcaSqliteCache::new();
        self.poll_and_persist_cached(
            data_dir,
            cfg,
            ledger,
            local_proxy_ports,
            now,
            &mut orca_cache,
            true,
            Instant::now(),
        )
    }

    /// Cached, hot/cold-tiered poll sharing `OrcaSqliteCache` with `collector_agents`.
    #[allow(clippy::too_many_arguments)]
    pub(crate) fn poll_and_persist_cached(
        &mut self,
        data_dir: &Path,
        cfg: &MeteredLogReaderConfig,
        ledger: &mut MeteredLedger,
        local_proxy_ports: &[u16],
        now: DateTime<Utc>,
        orca_cache: &mut OrcaSqliteCache,
        force_scan: bool,
        now_inst: Instant,
    ) -> ReaderPollOutcome {
        if !cfg.enabled {
            return ReaderPollOutcome::default();
        }
        let roots = discover_default_roots_cached(data_dir, cfg.orca_enabled, orca_cache, now);
        self.poll_with_roots_tiered(
            data_dir,
            cfg,
            &roots,
            ledger,
            local_proxy_ports,
            now,
            force_scan,
            now_inst,
        )
    }

    /// Poll explicit roots (used by both production and isolated unit tests).
    #[cfg(test)]
    pub fn poll_with_roots(
        &mut self,
        data_dir: &Path,
        cfg: &MeteredLogReaderConfig,
        roots: &LocalLogRoots,
        ledger: &mut MeteredLedger,
        local_proxy_ports: &[u16],
        now: DateTime<Utc>,
    ) -> ReaderPollOutcome {
        self.poll_with_roots_tiered(
            data_dir,
            cfg,
            roots,
            ledger,
            local_proxy_ports,
            now,
            true,
            Instant::now(),
        )
    }

    /// Poll explicit roots with hot/cold tiering (cold unchanged roots skipped until 5m/mtime/force).
    #[inline(never)]
    #[allow(clippy::too_many_arguments)]
    pub(crate) fn poll_with_roots_tiered(
        &mut self,
        data_dir: &Path,
        cfg: &MeteredLogReaderConfig,
        roots: &LocalLogRoots,
        ledger: &mut MeteredLedger,
        local_proxy_ports: &[u16],
        now: DateTime<Utc>,
        force_scan: bool,
        now_inst: Instant,
    ) -> ReaderPollOutcome {
        if !cfg.enabled {
            return ReaderPollOutcome::default();
        }
        self.ensure_loaded();
        self.refresh_pricing_overrides();

        let snap_jsonl = self.jsonl.clone();
        let snap_sqlite = self.sqlite.clone();
        let snap_hermes = self.hermes.clone();
        let overrides = &self.pricing_overrides;
        let orca_idx = roots.orca_index.as_ref();

        let mut events: Vec<MeteredLedgerEvent> = Vec::new();
        let mut dirty = false;
        let mut pending_tiers: Vec<PendingTierUpdate> = Vec::new();
        let mut _scanned_count = 0usize;
        self.root_watchers.sync_and_poll_roots(roots, cfg);

        for (enabled, items, kind) in [
            (
                cfg.claude_enabled,
                &roots.claude_roots,
                JsonlLogKind::Claude,
            ),
            (cfg.codex_enabled, &roots.codex_roots, JsonlLogKind::Codex),
            (
                cfg.antigravity_enabled,
                &roots.antigravity_roots,
                JsonlLogKind::Antigravity,
            ),
            (
                cfg.openclaw_enabled,
                &roots.openclaw_roots,
                JsonlLogKind::OpenClaw,
            ),
        ] {
            if !enabled {
                continue;
            }
            for (root, is_orca) in items {
                let key = norm_path_key(root);
                let sig = root_activity_sig(root, false);
                let watcher_dirty = self.root_watchers.is_dirty(&key);
                if !self
                    .tier_state
                    .should_scan(&key, sig, force_scan || watcher_dirty, now_inst)
                {
                    continue;
                }
                _scanned_count += 1;
                let (evs, d) = self
                    .jsonl
                    .scan_root(root, kind, overrides, orca_idx, *is_orca);
                pending_tiers.push((key, sig, !evs.is_empty() || d));
                events.extend(evs);
                dirty |= d;
            }
        }
        for (enabled, items, kind) in [
            (
                cfg.mimocode_enabled,
                &roots.mimocode_dbs,
                SqliteAgentKind::MimoCode,
            ),
            (
                cfg.opencode_enabled,
                &roots.opencode_dbs,
                SqliteAgentKind::OpenCode,
            ),
        ] {
            if !enabled {
                continue;
            }
            for (db, is_orca) in items {
                let key = norm_path_key(db);
                let sig = root_activity_sig(db, true);
                if !self.tier_state.should_scan(&key, sig, force_scan, now_inst) {
                    continue;
                }
                _scanned_count += 1;
                let (evs, d) = self.sqlite.poll_db(db, kind, overrides, orca_idx, *is_orca);
                pending_tiers.push((key, sig, !evs.is_empty() || d));
                events.extend(evs);
                dirty |= d;
            }
        }
        if cfg.hermes_enabled {
            for (db, is_orca) in &roots.hermes_dbs {
                let key = norm_path_key(db);
                let sig = root_activity_sig(db, true);
                if !self.tier_state.should_scan(&key, sig, force_scan, now_inst) {
                    continue;
                }
                _scanned_count += 1;
                let (evs, d) =
                    self.hermes
                        .poll_db(db, overrides, orca_idx, *is_orca, local_proxy_ports, now);
                pending_tiers.push((key, sig, !evs.is_empty() || d));
                events.extend(evs);
                dirty |= d;
            }
        }
        #[cfg(test)]
        {
            self.last_roots_scanned = _scanned_count;
        }

        let deduped = dedup_events_by_rank(events);
        let events_dir = data_dir.join("metered").join("events");
        let mut events_written = 0usize;
        let mut new_events_fingerprint = None;

        if !deduped.is_empty() {
            match upsert_events_dual_write(ledger, &events_dir, &deduped) {
                Ok(n) => {
                    events_written = n;
                    if let Ok(fp) = ledger.imported_jsonl_fingerprint() {
                        new_events_fingerprint = fp;
                    }
                    if new_events_fingerprint.is_none() {
                        new_events_fingerprint = compute_events_dir_fingerprint(&events_dir).ok();
                    }
                }
                Err(err) => {
                    log_err_display("collector_readers", "upsert_events_dual_write failed", &err);
                    self.jsonl = snap_jsonl;
                    self.sqlite = snap_sqlite;
                    self.hermes = snap_hermes;
                    return ReaderPollOutcome {
                        ledger_error: true,
                        ..ReaderPollOutcome::default()
                    };
                }
            }
        }

        let _saved = if dirty {
            let ok = self.save_cursors_merged();
            if !ok {
                self.jsonl = snap_jsonl;
                self.sqlite = snap_sqlite;
                self.hermes = snap_hermes;
                return ReaderPollOutcome::default();
            }
            ok
        } else {
            false
        };

        for (key, sig, had_change) in pending_tiers {
            self.tier_state.record_scan(key, sig, had_change, now_inst);
        }

        ReaderPollOutcome {
            events_written,
            #[cfg(test)]
            cursors_saved: _saved,
            new_events_fingerprint,
            ledger_error: false,
        }
    }

    #[inline(never)]
    fn save_cursors_merged(&self) -> bool {
        if is_unsafe_path(&self.cursor_path) {
            return false;
        }
        let disk_val = fs::read(&self.cursor_path)
            .ok()
            .and_then(|b| serde_json::from_slice::<Value>(&b).ok());
        let disk_obj = disk_val.as_ref().and_then(Value::as_object);

        let mut merged_jsonl: BTreeMap<String, JsonlCursorEntry> = self.jsonl.dump_cursors();
        if let Some(disk_cursors) = disk_obj
            .and_then(|o| o.get("cursors"))
            .and_then(Value::as_object)
        {
            for (k, v) in disk_cursors {
                if !merged_jsonl.contains_key(k) {
                    if let Ok(entry) = serde_json::from_value::<JsonlCursorEntry>(v.clone()) {
                        merged_jsonl.insert(k.clone(), entry);
                    }
                }
            }
        }
        let mut ranked: Vec<(String, JsonlCursorEntry)> = merged_jsonl.into_iter().collect();
        ranked.sort_by_key(|(_, entry)| std::cmp::Reverse(entry.mtime_ns));
        ranked.truncate(MAX_TRACKED_CURSORS);
        let cursors: BTreeMap<String, JsonlCursorEntry> = ranked.into_iter().collect();

        let sqlite_cursors = merge_cursor_maps(
            self.sqlite.dump_cursors(),
            disk_obj.and_then(|o| o.get("sqlite_cursors")),
        )
        .map(|m| {
            m.into_iter()
                .map(|(k, fields)| (k, SqliteCursorEntry { fields }))
                .collect()
        });
        let hermes_cursors = merge_cursor_maps(
            self.hermes.dump_cursors(),
            disk_obj.and_then(|o| o.get("hermes_cursors")),
        )
        .map(|m| {
            m.into_iter()
                .map(|(k, fields)| (k, HermesCursorEntry { fields }))
                .collect()
        });

        let file = LogCursorsFile {
            v: 1,
            cursors,
            sqlite_cursors,
            hermes_cursors,
            extra: self.extra_top.clone(),
        };
        let bytes = match serde_json::to_vec(&file) {
            Ok(b) => b,
            Err(err) => {
                log_err_display("collector_readers", "cursor serialize failed", &err);
                return false;
            }
        };
        if let Some(parent) = self.cursor_path.parent() {
            if let Err(err) = fs::create_dir_all(parent) {
                log_err_display("collector_readers", "cursor mkdir failed", &err);
                return false;
            }
        }
        match atomic_write_bytes(&self.cursor_path, &bytes, false) {
            Ok(()) => true,
            Err(err) => {
                log_err_display("collector_readers", "cursor write failed", &err);
                false
            }
        }
    }
}

type PendingTierUpdate = (String, Option<(i64, u64, i64, u64)>, bool);

fn merge_cursor_maps(
    current: BTreeMap<String, Value>,
    disk: Option<&Value>,
) -> Option<BTreeMap<String, BTreeMap<String, Value>>> {
    let mut merged: BTreeMap<String, BTreeMap<String, Value>> = BTreeMap::new();
    if let Some(obj) = disk.and_then(Value::as_object) {
        for (k, v) in obj {
            if let Some(map) = v.as_object() {
                merged.insert(
                    k.clone(),
                    map.iter()
                        .map(|(mk, mv)| (mk.clone(), mv.clone()))
                        .collect(),
                );
            }
        }
    }
    for (k, v) in current {
        if let Value::Object(map) = v {
            merged.insert(k, map.into_iter().collect());
        }
    }
    (!merged.is_empty()).then_some(merged)
}

#[inline(never)]
fn dedup_events_by_rank(events: Vec<MeteredLedgerEvent>) -> Vec<MeteredLedgerEvent> {
    let mut out: Vec<MeteredLedgerEvent> = Vec::with_capacity(events.len());
    for ev in events {
        if let Some(pos) = out.iter().position(|p| p.id == ev.id) {
            if event_dedup_rank(&ev) > event_dedup_rank(&out[pos]) {
                out[pos] = ev;
            }
        } else {
            out.push(ev);
        }
    }
    out
}

fn event_dedup_rank(ev: &MeteredLedgerEvent) -> (i64, i64, i64) {
    let source_rank = if ev.source == "local_proxy" { 1 } else { 0 };
    let u = &ev.usage;
    let reas_extra = match u.reasoning_included_in_output {
        Some(true) => (u.reasoning_tokens - u.output_tokens).max(0),
        Some(false) => u.reasoning_tokens,
        None => {
            if u.reasoning_tokens > u.output_tokens {
                u.reasoning_tokens
            } else {
                0
            }
        }
    };
    let total =
        u.input_tokens + u.output_tokens + u.cache_read_tokens + u.cache_write_tokens + reas_extra;
    (source_rank, u.output_tokens, total)
}
