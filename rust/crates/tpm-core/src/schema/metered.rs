#![forbid(unsafe_code)]

use std::collections::{BTreeMap, HashSet};

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::decimal::{decimal_to_str, optional_decimal, parse_decimal};
use crate::error::{CoreError, CoreResult};
use crate::schema::collect_extra_fields;
use crate::vault::validate_metered_account_id;

pub use crate::schema::metered_ledger::{
    MeteredBalance, MeteredLedgerEvent, OfficialBillsFile, OfficialDailyBill, PointsBalance,
    TokenUsageBreakdown, METERED_LEDGER_VERSION,
};

pub const METERED_SCHEMA_VERSION: u32 = 1;
pub const DEFAULT_PROXY_PORT: u16 = 18765;

pub const METERED_PROVIDER_IDS: &[&str] = &[
    "volcengine_metered",
    "bailian_metered",
    "deepseek",
    "xiaomi_mimo",
    "openai_compatible",
];

pub fn normalize_currency(raw: Option<&str>, default: &str) -> String {
    let Some(s) = raw.map(str::trim).filter(|s| !s.is_empty()) else {
        return default.to_string();
    };
    let upper = s.to_ascii_uppercase();
    if upper == "RMB" {
        return "CNY".to_string();
    }
    if (3..=6).contains(&upper.len()) && upper.bytes().all(|b| b.is_ascii_uppercase()) {
        upper
    } else {
        default.to_string()
    }
}

