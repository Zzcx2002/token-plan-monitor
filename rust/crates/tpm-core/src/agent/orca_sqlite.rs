#![forbid(unsafe_code)]

//! Strictly read-only SQLite, path, and metadata helpers for Orca discovery.
//! Exact parity with `src/token_plan_monitor/core/orca_sqlite.py`.
//!
//! Safety invariants:
//! - Reuses `metered::readers::open_sqlite_readonly` (`sqlite_readonly_uri` char-encoded
//!   supporting Unicode/Chinese paths + `SQLITE_OPEN_READ_ONLY | SQLITE_OPEN_URI` +
//!   `PRAGMA query_only=ON` + `PRAGMA busy_timeout`).
//! - Zero `-wal`/`-shm` creation side effects; **never** reads message/prompt/body text columns.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::{Path, PathBuf};

use chrono::{DateTime, TimeZone, Utc};
use rusqlite::types::Value as SqlValue;
use rusqlite::{params_from_iter, Connection};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::agent::catalog::sanitize_detail;
pub use crate::metered::readers::{
    norm_path_key, open_sqlite_readonly, sqlite_mtime_signature, sqlite_readonly_uri,
    SQLITE_RO_BUSY_TIMEOUT_MS,
};

/// Dual-file SQLite cache signature `(db_path, db_mtime_ns, db_size, wal_mtime_ns, wal_size)`.
pub type SqliteCacheKey = (String, i64, u64, i64, u64);

pub fn sqlite_cache_key(db_path: &Path) -> SqliteCacheKey {
    let (m_ns, size, wal_m_ns, wal_size) = sqlite_mtime_signature(db_path);
    (
        db_path.to_string_lossy().to_string(),
        m_ns,
        size,
        wal_m_ns,
        wal_size,
    )
}

/// Normalize a human-readable workspace or tool label without control characters.
pub fn sanitize_label(text: &str, max_length: usize) -> String {
    sanitize_detail(text, max_length)
}

/// Map an Orca provider string to canonical `agent_id`.
pub fn normalize_orca_provider(raw: &str) -> String {
    let cleaned = raw.trim().to_lowercase();
    match cleaned.as_str() {
        "claude" | "claude_code" | "claude-code" => "claude_code".to_string(),
        "codex" => "codex".to_string(),
        "antigravity" | "agy" => "antigravity".to_string(),
        "mimo" | "mimo-code" | "mimocode" | "mimo_code" => "mimo_code".to_string(),
        "opencode" => "opencode".to_string(),
        "gemini" | "gemini-cli" | "gemini_cli" => "gemini_cli".to_string(),
        "hermes" | "hermes-agent" | "hermes-acp" => "hermes".to_string(),
        "trae" | "trae-cli" | "traex" => "trae".to_string(),
        "qoder" | "qodercli" | "qoderclicn" => "qoder".to_string(),
        "openclaw" => "openclaw".to_string(),
        "windsurf" => "windsurf".to_string(),
        "kiro" => "kiro".to_string(),
        "qwen" | "qwen-code" | "qwen_code" => "qwen_code".to_string(),
        "kimi" | "kimi-code" | "kimi_code" => "kimi_code".to_string(),
        "zcode" => "zcode".to_string(),
        "minimax" | "minimax-code" | "minimax_code" | "mcode" => "minimax_code".to_string(),
        "dsh" | "deepseek-harness" | "deepseek_harness" => "dsh".to_string(),
        "copilot" | "copilot-cli" | "copilot_cli" | "github-copilot" => "copilot_cli".to_string(),
        "cline" => "cline".to_string(),
        "roo" | "roo-code" | "roo_code" => "roo_code".to_string(),
        other => other.to_string(),
    }
}

