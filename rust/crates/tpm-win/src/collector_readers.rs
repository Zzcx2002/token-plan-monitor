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

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use serde_json::Value;
use tpm_core::agent::orca_discovery::load_domain_sessions;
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

use crate::collector_agents::default_orca_user_data_dir;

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
    #[cfg(test)]
    pub events_written: usize,
    #[cfg(test)]
    pub cursors_saved: bool,
    pub new_events_fingerprint: Option<String>,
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
        }
    }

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
    pub fn poll_and_persist(
        &mut self,
        data_dir: &Path,
        cfg: &MeteredLogReaderConfig,
        ledger: &mut MeteredLedger,
        local_proxy_ports: &[u16],
        now: DateTime<Utc>,
    ) -> ReaderPollOutcome {
        if !cfg.enabled {
            return ReaderPollOutcome::default();
        }
        let roots = discover_default_roots(cfg.orca_enabled);
        self.poll_with_roots(data_dir, cfg, &roots, ledger, local_proxy_ports, now)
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

        if cfg.claude_enabled {
            for (root, is_orca) in &roots.claude_roots {
                let (evs, d) =
                    self.jsonl
                        .scan_root(root, JsonlLogKind::Claude, overrides, orca_idx, *is_orca);
                events.extend(evs);
                dirty |= d;
            }
        }
        if cfg.codex_enabled {
            for (root, is_orca) in &roots.codex_roots {
                let (evs, d) =
                    self.jsonl
                        .scan_root(root, JsonlLogKind::Codex, overrides, orca_idx, *is_orca);
                events.extend(evs);
                dirty |= d;
            }
        }
        if cfg.antigravity_enabled {
            for (root, is_orca) in &roots.antigravity_roots {
                let (evs, d) = self.jsonl.scan_root(
                    root,
                    JsonlLogKind::Antigravity,
                    overrides,
                    orca_idx,
                    *is_orca,
                );
                events.extend(evs);
                dirty |= d;
            }
        }
        if cfg.openclaw_enabled {
            for (root, is_orca) in &roots.openclaw_roots {
                let (evs, d) = self.jsonl.scan_root(
                    root,
                    JsonlLogKind::OpenClaw,
                    overrides,
                    orca_idx,
                    *is_orca,
                );
                events.extend(evs);
                dirty |= d;
            }
        }
        if cfg.mimocode_enabled {
            for (db, is_orca) in &roots.mimocode_dbs {
                let (evs, d) = self.sqlite.poll_db(
                    db,
                    SqliteAgentKind::MimoCode,
                    overrides,
                    orca_idx,
                    *is_orca,
                );
                events.extend(evs);
                dirty |= d;
            }
        }
        if cfg.opencode_enabled {
            for (db, is_orca) in &roots.opencode_dbs {
                let (evs, d) = self.sqlite.poll_db(
                    db,
                    SqliteAgentKind::OpenCode,
                    overrides,
                    orca_idx,
                    *is_orca,
                );
                events.extend(evs);
                dirty |= d;
            }
        }
        if cfg.hermes_enabled {
            for (db, is_orca) in &roots.hermes_dbs {
                let (evs, d) =
                    self.hermes
                        .poll_db(db, overrides, orca_idx, *is_orca, local_proxy_ports, now);
                events.extend(evs);
                dirty |= d;
            }
        }

        let deduped = dedup_events_by_rank(events);
        let events_dir = data_dir.join("metered").join("events");
        #[cfg(test)]
        let mut events_written = 0usize;
        let mut new_events_fingerprint = None;

        if !deduped.is_empty() {
            match upsert_events_dual_write(ledger, &events_dir, &deduped) {
                Ok(_n) => {
                    #[cfg(test)]
                    {
                        events_written = _n;
                    }
                    // Refresh fingerprint after dual-write so next 30s cycle skips JSONL rescan.
                    if let Ok(fp) = ledger.imported_jsonl_fingerprint() {
                        new_events_fingerprint = fp;
                    }
                    if new_events_fingerprint.is_none() {
                        new_events_fingerprint = compute_events_dir_fingerprint(&events_dir).ok();
                    }
                }
                Err(err) => {
                    crate::logging::log_error(
                        "collector_readers",
                        &format!("upsert_events_dual_write failed: {err}"),
                    );
                    self.jsonl = snap_jsonl;
                    self.sqlite = snap_sqlite;
                    self.hermes = snap_hermes;
                    return ReaderPollOutcome::default();
                }
            }
        }

        let _saved = if dirty {
            let ok = self.save_cursors_merged();
            if !ok {
                // Roll back in-memory cursors so failed persistence never loses progress.
                self.jsonl = snap_jsonl;
                self.sqlite = snap_sqlite;
                self.hermes = snap_hermes;
            }
            ok
        } else {
            false
        };

        ReaderPollOutcome {
            #[cfg(test)]
            events_written,
            #[cfg(test)]
            cursors_saved: _saved,
            new_events_fingerprint,
        }
    }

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

        let sqlite_cursors = merge_opaque_cursors(
            self.sqlite.dump_cursors(),
            disk_obj.and_then(|o| o.get("sqlite_cursors")),
            |fields| SqliteCursorEntry { fields },
        );
        let hermes_cursors = merge_opaque_cursors(
            self.hermes.dump_cursors(),
            disk_obj.and_then(|o| o.get("hermes_cursors")),
            |fields| HermesCursorEntry { fields },
        );

        let file = LogCursorsFile {
            v: 1,
            cursors,
            sqlite_cursors,
            hermes_cursors,
            extra: self.extra_top.clone(),
        };
        let Ok(bytes) = serde_json::to_vec(&file) else {
            return false;
        };
        if let Some(parent) = self.cursor_path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        atomic_write_bytes(&self.cursor_path, &bytes, false).is_ok()
    }
}

