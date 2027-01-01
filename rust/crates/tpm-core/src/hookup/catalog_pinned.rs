#![forbid(unsafe_code)]

//! Pinned-`SocketAddr` HTTPS transport for custom/unofficial catalog fetches (`D4-P1-03`).
//!
//! Resolves and validates every IP once per request via `metered::proxy::ssrf::resolve_and_validate_host`,
//! connects TCP strictly to the validated `SocketAddr`, preserves original hostname for TLS SNI and
//! certificate verification via `metered::proxy::upstream::connect_pinned_tls_stream`, disables
//! redirects and cookies, and caps timeout at `<= 5s` and response body at `<= 64 KiB`.

use std::sync::Arc;
use std::time::Duration;

use bytes::Bytes;
use http::header::{HeaderName, HeaderValue, HOST, USER_AGENT};
use http::Request;
use http_body_util::{BodyExt, Full};
use hyper_util::rt::TokioIo;

use crate::http::{
    parse_and_validate_http_url, validate_request_headers, HttpError, HttpMethod, HttpRequest,
    HttpResponse, HttpTransport,
};
use crate::metered::proxy::connect_pinned_tls_stream;
use crate::metered::proxy::ssrf::{
    resolve_and_validate_host, DnsResolver, PinnedUpstreamTarget, SystemDnsResolver,
};

pub const CUSTOM_CATALOG_TIMEOUT_MS: u32 = 5_000;
pub const CUSTOM_CATALOG_MAX_BODY_BYTES: usize = 64 * 1024;
const DEFAULT_USER_AGENT: &str = "token-plan-monitor/catalog";

/// Pluggable pinned-socket HTTPS sender (production uses `LivePinnedTlsSender`; tests inject mock).
pub trait PinnedSocketSender: Send + Sync {
    fn send_pinned(
        &self,
        target: &PinnedUpstreamTarget,
        req: &HttpRequest,
    ) -> Result<HttpResponse, HttpError>;
}

/// Cross-platform production sender reusing `metered::proxy::upstream::connect_pinned_tls_stream`.
#[derive(Debug, Default)]
pub struct LivePinnedTlsSender;

impl PinnedSocketSender for LivePinnedTlsSender {
    fn send_pinned(
        &self,
        target: &PinnedUpstreamTarget,
        req: &HttpRequest,
    ) -> Result<HttpResponse, HttpError> {
        let parsed = parse_and_validate_http_url(&req.url, false)?;
        if !parsed.is_https {
            return Err(HttpError::InvalidUrl(
                "已拦截：自定义模型目录仅支持 HTTPS".to_string(),
            ));
        }
        let host_header = if parsed.port == 443 {
            target.sni_hostname.clone()
        } else {
            format!("{}:{}", target.sni_hostname, parsed.port)
        };
        let mut builder = Request::builder()
            .method(match req.method {
                HttpMethod::Get => http::Method::GET,
                HttpMethod::Post => http::Method::POST,
            })
            .uri(parsed.path_and_query.as_str());
        let mut has_host = false;
        let mut has_ua = false;
        for (name, val) in &req.headers {
            if name.eq_ignore_ascii_case("cookie") {
                continue;
            }
            if name.eq_ignore_ascii_case("host") {
                has_host = true;
            }
            if name.eq_ignore_ascii_case("user-agent") {
                has_ua = true;
            }
            let hn = HeaderName::from_bytes(name.as_bytes())
                .map_err(|_| HttpError::InvalidHeader(name.clone()))?;
            let hv =
                HeaderValue::from_str(val).map_err(|_| HttpError::InvalidHeader(name.clone()))?;
            builder = builder.header(hn, hv);
        }
        if !has_host {
            let hv = HeaderValue::from_str(&host_header)
                .map_err(|_| HttpError::InvalidHeader("host".to_string()))?;
            builder = builder.header(HOST, hv);
        }
        if !has_ua {
            let hv = HeaderValue::from_str(DEFAULT_USER_AGENT)
                .map_err(|_| HttpError::InvalidHeader("user-agent".to_string()))?;
            builder = builder.header(USER_AGENT, hv);
        }
        let http_req = builder
            .body(Full::new(Bytes::from(req.body.clone())))
            .map_err(|e| HttpError::Transport(e.to_string()))?;

        let timeout_ms = u64::from(req.connect_timeout_ms.clamp(1, CUSTOM_CATALOG_TIMEOUT_MS));
        let total_timeout = Duration::from_millis(timeout_ms);
        let max_bytes = req.max_response_bytes.min(CUSTOM_CATALOG_MAX_BODY_BYTES);
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| HttpError::Transport(format!("tokio runtime init failed: {e}")))?;

