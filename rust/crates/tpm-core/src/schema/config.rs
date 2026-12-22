#![forbid(unsafe_code)]

use std::collections::{BTreeMap, HashSet};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::vault::validate_plan_account_id;

pub const SCHEMA_VERSION: u32 = 1;

pub const PROVIDER_IDS: &[&str] = &[
    "volcengine",
    "bailian",
    "antigravity",
    "xiaomi_mimo",
    "codex",
];

pub fn default_region_for_provider(provider: &str) -> &'static str {
    match provider {
        "volcengine" | "bailian" => "cn-beijing",
        "xiaomi_mimo" => "cn",
        "antigravity" | "codex" => "local",
        _ => "cn-beijing",
    }
}

pub fn is_valid_provider_region(provider: &str, region: &str) -> bool {
    let trimmed = region.trim();
    match provider {
        "antigravity" | "codex" => trimmed == "local",
        "xiaomi_mimo" => matches!(trimmed, "cn" | "sgp" | "ams"),
        "bailian" => trimmed == "cn-beijing",
        "volcengine" => is_valid_cloud_region(trimmed),
        _ => false,
    }
}

fn is_valid_cloud_region(s: &str) -> bool {
    let bytes = s.as_bytes();
    if bytes.len() < 4 {
        return false;
    }
    bytes[0].is_ascii_lowercase()
        && bytes[1].is_ascii_lowercase()
        && bytes[2] == b'-'
        && bytes[3..]
            .iter()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || *b == b'-')
}

pub fn is_valid_plan_scope(provider: &str, scope: &str) -> bool {
    match provider {
        "volcengine" => matches!(scope, "all" | "agent_plan" | "coding_plan"),
        "bailian" => matches!(scope, "all" | "token_plan" | "coding_plan"),
        "antigravity" => matches!(scope, "all" | "antigravity_plan"),
        "xiaomi_mimo" => matches!(scope, "all" | "token_plan"),
        "codex" => matches!(scope, "all" | "codex_plan"),
        _ => false,
    }
}

pub(crate) fn sanitize_single_line(raw: &str, max_chars: usize) -> String {
    let replaced: String = raw
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    let collapsed = replaced.split_whitespace().collect::<Vec<_>>().join(" ");
    collapsed.chars().take(max_chars).collect()
}

// ---------------------------------------------------------------------------
// config.json
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AlertSettings {
    pub enabled: bool,
    pub threshold_percent: u8,
    pub notify_on_reset: bool,
}

impl Default for AlertSettings {
    fn default() -> Self {
        Self {
            enabled: true,
            threshold_percent: 10,
            notify_on_reset: false,
        }
    }
}

impl AlertSettings {
    pub fn from_json_tolerant(value: Option<&Value>) -> Self {
        let Some(obj) = value.and_then(Value::as_object) else {
            return Self::default();
        };
        let enabled = obj.get("enabled").and_then(Value::as_bool).unwrap_or(true);
        let threshold_percent = obj
            .get("threshold_percent")
            .and_then(Value::as_i64)
            .filter(|&v| (1..=99).contains(&v))
            .map(|v| v as u8)
            .unwrap_or(10);
        let notify_on_reset = obj
            .get("notify_on_reset")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        Self {
            enabled,
            threshold_percent,
            notify_on_reset,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PlanAccountConfig {
    pub account_id: String,
    pub provider: String,
    pub region: String,
    pub label: String,
    pub enabled: bool,
    pub plan_scope: String,
}

impl PlanAccountConfig {
    pub fn from_json_tolerant(value: &Value) -> Option<Self> {
        let obj = value.as_object()?;
        let provider = obj.get("provider")?.as_str()?.trim();
        if !PROVIDER_IDS.contains(&provider) {
            return None;
        }
        let account_id = validate_plan_account_id(obj.get("account_id")?.as_str()?).ok()?;
        let default_reg = default_region_for_provider(provider);
        let region = obj
            .get("region")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|r| is_valid_provider_region(provider, r))
            .unwrap_or(default_reg)
            .to_string();
        let label = obj
            .get("label")
            .and_then(Value::as_str)
            .map(|s| sanitize_single_line(s, 32))
            .unwrap_or_default();
        let enabled = obj.get("enabled").and_then(Value::as_bool).unwrap_or(true);
        let plan_scope = obj
            .get("plan_scope")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| is_valid_plan_scope(provider, s))
            .unwrap_or("all")
            .to_string();
        Some(Self {
            account_id,
            provider: provider.to_string(),
            region,
            label,
            enabled,
            plan_scope,
        })
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Settings {
    pub provider: String,
    pub region: String,
    pub refresh_minutes: u32,
    pub alert: AlertSettings,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub accounts: Vec<PlanAccountConfig>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub active_target_id: String,
    #[serde(
        default = "default_overview_mode",
        skip_serializing_if = "is_default_overview"
    )]
    pub overview_mode: String,
}

fn default_overview_mode() -> String {
    "all".to_string()
}

fn is_default_overview(mode: &String) -> bool {
    mode == "all"
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            provider: "volcengine".to_string(),
            region: "cn-beijing".to_string(),
            refresh_minutes: 15,
            alert: AlertSettings::default(),
            accounts: Vec::new(),
            active_target_id: String::new(),
            overview_mode: "all".to_string(),
        }
    }
}

