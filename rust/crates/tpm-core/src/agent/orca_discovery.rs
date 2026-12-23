#![forbid(unsafe_code)]

//! Read-only Orca local state discovery, workspace resolution, and live activity probing.
//! Exact parity with `src/token_plan_monitor/core/orca_discovery.py`.
//!
//! Enforces `c0a0eae` invariant #1: `live + settled` warm-pool sessions **never**
//! synthesize `waiting("等待输入")`. Only explicit `approval`/`question` rows emit
//! `waiting_approval`.

use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use rusqlite::types::Value as SqlValue;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::agent::orca_sqlite::{
    extract_account_home, extract_lease_meta, extract_native_ids, extract_workspace_info,
    norm_path_key, normalize_orca_provider, open_sqlite_readonly, query_journal_activity_rows,
    read_journal_subagent_links, sanitize_label, sqlite_cache_key, table_columns,
    timestamp_from_sql, timestamp_ms_from_raw, SqliteCacheKey,
};

const GENERIC_APPROVAL_DETAILS: &[&str] = &["等待审批", "等待确认", "等待权限确认"];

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

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct OrcaDiscoveredRoots {
    pub antigravity_brain_roots: Vec<PathBuf>,
    pub claude_project_roots: Vec<PathBuf>,
    pub codex_session_roots: Vec<PathBuf>,
    pub mimocode_db_paths: Vec<PathBuf>,
    pub opencode_db_paths: Vec<PathBuf>,
    pub hermes_db_paths: Vec<PathBuf>,
    pub openclaw_roots: Vec<PathBuf>,
    pub orca_workspace_roots: Vec<PathBuf>,
    pub hot_antigravity_brain_roots: Vec<PathBuf>,
}

/// Live turn/tool/approval/completed status observed from Orca `journal_items`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrcaLiveActivity {
    pub orca_session_id: String,
    pub agent_id: String,
    pub native_session_id: String,
    pub phase: String,
    pub detail: String,
    pub workspace_label: String,
    pub started_at: Option<DateTime<Utc>>,
    pub updated_at: DateTime<Utc>,
    pub owner_pid: Option<u32>,
    pub parent_orca_session_id: Option<String>,
    pub subagent_group_key: String,
}

/// Lookup index mapping native session IDs and local paths to Orca sessions.
#[derive(Debug, Clone, Default)]
pub struct OrcaSessionIndex {
    pub sessions_by_id: BTreeMap<String, OrcaSessionInfo>,
    pub by_native_id: BTreeMap<(String, String), OrcaSessionInfo>,
    pub orca_user_data_dir: Option<PathBuf>,
    orca_data_norm: String,
    ws_norms: Vec<String>,
    ws_labels: BTreeMap<String, String>,
    pub embedded_subagent_parents: BTreeMap<String, (String, String)>,
}

fn is_hex_uuid(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-')
}

impl OrcaSessionIndex {
    pub fn new(
        mut sessions: Vec<OrcaSessionInfo>,
        orca_user_data_dir: Option<PathBuf>,
        orca_workspace_roots: Vec<PathBuf>,
        ws_labels: BTreeMap<String, String>,
        embedded_subagent_parents: BTreeMap<String, (String, String)>,
    ) -> Self {
        let mut sessions_by_id = BTreeMap::new();
        for s in &sessions {
            sessions_by_id.insert(s.orca_session_id.clone(), s.clone());
        }
        sessions.sort_by_key(|s| (s.lease_live, s.updated_at_ms));
        let mut by_native_id = BTreeMap::new();
        for s in sessions {
            for nid in &s.native_session_ids {
                if !nid.is_empty() {
                    by_native_id.insert((s.agent_id.clone(), nid.clone()), s.clone());
                }
            }
        }
        let orca_data_norm = orca_user_data_dir
            .as_deref()
            .map(norm_path_key)
            .unwrap_or_default();
        let ws_norms = orca_workspace_roots
            .iter()
            .map(|p| norm_path_key(p))
            .filter(|s| !s.is_empty())
            .collect();
        Self {
            sessions_by_id,
            by_native_id,
            orca_user_data_dir,
            orca_data_norm,
            ws_norms,
            ws_labels,
            embedded_subagent_parents,
        }
    }

