#![forbid(unsafe_code)]
#![allow(clippy::expect_used, clippy::unwrap_used)]

//! Timeout and pre-response graceful-shutdown regression tests for
//! `MeteredLocalProxy` (HIGH-3 & MEDIUM-2).

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use bytes::Bytes;
use chrono::{TimeZone, Utc};
use http_body_util::{BodyExt, Full};
use hyper::{Method, Request, StatusCode};
use hyper_util::rt::TokioIo;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::Notify;
use tpm_core::metered::proxy::{MeteredLocalProxy, ProxyAccountRoute, ProxyOptions};
use tpm_core::schema::metered::MeteredAccountConfig;

fn test_account(id: &str, base_url: &str) -> MeteredAccountConfig {
    MeteredAccountConfig {
        account_id: id.to_string(),
        provider: "openai_compatible".to_string(),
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
        proxy_inject_key: false,
        refresh_minutes: 15,
        allow_unauthenticated_passthrough: true,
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

fn route_map(id: &str, up_port: u16) -> HashMap<String, ProxyAccountRoute> {
    let base = format!("http://127.0.0.1:{up_port}");
    let mut map = HashMap::new();
    map.insert(
        id.to_string(),
        ProxyAccountRoute {
            config: test_account(id, &base),
            upstream_url: base.clone(),
            anthropic_upstream_url: base,
            api_key: None,
        },
    );
    map
}

async fn send_ok_post(port: u16, path: &str) -> StatusCode {
    let stream = TcpStream::connect(("127.0.0.1", port))
        .await
        .expect("connect");
    let (mut sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(stream))
        .await
        .expect("handshake");
    tokio::spawn(async move {
        let _ = conn.await;
    });
    let req = Request::builder()
        .method(Method::POST)
        .uri(path)
        .header("Host", format!("127.0.0.1:{port}"))
        .body(Full::new(Bytes::from_static(b"{}")))
        .expect("req");
    let resp = sender.send_request(req).await.expect("send");
    let st = resp.status();
    let _ = resp.into_body().collect().await;
    st
}

#[tokio::test]
async fn header_read_timeout_closes_slowloris_and_leaves_proxy_healthy() {
    let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
    let up_port = listener.local_addr().expect("addr").port();
    let up_handle = tokio::spawn(async move {
        if let Ok((mut stream, _)) = listener.accept().await {
            let mut buf = [0u8; 1024];
            let _ = stream.read(&mut buf).await;
            let _ = stream
                .write_all(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}")
                .await;
        }
    });

    let mut opts = ProxyOptions::default();
    opts.max_concurrent_requests = 1;
    opts.header_read_timeout = Duration::from_millis(120);
    let proxy = MeteredLocalProxy::start(0, opts.with_test_loopback_upstream())
        .await
        .expect("start");
    proxy.set_routes(route_map("hdr", up_port));

    // Send incomplete HTTP headers and stall.
    let mut slow = TcpStream::connect(("127.0.0.1", proxy.port()))
        .await
        .expect("connect slow");
    slow.write_all(b"GET /p/hdr/v1/models HTTP/1.1\r\nHost: 127.0.0.1\r\n")
        .await
        .expect("write partial hdr");
    let mut resp_buf = Vec::new();
    let read_res = tokio::time::timeout(Duration::from_secs(2), slow.read_to_end(&mut resp_buf))
        .await
        .expect("slowloris must close promptly");
    assert!(read_res.is_ok());

    let st = send_ok_post(proxy.port(), "/p/hdr/v1/chat/completions").await;
    let diag = proxy.diagnostics();
    proxy.shutdown().await.expect("shutdown");
    up_handle.abort();
    assert_eq!(st, StatusCode::OK);
    assert_eq!(diag.active_streams, 0);
}

#[tokio::test]
async fn body_read_timeout_returns_408_and_releases_permit() {
    let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
    let up_port = listener.local_addr().expect("addr").port();
    let up_handle = tokio::spawn(async move {
        if let Ok((mut stream, _)) = listener.accept().await {
            let mut buf = [0u8; 1024];
            let _ = stream.read(&mut buf).await;
            let _ = stream
                .write_all(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}")
                .await;
        }
    });

    let mut opts = ProxyOptions::default();
    opts.max_concurrent_requests = 1;
    opts.body_read_timeout = Duration::from_millis(120);
    let proxy = MeteredLocalProxy::start(0, opts.with_test_loopback_upstream())
        .await
        .expect("start");
    proxy.set_routes(route_map("bdy", up_port));

    let mut slow = TcpStream::connect(("127.0.0.1", proxy.port()))
        .await
        .expect("connect slow body");
    slow.write_all(
        format!(
            "POST /p/bdy/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Length: 1000\r\n\r\nabcde",
            proxy.port()
        )
        .as_bytes(),
    )
    .await
    .expect("write partial body");
    let mut buf = Vec::new();
    let _ = tokio::time::timeout(Duration::from_secs(2), slow.read_to_end(&mut buf))
        .await
        .expect("body timeout must fire");
    let resp_text = String::from_utf8_lossy(&buf);
    assert!(resp_text.starts_with("HTTP/1.1 408 "), "got: {resp_text}");

    // Concurrency permit MUST have been released (max_concurrent_requests = 1).
    let st = send_ok_post(proxy.port(), "/p/bdy/v1/chat/completions").await;
    let diag = proxy.diagnostics();
    proxy.shutdown().await.expect("shutdown");
    up_handle.abort();
    assert_eq!(st, StatusCode::OK);
    assert_eq!(diag.active_streams, 0);
}

#[tokio::test]
async fn upstream_chunk_idle_timeout_aborts_stream_and_releases_resources() {
    let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
    let up_port = listener.local_addr().expect("addr").port();
    let up_handle = tokio::spawn(async move {
        if let Ok((mut stream, _)) = listener.accept().await {
            let mut buf = [0u8; 2048];
            let _ = stream.read(&mut buf).await;
            let _ = stream
                .write_all(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n")
                .await;
            let ev = "event: message_start\r\ndata: {\"type\":\"message_start\",\"message\":{\"model\":\"claude-3-7-sonnet\",\"usage\":{\"input_tokens\":300,\"output_tokens\":0}}}\r\n\r\n";
            let chunk = format!("{:x}\r\n{ev}\r\n", ev.len());
            let _ = stream.write_all(chunk.as_bytes()).await;
            let _ = stream.flush().await;
            // Stall indefinitely past upstream_chunk_idle_timeout.
            tokio::time::sleep(Duration::from_secs(5)).await;
        }
    });

    let events_count = Arc::new(AtomicU64::new(0));
    let events_cb = events_count.clone();
    let mut opts = ProxyOptions::default();
    opts.max_concurrent_requests = 1;
    opts.upstream_chunk_idle_timeout = Duration::from_millis(150);
    opts.event_sink = Some(Arc::new(move |batch| {
        events_cb.fetch_add(batch.len() as u64, Ordering::Relaxed);
        true
    }));
    opts.clock = Some(fixed_clock());
    let proxy = MeteredLocalProxy::start(0, opts.with_test_loopback_upstream())
        .await
        .expect("start");
    proxy.set_routes(route_map("idle", up_port));

    let stream = TcpStream::connect(("127.0.0.1", proxy.port()))
        .await
        .expect("connect");
    let (mut sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(stream))
        .await
        .expect("handshake");
    tokio::spawn(async move {
        let _ = conn.await;
    });
    let req = Request::builder()
        .method(Method::POST)
        .uri("/p/idle/v1/messages")
        .header("Host", format!("127.0.0.1:{}", proxy.port()))
        .body(Full::new(Bytes::from_static(b"{}")))
        .expect("req");
    let resp = sender.send_request(req).await.expect("send");
    let body_res = tokio::time::timeout(Duration::from_secs(2), resp.into_body().collect())
        .await
        .expect("idle timeout must terminate stream");
    assert!(body_res.is_err(), "expected error on idle chunk timeout");

    let diag = proxy.diagnostics();
    proxy.shutdown().await.expect("shutdown");
    up_handle.abort();
    assert!(diag.aborted_streams >= 1);
    assert_eq!(diag.active_streams, 0);
    assert_eq!(events_count.load(Ordering::Relaxed), 0);
}

#[tokio::test]
async fn shutdown_waits_for_pre_response_in_flight_request() {
    let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
    let up_port = listener.local_addr().expect("addr").port();
    let req_received = Arc::new(Notify::new());
    let req_received_cb = req_received.clone();
    let up_handle = tokio::spawn(async move {
        if let Ok((mut stream, _)) = listener.accept().await {
            let mut buf = [0u8; 2048];
            let _ = stream.read(&mut buf).await;
            req_received_cb.notify_waiters();
            // Delay BEFORE sending response headers (tests pre-response in_flight blind spot).
            tokio::time::sleep(Duration::from_millis(220)).await;
            let body = r#"{"model":"gpt-4o","usage":{"prompt_tokens":15,"completion_tokens":7}}"#;
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
                body.len()
            );
            let _ = stream.write_all(resp.as_bytes()).await;
            let _ = stream.flush().await;
        }
    });

    let events_count = Arc::new(AtomicU64::new(0));
    let events_cb = events_count.clone();
    let mut opts = ProxyOptions::default();
    opts.event_sink = Some(Arc::new(move |batch| {
        events_cb.fetch_add(batch.len() as u64, Ordering::Relaxed);
        true
    }));
    opts.clock = Some(fixed_clock());
    let proxy = MeteredLocalProxy::start(0, opts.with_test_loopback_upstream())
        .await
        .expect("start");
    proxy.set_routes(route_map("pre", up_port));
    let port = proxy.port();

    let client =
        tokio::spawn(async move { send_ok_post(port, "/p/pre/v1/chat/completions").await });
    let _ = tokio::time::timeout(Duration::from_secs(2), req_received.notified()).await;
    let shutdown_started = Instant::now();
    proxy.shutdown().await.expect("shutdown");
    let waited = shutdown_started.elapsed();
    let st = client.await.expect("client");
    up_handle.abort();

    assert_eq!(st, StatusCode::OK);
    assert!(
        waited >= Duration::from_millis(180),
        "shutdown returned early before pre-response request finished ({waited:?})"
    );
    assert_eq!(events_count.load(Ordering::Relaxed), 1);
}
