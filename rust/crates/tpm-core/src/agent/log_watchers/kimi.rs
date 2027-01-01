#![forbid(unsafe_code)]

//! Read-only Kimi Code watcher (`wire.jsonl` + `presence/*.json` + `session-index-v5.sqlite`).
//!
//! Strictly NEVER reads `user-history/`, `config.toml`, `device_id`, `session_summary.title`,
//! or `session_summary.last_prompt`.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use rusqlite::types::Value as SqlValue;
use serde_json::Value;

use crate::agent::log_watchers::cursors::{
    is_fresh_within, make_3cat_ledger_event, read_file_text_bounded, sql_epoch_to_utc,
    workspace_leaf, SqlitePollOpen, SqliteRoPollCursor, TailCursor, WATCHER_ACTIVE_LOOKBACK_SECS,
    WATCHER_COMPLETED_TTL_SECS,
};
use crate::agent::log_watchers::watcher_common::{
    sql_i64, sql_str, BoundedSeenSet, WATCHER_SQL_SESSION_LIMIT,
};
use crate::agent::models::AgentSession;
use crate::agent::orca_sqlite::try_table_columns;
use crate::atomic_io::is_unsafe_path;
use crate::metered::readers::{sha256_hex_prefix, KIMI_LOG_ACCOUNT_ID};
use crate::schema::metered_ledger::MeteredLedgerEvent;

const MAX_PRESENCE_BYTES: u64 = 16 * 1024;

#[derive(Debug, Clone, Default)]
struct KimiSummaryMeta {
    parent_id: Option<String>,
    workspace: String,
    archived: bool,
}

#[derive(Debug, Clone, Default)]
struct KimiPresence {
    pid: Option<u32>,
    live: bool,
    started_at: Option<DateTime<Utc>>,
}

#[derive(Debug, Clone, Default)]
struct KimiWireState {
    phase: String,
    detail: String,
    updated_at: Option<DateTime<Utc>>,
}

#[derive(Debug, Default)]
pub struct KimiWatcherState {
    wire_tail: TailCursor,
    index_cursor: SqliteRoPollCursor,
    summaries: BTreeMap<String, KimiSummaryMeta>,
    wire_states: BTreeMap<String, KimiWireState>,
    seen_event_ids: BoundedSeenSet,
}

impl KimiWatcherState {
    pub fn poll(
        &mut self,
        kimi_home: &Path,
        alive_pids: Option<&HashSet<u32>>,
        now: DateTime<Utc>,
    ) -> (Vec<AgentSession>, Vec<MeteredLedgerEvent>) {
        if is_unsafe_path(kimi_home) || !kimi_home.is_dir() {
            self.wire_tail.retain_paths(|_| false);
            self.wire_states.clear();
            return (Vec::new(), Vec::new());
        }
        self.poll_index_db(&kimi_home.join("database").join("session-index-v5.sqlite"));

        let sessions_dir = kimi_home.join("sessions");
        if is_unsafe_path(&sessions_dir) || !sessions_dir.is_dir() {
            self.wire_tail.retain_paths(|_| false);
            self.wire_states.clear();
            return (Vec::new(), Vec::new());
        }

        let mut sessions = Vec::new();
        let mut events = Vec::new();
        let mut live_wire_paths = HashSet::new();
        let mut live_state_keys = HashSet::new();
        let Ok(work_dirs) = fs::read_dir(&sessions_dir) else {
            return (sessions, events);
        };
        for wd in work_dirs.flatten() {
            let wd_path = wd.path();
            let wd_name = wd.file_name().to_string_lossy().to_string();
            if wd_name.starts_with('.') || is_unsafe_path(&wd_path) || !wd_path.is_dir() {
                continue;
            }
            let Ok(sess_dirs) = fs::read_dir(&wd_path) else {
                continue;
            };
            for sd in sess_dirs.flatten() {
                let sd_path = sd.path();
                let sd_name = sd.file_name().to_string_lossy().to_string();
                if !sd_name.starts_with("session_") || is_unsafe_path(&sd_path) || !sd_path.is_dir()
                {
                    continue;
                }
                let session_id = sd_name.strip_prefix("session_").unwrap_or(&sd_name);
                self.poll_session_dir(
                    &sd_path,
                    session_id,
                    alive_pids,
                    now,
                    &mut live_wire_paths,
                    &mut live_state_keys,
                    &mut sessions,
                    &mut events,
                );
            }
        }
        self.wire_tail.retain_paths(|p| live_wire_paths.contains(p));
        self.wire_states.retain(|k, _| live_state_keys.contains(k));
        (sessions, events)
    }

