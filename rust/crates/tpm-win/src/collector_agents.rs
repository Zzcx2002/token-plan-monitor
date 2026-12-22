#![forbid(unsafe_code)]

//! Live 14-Agent + Orca strictly read-only detection extracted from `collector_live.rs`
//! so every module stays well under `600 LOC`.

use std::collections::{BTreeMap, HashSet};
use std::path::Path;

use chrono::{DateTime, Utc};
use tpm_core::agent::orca_discovery::load_domain_sessions;
use tpm_core::agent::orca_orchestration::load_orchestration_db;
use tpm_core::agent::{
    agent_display_label, group_agent_sessions, match_process, merge_orca_sessions,
    AgentActivitySnapshot, AgentCatalogEntry, AgentSession, ProcessSample, AGENT_CATALOG,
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
        let domain_db = data_dir.join("agent-session-domain.db");
        let orch_db = data_dir.join("orchestration.db");
        let empty_map = BTreeMap::new();
        let mut orca_sessions = Vec::new();
        if domain_db.is_file() {
            for info in load_domain_sessions(&domain_db, &empty_map, &empty_map) {
                let phase = if info.lease_slept_at_ms > 0 {
                    "idle"
                } else if info.lease_live {
                    "running"
                } else {
                    "waiting"
                };
                let label = agent_display_label(&info.agent_id, false);
                let detail = if phase == "waiting" {
                    "等待中"
                } else {
                    "运行中"
                };
                let skey = format!("orca:{}", info.orca_session_id);
                if let Ok(sess) = AgentSession::try_new(
                    &info.agent_id,
                    &label,
                    phase,
                    "orca",
                    &skey,
                    detail,
                    Some(now),
                    now,
                    None,
                    false,
                    None,
                    None,
                    "",
                    "",
                    &info.workspace_label,
                    Some(&info.orca_session_id),
                    None,
                ) {
                    orca_sessions.push(sess);
                }
            }
        }
        if orch_db.is_file() {
            let _orch = load_orchestration_db(&orch_db, now);
        }
        if !orca_sessions.is_empty() {
            let prev = BTreeMap::new();
            merge_orca_sessions(&orca_sessions, &prev, &mut merged);
        }
    }

    let snap = AgentActivitySnapshot {
        sessions: merged.into_values().collect(),
        ..AgentActivitySnapshot::default()
    };
    let groups = group_agent_sessions(Some(&snap), prefs.island_show_idle);
    let mut flat = Vec::new();
    let mut view_groups = Vec::new();
    for (idx, g) in groups.into_iter().enumerate() {
        let parent_phase = str_to_phase(g.display_phase(false));
        let (brand_id, status_text) = match g.parent.as_ref() {
            Some(p) => (p.agent_id.clone(), p.detail.clone()),
            None => (g.agent_id.clone(), String::new()),
        };
        let parent_row = AgentRowView {
            title: g.parent_title(false),
            brand_id,
            phase: parent_phase,
            status_text: status_text.clone(),
            is_subagent: false,
            is_last_child: false,
            elapsed_label: String::new(),
        };
        flat.push(parent_row.clone());
        let waiting_for_subagents = g.has_waiting_subagent();
        let sub_len = g.subagents.len();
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