        runtime.block_on(async move {
            tokio::time::timeout(total_timeout, async move {
                let tls_connector = native_tls::TlsConnector::new()
                    .map(tokio_native_tls::TlsConnector::from)
                    .map_err(|e| HttpError::Tls(format!("TLS connector init failed: {e}")))?;
                let tls_stream = connect_pinned_tls_stream(target, total_timeout, &tls_connector)
                    .await
                    .map_err(|e| {
                        if e.contains("timed out") {
                            HttpError::Timeout(e)
                        } else if e.contains("TLS") {
                            HttpError::Tls(e)
                        } else {
                            HttpError::Transport(e)
                        }
                    })?;
                let (mut sender, conn) =
                    hyper::client::conn::http1::handshake(TokioIo::new(tls_stream))
                        .await
                        .map_err(|e| HttpError::Transport(format!("HTTP handshake failed: {e}")))?;
                let conn_task = tokio::spawn(async move {
                    let _ = conn.await;
                });
                // No automatic redirect following: 3xx responses return verbatim.
                let resp = sender
                    .send_request(http_req)
                    .await
                    .map_err(|e| HttpError::Transport(format!("HTTP request failed: {e}")))?;
                let status = resp.status().as_u16();
                let headers = resp
                    .headers()
                    .iter()
                    .filter_map(|(k, v)| {
                        v.to_str()
                            .ok()
                            .map(|s| (k.as_str().to_string(), s.to_string()))
                    })
                    .collect::<Vec<_>>();
                let mut body_stream = resp.into_body();
                let mut buf = Vec::new();
                while let Some(frame_res) = body_stream.frame().await {
                    let frame = frame_res
                        .map_err(|e| HttpError::Transport(format!("body read failed: {e}")))?;
                    if let Ok(chunk) = frame.into_data() {
                        if buf.len().saturating_add(chunk.len()) > max_bytes {
                            conn_task.abort();
                            return Err(HttpError::ResponseTooLarge { limit: max_bytes });
                        }
                        buf.extend_from_slice(&chunk);
                    }
                }
                conn_task.abort();
                Ok(HttpResponse {
                    status,
                    headers,
                    body: buf,
                })
            })
            .await
            .map_err(|_| {
                HttpError::Timeout(format!("custom catalog timed out after {timeout_ms} ms"))
            })?
        })
    }
}

/// SSRF-hardened transport that freshly resolves and pins DNS before every custom catalog request.
#[derive(Clone)]
pub struct PinnedCatalogTransport {
    resolver: Arc<dyn DnsResolver>,
    sender: Arc<dyn PinnedSocketSender>,
}

impl PinnedCatalogTransport {
    pub fn system() -> Self {
        Self {
            resolver: Arc::new(SystemDnsResolver),
            sender: Arc::new(LivePinnedTlsSender),
        }
    }

    pub fn with_resolver_and_sender(
        resolver: Arc<dyn DnsResolver>,
        sender: Arc<dyn PinnedSocketSender>,
    ) -> Self {
        Self { resolver, sender }
    }
}

impl HttpTransport for PinnedCatalogTransport {
    fn uses_system_dns(&self) -> bool {
        false
    }

    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        let parsed = parse_and_validate_http_url(&req.url, false)?;
        if !parsed.is_https {
            return Err(HttpError::InvalidUrl(
                "已拦截：自定义模型目录仅支持 HTTPS".to_string(),
            ));
        }
        validate_request_headers(&req.headers)?;
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| HttpError::Transport(format!("tokio runtime init failed: {e}")))?;
        let resolver = Arc::clone(&self.resolver);
        let pinned = runtime
            .block_on(resolve_and_validate_host(
                &parsed.host,
                parsed.port,
                &resolver,
            ))
            .map_err(|e| HttpError::InvalidUrl(format!("已拦截：{}", e.message)))?;

        let mut sanitized = req.clone();
        sanitized.allow_localhost_insecure = false;
        sanitized.disable_cookies = true;
        sanitized.connect_timeout_ms = req.connect_timeout_ms.clamp(1, CUSTOM_CATALOG_TIMEOUT_MS);
        sanitized.read_timeout_ms = req.read_timeout_ms.clamp(1, CUSTOM_CATALOG_TIMEOUT_MS);
        sanitized.max_response_bytes = req.max_response_bytes.min(CUSTOM_CATALOG_MAX_BODY_BYTES);
        sanitized
            .headers
            .retain(|(k, _)| !k.eq_ignore_ascii_case("cookie"));

        self.sender.send_pinned(&pinned, &sanitized)
    }
}
