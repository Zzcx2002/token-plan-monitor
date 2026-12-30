#![forbid(unsafe_code)]

//! Hook state reader (`agent-state/*.json`), persistent `ProcessActivityTracker` +
//! `merge_agent_signals` state, layered idle filtering (`<= 1h` / `<= 10`), and
//! Overview/Island view-model projection.
//! Extracted from `collector_agents.rs` to keep every file strictly `<= 600 LOC`.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use crate::agent::{
    agent_display_label, agent_summary_pill, group_agent_sessions, merge_agent_signals,
    sanitize_detail, sanitize_id, session_status_text, AgentActivitySnapshot, AgentSession,
    MergeConfig, ProcessActivityTracker, ACTIVE_PHASES, AGENT_PHASES,
};
use crate::atomic_io::is_unsafe_path;
use crate::hook::{HOOK_SCHEMA_VERSION, MAX_STATE_FILE_BYTES};
use crate::presentation::agent_labels::{
    disambiguate_sibling_titles, format_agent_elapsed_display, format_subagent_title,
    normalize_subagent_role_zh,
};
use crate::schema::agents::AgentPreferences;
use chrono::{DateTime, Utc};
use serde_json::Value;

use crate::runtime::state::{AgentPhase, AgentRowView};
use crate::runtime::state_m3::AgentGroupView;

pub(crate) const HOOK_RUNNING_TTL_SECS: f64 = 120.0;
pub(crate) const HOOK_COMPLETED_TTL_SECS: f64 = 12.0;
pub(crate) const HOOK_WAITING_TTL_SECS: f64 = 600.0;
pub(crate) const HOOK_STANDBY_WAITING_TTL_SECS: f64 = 300.0;
pub(crate) const HOOK_ALIVE_PID_MAX_TTL_SECS: f64 = 7200.0;
pub(crate) const IDLE_MAX_AGE_SECS: f64 = 3600.0;
pub(crate) const IDLE_MAX_COUNT: usize = 10;

/// Persistent cross-tick state backing `ProcessActivityTracker` and `merge_agent_signals`.
#[derive(Debug)]
pub struct AgentSignalState {
    pub(crate) tracker: ProcessActivityTracker,
    pub(crate) prev_snapshot: Option<AgentActivitySnapshot>,
    pub(crate) merge_cfg: MergeConfig,
    pub(crate) last_good_hook_by_file: BTreeMap<PathBuf, AgentSession>,
}

impl Default for AgentSignalState {
    fn default() -> Self {
        Self::new()
    }
}

impl AgentSignalState {
    pub(crate) fn new() -> Self {
        Self {
            tracker: ProcessActivityTracker::new(),
            prev_snapshot: None,
            merge_cfg: MergeConfig {
                completed_dwell_seconds: 8.0,
                exit_grace_seconds: 2.5,
            },
            last_good_hook_by_file: BTreeMap::new(),
        }
    }

    pub(crate) fn prev_by_key(&self) -> BTreeMap<String, AgentSession> {
        let mut out = BTreeMap::new();
        if let Some(snap) = self.prev_snapshot.as_ref() {
            for s in &snap.sessions {
                out.insert(s.session_key.clone(), s.clone());
            }
        }
        out
    }

    pub(crate) fn commit(
        &mut self,
        hooks: &[AgentSession],
        procs: &[AgentSession],
        logs: &[AgentSession],
        prefs: &AgentPreferences,
        now: DateTime<Utc>,
    ) -> AgentActivitySnapshot {
        let snap = merge_agent_signals(
            hooks,
            procs,
            logs,
            prefs,
            self.prev_snapshot.as_ref(),
            now,
            self.merge_cfg,
        );
        self.prev_snapshot = Some(snap.clone());
        snap
    }
}

pub(crate) fn hook_ttl_for_phase(phase: &str) -> f64 {
    match phase {
        "completed" => HOOK_COMPLETED_TTL_SECS,
        "waiting_approval" => HOOK_WAITING_TTL_SECS,
        "waiting" => HOOK_STANDBY_WAITING_TTL_SECS,
        _ => HOOK_RUNNING_TTL_SECS,
    }
}

