#![forbid(unsafe_code)]

//! Pure domain models for local AI agent activity monitoring.
//! Exact parity with `src/token_plan_monitor/agent/models.py`.

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::agent::catalog::{sanitize_detail, sanitize_id};
use crate::error::{CoreError, CoreResult};

pub const AGENT_PHASES: &[&str] = &[
    "waiting_approval",
    "running",
    "completed",
    "waiting",
    "idle",
];

pub const ACTIVE_PHASES: &[&str] = &["waiting_approval", "running", "completed", "waiting"];

pub const AGENT_SOURCES: &[&str] = &[
    "hook",
    "state_file",
    "session_log",
    "orca_session",
    "process_active",
    "process",
];

/// Session-key namespace prefix identifying cross-host remote Orca dispatches
/// without altering `AgentSession` fields or the 15-element `structural_key()`.
pub const REMOTE_SESSION_KEY_PREFIX: &str = "orca_remote:";

pub fn phase_priority(phase: &str) -> u8 {
    match phase {
        "waiting_approval" => 0,
        "running" => 1,
        "completed" => 2,
        "waiting" => 3,
        "idle" => 4,
        _ => 99,
    }
}

pub fn is_active_phase(phase: &str) -> bool {
    ACTIVE_PHASES.contains(&phase)
}

fn is_false(v: &bool) -> bool {
    !*v
}

/// One detected local AI agent session with normalized/bounded text fields.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AgentSession {
    pub agent_id: String,
    pub label: String,
    pub phase: String,
    pub source: String,
    pub session_key: String,
    pub detail: String,
    pub started_at: Option<DateTime<Utc>>,
    pub updated_at: DateTime<Utc>,
    pub pid: Option<u32>,
    pub is_subagent: bool,
    pub parent_session_id: Option<String>,
    pub subagent_id: Option<String>,
    pub subagent_type: String,
    pub host_app: String,
    pub workspace_label: String,
    pub orca_session_id: Option<String>,
    pub parent_orca_session_id: Option<String>,
    #[serde(default, skip_serializing_if = "is_false")]
    pub is_bot: bool,
}

impl AgentSession {
    #[allow(clippy::too_many_arguments)]
    pub fn try_new(
        agent_id: impl Into<String>,
        label: impl AsRef<str>,
        phase: impl Into<String>,
        source: impl Into<String>,
        session_key: impl Into<String>,
        detail: impl AsRef<str>,
        started_at: Option<DateTime<Utc>>,
        updated_at: DateTime<Utc>,
        pid: Option<u32>,
        is_subagent: bool,
        parent_session_id: Option<&str>,
        subagent_id: Option<&str>,
        subagent_type: impl AsRef<str>,
        host_app: impl AsRef<str>,
        workspace_label: impl AsRef<str>,
        orca_session_id: Option<&str>,
        parent_orca_session_id: Option<&str>,
    ) -> CoreResult<Self> {
        let phase = phase.into();
        if !AGENT_PHASES.contains(&phase.as_str()) {
            return Err(CoreError::Validation(format!(
                "Unknown agent phase: {phase}"
            )));
        }
        let source = source.into();
        if !AGENT_SOURCES.contains(&source.as_str()) {
            return Err(CoreError::Validation(format!(
                "Unknown agent source: {source}"
            )));
        }
        let agent_id = agent_id.into();
        let clean_label = {
            let s = sanitize_detail(label.as_ref(), 40);
            if s.is_empty() {
                agent_id.clone()
            } else {
                s
            }
        };
        let norm_opt = |opt: Option<&str>, max_len: usize| -> Option<String> {
            opt.map(|s| sanitize_id(s, max_len))
                .filter(|s| !s.is_empty())
        };
        Ok(Self {
            agent_id,
            label: clean_label,
            phase,
            source,
            session_key: session_key.into(),
            detail: sanitize_detail(detail.as_ref(), 60),
            started_at,
            updated_at,
            pid,
            is_subagent,
            parent_session_id: norm_opt(parent_session_id, 64),
            subagent_id: norm_opt(subagent_id, 64),
            subagent_type: sanitize_detail(subagent_type.as_ref(), 28),
            host_app: sanitize_id(host_app.as_ref(), 24).to_lowercase(),
            workspace_label: sanitize_detail(workspace_label.as_ref(), 32),
            orca_session_id: norm_opt(orca_session_id, 64),
            parent_orca_session_id: norm_opt(parent_orca_session_id, 64),
            is_bot: false,
        })
    }

