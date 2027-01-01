#![forbid(unsafe_code)]

//! Xiaomi MiMo Token Plan (`tp-` / `ttp-` / `tpp-`) quota parser and client
//! (parity with `src/token_plan_monitor/providers/mimo.py`).

use chrono::{DateTime, Utc};
use serde_json::Value;

use crate::http::{send_with_keepalive_retry, HttpRequest, HttpResponse, HttpTransport};
use crate::providers::common::{
    classify_http_error, decode_json_response, optional_number, safe_error,
};
use crate::providers::models::{
    parse_reset_time, validate_region, Credentials, ErrorCategory, ProviderErrorDetail,
    ProviderResult, QuotaWindow, UsageSnapshot, PROVIDER_XIAOMI_MIMO,
};

pub const MIMO_TOKEN_PLAN_PATH: &str = "/v1/platform/token_plan";

/// Canonical official Xiaomi MiMo Token Plan hostnames shared across providers and runtime checks.
pub const MIMO_TOKEN_PLAN_HOSTS: &[&str] = &[
    "token-plan-cn.xiaomimimo.com",
    "token-plan-sgp.xiaomimimo.com",
    "token-plan-ams.xiaomimimo.com",
];
const LONG_CYCLE_THRESHOLD_SECS: i64 = 45 * 86_400;

pub const MIMO_AUTH_ERROR_PARTS: &[&str] = &[
    "auth",
    "unauthorized",
    "invalid_api_key",
    "invalid_key",
    "permission",
    "forbidden",
    "expired",
    "invalid_token",
    "expired_token",
    "token_invalid",
    "token_expired",
];

pub const MIMO_NO_PLAN_ERROR_PARTS: &[&str] = &[
    "not_found",
    "notfound",
    "no_active_plan",
    "no_subscription",
    "nosubscription",
    "plan_not_found",
    "token_plan_not_found",
];

const MIMO_AUTH_HINT: &str = "小米 MiMo Token Plan API Key 无效或地域不匹配\
     （请确认使用 tp-… / ttp-… 套餐 Key 且地域与购买集群一致）";

pub fn mimo_host_for_region(region: &str) -> ProviderResult<&'static str> {
    let valid = validate_region(PROVIDER_XIAOMI_MIMO, region)?;
    match valid.as_str() {
        "cn" => Ok("token-plan-cn.xiaomimimo.com"),
        "sgp" => Ok("token-plan-sgp.xiaomimimo.com"),
        "ams" => Ok("token-plan-ams.xiaomimimo.com"),
        _ => Err(ProviderErrorDetail::configuration(
            "小米 MiMo只支持 cn / sgp / ams 地域",
        )),
    }
}

fn title_case_ascii(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut start_of_word = true;
    for ch in s.chars() {
        if ch.is_ascii_alphabetic() {
            if start_of_word {
                out.push(ch.to_ascii_uppercase());
                start_of_word = false;
            } else {
                out.push(ch.to_ascii_lowercase());
            }
        } else {
            out.push(ch);
            start_of_word = true;
        }
    }
    out
}

fn format_plan_name(plan_code: Option<&Value>) -> String {
    let Some(raw) = plan_code.and_then(Value::as_str) else {
        return "Token Plan".to_string();
    };
    let code = raw.trim();
    if code.is_empty() {
        return "Token Plan".to_string();
    }
    match code.to_ascii_lowercase().as_str() {
        "lite" => "Token Plan Lite".to_string(),
        "pro" => "Token Plan Pro".to_string(),
        "max" => "Token Plan Max".to_string(),
        "ultra" => "Token Plan Ultra".to_string(),
        _ => {
            if code.is_ascii() && code.bytes().all(|b| !b.is_ascii_uppercase()) {
                format!("Token Plan {}", title_case_ascii(code))
            } else {
                format!("Token Plan {code}")
            }
        }
    }
}

