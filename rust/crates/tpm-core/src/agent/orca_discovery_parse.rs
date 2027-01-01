#![forbid(unsafe_code)]

//! Orca `agent-session-domain.db` session row parsing and metadata types
//! (extracted from `orca_discovery.rs` to keep both files under 520 LOC).

use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};

use rusqlite::types::Value as SqlValue;
use rusqlite::Connection;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::agent::orca_sqlite::{
    extract_account_home, extract_lease_meta, extract_native_ids, extract_workspace_info,
    normalize_orca_provider, open_sqlite_readonly, timestamp_ms_from_raw, try_table_columns,
    SQLITE_RO_BUSY_TIMEOUT_MS,
};

/// Metadata for one Orca-managed agent session (zero prompt/message text).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrcaSessionInfo {
    pub orca_session_id: String,
    pub agent_id: String,
    pub native_session_ids: Vec<String>,
    pub workspace_label: String,
    pub workspace_path: String,
    pub account_home_var: String,
    pub account_home_path: Option<PathBuf>,
    pub lease_live: bool,
    pub last_turn_state: String,
    pub last_turn_at_ms: i64,
    pub updated_at_ms: i64,
    pub lease_claim_status: String,
    pub owner_pid: Option<u32>,
    pub lease_slept_at_ms: i64,
    #[serde(default)]
    pub is_bot: bool,
    #[serde(skip)]
    pub is_bot_ws_only: bool,
    #[serde(default)]
    pub is_background: bool,
    #[serde(default)]
    pub lease_last_renewed_at_ms: i64,
}

/// Effective real activity timestamp excluding Orca's 30s lease heartbeat renewals.
/// Returns `0` when no real turn or non-heartbeat update timestamp is known.
pub fn effective_activity_ms(info: &OrcaSessionInfo) -> i64 {
    if info.last_turn_at_ms > 0 {
        info.last_turn_at_ms
    } else if info.updated_at_ms > 0 && info.updated_at_ms != info.lease_last_renewed_at_ms {
        info.updated_at_ms
    } else {
        0
    }
}

/// Parse one row from `agent-session-domain.db`'s `sessions` table.
pub fn parse_session_row(
    sid: &str,
    adopted: Option<&str>,
    rec_json: &str,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
) -> Option<OrcaSessionInfo> {
    parse_session_row_with_bots(
        sid,
        adopted,
        rec_json,
        folder_labels,
        worktree_labels,
        &HashSet::new(),
    )
}

/// Parse one row from `agent-session-domain.db` with `bot_folder_ws_ids` bot detection.
pub fn parse_session_row_with_bots(
    sid: &str,
    adopted: Option<&str>,
    rec_json: &str,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
    bot_folder_ws_ids: &HashSet<String>,
) -> Option<OrcaSessionInfo> {
    let rec: Value = serde_json::from_str(rec_json).ok()?;
    if !rec.is_object() {
        return None;
    }
    let agent_id = normalize_orca_provider(rec.get("provider").and_then(Value::as_str)?);
    if agent_id.is_empty() {
        return None;
    }
    let native_ids = extract_native_ids(adopted, &rec);
    let ws_id = rec
        .get("location")
        .and_then(|l| l.get("workspaceId"))
        .and_then(Value::as_str)
        .unwrap_or("");
    let (workspace_label, workspace_path) =
        extract_workspace_info(ws_id, folder_labels, worktree_labels);
    let (account_home_var, account_home_path) = extract_account_home(&rec);
    let lease = extract_lease_meta(&rec);
    let last_turn = rec.get("lastTurn").and_then(Value::as_object);
    let last_turn_state = last_turn
        .and_then(|lt| lt.get("state"))
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let last_turn_at_ms = last_turn
        .and_then(|lt| lt.get("at").or_else(|| lt.get("settledAt")))
        .map(timestamp_ms_from_raw)
        .unwrap_or(0);
    let updated_at_ms = rec.get("updatedAt").map(timestamp_ms_from_raw).unwrap_or(0);
    let has_bot_ctx = match rec.get("botContextKeys") {
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(m)) => !m.is_empty(),
        Some(Value::String(s)) => !s.trim().is_empty(),
        _ => false,
    };
    let ws_trimmed = ws_id.trim();
    let is_bot_ws = !ws_trimmed.is_empty()
        && (bot_folder_ws_ids.contains(ws_trimmed)
            || ws_trimmed
                .strip_prefix("folder:")
                .is_some_and(|raw| bot_folder_ws_ids.contains(raw)));
    let is_bot_direct = has_bot_ctx || sid.trim().starts_with("bot-");
    let is_bot = is_bot_direct || is_bot_ws;
    let is_bot_ws_only = !is_bot_direct && is_bot_ws;
    let is_background = rec
        .get("agent_session_background")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    Some(OrcaSessionInfo {
        orca_session_id: sid.to_string(),
        agent_id,
        native_session_ids: native_ids,
        workspace_label,
        workspace_path,
        account_home_var,
        account_home_path,
        lease_live: lease.lease_live,
        last_turn_state,
        last_turn_at_ms,
        updated_at_ms,
        lease_claim_status: lease.claim_status,
        owner_pid: lease.owner_pid,
        lease_slept_at_ms: lease.slept_at_ms,
        is_bot,
        is_bot_ws_only,
        is_background,
        lease_last_renewed_at_ms: lease.last_renewed_at_ms,
    })
}

