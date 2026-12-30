#![forbid(unsafe_code)]

//! Core quota provider data models, error classification, timestamp parsing,
//! and symmetric two-plan query orchestration (parity with `core/models.py`,
//! `core/errors.py`, and `providers/http_common.py`).

use std::fmt;

use chrono::{DateTime, NaiveDateTime, TimeZone, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::paths::sha256_prefix12;

pub const PROVIDER_VOLCENGINE: &str = "volcengine";
pub const PROVIDER_BAILIAN: &str = "bailian";
pub const PROVIDER_ANTIGRAVITY: &str = "antigravity";
pub const PROVIDER_XIAOMI_MIMO: &str = "xiaomi_mimo";
pub const PROVIDER_CODEX: &str = "codex";

pub const PROVIDER_IDS: &[&str] = &[
    PROVIDER_VOLCENGINE,
    PROVIDER_BAILIAN,
    PROVIDER_ANTIGRAVITY,
    PROVIDER_XIAOMI_MIMO,
    PROVIDER_CODEX,
];

pub const WINDOW_ORDER: &[&str] = &["five_hour", "weekly", "monthly"];
pub const PLAN_TYPES: &[&str] = &[
    "agent_plan",
    "coding_plan",
    "token_plan",
    "antigravity_plan",
    "codex_plan",
];

pub const PROVIDER_DEFAULT_REGIONS: &[(&str, &str)] = &[
    (PROVIDER_VOLCENGINE, "cn-beijing"),
    (PROVIDER_BAILIAN, "cn-beijing"),
    (PROVIDER_ANTIGRAVITY, "local"),
    (PROVIDER_XIAOMI_MIMO, "cn"),
    (PROVIDER_CODEX, "local"),
];

pub const DEFAULT_ABSENT_PLAN_TTL_SECS: f64 = 3600.0;

pub fn provider_label(provider: &str) -> std::borrow::Cow<'static, str> {
    use std::borrow::Cow;
    match provider {
        PROVIDER_VOLCENGINE => Cow::Borrowed("火山方舟"),
        PROVIDER_BAILIAN => Cow::Borrowed("阿里云百炼"),
        PROVIDER_ANTIGRAVITY => Cow::Borrowed("Antigravity"),
        PROVIDER_XIAOMI_MIMO => Cow::Borrowed("小米 MiMo"),
        PROVIDER_CODEX => Cow::Borrowed("Codex"),
        other => Cow::Owned(crate::presentation::labels::sanitize_display_label(other)),
    }
}

pub fn default_region_for(provider: &str) -> &'static str {
    match provider {
        PROVIDER_VOLCENGINE | PROVIDER_BAILIAN => "cn-beijing",
        PROVIDER_ANTIGRAVITY | PROVIDER_CODEX => "local",
        PROVIDER_XIAOMI_MIMO => "cn",
        _ => "cn-beijing",
    }
}

/// Error category matching Python `core/errors.py::QueryError.category`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ErrorCategory {
    Query,
    Configuration,
    Authentication,
    Network,
    TransientProvider,
    Provider,
    Parse,
    NoActivePlan,
    Cache,
}

impl ErrorCategory {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Query => "query",
            Self::Configuration => "configuration",
            Self::Authentication => "authentication",
            Self::Network => "network",
            Self::TransientProvider => "transient_provider",
            Self::Provider => "provider",
            Self::Parse => "parse",
            Self::NoActivePlan => "no_active_plan",
            Self::Cache => "cache",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ProviderErrorDetail {
    pub category: ErrorCategory,
    pub message: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub retry_after: Option<f64>,
}

impl ProviderErrorDetail {
    pub fn new(category: ErrorCategory, message: impl Into<String>) -> Self {
        Self {
            category,
            message: message.into(),
            retry_after: None,
        }
    }

    pub fn with_retry_after(mut self, retry_after: Option<f64>) -> Self {
        self.retry_after = retry_after;
        self
    }

    pub fn configuration(msg: impl Into<String>) -> Self {
        Self::new(ErrorCategory::Configuration, msg)
    }

    pub fn authentication(msg: impl Into<String>) -> Self {
        Self::new(ErrorCategory::Authentication, msg)
    }

