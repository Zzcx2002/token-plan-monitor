#![forbid(unsafe_code)]

//! Platform-agnostic HTTP transport abstraction, URL/loopback guards,
//! Retry-After parsing, and deterministic `MockTransport`.

use std::collections::VecDeque;
use std::net::{IpAddr, Ipv6Addr};
use std::sync::{Arc, Mutex};

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use thiserror::Error;

/// Default connect timeout in milliseconds (matches Python `DEFAULT_TIMEOUT = (5.0, 10.0)`).
pub const DEFAULT_CONNECT_TIMEOUT_MS: u32 = 5_000;
/// Default read/receive timeout in milliseconds.
pub const DEFAULT_READ_TIMEOUT_MS: u32 = 10_000;
/// Default response body cap (4 MiB, matches `MAX_RPC_RESPONSE_BYTES`).
pub const DEFAULT_MAX_RESPONSE_BYTES: usize = 4 * 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "UPPERCASE")]
pub enum HttpMethod {
    Get,
    Post,
}

impl HttpMethod {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Get => "GET",
            Self::Post => "POST",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HttpRequest {
    pub method: HttpMethod,
    pub url: String,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
    pub connect_timeout_ms: u32,
    pub read_timeout_ms: u32,
    pub max_response_bytes: usize,
    /// Permit skipping TLS certificate verification ONLY for strict loopback hosts
    /// (`127.0.0.1`, `localhost`, `::1`). Any non-loopback target with this flag set
    /// is rejected fail-closed with [`HttpError::InsecureNonLoopback`].
    pub allow_localhost_insecure: bool,
    /// Bypass OS proxy settings (used for local loopback RPCs).
    pub bypass_proxy: bool,
}

impl HttpRequest {
    pub fn get(url: impl Into<String>) -> Self {
        Self {
            method: HttpMethod::Get,
            url: url.into(),
            headers: Vec::new(),
            body: Vec::new(),
            connect_timeout_ms: DEFAULT_CONNECT_TIMEOUT_MS,
            read_timeout_ms: DEFAULT_READ_TIMEOUT_MS,
            max_response_bytes: DEFAULT_MAX_RESPONSE_BYTES,
            allow_localhost_insecure: false,
            bypass_proxy: false,
        }
    }

    pub fn post(url: impl Into<String>, body: Vec<u8>) -> Self {
        Self {
            method: HttpMethod::Post,
            url: url.into(),
            headers: Vec::new(),
            body,
            connect_timeout_ms: DEFAULT_CONNECT_TIMEOUT_MS,
            read_timeout_ms: DEFAULT_READ_TIMEOUT_MS,
            max_response_bytes: DEFAULT_MAX_RESPONSE_BYTES,
            allow_localhost_insecure: false,
            bypass_proxy: false,
        }
    }

    pub fn with_header(mut self, name: impl Into<String>, value: impl Into<String>) -> Self {
        self.headers.push((name.into(), value.into()));
        self
    }

    pub fn with_headers(mut self, headers: impl IntoIterator<Item = (String, String)>) -> Self {
        self.headers.extend(headers);
        self
    }

    pub fn with_timeouts(mut self, connect_ms: u32, read_ms: u32) -> Self {
        self.connect_timeout_ms = connect_ms;
        self.read_timeout_ms = read_ms;
        self
    }

    pub fn with_max_response_bytes(mut self, max_bytes: usize) -> Self {
        self.max_response_bytes = max_bytes;
        self
    }

    pub fn with_localhost_insecure(mut self, allow: bool) -> Self {
        self.allow_localhost_insecure = allow;
        self
    }

