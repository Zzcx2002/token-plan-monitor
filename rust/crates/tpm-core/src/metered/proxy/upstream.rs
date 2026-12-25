#![forbid(unsafe_code)]

//! Request handling, pinned DNS TCP/TLS upstream forwarding, zero-copy
//! response relaying, and ledger event emission.

use std::net::SocketAddr;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use bytes::Bytes;
use http::{HeaderName, HeaderValue, Method, Request, Response, StatusCode, Uri};
use http_body_util::BodyExt;
use hyper::body::Incoming;
use hyper_util::rt::TokioIo;
use serde_json::json;
use tokio::net::TcpStream;
use uuid::Uuid;

use crate::metered::pricing::estimate_cost;
use crate::metered::proxy::env_proxy::{
    open_http_connect_tunnel, resolve_env_proxy, ResolvedEnvProxy,
};
use crate::metered::proxy::parser::{
    extract_request_metadata, maybe_inject_stream_usage, MAX_REQUEST_BODY_BYTES,
};
use crate::metered::proxy::router::{
    parse_proxy_route_path, resolve_target_url_inner, ProxyAccountRoute,
};
use crate::metered::proxy::security::{
    authorize_request, build_upstream_headers, extract_response_request_id,
    filter_response_headers, is_allowed_loopback_host, is_forbidden_origin_or_fetch,
};
use crate::metered::proxy::server::ProxySharedState;
use crate::metered::proxy::ssrf::{resolve_and_pin_target, PinnedUpstreamTarget};
use crate::metered::proxy::stream_body::{
    empty_proxy_body, full_bytes_body, ActiveStreamGuard, InFlightGuard, MeteredTeeBody,
    ProxyBoxBody,
};
use crate::providers::datetime_to_iso;
use crate::schema::metered_ledger::{MeteredLedgerEvent, TokenUsageBreakdown};

