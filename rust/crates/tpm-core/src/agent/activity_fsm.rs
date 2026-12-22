#![forbid(unsafe_code)]

//! Pure state fusion, hysteresis, and dwell FSM for local AI agents.
//! Exact parity with `src/token_plan_monitor/agent/activity.py`.
//!
//! Enforces `c0a0eae` invariant #4: Hook `completed` (`completed_dwell=8.0s`,
//! `exit_grace=2.5s`, `pidless_completed_cooldown=3.0s`) decays monotonically
//! to `idle` and **never** bounces back to `waiting`.

use std::cmp::Ordering;
use std::collections::{BTreeMap, HashSet};

use chrono::{DateTime, Duration, Utc};

use crate::agent::activity_carry::{carry_forward_vanished, is_enabled, merge_process_sessions};
use crate::agent::catalog::AGENT_CATALOG;
use crate::agent::models::{is_active_phase, phase_priority, AgentActivitySnapshot, AgentSession};
use crate::agent::notifications::id_matches;
use crate::agent::orca_fusion::merge_orca_sessions;
use crate::schema::agents::AgentPreferences;

pub const POST_HOOK_FLUSH_SKEW_SECONDS: f64 = 1.0;
pub const PIDLESS_COMPLETED_PROC_COOLDOWN_SECONDS: f64 = 3.0;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MergeConfig {
    pub completed_dwell_seconds: f64,
    pub exit_grace_seconds: f64,
}

impl Default for MergeConfig {
    fn default() -> Self {
        Self {
            completed_dwell_seconds: 8.0,
            exit_grace_seconds: 2.5,
        }
    }
}

fn dt_secs(dt: DateTime<Utc>) -> f64 {
    dt.timestamp() as f64 + f64::from(dt.timestamp_subsec_nanos()) * 1e-9
}

pub(crate) fn elapsed_secs(later: DateTime<Utc>, earlier: DateTime<Utc>) -> f64 {
    let diff = later - earlier;
    diff.num_milliseconds() as f64 / 1000.0
}

fn cmp_sessions(a: &AgentSession, b: &AgentSession) -> Ordering {
    let time_key = |s: &AgentSession| -> f64 {
        if matches!(s.phase.as_str(), "running" | "waiting_approval") {
            s.started_at.map(dt_secs).unwrap_or(f64::INFINITY)
        } else {
            -dt_secs(s.updated_at)
        }
    };
    phase_priority(&a.phase)
        .cmp(&phase_priority(&b.phase))
        .then_with(|| u8::from(a.is_subagent).cmp(&u8::from(b.is_subagent)))
        .then_with(|| time_key(a).total_cmp(&time_key(b)))
        .then_with(|| a.label.to_lowercase().cmp(&b.label.to_lowercase()))
        .then_with(|| a.session_key.cmp(&b.session_key))
}

fn match_subagent_candidate<'a>(
    candidates: &[&'a AgentSession],
    exact: &BTreeMap<(&str, &str), &'a AgentSession>,
    agent_id: &str,
    h_sid: &str,
) -> Option<&'a AgentSession> {
    if let Some(&hit) = exact.get(&(agent_id, h_sid)) {
        return Some(hit);
    }
    if h_sid.chars().count() < 8 {
        return None;
    }
    candidates.iter().copied().find(|c| {
        c.agent_id == agent_id
            && c.subagent_id
                .as_deref()
                .is_some_and(|s| id_matches(s, h_sid))
    })
}

fn matches_main_log(
    log_mains: &[(&str, &str)],
    exact_mains: &HashSet<(&str, &str)>,
    agent_id: &str,
    h_sid: &str,
) -> bool {
    if exact_mains.contains(&(agent_id, h_sid)) {
        return true;
    }
    if h_sid.chars().count() < 8 {
        return false;
    }
    log_mains
        .iter()
        .any(|&(m_agent, m_sid)| m_agent == agent_id && id_matches(m_sid, h_sid))
}

