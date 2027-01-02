#![forbid(unsafe_code)]

//! Stage 1A Qwen Code defensive JSONL watcher and Stage 1B watchers:
//! - Gemini CLI (`~/.gemini/tmp/<projectHash>/chats/*.json[l]`, skipping `antigravity`)
//! - GitHub Copilot CLI (`~/.copilot/session-state/<id>/events.jsonl` + optional `session-store.db`)
//! - Process-free Cline & Roo Code (`ui_messages.json`, `>= 10s` mtime throttle, zero process match)
//!
//! Strictly NEVER reads `api_conversation_history.json`, `auth.json`, `.credentials.json`,
//! `state.vscdb`, or `.pb` files.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use rusqlite::types::Value as SqlValue;
use serde_json::Value;

use crate::agent::log_watchers::cursors::{
    file_sig_if_safe, is_fresh_within, make_3cat_ledger_event, read_file_text_bounded,
    sql_epoch_to_utc, SqlitePollOpen, SqliteRoPollCursor, TailCursor, MAX_TAIL_READ_BYTES,
    WATCHER_ACTIVE_LOOKBACK_SECS, WATCHER_COMPLETED_TTL_SECS,
};
use crate::agent::log_watchers::watcher_common::{
    bounded_cutoff_secs, parse_ts_value, BoundedSeenSet, WATCHER_SQL_SESSION_LIMIT,
};
use crate::agent::models::AgentSession;
use crate::agent::orca_sqlite::try_table_columns;
use crate::atomic_io::is_unsafe_path;
use crate::metered::readers::{
    sha256_hex_prefix, COPILOT_LOG_ACCOUNT_ID, GEMINI_LOG_ACCOUNT_ID, QWEN_LOG_ACCOUNT_ID,
};
use crate::schema::metered_ledger::MeteredLedgerEvent;

#[derive(Debug, Default)]
pub struct QwenWatcherState {
    tail: TailCursor,
    seen_ids: BoundedSeenSet,
    states: BTreeMap<String, (String, String, DateTime<Utc>)>,
}

impl QwenWatcherState {
    pub fn poll(
        &mut self,
        qwen_home: &Path,
        now: DateTime<Utc>,
    ) -> (Vec<AgentSession>, Vec<MeteredLedgerEvent>) {
        let projects = qwen_home.join("projects");
        if is_unsafe_path(qwen_home) || is_unsafe_path(&projects) || !projects.is_dir() {
            self.tail.retain_paths(|_| false);
            self.states.clear();
            return (Vec::new(), Vec::new());
        }
        let mut events = Vec::new();
        let mut live_paths = HashSet::new();
        let mut live_sids = HashSet::new();
        if let Ok(proj_dirs) = fs::read_dir(&projects) {
            for pd in proj_dirs.flatten() {
                let chats = pd.path().join("chats");
                if is_unsafe_path(&chats) || !chats.is_dir() {
                    continue;
                }
                let Ok(files) = fs::read_dir(&chats) else {
                    continue;
                };
                for f in files.flatten() {
                    let p = f.path();
                    if p.extension().and_then(|e| e.to_str()) != Some("jsonl") {
                        continue;
                    }
                    let sid = p
                        .file_stem()
                        .and_then(|s| s.to_str())
                        .unwrap_or("qwen")
                        .to_string();
                    live_paths.insert(p.clone());
                    live_sids.insert(sid.clone());
                    for line in self.tail.read_new_lines(&p) {
                        let Ok(val) = serde_json::from_str::<Value>(&line) else {
                            continue;
                        };
                        self.ingest_line(&sid, &val, now, &mut events);
                    }
                }
            }
        }
        self.tail.retain_paths(|p| live_paths.contains(p));
        self.states.retain(|sid, _| live_sids.contains(sid));
        let sessions = self
            .states
            .iter()
            .filter_map(|(sid, (phase, detail, upd))| {
                let ttl = if phase == "completed" {
                    WATCHER_COMPLETED_TTL_SECS
                } else {
                    WATCHER_ACTIVE_LOOKBACK_SECS
                };
                is_fresh_within(now, *upd, ttl).then(|| {
                    AgentSession::try_new(
                        "qwen_code",
                        "Qwen Code",
                        phase.as_str(),
                        "session_log",
                        format!("log:qwen_code:{sid}"),
                        detail.as_str(),
                        None,
                        *upd,
                        None,
                        false,
                        None,
                        None,
                        "",
                        "",
                        "",
                        None,
                        None,
                    )
                    .ok()
                })?
            })
            .collect();
        (sessions, events)
    }

