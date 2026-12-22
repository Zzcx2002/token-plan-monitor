#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::fs;

use chrono::{TimeZone, Utc};
use rusqlite::Connection;
use serde_json::json;

use super::*;

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn dt(sec: i64) -> chrono::DateTime<Utc> {
    Utc.timestamp_opt(1_734_800_000 + sec, 0)
        .single()
        .unwrap_or_else(Utc::now)
}

#[test]
fn catalog_has_14_builtin_v2_entries() {
    assert_eq!(AGENT_CATALOG.len(), 14);
    assert_eq!(AGENT_CATALOG_VERSION, 2);
    assert!(catalog_entry_for("hermes").is_some());
    assert!(catalog_entry_for("qwen_code").is_some());
    assert_eq!(agent_display_label("claude_code", true), "Claude");
}

#[test]
fn c0a0eae_invariant_1_live_settled_emits_no_waiting() -> TestResult {
    let dir = std::env::temp_dir().join(format!("tpm-中文-orca-{}", uuid::Uuid::new_v4().simple()));
    fs::create_dir_all(&dir)?;
    let db_path = dir.join("agent-session-domain.db");
    {
        let conn = Connection::open(&db_path)?;
        conn.execute_batch(
            "CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT);
             CREATE TABLE journal_items (session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER, turn_completed_at INTEGER, payload_json TEXT, hidden INTEGER NOT NULL DEFAULT 0);",
        )?;
        let rec = json!({
            "provider": "claude",
            "lease": {"claimStatus": "live", "ownerProcess": {"pid": 4242}},
            "lastTurn": {"state": "settled", "settledAt": dt(100).timestamp_millis()},
            "updatedAt": dt(100).timestamp_millis()
        });
        conn.execute(
            "INSERT INTO agent_session_records VALUES (?1, ?2, ?3)",
            ["sess-warm-1", "nat-warm-1", &rec.to_string()],
        )?;
    }

    let mut cache = OrcaDiscoveryCache::new(Some(dir.clone()));
    let acts = cache.poll_live_activities(dt(120), 180.0, 15.0);
    assert!(
        acts.is_empty(),
        "live+settled must NEVER synthesize waiting"
    );
    assert!(!dir.join("agent-session-domain.db-wal").exists());
    assert!(!dir.join("agent-session-domain.db-shm").exists());

    let _ = fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn c0a0eae_invariant_2_top_level_slept_at_vs_reopened_at() {
    let slept = extract_lease_meta(&json!({
        "sleptAt": 2_000_000_000_000_i64,
        "reopenedAt": 1_900_000_000_000_i64,
        "lease": {"claimStatus": "live"}
    }));
    assert!(!slept.lease_live);

    let reopened = extract_lease_meta(&json!({
        "sleptAt": 1_900_000_000_000_i64,
        "reopenedAt": 2_000_000_000_000_i64,
        "lease": {"claimStatus": "live"}
    }));
    assert!(reopened.lease_live);
}

#[test]
fn c0a0eae_invariant_3_quiet_process_emits_no_waiting() {
    let prefs = AgentPreferences::default();
    let mut tracker = ProcessActivityTracker::new();
    let active = vec![ProcessSample {
        pid: 100,
        ppid: 1,
        cpu_percent: 10.0,
        comm: "claude.exe".to_string(),
        args: "claude".to_string(),
    }];
    let (s1, _) = tracker.evaluate(&active, &prefs, dt(0));
    assert!(s1.is_empty());
    let (s2, _) = tracker.evaluate(&active, &prefs, dt(1));
    assert_eq!(s2.len(), 1);
    assert_eq!(s2[0].phase, "running");

    let quiet = vec![ProcessSample {
        pid: 100,
        ppid: 1,
        cpu_percent: 0.2,
        comm: "claude.exe".to_string(),
        args: "claude".to_string(),
    }];
    let _ = tracker.evaluate(&quiet, &prefs, dt(2));
    let _ = tracker.evaluate(&quiet, &prefs, dt(3));
    let (s5, _) = tracker.evaluate(&quiet, &prefs, dt(4));
    assert!(s5.is_empty(), "quiet process must NEVER emit waiting");
}

#[test]
fn c0a0eae_invariant_4_completed_decays_without_waiting_bounce() -> TestResult {
    let prefs = AgentPreferences::default();
    let hook_done = AgentSession::try_new(
        "claude_code",
        "Claude Code",
        "completed",
        "hook",
        "hook:claude_code:s1",
        "回合已完成",
        Some(dt(0)),
        dt(10),
        Some(555),
        false,
        None,
        None,
        "",
        "",
        "",
        None,
        None,
    )?;
    let snap1 = merge_agent_signals(
        &[hook_done],
        &[],
        &[],
        &prefs,
        None,
        dt(10),
        MergeConfig::default(),
    );
    assert_eq!(snap1.sessions[0].phase, "completed");

    let snap2 = merge_agent_signals(
        &[],
        &[],
        &[],
        &prefs,
        Some(&snap1),
        dt(15),
        MergeConfig::default(),
    );
    assert_eq!(snap2.sessions[0].phase, "completed");

    let snap3 = merge_agent_signals(
        &[],
        &[],
        &[],
        &prefs,
        Some(&snap2),
        dt(20),
        MergeConfig::default(),
    );
    assert!(
        snap3.sessions.is_empty(),
        "expired completed must drop, not bounce to waiting"
    );
    Ok(())
}

#[test]
fn c0a0eae_invariant_6_group_phase_aggregation_and_live_activity() -> TestResult {
    let parent = AgentSession::try_new(
        "claude_code",
        "Claude Code",
        "waiting",
        "orca_session",
        "orca:claude_code:p1",
        "等待子任务",
        None,
        dt(10),
        None,
        false,
        None,
        None,
        "",
        "orca",
        "diatom",
        Some("o-parent"),
        None,
    )?;
    let child = AgentSession::try_new(
        "codex",
        "Codex",
        "waiting_approval",
        "orca_session",
        "orca:codex:c1",
        "等待审批 · bash",
        Some(dt(5)),
        dt(10),
        None,
        true,
        Some("o-parent"),
        Some("c1"),
        "Worker",
        "orca",
        "diatom",
        Some("o-child"),
        Some("o-parent"),
    )?;

    let only_waiting = AgentActivitySnapshot {
        sessions: vec![parent.clone()],
        observed_at: Some(dt(10)),
    };
    assert!(
        !only_waiting.has_live_activity(),
        "has_live_activity must exclude waiting"
    );

    let snap = AgentActivitySnapshot {
        sessions: vec![parent, child],
        observed_at: Some(dt(10)),
    };
    assert!(snap.has_live_activity());
    let groups = group_agent_sessions(Some(&snap), false);
    assert_eq!(groups.len(), 1);
    assert_eq!(groups[0].effective_phase, "waiting_approval");
    assert_eq!(groups[0].subagents.len(), 1);
    Ok(())
}

#[test]
fn notifications_cooldown_and_correlation() -> TestResult {
    let prefs = AgentPreferences::default();
    let s1 = AgentSession::try_new(
        "claude_code",
        "Claude Code",
        "completed",
        "hook",
        "hook:claude_code:abcd1234-5678",
        "已完成",
        Some(dt(0)),
        dt(10),
        None,
        false,
        None,
        None,
        "",
        "",
        "",
        None,
        None,
    )?;
    let snap = AgentActivitySnapshot {
        sessions: vec![s1],
        observed_at: Some(dt(10)),
    };
    let (ev1, cd1) = evaluate_agent_notifications(None, &snap, &prefs, &BTreeMap::new(), dt(10));
    assert_eq!(ev1.len(), 1);
    let (ev2, _) = evaluate_agent_notifications(None, &snap, &prefs, &cd1, dt(20));
    assert!(ev2.is_empty(), "cooldown must suppress duplicate notice");
    Ok(())
}

#[test]
fn query_journal_activity_rows_ignores_malformed_json_payloads() -> TestResult {
    let conn = Connection::open_in_memory()?;
    conn.execute_batch(
        "CREATE TABLE journal_items (
            session_id TEXT,
            kind TEXT,
            lifecycle_state TEXT,
            ordinal INTEGER,
            turn_completed_at INTEGER,
            payload_json TEXT,
            hidden INTEGER NOT NULL DEFAULT 0
        );",
    )?;
    conn.execute(
        "INSERT INTO journal_items VALUES ('s1', 'tool-call', 'running', 1, NULL, '{not valid json', 0)",
        [],
    )?;
    conn.execute(
        "INSERT INTO journal_items VALUES ('s1', 'tool-call', 'running', 2, NULL, ?1, 0)",
        [r#"{"body":{"name":"bash","displayName":"Run","startedAt":1734800000000}}"#],
    )?;

    let sids = vec!["s1".to_string()];
    let rows = crate::agent::orca_sqlite::query_journal_activity_rows(&conn, &sids);
    let list = rows.get("s1").ok_or("missing session s1")?;
    assert_eq!(list.len(), 2);
    assert_eq!(list[0].ordinal, 2);
    assert_eq!(list[0].body_name, "bash");
    assert_eq!(list[0].body_display, "Run");
    assert_eq!(list[1].ordinal, 1);
    assert_eq!(list[1].body_name, "");
    assert_eq!(list[1].body_display, "");
    assert_eq!(list[1].started_at, rusqlite::types::Value::Null);
    assert_eq!(list[1].completed_at, rusqlite::types::Value::Null);
    Ok(())
}