fn promote_hook_subagents(
    hooks: &[AgentSession],
    logs: &[AgentSession],
    prev_by_key: &BTreeMap<String, AgentSession>,
) -> (Vec<AgentSession>, HashSet<String>) {
    let log_subs: Vec<&AgentSession> = logs
        .iter()
        .filter(|s| s.is_subagent && s.subagent_id.is_some())
        .collect();
    let log_mains: Vec<&AgentSession> = logs.iter().filter(|s| !s.is_subagent).collect();
    let prev_hook_subs: Vec<&AgentSession> = prev_by_key
        .values()
        .filter(|p| {
            matches!(p.source.as_str(), "hook" | "state_file")
                && p.is_subagent
                && p.subagent_id.is_some()
        })
        .collect();

    if log_subs.is_empty() && prev_hook_subs.is_empty() {
        return (hooks.to_vec(), HashSet::new());
    }

    let mut exact_log: BTreeMap<(&str, &str), &AgentSession> = BTreeMap::new();
    for &s in &log_subs {
        if let Some(ref sid) = s.subagent_id {
            exact_log.insert((s.agent_id.as_str(), sid.as_str()), s);
        }
    }
    let mut exact_prev: BTreeMap<(&str, &str), &AgentSession> = BTreeMap::new();
    for &p in &prev_hook_subs {
        if let Some(ref sid) = p.subagent_id {
            exact_prev.insert((p.agent_id.as_str(), sid.as_str()), p);
        }
    }
    let main_pairs: Vec<(&str, &str)> = log_mains
        .iter()
        .filter_map(|m| {
            let sid = m.key_suffix();
            (!sid.is_empty() && sid != "default").then_some((m.agent_id.as_str(), sid))
        })
        .collect();
    let exact_mains: HashSet<(&str, &str)> = main_pairs.iter().copied().collect();

    let mut promoted_hooks: Vec<AgentSession> = Vec::with_capacity(hooks.len());
    let mut promoted_hook_keys: HashSet<String> = HashSet::new();

    for h in hooks {
        if h.is_subagent {
            promoted_hooks.push(h.clone());
            continue;
        }
        let h_sid = h.key_suffix();
        let mut matched: Option<&AgentSession> = None;
        let mut demoted_prev: Option<&AgentSession> = None;
        if !h_sid.is_empty() && h_sid != "default" {
            matched = match_subagent_candidate(&log_subs, &exact_log, &h.agent_id, h_sid);
            if matched.is_none() {
                if matches_main_log(&main_pairs, &exact_mains, &h.agent_id, h_sid) {
                    demoted_prev =
                        match_subagent_candidate(&prev_hook_subs, &exact_prev, &h.agent_id, h_sid);
                    if let Some(dp) = demoted_prev {
                        promoted_hook_keys.insert(dp.session_key.clone());
                    }
                } else {
                    matched =
                        match_subagent_candidate(&prev_hook_subs, &exact_prev, &h.agent_id, h_sid);
                }
            }
        }
        let Some(m) = matched else {
            if let Some(dp) = demoted_prev {
                if h.started_at.is_none()
                    && dp.started_at.is_some()
                    && matches!(dp.phase.as_str(), "running" | "waiting_approval")
                {
                    let mut c = h.clone();
                    c.started_at = dp.started_at;
                    promoted_hooks.push(c);
                    continue;
                }
            }
            promoted_hooks.push(h.clone());
            continue;
        };

        promoted_hook_keys.insert(h.session_key.clone());
        let started_at = h.started_at.or_else(|| {
            prev_by_key
                .get(&h.session_key)
                .filter(|p| matches!(p.phase.as_str(), "running" | "waiting_approval"))
                .and_then(|p| p.started_at)
        });
        let parent_part = m.parent_session_id.as_deref().unwrap_or("root");
        let sub_part = m.subagent_id.as_deref().unwrap_or("");
        promoted_hooks.push(
            AgentSession {
                agent_id: h.agent_id.clone(),
                label: h.label.clone(),
                phase: h.phase.clone(),
                source: h.source.clone(),
                session_key: format!("hook:{}:{parent_part}:sub:{sub_part}", h.agent_id),
                detail: h.detail.clone(),
                started_at,
                updated_at: h.updated_at,
                pid: h.pid,
                is_subagent: true,
                parent_session_id: m.parent_session_id.clone(),
                subagent_id: m.subagent_id.clone(),
                subagent_type: if h.subagent_type.is_empty() {
                    m.subagent_type.clone()
                } else {
                    h.subagent_type.clone()
                },
                host_app: if h.host_app.is_empty() {
                    m.host_app.clone()
                } else {
                    h.host_app.clone()
                },
                workspace_label: if h.workspace_label.is_empty() {
                    m.workspace_label.clone()
                } else {
                    h.workspace_label.clone()
                },
                orca_session_id: h
                    .orca_session_id
                    .clone()
                    .or_else(|| m.orca_session_id.clone()),
                parent_orca_session_id: h
                    .parent_orca_session_id
                    .clone()
                    .or_else(|| m.parent_orca_session_id.clone()),
            }
            .normalized(),
        );
    }
    (promoted_hooks, promoted_hook_keys)
}