// ---------------------------------------------------------------------------
// metered.json
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MeteredAccountConfig {
    pub account_id: String,
    pub provider: String,
    pub label: String,
    pub enabled: bool,
    pub region: String,
    pub base_url: String,
    pub reuse_plan_credentials: bool,
    pub currency: String,
    pub daily_budget: Option<String>,
    pub monthly_budget: Option<String>,
    pub balance_alert_threshold: Option<String>,
    pub spike_10m_threshold: Option<String>,
    pub proxy_inject_key: bool,
    pub refresh_minutes: u32,
    pub allow_unauthenticated_passthrough: bool,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl MeteredAccountConfig {
    pub fn from_json_tolerant(value: &Value) -> CoreResult<Self> {
        let obj = value.as_object().ok_or_else(|| {
            CoreError::Validation("metered account must be an object".to_string())
        })?;
        let account_id = validate_metered_account_id(
            obj.get("account_id")
                .and_then(Value::as_str)
                .ok_or_else(|| CoreError::Validation("missing metered account_id".to_string()))?,
        )?;
        let provider = obj
            .get("provider")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|p| METERED_PROVIDER_IDS.contains(p))
            .ok_or_else(|| CoreError::Validation("invalid metered provider".to_string()))?
            .to_string();
        let label = obj
            .get("label")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| CoreError::Validation("metered label cannot be empty".to_string()))?
            .chars()
            .take(48)
            .collect();
        let proxy_inject_key = obj
            .get("proxy_inject_key")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let allow_unauthenticated_passthrough = match obj.get("allow_unauthenticated_passthrough") {
            Some(v) => v.as_bool().unwrap_or(!proxy_inject_key),
            None => !proxy_inject_key,
        };
        let refresh_minutes = obj
            .get("refresh_minutes")
            .and_then(Value::as_i64)
            .filter(|&v| (1..=1440).contains(&v))
            .map(|v| v as u32)
            .unwrap_or(15);

        let opt_non_neg = |key: &str| -> CoreResult<Option<String>> {
            match optional_decimal(obj.get(key), key)? {
                Some(d) if d.is_sign_negative() => {
                    Err(CoreError::Validation(format!("{key} cannot be negative")))
                }
                Some(d) => Ok(Some(decimal_to_str(d))),
                None => Ok(None),
            }
        };

        let extra = collect_extra_fields(
            obj,
            &[
                "account_id",
                "provider",
                "label",
                "enabled",
                "region",
                "base_url",
                "reuse_plan_credentials",
                "currency",
                "daily_budget",
                "monthly_budget",
                "balance_alert_threshold",
                "spike_10m_threshold",
                "proxy_inject_key",
                "refresh_minutes",
                "allow_unauthenticated_passthrough",
            ],
        );

        Ok(Self {
            account_id,
            provider,
            label,
            enabled: obj.get("enabled").and_then(Value::as_bool).unwrap_or(true),
            region: obj
                .get("region")
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .unwrap_or("cn-beijing")
                .to_string(),
            base_url: obj
                .get("base_url")
                .and_then(Value::as_str)
                .map(|s| s.trim().to_string())
                .unwrap_or_default(),
            reuse_plan_credentials: obj
                .get("reuse_plan_credentials")
                .and_then(Value::as_bool)
                .unwrap_or(false),
            currency: normalize_currency(obj.get("currency").and_then(Value::as_str), "CNY"),
            daily_budget: opt_non_neg("daily_budget")?,
            monthly_budget: opt_non_neg("monthly_budget")?,
            balance_alert_threshold: opt_non_neg("balance_alert_threshold")?,
            spike_10m_threshold: opt_non_neg("spike_10m_threshold")?,
            proxy_inject_key,
            refresh_minutes,
            allow_unauthenticated_passthrough,
            extra,
        })
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MeteredProxyConfig {
    pub enabled: bool,
    pub port: u16,
    pub inject_stream_usage: bool,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for MeteredProxyConfig {
    fn default() -> Self {
        Self {
            enabled: false,
            port: DEFAULT_PROXY_PORT,
            inject_stream_usage: true,
            extra: BTreeMap::new(),
        }
    }
}

impl MeteredProxyConfig {
    pub fn from_json_tolerant(value: Option<&Value>) -> Self {
        let Some(obj) = value.and_then(Value::as_object) else {
            return Self::default();
        };
        let enabled = obj.get("enabled").and_then(Value::as_bool).unwrap_or(false);
        let port = obj
            .get("port")
            .and_then(Value::as_i64)
            .filter(|&p| (1024..=65535).contains(&p))
            .map(|p| p as u16)
            .unwrap_or(DEFAULT_PROXY_PORT);
        let inject_stream_usage = obj
            .get("inject_stream_usage")
            .and_then(Value::as_bool)
            .unwrap_or(true);
        let extra = collect_extra_fields(obj, &["enabled", "port", "inject_stream_usage"]);
        Self {
            enabled,
            port,
            inject_stream_usage,
            extra,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MeteredLogReaderConfig {
    pub enabled: bool,
    pub claude_enabled: bool,
    pub codex_enabled: bool,
    pub antigravity_enabled: bool,
    pub mimocode_enabled: bool,
    pub opencode_enabled: bool,
    pub hermes_enabled: bool,
    pub openclaw_enabled: bool,
    pub orca_enabled: bool,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for MeteredLogReaderConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            claude_enabled: true,
            codex_enabled: true,
            antigravity_enabled: true,
            mimocode_enabled: true,
            opencode_enabled: true,
            hermes_enabled: true,
            openclaw_enabled: true,
            orca_enabled: true,
            extra: BTreeMap::new(),
        }
    }
}

impl MeteredLogReaderConfig {
    pub fn from_json_tolerant(value: Option<&Value>) -> Self {
        let Some(obj) = value.and_then(Value::as_object) else {
            return Self::default();
        };
        let b = |k: &str| obj.get(k).and_then(Value::as_bool).unwrap_or(true);
        let extra = collect_extra_fields(
            obj,
            &[
                "enabled",
                "claude_enabled",
                "codex_enabled",
                "antigravity_enabled",
                "mimocode_enabled",
                "opencode_enabled",
                "hermes_enabled",
                "openclaw_enabled",
                "orca_enabled",
            ],
        );
        Self {
            enabled: b("enabled"),
            claude_enabled: b("claude_enabled"),
            codex_enabled: b("codex_enabled"),
            antigravity_enabled: b("antigravity_enabled"),
            mimocode_enabled: b("mimocode_enabled"),
            opencode_enabled: b("opencode_enabled"),
            hermes_enabled: b("hermes_enabled"),
            openclaw_enabled: b("openclaw_enabled"),
            orca_enabled: b("orca_enabled"),
            extra,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FxConversionConfig {
    pub enabled: bool,
    pub target_currency: String,
    pub rates: BTreeMap<String, String>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for FxConversionConfig {
    fn default() -> Self {
        let mut rates = BTreeMap::new();
        rates.insert("USD".to_string(), "7.25".to_string());
        Self {
            enabled: false,
            target_currency: "CNY".to_string(),
            rates,
            extra: BTreeMap::new(),
        }
    }
}

impl FxConversionConfig {
    pub fn from_json_tolerant(value: Option<&Value>) -> Self {
        let Some(obj) = value.and_then(Value::as_object) else {
            return Self::default();
        };
        let enabled = obj.get("enabled").and_then(Value::as_bool).unwrap_or(false);
        let target_currency =
            normalize_currency(obj.get("target_currency").and_then(Value::as_str), "CNY");
        let mut rates = BTreeMap::new();
        if let Some(raw_rates) = obj.get("rates").and_then(Value::as_object) {
            for (k, v) in raw_rates {
                let code = normalize_currency(Some(k), "");
                if code.is_empty() || code == target_currency {
                    continue;
                }
                if let Ok(rate) = parse_decimal(v, k) {
                    if rate > Decimal::ZERO {
                        rates.insert(code, decimal_to_str(rate));
                    }
                }
            }
        } else if target_currency == "USD" {
            rates.insert("CNY".to_string(), "0.14".to_string());
        } else {
            rates.insert("USD".to_string(), "7.25".to_string());
        }
        let extra = collect_extra_fields(obj, &["enabled", "target_currency", "rates"]);
        Self {
            enabled,
            target_currency,
            rates,
            extra,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MeteredPreferences {
    pub schema_version: u32,
    pub accounts: Vec<MeteredAccountConfig>,
    pub proxy: MeteredProxyConfig,
    pub log_reader: MeteredLogReaderConfig,
    pub fx: FxConversionConfig,
    pub alert_enabled: bool,
    pub proxy_respect_env_proxy: bool,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for MeteredPreferences {
    fn default() -> Self {
        Self {
            schema_version: METERED_SCHEMA_VERSION,
            accounts: Vec::new(),
            proxy: MeteredProxyConfig::default(),
            log_reader: MeteredLogReaderConfig::default(),
            fx: FxConversionConfig::default(),
            alert_enabled: true,
            proxy_respect_env_proxy: true,
            extra: BTreeMap::new(),
        }
    }
}

impl MeteredPreferences {
    pub fn from_json_tolerant(value: &Value) -> Self {
        let Some(obj) = value.as_object() else {
            return Self::default();
        };
        if let Some(ver) = obj.get("schema_version").and_then(Value::as_u64) {
            if ver != u64::from(METERED_SCHEMA_VERSION) {
                return Self::default();
            }
        }
        let mut seen = HashSet::new();
        let accounts = obj
            .get("accounts")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter_map(|item| MeteredAccountConfig::from_json_tolerant(item).ok())
                    .filter(|acct| seen.insert(acct.account_id.clone()))
                    .collect()
            })
            .unwrap_or_default();
        let extra = collect_extra_fields(
            obj,
            &[
                "schema_version",
                "accounts",
                "proxy",
                "log_reader",
                "fx",
                "alert_enabled",
                "proxy_respect_env_proxy",
            ],
        );
        Self {
            schema_version: METERED_SCHEMA_VERSION,
            accounts,
            proxy: MeteredProxyConfig::from_json_tolerant(obj.get("proxy")),
            log_reader: MeteredLogReaderConfig::from_json_tolerant(obj.get("log_reader")),
            fx: FxConversionConfig::from_json_tolerant(obj.get("fx")),
            alert_enabled: obj
                .get("alert_enabled")
                .and_then(Value::as_bool)
                .unwrap_or(true),
            proxy_respect_env_proxy: obj
                .get("proxy_respect_env_proxy")
                .and_then(Value::as_bool)
                .unwrap_or(true),
            extra,
        }
    }
}

// ---------------------------------------------------------------------------
// metered_pricing.json & metered/log_cursors.json
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ModelPriceRule {
    pub rule_id: String,
    pub provider: String,
    pub model_prefix: String,
    pub currency: String,
    pub input_per_m: String,
    pub output_per_m: String,
    pub cache_read_per_m: Option<String>,
    pub cache_write_per_m: Option<String>,
    pub reasoning_per_m: Option<String>,
    pub off_peak_multiplier: Option<String>,
    pub off_peak_fn: Option<String>,
    pub catalog_date: String,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MeteredPricingFile {
    pub schema_version: u32,
    #[serde(default)]
    pub rules: Vec<ModelPriceRule>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for MeteredPricingFile {
    fn default() -> Self {
        Self {
            schema_version: METERED_SCHEMA_VERSION,
            rules: Vec::new(),
            extra: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct JsonlCursorEntry {
    #[serde(default)]
    pub mtime_ns: i64,
    #[serde(default)]
    pub offset: u64,
    #[serde(default)]
    pub last_model: Option<String>,
    #[serde(default)]
    pub last_total_tokens: Option<u64>,
    #[serde(default)]
    pub inode: Option<u64>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct SqliteCursorEntry {
    #[serde(flatten)]
    pub fields: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct HermesCursorEntry {
    #[serde(flatten)]
    pub fields: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LogCursorsFile {
    pub v: u32,
    #[serde(default)]
    pub cursors: BTreeMap<String, JsonlCursorEntry>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sqlite_cursors: Option<BTreeMap<String, SqliteCursorEntry>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hermes_cursors: Option<BTreeMap<String, HermesCursorEntry>>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl Default for LogCursorsFile {
    fn default() -> Self {
        Self {
            v: 1,
            cursors: BTreeMap::new(),
            sqlite_cursors: None,
            hermes_cursors: None,
            extra: BTreeMap::new(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn metered_legacy_passthrough_and_future_fields_roundtrip() -> Result<(), serde_json::Error> {
        let raw = json!({
            "schema_version": 1,
            "future_metered_flag": "enabled",
            "proxy": { "enabled": false, "port": 18765, "future_proxy_opt": 7 },
            "accounts": [
                {
                    "account_id": "ds_main",
                    "provider": "deepseek",
                    "label": "DeepSeek",
                    "proxy_inject_key": false,
                    "future_acct_tag": "prod"
                },
                {
                    "account_id": "ds_inject",
                    "provider": "deepseek",
                    "label": "DeepSeek Inject",
                    "proxy_inject_key": true
                }
            ]
        });
        let prefs = MeteredPreferences::from_json_tolerant(&raw);
        assert_eq!(prefs.accounts.len(), 2);
        assert!(prefs.accounts[0].allow_unauthenticated_passthrough);
        assert!(!prefs.accounts[1].allow_unauthenticated_passthrough);

        let out = serde_json::to_value(prefs)?;
        assert_eq!(out["future_metered_flag"], "enabled");
        assert_eq!(out["proxy"]["future_proxy_opt"], 7);
        assert_eq!(out["accounts"][0]["future_acct_tag"], "prod");

        let pricing_raw = json!({
            "schema_version": 1,
            "future_pricing_note": "v2",
            "rules": [{
                "rule_id": "r1",
                "provider": "deepseek",
                "model_prefix": "deepseek-chat",
                "currency": "CNY",
                "input_per_m": "2",
                "output_per_m": "8",
                "cache_read_per_m": null,
                "cache_write_per_m": null,
                "reasoning_per_m": null,
                "off_peak_multiplier": null,
                "off_peak_fn": null,
                "catalog_date": "2026-12-01",
                "future_rule_tier": "gold"
            }]
        });
        let pricing: MeteredPricingFile = serde_json::from_value(pricing_raw)?;
        let pricing_out = serde_json::to_value(pricing)?;
        assert_eq!(pricing_out["future_pricing_note"], "v2");
        assert_eq!(pricing_out["rules"][0]["future_rule_tier"], "gold");
        Ok(())
    }
}
