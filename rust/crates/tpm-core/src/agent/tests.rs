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

#[test]
fn d35_bot_ws_only_not_inherited_by_embedded_subagent_and_fsm_fuses_is_bot() -> TestResult {
    let mut bot_ws = std::collections::HashSet::new();
    bot_ws.insert("folder:bot-ws-1".to_string());
    let rec_parent = serde_json::json!({
        "provider": "claude",
        "location": { "workspaceId": "folder:bot-ws-1" },
        "botContextKeys": ["chat-1"],
        "lease": { "claimStatus": "live", "ownerProcess": { "pid": 100 } },
        "lastTurn": { "state": "open", "at": dt(0).timestamp_millis() },
        "updatedAt": dt(0).timestamp_millis()
    })
    .to_string();
    let rec_sub = serde_json::json!({
        "provider": "claude",
        "location": { "workspaceId": "folder:bot-ws-1" },
        "lease": { "claimStatus": "live", "ownerProcess": { "pid": 101 } },
        "lastTurn": { "state": "open", "at": dt(10).timestamp_millis() },
        "updatedAt": dt(10).timestamp_millis()
    })
    .to_string();
    let parent = crate::agent::orca_discovery::parse_session_row_with_bots(
        "parent-bot",
        None,
        &rec_parent,
        &BTreeMap::new(),
        &BTreeMap::new(),
        &bot_ws,
    )
    .ok_or("parse parent failed")?;
    let sub = crate::agent::orca_discovery::parse_session_row_with_bots(
        "sub-plain",
        None,
        &rec_sub,
        &BTreeMap::new(),
        &BTreeMap::new(),
        &bot_ws,
    )
    .ok_or("parse sub failed")?;
    assert!(parent.is_bot && !parent.is_bot_ws_only);
    assert!(sub.is_bot && sub.is_bot_ws_only);

    let conn = Connection::open_in_memory()?;
    conn.execute_batch(
        "CREATE TABLE journal_item_subagent_names (session_id TEXT, subagent_id TEXT, hidden INTEGER DEFAULT 0);
         INSERT INTO journal_item_subagent_names VALUES ('parent-bot', 'sub-plain', 0);
         CREATE TABLE journal_items (session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER, turn_completed_at INTEGER, payload_json TEXT, hidden INTEGER DEFAULT 0);",
    )?;
    let mut idx = crate::agent::orca_discovery::OrcaSessionIndex::new(
        vec![parent, sub],
        None,
        Vec::new(),
        BTreeMap::new(),
        BTreeMap::new(),
    );
    let acts = crate::agent::orca_discovery::try_poll_live_activities_on_conn(
        &conn,
        &mut idx,
        dt(15),
        180.0,
        15.0,
    )?;
    assert!(
        acts.iter()
            .any(|a| a.orca_session_id == "sub-plain" && a.phase == "running"),
        "embedded subagent in bot folder must not be suppressed as dormant bot"
    );

    // Verify activity_fsm fuses is_bot through merge_hook_sessions, should_suppress_hook & promote_hook_subagents.
    let mut h1 = AgentSession::try_new(
        "claude_code",
        "Claude Code",
        "running",
        "hook",
        "hook:claude_code:bot-s1",
        "执行",
        Some(dt(0)),
        dt(10),
        Some(100),
        false,
        None,
        None,
        "",
        "",
        "",
        Some("parent-bot"),
        None,
    )?;
    h1.is_bot = false;
    let mut log_bot = h1.clone();
    log_bot.source = "orca_session".to_string();
    log_bot.session_key = "orca:claude_code:bot-s1".to_string();
    log_bot.is_bot = true;
    log_bot.updated_at = dt(12);
    let merged = merge_agent_signals(
        &[h1],
        &[],
        &[log_bot],
        &AgentPreferences::default(),
        None,
        dt(15),
        MergeConfig::default(),
    );
    let got = merged
        .sessions
        .iter()
        .find(|s| s.session_key == "hook:claude_code:bot-s1")
        .ok_or("missing fused hook session")?;
    assert!(got.is_bot, "should_suppress_hook must backfill is_bot");
    let mut h_dup_a = got.clone();
    h_dup_a.is_bot = false;
    h_dup_a.updated_at = dt(20);
    let mut h_dup_b = got.clone();
    h_dup_b.is_bot = true;
    h_dup_b.updated_at = dt(18);
    let dup_merged = merge_agent_signals(
        &[h_dup_a, h_dup_b],
        &[],
        &[],
        &AgentPreferences::default(),
        None,
        dt(21),
        MergeConfig::default(),
    );
    assert!(dup_merged.sessions[0].is_bot);

    let mut h_sub = AgentSession::try_new(
        "claude_code",
        "Claude Code",
        "running",
        "hook",
        "hook:claude_code:nat-sub-9999",
        "子任务",
        Some(dt(0)),
        dt(10),
        Some(200),
        false,
        None,
        None,
        "",
        "",
        "",
        None,
        None,
    )?;
    h_sub.is_bot = false;
    let mut orch_sub = AgentSession::try_new(
        "claude_code",
        "Claude Code",
        "running",
        "orca_session",
        "orca:claude_code:nat-sub-9999",
        "子任务",
        Some(dt(0)),
        dt(11),
        Some(200),
        true,
        Some("parent-bot"),
        Some("nat-sub-9999"),
        "Worker",
        "orca",
        "",
        Some("sub-9999"),
        Some("parent-bot"),
    )?;
    orch_sub.is_bot = true;
    let promoted = merge_agent_signals(
        &[h_sub],
        &[],
        &[orch_sub],
        &AgentPreferences::default(),
        None,
        dt(12),
        MergeConfig::default(),
    );
    assert!(
        promoted.sessions.iter().any(|s| s.is_subagent && s.is_bot),
        "promote_hook_subagents must propagate h.is_bot || m.is_bot"
    );
    Ok(())
}

#[test]
fn orca_sqlite_propagates_sqlite_busy_instead_of_empty_vec() -> TestResult {
    let dir = std::env::temp_dir().join(format!("tpm-busy-core-{}", uuid::Uuid::new_v4().simple()));
    std::fs::create_dir_all(&dir)?;
    let db_path = dir.join("agent-session-domain.db");
    let writer = Connection::open(&db_path)?;
    writer.execute_batch(
        "CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT);
         CREATE TABLE journal_items (session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER, turn_completed_at INTEGER, payload_json TEXT, hidden INTEGER DEFAULT 0);
         CREATE TABLE dispatch_contexts (id TEXT PRIMARY KEY, assignee_orca_session_id TEXT);",
    )?;
    writer.execute_batch("BEGIN EXCLUSIVE;")?;
    let reader = crate::agent::orca_sqlite::open_sqlite_readonly(&db_path, 50)
        .ok_or("readonly open failed")?;
    assert!(
        crate::agent::orca_discovery::try_load_domain_sessions_on_conn(
            &reader,
            &BTreeMap::new(),
            &BTreeMap::new(),
            &std::collections::HashSet::new(),
        )
        .is_err()
    );
    assert!(crate::agent::orca_sqlite::try_query_journal_activity_rows(
        &reader,
        &["s1".to_string()]
    )
    .is_err());
    assert!(
        crate::agent::orca_orchestration::try_load_orchestration_on_conn(&reader, dt(0)).is_err()
    );
    let _ = writer.execute_batch("ROLLBACK;");
    drop(reader);
    drop(writer);
    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}
