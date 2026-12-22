#![forbid(unsafe_code)]

//! Notification transition and cooldown evaluation for local AI agents.
//! Exact parity with `src/token_plan_monitor/agent/notifications.py`.

use std::collections::BTreeMap;

use chrono::{DateTime, Duration, Utc};

use crate::agent::models::{AgentActivitySnapshot, AgentNotificationEvent, AgentSession};
use crate::schema::agents::AgentPreferences;

const MAX_BACKWARD_CLOCK_SKEW_SECS: i64 = 5;

/// Return `true` if `a` and `b` are equal or share a matching >=8-char prefix.
pub fn id_matches(a: &str, b: &str) -> bool {
    if a == b {
        return true;
    }
    let a_len = a.chars().count();
    let b_len = b.chars().count();
    if a_len < 8 || b_len < 8 {
        return false;
    }
    let (short, long, short_len) = if a_len <= b_len {
        (a, b, a_len)
    } else {
        (b, a, b_len)
    };
    if !long.starts_with(short) {
        return false;
    }
    if short_len >= 12 {
        return true;
    }
    if let Some(next_ch) = long.chars().nth(short_len) {
        if !next_ch.is_alphanumeric() {
            return true;
        }
    }
    is_hex_uuid_prefix(short) && is_hex_uuid_prefix(long)
}

fn is_hex_uuid_prefix(s: &str) -> bool {
    let mut count = 0usize;
    for b in s.bytes() {
        if !(b.is_ascii_hexdigit() || b == b'-') {
            return false;
        }
        count += 1;
    }
    count >= 8
}

fn canonical_session_id(session: &AgentSession) -> &str {
    if session.is_subagent {
        if let Some(ref sub_id) = session.subagent_id {
            if !sub_id.is_empty() {
                return sub_id.as_str();
            }
        }
    }
    session.key_suffix()
}

fn find_correlated_previous<'a>(
    session: &AgentSession,
    prev_by_key: &BTreeMap<&'a str, &'a AgentSession>,
) -> Option<&'a AgentSession> {
    if let Some(direct) = prev_by_key.get(session.session_key.as_str()) {
        return Some(*direct);
    }
    let target_id = canonical_session_id(session);
    if target_id.is_empty() || target_id == "default" {
        return None;
    }
    for prev in prev_by_key.values() {
        if prev.agent_id != session.agent_id {
            continue;
        }
        let prev_suffix = prev.key_suffix();
        let sub_match = prev
            .subagent_id
            .as_deref()
            .is_some_and(|sid| id_matches(sid, target_id));
        if sub_match || id_matches(prev_suffix, target_id) {
            return Some(*prev);
        }
    }
    None
}

pub type CooldownKey = (String, String, String);

/// Return `(events, updated_cooldowns)` without mutating `cooldowns`.
pub fn evaluate_agent_notifications(
    previous: Option<&AgentActivitySnapshot>,
    current: &AgentActivitySnapshot,
    prefs: &AgentPreferences,
    cooldowns: &BTreeMap<CooldownKey, DateTime<Utc>>,
    now: DateTime<Utc>,
) -> (
    Vec<AgentNotificationEvent>,
    BTreeMap<CooldownKey, DateTime<Utc>>,
) {
    let cooldown_delta = Duration::seconds(i64::from(prefs.notify_cooldown_seconds));
    let max_skew = Duration::seconds(MAX_BACKWARD_CLOCK_SKEW_SECS);
    let mut next_cooldowns: BTreeMap<CooldownKey, DateTime<Utc>> = BTreeMap::new();
    for (key, &ts) in cooldowns {
        let diff_fwd = ts - now;
        let clamped = if diff_fwd > Duration::zero() && diff_fwd <= max_skew {
            now
        } else {
            ts
        };
        let elapsed = now - clamped;
        if elapsed >= Duration::zero() && elapsed < cooldown_delta {
            next_cooldowns.insert(key.clone(), clamped);
        }
    }
    if !prefs.enabled {
        return (Vec::new(), next_cooldowns);
    }

    let mut prev_by_key: BTreeMap<&str, &AgentSession> = BTreeMap::new();
    if let Some(prev) = previous {
        for s in &prev.sessions {
            prev_by_key.insert(s.session_key.as_str(), s);
        }
    }

    let mut events: Vec<AgentNotificationEvent> = Vec::new();
    for session in &current.sessions {
        let prev = find_correlated_previous(session, &prev_by_key);
        let prev_phase = prev.map(|p| p.phase.as_str());

        let category: Option<&str> = if session.phase == "waiting_approval"
            && prev_phase != Some("waiting_approval")
            && prefs.notify_on_approval
        {
            Some("agent_waiting_approval")
        } else if session.phase == "completed"
            && prev_phase != Some("completed")
            && !matches!(prev, Some(p) if p.phase == "waiting" && session.updated_at <= p.updated_at)
            && prefs.notify_on_complete
            && (!session.is_subagent || prefs.notify_on_subagent_complete)
        {
            Some("agent_completed")
        } else {
            None
        };

        let Some(cat) = category else {
            continue;
        };

        let canonical_id = canonical_session_id(session);
        let key = (
            session.agent_id.clone(),
            canonical_id.to_string(),
            cat.to_string(),
        );
        let mut last_sent = next_cooldowns.get(&key).copied();
        if last_sent.is_none() && canonical_id.chars().count() >= 8 {
            for (c_key, &c_ts) in &next_cooldowns {
                if c_key.0 == session.agent_id
                    && c_key.2 == cat
                    && id_matches(canonical_id, &c_key.1)
                {
                    last_sent = match last_sent {
                        None => Some(c_ts),
                        Some(cur) if c_ts > cur => Some(c_ts),
                        Some(cur) => Some(cur),
                    };
                }
            }
        }
        if let Some(ls) = last_sent {
            let elapsed = now - ls;
            if elapsed >= Duration::zero() && elapsed < cooldown_delta {
                continue;
            }
        }

        events.push(AgentNotificationEvent {
            category: cat.to_string(),
            agent_id: session.agent_id.clone(),
            label: session.label.clone(),
            session_key: session.session_key.clone(),
            detail: session.detail.clone(),
            is_subagent: session.is_subagent,
            subagent_type: session.subagent_type.clone(),
            host_app: session.host_app.clone(),
            workspace_label: session.workspace_label.clone(),
            orca_session_id: None,
            parent_orca_session_id: None,
        });
        next_cooldowns.insert(key, now);
    }

    (events, next_cooldowns)
}
