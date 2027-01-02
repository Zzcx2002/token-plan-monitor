#![forbid(unsafe_code)]

//! Orca session fusion, authoritative parent-child promotion, and deduplication.
//! Exact parity with `src/token_plan_monitor/agent/orca_fusion.py`.
//!
//! Priority order:
//! `orchestration.db` dispatch_contexts > `journal_item_subagent_names` / `journal_items`
//! embedded metadata > log heuristics.
//! Child sessions captured as main sessions are promoted in-place (`is_subagent = true`)
//! without synthesizing cross-agent ghost waiting parents.

use std::collections::BTreeMap;

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

use crate::agent::models::{phase_priority, AgentSession};
use crate::agent::notifications::id_matches;
use crate::agent::orca_discovery::OrcaSessionIndex;
use crate::agent::orca_orchestration::OrcaOrchestrationSnapshot;

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrcaParentResolution {
    pub orca_session_id: Option<String>,
    pub parent_orca_session_id: Option<String>,
    pub parent_native_session_id: Option<String>,
    pub role_hint: String,
}

/// Resolve authoritative parent-child attribution from Orca DBs.
/// Priority: `orchestration.db` > `journal_item_subagent_names` / embedded metadata.
#[inline(never)]
pub fn resolve_authoritative_orca_parent(
    orca_session_id: Option<&str>,
    agent_id: &str,
    native_session_id: &str,
    orca_index: Option<&OrcaSessionIndex>,
    orchestration: Option<&OrcaOrchestrationSnapshot>,
) -> OrcaParentResolution {
    let mut resolved_orca = orca_session_id.unwrap_or("").trim().to_string();
    if resolved_orca.is_empty() {
        if let Some(idx) = orca_index {
            if !agent_id.is_empty() && !native_session_id.is_empty() {
                if let Some(info) = idx.lookup_by_native_id(agent_id, native_session_id) {
                    resolved_orca = info.orca_session_id.clone();
                }
            }
        }
    }

    let mut parent_orca: Option<String> = None;
    let mut role_hint = String::new();
    if let Some(orch) = orchestration {
        if !resolved_orca.is_empty() {
            if let Some(rec) = orch.parent_for_session(&resolved_orca) {
                if !rec.creator_orca_session_id.is_empty()
                    && rec.creator_orca_session_id != resolved_orca
                {
                    parent_orca = Some(rec.creator_orca_session_id.clone());
                    role_hint = rec.role_label().to_string();
                }
            }
        }
    }

    if parent_orca.is_none() {
        if let Some(idx) = orca_index {
            if !idx.embedded_subagent_parents.is_empty() {
                for cand in [resolved_orca.as_str(), native_session_id] {
                    if cand.is_empty() {
                        continue;
                    }
                    if let Some((p_sid, grp_key)) = idx.embedded_subagent_parents.get(cand) {
                        if !p_sid.is_empty() && p_sid != cand && p_sid != &resolved_orca {
                            parent_orca = Some(p_sid.clone());
                            if role_hint.is_empty() {
                                role_hint = if grp_key.is_empty() {
                                    "Subagent".to_string()
                                } else {
                                    grp_key.clone()
                                };
                            }
                            break;
                        }
                    }
                }
            }
        }
    }

    let mut parent_native: Option<String> = None;
    if let (Some(p_orca), Some(idx)) = (&parent_orca, orca_index) {
        if let Some(p_info) = idx.lookup_by_orca_session_id(p_orca) {
            if let Some(first_nid) = p_info.native_session_ids.first() {
                parent_native = Some(first_nid.clone());
            }
        }
    }

    OrcaParentResolution {
        orca_session_id: (!resolved_orca.is_empty()).then_some(resolved_orca),
        parent_orca_session_id: parent_orca,
        parent_native_session_id: parent_native,
        role_hint,
    }
}

