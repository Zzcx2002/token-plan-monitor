#![forbid(unsafe_code)]

//! Pure JSON response parsers and deduplication helpers for Xiaomi MiMo
//! metered balance (`/v1/platform/balance`) and daily bills (`/v1/platform/billing/daily`).

use std::collections::BTreeMap;

use chrono::{DateTime, NaiveDate, Utc};
use rust_decimal::Decimal;
use serde_json::{Map, Value};

use crate::decimal::{decimal_to_str, parse_decimal_str};
use crate::metered::clients::{
    parse_opt_decimal, require_json_object, truncate_chars, value_to_error_str,
};
use crate::providers::common::{classify_http_error, safe_error};
use crate::providers::models::{
    datetime_to_iso, ErrorCategory, ProviderErrorDetail, ProviderResult,
};
use crate::schema::metered::normalize_currency;
use crate::schema::metered_ledger::{
    MeteredBalance, OfficialDailyBill, PointsBalance, TokenUsageBreakdown,
};

const MIMO_AUTH_PARTS: &[&str] = &["auth", "invalid_api_key", "invalid_key", "unauthorized"];

pub(crate) fn check_error_envelope<'a>(
    raw: &'a Map<String, Value>,
    context: &str,
    payload_keys: &[&str],
    allow_list_data: bool,
) -> ProviderResult<Option<&'a Map<String, Value>>> {
    let raw_err = raw.get("error");
    let raw_code = raw.get("code");
    let raw_data = raw.get("data");
    let data_obj = raw_data.and_then(Value::as_object);
    let has_payload = (allow_list_data && raw_data.is_some_and(Value::is_array))
        || payload_keys
            .iter()
            .any(|k| raw.contains_key(*k) || data_obj.is_some_and(|d| d.contains_key(*k)));

    let has_truthy_err = match raw_err {
        None | Some(Value::Null) | Some(Value::Bool(false)) => false,
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
        Some(Value::Number(n)) => n.as_i64() != Some(0),
        Some(Value::Bool(true)) => true,
    };

    let code_is_ok = match raw_code {
        None | Some(Value::Null) => true,
        Some(Value::Number(n)) => n.as_i64() == Some(0) || (has_payload && n.as_i64() == Some(200)),
        Some(Value::String(s)) => {
            matches!(s.as_str(), "" | "0" | "OK" | "ok") || (has_payload && s == "200")
        }
        _ => false,
    };

    if has_truthy_err || !code_is_ok {
        let err_src = raw_err.and_then(Value::as_object).unwrap_or(raw);
        let code = value_to_error_str(err_src.get("code").or_else(|| err_src.get("type")));
        let msg = match raw_err {
            Some(Value::String(s)) => s.clone(),
            _ => value_to_error_str(err_src.get("message").or_else(|| err_src.get("msg"))),
        };
        let detail = safe_error(&code, &msg);
        if classify_http_error(200, &code, MIMO_AUTH_PARTS) == ErrorCategory::Authentication {
            return Err(ProviderErrorDetail::authentication(format!(
                "小米 MiMo {context}鉴权失败：{detail}"
            )));
        }
        return Err(ProviderErrorDetail::provider(format!(
            "小米 MiMo {context}接口返回错误：{detail}"
        )));
    }
    Ok(data_obj)
}

