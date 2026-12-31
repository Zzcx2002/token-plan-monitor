#![forbid(unsafe_code)]

//! Thin orchestration facade coordinating:
//! - `collector_orca_agents`: Orca SQLite domain/profile/orchestration fusion (`c0a0eae` #1–#5)
//! - `collector_agent_signals`: `agent-state/*.json` Hook reader, persistent
//!   `ProcessActivityTracker` + `merge_agent_signals`, layered `idle` tiering, and view projection.

use std::collections::{BTreeMap, HashMap};
use std::path::Path;

use crate::agent::{AgentSession, ProcessSample};
use crate::runtime::proc_platform::ProcessRow;
use crate::schema::agents::AgentPreferences;
use chrono::{DateTime, Utc};

use crate::runtime::collector::collector_perf::OrcaSqliteCache;
use crate::runtime::collector_agent_signals::read_hook_sessions_retained;
pub(crate) use crate::runtime::collector_agent_signals::{AgentSignalState, CollectedAgentBundle};
pub use crate::runtime::collector_orca_agents::build_candidate_exes;
use crate::runtime::collector_orca_agents::{
    fuse_orca_infos_with_remotes, is_agent_enabled, resolve_orca_db_dir,
};
use crate::runtime::collector_orca_remote::build_agent_bundle_with_remotes;

#[inline(never)]
pub(crate) fn collect_agent_bundle_cached(
    data_dir: &Path,
    prefs: &AgentPreferences,
    spi_rows: &[ProcessRow],
    orca_cache: &mut OrcaSqliteCache,
    signal_state: &mut AgentSignalState,
    now: DateTime<Utc>,
) -> CollectedAgentBundle {
    if !prefs.enabled {
        signal_state.prev_snapshot = None;
        signal_state.last_good_hook_by_file.clear();
        return CollectedAgentBundle {
            summary_pill_text: "空闲".to_string(),
            summary_pill_tone: "muted".to_string(),
            ..CollectedAgentBundle::default()
        };
    }

    let samples: Vec<ProcessSample> = spi_rows
        .iter()
        .map(|r| ProcessSample {
            pid: r.pid,
            ppid: r.ppid,
            cpu_percent: r.cpu_percent,
            comm: r.image_name.clone(),
            args: r.args.clone(),
        })
        .collect();

    // 1. Two-sample EMA process tracker (never emits synthetic `waiting`).
    let (proc_sessions, alive_pids) = signal_state.tracker.evaluate(&samples, prefs, now);
    let alive_opt = (!samples.is_empty()).then_some(&alive_pids);

    // 2. Strictly read-only Hook state files (`<data_dir>/agent-state/*.json`).
    let hook_dir = data_dir.join("agent-state");
    let hook_sessions: Vec<AgentSession> = read_hook_sessions_retained(
        &hook_dir,
        alive_opt,
        now,
        &mut signal_state.last_good_hook_by_file,
    )
    .into_iter()
    .filter(|s| is_agent_enabled(&prefs.enabled_agents, &s.agent_id))
    .collect();

    // 3. Strictly read-only Orca DB discovery + orchestration fusion (`180s` / `15s` TTL).
    let mut orca_merged: BTreeMap<String, AgentSession> = BTreeMap::new();
    let mut remote_hosts: HashMap<String, String> = HashMap::new();
    if prefs.monitor_orca_sessions {
        if let Some(orca_dir) = resolve_orca_db_dir(data_dir) {
            orca_cache.refresh_domain(&orca_dir, now);
            orca_cache.refresh_orchestration(&orca_dir, now);
            orca_cache.prune_orch_at(now);
            let infos = orca_cache.domain_infos();
            let live_acts = orca_cache.live_activities(now);
            let orca_idx = orca_cache.session_index();
            let orch = orca_cache.orch_snapshot();
            let prev_map = signal_state.prev_by_key();
            fuse_orca_infos_with_remotes(
                infos,
                &live_acts,
                orca_idx,
                orch,
                &prefs.enabled_agents,
                &prev_map,
                &mut orca_merged,
                &mut remote_hosts,
                now,
            );
        }
    }
    let mut log_sessions: Vec<AgentSession> = orca_merged.into_values().collect();
    // 3b. Read-only Stage 1A / dsh / Stage 1B log watchers (zero threads/timers).
    let lw_out = signal_state.log_watchers.poll(
        &crate::agent::log_watchers::LogWatcherRoots::default_for_host(),
        &prefs.enabled_agents,
        alive_opt,
        now,
    );
    log_sessions.extend(lw_out.sessions);

    // 4. Fuse all signals through `activity_fsm::merge_agent_signals` with persistent prev state.
    let merged_snap =
        signal_state.commit(&hook_sessions, &proc_sessions, &log_sessions, prefs, now);

    // 5. Build Overview (`include_idle=true`) and Island (`island_show_idle`) separately.
    build_agent_bundle_with_remotes(
        &merged_snap,
        alive_opt,
        prefs.island_show_idle,
        &remote_hosts,
        now,
    )
}

