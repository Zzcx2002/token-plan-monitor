#![forbid(unsafe_code)]

//! Loopback Host/Origin checks, constant-time bearer/token authorization,
//! hop-by-hop header stripping, and upstream credential injection
//! (parity with `proxy_handler.py` and `proxy_parser.py`).

use std::collections::HashSet;
use std::hint::black_box;

use http::Uri;

use crate::metered::proxy::router::{is_anthropic_route_path, ProxyAccountRoute, ProxyHttpError};

pub const BASE_HOP_BY_HOP_HEADERS: &[&str] = &[
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
    "accept-encoding",
    "x-tpm-proxy-token",
];

pub const RESPONSE_REQUEST_ID_HEADERS: &[&str] = &["x-request-id", "request-id"];
pub const DEFAULT_ANTHROPIC_VERSION: &str = "2023-06-01";

/// Return `true` only when the HTTP `Host` header targets loopback
/// (`127.0.0.1`, `localhost`, or `[::1]`) with optional numeric port.
pub fn is_allowed_loopback_host(host_header: Option<&str>) -> bool {
    let Some(raw) = host_header.map(str::trim).filter(|s| !s.is_empty()) else {
        return false;
    };
    if raw.contains('@')
        || raw.contains('/')
        || raw.contains('?')
        || raw.contains('#')
        || raw.contains('\\')
        || raw.chars().any(char::is_whitespace)
    {
        return false;
    }
    let parsed_url = format!("http://{raw}");
    let Ok(uri) = parsed_url.parse::<Uri>() else {
        return false;
    };
    if uri.path() != "/" && !uri.path().is_empty() {
        return false;
    }
    if uri.query().is_some() {
        return false;
    }
    let Some(authority) = uri.authority() else {
        return false;
    };
    if authority.as_str().contains('@') {
        return false;
    }
    // Reject trailing colon with no port? Python urlsplit accepts `127.0.0.1:`,
    // so validate via authority host after ensuring port (if any) is numeric.
    let Some(host) = uri.host() else {
        return false;
    };
    let normalized = host
        .trim_start_matches('[')
        .trim_end_matches(']')
        .to_ascii_lowercase();
    matches!(normalized.as_str(), "127.0.0.1" | "localhost" | "::1")
}

/// Reject browser cross-origin requests carrying `Origin` or `Sec-Fetch-Site`
/// (parity with Python `_ProxyRequestHandler._resolve_and_authorize`).
pub fn is_forbidden_origin_or_fetch(headers: &[(String, String)]) -> bool {
    headers
        .iter()
        .any(|(k, _)| k.eq_ignore_ascii_case("origin") || k.eq_ignore_ascii_case("sec-fetch-site"))
}

/// Constant-time equality comparison for bearer / API key tokens.
pub fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    let max_len = a.len().max(b.len());
    let mut diff = a.len() ^ b.len();
    for i in 0..max_len {
        let ab = a.get(i).copied().unwrap_or(0);
        let bb = b.get(i).copied().unwrap_or(0);
        diff |= usize::from(ab ^ bb);
    }
    black_box(diff) == 0
}

/// Extract token from `Authorization: Bearer <token>` (case-insensitive scheme).
pub fn extract_bearer_token(auth_header: Option<&str>) -> Option<String> {
    let raw = auth_header?.trim();
    let idx = raw.find(char::is_whitespace)?;
    let scheme = raw.get(..idx)?;
    let rest = raw.get(idx..)?.trim();
    if scheme.eq_ignore_ascii_case("bearer") && !rest.is_empty() {
        Some(rest.to_string())
    } else {
        None
    }
}

fn header_values<'a>(headers: &'a [(String, String)], name: &str) -> Vec<&'a str> {
    headers
        .iter()
        .filter(|(k, _)| k.eq_ignore_ascii_case(name))
        .map(|(_, v)| v.as_str())
        .collect()
}

fn first_header<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case(name))
        .map(|(_, v)| v.as_str())
}