#[inline(never)]
fn parse_iso_utc(raw: Option<&Value>) -> Option<DateTime<Utc>> {
    let s = raw?.as_str()?.trim();
    if s.is_empty() {
        return None;
    }
    let norm = s.replace('Z', "+00:00");
    DateTime::parse_from_rfc3339(&norm)
        .ok()
        .map(|dt| dt.with_timezone(&Utc))
}

fn is_hook_session_alive(
    sess: &AgentSession,
    alive_pids: Option<&HashSet<u32>>,
    now: DateTime<Utc>,
) -> bool {
    let age = (now - sess.updated_at).num_milliseconds() as f64 / 1000.0;
    if age < -5.0 {
        return false;
    }
    let phase = sess.phase.as_str();
    let is_pid_alive = alive_pids
        .zip(sess.pid)
        .is_some_and(|(set, p)| set.contains(&p));
    let pid_dead = alive_pids
        .zip(sess.pid)
        .is_some_and(|(set, p)| !set.contains(&p));
    let dead_pid = if phase == "waiting" {
        pid_dead
    } else {
        pid_dead && (phase != "completed" || age > HOOK_COMPLETED_TTL_SECS)
    };
    let expired = if phase == "waiting" {
        age > HOOK_STANDBY_WAITING_TTL_SECS
    } else {
        let ttl = if is_pid_alive && matches!(phase, "running" | "waiting_approval") {
            HOOK_ALIVE_PID_MAX_TTL_SECS
        } else {
            hook_ttl_for_phase(phase)
        };
        age > ttl
    };
    !expired && !dead_pid
}

fn retain_cached_hook(
    cache: &mut BTreeMap<PathBuf, AgentSession>,
    path: &Path,
    alive_pids: Option<&HashSet<u32>>,
    now: DateTime<Utc>,
    out: &mut Vec<AgentSession>,
) {
    if let Some(prev) = cache.get(path) {
        if is_hook_session_alive(prev, alive_pids, now) {
            out.push(prev.clone());
        } else {
            cache.remove(path);
        }
    }
}

