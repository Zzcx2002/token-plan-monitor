#![forbid(unsafe_code)]

//! Orca `agent-session-domain.db` session row parsing and metadata types
//! (extracted from `orca_discovery.rs` to keep both files under 520 LOC).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use rusqlite::types::Value as SqlValue;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::agent::orca_sqlite::{
    extract_account_home, extract_lease_meta, extract_native_ids, extract_workspace_info,
    normalize_orca_provider, open_sqlite_readonly, table_columns, timestamp_ms_from_raw,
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
}

/// Parse one row from `agent-session-domain.db`'s `sessions` table.
pub fn parse_session_row(
    sid: &str,
    adopted: Option<&str>,
    rec_json: &str,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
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
    })
}

/// Load sessions from `agent-session-domain.db` strictly read-only (`None` on open failure).
pub fn try_load_domain_sessions(
    domain_db: &Path,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
) -> Option<Vec<OrcaSessionInfo>> {
    let conn = open_sqlite_readonly(domain_db, 300)?;
    let cols = table_columns(&conn, "agent_session_records");
    if !cols.contains("session_id") || !cols.contains("record_json") {
        return Some(Vec::new());
    }
    let adopted_col = if cols.contains("adopted_native_id") {
        "adopted_native_id"
    } else {
        "NULL"
    };
    let sql = format!("SELECT session_id, {adopted_col}, record_json FROM agent_session_records");
    let mut out = Vec::new();
    if let Ok(mut stmt) = conn.prepare(&sql) {
        if let Ok(rows) = stmt.query_map([], |r| {
            Ok((
                r.get::<_, SqlValue>(0)?,
                r.get::<_, Option<String>>(1)?,
                r.get::<_, Option<String>>(2)?,
            ))
        }) {
            for (sid_val, adopted, rec_opt) in rows.flatten() {
                let sid = match sid_val {
                    SqlValue::Text(s) => s,
                    SqlValue::Integer(i) => i.to_string(),
                    _ => continue,
                };
                let Some(rec_json) = rec_opt else {
                    continue;
                };
                if let Some(info) = parse_session_row(
                    &sid,
                    adopted.as_deref(),
                    &rec_json,
                    folder_labels,
                    worktree_labels,
                ) {
                    out.push(info);
                }
            }
        }
    }
    Some(out)
}

/// Load sessions from `agent-session-domain.db` strictly read-only (zero text bodies).
pub fn load_domain_sessions(
    domain_db: &Path,
    folder_labels: &BTreeMap<String, String>,
    worktree_labels: &BTreeMap<String, String>,
) -> Vec<OrcaSessionInfo> {
    try_load_domain_sessions(domain_db, folder_labels, worktree_labels).unwrap_or_default()
}
