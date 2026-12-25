#![forbid(unsafe_code)]

//! Cross-platform agent process matcher and smoothed EMA activity tracker.
//! Exact parity with `src/token_plan_monitor/agent/detector.py` and `core/process_utils.py`.
//!
//! Enforces `c0a0eae` invariant #3: quiet/idle processes **never** synthesize `waiting`.
//! Uses flat `Vec` storage instead of multiple `HashMap`/`BTreeMap` instantiations to
//! keep the release binary `.text` compact while staying faster on small process sets.

use std::collections::HashSet;

use chrono::{DateTime, Utc};

use crate::agent::catalog::{catalog_entry_for, AgentCatalogEntry};
use crate::agent::detector_rules::{
    build_match_candidates, detect_host_app, is_explicit_subagent_cli,
    match_process_with_candidates,
};
use crate::agent::detector_tokens::is_gateway_daemon;
use crate::agent::models::AgentSession;
use crate::schema::agents::AgentPreferences;

pub use crate::agent::detector_rules::match_process;
pub use crate::agent::detector_tokens::{
    candidate_exes_for, candidate_markers_for, normalize_exe_name, split_cmdline_tokens,
    MatchResult, ProcessSample,
};

#[derive(Debug, Clone, Default)]
struct PidActivityState {
    ema_cpu: f64,
    active_streak: u32,
    quiet_streak: u32,
    is_active: bool,
}

/// Two-sample smoothed EMA tracker converting raw active processes into `AgentSession`s.
#[derive(Debug, Default)]
pub struct ProcessActivityTracker {
    pids: Vec<(u32, PidActivityState)>,
}

impl ProcessActivityTracker {
    pub fn new() -> Self {
        Self::default()
    }

    #[inline(never)]
    pub fn evaluate(
        &mut self,
        samples: &[ProcessSample],
        prefs: &AgentPreferences,
        now: DateTime<Utc>,
    ) -> (Vec<AgentSession>, HashSet<u32>) {
        let alive_pids: HashSet<u32> = samples.iter().map(|s| s.pid).collect();
        if !prefs.enabled {
            self.pids.clear();
            return (Vec::new(), alive_pids);
        }

        let enabled_entries: Vec<&AgentCatalogEntry> = prefs
            .enabled_agents
            .iter()
            .filter_map(|id| catalog_entry_for(id))
            .collect();
        let (cand_exes, custom_prefixes) =
            build_match_candidates(&enabled_entries, &prefs.custom_agents);

        let mut matched: Vec<(&ProcessSample, MatchResult)> = Vec::new();
        for sample in samples {
            if let Some(m) = match_process_with_candidates(
                sample,
                &enabled_entries,
                &prefs.custom_agents,
                &cand_exes,
                &custom_prefixes,
            ) {
                matched.push((sample, m));
            }
        }
        crate::small_sort::sort_by_key(&mut matched, |(s, _)| s.pid);

        // Promote python -I -c ... acp spawned directly by cmd.exe /c hermes.cmd acp.
        if enabled_entries.iter().any(|e| e.agent_id == "hermes") {
            let cmd_pids: Vec<(u32, MatchResult)> = matched
                .iter()
                .filter(|(s, m)| m.agent_id == "hermes" && normalize_exe_name(&s.comm) == "cmd")
                .map(|(s, m)| (s.pid, m.clone()))
                .collect();
            for (cmd_pid, m) in cmd_pids {
                if let Some(child) = samples.iter().find(|c| {
                    if c.ppid != cmd_pid {
                        return false;
                    }
                    let c_exe = normalize_exe_name(&c.comm);
                    let c_args = sample_args_lower(c);
                    matches!(c_exe.as_str(), "python" | "python3")
                        && split_cmdline_tokens(&c_args).iter().any(|t| t == "acp")
                        && !is_gateway_daemon(&c_args, None)
                }) {
                    matched.retain(|(s, _)| s.pid != cmd_pid && s.pid != child.pid);
                    matched.push((
                        child,
                        MatchResult {
                            is_ide_host: false,
                            ..m
                        },
                    ));
                }
            }
            crate::small_sort::sort_by_key(&mut matched, |(s, _)| s.pid);
        }

        // Deduplicate parent-child same-agent wrapper chains while keeping explicit subagent CLIs.
        let mut suppressed: Vec<u32> = Vec::new();
        let mut subagent_parent: Vec<(u32, u32)> = Vec::new();
        let mut visited: Vec<u32> = Vec::new();
        for (sample, m) in &matched {
            if m.is_ide_host {
                continue;
            }
            let args_lower = sample_args_lower(sample);
            let is_explicit_sub = is_explicit_subagent_cli(&m.agent_id, &args_lower);
            let mut cur_ppid = sample.ppid;
            visited.clear();
            visited.push(sample.pid);
            while cur_ppid > 1 && !visited.contains(&cur_ppid) {
                visited.push(cur_ppid);
                if let Some((anc_sample, anc_match)) =
                    matched.iter().find(|(s, _)| s.pid == cur_ppid)
                {
                    if anc_match.agent_id == m.agent_id {
                        let anc_args = sample_args_lower(anc_sample);
                        if is_explicit_sub && !is_explicit_subagent_cli(&m.agent_id, &anc_args) {
                            subagent_parent.push((sample.pid, cur_ppid));
                        } else {
                            suppressed.push(sample.pid);
                        }
                        break;
                    }
                }
                let Some(parent_s) = samples.iter().find(|s| s.pid == cur_ppid) else {
                    break;
                };
                cur_ppid = parent_s.ppid;
            }
        }

        let active_matched: Vec<(&ProcessSample, &MatchResult)> = matched
            .iter()
            .filter(|(s, _)| !suppressed.contains(&s.pid))
            .map(|(s, m)| (*s, m))
            .collect();

        let mut best_per_key: Vec<(String, AgentSession, f64)> = Vec::new();
        let mut seen_pids: Vec<u32> = Vec::with_capacity(active_matched.len());
        let mut stack: Vec<(u32, u32)> = Vec::new();

        for &(sample, m) in &active_matched {
            let pid = sample.pid;
            seen_pids.push(pid);
            let eff_cpu = if m.is_ide_host {
                sample.cpu_percent
            } else {
                subtree_cpu(
                    pid,
                    sample.cpu_percent,
                    samples,
                    &active_matched,
                    &mut stack,
                    &mut visited,
                )
            };
            let state = match self.pids.iter_mut().find(|(p, _)| *p == pid) {
                Some((_, st)) => st,
                None => {
                    self.pids.push((
                        pid,
                        PidActivityState {
                            ema_cpu: eff_cpu,
                            active_streak: 0,
                            quiet_streak: 0,
                            is_active: false,
                        },
                    ));
                    let idx = self.pids.len() - 1;
                    &mut self.pids[idx].1
                }
            };
            if state.active_streak > 0 || state.quiet_streak > 0 {
                state.ema_cpu = 0.6 * eff_cpu + 0.4 * state.ema_cpu;
            }
            if state.ema_cpu >= m.cpu_threshold {
                state.active_streak += 1;
                state.quiet_streak = 0;
                if state.active_streak >= 2 {
                    state.is_active = true;
                }
            } else {
                state.quiet_streak += 1;
                state.active_streak = 0;
                if state.quiet_streak >= 2 {
                    state.is_active = false;
                }
            }

            // c0a0eae invariant #3: never emit synthetic `waiting` for quiet/idle processes.
            if !state.is_active {
                continue;
            }

            let args_lower = sample_args_lower(sample);
            let host_app = detect_host_app(pid, &args_lower, samples);
            let parent_pid = subagent_parent
                .iter()
                .find(|(cp, _)| *cp == pid)
                .map(|(_, pp)| *pp);
            let (session_key, candidate) = build_proc_session(m, pid, parent_pid, host_app, now);
            let ema = state.ema_cpu;
            if let Some(slot) = best_per_key.iter_mut().find(|(k, _, _)| k == &session_key) {
                if ema > slot.2 {
                    slot.1 = candidate;
                    slot.2 = ema;
                }
            } else {
                best_per_key.push((session_key, candidate, ema));
            }
        }

        self.pids.retain(|(pid, _)| seen_pids.contains(pid));
        crate::small_sort::sort_by(&mut best_per_key, |a, b| a.0.cmp(&b.0));
        let sessions = best_per_key.into_iter().map(|(_, s, _)| s).collect();
        (sessions, alive_pids)
    }
}

