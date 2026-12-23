#![forbid(unsafe_code)]

//! Live 14-Agent + Orca strictly read-only detection (`orchestration.db` priority fusion
//! via `resolve_authoritative_orca_parent` + `merge_orca_sessions` + `group_agent_sessions`).

use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use tpm_core::agent::orca_discovery::{
    load_domain_sessions, poll_live_activities_from_db, OrcaSessionIndex,
};
use tpm_core::agent::orca_orchestration::load_orchestration_db;
use tpm_core::agent::{
    agent_display_label, group_agent_sessions, match_process, merge_orca_sessions,
    resolve_authoritative_orca_parent, AgentActivitySnapshot, AgentCatalogEntry, AgentSession,
    OrcaOrchestrationSnapshot, OrcaSessionInfo, ProcessSample, AGENT_CATALOG,
};
use tpm_core::schema::agents::AgentPreferences;
use tpm_core::sys_win::process_spi::SpiProcessSampler;

use crate::state::{AgentPhase, AgentRowView};
use crate::state_m3::AgentGroupView;

/// Build target executable names from `AGENT_CATALOG` (14 built-ins) + enabled `agents.json` custom rules.
pub fn build_candidate_exes(prefs: &AgentPreferences) -> HashSet<String> {
    let enabled: HashSet<&str> = prefs.enabled_agents.iter().map(String::as_str).collect();
    let mut out = HashSet::new();
    for entry in AGENT_CATALOG {
        if enabled.is_empty() || enabled.contains(entry.agent_id) {
            for &name in entry.process_names {
                let low = name.to_ascii_lowercase();
                out.insert(low.clone());
                if !low.ends_with(".exe") {
                    out.insert(format!("{low}.exe"));
                }
            }
        }
    }
    for custom in &prefs.custom_agents {
        let pat = custom.pattern.trim().to_ascii_lowercase();
        if !pat.is_empty() {
            out.insert(pat);
        }
    }
    out
}

/// Resolve the platform Orca `userData` directory matching `orca_sqlite.py:171-190`.
pub fn default_orca_user_data_dir() -> Option<PathBuf> {
    if let Some(env_dir) = std::env::var_os("ORCA_USER_DATA_DIR") {
        let s = env_dir.to_string_lossy();
        let trimmed = s.trim();
        if !trimmed.is_empty() {
            return Some(PathBuf::from(trimmed));
        }
    }
    #[cfg(windows)]
    {
        if let Some(appdata) = std::env::var_os("APPDATA") {
            let trimmed = appdata.to_string_lossy().trim().to_string();
            if !trimmed.is_empty() {
                return Some(PathBuf::from(trimmed).join("orca"));
            }
        }
        std::env::var_os("USERPROFILE").map(|h| {
            PathBuf::from(h)
                .join("AppData")
                .join("Roaming")
                .join("orca")
        })
    }
    #[cfg(not(windows))]
    {
        None
    }
}

/// Prefer `data_dir` when it directly contains Orca DBs (tests/overrides), otherwise OS default.
fn resolve_orca_db_dir(data_dir: &Path) -> Option<PathBuf> {
    if data_dir.join("agent-session-domain.db").is_file()
        || data_dir.join("orchestration.db").is_file()
    {
        return Some(data_dir.to_path_buf());
    }
    default_orca_user_data_dir()
}

