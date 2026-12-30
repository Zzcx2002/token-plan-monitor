#![forbid(unsafe_code)]

//! Read-only cross-host remote dispatch loader for Orca `orchestration.db`.
//!
//! Reads structural columns ONLY from `remote_dispatches`, `remote_run_links`,
//! `remote_owned_questions`, and (macOS Direction B) optional `remote_dispatch_attachments`.
//! Strictly invariants:
//! - Zero SSH, zero network calls.
//! - NEVER reads free-text columns (`last_report`, `progress_note`, `last_failure`).
//! - NEVER synthesizes `running` from `remote_placements.state == 'reserved'`.
//! - Single-point `sanitize_remote_host` (`<= 64` chars, control chars stripped, fallback `"remote"`).

use std::collections::{HashMap, HashSet};

use rusqlite::types::Value as SqlValue;
use rusqlite::{params_from_iter, Connection};
use serde::{Deserialize, Serialize};

use crate::agent::catalog::sanitize_id;
use crate::agent::orca_orchestration::strip_orca_session_prefix;
use crate::agent::orca_sqlite::{
    normalize_orca_provider, timestamp_ms_from_sql, try_table_columns,
};

/// Staleness ceiling (seconds) for cross-host remote dispatches lacking a 30s heartbeat column.
pub const ORCA_REMOTE_STALE_SECS: i64 = 1800;

const REMOTE_TERMINAL_STATES: &[&str] = &[
    "completed",
    "succeeded",
    "failed",
    "stopped",
    "cancelled",
    "canceled",
    "abandoned",
    "done",
    "closed",
    "terminated",
];
const REMOTE_ATTACHMENT_ACTIVE: &[&str] = &["starting", "ready"];

/// Single-point sanitizer for remote server names (`<= 64` chars, no control chars, fallback `"remote"`).
pub fn sanitize_remote_host(raw: &str) -> String {
    let clean = sanitize_id(raw, 64);
    if clean.is_empty() {
        "remote".to_string()
    } else {
        clean
    }
}

fn sql_str(v: &SqlValue) -> String {
    match v {
        SqlValue::Text(s) => s.trim().to_string(),
        SqlValue::Integer(i) => i.to_string(),
        SqlValue::Real(f) => f.to_string(),
        SqlValue::Null | SqlValue::Blob(_) => String::new(),
    }
}

fn sql_bool(v: &SqlValue) -> bool {
    match v {
        SqlValue::Integer(i) => *i != 0,
        SqlValue::Text(s) => matches!(s.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes"),
        _ => false,
    }
}

fn is_terminal_token(raw: &str) -> bool {
    let low = raw.trim().to_ascii_lowercase();
    !low.is_empty() && REMOTE_TERMINAL_STATES.contains(&low.as_str())
}

fn col_exprs(cols: &HashSet<String>, names: &[&str]) -> String {
    names
        .iter()
        .map(|&n| if cols.contains(n) { n } else { "NULL" })
        .collect::<Vec<_>>()
        .join(", ")
}

fn read_row_vec(r: &rusqlite::Row<'_>, len: usize) -> rusqlite::Result<Vec<SqlValue>> {
    let mut v = Vec::with_capacity(len);
    for i in 0..len {
        v.push(r.get::<_, SqlValue>(i)?);
    }
    Ok(v)
}

/// Structural cross-host remote dispatch record (zero free-text report/note/failure columns).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrcaRemoteDispatchRecord {
    pub dispatch_id: String,
    pub conversation_id: String,
    pub run_id: String,
    pub environment_id: String,
    pub task_id: String,
    pub status: String,
    pub worker_state: String,
    pub agent: String,
    pub created_at_ms: i64,
    pub updated_at_ms: i64,
    pub progress_updated_at_ms: i64,
    pub stop_owed: bool,
    pub task_settled_here: bool,
    pub creator_orca_session_id: String,
    pub worktree_id: String,
    pub server_name: String,
    pub run_link_state: String,
    pub has_open_question: bool,
    pub is_attachment: bool,
}

impl OrcaRemoteDispatchRecord {
    pub fn last_activity_ms(&self) -> i64 {
        self.updated_at_ms
            .max(self.progress_updated_at_ms)
            .max(self.created_at_ms)
    }

    pub fn is_terminal(&self) -> bool {
        self.task_settled_here
            || self.stop_owed
            || is_terminal_token(&self.status)
            || is_terminal_token(&self.worker_state)
    }

