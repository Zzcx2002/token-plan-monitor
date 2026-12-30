#![forbid(unsafe_code)]

//! Wave R5-1 Lane A regression unit tests for `D-27` / `M-R5-1` (Orca dormant bot hiding).

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::PathBuf;

use crate::agent::orca_discovery::{
    effective_activity_ms, parse_session_row_with_bots, poll_live_activities_from_db,
    OrcaSessionIndex, OrcaSessionInfo,
};
use crate::agent::{
    load_profile_workspace_maps_with_bots, AgentActivitySnapshot, OrcaDispatchRecord,
    OrcaOrchestrationSnapshot,
};
use chrono::{Duration as ChronoDuration, Utc};
use rusqlite::Connection;

use super::{fuse_orca_infos_full, ORCA_COMPLETED_TTL_SECS, ORCA_LIVE_LOOKBACK_SECS};
use crate::runtime::collector_agent_signals::build_agent_bundle;

struct TmpDir(PathBuf);
impl TmpDir {
    fn new(tag: &str) -> Self {
        let p =
            std::env::temp_dir().join(format!("tpm-r5a-{tag}-{}", uuid::Uuid::new_v4().simple()));
        let _ = fs::create_dir_all(&p);
        Self(p)
    }
}
impl Drop for TmpDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn make_domain_db(
    dir: &TmpDir,
    session_id: &str,
    journal_rows: &[(&str, &str, i64, &str)],
) -> PathBuf {
    let db = dir.0.join("agent-session-domain.db");
    let conn = Connection::open(&db).unwrap_or_else(|e| panic!("open db: {e}"));
    conn.execute_batch(
        "CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT);
         CREATE TABLE journal_items (
             session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER,
             turn_completed_at TEXT, payload_json TEXT, hidden INTEGER NOT NULL DEFAULT 0,
             subagent_row TEXT, subagent_group_key TEXT, producer_parent_ref TEXT, producer_agent_id TEXT
         );
         CREATE TABLE journal_item_subagent_names (
             session_id TEXT, subagent_id TEXT, hidden INTEGER NOT NULL DEFAULT 0
         );",
    )
    .unwrap_or_else(|e| panic!("schema: {e}"));
    for (kind, ls, ord, comp_at) in journal_rows {
        let comp_opt = (!comp_at.is_empty()).then_some(*comp_at);
        conn.execute(
            "INSERT INTO journal_items (session_id, kind, lifecycle_state, ordinal, turn_completed_at, payload_json)
             VALUES (?1, ?2, ?3, ?4, ?5, '{}')",
            rusqlite::params![session_id, kind, ls, ord, comp_opt],
        )
        .unwrap_or_else(|e| panic!("insert journal: {e}"));
    }
    db
}

#[test]
fn live_settled_with_30s_lease_heartbeat_ages_out() {
    let now = Utc::now();
    let old_turn_ms = (now - ChronoDuration::seconds(3700)).timestamp_millis();
    let heartbeat_ms = (now - ChronoDuration::seconds(10)).timestamp_millis();
    let info = OrcaSessionInfo {
        orca_session_id: "sess-hb".to_string(),
        agent_id: "claude_code".to_string(),
        lease_live: true,
        last_turn_state: "settled".to_string(),
        last_turn_at_ms: old_turn_ms,
        updated_at_ms: heartbeat_ms,
        lease_last_renewed_at_ms: heartbeat_ms,
        ..OrcaSessionInfo::default()
    };
    assert_eq!(effective_activity_ms(&info), old_turn_ms);
    let mut merged = BTreeMap::new();
    fuse_orca_infos_full(
        &[info],
        &[],
        None,
        None,
        &[],
        &BTreeMap::new(),
        &mut merged,
        now,
    );
    let snap = AgentActivitySnapshot {
        sessions: merged.into_values().collect(),
        observed_at: Some(now),
    };
    let bundle = build_agent_bundle(&snap, None, true, now);
    assert!(bundle.overview_groups.is_empty());
    assert!(bundle.island_rows.is_empty());
}

#[test]
fn live_settled_no_turn_never_shows_as_recent_idle() {
    let now = Utc::now();
    let heartbeat_ms = (now - ChronoDuration::seconds(5)).timestamp_millis();
    let rec = serde_json::json!({
        "provider": "claude",
        "updatedAt": heartbeat_ms,
        "lastTurn": { "state": "settled" },
        "lease": { "claimStatus": "live", "lastRenewedAt": heartbeat_ms }
    });
    let info = parse_session_row_with_bots(
        "warm-shell",
        None,
        &rec.to_string(),
        &BTreeMap::new(),
        &BTreeMap::new(),
        &HashSet::new(),
    )
    .unwrap_or_else(|| panic!("parse failed"));
    assert_eq!(effective_activity_ms(&info), 0);
    let mut merged = BTreeMap::new();
    fuse_orca_infos_full(
        &[info],
        &[],
        None,
        None,
        &[],
        &BTreeMap::new(),
        &mut merged,
        now,
    );
    assert!(
        merged.is_empty(),
        "zero-turn warm-pool shell must be hidden"
    );
}

