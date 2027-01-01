#![forbid(unsafe_code)]

//! Read-only ZCode watcher over `cli/db/db.sqlite` via `SqliteRoPollCursor`.
//!
//! Strictly NEVER touches `v2/provider_config.json`, `.lock`, `v2/certs/`, `part`, `message`,
//! or `input_history` tables/files (`D-49`).

use std::collections::BTreeMap;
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
use crate::metered::readers::ZCODE_LOG_ACCOUNT_ID;
use crate::schema::metered_ledger::MeteredLedgerEvent;

#[derive(Debug, Default)]
pub struct ZCodeWatcherState {
    cursor: SqliteRoPollCursor,
    seen_model_ids: BoundedSeenSet,
    last_model_usage_rowid: i64,
    cached_sessions: Vec<AgentSession>,
}

impl ZCodeWatcherState {
    pub fn poll(
        &mut self,
        zcode_home: &Path,
        now: DateTime<Utc>,
    ) -> (Vec<AgentSession>, Vec<MeteredLedgerEvent>) {
        let db_path = zcode_home.join("cli").join("db").join("db.sqlite");
        match self.cursor.open_if_changed(&db_path) {
            SqlitePollOpen::Unchanged | SqlitePollOpen::Busy => {
                (filter_active_cached(&self.cached_sessions, now), Vec::new())
            }
            SqlitePollOpen::MissingOrUnsafe => {
                self.cached_sessions.clear();
                self.last_model_usage_rowid = 0;
                (Vec::new(), Vec::new())
            }
            SqlitePollOpen::Opened { conn, sig } => {
                let events = match Self::read_model_usage(
                    &conn,
                    &mut self.seen_model_ids,
                    &mut self.last_model_usage_rowid,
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

    fn read_model_usage(
        conn: &Connection,
        seen: &mut BoundedSeenSet,
        last_rowid: &mut i64,
        now: DateTime<Utc>,
    ) -> rusqlite::Result<Vec<MeteredLedgerEvent>> {
        let cols = try_table_columns(conn, "model_usage")?;
        if !cols.contains("id") {
            return Ok(Vec::new());
        }
        let max_rid = query_max_rowid(conn, "model_usage");
        if let Some(m) = max_rid {
            if m < *last_rowid {
                *last_rowid = 0;
            }
        }
        let expr = |name: &'static str| if cols.contains(name) { name } else { "NULL" };
        let use_rowid = max_rid.is_some();
        // Strict D-28 3-category columns plus reasoning sub-note; 4th category column omitted.
        let sql = if use_rowid {
            format!(
                "SELECT {}, {}, {}, {}, {}, {}, {}, {}, {}, rowid FROM model_usage WHERE rowid > ?1 ORDER BY rowid ASC LIMIT {WATCHER_SQL_EVENT_LIMIT}",
                expr("id"),
                expr("model_id"),
                expr("completed_at"),
                expr("started_at"),
                expr("input_tokens"),
                expr("output_tokens"),
                expr("cache_read_input_tokens"),
                expr("reasoning_tokens"),
                expr("logical_request_id"),
            )
        } else {
            format!(
                "SELECT {}, {}, {}, {}, {}, {}, {}, {}, {}, 0 FROM model_usage LIMIT {WATCHER_SQL_EVENT_LIMIT}",
                expr("id"),
                expr("model_id"),
                expr("completed_at"),
                expr("started_at"),
                expr("input_tokens"),
                expr("output_tokens"),
                expr("cache_read_input_tokens"),
                expr("reasoning_tokens"),
                expr("logical_request_id"),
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
                r.get::<_, SqlValue>(7)?,
                r.get::<_, SqlValue>(8)?,
                r.get::<_, i64>(9)?,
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
            if use_rowid && r.9 > *last_rowid {
                *last_rowid = r.9;
            }
            let id = sql_str(&r.0);
            if id.is_empty() || !seen.insert(id.clone()) {
                continue;
            }
            let model = {
                let m = sql_str(&r.1);
                if m.is_empty() {
                    "zcode".to_string()
                } else {
                    m
                }
            };
            let ts = sql_epoch_to_utc(sql_i64(&r.2))
                .or_else(|| sql_epoch_to_utc(sql_i64(&r.3)))
                .unwrap_or(now);
            let rid = sql_str(&r.8);
            if let Some(ev) = make_3cat_ledger_event(
                format!("zc-{id}"),
                ts,
                ZCODE_LOG_ACCOUNT_ID,
                &model,
                sql_i64(&r.4),
                sql_i64(&r.5),
                sql_i64(&r.6),
                sql_i64(&r.7),
                (!rid.is_empty()).then_some(rid.as_str()),
            ) {
                out.push(ev);
            }
        }
        Ok(out)
    }

    fn read_sessions(conn: &Connection, now: DateTime<Utc>) -> rusqlite::Result<Vec<AgentSession>> {
        let cutoff = bounded_cutoff_secs(now);
        let mut pid_by_sid: BTreeMap<String, u32> = BTreeMap::new();
        let pr_cols = try_table_columns(conn, "session_runtime_presence")?;
        if pr_cols.contains("session_id") && pr_cols.contains("process_id") {
            let mut stmt = conn.prepare(&format!(
                "SELECT session_id, process_id FROM session_runtime_presence LIMIT {WATCHER_SQL_SESSION_LIMIT}"
            ))?;
            let rows = stmt.query_map([], |r| {
                Ok((r.get::<_, SqlValue>(0)?, r.get::<_, SqlValue>(1)?))
            })?;
            for row in rows.flatten() {
                let sid = sql_str(&row.0);
                let pid = u32::try_from(sql_i64(&row.1)).ok().filter(|&p| p > 0);
                if !sid.is_empty() {
                    if let Some(p) = pid {
                        pid_by_sid.insert(sid, p);
                    }
                }
            }
        }

        let mut parent_by_child: BTreeMap<String, (String, String)> = BTreeMap::new();
        let lk_cols = try_table_columns(conn, "session_task_link")?;
        if lk_cols.contains("parent_session_id") && lk_cols.contains("child_session_id") {
            let role_expr = if lk_cols.contains("role") {
                "role"
            } else {
                "NULL"
            };
            let sql = format!(
                "SELECT parent_session_id, child_session_id, {role_expr} FROM session_task_link LIMIT {WATCHER_SQL_SESSION_LIMIT}"
            );
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt.query_map([], |r| {
                Ok((
                    r.get::<_, SqlValue>(0)?,
                    r.get::<_, SqlValue>(1)?,
                    r.get::<_, SqlValue>(2)?,
                ))
            })?;
            for row in rows.flatten() {
                let p = sql_str(&row.0);
                let c = sql_str(&row.1);
                let role = sql_str(&row.2);
                if !p.is_empty() && !c.is_empty() {
                    parent_by_child.insert(c, (p, role));
                }
            }
        }

        let mut waiting_tool_by_sid: BTreeMap<String, String> = BTreeMap::new();
        let tu_cols = try_table_columns(conn, "tool_usage")?;
        if tu_cols.contains("session_id") && tu_cols.contains("approval_status") {
            let tool_expr = if tu_cols.contains("tool_name") {
                "tool_name"
            } else {
                "NULL"
            };
            let st_expr = if tu_cols.contains("status") {
                "status"
            } else {
                "NULL"
            };
            let comp_expr = if tu_cols.contains("completed_at") {
                "completed_at"
            } else {
                "NULL"
            };
            let sql = format!(
                "SELECT session_id, approval_status, {tool_expr}, {st_expr}, {comp_expr} FROM tool_usage WHERE LOWER(approval_status) IN ('pending','waiting','awaiting','required','requested') LIMIT {WATCHER_SQL_SESSION_LIMIT}"
            );
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt.query_map([], |r| {
                Ok((
                    r.get::<_, SqlValue>(0)?,
                    r.get::<_, SqlValue>(1)?,
                    r.get::<_, SqlValue>(2)?,
                    r.get::<_, SqlValue>(3)?,
                    r.get::<_, SqlValue>(4)?,
                ))
            })?;
            for row in rows.flatten() {
                let sid = sql_str(&row.0);
                let appr = sql_str(&row.1).to_ascii_lowercase();
                let st = sql_str(&row.3).to_ascii_lowercase();
                let done = sql_i64(&row.4) > 0
                    || matches!(st.as_str(), "completed" | "failed" | "cancelled" | "denied");
                if !sid.is_empty()
                    && !done
                    && matches!(
                        appr.as_str(),
                        "pending" | "waiting" | "awaiting" | "required" | "requested"
                    )
                {
                    waiting_tool_by_sid.insert(sid, sql_str(&row.2));
                }
            }
        }

        let sess_cols = try_table_columns(conn, "session")?;
        if !sess_cols.contains("id") {
            return Ok(Vec::new());
        }
        let expr = |name: &'static str| {
            if sess_cols.contains(name) {
                name
            } else {
                "NULL"
            }
        };
        let where_clause = if sess_cols.contains("time_updated") {
            format!("WHERE time_updated IS NULL OR time_updated >= {cutoff} ORDER BY time_updated DESC LIMIT {WATCHER_SQL_SESSION_LIMIT}")
        } else {
            format!("LIMIT {WATCHER_SQL_SESSION_LIMIT}")
        };
        let sql = format!(
            "SELECT {}, {}, {}, {}, {} FROM session {where_clause}",
            expr("id"),
            expr("parent_id"),
            expr("directory"),
            expr("time_updated"),
            expr("last_outcome"),
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map([], |r| {
            Ok((
                r.get::<_, SqlValue>(0)?,
                r.get::<_, SqlValue>(1)?,
                r.get::<_, SqlValue>(2)?,
                r.get::<_, SqlValue>(3)?,
                r.get::<_, SqlValue>(4)?,
            ))
        })?;
        let mut out = Vec::new();
        for row in rows.flatten() {
            let sid = sql_str(&row.0);
            if sid.is_empty() {
                continue;
            }
            let upd = sql_epoch_to_utc(sql_i64(&row.3)).unwrap_or(now);
            let outcome = sql_str(&row.4).to_ascii_lowercase();
            let waiting_tool = waiting_tool_by_sid.get(&sid);
            let pid = pid_by_sid.get(&sid).copied();
            let (phase, detail) = if let Some(tool) = waiting_tool {
                (
                    "waiting_approval",
                    if tool.is_empty() {
                        "等待审批".to_string()
                    } else {
                        format!("等待审批 · {tool}")
                    },
                )
            } else if matches!(outcome.as_str(), "completed" | "succeeded" | "done") {
                if !is_fresh_within(now, upd, WATCHER_COMPLETED_TTL_SECS) {
                    continue;
                }
                ("completed", "回合已完成".to_string())
            } else if pid.is_some() && is_fresh_within(now, upd, WATCHER_ACTIVE_LOOKBACK_SECS) {
                ("running", "运行中".to_string())
            } else {
                continue;
            };
            let direct_parent = sql_str(&row.1);
            let (parent_id, role) = if let Some((p, r)) = parent_by_child.get(&sid) {
                (Some(p.as_str()), r.as_str())
            } else if !direct_parent.is_empty() {
                (Some(direct_parent.as_str()), "Worker")
            } else {
                (None, "")
            };
            let is_sub = parent_id.is_some();
            if let Ok(sess) = AgentSession::try_new(
                "zcode",
                "ZCode",
                phase,
                "session_log",
                format!("log:zcode:{sid}"),
                detail,
                None,
                upd,
                pid,
                is_sub,
                parent_id,
                is_sub.then_some(sid.as_str()),
                role,
                "",
                workspace_leaf(&sql_str(&row.2)),
                None,
                None,
            ) {
                out.push(sess);
            }
        }
        Ok(out)
    }
}