    /// Return the substring after the final `:` (matching Python `session_key.rsplit(":", 1)[-1]`).
    pub fn key_suffix(&self) -> &str {
        self.session_key
            .rsplit(':')
            .next()
            .unwrap_or(&self.session_key)
    }

    /// Returns `true` when this session represents a cross-host remote Orca dispatch.
    pub fn is_remote_session(&self) -> bool {
        self.session_key.starts_with(REMOTE_SESSION_KEY_PREFIX)
    }

    /// Return a clone with normalized fields (used after mutations).
    pub fn normalized(mut self) -> Self {
        let clean_label = sanitize_detail(&self.label, 40);
        self.label = if clean_label.is_empty() {
            self.agent_id.clone()
        } else {
            clean_label
        };
        self.detail = sanitize_detail(&self.detail, 60);
        self.parent_session_id = self
            .parent_session_id
            .as_deref()
            .map(|s| sanitize_id(s, 64))
            .filter(|s| !s.is_empty());
        self.subagent_id = self
            .subagent_id
            .as_deref()
            .map(|s| sanitize_id(s, 64))
            .filter(|s| !s.is_empty());
        self.subagent_type = sanitize_detail(&self.subagent_type, 28);
        self.host_app = sanitize_id(&self.host_app, 24).to_lowercase();
        self.workspace_label = sanitize_detail(&self.workspace_label, 32);
        self.orca_session_id = self
            .orca_session_id
            .as_deref()
            .map(|s| sanitize_id(s, 64))
            .filter(|s| !s.is_empty());
        self.parent_orca_session_id = self
            .parent_orca_session_id
            .as_deref()
            .map(|s| sanitize_id(s, 64))
            .filter(|s| !s.is_empty());
        self
    }
}

/// Immutable view of currently detected local AI agents.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct AgentActivitySnapshot {
    pub sessions: Vec<AgentSession>,
    pub observed_at: Option<DateTime<Utc>>,
}

impl AgentActivitySnapshot {
    pub fn main_sessions(&self) -> Vec<&AgentSession> {
        self.sessions.iter().filter(|s| !s.is_subagent).collect()
    }

    pub fn subagent_sessions(&self) -> Vec<&AgentSession> {
        self.sessions.iter().filter(|s| s.is_subagent).collect()
    }

    pub fn active_main_sessions(&self) -> Vec<&AgentSession> {
        self.sessions
            .iter()
            .filter(|s| !s.is_subagent && is_active_phase(&s.phase))
            .collect()
    }

    pub fn active_subagent_sessions(&self) -> Vec<&AgentSession> {
        self.sessions
            .iter()
            .filter(|s| s.is_subagent && is_active_phase(&s.phase))
            .collect()
    }

    pub fn active_sessions(&self) -> Vec<&AgentSession> {
        self.sessions
            .iter()
            .filter(|s| is_active_phase(&s.phase))
            .collect()
    }

    pub fn waiting_sessions(&self) -> Vec<&AgentSession> {
        self.sessions
            .iter()
            .filter(|s| s.phase == "waiting_approval")
            .collect()
    }

    pub fn running_sessions(&self) -> Vec<&AgentSession> {
        self.sessions
            .iter()
            .filter(|s| s.phase == "running")
            .collect()
    }

    pub fn idle_sessions(&self) -> Vec<&AgentSession> {
        self.sessions.iter().filter(|s| s.phase == "idle").collect()
    }

    pub fn standby_sessions(&self) -> Vec<&AgentSession> {
        self.sessions
            .iter()
            .filter(|s| s.phase == "waiting")
            .collect()
    }

    /// Strict live activity check: **excludes `waiting`**, `completed`, and `idle`.
    pub fn has_live_activity(&self) -> bool {
        self.sessions
            .iter()
            .any(|s| matches!(s.phase.as_str(), "waiting_approval" | "running"))
    }