#[test]
fn live_open_long_turn_never_hidden() {
    let now = Utc::now();
    let started_ms = (now - ChronoDuration::seconds(900)).timestamp_millis();
    let heartbeat_ms = (now - ChronoDuration::seconds(5)).timestamp_millis();
    let info = OrcaSessionInfo {
        orca_session_id: "long-turn".to_string(),
        agent_id: "claude_code".to_string(),
        lease_live: true,
        last_turn_state: "open".to_string(),
        last_turn_at_ms: started_ms,
        updated_at_ms: heartbeat_ms,
        lease_last_renewed_at_ms: heartbeat_ms,
        ..OrcaSessionInfo::default()
    };
    let dir = TmpDir::new("long-turn");
    let db = make_domain_db(&dir, "long-turn", &[("turn", "running", 1, "")]);
    let mut idx = OrcaSessionIndex::new(
        vec![info.clone()],
        Some(dir.0.clone()),
        Vec::new(),
        BTreeMap::new(),
        BTreeMap::new(),
    );
    let acts = poll_live_activities_from_db(
        &db,
        &mut idx,
        now,
        ORCA_LIVE_LOOKBACK_SECS,
        ORCA_COMPLETED_TTL_SECS,
    );
    assert_eq!(acts.len(), 1);
    assert_eq!(acts[0].phase, "running");
    let act_refs: Vec<_> = acts.iter().collect();
    let mut merged = BTreeMap::new();
    fuse_orca_infos_full(
        &[info],
        &act_refs,
        Some(&idx),
        None,
        &[],
        &BTreeMap::new(),
        &mut merged,
        now,
    );
    let snap = AgentActivitySnapshot {
        sessions: merged.into_values().collect(),
        observed_at: Some(now),
    };
    let bundle = build_agent_bundle(&snap, None, false, now);
    assert_eq!(bundle.overview_groups.len(), 1);
    assert_eq!(bundle.island_rows.len(), 1);
}

#[test]
fn ghost_open_turn_without_live_work_hidden() {
    let now = Utc::now();
    let stale_ms = (now - ChronoDuration::seconds(180)).timestamp_millis();
    let heartbeat_ms = (now - ChronoDuration::seconds(5)).timestamp_millis();
    let info = OrcaSessionInfo {
        orca_session_id: "ghost-open".to_string(),
        agent_id: "claude_code".to_string(),
        lease_live: true,
        last_turn_state: "open".to_string(),
        last_turn_at_ms: stale_ms,
        updated_at_ms: heartbeat_ms,
        lease_last_renewed_at_ms: heartbeat_ms,
        is_bot: true,
        ..OrcaSessionInfo::default()
    };
    let dir = TmpDir::new("ghost-open");
    let db = make_domain_db(&dir, "ghost-open", &[]);
    let mut idx = OrcaSessionIndex::new(
        vec![info.clone()],
        Some(dir.0.clone()),
        Vec::new(),
        BTreeMap::new(),
        BTreeMap::new(),
    );
    let acts = poll_live_activities_from_db(
        &db,
        &mut idx,
        now,
        ORCA_LIVE_LOOKBACK_SECS,
        ORCA_COMPLETED_TTL_SECS,
    );
    assert!(
        acts.is_empty(),
        "ghost open turn past 120s must not synthesize running"
    );
    let mut merged = BTreeMap::new();
    fuse_orca_infos_full(
        &[info],
        &[],
        Some(&idx),
        None,
        &[],
        &BTreeMap::new(),
        &mut merged,
        now,
    );
    assert!(merged.is_empty(), "dormant bot must stay hidden");
}