/// Convert epoch seconds, epoch milliseconds, or ISO string into UTC `DateTime`.
pub fn timestamp_from_raw(raw: &Value) -> Option<DateTime<Utc>> {
    match raw {
        Value::Bool(_) | Value::Null | Value::Array(_) | Value::Object(_) => None,
        Value::String(s) => {
            let trimmed = s.trim();
            if trimmed.is_empty() {
                return None;
            }
            if let Ok(num) = trimmed.parse::<f64>() {
                return epoch_f64_to_utc(num);
            }
            let norm = trimmed.replace('Z', "+00:00");
            if let Ok(dt) = DateTime::parse_from_rfc3339(&norm) {
                return Some(dt.with_timezone(&Utc));
            }
            if let Ok(naive) = chrono::NaiveDateTime::parse_from_str(trimmed, "%Y-%m-%d %H:%M:%S") {
                return Some(Utc.from_utc_datetime(&naive));
            }
            if let Ok(naive) = chrono::NaiveDateTime::parse_from_str(trimmed, "%Y-%m-%dT%H:%M:%S") {
                return Some(Utc.from_utc_datetime(&naive));
            }
            None
        }
        Value::Number(n) => n.as_f64().and_then(epoch_f64_to_utc),
    }
}

pub fn timestamp_from_sql(raw: &SqlValue) -> Option<DateTime<Utc>> {
    match raw {
        SqlValue::Integer(i) => epoch_f64_to_utc(*i as f64),
        SqlValue::Real(f) => epoch_f64_to_utc(*f),
        SqlValue::Text(s) => timestamp_from_raw(&Value::String(s.clone())),
        SqlValue::Null | SqlValue::Blob(_) => None,
    }
}

fn epoch_f64_to_utc(mut val: f64) -> Option<DateTime<Utc>> {
    if !val.is_finite() || val <= 0.0 {
        return None;
    }
    if val > 1e12 {
        val /= 1000.0;
    }
    let secs = val.floor() as i64;
    let nanos = ((val - secs as f64) * 1_000_000_000.0).round() as u32;
    let (adj_secs, adj_nanos) = if nanos >= 1_000_000_000 {
        (secs.saturating_add(1), nanos - 1_000_000_000)
    } else {
        (secs, nanos)
    };
    Utc.timestamp_opt(adj_secs, adj_nanos).single()
}

pub fn timestamp_ms_from_raw(raw: &Value) -> i64 {
    timestamp_from_raw(raw)
        .map(|dt| dt.timestamp_millis())
        .unwrap_or(0)
}

pub fn timestamp_ms_from_sql(raw: &SqlValue) -> i64 {
    timestamp_from_sql(raw)
        .map(|dt| dt.timestamp_millis())
        .unwrap_or(0)
}

fn is_sqlite_busy_or_locked(err: &rusqlite::Error) -> bool {
    matches!(
        err.sqlite_error_code(),
        Some(rusqlite::ErrorCode::DatabaseBusy | rusqlite::ErrorCode::DatabaseLocked)
    )
}

fn query_pragma_column_meta(
    conn: &Connection,
    pragma_name: &str,
    table: &str,
) -> rusqlite::Result<HashMap<String, (String, bool)>> {
    let mut out = HashMap::new();
    let sql = format!("PRAGMA {pragma_name}({table})");
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map([], |r| {
        let name: String = r.get(1)?;
        let ty: String = r.get::<_, Option<String>>(2)?.unwrap_or_default();
        let nn: i64 = r.get(3)?;
        Ok((name, ty.to_uppercase(), nn != 0))
    })?;
    for row in rows {
        let (name, ty, nn) = row?;
        out.insert(name, (ty, nn));
    }
    Ok(out)
}

/// Fallible `{col_name: (type_upper, is_notnull)}` via `PRAGMA table_xinfo` (fallback `table_info`).
/// Propagates `SQLITE_BUSY` / `SQLITE_LOCKED` without falling back or returning an empty map.
pub fn try_table_column_meta(
    conn: &Connection,
    table: &str,
) -> rusqlite::Result<HashMap<String, (String, bool)>> {
    match query_pragma_column_meta(conn, "table_xinfo", table) {
        Ok(out) => Ok(out),
        Err(err) if is_sqlite_busy_or_locked(&err) => Err(err),
        Err(_) => query_pragma_column_meta(conn, "table_info", table),
    }
}

