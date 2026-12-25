#![forbid(unsafe_code)]

//! Loopback `127.0.0.1` `tokio` + `hyper 1.x` zero-copy streaming HTTP/SSE
//! proxy with native Windows TLS (`schannel` via `tokio-native-tls`),
//! DNS-pinned Anti-SSRF transport, graceful shutdown, and atomic diagnostics.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, RwLock};
use std::time::{Duration, Instant};

use chrono::{DateTime, Utc};
use hyper::service::service_fn;
use hyper_util::rt::{TokioIo, TokioTimer};
use tokio::net::TcpListener;
use tokio::sync::{mpsc, watch, Notify, Semaphore};
use tokio::task::JoinHandle;

use crate::error::{CoreError, CoreResult};
use crate::metered::pricing::PriceRule;
use crate::metered::proxy::router::{resolve_account_upstream_url, ProxyAccountRoute};
use crate::metered::proxy::spool::{EventBatchSink, EventSpool, MAX_EVENT_QUEUE_SIZE};
use crate::metered::proxy::ssrf::{DnsResolver, SystemDnsResolver, TtlDnsCache};
use crate::metered::proxy::upstream::handle_request;
use crate::schema::metered::MeteredAccountConfig;
use crate::schema::metered_ledger::MeteredLedgerEvent;

pub const PROXY_BIND_HOST: &str = "127.0.0.1";
pub const DEFAULT_MAX_CONCURRENT_REQUESTS: usize = 1024;
const PROXY_BIND_ATTEMPTS: usize = 3;
const PROXY_BIND_RETRY_DELAY: Duration = Duration::from_millis(200);
const SHUTDOWN_DRAIN_TIMEOUT: Duration = Duration::from_secs(5);
const WRITER_BATCH_LIMIT: usize = 64;

/// Atomic runtime diagnostics counters for the local loopback proxy.
#[derive(Debug, Default)]
pub struct ProxyDiagnostics {
    pub active_streams: AtomicU64,
    pub requests_total: AtomicU64,
    pub aborted_streams: AtomicU64,
    pub auth_rejected: AtomicU64,
    pub host_rejected: AtomicU64,
    pub ssrf_blocked: AtomicU64,
    pub spooled_events: AtomicU64,
    pub replayed_events: AtomicU64,
    pub dropped_events: AtomicU64,
    pub upstream_401: AtomicU64,
    pub parse_miss: AtomicU64,
    pub unstripped_encoding: AtomicU64,
}

/// Snapshot of [`ProxyDiagnostics`] values.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct ProxyDiagnosticsSnapshot {
    pub active_streams: u64,
    pub requests_total: u64,
    pub aborted_streams: u64,
    pub auth_rejected: u64,
    pub host_rejected: u64,
    pub ssrf_blocked: u64,
    pub spooled_events: u64,
    pub replayed_events: u64,
    pub dropped_events: u64,
    pub upstream_401: u64,
    pub parse_miss: u64,
    pub unstripped_encoding: u64,
}

impl ProxyDiagnostics {
    pub fn snapshot(&self) -> ProxyDiagnosticsSnapshot {
        ProxyDiagnosticsSnapshot {
            active_streams: self.active_streams.load(Ordering::Acquire),
            requests_total: self.requests_total.load(Ordering::Acquire),
            aborted_streams: self.aborted_streams.load(Ordering::Acquire),
            auth_rejected: self.auth_rejected.load(Ordering::Acquire),
            host_rejected: self.host_rejected.load(Ordering::Acquire),
            ssrf_blocked: self.ssrf_blocked.load(Ordering::Acquire),
            spooled_events: self.spooled_events.load(Ordering::Acquire),
            replayed_events: self.replayed_events.load(Ordering::Acquire),
            dropped_events: self.dropped_events.load(Ordering::Acquire),
            upstream_401: self.upstream_401.load(Ordering::Acquire),
            parse_miss: self.parse_miss.load(Ordering::Acquire),
            unstripped_encoding: self.unstripped_encoding.load(Ordering::Acquire),
        }
    }
}

/// Default HTTP/1 header read timeout for slowloris protection.
pub const DEFAULT_HEADER_READ_TIMEOUT: Duration = Duration::from_secs(60);
/// Default request body read timeout.
pub const DEFAULT_BODY_READ_TIMEOUT: Duration = Duration::from_secs(60);
/// Default upstream SSE/body idle chunk timeout (parity with Python 300s).
pub const DEFAULT_UPSTREAM_CHUNK_IDLE_TIMEOUT: Duration = Duration::from_secs(300);

