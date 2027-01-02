#![forbid(unsafe_code)]

//! Anti-SSRF IP/hostname validation, DNS rebinding protection (resolve once,
//! validate every IP, pin `SocketAddr` for TCP connect while preserving original
//! hostname for TLS SNI), and bounded TTL DNS cache.

use std::collections::HashMap;
use std::future::Future;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};
use std::pin::Pin;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::metered::clients::{
    is_forbidden_host_base as base_is_forbidden_host, is_reserved_or_transitional_ipv6,
};

pub const DNS_CACHE_TTL: Duration = Duration::from_secs(45);
pub const DNS_CACHE_MAX_ENTRIES: usize = 256;

/// Error returned when Anti-SSRF or DNS validation rejects a target.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SsrfError {
    pub message: String,
}

impl SsrfError {
    pub fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
        }
    }
}

/// Validated upstream destination pinned to concrete IP addresses so TCP
/// connects cannot be redirected by DNS rebinding.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PinnedUpstreamTarget {
    pub sni_hostname: String,
    pub port: u16,
    pub addrs: Vec<SocketAddr>,
}

/// Strict IP check covering private, loopback, link-local, CGNAT, ULA,
/// ALL IPv4-mapped IPv6 (`::ffff:*`), unspecified, multicast, broadcast,
/// benchmark, documentation, and reserved ranges.
pub fn is_forbidden_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => is_forbidden_ipv4(v4),
        IpAddr::V6(v6) => is_forbidden_ipv6(v6),
    }
}

fn is_forbidden_ipv4(v4: Ipv4Addr) -> bool {
    let o = v4.octets();
    let is_cgnat = o[0] == 100 && (64..=127).contains(&o[1]);
    let is_benchmark = o[0] == 198 && (o[1] == 18 || o[1] == 19);
    let is_ietf = o[0] == 192 && o[1] == 0 && o[2] == 0;
    let is_doc = (o[0] == 192 && o[1] == 0 && o[2] == 2)
        || (o[0] == 198 && o[1] == 51 && o[2] == 100)
        || (o[0] == 203 && o[1] == 0 && o[2] == 113);
    let is_reserved = o[0] >= 240;
    v4.is_private()
        || v4.is_loopback()
        || v4.is_link_local()
        || v4.is_multicast()
        || v4.is_broadcast()
        || v4.is_unspecified()
        || o[0] == 0
        || is_cgnat
        || is_benchmark
        || is_ietf
        || is_doc
        || is_reserved
}

fn is_forbidden_ipv6(v6: Ipv6Addr) -> bool {
    let segs = v6.segments();
    // Explicitly reject ALL IPv4-mapped IPv6 addresses (::ffff:*).
    let is_v4_mapped = v6.to_ipv4_mapped().is_some()
        || (segs[0] == 0
            && segs[1] == 0
            && segs[2] == 0
            && segs[3] == 0
            && segs[4] == 0
            && segs[5] == 0xffff);
    is_v4_mapped || is_reserved_or_transitional_ipv6(v6)
}

/// Strict host guard reusing `metered::clients::is_forbidden_host` and
/// additionally rejecting all `::ffff:*` IPv4-mapped IPv6 literals.
pub fn is_forbidden_host(host: &str) -> bool {
    if base_is_forbidden_host(host) {
        return true;
    }
    let lowered = host.trim().to_ascii_lowercase();
    let candidate = lowered
        .trim_end_matches('.')
        .strip_prefix('[')
        .and_then(|s| s.strip_suffix(']'))
        .unwrap_or(lowered.trim_end_matches('.'));
    if candidate.contains('%') || candidate.ends_with(".internal") {
        return true;
    }
    if let Ok(ip) = candidate.parse::<IpAddr>() {
        return is_forbidden_ip(ip);
    }
    false
}

/// Validate every resolved IP returned by DNS; fails closed on empty results.
pub fn validate_resolved_ips(host: &str, ips: &[IpAddr]) -> Result<Vec<IpAddr>, SsrfError> {
    if is_forbidden_host(host) {
        return Err(SsrfError::new("上游域名解析指向本机或内网地址"));
    }
    if ips.is_empty() {
        return Err(SsrfError::new(format!("上游域名 DNS 解析无结果：{host}")));
    }
    let mut validated = Vec::with_capacity(ips.len());
    for &ip in ips {
        if is_forbidden_ip(ip) {
            return Err(SsrfError::new("上游域名解析指向本机或内网地址"));
        }
        if !validated.contains(&ip) {
            validated.push(ip);
        }
    }
    Ok(validated)
}

/// Thread-safe bounded TTL cache for validated DNS IP lists.
#[derive(Debug)]
pub struct TtlDnsCache {
    ttl: Duration,
    max_entries: usize,
    entries: Mutex<HashMap<String, (Instant, Vec<IpAddr>)>>,
}