    fn ingest_line(
        &mut self,
        sid: &str,
        val: &Value,
        now: DateTime<Utc>,
        events: &mut Vec<MeteredLedgerEvent>,
    ) {
        let ts = parse_ts_value(val.get("timestamp").or_else(|| val.get("time")), now);
        if let Some(u) = val
            .get("usage")
            .or_else(|| val.get("message").and_then(|m| m.get("usage")))
            .and_then(Value::as_object)
        {
            let inp = u
                .get("input_tokens")
                .or_else(|| u.get("prompt_tokens"))
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let out = u
                .get("output_tokens")
                .or_else(|| u.get("completion_tokens"))
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let cr = u
                .get("cache_read_input_tokens")
                .or_else(|| u.get("cache_read_tokens"))
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let model = val.get("model").and_then(Value::as_str).unwrap_or("qwen");
            let eid = format!(
                "qw-{}",
                sha256_hex_prefix(
                    &format!("{sid}:{}:{inp}:{out}:{cr}", ts.timestamp_millis()),
                    24
                )
            );
            if self.seen_ids.insert(eid.clone()) {
                if let Some(ev) = make_3cat_ledger_event(
                    eid,
                    ts,
                    QWEN_LOG_ACCOUNT_ID,
                    model,
                    inp,
                    out,
                    cr,
                    0,
                    None,
                ) {
                    events.push(ev);
                }
            }
        }
        let kind = val
            .get("type")
            .or_else(|| val.get("hook_event_name"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_ascii_lowercase();
        let (phase, detail) = if kind.contains("permission") || kind.contains("approval") {
            ("waiting_approval", "等待审批")
        } else if matches!(kind.as_str(), "stop" | "turn_end" | "completed") {
            ("completed", "回合已完成")
        } else if !kind.is_empty() {
            ("running", "运行中")
        } else {
            return;
        };
        self.states
            .insert(sid.to_string(), (phase.to_string(), detail.to_string(), ts));
    }
}

#[derive(Debug, Default)]
pub struct GeminiWatcherState {
    tail: TailCursor,
    json_sigs: BTreeMap<PathBuf, (i64, u64)>,
    seen_ids: BoundedSeenSet,
    states: BTreeMap<String, (String, String, DateTime<Utc>)>,
}

impl GeminiWatcherState {
    pub fn poll(
        &mut self,
        gemini_home: &Path,
        now: DateTime<Utc>,
    ) -> (Vec<AgentSession>, Vec<MeteredLedgerEvent>) {
        let tmp_dir = gemini_home.join("tmp");
        if is_unsafe_path(gemini_home) || is_unsafe_path(&tmp_dir) || !tmp_dir.is_dir() {
            self.tail.retain_paths(|_| false);
            self.json_sigs.clear();
            self.states.clear();
            return (Vec::new(), Vec::new());
        }
        let mut events = Vec::new();
        let mut live_paths = HashSet::new();
        let mut live_sids = HashSet::new();
        if let Ok(hashes) = fs::read_dir(&tmp_dir) {
            for hd in hashes.flatten() {
                let hname = hd.file_name().to_string_lossy().to_string();
                // Keep strictly isolated from `~/.gemini/antigravity/`.
                if hname.eq_ignore_ascii_case("antigravity") {
                    continue;
                }
                let chats = hd.path().join("chats");
                if is_unsafe_path(&chats) || !chats.is_dir() {
                    continue;
                }
                let Ok(files) = fs::read_dir(&chats) else {
                    continue;
                };
                for f in files.flatten() {
                    let p = f.path();
                    let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("");
                    let sid = p
                        .file_stem()
                        .and_then(|s| s.to_str())
                        .unwrap_or("gemini")
                        .to_string();
                    if ext == "jsonl" {
                        live_paths.insert(p.clone());
                        live_sids.insert(sid.clone());
                        for line in self.tail.read_new_lines(&p) {
                            if let Ok(val) = serde_json::from_str::<Value>(&line) {
                                self.ingest_value(&sid, &val, now, &mut events);
                            }
                        }
                    } else if ext == "json" {
                        let Some(sig) = file_sig_if_safe(&p) else {
                            continue;
                        };
                        live_paths.insert(p.clone());
                        live_sids.insert(sid.clone());
                        if self.json_sigs.get(&p) == Some(&sig) {
                            continue;
                        }
                        if let Some(txt) = read_file_text_bounded(&p, MAX_TAIL_READ_BYTES) {
                            if let Ok(val) = serde_json::from_str::<Value>(&txt) {
                                self.ingest_value(&sid, &val, now, &mut events);
                            }
                            self.json_sigs.insert(p, sig);
                        }
                    }
                }
            }
        }
        self.tail.retain_paths(|p| live_paths.contains(p));
        self.json_sigs.retain(|p, _| live_paths.contains(p));
        self.states.retain(|sid, _| live_sids.contains(sid));
        let sessions = self
            .states
            .iter()
            .filter_map(|(sid, (phase, detail, upd))| {
                let ttl = if phase == "completed" {
                    WATCHER_COMPLETED_TTL_SECS
                } else {
                    WATCHER_ACTIVE_LOOKBACK_SECS
                };
                is_fresh_within(now, *upd, ttl).then(|| {
                    AgentSession::try_new(
                        "gemini_cli",
                        "Gemini CLI",
                        phase.as_str(),
                        "session_log",
                        format!("log:gemini_cli:{sid}"),
                        detail.as_str(),
                        None,
                        *upd,
                        None,
                        false,
                        None,
                        None,
                        "",
                        "",
                        "",
                        None,
                        None,
                    )
                    .ok()
                })?
            })
            .collect();
        (sessions, events)
    }

    fn ingest_value(
        &mut self,
        sid: &str,
        val: &Value,
        now: DateTime<Utc>,
        events: &mut Vec<MeteredLedgerEvent>,
    ) {
        let ts = parse_ts_value(val.get("lastUpdated").or_else(|| val.get("timestamp")), now);
        if let Some(arr) = val.get("messages").and_then(Value::as_array) {
            for msg in arr {
                self.ingest_tokens(sid, msg, parse_ts_value(msg.get("timestamp"), ts), events);
            }
        } else {
            self.ingest_tokens(sid, val, ts, events);
        }
        let kind = val
            .get("type")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_ascii_lowercase();
        let (phase, detail) = if kind.contains("approval") || kind.contains("permission") {
            ("waiting_approval", "等待审批")
        } else if matches!(kind.as_str(), "stop" | "afteragent" | "completed") {
            ("completed", "回合已完成")
        } else {
            ("running", "运行中")
        };
        self.states
            .insert(sid.to_string(), (phase.to_string(), detail.to_string(), ts));
    }

    fn ingest_tokens(
        &mut self,
        sid: &str,
        obj: &Value,
        ts: DateTime<Utc>,
        events: &mut Vec<MeteredLedgerEvent>,
    ) {
        let Some(t) = obj.get("tokens").and_then(Value::as_object) else {
            return;
        };
        let inp = t.get("input").and_then(Value::as_i64).unwrap_or(0);
        let out = t.get("output").and_then(Value::as_i64).unwrap_or(0);
        let cr = t.get("cached").and_then(Value::as_i64).unwrap_or(0);
        let model = obj.get("model").and_then(Value::as_str).unwrap_or("gemini");
        let eid = format!(
            "gm-{}",
            sha256_hex_prefix(
                &format!("{sid}:{}:{inp}:{out}:{cr}", ts.timestamp_millis()),
                24
            )
        );
        if self.seen_ids.insert(eid.clone()) {
            if let Some(ev) =
                make_3cat_ledger_event(eid, ts, GEMINI_LOG_ACCOUNT_ID, model, inp, out, cr, 0, None)
            {
                events.push(ev);
            }
        }
    }
}

#[derive(Debug, Default)]
pub struct CopilotWatcherState {
    tail: TailCursor,
    db_cursor: SqliteRoPollCursor,
    seen_ids: BoundedSeenSet,
    states: BTreeMap<String, (String, String, DateTime<Utc>)>,
}

impl CopilotWatcherState {
    pub fn poll(
        &mut self,
        copilot_home: &Path,
        now: DateTime<Utc>,
    ) -> (Vec<AgentSession>, Vec<MeteredLedgerEvent>) {
        if is_unsafe_path(copilot_home) || !copilot_home.is_dir() {
            self.tail.retain_paths(|_| false);
            self.states.clear();
            return (Vec::new(), Vec::new());
        }
        let mut events = Vec::new();
        let mut live_paths = HashSet::new();
        let ss_dir = copilot_home.join("session-state");
        if !is_unsafe_path(&ss_dir) && ss_dir.is_dir() {
            if let Ok(dirs) = fs::read_dir(&ss_dir) {
                for entry in dirs.flatten() {
                    let sid = entry.file_name().to_string_lossy().to_string();
                    let ev_path = entry.path().join("events.jsonl");
                    if ev_path.is_file() {
                        live_paths.insert(ev_path.clone());
                    }
                    for line in self.tail.read_new_lines(&ev_path) {
                        if let Ok(val) = serde_json::from_str::<Value>(&line) {
                            self.ingest_event(&sid, &val, now, &mut events);
                        }
                    }
                }
            }
        }
        self.tail.retain_paths(|p| live_paths.contains(p));
        self.poll_store_db(&copilot_home.join("session-store.db"), now);
        self.states.retain(|_, (_, _, upd)| {
            is_fresh_within(
                now,
                *upd,
                WATCHER_ACTIVE_LOOKBACK_SECS.max(WATCHER_COMPLETED_TTL_SECS),
            )
        });
        let sessions = self
            .states
            .iter()
            .filter_map(|(sid, (phase, detail, upd))| {
                let ttl = if phase == "completed" {
                    WATCHER_COMPLETED_TTL_SECS
                } else {
                    WATCHER_ACTIVE_LOOKBACK_SECS
                };
                is_fresh_within(now, *upd, ttl).then(|| {
                    AgentSession::try_new(
                        "copilot_cli",
                        "GitHub Copilot CLI",
                        phase.as_str(),
                        "session_log",
                        format!("log:copilot_cli:{sid}"),
                        detail.as_str(),
                        None,
                        *upd,
                        None,
                        false,
                        None,
                        None,
                        "",
                        "",
                        "",
                        None,
                        None,
                    )
                    .ok()
                })?
            })
            .collect();
        (sessions, events)
    }

    fn poll_store_db(&mut self, db_path: &Path, now: DateTime<Utc>) {
        let SqlitePollOpen::Opened { conn, sig } = self.db_cursor.open_if_changed(db_path) else {
            return;
        };
        if let Ok(cols) = try_table_columns(&conn, "sessions") {
            if cols.contains("id") {
                let ts_col = if cols.contains("updated_at") {
                    "updated_at"
                } else {
                    "NULL"
                };
                let cutoff = bounded_cutoff_secs(now);
                let sql = if cols.contains("updated_at") {
                    format!("SELECT id, {ts_col} FROM sessions WHERE updated_at IS NULL OR typeof(updated_at) = 'text' OR updated_at >= {cutoff} ORDER BY updated_at DESC LIMIT {WATCHER_SQL_SESSION_LIMIT}")
                } else {
                    format!("SELECT id, {ts_col} FROM sessions LIMIT {WATCHER_SQL_SESSION_LIMIT}")
                };
                if let Ok(mut stmt) = conn.prepare(&sql) {
                    if let Ok(rows) = stmt.query_map([], |r| {
                        Ok((r.get::<_, SqlValue>(0)?, r.get::<_, SqlValue>(1)?))
                    }) {
                        for (id_v, ts_v) in rows.flatten() {
                            let SqlValue::Text(sid) = id_v else {
                                continue;
                            };
                            let ts_opt = match ts_v {
                                SqlValue::Integer(i) => sql_epoch_to_utc(i),
                                SqlValue::Real(f) => sql_epoch_to_utc(f as i64),
                                SqlValue::Text(ref s) => {
                                    let trimmed = s.trim();
                                    DateTime::parse_from_rfc3339(&trimmed.replace('Z', "+00:00"))
                                        .map(|dt| dt.with_timezone(&Utc))
                                        .ok()
                                        .or_else(|| {
                                            trimmed.parse::<i64>().ok().and_then(sql_epoch_to_utc)
                                        })
                                }
                                _ => None,
                            };
                            let Some(ts) = ts_opt else {
                                continue;
                            };
                            if !is_fresh_within(now, ts, WATCHER_ACTIVE_LOOKBACK_SECS) {
                                continue;
                            }
                            self.states.entry(sid).or_insert_with(|| {
                                ("running".to_string(), "运行中".to_string(), ts)
                            });
                        }
                    }
                }
            }
        }
        self.db_cursor.commit_sig(db_path, sig);
    }

    fn ingest_event(
        &mut self,
        sid: &str,
        val: &Value,
        now: DateTime<Utc>,
        events: &mut Vec<MeteredLedgerEvent>,
    ) {
        let ts = parse_ts_value(val.get("timestamp").or_else(|| val.get("time")), now);
        let ev_type = val
            .get("type")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_ascii_lowercase();
        let data = val.get("data").unwrap_or(val);
        if let Some(u) = data
            .get("usage")
            .or_else(|| val.get("usage"))
            .and_then(Value::as_object)
        {
            let inp = u
                .get("inputTokens")
                .or_else(|| u.get("input_tokens"))
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let out = u
                .get("outputTokens")
                .or_else(|| u.get("output_tokens"))
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let cr = u
                .get("cacheReadTokens")
                .or_else(|| u.get("cache_read_tokens"))
                .and_then(Value::as_i64)
                .unwrap_or(0);
            let model = data
                .get("model")
                .and_then(Value::as_str)
                .unwrap_or("copilot");
            let eid = format!(
                "cp-{}",
                sha256_hex_prefix(
                    &format!("{sid}:{}:{inp}:{out}:{cr}", ts.timestamp_millis()),
                    24
                )
            );
            if self.seen_ids.insert(eid.clone()) {
                if let Some(ev) = make_3cat_ledger_event(
                    eid,
                    ts,
                    COPILOT_LOG_ACCOUNT_ID,
                    model,
                    inp,
                    out,
                    cr,
                    0,
                    None,
                ) {
                    events.push(ev);
                }
            }
        }
        let (phase, detail) = match ev_type.as_str() {
            "assistant.turn_start" | "tool.execution_start" => ("running", "运行中"),
            "permission.request" | "permission_request" => ("waiting_approval", "等待审批"),
            "session.task_complete" | "session.shutdown" => ("completed", "回合已完成"),
            _ => return,
        };
        self.states
            .insert(sid.to_string(), (phase.to_string(), detail.to_string(), ts));
    }
}