const UPSTREAM_CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
const UPSTREAM_HEADER_TIMEOUT: Duration = Duration::from_secs(60);
pub(crate) async fn handle_request(
    req: Request<Incoming>,
    state: Arc<ProxySharedState>,
) -> Result<Response<ProxyBoxBody>, std::convert::Infallible> {
    state.diag.requests_total.fetch_add(1, Ordering::Relaxed);
    let Ok(permit) = state.request_sem.clone().try_acquire_owned() else {
        return Ok(json_error_response(
            503,
            "Too many concurrent proxy requests",
        ));
    };
    let in_flight_guard =
        InFlightGuard::new(state.in_flight.clone(), state.drain_notify.clone(), permit);

    let method = req.method().clone();
    let raw_target = req
        .uri()
        .path_and_query()
        .map(|pq| pq.as_str().to_string())
        .unwrap_or_else(|| req.uri().path().to_string());
    let req_headers = collect_headers(req.headers());
    let host_header = req_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("host"))
        .map(|(_, v)| v.as_str());

    if !is_allowed_loopback_host(host_header) {
        state.diag.host_rejected.fetch_add(1, Ordering::Relaxed);
        return Ok(json_error_response(403, "Forbidden Host header"));
    }
    if is_forbidden_origin_or_fetch(&req_headers) {
        state.diag.host_rejected.fetch_add(1, Ordering::Relaxed);
        return Ok(json_error_response(
            403,
            "Browser cross-origin requests are forbidden",
        ));
    }

    let Some(parsed_route) = parse_proxy_route_path(&raw_target) else {
        return Ok(json_error_response(
            404,
            "Invalid metered proxy route; expected /p/<account_id>/...",
        ));
    };
    let route = state
        .routes
        .read()
        .ok()
        .and_then(|map| map.get(&parsed_route.account_id).cloned());
    let Some(route) = route else {
        return Ok(json_error_response(
            404,
            &format!(
                "Unknown or disabled metered account: {}",
                parsed_route.account_id
            ),
        ));
    };

    let target_url = match resolve_target_url_inner(
        &route,
        &parsed_route.rest_path,
        &parsed_route.query,
        &req_headers,
        state.allow_test_loopback_upstream,
    ) {
        Ok(url) => url,
        Err(err) => return Ok(json_error_response(400, &err.to_string())),
    };

    let expected_token = state.proxy_token.read().ok().and_then(|g| g.clone());
    if let Err(err) = authorize_request(&route, expected_token.as_deref(), &req_headers) {
        if err.status_code == 401 {
            state.diag.auth_rejected.fetch_add(1, Ordering::Relaxed);
        }
        return Ok(json_error_response(err.status_code, &err.message));
    }

    let target_uri: Uri = match target_url.parse() {
        Ok(u) => u,
        Err(_) => return Ok(json_error_response(400, "Invalid upstream target URL")),
    };
    let is_https = target_uri.scheme_str() == Some("https");
    let target_host = target_uri.host().unwrap_or("");
    let target_port = target_uri
        .port_u16()
        .unwrap_or(if is_https { 443 } else { 80 });

    let pinned = match resolve_and_pin_target(
        target_host,
        target_port,
        &state.dns_resolver,
        &state.dns_cache,
        state.allow_test_loopback_upstream,
    )
    .await
    {
        Ok(t) => t,
        Err(err) => {
            state.diag.ssrf_blocked.fetch_add(1, Ordering::Relaxed);
            return Ok(json_error_response(403, &err.message));
        }
    };

    let body_bytes = match read_bounded_request_body(
        req.into_body(),
        MAX_REQUEST_BODY_BYTES,
        state.body_read_timeout,
    )
    .await
    {
        Ok(b) => b,
        Err((code, msg)) => return Ok(json_error_response(code, &msg)),
    };

    let inject_stream = state.inject_stream_usage.load(Ordering::Acquire);
    let (forward_body, req_model, is_stream) = if method == Method::POST && inject_stream {
        maybe_inject_stream_usage(body_bytes, &parsed_route.rest_path)
    } else if method == Method::POST && !body_bytes.is_empty() {
        let (m, s) = extract_request_metadata(&body_bytes);
        (body_bytes, m, s)
    } else {
        (body_bytes, None, false)
    };

    let fwd_headers = build_upstream_headers(&route, &parsed_route.rest_path, &req_headers);
    let respect_env = state.respect_env_proxy.load(Ordering::Acquire);
    let env_proxy = resolve_env_proxy(respect_env, &target_uri, is_https);
    let started = Instant::now();
    let upstream_resp = match send_pinned_upstream(
        method.clone(),
        &target_uri,
        is_https,
        target_port,
        &pinned,
        env_proxy.as_ref(),
        &fwd_headers,
        forward_body,
        state.tls_connector.as_ref(),
    )
    .await
    {
        Ok(resp) => resp,
        Err(msg) => return Ok(json_error_response(502, &msg)),
    };

    Ok(build_relayed_response(
        method,
        route,
        req_model,
        is_stream,
        started,
        upstream_resp,
        state,
        in_flight_guard,
    ))
}

