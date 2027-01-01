#![forbid(unsafe_code)]

//! Read-only MiniMax Code watcher over `v2/sqlite/runtime-state.sqlite`.
//!
//! Anti-double-counting invariant:
//! - Tokens are read strictly ONLY from `local_runtime_token_usage` (never rollup tables).
//!
//! Privacy invariant:
//! - Strictly NEVER touches `local_runtime_message_rows`, `local_runtime_messages`,
//!   `local_runtime_message_search_*`, `auth/`, or `minimax-agent-config.json`.

use std::collections::{BTreeMap, HashSet};
use std::path::Path;

use chrono::{DateTime, Utc};
use rusqlite::types::Value as SqlValue;
use rusqlite::Connection;

use crate::agent::log_watchers::cursors::{
    is_fresh_within, make_3cat_ledger_event, sql_epoch_to_utc, workspace_leaf, SqlitePollOpen,
    SqliteRoPollCursor, WATCHER_ACTIVE_LOOKBACK_SECS, WATCHER_COMPLETED_TTL_SECS,
};
use crate::agent::log_watchers::watcher_common::{
    bounded_cutoff_secs, filter_active_cached, query_max_rowid, sql_i64, sql_str, BoundedSeenSet,
    WATCHER_SQL_EVENT_LIMIT, WATCHER_SQL_SESSION_LIMIT,
};
use crate::agent::models::AgentSession;
use crate::agent::orca_sqlite::try_table_columns;
use crate::metered::readers::MINIMAX_LOG_ACCOUNT_ID;
use crate::schema::metered_ledger::MeteredLedgerEvent;

#[derive(Debug, Default)]
pub struct MiniMaxWatcherState {
    cursor: SqliteRoPollCursor,
    seen_usage_ids: BoundedSeenSet,
    last_usage_rowid: i64,
    cached_sessions: Vec<AgentSession>,
}

impl MiniMaxWatcherState {
    pub fn poll(
        &mut self,
        minimax_home: &Path,
        now: DateTime<Utc>,
    ) -> (Vec<AgentSession>, Vec<MeteredLedgerEvent>) {
        let db_path = minimax_home
            .join("v2")
            .join("sqlite")
            .join("runtime-state.sqlite");
        match self.cursor.open_if_changed(&db_path) {
            SqlitePollOpen::Unchanged | SqlitePollOpen::Busy => {
                (filter_active_cached(&self.cached_sessions, now), Vec::new())
            }
            SqlitePollOpen::MissingOrUnsafe => {
                self.cached_sessions.clear();
                self.last_usage_rowid = 0;
                (Vec::new(), Vec::new())
            }
            SqlitePollOpen::Opened { conn, sig } => {
                let events = match Self::read_tokens_only(
                    &conn,
                    &mut self.seen_usage_ids,
                    &mut self.last_usage_rowid,
                    now,
                ) {
                    Ok(evs) => evs,
                    Err(_) => {
                        return (filter_active_cached(&self.cached_sessions, now), Vec::new())
                    }
                };
                let sessions = match Self::read_sessions(&conn, now) {
                    Ok(s) => s,
                    Err(_) => return (filter_active_cached(&self.cached_sessions, now), events),
                };
                self.cursor.commit_sig(&db_path, sig);
                self.cached_sessions = sessions.clone();
                (sessions, events)
            }
        }
    }

