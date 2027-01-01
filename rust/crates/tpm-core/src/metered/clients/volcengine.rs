#![forbid(unsafe_code)]

//! Volcengine Ark pay-as-you-go balance (`QueryBalanceAcct`) and split billing
//! (`ListSplitBillDetail`) client, reusing M1-A SigV4 HMAC-SHA256 signing.

use std::collections::BTreeMap;

use chrono::{DateTime, Datelike, NaiveDate, Utc};
use rust_decimal::Decimal;
use serde_json::{json, Map, Value};

use crate::decimal::decimal_to_str;
use crate::http::{send_with_keepalive_retry, HttpRequest, HttpResponse, HttpTransport};
use crate::metered::clients::{
    map_http_err, parse_opt_decimal, require_json_object, truncate_chars,
    METERED_CONNECT_TIMEOUT_MS, METERED_READ_TIMEOUT_MS,
};
use crate::providers::common::{is_auth_error, safe_error};
use crate::providers::models::{datetime_to_iso, ProviderErrorDetail, ProviderResult};
use crate::providers::signing::{sign_volcengine_request, VOLCENGINE_OPENAPI_HOST};
use crate::schema::metered::{normalize_currency, MeteredAccountConfig};
use crate::schema::metered_ledger::{
    MeteredBalance, OfficialDailyBill, PointsBalance, TokenUsageBreakdown,
};

pub const BILLING_SERVICE: &str = "billing";
pub const BILLING_VERSION: &str = "2022-01-01";
pub const MAX_BILL_PAGES: usize = 50;

const SERVICE_NAME: &str = "火山方舟计费";
const BILLING_AUTH_HINT: &str = "火山引擎 AK/SK 鉴权失败，请检查凭据与计费只读权限";
const BILLING_AUTH_ERROR_PARTS: &[&str] = &["auth", "denied", "signature", "forbidden"];
const ARK_PRODUCT_KEYWORDS: &[&str] = &["ark", "方舟", "doubao", "豆包", "maas"];
const TRANSIENT_HTTP_STATUSES: &[u16] = &[429, 500, 502, 503, 504];
const TRANSIENT_BILLING_ERROR_CODES: &[&str] = &[
    "throttling",
    "throttling.api",
    "throttling.user",
    "throttling.resource",
    "requestlimitexceeded",
    "internalerror",
    "internalerror.api",
    "serviceunavailable",
    "serviceunavailable.api",
    "serverbusy",
];
const RETRY_AFTER_BODY_KEYS: &[&str] = &[
    "RetryAfter",
    "RetryAfterSeconds",
    "retry_after",
    "retry_after_seconds",
];

pub struct VolcengineMeteredClient<'a, T: HttpTransport> {
    config: &'a MeteredAccountConfig,
    access_key_id: String,
    secret_access_key: String,
    transport: &'a T,
    last_bills_truncated: bool,
}

impl<'a, T: HttpTransport> VolcengineMeteredClient<'a, T> {
    pub fn new(
        config: &'a MeteredAccountConfig,
        access_key_id: impl Into<String>,
        secret_access_key: impl Into<String>,
        transport: &'a T,
    ) -> Self {
        Self {
            config,
            access_key_id: access_key_id.into(),
            secret_access_key: secret_access_key.into(),
            transport,
            last_bills_truncated: false,
        }
    }

    pub const fn last_bills_truncated(&self) -> bool {
        self.last_bills_truncated
    }

