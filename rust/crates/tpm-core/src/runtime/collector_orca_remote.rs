#![forbid(unsafe_code)]

//! Synthesis helper projecting cross-host Orca `remote_dispatches` into PID-less
//! `AgentSession` rows and a fresh per-cycle `HashMap<session_key, sanitized_host>` side map.
//!
//! Strictly honors the 5 Option A invariants:
//! - Session keys use `REMOTE_SESSION_KEY_PREFIX` (`"orca_remote:<dispatch_id>"`).
//! - Side map is built fresh per cycle and keyed strictly by the child's unique `session_key`
//!   (NEVER by `creator_orca_session_id` or `agent_id`), so local Bot parents stay `None`.
//! - Host strings pass through single-point `sanitize_remote_host`.
//! - `AgentSession` struct and 15-element `structural_key()` remain completely unchanged.

use std::collections::{BTreeMap, HashMap, HashSet};

use chrono::{DateTime, Utc};

use crate::agent::{
    agent_display_label, agent_summary_pill, extract_workspace_info, sanitize_id,
    sanitize_remote_host, AgentActivitySnapshot, AgentSession, OrcaOrchestrationSnapshot,
    OrcaSessionIndex, OrcaSessionInfo, REMOTE_SESSION_KEY_PREFIX,
};
use crate::runtime::collector_agent_signals::{
    build_agent_views_keyed, filter_idle_sessions, CollectedAgentBundle,
};
use crate::runtime::collector_orca_agents::{is_agent_enabled, ORCA_COMPLETED_TTL_SECS};
use crate::schema::agents::AgentPreferences;

