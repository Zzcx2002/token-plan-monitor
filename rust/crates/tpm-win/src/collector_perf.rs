#![forbid(unsafe_code)]

//! Performance caches, persistent ledger/Orca/tier state, and `LOW-11` settings helpers
//! shared across `collector.rs`, `collector_agents.rs`, `collector_live.rs`, and `collector_readers.rs`.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, UNIX_EPOCH};

use chrono::{DateTime, Utc};
use rust_decimal::Decimal;
use serde_json::Value;
use tpm_core::agent::orca_discovery::{OrcaLiveActivity, OrcaSessionIndex};
use tpm_core::agent::orca_orchestration::RECENT_WINDOW_SECONDS;
use tpm_core::agent::{OrcaOrchestrationSnapshot, OrcaSessionInfo};
use tpm_core::atomic_io::is_unsafe_path;
use tpm_core::ledger::MeteredLedger;
use tpm_core::metered::readers::{companion_sqlite_path, file_mtime_ns_and_size, OrcaHintIndex};
use tpm_core::providers::antigravity::{
    default_daemon_dirs, discover_daemon_file_servers, parse_csrf_and_endpoints_from_args,
    LocalServerEndpoint, ServerDiscovery,
};
use tpm_core::schema::config::ConfigFile;
use tpm_core::sys_win::process_spi::SpiProcessRow;

use crate::collector_orca_agents::{
    load_orca_domain_bundle, load_orca_profile_maps, resolve_profile_db_path, ProfileWorkspaceMaps,
    ORCA_COMPLETED_TTL_SECS, ORCA_LIVE_LOOKBACK_SECS,
};

pub(crate) const ANTIGRAVITY_EXES: &[&str] = &[
    "language_server.exe",
    "language_server_windows_x64.exe",
    "antigravity.exe",
];

pub(crate) const CHECKPOINT_INTERVAL: Duration = Duration::from_secs(10 * 60);
pub(crate) const CHECKPOINT_WRITE_THRESHOLD: u64 = 50;

pub(crate) const HOT_ROOT_WINDOW: Duration = Duration::from_secs(10 * 60);
pub(crate) const COLD_ROOT_SCAN_INTERVAL: Duration = Duration::from_secs(5 * 60);

pub(crate) const DEFAULT_LOCAL_POLL_SECS: u64 = 30;
pub(crate) const MIN_LOCAL_POLL_SECS: u64 = 5;
pub(crate) const MAX_LOCAL_POLL_SECS: u64 = 300;

/// Reuse already-polled `SpiProcessRow` entries for Antigravity loopback discovery.
pub(crate) struct SliceAntigravityDiscovery<'a>(pub(crate) &'a [SpiProcessRow]);

impl ServerDiscovery for SliceAntigravityDiscovery<'_> {
    fn discover(&self) -> Vec<LocalServerEndpoint> {
        let live: Vec<(u32, &str, &str)> = self
            .0
            .iter()
            .filter(|r| ANTIGRAVITY_EXES.contains(&r.image_name.to_ascii_lowercase().as_str()))
            .map(|r| (r.pid, r.image_name.as_str(), r.args.as_str()))
            .collect();
        if live.is_empty() {
            return Vec::new();
        }
        let mut endpoints = discover_daemon_file_servers(&live, &default_daemon_dirs());
        let daemon_pids: HashSet<u32> = endpoints.iter().map(|ep| ep.pid).collect();
        for (pid, _name, args) in live {
            if daemon_pids.contains(&pid) {
                continue;
            }
            let (Some(csrf), port_schemes) = parse_csrf_and_endpoints_from_args(args) else {
                continue;
            };
            for (port, scheme) in port_schemes {
                if let Ok(ep) =
                    LocalServerEndpoint::new(pid, "127.0.0.1", port, csrf.clone(), scheme)
                {
                    endpoints.push(ep);
                }
            }
        }
        endpoints
    }
}

/// `(mtime_ns, size)` signature across `.db`, `-wal`, and `-shm` without opening SQLite.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct TripleFileSig {
    pub(crate) db: Option<(i64, u64)>,
    pub(crate) wal: Option<(i64, u64)>,
    pub(crate) shm: Option<(i64, u64)>,
}

