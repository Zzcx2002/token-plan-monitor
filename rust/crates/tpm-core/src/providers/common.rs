#![forbid(unsafe_code)]

//! Shared HTTP error classification, numeric coercion, and symmetric two-plan
//! query orchestration (parity with `core/errors.py` and `providers/http_common.py`).

use std::collections::HashMap;

use serde_json::Value;

use crate::http::HttpResponse;
use crate::providers::models::{
    sanitize_bounded, ErrorCategory, ProviderErrorDetail, ProviderResult, UsageSnapshot,
};

/// Sanitize provider error code and message before displaying in UI
/// (matches `core/errors.py::safe_error`).
pub fn safe_error(code: &str, message: &str) -> String {
    let clean_code = sanitize_bounded(code, 80, false);
    let clean_msg = sanitize_bounded(message, 240, true);
    if !clean_code.is_empty() {
        format!("{clean_code}: {clean_msg}")
    } else if !clean_msg.is_empty() {
        clean_msg
    } else {
        "未知错误".to_string()
    }
}

pub fn is_auth_error(code: &str, auth_parts: &[&str]) -> bool {
    let lowered = code.to_ascii_lowercase();
    auth_parts.iter().any(|part| lowered.contains(part))
}

pub fn classify_http_error(status: u16, code: &str, auth_parts: &[&str]) -> ErrorCategory {
    if matches!(status, 401 | 403) || (!code.is_empty() && is_auth_error(code, auth_parts)) {
        return ErrorCategory::Authentication;
    }
    if status == 429 || status >= 500 {
        return ErrorCategory::TransientProvider;
    }
    ErrorCategory::Provider
}

pub fn decode_json_response(
    resp: &HttpResponse,
    service: &str,
    what: &str,
    auth_hint: &str,
    retry_after: Option<f64>,
) -> ProviderResult<Value> {
    match serde_json::from_slice::<Value>(&resp.body) {
        Ok(val) => Ok(val),
        Err(_) => {
            let status = resp.status;
            match classify_http_error(status, "", &[]) {
                ErrorCategory::Authentication => {
                    Err(ProviderErrorDetail::authentication(auth_hint))
                }
                ErrorCategory::TransientProvider => Err(ProviderErrorDetail::transient(
                    format!("{service}暂时不可用（HTTP {status}）"),
                    retry_after,
                )),
                _ => {
                    if !(200..300).contains(&status) {
                        Err(ProviderErrorDetail::provider(format!(
                            "{what}返回非 JSON 响应（HTTP {status}）"
                        )))
                    } else {
                        Err(ProviderErrorDetail::parse(format!(
                            "{what}成功响应不是有效 JSON"
                        )))
                    }
                }
            }
        }
    }
}

pub fn optional_number(value: Option<&Value>) -> Option<f64> {
    let val = value?;
    let n = match val {
        Value::Number(num) => num.as_f64()?,
        Value::String(s) => s.trim().parse::<f64>().ok()?,
        _ => return None,
    };
    if n.is_finite() {
        Some(n)
    } else {
        None
    }
}

pub fn require_number(value: Option<&Value>, field: &str) -> ProviderResult<f64> {
    optional_number(value)
        .ok_or_else(|| ProviderErrorDetail::parse(format!("{field} 必须是有限数字")))
}

pub fn is_no_plan_provider_error(err: &ProviderErrorDetail) -> bool {
    if err.category != ErrorCategory::Provider {
        return false;
    }
    let text = err.message.to_ascii_lowercase();
    [
        "404",
        "notfound",
        "not found",
        "invalidaction",
        "unsupported",
        "nosubscription",
        "noactive",
    ]
    .iter()
    .any(|tok| text.contains(tok))
}

pub fn is_permission_denied_auth_error(err: &ProviderErrorDetail) -> bool {
    if err.category != ErrorCategory::Authentication {
        return false;
    }
    let text = err.message.to_ascii_lowercase();
    if [
        "signature",
        "invalidaccesskey",
        "credential",
        "expiredtoken",
        "invalidtoken",
    ]
    .iter()
    .any(|tok| text.contains(tok))
    {
        return false;
    }
    [
        "accessdenied",
        "access denied",
        "unauthorizedoperation",
        "forbidden",
        "nopermission",
        "permission",
    ]
    .iter()
    .any(|tok| text.contains(tok))
}

fn is_absent_error(err: &ProviderErrorDetail) -> bool {
    err.category == ErrorCategory::NoActivePlan || is_no_plan_provider_error(err)
}

