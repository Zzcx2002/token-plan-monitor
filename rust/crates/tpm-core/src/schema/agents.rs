#![forbid(unsafe_code)]

use std::collections::{BTreeMap, HashSet};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::schema::collect_extra_fields;
use crate::schema::config::{sanitize_single_line, SCHEMA_VERSION};

pub const AGENT_CATALOG_VERSION: u32 = 2;

/// Extended v3 catalog version isolated from `tpm-oracle` v2 fixtures.
pub const AGENT_CATALOG_VERSION_V3: u32 = 3;

pub const BUILTIN_AGENT_IDS: &[&str] = &[
    "claude_code",
    "codex",
    "antigravity",
    "mimo_code",
    "cursor",
    "opencode",
    "gemini_cli",
    "hermes",
    "trae",
    "qoder",
    "openclaw",
    "windsurf",
    "kiro",
    "qwen_code",
    "kimi_code",
    "zcode",
    "minimax_code",
    "dsh",
    "copilot_cli",
    "cline",
    "roo_code",
];

pub const DEFAULT_ENABLED_AGENTS: &[&str] = &[
    "claude_code",
    "codex",
    "antigravity",
    "mimo_code",
    "hermes",
    "trae",
    "qoder",
    "openclaw",
];

pub const V2_AUTO_ENABLED_AGENTS: &[&str] = &["hermes", "trae", "qoder", "openclaw"];