/// Parse MiMo `/v1/platform/balance` JSON response into [`MeteredBalance`].
pub fn parse_mimo_balance(
    body: &Value,
    preferred_currency: &str,
    now: DateTime<Utc>,
) -> ProviderResult<MeteredBalance> {
    let raw = require_json_object(body, "小米 MiMo 余额")?;
    let data_obj = check_error_envelope(
        raw,
        "余额",
        &[
            "balance_infos",
            "total_available",
            "available_balance",
            "total_balance",
            "cash_balance",
            "cash",
        ],
        false,
    )?;

    let preferred = normalize_currency(Some(preferred_currency), "CNY");
    let raw_is_available = raw.get("is_available").and_then(Value::as_bool);
    let has_infos = raw.get("balance_infos").is_some_and(|v| !v.is_null())
        || data_obj
            .and_then(|d| d.get("balance_infos"))
            .is_some_and(|v| !v.is_null());

    let (chosen, other_infos): (&Map<String, Value>, Vec<&Map<String, Value>>) = if has_infos {
        let infos = raw
            .get("balance_infos")
            .filter(|v| !v.is_null())
            .or_else(|| data_obj.and_then(|d| d.get("balance_infos")))
            .and_then(Value::as_array)
            .filter(|arr| !arr.is_empty())
            .ok_or_else(|| ProviderErrorDetail::parse("小米 MiMo 余额响应缺少 balance_infos"))?;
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
        let chosen_obj = infos
            .get(chosen_idx)
            .and_then(Value::as_object)
            .ok_or_else(|| ProviderErrorDetail::parse("小米 MiMo balance_infos 条目格式无效"))?;
        let others = infos
            .iter()
            .enumerate()
            .filter(|(i, _)| *i != chosen_idx)
            .filter_map(|(_, v)| v.as_object())
            .collect();
        (chosen_obj, others)
    } else {
        (data_obj.unwrap_or(raw), Vec::new())
    };

    let currency = normalize_currency(chosen.get("currency").and_then(Value::as_str), &preferred);
    let total = parse_opt_decimal(
        first_present(
            chosen,
            &["total_available", "available_balance", "total_balance"],
        ),
        "total_available",
    )?;
    let cash = parse_opt_decimal(
        first_present(chosen, &["cash_balance", "cash", "topped_up_balance"]),
        "cash_balance",
    )?;
    let granted = parse_opt_decimal(
        first_present(
            chosen,
            &[
                "gift_balance",
                "granted_balance",
                "grant_balance",
                "voucher_balance",
            ],
        ),
        "granted_balance",
    )?;
    let credit = parse_opt_decimal(
        first_present(
            chosen,
            &["credit_available", "credit_balance", "credit_limit"],
        ),
        "credit_balance",
    )?;
    let frozen = parse_opt_decimal(
        first_present(chosen, &["frozen_balance", "frozen"]),
        "frozen_balance",
    )?;
    let raw_points = parse_opt_decimal(
        first_present(chosen, &["points", "point_balance"]),
        "points",
    )?;

    if total.is_none()
        && cash.is_none()
        && granted.is_none()
        && credit.is_none()
        && frozen.is_none()
        && raw_points.is_none()
    {
        return Err(ProviderErrorDetail::parse(
            "小米 MiMo 余额响应缺少有效金额字段",
        ));
    }

    let mut points = Vec::new();
    if let Some(g) = granted.filter(|v| *v > Decimal::ZERO) {
        points.push(point_entry("赠金余额", g, &currency));
    }
    if let Some(cr) = credit.filter(|v| *v > Decimal::ZERO) {
        points.push(point_entry("授信额度", cr, &currency));
    }
    if let Some(p) = raw_points.filter(|v| *v > Decimal::ZERO) {
        points.push(point_entry("平台积分", p, "积分"));
    }
    for item in other_infos {
        let other_curr = normalize_currency(item.get("currency").and_then(Value::as_str), "");
        let other_total = parse_opt_decimal(
            first_present(
                item,
                &["total_available", "available_balance", "total_balance"],
            ),
            "total_available",
        )
        .ok()
        .flatten();
        if !other_curr.is_empty() {
            if let Some(ot) = other_total.filter(|v| *v > Decimal::ZERO) {
                points.push(point_entry(&format!("{other_curr} 余额"), ot, &other_curr));
            }
        }
    }

    let is_available = raw_is_available
        .or_else(|| {
            data_obj
                .and_then(|d| d.get("is_available"))
                .and_then(Value::as_bool)
        })
        .or_else(|| chosen.get("is_available").and_then(Value::as_bool))
        .or_else(|| {
            let effective = total.or_else(|| {
                let parts: Vec<Decimal> = [cash, granted, credit].into_iter().flatten().collect();
                if parts.is_empty() {
                    None
                } else {
                    Some(parts.into_iter().fold(Decimal::ZERO, |a, b| a + b))
                }
            });
            effective.map(|e| e > Decimal::ZERO)
        });

    Ok(MeteredBalance {
        currency,
        total_available: total.map(decimal_to_str),
        cash_balance: cash.map(decimal_to_str),
        granted_balance: granted.map(decimal_to_str),
        credit_balance: credit.map(decimal_to_str),
        frozen_balance: frozen.map(decimal_to_str),
        points,
        queried_at: Some(datetime_to_iso(now)),
        is_available,
        extra: BTreeMap::new(),
    })
}