pub(crate) fn sqlite_triple_signature(db_path: &Path) -> TripleFileSig {
    if is_unsafe_path(db_path) {
        return TripleFileSig {
            db: None,
            wal: None,
            shm: None,
        };
    }
    TripleFileSig {
        db: file_mtime_ns_and_size(db_path),
        wal: file_mtime_ns_and_size(&companion_sqlite_path(db_path, "-wal")),
        shm: file_mtime_ns_and_size(&companion_sqlite_path(db_path, "-shm")),
    }
}

/// WAL safety note (M2): we intentionally keep `?mode=ro` + `PRAGMA query_only = ON`
/// (NEVER `immutable=1`, which is unsafe against live writable Orca WAL DBs). On Windows,
/// opening a cleanly closed WAL DB with `?mode=ro` may materialize `-shm` (32 KB) and an
/// empty 0-byte `-wal`; this helper accepts those sidecars only when `.db` and non-empty
/// `-wal` contents did not change mid-read.
fn sig_allows_post_open(pre: &TripleFileSig, post: &TripleFileSig) -> bool {
    pre.db == post.db
        && (pre.wal == post.wal || (pre.wal.is_none() && post.wal.is_some_and(|(_, sz)| sz == 0)))
}

/// Shared strictly read-only cache for Orca `agent-session-domain.db` and `orchestration.db`.
/// Shares both `OrcaSessionIndex` and `OrcaHintIndex` across `collector_readers` and `collector_agents`.
#[derive(Debug, Default)]
pub(crate) struct OrcaSqliteCache {
    orca_dir: Option<PathBuf>,
    domain_sig: Option<TripleFileSig>,
    profile_sig: Option<TripleFileSig>,
    profile_maps: ProfileWorkspaceMaps,
    domain_infos: Vec<OrcaSessionInfo>,
    hint_index: Option<OrcaHintIndex>,
    session_index: Option<OrcaSessionIndex>,
    live_acts: Vec<OrcaLiveActivity>,
    orch_sig: Option<TripleFileSig>,
    orch_snapshot: Option<OrcaOrchestrationSnapshot>,
    #[cfg(test)]
    pub(crate) domain_open_count: usize,
    #[cfg(test)]
    pub(crate) orch_open_count: usize,
}

impl OrcaSqliteCache {
    pub(crate) fn new() -> Self {
        Self::default()
    }

    fn prepare_orca_dir(&mut self, orca_dir: &Path) -> bool {
        if self.orca_dir.as_deref() != Some(orca_dir) {
            self.clear();
            self.orca_dir = Some(orca_dir.to_path_buf());
        }
        !is_unsafe_path(orca_dir) && orca_dir.is_dir()
    }

    #[inline(never)]
    pub(crate) fn refresh_domain(&mut self, orca_dir: &Path, now: DateTime<Utc>) {
        if !self.prepare_orca_dir(orca_dir) {
            self.clear_domain();
            return;
        }
        let domain_db = orca_dir.join("agent-session-domain.db");
        let sig = sqlite_triple_signature(&domain_db);
        if sig.db.is_none() {
            self.clear_domain();
            self.domain_sig = Some(sig);
            return;
        }
        let prof_sig = resolve_profile_db_path(orca_dir).map(|p| sqlite_triple_signature(&p));
        let profile_changed = self.profile_sig != prof_sig;
        if !profile_changed && self.domain_sig.as_ref() == Some(&sig) {
            return;
        }
        if profile_changed {
            self.profile_maps = load_orca_profile_maps(orca_dir);
            self.profile_sig = prof_sig;
        }
        let Some(bundle) = load_orca_domain_bundle(orca_dir, &domain_db, &self.profile_maps, now)
        else {
            crate::logging::log_warn(
                "collector",
                "orca domain db read failed; retaining cached state",
            );
            return;
        };
        #[cfg(test)]
        {
            self.domain_open_count += 1;
        }
        self.domain_infos = bundle.infos;
        self.hint_index = Some(bundle.hint_index);
        self.session_index = Some(bundle.session_index);
        self.live_acts = bundle.live_acts;
        // Adopt post-open `-shm` / empty 0-byte `-wal` created by RO open only when DB data didn't change mid-read.
        let post_sig = sqlite_triple_signature(&domain_db);
        self.domain_sig = Some(if sig_allows_post_open(&sig, &post_sig) {
            post_sig
        } else {
            sig
        });
    }