#[allow(clippy::too_many_arguments)]
async fn send_pinned_upstream(
    method: Method,
    target_uri: &Uri,
    is_https: bool,
    target_port: u16,
    pinned: &PinnedUpstreamTarget,
    env_proxy: Option<&ResolvedEnvProxy>,
    fwd_headers: &[(String, String)],
    body: Vec<u8>,
    tls_connector: Option<&tokio_native_tls::TlsConnector>,
) -> Result<Response<Incoming>, String> {
    let mut tcp_stream = if let Some(px) = env_proxy {
        let addr_str = format!("{}:{}", px.host, px.port);
        let stream = tokio::time::timeout(UPSTREAM_CONNECT_TIMEOUT, TcpStream::connect(&addr_str))
            .await
            .map_err(|_| "Env proxy TCP connect timed out".to_string())?
            .map_err(|_| "Env proxy TCP connect failed".to_string())?;
        let _ = stream.set_nodelay(true);
        stream
    } else {
        connect_pinned_tcp(&pinned.addrs).await?
    };
    if is_https && env_proxy.is_some() {
        open_http_connect_tunnel(
            &mut tcp_stream,
            &pinned.sni_hostname,
            target_port,
            UPSTREAM_CONNECT_TIMEOUT,
        )
        .await?;
    }
    let mut sender = if is_https {
        let Some(connector) = tls_connector else {
            return Err("TLS connector unavailable".to_string());
        };
        let tls_stream = tokio::time::timeout(
            UPSTREAM_CONNECT_TIMEOUT,
            connector.connect(&pinned.sni_hostname, tcp_stream),
        )
        .await
        .map_err(|_| "Upstream TLS handshake timed out".to_string())?
        .map_err(|_| "Upstream TLS handshake failed".to_string())?;
        let (sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(tls_stream))
            .await
            .map_err(|_| "Upstream HTTP handshake failed".to_string())?;
        tokio::spawn(async move {
            let _ = conn.await;
        });
        sender
    } else {
        let (sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(tcp_stream))
            .await
            .map_err(|_| "Upstream HTTP handshake failed".to_string())?;
        tokio::spawn(async move {
            let _ = conn.await;
        });
        sender
    };

    let use_abs_uri = !is_https && env_proxy.is_some();
    let req_target = if use_abs_uri {
        target_uri.to_string()
    } else {
        target_uri
            .path_and_query()
            .map(|pq| pq.as_str())
            .unwrap_or("/")
            .to_string()
    };
    let host_authority = target_uri
        .authority()
        .map(|a| a.as_str())
        .unwrap_or(pinned.sni_hostname.as_str());

    let mut builder = Request::builder().method(method).uri(req_target);
    if let Ok(hv) = HeaderValue::from_str(host_authority) {
        builder = builder.header(http::header::HOST, hv);
    }
    for (k, v) in fwd_headers {
        if let (Ok(hn), Ok(hv)) = (
            HeaderName::from_bytes(k.as_bytes()),
            HeaderValue::from_str(v),
        ) {
            builder = builder.header(hn, hv);
        }
    }
    if !body.is_empty() {
        builder = builder.header(http::header::CONTENT_LENGTH, body.len().to_string());
    }
    let req = builder
        .body(full_bytes_body(Bytes::from(body)))
        .map_err(|_| "Failed to build upstream request".to_string())?;

    // No automatic redirect following: 3xx responses are returned verbatim.
    tokio::time::timeout(UPSTREAM_HEADER_TIMEOUT, sender.send_request(req))
        .await
        .map_err(|_| "Upstream response timed out".to_string())?
        .map_err(|_| "Upstream connection error".to_string())
}

async fn connect_pinned_tcp(addrs: &[SocketAddr]) -> Result<TcpStream, String> {
    let mut last_err = "No validated upstream address".to_string();
    for &addr in addrs {
        match tokio::time::timeout(UPSTREAM_CONNECT_TIMEOUT, TcpStream::connect(addr)).await {
            Ok(Ok(stream)) => {
                let _ = stream.set_nodelay(true);
                return Ok(stream);
            }
            Ok(Err(_)) => last_err = "Upstream TCP connect failed".to_string(),
            Err(_) => last_err = "Upstream TCP connect timed out".to_string(),
        }
    }
    Err(last_err)
}