#[inline(never)]
pub(crate) fn sync_and_collect_agents(
    data_dir: &Path,
    prefs: &AgentPreferences,
    spi_rows: &[ProcessRow],
    orca_cache: &mut OrcaSqliteCache,
    signal_state: &mut AgentSignalState,
    base: &mut crate::runtime::state::ViewState,
    now: DateTime<Utc>,
) -> CollectedAgentBundle {
    base.agent_enabled = prefs.enabled;
    base.agent_show_island = prefs.show_floating_island;
    base.agent_show_on_card = prefs.show_on_card;
    base.agent_island_show_idle = prefs.island_show_idle;
    let bundle =
        collect_agent_bundle_cached(data_dir, prefs, spi_rows, orca_cache, signal_state, now);
    base.agents = bundle.island_rows.clone();
    bundle
}

/// Convenience wrapper returning `(island_rows, overview_groups)` for existing callers/tests.
#[cfg(test)]
pub(crate) fn collect_agent_views_cached(
    data_dir: &Path,
    prefs: &AgentPreferences,
    spi_rows: &[ProcessRow],
    orca_cache: &mut OrcaSqliteCache,
    now: DateTime<Utc>,
) -> (
    Vec<crate::runtime::state::AgentRowView>,
    Vec<crate::runtime::state_m3::AgentGroupView>,
) {
    let mut sig = AgentSignalState::new();
    let bundle = collect_agent_bundle_cached(data_dir, prefs, spi_rows, orca_cache, &mut sig, now);
    (bundle.island_rows, bundle.overview_groups)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::agent::{
        agent_summary_pill, session_status_text, AgentActivitySnapshot, OrcaDispatchRecord,
        OrcaLiveActivity, OrcaOrchestrationSnapshot, OrcaSessionIndex, OrcaSessionInfo,
    };
    use crate::runtime::collector_agent_signals::build_agent_bundle;
    use crate::runtime::collector_agent_signals::{
        build_agent_views_from_snapshot, filter_idle_sessions, HOOK_COMPLETED_TTL_SECS,
        HOOK_RUNNING_TTL_SECS, HOOK_STANDBY_WAITING_TTL_SECS, HOOK_WAITING_TTL_SECS,
    };
    use crate::runtime::collector_orca_agents::fuse_orca_infos_full;
    use crate::runtime::collector_orca_agents::{
        ORCA_COMPLETED_TTL_SECS, ORCA_LIVE_LOOKBACK_SECS, ORCA_PARENT_GRACE_SECS,
    };
    use crate::runtime::state::AgentPhase;
    use chrono::Duration as ChronoDuration;
    use std::fs;

    struct TmpDir(std::path::PathBuf);
    impl TmpDir {
        fn new(tag: &str) -> Self {
            let p = std::env::temp_dir()
                .join(format!("tpm-r4b-{tag}-{}", uuid::Uuid::new_v4().simple()));
            let _ = fs::create_dir_all(&p);
            Self(p)
        }
    }
    impl Drop for TmpDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn orchestration_db_links_subagent_under_creator_parent() {
        let now = Utc::now();
        let parent = OrcaSessionInfo {
            orca_session_id: "sess-parent".to_string(),
            agent_id: "claude_code".to_string(),
            lease_live: true,
            updated_at_ms: now.timestamp_millis(),
            ..OrcaSessionInfo::default()
        };
        let child = OrcaSessionInfo {
            orca_session_id: "sess-child".to_string(),
            agent_id: "codex".to_string(),
            lease_live: true,
            updated_at_ms: now.timestamp_millis(),
            ..OrcaSessionInfo::default()
        };
        let dispatch = OrcaDispatchRecord {
            task_id: "t1".to_string(),
            dispatch_id: "d1".to_string(),
            creator_orca_session_id: "sess-parent".to_string(),
            assignee_orca_session_id: "sess-child".to_string(),
            status: "dispatched".to_string(),
            dispatched_at_ms: now.timestamp_millis(),
            ..OrcaDispatchRecord::default()
        };
        let orch = OrcaOrchestrationSnapshot::from_records(vec![dispatch], vec![], vec![]);
        let mut merged = BTreeMap::new();
        fuse_orca_infos_full(
            &[parent, child],
            &[],
            None,
            Some(&orch),
            &[],
            &BTreeMap::new(),
            &mut merged,
            now,
        );
        let snap = AgentActivitySnapshot {
            sessions: merged.into_values().collect(),
            observed_at: Some(now),
        };
        let (_, groups) = build_agent_views_from_snapshot(&snap, true, now);
        assert_eq!(groups.len(), 1, "child must fuse beneath parent group");
        assert_eq!(groups[0].subagents.len(), 1);
        assert_eq!(groups[0].subagents[0].brand_id, "codex");
        // Invariant #5: parent coordinator stays `waiting("等待子任务")`.
        assert_eq!(groups[0].parent.phase, AgentPhase::Waiting);
        assert_eq!(groups[0].parent.status_text, "等待子任务");
    }

    #[test]
    fn c0a0eae_inv1_lease_live_never_synthesizes_running_and_slept_dropped() {
        let now = Utc::now();
        let reopened = OrcaSessionInfo {
            orca_session_id: "sess-reopened".to_string(),
            agent_id: "claude_code".to_string(),
            lease_slept_at_ms: 1_800_000_000_000,
            lease_live: true, // reopenedAt >= sleptAt
            updated_at_ms: (now - ChronoDuration::seconds(300)).timestamp_millis(),
            ..OrcaSessionInfo::default()
        };
        let slept = OrcaSessionInfo {
            orca_session_id: "sess-slept".to_string(),
            agent_id: "codex".to_string(),
            lease_slept_at_ms: 1_900_000_000_000,
            lease_live: false,
            updated_at_ms: now.timestamp_millis(),
            ..OrcaSessionInfo::default()
        };
        let released = OrcaSessionInfo {
            orca_session_id: "sess-released".to_string(),
            agent_id: "gemini_cli".to_string(),
            lease_live: false,
            lease_claim_status: "released".to_string(),
            updated_at_ms: now.timestamp_millis(),
            ..OrcaSessionInfo::default()
        };
        let mut merged = BTreeMap::new();
        fuse_orca_infos_full(
            &[reopened, slept, released],
            &[],
            None,
            None,
            &[],
            &BTreeMap::new(),
            &mut merged,
            now,
        );
        let Some(s_reopened) = merged.get("orca:claude_code:sess-reopened") else {
            panic!("reopened kept as idle");
        };
        assert_eq!(
            s_reopened.phase, "idle",
            "lease_live must NOT synthesize running"
        );
        assert_eq!(session_status_text(s_reopened, false, false), "等待中");
        assert!(!merged.contains_key("orca:codex:sess-slept"));
        assert!(!merged.contains_key("orca:gemini_cli:sess-released"));

        // Layered idle visibility check: `updated_at == now - 300s`.
        let snap = AgentActivitySnapshot {
            sessions: merged.into_values().collect(),
            observed_at: Some(now),
        };
        let ov_bundle = build_agent_bundle(&snap, None, false, now);
        assert!(
            ov_bundle.island_rows.is_empty(),
            "island_show_idle=false must hide 300s idle row"
        );
        assert_eq!(ov_bundle.overview_groups.len(), 1);
        assert_eq!(ov_bundle.overview_groups[0].parent.phase, AgentPhase::Idle);
        assert_eq!(ov_bundle.overview_groups[0].parent.status_text, "等待中");
        assert_eq!(ov_bundle.summary_pill_text, "空闲");
    }

    #[test]
    fn ttl_constants_and_embedded_subagent_parents_and_summary_pill() {
        assert_eq!(ORCA_LIVE_LOOKBACK_SECS, 180.0);
        assert_eq!(ORCA_COMPLETED_TTL_SECS, 15.0);
        assert_eq!(ORCA_PARENT_GRACE_SECS, 30.0);
        assert_eq!(HOOK_RUNNING_TTL_SECS, 120.0);
        assert_eq!(HOOK_COMPLETED_TTL_SECS, 12.0);
        assert_eq!(HOOK_STANDBY_WAITING_TTL_SECS, 300.0);
        assert_eq!(HOOK_WAITING_TTL_SECS, 600.0);

        let now = Utc::now();
        let mut embedded = BTreeMap::new();
        embedded.insert(
            "child-1".to_string(),
            ("parent-1".to_string(), "Explore".to_string()),
        );
        let parent = OrcaSessionInfo {
            orca_session_id: "parent-1".to_string(),
            agent_id: "claude_code".to_string(),
            workspace_label: "bot-ws".to_string(),
            lease_live: true,
            updated_at_ms: now.timestamp_millis(),
            ..OrcaSessionInfo::default()
        };
        let child = OrcaSessionInfo {
            orca_session_id: "child-1".to_string(),
            agent_id: "codex".to_string(),
            lease_live: true,
            updated_at_ms: now.timestamp_millis(),
            ..OrcaSessionInfo::default()
        };
        let idx = OrcaSessionIndex::new(
            vec![parent.clone(), child.clone()],
            None,
            Vec::new(),
            BTreeMap::new(),
            embedded,
        );
        let child_act = OrcaLiveActivity {
            orca_session_id: "child-1".to_string(),
            agent_id: "codex".to_string(),
            native_session_id: String::new(),
            phase: "running".to_string(),
            detail: "执行 rg".to_string(),
            workspace_label: String::new(),
            started_at: Some(now - ChronoDuration::seconds(10)),
            updated_at: now,
            owner_pid: Some(4242),
            parent_orca_session_id: None,
            subagent_group_key: String::new(),
        };
        let mut merged = BTreeMap::new();
        fuse_orca_infos_full(
            &[parent, child],
            &[&child_act],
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
        let (_, groups) = build_agent_views_from_snapshot(&snap, true, now);
        assert_eq!(groups.len(), 1);
        assert!(groups[0].parent.title.contains("bot-ws"));
        assert_eq!(groups[0].parent.phase, AgentPhase::Waiting);
        assert_eq!(groups[0].parent.status_text, "等待子任务");
        assert_eq!(groups[0].subagents.len(), 1);
        assert_eq!(groups[0].subagents[0].subagent_kind, "探索");
        assert!(groups[0].subagents[0].is_orca);
        let (pill, tone) = agent_summary_pill(Some(&snap));
        assert_eq!(pill, "1 个子代理活跃");
        assert_eq!(tone, "subagent");
    }

    #[test]
    fn idle_cap_1h_10_rows_and_hook_enabled_filter() {
        let now = Utc::now();
        let mut sessions = Vec::new();
        for i in 0..15i64 {
            if let Ok(s) = AgentSession::try_new(
                "claude_code",
                "Claude Code",
                "idle",
                "orca_session",
                format!("orca:claude_code:s-{i}"),
                "等待中",
                None,
                now - ChronoDuration::seconds(i * 60),
                None,
                false,
                None,
                None,
                "",
                "orca",
                "",
                Some(&format!("s-{i}")),
                None,
            ) {
                sessions.push(s);
            }
        }
        // Add one stale idle (> 1h).
        if let Ok(s) = AgentSession::try_new(
            "codex",
            "Codex",
            "idle",
            "orca_session",
            "orca:codex:stale",
            "等待中",
            None,
            now - ChronoDuration::seconds(3700),
            None,
            false,
            None,
            None,
            "",
            "orca",
            "",
            Some("stale"),
            None,
        ) {
            sessions.push(s);
        }
        let snap = AgentActivitySnapshot {
            sessions,
            observed_at: Some(now),
        };
        let filtered = filter_idle_sessions(&snap, None, now, true);
        assert_eq!(filtered.sessions.len(), 10);
        assert!(filtered
            .sessions
            .iter()
            .all(|s| s.orca_session_id.as_deref() != Some("stale")));

        // Hook file + enabled_agents filter.
        let dir = TmpDir::new("hook-filter");
        let state_dir = dir.0.join("agent-state");
        let _ = fs::create_dir_all(&state_dir);
        let doc = serde_json::json!({
            "schema_version": 1,
            "agent_id": "codex",
            "session_id": "h1",
            "phase": "running",
            "source": "hook",
            "detail": "执行 cargo test",
            "pid": null,
            "started_at": now.to_rfc3339(),
            "updated_at": now.to_rfc3339(),
        });
        let _ = fs::write(state_dir.join("codex__h1__abc.json"), doc.to_string());
        let mut cache = OrcaSqliteCache::new();
        let mut sig = AgentSignalState::new();
        let mut prefs = AgentPreferences {
            enabled: true,
            enabled_agents: vec!["claude_code".to_string()],
            ..AgentPreferences::default()
        };
        let b1 = collect_agent_bundle_cached(&dir.0, &prefs, &[], &mut cache, &mut sig, now);
        assert!(b1.overview_groups.is_empty(), "codex filtered out");
        prefs.enabled_agents = vec!["codex".to_string()];
        let b2 = collect_agent_bundle_cached(&dir.0, &prefs, &[], &mut cache, &mut sig, now);
        assert_eq!(b2.overview_groups.len(), 1);
        assert_eq!(b2.overview_groups[0].parent.source, "hook");
    }

    #[test]
    fn tracker_and_completed_ttl_do_not_bounce_to_running() {
        let now = Utc::now();
        let mut cache = OrcaSqliteCache::new();
        let act = OrcaLiveActivity {
            orca_session_id: "c1".to_string(),
            agent_id: "claude_code".to_string(),
            native_session_id: String::new(),
            phase: "completed".to_string(),
            detail: "已完成".to_string(),
            workspace_label: String::new(),
            started_at: Some(now - ChronoDuration::seconds(30)),
            updated_at: now - ChronoDuration::seconds(10),
            owner_pid: None,
            parent_orca_session_id: None,
            subagent_group_key: String::new(),
        };
        cache.set_live_acts_for_test(vec![act]);
        assert_eq!(cache.live_activities(now).len(), 1);
        // After 15s (e.g. +6s => 16s age), completed must drop directly.
        assert!(cache
            .live_activities(now + ChronoDuration::seconds(6))
            .is_empty());

        // Non-completed activity past 180s lookback also expires.
        let run_act = OrcaLiveActivity {
            orca_session_id: "r1".to_string(),
            agent_id: "claude_code".to_string(),
            native_session_id: String::new(),
            phase: "running".to_string(),
            detail: "思考中".to_string(),
            workspace_label: String::new(),
            started_at: Some(now - ChronoDuration::seconds(200)),
            updated_at: now - ChronoDuration::seconds(181),
            owner_pid: None,
            parent_orca_session_id: None,
            subagent_group_key: String::new(),
        };
        cache.set_live_acts_for_test(vec![run_act]);
        assert!(cache.live_activities(now).is_empty());
    }

    #[test]
    fn folder_workspace_map_loaded_from_profile_db_and_tracker_fsm_dwell() {
        let dir = TmpDir::new("profile-folder");
        let prof_dir = dir.0.join("profiles").join("local-default");
        let _ = fs::create_dir_all(&prof_dir);
        let idx_json = serde_json::json!({ "activeProfileId": "local-default" });
        let _ = fs::write(dir.0.join("orca-profile-index.json"), idx_json.to_string());
        let pdb = prof_dir.join("profile-state.db");
        let Ok(conn) = rusqlite::Connection::open(&pdb) else {
            panic!("open profile db");
        };
        assert!(conn
            .execute_batch(
                "CREATE TABLE profile_state_documents (domain TEXT PRIMARY KEY, payload TEXT);",
            )
            .is_ok());
        let folders = serde_json::json!([
            { "id": "fw-1", "name": "Elkhorn Bot", "folderPath": "C:/ws/elkhorn" }
        ]);
        assert!(conn
            .execute(
                "INSERT INTO profile_state_documents VALUES ('folderWorkspaces', ?1)",
                [folders.to_string()],
            )
            .is_ok());
        drop(conn);

        let profile_maps = crate::runtime::collector_orca_agents::load_orca_profile_maps(&dir.0);
        assert_eq!(
            profile_maps
                .folder_labels
                .get("folder:fw-1")
                .map(String::as_str),
            Some("Elkhorn Bot")
        );

        // Verify `ProcessActivityTracker` + `activity_fsm` 8s dwell / 2.5s exit grace / 3s cooldown.
        assert_eq!(crate::agent::PIDLESS_COMPLETED_PROC_COOLDOWN_SECONDS, 3.0);
        let mut sig = AgentSignalState::new();
        assert_eq!(sig.merge_cfg.completed_dwell_seconds, 8.0);
        assert_eq!(sig.merge_cfg.exit_grace_seconds, 2.5);
        let prefs = AgentPreferences {
            enabled: true,
            enabled_agents: vec!["claude_code".to_string()],
            ..AgentPreferences::default()
        };
        let t0 = Utc::now();
        let active_proc = ProcessSample {
            pid: 9001,
            ppid: 1,
            cpu_percent: 25.0,
            comm: "claude.exe".to_string(),
            args: "claude".to_string(),
        };
        // Two samples activate EMA process tracker.
        let _ = sig
            .tracker
            .evaluate(std::slice::from_ref(&active_proc), &prefs, t0);
        let (p2, _) = sig
            .tracker
            .evaluate(&[active_proc], &prefs, t0 + ChronoDuration::seconds(1));
        assert_eq!(p2.len(), 1);
        let snap1 = sig.commit(&[], &p2, &[], &prefs, t0 + ChronoDuration::seconds(1));
        assert_eq!(snap1.sessions[0].phase, "running");

        // Disappear at t+10s (> 8s run) -> enters `completed` dwell (not immediately dropped).
        let snap2 = sig.commit(&[], &[], &[], &prefs, t0 + ChronoDuration::seconds(10));
        assert_eq!(snap2.sessions.len(), 1);
        assert_eq!(snap2.sessions[0].phase, "completed");
        // Within 8s completed_dwell -> stays `completed`, never bounces to `running`/`waiting`.
        let snap3 = sig.commit(&[], &[], &[], &prefs, t0 + ChronoDuration::seconds(13));
        assert_eq!(snap3.sessions.len(), 1);
        assert_eq!(snap3.sessions[0].phase, "completed");
        // Past 8s completed_dwell -> dropped cleanly.
        let snap4 = sig.commit(&[], &[], &[], &prefs, t0 + ChronoDuration::seconds(19));
        assert!(snap4.sessions.is_empty());
    }
}
