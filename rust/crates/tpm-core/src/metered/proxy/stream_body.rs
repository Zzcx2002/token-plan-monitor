#![forbid(unsafe_code)]

//! Zero-copy streaming response body wrapper that taps bytes in flight for
//! incremental SSE or bounded non-streaming JSON usage extraction without
//! buffering entire responses or logging any payload content.

use std::future::Future;
use std::pin::Pin;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::task::{Context, Poll};
use std::time::{Duration, Instant};

use bytes::Bytes;
use http_body_util::combinators::UnsyncBoxBody;
use http_body_util::BodyExt;
use hyper::body::{Body, Frame};
use tokio::sync::{Notify, OwnedSemaphorePermit};
use tokio::time::Sleep;

use crate::metered::proxy::parser::{
    extract_usage_from_payload, extract_usage_from_tail, MAX_NON_STREAM_CAPTURE_BYTES,
    ROLLING_TAIL_BYTES,
};
use crate::metered::proxy::sse::SseUsageAccumulator;
use crate::metered::proxy::ProxyDiagnostics;
use crate::schema::metered_ledger::TokenUsageBreakdown;

pub type ProxyBoxBody = UnsyncBoxBody<Bytes, std::io::Error>;

/// RAII guard tracking an in-flight request across its full lifecycle
/// (header validation, body read, DNS/SSRF, upstream headers, and body relay).
pub struct InFlightGuard {
    in_flight: Arc<AtomicU64>,
    drain_notify: Arc<Notify>,
    _permit: OwnedSemaphorePermit,
}

impl InFlightGuard {
    pub fn new(
        in_flight: Arc<AtomicU64>,
        drain_notify: Arc<Notify>,
        permit: OwnedSemaphorePermit,
    ) -> Self {
        in_flight.fetch_add(1, Ordering::AcqRel);
        Self {
            in_flight,
            drain_notify,
            _permit: permit,
        }
    }
}

impl Drop for InFlightGuard {
    fn drop(&mut self) {
        let prev = self.in_flight.fetch_sub(1, Ordering::AcqRel);
        if prev == 1 {
            self.drain_notify.notify_waiters();
        }
    }
}

/// RAII guard tracking active in-flight streams and owning the request's
/// [`InFlightGuard`] so both counters stay accurate until EOF, error, or drop.
pub struct ActiveStreamGuard {
    diag: Arc<ProxyDiagnostics>,
    _in_flight: InFlightGuard,
    counted_stream: bool,
}

impl ActiveStreamGuard {
    pub fn new(
        diag: Arc<ProxyDiagnostics>,
        in_flight: InFlightGuard,
        counted_stream: bool,
    ) -> Self {
        if counted_stream {
            diag.active_streams.fetch_add(1, Ordering::AcqRel);
        }
        Self {
            diag,
            _in_flight: in_flight,
            counted_stream,
        }
    }
}

impl Drop for ActiveStreamGuard {
    fn drop(&mut self) {
        if self.counted_stream {
            self.diag.active_streams.fetch_sub(1, Ordering::AcqRel);
        }
    }
}

/// Callback invoked once a relayed response finishes or aborts.
pub type StreamFinishFn =
    Box<dyn FnOnce(Option<String>, Option<TokenUsageBreakdown>, bool, u64) + Send + 'static>;

enum CaptureMode {
    Disabled,
    Sse(SseUsageAccumulator),
    NonStream {
        buf: Vec<u8>,
        tail: Vec<u8>,
        overflow: bool,
    },
}

/// Hyper `Body` wrapper that yields upstream frames zero-copy while feeding a
/// bounded usage tap. Finalization runs exactly once on EOF, error, or drop.
pub struct MeteredTeeBody {
    inner: Option<hyper::body::Incoming>,
    capture: CaptureMode,
    req_model: Option<String>,
    started: Instant,
    idle_timeout: Duration,
    idle_sleep: Pin<Box<Sleep>>,
    on_finish: Option<StreamFinishFn>,
    _guard: ActiveStreamGuard,
    aborted: bool,
    finalized: bool,
}

impl MeteredTeeBody {
    pub fn new_sse(
        inner: hyper::body::Incoming,
        req_model: Option<String>,
        started: Instant,
        idle_timeout: Duration,
        guard: ActiveStreamGuard,
        on_finish: StreamFinishFn,
    ) -> Self {
        Self {
            inner: Some(inner),
            capture: CaptureMode::Sse(SseUsageAccumulator::new(req_model.clone())),
            req_model,
            started,
            idle_timeout,
            idle_sleep: Box::pin(tokio::time::sleep(idle_timeout)),
            on_finish: Some(on_finish),
            _guard: guard,
            aborted: false,
            finalized: false,
        }
    }

    pub fn new_non_stream(
        inner: hyper::body::Incoming,
        req_model: Option<String>,
        started: Instant,
        idle_timeout: Duration,
        guard: ActiveStreamGuard,
        on_finish: StreamFinishFn,
    ) -> Self {
        Self {
            inner: Some(inner),
            capture: CaptureMode::NonStream {
                buf: Vec::new(),
                tail: Vec::new(),
                overflow: false,
            },
            req_model,
            started,
            idle_timeout,
            idle_sleep: Box::pin(tokio::time::sleep(idle_timeout)),
            on_finish: Some(on_finish),
            _guard: guard,
            aborted: false,
            finalized: false,
        }
    }