impl Default for TtlDnsCache {
    fn default() -> Self {
        Self::new(DNS_CACHE_TTL, DNS_CACHE_MAX_ENTRIES)
    }
}

impl TtlDnsCache {
    pub fn new(ttl: Duration, max_entries: usize) -> Self {
        Self {
            ttl,
            max_entries: max_entries.max(1),
            entries: Mutex::new(HashMap::new()),
        }
    }

    pub fn get(&self, host: &str) -> Option<Vec<IpAddr>> {
        let key = host.trim().to_ascii_lowercase();
        if key.is_empty() {
            return None;
        }
        let now = Instant::now();
        let mut guard = self.entries.lock().ok()?;
        let (expires_at, ips) = guard.get(&key)?;
        if now >= *expires_at {
            guard.remove(&key);
            return None;
        }
        Some(ips.clone())
    }

    pub fn put(&self, host: &str, ips: Vec<IpAddr>) {
        let key = host.trim().to_ascii_lowercase();
        if key.is_empty() || ips.is_empty() {
            return;
        }
        let now = Instant::now();
        let expires_at = now + self.ttl;
        let Ok(mut guard) = self.entries.lock() else {
            return;
        };
        if !guard.contains_key(&key) && guard.len() >= self.max_entries {
            guard.retain(|_, (exp, _)| now < *exp);
            if guard.len() >= self.max_entries {
                if let Some(evict_key) = guard
                    .iter()
                    .min_by_key(|(_, (exp, _))| *exp)
                    .map(|(k, _)| k.clone())
                {
                    guard.remove(&evict_key);
                }
            }
        }
        guard.insert(key, (expires_at, ips));
    }

    pub fn invalidate(&self, host: &str) {
        let key = host.trim().to_ascii_lowercase();
        if let Ok(mut guard) = self.entries.lock() {
            guard.remove(&key);
        }
    }
}

pub type ResolveFuture =
    Pin<Box<dyn Future<Output = Result<Vec<IpAddr>, SsrfError>> + Send + 'static>>;

/// Async DNS resolver seam (system resolver in production, deterministic stub in tests).
pub trait DnsResolver: Send + Sync + 'static {
    fn resolve(&self, host: &str, port: u16) -> ResolveFuture;
}

/// Default production DNS resolver backed by `tokio::net::lookup_host`.
#[derive(Debug, Default)]
pub struct SystemDnsResolver;

impl DnsResolver for SystemDnsResolver {
    fn resolve(&self, host: &str, port: u16) -> ResolveFuture {
        let host_owned = host.to_string();
        Box::pin(async move {
            let addrs = tokio::net::lookup_host((host_owned.as_str(), port))
                .await
                .map_err(|_| SsrfError::new(format!("上游域名 DNS 解析失败：{host_owned}")))?;
            Ok(addrs.map(|sa| sa.ip()).collect())
        })
    }
}

/// Resolve and freshly validate every IP for `host` (zero DNS cache reuse)
/// and pin them into `SocketAddr`s while preserving the original hostname for TLS SNI.
pub async fn resolve_and_validate_host(
    host: &str,
    port: u16,
    resolver: &Arc<dyn DnsResolver>,
) -> Result<PinnedUpstreamTarget, SsrfError> {
    let clean_host = host.trim().trim_start_matches('[').trim_end_matches(']');
    if clean_host.is_empty() {
        return Err(SsrfError::new("上游域名为空"));
    }
    if is_forbidden_host(clean_host) {
        return Err(SsrfError::new("上游域名解析指向本机或内网地址"));
    }
    if let Ok(ip) = clean_host.parse::<IpAddr>() {
        if is_forbidden_ip(ip) {
            return Err(SsrfError::new("上游域名解析指向本机或内网地址"));
        }
        return Ok(PinnedUpstreamTarget {
            sni_hostname: clean_host.to_string(),
            port,
            addrs: vec![SocketAddr::new(ip, port)],
        });
    }
    let resolved = resolver.resolve(clean_host, port).await?;
    let valid = validate_resolved_ips(clean_host, &resolved)?;
    Ok(PinnedUpstreamTarget {
        sni_hostname: clean_host.to_string(),
        port,
        addrs: valid
            .into_iter()
            .map(|ip| SocketAddr::new(ip, port))
            .collect(),
    })
}

