#![forbid(unsafe_code)]

//! Blind-audit regression tests for Batch 3-A follow-up:
//! - H1: Recursive `WinDirWatcher` wakes cold roots on nested NTFS append & create (`force = false`).
//! - H1 handle hygiene: Orca `agy-sessions/*/brain` collapses to 1 recursive handle.
//! - M1: Transient `open_sqlite_readonly` failure does not poison `OrcaSqliteCache`.
//! - L2: Cached `OrcaOrchestrationSnapshot` ages out completed dispatches past `RECENT_WINDOW_SECONDS`.

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::PathBuf;
use std::time::{Duration, Instant};

use crate::agent::orca_orchestration::RECENT_WINDOW_SECONDS;
use crate::schema::metered::MeteredLogReaderConfig;
use chrono::{Duration as ChronoDuration, Utc};
use rusqlite::Connection;
use serde_json::json;

use super::collector_perf::{OrcaSqliteCache, PersistentLedgerState, HOT_ROOT_WINDOW};
use crate::runtime::collector_readers::collector_watchers::RootWatcherSet;
use crate::runtime::collector_readers::{LocalLogReaderState, LocalLogRoots};

struct TempDir(PathBuf);

impl TempDir {
    fn new(tag: &str) -> Self {
        let p = std::env::temp_dir().join(format!(
            "tpm-b3a-aud-{tag}-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let _ = fs::create_dir_all(&p);
        Self(p)
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[cfg(windows)]
#[test]
fn h1_recursive_watcher_wakes_cold_root_on_nested_ntfs_append_and_create() {
    let data_dir = TempDir::new("h1-data");
    let root = TempDir::new("h1-root");
    let deep = root.0.join("sub").join("deep");
    let _ = fs::create_dir_all(&deep);
    let session_file = deep.join("session.jsonl");
    if let Ok(mut f) = fs::File::create(&session_file) {
        let _ = writeln!(f, r#"{{"init":true}}"#);
        let _ = f.flush();
    }

    let mut ledger_state = PersistentLedgerState::new();
    let Some(ledger) = ledger_state.ensure_open(&data_dir.0) else {
        panic!("ledger open failed");
    };
    let mut reader = LocalLogReaderState::new(&data_dir.0);
    let roots = LocalLogRoots {
        claude_roots: vec![(root.0.clone(), false)],
        ..LocalLogRoots::default()
    };
    let cfg = MeteredLogReaderConfig {
        enabled: true,
        claude_enabled: true,
        ..MeteredLogReaderConfig::default()
    };
    let now = Utc::now();
    let t0 = Instant::now();

    // Tick 1: scans root (advances cursor to EOF of `session.jsonl` -> hot for HOT_ROOT_WINDOW)
    // and attaches recursive `WinDirWatcher`.
    let _ = reader.poll_with_roots_tiered(&data_dir.0, &cfg, &roots, ledger, &[], now, false, t0);
    assert_eq!(reader.last_roots_scanned, 1);
    assert_eq!(reader.watched_root_count(), 1);

    // Advance past `HOT_ROOT_WINDOW`: safety-net scan runs once (draining any initial NTFS flush),
    // then next 30s tick skips it cleanly.
    let t_cold1 = t0 + HOT_ROOT_WINDOW + Duration::from_secs(1);
    let _ =
        reader.poll_with_roots_tiered(&data_dir.0, &cfg, &roots, ledger, &[], now, false, t_cold1);
    let _ = reader.poll_with_roots_tiered(
        &data_dir.0,
        &cfg,
        &roots,
        ledger,
        &[],
        now,
        false,
        t_cold1 + Duration::from_secs(30),
    );
    assert_eq!(reader.last_roots_scanned, 0, "cold root must be skipped");

    // (a) Append inside nested `sub/deep/session.jsonl` with `force = false`.
    if let Ok(mut f) = OpenOptions::new().append(true).open(&session_file) {
        let _ = writeln!(f, r#"{{"append":1}}"#);
        let _ = f.flush();
    }
    let t_append = t_cold1 + Duration::from_secs(60);
    let _ =
        reader.poll_with_roots_tiered(&data_dir.0, &cfg, &roots, ledger, &[], now, false, t_append);
    assert_eq!(
        reader.last_roots_scanned, 1,
        "nested append must immediately wake cold root without waiting 5m"
    );

    // Advance past `HOT_ROOT_WINDOW` again and confirm root returns to cold.
    let t_cold2 = t_append + HOT_ROOT_WINDOW + Duration::from_secs(1);
    let _ =
        reader.poll_with_roots_tiered(&data_dir.0, &cfg, &roots, ledger, &[], now, false, t_cold2);
    let _ = reader.poll_with_roots_tiered(
        &data_dir.0,
        &cfg,
        &roots,
        ledger,
        &[],
        now,
        false,
        t_cold2 + Duration::from_secs(30),
    );
    assert_eq!(reader.last_roots_scanned, 0);

    // (b) Create new file inside nested `sub/deep/new.jsonl` with `force = false`.
    let new_file = deep.join("new.jsonl");
    if let Ok(mut f) = fs::File::create(&new_file) {
        let _ = writeln!(f, r#"{{"new":true}}"#);
        let _ = f.flush();
    }
    let _ = reader.poll_with_roots_tiered(
        &data_dir.0,
        &cfg,
        &roots,
        ledger,
        &[],
        now,
        false,
        t_cold2 + Duration::from_secs(60),
    );
    assert_eq!(
        reader.last_roots_scanned, 1,
        "nested create must immediately wake cold root without waiting 5m"
    );
}

#[cfg(windows)]
#[test]
fn h1_orca_agy_sessions_collapses_to_single_recursive_handle() {
    let orca = TempDir::new("h1-orca");
    let b1 = orca.0.join("agy-sessions").join("s1").join("brain");
    let b2 = orca.0.join("agy-sessions").join("s2").join("brain");
    let _ = fs::create_dir_all(&b1);
    let _ = fs::create_dir_all(&b2);
    let roots = LocalLogRoots {
        antigravity_roots: vec![(b1, true), (b2, true)],
        ..LocalLogRoots::default()
    };
    let cfg = MeteredLogReaderConfig {
        enabled: true,
        antigravity_enabled: true,
        ..MeteredLogReaderConfig::default()
    };
    let dirs = RootWatcherSet::derive_watch_dirs(&roots, &cfg);
    assert_eq!(dirs.len(), 1);
    assert_eq!(
        crate::metered::readers::norm_path_key(&dirs[0]),
        crate::metered::readers::norm_path_key(&orca.0.join("agy-sessions"))
    );
}

#[cfg(windows)]
#[test]
fn m1_transient_open_failure_does_not_poison_orca_cache_signature() {
    use std::os::windows::fs::OpenOptionsExt;

    let dir = TempDir::new("m1-orca");
    let domain_db = dir.0.join("agent-session-domain.db");
    let conn = Connection::open(&domain_db).unwrap_or_else(|e| panic!("open db: {e}"));
    conn.execute_batch(
        "CREATE TABLE agent_session_records (
           session_id TEXT PRIMARY KEY,
           adopted_native_id TEXT,
           record_json TEXT
         );",
    )
    .unwrap_or_else(|e| panic!("init schema: {e}"));
    let rec = json!({
        "provider": "claude",
        "workspacePath": "C:/ws/m1",
        "updatedAt": 1_800_000_000_000i64,
        "lease": { "status": "claimed", "ownerPid": 42 }
    });
    conn.execute(
        "INSERT INTO agent_session_records (session_id, adopted_native_id, record_json)
         VALUES ('sess-m1', 'nat-m1', ?1)",
        rusqlite::params![rec.to_string()],
    )
    .unwrap_or_else(|e| panic!("insert row: {e}"));
    drop(conn);

    let now = Utc::now();
    let mut cache = OrcaSqliteCache::new();
    cache.refresh_domain(&dir.0, now);
    assert_eq!(cache.domain_open_count, 1);
    assert_eq!(cache.domain_infos().len(), 1);

    // Mutate DB while uncached, then hold an exclusive Windows lock (`share_mode(0)`)
    // so `sig.db` is `Some(...)` (changed!) yet `open_sqlite_readonly` returns `None`.
    let conn2 = Connection::open(&domain_db).unwrap_or_else(|e| panic!("reopen db: {e}"));
    let rec2 = json!({
        "provider": "codex",
        "workspacePath": "C:/ws/m1",
        "updatedAt": 1_800_000_001_000i64,
        "lease": { "status": "claimed", "ownerPid": 43 }
    });
    conn2
        .execute(
            "INSERT INTO agent_session_records (session_id, adopted_native_id, record_json)
             VALUES ('sess-m2', 'nat-m2', ?1)",
            rusqlite::params![rec2.to_string()],
        )
        .unwrap_or_else(|e| panic!("insert row 2: {e}"));
    drop(conn2);

    let lock = OpenOptions::new()
        .read(true)
        .write(true)
        .share_mode(0)
        .open(&domain_db);
    assert!(lock.is_ok(), "must acquire exclusive lock");
    cache.refresh_domain(&dir.0, now);
    assert_eq!(
        cache.domain_open_count, 1,
        "failed open must not bump count"
    );
    assert_eq!(
        cache.domain_infos().len(),
        1,
        "transient open failure must retain previous cached sessions"
    );
    drop(lock);

    // Once lock clears, signature was NOT poisoned so next refresh retries and sees row 2!
    cache.refresh_domain(&dir.0, now);
    assert_eq!(cache.domain_open_count, 2);
    assert_eq!(cache.domain_infos().len(), 2);
}

#[test]
fn l2_orch_snapshot_at_ages_out_completed_dispatches() {
    let dir = TempDir::new("l2-orch");
    let orch_db = dir.0.join("orchestration.db");
    let t0 = Utc::now();
    let conn = Connection::open(&orch_db).unwrap_or_else(|e| panic!("open orch: {e}"));
    conn.execute_batch(
        "CREATE TABLE dispatch_contexts (
           id TEXT PRIMARY KEY,
           run_id TEXT,
           task_id TEXT,
           assignee_orca_session_id TEXT,
           creator_orca_session_id TEXT,
           creator_dispatch_id TEXT,
           status TEXT,
           depth INTEGER,
           dispatched_at INTEGER,
           completed_at INTEGER,
           last_heartbeat_at INTEGER
         );",
    )
    .unwrap_or_else(|e| panic!("init orch: {e}"));
    let recent_done_ms = t0.timestamp_millis();
    conn.execute(
        "INSERT INTO dispatch_contexts
         (id, run_id, task_id, assignee_orca_session_id, creator_orca_session_id, status, completed_at)
         VALUES ('d-done', 'r1', 't1', 'child-1', 'parent-1', 'completed', ?1)",
        rusqlite::params![recent_done_ms],
    )
    .unwrap_or_else(|e| panic!("insert done: {e}"));
    conn.execute(
        "INSERT INTO dispatch_contexts
         (id, run_id, task_id, assignee_orca_session_id, creator_orca_session_id, status, completed_at)
         VALUES ('d-open', 'r1', 't2', 'child-2', 'parent-1', 'running', NULL)",
        [],
    )
    .unwrap_or_else(|e| panic!("insert open: {e}"));
    drop(conn);

    let mut cache = OrcaSqliteCache::new();
    cache.refresh_orchestration(&dir.0, t0);
    assert_eq!(cache.orch_open_count, 1);

    let fresh = cache.orch_snapshot_at(t0);
    assert_eq!(fresh.as_ref().map(|s| s.dispatches.len()), Some(2));

    // Advance clock past RECENT_WINDOW_SECONDS without touching orchestration.db.
    let later = t0 + ChronoDuration::seconds(RECENT_WINDOW_SECONDS + 10);
    let remaining: Vec<String> = cache
        .orch_snapshot_at(later)
        .map(|s| s.dispatches.iter().map(|d| d.dispatch_id.clone()).collect())
        .unwrap_or_default();
    assert_eq!(cache.orch_open_count, 1, "aging must not reopen SQLite");
    assert_eq!(remaining, vec!["d-open".to_string()]);
}

#[test]
fn sqlite_busy_retains_cache_and_2miss_and_ttl_and_hook_retention() {
    let dir = TempDir::new("busy-ttl");
    let domain_db = dir.0.join("agent-session-domain.db");
    let conn = Connection::open(&domain_db).unwrap_or_else(|e| panic!("open db: {e}"));
    conn.execute_batch(
        "CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT);
         CREATE TABLE journal_items (session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER, turn_completed_at INTEGER, payload_json TEXT, hidden INTEGER DEFAULT 0);",
    )
    .unwrap_or_else(|e| panic!("init schema: {e}"));
    let now = Utc::now();
    let rec = json!({
        "provider": "claude",
        "workspacePath": "C:/ws/busy",
        "updatedAt": now.timestamp_millis(),
        "lastTurn": { "state": "open", "at": now.timestamp_millis() },
        "lease": { "claimStatus": "live", "ownerProcess": { "pid": 77 } }
    });
    conn.execute(
        "INSERT INTO agent_session_records VALUES ('s-busy', 'nat-busy', ?1)",
        rusqlite::params![rec.to_string()],
    )
    .unwrap_or_else(|e| panic!("insert: {e}"));
    drop(conn);

    let mut cache = OrcaSqliteCache::new();
    cache.refresh_domain(&dir.0, now);
    assert_eq!(cache.domain_open_count, 1);
    assert_eq!(cache.domain_infos().len(), 1);

    // Hold BEGIN EXCLUSIVE on DELETE-journal DB so reader opens OK then hits SQLITE_BUSY.
    let writer = Connection::open(&domain_db).unwrap_or_else(|e| panic!("open w: {e}"));
    writer.execute_batch("BEGIN EXCLUSIVE; INSERT INTO agent_session_records VALUES ('s-busy2', 'nat-b2', '{}');")
        .unwrap_or_else(|e| panic!("begin excl: {e}"));
    cache.refresh_domain(&dir.0, now + ChronoDuration::seconds(65));
    assert_eq!(
        cache.domain_open_count, 1,
        "SQLITE_BUSY must not advance domain_sig"
    );
    assert_eq!(cache.domain_infos().len(), 1);
    writer
        .execute_batch("COMMIT;")
        .unwrap_or_else(|e| panic!("commit: {e}"));
    drop(writer);
    cache.refresh_domain(&dir.0, now + ChronoDuration::seconds(65));
    assert_eq!(cache.domain_open_count, 2);

    // 2-miss buffer when sig.db is transiently None.
    let _ = fs::remove_file(&domain_db);
    cache.refresh_domain(&dir.0, now);
    assert_eq!(cache.domain_infos().len(), 1, "miss #1 must retain cache");
    cache.refresh_domain(&dir.0, now);
    assert!(cache.domain_infos().is_empty(), "miss #2 must clear cache");

    // TTL: waiting_approval 600s, completed -5s skew tolerance.
    let base_act = crate::agent::orca_discovery::OrcaLiveActivity {
        orca_session_id: "s1".to_string(),
        agent_id: "claude_code".to_string(),
        native_session_id: "n1".to_string(),
        phase: "waiting_approval".to_string(),
        detail: "等待审批".to_string(),
        workspace_label: String::new(),
        started_at: Some(now),
        updated_at: now,
        owner_pid: None,
        parent_orca_session_id: None,
        subagent_group_key: String::new(),
    };
    let mut comp_act = base_act.clone();
    comp_act.orca_session_id = "s2".to_string();
    comp_act.phase = "completed".to_string();
    cache.set_live_acts_for_test(vec![base_act, comp_act]);
    assert_eq!(
        cache
            .live_activities(now + ChronoDuration::seconds(500))
            .len(),
        1
    );
    assert!(cache
        .live_activities(now + ChronoDuration::seconds(605))
        .is_empty());
    assert!(cache
        .live_activities(now - ChronoDuration::seconds(4))
        .iter()
        .any(|a| a.orca_session_id == "s2"));
    assert!(cache
        .live_activities(now - ChronoDuration::seconds(6))
        .is_empty());

    // Half-written hook JSON retains previous valid frame.
    let hook_dir = dir.0.join("agent-state");
    let _ = fs::create_dir_all(&hook_dir);
    let hook_file = hook_dir.join("claude.json");
    let valid = json!({
        "schema_version": crate::hook::HOOK_SCHEMA_VERSION,
        "agent_id": "claude_code",
        "phase": "running",
        "updated_at": now.to_rfc3339(),
        "session_id": "h1"
    });
    let _ = fs::write(&hook_file, valid.to_string());
    let mut hcache = std::collections::BTreeMap::new();
    let first = crate::runtime::collector_agent_signals::read_hook_sessions_retained(
        &hook_dir,
        None,
        now,
        &mut hcache,
    );
    assert_eq!(first.len(), 1);
    let _ = fs::write(&hook_file, "{\"schema_version\":");
    let second = crate::runtime::collector_agent_signals::read_hook_sessions_retained(
        &hook_dir,
        None,
        now,
        &mut hcache,
    );
    assert_eq!(
        second.len(),
        1,
        "half-written hook JSON must retain prior frame"
    );
    let _ = fs::remove_file(&hook_file);
    let third = crate::runtime::collector_agent_signals::read_hook_sessions_retained(
        &hook_dir,
        None,
        now,
        &mut hcache,
    );
    assert!(third.is_empty());
}

#[test]
fn m1_absent_orca_db_never_alternates_missing_streak() {
    let dir = TempDir::new("m1-absent");
    let now = Utc::now();
    let mut cache = OrcaSqliteCache::new();
    for step in 0..4 {
        let t = now + ChronoDuration::seconds(step * 30);
        cache.refresh_domain(&dir.0, t);
        cache.refresh_orchestration(&dir.0, t);
        assert!(cache.domain_infos().is_empty());
        assert!(cache.orch_snapshot_at(t).is_none());
        assert_eq!(cache.missing_streaks_for_test(), (0, 0));
        assert_eq!((cache.domain_open_count, cache.orch_open_count), (0, 0));
    }

    let domain_db = dir.0.join("agent-session-domain.db");
    let orch_db = dir.0.join("orchestration.db");
    let dconn = Connection::open(&domain_db).unwrap_or_else(|e| panic!("open domain: {e}"));
    dconn.execute_batch(
        "CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT);
         CREATE TABLE journal_items (session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER, turn_completed_at INTEGER, payload_json TEXT, hidden INTEGER DEFAULT 0);",
    )
    .unwrap_or_else(|e| panic!("init domain: {e}"));
    let rec = json!({
        "provider": "claude",
        "workspacePath": "C:/ws/m1",
        "updatedAt": now.timestamp_millis(),
        "lastTurn": { "state": "open", "at": now.timestamp_millis() },
        "lease": { "claimStatus": "live", "ownerProcess": { "pid": 88 } }
    });
    dconn
        .execute(
            "INSERT INTO agent_session_records VALUES ('s-m1', 'nat-m1', ?1)",
            rusqlite::params![rec.to_string()],
        )
        .unwrap_or_else(|e| panic!("insert domain: {e}"));
    drop(dconn);

    let oconn = Connection::open(&orch_db).unwrap_or_else(|e| panic!("open orch: {e}"));
    oconn.execute_batch(
        "CREATE TABLE dispatch_contexts (
           id TEXT PRIMARY KEY, run_id TEXT, task_id TEXT,
           assignee_orca_session_id TEXT, creator_orca_session_id TEXT,
           creator_dispatch_id TEXT, status TEXT, depth INTEGER,
           dispatched_at INTEGER, completed_at INTEGER, last_heartbeat_at INTEGER
         );
         INSERT INTO dispatch_contexts
           (id, run_id, task_id, assignee_orca_session_id, creator_orca_session_id, status, completed_at)
         VALUES ('d-m1', 'r1', 't1', 'child-1', 'parent-1', 'running', NULL);",
    )
    .unwrap_or_else(|e| panic!("init orch: {e}"));
    drop(oconn);

    cache.refresh_domain(&dir.0, now);
    cache.refresh_orchestration(&dir.0, now);
    assert_eq!(cache.domain_infos().len(), 1);
    assert!(cache.orch_snapshot_at(now).is_some());
    assert_eq!(cache.missing_streaks_for_test(), (0, 0));
    assert_eq!((cache.domain_open_count, cache.orch_open_count), (1, 1));

    let _ = fs::remove_file(&domain_db);
    let _ = fs::remove_file(&orch_db);
    for (idx, exp_streak, exp_present) in
        [(1, 1, true), (2, 0, false), (3, 0, false), (4, 0, false)]
    {
        let t = now + ChronoDuration::seconds(idx * 30);
        cache.refresh_domain(&dir.0, t);
        cache.refresh_orchestration(&dir.0, t);
        assert_eq!(
            cache.domain_infos().len(),
            usize::from(exp_present),
            "poll {idx}"
        );
        assert_eq!(
            cache.orch_snapshot_at(t).is_some(),
            exp_present,
            "poll {idx}"
        );
        assert_eq!(
            cache.missing_streaks_for_test(),
            (exp_streak, exp_streak),
            "poll {idx}"
        );
        assert_eq!((cache.domain_open_count, cache.orch_open_count), (1, 1));
    }
}

#[test]
fn d35_fuse_and_view_projection_propagates_bot_flag_without_leaking_to_subagent() {
    let now = Utc::now();
    let parent = crate::agent::OrcaSessionInfo {
        orca_session_id: "bot-parent".to_string(),
        agent_id: "claude_code".to_string(),
        native_session_ids: vec!["nat-parent".to_string()],
        lease_live: true,
        is_bot: true,
        is_bot_ws_only: false,
        last_turn_at_ms: now.timestamp_millis(),
        updated_at_ms: now.timestamp_millis(),
        ..Default::default()
    };
    let sub = crate::agent::OrcaSessionInfo {
        orca_session_id: "sub-child".to_string(),
        agent_id: "claude_code".to_string(),
        native_session_ids: vec!["nat-child".to_string()],
        lease_live: true,
        is_bot: true,
        is_bot_ws_only: true,
        last_turn_at_ms: now.timestamp_millis(),
        updated_at_ms: now.timestamp_millis(),
        ..Default::default()
    };
    let act_p = crate::agent::orca_discovery::OrcaLiveActivity {
        orca_session_id: "bot-parent".to_string(),
        agent_id: "claude_code".to_string(),
        native_session_id: "nat-parent".to_string(),
        phase: "running".to_string(),
        detail: "执行工具".to_string(),
        workspace_label: "bot".to_string(),
        started_at: Some(now),
        updated_at: now,
        owner_pid: None,
        parent_orca_session_id: None,
        subagent_group_key: String::new(),
    };
    let act_s = crate::agent::orca_discovery::OrcaLiveActivity {
        orca_session_id: "sub-child".to_string(),
        native_session_id: "nat-child".to_string(),
        parent_orca_session_id: Some("bot-parent".to_string()),
        subagent_group_key: "Worker".to_string(),
        ..act_p.clone()
    };
    let mut merged = std::collections::BTreeMap::new();
    crate::runtime::collector_orca_agents::fuse_orca_infos_full(
        &[parent, sub],
        &[&act_p, &act_s],
        None,
        None,
        &[],
        &std::collections::BTreeMap::new(),
        &mut merged,
        now,
    );
    let snap = crate::agent::AgentActivitySnapshot {
        sessions: merged.into_values().collect(),
        observed_at: Some(now),
    };
    let (rows, _) =
        crate::runtime::collector_agent_signals::build_agent_views_from_snapshot(&snap, false, now);
    assert!(rows.iter().any(|r| !r.is_subagent && r.is_bot));
    assert!(rows.iter().any(|r| r.is_subagent && !r.is_bot));
}