    pub fn is_completed_succeeded(&self) -> bool {
        let st = self.status.trim().to_ascii_lowercase();
        let ws = self.worker_state.trim().to_ascii_lowercase();
        matches!(st.as_str(), "completed" | "succeeded" | "done")
            || matches!(ws.as_str(), "completed" | "succeeded" | "done")
    }

    /// Strict `D-24`/`D-27`/`D-35` active check:
    /// non-terminal + `task_settled_here == 0` + `stop_owed == 0` + open run link
    /// + staleness `<= ORCA_REMOTE_STALE_SECS (1800s)`.
    pub fn is_active_at(&self, now_ms: i64) -> bool {
        if self.is_terminal() {
            return false;
        }
        let link_ok = if self.is_attachment {
            let st = self.status.trim().to_ascii_lowercase();
            REMOTE_ATTACHMENT_ACTIVE.contains(&st.as_str())
        } else {
            self.run_link_state.trim().eq_ignore_ascii_case("open")
        };
        if !link_ok {
            return false;
        }
        let last = self.last_activity_ms();
        if last <= 0 {
            return false;
        }
        let age_ms = now_ms.saturating_sub(last);
        (-5_000..=ORCA_REMOTE_STALE_SECS * 1000).contains(&age_ms)
    }

    pub fn is_recently_completed(&self, now_ms: i64, completed_ttl_secs: f64) -> bool {
        if !self.is_completed_succeeded() {
            return false;
        }
        let last = self.last_activity_ms();
        if last <= 0 {
            return false;
        }
        let ttl_ms = (completed_ttl_secs * 1000.0) as i64;
        let age_ms = now_ms.saturating_sub(last);
        (-5_000..=ttl_ms).contains(&age_ms)
    }

    pub fn is_within_parent_grace(&self, now_ms: i64, grace_secs: f64) -> bool {
        self.is_active_at(now_ms) || self.is_recently_completed(now_ms, grace_secs)
    }
}

/// Collect unique non-empty creator session IDs across remote dispatches.
pub fn remote_creator_session_ids(list: &[OrcaRemoteDispatchRecord]) -> Vec<String> {
    let mut out = Vec::new();
    for r in list {
        if !r.creator_orca_session_id.is_empty()
            && !out.iter().any(|x| x == &r.creator_orca_session_id)
        {
            out.push(r.creator_orca_session_id.clone());
        }
    }
    out
}

/// Prune terminal remote dispatch records older than `cutoff_ms` in place.
pub fn prune_stale_remote_dispatches(list: &mut Vec<OrcaRemoteDispatchRecord>, cutoff_ms: i64) {
    list.retain(|r| {
        !r.is_terminal() || r.last_activity_ms() <= 0 || r.last_activity_ms() >= cutoff_ms
    });
}