/// Configuration options for [`MeteredLocalProxy`].
pub struct ProxyOptions {
    pub proxy_token: Option<String>,
    pub inject_stream_usage: bool,
    pub respect_env_proxy: bool,
    pub max_concurrent_requests: usize,
    pub header_read_timeout: Duration,
    pub body_read_timeout: Duration,
    pub upstream_chunk_idle_timeout: Duration,
    pub spool_dir: Option<PathBuf>,
    pub event_sink: Option<EventBatchSink>,
    pub pricing_overrides: Vec<PriceRule>,
    pub dns_resolver: Option<Arc<dyn DnsResolver>>,
    pub clock: Option<Arc<dyn Fn() -> DateTime<Utc> + Send + Sync + 'static>>,
    /// Explicit test-only seam allowing loopback/HTTP mock upstream servers.
    /// Always `false` in production.
    allow_test_loopback_upstream: bool,
}

impl Default for ProxyOptions {
    fn default() -> Self {
        Self {
            proxy_token: None,
            inject_stream_usage: true,
            respect_env_proxy: true,
            max_concurrent_requests: DEFAULT_MAX_CONCURRENT_REQUESTS,
            header_read_timeout: DEFAULT_HEADER_READ_TIMEOUT,
            body_read_timeout: DEFAULT_BODY_READ_TIMEOUT,
            upstream_chunk_idle_timeout: DEFAULT_UPSTREAM_CHUNK_IDLE_TIMEOUT,
            spool_dir: None,
            event_sink: None,
            pricing_overrides: Vec::new(),
            dns_resolver: None,
            clock: None,
            allow_test_loopback_upstream: false,
        }
    }
}

impl ProxyOptions {
    /// Explicitly opt in to loopback / plain HTTP mock upstream routing for
    /// automated integration tests only. Never enable in production.
    pub fn with_test_loopback_upstream(mut self) -> Self {
        self.allow_test_loopback_upstream = true;
        self
    }
}

pub(crate) struct ProxySharedState {
    pub(crate) routes: RwLock<HashMap<String, ProxyAccountRoute>>,
    pub(crate) proxy_token: RwLock<Option<String>>,
    pub(crate) inject_stream_usage: AtomicBool,
    pub(crate) respect_env_proxy: AtomicBool,
    pub(crate) pricing_overrides: RwLock<Vec<PriceRule>>,
    pub(crate) diag: Arc<ProxyDiagnostics>,
    pub(crate) request_sem: Arc<Semaphore>,
    pub(crate) in_flight: Arc<AtomicU64>,
    pub(crate) drain_notify: Arc<Notify>,
    pub(crate) header_read_timeout: Duration,
    pub(crate) body_read_timeout: Duration,
    pub(crate) upstream_chunk_idle_timeout: Duration,
    pub(crate) dns_resolver: Arc<dyn DnsResolver>,
    pub(crate) dns_cache: TtlDnsCache,
    pub(crate) tls_connector: Option<tokio_native_tls::TlsConnector>,
    pub(crate) event_tx: mpsc::Sender<MeteredLedgerEvent>,
    pub(crate) spool: EventSpool,
    pub(crate) clock: Arc<dyn Fn() -> DateTime<Utc> + Send + Sync + 'static>,
    pub(crate) allow_test_loopback_upstream: bool,
}

/// Running `127.0.0.1` loopback HTTP/SSE metering proxy server.
pub struct MeteredLocalProxy {
    port: u16,
    state: Arc<ProxySharedState>,
    shutdown_tx: watch::Sender<bool>,
    accept_task: Option<JoinHandle<()>>,
    writer_task: Option<JoinHandle<()>>,
}