#[allow(clippy::too_many_arguments)]
fn build_relayed_response(
    method: Method,
    route: ProxyAccountRoute,
    req_model: Option<String>,
    is_stream: bool,
    started: Instant,
    upstream_resp: Response<Incoming>,
    state: Arc<ProxySharedState>,
    in_flight_guard: InFlightGuard,
) -> Response<ProxyBoxBody> {
    let status = upstream_resp.status();
    let status_u16 = status.as_u16();
    let raw_headers = collect_headers(upstream_resp.headers());
    let request_id = extract_response_request_id(&raw_headers);

    let content_type = raw_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-type"))
        .map(|(_, v)| v.to_ascii_lowercase())
        .unwrap_or_default();
    let content_encoding = raw_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-encoding"))
        .map(|(_, v)| v.trim().to_ascii_lowercase())
        .unwrap_or_default();

    let sse_mode =
        content_type.contains("text/event-stream") || (is_stream && !content_type.contains("json"));
    let bodyless = method == Method::HEAD
        || status_u16 == 204
        || status_u16 == 304
        || (100..200).contains(&status_u16);
    let unstripped_compressed = !content_encoding.is_empty() && content_encoding != "identity";

    if unstripped_compressed && !bodyless {
        state
            .diag
            .unstripped_encoding
            .fetch_add(1, Ordering::Relaxed);
    }
    if status_u16 == 401 {
        state.diag.upstream_401.fetch_add(1, Ordering::Relaxed);
    }

    let safe_headers = filter_response_headers(&raw_headers, false);
    let mut builder = Response::builder().status(status);
    for (k, v) in safe_headers {
        if let (Ok(hn), Ok(hv)) = (
            HeaderName::from_bytes(k.as_bytes()),
            HeaderValue::from_str(&v),
        ) {
            builder = builder.header(hn, hv);
        }
    }
    builder = builder.header(http::header::CONNECTION, "close");

    let body: ProxyBoxBody = if bodyless {
        empty_proxy_body()
    } else {
        let diag_cb = state.diag.clone();
        let state_cb = state.clone();
        let guard = ActiveStreamGuard::new(state.diag.clone(), in_flight_guard, sse_mode);
        let idle_timeout = state.upstream_chunk_idle_timeout;
        let on_finish = Box::new(
            move |final_model: Option<String>,
                  usage: Option<TokenUsageBreakdown>,
                  aborted: bool,
                  latency_ms: u64| {
                if aborted {
                    diag_cb.aborted_streams.fetch_add(1, Ordering::Relaxed);
                }
                if let Some(usage) = usage {
                    if (200..300).contains(&status_u16) {
                        emit_ledger_event(
                            &state_cb,
                            &route,
                            final_model.as_deref().unwrap_or("unknown"),
                            usage,
                            status_u16,
                            latency_ms,
                            request_id,
                        );
                    }
                } else if (200..300).contains(&status_u16) && !unstripped_compressed && !aborted {
                    diag_cb.parse_miss.fetch_add(1, Ordering::Relaxed);
                }
            },
        );
        let incoming = upstream_resp.into_body();
        if unstripped_compressed {
            MeteredTeeBody::new_passthrough(
                incoming,
                req_model,
                started,
                idle_timeout,
                guard,
                on_finish,
            )
            .boxed()
        } else if sse_mode {
            MeteredTeeBody::new_sse(incoming, req_model, started, idle_timeout, guard, on_finish)
                .boxed()
        } else {
            MeteredTeeBody::new_non_stream(
                incoming,
                req_model,
                started,
                idle_timeout,
                guard,
                on_finish,
            )
            .boxed()
        }
    };

    builder.body(body).unwrap_or_else(|_| {
        json_error_response(
            StatusCode::INTERNAL_SERVER_ERROR.as_u16(),
            "Response build error",
        )
    })
}

const MAX_FALLBACK_SPOOL_TASKS: usize = 8;
static FALLBACK_SPOOL_INFLIGHT: AtomicUsize = AtomicUsize::new(0);

struct FallbackSpoolGuard;

impl Drop for FallbackSpoolGuard {
    fn drop(&mut self) {
        FALLBACK_SPOOL_INFLIGHT.fetch_sub(1, Ordering::AcqRel);
    }
}

