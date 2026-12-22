#![forbid(unsafe_code)]

//! Cross-platform agent process matcher and smoothed EMA activity tracker.
//! Exact parity with `src/token_plan_monitor/agent/detector.py` and `core/process_utils.py`.
//!
//! Enforces `c0a0eae` invariant #3: quiet/idle processes **never** synthesize `waiting`.

use std::collections::{BTreeMap, HashMap, HashSet};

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
    pids: HashMap<u32, PidActivityState>,
}

impl ProcessActivityTracker {
    pub fn new() -> Self {
        Self::default()
    }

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

        let mut sample_by_pid: HashMap<u32, &ProcessSample> = HashMap::new();
        let mut children_by_ppid: HashMap<u32, Vec<&ProcessSample>> = HashMap::new();
        let mut matched_by_pid: BTreeMap<u32, (&ProcessSample, MatchResult)> = BTreeMap::new();

        for sample in samples {
            sample_by_pid.insert(sample.pid, sample);
            children_by_ppid
                .entry(sample.ppid)
                .or_default()
                .push(sample);
            if let Some(matched) = match_process_with_candidates(
                sample,
                &enabled_entries,
                &prefs.custom_agents,
                &cand_exes,
                &custom_prefixes,
            ) {
                matched_by_pid.insert(sample.pid, (sample, matched));
            }
        }

        // Promote python -I -c ... acp spawned directly by cmd.exe /c hermes.cmd acp.
        if enabled_entries.iter().any(|e| e.agent_id == "hermes") {
            let cmd_pids: Vec<(u32, MatchResult)> = matched_by_pid
                .iter()
                .filter(|(_, (s, m))| {
                    m.agent_id == "hermes" && normalize_exe_name(&s.comm) == "cmd"
                })
                .map(|(&pid, (_, m))| (pid, m.clone()))
                .collect();
            for (cmd_pid, m) in cmd_pids {
                if let Some(children) = children_by_ppid.get(&cmd_pid) {
                    for child in children {
                        let c_exe = normalize_exe_name(&child.comm);
                        let c_args = if child.args.is_empty() {
                            child.comm.to_lowercase()
                        } else {
                            child.args.to_lowercase()
                        };
                        if matches!(c_exe.as_str(), "python" | "python3")
                            && split_cmdline_tokens(&c_args).iter().any(|t| t == "acp")
                            && !is_gateway_daemon(&c_args, None)
                        {
                            matched_by_pid.insert(
                                child.pid,
                                (
                                    child,
                                    MatchResult {
                                        is_ide_host: false,
                                        ..m
                                    },
                                ),
                            );
                            matched_by_pid.remove(&cmd_pid);
                            break;
                        }
                    }
                }
            }
        }

        // Deduplicate parent-child same-agent wrapper chains while keeping explicit subagent CLIs.
        let mut suppressed: HashSet<u32> = HashSet::new();
        let mut subagent_parent_by_pid: HashMap<u32, u32> = HashMap::new();
        for (&pid, (sample, matched)) in &matched_by_pid {
            if matched.is_ide_host {
                continue;
            }
            let args_lower = if sample.args.is_empty() {
                sample.comm.to_lowercase()
            } else {
                sample.args.to_lowercase()
            };
            let is_explicit_sub = is_explicit_subagent_cli(&matched.agent_id, &args_lower);
            let mut cur_ppid = sample.ppid;
            let mut visited: HashSet<u32> = HashSet::new();
            visited.insert(pid);
            while cur_ppid > 1 && visited.insert(cur_ppid) {
                if let Some((anc_sample, anc_match)) = matched_by_pid.get(&cur_ppid) {
                    if anc_match.agent_id == matched.agent_id {
                        let anc_args = if anc_sample.args.is_empty() {
                            anc_sample.comm.to_lowercase()
                        } else {
                            anc_sample.args.to_lowercase()
                        };
                        if is_explicit_sub
                            && !is_explicit_subagent_cli(&matched.agent_id, &anc_args)
                        {
                            subagent_parent_by_pid.insert(pid, cur_ppid);
                        } else {
                            suppressed.insert(pid);
                        }
                        break;
                    }
                }
                let Some(parent_s) = sample_by_pid.get(&cur_ppid) else {
                    break;
                };
                cur_ppid = parent_s.ppid;
            }
        }

