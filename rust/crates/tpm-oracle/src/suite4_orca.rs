#![forbid(unsafe_code)]

//! Golden Oracle Suite 4 (Orca SQLite discovery, fusion, and multi-tick FSM).

use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;

use rusqlite::Connection;
use serde_json::{json, Value};
use tpm_core::agent::{
    merge_agent_signals, merge_orca_sessions, resolve_authoritative_orca_parent,
    AgentActivitySnapshot, AgentSession, MergeConfig, OrcaDiscoveryCache, OrcaOrchestrationCache,
};
use tpm_core::error::{CoreError, CoreResult};

use crate::suite4::{parse_dt, parse_prefs, parse_session, session_to_json};

pub(crate) fn op_orca_sqlite_discovery(inp: &Value) -> CoreResult<Value> {
    let now_utc =
        parse_dt(inp.get("now").and_then(Value::as_str).ok_or_else(|| {
            CoreError::Validation("orca_sqlite_discovery missing now".to_string())
        })?)?;
    let unicode = inp
        .get("unicode_path")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let folder_name = if unicode {
        format!("tpm-orca-中文测试-{}", uuid::Uuid::new_v4().simple())
    } else {
        format!("tpm-orca-oracle-{}", uuid::Uuid::new_v4().simple())
    };
    let dir: PathBuf = std::env::temp_dir().join(folder_name);
    fs::create_dir_all(&dir)?;

    let result = (|| -> CoreResult<Value> {
        let domain_db = dir.join("agent-session-domain.db");
        {
            let conn = Connection::open(&domain_db)?;
            conn.execute_batch(
                "CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT);
                 CREATE TABLE journal_items (
                     session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER,
                     turn_completed_at TEXT, payload_json TEXT, hidden INTEGER NOT NULL DEFAULT 0,
                     subagent_row TEXT, subagent_group_key TEXT, producer_parent_ref TEXT, producer_agent_id TEXT
                 );
                 CREATE TABLE journal_item_subagent_names (
                     session_id TEXT, subagent_id TEXT, hidden INTEGER NOT NULL DEFAULT 0
                 );",
            )?;
            if let Some(arr) = inp.get("domain_sessions").and_then(Value::as_array) {
                for row in arr {
                    let sid = row.get("session_id").and_then(Value::as_str).unwrap_or("");
                    let adopted = row.get("adopted_native_id").and_then(Value::as_str);
                    let rec = row
                        .get("record")
                        .cloned()
                        .unwrap_or(Value::Null)
                        .to_string();
                    conn.execute(
                        "INSERT INTO agent_session_records (session_id, adopted_native_id, record_json) VALUES (?1, ?2, ?3)",
                        rusqlite::params![sid, adopted, rec],
                    )?;
                }
            }
            if let Some(arr) = inp.get("journal_items").and_then(Value::as_array) {
                for row in arr {
                    conn.execute(
                        "INSERT INTO journal_items (session_id, kind, lifecycle_state, ordinal, turn_completed_at, payload_json, hidden, subagent_row, subagent_group_key, producer_parent_ref, producer_agent_id)
                         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
                        rusqlite::params![
                            row.get("session_id").and_then(Value::as_str).unwrap_or(""),
                            row.get("kind").and_then(Value::as_str).unwrap_or(""),
                            row.get("lifecycle_state").and_then(Value::as_str).unwrap_or(""),
                            row.get("ordinal").and_then(Value::as_i64).unwrap_or(0),
                            row.get("turn_completed_at").and_then(Value::as_str),
                            row.get("payload").cloned().unwrap_or(json!({})).to_string(),
                            row.get("hidden").and_then(Value::as_i64).unwrap_or(0),
                            row.get("subagent_row").and_then(Value::as_str),
                            row.get("subagent_group_key").and_then(Value::as_str),
                            row.get("producer_parent_ref").and_then(Value::as_str),
                            row.get("producer_agent_id").and_then(Value::as_str),
                        ],
                    )?;
                }
            }
            if let Some(arr) = inp.get("subagent_names").and_then(Value::as_array) {
                for row in arr {
                    conn.execute(
                        "INSERT INTO journal_item_subagent_names (session_id, subagent_id, hidden) VALUES (?1, ?2, ?3)",
                        rusqlite::params![
                            row.get("session_id").and_then(Value::as_str).unwrap_or(""),
                            row.get("subagent_id").and_then(Value::as_str).unwrap_or(""),
                            row.get("hidden").and_then(Value::as_i64).unwrap_or(0),
                        ],
                    )?;
                }
            }
        }

        let has_orch = inp
            .get("dispatches")
            .and_then(Value::as_array)
            .is_some_and(|a| !a.is_empty());
        if has_orch {
            let orch_db = dir.join("orchestration.db");
            let conn = Connection::open(&orch_db)?;
            conn.execute_batch(
                "CREATE TABLE dispatch_contexts (
                     id TEXT PRIMARY KEY, run_id TEXT, task_id TEXT, assignee_orca_session_id TEXT,
                     creator_orca_session_id TEXT, creator_dispatch_id TEXT, status TEXT, depth INTEGER,
                     dispatched_at TEXT, completed_at TEXT, last_heartbeat_at TEXT
                 );
                 CREATE TABLE worker_dispatches (dispatch_id TEXT PRIMARY KEY, state TEXT, stage TEXT, worktree_id TEXT, start_options TEXT);
                 CREATE TABLE worker_presence (dispatch_id TEXT PRIMARY KEY, presence TEXT);",
            )?;
            if let Some(arr) = inp.get("dispatches").and_then(Value::as_array) {
                for d in arr {
                    conn.execute(
                        "INSERT INTO dispatch_contexts VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
                        rusqlite::params![
                            d.get("id").and_then(Value::as_str).unwrap_or(""),
                            d.get("run_id").and_then(Value::as_str).unwrap_or(""),
                            d.get("task_id").and_then(Value::as_str).unwrap_or(""),
                            d.get("assignee").and_then(Value::as_str).unwrap_or(""),
                            d.get("creator").and_then(Value::as_str).unwrap_or(""),
                            d.get("creator_dispatch_id").and_then(Value::as_str).unwrap_or(""),
                            d.get("status").and_then(Value::as_str).unwrap_or(""),
                            d.get("depth").and_then(Value::as_i64).unwrap_or(0),
                            d.get("dispatched_at").and_then(Value::as_str),
                            d.get("completed_at").and_then(Value::as_str),
                            d.get("last_heartbeat_at").and_then(Value::as_str),
                        ],
                    )?;
                    if let Some(opts) = d.get("start_options") {
                        conn.execute(
                            "INSERT INTO worker_dispatches VALUES (?1, ?2, ?3, ?4, ?5)",
                            rusqlite::params![
                                d.get("id").and_then(Value::as_str).unwrap_or(""),
                                d.get("worker_state").and_then(Value::as_str).unwrap_or(""),
                                d.get("worker_stage").and_then(Value::as_str).unwrap_or(""),
                                d.get("worktree_id").and_then(Value::as_str).unwrap_or(""),
                                opts.to_string(),
                            ],
                        )?;
                    }
                    if let Some(pres) = d.get("presence").and_then(Value::as_str) {
                        conn.execute(
                            "INSERT INTO worker_presence VALUES (?1, ?2)",
                            rusqlite::params![
                                d.get("id").and_then(Value::as_str).unwrap_or(""),
                                pres
                            ],
                        )?;
                    }
                }
            }
        }

        let lookback = inp
            .get("lookback_seconds")
            .and_then(Value::as_f64)
            .unwrap_or(180.0);
        let comp_ttl = inp
            .get("completed_ttl_seconds")
            .and_then(Value::as_f64)
            .unwrap_or(15.0);

        let mut disc_cache = OrcaDiscoveryCache::new(Some(dir.clone()));
        let mut acts = disc_cache.poll_live_activities(now_utc, lookback, comp_ttl);
        acts.sort_by(|a, b| a.orca_session_id.cmp(&b.orca_session_id));

        let mut orch_cache = OrcaOrchestrationCache::new(Some(dir.clone()));
        let orch = orch_cache.snapshot(now_utc);
        let index = disc_cache.refresh_index();

        let resolutions: Vec<Value> = inp
            .get("resolve_parents")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .map(|q| {
                        let r = resolve_authoritative_orca_parent(
                            q.get("orca_session_id").and_then(Value::as_str),
                            q.get("agent_id").and_then(Value::as_str).unwrap_or(""),
                            q.get("native_session_id")
                                .and_then(Value::as_str)
                                .unwrap_or(""),
                            Some(index),
                            Some(&orch),
                        );
                        json!({
                            "orca_session_id": r.orca_session_id,
                            "parent_orca_session_id": r.parent_orca_session_id,
                            "parent_native_session_id": r.parent_native_session_id,
                            "role_hint": r.role_hint,
                        })
                    })
                    .collect()
            })
            .unwrap_or_default();

        let mut side_effects = Vec::new();
        for name in [
            "agent-session-domain.db-wal",
            "agent-session-domain.db-shm",
            "orchestration.db-wal",
            "orchestration.db-shm",
        ] {
            if dir.join(name).exists() {
                side_effects.push(name.to_string());
            }
        }

        Ok(json!({
            "activities": acts.iter().map(|a| json!({
                "orca_session_id": a.orca_session_id,
                "agent_id": a.agent_id,
                "native_session_id": a.native_session_id,
                "phase": a.phase,
                "detail": a.detail,
                "workspace_label": a.workspace_label,
                "owner_pid": a.owner_pid,
                "parent_orca_session_id": a.parent_orca_session_id,
                "subagent_group_key": a.subagent_group_key,
            })).collect::<Vec<_>>(),
            "parent_resolutions": resolutions,
            "wal_shm_side_effects": side_effects,
        }))
    })();

    let _ = fs::remove_dir_all(&dir);
    result
}