/// Detect active agents using real `SpiProcessSampler`, `AGENT_CATALOG`, and strictly RO Orca SQLite.
pub fn collect_agent_views(
    data_dir: &Path,
    prefs: &AgentPreferences,
    spi: &mut SpiProcessSampler,
    now: DateTime<Utc>,
) -> (Vec<AgentRowView>, Vec<AgentGroupView>) {
    if !prefs.enabled {
        return (Vec::new(), Vec::new());
    }
    let candidates = build_candidate_exes(prefs);
    let enabled_set: HashSet<&str> = prefs.enabled_agents.iter().map(String::as_str).collect();
    let enabled_entries: Vec<&AgentCatalogEntry> = AGENT_CATALOG
        .iter()
        .filter(|e| enabled_set.is_empty() || enabled_set.contains(e.agent_id))
        .collect();
    let mut merged: BTreeMap<String, AgentSession> = BTreeMap::new();

    if let Ok(rows) = spi.poll(&candidates, Some(std::process::id())) {
        for r in rows {
            let sample = ProcessSample {
                pid: r.pid,
                ppid: r.ppid,
                cpu_percent: r.cpu_percent,
                comm: r.image_name.clone(),
                args: r.args.clone(),
            };
            if let Some(m) = match_process(&sample, &enabled_entries, &prefs.custom_agents) {
                let key = format!("{}:pid:{}", m.agent_id, r.pid);
                if let Ok(sess) = AgentSession::try_new(
                    &m.agent_id,
                    &m.label,
                    "running",
                    "process",
                    &key,
                    "运行中",
                    Some(now),
                    now,
                    Some(r.pid),
                    false,
                    None,
                    None,
                    "",
                    "",
                    "",
                    None,
                    None,
                ) {
                    merged.insert(key, sess);
                }
            }
        }
    }

    // Strictly read-only Orca DB discovery (`?mode=ro` + `PRAGMA query_only=ON`, zero text bodies).
    if prefs.monitor_orca_sessions {
        if let Some(orca_dir) = resolve_orca_db_dir(data_dir) {
            let domain_db = orca_dir.join("agent-session-domain.db");
            let orch_db = orca_dir.join("orchestration.db");
            let empty_map = BTreeMap::new();
            let infos = if domain_db.is_file() {
                load_domain_sessions(&domain_db, &empty_map, &empty_map)
            } else {
                Vec::new()
            };
            let orch = orch_db
                .is_file()
                .then(|| load_orchestration_db(&orch_db, now));
            if domain_db.is_file() && !infos.is_empty() {
                let mut idx = OrcaSessionIndex::new(
                    infos.clone(),
                    Some(orca_dir.clone()),
                    Vec::new(),
                    BTreeMap::new(),
                    BTreeMap::new(),
                );
                let live_acts =
                    poll_live_activities_from_db(&domain_db, &mut idx, now, 3600.0, 300.0);
                fuse_orca_infos_with_orchestration(&infos, orch.as_ref(), &mut merged, now);
                for act in live_acts {
                    let key = format!("orca:{}", act.orca_session_id);
                    if let Some(sess) = merged.get_mut(&key) {
                        sess.phase = act.phase;
                        if !act.detail.is_empty() {
                            sess.detail = act.detail;
                        }
                    }
                }
            } else {
                fuse_orca_infos_with_orchestration(&infos, orch.as_ref(), &mut merged, now);
            }
        }
    }

    build_agent_views(merged, prefs.island_show_idle)
}

/// Fuse Orca `OrcaSessionInfo` records with authoritative `orchestration.db` parent/child links.
pub(crate) fn fuse_orca_infos_with_orchestration(
    infos: &[OrcaSessionInfo],
    orch: Option<&OrcaOrchestrationSnapshot>,
    merged: &mut BTreeMap<String, AgentSession>,
    now: DateTime<Utc>,
) {
    let mut orca_sessions = Vec::with_capacity(infos.len());
    for info in infos {
        // Honor `extract_lease_meta`'s `c0a0eae` invariant #2 (`sleptAt` vs top-level `reopenedAt`):
        // if a session was slept and later reopened, `info.lease_live` is `true`.
        // Never synthesize `waiting` from inactive non-approval rows (invariant #1).
        let phase = if info.lease_live { "running" } else { "idle" };
        let label = agent_display_label(&info.agent_id, false);
        let detail = if phase == "running" {
            "运行中"
        } else {
            "空闲"
        };
        let auth = resolve_authoritative_orca_parent(
            Some(&info.orca_session_id),
            &info.agent_id,
            "",
            None,
            orch,
        );
        let parent_orca = auth.parent_orca_session_id.as_deref();
        let is_sub = parent_orca.is_some();
        let skey = format!("orca:{}", info.orca_session_id);
        if let Ok(sess) = AgentSession::try_new(
            &info.agent_id,
            &label,
            phase,
            "orca_session",
            &skey,
            detail,
            Some(now),
            now,
            None,
            is_sub,
            parent_orca,
            is_sub.then_some(info.orca_session_id.as_str()),
            &auth.role_hint,
            "orca",
            &info.workspace_label,
            Some(&info.orca_session_id),
            parent_orca,
        ) {
            orca_sessions.push(sess);
        }
    }
    if !orca_sessions.is_empty() {
        let prev = BTreeMap::new();
        merge_orca_sessions(&orca_sessions, &prev, merged);
    }
}

