#![forbid(unsafe_code)]

//! Volcengine Ark (火山方舟) Agent Plan & Coding Plan quota parser and client
//! (parity with `src/token_plan_monitor/providers/volcengine.py`).

use std::collections::{HashMap, HashSet};
use std::time::Instant;

use chrono::{DateTime, Utc};
use serde_json::{Map, Value};

use crate::http::{send_with_keepalive_retry, HttpError, HttpRequest, HttpResponse, HttpTransport};
use crate::providers::common::{
    classify_http_error, decode_json_response, query_two_plans, require_number, safe_error,
};
use crate::providers::models::{
    parse_reset_time, Credentials, ErrorCategory, ProviderErrorDetail, ProviderResult, QuotaWindow,
    UsageSnapshot, DEFAULT_ABSENT_PLAN_TTL_SECS,
};
use crate::providers::signing::{
    sign_volcengine_request, VOLCENGINE_API_VERSION, VOLCENGINE_OPENAPI_HOST, VOLCENGINE_SERVICE,
};

const AGENT_WINDOWS: &[(&str, &str)] = &[
    ("AFPFiveHour", "five_hour"),
    ("AFPWeekly", "weekly"),
    ("AFPMonthly", "monthly"),
];

pub const VOLCENGINE_AUTH_ERROR_PARTS: &[&str] = &[
    "auth",
    "signature",
    "accessdenied",
    "denied",
    "unauthorized",
    "forbidden",
    "credential",
    "token",
];

fn map_coding_window_alias(raw: &str) -> Option<&'static str> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "session" | "5h" | "fivehour" | "five_hour" | "rolling_5h" => Some("five_hour"),
        "weekly" | "week" | "7d" => Some("weekly"),
        "monthly" | "month" => Some("monthly"),
        _ => None,
    }
}

fn capitalize_ascii_lower(s: &str) -> String {
    if !s.is_empty() && s.is_ascii() && s.bytes().all(|b| !b.is_ascii_uppercase()) {
        let mut chars = s.chars();
        if let Some(first) = chars.next() {
            let mut out = String::with_capacity(s.len());
            out.push(first.to_ascii_uppercase());
            out.push_str(chars.as_str());
            return out;
        }
    }
    s.to_string()
}

pub fn parse_agent_windows(result: &Value) -> ProviderResult<Vec<QuotaWindow>> {
    let Some(obj) = result.as_object() else {
        return Err(ProviderErrorDetail::parse("GetAFPUsage.Result 格式无效"));
    };
    let mut windows = Vec::new();
    let mut incomplete = false;
    for &(key, kind) in AGENT_WINDOWS {
        let Some(value) = obj.get(key) else {
            continue;
        };
        let Some(item) = value.as_object() else {
            incomplete = true;
            continue;
        };
        let parsed = (|| -> ProviderResult<Option<QuotaWindow>> {
            let quota = require_number(item.get("Quota"), &format!("{key}.Quota"))?;
            if quota <= 0.0 {
                return Ok(None);
            }
            let used = require_number(item.get("Used"), &format!("{key}.Used"))?;
            let reset_at = parse_reset_time(item.get("ResetTime"))?;
            let win = QuotaWindow::new(
                kind,
                used / quota * 100.0,
                reset_at,
                Some(quota),
                Some(used),
                None,
            )?;
            Ok(Some(win))
        })();
        match parsed {
            Ok(Some(win)) => windows.push(win),
            Ok(None) => {}
            Err(_) => incomplete = true,
        }
    }
    if incomplete && windows.is_empty() {
        return Err(ProviderErrorDetail::parse(
            "Agent Plan 已返回用量窗口，但缺少有效的额度或用量",
        ));
    }
    Ok(windows)
}

pub fn parse_coding_windows(result: &Value) -> ProviderResult<Vec<QuotaWindow>> {
    let Some(obj) = result.as_object() else {
        return Err(ProviderErrorDetail::parse(
            "GetCodingPlanUsage.Result 格式无效",
        ));
    };
    let mut items: Option<&Vec<Value>> = None;
    for key in ["QuotaUsage", "Usages", "Details"] {
        if let Some(candidate) = obj.get(key) {
            let Some(arr) = candidate.as_array() else {
                return Err(ProviderErrorDetail::parse(format!("{key} 必须是数组")));
            };
            items = Some(arr);
            break;
        }
    }
    let Some(items) = items else {
        return Ok(Vec::new());
    };

    let mut windows = Vec::new();
    let mut seen = HashSet::new();
    let mut incomplete = false;
    for entry in items {
        let Some(item) = entry.as_object() else {
            incomplete = true;
            continue;
        };
        let label = first_non_null(item, &["Level", "Type", "Period", "Label", "Window"])
            .and_then(Value::as_str);
        let Some(label) = label else {
            incomplete = true;
            continue;
        };
        let Some(kind) = map_coding_window_alias(label) else {
            continue;
        };
        if seen.contains(kind) {
            continue;
        }
        let raw_percent = first_non_null(item, &["Percent", "UsedPercent", "UsagePercent"]);
        let raw_reset = if item.contains_key("ResetTimestamp") {
            item.get("ResetTimestamp")
        } else {
            item.get("ResetTime")
        };
        let parsed = (|| -> ProviderResult<QuotaWindow> {
            let percent = require_number(raw_percent, &format!("{kind}.Percent"))?;
            let reset_at = parse_reset_time(raw_reset)?;
            QuotaWindow::new(kind, percent, reset_at, None, None, None)
        })();
        match parsed {
            Ok(win) => {
                seen.insert(kind);
                windows.push(win);
            }
            Err(_) => incomplete = true,
        }
    }
    if incomplete && windows.is_empty() {
        return Err(ProviderErrorDetail::parse(
            "Coding Plan 已返回用量窗口，但缺少有效的已用百分比",
        ));
    }
    Ok(windows)
}

