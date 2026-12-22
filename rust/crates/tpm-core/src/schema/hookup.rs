#![forbid(unsafe_code)]

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::schema::config::SCHEMA_VERSION;

// ---------------------------------------------------------------------------
// snapshots/{provider}/{region}/{account}.json & history/{provider}.{region}.jsonl
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct QuotaSource {
    pub provider: String,
    pub region: String,
    pub account: String,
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
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct UsageSnapshot {
    pub plan_type: String,
    #[serde(default)]
    pub plan_name: Option<String>,
    pub queried_at: String,
    pub windows: Vec<QuotaWindow>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SnapshotFile {
    pub schema_version: u32,
    pub source: QuotaSource,
    #[serde(default)]
    pub snapshot: Option<UsageSnapshot>,
    #[serde(default)]
    pub snapshots: BTreeMap<String, UsageSnapshot>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HistoryRow {
    pub v: u32,
    pub t: String,
    pub account: String,
    pub plan_type: String,
    pub windows: BTreeMap<String, QuotaWindow>,
}

// ---------------------------------------------------------------------------
// claude.json / codex.json / hookup_prefs.json / models.json
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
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
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ClaudePrefsFile {
    pub schema_version: u32,
    #[serde(default)]
    pub providers: BTreeMap<String, ClaudeProviderPrefs>,
}

impl Default for ClaudePrefsFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            providers: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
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
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CodexPrefsFile {
    pub schema_version: u32,
    #[serde(default)]
    pub providers: BTreeMap<String, CodexProviderPrefs>,
}

impl Default for CodexPrefsFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            providers: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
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
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HookupPrefsFile {
    pub schema_version: u32,
    #[serde(default)]
    pub targets: BTreeMap<String, BTreeMap<String, GenericHookupPrefs>>,
}

impl Default for HookupPrefsFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            targets: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ModelCatalogUrlBucket {
    #[serde(default)]
    pub ids: Vec<String>,
    #[serde(default)]
    pub fetched_at: Option<f64>,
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
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ModelsCacheFile {
    pub schema_version: u32,
    #[serde(default)]
    pub providers: BTreeMap<String, ModelCatalogEntry>,
    #[serde(default)]
    pub codex_providers: BTreeMap<String, ModelCatalogEntry>,
    #[serde(flatten)]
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
