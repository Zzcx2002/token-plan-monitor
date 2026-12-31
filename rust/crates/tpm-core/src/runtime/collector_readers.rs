#![forbid(unsafe_code)]

//! Passive incremental local agent token-log reader wiring for `tpm-win`.
//!
//! Coordinates all 7 read-only readers from `crate::metered::readers`:
//! - JSONL (4): Claude Code, Codex, Antigravity, OpenClaw
//! - Read-only SQLite (3): MiMo Code, OpenCode, Hermes
//!
//! Persists cursors atomically to `metered/log_cursors.json` (`v, cursors,
//! sqlite_cursors, hermes_cursors`) only when cursors advance and after
//! `upsert_events_dual_write` succeeds, and rolls back in-memory cursors on
//! persist failure. Missing or locked directories/SQLite files never panic.

#[path = "collector_readers_persist.rs"]
mod collector_readers_persist;
#[path = "collector_roots.rs"]
pub(crate) mod collector_roots;
#[path = "collector_watchers.rs"]
pub(crate) mod collector_watchers;

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use crate::ledger::dual_write::upsert_events_dual_write_with_cancel;
use crate::ledger::{compute_events_dir_fingerprint, MeteredLedger};
use crate::metered::pricing::PriceRule;
use crate::metered::readers::hermes_reader::HermesSqliteTokenReader;
use crate::metered::readers::jsonl_reader::{JsonlLogKind, JsonlLogReader};
use crate::metered::readers::sqlite_reader::{SqliteAgentKind, SqliteSessionTokenReader};
use crate::metered::readers::{file_mtime_ns_and_size, norm_path_key, OrcaHintIndex};
use crate::schema::metered::MeteredLogReaderConfig;
use crate::schema::metered_ledger::MeteredLedgerEvent;
use chrono::{DateTime, Utc};
use serde_json::{Map, Value};

use self::collector_readers_persist::{
    dedup_events_by_rank_with_cancel, load_cursors_from_disk, save_cursors_merged,
};
use self::collector_roots::discover_default_roots_cached_with_cancel;
use self::collector_watchers::RootWatcherSet;
use crate::runtime::collector::collector_perf::{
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
    pub cursors_saved: bool,
    pub new_events_fingerprint: Option<String>,
    pub ledger_error: bool,
    pub cancelled: bool,
}

