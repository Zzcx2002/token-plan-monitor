#![forbid(unsafe_code)]

//! Status formatting, elapsed display, and short conversation tag helpers.

use std::cmp::Ordering;
use std::collections::BTreeMap;

use chrono::{DateTime, Utc};

use crate::agent::models::{is_active_phase, phase_priority, AgentActivitySnapshot, AgentSession};

pub const PHASE_LABELS: &[(&str, &str)] = &[
    ("waiting_approval", "等待审批"),
    ("running", "执行中"),
    ("completed", "已完成"),
    ("waiting", "等待中"),
    ("idle", "等待中"),
];

pub const PHASE_TONE_ROLES: &[(&str, &str)] = &[
    ("waiting_approval", "warning"),
    ("running", "info"),
    ("completed", "ok"),
    ("waiting", "waiting"),
    ("idle", "muted"),
];

pub const SOURCE_LABELS: &[(&str, &str)] = &[
    ("hook", "Hook"),
    ("state_file", "状态上报"),
    ("session_log", "会话日志"),
    ("orca_session", "Orca 会话"),
    ("process_active", "进程活跃"),
    ("process", "进程待机"),
];

const GENERIC_RUNNING_DETAILS: &[&str] =
    &["执行中", "运行中", "执行工具", "进程活跃", "子进程活跃"];
const DIRECT_RUNNING_DETAILS: &[&str] = &["思考中", "回复中", "等待中", "等待审批"];
const GENERIC_APPROVAL_DETAILS: &[&str] = &["等待审批", "等待确认", "等待权限确认"];
const GENERIC_COMPLETED_DETAILS: &[&str] = &[
    "已完成",
    "回合已完成",
    "运行已结束",
    "任务已结束",
    "子代理已完成",
    "子代理已结束",
];
const GENERIC_IDLE_DETAILS: &[&str] = &["等待中", "待机中", "等待输入", "进程待机", "空闲"];
pub(crate) const GENERIC_CONV_IDS: &[&str] = &["", "default", "orphan", "root"];

pub(crate) fn dt_secs(dt: DateTime<Utc>) -> f64 {
    dt.timestamp() as f64 + f64::from(dt.timestamp_subsec_nanos()) * 1e-9
}

pub fn phase_label(phase: &str) -> &str {
    PHASE_LABELS
        .iter()
        .find(|&&(k, _)| k == phase)
        .map(|&(_, v)| v)
        .unwrap_or(if phase.contains('_') { "未知" } else { phase })
}

/// Return concise status text without redundant phase prefixes.
#[inline(never)]
pub fn session_status_text(
    session: &AgentSession,
    compact: bool,
    waiting_for_subagents: bool,
) -> String {
    if session.phase == "waiting" {
        if compact {
            return "等待".to_string();
        }
        if waiting_for_subagents {
            return "等待子任务".to_string();
        }
        let mut raw = session.detail.trim();
        if raw == "等待子任务" {
            return "等待子任务".to_string();
        }
        for prefix in ["等待中 · ", "待机中 · "] {
            if let Some(rest) = raw.strip_prefix(prefix) {
                raw = rest.trim();
                break;
            }
        }
        if raw == "等待输入" {
            return "等待输入".to_string();
        }
        if raw.is_empty() || GENERIC_IDLE_DETAILS.contains(&raw) {
            return "等待中".to_string();
        }
        return crate::error::join2("等待中 · ", raw);
    }
    if waiting_for_subagents && matches!(session.phase.as_str(), "completed" | "idle") {
        return "等待中".to_string();
    }
    let raw = session.detail.trim();
    match session.phase.as_str() {
        "running" => {
            let clean = raw.strip_prefix("执行中 · ").map(str::trim).unwrap_or(raw);
            if compact {
                return if matches!(clean, "思考中" | "回复中" | "等待中") {
                    clean.to_string()
                } else {
                    "执行中".to_string()
                };
            }
            if clean.is_empty() || GENERIC_RUNNING_DETAILS.contains(&clean) {
                return "执行中".to_string();
            }
            if DIRECT_RUNNING_DETAILS.contains(&clean)
                || clean.starts_with("执行 ")
                || clean.starts_with("启动 ")
            {
                return clean.to_string();
            }
            crate::error::join2("执行中 · ", clean)
        }
        "waiting_approval" => {
            let mut clean = raw;
            for prefix in ["等待审批 · ", "等待确认 · "] {
                if let Some(rest) = clean.strip_prefix(prefix) {
                    clean = rest.trim();
                    break;
                }
            }
            if compact || clean.is_empty() || GENERIC_APPROVAL_DETAILS.contains(&clean) {
                "等待审批".to_string()
            } else {
                crate::error::join2("等待审批 · ", clean)
            }
        }
        "completed" => {
            let clean = raw.strip_prefix("已完成 · ").map(str::trim).unwrap_or(raw);
            if compact || clean.is_empty() || GENERIC_COMPLETED_DETAILS.contains(&clean) {
                "已完成".to_string()
            } else {
                crate::error::join2("已完成 · ", clean)
            }
        }
        "idle" => {
            let mut clean = raw;
            for prefix in ["等待中 · ", "待机中 · "] {
                if let Some(rest) = clean.strip_prefix(prefix) {
                    clean = rest.trim();
                    break;
                }
            }
            if clean.is_empty() || GENERIC_IDLE_DETAILS.contains(&clean) {
                "等待中".to_string()
            } else {
                crate::error::join2("等待中 · ", clean)
            }
        }
        other => phase_label(other).to_string(),
    }
}

