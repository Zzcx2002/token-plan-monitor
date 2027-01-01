#![forbid(unsafe_code)]

//! Pay-as-you-go (metered) control-plane HTTP clients for 5 providers:
//! Volcengine Ark, Alibaba Cloud Bailian (ACS3), DeepSeek, Xiaomi MiMo, and
//! OpenAI/Anthropic compatible gateways (including OpenRouter credits).

pub mod bailian;
pub mod deepseek;
pub mod mimo;
pub mod mimo_parser;
pub mod openai_compat;
pub mod volcengine;

use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

use chrono::{DateTime, Utc};
use rust_decimal::Decimal;
use serde_json::Value;

use crate::decimal::{optional_decimal, parse_decimal};
use crate::http::{
    parse_and_validate_http_url, HttpError, HttpMethod, HttpRequest, HttpResponse, HttpTransport,
};
use crate::providers::common::{classify_http_error, decode_json_response, safe_error};
use crate::providers::models::{ErrorCategory, ProviderErrorDetail, ProviderResult};

pub const AUTH_ERROR_PARTS: &[&str] = &[
    "auth",
    "unauthorized",
    "forbidden",
    "accessdenied",
    "denied",
    "invalid",
    "signature",
    "token",
    "apikey",
    "api_key",
];

pub const METERED_CONNECT_TIMEOUT_MS: u32 = 15_000;
pub const METERED_READ_TIMEOUT_MS: u32 = 15_000;

/// Extract `(code, message)` from generic JSON error envelopes.
pub fn extract_generic_error(body: &Value) -> (String, String) {
    let Some(obj) = body.as_object() else {
        return (String::new(), String::new());
    };
    if let Some(err) = obj.get("error").and_then(Value::as_object) {
        let code = value_to_error_str(err.get("code").or_else(|| err.get("type")));
        let msg = value_to_error_str(err.get("message"));
        return (code, msg);
    }
    let code = value_to_error_str(obj.get("Code").or_else(|| obj.get("code")));
    let msg = value_to_error_str(
        obj.get("Message")
            .or_else(|| obj.get("message"))
            .or_else(|| obj.get("msg")),
    );
    (code, msg)
}

pub fn value_to_error_str(val: Option<&Value>) -> String {
    match val {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Number(n)) => n.to_string(),
        Some(Value::Bool(b)) => b.to_string(),
        Some(other) => other.to_string(),
    }
}

pub fn map_http_err(err: HttpError, service_name: &str) -> ProviderErrorDetail {
    match err {
        HttpError::InvalidHeader(_)
        | HttpError::InvalidUrl(_)
        | HttpError::InsecureNonLoopback(_) => {
            ProviderErrorDetail::configuration(format!("{service_name}配置无效（{err}）"))
        }
        HttpError::ResponseTooLarge { .. } => {
            ProviderErrorDetail::parse(format!("{service_name}响应体超出安全上限（{err}）"))
        }
        _ => ProviderErrorDetail::network(format!(
            "无法连接{service_name}，请检查网络或代理（{err}）"
        )),
    }
}

pub fn classify_metered_json_response(
    resp: &HttpResponse,
    service_name: &str,
    auth_hint: &str,
    now: DateTime<Utc>,
) -> ProviderResult<Value> {
    let retry_after = resp.retry_after_seconds(now);
    let body = decode_json_response(resp, service_name, service_name, auth_hint, retry_after)?;
    if !(200..300).contains(&resp.status) {
        let (code, msg) = extract_generic_error(&body);
        let detail = safe_error(&code, &msg);
        match classify_http_error(resp.status, &code, AUTH_ERROR_PARTS) {
            ErrorCategory::Authentication => {
                let message = if detail.is_empty() {
                    auth_hint.to_string()
                } else {
                    format!("{auth_hint}（{detail}）")
                };
                return Err(ProviderErrorDetail::authentication(message));
            }
            ErrorCategory::TransientProvider => {
                let reason = if detail.is_empty() {
                    resp.status.to_string()
                } else {
                    detail
                };
                return Err(ProviderErrorDetail::transient(
                    format!("{service_name}暂时不可用（{reason}）"),
                    retry_after,
                ));
            }
            _ => {
                let reason = if detail.is_empty() {
                    format!("HTTP {}", resp.status)
                } else {
                    detail
                };
                return Err(ProviderErrorDetail::provider(format!(
                    "{service_name}错误：{reason}"
                )));
            }
        }
    }
    Ok(body)
}