/// Strictly read-only reader for `<data_dir>/agent-state/*.json` matching `hooks.py`.
/// Retains the last-known-good frame on transient half-written/locked JSON reads while TTL holds.
#[inline(never)]
pub(crate) fn read_hook_sessions_retained(
    state_dir: &Path,
    alive_pids: Option<&HashSet<u32>>,
    now: DateTime<Utc>,
    cache: &mut BTreeMap<PathBuf, AgentSession>,
) -> Vec<AgentSession> {
    if is_unsafe_path(state_dir) || !state_dir.is_dir() {
        cache.clear();
        return Vec::new();
    }
    let Ok(entries) = fs::read_dir(state_dir) else {
        cache.retain(|_, s| is_hook_session_alive(s, alive_pids, now));
        return cache.values().cloned().collect();
    };
    let mut paths: Vec<_> = entries.flatten().map(|e| e.path()).collect();
    crate::small_sort::sort_by(&mut paths, |a, b| a.cmp(b));
    let present: HashSet<&Path> = paths.iter().map(PathBuf::as_path).collect();
    cache.retain(|k, _| present.contains(k.as_path()));

    let mut out = Vec::new();
    for path in paths {
        let fname = path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or_default();
        if fname.starts_with('.') || !fname.ends_with(".json") || is_unsafe_path(&path) {
            continue;
        }
        let Ok(meta) = fs::symlink_metadata(&path) else {
            retain_cached_hook(cache, &path, alive_pids, now, &mut out);
            continue;
        };
        if !meta.is_file() || meta.len() > MAX_STATE_FILE_BYTES {
            cache.remove(&path);
            continue;
        }
        if meta.len() == 0 {
            retain_cached_hook(cache, &path, alive_pids, now, &mut out);
            continue;
        }
        let Ok(raw) = fs::read_to_string(&path) else {
            retain_cached_hook(cache, &path, alive_pids, now, &mut out);
            continue;
        };
        let Ok(doc) = serde_json::from_str::<Value>(&raw) else {
            retain_cached_hook(cache, &path, alive_pids, now, &mut out);
            continue;
        };
        if doc.get("schema_version").and_then(Value::as_u64) != Some(u64::from(HOOK_SCHEMA_VERSION))
        {
            cache.remove(&path);
            continue;
        }
        let Some(agent_id) = doc
            .get("agent_id")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
        else {
            cache.remove(&path);
            continue;
        };
        let Some(phase) = doc.get("phase").and_then(Value::as_str) else {
            cache.remove(&path);
            continue;
        };
        if !AGENT_PHASES.contains(&phase) {
            cache.remove(&path);
            continue;
        }
        let Some(updated_at) = parse_iso_utc(doc.get("updated_at")) else {
            cache.remove(&path);
            continue;
        };
        let started_at = parse_iso_utc(doc.get("started_at"));
        let valid_pid = doc
            .get("pid")
            .and_then(Value::as_u64)
            .and_then(|v| u32::try_from(v).ok())
            .filter(|&p| p > 0);
        let source = match doc.get("source").and_then(Value::as_str) {
            Some("state_file") => "state_file",
            _ => "hook",
        };
        let raw_sid = {
            let s = sanitize_id(
                doc.get("session_id")
                    .and_then(Value::as_str)
                    .unwrap_or("default"),
                64,
            );
            if s.is_empty() {
                "default".to_string()
            } else {
                s
            }
        };
        let is_sub = doc
            .get("is_subagent")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let parent_sid = doc
            .get("parent_session_id")
            .and_then(Value::as_str)
            .map(|s| sanitize_id(s, 64))
            .filter(|s| !s.is_empty());
        let sub_id = doc
            .get("subagent_id")
            .and_then(Value::as_str)
            .map(|s| sanitize_id(s, 64))
            .filter(|s| !s.is_empty());
        let sub_type = doc
            .get("subagent_type")
            .and_then(Value::as_str)
            .map(|s| sanitize_detail(s, 28))
            .unwrap_or_default();
        let detail = doc
            .get("detail")
            .and_then(Value::as_str)
            .map(|s| sanitize_detail(s, 60))
            .unwrap_or_default();
        let session_key = if is_sub {
            format!(
                "hook:{agent_id}:{}:sub:{}",
                parent_sid.as_deref().unwrap_or("orphan"),
                sub_id.as_deref().unwrap_or("subagent")
            )
        } else {
            format!("hook:{agent_id}:{raw_sid}")
        };

        if let Ok(sess) = AgentSession::try_new(
            agent_id,
            agent_display_label(agent_id, false),
            phase,
            source,
            session_key,
            detail,
            started_at,
            updated_at,
            valid_pid,
            is_sub,
            parent_sid.as_deref(),
            sub_id.as_deref(),
            sub_type,
            "",
            "",
            None,
            None,
        ) {
            if is_hook_session_alive(&sess, alive_pids, now) {
                cache.insert(path, sess.clone());
                out.push(sess);
            } else {
                cache.remove(&path);
            }
        } else {
            cache.remove(&path);
        }
    }
    out
}

/// Apply PM/QA ruling #3 layered idle filter:
/// - `ACTIVE_PHASES` kept as-is (already TTL-gated upstream).
/// - When `include_idle == true`, keep only non-dead-PID `idle` rows with `age <= 3600s`,
///   capped at the `10` most recent `idle` rows.
/// - When `include_idle == false`, drop all `idle` rows (parent keepalive handled by grouping).
#[inline(never)]
pub(crate) fn filter_idle_sessions(
    snap: &AgentActivitySnapshot,
    alive_pids: Option<&HashSet<u32>>,
    now: DateTime<Utc>,
    include_idle: bool,
) -> AgentActivitySnapshot {
    let mut active = Vec::new();
    let mut top_idle: Vec<AgentSession> = Vec::with_capacity(IDLE_MAX_COUNT);
    for s in &snap.sessions {
        if ACTIVE_PHASES.contains(&s.phase.as_str()) {
            active.push(s.clone());
            continue;
        }
        if !include_idle {
            continue;
        }
        if let (Some(set), Some(pid)) = (alive_pids, s.pid) {
            if !set.contains(&pid) {
                continue;
            }
        }
        let age = (now - s.updated_at).num_milliseconds() as f64 / 1000.0;
        if (-5.0..=IDLE_MAX_AGE_SECS).contains(&age) {
            // Top-10 insertion keeps `drift::sort`/`quicksort` out of `.text`.
            let pos = top_idle
                .iter()
                .position(|x| s.updated_at > x.updated_at)
                .unwrap_or(top_idle.len());
            if pos < IDLE_MAX_COUNT {
                top_idle.insert(pos, s.clone());
                if top_idle.len() > IDLE_MAX_COUNT {
                    top_idle.pop();
                }
            }
        }
    }
    active.extend(top_idle);
    AgentActivitySnapshot {
        sessions: active,
        observed_at: Some(now),
    }
}