    #[inline(never)]
    pub(crate) fn refresh_orchestration(&mut self, orca_dir: &Path, now: DateTime<Utc>) {
        if !self.prepare_orca_dir(orca_dir) {
            self.orch_snapshot = None;
            self.orch_sig = None;
            return;
        }
        let orch_db = orca_dir.join("orchestration.db");
        let sig = sqlite_triple_signature(&orch_db);
        if sig.db.is_none() {
            self.orch_snapshot = None;
            self.orch_sig = Some(sig);
            return;
        }
        if self.orch_sig.as_ref() == Some(&sig) {
            return;
        }
        let Some(snap) =
            tpm_core::agent::orca_orchestration::try_load_orchestration_db(&orch_db, now)
        else {
            crate::logging::log_warn(
                "collector",
                "orca orchestration db read failed; retaining cached state",
            );
            return;
        };
        #[cfg(test)]
        {
            self.orch_open_count += 1;
        }
        self.orch_snapshot = Some(snap);
        // Adopt post-open `-shm` / empty 0-byte `-wal` created by RO open only when DB data didn't change mid-read.
        let post_sig = sqlite_triple_signature(&orch_db);
        self.orch_sig = Some(if sig_allows_post_open(&sig, &post_sig) {
            post_sig
        } else {
            sig
        });
    }

    pub(crate) fn hint_index(&self) -> Option<&OrcaHintIndex> {
        self.hint_index.as_ref()
    }

    pub(crate) fn session_index(&self) -> Option<&OrcaSessionIndex> {
        self.session_index.as_ref()
    }

    pub(crate) fn domain_infos(&self) -> &[OrcaSessionInfo] {
        &self.domain_infos
    }

    /// Age out completed dispatches past `RECENT_WINDOW_SECONDS` in place against `now`.
    #[inline(never)]
    pub(crate) fn prune_orch_at(&mut self, now: DateTime<Utc>) {
        let Some(ref mut snap) = self.orch_snapshot else {
            return;
        };
        let cutoff_ms = now.timestamp_millis() - RECENT_WINDOW_SECONDS * 1000;
        let stale = |d: &tpm_core::agent::OrcaDispatchRecord| {
            d.completed_at_ms > 0 && d.completed_at_ms < cutoff_ms
        };
        if !snap.dispatches.iter().any(stale) {
            return;
        }
        snap.dispatches.retain(|d| !stale(d));
        snap.by_assignee_session.retain(|_, d| !stale(d));
        snap.children_by_creator_session.retain(|_, v| {
            v.retain(|d| !stale(d));
            !v.is_empty()
        });
    }

    pub(crate) fn orch_snapshot(&self) -> Option<&OrcaOrchestrationSnapshot> {
        self.orch_snapshot.as_ref()
    }

    #[cfg(test)]
    pub(crate) fn orch_snapshot_at(
        &mut self,
        now: DateTime<Utc>,
    ) -> Option<&OrcaOrchestrationSnapshot> {
        self.prune_orch_at(now);
        self.orch_snapshot.as_ref()
    }

    /// Return cached live activities, expiring ALL phases against `180s` / `15s` TTLs.
    pub(crate) fn live_activities(&self, now: DateTime<Utc>) -> Vec<&OrcaLiveActivity> {
        let comp_ttl_ms = (ORCA_COMPLETED_TTL_SECS * 1000.0) as i64;
        let lookback_ms = (ORCA_LIVE_LOOKBACK_SECS * 1000.0) as i64;
        self.live_acts
            .iter()
            .filter(|act| {
                let age_ms = (now - act.updated_at).num_milliseconds();
                if act.phase == "completed" {
                    (0..=comp_ttl_ms).contains(&age_ms)
                } else {
                    age_ms <= lookback_ms
                }
            })
            .collect()
    }

    #[cfg(test)]
    pub(crate) fn set_live_acts_for_test(&mut self, acts: Vec<OrcaLiveActivity>) {
        self.live_acts = acts;
    }

    fn clear_domain(&mut self) {
        self.domain_infos.clear();
        self.hint_index = None;
        self.session_index = None;
        self.live_acts.clear();
        self.domain_sig = None;
        self.profile_sig = None;
        self.profile_maps = (BTreeMap::new(), BTreeMap::new(), Vec::new());
    }

    pub(crate) fn clear(&mut self) {
        self.clear_domain();
        self.orch_snapshot = None;
        self.orch_sig = None;
        self.orca_dir = None;
    }
}