fn emit_ledger_event(
    state: &ProxySharedState,
    route: &ProxyAccountRoute,
    model: &str,
    usage: TokenUsageBreakdown,
    status_code: u16,
    latency_ms: u64,
    request_id: Option<String>,
) {
    let now = (state.clock)();
    let overrides = state
        .pricing_overrides
        .read()
        .map(|g| g.clone())
        .unwrap_or_default();
    let est = estimate_cost(
        &route.config.provider,
        model,
        &usage,
        now,
        &overrides,
        &route.config.currency,
    );
    let id_suffix: String = Uuid::new_v4()
        .simple()
        .to_string()
        .chars()
        .take(16)
        .collect();
    let mut event = MeteredLedgerEvent {
        v: crate::schema::metered_ledger::METERED_LEDGER_VERSION,
        id: format!("px-{id_suffix}"),
        t: datetime_to_iso(now),
        account_id: route.config.account_id.clone(),
        provider: route.config.provider.clone(),
        model: model.to_string(),
        usage,
        estimated_cost: est.cost.map(crate::decimal::decimal_to_str),
        cache_saved_cost: est.cache_saved.map(crate::decimal::decimal_to_str),
        currency: est.currency,
        pricing_rule_id: est.rule_id,
        status_code: i64::from(status_code),
        latency_ms: latency_ms as i64,
        source: "local_proxy".to_string(),
        rid: request_id,
        host: None,
        extra: Default::default(),
    };
    event.normalize_in_place();

    if let Err(err) = state.event_tx.try_send(event) {
        let ev = err.into_inner();
        let spool = state.spool.clone();
        let diag = state.diag.clone();
        if tokio::runtime::Handle::try_current().is_ok() {
            let reserved = FALLBACK_SPOOL_INFLIGHT
                .try_update(Ordering::AcqRel, Ordering::Acquire, |n| {
                    (n < MAX_FALLBACK_SPOOL_TASKS).then_some(n + 1)
                })
                .is_ok();
            if reserved {
                let guard = FallbackSpoolGuard;
                drop(tokio::task::spawn_blocking(move || {
                    let _guard = guard;
                    if spool.spool_event(&ev) {
                        diag.spooled_events.fetch_add(1, Ordering::Relaxed);
                    } else {
                        diag.dropped_events.fetch_add(1, Ordering::Relaxed);
                    }
                }));
            } else {
                diag.dropped_events.fetch_add(1, Ordering::Relaxed);
            }
        } else if spool.spool_event(&ev) {
            diag.spooled_events.fetch_add(1, Ordering::Relaxed);
        } else {
            diag.dropped_events.fetch_add(1, Ordering::Relaxed);
        }
    }
}

async fn read_bounded_request_body(
    mut body: Incoming,
    max_bytes: usize,
    timeout: Duration,
) -> Result<Vec<u8>, (u16, String)> {
    tokio::time::timeout(timeout, async move {
        let mut out = Vec::new();
        while let Some(frame_res) = body.frame().await {
            let frame = frame_res.map_err(|_| (400u16, "Truncated request body".to_string()))?;
            if let Some(data) = frame.data_ref() {
                if out.len().saturating_add(data.len()) > max_bytes {
                    return Err((413, "Request body too large".to_string()));
                }
                out.extend_from_slice(data);
            }
        }
        Ok(out)
    })
    .await
    .map_err(|_| (408u16, "Request body read timed out".to_string()))?
}

fn collect_headers(headers: &http::HeaderMap) -> Vec<(String, String)> {
    let mut out = Vec::with_capacity(headers.len());
    for (k, v) in headers {
        if let Ok(s) = v.to_str() {
            out.push((k.as_str().to_string(), s.to_string()));
        }
    }
    out
}

fn json_error_response(code: u16, message: &str) -> Response<ProxyBoxBody> {
    let payload = json!({ "error": { "message": message, "code": code } });
    let bytes = serde_json::to_vec(&payload).unwrap_or_default();
    let len = bytes.len().to_string();
    let status = StatusCode::from_u16(code).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    Response::builder()
        .status(status)
        .header(
            http::header::CONTENT_TYPE,
            "application/json; charset=utf-8",
        )
        .header(http::header::CONTENT_LENGTH, len)
        .header(http::header::CONNECTION, "close")
        .body(full_bytes_body(Bytes::from(bytes)))
        .unwrap_or_else(|_| Response::new(empty_proxy_body()))
}