#[allow(clippy::too_many_arguments)]
pub fn request_json<T: HttpTransport>(
    transport: &T,
    method: HttpMethod,
    url: &str,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
    service_name: &str,
    auth_hint: &str,
    now: DateTime<Utc>,
) -> ProviderResult<Value> {
    let req = match method {
        HttpMethod::Get => HttpRequest::get(url),
        HttpMethod::Post => HttpRequest::post(url, body),
    }
    .with_headers(headers)
    .with_timeouts(METERED_CONNECT_TIMEOUT_MS, METERED_READ_TIMEOUT_MS);
    let resp = transport
        .send(&req)
        .map_err(|e| map_http_err(e, service_name))?;
    classify_metered_json_response(&resp, service_name, auth_hint, now)
}

pub fn require_json_object<'a>(
    value: &'a Value,
    what: &str,
) -> ProviderResult<&'a serde_json::Map<String, Value>> {
    value
        .as_object()
        .ok_or_else(|| ProviderErrorDetail::parse(format!("{what} 响应必须是 JSON 对象")))
}

pub fn parse_opt_decimal(value: Option<&Value>, field: &str) -> ProviderResult<Option<Decimal>> {
    optional_decimal(value, field)
        .map_err(|e| ProviderErrorDetail::parse(format!("{field} 数值无效：{e}")))
}

pub fn parse_req_decimal(value: &Value, field: &str) -> ProviderResult<Decimal> {
    parse_decimal(value, field)
        .map_err(|e| ProviderErrorDetail::parse(format!("{field} 数值无效：{e}")))
}

pub fn truncate_chars(s: &str, max_chars: usize) -> String {
    s.chars().take(max_chars).collect()
}

pub fn is_forbidden_host(host: &str) -> bool {
    crate::metered::proxy::ssrf::is_forbidden_host(host)
}

pub(crate) fn is_forbidden_host_base(host: &str) -> bool {
    let lowered = host.trim().to_ascii_lowercase();
    let trimmed = lowered.trim_end_matches('.');
    if trimmed.is_empty() {
        return true;
    }
    if matches!(trimmed, "localhost" | "ip6-localhost" | "ip6-loopback")
        || trimmed.ends_with(".localhost")
        || trimmed.ends_with(".local")
    {
        return true;
    }
    let candidate = trimmed
        .strip_prefix('[')
        .and_then(|s| s.strip_suffix(']'))
        .unwrap_or(trimmed);

    if let Ok(ip) = candidate.parse::<IpAddr>() {
        return is_non_global_ip(ip);
    }
    if let Some(ip4) = parse_nonstandard_ipv4(candidate) {
        return ip4.to_string() != candidate || is_non_global_ipv4(ip4);
    }
    false
}

fn is_non_global_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => is_non_global_ipv4(v4),
        IpAddr::V6(v6) => {
            if let Some(mapped) = v6.to_ipv4_mapped() {
                return is_non_global_ipv4(mapped);
            }
            is_non_global_ipv6(v6)
        }
    }
}

fn is_non_global_ipv4(v4: Ipv4Addr) -> bool {
    let o = v4.octets();
    let is_cgnat = o[0] == 100 && (64..=127).contains(&o[1]);
    let is_benchmark = o[0] == 198 && (o[1] == 18 || o[1] == 19);
    let is_ietf = o[0] == 192 && o[1] == 0 && o[2] == 0;
    let is_doc = (o[0] == 192 && o[1] == 0 && o[2] == 2)
        || (o[0] == 198 && o[1] == 51 && o[2] == 100)
        || (o[0] == 203 && o[1] == 0 && o[2] == 113);
    let is_reserved = o[0] >= 240;
    v4.is_private()
        || v4.is_loopback()
        || v4.is_link_local()
        || v4.is_multicast()
        || v4.is_broadcast()
        || v4.is_unspecified()
        || o[0] == 0
        || is_cgnat
        || is_benchmark
        || is_ietf
        || is_doc
        || is_reserved
}

