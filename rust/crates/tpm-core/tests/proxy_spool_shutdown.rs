#![forbid(unsafe_code)]
#![allow(clippy::expect_used, clippy::unwrap_used)]
use bytes::Bytes;
use chrono::{TimeZone, Utc};
use http_body_util::{BodyExt, Full};
use hyper::{Method, Request, StatusCode};
use hyper_util::rt::TokioIo;
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::mpsc;
use tpm_core::metered::proxy::{
    EventSpool, MeteredLocalProxy, ProxyAccountRoute, ProxyOptions, SseUsageAccumulator,
};
use tpm_core::schema::metered::MeteredAccountConfig;
use tpm_core::schema::metered_ledger::{MeteredLedgerEvent, TokenUsageBreakdown};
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
async fn send_post(port: u16, path: &str, body: Vec<u8>) -> StatusCode {
    let stream = TcpStream::connect(("127.0.0.1", port))
        .await
        .expect("connect");
    let (mut sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(stream))
        .await
        .expect("hs");
    tokio::spawn(async move {
        let _ = conn.await;
    });
    let req = Request::builder()
        .method(Method::POST)
        .uri(path)
        .header("Host", format!("127.0.0.1:{port}"))
        .body(Full::new(Bytes::from(body)))
        .expect("req");
    let resp = sender.send_request(req).await.expect("send");
    let st = resp.status();
    let _ = resp.into_body().collect().await;
    st
}
#[tokio::test]
async fn spool_rotation_sanitized_and_idempotent_replay() {
    let tmp = std::env::temp_dir().join(format!("tpm-spool-test-{}", uuid::Uuid::new_v4()));
    let spool = EventSpool::with_max_bytes(Some(tmp.clone()), 1800);

    for i in 0..5 {
        let ev = MeteredLedgerEvent {
            v: 1,
            id: format!("px-dup-{i}"),
            t: "2026-12-22T12:00:00Z".to_string(),
            account_id: "acct1".to_string(),
            provider: "deepseek".to_string(),
            model: "deepseek-chat".to_string(),
            usage: TokenUsageBreakdown {
                input_tokens: 100 + i,
                output_tokens: 50,
                requests: 1,
                reasoning_included_in_output: Some(true),
                ..Default::default()
            },
            estimated_cost: Some("0.001".to_string()),
            cache_saved_cost: Some("0".to_string()),
            currency: "CNY".to_string(),
            pricing_rule_id: None,
            status_code: 200,
            latency_ms: 42,
            source: "local_proxy".to_string(),
            rid: Some(format!("rid-{i}")),
            host: None,
            extra: Default::default(),
        };
        assert!(spool.spool_event(&ev));
        assert!(spool.spool_event(&ev));
    }
    assert!(tmp.join("events.log").exists());
    assert!(
        tmp.join("events.log.1").exists(),
        "rotation should create events.log.1"
    );
    let raw = std::fs::read_to_string(tmp.join("events.log")).expect("read spool");
    assert!(!raw.contains("messages") && !raw.contains("prompt_text"));

    let delivered: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
    let delivered_cb = delivered.clone();
    let sink: tpm_core::metered::proxy::EventBatchSink = Arc::new(move |batch| {
        if let Ok(mut g) = delivered_cb.lock() {
            for ev in batch {
                g.push(ev.id.clone());
            }
        }
        true
    });
    let replayed = spool.replay_with_sink(&sink);
    assert_eq!(replayed, 5);
    let ids: HashSet<String> = delivered.lock().expect("lock").iter().cloned().collect();
    assert_eq!(ids.len(), 5);
    assert!(!spool.has_spooled_files());
    let _ = std::fs::remove_dir_all(&tmp);
}

#[tokio::test]
async fn oversized_sse_line_uses_bounded_64k_tail_buffer() {
    let mut acc = SseUsageAccumulator::new(None);
    let prefix = b"data: {\"id\":\"huge\",\"content\":\"";
    acc.feed_bytes(prefix);
    let filler = vec![b'x'; 600 * 1024];
    acc.feed_bytes(&filler);
    let tail = b"\",\"model\":\"big-model\",\"usage\":{\"prompt_tokens\":1000,\"completion_tokens\":250}}\n";
    acc.feed_bytes(tail);
    let (model, usage) = acc.finish(false);
    assert_eq!(model.as_deref(), Some("big-model"));
    let u = usage.expect("expected usage from 64 KiB tail");
    assert_eq!(u.input_tokens, 1000);
    assert_eq!(u.output_tokens, 250);
}