    /// Read token usage strictly from `local_runtime_token_usage` ONLY to avoid rollup double-counting.
    fn read_tokens_only(
        conn: &Connection,
        seen: &mut BoundedSeenSet,
        last_rowid: &mut i64,
        now: DateTime<Utc>,
    ) -> rusqlite::Result<Vec<MeteredLedgerEvent>> {
        let cols = try_table_columns(conn, "local_runtime_token_usage")?;
        if !cols.contains("id") {
            return Ok(Vec::new());
        }
        let max_rid = query_max_rowid(conn, "local_runtime_token_usage");
        if let Some(m) = max_rid {
            if m < *last_rowid {
                *last_rowid = 0;
            }
        }
        let expr = |name: &'static str| if cols.contains(name) { name } else { "NULL" };
        let use_rowid = max_rid.is_some();
        let sql = if use_rowid {
            format!(
                "SELECT {}, {}, {}, {}, {}, {}, {}, rowid FROM local_runtime_token_usage WHERE rowid > ?1 ORDER BY rowid ASC LIMIT {WATCHER_SQL_EVENT_LIMIT}",
                expr("id"),
                expr("model"),
                expr("ts"),
                expr("input_tokens"),
                expr("output_tokens"),
                expr("cache_read_tokens"),
                expr("reasoning_tokens"),
            )
        } else {
            format!(
                "SELECT {}, {}, {}, {}, {}, {}, {}, 0 FROM local_runtime_token_usage LIMIT {WATCHER_SQL_EVENT_LIMIT}",
                expr("id"),
                expr("model"),
                expr("ts"),
                expr("input_tokens"),
                expr("output_tokens"),
                expr("cache_read_tokens"),
                expr("reasoning_tokens"),
            )
        };
        let mut stmt = conn.prepare(&sql)?;
        let map_row = |r: &rusqlite::Row<'_>| {
            Ok((
                r.get::<_, SqlValue>(0)?,
                r.get::<_, SqlValue>(1)?,
                r.get::<_, SqlValue>(2)?,
                r.get::<_, SqlValue>(3)?,
                r.get::<_, SqlValue>(4)?,
                r.get::<_, SqlValue>(5)?,
                r.get::<_, SqlValue>(6)?,
                r.get::<_, i64>(7)?,
            ))
        };
        let mut out = Vec::new();
        let rows = if use_rowid {
            stmt.query_map([*last_rowid], map_row)?
        } else {
            stmt.query_map([], map_row)?
        };
        for row in rows {
            let r = row?;
            if use_rowid && r.7 > *last_rowid {
                *last_rowid = r.7;
            }
            let id = sql_str(&r.0);
            if id.is_empty() || !seen.insert(id.clone()) {
                continue;
            }
            let model = {
                let m = sql_str(&r.1);
                if m.is_empty() {
                    "minimax".to_string()
                } else {
                    m
                }
            };
            let ts = sql_epoch_to_utc(sql_i64(&r.2)).unwrap_or(now);
            if let Some(ev) = make_3cat_ledger_event(
                format!("mm-{id}"),
                ts,
                MINIMAX_LOG_ACCOUNT_ID,
                &model,
                sql_i64(&r.3),
                sql_i64(&r.4),
                sql_i64(&r.5),
                sql_i64(&r.6),
                None,
            ) {
                out.push(ev);
            }
        }
        Ok(out)
    }

    fn read_sessions(conn: &Connection, now: DateTime<Utc>) -> rusqlite::Result<Vec<AgentSession>> {
        let cutoff = bounded_cutoff_secs(now);
        let mut pid_by_agent: BTreeMap<String, (u32, bool)> = BTreeMap::new();
        let ag_cols = try_table_columns(conn, "agents")?;
        if ag_cols.contains("agent_name") && ag_cols.contains("pid") {
            let alive_expr = if ag_cols.contains("process_alive") {
                "process_alive"
            } else {
                "0"
            };
            let sql = format!("SELECT agent_name, pid, {alive_expr} FROM agents LIMIT {WATCHER_SQL_SESSION_LIMIT}");
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt.query_map([], |r| {
                Ok((
                    r.get::<_, SqlValue>(0)?,
                    r.get::<_, SqlValue>(1)?,
                    r.get::<_, SqlValue>(2)?,
                ))
            })?;
            for row in rows.flatten() {
                let name = sql_str(&row.0);
                let pid = u32::try_from(sql_i64(&row.1)).ok().filter(|&p| p > 0);
                let alive = sql_i64(&row.2) != 0;
                if !name.is_empty() {
                    if let Some(p) = pid {
                        pid_by_agent.insert(name, (p, alive));
                    }
                }
            }
        }

        let mut waiting_sessions: HashSet<String> = HashSet::new();
        let q_cols = try_table_columns(conn, "questionnaire_requests")?;
        if q_cols.contains("session_id") && q_cols.contains("status") {
            let expr = |name: &'static str| if q_cols.contains(name) { name } else { "NULL" };
            let sql = format!(
                "SELECT {}, {}, {}, {} FROM questionnaire_requests WHERE LOWER(status) IN ('pending','waiting','open','awaiting') LIMIT {WATCHER_SQL_SESSION_LIMIT}",
                expr("session_id"),
                expr("status"),
                expr("answered_at"),
                expr("dismissed_at"),
            );
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt.query_map([], |r| {
                Ok((
                    r.get::<_, SqlValue>(0)?,
                    r.get::<_, SqlValue>(1)?,
                    r.get::<_, SqlValue>(2)?,
                    r.get::<_, SqlValue>(3)?,
                ))
            })?;
            for row in rows.flatten() {
                let sid = sql_str(&row.0);
                let st = sql_str(&row.1).to_ascii_lowercase();
                let answered = sql_i64(&row.2) > 0
                    || matches!(&row.2, SqlValue::Text(s) if !s.trim().is_empty());
                let dismissed = sql_i64(&row.3) > 0
                    || matches!(&row.3, SqlValue::Text(s) if !s.trim().is_empty());
                if !sid.is_empty()
                    && !answered
                    && !dismissed
                    && matches!(st.as_str(), "pending" | "waiting" | "open" | "awaiting")
                {
                    waiting_sessions.insert(sid);
                }
            }
        }

        let mut outcome_by_sid: BTreeMap<String, String> = BTreeMap::new();
        let st_cols = try_table_columns(conn, "local_runtime_session_agent_state")?;
        if st_cols.contains("session_id") && st_cols.contains("terminal_outcome") {
            let mut stmt = conn.prepare(&format!(
                "SELECT session_id, terminal_outcome FROM local_runtime_session_agent_state LIMIT {WATCHER_SQL_SESSION_LIMIT}"
            ))?;
            let rows = stmt.query_map([], |r| {
                Ok((r.get::<_, SqlValue>(0)?, r.get::<_, SqlValue>(1)?))
            })?;
            for row in rows.flatten() {
                let sid = sql_str(&row.0);
                let outc = sql_str(&row.1).to_ascii_lowercase();
                if !sid.is_empty() && !outc.is_empty() {
                    outcome_by_sid.insert(sid, outc);
                }
            }
        }

        let sess_cols = try_table_columns(conn, "local_runtime_sessions")?;
        if !sess_cols.contains("session_id") {
            return Ok(Vec::new());
        }
        let expr = |name: &'static str| {
            if sess_cols.contains(name) {
                name
            } else {
                "NULL"
            }
        };
        let where_clause = if sess_cols.contains("updated_at_ms") {
            format!("WHERE updated_at_ms IS NULL OR updated_at_ms >= {cutoff} ORDER BY updated_at_ms DESC LIMIT {WATCHER_SQL_SESSION_LIMIT}")
        } else {
            format!("LIMIT {WATCHER_SQL_SESSION_LIMIT}")
        };
        let sql = format!(
            "SELECT {}, {}, {}, {}, {}, {}, {} FROM local_runtime_sessions {where_clause}",
            expr("session_id"),
            expr("updated_at_ms"),
            expr("agent_name"),
            expr("status"),
            expr("archived"),
            expr("parent_session_id"),
            expr("workspace_dir"),
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map([], |r| {
            Ok((
                r.get::<_, SqlValue>(0)?,
                r.get::<_, SqlValue>(1)?,
                r.get::<_, SqlValue>(2)?,
                r.get::<_, SqlValue>(3)?,
                r.get::<_, SqlValue>(4)?,
                r.get::<_, SqlValue>(5)?,
                r.get::<_, SqlValue>(6)?,
            ))
        })?;
        let mut out = Vec::new();
        for row in rows.flatten() {
            let sid = sql_str(&row.0);
            let archived = sql_i64(&row.4) != 0;
            if sid.is_empty() || archived {
                continue;
            }
            let upd = sql_epoch_to_utc(sql_i64(&row.1)).unwrap_or(now);
            let agent_name = sql_str(&row.2);
            let raw_status = sql_str(&row.3).to_ascii_lowercase();
            let status = if raw_status.is_empty() {
                outcome_by_sid.get(&sid).cloned().unwrap_or_default()
            } else {
                raw_status
            };
            let (pid, alive) = pid_by_agent
                .get(&agent_name)
                .map(|&(p, a)| (Some(p), a))
                .unwrap_or((None, false));
            let (phase, detail) = if waiting_sessions.contains(&sid) {
                ("waiting_approval", "等待回答问题")
            } else if matches!(status.as_str(), "completed" | "succeeded" | "done") {
                if !is_fresh_within(now, upd, WATCHER_COMPLETED_TTL_SECS) {
                    continue;
                }
                ("completed", "回合已完成")
            } else if (alive
                || matches!(
                    status.as_str(),
                    "running" | "active" | "working" | "in_progress"
                ))
                && is_fresh_within(now, upd, WATCHER_ACTIVE_LOOKBACK_SECS)
            {
                ("running", "运行中")
            } else {
                continue;
            };
            let parent_raw = sql_str(&row.5);
            let is_sub = !parent_raw.is_empty();
            if let Ok(sess) = AgentSession::try_new(
                "minimax_code",
                "MiniMax Code",
                phase,
                "session_log",
                format!("log:minimax_code:{sid}"),
                detail,
                None,
                upd,
                pid,
                is_sub,
                is_sub.then_some(parent_raw.as_str()),
                is_sub.then_some(sid.as_str()),
                if is_sub { "Worker" } else { "" },
                "",
                workspace_leaf(&sql_str(&row.6)),
                None,
                None,
            ) {
                out.push(sess);
            }
        }
        Ok(out)
    }
}
