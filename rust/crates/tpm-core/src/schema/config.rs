#![forbid(unsafe_code)]

use std::collections::{BTreeMap, HashSet};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::schema::collect_extra_fields;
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

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AlertSettings {
    pub enabled: bool,
    pub threshold_percent: u8,
    pub notify_on_reset: bool,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for AlertSettings {
    fn default() -> Self {
        Self {
            enabled: true,
            threshold_percent: 10,
            notify_on_reset: false,
            extra: BTreeMap::new(),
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
        let extra = collect_extra_fields(obj, &["enabled", "threshold_percent", "notify_on_reset"]);
        Self {
            enabled,
            threshold_percent,
            notify_on_reset,
            extra,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlanAccountConfig {
    pub account_id: String,
    pub provider: String,
    pub region: String,
    pub label: String,
    pub enabled: bool,
    pub plan_scope: String,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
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
        let extra = collect_extra_fields(
            obj,
            &[
                "account_id",
                "provider",
                "region",
                "label",
                "enabled",
                "plan_scope",
            ],
        );
        Some(Self {
            account_id,
            provider: provider.to_string(),
            region,
            label,
            enabled,
            plan_scope,
            extra,
        })
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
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
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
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
            extra: BTreeMap::new(),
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
        let extra = collect_extra_fields(
            obj,
            &[
                "provider",
                "region",
                "refresh_minutes",
                "alert",
                "accounts",
                "active_target_id",
                "overview_mode",
            ],
        );
        Self {
            provider,
            region,
            refresh_minutes,
            alert,
            accounts,
            active_target_id,
            overview_mode,
            extra,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ConfigFile {
    pub schema_version: u32,
    pub settings: Settings,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for ConfigFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            settings: Settings::default(),
            extra: BTreeMap::new(),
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
            extra: collect_extra_fields(obj, &["schema_version", "settings"]),
        }
    }
}

// ---------------------------------------------------------------------------
// appearance.json (bare object, NO schema_version)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AppearancePreferences {
    pub theme: String,
    pub quota_style: String,
    pub card_plan_mode: String,
    pub card_metered_mode: String,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for AppearancePreferences {
    fn default() -> Self {
        Self {
            theme: "system".to_string(),
            quota_style: "default".to_string(),
            card_plan_mode: "single".to_string(),
            card_metered_mode: "stacked".to_string(),
            extra: BTreeMap::new(),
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
        let extra = collect_extra_fields(
            obj,
            &[
                "theme",
                "quota_style",
                "card_plan_mode",
                "card_metered_mode",
            ],
        );
        Self {
            theme,
            quota_style,
            card_plan_mode,
            card_metered_mode,
            extra,
        }
    }
}

// ---------------------------------------------------------------------------
// widget.json
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WidgetPreferences {
    pub x: Option<i32>,
    pub y: Option<i32>,
    pub visible: bool,
    pub topmost: bool,
    pub desktop_mode: bool,
    pub width: u32,
    pub height: u32,
    pub onboarding_dismissed: bool,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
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
            extra: BTreeMap::new(),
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
        let extra = collect_extra_fields(
            obj,
            &[
                "x",
                "y",
                "visible",
                "topmost",
                "desktop_mode",
                "width",
                "height",
                "onboarding_dismissed",
            ],
        );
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
            extra,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WidgetFile {
    pub schema_version: u32,
    pub widget: WidgetPreferences,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for WidgetFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            widget: WidgetPreferences::default(),
            extra: BTreeMap::new(),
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
            extra: collect_extra_fields(obj, &["schema_version", "widget"]),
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
    fn config_appearance_widget_preserve_future_unknown_keys() -> Result<(), serde_json::Error> {
        let cfg_raw = json!({
            "schema_version": 1,
            "future_root": "keep-root",
            "settings": {
                "provider": "volcengine",
                "region": "cn-beijing",
                "refresh_minutes": 15,
                "future_setting": 42,
                "alert": { "enabled": true, "threshold_percent": 10, "notify_on_reset": false, "future_alert": true }
            }
        });
        let cfg_out = serde_json::to_value(ConfigFile::from_json_tolerant(&cfg_raw))?;
        assert_eq!(cfg_out["future_root"], "keep-root");
        assert_eq!(cfg_out["settings"]["future_setting"], 42);
        assert_eq!(cfg_out["settings"]["alert"]["future_alert"], true);

        let app_raw = json!({"theme": "dark", "quota_style": "ring", "future_theme_flag": "v2"});
        let app_out = serde_json::to_value(AppearancePreferences::from_json_tolerant(&app_raw))?;
        assert_eq!(app_out["theme"], "dark");
        assert_eq!(app_out["future_theme_flag"], "v2");

        let wid_raw = json!({"schema_version": 1, "widget": {"width": 400, "height": 180, "future_snap": "right"}});
        let wid_out = serde_json::to_value(WidgetFile::from_json_tolerant(&wid_raw))?;
        assert_eq!(wid_out["widget"]["future_snap"], "right");

        let geom = parse_window_geometry(&json!({"settings": [760, 620], "bad": [-1, 10]}));
        assert_eq!(geom.get("settings"), Some(&[760.0, 620.0]));
        assert!(!geom.contains_key("bad"));
        Ok(())
    }
}