/// Verify Host, Origin/Sec-Fetch-Site, and proxy token authentication.
///
/// Matches Python semantics:
/// - `proxy_inject_key = true`: accepts `X-TPM-Proxy-Token`, `x-api-key`, or `Authorization: Bearer`.
/// - `proxy_inject_key = false && allow_unauthenticated_passthrough = false`: accepts ONLY
///   `X-TPM-Proxy-Token` so `proxy_token` can never be leaked to third-party upstreams.
/// - `proxy_inject_key = false && allow_unauthenticated_passthrough = true`: allows without token.
pub fn authorize_request(
    route: &ProxyAccountRoute,
    expected_token: Option<&str>,
    headers: &[(String, String)],
) -> Result<(), ProxyHttpError> {
    let require_auth =
        route.config.proxy_inject_key || !route.config.allow_unauthenticated_passthrough;
    if require_auth {
        let Some(expected) = expected_token.map(str::trim).filter(|s| !s.is_empty()) else {
            return Err(ProxyHttpError::new(
                503,
                "Local proxy authentication token unavailable",
            ));
        };
        let mut candidates: Vec<Option<String>> =
            vec![first_header(headers, "x-tpm-proxy-token").map(str::to_string)];
        if route.config.proxy_inject_key {
            candidates.push(first_header(headers, "x-api-key").map(str::to_string));
            candidates.push(extract_bearer_token(first_header(headers, "authorization")));
        }
        let matched = candidates.into_iter().flatten().any(|cand| {
            let trimmed = cand.trim();
            !trimmed.is_empty() && constant_time_eq(trimmed.as_bytes(), expected.as_bytes())
        });
        if !matched {
            return Err(ProxyHttpError::new(
                401,
                "Missing or invalid local proxy token",
            ));
        }
    }
    if route.config.proxy_inject_key
        && route
            .api_key
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .is_none()
    {
        return Err(ProxyHttpError::new(
            503,
            "Account API key not configured for proxy key injection",
        ));
    }
    Ok(())
}

/// Check if a header name (lowercase ASCII) is a base hop-by-hop / stripped header.
pub fn is_hop_by_hop_header(lower_name: &str) -> bool {
    BASE_HOP_BY_HOP_HEADERS.contains(&lower_name)
}

fn connection_nominated_headers(headers: &[(String, String)]) -> HashSet<String> {
    let mut set = HashSet::new();
    for val in header_values(headers, "connection") {
        for tok in val.split(',') {
            let clean = tok.trim().to_ascii_lowercase();
            if !clean.is_empty() {
                set.insert(clean);
            }
        }
    }
    set
}

/// Build sanitized upstream headers:
/// - Strips hop-by-hop headers, `Connection`-nominated headers, and `x-tpm-proxy-token`
/// - Merges duplicate headers (`"; "` for `cookie`, `", "` otherwise)
/// - Forces `Accept-Encoding: identity`
/// - When `proxy_inject_key` is enabled, strips incoming `x-api-key` and `authorization`
///   and injects the account's upstream key (never leaking the local proxy token).
pub fn build_upstream_headers(
    route: &ProxyAccountRoute,
    rest_path: &str,
    incoming_headers: &[(String, String)],
) -> Vec<(String, String)> {
    let nominated = connection_nominated_headers(incoming_headers);
    let mut fwd: Vec<(String, String)> = Vec::with_capacity(incoming_headers.len() + 2);
    for (k, v) in incoming_headers {
        let lower = k.to_ascii_lowercase();
        if is_hop_by_hop_header(&lower) || nominated.contains(&lower) {
            continue;
        }
        if let Some((_, existing)) = fwd.iter_mut().find(|(ek, _)| ek.eq_ignore_ascii_case(k)) {
            let sep = if lower == "cookie" { "; " } else { ", " };
            existing.push_str(sep);
            existing.push_str(v);
        } else {
            fwd.push((k.clone(), v.clone()));
        }
    }
    fwd.push(("Accept-Encoding".to_string(), "identity".to_string()));

    if route.config.proxy_inject_key {
        if let Some(api_key) = route.api_key.as_deref().filter(|s| !s.is_empty()) {
            let upstream_host = route
                .upstream_url
                .parse::<Uri>()
                .ok()
                .and_then(|u| u.host().map(|h| h.to_ascii_lowercase()))
                .unwrap_or_default();
            // Lock upstream auth scheme strictly to route config/path (never inbound client headers).
            let is_anthropic = route.config.provider == "anthropic"
                || upstream_host == "api.anthropic.com"
                || upstream_host.ends_with(".anthropic.com")
                || (is_anthropic_route_path(rest_path) && !route.anthropic_upstream_url.is_empty());
            fwd.retain(|(k, _)| {
                !k.eq_ignore_ascii_case("x-api-key") && !k.eq_ignore_ascii_case("authorization")
            });
            if is_anthropic {
                fwd.push(("x-api-key".to_string(), api_key.to_string()));
                if !fwd
                    .iter()
                    .any(|(k, _)| k.eq_ignore_ascii_case("anthropic-version"))
                {
                    fwd.push((
                        "anthropic-version".to_string(),
                        DEFAULT_ANTHROPIC_VERSION.to_string(),
                    ));
                }
            } else {
                fwd.push(("Authorization".to_string(), format!("Bearer {api_key}")));
            }
        }
    }
    fwd
}

