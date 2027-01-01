#![forbid(unsafe_code)]

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::schema::config::SCHEMA_VERSION;

// ---------------------------------------------------------------------------
// snapshots/{provider}/{region}/{account}.json & history/{provider}.{region}.jsonl
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct QuotaSource {
    pub provider: String,
    pub region: String,
    pub account: String,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct QuotaWindow {
    pub kind: String,
    pub used_percent: f64,
    #[serde(default)]
    pub reset_at: Option<String>,
    #[serde(default)]
    pub quota: Option<f64>,
    #[serde(default)]
    pub used: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub label: Option<String>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct UsageSnapshot {
    pub plan_type: String,
    #[serde(default)]
    pub plan_name: Option<String>,
    pub queried_at: String,
    pub windows: Vec<QuotaWindow>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SnapshotFile {
    pub schema_version: u32,
    pub source: QuotaSource,
    #[serde(default)]
    pub snapshot: Option<UsageSnapshot>,
    #[serde(default)]
    pub snapshots: BTreeMap<String, UsageSnapshot>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HistoryRow {
    pub v: u32,
    pub t: String,
    pub account: String,
    pub plan_type: String,
    pub windows: BTreeMap<String, QuotaWindow>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

// ---------------------------------------------------------------------------
// claude.json / codex.json / hookup_prefs.json / models.json
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ClaudeProviderPrefs {
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub custom_model: String,
    #[serde(default)]
    pub base_url: String,
    #[serde(default)]
    pub auto_mode_model: String,
    #[serde(default)]
    pub auto_mode_custom_model: String,
    #[serde(default)]
    pub subagent_model: String,
    #[serde(default)]
    pub subagent_custom_model: String,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ClaudePrefsFile {
    pub schema_version: u32,
    #[serde(default)]
    pub providers: BTreeMap<String, ClaudeProviderPrefs>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for ClaudePrefsFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            providers: BTreeMap::new(),
            extra: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CodexProviderPrefs {
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub custom_model: String,
    #[serde(default)]
    pub base_url: String,
    #[serde(default)]
    pub wire_api: String,
    #[serde(default = "default_codex_auth_style")]
    pub auth_style: String,
    #[serde(default)]
    pub env_key: String,
    #[serde(default)]
    pub reasoning_effort: String,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

fn default_codex_auth_style() -> String {
    "bearer".to_string()
}

impl Default for CodexProviderPrefs {
    fn default() -> Self {
        Self {
            model: String::new(),
            custom_model: String::new(),
            base_url: String::new(),
            wire_api: String::new(),
            auth_style: default_codex_auth_style(),
            env_key: String::new(),
            reasoning_effort: String::new(),
            extra: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CodexPrefsFile {
    pub schema_version: u32,
    #[serde(default)]
    pub providers: BTreeMap<String, CodexProviderPrefs>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for CodexPrefsFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            providers: BTreeMap::new(),
            extra: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GenericHookupPrefs {
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub custom_model: String,
    #[serde(default)]
    pub base_url: String,
    #[serde(default)]
    pub api_mode: String,
    #[serde(default = "default_generic_auth_style")]
    pub auth_style: String,
    #[serde(default)]
    pub env_key: String,
    #[serde(default)]
    pub reasoning_effort: String,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

fn default_generic_auth_style() -> String {
    "api_key".to_string()
}

impl Default for GenericHookupPrefs {
    fn default() -> Self {
        Self {
            model: String::new(),
            custom_model: String::new(),
            base_url: String::new(),
            api_mode: String::new(),
            auth_style: default_generic_auth_style(),
            env_key: String::new(),
            reasoning_effort: String::new(),
            extra: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HookupPrefsFile {
    pub schema_version: u32,
    #[serde(default)]
    pub targets: BTreeMap<String, BTreeMap<String, GenericHookupPrefs>>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub scoped_targets: BTreeMap<String, BTreeMap<String, BTreeMap<String, GenericHookupPrefs>>>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for HookupPrefsFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            targets: BTreeMap::new(),
            scoped_targets: BTreeMap::new(),
            extra: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ModelCatalogUrlBucket {
    #[serde(default)]
    pub ids: Vec<String>,
    #[serde(default)]
    pub fetched_at: Option<f64>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ModelCatalogEntry {
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub ids: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fetched_at: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub by_url: BTreeMap<String, ModelCatalogUrlBucket>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ModelsCacheFile {
    pub schema_version: u32,
    #[serde(default)]
    pub providers: BTreeMap<String, ModelCatalogEntry>,
    #[serde(default)]
    pub codex_providers: BTreeMap<String, ModelCatalogEntry>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for ModelsCacheFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            providers: BTreeMap::new(),
            codex_providers: BTreeMap::new(),
            extra: BTreeMap::new(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn hookup_configs_preserve_future_unknown_keys() -> Result<(), serde_json::Error> {
        let claude: ClaudePrefsFile = serde_json::from_value(json!({
            "schema_version": 1,
            "future_claude_root": "x",
            "providers": {
                "volcengine": { "model": "doubao", "future_model_flag": true }
            }
        }))?;
        let claude_out = serde_json::to_value(claude)?;
        assert_eq!(claude_out["future_claude_root"], "x");
        assert_eq!(
            claude_out["providers"]["volcengine"]["future_model_flag"],
            true
        );

        let hookup: HookupPrefsFile = serde_json::from_value(json!({
            "schema_version": 1,
            "targets": {
                "hermes": {
                    "bailian": { "model": "qwen", "future_hermes_opt": 9 }
                }
            }
        }))?;
        let hookup_out = serde_json::to_value(hookup)?;
        assert_eq!(
            hookup_out["targets"]["hermes"]["bailian"]["future_hermes_opt"],
            9
        );
        Ok(())
    }
}
