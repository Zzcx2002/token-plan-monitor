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

pub(crate) fn classify_http_status(status: u16, detail: &str) -> String {
    let suffix = if detail.is_empty() {
        String::new()
    } else {
        format!("：{detail}")
    };
    if (300..400).contains(&status) {
        return format!("模型列表接口触发重定向（HTTP {status}），已拒绝转发凭据");
    }
    match status {
        401 | 403 => format!("鉴权失败（HTTP {status}），请检查密钥或权限{suffix}"),
        404 => "该地址不支持在线获取模型列表（HTTP 404）".to_string(),
        429 => format!("请求过于频繁（HTTP 429），请稍后重试{suffix}"),
        500..=599 => format!("服务端异常（HTTP {status}），请稍后重试{suffix}"),
        _ => format!("模型列表接口返回 HTTP {status}{suffix}"),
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

pub(crate) fn extract_http_error_snippet(resp: &HttpResponse, volc: bool) -> (String, bool) {
    let Ok(val) = decode_response_json(resp) else {
        return (String::new(), false);
    };
    let Some(obj) = val.as_object() else {
        return (String::new(), false);
    };
    if volc {
        if let Some((code, msg)) = extract_volc_openapi_error(obj) {
            let agree = is_agreement_required_marker(&code) || is_agreement_required_marker(&msg);
            let combined = if !code.is_empty() && !msg.is_empty() {
                format!("{code}: {msg}")
            } else {
                format!("{code}{msg}")
            };
            return (combined, agree);
        }
    }
    let msg = extract_payload_error(obj).unwrap_or_default();
    let agree = is_agreement_required_marker(&msg);
    (msg, agree)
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
