#![forbid(unsafe_code)]

//! Generic OpenAI / Anthropic compatible metered client (plus OpenRouter credits probe).

use std::collections::BTreeMap;

use chrono::{DateTime, NaiveDate, Utc};
use rust_decimal::Decimal;
use serde_json::Value;

use crate::decimal::decimal_to_str;
use crate::http::{parse_and_validate_http_url, HttpMethod, HttpTransport};
use crate::metered::clients::{parse_opt_decimal, request_json, validate_upstream_url};
use crate::providers::models::{datetime_to_iso, ProviderResult};
use crate::schema::metered::MeteredAccountConfig;
use crate::schema::metered_ledger::{MeteredBalance, OfficialDailyBill, PointsBalance};

const ANTHROPIC_VERSION: &str = "2023-06-01";
const OPENROUTER_CREDITS_URL: &str = "https://openrouter.ai/api/v1/credits";
const SERVICE_NAME: &str = "兼容推理网关";

pub struct OpenAiCompatMeteredClient<'a, T: HttpTransport> {
    upstream_url: String,
    api_key: String,
    transport: &'a T,
}

impl<'a, T: HttpTransport> OpenAiCompatMeteredClient<'a, T> {
    pub fn new(
        config: &MeteredAccountConfig,
        api_key: &str,
        transport: &'a T,
    ) -> ProviderResult<Self> {
        let upstream_url = validate_upstream_url(&config.base_url)?;
        Ok(Self {
            upstream_url,
            api_key: api_key.trim().to_string(),
            transport,
        })
    }

    pub fn upstream_url(&self) -> &str {
        &self.upstream_url
    }

    pub fn is_anthropic_upstream(&self) -> bool {
        is_anthropic_upstream_url(&self.upstream_url)
    }

    pub fn headers(&self, anthropic_override: Option<bool>) -> Vec<(String, String)> {
        let is_anthropic = anthropic_override.unwrap_or_else(|| self.is_anthropic_upstream());
        let mut hdrs = vec![("Accept".to_string(), "application/json".to_string())];
        if is_anthropic {
            hdrs.push((
                "anthropic-version".to_string(),
                ANTHROPIC_VERSION.to_string(),
            ));
            if !self.api_key.is_empty() {
                hdrs.push(("x-api-key".to_string(), self.api_key.clone()));
            }
        } else if !self.api_key.is_empty() {
            hdrs.push((
                "Authorization".to_string(),
                format!("Bearer {}", self.api_key),
            ));
        }
        hdrs
    }

    pub fn fetch_balance(&self, now: DateTime<Utc>) -> ProviderResult<Option<MeteredBalance>> {
        let host = parse_and_validate_http_url(&self.upstream_url, false)
            .map(|p| p.host.to_ascii_lowercase())
            .unwrap_or_default();
        if host == "openrouter.ai" && !self.api_key.is_empty() {
            let body = request_json(
                self.transport,
                HttpMethod::Get,
                OPENROUTER_CREDITS_URL,
                self.headers(Some(false)),
                Vec::new(),
                SERVICE_NAME,
                "OpenRouter API Key 无效",
                now,
            )?;
            return parse_openrouter_credits(&body, now);
        }
        Ok(None)
    }

    pub fn fetch_daily_bills(
        &self,
        _start_date: NaiveDate,
        _end_date: NaiveDate,
    ) -> Vec<OfficialDailyBill> {
        Vec::new()
    }
}

pub fn is_anthropic_upstream_url(url: &str) -> bool {
    let Ok(parsed) = parse_and_validate_http_url(url, false) else {
        return false;
    };
    let host = parsed.host.to_ascii_lowercase();
    let path = parsed
        .path_and_query
        .split('?')
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    let path = path.trim_end_matches('/');
    host == "api.anthropic.com"
        || host.ends_with(".anthropic.com")
        || path == "/anthropic"
        || path.ends_with("/anthropic")
        || path.contains("/anthropic/")
        || path.ends_with("/apps/anthropic")
        || path.ends_with("/api/compatible")
}

/// Parse OpenRouter `/api/v1/credits` response into [`MeteredBalance`].
pub fn parse_openrouter_credits(
    body: &Value,
    now: DateTime<Utc>,
) -> ProviderResult<Option<MeteredBalance>> {
    let Some(data) = body.get("data").and_then(Value::as_object) else {
        return Ok(None);
    };
    let total_credits = parse_opt_decimal(data.get("total_credits"), "total_credits")?;
    let total_usage = parse_opt_decimal(data.get("total_usage"), "total_usage")?;
    let (Some(tc), Some(tu)) = (total_credits, total_usage) else {
        return Ok(None);
    };
    let rem = tc - tu;
    Ok(Some(MeteredBalance {
        currency: "USD".to_string(),
        total_available: Some(decimal_to_str(rem)),
        cash_balance: None,
        granted_balance: None,
        credit_balance: None,
        frozen_balance: None,
        points: vec![PointsBalance {
            label: "OpenRouter Credits".to_string(),
            remaining: decimal_to_str(rem),
            total: Some(decimal_to_str(tc)),
            unit: "USD".to_string(),
            expires_at: None,
            extra: BTreeMap::new(),
        }],
        queried_at: Some(datetime_to_iso(now)),
        is_available: Some(rem > Decimal::ZERO),
        extra: BTreeMap::new(),
    }))
}