    pub fn primary_phase(&self) -> &'static str {
        self.sessions
            .iter()
            .min_by_key(|s| phase_priority(&s.phase))
            .map(|s| match s.phase.as_str() {
                "waiting_approval" => "waiting_approval",
                "running" => "running",
                "completed" => "completed",
                "waiting" => "waiting",
                "idle" => "idle",
                _ => "none",
            })
            .unwrap_or("none")
    }

    /// Compact tray badge state: `waiting_approval > running > none`.
    pub fn tray_activity(&self) -> &'static str {
        if self.sessions.iter().any(|s| s.phase == "waiting_approval") {
            "waiting_approval"
        } else if self.sessions.iter().any(|s| s.phase == "running") {
            "running"
        } else {
            "none"
        }
    }

    /// Identity key ignoring observation timestamps so UI avoids redundant redraws.
    pub fn structural_key(&self) -> Value {
        let opt_str = |o: &Option<String>| o.clone().map_or(Value::Null, Value::String);
        Value::Array(
            self.sessions
                .iter()
                .map(|s| {
                    let mut row = Vec::with_capacity(if s.is_bot { 16 } else { 15 });
                    row.push(Value::String(s.agent_id.clone()));
                    row.push(Value::String(s.phase.clone()));
                    row.push(Value::String(s.source.clone()));
                    row.push(Value::String(s.session_key.clone()));
                    row.push(Value::String(s.detail.clone()));
                    row.push(s.pid.map_or(Value::Null, Value::from));
                    row.push(Value::Bool(s.is_subagent));
                    row.push(opt_str(&s.parent_session_id));
                    row.push(opt_str(&s.subagent_id));
                    row.push(Value::String(s.subagent_type.clone()));
                    row.push(Value::String(s.host_app.clone()));
                    row.push(Value::String(s.workspace_label.clone()));
                    row.push(opt_str(&s.orca_session_id));
                    row.push(opt_str(&s.parent_orca_session_id));
                    row.push(
                        s.started_at
                            .map_or(Value::Null, |dt| Value::from(dt.timestamp())),
                    );
                    // Preserve exact 15-element Python Oracle shape when `is_bot == false`.
                    if s.is_bot {
                        row.push(Value::Bool(true));
                    }
                    Value::Array(row)
                })
                .collect(),
        )
    }
}

/// Notification trigger emitted when an agent enters `waiting_approval` or `completed`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AgentNotificationEvent {
    pub category: String,
    pub agent_id: String,
    pub label: String,
    pub session_key: String,
    pub detail: String,
    pub is_subagent: bool,
    pub subagent_type: String,
    pub host_app: String,
    pub workspace_label: String,
    pub orca_session_id: Option<String>,
    pub parent_orca_session_id: Option<String>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn is_bot_serde_and_structural_key_preserve_oracle_shape() -> CoreResult<()> {
        let mut s = AgentSession::try_new(
            "claude_code",
            "Worker",
            "running",
            "orca_session",
            "orca:s1",
            "working",
            None,
            Utc::now(),
            None,
            false,
            None,
            None,
            "",
            "orca",
            "ws",
            Some("s1"),
            None,
        )?;
        let raw_false =
            serde_json::to_string(&s).map_err(|e| CoreError::Validation(e.to_string()))?;
        assert!(!raw_false.contains("\"is_bot\""));
        let k_false = AgentActivitySnapshot {
            sessions: vec![s.clone()],
            observed_at: None,
        }
        .structural_key();
        assert_eq!(k_false[0].as_array().map(Vec::len), Some(15));

        s.is_bot = true;
        let raw_true =
            serde_json::to_string(&s).map_err(|e| CoreError::Validation(e.to_string()))?;
        assert!(raw_true.contains("\"is_bot\":true"));
        let k_true = AgentActivitySnapshot {
            sessions: vec![s],
            observed_at: None,
        }
        .structural_key();
        assert_eq!(k_true[0].as_array().map(Vec::len), Some(16));
        assert_ne!(k_false, k_true);
        Ok(())
    }
}
