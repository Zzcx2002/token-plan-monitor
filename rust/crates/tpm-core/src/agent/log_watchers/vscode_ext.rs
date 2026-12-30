#![forbid(unsafe_code)]

//! Shared process-free VS Code extension task watcher for Cline & Roo Code.
//!
//! Strictly reads ONLY `tasks/<taskId>/ui_messages.json` with a `>= 10s` mtime poll throttle
//! and zero OS process matching. NEVER reads `api_conversation_history.json` or `state.vscdb`.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use serde_json::Value;

use crate::agent::log_watchers::cursors::{
    file_sig_if_safe, is_fresh_within, make_3cat_ledger_event, read_file_text_bounded,
    sql_epoch_to_utc, MAX_TAIL_READ_BYTES, WATCHER_ACTIVE_LOOKBACK_SECS,
    WATCHER_COMPLETED_TTL_SECS,
};
use crate::agent::models::AgentSession;
use crate::atomic_io::is_unsafe_path;
use crate::metered::readers::{sha256_hex_prefix, CLINE_LOG_ACCOUNT_ID, ROO_LOG_ACCOUNT_ID};
use crate::schema::metered_ledger::MeteredLedgerEvent;

pub const CLINE_ROO_POLL_INTERVAL_SECS: i64 = 10;

fn parse_ts_value(v: Option<&Value>, fallback: DateTime<Utc>) -> DateTime<Utc> {
    match v {
        Some(Value::Number(n)) => n.as_i64().and_then(sql_epoch_to_utc).unwrap_or(fallback),
        Some(Value::String(s)) => DateTime::parse_from_rfc3339(&s.trim().replace('Z', "+00:00"))
            .map(|dt| dt.with_timezone(&Utc))
            .ok()
            .or_else(|| s.trim().parse::<i64>().ok().and_then(sql_epoch_to_utc))
            .unwrap_or(fallback),
        _ => fallback,
    }
}

/// Shared process-free VS Code extension watcher for Cline & Roo Code (`>= 10s` mtime poll).
#[derive(Debug)]
pub struct VscodeExtTaskWatcher {
    agent_id: &'static str,
    label: &'static str,
    account_id: &'static str,
    id_prefix: &'static str,
    last_poll: Option<DateTime<Utc>>,
    file_sigs: BTreeMap<PathBuf, (i64, u64)>,
    seen_ids: HashSet<String>,
    sessions_by_file: BTreeMap<PathBuf, AgentSession>,
}

impl VscodeExtTaskWatcher {
    pub fn cline() -> Self {
        Self::new("cline", "Cline", CLINE_LOG_ACCOUNT_ID, "cl-")
    }

    pub fn roo_code() -> Self {
        Self::new("roo_code", "Roo Code", ROO_LOG_ACCOUNT_ID, "rc-")
    }

    fn new(
        agent_id: &'static str,
        label: &'static str,
        account_id: &'static str,
        id_prefix: &'static str,
    ) -> Self {
        Self {
            agent_id,
            label,
            account_id,
            id_prefix,
            last_poll: None,
            file_sigs: BTreeMap::new(),
            seen_ids: HashSet::new(),
            sessions_by_file: BTreeMap::new(),
        }
    }

    fn active_cached(&self, now: DateTime<Utc>) -> Vec<AgentSession> {
        self.sessions_by_file
            .values()
            .filter(|s| {
                let ttl = if s.phase == "completed" {
                    WATCHER_COMPLETED_TTL_SECS
                } else {
                    WATCHER_ACTIVE_LOOKBACK_SECS
                };
                s.phase == "waiting_approval" || is_fresh_within(now, s.updated_at, ttl)
            })
            .cloned()
            .collect()
    }