/// Newly auto-enabled built-in agents applied during `v2 -> v3` migration in `runtime::state_load`.
pub const V3_AUTO_ENABLED_AGENTS: &[&str] =
    &["kimi_code", "zcode", "minimax_code", "qwen_code", "dsh"];

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CustomAgentSpec {
    pub agent_id: String,
    pub label: String,
    pub pattern: String,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl CustomAgentSpec {
    pub fn from_json_tolerant(value: &Value) -> Option<Self> {
        let obj = value.as_object()?;
        let agent_id = obj.get("agent_id")?.as_str()?.trim();
        let stripped = agent_id.strip_prefix("custom:").unwrap_or(agent_id);
        if !is_safe_custom_id(stripped) {
            return None;
        }
        let label = sanitize_single_line(obj.get("label")?.as_str()?, 40);
        let pattern = sanitize_single_line(obj.get("pattern")?.as_str()?, 40);
        if label.is_empty() || pattern.is_empty() || !is_safe_pattern(&pattern) {
            return None;
        }
        let extra = collect_extra_fields(obj, &["agent_id", "label", "pattern"]);
        Some(Self {
            agent_id: agent_id.to_string(),
            label,
            pattern,
            extra,
        })
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AgentPreferences {
    pub enabled: bool,
    pub show_on_card: bool,
    pub show_floating_island: bool,
    pub island_show_idle: bool,
    pub island_display: Option<String>,
    pub island_follow_active_space: bool,
    pub island_hide_in_fullscreen: bool,
    pub island_x: Option<i32>,
    pub island_y: Option<i32>,
    pub notify_on_complete: bool,
    pub notify_on_subagent_complete: bool,
    pub notify_on_approval: bool,
    pub notify_cooldown_seconds: u32,
    pub monitor_orca_sessions: bool,
    pub enabled_agents: Vec<String>,
    pub custom_agents: Vec<CustomAgentSpec>,
    pub catalog_version: u32,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for AgentPreferences {
    fn default() -> Self {
        Self {
            enabled: true,
            show_on_card: true,
            show_floating_island: true,
            island_show_idle: false,
            island_display: None,
            island_follow_active_space: true,
            island_hide_in_fullscreen: false,
            island_x: None,
            island_y: None,
            notify_on_complete: true,
            notify_on_subagent_complete: false,
            notify_on_approval: true,
            notify_cooldown_seconds: 30,
            monitor_orca_sessions: true,
            enabled_agents: DEFAULT_ENABLED_AGENTS
                .iter()
                .map(|s| (*s).to_string())
                .collect(),
            custom_agents: Vec::new(),
            catalog_version: AGENT_CATALOG_VERSION,
            extra: BTreeMap::new(),
        }
    }
}

impl AgentPreferences {
    /// Parse `agents` object with Python-compatible v1 -> v2 catalog migration.
    /// Returns `(preferences, migrated)`.
    pub fn from_json_with_migration(value: Option<&Value>) -> (Self, bool) {
        let Some(obj) = value.and_then(Value::as_object) else {
            return (Self::default(), false);
        };
        let mut changed = false;

        let (stored_ver, valid_ver) = match obj
            .get("catalog_version")
            .and_then(Value::as_i64)
            .and_then(|v| u32::try_from(v).ok())
            .filter(|&x| x >= 1)
        {
            Some(v) => (v, true),
            None => (1, false),
        };

        let mut enabled_agents = match obj.get("enabled_agents").and_then(Value::as_array) {
            Some(arr) => {
                let mut list: Vec<String> = Vec::new();
                for item in arr {
                    if let Some(s) = item.as_str() {
                        if BUILTIN_AGENT_IDS.contains(&s) && !list.iter().any(|x| x == s) {
                            list.push(s.to_string());
                        }
                    }
                }
                let has_core_trio = ["claude_code", "codex", "antigravity"]
                    .iter()
                    .all(|id| list.iter().any(|x| x == id));
                if !obj.contains_key("monitor_orca_sessions")
                    && has_core_trio
                    && !list.iter().any(|x| x == "mimo_code")
                {
                    list.push("mimo_code".to_string());
                    changed = true;
                }
                if stored_ver < 2 && has_core_trio {
                    for &agent_id in V2_AUTO_ENABLED_AGENTS {
                        if !list.iter().any(|x| x == agent_id) {
                            list.push(agent_id.to_string());
                            changed = true;
                        }
                    }
                }
                list
            }
            None => DEFAULT_ENABLED_AGENTS
                .iter()
                .map(|s| (*s).to_string())
                .collect(),
        };
        dedup_preserve_order(&mut enabled_agents);

        let target_ver = stored_ver.max(AGENT_CATALOG_VERSION);
        if !valid_ver || stored_ver < target_ver {
            changed = true;
        }
        if !obj.contains_key("monitor_orca_sessions") {
            changed = true;
        }

        let flag = |key: &str, default: bool| -> bool {
            obj.get(key).and_then(Value::as_bool).unwrap_or(default)
        };
        let coord = |key: &str| -> Option<i32> {
            obj.get(key)
                .and_then(Value::as_i64)
                .filter(|&v| v.abs() <= 1_000_000)
                .map(|v| v as i32)
        };
        let notify_cooldown_seconds = obj
            .get("notify_cooldown_seconds")
            .and_then(Value::as_i64)
            .map(|v| v.clamp(5, 600) as u32)
            .unwrap_or(30);
        let island_display = obj
            .get("island_display")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty() && s.len() <= 256)
            .map(str::to_string);
        let custom_agents = obj
            .get("custom_agents")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(CustomAgentSpec::from_json_tolerant)
                    .collect()
            })
            .unwrap_or_default();

        let extra = collect_extra_fields(
            obj,
            &[
                "enabled",
                "show_on_card",
                "show_floating_island",
                "island_show_idle",
                "island_display",
                "island_follow_active_space",
                "island_hide_in_fullscreen",
                "island_x",
                "island_y",
                "notify_on_complete",
                "notify_on_subagent_complete",
                "notify_on_approval",
                "notify_cooldown_seconds",
                "monitor_orca_sessions",
                "enabled_agents",
                "custom_agents",
                "catalog_version",
            ],
        );

        (
            Self {
                enabled: flag("enabled", true),
                show_on_card: flag("show_on_card", true),
                show_floating_island: flag("show_floating_island", true),
                island_show_idle: flag("island_show_idle", false),
                island_display,
                island_follow_active_space: flag("island_follow_active_space", true),
                island_hide_in_fullscreen: flag("island_hide_in_fullscreen", false),
                island_x: coord("island_x"),
                island_y: coord("island_y"),
                notify_on_complete: flag("notify_on_complete", true),
                notify_on_subagent_complete: flag("notify_on_subagent_complete", false),
                notify_on_approval: flag("notify_on_approval", true),
                notify_cooldown_seconds,
                monitor_orca_sessions: flag("monitor_orca_sessions", true),
                enabled_agents,
                custom_agents,
                catalog_version: target_ver,
                extra,
            },
            changed,
        )
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AgentsFile {
    pub schema_version: u32,
    pub agents: AgentPreferences,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for AgentsFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            agents: AgentPreferences::default(),
            extra: BTreeMap::new(),
        }
    }
}

impl AgentsFile {
    pub fn from_json_with_migration(value: &Value) -> (Self, bool) {
        let Some(obj) = value.as_object() else {
            return (Self::default(), false);
        };
        if obj.get("schema_version").and_then(Value::as_u64) != Some(u64::from(SCHEMA_VERSION)) {
            return (Self::default(), false);
        }
        let (agents, migrated) = AgentPreferences::from_json_with_migration(obj.get("agents"));
        (
            Self {
                schema_version: SCHEMA_VERSION,
                agents,
                extra: collect_extra_fields(obj, &["schema_version", "agents"]),
            },
            migrated,
        )
    }
}

fn is_safe_custom_id(s: &str) -> bool {
    let b = s.as_bytes();
    !b.is_empty()
        && b.len() <= 40
        && b[0].is_ascii_alphanumeric()
        && b[1..]
            .iter()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b'-'))
}

