#![forbid(unsafe_code)]

//! Process signal fusion and vanished-session carry-forward dwell helpers.
//! Uses flat borrowed `Vec`/slice lookups instead of extra `HashSet`/`BTreeMap`
//! monomorphizations to keep release `.text` compact and avoid per-tick clones.

use std::collections::BTreeMap;

use chrono::{DateTime, Utc};

use crate::agent::activity_fsm::{elapsed_secs, MergeConfig};
use crate::agent::models::AgentSession;
use crate::agent::notifications::id_matches;
use crate::schema::agents::AgentPreferences;

pub(crate) fn is_enabled(agent_id: &str, prefs: &AgentPreferences) -> bool {
    if !prefs.enabled {
        return false;
    }
    prefs.enabled_agents.iter().any(|id| id == agent_id)
        || prefs.custom_agents.iter().any(|s| s.agent_id == agent_id)
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn merge_process_sessions(
    procs: &[AgentSession],
    hook_pids: &[u32],
    merged_pids: &[u32],
    auth_pidless_working: &[String],
    auth_pidless_completed: &[String],
    auth_pidless_completed_recent: &[String],
    auth_pidless_waiting: &[String],
    merged_subagent_pids: &[(String, u32)],
    merged_pidless_active_sub_agents: &[String],
    prev_by_key: &BTreeMap<String, AgentSession>,
    merged: &mut BTreeMap<String, AgentSession>,
    now_utc: DateTime<Utc>,
    completed_dwell_seconds: f64,
) {
    let has_s = |list: &[String], v: &str| list.iter().any(|x| x == v);
    for session in procs {
        if session
            .pid
            .is_some_and(|p| hook_pids.contains(&p) || merged_pids.contains(&p))
        {
            continue;
        }
        if session.is_subagent {
            if session.pid.is_some_and(|p| {
                merged_subagent_pids
                    .iter()
                    .any(|(a, sp)| *sp == p && a == &session.agent_id)
            }) || has_s(merged_pidless_active_sub_agents, &session.agent_id)
            {
                continue;
            }
        } else {
            if has_s(auth_pidless_working, &session.agent_id)
                && matches!(session.phase.as_str(), "idle" | "waiting" | "running")
            {
                continue;
            }
            if (has_s(auth_pidless_completed, &session.agent_id)
                || has_s(auth_pidless_waiting, &session.agent_id))
                && matches!(session.phase.as_str(), "idle" | "waiting")
            {
                continue;
            }
            if has_s(auth_pidless_completed_recent, &session.agent_id) && session.phase == "running"
            {
                continue;
            }
        }

        let prev = prev_by_key.get(&session.session_key);
        let mut phase = session.phase.clone();
        let mut detail = session.detail.clone();
        let mut source = session.source.clone();
        let mut started_at = session.started_at;
        let mut updated_at = session.updated_at;

        if matches!(phase.as_str(), "running" | "waiting_approval") {
            if let Some(p) = prev {
                if p.started_at.is_some()
                    && matches!(p.phase.as_str(), "running" | "waiting_approval")
                {
                    started_at = p.started_at;
                }
            }
            if started_at.is_none() {
                started_at = Some(now_utc);
            }
        } else if matches!(phase.as_str(), "idle" | "waiting") {
            if let Some(p) = prev {
                if p.phase == "running" {
                    if let Some(p_start) = p.started_at {
                        if elapsed_secs(now_utc, p_start) >= 8.0 {
                            phase = "completed".to_string();
                            detail = if session.is_subagent {
                                "子代理已结束".to_string()
                            } else {
                                "任务已结束".to_string()
                            };
                            source = "process_active".to_string();
                            started_at = Some(p_start);
                            updated_at = now_utc;
                        }
                    }
                } else if p.phase == "completed"
                    && elapsed_secs(now_utc, p.updated_at) < completed_dwell_seconds
                {
                    phase = "completed".to_string();
                    detail = p.detail.clone();
                    source = p.source.clone();
                    started_at = p.started_at;
                    updated_at = p.updated_at;
                } else if phase == "waiting" {
                    started_at = None;
                }
            } else if phase == "waiting" {
                started_at = None;
            }
        }

        let mut next = session.clone();
        next.phase = phase;
        next.detail = detail;
        next.source = source;
        next.started_at = started_at;
        next.updated_at = updated_at;
        merged.insert(next.session_key.clone(), next);
    }
}

fn key_full_tail(session_key: &str) -> &str {
    let mut parts = session_key.splitn(3, ':');
    let _ = parts.next();
    let _ = parts.next();
    parts.next().unwrap_or(session_key)
}

fn pair_matches(pairs: &[(String, String)], agent_id: &str, needle: &str) -> bool {
    let long = needle.chars().count() >= 8;
    pairs
        .iter()
        .any(|(a, s)| a == agent_id && (s == needle || (long && id_matches(s, needle))))
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn carry_forward_vanished(
    prev_sessions: &[AgentSession],
    prefs: &AgentPreferences,
    merged: &mut BTreeMap<String, AgentSession>,
    hook_by_sid: &[(String, String, AgentSession)],
    hook_has_default_sid: &[String],
    hook_by_sub_id: &[(String, String, AgentSession)],
    merged_pids: &[u32],
    pidless_auth_active_agents: &[String],
    merged_subagent_pids: &[(String, u32)],
    merged_pidless_active_sub_agents: &[String],
    promoted_hook_keys: &[String],
    now_utc: DateTime<Utc>,
    cfg: MergeConfig,
) {
    let mut merged_subagent_ids: Vec<(String, String)> = Vec::new();
    let mut merged_main_sids: Vec<(String, String)> = Vec::new();
    for s in merged.values() {
        if s.is_subagent {
            if let Some(ref sid) = s.subagent_id {
                merged_subagent_ids.push((s.agent_id.clone(), sid.clone()));
            }
        } else {
            let sid = s.key_suffix();
            if !sid.is_empty() && sid != "default" {
                merged_main_sids.push((s.agent_id.clone(), sid.to_string()));
            }
        }
    }

    for prev in prev_sessions {
        if merged.contains_key(&prev.session_key)
            || promoted_hook_keys.iter().any(|k| k == &prev.session_key)
            || !is_enabled(&prev.agent_id, prefs)
        {
            continue;
        }
        if matches!(prev.source.as_str(), "hook" | "state_file") {
            if prev.is_subagent {
                if prev
                    .subagent_id
                    .as_deref()
                    .is_some_and(|sub_id| pair_matches(&merged_main_sids, &prev.agent_id, sub_id))
                {
                    continue;
                }
            } else {
                let prev_root = prev.key_suffix();
                let prev_full = key_full_tail(&prev.session_key);
                if [prev_root, prev_full].iter().any(|&r| {
                    !r.is_empty()
                        && r != "default"
                        && pair_matches(&merged_subagent_ids, &prev.agent_id, r)
                }) {
                    continue;
                }
            }
        } else if prev.source == "session_log" {
            if !prev.is_subagent {
                let prev_root = prev.key_suffix();
                let prev_full = key_full_tail(&prev.session_key);
                let root_long = prev_root.chars().count() >= 8;
                let suppressed = hook_has_default_sid.iter().any(|a| a == &prev.agent_id)
                    || hook_by_sid.iter().any(|(ha, hs, _)| {
                        ha == &prev.agent_id
                            && (hs == prev_root || (root_long && id_matches(prev_root, hs)))
                    })
                    || [prev_root, prev_full].iter().any(|&r| {
                        !r.is_empty() && pair_matches(&merged_subagent_ids, &prev.agent_id, r)
                    });
                if suppressed {
                    continue;
                }
            } else if prev.subagent_id.as_deref().is_some_and(|sid| {
                hook_by_sub_id
                    .iter()
                    .any(|(ha, hs, _)| ha == &prev.agent_id && hs == sid)
            }) {
                continue;
            }
        } else if prev.source == "orca_session" {
            let prev_root = prev.key_suffix();
            let orca_present = prev.orca_session_id.as_ref().is_some_and(|oid| {
                merged
                    .values()
                    .any(|s| s.orca_session_id.as_ref() == Some(oid))
            });
            let suppressed = hook_has_default_sid.iter().any(|a| a == &prev.agent_id)
                || orca_present
                || pair_matches(&merged_main_sids, &prev.agent_id, prev_root)
                || pair_matches(&merged_subagent_ids, &prev.agent_id, prev_root);
            if suppressed {
                continue;
            }
        } else if matches!(prev.source.as_str(), "process" | "process_active") {
            if !prev.is_subagent
                && (prev.pid.is_some_and(|p| merged_pids.contains(&p))
                    || pidless_auth_active_agents
                        .iter()
                        .any(|a| a == &prev.agent_id))
            {
                continue;
            }
            if prev.is_subagent
                && (prev.pid.is_some_and(|p| {
                    merged_subagent_pids
                        .iter()
                        .any(|(a, sp)| *sp == p && a == &prev.agent_id)
                }) || merged_pidless_active_sub_agents
                    .iter()
                    .any(|a| a == &prev.agent_id))
            {
                continue;
            }
        }

        let age = elapsed_secs(now_utc, prev.updated_at);
        if prev.phase == "completed" && age < cfg.completed_dwell_seconds {
            merged.insert(prev.session_key.clone(), prev.clone());
        } else if prev.phase == "running" {
            if prev.source == "process_active" {
                if let Some(p_start) = prev.started_at {
                    if elapsed_secs(now_utc, p_start) >= 8.0 {
                        let mut done = prev.clone();
                        done.phase = "completed".to_string();
                        done.source = "process_active".to_string();
                        done.detail = if prev.is_subagent {
                            "子代理已结束".to_string()
                        } else {
                            "任务已结束".to_string()
                        };
                        done.updated_at = now_utc;
                        merged.insert(done.session_key.clone(), done);
                        continue;
                    }
                }
            }
            if age < cfg.exit_grace_seconds {
                merged.insert(prev.session_key.clone(), prev.clone());
            }
        }
        // c0a0eae invariant #4: expired completed/exit_grace drops strictly out (idle), NEVER waiting.
    }
}