impl MeteredLocalProxy {
    /// Bind `127.0.0.1:<port>` (pass `0` for ephemeral port) and start serving.
    pub async fn start(port: u16, options: ProxyOptions) -> CoreResult<Self> {
        if port != 0 && port < 1024 {
            return Err(CoreError::Validation(
                "本地代理端口必须在 1024–65535 之间或为 0".to_string(),
            ));
        }
        let listener = bind_loopback_with_retry(port).await?;
        let actual_port = listener.local_addr()?.port();

        let tls_connector = native_tls::TlsConnector::new()
            .map(tokio_native_tls::TlsConnector::from)
            .map_err(|e| {
                CoreError::Io(std::io::Error::other(format!(
                    "TLS connector init failed: {e}"
                )))
            })?;

        let diag = Arc::new(ProxyDiagnostics::default());
        let spool = EventSpool::new(options.spool_dir);
        let sink: EventBatchSink = options.event_sink.unwrap_or_else(|| Arc::new(|_| true));
        let (event_tx, event_rx) = mpsc::channel::<MeteredLedgerEvent>(MAX_EVENT_QUEUE_SIZE);

        let writer_task = tokio::spawn(run_event_writer(
            event_rx,
            sink,
            spool.clone(),
            diag.clone(),
        ));

        let clock: Arc<dyn Fn() -> DateTime<Utc> + Send + Sync + 'static> =
            options.clock.unwrap_or_else(|| Arc::new(Utc::now));
        let dns_resolver: Arc<dyn DnsResolver> = options
            .dns_resolver
            .unwrap_or_else(|| Arc::new(SystemDnsResolver));

        let state = Arc::new(ProxySharedState {
            routes: RwLock::new(HashMap::new()),
            proxy_token: RwLock::new(normalize_opt_token(options.proxy_token)),
            inject_stream_usage: AtomicBool::new(options.inject_stream_usage),
            respect_env_proxy: AtomicBool::new(options.respect_env_proxy),
            pricing_overrides: RwLock::new(options.pricing_overrides),
            diag,
            request_sem: Arc::new(Semaphore::new(options.max_concurrent_requests.max(1))),
            in_flight: Arc::new(AtomicU64::new(0)),
            drain_notify: Arc::new(Notify::new()),
            header_read_timeout: options.header_read_timeout,
            body_read_timeout: options.body_read_timeout,
            upstream_chunk_idle_timeout: options.upstream_chunk_idle_timeout,
            dns_resolver,
            dns_cache: TtlDnsCache::default(),
            tls_connector: Some(tls_connector),
            event_tx,
            spool,
            clock,
            allow_test_loopback_upstream: options.allow_test_loopback_upstream,
        });

        let (shutdown_tx, shutdown_rx) = watch::channel(false);
        let accept_task = tokio::spawn(run_accept_loop(listener, state.clone(), shutdown_rx));

        Ok(Self {
            port: actual_port,
            state,
            shutdown_tx,
            accept_task: Some(accept_task),
            writer_task: Some(writer_task),
        })
    }

    pub fn port(&self) -> u16 {
        self.port
    }

    pub fn diagnostics(&self) -> ProxyDiagnosticsSnapshot {
        self.state.diag.snapshot()
    }

    pub fn diagnostics_arc(&self) -> Arc<ProxyDiagnostics> {
        self.state.diag.clone()
    }

    pub fn set_proxy_token(&self, token: Option<String>) {
        if let Ok(mut guard) = self.state.proxy_token.write() {
            *guard = normalize_opt_token(token);
        }
    }

    pub fn set_inject_stream_usage(&self, enabled: bool) {
        self.state
            .inject_stream_usage
            .store(enabled, Ordering::Release);
    }

    pub fn set_respect_env_proxy(&self, enabled: bool) {
        self.state
            .respect_env_proxy
            .store(enabled, Ordering::Release);
    }

    pub fn set_pricing_overrides(&self, rules: Vec<PriceRule>) {
        if let Ok(mut guard) = self.state.pricing_overrides.write() {
            *guard = rules;
        }
    }

    pub fn set_routes(&self, routes: HashMap<String, ProxyAccountRoute>) {
        if let Ok(mut guard) = self.state.routes.write() {
            *guard = routes;
        }
    }

    /// Resolve and install routes from enabled metered account configs.
    pub fn update_routes(
        &self,
        accounts: &[MeteredAccountConfig],
        secrets: &HashMap<String, Option<String>>,
    ) {
        let mut routes = HashMap::new();
        for acct in accounts {
            if !acct.enabled {
                continue;
            }
            let Ok(upstream_url) =
                resolve_account_upstream_url(&acct.provider, &acct.base_url, false)
            else {
                continue;
            };
            let anthropic_upstream_url =
                resolve_account_upstream_url(&acct.provider, &acct.base_url, true)
                    .unwrap_or_else(|_| upstream_url.clone());
            let api_key = secrets.get(&acct.account_id).and_then(Clone::clone);
            routes.insert(
                acct.account_id.clone(),
                ProxyAccountRoute {
                    config: acct.clone(),
                    upstream_url,
                    anthropic_upstream_url,
                    api_key,
                },
            );
        }
        self.set_routes(routes);
    }

    /// Gracefully stop accepting connections, drain in-flight streams, and
    /// flush the event writer / spool queue.
    pub async fn shutdown(mut self) -> CoreResult<()> {
        let _ = self.shutdown_tx.send(true);
        if let Some(handle) = self.accept_task.take() {
            let _ = tokio::time::timeout(SHUTDOWN_DRAIN_TIMEOUT, handle).await;
        }
        let drain_deadline = Instant::now() + SHUTDOWN_DRAIN_TIMEOUT;
        while self.state.in_flight.load(Ordering::Acquire) > 0 {
            let now = Instant::now();
            if now >= drain_deadline {
                break;
            }
            let remaining = drain_deadline.duration_since(now);
            let notified = self.state.drain_notify.notified();
            if self.state.in_flight.load(Ordering::Acquire) == 0 {
                break;
            }
            let _ = tokio::time::timeout(remaining, notified).await;
        }
        // Drop our state clone's sender copy happens after writer finish:
        // keep a handle and drop self.state last via closing channel indirectly.
        let writer = self.writer_task.take();
        drop(self.state);
        if let Some(handle) = writer {
            let _ = tokio::time::timeout(SHUTDOWN_DRAIN_TIMEOUT, handle).await;
        }
        Ok(())
    }
}