fn point_entry(label: &str, remaining: Decimal, unit: &str) -> PointsBalance {
    PointsBalance {
        label: label.to_string(),
        remaining: decimal_to_str(remaining),
        total: None,
        unit: unit.to_string(),
        expires_at: None,
        extra: BTreeMap::new(),
    }
}

/// Parse one MiMo daily billing JSON response into [`OfficialDailyBill`] rows.
pub fn parse_mimo_daily_rows(
    body: &Map<String, Value>,
    account_id: &str,
) -> ProviderResult<Vec<OfficialDailyBill>> {
    let items = match body.get("data") {
        Some(Value::Array(arr)) => arr.as_slice(),
        Some(Value::Object(obj)) => extract_items_array(obj)?,
        _ => extract_items_array(body)?,
    };

    let mut rows = Vec::with_capacity(items.len());
    for (idx, item) in items.iter().enumerate() {
        let line_no = idx + 1;
        let obj = item.as_object().ok_or_else(|| {
            ProviderErrorDetail::parse(format!("小米 MiMo 日账单第 {line_no} 行结构无效"))
        })?;
        let raw_date: String = first_present(obj, &["date", "bill_date", "day"])
            .and_then(Value::as_str)
            .unwrap_or_default()
            .chars()
            .take(10)
            .collect();
        if NaiveDate::parse_from_str(&raw_date, "%Y-%m-%d").is_err() {
            return Err(ProviderErrorDetail::parse(format!(
                "小米 MiMo 日账单第 {line_no} 行日期无效"
            )));
        }
        let model = first_present(obj, &["model", "model_name", "product"])
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("all");
        let currency = normalize_currency(obj.get("currency").and_then(Value::as_str), "CNY");
        let actual = parse_opt_decimal(
            first_present(
                obj,
                &[
                    "final_paid_amount",
                    "actual_amount",
                    "payable_amount",
                    "real_amount",
                    "amount",
                ],
            ),
            "actual_cost",
        )?
        .unwrap_or(Decimal::ZERO);
        let original = parse_opt_decimal(
            first_present(obj, &["original_amount", "total_amount"]),
            "original_cost",
        )?;
        let discount = parse_opt_decimal(
            first_present(obj, &["discount_amount", "deduct_amount"]),
            "discount_cost",
        )?;
        let grant = parse_opt_decimal(
            first_present(
                obj,
                &[
                    "gift_amount",
                    "grant_amount",
                    "voucher_amount",
                    "granted_amount",
                ],
            ),
            "grant_offset",
        )?;

        let mut in_tok = int_field(obj, &["input_tokens", "prompt_tokens"]);
        let cache_read = int_field(
            obj,
            &["cache_read_tokens", "cached_tokens", "cache_hit_tokens"],
        );
        if obj.contains_key("prompt_tokens")
            && obj.get("input_tokens").is_none_or(Value::is_null)
            && cache_read <= in_tok
        {
            in_tok -= cache_read;
        }
        let usage = TokenUsageBreakdown {
            input_tokens: in_tok,
            output_tokens: int_field(obj, &["output_tokens", "completion_tokens"]),
            cache_read_tokens: cache_read,
            cache_write_tokens: int_field(obj, &["cache_write_tokens"]),
            reasoning_tokens: int_field(obj, &["reasoning_tokens"]),
            requests: int_field(obj, &["requests", "request_count", "calls"]),
            reasoning_included_in_output: None,
            extra: BTreeMap::new(),
        };
        rows.push(OfficialDailyBill {
            date: raw_date,
            account_id: account_id.to_string(),
            model: truncate_chars(model, 120),
            usage,
            actual_cost: decimal_to_str(actual),
            currency,
            original_cost: original.map(decimal_to_str),
            discount_cost: discount.map(decimal_to_str),
            grant_offset: grant.map(decimal_to_str),
            source: "mimo_daily_bill".to_string(),
            extra: BTreeMap::new(),
        });
    }
    Ok(rows)
}

