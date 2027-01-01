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
use rusqlite::Connection;
use serde::{Deserialize, Serialize};

pub use crate::agent::orca_discovery_parse::{
    effective_activity_ms, load_domain_sessions, parse_session_row, parse_session_row_with_bots,
    try_load_domain_sessions, try_load_domain_sessions_on_conn, try_load_domain_sessions_with_bots,
    OrcaSessionInfo,
};
use crate::agent::orca_sqlite::{
    norm_path_key, open_sqlite_readonly, sanitize_label, sqlite_cache_key, timestamp_from_sql,
    try_query_journal_activity_rows, try_read_journal_subagent_links, SqliteCacheKey,
    SQLITE_RO_BUSY_TIMEOUT_MS,
};

/// Max transitional window (seconds) to show `lastTurn.state == "open"` without live journal work.
pub const ORCA_OPEN_WITHOUT_WORK_MAX_SECS: i64 = 120;

const GENERIC_APPROVAL_DETAILS: &[&str] = &["等待审批", "等待确认", "等待权限确认"];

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
        crate::small_sort::sort_by_key(&mut sessions, |s| (s.lease_live, s.updated_at_ms));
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

/// Fallible single-connection live activity poll (`c0a0eae` invariant #1 + D-35 bot isolation).
/// Propagates `SQLITE_BUSY` / query errors without mutating `index.embedded_subagent_parents`.
pub fn try_poll_live_activities_on_conn(
    conn: &Connection,
    index: &mut OrcaSessionIndex,
    now_utc: DateTime<Utc>,
    lookback_seconds: f64,
    completed_ttl_seconds: f64,
) -> rusqlite::Result<Vec<OrcaLiveActivity>> {
    let now_ts = now_utc.timestamp() as f64 + f64::from(now_utc.timestamp_subsec_nanos()) * 1e-9;
    let now_ms = (now_ts * 1000.0) as i64;
    let cutoff_ms = now_ms - (lookback_seconds * 1000.0) as i64;
    let open_without_work_cutoff_ms = now_ms - ORCA_OPEN_WITHOUT_WORK_MAX_SECS * 1000;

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
        .filter(|s| {
            !live_ids.contains(s.orca_session_id.as_str()) && effective_activity_ms(s) >= cutoff_ms
        })
        .collect();
    crate::small_sort::sort_by_key(&mut recent_other, |s| {
        std::cmp::Reverse(effective_activity_ms(s))
    });
    recent_other.truncate(128);

    let mut candidates = live_or_open;
    crate::small_sort::sort_by_key(&mut candidates, |s| {
        std::cmp::Reverse((
            s.lease_live,
            s.last_turn_state == "open",
            effective_activity_ms(s),
        ))
    });
    candidates.extend(recent_other);
    if candidates.is_empty() {
        return Ok(Vec::new());
    }

    let sids: Vec<String> = candidates
        .iter()
        .map(|s| s.orca_session_id.clone())
        .collect();
    let items_by_sid = try_query_journal_activity_rows(conn, &sids)?;
    let embedded_parents = try_read_journal_subagent_links(conn, &sids)?;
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

        let eff_ms = effective_activity_ms(s);
        let eff_dt: Option<DateTime<Utc>> = epoch_ms_to_utc(eff_ms);
        let live_work = !approvals.is_empty()
            || !questions.is_empty()
            || !running_tools.is_empty()
            || !running_turns.is_empty();
        let fallback_upd = if live_work && s.lease_live {
            now_utc
        } else {
            eff_dt.unwrap_or(now_utc)
        };
        let is_embedded_sub = embedded_parents.contains_key(&s.orca_session_id);
        let effective_is_bot = if is_embedded_sub {
            s.is_bot && !s.is_bot_ws_only
        } else {
            s.is_bot
        };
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
            let start = timestamp_from_sql(&top.started_at)
                .or(eff_dt)
                .or(Some(now_utc));
            ("waiting_approval", det, start, fallback_upd)
        } else if let Some(top) = questions.first() {
            let start = timestamp_from_sql(&top.started_at)
                .or(eff_dt)
                .or(Some(now_utc));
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
            let start = timestamp_from_sql(&top.started_at)
                .or(eff_dt)
                .or(Some(now_utc));
            ("running", det, start, fallback_upd)
        } else if !running_turns.is_empty()
            || (!effective_is_bot
                && s.last_turn_state == "open"
                && eff_ms > 0
                && eff_ms >= open_without_work_cutoff_ms)
        {
            let start = running_turns
                .first()
                .and_then(|r| timestamp_from_sql(&r.started_at))
                .or_else(|| epoch_ms_to_utc(s.last_turn_at_ms))
                .or(eff_dt)
                .or(Some(now_utc));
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
    Ok(activities)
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
    let Some(conn) = open_sqlite_readonly(domain_db, SQLITE_RO_BUSY_TIMEOUT_MS) else {
        return Vec::new();
    };
    try_poll_live_activities_on_conn(
        &conn,
        index,
        now_utc,
        lookback_seconds,
        completed_ttl_seconds,
    )
    .unwrap_or_default()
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
            if let Some(sessions) =
                try_load_domain_sessions(&domain_db, &BTreeMap::new(), &BTreeMap::new())
            {
                self.cached_index = OrcaSessionIndex::new(
                    sessions,
                    Some(base.clone()),
                    Vec::new(),
                    BTreeMap::new(),
                    BTreeMap::new(),
                );
                self.domain_sig = Some(sig);
            }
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

#[cfg(test)]
mod tests {
    use super::*;

    fn mk_info(sid: &str, eff_ms: i64) -> OrcaSessionInfo {
        OrcaSessionInfo {
            orca_session_id: sid.to_string(),
            agent_id: "codex".to_string(),
            native_session_ids: vec![format!("nat-{sid}")],
            lease_live: true,
            last_turn_state: "open".to_string(),
            last_turn_at_ms: eff_ms,
            updated_at_ms: eff_ms,
            ..Default::default()
        }
    }

    #[test]
    fn active_started_at_never_falls_back_to_unix_epoch() -> rusqlite::Result<()> {
        let now = DateTime::from_timestamp_millis(1_735_000_000_000).unwrap_or_else(Utc::now);
        let eff = DateTime::from_timestamp_millis(1_734_999_940_000).unwrap_or_else(Utc::now);
        let explicit = DateTime::from_timestamp_millis(1_734_999_970_000).unwrap_or_else(Utc::now);
        let conn = Connection::open_in_memory()?;
        conn.execute_batch(
            "CREATE TABLE journal_items (session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER, turn_completed_at INTEGER, payload_json TEXT, hidden INTEGER DEFAULT 0);
             INSERT INTO journal_items VALUES ('s-tool', 'tool-call', 'running', 1, NULL, '{\"body\":{\"name\":\"rg\"}}', 0);
             INSERT INTO journal_items VALUES ('s-appr', 'approval', 'pending', 1, NULL, '{\"body\":{\"displayName\":\"cargo\"}}', 0);
             INSERT INTO journal_items VALUES ('s-ques', 'question', 'pending', 1, NULL, '{\"body\":{}}', 0);
             INSERT INTO journal_items VALUES ('s-turn', 'turn', 'running', 1, NULL, '{\"body\":{}}', 0);
             INSERT INTO journal_items VALUES ('s-body', 'tool-call', 'running', 1, NULL, '{\"body\":{\"name\":\"rg\",\"startedAt\":1734999970000}}', 0);
             INSERT INTO journal_items VALUES ('s-eff', 'tool-call', 'running', 1, NULL, '{\"body\":{\"name\":\"rg\"}}', 0);",
        )?;
        let sessions = vec![
            mk_info("s-tool", 0),
            mk_info("s-appr", 0),
            mk_info("s-ques", 0),
            mk_info("s-turn", 0),
            mk_info("s-body", eff.timestamp_millis()),
            mk_info("s-eff", eff.timestamp_millis()),
        ];
        let mut idx =
            OrcaSessionIndex::new(sessions, None, Vec::new(), BTreeMap::new(), BTreeMap::new());
        let acts = try_poll_live_activities_on_conn(&conn, &mut idx, now, 180.0, 15.0)?;
        let by_id: BTreeMap<_, _> = acts
            .into_iter()
            .map(|a| (a.orca_session_id.clone(), a))
            .collect();
        for sid in ["s-tool", "s-appr", "s-ques", "s-turn"] {
            let a = &by_id[sid];
            assert_eq!(a.started_at, Some(now), "{sid}");
            assert_ne!(a.started_at, Some(DateTime::UNIX_EPOCH), "{sid}");
            assert_eq!(a.updated_at, now, "{sid}");
        }
        assert_eq!(by_id["s-body"].started_at, Some(explicit));
        assert_eq!(by_id["s-eff"].started_at, Some(eff));
        Ok(())
    }
}