fn merge_opaque_cursors<T, F>(
    current: BTreeMap<String, Value>,
    disk: Option<&Value>,
    wrap: F,
) -> Option<BTreeMap<String, T>>
where
    F: Fn(BTreeMap<String, Value>) -> T,
{
    let mut merged: BTreeMap<String, T> = BTreeMap::new();
    if let Some(obj) = disk.and_then(Value::as_object) {
        for (k, v) in obj {
            if let Some(map) = v.as_object() {
                merged.insert(
                    k.clone(),
                    wrap(
                        map.iter()
                            .map(|(mk, mv)| (mk.clone(), mv.clone()))
                            .collect(),
                    ),
                );
            }
        }
    }
    for (k, v) in current {
        if let Value::Object(map) = v {
            merged.insert(k, wrap(map.into_iter().collect()));
        }
    }
    (!merged.is_empty()).then_some(merged)
}

fn dedup_events_by_rank(events: Vec<MeteredLedgerEvent>) -> Vec<MeteredLedgerEvent> {
    let mut by_id: BTreeMap<String, MeteredLedgerEvent> = BTreeMap::new();
    for ev in events {
        let rank = event_dedup_rank(&ev);
        match by_id.get(&ev.id) {
            Some(prev) if event_dedup_rank(prev) >= rank => {}
            _ => {
                by_id.insert(ev.id.clone(), ev);
            }
        }
    }
    by_id.into_values().collect()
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

fn env_path(var: &str) -> Option<PathBuf> {
    let raw = std::env::var_os(var)?;
    let s = raw.to_string_lossy();
    let trimmed = s.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(PathBuf::from(trimmed))
    }
}

fn home_dir() -> Option<PathBuf> {
    env_path("USERPROFILE").or_else(|| env_path("HOME"))
}

fn dedup_tagged_paths(items: Vec<(PathBuf, bool)>) -> Vec<(PathBuf, bool)> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for (p, is_orca) in items {
        let key = norm_path_key(&p);
        if !key.is_empty() && seen.insert(key) {
            out.push((p, is_orca));
        }
    }
    out
}