/// Persistent incremental state across background collector cycles.
pub struct LocalLogReaderState {
    cursor_path: PathBuf,
    pricing_path: PathBuf,
    jsonl: JsonlLogReader,
    sqlite: SqliteSessionTokenReader,
    hermes: HermesSqliteTokenReader,
    extra_top: Map<String, Value>,
    loaded: bool,
    last_pricing_sig: Option<(i64, u64)>,
    pricing_overrides: Vec<PriceRule>,
    tier_state: RootScanTierState,
    root_watchers: RootWatcherSet,
    dsh_watermarks: std::collections::BTreeMap<String, Value>,
    dsh_hydrated: bool,
    pending_dsh_dirty: bool,
    pending_dsh_watermarks: Option<std::collections::BTreeMap<String, Value>>,
    pending_watcher_events: Vec<MeteredLedgerEvent>,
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
            extra_top: Map::new(),
            loaded: false,
            last_pricing_sig: None,
            pricing_overrides: Vec::new(),
            tier_state: RootScanTierState::new(),
            root_watchers: RootWatcherSet::new(),
            dsh_watermarks: std::collections::BTreeMap::new(),
            dsh_hydrated: false,
            pending_dsh_dirty: false,
            pending_dsh_watermarks: None,
            pending_watcher_events: Vec::new(),
            #[cfg(test)]
            last_roots_scanned: 0,
        }
    }

    #[cfg(all(test, windows))]
    pub(crate) fn watched_root_count(&self) -> usize {
        self.root_watchers.watcher_count()
    }

    #[inline(never)]
    pub fn ensure_loaded(&mut self) {
        if self.loaded {
            return;
        }
        self.loaded = load_cursors_from_disk(
            &self.cursor_path,
            &mut self.jsonl,
            &mut self.sqlite,
            &mut self.hermes,
            &mut self.dsh_watermarks,
            &mut self.extra_top,
        );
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
        self.pricing_overrides =
            crate::runtime::collector_proxy::load_pricing_overrides_from_path(&self.pricing_path);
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
        let mut lw = crate::agent::log_watchers::LogWatcherState::new();
        let never = AtomicBool::new(false);
        self.poll_and_persist_cached_with_cancel(
            data_dir,
            cfg,
            ledger,
            local_proxy_ports,
            now,
            &mut orca_cache,
            &mut lw,
            &[],
            true,
            Instant::now(),
            &never,
        )
    }

    pub(crate) fn poll_log_watchers_into_pending(
        &mut self,
        roots: &crate::agent::log_watchers::LogWatcherRoots,
        log_watchers: &mut crate::agent::log_watchers::LogWatcherState,
        enabled_agents: &[String],
        now: DateTime<Utc>,
    ) {
        self.ensure_loaded();
        let (evs, changed, wm) = collector_readers_persist::poll_dsh_and_watchers(
            &mut self.dsh_hydrated,
            &self.dsh_watermarks,
            roots,
            log_watchers,
            enabled_agents,
            now,
        );
        self.pending_watcher_events = evs;
        self.pending_dsh_dirty = changed;
        self.pending_dsh_watermarks = wm;
    }

    /// Cached, hot/cold-tiered poll with cooperative shutdown cancellation.
    #[allow(clippy::too_many_arguments)]
    pub(crate) fn poll_and_persist_cached_with_cancel(
        &mut self,
        data_dir: &Path,
        cfg: &MeteredLogReaderConfig,
        ledger: &mut MeteredLedger,
        local_proxy_ports: &[u16],
        now: DateTime<Utc>,
        orca_cache: &mut OrcaSqliteCache,
        log_watchers: &mut crate::agent::log_watchers::LogWatcherState,
        enabled_agents: &[String],
        force_scan: bool,
        now_inst: Instant,
        stop_flag: &AtomicBool,
    ) -> ReaderPollOutcome {
        if stop_flag.load(Ordering::Acquire) {
            return ReaderPollOutcome {
                cancelled: true,
                ..ReaderPollOutcome::default()
            };
        }
        if !cfg.enabled {
            return ReaderPollOutcome::default();
        }
        let Some(roots) = discover_default_roots_cached_with_cancel(
            data_dir,
            cfg.orca_enabled,
            orca_cache,
            now,
            stop_flag,
        ) else {
            return ReaderPollOutcome {
                cancelled: true,
                ..ReaderPollOutcome::default()
            };
        };
        let lw_roots = crate::agent::log_watchers::LogWatcherRoots::default_for_host();
        self.poll_log_watchers_into_pending(&lw_roots, log_watchers, enabled_agents, now);
        self.poll_with_roots_tiered_with_cancel(
            data_dir,
            cfg,
            &roots,
            ledger,
            local_proxy_ports,
            now,
            force_scan,
            now_inst,
            stop_flag,
        )
    }

    /// Poll explicit roots (used by both production and isolated unit tests).
    pub fn poll_with_roots(
        &mut self,
        data_dir: &Path,
        cfg: &MeteredLogReaderConfig,
        roots: &LocalLogRoots,
        ledger: &mut MeteredLedger,
        local_proxy_ports: &[u16],
        now: DateTime<Utc>,
    ) -> ReaderPollOutcome {
        let never = AtomicBool::new(false);
        self.poll_with_roots_tiered_with_cancel(
            data_dir,
            cfg,
            roots,
            ledger,
            local_proxy_ports,
            now,
            true,
            Instant::now(),
            &never,
        )
    }

    /// Poll explicit roots with cooperative cancel (used by isolated cancel unit tests).
    #[cfg(test)]
    #[allow(clippy::too_many_arguments)]
    pub fn poll_with_roots_with_cancel(
        &mut self,
        data_dir: &Path,
        cfg: &MeteredLogReaderConfig,
        roots: &LocalLogRoots,
        ledger: &mut MeteredLedger,
        local_proxy_ports: &[u16],
        now: DateTime<Utc>,
        stop_flag: &AtomicBool,
    ) -> ReaderPollOutcome {
        self.poll_with_roots_tiered_with_cancel(
            data_dir,
            cfg,
            roots,
            ledger,
            local_proxy_ports,
            now,
            true,
            Instant::now(),
            stop_flag,
        )
    }

    /// Poll explicit roots with hot/cold tiering (cold unchanged roots skipped until 5m/mtime/force).
    #[cfg(test)]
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
        let never = AtomicBool::new(false);
        self.poll_with_roots_tiered_with_cancel(
            data_dir,
            cfg,
            roots,
            ledger,
            local_proxy_ports,
            now,
            force_scan,
            now_inst,
            &never,
        )
    }

    /// Poll explicit roots with hot/cold tiering and cooperative shutdown cancellation.
    /// On cancel, restores in-memory cursors, skips `log_cursors.json` write, and skips tier updates.
    #[inline(never)]
    #[allow(clippy::too_many_arguments)]
    pub(crate) fn poll_with_roots_tiered_with_cancel(
        &mut self,
        data_dir: &Path,
        cfg: &MeteredLogReaderConfig,
        roots: &LocalLogRoots,
        ledger: &mut MeteredLedger,
        local_proxy_ports: &[u16],
        now: DateTime<Utc>,
        force_scan: bool,
        now_inst: Instant,
        stop_flag: &AtomicBool,
    ) -> ReaderPollOutcome {
        let is_cancelled = || stop_flag.load(Ordering::Acquire);
        let cancel_out = || ReaderPollOutcome {
            cancelled: true,
            ..ReaderPollOutcome::default()
        };
        if is_cancelled() {
            return cancel_out();
        }
        if !cfg.enabled {
            return ReaderPollOutcome::default();
        }
        self.ensure_loaded();
        self.refresh_pricing_overrides();
        if is_cancelled() {
            return cancel_out();
        }

        let snap_jsonl = self.jsonl.clone();
        let snap_sqlite = self.sqlite.clone();
        let snap_hermes = self.hermes.clone();
        let snap_dsh = self.dsh_watermarks.clone();
        let rollback = |this: &mut Self| {
            this.jsonl = snap_jsonl;
            this.sqlite = snap_sqlite;
            this.hermes = snap_hermes;
            this.dsh_watermarks = snap_dsh;
            ReaderPollOutcome {
                cancelled: true,
                ..ReaderPollOutcome::default()
            }
        };
        let overrides = &self.pricing_overrides;
        let orca_idx = roots.orca_index.as_ref();

        let mut events: Vec<MeteredLedgerEvent> = std::mem::take(&mut self.pending_watcher_events);
        let mut dirty = std::mem::take(&mut self.pending_dsh_dirty);
        if let Some(wm) = self.pending_dsh_watermarks.take() {
            self.dsh_watermarks = wm;
        }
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
                if is_cancelled() {
                    return rollback(self);
                }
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
                let Some((evs, d)) = self.jsonl.scan_root_with_cancel(
                    root,
                    kind,
                    overrides,
                    orca_idx,
                    *is_orca,
                    &is_cancelled,
                ) else {
                    return rollback(self);
                };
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
                if is_cancelled() {
                    return rollback(self);
                }
                let key = norm_path_key(db);
                let sig = root_activity_sig(db, true);
                if !self.tier_state.should_scan(&key, sig, force_scan, now_inst) {
                    continue;
                }
                _scanned_count += 1;
                let Some((evs, d)) = self.sqlite.poll_db_with_cancel(
                    db,
                    kind,
                    overrides,
                    orca_idx,
                    *is_orca,
                    &is_cancelled,
                ) else {
                    return rollback(self);
                };
                pending_tiers.push((key, sig, !evs.is_empty() || d));
                events.extend(evs);
                dirty |= d;
            }
        }
        if cfg.hermes_enabled {
            for (db, is_orca) in &roots.hermes_dbs {
                if is_cancelled() {
                    return rollback(self);
                }
                let key = norm_path_key(db);
                let sig = root_activity_sig(db, true);
                if !self.tier_state.should_scan(&key, sig, force_scan, now_inst) {
                    continue;
                }
                _scanned_count += 1;
                let Some((evs, d)) = self.hermes.poll_db_with_cancel(
                    db,
                    overrides,
                    orca_idx,
                    *is_orca,
                    local_proxy_ports,
                    now,
                    &is_cancelled,
                ) else {
                    return rollback(self);
                };
                pending_tiers.push((key, sig, !evs.is_empty() || d));
                events.extend(evs);
                dirty |= d;
            }
        }
        #[cfg(test)]
        {
            self.last_roots_scanned = _scanned_count;
        }

        let Some(deduped) = dedup_events_by_rank_with_cancel(events, &is_cancelled) else {
            return rollback(self);
        };
        if is_cancelled() {
            return rollback(self);
        }
        let events_dir = data_dir.join("metered").join("events");
        let mut events_written = 0usize;
        let mut new_events_fingerprint = None;

        if !deduped.is_empty() {
            match upsert_events_dual_write_with_cancel(ledger, &events_dir, &deduped, &is_cancelled)
            {
                Ok(Some(n)) => {
                    events_written = n;
                    if let Ok(fp) = ledger.imported_jsonl_fingerprint() {
                        new_events_fingerprint = fp;
                    }
                    if new_events_fingerprint.is_none() {
                        new_events_fingerprint = compute_events_dir_fingerprint(&events_dir).ok();
                    }
                }
                Ok(None) => return rollback(self),
                Err(err) => {
                    log_err_display("collector_readers", "upsert_events_dual_write failed", &err);
                    let _ = rollback(self);
                    return ReaderPollOutcome {
                        ledger_error: true,
                        ..ReaderPollOutcome::default()
                    };
                }
            }
        }

        if is_cancelled() {
            return rollback(self);
        }
        let _saved = if dirty {
            let ok = self.save_cursors_merged();
            if !ok {
                let _ = rollback(self);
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
            cursors_saved: _saved,
            new_events_fingerprint,
            ledger_error: false,
            cancelled: false,
        }
    }

    #[inline(never)]
    fn save_cursors_merged(&self) -> bool {
        save_cursors_merged(
            &self.cursor_path,
            &self.extra_top,
            &self.jsonl,
            &self.sqlite,
            &self.hermes,
            &self.dsh_watermarks,
        )
    }
}

type PendingTierUpdate = (String, Option<(i64, u64, i64, u64)>, bool);
