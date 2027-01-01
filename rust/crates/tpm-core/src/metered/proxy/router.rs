#![forbid(unsafe_code)]

//! Route parsing, double-percent-decode traversal defense, and upstream URL
//! resolution with `/v1` / `/v3` deduplication (parity with `proxy_parser.py`
//! and `metered/providers.py`).

use http::Uri;

use crate::error::{CoreError, CoreResult};
use crate::metered::clients::validate_upstream_url;
use crate::metered::pricing_catalog::{
    METERED_PROVIDER_BAILIAN, METERED_PROVIDER_DEEPSEEK, METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE, METERED_PROVIDER_XIAOMI_MIMO,
};
use crate::schema::metered::MeteredAccountConfig;

/// HTTP-level error returned by route/body/auth validation helpers.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProxyHttpError {
    pub status_code: u16,
    pub message: String,
}

impl ProxyHttpError {
    pub fn new(status_code: u16, message: impl Into<String>) -> Self {
        Self {
            status_code,
            message: message.into(),
        }
    }
}

/// Validated upstream routing record for one enabled metered account.
#[derive(Debug, Clone, PartialEq)]
pub struct ProxyAccountRoute {
    pub config: MeteredAccountConfig,
    pub upstream_url: String,
    pub anthropic_upstream_url: String,
    pub api_key: Option<String>,
}

/// Parsed `/p/<account_id>/<rest_path>?<query>` request target.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParsedProxyRoute {
    pub account_id: String,
    pub rest_path: String,
    pub query: String,
}