fn match_merged_for_orca(
    orca_sess: &AgentSession,
    merged: &BTreeMap<String, AgentSession>,
) -> Option<String> {
    if orca_sess.is_remote_session() {
        return None;
    }
    let orca_sid_attr = orca_sess.orca_session_id.as_deref().unwrap_or("").trim();
    let orca_root = orca_sess.key_suffix();
    let orca_sub = orca_sess.subagent_id.as_deref().unwrap_or("").trim();

    for (key, target) in merged {
        if target.is_remote_session() {
            continue;
        }
        if !orca_sid_attr.is_empty()
            && target
                .orca_session_id
                .as_deref()
                .is_some_and(|t| t == orca_sid_attr)
        {
            return Some(key.clone());
        }
        if target.agent_id != orca_sess.agent_id {
            continue;
        }
        let t_root = target.key_suffix();
        let t_sub = target.subagent_id.as_deref().unwrap_or("").trim();
        for a in [orca_root, orca_sub] {
            if a.is_empty() || a == "default" {
                continue;
            }
            for b in [t_root, t_sub] {
                if !b.is_empty() && b != "default" && id_matches(a, b) {
                    return Some(key.clone());
                }
            }
        }
    }
    None
}

fn fuse_phase(
    target: &AgentSession,
    orca_sess: &AgentSession,
    prev_target: Option<&AgentSession>,
) -> (String, String, Option<DateTime<Utc>>) {
    let t_prio = phase_priority(&target.phase);
    let o_prio = phase_priority(&orca_sess.phase);

    // Monotonic completed -> waiting guard: never bounce waiting back to stale completed.
    if let Some(prev) = prev_target {
        if prev.phase == "waiting"
            && target.phase == "completed"
            && orca_sess.phase == "waiting"
            && target.updated_at <= prev.updated_at
        {
            let detail = if orca_sess.detail.is_empty() {
                "等待输入".to_string()
            } else {
                orca_sess.detail.clone()
            };
            return ("waiting".to_string(), detail, None);
        }
    }

    if orca_sess.phase == "waiting_approval" && target.phase != "waiting_approval" {
        let started_at = target.started_at.or_else(|| {
            prev_target
                .filter(|p| matches!(p.phase.as_str(), "running" | "waiting_approval"))
                .and_then(|p| p.started_at)
                .or(orca_sess.started_at)
                .or(Some(target.updated_at))
        });
        let detail = if orca_sess.detail.is_empty() {
            target.detail.clone()
        } else {
            orca_sess.detail.clone()
        };
        return ("waiting_approval".to_string(), detail, started_at);
    }

    if o_prio < t_prio {
        let started_at = if matches!(orca_sess.phase.as_str(), "waiting" | "idle") {
            None
        } else {
            target.started_at.or(orca_sess.started_at)
        };
        let detail = if orca_sess.detail.is_empty() {
            target.detail.clone()
        } else {
            orca_sess.detail.clone()
        };
        return (orca_sess.phase.clone(), detail, started_at);
    }

    let detail = if target.detail.is_empty() {
        orca_sess.detail.clone()
    } else {
        target.detail.clone()
    };
    (target.phase.clone(), detail, target.started_at)
}

fn is_generic_role_label(label: &str) -> bool {
    let trimmed = label.trim();
    trimmed.is_empty()
        || trimmed.eq_ignore_ascii_case("worker")
        || trimmed.eq_ignore_ascii_case("subagent")
        || trimmed == "子代理"
        || trimmed == "执行"
}