fn merge_hook_sessions(
    hooks: &[AgentSession],
    prev_by_key: &BTreeMap<String, AgentSession>,
) -> BTreeMap<String, AgentSession> {
    let mut merged: BTreeMap<String, AgentSession> = BTreeMap::new();
    for session in hooks {
        let prev = prev_by_key.get(&session.session_key);
        let started_at = session.started_at.or_else(|| {
            if let Some(p) = prev {
                if p.started_at.is_some()
                    && matches!(p.phase.as_str(), "running" | "waiting_approval")
                {
                    return p.started_at;
                }
            }
            matches!(session.phase.as_str(), "running" | "waiting_approval")
                .then_some(session.updated_at)
        });
        let mut candidate = session.clone();
        candidate.started_at = started_at;
        if let Some(existing) = merged.get(&session.session_key) {
            let winner = if candidate.updated_at >= existing.updated_at {
                &candidate
            } else {
                existing
            };
            let mut starts: Vec<DateTime<Utc>> = Vec::new();
            for s in [existing, &candidate] {
                if let Some(st) = s.started_at {
                    if matches!(s.phase.as_str(), "running" | "waiting_approval") {
                        starts.push(st);
                    }
                }
            }
            if let Some(st) = winner.started_at {
                starts.push(st);
            }
            let mut next = winner.clone();
            next.started_at = starts.into_iter().min();
            merged.insert(session.session_key.clone(), next);
        } else {
            merged.insert(session.session_key.clone(), candidate);
        }
    }
    merged
}

fn should_suppress_hook(
    merged: &mut BTreeMap<String, AgentSession>,
    matched_hook: &AgentSession,
    session: &AgentSession,
    flush_skew: Duration,
) -> bool {
    if let Some(cur) = merged.get_mut(&matched_hook.session_key) {
        if cur.host_app.is_empty() && !session.host_app.is_empty() {
            cur.host_app = session.host_app.clone();
        }
        if cur.workspace_label.is_empty() && !session.workspace_label.is_empty() {
            cur.workspace_label = session.workspace_label.clone();
        }
    }
    matches!(matched_hook.phase.as_str(), "running" | "waiting_approval")
        || session.phase == "completed"
        || session.updated_at <= matched_hook.updated_at + flush_skew
}