/// Single-pass UTF-8-safe percent decoding (parity with `urllib.parse.unquote`).
pub fn percent_decode(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let (Some(hi), Some(lo)) = (hex_val(bytes[i + 1]), hex_val(bytes[i + 2])) {
                out.push((hi << 4) | lo);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// Double percent-decoding (`unquote(unquote(s))`) to catch double-encoded traversal.
pub fn double_percent_decode(input: &str) -> String {
    percent_decode(&percent_decode(input))
}

fn hex_val(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

/// Reject traversal (`..`, `.`), backslashes, NUL bytes, and ASCII control chars
/// on both raw and double-percent-decoded forms.
pub fn has_unsafe_path(rest: &str) -> bool {
    let decoded = double_percent_decode(rest);
    for candidate in [rest, decoded.as_str()] {
        if candidate.contains('\\') || candidate.contains('\0') {
            return true;
        }
        if candidate.chars().any(|ch| (ch as u32) < 32) {
            return true;
        }
        if candidate
            .split('/')
            .any(|seg| !seg.is_empty() && (seg == ".." || seg == "."))
        {
            return true;
        }
    }
    false
}

/// Split raw request-target into `(path, query)`, stripping any `#fragment`.
pub fn split_raw_target(raw_path: &str) -> (&str, &str) {
    let without_frag = raw_path
        .split_once('#')
        .map(|(head, _)| head)
        .unwrap_or(raw_path);
    match without_frag.split_once('?') {
        Some((p, q)) => (p, q),
        None => (without_frag, ""),
    }
}

/// Parse `/p/<account_id>/<rest_path>?query` -> `Some(ParsedProxyRoute)`.
pub fn parse_proxy_route_path(raw_path: &str) -> Option<ParsedProxyRoute> {
    let (path, query) = split_raw_target(raw_path);
    let tail = path.strip_prefix("/p/")?;
    let (account_id, rest) = match tail.split_once('/') {
        Some((id, r)) => (id, r),
        None => (tail, ""),
    };
    if account_id.is_empty() || has_unsafe_path(account_id) || has_unsafe_path(rest) {
        return None;
    }
    Some(ParsedProxyRoute {
        account_id: account_id.to_string(),
        rest_path: rest.to_string(),
        query: query.to_string(),
    })
}

/// Detect Anthropic Messages protocol solely from route subpath (ignoring inbound headers).
pub fn is_anthropic_route_path(rest_path: &str) -> bool {
    let clean = rest_path.trim_start_matches('/').to_ascii_lowercase();
    clean == "anthropic"
        || clean.starts_with("anthropic/")
        || clean == "v1/messages"
        || clean == "messages"
        || clean == "v1/messages/count_tokens"
        || clean.starts_with("v1/messages/")
        || clean.starts_with("messages/")
}

/// Detect Anthropic Messages protocol from route subpath or headers.
pub fn is_anthropic_protocol(rest_path: &str, headers: &[(String, String)]) -> bool {
    if is_anthropic_route_path(rest_path) {
        return true;
    }
    headers
        .iter()
        .any(|(k, _)| k.eq_ignore_ascii_case("anthropic-version"))
}

/// Extract trailing `/v<digits>` version segment from a URL base if present.
fn trailing_version_segment(base: &str) -> Option<&str> {
    let (_, tail) = base.rsplit_once('/')?;
    let digits = tail.strip_prefix('v')?;
    if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) {
        Some(tail)
    } else {
        None
    }
}

/// Build validated final upstream URL from account base + subpath + query.
/// Enforces HTTPS and exact scheme+authority equality with the configured base.
pub fn resolve_target_url(
    route: &ProxyAccountRoute,
    rest_path: &str,
    query: &str,
    headers: &[(String, String)],
) -> CoreResult<String> {
    resolve_target_url_inner(route, rest_path, query, headers, false)
}

/// Same as [`resolve_target_url`], optionally permitting `http://` when used
/// strictly through the explicit test-only loopback seam.
pub(crate) fn resolve_target_url_inner(
    route: &ProxyAccountRoute,
    rest_path: &str,
    query: &str,
    headers: &[(String, String)],
    allow_test_http: bool,
) -> CoreResult<String> {
    let mut clean_rest = rest_path.trim_start_matches('/');
    if has_unsafe_path(clean_rest) {
        return Err(CoreError::Validation(
            "代理请求路径包含非法片段".to_string(),
        ));
    }

    let anthropic_base = if route.anthropic_upstream_url.is_empty() {
        route.upstream_url.as_str()
    } else {
        route.anthropic_upstream_url.as_str()
    };

    let base = if let Some(stripped) = clean_rest.strip_prefix("anthropic/") {
        clean_rest = stripped;
        anthropic_base
    } else if clean_rest == "anthropic" {
        clean_rest = "";
        anthropic_base
    } else if is_anthropic_protocol(clean_rest, headers) {
        anthropic_base
    } else {
        route.upstream_url.as_str()
    };

    if let Some(ver) = trailing_version_segment(base) {
        for prefix in [ver, "v1"] {
            if clean_rest == prefix {
                clean_rest = "";
                break;
            }
            if let Some(tail) = clean_rest.strip_prefix(prefix) {
                if let Some(after_slash) = tail.strip_prefix('/') {
                    clean_rest = after_slash;
                    break;
                }
            }
        }
    }

    let mut url = if clean_rest.is_empty() {
        base.to_string()
    } else {
        format!("{base}/{clean_rest}")
    };
    if !query.is_empty() {
        url.push('?');
        url.push_str(query);
    }

    let base_uri: Uri = base
        .parse()
        .map_err(|_| CoreError::Validation("代理目标地址与上游域名不一致".to_string()))?;
    let final_uri: Uri = url
        .parse()
        .map_err(|_| CoreError::Validation("代理目标地址与上游域名不一致".to_string()))?;

    let base_scheme = base_uri.scheme_str().unwrap_or("");
    let final_scheme = final_uri.scheme_str().unwrap_or("");
    let scheme_ok = final_scheme == "https" || (allow_test_http && final_scheme == "http");
    let authority_ok =
        final_uri.authority().map(|a| a.as_str()) == base_uri.authority().map(|a| a.as_str());

    if !scheme_ok || final_scheme != base_scheme || !authority_ok {
        return Err(CoreError::Validation(
            "代理目标地址与上游域名不一致".to_string(),
        ));
    }
    if crate::hookup::matrix::is_plan_endpoint_for_proxy_blacklist(&url) {
        return Err(CoreError::Validation(
            "已拦截：套餐专属端点禁止经由本地按量代理转发".to_string(),
        ));
    }
    Ok(url)
}

/// Resolve and SSRF-validate the upstream Base URL for an account
/// (parity with `metered/providers.py::resolve_account_upstream_url`).
pub fn resolve_account_upstream_url(
    provider: &str,
    custom_base_url: &str,
    anthropic: bool,
) -> CoreResult<String> {
    let (default_url, default_anthropic) = match provider {
        METERED_PROVIDER_VOLCENGINE => (
            "https://ark.cn-beijing.volces.com/api/v3",
            "https://ark.cn-beijing.volces.com/api/compatible",
        ),
        METERED_PROVIDER_BAILIAN => (
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "https://dashscope.aliyuncs.com/apps/anthropic",
        ),
        METERED_PROVIDER_DEEPSEEK => (
            "https://api.deepseek.com",
            "https://api.deepseek.com/anthropic",
        ),
        METERED_PROVIDER_XIAOMI_MIMO => (
            "https://api.xiaomimimo.com/v1",
            "https://api.xiaomimimo.com/anthropic",
        ),
        METERED_PROVIDER_OPENAI_COMPAT => ("", ""),
        _ => {
            return Err(CoreError::Validation(format!(
                "未知的按量服务商：{provider}"
            )));
        }
    };

    let candidate = custom_base_url.trim();
    if !candidate.is_empty() {
        if crate::hookup::matrix::is_plan_endpoint_for_proxy_blacklist(candidate) {
            return Err(CoreError::Validation(
                "已拦截：按量代理禁止配置套餐专属端点，请改用官方按量地址".to_string(),
            ));
        }
        let validated =
            validate_upstream_url(candidate).map_err(|e| CoreError::Validation(e.message))?;
        let final_url = if anthropic {
            map_custom_anthropic_url(provider, &validated)?
        } else {
            validated
        };
        if crate::hookup::matrix::is_plan_endpoint_for_proxy_blacklist(&final_url) {
            return Err(CoreError::Validation(
                "已拦截：按量代理禁止配置套餐专属端点，请改用官方按量地址".to_string(),
            ));
        }
        return Ok(final_url);
    }

    let chosen = if anthropic && !default_anthropic.is_empty() {
        default_anthropic
    } else {
        default_url
    };
    if chosen.is_empty() {
        return Err(CoreError::Validation(
            "通用 OpenAI / Anthropic 兼容必须填写上游 Base URL".to_string(),
        ));
    }
    validate_upstream_url(chosen).map_err(|e| CoreError::Validation(e.message))
}

fn map_custom_anthropic_url(provider: &str, validated_url: &str) -> CoreResult<String> {
    let Ok(uri) = validated_url.parse::<Uri>() else {
        return Ok(validated_url.to_string());
    };
    let scheme = uri.scheme_str().unwrap_or("https");
    let authority = uri.authority().map(|a| a.as_str()).unwrap_or("");
    let host = uri.host().unwrap_or("").to_ascii_lowercase();
    let path = uri.path();
    let trimmed = path.trim_end_matches('/');

    if provider == METERED_PROVIDER_BAILIAN {
        if path.contains("/apps/anthropic") {
            return Ok(validated_url.to_string());
        }
        if let Some(new_path) = replace_compatible_mode(path) {
            let rebuilt = format!("{scheme}://{authority}{}", new_path.trim_end_matches('/'));
            return validate_upstream_url(&rebuilt).map_err(|e| CoreError::Validation(e.message));
        }
        if (path.is_empty() || path == "/")
            && (host.contains("dashscope")
                || host.contains("maas.aliyuncs.com")
                || host.contains("token-plan"))
        {
            let rebuilt = format!("{scheme}://{authority}/apps/anthropic");
            return validate_upstream_url(&rebuilt).map_err(|e| CoreError::Validation(e.message));
        }
    } else if provider == METERED_PROVIDER_VOLCENGINE {
        if path.contains("/api/compatible") || trimmed.ends_with("/anthropic") {
            return Ok(validated_url.to_string());
        }
        if let Some(prefix) = trimmed.strip_suffix("/api/v3") {
            let rebuilt = format!("{scheme}://{authority}{prefix}/api/compatible");
            return validate_upstream_url(&rebuilt).map_err(|e| CoreError::Validation(e.message));
        }
        if (path.is_empty() || path == "/")
            && (host.contains("volces.com") || host.contains("volcengine"))
        {
            let rebuilt = format!("{scheme}://{authority}/api/compatible");
            return validate_upstream_url(&rebuilt).map_err(|e| CoreError::Validation(e.message));
        }
    }
    Ok(validated_url.to_string())
}

fn replace_compatible_mode(path: &str) -> Option<String> {
    let idx = path.find("/compatible-mode")?;
    let prefix = path.get(..idx)?;
    let after = path.get(idx + "/compatible-mode".len()..)?;
    let rest = if let Some(after_v) = after.strip_prefix("/v") {
        let digits_len = after_v.bytes().take_while(|b| b.is_ascii_digit()).count();
        if digits_len > 0 {
            after_v.get(digits_len..).unwrap_or("")
        } else {
            after
        }
    } else {
        after
    };
    Some(format!("{prefix}/apps/anthropic{rest}"))
}
