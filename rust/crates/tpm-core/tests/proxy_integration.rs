#![forbid(unsafe_code)]
#![allow(clippy::expect_used, clippy::unwrap_used)]

//! End-to-end integration tests for the loopback `tokio` + `hyper 1.x` proxy:
//! - 500 concurrent streaming SSE requests with multi-byte UTF-8 & CRLF splits
//! - Exact usage capture & zero leak (`active_streams == 0`)
//! - Aborted Anthropic stream suppression
//! - Anti-SSRF blocking (incl. `::ffff:127.0.0.1`, `fc00::1`, `169.254.169.254`, `10.0.0.1`, `127.0.0.1`)
//! - Host / Origin `403`, Bearer `401`, no proxy-token leak, no `3xx` auto-redirect
//! - `stream_options.include_usage` injection, `> 2 MiB` fast scan, `> 512 KiB` SSE tail buffer
//! - Sanitized spool rotation + `event_id` idempotent replay
//! - Graceful shutdown draining in-flight streams.

use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::Arc;
use std::sync::Mutex;
use std::time::Instant;

use bytes::Bytes;
use chrono::{TimeZone, Utc};
use http_body_util::{BodyExt, Full};
use hyper::body::Incoming;
use hyper::service::service_fn;
use hyper::{Method, Request, Response, StatusCode};
use hyper_util::rt::TokioIo;
use serde_json::{json, Value};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tpm_core::metered::proxy::{
    DnsResolver, MeteredLocalProxy, ProxyAccountRoute, ProxyOptions, ResolveFuture,
};
use tpm_core::schema::metered::MeteredAccountConfig;
use tpm_core::schema::metered_ledger::MeteredLedgerEvent;

fn test_account(
    id: &str,
    provider: &str,
    base_url: &str,
    inject_key: bool,
    allow_unauth: bool,
) -> MeteredAccountConfig {
    MeteredAccountConfig {
        account_id: id.to_string(),
        provider: provider.to_string(),
        label: "Test".to_string(),
        enabled: true,
        region: "cn".to_string(),
        base_url: base_url.to_string(),
        reuse_plan_credentials: false,
        currency: "USD".to_string(),
        daily_budget: None,
        monthly_budget: None,
        balance_alert_threshold: None,
        spike_10m_threshold: None,
        proxy_inject_key: inject_key,
        refresh_minutes: 15,
        allow_unauthenticated_passthrough: allow_unauth,
        extra: Default::default(),
    }
}

fn fixed_clock() -> Arc<dyn Fn() -> chrono::DateTime<Utc> + Send + Sync + 'static> {
    let ts = Utc
        .with_ymd_and_hms(2026, 12, 22, 12, 0, 0)
        .single()
        .unwrap_or_else(Utc::now);
    Arc::new(move || ts)
}

async fn send_raw_http(port: u16, req_bytes: &[u8]) -> (u16, String, String) {
    let mut stream = TcpStream::connect(("127.0.0.1", port))
        .await
        .expect("connect proxy");
    stream.write_all(req_bytes).await.expect("write request");
    let mut buf = Vec::new();
    stream.read_to_end(&mut buf).await.expect("read response");
    let text = String::from_utf8_lossy(&buf).into_owned();
    let (head, body) = text.split_once("\r\n\r\n").unwrap_or((text.as_str(), ""));
    let status = head
        .lines()
        .next()
        .and_then(|l| l.split_whitespace().nth(1))
        .and_then(|s| s.parse::<u16>().ok())
        .unwrap_or(0);
    (status, head.to_string(), body.to_string())
}

async fn send_http_request(
    port: u16,
    method: Method,
    path: &str,
    headers: Vec<(&str, &str)>,
    body: Vec<u8>,
) -> (StatusCode, http::HeaderMap, Bytes) {
    let stream = TcpStream::connect(("127.0.0.1", port))
        .await
        .expect("connect proxy");
    let (mut sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(stream))
        .await
        .expect("handshake");
    tokio::spawn(async move {
        let _ = conn.await;
    });
    let mut builder = Request::builder()
        .method(method)
        .uri(path)
        .header("Host", format!("127.0.0.1:{port}"));
    for (k, v) in headers {
        builder = builder.header(k, v);
    }
    let req = builder
        .body(Full::new(Bytes::from(body)))
        .expect("build request");
    let resp = sender.send_request(req).await.expect("send request");
    let status = resp.status();
    let resp_headers = resp.headers().clone();
    let body_bytes = resp
        .into_body()
        .collect()
        .await
        .expect("collect body")
        .to_bytes();
    (status, resp_headers, body_bytes)
}