fn sample_args_lower(s: &ProcessSample) -> String {
    if s.args.is_empty() {
        s.comm.to_lowercase()
    } else {
        s.args.to_lowercase()
    }
}

fn subtree_cpu(
    root_pid: u32,
    root_cpu: f64,
    samples: &[ProcessSample],
    active_matched: &[(&ProcessSample, &MatchResult)],
    stack: &mut Vec<(u32, u32)>,
    visited: &mut Vec<u32>,
) -> f64 {
    let mut total = root_cpu;
    stack.clear();
    visited.clear();
    stack.push((root_pid, 0));
    visited.push(root_pid);
    while let Some((cur_pid, depth)) = stack.pop() {
        if depth >= 6 {
            continue;
        }
        for child in samples {
            if child.ppid != cur_pid
                || active_matched.iter().any(|(s, _)| s.pid == child.pid)
                || visited.contains(&child.pid)
            {
                continue;
            }
            visited.push(child.pid);
            total += child.cpu_percent;
            stack.push((child.pid, depth + 1));
        }
    }
    total
}

fn build_proc_session(
    m: &MatchResult,
    pid: u32,
    parent_pid: Option<u32>,
    host_app: &str,
    now: DateTime<Utc>,
) -> (String, AgentSession) {
    let (key, detail, is_sub, parent_sid, sub_id, sub_type) = if let Some(pp) = parent_pid {
        (
            format!("proc:{}:pid:{pp}:sub:{pid}", m.agent_id),
            "子进程活跃",
            true,
            Some(format!("pid:{pp}")),
            Some(format!("pid:{pid}")),
            "CLI".to_string(),
        )
    } else {
        let k = if m.is_ide_host {
            format!("proc:{}", m.agent_id)
        } else {
            format!("proc:{}:{pid}", m.agent_id)
        };
        (k, "进程活跃", false, None, None, String::new())
    };
    let s = AgentSession {
        agent_id: m.agent_id.clone(),
        label: m.label.clone(),
        phase: "running".to_string(),
        source: "process_active".to_string(),
        session_key: key.clone(),
        detail: detail.to_string(),
        started_at: None,
        updated_at: now,
        pid: Some(pid),
        is_subagent: is_sub,
        parent_session_id: parent_sid,
        subagent_id: sub_id,
        subagent_type: sub_type,
        host_app: host_app.to_string(),
        workspace_label: String::new(),
        orca_session_id: None,
        parent_orca_session_id: None,
        is_bot: false,
    }
    .normalized();
    (key, s)
}