/// Return `{col_name: (type_upper, is_notnull)}` via `PRAGMA table_xinfo` (fallback `table_info`).
pub fn table_column_meta(conn: &Connection, table: &str) -> HashMap<String, (String, bool)> {
    try_table_column_meta(conn, table).unwrap_or_default()
}

pub fn try_table_columns(conn: &Connection, table: &str) -> rusqlite::Result<HashSet<String>> {
    Ok(try_table_column_meta(conn, table)?.into_keys().collect())
}

pub fn table_columns(conn: &Connection, table: &str) -> HashSet<String> {
    try_table_columns(conn, table).unwrap_or_default()
}

pub fn try_table_indexes(conn: &Connection, table: &str) -> rusqlite::Result<HashSet<String>> {
    let mut out = HashSet::new();
    let mut stmt =
        conn.prepare("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = ?1")?;
    let rows = stmt.query_map([table], |r| r.get::<_, Option<String>>(0))?;
    for row in rows {
        if let Some(name) = row? {
            if !name.is_empty() {
                out.insert(name);
            }
        }
    }
    Ok(out)
}

pub fn table_indexes(conn: &Connection, table: &str) -> HashSet<String> {
    try_table_indexes(conn, table).unwrap_or_default()
}

/// Extract `(workspace_label, workspace_path)` from an Orca `workspaceId`.
pub fn extract_workspace_info(
    workspace_id: &str,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
) -> (String, String) {
    let ws_id = workspace_id.trim();
    if ws_id.is_empty() {
        return (String::new(), String::new());
    }
    if ws_id.starts_with("folder:") {
        let label = folder_labels.get(ws_id).cloned().unwrap_or_default();
        return (label, String::new());
    }
    let ws_path = ws_id
        .split_once("::")
        .map(|(_, rest)| rest.trim())
        .unwrap_or("");
    let mut label = worktree_labels.get(ws_id).cloned().unwrap_or_default();
    if label.is_empty() && !ws_path.is_empty() {
        let norm = ws_path.replace('\\', "/");
        let leaf = norm.trim_end_matches('/').rsplit('/').next().unwrap_or("");
        label = sanitize_label(leaf, 32);
    }
    (label, ws_path.to_string())
}

/// Extract candidate native CLI/IDE session IDs from an Orca session record.
pub fn extract_native_ids(adopted: Option<&str>, rec: &Value) -> Vec<String> {
    let mut ids: Vec<String> = Vec::new();
    if let Some(a) = adopted.map(str::trim).filter(|s| !s.is_empty()) {
        ids.push(a.to_string());
    }
    if let Some(chain) = rec.get("providerHandleChain").and_then(Value::as_array) {
        for item in chain.iter().rev() {
            let Some(handle) = item.get("handle").and_then(Value::as_object) else {
                continue;
            };
            for key in ["nativeId", "sessionId", "threadId"] {
                if let Some(val) = handle.get(key).and_then(Value::as_str) {
                    let clean = val.trim();
                    if !clean.is_empty() && !ids.iter().any(|x| x == clean) {
                        ids.push(clean.to_string());
                    }
                }
            }
        }
    }
    ids
}

/// Extract managed `accountHome` environment variable and directory path.
pub fn extract_account_home(rec: &Value) -> (String, Option<PathBuf>) {
    for source in [rec.get("launchedAccount"), Some(rec)]
        .into_iter()
        .flatten()
    {
        let Some(ah) = source.get("accountHome").and_then(Value::as_object) else {
            continue;
        };
        if let Some(path_raw) = ah.get("path").and_then(Value::as_str) {
            let clean = path_raw.trim();
            if !clean.is_empty() {
                let var = ah
                    .get("variable")
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .unwrap_or("")
                    .to_string();
                return (var, Some(PathBuf::from(clean)));
            }
        }
    }
    (String::new(), None)
}