/// Discover default passive local agent roots matching Python `core/agent_log_common.py`.
pub fn discover_default_roots(orca_enabled: bool) -> LocalLogRoots {
    let mut roots = LocalLogRoots::default();
    let Some(home) = home_dir() else {
        return roots;
    };

    let claude_base = env_path("CLAUDE_CONFIG_DIR").unwrap_or_else(|| home.join(".claude"));
    roots
        .claude_roots
        .push((claude_base.join("projects"), false));

    let codex_base = env_path("CODEX_HOME").unwrap_or_else(|| home.join(".codex"));
    roots.codex_roots.push((codex_base.join("sessions"), false));

    let agy_root = env_path("ANTIGRAVITY_BRAIN_DIR")
        .unwrap_or_else(|| home.join(".gemini").join("antigravity").join("brain"));
    roots.antigravity_roots.push((agy_root, false));

    let openclaw_base = env_path("OPENCLAW_HOME").unwrap_or_else(|| home.join(".openclaw"));
    roots
        .openclaw_roots
        .push((openclaw_base.join("agents"), false));

    let xdg = env_path("XDG_DATA_HOME").unwrap_or_else(|| home.join(".local").join("share"));
    let mimo_dir = env_path("MIMOCODE_DATA_DIR").unwrap_or_else(|| xdg.join("mimocode"));
    let oc_dir = env_path("OPENCODE_DATA_DIR").unwrap_or_else(|| xdg.join("opencode"));
    roots
        .mimocode_dbs
        .push((mimo_dir.join("mimocode.db"), false));
    roots.opencode_dbs.push((oc_dir.join("opencode.db"), false));

    if let Some(hermes_env) = env_path("HERMES_HOME") {
        roots.hermes_dbs.push((hermes_env.join("state.db"), false));
    }
    #[cfg(windows)]
    {
        let local_app =
            env_path("LOCALAPPDATA").unwrap_or_else(|| home.join("AppData").join("Local"));
        roots
            .hermes_dbs
            .push((local_app.join("hermes").join("state.db"), false));
    }
    roots
        .hermes_dbs
        .push((home.join(".hermes").join("state.db"), false));

    if orca_enabled {
        if let Some(orca_dir) = default_orca_user_data_dir() {
            append_orca_roots(&orca_dir, &mut roots);
        }
    }

    roots.claude_roots = dedup_tagged_paths(roots.claude_roots);
    roots.codex_roots = dedup_tagged_paths(roots.codex_roots);
    roots.antigravity_roots = dedup_tagged_paths(roots.antigravity_roots);
    roots.openclaw_roots = dedup_tagged_paths(roots.openclaw_roots);
    roots.mimocode_dbs = dedup_tagged_paths(roots.mimocode_dbs);
    roots.opencode_dbs = dedup_tagged_paths(roots.opencode_dbs);
    roots.hermes_dbs = dedup_tagged_paths(roots.hermes_dbs);
    roots
}

fn append_orca_roots(orca_dir: &Path, roots: &mut LocalLogRoots) {
    if is_unsafe_path(orca_dir) || !orca_dir.is_dir() {
        return;
    }
    let agy_sessions = orca_dir.join("agy-sessions");
    if !is_unsafe_path(&agy_sessions) && agy_sessions.is_dir() {
        if let Ok(entries) = fs::read_dir(&agy_sessions) {
            for entry in entries.flatten() {
                let p = entry.path();
                if is_unsafe_path(&p) || !p.is_dir() {
                    continue;
                }
                let brain = p.join("brain");
                if !is_unsafe_path(&brain) && brain.is_dir() {
                    roots.antigravity_roots.push((brain, true));
                }
            }
        }
    }
    let codex_rt = orca_dir.join("codex-runtime-home").join("sessions");
    if !is_unsafe_path(&codex_rt) && codex_rt.is_dir() {
        roots.codex_roots.push((codex_rt, true));
    }

    let domain_db = orca_dir.join("agent-session-domain.db");
    let empty_map: BTreeMap<String, String> = BTreeMap::new();
    let sessions = if domain_db.is_file() {
        load_domain_sessions(&domain_db, &empty_map, &empty_map)
    } else {
        Vec::new()
    };
    let mut native_entries = Vec::new();
    let mut ws_roots = Vec::new();
    for s in sessions {
        if !s.workspace_path.is_empty() {
            ws_roots.push(PathBuf::from(&s.workspace_path));
        }
        for nid in s.native_session_ids {
            native_entries.push((s.agent_id.clone(), nid, s.orca_session_id.clone()));
        }
    }
    roots.orca_index = Some(OrcaHintIndex::new(
        Some(orca_dir),
        &ws_roots,
        &native_entries,
    ));
}
