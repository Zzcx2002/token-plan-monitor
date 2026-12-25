#![forbid(unsafe_code)]

//! HTTP status classification, response decoding, and safe query encoding for
//! hookup model catalog queries.

use serde_json::Value;

use crate::hookup::catalog::CATALOG_MAX_BODY_BYTES;
use crate::hookup::catalog_parse::{
    extract_payload_error, extract_volc_openapi_error, is_agreement_required_marker,
    looks_like_html,
};
use crate::http::{HttpError, HttpResponse};
use crate::providers::signing::rfc3986_encode;

pub(crate) fn map_upstream_error_reason(raw: &str) -> Option<&'static str> {
    let lower = raw.trim().to_ascii_lowercase();
    if lower.is_empty() {
        return None;
    }
    const RULES: &[(&[&str], &str)] = &[
        (
            &[
                "invalid_api_key",
                "invalidaccesskey",
                "signature",
                "authentication",
                "unauthorized",
                "invalid_key",
                "api_key",
                "badkey",
                "token",
            ],
            "密钥无效或已过期",
        ),
        (
            &["permission", "accessdenied", "forbidden", "denied"],
            "当前凭据无权访问该接口",
        ),
        (
            &["rate_limit", "ratelimit", "too_many_requests", "throttl"],
            "触发服务端频率限制",
        ),
        (
            &["quota", "insufficient", "arrears", "balance", "overdue"],
            "账户额度不足或套餐未生效",
        ),
        (&["not_found", "notfound"], "目标接口或资源不存在"),
        (&["timeout", "timed_out"], "上游服务响应超时"),
        (
            &["overload", "unavailable", "internal"],
            "上游服务暂时不可用",
        ),
    ];
    for (needles, label) in RULES {
        if needles.iter().any(|n| lower.contains(n)) {
            return Some(label);
        }
    }
    None
}

pub(crate) fn format_volc_api_error(code: &str, msg: &str) -> String {
    let combined = format!("{code} {msg}");
    match map_upstream_error_reason(&combined) {
        Some(r) => format!("火山方舟接口异常（{r}）"),
        None => "火山方舟接口返回错误，请稍后重试".to_string(),
    }
}

pub(crate) fn format_rest_api_error(raw: &str) -> String {
    match map_upstream_error_reason(raw) {
        Some(r) => format!("模型列表接口返回异常（{r}）"),
        None => "模型列表接口返回错误，请稍后重试".to_string(),
    }
}

pub(crate) fn classify_http_status(status: u16, reason: Option<&'static str>) -> String {
    if (300..400).contains(&status) {
        return format!("模型列表接口触发重定向（HTTP {status}），已拒绝转发凭据");
    }
    match status {
        401 | 403 => match reason {
            Some(r) => format!("鉴权失败（HTTP {status}，{r}），请检查密钥或权限"),
            None => format!("鉴权失败（HTTP {status}），请检查密钥或权限"),
        },
        404 => "该地址不支持在线获取模型列表（HTTP 404）".to_string(),
        429 => {
            if reason == Some("账户额度不足或套餐未生效") {
                "请求受限（HTTP 429，账户额度不足或套餐未生效），请检查账号状态".to_string()
            } else {
                "请求过于频繁（HTTP 429），请稍后重试".to_string()
            }
        }
        500..=599 => format!("服务端异常（HTTP {status}），请稍后重试"),
        _ => match reason {
            Some(r) => format!("模型列表接口返回异常（HTTP {status}，{r}）"),
            None => format!("模型列表接口返回异常（HTTP {status}），请稍后重试"),
        },
    }
}

pub(crate) fn map_transport_err(err: &HttpError) -> String {
    match err {
        HttpError::ResponseTooLarge { .. } => "模型列表响应体超过 2 MiB 上限".to_string(),
        HttpError::Timeout(_) => "获取模型列表超时，请检查网络设置".to_string(),
        HttpError::Tls(_) => "TLS 证书校验失败，请检查网络或代理设置".to_string(),
        _ => "无法连接模型列表接口".to_string(),
    }
}

pub(crate) fn decode_response_json(resp: &HttpResponse) -> Result<Value, String> {
    if resp.body.len() > CATALOG_MAX_BODY_BYTES {
        return Err("模型列表响应体超过 2 MiB 上限".to_string());
    }
    if looks_like_html(resp.header("content-type"), &resp.body) {
        return Err("接口返回了网页而非 JSON，请检查地址是否正确".to_string());
    }
    let text = std::str::from_utf8(&resp.body)
        .map_err(|_| "模型列表响应编码无效，无法解析 JSON".to_string())?;
    let trimmed = text.strip_prefix('\u{feff}').unwrap_or(text);
    serde_json::from_str(trimmed).map_err(|_| "模型列表响应不是有效 JSON".to_string())
}

pub(crate) fn extract_http_error_snippet(
    resp: &HttpResponse,
    volc: bool,
) -> (Option<&'static str>, bool) {
    let Ok(val) = decode_response_json(resp) else {
        return (None, false);
    };
    let Some(obj) = val.as_object() else {
        return (None, false);
    };
    if volc {
        if let Some((code, msg)) = extract_volc_openapi_error(obj) {
            let agree = is_agreement_required_marker(&code) || is_agreement_required_marker(&msg);
            let combined = format!("{code} {msg}");
            return (map_upstream_error_reason(&combined), agree);
        }
    }
    let msg = extract_payload_error(obj).unwrap_or_default();
    let agree = is_agreement_required_marker(&msg);
    (map_upstream_error_reason(&msg), agree)
}

pub(crate) fn validate_ascii_secret(secret: &str) -> bool {
    !secret.is_empty() && secret.bytes().all(|b| (33..=126).contains(&b))
}

pub(crate) fn append_query_param(url: &str, key: &str, value: &str) -> String {
    let sep = if url.contains('?') { '&' } else { '?' };
    format!(
        "{url}{sep}{}={}",
        rfc3986_encode(key),
        rfc3986_encode(value)
    )
}