/// Extracted lease metadata implementing `c0a0eae` invariant #2:
/// top-level `sleptAt` takes precedence over `lease.sleptAt` and is compared
/// against top-level `reopenedAt`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct LeaseMeta {
    pub claim_status: String,
    pub lease_live: bool,
    pub owner_pid: Option<u32>,
    pub slept_at_ms: i64,
    #[serde(default)]
    pub last_renewed_at_ms: i64,
}

fn is_empty_slept(raw: Option<&Value>) -> bool {
    match raw {
        None | Some(Value::Null) | Some(Value::Bool(false)) => true,
        Some(Value::Number(n)) => n.as_f64().is_none_or(|v| v == 0.0),
        Some(Value::String(s)) => s.is_empty(),
        Some(_) => false,
    }
}

pub fn extract_lease_meta(rec: &Value) -> LeaseMeta {
    let lease = rec.get("lease").and_then(Value::as_object);
    let claim_status = lease
        .and_then(|l| l.get("claimStatus"))
        .and_then(Value::as_str)
        .map(str::trim)
        .unwrap_or("")
        .to_string();
    let owner_pid = lease
        .and_then(|l| l.get("ownerProcess"))
        .and_then(|o| o.get("pid"))
        .and_then(|p| match p {
            Value::Number(n) => n.as_u64().and_then(|v| u32::try_from(v).ok()),
            _ => None,
        })
        .filter(|&p| p > 0);
    let mut raw_slept = rec.get("sleptAt");
    if is_empty_slept(raw_slept) {
        raw_slept = lease.and_then(|l| l.get("sleptAt"));
    }
    let mut slept_ms = raw_slept.map(timestamp_ms_from_raw).unwrap_or(0);
    if slept_ms == 0 && !is_empty_slept(raw_slept) {
        slept_ms = 1;
    }
    let reopened_ms = rec
        .get("reopenedAt")
        .map(timestamp_ms_from_raw)
        .unwrap_or(0);
    let is_slept = slept_ms > 0 && slept_ms > reopened_ms;
    let lease_live = claim_status == "live" && !is_slept;
    let last_renewed_at_ms = lease
        .and_then(|l| l.get("lastRenewedAt"))
        .map(timestamp_ms_from_raw)
        .unwrap_or(0);
    LeaseMeta {
        claim_status,
        lease_live,
        owner_pid,
        slept_at_ms: slept_ms,
        last_renewed_at_ms,
    }
}

/// Structural journal row tuple (zero message/prompt/body text columns).
#[derive(Debug, Clone)]
pub struct JournalActivityRow {
    pub kind: String,
    pub lifecycle_state: String,
    pub ordinal: i64,
    pub turn_completed_at: SqlValue,
    pub body_name: String,
    pub body_display: String,
    pub started_at: SqlValue,
    pub completed_at: SqlValue,
}

fn sql_to_trimmed_str(v: &SqlValue) -> String {
    match v {
        SqlValue::Text(s) => s.trim().to_string(),
        SqlValue::Integer(i) => i.to_string(),
        SqlValue::Real(f) => f.to_string(),
        SqlValue::Null | SqlValue::Blob(_) => String::new(),
    }
}