    fn call_billing(
        &self,
        action: &str,
        payload: Option<&Value>,
        now: DateTime<Utc>,
    ) -> ProviderResult<Value> {
        let body_bytes = match payload {
            Some(v) => serde_json::to_vec(v)
                .map_err(|e| ProviderErrorDetail::provider(format!("序列化请求体失败：{e}")))?,
            None => Vec::new(),
        };
        let signed = sign_volcengine_request(
            &self.access_key_id,
            &self.secret_access_key,
            action,
            &self.config.region,
            now,
            BILLING_SERVICE,
            BILLING_VERSION,
            &body_bytes,
            None,
        )?;
        let expected_prefix = format!("https://{VOLCENGINE_OPENAPI_HOST}/");
        if !signed.url.starts_with(&expected_prefix) {
            return Err(ProviderErrorDetail::provider("拒绝访问非官方火山引擎地址"));
        }
        let resp = send_with_keepalive_retry(self.transport, 2, || {
            Ok(HttpRequest::post(signed.url.clone(), signed.body.clone())
                .with_headers(signed.headers.clone())
                .with_timeouts(METERED_CONNECT_TIMEOUT_MS, METERED_READ_TIMEOUT_MS))
        })
        .map_err(|e| map_http_err(e, SERVICE_NAME))?;
        classify_volcengine_billing_response(action, &resp, now)
    }

    pub fn fetch_balance(&self, now: DateTime<Utc>) -> ProviderResult<MeteredBalance> {
        let body = self.call_billing("QueryBalanceAcct", None, now)?;
        parse_volcengine_balance(&body, now)
    }

    pub fn fetch_daily_bills(
        &mut self,
        start_date: NaiveDate,
        end_date: NaiveDate,
        now: DateTime<Utc>,
    ) -> ProviderResult<Vec<OfficialDailyBill>> {
        self.last_bills_truncated = false;
        if end_date < start_date {
            return Ok(Vec::new());
        }
        let mut periods = Vec::new();
        let mut y = start_date.year();
        let mut m = start_date.month();
        while (y, m) <= (end_date.year(), end_date.month()) {
            periods.push(format!("{y:04}-{m:02}"));
            m += 1;
            if m > 12 {
                m = 1;
                y += 1;
            }
        }

        let start_str = start_date.format("%Y-%m-%d").to_string();
        let end_str = end_date.format("%Y-%m-%d").to_string();
        let mut grouped: BTreeMap<(String, String, String), [Decimal; 4]> = BTreeMap::new();

        for period in periods {
            let mut offset: usize = 0;
            let limit: usize = 100;
            for page_idx in 0..MAX_BILL_PAGES {
                let mut req_map = Map::new();
                req_map.insert("BillPeriod".to_string(), json!(period));
                req_map.insert("Limit".to_string(), json!(limit));
                req_map.insert("Offset".to_string(), json!(offset));
                if start_date == end_date {
                    req_map.insert("ExpenseDate".to_string(), json!(start_str));
                }
                let body =
                    self.call_billing("ListSplitBillDetail", Some(&Value::Object(req_map)), now)?;
                let result = body
                    .get("Result")
                    .and_then(Value::as_object)
                    .cloned()
                    .unwrap_or_default();
                let items = result_items(&result);
                let has_more = result_has_more(&result, offset, items.len(), limit);
                for item in items {
                    let Some(obj) = item.as_object() else {
                        continue;
                    };
                    if !is_ark_bill_item(obj) {
                        continue;
                    }
                    let raw_date = extract_date_prefix(
                        obj.get("ExpenseDate").or_else(|| obj.get("BillingDate")),
                    );
                    if raw_date.len() != 10
                        || raw_date.as_str() < start_str.as_str()
                        || raw_date.as_str() > end_str.as_str()
                    {
                        continue;
                    }
                    let model = truncate_chars(
                        first_non_empty_str(obj, &["ModelName", "Element", "Product"])
                            .unwrap_or("方舟按量"),
                        120,
                    );
                    let curr =
                        normalize_currency(obj.get("Currency").and_then(Value::as_str), "CNY");
                    let Ok(cost_val) = parse_opt_decimal(obj.get("PayableAmount"), "PayableAmount")
                    else {
                        continue;
                    };
                    let Ok(orig_val) =
                        parse_opt_decimal(obj.get("OriginalBillAmount"), "OriginalBillAmount")
                    else {
                        continue;
                    };
                    let Ok(disc_val) = parse_opt_decimal(
                        obj.get("PreferentialBillAmount"),
                        "PreferentialBillAmount",
                    ) else {
                        continue;
                    };
                    let Ok(grant_val) = parse_opt_decimal(obj.get("CouponAmount"), "CouponAmount")
                    else {
                        continue;
                    };
                    let entry = grouped.entry((raw_date, model, curr)).or_insert([
                        Decimal::ZERO,
                        Decimal::ZERO,
                        Decimal::ZERO,
                        Decimal::ZERO,
                    ]);
                    entry[0] += cost_val.unwrap_or(Decimal::ZERO);
                    entry[1] += orig_val.unwrap_or(Decimal::ZERO);
                    entry[2] += disc_val.unwrap_or(Decimal::ZERO);
                    entry[3] += grant_val.unwrap_or(Decimal::ZERO);
                }
                if !has_more {
                    break;
                }
                if page_idx == MAX_BILL_PAGES - 1 {
                    self.last_bills_truncated = true;
                    break;
                }
                offset += limit;
            }
        }

        let bills = grouped
            .into_iter()
            .map(
                |((d_str, model, curr), [cost, orig, disc, grant])| OfficialDailyBill {
                    date: d_str,
                    account_id: self.config.account_id.clone(),
                    model: truncate_chars(model.trim(), 120),
                    usage: TokenUsageBreakdown::default(),
                    actual_cost: decimal_to_str(cost),
                    currency: curr,
                    original_cost: Some(decimal_to_str(orig)),
                    discount_cost: Some(decimal_to_str(disc)),
                    grant_offset: Some(decimal_to_str(grant)),
                    source: "volcengine_bill".to_string(),
                    extra: BTreeMap::new(),
                },
            )
            .collect();
        Ok(bills)
    }
}