pub(crate) fn is_orca_session(s: &AgentSession) -> bool {
    s.source == "orca_session"
        || s.host_app.eq_ignore_ascii_case("orca")
        || s.orca_session_id.is_some()
}

pub(crate) fn str_to_phase(s: &str) -> AgentPhase {
    match s {
        "running" => AgentPhase::Running,
        "waiting_approval" => AgentPhase::WaitingApproval,
        "waiting" => AgentPhase::Waiting,
        "completed" => AgentPhase::Completed,
        "error" | "failed" => AgentPhase::Error,
        _ => AgentPhase::Idle,
    }
}

#[inline(never)]
fn elapsed_pair(sess: &AgentSession, now: DateTime<Utc>) -> (String, Option<u64>) {
    if !matches!(sess.phase.as_str(), "running" | "waiting_approval") {
        return (String::new(), None);
    }
    let Some(start) = sess.started_at else {
        return (String::new(), None);
    };
    let secs = (now - start).num_seconds().max(0) as u64;
    (format_agent_elapsed_display(secs), Some(secs))
}

#[inline(never)]
fn build_agent_views_keyed(
    snap: &AgentActivitySnapshot,
    include_idle: bool,
    now: DateTime<Utc>,
) -> (Vec<AgentRowView>, Vec<String>, Vec<AgentGroupView>) {
    let groups = group_agent_sessions(Some(snap), include_idle);
    let mut flat = Vec::new();
    let mut flat_keys = Vec::new();
    let mut view_groups = Vec::new();
    for (idx, g) in groups.into_iter().enumerate() {
        let waiting_for_subagents = g.parent_waiting_subagents;
        let group_id = if !g.group_key.is_empty() {
            g.group_key.clone()
        } else {
            format!("grp-{idx}")
        };
        let is_orphan = g.parent.is_none();
        let fallback_title = g.parent_title(false);
        let parent_ws = g
            .parent
            .as_ref()
            .map(|p| p.workspace_label.clone())
            .unwrap_or_default();
        let parent_phase = str_to_phase(g.display_phase(false));
        let collapsed_phase = str_to_phase(g.display_phase(true));
        let sub_len = g.subagents.len();
        let mut sub_meta: Vec<(AgentSession, String, String, String, bool)> =
            Vec::with_capacity(sub_len);
        for s in g.subagents {
            let child_orca = is_orca_session(&s);
            let (badge_zh, custom_name) = normalize_subagent_role_zh(&s.subagent_type, child_orca);
            let brand_short = agent_display_label(&s.agent_id, true);
            let base_title = format_subagent_title(
                &brand_short,
                custom_name.as_deref(),
                &s.workspace_label,
                &parent_ws,
                is_orphan,
            );
            sub_meta.push((s, badge_zh, base_title, String::new(), child_orca));
        }
        let disambig_in: Vec<(&str, &str, &str)> = sub_meta
            .iter()
            .map(|(s, badge, title, _, _)| (s.agent_id.as_str(), badge.as_str(), title.as_str()))
            .collect();
        let final_titles = disambiguate_sibling_titles(&disambig_in);
        for (m, t) in sub_meta.iter_mut().zip(final_titles) {
            m.3 = t;
        }
        let subs: Vec<AgentRowView> = sub_meta
            .into_iter()
            .enumerate()
            .map(|(si, (s, badge_zh, _, title, child_orca))| {
                let (el, eb) = elapsed_pair(&s, now);
                AgentRowView {
                    title,
                    brand_id: s.agent_id.clone(),
                    phase: str_to_phase(&s.phase),
                    status_text: session_status_text(&s, false, false),
                    is_subagent: true,
                    is_last_child: si + 1 == sub_len,
                    elapsed_label: el,
                    subagent_count: 0,
                    subagent_kind: badge_zh,
                    elapsed_base_secs: eb,
                    is_orca: child_orca,
                    is_bot: s.is_bot,
                    source: s.source,
                    workspace: (!s.workspace_label.is_empty()).then_some(s.workspace_label),
                }
            })
            .collect();
        let (parent_row, raw_status) = match g.parent.as_ref() {
            Some(p) => {
                let (el, eb) = elapsed_pair(p, now);
                let st = session_status_text(p, false, waiting_for_subagents);
                let pr = AgentRowView {
                    title: fallback_title,
                    brand_id: p.agent_id.clone(),
                    phase: parent_phase,
                    status_text: st.clone(),
                    is_subagent: false,
                    is_last_child: false,
                    elapsed_label: el,
                    subagent_count: sub_len,
                    subagent_kind: String::new(),
                    elapsed_base_secs: eb,
                    is_orca: is_orca_session(p) || g.host_app.eq_ignore_ascii_case("orca"),
                    is_bot: p.is_bot,
                    source: p.source.clone(),
                    workspace: (!p.workspace_label.is_empty()).then(|| p.workspace_label.clone()),
                };
                flat.push(pr.clone());
                flat_keys.push(group_id.clone());
                for sub in &subs {
                    flat.push(sub.clone());
                    flat_keys.push(group_id.clone());
                }
                (pr, st)
            }
            None => {
                for (si, sub) in subs.iter().enumerate() {
                    flat.push(sub.clone());
                    flat_keys.push(format!("orphan:{group_id}:{si}"));
                }
                let lead = subs.first().cloned().unwrap_or_else(|| AgentRowView {
                    title: fallback_title,
                    brand_id: g.agent_id.clone(),
                    phase: parent_phase,
                    status_text: "等待中".to_string(),
                    is_subagent: true,
                    is_last_child: true,
                    elapsed_label: String::new(),
                    subagent_count: 0,
                    subagent_kind: "子代理".to_string(),
                    elapsed_base_secs: None,
                    is_orca: g.host_app.eq_ignore_ascii_case("orca"),
                    is_bot: false,
                    source: String::new(),
                    workspace: (!g.workspace_label.is_empty()).then(|| g.workspace_label.clone()),
                });
                let st = lead.status_text.clone();
                (lead, st)
            }
        };
        view_groups.push(AgentGroupView {
            id: group_id,
            parent: parent_row,
            collapsed_phase,
            raw_status,
            waiting_for_subagents: !is_orphan && waiting_for_subagents,
            subagents: subs,
            is_orphan,
        });
    }
    (flat, flat_keys, view_groups)
}

