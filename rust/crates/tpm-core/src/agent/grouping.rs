#![forbid(unsafe_code)]

//! Conversation-scoped parent/subagent tree grouping and HUD visibility filtering.
//! Exact parity with `src/token_plan_monitor/agent/grouping.py`.
//!
//! Enforces `c0a0eae` invariant #6: parent-child effective phase aggregates
//! `min(parent, *children)` by `phase_priority`, and default group labels match Python.
//! Uses flat `Vec` lookups instead of 10+ local `BTreeMap`/`HashSet` monomorphizations
//! to keep release `.text` compact.

use chrono::Utc;
use serde::{Deserialize, Serialize};

use crate::agent::catalog::agent_display_label;
use crate::agent::grouping_format::{
    best_phase, cmp_subagent, dt_secs, short_conversation_tags, GENERIC_CONV_IDS,
};
use crate::agent::models::{is_active_phase, phase_priority, AgentActivitySnapshot, AgentSession};
use crate::agent::notifications::id_matches;

pub use crate::agent::grouping_format::{
    agent_summary_pill, format_elapsed, phase_label, session_status_text, source_label,
    subagent_display_role, PHASE_LABELS, PHASE_TONE_ROLES, SOURCE_LABELS,
};

/// Hierarchical group pairing one main session with its subagents (or one orphan subagent).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AgentTreeGroup {
    pub group_key: String,
    pub agent_id: String,
    pub parent: Option<AgentSession>,
    pub subagents: Vec<AgentSession>,
    pub effective_phase: String,
    pub conversation_id: String,
    pub conversation_tag: String,
    pub parent_waiting_subagents: bool,
    pub host_app: String,
    pub workspace_label: String,
}

impl AgentTreeGroup {
    pub fn has_waiting_subagent(&self) -> bool {
        self.subagents.iter().any(|s| s.phase == "waiting_approval")
    }

    pub fn parent_title(&self, short: bool) -> String {
        let base = if short {
            agent_display_label(&self.agent_id, true)
        } else if let Some(ref p) = self.parent {
            p.label.clone()
        } else {
            agent_display_label(&self.agent_id, false)
        };
        if !self.workspace_label.is_empty() {
            let max_len = if short { 14 } else { 22 };
            let ws = if self.workspace_label.chars().count() > max_len {
                let prefix: String = self.workspace_label.chars().take(max_len - 1).collect();
                format!("{}…", prefix.trim_end())
            } else {
                self.workspace_label.clone()
            };
            return format!("{base} · {ws}");
        }
        if !self.conversation_tag.is_empty() {
            format!("{base} · {}", self.conversation_tag)
        } else {
            base
        }
    }

    pub fn display_phase(&self, collapsed: bool) -> &str {
        if collapsed && self.has_waiting_subagent() {
            return "waiting_approval";
        }
        if collapsed && self.parent.is_some() {
            return &self.effective_phase;
        }
        self.parent
            .as_ref()
            .map(|p| p.phase.as_str())
            .unwrap_or(&self.effective_phase)
    }
}

#[inline(never)]
pub fn visible_hud_sessions(
    snapshot: Option<&AgentActivitySnapshot>,
    include_idle: bool,
) -> Vec<AgentSession> {
    let Some(snap) = snapshot else {
        return Vec::new();
    };
    if snap.sessions.is_empty() {
        return Vec::new();
    }
    if include_idle {
        return snap.sessions.clone();
    }
    let mut active_sub_parents: Vec<(&str, &str)> = Vec::new();
    let mut active_sub_parent_orca_ids: Vec<&str> = Vec::new();
    for s in &snap.sessions {
        if s.is_subagent && is_active_phase(&s.phase) {
            if let Some(ref pid) = s.parent_session_id {
                let p = pid.trim();
                if !p.is_empty() {
                    active_sub_parents.push((s.agent_id.as_str(), p));
                }
            }
            if let Some(ref poid) = s.parent_orca_session_id {
                let p = poid.trim();
                if !p.is_empty() && !active_sub_parent_orca_ids.contains(&p) {
                    active_sub_parent_orca_ids.push(p);
                }
            }
        }
    }
    let mut kept = Vec::new();
    for s in &snap.sessions {
        if is_active_phase(&s.phase) {
            kept.push(s.clone());
            continue;
        }
        if !s.is_subagent && !matches!(s.source.as_str(), "process" | "process_active") {
            if s.orca_session_id
                .as_deref()
                .is_some_and(|oid| active_sub_parent_orca_ids.contains(&oid))
            {
                kept.push(s.clone());
                continue;
            }
            let root_id = s.key_suffix();
            if active_sub_parents
                .iter()
                .any(|&(aid, p)| aid == s.agent_id && (p == root_id || id_matches(p, root_id)))
            {
                kept.push(s.clone());
            }
        }
    }
    kept
}