/// Fail-closed HTTP & business error classifier for Volcengine Billing API.
pub fn classify_volcengine_billing_response(
    action: &str,
    resp: &HttpResponse,
    now: DateTime<Utc>,
) -> ProviderResult<Value> {
    let status = resp.status;
    let retry_after = resp.retry_after_seconds(now);
    let raw_body: Value = match serde_json::from_slice(&resp.body) {
        Ok(v) => v,
        Err(_) => {
            if matches!(status, 401 | 403) {
                return Err(ProviderErrorDetail::authentication(BILLING_AUTH_HINT));
            }
            if TRANSIENT_HTTP_STATUSES.contains(&status) {
                return Err(ProviderErrorDetail::transient(
                    format!("{SERVICE_NAME}暂时不可用（HTTP {status}）"),
                    retry_after,
                ));
            }
            if !(200..300).contains(&status) {
                return Err(ProviderErrorDetail::provider(format!(
                    "火山引擎 {action} 返回非 JSON 响应（HTTP {status}）"
                )));
            }
            return Err(ProviderErrorDetail::parse(format!(
                "火山引擎 {action} 成功响应不是有效 JSON"
            )));
        }
    };

    let obj = require_json_object(&raw_body, &format!("火山引擎 {action}"))?;
    let metadata = obj.get("ResponseMetadata").and_then(Value::as_object);
    if let Some(err) = metadata
        .and_then(|m| m.get("Error"))
        .and_then(Value::as_object)
    {
        let code = err
            .get("Code")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let msg = err
            .get("Message")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let detail = safe_error(&code, &msg);
        if matches!(status, 401 | 403) || is_auth_error(&code, BILLING_AUTH_ERROR_PARTS) {
            return Err(ProviderErrorDetail::authentication(format!(
                "AK/SK 鉴权失败：{detail}"
            )));
        }
        let is_transient_code =
            TRANSIENT_BILLING_ERROR_CODES.contains(&code.trim().to_ascii_lowercase().as_str());
        if is_transient_code || (code.is_empty() && TRANSIENT_HTTP_STATUSES.contains(&status)) {
            let body_retry = numeric_retry_after(&[Some(err), metadata, Some(obj)]);
            let effective = retry_after.or(body_retry);
            return Err(ProviderErrorDetail::transient(
                format!("火山引擎计费暂时不可用：{detail}"),
                effective,
            ));
        }
        return Err(ProviderErrorDetail::provider(format!(
            "火山引擎计费错误：{detail}"
        )));
    }

    if matches!(status, 401 | 403) {
        return Err(ProviderErrorDetail::authentication(BILLING_AUTH_HINT));
    }
    if TRANSIENT_HTTP_STATUSES.contains(&status) {
        return Err(ProviderErrorDetail::transient(
            format!("{SERVICE_NAME}暂时不可用（HTTP {status}）"),
            retry_after,
        ));
    }
    if !(200..300).contains(&status) {
        return Err(ProviderErrorDetail::provider(format!(
            "火山引擎计费错误（HTTP {status}）"
        )));
    }
    Ok(raw_body)
}