pub fn subagent_display_role(session: &AgentSession) -> &str {
    if session.subagent_type.is_empty() || session.subagent_type.contains('_') {
        "子代理"
    } else {
        &session.subagent_type
    }
}

pub(crate) fn best_phase(sessions: &[&AgentSession]) -> String {
    sessions
        .iter()
        .min_by_key(|s| phase_priority(&s.phase))
        .map(|s| s.phase.clone())
        .unwrap_or_else(|| "idle".to_string())
}

pub(crate) fn cmp_subagent(a: &AgentSession, b: &AgentSession) -> Ordering {
    let time_key = |s: &AgentSession| -> f64 {
        if matches!(s.phase.as_str(), "running" | "waiting_approval") {
            s.started_at.map(dt_secs).unwrap_or(f64::INFINITY)
        } else {
            -dt_secs(s.updated_at)
        }
    };
    phase_priority(&a.phase)
        .cmp(&phase_priority(&b.phase))
        .then_with(|| time_key(a).total_cmp(&time_key(b)))
        .then_with(|| a.session_key.cmp(&b.session_key))
}

fn conversation_stem(conv_id: &str) -> String {
    let mut clean = conv_id.trim();
    if GENERIC_CONV_IDS.contains(&clean.to_lowercase().as_str()) || clean.starts_with("pid:") {
        return String::new();
    }
    for prefix in ["conv-", "ses-", "session-"] {
        if let Some(rest) = clean.strip_prefix(prefix) {
            if !rest.is_empty() {
                clean = rest;
                break;
            }
        }
    }
    let alnum: String = clean.chars().filter(|c| c.is_alphanumeric()).collect();
    if alnum.is_empty() {
        clean.to_string()
    } else {
        alnum
    }
}

pub(crate) fn short_conversation_tags(conv_ids: &[String]) -> BTreeMap<String, String> {
    let stems: BTreeMap<String, Vec<char>> = conv_ids
        .iter()
        .filter(|id| !id.is_empty())
        .filter_map(|id| {
            let st = conversation_stem(id);
            (!st.is_empty()).then(|| (id.clone(), st.chars().collect()))
        })
        .collect();
    if stems.len() < 2 {
        return BTreeMap::new();
    }
    let mut lengths: BTreeMap<String, usize> = stems.keys().map(|k| (k.clone(), 4)).collect();
    loop {
        let mut by_tag: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for (cid, chars) in &stems {
            let take = lengths.get(cid).copied().unwrap_or(4).min(chars.len());
            let tag: String = chars.iter().take(take).collect();
            by_tag.entry(tag).or_default().push(cid.clone());
        }
        let mut collided = false;
        for cids in by_tag.values() {
            if cids.len() > 1 {
                for cid in cids {
                    let max_len = stems.get(cid).map(Vec::len).unwrap_or(0);
                    if let Some(cur) = lengths.get_mut(cid) {
                        if *cur < max_len {
                            *cur += 2;
                            collided = true;
                        }
                    }
                }
            }
        }
        if !collided {
            break;
        }
    }
    stems
        .into_iter()
        .map(|(cid, chars)| {
            let take = lengths.get(&cid).copied().unwrap_or(4).min(chars.len());
            (cid, chars.into_iter().take(take).collect())
        })
        .collect()
}