    pub fn with_bypass_proxy(mut self, bypass: bool) -> Self {
        self.bypass_proxy = bypass;
        self
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HttpResponse {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

impl HttpResponse {
    pub fn json(status: u16, body: &str) -> Self {
        Self {
            status,
            headers: vec![("content-type".to_string(), "application/json".to_string())],
            body: body.as_bytes().to_vec(),
        }
    }

    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }

    pub fn retry_after_seconds(&self, now: DateTime<Utc>) -> Option<f64> {
        parse_retry_after(&self.headers, now)
    }
}

#[derive(Debug, Clone, Error, PartialEq, Eq)]
pub enum HttpError {
    #[error("invalid URL: {0}")]
    InvalidUrl(String),

    #[error("refusing insecure TLS for non-loopback host: {0}")]
    InsecureNonLoopback(String),

    #[error("header contains invalid characters: {0}")]
    InvalidHeader(String),

    #[error("connection reset: {0}")]
    ConnectionReset(String),

    #[error("request timed out: {0}")]
    Timeout(String),

    #[error("TLS error: {0}")]
    Tls(String),

    #[error("response body exceeded limit of {limit} bytes")]
    ResponseTooLarge { limit: usize },

    #[error("HTTP transport error: {0}")]
    Transport(String),
}

impl HttpError {
    pub const fn is_stale_keepalive_reset(&self) -> bool {
        matches!(self, Self::ConnectionReset(_))
    }
}

/// Platform-agnostic synchronous HTTP transport.
pub trait HttpTransport: Send + Sync {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, HttpError>;
}

/// Parsed URL components required by WinHTTP and security validators.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParsedHttpUrl {
    pub is_https: bool,
    pub host: String,
    pub port: u16,
    pub path_and_query: String,
}

/// Return `true` when `host` is a strict local loopback address (`localhost`, `127.0.0.1`, `::1`,
/// `[::1]`, or any loopback IPv4/IPv6 literal). Rejects nested brackets (e.g. `[[::1]]`) and
/// bracketed IPv4 (e.g. `[127.0.0.1]`).
pub fn is_loopback_host(host: &str) -> bool {
    let trimmed = host.trim();
    if trimmed.is_empty() {
        return false;
    }
    if trimmed.starts_with('[') || trimmed.ends_with(']') {
        let Some(inner) = trimmed.strip_prefix('[').and_then(|s| s.strip_suffix(']')) else {
            return false;
        };
        return inner
            .parse::<Ipv6Addr>()
            .map(|ip| ip.is_loopback())
            .unwrap_or(false);
    }
    if trimmed.eq_ignore_ascii_case("localhost") {
        return true;
    }
    trimmed
        .parse::<IpAddr>()
        .map(|ip| ip.is_loopback())
        .unwrap_or(false)
}

/// Parse an `http://` or `https://` URL and enforce strict loopback TLS guard.
pub fn parse_and_validate_http_url(
    raw_url: &str,
    allow_localhost_insecure: bool,
) -> Result<ParsedHttpUrl, HttpError> {
    let trimmed = raw_url.trim();
    if trimmed.is_empty()
        || trimmed
            .chars()
            .any(|c| c.is_control() || c.is_ascii_whitespace())
    {
        return Err(HttpError::InvalidUrl(
            "URL is empty or contains whitespace/control chars".to_string(),
        ));
    }

    let Some((scheme, after_scheme)) = trimmed.split_once("://") else {
        return Err(HttpError::InvalidUrl(
            "URL scheme must be http or https".to_string(),
        ));
    };
    let is_https = if scheme.eq_ignore_ascii_case("https") {
        true
    } else if scheme.eq_ignore_ascii_case("http") {
        false
    } else {
        return Err(HttpError::InvalidUrl(
            "URL scheme must be http or https".to_string(),
        ));
    };

    // Strip fragment if any.
    let without_frag = after_scheme.split('#').next().unwrap_or(after_scheme);
    let (authority, path_and_query) = match without_frag.find(['/', '?']) {
        Some(idx) => {
            let auth = &without_frag[..idx];
            let tail = &without_frag[idx..];
            let pq = if tail.starts_with('?') {
                format!("/{tail}")
            } else {
                tail.to_string()
            };
            (auth, pq)
        }
        None => (without_frag, "/".to_string()),
    };

    if authority.is_empty() || authority.contains('@') {
        return Err(HttpError::InvalidUrl(
            "URL authority is empty or contains userinfo".to_string(),
        ));
    }

    let default_port = if is_https { 443 } else { 80 };
    let (host, port) = if let Some(rest) = authority.strip_prefix('[') {
        let Some(end) = rest.find(']') else {
            return Err(HttpError::InvalidUrl("unclosed IPv6 literal".to_string()));
        };
        let host_str = &rest[..end];
        if host_str.parse::<Ipv6Addr>().is_err() {
            return Err(HttpError::InvalidUrl(
                "bracketed host must be a valid IPv6 literal".to_string(),
            ));
        }
        let after_bracket = &rest[end + 1..];
        let port = if after_bracket.is_empty() {
            default_port
        } else if let Some(p_str) = after_bracket.strip_prefix(':') {
            parse_port(p_str)?
        } else {
            return Err(HttpError::InvalidUrl(
                "invalid IPv6 host authority".to_string(),
            ));
        };
        (host_str.to_string(), port)
    } else {
        if authority.contains(['[', ']', '\\']) {
            return Err(HttpError::InvalidUrl(
                "URL host contains invalid bracket or backslash".to_string(),
            ));
        }
        if let Some((h, p_str)) = authority.rsplit_once(':') {
            if h.contains(':') {
                return Err(HttpError::InvalidUrl(
                    "unbracketed host cannot contain multiple colons".to_string(),
                ));
            }
            (h.to_string(), parse_port(p_str)?)
        } else {
            (authority.to_string(), default_port)
        }
    };

    if host.is_empty() {
        return Err(HttpError::InvalidUrl("URL host is empty".to_string()));
    }

    if allow_localhost_insecure && !is_loopback_host(&host) {
        return Err(HttpError::InsecureNonLoopback(host));
    }

    Ok(ParsedHttpUrl {
        is_https,
        host,
        port,
        path_and_query,
    })
}

fn parse_port(raw: &str) -> Result<u16, HttpError> {
    if raw.is_empty() || !raw.bytes().all(|b| b.is_ascii_digit()) {
        return Err(HttpError::InvalidUrl(format!("invalid port: {raw}")));
    }
    let port = raw
        .parse::<u16>()
        .map_err(|_| HttpError::InvalidUrl(format!("port out of range: {raw}")))?;
    if port == 0 {
        return Err(HttpError::InvalidUrl("port cannot be 0".to_string()));
    }
    Ok(port)
}

/// Validate that headers do not contain CR/LF/NUL injection characters.
pub fn validate_request_headers(headers: &[(String, String)]) -> Result<(), HttpError> {
    for (name, value) in headers {
        if name.is_empty()
            || name
                .bytes()
                .any(|b| b == b'\r' || b == b'\n' || b == 0 || b == b':')
        {
            return Err(HttpError::InvalidHeader(name.clone()));
        }
        if value.bytes().any(|b| b == b'\r' || b == b'\n' || b == 0) {
            return Err(HttpError::InvalidHeader(name.clone()));
        }
    }
    Ok(())
}

/// Parse an HTTP `Retry-After` header (delta-seconds or RFC 2822 HTTP-date) into delay seconds.
pub fn parse_retry_after(headers: &[(String, String)], now: DateTime<Utc>) -> Option<f64> {
    let raw = headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("retry-after"))
        .map(|(_, v)| v.trim())?;
    if raw.is_empty() {
        return None;
    }
    if let Ok(seconds) = raw.parse::<f64>() {
        return if seconds.is_finite() {
            Some(seconds.max(0.0))
        } else {
            None
        };
    }
    if let Ok(dt) = DateTime::parse_from_rfc2822(raw) {
        let delta = dt
            .with_timezone(&Utc)
            .signed_duration_since(now)
            .num_milliseconds() as f64
            / 1000.0;
        return Some(delta.max(0.0));
    }
    None
}

/// Execute an HTTP request with retry on transient stale keep-alive resets
/// (matches Python `request_with_keepalive_retry`).
pub fn send_with_keepalive_retry<T, F>(
    transport: &T,
    max_retries: usize,
    mut build_request: F,
) -> Result<HttpResponse, HttpError>
where
    T: HttpTransport,
    F: FnMut() -> Result<HttpRequest, HttpError>,
{
    let attempts = max_retries.saturating_add(1).max(1);
    for attempt in 0..attempts {
        let req = build_request()?;
        match transport.send(&req) {
            Ok(resp) => return Ok(resp),
            Err(err) => {
                if !err.is_stale_keepalive_reset() || attempt + 1 >= attempts {
                    return Err(err);
                }
            }
        }
    }
    Err(HttpError::Transport("exhausted retry loop".to_string()))
}

type MockHandler = Box<dyn Fn(&HttpRequest) -> Result<HttpResponse, HttpError> + Send + Sync>;

/// Deterministic in-memory [`HttpTransport`] for unit tests and Golden Oracle suites.
#[derive(Clone, Default)]
pub struct MockTransport {
    queue: Arc<Mutex<VecDeque<Result<HttpResponse, HttpError>>>>,
    handler: Arc<Mutex<Option<MockHandler>>>,
    recorded: Arc<Mutex<Vec<HttpRequest>>>,
}

impl MockTransport {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn from_responses(responses: Vec<Result<HttpResponse, HttpError>>) -> Self {
        Self {
            queue: Arc::new(Mutex::new(VecDeque::from(responses))),
            handler: Arc::new(Mutex::new(None)),
            recorded: Arc::new(Mutex::new(Vec::new())),
        }
    }