#[test]
fn dormant_bot_open_turn_under_120s_without_live_work_hidden() {
    let now = Utc::now();
    let recent_ms = (now - ChronoDuration::seconds(30)).timestamp_millis();
    let info = OrcaSessionInfo {
        orca_session_id: "bot-open-30s".to_string(),
        agent_id: "claude_code".to_string(),
        lease_live: true,
        last_turn_state: "open".to_string(),
        last_turn_at_ms: recent_ms,
        updated_at_ms: recent_ms,
        lease_last_renewed_at_ms: recent_ms,
        is_bot: true,
        ..OrcaSessionInfo::default()
    };
    let dir = TmpDir::new("bot-open-30s");
    let db = make_domain_db(&dir, "bot-open-30s", &[]);
    let mut idx = OrcaSessionIndex::new(
        vec![info.clone()],
        Some(dir.0.clone()),
        Vec::new(),
        BTreeMap::new(),
        BTreeMap::new(),
    );
    let acts = poll_live_activities_from_db(
        &db,
        &mut idx,
        now,
        ORCA_LIVE_LOOKBACK_SECS,
        ORCA_COMPLETED_TTL_SECS,
    );
    assert!(
        acts.is_empty(),
        "dormant is_bot with open turn <120s and live_work==0 must not synthesize running"
    );
    let mut merged = BTreeMap::new();
    fuse_orca_infos_full(
        &[info],
        &[],
        Some(&idx),
        None,
        &[],
        &BTreeMap::new(),
        &mut merged,
        now,
    );
    assert!(
        merged.is_empty(),
        "dormant bot must stay hidden in collector"
    );

    // Positive control: is_bot with genuine live tool-call work remains visible.
    let active_dir = TmpDir::new("bot-active-tool");
    let active_info = OrcaSessionInfo {
        orca_session_id: "bot-active-tool".to_string(),
        agent_id: "claude_code".to_string(),
        lease_live: true,
        last_turn_state: "open".to_string(),
        last_turn_at_ms: recent_ms,
        updated_at_ms: now.timestamp_millis(),
        lease_last_renewed_at_ms: now.timestamp_millis(),
        is_bot: true,
        ..OrcaSessionInfo::default()
    };
    let active_db = make_domain_db(
        &active_dir,
        "bot-active-tool",
        &[("tool-call", "running", 1, "")],
    );
    let mut active_idx = OrcaSessionIndex::new(
        vec![active_info.clone()],
        Some(active_dir.0.clone()),
        Vec::new(),
        BTreeMap::new(),
        BTreeMap::new(),
    );
    let active_acts = poll_live_activities_from_db(
        &active_db,
        &mut active_idx,
        now,
        ORCA_LIVE_LOOKBACK_SECS,
        ORCA_COMPLETED_TTL_SECS,
    );
    assert_eq!(active_acts.len(), 1);
    assert_eq!(active_acts[0].phase, "running");
    let act_refs: Vec<_> = active_acts.iter().collect();
    let mut active_merged = BTreeMap::new();
    fuse_orca_infos_full(
        &[active_info],
        &act_refs,
        Some(&active_idx),
        None,
        &[],
        &BTreeMap::new(),
        &mut active_merged,
        now,
    );
    assert_eq!(
        active_merged.len(),
        1,
        "active bot with live_work > 0 stays visible"
    );
}

#[test]
fn completed_exits_after_15s_without_bouncing_to_idle_when_turn_stale() {
    let now = Utc::now();
    let stale_turn_ms = (now - ChronoDuration::seconds(3700)).timestamp_millis();
    let heartbeat_ms = (now - ChronoDuration::seconds(5)).timestamp_millis();
    let comp_dt = now - ChronoDuration::seconds(10);
    let comp_str = comp_dt.to_rfc3339();
    let info = OrcaSessionInfo {
        orca_session_id: "done-stale".to_string(),
        agent_id: "claude_code".to_string(),
        lease_live: true,
        last_turn_state: "settled".to_string(),
        last_turn_at_ms: stale_turn_ms,
        updated_at_ms: heartbeat_ms,
        lease_last_renewed_at_ms: heartbeat_ms,
        ..OrcaSessionInfo::default()
    };
    let dir = TmpDir::new("done-stale");
    let db = make_domain_db(&dir, "done-stale", &[("turn", "completed", 1, &comp_str)]);
    let mut idx = OrcaSessionIndex::new(
        vec![info.clone()],
        Some(dir.0.clone()),
        Vec::new(),
        BTreeMap::new(),
        BTreeMap::new(),
    );
    let acts_t10 = poll_live_activities_from_db(
        &db,
        &mut idx,
        now,
        ORCA_LIVE_LOOKBACK_SECS,
        ORCA_COMPLETED_TTL_SECS,
    );
    assert_eq!(acts_t10.len(), 1);
    assert_eq!(acts_t10[0].phase, "completed");

    let later = now + ChronoDuration::seconds(6);
    let acts_t16 = poll_live_activities_from_db(
        &db,
        &mut idx,
        later,
        ORCA_LIVE_LOOKBACK_SECS,
        ORCA_COMPLETED_TTL_SECS,
    );
    assert!(acts_t16.is_empty(), "completed must expire after 15s TTL");
    let mut merged = BTreeMap::new();
    fuse_orca_infos_full(
        &[info],
        &[],
        Some(&idx),
        None,
        &[],
        &BTreeMap::new(),
        &mut merged,
        later,
    );
    let snap = AgentActivitySnapshot {
        sessions: merged.into_values().collect(),
        observed_at: Some(later),
    };
    let bundle = build_agent_bundle(&snap, None, true, later);
    assert!(
        bundle.overview_groups.is_empty(),
        "stale turn must exit cleanly without bouncing to idle"
    );
    assert!(bundle.island_rows.is_empty());
}