    pub fn new_passthrough(
        inner: hyper::body::Incoming,
        req_model: Option<String>,
        started: Instant,
        idle_timeout: Duration,
        guard: ActiveStreamGuard,
        on_finish: StreamFinishFn,
    ) -> Self {
        Self {
            inner: Some(inner),
            capture: CaptureMode::Disabled,
            req_model,
            started,
            idle_timeout,
            idle_sleep: Box::pin(tokio::time::sleep(idle_timeout)),
            on_finish: Some(on_finish),
            _guard: guard,
            aborted: false,
            finalized: false,
        }
    }

    pub fn boxed(self) -> ProxyBoxBody {
        self.boxed_unsync()
    }

    fn feed_bytes(&mut self, data: &[u8]) {
        match &mut self.capture {
            CaptureMode::Disabled => {}
            CaptureMode::Sse(acc) => acc.feed_bytes(data),
            CaptureMode::NonStream {
                buf,
                tail,
                overflow,
            } => {
                if !*overflow {
                    if buf.len().saturating_add(data.len()) <= MAX_NON_STREAM_CAPTURE_BYTES {
                        buf.extend_from_slice(data);
                    } else {
                        *overflow = true;
                        let keep_start = buf.len().saturating_sub(ROLLING_TAIL_BYTES);
                        if let Some(slice) = buf.get(keep_start..) {
                            tail.extend_from_slice(slice);
                        }
                        buf.clear();
                        buf.shrink_to_fit();
                        append_rolling_tail(tail, data, ROLLING_TAIL_BYTES);
                    }
                } else {
                    append_rolling_tail(tail, data, ROLLING_TAIL_BYTES);
                }
            }
        }
    }

    fn finalize(&mut self, aborted: bool) {
        if self.finalized {
            return;
        }
        self.finalized = true;
        self.aborted = self.aborted || aborted;
        // Release upstream connection promptly.
        self.inner.take();

        let latency_ms = self.started.elapsed().as_millis() as u64;
        let mut final_model = self.req_model.clone();
        let usage: Option<TokenUsageBreakdown> = match &mut self.capture {
            CaptureMode::Disabled => None,
            CaptureMode::Sse(acc) => {
                let (m, u) = acc.finish(self.aborted);
                if m.is_some() {
                    final_model = m;
                }
                u
            }
            CaptureMode::NonStream {
                buf,
                tail,
                overflow,
            } => {
                if self.aborted {
                    None
                } else if !*overflow && !buf.is_empty() {
                    match serde_json::from_slice::<serde_json::Value>(buf) {
                        Ok(val) => {
                            let (m, u) = extract_usage_from_payload(&val);
                            if m.is_some() {
                                final_model = m;
                            }
                            u
                        }
                        Err(_) => None,
                    }
                } else if *overflow && !tail.is_empty() {
                    let (m, u) = extract_usage_from_tail(tail);
                    if m.is_some() {
                        final_model = m;
                    }
                    u
                } else {
                    None
                }
            }
        };

        if let Some(cb) = self.on_finish.take() {
            cb(final_model, usage, self.aborted, latency_ms);
        }
    }
}

impl Body for MeteredTeeBody {
    type Data = Bytes;
    type Error = std::io::Error;

    fn poll_frame(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
    ) -> Poll<Option<Result<Frame<Self::Data>, Self::Error>>> {
        let this = self.get_mut();
        let Some(inner) = this.inner.as_mut() else {
            this.finalize(this.aborted);
            return Poll::Ready(None);
        };
        match Pin::new(inner).poll_frame(cx) {
            Poll::Ready(Some(Ok(frame))) => {
                if let Some(data) = frame.data_ref() {
                    if !data.is_empty() {
                        this.feed_bytes(data);
                    }
                }
                this.idle_sleep
                    .as_mut()
                    .reset(tokio::time::Instant::now() + this.idle_timeout);
                Poll::Ready(Some(Ok(frame)))
            }
            Poll::Ready(Some(Err(err))) => {
                this.finalize(true);
                Poll::Ready(Some(Err(std::io::Error::other(err.to_string()))))
            }
            Poll::Ready(None) => {
                this.finalize(false);
                Poll::Ready(None)
            }
            Poll::Pending => {
                if this.idle_sleep.as_mut().poll(cx).is_ready() {
                    this.finalize(true);
                    return Poll::Ready(Some(Err(std::io::Error::new(
                        std::io::ErrorKind::TimedOut,
                        "Upstream stream chunk idle timeout",
                    ))));
                }
                Poll::Pending
            }
        }
    }
}

impl Drop for MeteredTeeBody {
    fn drop(&mut self) {
        if !self.finalized {
            // Downstream dropped before EOF -> treat as aborted stream.
            self.finalize(true);
        }
    }
}

fn append_rolling_tail(tail: &mut Vec<u8>, chunk: &[u8], max_bytes: usize) {
    if chunk.len() >= max_bytes {
        tail.clear();
        let start = chunk.len() - max_bytes;
        if let Some(slice) = chunk.get(start..) {
            tail.extend_from_slice(slice);
        }
        return;
    }
    tail.extend_from_slice(chunk);
    if tail.len() > max_bytes {
        let drop_len = tail.len() - max_bytes;
        tail.drain(..drop_len);
    }
}

/// Helper to build a boxed full-bytes response body.
pub fn full_bytes_body(bytes: impl Into<Bytes>) -> ProxyBoxBody {
    http_body_util::Full::new(bytes.into())
        .map_err(|never| match never {})
        .boxed_unsync()
}

/// Helper to build a boxed empty response body.
pub fn empty_proxy_body() -> ProxyBoxBody {
    http_body_util::Empty::<Bytes>::new()
        .map_err(|never| match never {})
        .boxed_unsync()
}