/// Fallible structural embedded subagent link reader propagating SQLite errors (including `SQLITE_BUSY`).
/// Strictly excludes all message/prompt/body columns.
pub fn try_read_journal_subagent_links(
    conn: &Connection,
    session_ids: &[String],
) -> rusqlite::Result<BTreeMap<String, (String, String)>> {
    let mut parent_by_sub: BTreeMap<String, (String, String)> = BTreeMap::new();
    if session_ids.is_empty() {
        return Ok(parent_by_sub);
    }
    let mut record = |parent_sid: &str, sub_id: &str, group_key: &str| {
        let ps = parent_sid.trim();
        let ss = sub_id.trim();
        if ps.is_empty() || ss.is_empty() || ps == ss {
            return;
        }
        let should_insert = match parent_by_sub.get(ss) {
            None => true,
            Some((_, prev_gk)) => !group_key.is_empty() && prev_gk.is_empty(),
        };
        if should_insert {
            parent_by_sub.insert(ss.to_string(), (ps.to_string(), group_key.to_string()));
        }
    };

    let placeholders = vec!["?"; session_ids.len()].join(",");
    let sn_meta = try_table_column_meta(conn, "journal_item_subagent_names")?;
    if sn_meta.contains_key("session_id") && sn_meta.contains_key("subagent_id") {
        let hid_filter = match sn_meta.get("hidden") {
            Some((_, true)) => " AND hidden = 0",
            Some((_, false)) => " AND COALESCE(hidden, 0) = 0",
            None => "",
        };
        let sql = format!(
            "SELECT session_id, subagent_id FROM journal_item_subagent_names WHERE session_id IN ({placeholders}){hid_filter}"
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(session_ids.iter()), |r| {
            Ok((r.get::<_, SqlValue>(0)?, r.get::<_, SqlValue>(1)?))
        })?;
        for row in rows {
            let row = row?;
            record(&sql_to_trimmed_str(&row.0), &sql_to_trimmed_str(&row.1), "");
        }
    }

    let ji_meta = try_table_column_meta(conn, "journal_items")?;
    let has_sub_col = ["subagent_row", "subagent_group_key", "producer_parent_ref"]
        .iter()
        .any(|c| ji_meta.contains_key(*c));
    if ji_meta.contains_key("session_id") && has_sub_col {
        let sr_col = if ji_meta.contains_key("subagent_row") {
            "subagent_row"
        } else {
            "NULL"
        };
        let gk_col = if ji_meta.contains_key("subagent_group_key") {
            "subagent_group_key"
        } else {
            "NULL"
        };
        let pr_col = if ji_meta.contains_key("producer_parent_ref") {
            "producer_parent_ref"
        } else {
            "NULL"
        };
        let pa_col = if ji_meta.contains_key("producer_agent_id") {
            "producer_agent_id"
        } else {
            "NULL"
        };
        let hid_filter = match ji_meta.get("hidden") {
            Some((_, true)) => " AND hidden = 0",
            Some((_, false)) => " AND COALESCE(hidden, 0) = 0",
            None => "",
        };
        let sql = format!(
            "SELECT session_id, {sr_col}, {gk_col}, {pr_col}, {pa_col} FROM journal_items \
             WHERE session_id IN ({placeholders}){hid_filter} \
             AND (({sr_col} IS NOT NULL AND {sr_col} NOT IN ('', '0', 0, 'false', 'FALSE')) \
             OR ({gk_col} IS NOT NULL AND {gk_col} != '') \
             OR ({pr_col} IS NOT NULL AND {pr_col} != ''))"
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(session_ids.iter()), |r| {
            Ok((
                r.get::<_, SqlValue>(0)?,
                r.get::<_, SqlValue>(1)?,
                r.get::<_, SqlValue>(2)?,
                r.get::<_, SqlValue>(3)?,
                r.get::<_, SqlValue>(4)?,
            ))
        })?;
        for row in rows {
            let row = row?;
            let sid = sql_to_trimmed_str(&row.0);
            let sub_row = sql_to_trimmed_str(&row.1);
            let grp_key = match &row.2 {
                SqlValue::Text(s) => sanitize_label(s, 32),
                _ => String::new(),
            };
            let parent_ref = sql_to_trimmed_str(&row.3);
            let prod_agent = sql_to_trimmed_str(&row.4);
            let has_sub_marker =
                !sub_row.is_empty() && !matches!(sub_row.to_lowercase().as_str(), "0" | "false");
            if !prod_agent.is_empty() && !sid.is_empty() && (has_sub_marker || !grp_key.is_empty())
            {
                record(&sid, &prod_agent, &grp_key);
            }
            if has_sub_marker
                && !matches!(sub_row.to_lowercase().as_str(), "1" | "true")
                && !sid.is_empty()
            {
                record(&sid, &sub_row, &grp_key);
            }
            if !parent_ref.is_empty() && !sid.is_empty() && parent_ref != sid {
                record(&parent_ref, &sid, &grp_key);
            }
        }
    }
    Ok(parent_by_sub)
}