/// Parse `QueryBalanceAcct` JSON body into [`MeteredBalance`].
pub fn parse_volcengine_balance(
    body: &Value,
    now: DateTime<Utc>,
) -> ProviderResult<MeteredBalance> {
    let root = require_json_object(body, "火山引擎 QueryBalanceAcct")?;
    let result = root
        .get("Result")
        .and_then(Value::as_object)
        .unwrap_or(root);
    let currency = normalize_currency(result.get("Currency").and_then(Value::as_str), "CNY");
    let available = parse_opt_decimal(result.get("AvailableBalance"), "AvailableBalance")?;
    let cash = parse_opt_decimal(result.get("CashBalance"), "CashBalance")?;
    let credit = parse_opt_decimal(result.get("CreditLimit"), "CreditLimit")?;
    let freeze = parse_opt_decimal(result.get("FreezeAmount"), "FreezeAmount")?;
    let coupon_raw = if result.contains_key("CouponAmount") {
        result.get("CouponAmount")
    } else {
        result.get("VoucherAmount")
    };
    let coupon = parse_opt_decimal(coupon_raw, "CouponAmount")?;

    let mut points = Vec::new();
    if let Some(c) = coupon.filter(|v| *v > Decimal::ZERO) {
        points.push(PointsBalance {
            label: "代金券/赠金".to_string(),
            remaining: decimal_to_str(c),
            total: None,
            unit: currency.clone(),
            expires_at: None,
            extra: BTreeMap::new(),
        });
    }
    if let Some(cr) = credit.filter(|v| *v > Decimal::ZERO) {
        points.push(PointsBalance {
            label: "信用额度".to_string(),
            remaining: decimal_to_str(cr),
            total: None,
            unit: currency.clone(),
            expires_at: None,
            extra: BTreeMap::new(),
        });
    }

    Ok(MeteredBalance {
        currency,
        total_available: available.map(decimal_to_str),
        cash_balance: cash.map(decimal_to_str),
        granted_balance: coupon.map(decimal_to_str),
        credit_balance: credit.map(decimal_to_str),
        frozen_balance: freeze.map(decimal_to_str),
        points,
        queried_at: Some(datetime_to_iso(now)),
        is_available: available.map(|v| v > Decimal::ZERO),
        extra: BTreeMap::new(),
    })
}

fn numeric_retry_after(sources: &[Option<&Map<String, Value>>]) -> Option<f64> {
    for src in sources.iter().flatten() {
        for &key in RETRY_AFTER_BODY_KEYS {
            let Some(val) = src.get(key) else {
                continue;
            };
            let parsed = match val {
                Value::Number(n) => n.as_f64(),
                Value::String(s) => s.trim().parse::<f64>().ok(),
                _ => None,
            };
            if let Some(secs) = parsed.filter(|s| s.is_finite() && *s >= 0.0) {
                return Some(secs);
            }
        }
    }
    None
}