pub fn parse_agent_snapshot(
    body: &Value,
    queried_at: DateTime<Utc>,
) -> ProviderResult<Option<UsageSnapshot>> {
    let result = extract_result(body);
    let windows = parse_agent_windows(result)?;
    if windows.is_empty() {
        return Ok(None);
    }
    let suffix = result
        .as_object()
        .and_then(|o| o.get("PlanType"))
        .and_then(Value::as_str)
        .map(str::trim)
        .map(capitalize_ascii_lower)
        .unwrap_or_default();
    let plan_name = if suffix.is_empty() {
        "Agent Plan".to_string()
    } else {
        format!("Agent Plan {suffix}")
    };
    UsageSnapshot::new("agent_plan", Some(plan_name), queried_at, windows).map(Some)
}

pub fn parse_coding_snapshot(
    body: &Value,
    queried_at: DateTime<Utc>,
) -> ProviderResult<Option<UsageSnapshot>> {
    let result = extract_result(body);
    let windows = parse_coding_windows(result)?;
    if windows.is_empty() {
        return Ok(None);
    }
    UsageSnapshot::new(
        "coding_plan",
        Some("Coding Plan".to_string()),
        queried_at,
        windows,
    )
    .map(Some)
}

pub fn parse_volcengine_response_error(body: &Value) -> Option<(String, String)> {
    let obj = body.as_object()?;
    let error = obj
        .get("ResponseMetadata")
        .and_then(Value::as_object)
        .and_then(|m| m.get("Error"))
        .or_else(|| obj.get("Error"))?
        .as_object()?;
    let code = error
        .get("Code")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let message = error
        .get("Message")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    if code.is_empty() && message.is_empty() {
        return None;
    }
    Some((code, message))
}

/// Validate and decode a Volcengine OpenAPI HTTP response (exact parity with `VolcengineClient._call`).
pub fn classify_volcengine_http_response(
    resp: &HttpResponse,
    now: DateTime<Utc>,
) -> ProviderResult<Value> {
    let retry_after = resp.retry_after_seconds(now);
    let body = decode_json_response(
        resp,
        "火山方舟",
        "OpenAPI",
        "AK/SK 鉴权失败，请检查凭据和系统时间",
        retry_after,
    )?;
    if !body.is_object() {
        return Err(ProviderErrorDetail::parse(
            "OpenAPI 响应顶层必须是 JSON 对象",
        ));
    }
    if let Some((code, message)) = parse_volcengine_response_error(&body) {
        let detail = safe_error(&code, &message);
        return match classify_http_error(resp.status, &code, VOLCENGINE_AUTH_ERROR_PARTS) {
            ErrorCategory::Authentication => Err(ProviderErrorDetail::authentication(format!(
                "AK/SK 鉴权失败：{detail}；请检查凭据和系统时间"
            ))),
            ErrorCategory::TransientProvider => Err(ProviderErrorDetail::transient(
                format!("火山方舟暂时不可用：{detail}"),
                retry_after,
            )),
            _ => Err(ProviderErrorDetail::provider(format!(
                "OpenAPI 错误：{detail}"
            ))),
        };
    }
    match classify_http_error(resp.status, "", &[]) {
        ErrorCategory::Authentication => Err(ProviderErrorDetail::authentication(
            "AK/SK 鉴权失败，请检查凭据和系统时间",
        )),
        ErrorCategory::TransientProvider => Err(ProviderErrorDetail::transient(
            format!("火山方舟暂时不可用（HTTP {}）", resp.status),
            retry_after,
        )),
        _ => {
            if !(200..300).contains(&resp.status) {
                Err(ProviderErrorDetail::provider(format!(
                    "OpenAPI 请求失败（HTTP {}）",
                    resp.status
                )))
            } else {
                Ok(body)
            }
        }
    }
}