#[tokio::test]
async fn graceful_shutdown_drains_in_flight_stream() {
    let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
    let up_port = listener.local_addr().expect("addr").port();
    let (started_tx, mut started_rx) = mpsc::channel::<()>(1);
    let up_handle = tokio::spawn(async move {
        if let Ok((mut stream, _)) = listener.accept().await {
            let mut buf = [0u8; 2048];
            let _ = stream.read(&mut buf).await;
            let _ = started_tx.send(()).await;
            let _ = stream
                .write_all(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n")
                .await;
            tokio::time::sleep(Duration::from_millis(150)).await;
            let ev = "data: {\"model\":\"gpt-4o\",\"usage\":{\"prompt_tokens\":10,\"completion_tokens\":5}}\n\n";
            let chunk = format!("{:x}\r\n{ev}\r\n0\r\n\r\n", ev.len());
            let _ = stream.write_all(chunk.as_bytes()).await;
            let _ = stream.flush().await;
        }
    });

    let count = Arc::new(AtomicU64::new(0));
    let count_cb = count.clone();
    let mut opts = ProxyOptions::default();
    opts.event_sink = Some(Arc::new(move |batch| {
        count_cb.fetch_add(batch.len() as u64, Ordering::Relaxed);
        true
    }));
    opts.clock = Some(fixed_clock());
    let opts = opts.with_test_loopback_upstream();
    let proxy = MeteredLocalProxy::start(0, opts).await.expect("start");
    let base = format!("http://127.0.0.1:{up_port}");
    let mut routes = HashMap::new();
    routes.insert(
        "slow".to_string(),
        ProxyAccountRoute {
            config: test_account("slow", &base),
            upstream_url: base.clone(),
            anthropic_upstream_url: base,
            api_key: None,
        },
    );
    proxy.set_routes(routes);
    let port = proxy.port();

    let client_task = tokio::spawn(async move {
        send_post(port, "/p/slow/v1/chat/completions", b"{}".to_vec()).await
    });

    let _ = tokio::time::timeout(Duration::from_secs(2), started_rx.recv()).await;
    proxy.shutdown().await.expect("graceful shutdown");
    let status = client_task.await.expect("client task");
    up_handle.abort();
    assert_eq!(status, StatusCode::OK);
    assert_eq!(count.load(Ordering::Relaxed), 1);
}

#[tokio::test(flavor = "current_thread")]
async fn current_thread_slow_sink_does_not_starve_concurrent_request() {
    let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
    let up_port = listener.local_addr().expect("addr").port();
    let up_handle = tokio::spawn(async move {
        for _ in 0..2 {
            if let Ok((mut stream, _)) = listener.accept().await {
                let mut buf = [0u8; 2048];
                let _ = stream.read(&mut buf).await;
                let body =
                    r#"{"model":"gpt-4o","usage":{"prompt_tokens":10,"completion_tokens":5}}"#;
                let resp = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
                let _ = stream.write_all(resp.as_bytes()).await;
                let _ = stream.flush().await;
            }
        }
    });

    let sink_entered = Arc::new(tokio::sync::Notify::new());
    let sink_entered_cb = sink_entered.clone();
    let first_call = Arc::new(std::sync::atomic::AtomicBool::new(true));
    let first_call_cb = first_call.clone();
    let total_events = Arc::new(AtomicU64::new(0));
    let total_cb = total_events.clone();

    let mut opts = ProxyOptions::default();
    opts.event_sink = Some(Arc::new(move |batch| {
        if first_call_cb.swap(false, Ordering::AcqRel) {
            sink_entered_cb.notify_one();
            std::thread::sleep(Duration::from_millis(250));
        }
        total_cb.fetch_add(batch.len() as u64, Ordering::Release);
        true
    }));
    opts.clock = Some(fixed_clock());
    let opts = opts.with_test_loopback_upstream();
    let proxy = MeteredLocalProxy::start(0, opts).await.expect("start");
    let base = format!("http://127.0.0.1:{up_port}");
    let mut routes = HashMap::new();
    routes.insert(
        "fast".to_string(),
        ProxyAccountRoute {
            config: test_account("fast", &base),
            upstream_url: base.clone(),
            anthropic_upstream_url: base,
            api_key: None,
        },
    );
    proxy.set_routes(routes);
    let port = proxy.port();

    let st1 = send_post(port, "/p/fast/v1/chat/completions", b"{}".to_vec()).await;
    assert_eq!(st1, StatusCode::OK);
    tokio::time::timeout(Duration::from_secs(2), sink_entered.notified())
        .await
        .expect("sink should enter blocking sleep");

    let t0 = std::time::Instant::now();
    let st2 = send_post(port, "/p/fast/v1/chat/completions", b"{}".to_vec()).await;
    let elapsed = t0.elapsed();
    assert_eq!(st2, StatusCode::OK);
    assert!(
        elapsed < Duration::from_millis(100),
        "current_thread reactor starved by slow sink: {elapsed:?}"
    );

    proxy.shutdown().await.expect("shutdown");
    up_handle.abort();
    assert_eq!(total_events.load(Ordering::Acquire), 2);
}