/// Persistent RW `MeteredLedger` holder avoiding per-tick `open_in_data_dir` DDL/PRAGMA storms.
#[derive(Default)]
pub(crate) struct PersistentLedgerState {
    data_dir: Option<PathBuf>,
    ledger: Option<MeteredLedger>,
    last_checkpoint_at: Option<Instant>,
    writes_since_checkpoint: u64,
    #[cfg(test)]
    pub(crate) open_count: usize,
    #[cfg(test)]
    pub(crate) checkpoint_count: usize,
}

impl PersistentLedgerState {
    pub(crate) fn new() -> Self {
        Self::default()
    }

    #[inline(never)]
    pub(crate) fn ensure_open(&mut self, data_dir: &Path) -> Option<&mut MeteredLedger> {
        let db_path = data_dir.join("metered").join("ledger.sqlite3");
        let needs_reopen = self.ledger.is_none()
            || self.data_dir.as_deref() != Some(data_dir)
            || !db_path.is_file();
        if needs_reopen {
            match MeteredLedger::open_in_data_dir(data_dir) {
                Ok(opened) => {
                    self.ledger = Some(opened);
                    self.data_dir = Some(data_dir.to_path_buf());
                    self.last_checkpoint_at = Some(Instant::now());
                    self.writes_since_checkpoint = 0;
                    #[cfg(test)]
                    {
                        self.open_count += 1;
                    }
                }
                Err(err) => {
                    log_err_display("collector", "open persistent ledger failed", &err);
                    self.invalidate();
                    return None;
                }
            }
        }
        self.ledger.as_mut()
    }

    pub(crate) fn invalidate(&mut self) {
        self.ledger = None;
        self.data_dir = None;
        self.writes_since_checkpoint = 0;
        self.last_checkpoint_at = None;
    }

    pub(crate) fn record_writes(&mut self, count: u64) {
        self.writes_since_checkpoint = self.writes_since_checkpoint.saturating_add(count);
    }

    pub(crate) fn maybe_checkpoint_passive(&mut self, now: Instant) {
        let due_writes = self.writes_since_checkpoint >= CHECKPOINT_WRITE_THRESHOLD;
        let due_time = self
            .last_checkpoint_at
            .is_none_or(|t| now.saturating_duration_since(t) >= CHECKPOINT_INTERVAL);
        if !due_writes && !due_time {
            return;
        }
        let Some(ref ledger) = self.ledger else {
            return;
        };
        if let Err(err) = ledger.checkpoint_passive() {
            log_warn_display("collector", "wal_checkpoint(PASSIVE) failed", &err);
        } else {
            #[cfg(test)]
            {
                self.checkpoint_count += 1;
            }
        }
        self.writes_since_checkpoint = 0;
        self.last_checkpoint_at = Some(now);
    }

    pub(crate) fn checkpoint_on_shutdown(&mut self) {
        if let Some(ledger) = self.ledger.take() {
            if let Err(err) = ledger.checkpoint_passive() {
                log_warn_display("collector", "shutdown wal_checkpoint(PASSIVE) failed", &err);
            } else {
                #[cfg(test)]
                {
                    self.checkpoint_count += 1;
                }
            }
        }
        self.data_dir = None;
        self.writes_since_checkpoint = 0;
        self.last_checkpoint_at = None;
    }
}

impl Drop for PersistentLedgerState {
    fn drop(&mut self) {
        if let Some(ref ledger) = self.ledger {
            let _ = ledger.checkpoint_passive();
        }
    }
}

#[derive(Debug, Clone)]
struct RootTierEntry {
    last_scanned: Instant,
    last_sig: Option<(i64, u64, i64, u64)>,
    last_active: Option<Instant>,
}

/// Shared non-generic error logger keeping release `.text` compact.
#[inline(never)]
pub(crate) fn log_err_display(component: &str, op: &str, err: &dyn std::fmt::Display) {
    crate::logging::log_error(component, &format!("{op}: {err}"));
}

/// Shared non-generic warning logger keeping release `.text` compact.
#[inline(never)]
pub(crate) fn log_warn_display(component: &str, op: &str, err: &dyn std::fmt::Display) {
    crate::logging::log_warn(component, &format!("{op}: {err}"));
}

/// Hot/cold tiered root scan tracker: active/changed roots scan every tick,
/// cold unchanged historical roots scan every 5m (or immediately on mtime/wake/force).
/// Uses flat `Vec` storage (~6–16 roots) to avoid `HashMap<String, RootTierEntry>` bloat.
#[derive(Debug, Default)]
pub(crate) struct RootScanTierState {
    entries: Vec<(String, RootTierEntry)>,
}