    pub fn with_handler<F>(handler: F) -> Self
    where
        F: Fn(&HttpRequest) -> Result<HttpResponse, HttpError> + Send + Sync + 'static,
    {
        Self {
            queue: Arc::new(Mutex::new(VecDeque::new())),
            handler: Arc::new(Mutex::new(Some(Box::new(handler)))),
            recorded: Arc::new(Mutex::new(Vec::new())),
        }
    }

    pub fn push_response(&self, resp: Result<HttpResponse, HttpError>) {
        if let Ok(mut q) = self.queue.lock() {
            q.push_back(resp);
        }
    }

    pub fn recorded_requests(&self) -> Vec<HttpRequest> {
        self.recorded.lock().map(|r| r.clone()).unwrap_or_default()
    }
}

impl HttpTransport for MockTransport {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        // Enforce the exact same URL + loopback insecure TLS guard as WinHTTP.
        parse_and_validate_http_url(&req.url, req.allow_localhost_insecure)?;
        validate_request_headers(&req.headers)?;
        if let Ok(mut rec) = self.recorded.lock() {
            rec.push(req.clone());
        }
        if let Ok(mut q) = self.queue.lock() {
            if let Some(next) = q.pop_front() {
                return match next {
                    Ok(resp) if resp.body.len() > req.max_response_bytes => {
                        Err(HttpError::ResponseTooLarge {
                            limit: req.max_response_bytes,
                        })
                    }
                    other => other,
                };
            }
        }
        if let Ok(guard) = self.handler.lock() {
            if let Some(ref f) = *guard {
                let res = f(req)?;
                if res.body.len() > req.max_response_bytes {
                    return Err(HttpError::ResponseTooLarge {
                        limit: req.max_response_bytes,
                    });
                }
                return Ok(res);
            }
        }
        Err(HttpError::Transport(
            "MockTransport queue exhausted".to_string(),
        ))
    }
}