    pub fn network(msg: impl Into<String>) -> Self {
        Self::new(ErrorCategory::Network, msg)
    }

    pub fn transient(msg: impl Into<String>, retry_after: Option<f64>) -> Self {
        Self::new(ErrorCategory::TransientProvider, msg).with_retry_after(retry_after)
    }

    pub fn provider(msg: impl Into<String>) -> Self {
        Self::new(ErrorCategory::Provider, msg)
    }

    pub fn parse(msg: impl Into<String>) -> Self {
        Self::new(ErrorCategory::Parse, msg)
    }

    pub fn no_active_plan(msg: impl Into<String>) -> Self {
        Self::new(ErrorCategory::NoActivePlan, msg)
    }
}

impl fmt::Display for ProviderErrorDetail {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "[{}] {}", self.category.as_str(), self.message)
    }
}

impl std::error::Error for ProviderErrorDetail {}

pub type ProviderResult<T> = Result<T, ProviderErrorDetail>;

/// Provider monitoring status enum (mirrors `MonitorViewState.status`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ProviderStatus {
    Empty,
    Unconfigured,
    Ok,
    Stale,
    Error,
}

/// Identifying metadata for one monitored subscription plan target.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PlanIdentity {
    pub provider: String,
    pub region: String,
    pub account_id: String,
    pub plan_type: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub plan_name: Option<String>,
}

/// Control-plane AK/SK or wrapped API key credentials. Secret is never printed in `Debug`.
#[derive(Clone, PartialEq, Eq)]
pub struct Credentials {
    pub access_key_id: String,
    pub secret_access_key: String,
}

impl fmt::Debug for Credentials {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Credentials")
            .field("access_key_id", &self.access_key_id)
            .field("secret_access_key", &"<redacted>")
            .finish()
    }
}

impl Credentials {
    pub fn new(access_key_id: &str, secret_access_key: &str) -> ProviderResult<Self> {
        let ak = access_key_id.trim();
        let sk = secret_access_key.trim();
        if ak.is_empty() || sk.is_empty() {
            return Err(ProviderErrorDetail::configuration(
                "AccessKey ID 和 Secret AccessKey 均不能为空",
            ));
        }
        Ok(Self {
            access_key_id: ak.to_string(),
            secret_access_key: sk.to_string(),
        })
    }
}

/// Wrap a single API key into [`Credentials`] without exposing it in fingerprints.
pub fn api_key_credentials(api_key: &str) -> ProviderResult<Credentials> {
    let clean = api_key.trim();
    if clean.is_empty() {
        return Err(ProviderErrorDetail::configuration("API Key 不能为空"));
    }
    let digest = sha256_prefix12(clean.as_bytes());
    Ok(Credentials {
        access_key_id: format!("key:{digest}"),
        secret_access_key: clean.to_string(),
    })
}

fn is_control_char(c: char) -> bool {
    let cp = c as u32;
    cp <= 0x1F || cp == 0x7F
}

pub(crate) fn sanitize_bounded(raw: &str, max_chars: usize, replace_with_space: bool) -> String {
    let mut out = String::new();
    for ch in raw.chars() {
        if is_control_char(ch) {
            if replace_with_space {
                out.push(' ');
            }
        } else {
            out.push(ch);
        }
    }
    out.chars().take(max_chars).collect()
}

fn clean_optional_label(raw: Option<String>, max_chars: usize) -> Option<String> {
    let text = raw?;
    let cleaned = sanitize_bounded(&text, max_chars, true);
    let trimmed = cleaned.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.to_string())
    }
}

/// One quota window inside a [`UsageSnapshot`].
#[derive(Debug, Clone, PartialEq)]
pub struct QuotaWindow {
    pub kind: String,
    pub used_percent: f64,
    pub reset_at: Option<DateTime<Utc>>,
    pub quota: Option<f64>,
    pub used: Option<f64>,
    pub label: Option<String>,
}

