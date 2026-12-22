#![forbid(unsafe_code)]

use std::collections::BTreeMap;

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::decimal::{optional_decimal_to_str, parse_decimal_str};
use crate::error::CoreResult;

pub const METERED_LEDGER_VERSION: u32 = 1;

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct TokenUsageBreakdown {
    #[serde(default)]
    pub input_tokens: i64,
    #[serde(default)]
    pub output_tokens: i64,
    #[serde(default)]
    pub cache_read_tokens: i64,
    #[serde(default)]
    pub cache_write_tokens: i64,
    #[serde(default)]
    pub reasoning_tokens: i64,
    #[serde(default)]
    pub requests: i64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reasoning_included_in_output: Option<bool>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

impl TokenUsageBreakdown {
    /// Compute total tokens identically to Python `TokenUsageBreakdown.total_tokens`.
    pub fn total_tokens(&self) -> i64 {
        let extra_reasoning = match self.reasoning_included_in_output {
            Some(true) => (self.reasoning_tokens - self.output_tokens).max(0),
            Some(false) => self.reasoning_tokens,
            None => {
                if self.reasoning_tokens > self.output_tokens {
                    self.reasoning_tokens
                } else {
                    0
                }
            }
        };
        self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
            + extra_reasoning
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MeteredLedgerEvent {
    pub v: u32,
    pub id: String,
    pub t: String,
    pub account_id: String,
    pub provider: String,
    #[serde(default = "default_model_name")]
    pub model: String,
    #[serde(default)]
    pub usage: TokenUsageBreakdown,
    #[serde(default)]
    pub estimated_cost: Option<String>,
    #[serde(default)]
    pub cache_saved_cost: Option<String>,
    #[serde(default = "default_currency")]
    pub currency: String,
    #[serde(default)]
    pub pricing_rule_id: Option<String>,
    #[serde(default = "default_status_code")]
    pub status_code: i64,
    #[serde(default)]
    pub latency_ms: i64,
    #[serde(default = "default_event_source")]
    pub source: String,
    #[serde(default)]
    pub rid: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub host: Option<String>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

fn default_model_name() -> String {
    "unknown".to_string()
}

fn default_currency() -> String {
    "CNY".to_string()
}

fn default_status_code() -> i64 {
    200
}

fn default_event_source() -> String {
    "local_proxy".to_string()
}

impl MeteredLedgerEvent {
    pub fn source_rank(&self) -> i64 {
        if self.source == "local_proxy" {
            1
        } else {
            0
        }
    }

    pub fn rank_tuple(&self) -> (i64, i64, i64) {
        (
            self.source_rank(),
            self.usage.output_tokens,
            self.usage.total_tokens(),
        )
    }

    pub fn estimated_cost_decimal(&self) -> CoreResult<Option<Decimal>> {
        match self.estimated_cost.as_deref() {
            None => Ok(None),
            Some(s) if s.trim().is_empty() => Ok(None),
            Some(s) => parse_decimal_str(s, "estimated_cost").map(Some),
        }
    }

    pub fn cache_saved_cost_decimal(&self) -> CoreResult<Option<Decimal>> {
        match self.cache_saved_cost.as_deref() {
            None => Ok(None),
            Some(s) if s.trim().is_empty() => Ok(None),
            Some(s) => parse_decimal_str(s, "cache_saved_cost").map(Some),
        }
    }

    pub fn normalized_costs(&self) -> CoreResult<(Option<String>, Option<String>)> {
        let est = optional_decimal_to_str(self.estimated_cost_decimal()?);
        let saved = optional_decimal_to_str(self.cache_saved_cost_decimal()?);
        Ok((est, saved))
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PointsBalance {
    pub label: String,
    pub remaining: String,
    #[serde(default)]
    pub total: Option<String>,
    #[serde(default = "default_points_unit")]
    pub unit: String,
    #[serde(default)]
    pub expires_at: Option<String>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

fn default_points_unit() -> String {
    "积分".to_string()
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MeteredBalance {
    pub currency: String,
    #[serde(default)]
    pub total_available: Option<String>,
    #[serde(default)]
    pub cash_balance: Option<String>,
    #[serde(default)]
    pub granted_balance: Option<String>,
    #[serde(default)]
    pub credit_balance: Option<String>,
    #[serde(default)]
    pub frozen_balance: Option<String>,
    #[serde(default)]
    pub points: Vec<PointsBalance>,
    #[serde(default)]
    pub queried_at: Option<String>,
    #[serde(default)]
    pub is_available: Option<bool>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OfficialDailyBill {
    pub date: String,
    pub account_id: String,
    pub model: String,
    #[serde(default)]
    pub usage: TokenUsageBreakdown,
    pub actual_cost: String,
    #[serde(default = "default_currency")]
    pub currency: String,
    #[serde(default)]
    pub original_cost: Option<String>,
    #[serde(default)]
    pub discount_cost: Option<String>,
    #[serde(default)]
    pub grant_offset: Option<String>,
    #[serde(default = "default_bill_source")]
    pub source: String,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

fn default_bill_source() -> String {
    "official_bill".to_string()
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OfficialBillsFile {
    pub schema_version: u32,
    pub account_id: String,
    #[serde(default)]
    pub bills: Vec<OfficialDailyBill>,
    #[serde(default)]
    pub balance: Option<MeteredBalance>,
    #[serde(flatten, default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra: BTreeMap<String, Value>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_usage_total_matches_reasoning_rules() {
        let included = TokenUsageBreakdown {
            input_tokens: 100,
            output_tokens: 50,
            reasoning_tokens: 30,
            reasoning_included_in_output: Some(true),
            ..Default::default()
        };
        assert_eq!(included.total_tokens(), 150);

        let separate = TokenUsageBreakdown {
            input_tokens: 100,
            output_tokens: 50,
            reasoning_tokens: 30,
            reasoning_included_in_output: Some(false),
            ..Default::default()
        };
        assert_eq!(separate.total_tokens(), 180);

        let heuristic = TokenUsageBreakdown {
            input_tokens: 100,
            output_tokens: 20,
            reasoning_tokens: 30,
            reasoning_included_in_output: None,
            ..Default::default()
        };
        assert_eq!(heuristic.total_tokens(), 150);
    }
}
