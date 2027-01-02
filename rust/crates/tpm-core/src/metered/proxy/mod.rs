#![forbid(unsafe_code)]

//! Loopback `127.0.0.1` `tokio` + `hyper 1.x` HTTP/SSE metering proxy.
//!
//! Modules:
//! - [`router`]: `/p/<account_id>/<rest>` parsing, traversal defense, `/v1`/`/v3` dedup
//! - [`security`]: Host/Origin `403`, constant-time auth `401`, hop-by-hop stripping
//! - [`ssrf`]: Anti-SSRF IP guards, DNS pinning (anti-rebinding), TTL cache
//! - [`parser`]: `>2 MiB` fast scan, `stream_options.include_usage` injection, JSON usage
//! - [`sse`]: Incremental byte-level SSE accumulator with 64 KiB rolling tail
//! - [`spool`]: Bounded queue + sanitized `events.log` rotation + `event_id` replay
//! - [`stream_body`]: Zero-copy tee `Body` + RAII leak-free active stream tracking
//! - [`server`]: `MeteredLocalProxy` async server with graceful shutdown.

pub(crate) mod env_proxy;
pub mod parser;
pub mod router;
pub mod security;
pub mod server;
pub mod spool;
pub mod sse;
pub mod ssrf;
pub mod stream_body;
mod upstream;

pub use parser::{
    extract_metadata_cheap, extract_request_metadata, extract_usage_from_payload,
    extract_usage_from_tail, maybe_inject_stream_usage, MAX_FULL_JSON_PARSE_BYTES,
    MAX_NON_STREAM_CAPTURE_BYTES, MAX_REQUEST_BODY_BYTES, ROLLING_TAIL_BYTES,
};
pub use router::{
    double_percent_decode, has_unsafe_path, is_anthropic_protocol, parse_proxy_route_path,
    resolve_account_upstream_url, resolve_target_url, ParsedProxyRoute, ProxyAccountRoute,
    ProxyHttpError,
};
pub use security::{
    authorize_request, build_upstream_headers, constant_time_eq, extract_bearer_token,
    extract_response_request_id, filter_response_headers, is_allowed_loopback_host,
    is_forbidden_origin_or_fetch, is_hop_by_hop_header,
};
pub use server::{
    MeteredLocalProxy, ProxyDiagnostics, ProxyDiagnosticsSnapshot, ProxyOptions,
    DEFAULT_MAX_CONCURRENT_REQUESTS, PROXY_BIND_HOST,
};
pub use spool::{
    EventBatchSink, EventSpool, MAX_EVENT_QUEUE_SIZE, MAX_SPOOL_BYTES, SPOOL_FILE_NAME,
    SPOOL_ROTATED_FILE_NAME,
};
pub use sse::{SseUsageAccumulator, MAX_SSE_LINE_BYTES, SSE_ROLLING_TAIL_BYTES};
pub(crate) use ssrf::connect_pinned_tls_stream;
pub use ssrf::{
    is_forbidden_host, is_forbidden_ip, resolve_and_pin_target, resolve_and_validate_host,
    validate_resolved_ips, DnsResolver, PinnedUpstreamTarget, ResolveFuture, SsrfError,
    SystemDnsResolver, TtlDnsCache,
};