impl QuotaWindow {
    pub fn new(
        kind: impl Into<String>,
        used_percent: f64,
        reset_at: Option<DateTime<Utc>>,
        quota: Option<f64>,
        used: Option<f64>,
        label: Option<String>,
    ) -> ProviderResult<Self> {
        let kind = kind.into();
        if !WINDOW_ORDER.contains(&kind.as_str()) {
            return Err(ProviderErrorDetail::parse(format!(
                "Unknown quota window: {kind}"
            )));
        }
        if !used_percent.is_finite()
            || quota.is_some_and(|v| !v.is_finite())
            || used.is_some_and(|v| !v.is_finite())
        {
            return Err(ProviderErrorDetail::parse("Quota values must be finite"));
        }
        Ok(Self {
            kind,
            used_percent,
            reset_at,
            quota,
            used,
            label: clean_optional_label(label, 32),
        })
    }

    pub fn remaining_percent(&self) -> f64 {
        100.0 - self.used_percent
    }

    pub fn remaining_absolute(&self) -> Option<f64> {
        match (self.quota, self.used) {
            (Some(q), Some(u)) => Some(q - u),
            _ => None,
        }
    }

    /// Serialize to canonical JSON matching Python `QuotaWindow.to_dict()`.
    pub fn to_json_value(&self) -> Value {
        let mut map = serde_json::Map::new();
        map.insert("kind".to_string(), Value::String(self.kind.clone()));
        map.insert(
            "used_percent".to_string(),
            serde_json::json!(self.used_percent),
        );
        map.insert(
            "reset_at".to_string(),
            match self.reset_at {
                Some(dt) => Value::String(datetime_to_iso(dt)),
                None => Value::Null,
            },
        );
        map.insert("quota".to_string(), serde_json::Value::from(self.quota));
        map.insert("used".to_string(), serde_json::Value::from(self.used));
        if let Some(ref label) = self.label {
            map.insert("label".to_string(), Value::String(label.clone()));
        }
        Value::Object(map)
    }
}

/// Normalized quota snapshot across all 5 providers (matches Python `UsageSnapshot`).
#[derive(Debug, Clone, PartialEq)]
pub struct UsageSnapshot {
    pub plan_type: String,
    pub plan_name: Option<String>,
    pub queried_at: DateTime<Utc>,
    pub windows: Vec<QuotaWindow>,
}

impl UsageSnapshot {
    pub fn new(
        plan_type: impl Into<String>,
        plan_name: Option<String>,
        queried_at: DateTime<Utc>,
        windows: Vec<QuotaWindow>,
    ) -> ProviderResult<Self> {
        let plan_type = plan_type.into();
        if !PLAN_TYPES.contains(&plan_type.as_str()) {
            return Err(ProviderErrorDetail::parse(format!(
                "Unknown plan type: {plan_type}"
            )));
        }
        if windows.is_empty() {
            return Err(ProviderErrorDetail::parse(
                "A snapshot must contain at least one quota window",
            ));
        }
        Ok(Self {
            plan_type,
            plan_name: clean_optional_label(plan_name, 64),
            queried_at,
            windows,
        })
    }

    /// Serialize to canonical JSON matching Python `UsageSnapshot.to_dict()`.
    pub fn to_json_value(&self) -> Value {
        serde_json::json!({
            "plan_type": self.plan_type,
            "plan_name": self.plan_name,
            "queried_at": datetime_to_iso(self.queried_at),
            "windows": self.windows.iter().map(QuotaWindow::to_json_value).collect::<Vec<_>>(),
        })
    }
}

/// Format UTC timestamp matching Python `datetime.astimezone(UTC).isoformat().replace("+00:00", "Z")`.
pub fn datetime_to_iso(dt: DateTime<Utc>) -> String {
    let micros = dt.timestamp_subsec_micros();
    if micros == 0 {
        dt.format("%Y-%m-%dT%H:%M:%SZ").to_string()
    } else {
        dt.format("%Y-%m-%dT%H:%M:%S%.6fZ").to_string()
    }
}

