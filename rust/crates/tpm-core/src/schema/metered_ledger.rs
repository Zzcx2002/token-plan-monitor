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

    /// Cache hit ratio matching Python `TokenUsageBreakdown.cache_hit_ratio`.
    pub fn cache_hit_ratio(&self) -> Option<f64> {
        let denom = self.input_tokens + self.cache_read_tokens + self.cache_write_tokens;
        if denom <= 0 {
            None
        } else {
            Some(self.cache_read_tokens as f64 / denom as f64)
        }
    }

    /// Combine two usage breakdowns identically to Python `TokenUsageBreakdown.__add__`.
    pub fn add_usage(&self, other: &Self) -> Self {
        let mut self_output = self.output_tokens;
        let mut other_output = other.output_tokens;
        let mut self_ri = self.reasoning_included_in_output;
        let mut other_ri = other.reasoning_included_in_output;
        let reasoning_included = if self_ri == other_ri {
            self_ri
        } else {
            if self_ri.is_none() {
                if self.output_tokens == 0 && self.reasoning_tokens == 0 {
                    self_ri = other_ri;
                } else {
                    self_ri = Some(self.reasoning_tokens <= self.output_tokens);
                }
            }
            if other_ri.is_none() {
                if other.output_tokens == 0 && other.reasoning_tokens == 0 {
                    other_ri = self_ri;
                } else {
                    other_ri = Some(other.reasoning_tokens <= other.output_tokens);
                }
            }
            if self_ri == other_ri {
                self_ri
            } else {
                if self_ri == Some(false) {
                    self_output += self.reasoning_tokens;
                } else {
                    other_output += other.reasoning_tokens;
                }
                Some(true)
            }
        };
        Self {
            input_tokens: self.input_tokens + other.input_tokens,
            output_tokens: self_output + other_output,
            cache_read_tokens: self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens: self.cache_write_tokens + other.cache_write_tokens,
            reasoning_tokens: self.reasoning_tokens + other.reasoning_tokens,
            requests: self.requests + other.requests,
            reasoning_included_in_output: reasoning_included,
            extra: BTreeMap::new(),
        }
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

    /// Normalize string fields identically to Python `MeteredLedgerEvent.__post_init__`.
    pub fn normalize_in_place(&mut self) {
        let trimmed_model = self.model.trim();
        let chosen = if trimmed_model.is_empty() {
            "unknown"
        } else {
            trimmed_model
        };
        self.model = chosen.chars().take(120).collect();
        self.rid = self
            .rid
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(|s| s.chars().take(128).collect());
        self.host = self
            .host
            .as_deref()
            .map(|s| s.trim().to_ascii_lowercase())
            .filter(|s| !s.is_empty())
            .map(|s| s.chars().take(32).collect());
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