/// Return the default OS-native [`HttpTransport`] (WinHTTP on Windows).
#[cfg(windows)]
pub fn default_transport() -> crate::sys_win::winhttp::WinHttpTransport {
    crate::sys_win::winhttp::WinHttpTransport::new()
}

/// Return the default OS-native [`HttpTransport`] (hyper + Security.framework on macOS).
#[cfg(target_os = "macos")]
pub fn default_transport() -> crate::sys_mac::http_mac::HttpMacTransport {
    crate::sys_mac::http_mac::HttpMacTransport::new()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn loopback_host_validation_is_strict() {
        assert!(is_loopback_host("127.0.0.1"));
        assert!(is_loopback_host("localhost"));
        assert!(is_loopback_host("LOCALHOST"));
        assert!(is_loopback_host("::1"));
        assert!(is_loopback_host("[::1]"));
        assert!(!is_loopback_host("[[::1]]"));
        assert!(!is_loopback_host("[127.0.0.1]"));
        assert!(!is_loopback_host("[::1"));
        assert!(!is_loopback_host("example.com"));
        assert!(!is_loopback_host("127.0.0.1.evil.com"));
        assert!(!is_loopback_host("192.168.1.1"));
        assert!(!is_loopback_host(""));
    }

    #[test]
    fn url_parser_enforces_case_insensitive_scheme_and_strict_host_grammar() {
        // Case-insensitive scheme accepted.
        let upper = parse_and_validate_http_url("HTTPS://127.0.0.1:8443/rpc", true);
        assert!(
            matches!(upper, Ok(ref p) if p.is_https && p.host == "127.0.0.1" && p.port == 8443)
        );

        // Bracketed non-IPv6 literal rejected.
        assert!(matches!(
            parse_and_validate_http_url("https://[127.0.0.1]:8443/rpc", true),
            Err(HttpError::InvalidUrl(_))
        ));

        // Unbracketed multi-colon host rejected.
        assert!(matches!(
            parse_and_validate_http_url("https://a:b:80/rpc", false),
            Err(HttpError::InvalidUrl(_))
        ));

        // Backslash in host rejected.
        assert!(matches!(
            parse_and_validate_http_url("https://evil.com\\foo", false),
            Err(HttpError::InvalidUrl(_))
        ));

        // Stray brackets in non-IPv6 host rejected.
        assert!(matches!(
            parse_and_validate_http_url("https://evil.com]/rpc", false),
            Err(HttpError::InvalidUrl(_))
        ));
    }

    #[test]
    fn insecure_tls_is_rejected_for_non_loopback() {
        let err = parse_and_validate_http_url("https://open.volcengineapi.com/", true);
        assert!(matches!(err, Err(HttpError::InsecureNonLoopback(_))));

        let ok = parse_and_validate_http_url("https://127.0.0.1:54321/rpc", true);
        assert!(ok.is_ok());

        let ok_v6 = parse_and_validate_http_url("https://[::1]:54321/rpc", true);
        assert!(ok_v6.is_ok());
    }

    #[test]
    fn mock_transport_retries_stale_keepalive_reset() {
        let mock = MockTransport::from_responses(vec![
            Err(HttpError::ConnectionReset("stale".to_string())),
            Ok(HttpResponse::json(200, r#"{"ok":true}"#)),
        ]);
        let res =
            send_with_keepalive_retry(&mock, 2, || Ok(HttpRequest::get("https://example.com/api")));
        assert!(res.is_ok());
        assert_eq!(mock.recorded_requests().len(), 2);
    }

    #[test]
    fn retry_after_parses_seconds_and_http_date() {
        let now = DateTime::parse_from_rfc3339("2026-06-01T12:00:00Z")
            .map(|d| d.with_timezone(&Utc))
            .unwrap_or_else(|_| Utc::now());
        assert_eq!(
            parse_retry_after(&[("Retry-After".into(), "42".into())], now),
            Some(42.0)
        );
        assert_eq!(
            parse_retry_after(
                &[("retry-after".into(), "Mon, 01 Jun 2026 12:01:30 GMT".into())],
                now
            ),
            Some(90.0)
        );
    }
}