    pub fn poll(
        &mut self,
        ext_storage_dir: &Path,
        now: DateTime<Utc>,
    ) -> (Vec<AgentSession>, Vec<MeteredLedgerEvent>) {
        if let Some(prev) = self.last_poll {
            if (now - prev).num_seconds() < CLINE_ROO_POLL_INTERVAL_SECS {
                return (self.active_cached(now), Vec::new());
            }
        }
        self.last_poll = Some(now);
        let tasks_dir = ext_storage_dir.join("tasks");
        if is_unsafe_path(ext_storage_dir) || is_unsafe_path(&tasks_dir) || !tasks_dir.is_dir() {
            self.sessions_by_file.clear();
            return (Vec::new(), Vec::new());
        }
        let Ok(dirs) = fs::read_dir(&tasks_dir) else {
            return (self.active_cached(now), Vec::new());
        };
        let mut live_paths = HashSet::new();
        let mut events = Vec::new();
        for entry in dirs.flatten() {
            let task_id = entry.file_name().to_string_lossy().to_string();
            // Strictly read ONLY `ui_messages.json` (never `api_conversation_history.json`).
            let ui_path = entry.path().join("ui_messages.json");
            let Some(sig) = file_sig_if_safe(&ui_path) else {
                continue;
            };
            live_paths.insert(ui_path.clone());
            if self.file_sigs.get(&ui_path) == Some(&sig) {
                continue;
            }
            let Some(raw) = read_file_text_bounded(&ui_path, MAX_TAIL_READ_BYTES) else {
                continue;
            };
            self.file_sigs.insert(ui_path.clone(), sig);
            let Ok(Value::Array(items)) = serde_json::from_str::<Value>(&raw) else {
                self.sessions_by_file.remove(&ui_path);
                continue;
            };
            let mut parsed = Vec::new();
            self.parse_task_messages(&task_id, &items, now, &mut parsed, &mut events);
            if let Some(sess) = parsed.into_iter().next() {
                self.sessions_by_file.insert(ui_path, sess);
            } else {
                self.sessions_by_file.remove(&ui_path);
            }
        }
        self.sessions_by_file.retain(|p, _| live_paths.contains(p));
        self.file_sigs.retain(|p, _| live_paths.contains(p));
        (self.active_cached(now), events)
    }

    fn parse_task_messages(
        &mut self,
        task_id: &str,
        items: &[Value],
        now: DateTime<Utc>,
        sessions: &mut Vec<AgentSession>,
        events: &mut Vec<MeteredLedgerEvent>,
    ) {
        for item in items {
            if item.get("say").and_then(Value::as_str) != Some("api_req_started") {
                continue;
            }
            let ts = parse_ts_value(item.get("ts"), now);
            let Some(text) = item.get("text").and_then(Value::as_str) else {
                continue;
            };
            let Ok(meta) = serde_json::from_str::<Value>(text) else {
                continue;
            };
            let inp = meta.get("tokensIn").and_then(Value::as_i64).unwrap_or(0);
            let out = meta.get("tokensOut").and_then(Value::as_i64).unwrap_or(0);
            let cr = meta.get("cacheReads").and_then(Value::as_i64).unwrap_or(0);
            let seed = format!("{task_id}:{}:{inp}:{out}:{cr}", ts.timestamp_millis());
            let eid = format!("{}{}", self.id_prefix, sha256_hex_prefix(&seed, 24));
            if self.seen_ids.insert(eid.clone()) {
                if let Some(ev) = make_3cat_ledger_event(
                    eid,
                    ts,
                    self.account_id,
                    self.agent_id,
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
        let Some(last) = items.last() else {
            return;
        };
        let upd = parse_ts_value(last.get("ts"), now);
        let msg_type = last.get("type").and_then(Value::as_str).unwrap_or("");
        let ask_kind = last.get("ask").and_then(Value::as_str).unwrap_or("");
        let say_kind = last.get("say").and_then(Value::as_str).unwrap_or("");
        let (phase, detail) = if msg_type == "ask"
            && matches!(ask_kind, "tool" | "command" | "followup" | "use_mcp_server")
        {
            ("waiting_approval", "等待审批")
        } else if say_kind == "completion_result" {
            if !is_fresh_within(now, upd, WATCHER_COMPLETED_TTL_SECS) {
                return;
            }
            ("completed", "回合已完成")
        } else if say_kind == "api_req_started"
            && is_fresh_within(now, upd, WATCHER_ACTIVE_LOOKBACK_SECS)
        {
            ("running", "运行中")
        } else {
            return;
        };
        if let Ok(sess) = AgentSession::try_new(
            self.agent_id,
            self.label,
            phase,
            "session_log",
            format!("log:{}:{task_id}", self.agent_id),
            detail,
            None,
            upd,
            None,
            false,
            None,
            None,
            "",
            "",
            "",
            None,
            None,
        ) {
            sessions.push(sess);
        }
    }
}