/// Filter hop-by-hop and `Connection`-nominated headers from upstream response.
pub fn filter_response_headers(
    headers: &[(String, String)],
    strip_content_encoding: bool,
) -> Vec<(String, String)> {
    let nominated = connection_nominated_headers(headers);
    headers
        .iter()
        .filter(|(k, _)| {
            let lower = k.to_ascii_lowercase();
            if is_hop_by_hop_header(&lower) || nominated.contains(&lower) {
                return false;
            }
            if strip_content_encoding && lower == "content-encoding" {
                return false;
            }
            true
        })
        .cloned()
        .collect()
}

/// Extract upstream request id (`x-request-id` or `request-id`), case-insensitively.
pub fn extract_response_request_id(headers: &[(String, String)]) -> Option<String> {
    for target in RESPONSE_REQUEST_ID_HEADERS {
        for (k, v) in headers {
            if k.eq_ignore_ascii_case(target) {
                let trimmed = v.trim();
                if !trimmed.is_empty() {
                    return Some(trimmed.to_string());
                }
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::schema::metered::MeteredAccountConfig;

    #[test]
    fn proxy_auth_scheme_ignores_inbound_anthropic_version_header() {
        let Ok(cfg) = MeteredAccountConfig::from_json_tolerant(&serde_json::json!({
            "account_id": "m1",
            "provider": "openai_compatible",
            "label": "OAI",
            "proxy_inject_key": true
        })) else {
            panic!("cfg");
        };
        let route = ProxyAccountRoute {
            config: cfg,
            upstream_url: "https://api.example.com/v1".to_string(),
            anthropic_upstream_url: String::new(),
            api_key: Some("sk-upstream-secret".to_string()),
        };
        let inbound = vec![("anthropic-version".to_string(), "2023-06-01".to_string())];
        let fwd = build_upstream_headers(&route, "v1/chat/completions", &inbound);
        assert!(fwd
            .iter()
            .any(|(k, v)| k.eq_ignore_ascii_case("authorization")
                && v == "Bearer sk-upstream-secret"));
        assert!(!fwd.iter().any(|(k, _)| k.eq_ignore_ascii_case("x-api-key")));

        let Ok(mut ant_cfg) = MeteredAccountConfig::from_json_tolerant(&serde_json::json!({
            "account_id": "m2",
            "provider": "openai_compatible",
            "label": "ANT",
            "proxy_inject_key": true
        })) else {
            panic!("ant_cfg");
        };
        ant_cfg.provider = "anthropic".to_string();
        let ant_route = ProxyAccountRoute {
            config: ant_cfg,
            upstream_url: "https://api.anthropic.com/v1".to_string(),
            anthropic_upstream_url: "https://api.anthropic.com/v1".to_string(),
            api_key: Some("sk-ant-secret".to_string()),
        };
        let ant_fwd = build_upstream_headers(&ant_route, "v1/messages", &[]);
        assert!(ant_fwd
            .iter()
            .any(|(k, v)| k.eq_ignore_ascii_case("x-api-key") && v == "sk-ant-secret"));
        assert!(ant_fwd
            .iter()
            .any(|(k, _)| k.eq_ignore_ascii_case("anthropic-version")));
    }
}