fn merge_log_sessions(
    logs: &[AgentSession],
    hook_by_sid: &BTreeMap<(String, String), AgentSession>,
    hook_by_sub_id: &BTreeMap<(String, String), AgentSession>,
    hook_has_default_sid: &HashSet<String>,
    prev_by_key: &BTreeMap<String, AgentSession>,
    merged: &mut BTreeMap<String, AgentSession>,
) {
    let flush_skew = Duration::milliseconds((POST_HOOK_FLUSH_SKEW_SECONDS * 1000.0) as i64);
    for session in logs {
        if session.is_subagent {
            let matched = session
                .subagent_id
                .as_ref()
                .and_then(|sid| hook_by_sub_id.get(&(session.agent_id.clone(), sid.clone())));
            if let Some(mh) = matched {
                if should_suppress_hook(merged, mh, session, flush_skew) {
                    continue;
                }
            }
        } else {
            let sid = session.key_suffix();
            let mut matched = hook_by_sid.get(&(session.agent_id.clone(), sid.to_string()));
            if matched.is_none() && sid.chars().count() >= 8 {
                matched = hook_by_sid
                    .iter()
                    .find(|((ha, hs), _)| ha == &session.agent_id && id_matches(sid, hs))
                    .map(|(_, s)| s);
            }
            if let Some(mh) = matched {
                if should_suppress_hook(merged, mh, session, flush_skew) {
                    continue;
                }
            } else if hook_has_default_sid.contains(&session.agent_id) {
                continue;
            }
        }

        let prev = prev_by_key.get(&session.session_key);
        let mut started_at = session.started_at;
        let mut updated_at = session.updated_at;
        if matches!(session.phase.as_str(), "running" | "waiting_approval") {
            if let Some(p) = prev {
                if p.started_at.is_some()
                    && matches!(p.phase.as_str(), "running" | "waiting_approval")
                {
                    started_at = p.started_at;
                }
            }
            if started_at.is_none() {
                started_at = Some(session.updated_at);
            }
        } else if session.phase == "completed" {
            if let Some(p) = prev {
                if p.phase == "waiting" && session.updated_at <= p.updated_at {
                    merged.insert(session.session_key.clone(), p.clone());
                    continue;
                }
                if p.started_at.is_some() {
                    started_at = p.started_at;
                }
                if p.phase == "completed" {
                    updated_at = p.updated_at;
                }
            }
        } else if session.phase == "waiting" {
            started_at = None;
        }
        let mut next = session.clone();
        next.started_at = started_at;
        next.updated_at = updated_at;
        merged.insert(next.session_key.clone(), next);
    }
}

