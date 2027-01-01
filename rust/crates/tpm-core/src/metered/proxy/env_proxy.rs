#![forbid(unsafe_code)]

//! Environment HTTP(S) proxy resolution (`HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY`)
//! and HTTP `CONNECT` tunnel establishment for `MeteredLocalProxy` (`H-2`).

use std::time::Duration;

use http::Uri;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;

const MAX_CONNECT_RESPONSE_BYTES: usize = 8192;

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct ResolvedEnvProxy {
    pub(crate) host: String,
    pub(crate) port: u16,
}

/// Resolve an outbound HTTP proxy from explicit env values, honoring `NO_PROXY`.
/// Returns `None` when `respect_env_proxy` is `false`, no proxy var is set, or host matches `NO_PROXY`.
pub(crate) fn resolve_env_proxy_from<F>(
    respect_env_proxy: bool,
    target_uri: &Uri,
    is_https: bool,
    get_env: F,
) -> Option<ResolvedEnvProxy>
where
    F: Fn(&str) -> Option<String>,
{
    if !respect_env_proxy {
        return None;
    }
    let host = target_uri.host()?.trim().to_ascii_lowercase();
    if host.is_empty() {
        return None;
    }
    let no_proxy = get_env("NO_PROXY").or_else(|| get_env("no_proxy"));
    if let Some(ref np) = no_proxy {
        if host_matches_no_proxy(&host, target_uri.port_u16(), np) {
            return None;
        }
    }
    let raw = if is_https {
        get_env("HTTPS_PROXY")
            .or_else(|| get_env("https_proxy"))
            .or_else(|| get_env("ALL_PROXY"))
            .or_else(|| get_env("all_proxy"))
    } else {
        get_env("HTTP_PROXY")
            .or_else(|| get_env("http_proxy"))
            .or_else(|| get_env("ALL_PROXY"))
            .or_else(|| get_env("all_proxy"))
    }?;
    parse_http_proxy_url(&raw)
}

/// Resolve an outbound HTTP proxy from process environment variables.
pub(crate) fn resolve_env_proxy(
    respect_env_proxy: bool,
    target_uri: &Uri,
    is_https: bool,
) -> Option<ResolvedEnvProxy> {
    resolve_env_proxy_from(respect_env_proxy, target_uri, is_https, |k| {
        std::env::var(k).ok().filter(|s| !s.trim().is_empty())
    })
}

fn parse_http_proxy_url(raw: &str) -> Option<ResolvedEnvProxy> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    let normalized = if trimmed.contains("://") {
        trimmed.to_string()
    } else {
        format!("http://{trimmed}")
    };
    let uri: Uri = normalized.parse().ok()?;
    let scheme = uri.scheme_str().unwrap_or("http");
    if !scheme.eq_ignore_ascii_case("http") {
        crate::runtime::runtime_log_warn(
            "metered_proxy",
            &format!(
                "ignoring unsupported proxy scheme '{}'; only http:// proxy is supported",
                scheme.to_ascii_lowercase()
            ),
        );
        return None;
    }
    let host = uri.host()?.trim().to_string();
    if host.is_empty() {
        return None;
    }
    let port = uri.port_u16().unwrap_or(8080);
    Some(ResolvedEnvProxy { host, port })
}

pub(crate) fn host_matches_no_proxy(host: &str, port: Option<u16>, no_proxy: &str) -> bool {
    let h = host.trim().to_ascii_lowercase();
    for raw in no_proxy.split(',') {
        let entry = raw.trim().to_ascii_lowercase();
        if entry.is_empty() {
            continue;
        }
        if entry == "*" {
            return true;
        }
        let (pat_host, pat_port) = match entry.rsplit_once(':') {
            Some((ph, pp)) if pp.chars().all(|c| c.is_ascii_digit()) => {
                (ph, pp.parse::<u16>().ok())
            }
            _ => (entry.as_str(), None),
        };
        if let Some(pp) = pat_port {
            if port != Some(pp) {
                continue;
            }
        }
        let bare = pat_host.trim_start_matches('.');
        if bare.is_empty() {
            continue;
        }
        if h == bare || h.ends_with(&format!(".{bare}")) {
            return true;
        }
    }
    false
}