fn result_items(result: &Map<String, Value>) -> Vec<Value> {
    if let Some(arr) = result.get("List").and_then(Value::as_array) {
        if !arr.is_empty() {
            return arr.clone();
        }
    }
    if let Some(arr) = result.get("Items").and_then(Value::as_array) {
        return arr.clone();
    }
    Vec::new()
}

fn result_int(result: &Map<String, Value>, keys: &[&str]) -> Option<usize> {
    for &k in keys {
        match result.get(k) {
            Some(Value::Number(n)) => {
                if let Some(u) = n.as_u64() {
                    return usize::try_from(u).ok();
                }
            }
            Some(Value::String(s)) => {
                let t = s.trim();
                if !t.is_empty() && t.bytes().all(|b| b.is_ascii_digit()) {
                    if let Ok(u) = t.parse::<usize>() {
                        return Some(u);
                    }
                }
            }
            _ => {}
        }
    }
    None
}

fn result_bool(result: &Map<String, Value>, keys: &[&str]) -> Option<bool> {
    for &k in keys {
        if let Some(Value::Bool(b)) = result.get(k) {
            return Some(*b);
        }
    }
    None
}

fn result_has_more(
    result: &Map<String, Value>,
    offset: usize,
    item_count: usize,
    limit: usize,
) -> bool {
    if let Some(has_next) = result_bool(result, &["HasNext", "HasMore"]) {
        return has_next;
    }
    if let Some(total_pages) = result_int(result, &["TotalPage", "TotalPages", "PageCount"]) {
        let current_page = offset.checked_div(limit).map_or(1, |p| p + 1);
        return current_page < total_pages;
    }
    if let Some(total_count) = result_int(result, &["TotalCount", "Total"]) {
        return offset + item_count < total_count;
    }
    item_count >= limit
}

fn is_ark_bill_item(item: &Map<String, Value>) -> bool {
    let mut haystack = String::new();
    for key in [
        "Product",
        "ProductZh",
        "BusinessMode",
        "Element",
        "ModelName",
    ] {
        if let Some(s) = item.get(key).and_then(Value::as_str) {
            if !haystack.is_empty() {
                haystack.push(' ');
            }
            haystack.push_str(s);
        }
    }
    let lowered = haystack.to_lowercase();
    ARK_PRODUCT_KEYWORDS.iter().any(|kw| lowered.contains(kw))
}

fn extract_date_prefix(val: Option<&Value>) -> String {
    let Some(s) = val.and_then(Value::as_str) else {
        return String::new();
    };
    s.chars().take(10).collect()
}

fn first_non_empty_str<'a>(obj: &'a Map<String, Value>, keys: &[&str]) -> Option<&'a str> {
    for &key in keys {
        if let Some(s) = obj.get(key).and_then(Value::as_str) {
            if !s.is_empty() {
                return Some(s);
            }
        }
    }
    None
}

#[cfg(test)]
mod retry_tests {
    use super::*;
    use crate::http::{HttpError, MockTransport};

    #[test]
    fn volcengine_metered_retries_keepalive_reset() {
        let mock = MockTransport::from_responses(vec![
            Err(HttpError::ConnectionReset("stale keep-alive".into())),
            Ok(HttpResponse::json(
                200,
                r#"{"Result":{"AvailableBalance":"12.34"}}"#,
            )),
        ]);
        let Ok(cfg) = MeteredAccountConfig::from_json_tolerant(&serde_json::json!({
            "account_id": "volc-1",
            "provider": "volcengine_metered",
            "label": "Volc",
            "region": "cn-beijing"
        })) else {
            panic!("cfg");
        };
        let client = VolcengineMeteredClient::new(&cfg, "AKTEST", "SKTEST", &mock);
        let res = client.fetch_balance(Utc::now());
        assert!(res.is_ok(), "expected retry success, got {res:?}");
        assert_eq!(mock.recorded_requests().len(), 2);
    }
}