/// Load sessions from `agent-session-domain.db` strictly read-only (`None` on open failure).
pub fn try_load_domain_sessions(
    domain_db: &Path,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
) -> Option<Vec<OrcaSessionInfo>> {
    try_load_domain_sessions_with_bots(domain_db, folder_labels, worktree_labels, &HashSet::new())
}

/// Fallible single-connection loader for `agent_session_records` (propagates `SQLITE_BUSY`).
pub fn try_load_domain_sessions_on_conn(
    conn: &Connection,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
    bot_folder_ws_ids: &HashSet<String>,
) -> rusqlite::Result<Vec<OrcaSessionInfo>> {
    let cols = try_table_columns(conn, "agent_session_records")?;
    if !cols.contains("session_id") || !cols.contains("record_json") {
        return Ok(Vec::new());
    }
    let adopted_col = if cols.contains("adopted_native_id") {
        "adopted_native_id"
    } else {
        "NULL"
    };
    let sql = format!("SELECT session_id, {adopted_col}, record_json FROM agent_session_records");
    let mut out = Vec::new();
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map([], |r| {
        Ok((
            r.get::<_, SqlValue>(0)?,
            r.get::<_, Option<String>>(1)?,
            r.get::<_, Option<String>>(2)?,
        ))
    })?;
    for row in rows {
        let (sid_val, adopted, rec_opt) = row?;
        let sid = match sid_val {
            SqlValue::Text(s) => s,
            SqlValue::Integer(i) => i.to_string(),
            _ => continue,
        };
        let Some(rec_json) = rec_opt else {
            continue;
        };
        if let Some(info) = parse_session_row_with_bots(
            &sid,
            adopted.as_deref(),
            &rec_json,
            folder_labels,
            worktree_labels,
            bot_folder_ws_ids,
        ) {
            out.push(info);
        }
    }
    Ok(out)
}

/// Load sessions from `agent-session-domain.db` strictly read-only with bot folder IDs.
pub fn try_load_domain_sessions_with_bots(
    domain_db: &Path,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
    bot_folder_ws_ids: &HashSet<String>,
) -> Option<Vec<OrcaSessionInfo>> {
    let conn = open_sqlite_readonly(domain_db, SQLITE_RO_BUSY_TIMEOUT_MS)?;
    try_load_domain_sessions_on_conn(&conn, folder_labels, worktree_labels, bot_folder_ws_ids).ok()
}

/// Load sessions from `agent-session-domain.db` strictly read-only (zero text bodies).
pub fn load_domain_sessions(
    domain_db: &Path,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
) -> Vec<OrcaSessionInfo> {
    try_load_domain_sessions(domain_db, folder_labels, worktree_labels).unwrap_or_default()
}