pub(crate) fn build_agent_views(
    merged: BTreeMap<String, AgentSession>,
    show_idle: bool,
) -> (Vec<AgentRowView>, Vec<AgentGroupView>) {
    let snap = AgentActivitySnapshot {
        sessions: merged.into_values().collect(),
        ..AgentActivitySnapshot::default()
    };
    let groups = group_agent_sessions(Some(&snap), show_idle);
    let mut flat = Vec::new();
    let mut view_groups = Vec::new();
    for (idx, g) in groups.into_iter().enumerate() {
        let parent_phase = str_to_phase(g.display_phase(false));
        let (brand_id, status_text) = match g.parent.as_ref() {
            Some(p) => (p.agent_id.clone(), p.detail.clone()),
            None => (g.agent_id.clone(), String::new()),
        };
        let sub_len = g.subagents.len();
        let parent_row = AgentRowView {
            title: g.parent_title(false),
            brand_id,
            phase: parent_phase,
            status_text: status_text.clone(),
            is_subagent: false,
            is_last_child: false,
            elapsed_label: String::new(),
            subagent_count: sub_len,
            subagent_kind: String::new(),
            elapsed_base_secs: None,
        };
        flat.push(parent_row.clone());
        let waiting_for_subagents = g.has_waiting_subagent();
        let subs: Vec<AgentRowView> = g
            .subagents
            .into_iter()
            .enumerate()
            .map(|(si, s)| AgentRowView {
                title: agent_display_label(&s.agent_id, true),
                brand_id: s.agent_id,
                phase: str_to_phase(&s.phase),
                status_text: s.detail,
                is_subagent: true,
                is_last_child: si + 1 == sub_len,
                elapsed_label: String::new(),
                subagent_count: 0,
                subagent_kind: String::new(),
                elapsed_base_secs: None,
            })
            .collect();
        view_groups.push(AgentGroupView {
            id: format!("grp-{idx}"),
            parent: parent_row,
            raw_status: status_text,
            waiting_for_subagents,
            subagents: subs,
        });
    }
    (flat, view_groups)
}

fn str_to_phase(s: &str) -> AgentPhase {
    match s {
        "running" => AgentPhase::Running,
        "waiting_approval" => AgentPhase::WaitingApproval,
        "waiting" => AgentPhase::Waiting,
        "completed" => AgentPhase::Completed,
        "error" => AgentPhase::Error,
        _ => AgentPhase::Idle,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tpm_core::agent::OrcaDispatchRecord;

    #[test]
    fn orchestration_db_links_subagent_under_creator_parent() {
        let now = Utc::now();
        let parent = OrcaSessionInfo {
            orca_session_id: "sess-parent".to_string(),
            agent_id: "claude_code".to_string(),
            lease_live: true,
            ..OrcaSessionInfo::default()
        };
        let child = OrcaSessionInfo {
            orca_session_id: "sess-child".to_string(),
            agent_id: "codex".to_string(),
            lease_live: true,
            ..OrcaSessionInfo::default()
        };
        let dispatch = OrcaDispatchRecord {
            task_id: "t1".to_string(),
            dispatch_id: "d1".to_string(),
            creator_orca_session_id: "sess-parent".to_string(),
            assignee_orca_session_id: "sess-child".to_string(),
            status: "dispatched".to_string(),
            ..OrcaDispatchRecord::default()
        };
        let orch = OrcaOrchestrationSnapshot::from_records(vec![dispatch], vec![], vec![]);
        let mut merged = BTreeMap::new();
        fuse_orca_infos_with_orchestration(&[parent, child], Some(&orch), &mut merged, now);
        let (_, groups) = build_agent_views(merged, true);
        assert_eq!(groups.len(), 1, "child must fuse beneath parent group");
        assert_eq!(groups[0].subagents.len(), 1);
        assert_eq!(groups[0].subagents[0].brand_id, "codex");
    }

    #[test]
    fn c0a0eae_reopened_session_stays_running_and_slept_is_idle() {
        let now = Utc::now();
        let reopened = OrcaSessionInfo {
            orca_session_id: "sess-reopened".to_string(),
            agent_id: "claude_code".to_string(),
            lease_slept_at_ms: 1_800_000_000_000,
            lease_live: true, // extract_lease_meta determined reopenedAt >= sleptAt
            ..OrcaSessionInfo::default()
        };
        let slept = OrcaSessionInfo {
            orca_session_id: "sess-slept".to_string(),
            agent_id: "codex".to_string(),
            lease_slept_at_ms: 1_900_000_000_000,
            lease_live: false,
            ..OrcaSessionInfo::default()
        };
        let mut merged = BTreeMap::new();
        fuse_orca_infos_with_orchestration(&[reopened, slept], None, &mut merged, now);
        assert_eq!(
            merged.get("orca:sess-reopened").map(|s| s.phase.as_str()),
            Some("running")
        );
        assert_eq!(
            merged.get("orca:sess-slept").map(|s| s.phase.as_str()),
            Some("idle")
        );
    }
}