/// Load structural remote dispatches + run links + open questions + optional Direction B attachments.
pub fn try_load_remote_dispatches_on_conn(
    conn: &Connection,
    cutoff_space: &str,
    cutoff_ms: i64,
    cutoff_sec: i64,
) -> rusqlite::Result<Vec<OrcaRemoteDispatchRecord>> {
    let mut out = Vec::new();
    let mut seen_ids = HashSet::new();

    let rd_cols = try_table_columns(conn, "remote_dispatches")?;
    if rd_cols.contains("dispatch_id") {
        let mut links: HashMap<(String, String), (String, String)> = HashMap::new();
        let rl_cols = try_table_columns(conn, "remote_run_links")?;
        if rl_cols.contains("run_id") && rl_cols.contains("environment_id") {
            let exprs = col_exprs(
                &rl_cols,
                &["run_id", "environment_id", "server_name", "state"],
            );
            let sql = format!("SELECT {exprs} FROM remote_run_links");
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt.query_map([], |r| read_row_vec(r, 4))?;
            for row in rows {
                let v = row?;
                links.insert(
                    (sql_str(&v[0]), sql_str(&v[1])),
                    (sql_str(&v[2]), sql_str(&v[3])),
                );
            }
        }

        let mut open_q_dids: HashSet<String> = HashSet::new();
        let rq_cols = try_table_columns(conn, "remote_owned_questions")?;
        if rq_cols.contains("dispatch_id") {
            let where_sql = if rq_cols.contains("ended") {
                " WHERE ended IS NULL OR ended = ''"
            } else {
                ""
            };
            let sql = format!("SELECT dispatch_id FROM remote_owned_questions{where_sql}");
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt.query_map([], |r| r.get::<_, SqlValue>(0))?;
            for row in rows {
                let did = sql_str(&row?);
                if !did.is_empty() {
                    open_q_dids.insert(did);
                }
            }
        }

        let names = [
            "dispatch_id",
            "conversation_id",
            "run_id",
            "environment_id",
            "task_id",
            "status",
            "worker_state",
            "agent",
            "created_at",
            "updated_at",
            "progress_updated_at",
            "stop_owed",
            "task_settled_here",
            "creator_orca_session_id",
            "worktree_id",
        ];
        let exprs = col_exprs(&rd_cols, &names);
        let (where_sql, params): (&str, Vec<SqlValue>) = if rd_cols.contains("updated_at") {
            (
                " WHERE updated_at IS NULL OR updated_at = '' \
                 OR (typeof(updated_at) = 'text' AND replace(updated_at, 'T', ' ') >= ?1) \
                 OR (typeof(updated_at) IN ('integer', 'real') AND \
                   ((updated_at > 1e12 AND updated_at >= ?2) OR (updated_at <= 1e12 AND updated_at >= ?3)))",
                vec![
                    SqlValue::Text(cutoff_space.to_string()),
                    SqlValue::Integer(cutoff_ms),
                    SqlValue::Integer(cutoff_sec),
                ],
            )
        } else {
            ("", Vec::new())
        };
        let sql = format!("SELECT {exprs} FROM remote_dispatches{where_sql}");
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(params.iter()), |r| {
            read_row_vec(r, names.len())
        })?;
        for row in rows {
            let v = row?;
            let did = sql_str(&v[0]);
            if did.is_empty() {
                continue;
            }
            let run_id = sql_str(&v[2]);
            let env_id = sql_str(&v[3]);
            let (server_name, run_link_state) = links
                .get(&(run_id.clone(), env_id.clone()))
                .cloned()
                .unwrap_or_default();
            let raw_agent = sql_str(&v[7]);
            let agent = if raw_agent.is_empty() {
                String::new()
            } else {
                normalize_orca_provider(&raw_agent)
            };
            let has_open_question = open_q_dids.contains(&did);
            seen_ids.insert(did.clone());
            out.push(OrcaRemoteDispatchRecord {
                dispatch_id: did,
                conversation_id: sql_str(&v[1]),
                run_id,
                environment_id: env_id,
                task_id: sql_str(&v[4]),
                status: sql_str(&v[5]),
                worker_state: sql_str(&v[6]),
                agent,
                created_at_ms: timestamp_ms_from_sql(&v[8]),
                updated_at_ms: timestamp_ms_from_sql(&v[9]),
                progress_updated_at_ms: timestamp_ms_from_sql(&v[10]),
                stop_owed: sql_bool(&v[11]),
                task_settled_here: sql_bool(&v[12]),
                creator_orca_session_id: strip_orca_session_prefix(&sql_str(&v[13])),
                worktree_id: sql_str(&v[14]),
                server_name,
                run_link_state,
                has_open_question,
                is_attachment: false,
            });
        }
    }

    // macOS Direction B receiver-side optional `remote_dispatch_attachments` (empty if absent).
    let att_cols = try_table_columns(conn, "remote_dispatch_attachments")?;
    if att_cols.contains("dispatch_id") && att_cols.contains("state") {
        let names = [
            "dispatch_id",
            "conversation_id",
            "state",
            "agent",
            "created_at",
            "updated_at",
            "worktree_id",
        ];
        let exprs = col_exprs(&att_cols, &names);
        let sql = format!("SELECT {exprs} FROM remote_dispatch_attachments");
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map([], |r| read_row_vec(r, names.len()))?;
        for row in rows {
            let v = row?;
            let did = sql_str(&v[0]);
            if did.is_empty() || seen_ids.contains(&did) {
                continue;
            }
            let raw_agent = sql_str(&v[3]);
            out.push(OrcaRemoteDispatchRecord {
                dispatch_id: did,
                conversation_id: sql_str(&v[1]),
                status: sql_str(&v[2]),
                agent: if raw_agent.is_empty() {
                    String::new()
                } else {
                    normalize_orca_provider(&raw_agent)
                },
                created_at_ms: timestamp_ms_from_sql(&v[4]),
                updated_at_ms: timestamp_ms_from_sql(&v[5]),
                worktree_id: sql_str(&v[6]),
                is_attachment: true,
                ..OrcaRemoteDispatchRecord::default()
            });
        }
    }

    Ok(out)
}
