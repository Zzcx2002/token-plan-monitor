#![forbid(unsafe_code)]

//! Read-only reader for Orca `orchestration.db` subagent dispatch hierarchy.
//! Exact parity with `src/token_plan_monitor/core/orca_orchestration.py`.
//!
//! Strict invariants:
//! - Uses `open_sqlite_readonly` (`?mode=ro` + `PRAGMA query_only=ON`).
//! - **Never** reads free-text or credential columns (`body`, `progress_note`, `spec`,
//!   `prompt`, `message`, `record`, `result`, `subject`, `objective`, `content`).

use std::collections::{BTreeMap, HashMap};
use std::path::{Path, PathBuf};

use chrono::{DateTime, Duration, Utc};
use rusqlite::types::Value as SqlValue;
use rusqlite::{params_from_iter, Connection};
use serde::{Deserialize, Serialize};

use crate::agent::orca_sqlite::{
    normalize_orca_provider, open_sqlite_readonly, sanitize_label, sqlite_cache_key,
    timestamp_ms_from_sql, try_table_columns, SqliteCacheKey,
};

fn in_csv(csv: &str, val: &str) -> bool {
    csv.split(',').any(|x| x == val)
}

const ACTIVE_DISPATCH: &str = "active,running,dispatched,pending,in_progress,starting,waiting,open";
const ACTIVE_WORKER: &str = "running,active,starting,dispatched,waiting,working,in_progress,live";
const TERMINAL_STATES: &str =
    "completed,succeeded,failed,stopped,cancelled,canceled,abandoned,done,closed,terminated";
const TERMINAL_PRESENCE_EXTRA: &str = "gone,offline,dead,disconnected,exited";
/// Recent completed-dispatch retention window (seconds).
pub const RECENT_WINDOW_SECONDS: i64 = 300;
/// Orphan dispatch staleness ceiling (seconds) before stopping parent keepalive.
pub const ORCA_DISPATCH_STALE_SECS: i64 = 3600;

/// Trim optional `orca_session_id:` prefix from an Orca session identifier.
pub fn strip_orca_session_prefix(raw: &str) -> String {
    let clean = raw.trim();
    clean
        .strip_prefix("orca_session_id:")
        .map(str::trim)
        .unwrap_or(clean)
        .to_string()
}

/// Structural parent-child dispatch record from `orchestration.db` (zero text bodies).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrcaDispatchRecord {
    pub dispatch_id: String,
    pub run_id: String,
    pub task_id: String,
    pub assignee_orca_session_id: String,
    pub creator_orca_session_id: String,
    pub creator_dispatch_id: String,
    pub status: String,
    pub depth: i64,
    pub dispatched_at_ms: i64,
    pub completed_at_ms: i64,
    pub last_heartbeat_at_ms: i64,
    pub worker_state: String,
    pub worker_stage: String,
    pub worktree_id: String,
    pub worker_agent: String,
    pub worker_name: String,
    pub worker_mode: String,
    pub presence: String,
}

impl OrcaDispatchRecord {
    pub fn is_active(&self) -> bool {
        let st = self.status.to_lowercase();
        let ws = self.worker_state.to_lowercase();
        let pr = self.presence.to_lowercase();
        if self.completed_at_ms > 0
            || in_csv(TERMINAL_STATES, &st)
            || in_csv(TERMINAL_STATES, &ws)
            || in_csv(TERMINAL_STATES, &pr)
            || in_csv(TERMINAL_PRESENCE_EXTRA, &pr)
        {
            return false;
        }
        in_csv(ACTIVE_DISPATCH, &st)
            || in_csv(ACTIVE_WORKER, &ws)
            || (st.is_empty() && ws.is_empty() && pr.is_empty())
    }

    pub fn is_active_at(&self, now_ms: i64) -> bool {
        if !self.is_active() {
            return false;
        }
        let last_ms = self.last_heartbeat_at_ms.max(self.dispatched_at_ms);
        last_ms > 0 && now_ms.saturating_sub(last_ms) <= ORCA_DISPATCH_STALE_SECS * 1000
    }