    fn poll_index_db(&mut self, db_path: &Path) {
        let SqlitePollOpen::Opened { conn, sig } = self.index_cursor.open_if_changed(db_path)
        else {
            return;
        };
        let Ok(cols) = try_table_columns(&conn, "session_summary") else {
            return;
        };
        if !cols.contains("id") {
            self.index_cursor.commit_sig(db_path, sig);
            return;
        }
        // Strictly whitelist structural columns only; NEVER read `title` or `last_prompt`.
        let expr = |name: &'static str| if cols.contains(name) { name } else { "NULL" };
        let where_clause = if cols.contains("archived") {
            "WHERE COALESCE(archived, 0) = 0"
        } else {
            ""
        };
        let sql_rowid = format!(
            "SELECT {}, {}, {}, {} FROM session_summary {where_clause} ORDER BY rowid DESC LIMIT {WATCHER_SQL_SESSION_LIMIT}",
            expr("id"),
            expr("archived"),
            expr("parent_id"),
            expr("cwd"),
        );
        let stmt = conn.prepare(&sql_rowid).or_else(|_| {
            let fallback = format!(
                "SELECT {}, {}, {}, {} FROM session_summary {where_clause} LIMIT {WATCHER_SQL_SESSION_LIMIT}",
                expr("id"),
                expr("archived"),
                expr("parent_id"),
                expr("cwd"),
            );
            conn.prepare(&fallback)
        });
        let Ok(mut stmt) = stmt else {
            return;
        };
        let rows = stmt.query_map([], |r| {
            Ok((
                r.get::<_, SqlValue>(0)?,
                r.get::<_, SqlValue>(1)?,
                r.get::<_, SqlValue>(2)?,
                r.get::<_, SqlValue>(3)?,
            ))
        });
        let Ok(iter) = rows else {
            return;
        };
        let mut next = BTreeMap::new();
        for row in iter.flatten() {
            let id = sql_str(&row.0);
            if id.is_empty() {
                continue;
            }
            let archived = sql_i64(&row.1) != 0;
            let parent_raw = sql_str(&row.2);
            let cwd = sql_str(&row.3);
            next.insert(
                id,
                KimiSummaryMeta {
                    parent_id: (!parent_raw.is_empty()).then_some(parent_raw),
                    workspace: workspace_leaf(&cwd),
                    archived,
                },
            );
        }
        self.summaries = next;
        self.index_cursor.commit_sig(db_path, sig);
    }

    fn read_presence(session_dir: &Path, alive_pids: Option<&HashSet<u32>>) -> KimiPresence {
        let pdir = session_dir.join("presence");
        if is_unsafe_path(&pdir) || !pdir.is_dir() {
            return KimiPresence::default();
        }
        let Ok(entries) = fs::read_dir(&pdir) else {
            return KimiPresence::default();
        };
        let mut best = KimiPresence::default();
        for entry in entries.flatten() {
            let p = entry.path();
            if p.extension().and_then(|e| e.to_str()) != Some("json") {
                continue;
            }
            let Some(text) = read_file_text_bounded(&p, MAX_PRESENCE_BYTES) else {
                continue;
            };
            let Ok(v) = serde_json::from_str::<Value>(&text) else {
                continue;
            };
            let pid = v
                .get("pid")
                .and_then(Value::as_u64)
                .and_then(|n| u32::try_from(n).ok())
                .filter(|&n| n > 0);
            let liveness = v
                .get("liveness")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_ascii_lowercase();
            let is_live_flag = matches!(liveness.as_str(), "live" | "alive" | "running" | "active");
            let pid_ok = match (alive_pids, pid) {
                (Some(set), Some(id)) => set.contains(&id),
                _ => is_live_flag,
            };
            let started_at = v
                .get("startedAt")
                .and_then(Value::as_i64)
                .and_then(sql_epoch_to_utc);
            if pid_ok || best.pid.is_none() {
                best = KimiPresence {
                    pid,
                    live: pid_ok && is_live_flag,
                    started_at,
                };
                if best.live {
                    break;
                }
            }
        }
        best
    }