        let active_matched: BTreeMap<u32, (&ProcessSample, &MatchResult)> = matched_by_pid
            .iter()
            .filter(|(pid, _)| !suppressed.contains(pid))
            .map(|(&pid, (s, m))| (pid, (*s, m)))
            .collect();

        let subtree_cpu = |root_pid: u32, root_cpu: f64| -> f64 {
            let mut total = root_cpu;
            let mut stack: Vec<(u32, u32)> = vec![(root_pid, 0)];
            let mut visited: HashSet<u32> = HashSet::new();
            visited.insert(root_pid);
            while let Some((cur_pid, depth)) = stack.pop() {
                if depth >= 6 {
                    continue;
                }
                if let Some(children) = children_by_ppid.get(&cur_pid) {
                    for child in children {
                        if active_matched.contains_key(&child.pid) || !visited.insert(child.pid) {
                            continue;
                        }
                        total += child.cpu_percent;
                        stack.push((child.pid, depth + 1));
                    }
                }
            }
            total
        };

        let mut best_per_key: BTreeMap<String, (AgentSession, f64)> = BTreeMap::new();
        let mut seen_pids: HashSet<u32> = HashSet::new();

        for (&pid, &(sample, matched)) in &active_matched {
            seen_pids.insert(pid);
            let eff_cpu = if matched.is_ide_host {
                sample.cpu_percent
            } else {
                subtree_cpu(pid, sample.cpu_percent)
            };
            let state = self.pids.entry(pid).or_insert_with(|| PidActivityState {
                ema_cpu: eff_cpu,
                active_streak: 0,
                quiet_streak: 0,
                is_active: false,
            });
            if state.active_streak > 0 || state.quiet_streak > 0 {
                state.ema_cpu = 0.6 * eff_cpu + 0.4 * state.ema_cpu;
            }
            if state.ema_cpu >= matched.cpu_threshold {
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

            let args_lower = if sample.args.is_empty() {
                sample.comm.to_lowercase()
            } else {
                sample.args.to_lowercase()
            };
            let host_app = detect_host_app(pid, &args_lower, &sample_by_pid);
            let (session_key, candidate) =
                if let Some(&parent_pid) = subagent_parent_by_pid.get(&pid) {
                    let key = format!("proc:{}:pid:{parent_pid}:sub:{pid}", matched.agent_id);
                    let s = AgentSession {
                        agent_id: matched.agent_id.clone(),
                        label: matched.label.clone(),
                        phase: "running".to_string(),
                        source: "process_active".to_string(),
                        session_key: key.clone(),
                        detail: "子进程活跃".to_string(),
                        started_at: None,
                        updated_at: now,
                        pid: Some(pid),
                        is_subagent: true,
                        parent_session_id: Some(format!("pid:{parent_pid}")),
                        subagent_id: Some(format!("pid:{pid}")),
                        subagent_type: "CLI".to_string(),
                        host_app: host_app.to_string(),
                        workspace_label: String::new(),
                        orca_session_id: None,
                        parent_orca_session_id: None,
                    }
                    .normalized();
                    (key, s)
                } else {
                    let key = if matched.is_ide_host {
                        format!("proc:{}", matched.agent_id)
                    } else {
                        format!("proc:{}:{}", matched.agent_id, pid)
                    };
                    let s = AgentSession {
                        agent_id: matched.agent_id.clone(),
                        label: matched.label.clone(),
                        phase: "running".to_string(),
                        source: "process_active".to_string(),
                        session_key: key.clone(),
                        detail: "进程活跃".to_string(),
                        started_at: None,
                        updated_at: now,
                        pid: Some(pid),
                        is_subagent: false,
                        parent_session_id: None,
                        subagent_id: None,
                        subagent_type: String::new(),
                        host_app: host_app.to_string(),
                        workspace_label: String::new(),
                        orca_session_id: None,
                        parent_orca_session_id: None,
                    }
                    .normalized();
                    (key, s)
                };
            let ema = state.ema_cpu;
            let replace = match best_per_key.get(&session_key) {
                None => true,
                Some((_, prev_ema)) => ema > *prev_ema,
            };
            if replace {
                best_per_key.insert(session_key, (candidate, ema));
            }
        }

        self.pids.retain(|pid, _| seen_pids.contains(pid));
        let sessions = best_per_key.into_values().map(|(s, _)| s).collect();
        (sessions, alive_pids)
    }
}
