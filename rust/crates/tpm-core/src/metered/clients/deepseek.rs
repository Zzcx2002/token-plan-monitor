#![forbid(unsafe_code)]

//! DeepSeek Official balance client (`GET https://api.deepseek.com/user/balance`).

use std::collections::BTreeMap;

use chrono::{DateTime, NaiveDate, Utc};
use rust_decimal::Decimal;
use serde_json::Value;

use crate::decimal::decimal_to_str;
use crate::http::{HttpMethod, HttpTransport};
use crate::metered::clients::{parse_opt_decimal, request_json, require_json_object};
use crate::providers::models::{datetime_to_iso, ProviderErrorDetail, ProviderResult};
use crate::schema::metered::{normalize_currency, MeteredAccountConfig};
use crate::schema::metered_ledger::{MeteredBalance, OfficialDailyBill, PointsBalance};

pub const DEEPSEEK_BALANCE_URL: &str = "https://api.deepseek.com/user/balance";
const SERVICE_NAME: &str = "DeepSeek 官方";

pub struct DeepSeekMeteredClient<'a, T: HttpTransport> {
    config: &'a MeteredAccountConfig,
    api_key: String,
    transport: &'a T,
}

impl<'a, T: HttpTransport> DeepSeekMeteredClient<'a, T> {
    pub fn new(
        config: &'a MeteredAccountConfig,
        api_key: &str,
        transport: &'a T,
    ) -> ProviderResult<Self> {
        let clean = api_key.trim();
        if clean.is_empty() {
            return Err(ProviderErrorDetail::configuration(
                "DeepSeek API Key 未配置",
            ));
        }
        Ok(Self {
            config,
            api_key: clean.to_string(),
            transport,
        })
    }

    pub fn fetch_balance(&self, now: DateTime<Utc>) -> ProviderResult<MeteredBalance> {
        let body = request_json(
            self.transport,
            HttpMethod::Get,
            DEEPSEEK_BALANCE_URL,
            vec![
                (
                    "Authorization".to_string(),
                    format!("Bearer {}", self.api_key),
                ),
                ("Accept".to_string(), "application/json".to_string()),
            ],
            Vec::new(),
            SERVICE_NAME,
            "DeepSeek API Key 无效或已过期",
            now,
        )?;
        parse_deepseek_balance(&body, &self.config.currency, now)
    }

    pub fn fetch_daily_bills(
        &self,
        _start_date: NaiveDate,
        _end_date: NaiveDate,
    ) -> Vec<OfficialDailyBill> {
        Vec::new()
    }
}

/// Parse DeepSeek `/user/balance` JSON response into [`MeteredBalance`].
pub fn parse_deepseek_balance(
    body: &Value,
    preferred_currency: &str,
    now: DateTime<Utc>,
) -> ProviderResult<MeteredBalance> {
    let root = require_json_object(body, "DeepSeek 余额")?;
    let is_available = root.get("is_available").and_then(Value::as_bool);
    let infos = root
        .get("balance_infos")
        .and_then(Value::as_array)
        .filter(|arr| !arr.is_empty())
        .ok_or_else(|| ProviderErrorDetail::parse("DeepSeek 余额响应缺少 balance_infos"))?;

    let preferred = normalize_currency(Some(preferred_currency), "CNY");
    let chosen_idx = infos
        .iter()
        .position(|item| {
            item.as_object()
                .and_then(|o| o.get("currency"))
                .and_then(Value::as_str)
                .map(|c| normalize_currency(Some(c), "") == preferred)
                .unwrap_or(false)
        })
        .unwrap_or(0);

    let chosen = infos
        .get(chosen_idx)
        .and_then(Value::as_object)
        .ok_or_else(|| ProviderErrorDetail::parse("DeepSeek balance_infos 条目格式无效"))?;

    let currency = normalize_currency(chosen.get("currency").and_then(Value::as_str), &preferred);
    let total = parse_opt_decimal(chosen.get("total_balance"), "total_balance")?;
    let granted = parse_opt_decimal(chosen.get("granted_balance"), "granted_balance")?;
    let topped_up = parse_opt_decimal(chosen.get("topped_up_balance"), "topped_up_balance")?;

    let mut points = Vec::new();
    if let Some(g) = granted.filter(|v| *v > Decimal::ZERO) {
        points.push(PointsBalance {
            label: "赠金余额".to_string(),
            remaining: decimal_to_str(g),
            total: None,
            unit: currency.clone(),
            expires_at: None,
            extra: BTreeMap::new(),
        });
    }

    for (idx, item) in infos.iter().enumerate() {
        if idx == chosen_idx {
            continue;
        }
        let Some(obj) = item.as_object() else {
            continue;
        };
        let other_curr = normalize_currency(obj.get("currency").and_then(Value::as_str), "");
        let other_total = parse_opt_decimal(obj.get("total_balance"), "total_balance")?;
        if !other_curr.is_empty() {
            if let Some(ot) = other_total.filter(|v| *v > Decimal::ZERO) {
                points.push(PointsBalance {
                    label: format!("{other_curr} 余额"),
                    remaining: decimal_to_str(ot),
                    total: None,
                    unit: other_curr,
                    expires_at: None,
                    extra: BTreeMap::new(),
                });
            }
        }
    }

    Ok(MeteredBalance {
        currency,
        total_available: total.map(decimal_to_str),
        cash_balance: topped_up.map(decimal_to_str),
        granted_balance: granted.map(decimal_to_str),
        credit_balance: None,
        frozen_balance: None,
        points,
        queried_at: Some(datetime_to_iso(now)),
        is_available,
        extra: BTreeMap::new(),
    })
}