/// Project an `AgentActivitySnapshot` into grouped rows (`AgentGroupView`) and flat rows.
#[cfg(test)]
#[inline(never)]
pub(crate) fn build_agent_views_from_snapshot(
    snap: &AgentActivitySnapshot,
    include_idle: bool,
    now: DateTime<Utc>,
) -> (Vec<AgentRowView>, Vec<AgentGroupView>) {
    let (flat, _, groups) = build_agent_views_keyed(snap, include_idle, now);
    (flat, groups)
}

/// Output bundle decoupling Overview (`include_idle=true`) from Island (`island_show_idle`).
#[derive(Debug, Default)]
pub struct CollectedAgentBundle {
    pub island_rows: Vec<AgentRowView>,
    pub island_group_keys: Vec<String>,
    pub overview_groups: Vec<AgentGroupView>,
    pub summary_pill_text: String,
    pub summary_pill_tone: String,
}

#[inline(never)]
pub fn build_agent_bundle(
    snap: &AgentActivitySnapshot,
    alive_pids: Option<&HashSet<u32>>,
    island_show_idle: bool,
    now: DateTime<Utc>,
) -> CollectedAgentBundle {
    let ov_snap = filter_idle_sessions(snap, alive_pids, now, true);
    let isl_snap = filter_idle_sessions(snap, alive_pids, now, island_show_idle);
    let (_, _, overview_groups) = build_agent_views_keyed(&ov_snap, true, now);
    let (island_rows, island_group_keys, _) =
        build_agent_views_keyed(&isl_snap, island_show_idle, now);
    let (pill_text, pill_tone) = agent_summary_pill(Some(&ov_snap));
    CollectedAgentBundle {
        island_rows,
        island_group_keys,
        overview_groups,
        summary_pill_text: pill_text,
        summary_pill_tone: pill_tone.to_string(),
    }
}