    pub fn lookup_by_native_id(&self, agent_id: &str, native_id: &str) -> Option<&OrcaSessionInfo> {
        let clean = native_id.trim();
        if clean.is_empty() {
            return None;
        }
        if let Some(exact) = self
            .by_native_id
            .get(&(agent_id.to_string(), clean.to_string()))
        {
            return Some(exact);
        }
        if clean.chars().count() < 8 {
            return None;
        }
        let clean_hex = is_hex_uuid(clean);
        for ((s_agent, s_nid), info) in &self.by_native_id {
            if s_agent != agent_id || s_nid.chars().count() < 8 {
                continue;
            }
            let (shorter, longer) = if clean.len() <= s_nid.len() {
                (clean, s_nid.as_str())
            } else {
                (s_nid.as_str(), clean)
            };
            if !longer.starts_with(shorter) {
                continue;
            }
            let next_delim = longer
                .strip_prefix(shorter)
                .and_then(|r| r.chars().next())
                .is_some_and(|c| matches!(c, '-' | '_' | ':'));
            if (clean_hex && is_hex_uuid(s_nid)) || next_delim {
                return Some(info);
            }
        }
        None
    }

    pub fn lookup_by_orca_session_id(&self, orca_session_id: &str) -> Option<&OrcaSessionInfo> {
        let clean = orca_session_id.trim();
        let clean = clean
            .strip_prefix("orca_session_id:")
            .map(str::trim)
            .unwrap_or(clean);
        if clean.is_empty() {
            None
        } else {
            self.sessions_by_id.get(clean)
        }
    }

    pub fn is_orca_managed_path(&self, path: &Path) -> bool {
        let norm = norm_path_key(path);
        if norm.is_empty() {
            return false;
        }
        if !self.orca_data_norm.is_empty()
            && (norm == self.orca_data_norm
                || norm
                    .strip_prefix(&self.orca_data_norm)
                    .is_some_and(|r| r.starts_with('/')))
        {
            return true;
        }
        if norm.contains("/.orca/")
            || norm.ends_with("/.orca")
            || norm.contains("/orca/workspaces/")
            || norm.contains("-orca-workspaces-")
        {
            return true;
        }
        self.ws_norms
            .iter()
            .any(|ws| norm == *ws || norm.strip_prefix(ws).is_some_and(|r| r.starts_with('/')))
    }

    pub fn workspace_label_for_native(&self, agent_id: &str, native_id: &str) -> &str {
        self.lookup_by_native_id(agent_id, native_id)
            .map(|i| i.workspace_label.as_str())
            .unwrap_or("")
    }

