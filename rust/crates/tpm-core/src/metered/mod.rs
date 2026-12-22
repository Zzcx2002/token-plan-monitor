#![forbid(unsafe_code)]

//! Pay-as-you-go (metered) billing engine:
//! - 68-rule built-in pricing catalog + tiered/off-peak estimator
//! - 5 metered control-plane HTTP clients
//! - 7 passive local JSONL & strictly read-only SQLite token readers
//! - 3-Pass event deduplication, dual-track reconciler, Decimal conservation
//! - Per-model `TokenStats` + O(1) incremental `TodayTokenAccumulator`
//! - Formula-injection-safe CSV export.

pub mod clients;
pub mod csv_export;
pub mod model_display;
pub mod pricing;
pub mod pricing_catalog;
pub mod proxy;
pub mod readers;
pub mod reconciler;
pub mod reconciler_account;
pub mod reconciler_dedup;
pub mod token_accumulator;
pub mod token_stats;
pub mod token_types;

#[cfg(test)]
mod tests;
#[cfg(test)]
mod tests_audit;

use chrono::{DateTime, NaiveDateTime, TimeZone, Utc};

pub use pricing_catalog::{
    BUILTIN_PRICE_RULE_SPECS, CATALOG_UPDATED_AT, METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK, METERED_PROVIDER_OPENAI_COMPAT, METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_XIAOMI_MIMO,
};

/// Parse an ISO-8601 / RFC-3339 timestamp into UTC (parity with Python `core/models.py::datetime_from_iso`).
pub fn datetime_from_iso(raw: &str) -> Option<DateTime<Utc>> {
    let text = raw.trim();
    if text.is_empty() {
        return None;
    }
    if let Ok(dt) = DateTime::parse_from_rfc3339(text) {
        return Some(dt.with_timezone(&Utc));
    }
    let normalized = text.replace(' ', "T");
    if let Ok(dt) = DateTime::parse_from_rfc3339(&normalized) {
        return Some(dt.with_timezone(&Utc));
    }
    if let Ok(naive) = NaiveDateTime::parse_from_str(&normalized, "%Y-%m-%dT%H:%M:%S%.f") {
        return Some(Utc.from_utc_datetime(&naive));
    }
    if let Ok(naive) = NaiveDateTime::parse_from_str(&normalized, "%Y-%m-%dT%H:%M:%S") {
        return Some(Utc.from_utc_datetime(&naive));
    }
    None
}
