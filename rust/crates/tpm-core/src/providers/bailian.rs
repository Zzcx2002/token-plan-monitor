#![forbid(unsafe_code)]

//! Alibaba Cloud Bailian (阿里云百炼) Token Plan & Coding Plan pure parsers and
//! HTTP/gateway response classifiers (parity with `providers/bailian.py`).

use std::collections::{BTreeMap, HashSet};

use chrono::{DateTime, Utc};
use serde_json::Value;

use crate::http::HttpResponse;
use crate::providers::common::{
    classify_http_error, decode_json_response, optional_number, safe_error,
};
use crate::providers::models::{
    parse_reset_time, ErrorCategory, ProviderErrorDetail, ProviderResult, QuotaWindow,
    UsageSnapshot,
};

pub const TOKEN_PLAN_USAGE_API: &str = "zeldaHttp.apikeyMgr./tokenplan/personal/api/v2/usage";
pub const TOKEN_PLAN_SUBSCRIPTION_API: &str =
    "zeldaHttp.apikeyMgr./tokenplan/personal/api/v2/subscription";
pub const CODING_PLAN_USAGE_API: &str =
    "zeldaEasy.broadscope-bailian.codingPlan.queryCodingPlanInstanceInfoV2";
pub const CODING_PLAN_COMMODITY_CODE: &str = "sfm_codingplan_public_cn";

pub const BAILIAN_AUTH_ERROR_PARTS: &[&str] = &[
    "notlogined",
    "unauthorized",
    "notauthoris",
    "notauthoriz",
    "forbidden",
    "accessdenied",
    "denied",
    "invalidaccesskey",
    "signaturedoesnotmatch",
    "nopermission",
];

pub const TEAM_NOT_AUTHORISED_HINT: &str =
    "阿里云百炼控制台未授权当前身份：请确认主账号已开通百炼（华北2·北京），\
     并在百炼控制台「账号管理」中为该 RAM 用户分配管理员或订阅套餐权限";

const CODING_PLAN_WINDOWS: &[(&str, &str)] = &[
    ("per5Hour", "five_hour"),
    ("perWeek", "weekly"),
    ("perBillMonth", "monthly"),
];

/// Extract the business payload from the Bailian console gateway envelope.
pub fn unwrap_console_payload(result: &Value) -> Value {
    let Some(root) = result.as_object() else {
        return Value::Object(Default::default());
    };
    let Some(data) = root.get("data").and_then(Value::as_object) else {
        return result.clone();
    };
    if let Some(data_v2) = data.get("DataV2").and_then(Value::as_object) {
        let inner = data_v2.get("data").and_then(Value::as_object);
        let inner_data = inner.and_then(|m| m.get("data")).and_then(Value::as_object);
        if let Some(obj) = inner_data {
            return Value::Object(obj.clone());
        }
        if let Some(obj) = inner {
            return Value::Object(obj.clone());
        }
        return Value::Object(data_v2.clone());
    }
    if let Some(direct) = data.get("data").and_then(Value::as_object) {
        return Value::Object(direct.clone());
    }
    Value::Object(data.clone())
}

/// Extract tier suffix like `" Standard"` from subscription `specCode`.
pub fn token_plan_spec_suffix(payload: &Value) -> String {
    let Some(spec) = payload
        .as_object()
        .and_then(|o| o.get("specCode"))
        .and_then(Value::as_str)
    else {
        return String::new();
    };
    let trimmed = spec.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let mut chars = trimmed.chars();
    let Some(first) = chars.next() else {
        return String::new();
    };
    let mut cap = String::with_capacity(trimmed.len() + 1);
    cap.push(' ');
    for c in first.to_uppercase() {
        cap.push(c);
    }
    for c in chars.as_str().to_lowercase().chars() {
        cap.push(c);
    }
    cap
}