/// Establish an HTTP `CONNECT host:port HTTP/1.1` tunnel over `stream`.
pub(crate) async fn open_http_connect_tunnel(
    stream: &mut TcpStream,
    target_host: &str,
    target_port: u16,
    timeout: Duration,
) -> Result<(), String> {
    let authority = if target_host.contains(':') && !target_host.starts_with('[') {
        format!("[{target_host}]:{target_port}")
    } else {
        format!("{target_host}:{target_port}")
    };
    let req = format!("CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n");
    tokio::time::timeout(timeout, async {
        stream
            .write_all(req.as_bytes())
            .await
            .map_err(|_| "Proxy CONNECT write failed".to_string())?;
        let mut buf = Vec::with_capacity(256);
        let mut chunk = [0u8; 256];
        loop {
            let n = stream
                .read(&mut chunk)
                .await
                .map_err(|_| "Proxy CONNECT read failed".to_string())?;
            if n == 0 {
                return Err("Proxy CONNECT closed unexpectedly".to_string());
            }
            buf.extend_from_slice(&chunk[..n]);
            if buf.windows(4).any(|w| w == b"\r\n\r\n") {
                break;
            }
            if buf.len() >= MAX_CONNECT_RESPONSE_BYTES {
                return Err("Proxy CONNECT response too large".to_string());
            }
        }
        let head = String::from_utf8_lossy(&buf);
        let status_line = head.lines().next().unwrap_or("");
        let code = status_line
            .split_whitespace()
            .nth(1)
            .and_then(|s| s.parse::<u16>().ok())
            .unwrap_or(0);
        if (200..300).contains(&code) {
            Ok(())
        } else {
            Err(format!("Proxy CONNECT rejected: HTTP {code}"))
        }
    })
    .await
    .map_err(|_| "Proxy CONNECT timed out".to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn env_proxy_respect_flag_and_no_proxy() {
        let uri: Uri = "https://api.example.com/v1/chat"
            .parse()
            .unwrap_or_default();
        let env = |k: &str| match k {
            "HTTPS_PROXY" => Some("http://127.0.0.1:7890".to_string()),
            "HTTP_PROXY" => Some("http://127.0.0.1:7891".to_string()),
            _ => None,
        };
        assert_eq!(resolve_env_proxy_from(false, &uri, true, env), None);
        assert_eq!(
            resolve_env_proxy_from(true, &uri, true, env),
            Some(ResolvedEnvProxy {
                host: "127.0.0.1".to_string(),
                port: 7890,
            })
        );
        let plain: Uri = "http://api.example.com/v1/chat".parse().unwrap_or_default();
        assert_eq!(
            resolve_env_proxy_from(true, &plain, false, env),
            Some(ResolvedEnvProxy {
                host: "127.0.0.1".to_string(),
                port: 7891,
            })
        );
        let env_np = |k: &str| match k {
            "HTTPS_PROXY" => Some("http://127.0.0.1:7890".to_string()),
            "NO_PROXY" => Some("localhost,.example.com".to_string()),
            _ => None,
        };
        assert_eq!(resolve_env_proxy_from(true, &uri, true, env_np), None);
        let env_unsupported = |k: &str| match k {
            "HTTPS_PROXY" => Some("https://user:secret@127.0.0.1:8443".to_string()),
            "ALL_PROXY" => Some("socks5://127.0.0.1:1080".to_string()),
            _ => None,
        };
        assert_eq!(
            resolve_env_proxy_from(true, &uri, true, env_unsupported),
            None
        );
        assert_eq!(parse_http_proxy_url("socks5://127.0.0.1:1080"), None);
    }
}