fn is_truthy_plan_code(plan_code: Option<&Value>) -> bool {
    match plan_code {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Number(n)) => n.as_f64().is_some_and(|v| v != 0.0),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// Parse Xiaomi MiMo `/v1/platform/token_plan` JSON body into [`UsageSnapshot`].
pub fn parse_mimo_token_plan_snapshot(
    body: &Value,
    queried_at: DateTime<Utc>,
) -> ProviderResult<UsageSnapshot> {
    let Some(root) = body.as_object() else {
        return Err(ProviderErrorDetail::parse(
            "小米 MiMo Token Plan 响应结构无效",
        ));
    };
    let payload = root.get("data").and_then(Value::as_object).unwrap_or(root);
    let plan_code = payload.get("plan_code");
    let has_plan_code = is_truthy_plan_code(plan_code);

    let Some(quota_val) = payload.get("quota").filter(|v| !v.is_null()) else {
        if !has_plan_code {
            return Err(ProviderErrorDetail::no_active_plan(
                "当前账号暂无有效的 MiMo Token Plan 订阅",
            ));
        }
        return Err(ProviderErrorDetail::parse(
            "小米 MiMo Token Plan 响应缺少 quota 字段",
        ));
    };
    let Some(quota_obj) = quota_val.as_object() else {
        return Err(ProviderErrorDetail::parse(
            "小米 MiMo Token Plan quota 字段格式无效",
        ));
    };

    let total = optional_number(quota_obj.get("total_credits"));
    let mut used = optional_number(quota_obj.get("used_credits"));
    let remaining = optional_number(quota_obj.get("remaining_credits"));

    let Some(total) = total.filter(|&v| v >= 0.0) else {
        return Err(ProviderErrorDetail::parse(
            "小米 MiMo Token Plan 缺少有效的 total_credits",
        ));
    };
    if used.is_none() {
        if let Some(rem) = remaining {
            used = Some((total - rem).max(0.0));
        }
    }
    let Some(used) = used.filter(|&v| v >= 0.0) else {
        return Err(ProviderErrorDetail::parse(
            "小米 MiMo Token Plan 缺少有效的 used_credits",
        ));
    };

    let used_percent = if total == 0.0 {
        if !has_plan_code && used == 0.0 {
            return Err(ProviderErrorDetail::no_active_plan(
                "当前账号暂无有效的 MiMo Token Plan 订阅",
            ));
        }
        if used > 0.0 {
            100.0
        } else {
            0.0
        }
    } else {
        (used / total) * 100.0
    };

    let period = payload.get("period").and_then(Value::as_object);
    let start_at = period
        .and_then(|p| parse_reset_time(p.get("start_at")).ok())
        .flatten();
    let end_at = match period {
        Some(p) => parse_reset_time(p.get("end_at"))?,
        None => None,
    };
    let label = match (start_at, end_at) {
        (Some(s), Some(e)) if (e - s).num_seconds() > LONG_CYCLE_THRESHOLD_SECS => {
            Some("当前周期".to_string())
        }
        _ => None,
    };

    let win = QuotaWindow::new(
        "monthly",
        used_percent,
        end_at,
        Some(total),
        Some(used),
        label,
    )?;
    UsageSnapshot::new(
        "token_plan",
        Some(format_plan_name(plan_code)),
        queried_at,
        vec![win],
    )
}

fn is_ok_top_code(code: Option<&Value>, has_data_obj: bool) -> bool {
    match code {
        None | Some(Value::Null) => true,
        Some(Value::Number(n)) => {
            n.as_i64() == Some(0) || (has_data_obj && n.as_i64() == Some(200))
        }
        Some(Value::String(s)) => {
            matches!(s.as_str(), "" | "0" | "OK" | "ok") || (has_data_obj && s.as_str() == "200")
        }
        _ => false,
    }
}

fn value_to_error_string(val: Option<&Value>) -> String {
    match val {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.trim().to_string(),
        Some(Value::Number(n)) => n.to_string(),
        Some(Value::Bool(b)) => b.to_string(),
        Some(other) => other.to_string(),
    }
}

/// Validate and decode a Xiaomi MiMo HTTP response (parity with `XiaomiMiMoTokenPlanClient._request_token_plan`).
pub fn classify_mimo_http_response(
    resp: &HttpResponse,
    now: DateTime<Utc>,
) -> ProviderResult<Value> {
    if (300..400).contains(&resp.status) {
        return Err(ProviderErrorDetail::provider(
            "小米 MiMo 接口返回非预期重定向，已拒绝转发凭据",
        ));
    }
    let retry_after = resp.retry_after_seconds(now);
    let body = decode_json_response(
        resp,
        "小米 MiMo",
        "Token Plan 套餐余量",
        MIMO_AUTH_HINT,
        retry_after,
    )?;
    let Some(obj) = body.as_object() else {
        return Err(ProviderErrorDetail::parse(
            "小米 MiMo Token Plan 响应结构无效",
        ));
    };

    let raw_err = obj.get("error");
    let err_obj = raw_err.and_then(Value::as_object);
    let has_str_err = raw_err
        .and_then(Value::as_str)
        .is_some_and(|s| !s.trim().is_empty());
    let data_obj = obj.get("data").and_then(Value::as_object);
    let has_quota = obj.get("quota").is_some_and(|v| !v.is_null())
        || data_obj.is_some_and(|d| d.get("quota").is_some_and(|v| !v.is_null()));
    let has_nonzero_top_code = !is_ok_top_code(obj.get("code"), data_obj.is_some()) && !has_quota;

    if resp.status >= 400 || err_obj.is_some() || has_str_err || has_nonzero_top_code {
        let src = err_obj.unwrap_or(obj);
        let raw_code = src
            .get("code")
            .filter(|v| !v.is_null() && v.as_str() != Some(""))
            .or_else(|| src.get("type"));
        let code = value_to_error_string(raw_code);
        let message = if has_str_err {
            value_to_error_string(raw_err)
        } else {
            let raw_msg = src
                .get("message")
                .filter(|v| !v.is_null() && v.as_str() != Some(""))
                .or_else(|| src.get("msg"));
            value_to_error_string(raw_msg)
        };
        let detail = safe_error(&code, &message);
        if matches!(resp.status, 401 | 403) {
            let msg = if detail.is_empty() {
                MIMO_AUTH_HINT.to_string()
            } else {
                format!("{MIMO_AUTH_HINT}（{detail}）")
            };
            return Err(ProviderErrorDetail::authentication(msg));
        }
        let combined = format!("{code} {message}").to_ascii_lowercase();
        if resp.status == 404
            || MIMO_NO_PLAN_ERROR_PARTS
                .iter()
                .any(|part| combined.contains(part))
        {
            return Err(ProviderErrorDetail::no_active_plan(
                "当前账号在所选地域暂无有效的 MiMo Token Plan 订阅",
            ));
        }
        return match classify_http_error(resp.status, &code, MIMO_AUTH_ERROR_PARTS) {
            ErrorCategory::Authentication => {
                let msg = if detail.is_empty() {
                    MIMO_AUTH_HINT.to_string()
                } else {
                    format!("{MIMO_AUTH_HINT}（{detail}）")
                };
                Err(ProviderErrorDetail::authentication(msg))
            }
            ErrorCategory::TransientProvider => Err(ProviderErrorDetail::transient(
                format!("小米 MiMo 接口暂时不可用（{}）：{detail}", resp.status),
                retry_after,
            )),
            _ => Err(ProviderErrorDetail::provider(format!(
                "小米 MiMo 接口返回错误（{}）：{detail}",
                resp.status
            ))),
        };
    }

    Ok(body)
}

pub struct XiaomiMiMoClient<T: HttpTransport> {
    region: String,
    credentials: Option<Credentials>,
    transport: T,
}

impl<T: HttpTransport> XiaomiMiMoClient<T> {
    pub fn new(region: impl Into<String>, credentials: Option<Credentials>, transport: T) -> Self {
        Self {
            region: region.into(),
            credentials,
            transport,
        }
    }

    pub fn query(&self, now: DateTime<Utc>) -> ProviderResult<UsageSnapshot> {
        let host = mimo_host_for_region(&self.region)?;
        let api_key = self
            .credentials
            .as_ref()
            .map(|c| c.secret_access_key.trim())
            .filter(|s| !s.is_empty())
            .ok_or_else(|| {
                ProviderErrorDetail::configuration("小米 MiMo Token Plan API Key 未配置")
            })?;
        let url = format!("https://{host}{MIMO_TOKEN_PLAN_PATH}");
        let resp = send_with_keepalive_retry(&self.transport, 2, || {
            Ok(HttpRequest::get(url.clone())
                .with_header("Authorization", format!("Bearer {api_key}"))
                .with_header("Accept", "application/json"))
        })
        .map_err(|_| {
            ProviderErrorDetail::network("无法连接小米 MiMo Token Plan 接口，请检查网络或代理设置")
        })?;
        let body = classify_mimo_http_response(&resp, now)?;
        parse_mimo_token_plan_snapshot(&body, now)
    }

    pub fn query_all(
        &self,
        plan_scope: &str,
        now: DateTime<Utc>,
    ) -> ProviderResult<Vec<UsageSnapshot>> {
        if !matches!(plan_scope, "all" | "token_plan") {
            return Err(ProviderErrorDetail::configuration(format!(
                "小米 MiMo 不支持套餐范围：{plan_scope}"
            )));
        }
        Ok(vec![self.query(now)?])
    }
}