impl Settings {
    pub fn from_json_tolerant(value: Option<&Value>) -> Self {
        let Some(obj) = value.and_then(Value::as_object) else {
            return Self::default();
        };
        let provider = obj
            .get("provider")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|p| PROVIDER_IDS.contains(p))
            .unwrap_or("volcengine")
            .to_string();
        let default_reg = default_region_for_provider(&provider);
        let region = obj
            .get("region")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|r| is_valid_provider_region(&provider, r))
            .unwrap_or(default_reg)
            .to_string();
        let refresh_minutes = obj
            .get("refresh_minutes")
            .and_then(Value::as_i64)
            .filter(|&v| (5..=1440).contains(&v))
            .map(|v| v as u32)
            .unwrap_or(15);
        let alert = AlertSettings::from_json_tolerant(obj.get("alert"));
        let mut seen = HashSet::new();
        let accounts = obj
            .get("accounts")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter_map(PlanAccountConfig::from_json_tolerant)
                    .filter(|acct| seen.insert(acct.account_id.clone()))
                    .collect()
            })
            .unwrap_or_default();
        let active_target_id = obj
            .get("active_target_id")
            .and_then(Value::as_str)
            .map(|s| s.trim().to_string())
            .unwrap_or_default();
        let overview_mode = obj
            .get("overview_mode")
            .and_then(Value::as_str)
            .filter(|m| matches!(*m, "all" | "single"))
            .unwrap_or("all")
            .to_string();
        Self {
            provider,
            region,
            refresh_minutes,
            alert,
            accounts,
            active_target_id,
            overview_mode,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ConfigFile {
    pub schema_version: u32,
    pub settings: Settings,
}

impl Default for ConfigFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            settings: Settings::default(),
        }
    }
}

impl ConfigFile {
    pub fn from_json_tolerant(value: &Value) -> Self {
        let Some(obj) = value.as_object() else {
            return Self::default();
        };
        if obj.get("schema_version").and_then(Value::as_u64) != Some(u64::from(SCHEMA_VERSION)) {
            return Self::default();
        }
        Self {
            schema_version: SCHEMA_VERSION,
            settings: Settings::from_json_tolerant(obj.get("settings")),
        }
    }
}

// ---------------------------------------------------------------------------
// appearance.json (bare object, NO schema_version)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AppearancePreferences {
    pub theme: String,
    pub quota_style: String,
    pub card_plan_mode: String,
    pub card_metered_mode: String,
}

impl Default for AppearancePreferences {
    fn default() -> Self {
        Self {
            theme: "system".to_string(),
            quota_style: "default".to_string(),
            card_plan_mode: "single".to_string(),
            card_metered_mode: "stacked".to_string(),
        }
    }
}

impl AppearancePreferences {
    pub fn from_json_tolerant(value: &Value) -> Self {
        let Some(obj) = value.as_object() else {
            return Self::default();
        };
        let theme = obj
            .get("theme")
            .and_then(Value::as_str)
            .filter(|v| matches!(*v, "light" | "dark" | "system"))
            .unwrap_or("system")
            .to_string();
        let quota_style = obj
            .get("quota_style")
            .and_then(Value::as_str)
            .filter(|v| matches!(*v, "default" | "ring"))
            .unwrap_or("default")
            .to_string();
        let card_plan_mode = obj
            .get("card_plan_mode")
            .and_then(Value::as_str)
            .filter(|v| matches!(*v, "single" | "stacked"))
            .unwrap_or("single")
            .to_string();
        let card_metered_mode = obj
            .get("card_metered_mode")
            .and_then(Value::as_str)
            .filter(|v| matches!(*v, "summary" | "stacked"))
            .unwrap_or("stacked")
            .to_string();
        Self {
            theme,
            quota_style,
            card_plan_mode,
            card_metered_mode,
        }
    }
}