/// Shared IPv6 non-global / transitional / reserved prefix guard used by both
/// `metered::clients` and `metered::proxy::ssrf`.
pub(crate) fn is_reserved_or_transitional_ipv6(v6: Ipv6Addr) -> bool {
    let segs = v6.segments();
    let is_unique_local = (segs[0] & 0xfe00) == 0xfc00;
    let is_link_local = (segs[0] & 0xffc0) == 0xfe80;
    let is_site_local = (segs[0] & 0xffc0) == 0xfec0;
    let is_doc = segs[0] == 0x2001 && segs[1] == 0x0db8;
    let is_6to4 = segs[0] == 0x2002;
    let is_nat64_well_known = segs[0] == 0x0064
        && segs[1] == 0xff9b
        && segs[2] == 0
        && segs[3] == 0
        && segs[4] == 0
        && segs[5] == 0;
    let is_nat64_local = segs[0] == 0x0064 && segs[1] == 0xff9b && segs[2] == 0x0001;
    let is_ipv4_compat = segs[0] == 0
        && segs[1] == 0
        && segs[2] == 0
        && segs[3] == 0
        && segs[4] == 0
        && segs[5] == 0;
    let is_ipv4_translated = segs[0] == 0
        && segs[1] == 0
        && segs[2] == 0
        && segs[3] == 0
        && segs[4] == 0xffff
        && segs[5] == 0;
    let is_teredo = segs[0] == 0x2001 && segs[1] == 0x0000;
    let is_discard = segs[0] == 0x0100 && segs[1] == 0 && segs[2] == 0 && segs[3] == 0;
    let is_benchmark = segs[0] == 0x2001 && segs[1] == 0x0002 && segs[2] == 0;
    v6.is_loopback()
        || v6.is_unspecified()
        || v6.is_multicast()
        || is_unique_local
        || is_link_local
        || is_site_local
        || is_doc
        || is_6to4
        || is_nat64_well_known
        || is_nat64_local
        || is_ipv4_compat
        || is_ipv4_translated
        || is_teredo
        || is_discard
        || is_benchmark
}

fn is_non_global_ipv6(v6: Ipv6Addr) -> bool {
    is_reserved_or_transitional_ipv6(v6)
}

/// Detect shorthand/octal/hex/decimal-integer IPv4 forms accepted by `inet_aton`.
fn parse_nonstandard_ipv4(raw: &str) -> Option<Ipv4Addr> {
    let parts: Vec<&str> = raw.split('.').collect();
    if parts.is_empty() || parts.len() > 4 || parts.iter().any(|p| p.is_empty()) {
        return None;
    }
    let mut vals = Vec::with_capacity(parts.len());
    for part in &parts {
        let v = if let Some(hex) = part.strip_prefix("0x").or_else(|| part.strip_prefix("0X")) {
            u32::from_str_radix(hex, 16).ok()?
        } else if part.len() > 1 && part.starts_with('0') {
            u32::from_str_radix(&part[1..], 8).ok()?
        } else {
            part.parse::<u32>().ok()?
        };
        vals.push(v);
    }
    let ip_u32 = match vals.as_slice() {
        [a] => *a,
        [a, b] if *a <= 0xff && *b <= 0x00ff_ffff => (*a << 24) | *b,
        [a, b, c] if *a <= 0xff && *b <= 0xff && *c <= 0xffff => (*a << 24) | (*b << 16) | *c,
        [a, b, c, d] if *a <= 0xff && *b <= 0xff && *c <= 0xff && *d <= 0xff => {
            (*a << 24) | (*b << 16) | (*c << 8) | *d
        }
        _ => return None,
    };
    Some(Ipv4Addr::from(ip_u32))
}

/// Validate an upstream inference Base URL with strict anti-SSRF guards
/// (parity with `metered/providers.py::validate_upstream_url`).
pub fn validate_upstream_url(url: &str) -> ProviderResult<String> {
    let text = url.trim().trim_end_matches('/');
    if text.is_empty() {
        return Err(ProviderErrorDetail::configuration("上游 Base URL 不能为空"));
    }
    if text.contains('?') || text.contains('#') {
        return Err(ProviderErrorDetail::configuration(
            "上游 Base URL 不允许包含查询参数或锚点",
        ));
    }
    let parsed = parse_and_validate_http_url(text, false).map_err(|_| {
        if !text.to_ascii_lowercase().starts_with("https://") {
            ProviderErrorDetail::configuration("上游 Base URL 必须使用 https:// 协议")
        } else {
            ProviderErrorDetail::configuration("上游 Base URL 格式无效或包含用户名密码")
        }
    })?;
    if !parsed.is_https {
        return Err(ProviderErrorDetail::configuration(
            "上游 Base URL 必须使用 https:// 协议",
        ));
    }
    if is_forbidden_host(&parsed.host) {
        return Err(ProviderErrorDetail::configuration(
            "上游 Base URL 不允许指向本机或内网地址",
        ));
    }
    Ok(text.to_string())
}