/// Resolve and validate all IPs for `host`, pin them into `SocketAddr`s, and
/// preserve the original hostname for TLS SNI / certificate verification.
pub async fn resolve_and_pin_target(
    host: &str,
    port: u16,
    resolver: &Arc<dyn DnsResolver>,
    cache: &TtlDnsCache,
    allow_test_loopback: bool,
) -> Result<PinnedUpstreamTarget, SsrfError> {
    let clean_host = host.trim().trim_start_matches('[').trim_end_matches(']');
    if clean_host.is_empty() {
        return Err(SsrfError::new("上游域名为空"));
    }

    // Explicit test-only seam for local mock upstream servers.
    if allow_test_loopback {
        if let Ok(ip) = clean_host.parse::<IpAddr>() {
            if ip.is_loopback() {
                return Ok(PinnedUpstreamTarget {
                    sni_hostname: clean_host.to_string(),
                    port,
                    addrs: vec![SocketAddr::new(ip, port)],
                });
            }
        }
        if clean_host.eq_ignore_ascii_case("localhost") {
            return Ok(PinnedUpstreamTarget {
                sni_hostname: clean_host.to_string(),
                port,
                addrs: vec![SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port)],
            });
        }
    }

    if is_forbidden_host(clean_host) {
        return Err(SsrfError::new("上游域名解析指向本机或内网地址"));
    }

    // Fast path for literal public IP addresses (avoids unnecessary DNS call).
    if let Ok(ip) = clean_host.parse::<IpAddr>() {
        if is_forbidden_ip(ip) {
            return Err(SsrfError::new("上游域名解析指向本机或内网地址"));
        }
        return Ok(PinnedUpstreamTarget {
            sni_hostname: clean_host.to_string(),
            port,
            addrs: vec![SocketAddr::new(ip, port)],
        });
    }

    let ips = if let Some(cached) = cache.get(clean_host) {
        match validate_resolved_ips(clean_host, &cached) {
            Ok(valid) => valid,
            Err(err) => {
                cache.invalidate(clean_host);
                return Err(err);
            }
        }
    } else {
        let resolved = resolver.resolve(clean_host, port).await?;
        let valid = validate_resolved_ips(clean_host, &resolved)?;
        cache.put(clean_host, valid.clone());
        valid
    };

    Ok(PinnedUpstreamTarget {
        sni_hostname: clean_host.to_string(),
        port,
        addrs: ips
            .into_iter()
            .map(|ip| SocketAddr::new(ip, port))
            .collect(),
    })
}

pub(crate) async fn connect_pinned_tcp_with_timeout(
    addrs: &[SocketAddr],
    timeout: Duration,
) -> Result<tokio::net::TcpStream, String> {
    let mut last_err = "No validated upstream address".to_string();
    for &addr in addrs {
        match tokio::time::timeout(timeout, tokio::net::TcpStream::connect(addr)).await {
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

pub(crate) async fn handshake_pinned_tls(
    sni_hostname: &str,
    timeout: Duration,
    tls_connector: &tokio_native_tls::TlsConnector,
    tcp_stream: tokio::net::TcpStream,
) -> Result<tokio_native_tls::TlsStream<tokio::net::TcpStream>, String> {
    tokio::time::timeout(timeout, tls_connector.connect(sni_hostname, tcp_stream))
        .await
        .map_err(|_| "Upstream TLS handshake timed out".to_string())?
        .map_err(|_| "Upstream TLS handshake failed".to_string())
}

pub(crate) async fn connect_pinned_tls_stream(
    pinned: &PinnedUpstreamTarget,
    connect_timeout: Duration,
    tls_connector: &tokio_native_tls::TlsConnector,
) -> Result<tokio_native_tls::TlsStream<tokio::net::TcpStream>, String> {
    let tcp_stream = connect_pinned_tcp_with_timeout(&pinned.addrs, connect_timeout).await?;
    handshake_pinned_tls(
        &pinned.sni_hostname,
        connect_timeout,
        tls_connector,
        tcp_stream,
    )
    .await
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::metered::clients::validate_upstream_url;

    #[test]
    fn blocks_all_transitional_and_reserved_ipv6_urls() {
        let blocked_urls = [
            "https://[2002:7f00:0001::]/v1",
            "https://[2002:a9fe:a9fe::]/v1",
            "https://[64:ff9b::127.0.0.1]/v1",
            "https://[64:ff9b::169.254.169.254]/v1",
            "https://[64:ff9b:1::127.0.0.1]/v1",
            "https://[::127.0.0.1]/v1",
            "https://[::ffff:0:127.0.0.1]/v1",
            "https://[2001::1]/v1",
            "https://[fec0::1]/v1",
            "https://[100::1]/v1",
            "https://[2001:2::1]/v1",
        ];
        for url in blocked_urls {
            assert!(
                validate_upstream_url(url).is_err(),
                "validate_upstream_url must block {url}"
            );
            let host = url.trim_start_matches("https://").trim_end_matches("/v1");
            assert!(is_forbidden_host(host), "ssrf must block {host}");
        }
        assert!(validate_upstream_url("https://[2606:4700:4700::1111]/v1").is_ok());
        assert!(!is_forbidden_host("[2606:4700:4700::1111]"));
        assert!(crate::metered::clients::is_forbidden_host("fe80::1%eth0"));
        assert!(crate::metered::clients::is_forbidden_host(
            "metadata.google.internal"
        ));
        assert!(crate::metered::clients::is_forbidden_host(
            "service.internal."
        ));
    }
}