// ---------------------------------------------------------------------------
// widget.json
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WidgetPreferences {
    pub x: Option<i32>,
    pub y: Option<i32>,
    pub visible: bool,
    pub topmost: bool,
    pub desktop_mode: bool,
    pub width: u32,
    pub height: u32,
    pub onboarding_dismissed: bool,
}

impl Default for WidgetPreferences {
    fn default() -> Self {
        Self {
            x: None,
            y: None,
            visible: true,
            topmost: true,
            desktop_mode: false,
            width: 384,
            height: 133,
            onboarding_dismissed: false,
        }
    }
}

impl WidgetPreferences {
    pub fn from_json_tolerant(value: Option<&Value>) -> Self {
        let Some(obj) = value.and_then(Value::as_object) else {
            return Self::default();
        };
        let coord = |key: &str| -> Option<i32> {
            obj.get(key)
                .and_then(Value::as_i64)
                .filter(|&v| v.abs() <= 1_000_000)
                .map(|v| v as i32)
        };
        let width = obj
            .get("width")
            .and_then(Value::as_i64)
            .filter(|&v| (320..=10_000).contains(&v))
            .map(|v| v as u32)
            .unwrap_or(384);
        let height = obj
            .get("height")
            .and_then(Value::as_i64)
            .filter(|&v| (133..=10_000).contains(&v))
            .map(|v| v as u32)
            .unwrap_or(133);
        Self {
            x: coord("x"),
            y: coord("y"),
            visible: obj.get("visible").and_then(Value::as_bool).unwrap_or(true),
            topmost: obj.get("topmost").and_then(Value::as_bool).unwrap_or(true),
            desktop_mode: obj
                .get("desktop_mode")
                .and_then(Value::as_bool)
                .unwrap_or(false),
            width,
            height,
            onboarding_dismissed: obj
                .get("onboarding_dismissed")
                .and_then(Value::as_bool)
                .unwrap_or(false),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WidgetFile {
    pub schema_version: u32,
    pub widget: WidgetPreferences,
}

impl Default for WidgetFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            widget: WidgetPreferences::default(),
        }
    }
}

impl WidgetFile {
    pub fn from_json_tolerant(value: &Value) -> Self {
        let Some(obj) = value.as_object() else {
            return Self::default();
        };
        if obj.get("schema_version").and_then(Value::as_u64) != Some(u64::from(SCHEMA_VERSION)) {
            return Self::default();
        }
        Self {
            schema_version: SCHEMA_VERSION,
            widget: WidgetPreferences::from_json_tolerant(obj.get("widget")),
        }
    }
}

// ---------------------------------------------------------------------------
// window_geometry.json (bare map, NO schema_version)
// ---------------------------------------------------------------------------

pub type WindowGeometry = BTreeMap<String, [f64; 2]>;

pub fn parse_window_geometry(value: &Value) -> WindowGeometry {
    let mut out = WindowGeometry::new();
    let Some(obj) = value.as_object() else {
        return out;
    };
    for (name, raw) in obj {
        if let Some(arr) = raw.as_array() {
            if arr.len() == 2 {
                if let (Some(w), Some(h)) = (arr[0].as_f64(), arr[1].as_f64()) {
                    if w.is_finite() && h.is_finite() && w > 0.0 && h > 0.0 {
                        out.insert(name.clone(), [w, h]);
                    }
                }
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn bare_appearance_and_window_geometry_roundtrip() {
        let app = AppearancePreferences::from_json_tolerant(
            &json!({"theme": "dark", "quota_style": "ring"}),
        );
        assert_eq!(app.theme, "dark");
        assert_eq!(app.quota_style, "ring");
        assert_eq!(app.card_plan_mode, "single");
        assert_eq!(app.card_metered_mode, "stacked");

        let geom = parse_window_geometry(&json!({"settings": [760, 620], "bad": [-1, 10]}));
        assert_eq!(geom.get("settings"), Some(&[760.0, 620.0]));
        assert!(!geom.contains_key("bad"));
    }
}