fn parse_window_field_name(field: &str) -> Option<(u64, &'static str, bool)> {
    let rest = field.strip_prefix("per")?;
    let (mid, is_pct) = if let Some(m) = rest.strip_suffix("Percentage") {
        (m, true)
    } else {
        (rest.strip_suffix("ResetTime")?, false)
    };
    let (digits, unit) = if let Some(d) = mid.strip_suffix("Hour") {
        (d, "Hour")
    } else if let Some(d) = mid.strip_suffix("Day") {
        (d, "Day")
    } else if let Some(d) = mid.strip_suffix("Week") {
        (d, "Week")
    } else {
        (mid.strip_suffix("Month")?, "Month")
    };
    if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let count = digits.parse::<u64>().ok()?;
    Some((count, unit, is_pct))
}

fn unit_hours(unit: &str) -> f64 {
    match unit {
        "Hour" => 1.0,
        "Day" => 24.0,
        "Week" => 24.0 * 7.0,
        "Month" => 24.0 * 30.0,
        _ => 1.0,
    }
}

fn map_token_plan_window_kind(key: &str) -> Option<&'static str> {
    match key {
        "per5Hour" => Some("five_hour"),
        "per1Week" => Some("weekly"),
        "per1Month" => Some("monthly"),
        _ => None,
    }
}

struct DiscoveredWindow<'a> {
    hours: f64,
    percentage: Option<f64>,
    reset_time: Option<&'a Value>,
}