fn normalize_opt_token(token: Option<String>) -> Option<String> {
    token
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

async fn bind_loopback_with_retry(port: u16) -> CoreResult<TcpListener> {
    let addr = format!("{PROXY_BIND_HOST}:{port}");
    for attempt in 0..PROXY_BIND_ATTEMPTS {
        match TcpListener::bind(&addr).await {
            Ok(listener) => return Ok(listener),
            Err(err)
                if err.kind() == std::io::ErrorKind::AddrInUse
                    && attempt + 1 < PROXY_BIND_ATTEMPTS =>
            {
                tokio::time::sleep(PROXY_BIND_RETRY_DELAY).await;
            }
            Err(err) => return Err(CoreError::Io(err)),
        }
    }
    Err(CoreError::Validation(
        "failed to bind loopback proxy port".to_string(),
    ))
}

async fn run_accept_loop(
    listener: TcpListener,
    state: Arc<ProxySharedState>,
    mut shutdown_rx: watch::Receiver<bool>,
) {
    loop {
        tokio::select! {
            biased;
            changed = shutdown_rx.changed() => {
                if changed.is_err() || *shutdown_rx.borrow() {
                    break;
                }
            }
            accept_res = listener.accept() => {
                let Ok((stream, _peer)) = accept_res else {
                    if *shutdown_rx.borrow() {
                        break;
                    }
                    continue;
                };
                let _ = stream.set_nodelay(true);
                let conn_state = state.clone();
                let mut conn_shutdown = shutdown_rx.clone();
                tokio::spawn(async move {
                    let header_read_timeout = conn_state.header_read_timeout;
                    let svc = service_fn(move |req| handle_request(req, conn_state.clone()));
                    let io = TokioIo::new(stream);
                    let conn = hyper::server::conn::http1::Builder::new()
                        .keep_alive(false)
                        .timer(TokioTimer::new())
                        .header_read_timeout(header_read_timeout)
                        .serve_connection(io, svc);
                    tokio::pin!(conn);
                    tokio::select! {
                        res = conn.as_mut() => {
                            let _ = res;
                        }
                        _ = conn_shutdown.changed() => {
                            conn.as_mut().graceful_shutdown();
                            let _ = tokio::time::timeout(SHUTDOWN_DRAIN_TIMEOUT, conn.as_mut()).await;
                        }
                    }
                });
            }
        }
    }
}

async fn run_event_writer(
    mut rx: mpsc::Receiver<MeteredLedgerEvent>,
    sink: EventBatchSink,
    spool: EventSpool,
    diag: Arc<ProxyDiagnostics>,
) {
    let init_spool = spool.clone();
    let init_sink = sink.clone();
    if let Ok(replayed) =
        tokio::task::spawn_blocking(move || init_spool.replay_with_sink(&init_sink)).await
    {
        if replayed > 0 {
            diag.replayed_events
                .fetch_add(replayed as u64, Ordering::Relaxed);
        }
    }
    while let Some(first) = rx.recv().await {
        let mut batch = Vec::with_capacity(WRITER_BATCH_LIMIT);
        batch.push(first);
        while batch.len() < WRITER_BATCH_LIMIT {
            match rx.try_recv() {
                Ok(ev) => batch.push(ev),
                Err(_) => break,
            }
        }
        let batch_len = batch.len() as u64;
        let try_replay = rx.is_empty();
        let sp = spool.clone();
        let sk = sink.clone();
        let outcome = tokio::task::spawn_blocking(move || {
            let (mut replayed, mut spooled, mut dropped) = (0u64, 0u64, 0u64);
            if sk(&batch) {
                if sp.has_spooled_files() {
                    for ev in &batch {
                        sp.mark_delivered(&ev.id);
                    }
                    if try_replay {
                        replayed = sp.replay_with_sink(&sk) as u64;
                    }
                }
            } else {
                for ev in &batch {
                    if sp.spool_event(ev) {
                        spooled += 1;
                    } else {
                        dropped += 1;
                    }
                }
            }
            (replayed, spooled, dropped)
        })
        .await;
        match outcome {
            Ok((replayed, spooled, dropped)) => {
                if replayed > 0 {
                    diag.replayed_events.fetch_add(replayed, Ordering::Relaxed);
                }
                if spooled > 0 {
                    diag.spooled_events.fetch_add(spooled, Ordering::Relaxed);
                }
                if dropped > 0 {
                    diag.dropped_events.fetch_add(dropped, Ordering::Relaxed);
                }
            }
            Err(_) => {
                diag.dropped_events.fetch_add(batch_len, Ordering::Relaxed);
            }
        }
    }
}