/// Read structural embedded subagent IDs from `journal_item_subagent_names` and `journal_items`.
/// Strictly excludes all message/prompt/body columns.
pub fn read_journal_subagent_links(
    conn: &Connection,
    session_ids: &[String],
) -> BTreeMap<String, (String, String)> {
    try_read_journal_subagent_links(conn, session_ids).unwrap_or_default()
}

/// Fallible structural journal activity query propagating SQLite errors (zero text bodies).
pub fn try_query_journal_activity_rows(
    conn: &Connection,
    session_ids: &[String],
) -> rusqlite::Result<BTreeMap<String, Vec<JournalActivityRow>>> {
    let mut out: BTreeMap<String, Vec<JournalActivityRow>> = BTreeMap::new();
    if session_ids.is_empty() {
        return Ok(out);
    }
    let ji_meta = try_table_column_meta(conn, "journal_items")?;
    if !ji_meta.contains_key("session_id") {
        return Ok(out);
    }
    let placeholders = vec!["?"; session_ids.len()].join(",");
    let hid_filter = match ji_meta.get("hidden") {
        Some((_, true)) => " AND hidden = 0",
        Some((_, false)) => " AND COALESCE(hidden, 0) = 0",
        None => "",
    };
    let sql = format!(
        "SELECT session_id, kind, ls, ordinal, turn_completed_at, \
         COALESCE(CASE WHEN json_valid(payload_json) THEN json_extract(payload_json, '$.body.name') END, '') AS body_name, \
         COALESCE(CASE WHEN json_valid(payload_json) THEN json_extract(payload_json, '$.body.displayName') END, '') AS body_display, \
         CASE WHEN json_valid(payload_json) THEN json_extract(payload_json, '$.body.startedAt') END AS started_at, \
         CASE WHEN json_valid(payload_json) THEN json_extract(payload_json, '$.body.completedAt') END AS completed_at \
         FROM ( \
           SELECT session_id, kind, COALESCE(lifecycle_state, '') AS ls, ordinal, turn_completed_at, payload_json, \
           ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY ordinal DESC) AS rn \
           FROM journal_items WHERE session_id IN ({placeholders}){hid_filter} \
           AND ( \
             (kind IN ('approval', 'question') AND lifecycle_state IN ('pending', 'open', 'requested', 'waiting', 'in_progress')) \
             OR (kind IN ('tool-call', 'turn') AND lifecycle_state IN ('running', 'in_progress', 'pending', 'streaming', 'open')) \
             OR (kind = 'turn' AND lifecycle_state = 'completed') \
           ) \
         ) WHERE rn <= 16 ORDER BY ordinal DESC"
    );
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(params_from_iter(session_ids.iter()), |r| {
        Ok((
            r.get::<_, SqlValue>(0)?,
            JournalActivityRow {
                kind: sql_to_trimmed_str(&r.get::<_, SqlValue>(1)?),
                lifecycle_state: sql_to_trimmed_str(&r.get::<_, SqlValue>(2)?),
                ordinal: r.get::<_, Option<i64>>(3)?.unwrap_or(0),
                turn_completed_at: r.get::<_, SqlValue>(4)?,
                body_name: sql_to_trimmed_str(&r.get::<_, SqlValue>(5)?),
                body_display: sql_to_trimmed_str(&r.get::<_, SqlValue>(6)?),
                started_at: r.get::<_, SqlValue>(7)?,
                completed_at: r.get::<_, SqlValue>(8)?,
            },
        ))
    })?;
    for row in rows {
        let (sid_val, item) = row?;
        let sid = sql_to_trimmed_str(&sid_val);
        out.entry(sid).or_default().push(item);
    }
    Ok(out)
}

/// Query recent active/completed structural rows from `journal_items` (zero text bodies).
pub fn query_journal_activity_rows(
    conn: &Connection,
    session_ids: &[String],
) -> BTreeMap<String, Vec<JournalActivityRow>> {
    try_query_journal_activity_rows(conn, session_ids).unwrap_or_default()
}