fn is_cached_absent(
    absent_cache: &mut Option<&mut HashMap<String, f64>>,
    label: &str,
    ttl: f64,
    now_mono: f64,
) -> bool {
    let Some(cache) = absent_cache.as_mut() else {
        return false;
    };
    if ttl <= 0.0 {
        return false;
    }
    if let Some(&cached_at) = cache.get(label) {
        if (now_mono - cached_at) < ttl {
            return true;
        }
        cache.remove(label);
    }
    false
}

/// Symmetric two-plan query orchestration (matches `providers/http_common.py::query_two_plans`).
#[allow(clippy::too_many_arguments)]
pub fn query_two_plans<F1, F2>(
    mut plan1_fn: F1,
    mut plan2_fn: F2,
    plan1_label: &str,
    plan2_label: &str,
    no_plan_message: &str,
    mut absent_cache: Option<&mut HashMap<String, f64>>,
    absent_ttl: f64,
    now_mono: f64,
) -> ProviderResult<Vec<UsageSnapshot>>
where
    F1: FnMut() -> ProviderResult<Option<UsageSnapshot>>,
    F2: FnMut() -> ProviderResult<Option<UsageSnapshot>>,
{
    let mut snapshots = Vec::new();
    let mut first_error: Option<ProviderErrorDetail> = None;

    if !is_cached_absent(&mut absent_cache, plan1_label, absent_ttl, now_mono) {
        match plan1_fn() {
            Ok(Some(snap)) => {
                snapshots.push(snap);
                if let Some(c) = absent_cache.as_mut() {
                    c.remove(plan1_label);
                }
            }
            Ok(None) => {
                if let Some(c) = absent_cache.as_mut() {
                    c.insert(plan1_label.to_string(), now_mono);
                }
            }
            Err(err) => match err.category {
                ErrorCategory::NoActivePlan => {
                    if let Some(c) = absent_cache.as_mut() {
                        c.insert(plan1_label.to_string(), now_mono);
                    }
                    first_error = Some(err);
                }
                ErrorCategory::Provider => {
                    if is_no_plan_provider_error(&err) {
                        if let Some(c) = absent_cache.as_mut() {
                            c.insert(plan1_label.to_string(), now_mono);
                        }
                    }
                    first_error = Some(err);
                }
                ErrorCategory::Authentication => {
                    if is_permission_denied_auth_error(&err) {
                        first_error = Some(err);
                    } else {
                        return Err(err);
                    }
                }
                ErrorCategory::Parse
                | ErrorCategory::TransientProvider
                | ErrorCategory::Network => {
                    first_error = Some(err);
                }
                _ => return Err(err),
            },
        }
    }

    if !is_cached_absent(&mut absent_cache, plan2_label, absent_ttl, now_mono) {
        match plan2_fn() {
            Ok(Some(snap)) => {
                snapshots.push(snap);
                if let Some(c) = absent_cache.as_mut() {
                    c.remove(plan2_label);
                }
            }
            Ok(None) => {
                if let Some(c) = absent_cache.as_mut() {
                    c.insert(plan2_label.to_string(), now_mono);
                }
            }
            Err(err) => match err.category {
                ErrorCategory::NoActivePlan => {
                    if let Some(c) = absent_cache.as_mut() {
                        c.insert(plan2_label.to_string(), now_mono);
                    }
                    if snapshots.is_empty() && first_error.is_none() {
                        first_error = Some(err);
                    }
                }
                ErrorCategory::Provider | ErrorCategory::Parse => {
                    if is_no_plan_provider_error(&err) {
                        if let Some(c) = absent_cache.as_mut() {
                            c.insert(plan2_label.to_string(), now_mono);
                        }
                    }
                    if snapshots.is_empty() {
                        if is_absent_error(&err) {
                            if first_error.is_none() {
                                first_error = Some(err);
                            }
                        } else {
                            return Err(err);
                        }
                    }
                }
                ErrorCategory::Authentication => {
                    if snapshots.is_empty() {
                        if let Some(fe) = first_error {
                            if fe.category == ErrorCategory::Authentication {
                                return Err(fe);
                            }
                            if is_permission_denied_auth_error(&err)
                                && matches!(
                                    fe.category,
                                    ErrorCategory::TransientProvider
                                        | ErrorCategory::Network
                                        | ErrorCategory::Provider
                                        | ErrorCategory::Parse
                                )
                            {
                                return Err(fe);
                            }
                        }
                        return Err(err);
                    }
                }
                ErrorCategory::TransientProvider | ErrorCategory::Network => {
                    if snapshots.is_empty() {
                        return Err(err);
                    }
                }
                _ => return Err(err),
            },
        }
    }

    if !snapshots.is_empty() {
        return Ok(snapshots);
    }
    if let Some(fe) = first_error {
        return Err(fe);
    }
    Err(ProviderErrorDetail::no_active_plan(no_plan_message))
}