/// Validate and normalize a provider region string (matches `core/models.py::validate_region`).
pub fn validate_region(provider: &str, region: &str) -> ProviderResult<String> {
    let normalized = region.trim();
    if matches!(provider, PROVIDER_ANTIGRAVITY | PROVIDER_CODEX) {
        if normalized != "local" {
            return Err(ProviderErrorDetail::configuration(format!(
                "{}只支持 local 地域",
                provider_label(provider)
            )));
        }
        return Ok(normalized.to_string());
    }
    if provider == PROVIDER_XIAOMI_MIMO {
        if !matches!(normalized, "cn" | "sgp" | "ams") {
            return Err(ProviderErrorDetail::configuration(format!(
                "{}只支持 cn / sgp / ams 地域",
                provider_label(provider)
            )));
        }
        return Ok(normalized.to_string());
    }
    if !is_valid_region_pattern(normalized) {
        return Err(ProviderErrorDetail::configuration(
            "Region 格式无效，例如 cn-beijing",
        ));
    }
    if provider == PROVIDER_BAILIAN && normalized != "cn-beijing" {
        return Err(ProviderErrorDetail::configuration(format!(
            "{}只支持 cn-beijing 地域",
            provider_label(provider)
        )));
    }
    Ok(normalized.to_string())
}

fn is_valid_region_pattern(s: &str) -> bool {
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

/// Parse epoch seconds, epoch milliseconds, or ISO-8601 string into UTC `DateTime`.
/// Matches Python `core/models.py::parse_reset_time`.
pub fn parse_reset_time(value: Option<&Value>) -> ProviderResult<Option<DateTime<Utc>>> {
    let Some(val) = value else {
        return Ok(None);
    };
    if val.is_null() {
        return Ok(None);
    }
    let numeric: f64 = match val {
        Value::String(s) => {
            let text = s.trim();
            if text.is_empty() {
                return Ok(None);
            }
            if let Ok(n) = text.parse::<f64>() {
                n
            } else {
                return parse_iso_datetime(text).map(Some);
            }
        }
        Value::Number(n) => n
            .as_f64()
            .ok_or_else(|| ProviderErrorDetail::parse("重置时间不是有限数值"))?,
        Value::Null => return Ok(None),
        Value::Bool(_) | Value::Array(_) | Value::Object(_) => {
            return Err(ProviderErrorDetail::parse("重置时间格式无效"));
        }
    };
    if !numeric.is_finite() {
        return Err(ProviderErrorDetail::parse("重置时间不是有限数值"));
    }
    if numeric <= 0.0 {
        return Ok(None);
    }
    let seconds = if numeric >= 100_000_000_000.0 {
        numeric / 1000.0
    } else {
        numeric
    };
    let micros_f = (seconds * 1_000_000.0).round();
    if !micros_f.is_finite() || micros_f > 253_402_300_799_000_000.0 {
        return Err(ProviderErrorDetail::parse("重置时间超出有效范围"));
    }
    let total_micros = micros_f as i64;
    let whole_secs = total_micros.div_euclid(1_000_000);
    let sub_micros = total_micros.rem_euclid(1_000_000) as u32;
    Utc.timestamp_opt(whole_secs, sub_micros * 1_000)
        .single()
        .map(Some)
        .ok_or_else(|| ProviderErrorDetail::parse("重置时间超出有效范围"))
}

fn parse_iso_datetime(text: &str) -> ProviderResult<DateTime<Utc>> {
    if let Ok(dt) = DateTime::parse_from_rfc3339(text) {
        return Ok(dt.with_timezone(&Utc));
    }
    let normalized = text.replace(' ', "T");
    if let Ok(dt) = DateTime::parse_from_rfc3339(&normalized) {
        return Ok(dt.with_timezone(&Utc));
    }
    if let Ok(naive) = NaiveDateTime::parse_from_str(&normalized, "%Y-%m-%dT%H:%M:%S%.f") {
        return Ok(Utc.from_utc_datetime(&naive));
    }
    if let Ok(naive) = NaiveDateTime::parse_from_str(&normalized, "%Y-%m-%dT%H:%M:%S") {
        return Ok(Utc.from_utc_datetime(&naive));
    }
    Err(ProviderErrorDetail::parse("重置时间格式无效"))
}

pub use super::plan_tier::{
    canonical_plan_tier_token, classify_plan_tier_bucket, extract_plan_tier,
    sanitize_plan_tier_override, PlanTierBucket,
};