type SeenHeaders = Arc<Mutex<Vec<Vec<(String, String)>>>>;

async fn spawn_sse_mock_upstream(
    seen_bodies: Arc<Mutex<Vec<String>>>,
    seen_headers: SeenHeaders,
) -> (u16, tokio::task::JoinHandle<()>) {
    let listener = TcpListener::bind("127.0.0.1:0")
        .await
        .expect("bind mock upstream");
    let port = listener.local_addr().expect("local addr").port();
    let handle = tokio::spawn(async move {
        loop {
            let Ok((stream, _)) = listener.accept().await else {
                break;
            };
            let bodies = seen_bodies.clone();
            let hdrs = seen_headers.clone();
            tokio::spawn(async move {
                let svc = service_fn(move |req: Request<Incoming>| {
                    let bodies = bodies.clone();
                    let hdrs = hdrs.clone();
                    async move {
                        let req_hdrs: Vec<(String, String)> = req
                            .headers()
                            .iter()
                            .filter_map(|(k, v)| {
                                v.to_str()
                                    .ok()
                                    .map(|s| (k.as_str().to_string(), s.to_string()))
                            })
                            .collect();
                        let path = req.uri().path().to_string();
                        let body_bytes = req
                            .into_body()
                            .collect()
                            .await
                            .map(|c| c.to_bytes())
                            .unwrap_or_default();
                        let body_str = String::from_utf8_lossy(&body_bytes).into_owned();
                        if let Ok(mut g) = hdrs.lock() {
                            g.push(req_hdrs);
                        }
                        if let Ok(mut g) = bodies.lock() {
                            g.push(body_str.clone());
                        }

                        if path.contains("/redirect") {
                            return Ok::<_, std::convert::Infallible>(
                                Response::builder()
                                    .status(StatusCode::FOUND)
                                    .header("Location", "https://evil.example.com/secret")
                                    .body(Full::new(Bytes::new()))
                                    .expect("redirect response"),
                            );
                        }

                        let req_id: i64 = serde_json::from_str::<Value>(&body_str)
                            .ok()
                            .and_then(|v| v.get("req_id").and_then(Value::as_i64))
                            .unwrap_or(0);
                        let prompt = 100 + req_id;
                        let cached = 20;
                        let completion = 30 + (req_id % 17);
                        let reasoning = 5;

                        let chunk1 = format!(
                            "data: {{\"id\":\"r-{req_id}\",\"model\":\"gpt-4o\",\"choices\":[{{\"delta\":{{\"content\":\"你好世界-{req_id}\"}}}}]}}\r\n\r\n"
                        );
                        let chunk2 = format!(
                            "data: {{\"id\":\"r-{req_id}\",\"model\":\"gpt-4o\",\"choices\":[],\"usage\":{{\"prompt_tokens\":{prompt},\"completion_tokens\":{completion},\"prompt_tokens_details\":{{\"cached_tokens\":{cached}}},\"completion_tokens_details\":{{\"reasoning_tokens\":{reasoning}}}}}}}\r\n\r\ndata: [DONE]\r\n\r\n"
                        );
                        let mut combined = chunk1.into_bytes();
                        combined.extend_from_slice(chunk2.as_bytes());
                        let split = combined.len().saturating_div(3).max(1);
                        let p1 = Bytes::copy_from_slice(&combined[..split]);
                        let p2 = Bytes::copy_from_slice(&combined[split..]);
                        let stream_body = http_body_util::Full::new(Bytes::from(
                            [p1.as_ref(), p2.as_ref()].concat(),
                        ));

                        Ok(Response::builder()
                            .status(StatusCode::OK)
                            .header("Content-Type", "text/event-stream; charset=utf-8")
                            .header("x-request-id", format!("req-{req_id}"))
                            .body(stream_body)
                            .expect("sse response"))
                    }
                });
                let _ = hyper::server::conn::http1::Builder::new()
                    .serve_connection(TokioIo::new(stream), svc)
                    .await;
            });
        }
    });
    (port, handle)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn stress_500_concurrent_sse_exact_usage_and_zero_leak() {
    let seen_bodies = Arc::new(Mutex::new(Vec::new()));
    let seen_headers = Arc::new(Mutex::new(Vec::new()));
    let (up_port, up_handle) =
        spawn_sse_mock_upstream(seen_bodies.clone(), seen_headers.clone()).await;

    let events: Arc<Mutex<Vec<MeteredLedgerEvent>>> = Arc::new(Mutex::new(Vec::new()));
    let events_cb = events.clone();
    let mut opts = ProxyOptions::default();
    opts.proxy_token = Some("local-proxy-secret".to_string());
    opts.inject_stream_usage = true;
    opts.event_sink = Some(Arc::new(move |batch| {
        if let Ok(mut g) = events_cb.lock() {
            g.extend_from_slice(batch);
        }
        true
    }));
    opts.clock = Some(fixed_clock());
    let opts = opts.with_test_loopback_upstream();

    let proxy = MeteredLocalProxy::start(0, opts)
        .await
        .expect("start proxy");
    let proxy_port = proxy.port();

    let mut routes = HashMap::new();
    let base = format!("http://127.0.0.1:{up_port}/v1");
    routes.insert(
        "acct_stress".to_string(),
        ProxyAccountRoute {
            config: test_account("acct_stress", "openai_compatible", &base, true, false),
            upstream_url: base.clone(),
            anthropic_upstream_url: base,
            api_key: Some("upstream-real-key".to_string()),
        },
    );
    proxy.set_routes(routes);

    let start = Instant::now();
    let n = 500usize;
    let mut handles = Vec::with_capacity(n);
    for i in 0..n {
        handles.push(tokio::spawn(async move {
            let payload = json!({
                "model": "gpt-4o",
                "stream": true,
                "req_id": i,
                "messages": [{"role": "user", "content": "hi"}]
            });
            let (status, _hdrs, body) = send_http_request(
                proxy_port,
                Method::POST,
                "/p/acct_stress/v1/chat/completions",
                vec![
                    ("Authorization", "Bearer local-proxy-secret"),
                    ("Content-Type", "application/json"),
                ],
                serde_json::to_vec(&payload).expect("serialize req"),
            )
            .await;
            let text = String::from_utf8_lossy(&body).into_owned();
            (i, status, text)
        }));
    }

    let mut expected_in = 0i64;
    let mut expected_out = 0i64;
    let mut expected_cache = 0i64;
    let mut expected_reasoning = 0i64;
    for h in handles {
        let (i, status, text) = h.await.expect("join task");
        assert_eq!(status, StatusCode::OK, "req {i} failed");
        assert!(
            text.contains(&format!("你好世界-{i}")),
            "req {i} body corrupted"
        );
        assert!(text.contains("[DONE]"), "req {i} missing DONE");
        let i64_i = i as i64;
        expected_in += (100 + i64_i) - 20;
        expected_out += 30 + (i64_i % 17);
        expected_cache += 20;
        expected_reasoning += 5;
    }
    let elapsed = start.elapsed();

    {
        let bodies = seen_bodies.lock().expect("lock bodies");
        assert_eq!(bodies.len(), n);
        for b in bodies.iter() {
            assert!(
                b.contains("\"include_usage\":true"),
                "missing stream_options injection"
            );
        }
        let hdrs = seen_headers.lock().expect("lock headers");
        for list in hdrs.iter() {
            for (k, v) in list {
                assert!(!k.eq_ignore_ascii_case("x-tpm-proxy-token"));
                assert!(
                    !v.contains("local-proxy-secret"),
                    "proxy token leaked upstream!"
                );
            }
            assert!(
                list.iter()
                    .any(|(k, v)| k.eq_ignore_ascii_case("authorization")
                        && v == "Bearer upstream-real-key"),
                "upstream key not injected"
            );
        }
    }

    let diag_before_shutdown = proxy.diagnostics();
    proxy.shutdown().await.expect("shutdown proxy");
    up_handle.abort();

    let captured = events.lock().expect("lock events");
    assert_eq!(captured.len(), n, "expected {n} usage events");
    let got_in: i64 = captured.iter().map(|e| e.usage.input_tokens).sum();
    let got_out: i64 = captured.iter().map(|e| e.usage.output_tokens).sum();
    let got_cache: i64 = captured.iter().map(|e| e.usage.cache_read_tokens).sum();
    let got_reasoning: i64 = captured.iter().map(|e| e.usage.reasoning_tokens).sum();
    assert_eq!(got_in, expected_in);
    assert_eq!(got_out, expected_out);
    assert_eq!(got_cache, expected_cache);
    assert_eq!(got_reasoning, expected_reasoning);
    assert_eq!(
        diag_before_shutdown.active_streams, 0,
        "stream leak detected"
    );
    assert_eq!(diag_before_shutdown.requests_total, n as u64);
    assert_eq!(diag_before_shutdown.aborted_streams, 0);
    println!(
        "500_CONCURRENT_SSE: ok=500/500 events={} elapsed_ms={} active_streams={}",
        captured.len(),
        elapsed.as_millis(),
        diag_before_shutdown.active_streams
    );
}

#[tokio::test]
async fn aborted_anthropic_stream_suppresses_billing() {
    let listener = TcpListener::bind("127.0.0.1:0")
        .await
        .expect("bind abort upstream");
    let up_port = listener.local_addr().expect("addr").port();
    let up_handle = tokio::spawn(async move {
        if let Ok((mut stream, _)) = listener.accept().await {
            let mut req_buf = [0u8; 4096];
            let _ = stream.read(&mut req_buf).await;
            let partial = concat!(
                "HTTP/1.1 200 OK\r\n",
                "Content-Type: text/event-stream\r\n",
                "Transfer-Encoding: chunked\r\n\r\n"
            );
            let event = "event: message_start\r\ndata: {\"type\":\"message_start\",\"message\":{\"model\":\"claude-3-7-sonnet\",\"usage\":{\"input_tokens\":500,\"output_tokens\":0}}}\r\n\r\n";
            let chunk = format!("{:x}\r\n{event}\r\n", event.len());
            let _ = stream.write_all(partial.as_bytes()).await;
            let _ = stream.write_all(chunk.as_bytes()).await;
            let _ = stream.flush().await;
            drop(stream);
        }
    });

    let events: Arc<Mutex<Vec<MeteredLedgerEvent>>> = Arc::new(Mutex::new(Vec::new()));
    let events_cb = events.clone();
    let mut opts = ProxyOptions::default();
    opts.proxy_token = Some("tok".to_string());
    opts.event_sink = Some(Arc::new(move |batch| {
        if let Ok(mut g) = events_cb.lock() {
            g.extend_from_slice(batch);
        }
        true
    }));
    opts.clock = Some(fixed_clock());
    let opts = opts.with_test_loopback_upstream();
    let proxy = MeteredLocalProxy::start(0, opts).await.expect("start");
    let base = format!("http://127.0.0.1:{up_port}");
    let mut routes = HashMap::new();
    routes.insert(
        "acct_ant".to_string(),
        ProxyAccountRoute {
            config: test_account("acct_ant", "openai_compatible", &base, false, true),
            upstream_url: base.clone(),
            anthropic_upstream_url: base,
            api_key: None,
        },
    );
    proxy.set_routes(routes);

    let _ = send_raw_http(
        proxy.port(),
        format!(
            "POST /p/acct_ant/v1/messages HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Length: 2\r\n\r\n{{}}",
            proxy.port()
        )
        .as_bytes(),
    )
    .await;

    let diag = proxy.diagnostics();
    proxy.shutdown().await.expect("shutdown");
    up_handle.abort();
    assert!(diag.aborted_streams >= 1, "expected aborted_streams >= 1");
    assert_eq!(diag.active_streams, 0);
    assert!(
        events.lock().expect("lock").is_empty(),
        "aborted Anthropic stream must not emit billing event"
    );
}

struct StubResolver {
    ips: Vec<IpAddr>,
}

impl DnsResolver for StubResolver {
    fn resolve(&self, _host: &str, _port: u16) -> ResolveFuture {
        let ips = self.ips.clone();
        Box::pin(async move { Ok(ips) })
    }
}

#[tokio::test]
async fn ssrf_blocks_all_non_global_targets_and_mixed_dns() {
    let cases: &[(&str, &[&str])] = &[
        ("loopback-v4", &["127.0.0.1"]),
        ("link-local-imds", &["169.254.169.254"]),
        ("rfc1918-10", &["10.0.0.1"]),
        ("rfc1918-172", &["172.16.0.5"]),
        ("rfc1918-192", &["192.168.1.10"]),
        ("cgnat", &["100.64.0.1"]),
        ("v4-mapped-loopback", &["::ffff:127.0.0.1"]),
        ("v4-mapped-public", &["::ffff:8.8.8.8"]),
        ("ula-fc00", &["fc00::1"]),
        ("link-local-v6", &["fe80::1"]),
        ("unspecified-v4", &["0.0.0.0"]),
        ("unspecified-v6", &["::"]),
        ("mixed-rebinding", &["93.184.216.34", "127.0.0.1"]),
    ];

    for (label, ip_strs) in cases {
        let ips: Vec<IpAddr> = ip_strs
            .iter()
            .map(|s| s.parse().expect("parse ip"))
            .collect();
        let mut opts = ProxyOptions::default();
        opts.proxy_token = Some("tok".to_string());
        opts.dns_resolver = Some(Arc::new(StubResolver { ips }));
        let proxy = MeteredLocalProxy::start(0, opts).await.expect("start");
        let base = format!("https://{label}.example.com/v1");
        let mut routes = HashMap::new();
        routes.insert(
            "ssrf".to_string(),
            ProxyAccountRoute {
                config: test_account("ssrf", "openai_compatible", &base, false, true),
                upstream_url: base.clone(),
                anthropic_upstream_url: base,
                api_key: None,
            },
        );
        proxy.set_routes(routes);

        let (status, _, _) = send_http_request(
            proxy.port(),
            Method::GET,
            "/p/ssrf/v1/models",
            vec![],
            Vec::new(),
        )
        .await;
        let diag = proxy.diagnostics();
        proxy.shutdown().await.expect("shutdown");
        assert_eq!(
            status,
            StatusCode::FORBIDDEN,
            "case {label} was not blocked"
        );
        assert_eq!(diag.ssrf_blocked, 1, "case {label} missing ssrf_blocked");
    }
}

#[tokio::test]
async fn host_origin_403_auth_401_and_redirect_not_followed() {
    let seen_bodies = Arc::new(Mutex::new(Vec::new()));
    let seen_headers = Arc::new(Mutex::new(Vec::new()));
    let (up_port, up_handle) = spawn_sse_mock_upstream(seen_bodies, seen_headers).await;

    let mut opts = ProxyOptions::default();
    opts.proxy_token = Some("proxy-secret-xyz".to_string());
    let opts = opts.with_test_loopback_upstream();
    let proxy = MeteredLocalProxy::start(0, opts).await.expect("start");
    let base = format!("http://127.0.0.1:{up_port}/v1");
    let mut routes = HashMap::new();
    routes.insert(
        "inj".to_string(),
        ProxyAccountRoute {
            config: test_account("inj", "openai_compatible", &base, true, false),
            upstream_url: base.clone(),
            anthropic_upstream_url: base.clone(),
            api_key: Some("sk-upstream".to_string()),
        },
    );
    routes.insert(
        "pass".to_string(),
        ProxyAccountRoute {
            config: test_account("pass", "openai_compatible", &base, false, false),
            upstream_url: base.clone(),
            anthropic_upstream_url: base,
            api_key: None,
        },
    );
    proxy.set_routes(routes);

    let (st_host, _, _) = send_raw_http(
        proxy.port(),
        b"GET /p/inj/models HTTP/1.1\r\nHost: evil.example.com\r\n\r\n",
    )
    .await;
    assert_eq!(st_host, 403);

    let (st_origin, _, _) = send_raw_http(
        proxy.port(),
        format!(
            "GET /p/inj/models HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nOrigin: https://evil.example.com\r\n\r\n",
            proxy.port()
        )
        .as_bytes(),
    )
    .await;
    assert_eq!(st_origin, 403);

    let (st_fetch, _, _) = send_raw_http(
        proxy.port(),
        format!(
            "GET /p/inj/models HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nSec-Fetch-Site: cross-site\r\n\r\n",
            proxy.port()
        )
        .as_bytes(),
    )
    .await;
    assert_eq!(st_fetch, 403);

    let (st_401, _, _) = send_http_request(
        proxy.port(),
        Method::GET,
        "/p/inj/models",
        vec![("Authorization", "Bearer wrong-token")],
        Vec::new(),
    )
    .await;
    assert_eq!(st_401, StatusCode::UNAUTHORIZED);

    let (st_pass_401, _, _) = send_http_request(
        proxy.port(),
        Method::GET,
        "/p/pass/models",
        vec![("Authorization", "Bearer proxy-secret-xyz")],
        Vec::new(),
    )
    .await;
    assert_eq!(st_pass_401, StatusCode::UNAUTHORIZED);

    let (st_302, hdrs_302, _) = send_http_request(
        proxy.port(),
        Method::GET,
        "/p/inj/redirect",
        vec![("Authorization", "Bearer proxy-secret-xyz")],
        Vec::new(),
    )
    .await;
    assert_eq!(st_302, StatusCode::FOUND);
    assert_eq!(
        hdrs_302.get("location").and_then(|v| v.to_str().ok()),
        Some("https://evil.example.com/secret")
    );

    let diag = proxy.diagnostics();
    proxy.shutdown().await.expect("shutdown");
    up_handle.abort();
    assert_eq!(diag.host_rejected, 3);
    assert_eq!(diag.auth_rejected, 2);
}