pub(crate) fn is_safe_pattern(s: &str) -> bool {
    let b = s.as_bytes();
    !b.is_empty()
        && b.len() <= 40
        && b[0].is_ascii_alphanumeric()
        && b[1..].iter().all(|c| {
            c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b':' | b'/' | b'+' | b'-' | b' ')
        })
}

fn dedup_preserve_order(items: &mut Vec<String>) {
    let mut seen = HashSet::new();
    items.retain(|item| seen.insert(item.clone()));
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn agents_v1_migrates_to_v2_and_preserves_future_fields() -> Result<(), serde_json::Error> {
        let v1 = json!({
            "schema_version": 1,
            "future_agents_root": true,
            "agents": {
                "enabled": true,
                "enabled_agents": ["claude_code", "codex", "antigravity"],
                "catalog_version": 1,
                "future_island_mode": "compact"
            }
        });
        let (parsed, migrated) = AgentsFile::from_json_with_migration(&v1);
        assert!(migrated);
        assert_eq!(parsed.agents.catalog_version, 2);
        assert!(parsed.agents.monitor_orca_sessions);
        for expected in ["mimo_code", "hermes", "trae", "qoder", "openclaw"] {
            assert!(parsed.agents.enabled_agents.iter().any(|a| a == expected));
        }
        let out = serde_json::to_value(parsed)?;
        assert_eq!(out["future_agents_root"], true);
        assert_eq!(out["agents"]["future_island_mode"], "compact");
        Ok(())
    }

    #[test]
    fn catalog_version_u32_overflow_does_not_truncate_to_zero() {
        let raw = json!({
            "schema_version": 1,
            "agents": {
                "enabled": true,
                "catalog_version": 4294967296_i64,
                "monitor_orca_sessions": true
            }
        });
        let (parsed, migrated) = AgentsFile::from_json_with_migration(&raw);
        assert!(migrated);
        assert_eq!(parsed.agents.catalog_version, AGENT_CATALOG_VERSION);
    }

    #[test]
    fn explicit_empty_enabled_agents_is_preserved() {
        let raw = json!({
            "schema_version": 1,
            "agents": {
                "enabled": true,
                "catalog_version": 3,
                "enabled_agents": [],
                "monitor_orca_sessions": true
            }
        });
        let (parsed, _) = AgentsFile::from_json_with_migration(&raw);
        assert!(parsed.agents.enabled_agents.is_empty());
    }
}