pub(crate) fn op_orca_fusion(inp: &Value) -> CoreResult<Value> {
    let mut merged: BTreeMap<String, AgentSession> = BTreeMap::new();
    if let Some(arr) = inp.get("merged").and_then(Value::as_array) {
        for v in arr {
            let s = parse_session(v)?;
            merged.insert(s.session_key.clone(), s);
        }
    }
    let mut prev_by_key: BTreeMap<String, AgentSession> = BTreeMap::new();
    if let Some(arr) = inp.get("prev").and_then(Value::as_array) {
        for v in arr {
            let s = parse_session(v)?;
            prev_by_key.insert(s.session_key.clone(), s);
        }
    }
    let mut orca_sessions = Vec::new();
    if let Some(arr) = inp.get("orca_sessions").and_then(Value::as_array) {
        for v in arr {
            orca_sessions.push(parse_session(v)?);
        }
    }
    merge_orca_sessions(&orca_sessions, &prev_by_key, &mut merged);
    Ok(json!({
        "merged": merged.values().map(session_to_json).collect::<Vec<_>>(),
    }))
}

pub(crate) fn op_merge_agent_signals(inp: &Value) -> CoreResult<Value> {
    let prefs = parse_prefs(inp.get("prefs"));
    let cfg = MergeConfig {
        completed_dwell_seconds: inp
            .get("completed_dwell_seconds")
            .and_then(Value::as_f64)
            .unwrap_or(8.0),
        exit_grace_seconds: inp
            .get("exit_grace_seconds")
            .and_then(Value::as_f64)
            .unwrap_or(2.5),
    };
    let ticks = inp
        .get("ticks")
        .and_then(Value::as_array)
        .ok_or_else(|| CoreError::Validation("merge_agent_signals requires ticks".to_string()))?;
    let mut prev: Option<AgentActivitySnapshot> = None;
    let mut out_ticks = Vec::with_capacity(ticks.len());

    for tick in ticks {
        let now = parse_dt(
            tick.get("now")
                .and_then(Value::as_str)
                .ok_or_else(|| CoreError::Validation("tick missing now".to_string()))?,
        )?;
        let load = |k: &str| -> CoreResult<Vec<AgentSession>> {
            let mut v = Vec::new();
            if let Some(arr) = tick.get(k).and_then(Value::as_array) {
                for item in arr {
                    v.push(parse_session(item)?);
                }
            }
            Ok(v)
        };
        let hooks = load("hooks")?;
        let procs = load("processes")?;
        let logs = load("logs")?;
        let snap = merge_agent_signals(&hooks, &procs, &logs, &prefs, prev.as_ref(), now, cfg);
        out_ticks.push(json!({
            "has_live_activity": snap.has_live_activity(),
            "primary_phase": snap.primary_phase(),
            "tray_activity": snap.tray_activity(),
            "sessions": snap.sessions.iter().map(session_to_json).collect::<Vec<_>>(),
        }));
        prev = Some(snap);
    }
    Ok(json!({ "ticks": out_ticks }))
}