fn extract_result(body: &Value) -> &Value {
    body.as_object()
        .and_then(|o| o.get("Result"))
        .unwrap_or(body)
}

fn first_non_null<'a>(obj: &'a Map<String, Value>, keys: &[&str]) -> Option<&'a Value> {
    for &key in keys {
        if let Some(val) = obj.get(key) {
            if !val.is_null() {
                return Some(val);
            }
        }
    }
    None
}

pub struct VolcengineClient<T: HttpTransport> {
    region: String,
    credentials: Credentials,
    transport: T,
    absent_plans: HashMap<String, f64>,
    started_at: Instant,
}

impl<T: HttpTransport> VolcengineClient<T> {
    pub fn new(region: impl Into<String>, credentials: Credentials, transport: T) -> Self {
        Self {
            region: region.into(),
            credentials,
            transport,
            absent_plans: HashMap::new(),
            started_at: Instant::now(),
        }
    }

    pub fn clear_absent_plan_cache(&mut self) {
        self.absent_plans.clear();
    }

    fn call(&self, action: &str, now: DateTime<Utc>) -> ProviderResult<Value> {
        let mut build_err: Option<ProviderErrorDetail> = None;
        let resp = send_with_keepalive_retry(&self.transport, 2, || {
            let signed = match sign_volcengine_request(
                &self.credentials.access_key_id,
                &self.credentials.secret_access_key,
                action,
                &self.region,
                now,
                VOLCENGINE_SERVICE,
                VOLCENGINE_API_VERSION,
                b"",
                None,
            ) {
                Ok(s) => s,
                Err(e) => {
                    build_err = Some(e);
                    return Err(HttpError::InvalidUrl("signing failed".to_string()));
                }
            };
            if !signed
                .url
                .starts_with(&format!("https://{VOLCENGINE_OPENAPI_HOST}/"))
            {
                build_err = Some(ProviderErrorDetail::provider("拒绝访问非官方 OpenAPI 地址"));
                return Err(HttpError::InvalidUrl("unofficial host".to_string()));
            }
            Ok(HttpRequest::post(signed.url, signed.body).with_headers(signed.headers))
        })
        .map_err(|err| {
            if let Some(preserved) = build_err.take() {
                return preserved;
            }
            match err {
                HttpError::InvalidHeader(_) => {
                    ProviderErrorDetail::configuration("凭据或请求头包含无效字符，请检查配置后重试")
                }
                _ => ProviderErrorDetail::network("无法连接火山方舟 OpenAPI，请检查网络或代理"),
            }
        })?;
        classify_volcengine_http_response(&resp, now)
    }

    fn query_agent(&self, now: DateTime<Utc>) -> ProviderResult<Option<UsageSnapshot>> {
        let body = self.call("GetAFPUsage", now)?;
        parse_agent_snapshot(&body, now)
    }

    fn query_coding(&self, now: DateTime<Utc>) -> ProviderResult<Option<UsageSnapshot>> {
        let body = self.call("GetCodingPlanUsage", now)?;
        parse_coding_snapshot(&body, now)
    }

    pub fn query(&self, now: DateTime<Utc>) -> ProviderResult<UsageSnapshot> {
        if let Some(agent) = self.query_agent(now)? {
            return Ok(agent);
        }
        self.query_coding(now)?.ok_or_else(|| {
            ProviderErrorDetail::no_active_plan("未找到有效的 Agent Plan 或 Coding Plan 套餐")
        })
    }

    pub fn query_all(
        &mut self,
        plan_scope: &str,
        force_refresh: bool,
        now: DateTime<Utc>,
    ) -> ProviderResult<Vec<UsageSnapshot>> {
        if force_refresh {
            self.clear_absent_plan_cache();
        }
        match plan_scope {
            "agent_plan" => self
                .query_agent(now)?
                .map(|s| vec![s])
                .ok_or_else(|| ProviderErrorDetail::no_active_plan("未找到有效的 Agent Plan 套餐")),
            "coding_plan" => self.query_coding(now)?.map(|s| vec![s]).ok_or_else(|| {
                ProviderErrorDetail::no_active_plan("未找到有效的 Coding Plan 套餐")
            }),
            "all" => {
                let now_mono = self.started_at.elapsed().as_secs_f64();
                let mut absent = std::mem::take(&mut self.absent_plans);
                let result = query_two_plans(
                    || self.query_agent(now),
                    || self.query_coding(now),
                    "Agent Plan",
                    "Coding Plan",
                    "未找到有效的 Agent Plan 或 Coding Plan 套餐",
                    Some(&mut absent),
                    DEFAULT_ABSENT_PLAN_TTL_SECS,
                    now_mono,
                );
                self.absent_plans = absent;
                result
            }
            other => Err(ProviderErrorDetail::configuration(format!(
                "火山方舟不支持套餐范围：{other}"
            ))),
        }
    }
}