impl RootScanTierState {
    pub(crate) fn new() -> Self {
        Self::default()
    }

    #[inline(never)]
    pub(crate) fn should_scan(
        &self,
        key: &str,
        sig: Option<(i64, u64, i64, u64)>,
        force: bool,
        now: Instant,
    ) -> bool {
        if force {
            return true;
        }
        let Some((_, entry)) = self.entries.iter().find(|(k, _)| k == key) else {
            return true;
        };
        if entry.last_sig != sig {
            return true;
        }
        if entry
            .last_active
            .is_some_and(|t| now.saturating_duration_since(t) < HOT_ROOT_WINDOW)
        {
            return true;
        }
        now.saturating_duration_since(entry.last_scanned) >= COLD_ROOT_SCAN_INTERVAL
    }

    #[inline(never)]
    pub(crate) fn record_scan(
        &mut self,
        key: String,
        sig: Option<(i64, u64, i64, u64)>,
        had_change: bool,
        now: Instant,
    ) {
        if let Some((_, entry)) = self.entries.iter_mut().find(|(k, _)| k == &key) {
            entry.last_scanned = now;
            entry.last_sig = sig;
            if had_change {
                entry.last_active = Some(now);
            }
            return;
        }
        self.entries.push((
            key,
            RootTierEntry {
                last_scanned: now,
                last_sig: sig,
                last_active: had_change.then_some(now),
            },
        ));
    }
}

/// Lightweight metadata signature for a directory root or SQLite DB (+ `-wal`).
pub(crate) fn root_activity_sig(path: &Path, is_sqlite: bool) -> Option<(i64, u64, i64, u64)> {
    if is_unsafe_path(path) {
        return None;
    }
    if is_sqlite {
        let (dm, ds) = file_mtime_ns_and_size(path)?;
        let (wm, ws) =
            file_mtime_ns_and_size(&companion_sqlite_path(path, "-wal")).unwrap_or((0, 0));
        return Some((dm, ds, wm, ws));
    }
    let meta = fs::symlink_metadata(path).ok()?;
    let mtime_ns = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .and_then(|d| i64::try_from(d.as_nanos()).ok())
        .unwrap_or(0);
    Some((mtime_ns, meta.len(), 0, 0))
}

/// Resolve local collector cadence from `poll_interval_seconds` (clamped `5..=300s`),
/// independent of `refresh_minutes` cloud plan polling.
pub(crate) fn resolve_local_poll_interval(cfg: &ConfigFile) -> Duration {
    let min_account = cfg
        .settings
        .accounts
        .iter()
        .filter(|a| a.enabled)
        .filter_map(|a| a.extra.get("poll_interval_seconds").and_then(Value::as_u64))
        .min();
    let raw = min_account
        .or_else(|| {
            cfg.settings
                .extra
                .get("poll_interval_seconds")
                .and_then(Value::as_u64)
        })
        .unwrap_or(DEFAULT_LOCAL_POLL_SECS);
    Duration::from_secs(raw.clamp(MIN_LOCAL_POLL_SECS, MAX_LOCAL_POLL_SECS))
}

/// Collect enabled plan account IDs with `notify_enabled == false`.
pub(crate) fn disabled_quota_account_ids(cfg: &ConfigFile) -> HashSet<String> {
    cfg.settings
        .accounts
        .iter()
        .filter(|a| {
            a.enabled
                && !a
                    .extra
                    .get("notify_enabled")
                    .and_then(Value::as_bool)
                    .unwrap_or(true)
        })
        .map(|a| a.account_id.clone())
        .collect()
}

/// Parse an optional finite `Decimal` string (`<= 0` disables alert override in `alerts.rs`).
pub(crate) fn parse_opt_decimal(raw: Option<&str>) -> Option<Decimal> {
    raw.map(str::trim)
        .filter(|s| !s.is_empty())
        .and_then(|s| s.parse::<Decimal>().ok())
}

/// Parse a `Decimal` fallback stored as string or number inside `extra`.
pub(crate) fn parse_extra_decimal(extra: &BTreeMap<String, Value>, key: &str) -> Option<Decimal> {
    let val = extra.get(key)?;
    match val {
        Value::String(s) => parse_opt_decimal(Some(s.as_str())),
        Value::Number(n) => n.to_string().parse::<Decimal>().ok(),
        _ => None,
    }
}