    pub fn role_label(&self) -> &str {
        if !self.worker_name.is_empty() {
            &self.worker_name
        } else if !self.worker_mode.is_empty() {
            &self.worker_mode
        } else if !self.worker_stage.is_empty() {
            &self.worker_stage
        } else {
            "Worker"
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrcaDelegationLink {
    pub source: String,
    pub target: String,
    pub last_at_ms: i64,
    pub message_id: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrcaBotRequestMeta {
    pub message_id: String,
    pub root_key: String,
    pub from_bot_id: String,
    pub to_bot_id: String,
    pub purpose: String,
    pub depth: i64,
    pub created_at_ms: i64,
    pub taken_by: String,
    pub awaiting: String,
}

/// Immutable indexed view of `orchestration.db` dispatch hierarchy.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrcaOrchestrationSnapshot {
    pub dispatches: Vec<OrcaDispatchRecord>,
    pub delegations: Vec<OrcaDelegationLink>,
    pub bot_requests: Vec<OrcaBotRequestMeta>,
    pub by_assignee_session: BTreeMap<String, OrcaDispatchRecord>,
    pub children_by_creator_session: BTreeMap<String, Vec<OrcaDispatchRecord>>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub remote_dispatches: Vec<crate::agent::orca_remote::OrcaRemoteDispatchRecord>,
}

impl OrcaOrchestrationSnapshot {
    pub fn from_records(
        mut dispatches: Vec<OrcaDispatchRecord>,
        delegations: Vec<OrcaDelegationLink>,
        bot_requests: Vec<OrcaBotRequestMeta>,
    ) -> Self {
        crate::small_sort::sort_by_key(&mut dispatches, |r| {
            (
                r.is_active(),
                r.last_heartbeat_at_ms
                    .max(r.dispatched_at_ms)
                    .max(r.completed_at_ms),
            )
        });
        let mut by_assignee = BTreeMap::new();
        let mut children_map: BTreeMap<String, Vec<OrcaDispatchRecord>> = BTreeMap::new();
        for rec in &dispatches {
            by_assignee.insert(rec.assignee_orca_session_id.clone(), rec.clone());
            if !rec.creator_orca_session_id.is_empty() {
                children_map
                    .entry(rec.creator_orca_session_id.clone())
                    .or_default()
                    .push(rec.clone());
            }
        }
        Self {
            dispatches,
            delegations,
            bot_requests,
            by_assignee_session: by_assignee,
            children_by_creator_session: children_map,
            remote_dispatches: Vec::new(),
        }
    }

    pub fn with_remote_dispatches(
        mut self,
        remote_dispatches: Vec<crate::agent::orca_remote::OrcaRemoteDispatchRecord>,
    ) -> Self {
        self.remote_dispatches = remote_dispatches;
        self
    }

    pub fn remote_creator_session_ids(&self) -> Vec<String> {
        crate::agent::orca_remote::remote_creator_session_ids(&self.remote_dispatches)
    }

    pub fn parent_for_session(&self, orca_session_id: &str) -> Option<&OrcaDispatchRecord> {
        let key = strip_orca_session_prefix(orca_session_id);
        if key.is_empty() {
            return None;
        }
        self.by_assignee_session.get(&key)
    }

    pub fn children_for_creator(&self, creator_orca_session_id: &str) -> &[OrcaDispatchRecord] {
        let key = strip_orca_session_prefix(creator_orca_session_id);
        self.children_by_creator_session
            .get(&key)
            .map(Vec::as_slice)
            .unwrap_or(&[])
    }

    pub fn has_active_or_grace_children(
        &self,
        creator_orca_session_id: &str,
        now_utc: DateTime<Utc>,
        grace_seconds: f64,
    ) -> bool {
        let key = strip_orca_session_prefix(creator_orca_session_id);
        let now_ms = now_utc.timestamp_millis();
        let grace_ms = (grace_seconds * 1000.0) as i64;
        let local_hit = self.children_for_creator(&key).iter().any(|r| {
            r.is_active_at(now_ms)
                || (r.completed_at_ms > 0
                    && now_ms >= r.completed_at_ms
                    && (now_ms - r.completed_at_ms) <= grace_ms)
        });
        local_hit
            || self.remote_dispatches.iter().any(|r| {
                r.creator_orca_session_id == key && r.is_within_parent_grace(now_ms, grace_seconds)
            })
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

fn sql_i64(v: &SqlValue) -> i64 {
    match v {
        SqlValue::Integer(i) => *i,
        SqlValue::Real(f) => *f as i64,
        _ => 0,
    }
}

fn col_exprs(cols: &std::collections::HashSet<String>, names: &[&str]) -> String {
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

type WorkerDispatchFields = (String, String, String, String, String, String);

fn select_worker_dispatches(
    conn: &Connection,
    dispatch_ids: &[String],
) -> rusqlite::Result<HashMap<String, WorkerDispatchFields>> {
    let mut out = HashMap::new();
    if dispatch_ids.is_empty() {
        return Ok(out);
    }
    let cols = try_table_columns(conn, "worker_dispatches")?;
    if !cols.contains("dispatch_id") {
        return Ok(out);
    }
    let mut exprs: Vec<&str> = ["dispatch_id", "state", "stage", "worktree_id"]
        .iter()
        .map(|&c| if cols.contains(c) { c } else { "NULL" })
        .collect();
    if cols.contains("start_options") {
        exprs.push(
            "CASE WHEN json_valid(start_options) THEN json_extract(start_options, '$.agent') END",
        );
        exprs.push(
            "CASE WHEN json_valid(start_options) THEN json_extract(start_options, '$.name') END",
        );
        exprs.push(
            "CASE WHEN json_valid(start_options) THEN json_extract(start_options, '$.mode') END",
        );
    } else {
        exprs.extend(["NULL", "NULL", "NULL"]);
    }
    let ph = vec!["?"; dispatch_ids.len()].join(",");
    let sql = format!(
        "SELECT {} FROM worker_dispatches WHERE dispatch_id IN ({ph})",
        exprs.join(", ")
    );
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(params_from_iter(dispatch_ids.iter()), |r| {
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
    for row in rows {
        let r = row?;
        let did = sql_str(&r.0);
        if did.is_empty() {
            continue;
        }
        let agent = match &r.4 {
            SqlValue::Text(s) => normalize_orca_provider(s),
            _ => String::new(),
        };
        out.insert(
            did,
            (
                sql_str(&r.1),
                sql_str(&r.2),
                sql_str(&r.3),
                agent,
                sanitize_label(&sql_str(&r.5), 28),
                sanitize_label(&sql_str(&r.6), 20),
            ),
        );
    }
    Ok(out)
}

/// Fallible single-connection loader for Orca `orchestration.db` (propagates `SQLITE_BUSY`).
pub fn try_load_orchestration_on_conn(
    conn: &Connection,
    now_utc: DateTime<Utc>,
) -> rusqlite::Result<OrcaOrchestrationSnapshot> {
    let cutoff_dt = now_utc - Duration::seconds(RECENT_WINDOW_SECONDS);
    let cutoff_ms = cutoff_dt.timestamp_millis();
    let cutoff_sec = cutoff_dt.timestamp();
    let cutoff_space = cutoff_dt.format("%Y-%m-%d %H:%M:%S").to_string();

    let dc_tbl_cols = try_table_columns(conn, "dispatch_contexts")?;
    let mut dispatches = Vec::new();
    let mut matched_dids = Vec::new();
    let mut raw_dc: Vec<Vec<SqlValue>> = Vec::new();
    if dc_tbl_cols.contains("id") && dc_tbl_cols.contains("assignee_orca_session_id") {
        let names = [
            "id",
            "run_id",
            "task_id",
            "assignee_orca_session_id",
            "creator_orca_session_id",
            "creator_dispatch_id",
            "status",
            "depth",
            "dispatched_at",
            "completed_at",
            "last_heartbeat_at",
        ];
        let exprs = col_exprs(&dc_tbl_cols, &names);
        let (where_sql, params): (&str, Vec<SqlValue>) = if dc_tbl_cols.contains("completed_at") {
            (
                " WHERE assignee_orca_session_id IS NOT NULL AND (\
                  completed_at IS NULL OR completed_at = '' \
                  OR (typeof(completed_at) = 'text' AND replace(completed_at, 'T', ' ') >= ?1) \
                  OR (typeof(completed_at) IN ('integer', 'real') AND \
                    ((completed_at > 1e12 AND completed_at >= ?2) OR (completed_at <= 1e12 AND completed_at >= ?3))))",
                vec![
                    SqlValue::Text(cutoff_space.clone()),
                    SqlValue::Integer(cutoff_ms),
                    SqlValue::Integer(cutoff_sec),
                ],
            )
        } else {
            ("", Vec::new())
        };
        let sql = format!("SELECT {exprs} FROM dispatch_contexts{where_sql}");
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(params.iter()), |r| {
            read_row_vec(r, names.len())
        })?;
        for row in rows {
            let row = row?;
            let did = sql_str(&row[0]);
            let assignee = strip_orca_session_prefix(&sql_str(&row[3]));
            if !did.is_empty() && !assignee.is_empty() {
                matched_dids.push(did);
                raw_dc.push(row);
            }
        }
    }

    let wd_by_id = select_worker_dispatches(conn, &matched_dids)?;
    let mut presence_by_id: HashMap<String, String> = HashMap::new();
    let pr_cols = try_table_columns(conn, "worker_presence")?;
    if !matched_dids.is_empty() && pr_cols.contains("dispatch_id") && pr_cols.contains("presence") {
        let ph = vec!["?"; matched_dids.len()].join(",");
        let sql = format!(
            "SELECT dispatch_id, presence FROM worker_presence WHERE dispatch_id IN ({ph})"
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(matched_dids.iter()), |r| {
            Ok((r.get::<_, SqlValue>(0)?, r.get::<_, SqlValue>(1)?))
        })?;
        for row in rows {
            let (d, p) = row?;
            let did = sql_str(&d);
            if !did.is_empty() {
                presence_by_id.insert(did, sql_str(&p));
            }
        }
    }

    for r in raw_dc {
        let did = sql_str(&r[0]);
        let assignee = strip_orca_session_prefix(&sql_str(&r[3]));
        let (ws, stage, wt, agent, name, mode) = wd_by_id.get(&did).cloned().unwrap_or_default();
        let presence = presence_by_id.get(&did).cloned().unwrap_or_default();
        dispatches.push(OrcaDispatchRecord {
            dispatch_id: did,
            run_id: sql_str(&r[1]),
            task_id: sql_str(&r[2]),
            assignee_orca_session_id: assignee,
            creator_orca_session_id: strip_orca_session_prefix(&sql_str(&r[4])),
            creator_dispatch_id: sql_str(&r[5]),
            status: sql_str(&r[6]),
            depth: sql_i64(&r[7]),
            dispatched_at_ms: timestamp_ms_from_sql(&r[8]),
            completed_at_ms: timestamp_ms_from_sql(&r[9]),
            last_heartbeat_at_ms: timestamp_ms_from_sql(&r[10]),
            worker_state: ws,
            worker_stage: stage,
            worktree_id: wt,
            worker_agent: agent,
            worker_name: name,
            worker_mode: mode,
            presence,
        });
    }

    let mut delegations = Vec::new();
    let del_cols = try_table_columns(conn, "worker_dock_delegations")?;
    if del_cols.contains("source") && del_cols.contains("target") {
        let exprs = col_exprs(&del_cols, &["source", "target", "last_at", "message_id"]);
        let sql = format!("SELECT {exprs} FROM worker_dock_delegations");
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map([], |r| {
            Ok((
                r.get::<_, SqlValue>(0)?,
                r.get::<_, SqlValue>(1)?,
                r.get::<_, SqlValue>(2)?,
                r.get::<_, SqlValue>(3)?,
            ))
        })?;
        for row in rows {
            let r = row?;
            let src = strip_orca_session_prefix(&sql_str(&r.0));
            let tgt = strip_orca_session_prefix(&sql_str(&r.1));
            if !src.is_empty() && !tgt.is_empty() {
                delegations.push(OrcaDelegationLink {
                    source: src,
                    target: tgt,
                    last_at_ms: timestamp_ms_from_sql(&r.2),
                    message_id: sql_str(&r.3),
                });
            }
        }
    }

    let mut bot_requests = Vec::new();
    let br_cols = try_table_columns(conn, "bot_requests")?;
    if br_cols.contains("message_id") {
        let names = [
            "message_id",
            "root_key",
            "from_bot_id",
            "to_bot_id",
            "purpose",
            "depth",
            "created_at",
            "taken_by",
            "awaiting",
        ];
        let exprs = col_exprs(&br_cols, &names);
        let (where_sql, params): (&str, Vec<SqlValue>) = if br_cols.contains("awaiting")
            && br_cols.contains("created_at")
        {
            (
                    " WHERE (awaiting IS NOT NULL AND awaiting NOT IN (0, '', '0', 'false')) \
                     OR (typeof(created_at) = 'text' AND replace(created_at, 'T', ' ') >= ?1) \
                     OR (typeof(created_at) IN ('integer', 'real') AND \
                       ((created_at > 1e12 AND created_at >= ?2) OR (created_at <= 1e12 AND created_at >= ?3)))",
                    vec![
                        SqlValue::Text(cutoff_space.clone()),
                        SqlValue::Integer(cutoff_ms),
                        SqlValue::Integer(cutoff_sec),
                    ],
                )
        } else {
            ("", Vec::new())
        };
        let sql = format!("SELECT {exprs} FROM bot_requests{where_sql}");
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(params.iter()), |r| {
            read_row_vec(r, names.len())
        })?;
        for row in rows {
            let r = row?;
            let mid = sql_str(&r[0]);
            if !mid.is_empty() {
                bot_requests.push(OrcaBotRequestMeta {
                    message_id: mid,
                    root_key: sql_str(&r[1]),
                    from_bot_id: sql_str(&r[2]),
                    to_bot_id: sql_str(&r[3]),
                    purpose: sanitize_label(&sql_str(&r[4]), 28),
                    depth: sql_i64(&r[5]),
                    created_at_ms: timestamp_ms_from_sql(&r[6]),
                    taken_by: sql_str(&r[7]),
                    awaiting: sql_str(&r[8]),
                });
            }
        }
    }

    let remote_dispatches = crate::agent::orca_remote::try_load_remote_dispatches_on_conn(
        conn,
        &cutoff_space,
        cutoff_ms,
        cutoff_sec,
    )?;
    Ok(
        OrcaOrchestrationSnapshot::from_records(dispatches, delegations, bot_requests)
            .with_remote_dispatches(remote_dispatches),
    )
}

/// Strictly read-only loader for Orca `orchestration.db` (`None` on open/query failure).
pub fn try_load_orchestration_db(
    db_path: &Path,
    now_utc: DateTime<Utc>,
) -> Option<OrcaOrchestrationSnapshot> {
    let conn = open_sqlite_readonly(db_path, 250)?;
    try_load_orchestration_on_conn(&conn, now_utc).ok()
}

/// Strictly read-only loader for Orca `orchestration.db`.
pub fn load_orchestration_db(db_path: &Path, now_utc: DateTime<Utc>) -> OrcaOrchestrationSnapshot {
    try_load_orchestration_db(db_path, now_utc).unwrap_or_default()
}

/// Dual-file (db + wal) signature-cached reader for Orca `orchestration.db`.
#[derive(Debug, Default)]
pub struct OrcaOrchestrationCache {
    user_data_dir: Option<PathBuf>,
    cached_key: Option<SqliteCacheKey>,
    cached_snapshot: OrcaOrchestrationSnapshot,
}

impl OrcaOrchestrationCache {
    pub fn new(user_data_dir: Option<PathBuf>) -> Self {
        Self {
            user_data_dir,
            cached_key: None,
            cached_snapshot: OrcaOrchestrationSnapshot::default(),
        }
    }
    pub fn clear(&mut self) {
        self.cached_key = None;
        self.cached_snapshot = OrcaOrchestrationSnapshot::default();
    }

    pub fn snapshot(&mut self, now_utc: DateTime<Utc>) -> OrcaOrchestrationSnapshot {
        let Some(ref base) = self.user_data_dir else {
            self.clear();
            return OrcaOrchestrationSnapshot::default();
        };
        let db_path = base.join("orchestration.db");
        let key = sqlite_cache_key(&db_path);
        if key.1 == 0 && key.2 == 0 {
            self.clear();
            return OrcaOrchestrationSnapshot::default();
        }
        if self.cached_key.as_ref() == Some(&key) {
            return self.cached_snapshot.clone();
        }
        if let Some(loaded) = try_load_orchestration_db(&db_path, now_utc) {
            self.cached_key = Some(key);
            self.cached_snapshot = loaded.clone();
            loaded
        } else {
            self.cached_snapshot.clone()
        }
    }
}
