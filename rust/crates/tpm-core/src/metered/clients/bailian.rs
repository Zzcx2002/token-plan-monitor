#![forbid(unsafe_code)]

//! Alibaba Cloud Bailian pay-as-you-go balance (`QueryAccountBalance`) and BSS
//! instance bill (`DescribeInstanceBill`) client using `ACS3-HMAC-SHA256`.

use std::collections::{BTreeMap, HashSet};

use chrono::{DateTime, Datelike, NaiveDate, Utc};
use rust_decimal::Decimal;
use serde_json::{Map, Value};

use crate::decimal::{decimal_to_str, parse_decimal_str};
use crate::http::{HttpMethod, HttpTransport};
use crate::metered::clients::{request_json, require_json_object, truncate_chars};
use crate::providers::common::{classify_http_error, safe_error};
use crate::providers::models::{
    datetime_to_iso, ErrorCategory, ProviderErrorDetail, ProviderResult,
};
use crate::providers::signing::{
    aliyun_canonical_query, sign_aliyun_acs3_request, ALIYUN_BSS_API_VERSION, ALIYUN_BSS_HOST,
    ALIYUN_OFFICIAL_HOSTS,
};
use crate::schema::metered::{normalize_currency, MeteredAccountConfig};
use crate::schema::metered_ledger::{
    MeteredBalance, OfficialDailyBill, PointsBalance, TokenUsageBreakdown,
};

pub const MAX_BILL_PAGES: usize = 50;

const SERVICE_NAME: &str = "阿里云 BSS";
const BAILIAN_PRODUCT_KEYWORDS: &[&str] =
    &["bailian", "dashscope", "百炼", "modelstudio", "sfm_bailian"];
const BSS_AUTH_PARTS: &[&str] = &[
    "auth",
    "denied",
    "signature",
    "forbidden",
    "invalidaccesskey",
    "accesskey",
];

pub struct BailianMeteredClient<'a, T: HttpTransport> {
    config: &'a MeteredAccountConfig,
    access_key_id: String,
    secret_access_key: String,
    transport: &'a T,
    last_bills_truncated: bool,
}

impl<'a, T: HttpTransport> BailianMeteredClient<'a, T> {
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

    fn call_bss(
        &self,
        action: &str,
        params: Option<&BTreeMap<String, String>>,
        now: DateTime<Utc>,
    ) -> ProviderResult<Value> {
        let query = aliyun_canonical_query(params);
        let nonce = uuid::Uuid::new_v4().simple().to_string();
        let signed = sign_aliyun_acs3_request(
            &self.access_key_id,
            &self.secret_access_key,
            ALIYUN_BSS_HOST,
            "/",
            action,
            ALIYUN_BSS_API_VERSION,
            b"",
            &query,
            "POST",
            None,
            now,
            &nonce,
        )?;
        if !ALIYUN_OFFICIAL_HOSTS.contains(&ALIYUN_BSS_HOST) {
            return Err(ProviderErrorDetail::provider("拒绝访问非官方阿里云地址"));
        }
        let body = request_json(
            self.transport,
            HttpMethod::Post,
            &signed.url,
            signed.headers.into_iter().collect(),
            signed.body,
            SERVICE_NAME,
            "阿里云 AK/SK 鉴权失败（请确认已授予 AliyunBSSReadOnlyAccess 只读策略）",
            now,
        )?;
        let obj = require_json_object(&body, &format!("阿里云 {action}"))?;
        if obj.get("Success").and_then(Value::as_bool) == Some(false) {
            let code = obj
                .get("Code")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string();
            let msg = obj
                .get("Message")
                .and_then(Value::as_str)
                .unwrap_or("未知错误")
                .to_string();
            let detail = safe_error(&code, &msg);
            let code_lower = code.to_ascii_lowercase();
            let is_throttled = [
                "throttl",
                "flowcontrol",
                "toomanyrequests",
                "qpslimit",
                "ratelimit",
            ]
            .iter()
            .any(|p| code_lower.contains(p));
            let is_transient = is_throttled
                || [
                    "internalerror",
                    "serviceunavailable",
                    "systembusy",
                    "timeout",
                ]
                .iter()
                .any(|p| code_lower.contains(p));
            if is_throttled {
                return Err(ProviderErrorDetail::transient(
                    format!("阿里云 BSS 限流，请稍后重试：{detail}"),
                    None,
                ));
            }
            if is_transient {
                return Err(ProviderErrorDetail::transient(
                    format!("阿里云 BSS 暂时不可用：{detail}"),
                    None,
                ));
            }
            match classify_http_error(400, &code, BSS_AUTH_PARTS) {
                ErrorCategory::Authentication => {
                    return Err(ProviderErrorDetail::authentication(format!(
                        "阿里云 AK/SK 鉴权失败：{detail}"
                    )));
                }
                ErrorCategory::TransientProvider => {
                    return Err(ProviderErrorDetail::transient(
                        format!("阿里云 BSS 暂时不可用：{detail}"),
                        None,
                    ));
                }
                _ => {
                    return Err(ProviderErrorDetail::provider(format!(
                        "阿里云 BSS 错误：{detail}"
                    )));
                }
            }
        }
        Ok(body)
    }