/// Merge Orca live/orchestration sessions into `merged` with in-place child promotion.
pub fn merge_orca_sessions(
    orca_sessions: &[AgentSession],
    prev_by_key: &BTreeMap<String, AgentSession>,
    merged: &mut BTreeMap<String, AgentSession>,
) {
    if orca_sessions.is_empty() {
        return;
    }

    for orca_sess in orca_sessions {
        if let Some(matched_key) = match_merged_for_orca(orca_sess, merged) {
            if let Some(matched_target) = merged.get(&matched_key).cloned() {
                let prev_target = prev_by_key.get(&matched_key);
                let (phase, detail, started_at) =
                    fuse_phase(&matched_target, orca_sess, prev_target);
                let ws_label = if matched_target.workspace_label.is_empty() {
                    orca_sess.workspace_label.clone()
                } else {
                    matched_target.workspace_label.clone()
                };
                let orca_sid = matched_target
                    .orca_session_id
                    .clone()
                    .or_else(|| orca_sess.orca_session_id.clone());
                let parent_orca = orca_sess
                    .parent_orca_session_id
                    .clone()
                    .or_else(|| matched_target.parent_orca_session_id.clone());

                // Authoritative Orca attribution promotes a main session in-place (no ghost parent).
                let is_sub =
                    matched_target.is_subagent || orca_sess.is_subagent || parent_orca.is_some();
                let parent_sid = if is_sub {
                    orca_sess
                        .parent_session_id
                        .clone()
                        .or_else(|| matched_target.parent_session_id.clone())
                        .or_else(|| parent_orca.clone())
                } else {
                    matched_target.parent_session_id.clone()
                };
                let sub_id = matched_target
                    .subagent_id
                    .clone()
                    .or_else(|| orca_sess.subagent_id.clone())
                    .or_else(|| is_sub.then(|| matched_target.key_suffix().to_string()));
                let sub_type = if is_sub {
                    let orca_role = orca_sess.subagent_type.trim();
                    let target_role = matched_target.subagent_type.trim();
                    if !orca_role.is_empty()
                        && (!is_generic_role_label(orca_role) || is_generic_role_label(target_role))
                    {
                        orca_sess.subagent_type.clone()
                    } else if !target_role.is_empty() {
                        matched_target.subagent_type.clone()
                    } else {
                        "执行".to_string()
                    }
                } else {
                    matched_target.subagent_type.clone()
                };

                let updated = AgentSession {
                    agent_id: matched_target.agent_id,
                    label: matched_target.label,
                    phase,
                    source: matched_target.source,
                    session_key: matched_target.session_key,
                    detail,
                    started_at,
                    updated_at: matched_target.updated_at.max(orca_sess.updated_at),
                    pid: matched_target.pid.or(orca_sess.pid),
                    is_subagent: is_sub,
                    parent_session_id: parent_sid,
                    subagent_id: sub_id,
                    subagent_type: sub_type,
                    host_app: "orca".to_string(),
                    workspace_label: ws_label,
                    orca_session_id: orca_sid,
                    parent_orca_session_id: parent_orca,
                    is_bot: matched_target.is_bot || orca_sess.is_bot,
                }
                .normalized();
                merged.insert(matched_key, updated);
                continue;
            }
        }

        let prev = prev_by_key.get(&orca_sess.session_key);
        let mut started_at = orca_sess.started_at;
        let mut updated_at = orca_sess.updated_at;
        let mut phase = orca_sess.phase.clone();
        let mut detail = orca_sess.detail.clone();

        if matches!(phase.as_str(), "running" | "waiting_approval") {
            if let Some(p) = prev {
                if p.started_at.is_some()
                    && matches!(p.phase.as_str(), "running" | "waiting_approval")
                {
                    started_at = p.started_at;
                }
            }
            if started_at.is_none() {
                started_at = Some(orca_sess.updated_at);
            }
        } else if phase == "completed" {
            if let Some(p) = prev {
                if p.phase == "waiting" && orca_sess.updated_at <= p.updated_at {
                    phase = "waiting".to_string();
                    detail = p.detail.clone();
                    started_at = None;
                    updated_at = p.updated_at;
                } else {
                    if p.started_at.is_some() {
                        started_at = p.started_at;
                    }
                    if p.phase == "completed" {
                        updated_at = p.updated_at;
                    }
                }
            }
        } else if phase == "waiting" {
            started_at = None;
        }

        let mut next = orca_sess.clone();
        next.phase = phase;
        next.detail = detail;
        next.started_at = started_at;
        next.updated_at = updated_at;
        merged.insert(next.session_key.clone(), next.normalized());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mk_sess(key: &str, src: &str, is_sub: bool, role: &str, orca_sid: &str) -> AgentSession {
        let now = DateTime::from_timestamp_millis(1_735_000_000_000).unwrap_or_else(Utc::now);
        AgentSession {
            agent_id: "claude_code".to_string(),
            label: "Claude Code".to_string(),
            phase: "running".to_string(),
            source: src.to_string(),
            session_key: key.to_string(),
            detail: String::new(),
            started_at: Some(now),
            updated_at: now,
            pid: None,
            is_subagent: is_sub,
            parent_session_id: is_sub.then(|| "p-1".to_string()),
            subagent_id: is_sub.then(|| "c-1".to_string()),
            subagent_type: role.to_string(),
            host_app: if src == "orca_session" { "orca" } else { "" }.to_string(),
            workspace_label: "saithe".to_string(),
            orca_session_id: Some(orca_sid.to_string()),
            parent_orca_session_id: is_sub.then(|| "p-1".to_string()),
            is_bot: false,
        }
    }

    #[test]
    fn generic_orca_role_never_overwrites_concrete_hook_role() {
        for hook_role in ["Explore", "code_reviewer"] {
            for generic in ["Worker", "worker", "Subagent", "SUBAGENT", "子代理", "执行"] {
                let mut merged = BTreeMap::new();
                merged.insert(
                    "hook:claude_code:c-1".to_string(),
                    mk_sess("hook:claude_code:c-1", "hook", true, hook_role, "o-1"),
                );
                let orca = [mk_sess(
                    "orca:claude_code:c-1",
                    "orca_session",
                    true,
                    generic,
                    "o-1",
                )];
                merge_orca_sessions(&orca, &BTreeMap::new(), &mut merged);
                assert_eq!(
                    merged["hook:claude_code:c-1"].subagent_type, hook_role,
                    "hook={hook_role} orca={generic}"
                );
            }
        }
        for (hook_role, orca_role, expected) in [
            ("Explore", "Track1Worker", "Track1Worker"),
            ("Worker", "Verifier", "Verifier"),
            ("", "Worker", "Worker"),
            ("", "", "执行"),
        ] {
            let mut merged = BTreeMap::new();
            merged.insert(
                "hook:claude_code:c-1".to_string(),
                mk_sess("hook:claude_code:c-1", "hook", true, hook_role, "o-1"),
            );
            let orca = [mk_sess(
                "orca:claude_code:c-1",
                "orca_session",
                true,
                orca_role,
                "o-1",
            )];
            merge_orca_sessions(&orca, &BTreeMap::new(), &mut merged);
            assert_eq!(
                merged["hook:claude_code:c-1"].subagent_type, expected,
                "hook={hook_role} orca={orca_role}"
            );
        }
    }

    #[test]
    fn merge_orca_sessions_never_fuses_remote_sessions() {
        let mut merged = BTreeMap::new();
        let local_key = "hook:claude_code:c-remote";
        merged.insert(
            local_key.to_string(),
            mk_sess(local_key, "hook", false, "", "o-rem"),
        );
        let remote_orca = mk_sess("orca_remote:d-1", "orca_remote", false, "", "o-rem");
        merge_orca_sessions(&[remote_orca], &BTreeMap::new(), &mut merged);
        assert_eq!(merged.len(), 2);
        assert_eq!(merged[local_key].source, "hook");
        assert_eq!(merged["orca_remote:d-1"].source, "orca_remote");

        let mut merged_remote = BTreeMap::new();
        merged_remote.insert(
            "orca_remote:d-2".to_string(),
            mk_sess("orca_remote:d-2", "orca_remote", false, "", "o-loc"),
        );
        let local_orca = mk_sess("orca:claude_code:d-2", "orca_session", false, "", "o-loc");
        merge_orca_sessions(&[local_orca], &BTreeMap::new(), &mut merged_remote);
        assert_eq!(merged_remote.len(), 2);
        assert_eq!(merged_remote["orca_remote:d-2"].source, "orca_remote");
        assert_eq!(merged_remote["orca:claude_code:d-2"].source, "orca_session");
    }
}