pub fn parse_token_plan_windows(payload: &Value) -> ProviderResult<Vec<QuotaWindow>> {
    let Some(obj) = payload.as_object() else {
        return Err(ProviderErrorDetail::parse("Token Plan 用量响应格式无效"));
    };
    let mut discovered: BTreeMap<String, DiscoveredWindow<'_>> = BTreeMap::new();
    for (field, value) in obj {
        let Some((count, unit, is_pct)) = parse_window_field_name(field) else {
            continue;
        };
        let key = format!("per{count}{unit}");
        if is_pct {
            let Some(pct) = optional_number(Some(value)) else {
                continue;
            };
            let entry = discovered.entry(key).or_insert(DiscoveredWindow {
                hours: (count as f64) * unit_hours(unit),
                percentage: None,
                reset_time: None,
            });
            entry.percentage = Some(pct);
        } else if !value.is_null() {
            let entry = discovered.entry(key).or_insert(DiscoveredWindow {
                hours: (count as f64) * unit_hours(unit),
                percentage: None,
                reset_time: None,
            });
            entry.reset_time = Some(value);
        }
    }

    let mut ordered: Vec<(String, DiscoveredWindow<'_>)> = discovered.into_iter().collect();
    crate::small_sort::sort_by(&mut ordered, |a, b| a.1.hours.total_cmp(&b.1.hours));

    let mut windows = Vec::new();
    let mut seen = HashSet::new();
    for (key, win) in ordered {
        let Some(kind) = map_token_plan_window_kind(&key) else {
            continue;
        };
        if seen.contains(kind) {
            continue;
        }
        let Some(pct) = win.percentage else {
            continue;
        };
        seen.insert(kind);
        let reset_at = parse_reset_time(win.reset_time)?;
        windows.push(
            QuotaWindow::new(kind, pct * 100.0, reset_at, None, None, None)
                .map_err(|_| ProviderErrorDetail::parse("Token Plan 用量数值无效"))?,
        );
    }
    Ok(windows)
}

pub fn valid_coding_plan_instance(payload: &Value) -> ProviderResult<Option<&Value>> {
    let Some(obj) = payload.as_object() else {
        return Err(ProviderErrorDetail::parse("Coding Plan 用量响应格式无效"));
    };
    let Some(raw_instances) = obj.get("codingPlanInstanceInfos") else {
        return Ok(None);
    };
    if raw_instances.is_null() {
        return Ok(None);
    }
    let Some(arr) = raw_instances.as_array() else {
        return Err(ProviderErrorDetail::parse(
            "codingPlanInstanceInfos 必须是数组",
        ));
    };
    for inst in arr {
        if inst
            .as_object()
            .and_then(|o| o.get("status"))
            .and_then(Value::as_str)
            == Some("VALID")
        {
            return Ok(Some(inst));
        }
    }
    Ok(None)
}

pub fn parse_coding_plan_windows(instance: &Value) -> ProviderResult<Vec<QuotaWindow>> {
    let Some(obj) = instance.as_object() else {
        return Err(ProviderErrorDetail::parse("Coding Plan 实例格式无效"));
    };
    let Some(raw_quota) = obj.get("codingPlanQuotaInfo") else {
        return Ok(Vec::new());
    };
    if raw_quota.is_null() {
        return Ok(Vec::new());
    }
    let Some(quota_info) = raw_quota.as_object() else {
        return Err(ProviderErrorDetail::parse("codingPlanQuotaInfo 必须是对象"));
    };
    let mut windows = Vec::new();
    for &(prefix, kind) in CODING_PLAN_WINDOWS {
        let used = optional_number(quota_info.get(&format!("{prefix}UsedQuota")));
        let total = optional_number(quota_info.get(&format!("{prefix}TotalQuota")));
        let (Some(u), Some(t)) = (used, total) else {
            continue;
        };
        if t <= 0.0 {
            continue;
        }
        let reset_at = parse_reset_time(quota_info.get(&format!("{prefix}QuotaNextRefreshTime")))?;
        windows.push(
            QuotaWindow::new(kind, u / t * 100.0, reset_at, Some(t), Some(u), None)
                .map_err(|_| ProviderErrorDetail::parse("Coding Plan 用量数值无效"))?,
        );
    }
    Ok(windows)
}

pub fn parse_token_plan_snapshot(
    usage_payload: &Value,
    subscription_payload: Option<&Value>,
    queried_at: DateTime<Utc>,
) -> ProviderResult<Option<UsageSnapshot>> {
    let windows = parse_token_plan_windows(usage_payload)?;
    if windows.is_empty() {
        return Ok(None);
    }
    let suffix = subscription_payload
        .map(token_plan_spec_suffix)
        .unwrap_or_default();
    UsageSnapshot::new(
        "token_plan",
        Some(format!("Token Plan 个人版{suffix}")),
        queried_at,
        windows,
    )
    .map(Some)
}

pub fn parse_coding_plan_snapshot(
    payload: &Value,
    queried_at: DateTime<Utc>,
) -> ProviderResult<Option<UsageSnapshot>> {
    let Some(instance) = valid_coding_plan_instance(payload)? else {
        return Ok(None);
    };
    let windows = parse_coding_plan_windows(instance)?;
    if windows.is_empty() {
        return Ok(None);
    }
    let suffix = instance
        .as_object()
        .and_then(|o| o.get("instanceType"))
        .and_then(Value::as_str)
        .map(str::trim)
        .unwrap_or("");
    let plan_name = if suffix.is_empty() {
        "Coding Plan".to_string()
    } else {
        format!("Coding Plan {suffix}")
    };
    UsageSnapshot::new("coding_plan", Some(plan_name), queried_at, windows).map(Some)
}

/// Outcome of classifying a console gateway HTTP response.
pub enum GatewayResponseOutcome {
    Payload(Value),
    TokenExpired,
}

fn extract_gateway_error(node: &serde_json::Map<String, Value>) -> (String, String) {
    let raw_code = node
        .get("errorCode")
        .filter(|v| !v.is_null() && v.as_str() != Some(""))
        .or_else(|| {
            node.get("code")
                .filter(|v| !v.is_null() && v.as_str() != Some(""))
        })
        .or_else(|| {
            node.get("Code")
                .filter(|v| !v.is_null() && v.as_str() != Some(""))
        });
    let code = match raw_code {
        Some(Value::String(s)) => s.clone(),
        Some(other) => serde_json::to_string(other).unwrap_or_default(),
        None => String::new(),
    };
    let message = node
        .get("errorMsg")
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .or_else(|| {
            node.get("message")
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
        })
        .or_else(|| {
            node.get("Message")
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
        })
        .unwrap_or("")
        .to_string();
    (code, message)
}

pub fn classify_bailian_pop_response(
    resp: &HttpResponse,
    now: DateTime<Utc>,
) -> ProviderResult<Value> {
    let retry_after = resp.retry_after_seconds(now);
    let body = decode_json_response(
        resp,
        "阿里云百炼",
        "阿里云百炼令牌接口",
        "AK/SK 鉴权失败，请检查凭据、权限和系统时间",
        retry_after,
    )?;
    let Some(obj) = body.as_object() else {
        return Err(ProviderErrorDetail::parse(
            "令牌接口响应顶层必须是 JSON 对象",
        ));
    };
    let success_is_false = obj.get("Success").and_then(Value::as_bool) == Some(false);
    if !success_is_false && (200..300).contains(&resp.status) {
        return Ok(body);
    }
    let code = obj.get("Code").and_then(Value::as_str).unwrap_or("");
    let message = obj.get("Message").and_then(Value::as_str).unwrap_or("");
    let detail = safe_error(code, message);
    match classify_http_error(resp.status, code, BAILIAN_AUTH_ERROR_PARTS) {
        ErrorCategory::Authentication => Err(ProviderErrorDetail::authentication(format!(
            "AK/SK 鉴权失败：{detail}；请检查凭据、权限和系统时间"
        ))),
        ErrorCategory::TransientProvider => Err(ProviderErrorDetail::transient(
            format!("阿里云百炼暂时不可用：{detail}"),
            retry_after,
        )),
        _ => Err(ProviderErrorDetail::provider(format!(
            "阿里云百炼接口错误：{detail}"
        ))),
    }
}

pub fn classify_bailian_gateway_response(
    resp: &HttpResponse,
    now: DateTime<Utc>,
) -> ProviderResult<GatewayResponseOutcome> {
    if resp.status == 401 {
        return Ok(GatewayResponseOutcome::TokenExpired);
    }
    let retry_after = resp.retry_after_seconds(now);
    let envelope = decode_json_response(
        resp,
        "阿里云百炼",
        "阿里云百炼控制台网关",
        "AK/SK 鉴权失败，请检查凭据、权限和系统时间",
        retry_after,
    )?;
    let Some(env_obj) = envelope.as_object() else {
        return Err(ProviderErrorDetail::parse(
            "控制台网关响应顶层必须是 JSON 对象",
        ));
    };
    let error_node = env_obj
        .get("data")
        .and_then(Value::as_object)
        .filter(|n| n.get("success").and_then(Value::as_bool) == Some(false))
        .or_else(|| {
            if env_obj.get("success").and_then(Value::as_bool) == Some(false) {
                Some(env_obj)
            } else {
                None
            }
        });
    if let Some(err_node) = error_node {
        let (code, message) = extract_gateway_error(err_node);
        let lowered = code.to_ascii_lowercase();
        if resp.status != 403 && lowered.contains("notlogined") {
            return Ok(GatewayResponseOutcome::TokenExpired);
        }
        let detail = safe_error(&code, &message);
        if lowered.contains("team")
            && (lowered.contains("notauthoris") || lowered.contains("notauthoriz"))
        {
            return Err(ProviderErrorDetail::authentication(format!(
                "{TEAM_NOT_AUTHORISED_HINT}。（{detail}）"
            )));
        }
        return match classify_http_error(resp.status, &code, BAILIAN_AUTH_ERROR_PARTS) {
            ErrorCategory::Authentication => Err(ProviderErrorDetail::authentication(format!(
                "阿里云百炼鉴权失败：{detail}"
            ))),
            ErrorCategory::TransientProvider => Err(ProviderErrorDetail::transient(
                format!("阿里云百炼暂时不可用：{detail}"),
                retry_after,
            )),
            _ => Err(ProviderErrorDetail::provider(format!(
                "控制台网关错误：{detail}"
            ))),
        };
    }
    if !(200..300).contains(&resp.status) {
        return match classify_http_error(resp.status, "", &[]) {
            ErrorCategory::Authentication => Err(ProviderErrorDetail::authentication(
                "AK/SK 鉴权失败，请检查凭据、权限和系统时间",
            )),
            ErrorCategory::TransientProvider => Err(ProviderErrorDetail::transient(
                format!("阿里云百炼控制台网关暂时不可用（HTTP {}）", resp.status),
                retry_after,
            )),
            _ => Err(ProviderErrorDetail::provider(format!(
                "阿里云百炼控制台网关请求失败（HTTP {}）",
                resp.status
            ))),
        };
    }
    Ok(GatewayResponseOutcome::Payload(unwrap_console_payload(
        &envelope,
    )))
}