    pub fn fetch_balance(&self, now: DateTime<Utc>) -> ProviderResult<MeteredBalance> {
        let body = self.call_bss("QueryAccountBalance", None, now)?;
        parse_bailian_balance(&body, now)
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
        let mut cycles = Vec::new();
        let mut cur_y = start_date.year();
        let mut cur_m = start_date.month();
        while (cur_y, cur_m) <= (end_date.year(), end_date.month()) {
            cycles.push(format!("{cur_y:04}-{cur_m:02}"));
            cur_m += 1;
            if cur_m > 12 {
                cur_m = 1;
                cur_y += 1;
            }
        }

        let start_str = start_date.format("%Y-%m-%d").to_string();
        let end_str = end_date.format("%Y-%m-%d").to_string();
        let mut grouped: BTreeMap<(String, String, String), [Decimal; 4]> = BTreeMap::new();

        for cycle in cycles {
            let mut next_token = String::new();
            let mut seen_tokens: HashSet<String> = HashSet::new();
            for page_idx in 0..MAX_BILL_PAGES {
                let mut params = BTreeMap::new();
                params.insert("BillingCycle".to_string(), cycle.clone());
                params.insert("Granularity".to_string(), "DAILY".to_string());
                params.insert("MaxResults".to_string(), "300".to_string());
                if start_date == end_date {
                    params.insert("BillingDate".to_string(), start_str.clone());
                }
                if !next_token.is_empty() {
                    params.insert("NextToken".to_string(), next_token.clone());
                }
                let body = self.call_bss("DescribeInstanceBill", Some(&params), now)?;
                let data = body
                    .get("Data")
                    .and_then(Value::as_object)
                    .cloned()
                    .unwrap_or_default();
                let Some(items) = data.get("Items").and_then(Value::as_array) else {
                    break;
                };
                for item in items {
                    let Some(obj) = item.as_object() else {
                        continue;
                    };
                    if !is_bailian_bill_item(obj) {
                        continue;
                    }
                    let b_date: String = obj
                        .get("BillingDate")
                        .and_then(Value::as_str)
                        .unwrap_or_default()
                        .chars()
                        .take(10)
                        .collect();
                    if b_date.len() != 10
                        || b_date.as_str() < start_str.as_str()
                        || b_date.as_str() > end_str.as_str()
                    {
                        continue;
                    }
                    let model = normalize_bailian_model(obj);
                    let curr =
                        normalize_currency(obj.get("Currency").and_then(Value::as_str), "CNY");
                    let Ok(cost_val) = parse_bss_amount(obj.get("PretaxAmount")) else {
                        continue;
                    };
                    let Ok(orig_val) = parse_bss_amount(obj.get("PretaxGrossAmount")) else {
                        continue;
                    };
                    let Ok(disc_val) = parse_bss_amount(obj.get("InvoiceDiscount")) else {
                        continue;
                    };
                    let Ok(grant_val) = parse_bss_amount(obj.get("DeductedByCoupons")) else {
                        continue;
                    };
                    let entry = grouped.entry((b_date, model, curr)).or_insert([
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
                next_token = data
                    .get("NextToken")
                    .and_then(Value::as_str)
                    .map(|s| s.trim().to_string())
                    .unwrap_or_default();
                if next_token.is_empty() {
                    break;
                }
                if !seen_tokens.insert(next_token.clone()) {
                    self.last_bills_truncated = true;
                    break;
                }
                if page_idx == MAX_BILL_PAGES - 1 {
                    self.last_bills_truncated = true;
                }
            }
        }

        let bills = grouped
            .into_iter()
            .map(
                |((b_date, model, curr), [cost, orig, disc, grant])| OfficialDailyBill {
                    date: b_date,
                    account_id: self.config.account_id.clone(),
                    model: truncate_chars(model.trim(), 120),
                    usage: TokenUsageBreakdown::default(),
                    actual_cost: decimal_to_str(cost),
                    currency: curr,
                    original_cost: Some(decimal_to_str(orig)),
                    discount_cost: Some(decimal_to_str(disc)),
                    grant_offset: Some(decimal_to_str(grant)),
                    source: "aliyun_bss".to_string(),
                    extra: BTreeMap::new(),
                },
            )
            .collect();
        Ok(bills)
    }
}

/// Parse BSS numeric field (strips thousands commas like `"1,234.56"`).
pub fn parse_bss_amount(value: Option<&Value>) -> ProviderResult<Option<Decimal>> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => {
            let cleaned = s.replace(',', "");
            if cleaned.trim().is_empty() {
                Ok(None)
            } else {
                parse_decimal_str(&cleaned, "bss_amount")
                    .map(Some)
                    .map_err(|e| ProviderErrorDetail::parse(format!("BSS 金额无效：{e}")))
            }
        }
        Some(other) => crate::metered::clients::parse_opt_decimal(Some(other), "bss_amount"),
    }
}

/// Parse `QueryAccountBalance` JSON body into [`MeteredBalance`].
pub fn parse_bailian_balance(body: &Value, now: DateTime<Utc>) -> ProviderResult<MeteredBalance> {
    let root = require_json_object(body, "阿里云 QueryAccountBalance")?;
    let data = root.get("Data").and_then(Value::as_object).unwrap_or(root);
    let currency = normalize_currency(data.get("Currency").and_then(Value::as_str), "CNY");
    let available = parse_bss_amount(data.get("AvailableAmount"))?;
    let cash = parse_bss_amount(data.get("AvailableCashAmount"))?;
    let credit = parse_bss_amount(data.get("CreditAmount"))?;
    let mybank = parse_bss_amount(data.get("MybankCreditAmount"))?;
    let quota_credit = credit.unwrap_or(Decimal::ZERO) + mybank.unwrap_or(Decimal::ZERO);

    let mut points = Vec::new();
    if quota_credit > Decimal::ZERO {
        points.push(PointsBalance {
            label: "信用额度".to_string(),
            remaining: decimal_to_str(quota_credit),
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
        granted_balance: None,
        credit_balance: if quota_credit > Decimal::ZERO {
            Some(decimal_to_str(quota_credit))
        } else {
            None
        },
        frozen_balance: None,
        points,
        queried_at: Some(datetime_to_iso(now)),
        is_available: available.map(|v| v > Decimal::ZERO),
        extra: BTreeMap::new(),
    })
}

pub fn is_bailian_bill_item(item: &Map<String, Value>) -> bool {
    let mut haystack = String::new();
    for key in ["ProductCode", "ProductName", "ProductDetail", "PipCode"] {
        if let Some(s) = item.get(key).and_then(Value::as_str) {
            if !haystack.is_empty() {
                haystack.push(' ');
            }
            haystack.push_str(s);
        }
    }
    let lowered = haystack.to_lowercase();
    BAILIAN_PRODUCT_KEYWORDS
        .iter()
        .any(|kw| lowered.contains(kw))
}

/// Normalize Bailian BSS `InstanceConfig` / `ProductDetail` / `ProductName` into a model key.
pub fn normalize_bailian_model(item: &Map<String, Value>) -> String {
    let raw = ["InstanceConfig", "ProductDetail", "ProductName"]
        .iter()
        .find_map(|k| {
            item.get(*k)
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
        })
        .unwrap_or("");
    if raw.is_empty() {
        return "百炼按量".to_string();
    }
    let candidate = if let Some(val) = extract_kv_model(raw) {
        val
    } else {
        let head = raw.split(';').next().unwrap_or(raw).trim();
        let no_paren = strip_trailing_parens(head).trim();
        let lowered = no_paren.to_lowercase();
        let mut stripped = no_paren;
        for prefix in ["百炼-", "dashscope-", "dashscope:", "bailian-", "bailian:"] {
            if lowered.starts_with(prefix) && no_paren.is_char_boundary(prefix.len()) {
                stripped = no_paren[prefix.len()..].trim();
                break;
            }
        }
        stripped.to_string()
    };
    let chosen = if candidate.is_empty() {
        raw.to_string()
    } else {
        candidate
    };
    truncate_chars(&chosen.to_lowercase(), 120)
}

fn extract_kv_model(raw: &str) -> Option<String> {
    // Match (?:^|[;\s,])(?:model|modelname|模型)\s*[:=]\s*([^;,\s]+) case-insensitively.
    for segment in raw.split(|c: char| c == ';' || c == ',' || c.is_whitespace()) {
        if segment.is_empty() {
            continue;
        }
        if let Some((k, v)) = segment.split_once(':').or_else(|| segment.split_once('=')) {
            let kl = k.trim().to_ascii_lowercase();
            if matches!(kl.as_str(), "model" | "modelname" | "模型") {
                let vt = v.trim();
                if !vt.is_empty() {
                    return Some(vt.to_string());
                }
            }
        }
    }
    // Also handle spaces around ':' or '=' like "model = qwen-max"
    let chars: Vec<char> = raw.chars().collect();
    let lower_chars: Vec<char> = chars.iter().map(|c| c.to_ascii_lowercase()).collect();
    let keys: [&[char]; 3] = [
        &['m', 'o', 'd', 'e', 'l', 'n', 'a', 'm', 'e'],
        &['m', 'o', 'd', 'e', 'l'],
        &['模', '型'],
    ];
    for idx in 0..lower_chars.len() {
        let prev_ok = idx == 0
            || matches!(lower_chars[idx - 1], ';' | ',')
            || lower_chars[idx - 1].is_whitespace();
        if !prev_ok {
            continue;
        }
        for key in keys {
            if idx + key.len() <= lower_chars.len() && &lower_chars[idx..idx + key.len()] == key {
                let mut j = idx + key.len();
                while j < chars.len() && chars[j].is_whitespace() {
                    j += 1;
                }
                if j < chars.len() && matches!(chars[j], ':' | '=') {
                    j += 1;
                    while j < chars.len() && chars[j].is_whitespace() {
                        j += 1;
                    }
                    let start = j;
                    while j < chars.len()
                        && !matches!(chars[j], ';' | ',')
                        && !chars[j].is_whitespace()
                    {
                        j += 1;
                    }
                    if j > start {
                        return Some(chars[start..j].iter().collect());
                    }
                }
            }
        }
    }
    None
}

fn strip_trailing_parens(text: &str) -> &str {
    let trimmed = text.trim_end();
    if let Some(without_close) = trimmed
        .strip_suffix(')')
        .or_else(|| trimmed.strip_suffix('）'))
    {
        if let Some(open_idx) = without_close.rfind(['(', '（']) {
            return without_close[..open_idx].trim_end();
        }
    }
    trimmed
}

#[cfg(test)]
mod bss_error_tests {
    use super::*;
    use crate::http::{HttpResponse, MockTransport};

    #[test]
    fn call_bss_classifies_success_false_codes() {
        let Ok(cfg) = MeteredAccountConfig::from_json_tolerant(&serde_json::json!({
            "account_id": "bl-1",
            "provider": "bailian_metered",
            "label": "Bailian",
            "region": "cn-beijing"
        })) else {
            panic!("cfg");
        };
        for (code, expected_cat) in [
            ("Throttling.User", ErrorCategory::TransientProvider),
            ("InternalError", ErrorCategory::TransientProvider),
            ("InvalidAccessKeyId.NotFound", ErrorCategory::Authentication),
            ("UnknownBizCode", ErrorCategory::Provider),
        ] {
            let body = format!(r#"{{"Success":false,"Code":"{code}","Message":"m"}}"#);
            let mock = MockTransport::from_responses(vec![Ok(HttpResponse::json(200, &body))]);
            let client = BailianMeteredClient::new(&cfg, "LTAI123", "SK123", &mock);
            let err = client.fetch_balance(Utc::now()).err();
            assert_eq!(err.map(|e| e.category), Some(expected_cat), "code={code}");
        }
    }
}