/// Build target executable names from `all_catalog_entries()` + enabled custom rules.
pub(crate) fn build_candidate_exes_impl(prefs: &AgentPreferences) -> HashSet<String> {
    let mut out = HashSet::new();
    let mut push = |name: &str| {
        let low = name.to_ascii_lowercase();
        out.insert(low.clone());
        if !low.ends_with(".exe") {
            out.insert(format!("{low}.exe"));
        }
    };
    let mut needs_interpreters = !prefs.custom_agents.is_empty();
    let mut needs_cmd = false;
    for entry in crate::agent::all_catalog_entries() {
        if is_agent_enabled(&prefs.enabled_agents, entry.agent_id) {
            for &name in entry.process_names {
                push(name);
            }
            crate::agent::detector_r12b::push_r12b_candidate_exes(entry.agent_id, &mut push);
            if entry.agent_id == "hermes" {
                needs_cmd = true;
                needs_interpreters = true;
            }
            if !entry.arg_markers.is_empty()
                || matches!(
                    entry.agent_id,
                    "kimi_code"
                        | "zcode"
                        | "dsh"
                        | "copilot_cli"
                        | "hermes"
                        | "claude_code"
                        | "codex"
                        | "openclaw"
                        | "opencode"
                        | "qwen_code"
                        | "gemini_cli"
                        | "minimax_code"
                        | "trae"
                        | "qoder"
                        | "kiro"
                )
            {
                needs_interpreters = true;
            }
        }
    }
    if needs_cmd {
        push("cmd");
    }
    if needs_interpreters {
        for interp in ["node", "nodejs", "bun", "deno", "python", "python3"] {
            push(interp);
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

/// Project an `AgentActivitySnapshot` with the fresh per-cycle `remote_hosts` side map.
#[inline(never)]
pub(crate) fn build_agent_bundle_with_remotes(
    snap: &AgentActivitySnapshot,
    alive_pids: Option<&HashSet<u32>>,
    island_show_idle: bool,
    remote_hosts: &HashMap<String, String>,
    now: DateTime<Utc>,
) -> CollectedAgentBundle {
    let ov_snap = filter_idle_sessions(snap, alive_pids, now, true);
    let isl_snap = filter_idle_sessions(snap, alive_pids, now, island_show_idle);
    let (_, _, overview_groups) = build_agent_views_keyed(&ov_snap, true, remote_hosts, now);
    let (island_rows, island_group_keys, _) =
        build_agent_views_keyed(&isl_snap, island_show_idle, remote_hosts, now);
    let (pill_text, pill_tone) = agent_summary_pill(Some(&ov_snap));
    CollectedAgentBundle {
        island_rows,
        island_group_keys,
        overview_groups,
        summary_pill_text: pill_text,
        summary_pill_tone: pill_tone.to_string(),
    }
}

/// Synthesize active/recently-completed cross-host remote dispatch sessions and populate
/// the per-cycle `remote_hosts` side map (`"orca_remote:<dispatch_id>" -> sanitized_host`).
/// Returns `(sessions, active_creator_orca_session_ids)`.
#[inline(never)]
pub(crate) fn synthesize_remote_sessions(
    orch: Option<&OrcaOrchestrationSnapshot>,
    infos: &[OrcaSessionInfo],
    orca_index: Option<&OrcaSessionIndex>,
    enabled_agents: &[String],
    now: DateTime<Utc>,
    remote_hosts: &mut HashMap<String, String>,
) -> (Vec<AgentSession>, Vec<String>) {
    let Some(orch) = orch else {
        return (Vec::new(), Vec::new());
    };
    if orch.remote_dispatches.is_empty() {
        return (Vec::new(), Vec::new());
    }
    let now_ms = now.timestamp_millis();
    let empty_map = BTreeMap::new();
    let mut sessions = Vec::new();
    let mut active_creators = Vec::new();

    for rec in &orch.remote_dispatches {
        let is_active = rec.is_active_at(now_ms);
        let (phase, detail) = if is_active && rec.has_open_question {
            ("waiting_approval", "等待回答问题")
        } else if is_active {
            ("running", "远程执行")
        } else if rec.is_recently_completed(now_ms, ORCA_COMPLETED_TTL_SECS) {
            ("completed", "回合已完成")
        } else {
            continue;
        };

        let creator_id = (!rec.creator_orca_session_id.is_empty())
            .then_some(rec.creator_orca_session_id.as_str());
        let resolved_agent = if !rec.agent.is_empty() {
            rec.agent.clone()
        } else if let Some(cid) = creator_id {
            orca_index
                .and_then(|idx| idx.lookup_by_orca_session_id(cid))
                .or_else(|| infos.iter().find(|i| i.orca_session_id == cid))
                .map(|c| c.agent_id.clone())
                .filter(|a| !a.is_empty())
                .unwrap_or_else(|| "orca".to_string())
        } else {
            "orca".to_string()
        };

        // Always allow fallback "orca" rows through; otherwise honor enabled_agents filter.
        if resolved_agent != "orca" && !is_agent_enabled(enabled_agents, &resolved_agent) {
            continue;
        }

        let clean_did = sanitize_id(&rec.dispatch_id, 48);
        if clean_did.is_empty() {
            continue;
        }
        let session_key = format!("{REMOTE_SESSION_KEY_PREFIX}{clean_did}");
        let host = sanitize_remote_host(&rec.server_name);
        let (ws_label, _) = extract_workspace_info(&rec.worktree_id, &empty_map, &empty_map);
        let started_at = (rec.created_at_ms > 0)
            .then(|| DateTime::from_timestamp_millis(rec.created_at_ms))
            .flatten();
        let upd_ms = rec.last_activity_ms();
        let updated_at = DateTime::from_timestamp_millis(upd_ms).unwrap_or(now);
        let is_sub = creator_id.is_some();
        let label = if resolved_agent == "orca" {
            "Orca".to_string()
        } else {
            agent_display_label(&resolved_agent, false)
        };

        let Ok(sess) = AgentSession::try_new(
            &resolved_agent,
            &label,
            phase,
            "orca_session",
            &session_key,
            detail,
            started_at,
            updated_at,
            None,
            is_sub,
            creator_id,
            is_sub.then_some(clean_did.as_str()),
            if is_sub { "Worker" } else { "" },
            "orca",
            &ws_label,
            Some(clean_did.as_str()),
            creator_id,
        ) else {
            continue;
        };

        if is_active {
            if let Some(cid) = creator_id {
                if !active_creators.iter().any(|c| c == cid) {
                    active_creators.push(cid.to_string());
                }
            }
        }
        remote_hosts.insert(session_key, host);
        sessions.push(sess);
    }

    (sessions, active_creators)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn build_candidate_exes_includes_interpreters_and_r12b_hosts() {
        let mut prefs = AgentPreferences {
            enabled_agents: vec!["dsh".into(), "zcode".into(), "hermes".into()],
            ..Default::default()
        };
        let exes = build_candidate_exes_impl(&prefs);
        for want in [
            "deepseek harness",
            "deepseek harness.exe",
            "cmd",
            "cmd.exe",
            "zcode preview",
            "zcode preview.exe",
            "node",
            "node.exe",
            "nodejs",
            "bun",
            "deno",
            "python",
            "python3",
        ] {
            assert!(exes.contains(want), "missing candidate exe {want}");
        }

        prefs.enabled_agents = vec!["codex".into()];
        let limited = build_candidate_exes_impl(&prefs);
        assert!(!limited.contains("deepseek harness"));
        assert!(!limited.contains("zcode preview"));
        assert!(limited.contains("node"));
    }
}