    #[allow(clippy::too_many_arguments)]
    fn poll_session_dir(
        &mut self,
        session_dir: &Path,
        session_id: &str,
        alive_pids: Option<&HashSet<u32>>,
        now: DateTime<Utc>,
        live_wire_paths: &mut HashSet<PathBuf>,
        live_state_keys: &mut HashSet<String>,
        sessions: &mut Vec<AgentSession>,
        events: &mut Vec<MeteredLedgerEvent>,
    ) {
        let meta = self.summaries.get(session_id).cloned().unwrap_or_default();
        if meta.archived {
            return;
        }
        let presence = Self::read_presence(session_dir, alive_pids);
        let agents_dir = session_dir.join("agents");
        if is_unsafe_path(&agents_dir) || !agents_dir.is_dir() {
            return;
        }
        let Ok(agent_dirs) = fs::read_dir(&agents_dir) else {
            return;
        };
        for ad in agent_dirs.flatten() {
            let ad_path = ad.path();
            if is_unsafe_path(&ad_path) || !ad_path.is_dir() {
                continue;
            }
            let agent_name = ad.file_name().to_string_lossy().to_string();
            let wire_path = ad_path.join("wire.jsonl");
            let state_key = format!("{session_id}:{agent_name}");
            if wire_path.is_file() {
                live_wire_paths.insert(wire_path.clone());
            }
            live_state_keys.insert(state_key.clone());
            let lines = self.wire_tail.read_new_lines(&wire_path);
            for line in lines {
                // Skip bulky file-history snapshot lines without parsing them.
                if line.contains("\"entries\"") && !line.contains("\"usage\"") {
                    continue;
                }
                if let Ok(val) = serde_json::from_str::<Value>(&line) {
                    self.ingest_wire_value(&state_key, session_id, &val, now, events);
                }
            }
            let Some(ws) = self.wire_states.get(&state_key) else {
                continue;
            };
            let upd = ws.updated_at.unwrap_or(now);
            let ttl = if ws.phase == "completed" {
                WATCHER_COMPLETED_TTL_SECS
            } else {
                WATCHER_ACTIVE_LOOKBACK_SECS
            };
            if !presence.live && !is_fresh_within(now, upd, ttl) {
                continue;
            }
            let is_sub = agent_name != "main" || meta.parent_id.is_some();
            let parent_sid = if agent_name != "main" {
                Some(session_id)
            } else {
                meta.parent_id.as_deref()
            };
            let sub_id = is_sub.then_some(agent_name.as_str());
            let skey = if is_sub {
                format!("log:kimi_code:{session_id}:sub:{agent_name}")
            } else {
                format!("log:kimi_code:{session_id}")
            };
            let phase = if ws.phase.is_empty() {
                if presence.live {
                    "idle"
                } else {
                    continue;
                }
            } else {
                ws.phase.as_str()
            };
            if let Ok(sess) = AgentSession::try_new(
                "kimi_code",
                "Kimi Code",
                phase,
                "session_log",
                skey,
                if ws.detail.is_empty() {
                    "等待中"
                } else {
                    &ws.detail
                },
                presence.started_at,
                upd,
                presence.pid,
                is_sub,
                parent_sid,
                sub_id,
                if is_sub { "Worker" } else { "" },
                "",
                &meta.workspace,
                None,
                None,
            ) {
                sessions.push(sess);
            }
        }
    }

    fn ingest_wire_value(
        &mut self,
        state_key: &str,
        session_id: &str,
        val: &Value,
        now: DateTime<Utc>,
        events: &mut Vec<MeteredLedgerEvent>,
    ) {
        let ev = val.get("event").and_then(Value::as_object);
        let ts = val
            .get("time")
            .and_then(Value::as_i64)
            .and_then(sql_epoch_to_utc)
            .unwrap_or(now);

        // D-28 3-category tokens (Shape A top-level `usage`, Shape B `event.usage`).
        let usage_obj = val
            .get("usage")
            .and_then(Value::as_object)
            .or_else(|| ev.and_then(|e| e.get("usage")).and_then(Value::as_object));
        if let Some(u) = usage_obj {
            let inp = u.get("inputOther").and_then(Value::as_i64).unwrap_or(0);
            let out = u.get("output").and_then(Value::as_i64).unwrap_or(0);
            let cr = u.get("inputCacheRead").and_then(Value::as_i64).unwrap_or(0);
            let model = val
                .get("model")
                .and_then(Value::as_str)
                .or_else(|| ev.and_then(|e| e.get("model")).and_then(Value::as_str))
                .unwrap_or("kimi");
            let req_id = ev
                .and_then(|e| e.get("requestId").or_else(|| e.get("uuid")))
                .and_then(Value::as_str);
            let seed = req_id
                .map(|r| format!("{session_id}:{r}"))
                .unwrap_or_else(|| {
                    format!("{state_key}:{}:{inp}:{out}:{cr}", ts.timestamp_millis())
                });
            let eid = format!("km-{}", sha256_hex_prefix(&seed, 24));
            if self.seen_event_ids.insert(eid.clone()) {
                if let Some(lev) = make_3cat_ledger_event(
                    eid,
                    ts,
                    KIMI_LOG_ACCOUNT_ID,
                    model,
                    inp,
                    out,
                    cr,
                    0,
                    req_id,
                ) {
                    events.push(lev);
                }
            }
        }

        let ev_type = ev
            .and_then(|e| e.get("type"))
            .and_then(Value::as_str)
            .or_else(|| val.get("type").and_then(Value::as_str))
            .unwrap_or("")
            .to_ascii_lowercase();
        let finish_reason = ev
            .and_then(|e| e.get("finishReason"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_ascii_lowercase();
        let (phase, detail) = if !finish_reason.is_empty()
            || matches!(ev_type.as_str(), "turn_end" | "turn.complete" | "completed")
        {
            ("completed", "回合已完成".to_string())
        } else if ev_type.contains("approval") || ev_type.contains("permission") {
            ("waiting_approval", "等待审批".to_string())
        } else if ev_type.contains("tool") || ev_type.contains("step") || ev_type.contains("turn") {
            let name = ev
                .and_then(|e| e.get("name"))
                .and_then(Value::as_str)
                .unwrap_or("");
            (
                "running",
                if name.is_empty() {
                    "运行中".to_string()
                } else {
                    format!("执行 {name}")
                },
            )
        } else {
            return;
        };
        let st = self.wire_states.entry(state_key.to_string()).or_default();
        if st.updated_at.is_none_or(|prev| ts >= prev) {
            st.phase = phase.to_string();
            st.detail = detail;
            st.updated_at = Some(ts);
        }
    }
}