/// Return localized source chip label matching `SOURCE_LABELS` (6 categories).
/// Never leaks raw snake_case identifiers into UI text.
pub fn source_label(source: &str) -> &str {
    SOURCE_LABELS
        .iter()
        .find(|&&(k, _)| k == source)
        .map(|&(_, v)| v)
        .unwrap_or(if source.contains('_') {
            "其他"
        } else {
            source
        })
}

/// Return `(pill_text, tone_role)` for the details/overview header pill
/// (`src/token_plan_monitor/agent/presentation.py:364-396`).
/// Only this header pill outputs `"空闲"` when all sessions are idle/empty.
#[inline(never)]
pub fn agent_summary_pill(snapshot: Option<&AgentActivitySnapshot>) -> (String, &'static str) {
    let Some(snap) = snapshot else {
        return ("空闲".to_string(), "muted");
    };
    if snap.sessions.is_empty() {
        return ("空闲".to_string(), "muted");
    }
    let waiting: Vec<&AgentSession> = snap
        .sessions
        .iter()
        .filter(|s| s.phase == "waiting_approval")
        .collect();
    let running: Vec<&AgentSession> = snap
        .sessions
        .iter()
        .filter(|s| s.phase == "running")
        .collect();
    let has_sub = snap
        .sessions
        .iter()
        .any(|s| s.is_subagent && is_active_phase(&s.phase));

    if !waiting.is_empty() {
        let waiting_main = waiting.iter().filter(|s| !s.is_subagent).count();
        let waiting_sub = waiting.len() - waiting_main;
        if waiting_main == 0 && waiting_sub > 0 {
            return (
                crate::error::fmt_count_suffix(waiting_sub as u64, " 个子代理待审批"),
                "warning",
            );
        }
        if waiting_main > 0 && waiting_sub > 0 {
            return (
                crate::error::fmt_pair_counts(
                    waiting_main as u64,
                    " 主 · ",
                    waiting_sub as u64,
                    " 子待审批",
                ),
                "warning",
            );
        }
        return (
            crate::error::fmt_count_suffix(waiting_main as u64, " 个待审批"),
            "warning",
        );
    }
    if !running.is_empty() {
        let running_main = running.iter().filter(|s| !s.is_subagent).count();
        let running_sub = running.len() - running_main;
        if !has_sub || running_sub == 0 {
            return (
                crate::error::fmt_count_suffix(running.len() as u64, " 个活跃"),
                "info",
            );
        }
        if running_main > 0 {
            return (
                crate::error::fmt_pair_counts(
                    running_main as u64,
                    " 主 · ",
                    running_sub as u64,
                    " 子活跃",
                ),
                "info",
            );
        }
        return (
            crate::error::fmt_count_suffix(running_sub as u64, " 个子代理活跃"),
            "subagent",
        );
    }
    let completed: Vec<&AgentSession> = snap
        .sessions
        .iter()
        .filter(|s| s.phase == "completed")
        .collect();
    if !completed.is_empty() {
        if completed.iter().all(|s| s.is_subagent) {
            return ("子代理已完成".to_string(), "ok");
        }
        return ("刚刚完成".to_string(), "ok");
    }
    let standby_count = snap
        .sessions
        .iter()
        .filter(|s| s.phase == "waiting")
        .count();
    if standby_count > 0 {
        return (
            crate::error::fmt_count_suffix(standby_count as u64, " 个等待中"),
            "waiting",
        );
    }
    ("空闲".to_string(), "muted")
}

/// Format compact tabular elapsed text (e.g. `01:24` or `1h05`).
pub fn format_elapsed(started_at: Option<DateTime<Utc>>, now: DateTime<Utc>) -> String {
    let Some(start) = started_at else {
        return String::new();
    };
    let seconds = (now - start).num_seconds().max(0);
    let mut out = String::with_capacity(8);
    if seconds < 3600 {
        crate::error::push_u64_2(&mut out, (seconds / 60) as u64);
        out.push(':');
        crate::error::push_u64_2(&mut out, (seconds % 60) as u64);
    } else {
        crate::error::push_u64(&mut out, (seconds / 3600) as u64);
        out.push('h');
        crate::error::push_u64_2(&mut out, ((seconds % 3600) / 60) as u64);
    }
    out
}