    pub fn workspace_label_for_path(&self, path: &Path) -> &str {
        self.ws_labels
            .get(&norm_path_key(path))
            .map(String::as_str)
            .unwrap_or("")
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

/// Poll live activities from `agent-session-domain.db` (`c0a0eae` invariant #1:
/// `live + settled` warm-pool sessions **never** synthesize `waiting("等待输入")`).
pub fn poll_live_activities_from_db(
    domain_db: &Path,
    index: &mut OrcaSessionIndex,
    now_utc: DateTime<Utc>,
    lookback_seconds: f64,
    completed_ttl_seconds: f64,
) -> Vec<OrcaLiveActivity> {
    let now_ts = now_utc.timestamp() as f64 + f64::from(now_utc.timestamp_subsec_nanos()) * 1e-9;
    let now_ms = (now_ts * 1000.0) as i64;
    let cutoff_ms = now_ms - (lookback_seconds * 1000.0) as i64;

    let live_or_open: Vec<&OrcaSessionInfo> = index
        .sessions_by_id
        .values()
        .filter(|s| s.lease_live || s.last_turn_state == "open")
        .collect();
    let live_ids: HashSet<&str> = live_or_open
        .iter()
        .map(|s| s.orca_session_id.as_str())
        .collect();
    let mut recent_other: Vec<&OrcaSessionInfo> = index
        .sessions_by_id
        .values()
        .filter(|s| !live_ids.contains(s.orca_session_id.as_str()) && s.updated_at_ms >= cutoff_ms)
        .collect();
    recent_other.sort_by_key(|s| std::cmp::Reverse(s.updated_at_ms));
    recent_other.truncate(128);

    let mut candidates = live_or_open;
    candidates.sort_by_key(|s| {
        std::cmp::Reverse((s.lease_live, s.last_turn_state == "open", s.updated_at_ms))
    });
    candidates.extend(recent_other);
    if candidates.is_empty() {
        return Vec::new();
    }

    let Some(conn) = open_sqlite_readonly(domain_db, 300) else {
        return Vec::new();
    };
    let sids: Vec<String> = candidates
        .iter()
        .map(|s| s.orca_session_id.clone())
        .collect();
    let items_by_sid = query_journal_activity_rows(&conn, &sids);
    let embedded_parents = read_journal_subagent_links(&conn, &sids);
    index.embedded_subagent_parents = embedded_parents.clone();

    let mut activities = Vec::new();
    for s in candidates {
        let rows = items_by_sid
            .get(&s.orca_session_id)
            .map(Vec::as_slice)
            .unwrap_or(&[]);
        let completed_turns: Vec<_> = rows
            .iter()
            .filter(|r| r.kind == "turn" && r.lifecycle_state == "completed")
            .collect();
        let max_comp_ord = completed_turns
            .iter()
            .map(|r| r.ordinal)
            .max()
            .unwrap_or(-1);
        let turn_active = s.lease_live || s.last_turn_state == "open";
        let approvals: Vec<_> = if turn_active {
            rows.iter()
                .filter(|r| r.kind == "approval" && r.ordinal > max_comp_ord)
                .collect()
        } else {
            Vec::new()
        };
        let questions: Vec<_> = if turn_active {
            rows.iter()
                .filter(|r| r.kind == "question" && r.ordinal > max_comp_ord)
                .collect()
        } else {
            Vec::new()
        };
        let running_tools: Vec<_> = if turn_active {
            rows.iter()
                .filter(|r| r.kind == "tool-call" && r.ordinal > max_comp_ord)
                .collect()
        } else {
            Vec::new()
        };
        let running_turns: Vec<_> = rows
            .iter()
            .filter(|r| {
                r.kind == "turn" && r.lifecycle_state != "completed" && r.ordinal > max_comp_ord
            })
            .collect();

        let fallback_upd = epoch_ms_to_utc(s.updated_at_ms).unwrap_or(now_utc);
        let (phase, detail, started_at, updated_at) = if let Some(top) = approvals.first() {
            let hint_raw = if !top.body_display.is_empty() {
                &top.body_display
            } else {
                &top.body_name
            };
            let hint = sanitize_label(hint_raw, 28);
            let det = if !hint.is_empty() && !GENERIC_APPROVAL_DETAILS.contains(&hint.as_str()) {
                format!("等待审批 · {hint}")
            } else {
                "等待审批".to_string()
            };
            let start = timestamp_from_sql(&top.started_at).or(Some(fallback_upd));
            ("waiting_approval", det, start, fallback_upd)
        } else if let Some(top) = questions.first() {
            let start = timestamp_from_sql(&top.started_at).or(Some(fallback_upd));
            (
                "waiting_approval",
                "等待回答问题".to_string(),
                start,
                fallback_upd,
            )
        } else if let Some(top) = running_tools.first() {
            let tname_raw = if !top.body_name.is_empty() {
                &top.body_name
            } else {
                &top.body_display
            };
            let tname = sanitize_label(tname_raw, 24);
            let det = if tname.is_empty() {
                "执行工具".to_string()
            } else {
                format!("执行 {tname}")
            };
            let start = timestamp_from_sql(&top.started_at).or(Some(fallback_upd));
            ("running", det, start, fallback_upd)
        } else if !running_turns.is_empty()
            || (s.last_turn_state == "open" && (s.lease_live || s.updated_at_ms >= cutoff_ms))
        {
            let start = running_turns
                .first()
                .and_then(|r| timestamp_from_sql(&r.started_at))
                .or_else(|| epoch_ms_to_utc(s.last_turn_at_ms))
                .or(Some(fallback_upd));
            ("running", "思考中".to_string(), start, fallback_upd)
        } else if let Some(top) = completed_turns.first() {
            let comp_dt = if matches!(top.turn_completed_at, SqlValue::Null) {
                timestamp_from_sql(&top.completed_at)
            } else {
                timestamp_from_sql(&top.turn_completed_at)
            };
            if let Some(cdt) = comp_dt {
                let comp_ts =
                    cdt.timestamp() as f64 + f64::from(cdt.timestamp_subsec_nanos()) * 1e-9;
                let age = now_ts - comp_ts;
                if age >= 0.0 && age <= completed_ttl_seconds {
                    (
                        "completed",
                        "回合已完成".to_string(),
                        timestamp_from_sql(&top.started_at),
                        cdt,
                    )
                } else {
                    continue;
                }
            } else {
                continue;
            }
        } else {
            // c0a0eae invariant #1: NEVER synthesize `waiting("等待输入")` for live+settled sessions.
            continue;
        };

        let parent_ref = embedded_parents.get(&s.orca_session_id);
        activities.push(OrcaLiveActivity {
            orca_session_id: s.orca_session_id.clone(),
            agent_id: s.agent_id.clone(),
            native_session_id: s.native_session_ids.first().cloned().unwrap_or_default(),
            phase: phase.to_string(),
            detail,
            workspace_label: s.workspace_label.clone(),
            started_at,
            updated_at,
            owner_pid: s.owner_pid,
            parent_orca_session_id: parent_ref.map(|(p, _)| p.clone()),
            subagent_group_key: parent_ref.map(|(_, g)| g.clone()).unwrap_or_default(),
        });
    }
    activities
}

fn epoch_ms_to_utc(ms: i64) -> Option<DateTime<Utc>> {
    if ms <= 0 {
        return None;
    }
    DateTime::from_timestamp_millis(ms)
}

/// Dual-file (db + wal) signature-cached reader for `agent-session-domain.db`.
#[derive(Debug, Default)]
pub struct OrcaDiscoveryCache {
    user_data_dir: Option<PathBuf>,
    domain_sig: Option<SqliteCacheKey>,
    cached_index: OrcaSessionIndex,
}

impl OrcaDiscoveryCache {
    pub fn new(user_data_dir: Option<PathBuf>) -> Self {
        Self {
            user_data_dir,
            domain_sig: None,
            cached_index: OrcaSessionIndex::default(),
        }
    }

    pub fn clear(&mut self) {
        self.domain_sig = None;
        self.cached_index = OrcaSessionIndex::default();
    }

    pub fn refresh_index(&mut self) -> &mut OrcaSessionIndex {
        let Some(ref base) = self.user_data_dir else {
            self.clear();
            return &mut self.cached_index;
        };
        let domain_db = base.join("agent-session-domain.db");
        let sig = sqlite_cache_key(&domain_db);
        if sig.1 == 0 && sig.2 == 0 {
            self.clear();
            return &mut self.cached_index;
        }
        if self.domain_sig.as_ref() != Some(&sig) {
            let sessions = load_domain_sessions(&domain_db, &BTreeMap::new(), &BTreeMap::new());
            self.cached_index = OrcaSessionIndex::new(
                sessions,
                Some(base.clone()),
                Vec::new(),
                BTreeMap::new(),
                BTreeMap::new(),
            );
            self.domain_sig = Some(sig);
        }
        &mut self.cached_index
    }

    pub fn poll_live_activities(
        &mut self,
        now_utc: DateTime<Utc>,
        lookback_seconds: f64,
        completed_ttl_seconds: f64,
    ) -> Vec<OrcaLiveActivity> {
        let Some(base) = self.user_data_dir.clone() else {
            return Vec::new();
        };
        let domain_db = base.join("agent-session-domain.db");
        let index = self.refresh_index();
        poll_live_activities_from_db(
            &domain_db,
            index,
            now_utc,
            lookback_seconds,
            completed_ttl_seconds,
        )
    }
}