#[test]
fn stale_dispatched_and_stuck_working_presence_do_not_keep_parent_waiting() {
    let now = Utc::now();
    let stale_ms = (now - ChronoDuration::seconds(3700)).timestamp_millis();
    let parent = OrcaSessionInfo {
        orca_session_id: "bot-parent".to_string(),
        agent_id: "claude_code".to_string(),
        lease_live: true,
        is_bot: true,
        last_turn_at_ms: stale_ms,
        updated_at_ms: now.timestamp_millis(),
        lease_last_renewed_at_ms: now.timestamp_millis(),
        ..OrcaSessionInfo::default()
    };
    let stale_dispatch = OrcaDispatchRecord {
        dispatch_id: "d-stale".to_string(),
        creator_orca_session_id: "bot-parent".to_string(),
        assignee_orca_session_id: "c-stale".to_string(),
        status: "dispatched".to_string(),
        dispatched_at_ms: stale_ms,
        last_heartbeat_at_ms: stale_ms,
        presence: "working".to_string(),
        ..OrcaDispatchRecord::default()
    };
    let zero_ts_orphan = OrcaDispatchRecord {
        dispatch_id: "d-zero".to_string(),
        creator_orca_session_id: "bot-parent".to_string(),
        assignee_orca_session_id: "c-zero".to_string(),
        status: "dispatched".to_string(),
        ..OrcaDispatchRecord::default()
    };
    assert!(!zero_ts_orphan.is_active_at(now.timestamp_millis()));
    let stuck_presence = OrcaDispatchRecord {
        dispatch_id: "d-stuck".to_string(),
        creator_orca_session_id: "bot-parent".to_string(),
        assignee_orca_session_id: "c-stuck".to_string(),
        status: String::new(),
        worker_state: String::new(),
        presence: "working".to_string(),
        dispatched_at_ms: now.timestamp_millis(),
        last_heartbeat_at_ms: now.timestamp_millis(),
        ..OrcaDispatchRecord::default()
    };
    assert!(!stuck_presence.is_active());
    let orch = OrcaOrchestrationSnapshot::from_records(
        vec![stale_dispatch, zero_ts_orphan, stuck_presence],
        vec![],
        vec![],
    );
    assert!(!orch.has_active_or_grace_children("bot-parent", now, 30.0));

    let mut merged = BTreeMap::new();
    fuse_orca_infos_full(
        &[parent],
        &[],
        None,
        Some(&orch),
        &[],
        &BTreeMap::new(),
        &mut merged,
        now,
    );
    assert!(merged.is_empty(), "parent bot must not stay waiting");

    // Also verify `bot_folder_ws_ids` exported by `orca_profile.rs` marks bot sessions.
    let dir = TmpDir::new("bot-ws");
    let pdb = dir.0.join("profile-state.db");
    let conn = Connection::open(&pdb).unwrap_or_else(|e| panic!("open pdb: {e}"));
    conn.execute_batch(
        "CREATE TABLE profile_state_documents (domain TEXT PRIMARY KEY, payload TEXT);",
    )
    .unwrap_or_else(|e| panic!("pdb schema: {e}"));
    let bots = serde_json::json!([{ "name": "PM Bot", "folderWorkspaceId": "fw-bot-1" }]);
    conn.execute(
        "INSERT INTO profile_state_documents VALUES ('bots', ?1)",
        [bots.to_string()],
    )
    .unwrap_or_else(|e| panic!("insert bots: {e}"));
    drop(conn);
    let pmaps = load_profile_workspace_maps_with_bots(&pdb);
    assert!(pmaps.bot_folder_ws_ids.contains("folder:fw-bot-1"));
    let rec = serde_json::json!({
        "provider": "claude",
        "location": { "workspaceId": "folder:fw-bot-1" },
        "lease": { "claimStatus": "live" }
    });
    let bot_info = parse_session_row_with_bots(
        "plain-sid",
        None,
        &rec.to_string(),
        &pmaps.folder_labels,
        &pmaps.worktree_labels,
        &pmaps.bot_folder_ws_ids,
    )
    .unwrap_or_else(|| panic!("parse bot"));
    assert!(bot_info.is_bot);
}