fn time_key_for(sessions: &[&AgentSession], eff_phase: &str) -> f64 {
    if matches!(eff_phase, "running" | "waiting_approval") {
        sessions
            .iter()
            .filter(|s| matches!(s.phase.as_str(), "running" | "waiting_approval"))
            .filter_map(|s| s.started_at.map(dt_secs))
            .fold(f64::INFINITY, f64::min)
    } else {
        -sessions
            .iter()
            .map(|s| dt_secs(s.updated_at))
            .fold(f64::NEG_INFINITY, f64::max)
    }
}

/// Group flat sessions into parent -> subagent hierarchy plus orphan subagents.
#[inline(never)]
pub fn group_agent_sessions(
    snapshot: Option<&AgentActivitySnapshot>,
    include_idle: bool,
) -> Vec<AgentTreeGroup> {
    let sessions = visible_hud_sessions(snapshot, include_idle);
    if sessions.is_empty() {
        return Vec::new();
    }

    let mains: Vec<&AgentSession> = sessions.iter().filter(|s| !s.is_subagent).collect();
    let subs: Vec<&AgentSession> = sessions.iter().filter(|s| s.is_subagent).collect();

    let mut children: Vec<Vec<&AgentSession>> = vec![Vec::new(); mains.len()];
    let mut main_orca_ids: Vec<&str> = Vec::with_capacity(mains.len());
    for m in &mains {
        let oid = m.orca_session_id.as_deref().unwrap_or("");
        if !oid.is_empty() {
            main_orca_ids.push(oid);
        } else if m.source == "orca_session" {
            main_orca_ids.push(m.key_suffix());
        } else {
            main_orca_ids.push("");
        }
    }

    let find_main_by_orca = |oid: &str| -> Option<usize> {
        if oid.is_empty() {
            return None;
        }
        main_orca_ids.iter().rposition(|&x| x == oid)
    };
    let find_main_exact = |agent_id: &str, key: &str| -> Option<usize> {
        mains.iter().rposition(|m| {
            if m.agent_id != agent_id {
                return false;
            }
            if m.key_suffix() == key {
                return true;
            }
            m.pid.is_some_and(|p| format!("pid:{p}") == key)
        })
    };

    let mut unmatched_subs: Vec<&AgentSession> = Vec::new();
    let mut unmatched_parent_ids: Vec<(&str, &str)> = Vec::new();
    for &sub in &subs {
        let parent_orca = sub.parent_orca_session_id.as_deref().unwrap_or("").trim();
        let parent_sid = sub.parent_session_id.as_deref().unwrap_or("").trim();
        let mut matched = find_main_by_orca(parent_orca);
        if matched.is_none() {
            matched = find_main_by_orca(parent_sid);
        }
        if matched.is_none() && !parent_sid.is_empty() {
            matched = find_main_exact(&sub.agent_id, parent_sid);
            if matched.is_none() && parent_sid.chars().count() >= 8 {
                matched = mains.iter().position(|c| {
                    c.agent_id == sub.agent_id && id_matches(c.key_suffix(), parent_sid)
                });
            }
        }
        if let Some(mi) = matched {
            children[mi].push(sub);
        } else {
            unmatched_subs.push(sub);
            if !parent_sid.is_empty()
                && !GENERIC_CONV_IDS.contains(&parent_sid.to_lowercase().as_str())
                && !unmatched_parent_ids
                    .iter()
                    .any(|&(a, p)| a == sub.agent_id && p == parent_sid)
            {
                unmatched_parent_ids.push((sub.agent_id.as_str(), parent_sid));
            }
        }
    }

    let mut orphans: Vec<&AgentSession> = Vec::new();
    for sub in unmatched_subs {
        let parent_sid = sub.parent_session_id.as_deref().unwrap_or("").trim();
        let mut same_count = 0usize;
        let mut same_idx = 0usize;
        for (i, m) in mains.iter().enumerate() {
            if m.agent_id == sub.agent_id {
                same_count += 1;
                same_idx = i;
            }
        }
        let distinct_unmatched = unmatched_parent_ids
            .iter()
            .filter(|&&(a, _)| a == sub.agent_id)
            .count();
        if same_count == 1
            && distinct_unmatched <= 1
            && (parent_sid.is_empty()
                || matches!(
                    mains[same_idx].source.as_str(),
                    "process" | "process_active"
                ))
        {
            children[same_idx].push(sub);
        } else {
            orphans.push(sub);
        }
    }

    let mut orphan_buckets: Vec<(&str, &str, Vec<&AgentSession>)> = Vec::new();
    let mut bare_orphans: Vec<&AgentSession> = Vec::new();
    for sub in orphans {
        let parent_sid = sub.parent_session_id.as_deref().unwrap_or("").trim();
        if !parent_sid.is_empty() && !GENERIC_CONV_IDS.contains(&parent_sid.to_lowercase().as_str())
        {
            if let Some(b) = orphan_buckets
                .iter_mut()
                .find(|(a, p, _)| *a == sub.agent_id && *p == parent_sid)
            {
                b.2.push(sub);
            } else {
                orphan_buckets.push((sub.agent_id.as_str(), parent_sid, vec![sub]));
            }
        } else {
            bare_orphans.push(sub);
        }
    }

    let mut groups: Vec<((u8, u8, f64, String), AgentTreeGroup)> = Vec::new();
    for (mi, m) in mains.into_iter().enumerate() {
        let mut child_refs = std::mem::take(&mut children[mi]);
        crate::small_sort::sort_by(&mut child_refs, |a, b| cmp_subagent(a, b));
        let mut all_in_group = vec![m];
        all_in_group.extend(child_refs.iter().copied());
        let eff_phase = best_phase(&all_in_group);
        let time_key = time_key_for(&all_in_group, &eff_phase);
        let waiting_subs = matches!(m.phase.as_str(), "completed" | "waiting" | "idle")
            && child_refs
                .iter()
                .any(|s| matches!(s.phase.as_str(), "running" | "waiting_approval"));
        let root_id = m.key_suffix();
        let conv_id = if GENERIC_CONV_IDS.contains(&root_id.to_lowercase().as_str()) {
            String::new()
        } else {
            root_id.to_string()
        };
        let host_app = if !m.host_app.is_empty() {
            m.host_app.clone()
        } else {
            child_refs
                .iter()
                .find(|s| !s.host_app.is_empty())
                .map(|s| s.host_app.clone())
                .unwrap_or_default()
        };
        let ws_label = if !m.workspace_label.is_empty() {
            m.workspace_label.clone()
        } else {
            child_refs
                .iter()
                .find(|s| !s.workspace_label.is_empty())
                .map(|s| s.workspace_label.clone())
                .unwrap_or_default()
        };
        let sort_key = (
            phase_priority(&eff_phase),
            0,
            time_key,
            m.session_key.clone(),
        );
        groups.push((
            sort_key,
            AgentTreeGroup {
                group_key: m.session_key.clone(),
                agent_id: m.agent_id.clone(),
                parent: Some(m.clone()),
                subagents: child_refs.into_iter().cloned().collect(),
                effective_phase: eff_phase,
                conversation_id: conv_id,
                conversation_tag: String::new(),
                parent_waiting_subagents: waiting_subs,
                host_app,
                workspace_label: ws_label,
            },
        ));
    }

    for (agent_id, parent_sid, mut bucket) in orphan_buckets {
        crate::small_sort::sort_by(&mut bucket, |a, b| cmp_subagent(a, b));
        if bucket.len() >= 2 {
            let eff_phase = best_phase(&bucket);
            let time_key = time_key_for(&bucket, &eff_phase);
            let latest_upd = bucket
                .iter()
                .map(|s| s.updated_at)
                .max()
                .unwrap_or_else(Utc::now);
            let waiting_subs = bucket
                .iter()
                .any(|s| matches!(s.phase.as_str(), "running" | "waiting_approval"));
            let host_app = bucket
                .iter()
                .find(|s| !s.host_app.is_empty())
                .map(|s| s.host_app.clone())
                .unwrap_or_default();
            let ws_label = bucket
                .iter()
                .find(|s| !s.workspace_label.is_empty())
                .map(|s| s.workspace_label.clone())
                .unwrap_or_default();
            let virt_key = format!("conv:{agent_id}:{parent_sid}");
            let virt_parent = AgentSession {
                agent_id: agent_id.to_string(),
                label: bucket[0].label.clone(),
                phase: "idle".to_string(),
                source: bucket[0].source.clone(),
                session_key: virt_key.clone(),
                detail: "等待中".to_string(),
                started_at: None,
                updated_at: latest_upd,
                pid: None,
                is_subagent: false,
                parent_session_id: None,
                subagent_id: None,
                subagent_type: String::new(),
                host_app: host_app.clone(),
                workspace_label: ws_label.clone(),
                orca_session_id: None,
                parent_orca_session_id: None,
                is_bot: false,
            }
            .normalized();
            let sort_key = (phase_priority(&eff_phase), 0, time_key, virt_key.clone());
            groups.push((
                sort_key,
                AgentTreeGroup {
                    group_key: virt_key,
                    agent_id: agent_id.to_string(),
                    parent: Some(virt_parent),
                    subagents: bucket.into_iter().cloned().collect(),
                    effective_phase: eff_phase,
                    conversation_id: parent_sid.to_string(),
                    conversation_tag: String::new(),
                    parent_waiting_subagents: waiting_subs,
                    host_app,
                    workspace_label: ws_label,
                },
            ));
        } else {
            bare_orphans.extend(bucket);
        }
    }

    for sub in bare_orphans {
        let time_key = if matches!(sub.phase.as_str(), "running" | "waiting_approval") {
            sub.started_at.map(dt_secs).unwrap_or(f64::INFINITY)
        } else {
            -dt_secs(sub.updated_at)
        };
        let raw_conv = sub.parent_session_id.as_deref().unwrap_or("").trim();
        let conv_id = if GENERIC_CONV_IDS.contains(&raw_conv.to_lowercase().as_str()) {
            String::new()
        } else {
            raw_conv.to_string()
        };
        let sort_key = (
            phase_priority(&sub.phase),
            1,
            time_key,
            sub.session_key.clone(),
        );
        groups.push((
            sort_key,
            AgentTreeGroup {
                group_key: sub.session_key.clone(),
                agent_id: sub.agent_id.clone(),
                parent: None,
                subagents: vec![sub.clone()],
                effective_phase: sub.phase.clone(),
                conversation_id: conv_id,
                conversation_tag: String::new(),
                parent_waiting_subagents: false,
                host_app: sub.host_app.clone(),
                workspace_label: sub.workspace_label.clone(),
            },
        ));
    }

    crate::small_sort::sort_by(&mut groups, |a, b| {
        a.0 .0
            .cmp(&b.0 .0)
            .then_with(|| a.0 .1.cmp(&b.0 .1))
            .then_with(|| a.0 .2.total_cmp(&b.0 .2))
            .then_with(|| a.0 .3.cmp(&b.0 .3))
    });
    let mut ordered: Vec<AgentTreeGroup> = groups.into_iter().map(|(_, g)| g).collect();

    let mut conv_ids_by_agent: Vec<(String, Vec<String>)> = Vec::new();
    for g in &ordered {
        if g.conversation_id.is_empty() {
            continue;
        }
        if let Some((_, list)) = conv_ids_by_agent
            .iter_mut()
            .find(|(aid, _)| aid == &g.agent_id)
        {
            list.push(g.conversation_id.clone());
        } else {
            conv_ids_by_agent.push((g.agent_id.clone(), vec![g.conversation_id.clone()]));
        }
    }
    for (aid, cids) in conv_ids_by_agent {
        if cids.len() < 2 {
            continue;
        }
        let tags = short_conversation_tags(&cids);
        for g in &mut ordered {
            if g.agent_id == aid {
                if let Some(tag) = tags.get(&g.conversation_id) {
                    g.conversation_tag = tag.clone();
                }
            }
        }
    }
    ordered
}