/// Fuse hook/state-file, session-log, Orca, and process signals with hysteresis and dwell.
pub fn merge_agent_signals(
    hook_sessions: &[AgentSession],
    process_sessions: &[AgentSession],
    log_sessions: &[AgentSession],
    prefs: &AgentPreferences,
    previous: Option<&AgentActivitySnapshot>,
    now_utc: DateTime<Utc>,
    cfg: MergeConfig,
) -> AgentActivitySnapshot {
    if !prefs.enabled {
        return AgentActivitySnapshot {
            sessions: Vec::new(),
            observed_at: Some(now_utc),
        };
    }

    let prev_sessions: &[AgentSession] = previous.map(|p| p.sessions.as_slice()).unwrap_or(&[]);
    let prev_by_key: BTreeMap<String, AgentSession> = prev_sessions
        .iter()
        .map(|s| (s.session_key.clone(), s.clone()))
        .collect();

    let hooks_raw: Vec<AgentSession> = hook_sessions
        .iter()
        .filter(|s| is_enabled(&s.agent_id, prefs))
        .cloned()
        .collect();
    let logs: Vec<AgentSession> = log_sessions
        .iter()
        .filter(|s| is_enabled(&s.agent_id, prefs))
        .cloned()
        .collect();
    let native_logs: Vec<AgentSession> = logs
        .iter()
        .filter(|s| s.source != "orca_session")
        .cloned()
        .collect();
    let orca_sessions: Vec<AgentSession> = logs
        .iter()
        .filter(|s| s.source == "orca_session")
        .cloned()
        .collect();
    let procs: Vec<AgentSession> = process_sessions
        .iter()
        .filter(|s| is_enabled(&s.agent_id, prefs))
        .cloned()
        .collect();

    let (hooks, promoted_hook_keys) =
        promote_hook_subagents(&hooks_raw, &native_logs, &prev_by_key);
    let mut merged = merge_hook_sessions(&hooks, &prev_by_key);

    let hook_pids: HashSet<u32> = hooks.iter().filter_map(|s| s.pid).collect();
    let mut hook_by_sid: BTreeMap<(String, String), AgentSession> = BTreeMap::new();
    let mut hook_has_default_sid: HashSet<String> = HashSet::new();
    let mut hook_by_sub_id: BTreeMap<(String, String), AgentSession> = BTreeMap::new();
    for s in merged.values() {
        if !is_active_phase(&s.phase) {
            continue;
        }
        if !s.is_subagent {
            let sid = s.key_suffix();
            hook_by_sid.insert((s.agent_id.clone(), sid.to_string()), s.clone());
            if sid == "default" || sid == s.agent_id {
                hook_has_default_sid.insert(s.agent_id.clone());
            }
        } else if let Some(ref sub_id) = s.subagent_id {
            hook_by_sub_id.insert((s.agent_id.clone(), sub_id.clone()), s.clone());
        }
    }

    merge_log_sessions(
        &native_logs,
        &hook_by_sid,
        &hook_by_sub_id,
        &hook_has_default_sid,
        &prev_by_key,
        &mut merged,
    );
    merge_orca_sessions(&orca_sessions, &prev_by_key, &mut merged);

    let ide_hosts: HashSet<&str> = AGENT_CATALOG
        .iter()
        .filter(|e| e.is_ide_host)
        .map(|e| e.agent_id)
        .collect();
    let merged_pids: HashSet<u32> = merged.values().filter_map(|s| s.pid).collect();
    let mut auth_pidless_working = HashSet::new();
    let mut auth_pidless_completed = HashSet::new();
    let mut auth_pidless_completed_recent = HashSet::new();
    let mut auth_pidless_waiting = HashSet::new();
    let mut merged_subagent_pids = HashSet::new();
    let mut merged_pidless_active_sub_agents = HashSet::new();

    for s in merged.values() {
        if s.is_subagent {
            if let Some(p) = s.pid {
                merged_subagent_pids.insert((s.agent_id.clone(), p));
            } else if matches!(s.source.as_str(), "session_log" | "hook" | "state_file")
                && matches!(s.phase.as_str(), "running" | "waiting_approval")
            {
                merged_pidless_active_sub_agents.insert(s.agent_id.clone());
            }
            continue;
        }
        let pidless_or_ide = s.pid.is_none() || ide_hosts.contains(s.agent_id.as_str());
        if pidless_or_ide {
            match s.phase.as_str() {
                "running" | "waiting_approval" => {
                    auth_pidless_working.insert(s.agent_id.clone());
                }
                "completed" => {
                    auth_pidless_completed.insert(s.agent_id.clone());
                }
                "waiting" => {
                    auth_pidless_waiting.insert(s.agent_id.clone());
                }
                _ => {}
            }
        }
        if s.phase == "completed" && s.pid.is_none() {
            let age = elapsed_secs(now_utc, s.updated_at);
            if (-5.0..=PIDLESS_COMPLETED_PROC_COOLDOWN_SECONDS).contains(&age) {
                auth_pidless_completed_recent.insert(s.agent_id.clone());
            }
        }
    }
    let pidless_auth_active_agents: HashSet<String> = auth_pidless_working
        .iter()
        .chain(auth_pidless_completed.iter())
        .chain(auth_pidless_waiting.iter())
        .cloned()
        .collect();

    merge_process_sessions(
        &procs,
        &hook_pids,
        &merged_pids,
        &auth_pidless_working,
        &auth_pidless_completed,
        &auth_pidless_completed_recent,
        &auth_pidless_waiting,
        &merged_subagent_pids,
        &merged_pidless_active_sub_agents,
        &prev_by_key,
        &mut merged,
        now_utc,
        cfg.completed_dwell_seconds,
    );
    carry_forward_vanished(
        prev_sessions,
        prefs,
        &mut merged,
        &hook_by_sid,
        &hook_has_default_sid,
        &hook_by_sub_id,
        &merged_pids,
        &pidless_auth_active_agents,
        &merged_subagent_pids,
        &merged_pidless_active_sub_agents,
        &promoted_hook_keys,
        now_utc,
        cfg,
    );

    let mut ordered: Vec<AgentSession> = merged.into_values().collect();
    ordered.sort_by(cmp_sessions);
    AgentActivitySnapshot {
        sessions: ordered,
        observed_at: Some(now_utc),
    }
}