fn extract_items_array(obj: &Map<String, Value>) -> ProviderResult<&[Value]> {
    for key in ["items", "records", "list", "daily_bills"] {
        if let Some(val) = obj.get(key) {
            if val.is_null() {
                continue;
            }
            if let Some(arr) = val.as_array() {
                return Ok(arr.as_slice());
            }
            return Err(ProviderErrorDetail::parse("小米 MiMo 日账单列表必须是数组"));
        }
    }
    Ok(&[])
}

pub(crate) fn mimo_next_page(body: &Map<String, Value>, current_page: usize) -> (String, bool) {
    let container = body.get("data").and_then(Value::as_object).unwrap_or(body);
    if container.get("has_more").and_then(Value::as_bool) == Some(false) {
        return (String::new(), false);
    }
    if let Some(nc) = container
        .get("next_cursor")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        return (nc.to_string(), true);
    }
    if container.get("has_more").and_then(Value::as_bool) == Some(true) {
        return (String::new(), true);
    }
    if let Some(tp) = container
        .get("total_pages")
        .and_then(Value::as_u64)
        .and_then(|v| usize::try_from(v).ok())
    {
        if current_page < tp {
            return (String::new(), true);
        }
    }
    (String::new(), false)
}

fn canonical_dec_key(raw: Option<&str>) -> String {
    match raw {
        None => String::new(),
        Some(s) => parse_decimal_str(s, "fp")
            .map(decimal_to_str)
            .unwrap_or_else(|_| s.to_string()),
    }
}

pub(crate) fn bill_fingerprint(row: &OfficialDailyBill) -> String {
    format!(
        "{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}",
        row.date,
        row.model,
        row.currency,
        canonical_dec_key(Some(&row.actual_cost)),
        canonical_dec_key(row.original_cost.as_deref()),
        canonical_dec_key(row.discount_cost.as_deref()),
        canonical_dec_key(row.grant_offset.as_deref()),
        row.usage.input_tokens,
        row.usage.output_tokens,
        row.usage.cache_read_tokens,
        row.usage.cache_write_tokens,
        row.usage.reasoning_tokens,
        row.usage.requests,
    )
}

fn first_present<'a>(obj: &'a Map<String, Value>, keys: &[&str]) -> Option<&'a Value> {
    for &key in keys {
        if let Some(v) = obj.get(key) {
            if !v.is_null() {
                return Some(v);
            }
        }
    }
    None
}

fn int_field(obj: &Map<String, Value>, keys: &[&str]) -> i64 {
    for &key in keys {
        match obj.get(key) {
            Some(Value::Number(n)) => {
                if let Some(i) = n.as_i64().filter(|&v| v >= 0) {
                    return i;
                }
            }
            Some(Value::String(s)) => {
                let t = s.trim();
                if !t.is_empty() && t.bytes().all(|b| b.is_ascii_digit()) {
                    if let Ok(i) = t.parse::<i64>() {
                        return i;
                    }
                }
            }
            _ => {}
        }
    }
    0
}
