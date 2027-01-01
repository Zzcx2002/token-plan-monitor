//! macOS native HTTP transport using workspace `hyper` + `tokio-native-tls`
//! (Apple `Security.framework`; zero OpenSSL/Homebrew dylibs).
//! Enforces connect/total timeouts, response byte caps, and strict TLS verification.

use std::sync::OnceLock;
use std::time::Duration;

use bytes::Bytes;
use http::header::{HeaderName, HeaderValue, HOST, USER_AGENT};
use http_body_util::{BodyExt, Full};
use hyper_util::rt::TokioIo;

use crate::http::{
    is_loopback_host, parse_and_validate_http_url, validate_request_headers, HttpError, HttpMethod,
    HttpRequest, HttpResponse, HttpTransport,
};
use crate::metered::proxy::env_proxy::{open_http_connect_tunnel, resolve_env_proxy};

const DEFAULT_USER_AGENT: &str = "TokenPlanMonitor/1.0 (macOS)";

static SHARED_MAC_HTTP_HANDLE: OnceLock<Result<tokio::runtime::Handle, String>> = OnceLock::new();

fn shared_http_handle() -> Result<&'static tokio::runtime::Handle, HttpError> {
    let entry = SHARED_MAC_HTTP_HANDLE.get_or_init(|| {
        let (tx, rx) = std::sync::mpsc::sync_channel::<Result<tokio::runtime::Handle, String>>(1);
        let spawn_res = std::thread::Builder::new()
            .name("tpm-mac-http".to_string())
            .spawn(move || {
                let rt = match tokio::runtime::Builder::new_current_thread()
                    .enable_all()
                    .build()
                {
                    Ok(rt) => rt,
                    Err(e) => {
                        let _ = tx.send(Err(format!("tokio runtime init failed: {e}")));
                        return;
                    }
                };
                if tx.send(Ok(rt.handle().clone())).is_err() {
                    return;
                }
                rt.block_on(std::future::pending::<()>());
            });
        if let Err(e) = spawn_res {
            return Err(format!("tokio runtime thread spawn failed: {e}"));
        }
        rx.recv()
            .unwrap_or_else(|_| Err("tokio runtime init channel closed".to_string()))
    });
    match entry {
        Ok(handle) => Ok(handle),
        Err(msg) => Err(HttpError::Transport(msg.clone())),
    }
}

/// Native macOS implementation of [`HttpTransport`].
#[derive(Debug, Clone)]
pub struct HttpMacTransport {
    user_agent: String,
}

impl Default for HttpMacTransport {
    fn default() -> Self {
        Self::new()
    }
}

impl HttpMacTransport {
    pub fn new() -> Self {
        Self {
            user_agent: DEFAULT_USER_AGENT.to_string(),
        }
    }

    pub fn with_user_agent(user_agent: impl Into<String>) -> Self {
        Self {
            user_agent: user_agent.into(),
        }
    }

    pub fn user_agent(&self) -> &str {
        &self.user_agent
    }
}

fn map_io_error(err: std::io::Error) -> HttpError {
    match err.kind() {
        std::io::ErrorKind::ConnectionReset
        | std::io::ErrorKind::BrokenPipe
        | std::io::ErrorKind::UnexpectedEof => HttpError::ConnectionReset(err.to_string()),
        std::io::ErrorKind::TimedOut => HttpError::Timeout(err.to_string()),
        _ => HttpError::Transport(err.to_string()),
    }
}

fn map_hyper_error(err: hyper::Error) -> HttpError {
    if err.is_timeout() {
        HttpError::Timeout(err.to_string())
    } else if err.is_closed() || err.is_incomplete_message() {
        HttpError::ConnectionReset(err.to_string())
    } else {
        HttpError::Transport(err.to_string())
    }
}

fn format_host_header(host: &str, port: u16, is_https: bool) -> String {
    let host_part = if host.contains(':') && !host.starts_with('[') {
        format!("[{host}]")
    } else {
        host.to_string()
    };
    let default_port = if is_https { 443 } else { 80 };
    if port == default_port {
        host_part
    } else {
        format!("{host_part}:{port}")
    }
}

fn is_strict_loopback_tls_host(host: &str) -> bool {
    let trimmed = host.trim();
    trimmed.eq_ignore_ascii_case("localhost") || trimmed == "127.0.0.1" || trimmed == "::1"
}

impl HttpTransport for HttpMacTransport {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        let parsed = parse_and_validate_http_url(&req.url, req.allow_localhost_insecure)?;
        validate_request_headers(&req.headers)?;
        // Permit skipping TLS certificate validation ONLY for strict local loopback hosts
        // (`127.0.0.1`, `::1`, `localhost`). All non-loopback HTTPS fails closed.
        let allow_insecure_loopback = if req.allow_localhost_insecure {
            if !is_strict_loopback_tls_host(&parsed.host) {
                return Err(HttpError::InsecureNonLoopback(parsed.host.clone()));
            }
            parsed.is_https
        } else {
            false
        };

        let proxy = if !req.bypass_proxy && !is_loopback_host(&parsed.host) {
            req.url
                .parse::<http::Uri>()
                .ok()
                .and_then(|uri| resolve_env_proxy(true, &uri, parsed.is_https))
        } else {
            None
        };
        let req_uri = if proxy.is_some() && !parsed.is_https {
            req.url.as_str()
        } else {
            parsed.path_and_query.as_str()
        };

        let mut builder = http::Request::builder()
            .method(match req.method {
                HttpMethod::Get => http::Method::GET,
                HttpMethod::Post => http::Method::POST,
            })
            .uri(req_uri);
        let mut has_host = false;
        let mut has_user_agent = false;
        for (name, value) in &req.headers {
            if req.disable_cookies && name.eq_ignore_ascii_case("cookie") {
                continue;
            }
            if name.eq_ignore_ascii_case("host") {
                has_host = true;
            }
            if name.eq_ignore_ascii_case("user-agent") {
                has_user_agent = true;
            }
            let header_name = HeaderName::from_bytes(name.as_bytes())
                .map_err(|_| HttpError::InvalidHeader(name.clone()))?;
            let header_value =
                HeaderValue::from_str(value).map_err(|_| HttpError::InvalidHeader(name.clone()))?;
            builder = builder.header(header_name, header_value);
        }
        if !has_host {
            let host_value = HeaderValue::from_str(&format_host_header(
                &parsed.host,
                parsed.port,
                parsed.is_https,
            ))
            .map_err(|_| HttpError::InvalidHeader("host".to_string()))?;
            builder = builder.header(HOST, host_value);
        }
        if !has_user_agent {
            let ua = HeaderValue::from_str(&self.user_agent)
                .map_err(|_| HttpError::InvalidHeader("user-agent".to_string()))?;
            builder = builder.header(USER_AGENT, ua);
        }
        let http_req = builder
            .body(Full::new(Bytes::from(req.body.clone())))
            .map_err(|e| HttpError::Transport(e.to_string()))?;

        let connect_ms = u64::from(req.connect_timeout_ms.max(1));
        let read_ms = u64::from(req.read_timeout_ms.max(1));
        let total_ms = connect_ms.saturating_add(read_ms);
        let host = parsed.host.clone();
        let port = parsed.port;
        let is_https = parsed.is_https;
        let max_bytes = req.max_response_bytes;

        let handle = shared_http_handle()?;
        let (res_tx, res_rx) = std::sync::mpsc::sync_channel::<Result<HttpResponse, HttpError>>(1);

        handle.spawn(async move {
            let outer = tokio::time::timeout(Duration::from_millis(total_ms), async move {
                let (dial_host, dial_port, use_connect_tunnel) = match proxy {
                    Some(ref p) => (p.host.clone(), p.port, is_https),
                    None => (host.clone(), port, false),
                };
                let connect = tokio::time::timeout(
                    Duration::from_millis(connect_ms),
                    tokio::net::TcpStream::connect((dial_host.as_str(), dial_port)),
                )
                .await
                .map_err(|_| {
                    HttpError::Timeout(format!("connect timed out after {connect_ms} ms"))
                })?;
                let mut tcp = connect.map_err(map_io_error)?;
                if use_connect_tunnel {
                    open_http_connect_tunnel(
                        &mut tcp,
                        &host,
                        port,
                        Duration::from_millis(connect_ms),
                    )
                    .await
                    .map_err(HttpError::Transport)?;
                }

                let mut sender = if is_https {
                    let mut tls_builder = native_tls::TlsConnector::builder();
                    if allow_insecure_loopback {
                        tls_builder.danger_accept_invalid_certs(true);
                        tls_builder.danger_accept_invalid_hostnames(true);
                    }
                    let native = tls_builder
                        .build()
                        .map_err(|e| HttpError::Tls(e.to_string()))?;
                    let connector = tokio_native_tls::TlsConnector::from(native);
                    let tls = tokio::time::timeout(
                        Duration::from_millis(read_ms),
                        connector.connect(&host, tcp),
                    )
                    .await
                    .map_err(|_| HttpError::Timeout("TLS handshake timed out".to_string()))?
                    .map_err(|e| HttpError::Tls(e.to_string()))?;
                    let (sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(tls))
                        .await
                        .map_err(map_hyper_error)?;
                    tokio::spawn(async move {
                        let _ = conn.await;
                    });
                    sender
                } else {
                    let (sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(tcp))
                        .await
                        .map_err(map_hyper_error)?;
                    tokio::spawn(async move {
                        let _ = conn.await;
                    });
                    sender
                };

                let exchange = async move {
                    let resp = sender
                        .send_request(http_req)
                        .await
                        .map_err(map_hyper_error)?;
                    let status = resp.status().as_u16();
                    let headers = resp
                        .headers()
                        .iter()
                        .map(|(k, v)| {
                            (
                                k.as_str().to_string(),
                                String::from_utf8_lossy(v.as_bytes()).to_string(),
                            )
                        })
                        .collect::<Vec<_>>();
                    let mut body = resp.into_body();
                    let mut out = Vec::new();
                    while let Some(frame) = body.frame().await {
                        let frame = frame.map_err(map_hyper_error)?;
                        if let Some(data) = frame.data_ref() {
                            if out.len().saturating_add(data.len()) > max_bytes {
                                return Err(HttpError::ResponseTooLarge { limit: max_bytes });
                            }
                            out.extend_from_slice(data);
                        }
                    }
                    Ok(HttpResponse {
                        status,
                        headers,
                        body: out,
                    })
                };
                tokio::time::timeout(Duration::from_millis(read_ms), exchange)
                    .await
                    .map_err(|_| {
                        HttpError::Timeout(format!("request timed out after {read_ms} ms"))
                    })?
            })
            .await;
            let result = match outer {
                Ok(result) => result,
                Err(_) => Err(HttpError::Timeout(format!(
                    "total request timed out after {total_ms} ms"
                ))),
            };
            let _ = res_tx.send(result);
        });
        res_rx
            .recv()
            .map_err(|_| HttpError::Transport("macOS HTTP runtime channel closed".to_string()))
            .and_then(|res| res)
    }
}

#[cfg(test)]
mod tests {
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::thread;

    use super::*;

    #[test]
    fn rejects_insecure_flag_for_non_loopback() {
        let transport = HttpMacTransport::new();
        for url in [
            "https://open.volcengineapi.com/",
            "https://127.0.0.2:443/rpc",
            "https://192.168.1.1/rpc",
        ] {
            let req = HttpRequest::get(url).with_localhost_insecure(true);
            assert!(matches!(
                transport.send(&req),
                Err(HttpError::InsecureNonLoopback(_))
            ));
        }
    }

    #[test]
    fn strict_loopback_tls_host_guard_and_loopback_flag() {
        for host in ["127.0.0.1", "::1", "localhost", "LOCALHOST"] {
            assert!(is_strict_loopback_tls_host(host));
        }
        for host in [
            "127.0.0.2",
            "0.0.0.0",
            "example.com",
            "127.0.0.1.evil.com",
            "[127.0.0.1]",
        ] {
            assert!(!is_strict_loopback_tls_host(host));
        }
        let listener = TcpListener::bind("127.0.0.1:0");
        let port = match listener {
            Ok(l) => {
                let p = l.local_addr().map(|a| a.port()).unwrap_or(1);
                drop(l);
                p
            }
            Err(_) => 1,
        };
        let transport = HttpMacTransport::new();
        let req = HttpRequest::get(format!("https://127.0.0.1:{port}/rpc"))
            .with_localhost_insecure(true)
            .with_timeouts(100, 100);
        let err = transport.send(&req);
        assert!(err.is_err());
        assert!(!matches!(err, Err(HttpError::InsecureNonLoopback(_))));
    }

    #[test]
    fn roundtrips_local_http_and_enforces_size_limit() -> Result<(), Box<dyn std::error::Error>> {
        let listener = TcpListener::bind("127.0.0.1:0")?;
        let addr = listener.local_addr()?;
        let handle = thread::spawn(move || {
            for _ in 0..2 {
                if let Ok((mut stream, _)) = listener.accept() {
                    let mut buf = [0u8; 2048];
                    let _ = stream.read(&mut buf);
                    let body = r#"{"status":"ok","value":42}"#;
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nRetry-After: 7\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                        body.len(),
                        body
                    );
                    let _ = stream.write_all(resp.as_bytes());
                }
            }
        });
        let transport = HttpMacTransport::new();
        let url = format!("http://127.0.0.1:{}/probe", addr.port());
        let resp = transport.send(
            &HttpRequest::get(&url)
                .with_header("X-Test", "mac")
                .with_bypass_proxy(true),
        )?;
        assert_eq!(resp.status, 200);
        assert_eq!(resp.header("retry-after"), Some("7"));
        assert_eq!(
            std::str::from_utf8(&resp.body)?,
            r#"{"status":"ok","value":42}"#
        );
        let too_large = transport.send(
            &HttpRequest::get(&url)
                .with_bypass_proxy(true)
                .with_max_response_bytes(8),
        );
        assert!(matches!(
            too_large,
            Err(HttpError::ResponseTooLarge { limit: 8 })
        ));
        let _ = handle.join();
        Ok(())
    }

    #[test]
    fn enforces_read_timeout() -> Result<(), Box<dyn std::error::Error>> {
        let listener = TcpListener::bind("127.0.0.1:0")?;
        let addr = listener.local_addr()?;
        let handle = thread::spawn(move || {
            if let Ok((_stream, _)) = listener.accept() {
                thread::sleep(Duration::from_millis(350));
            }
        });
        let transport = HttpMacTransport::new();
        let url = format!("http://127.0.0.1:{}/slow", addr.port());
        let res = transport.send(&HttpRequest::get(&url).with_timeouts(150, 80));
        assert!(matches!(res, Err(HttpError::Timeout(_))));
        let _ = handle.join();
        Ok(())
    }

    #[test]
    fn host_header_formatting_handles_ipv6_and_default_ports() {
        assert_eq!(format_host_header("example.com", 443, true), "example.com");
        assert_eq!(
            format_host_header("example.com", 8443, true),
            "example.com:8443"
        );
        assert_eq!(format_host_header("::1", 8080, false), "[::1]:8080");
    }

    #[test]
    fn disable_cookies_strips_cookie_and_dedups_user_agent(
    ) -> Result<(), Box<dyn std::error::Error>> {
        let listener = TcpListener::bind("127.0.0.1:0")?;
        let addr = listener.local_addr()?;
        let (tx, rx) = std::sync::mpsc::channel();
        let handle = thread::spawn(move || {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut buf = [0u8; 2048];
                let n = stream.read(&mut buf).unwrap_or(0);
                let _ = tx.send(String::from_utf8_lossy(&buf[..n]).to_ascii_lowercase());
                let body = r#"{"ok":true}"#;
                let resp = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                    body.len(),
                    body
                );
                let _ = stream.write_all(resp.as_bytes());
            }
        });
        let transport = HttpMacTransport::new();
        let url = format!("http://127.0.0.1:{}/nocookie", addr.port());
        let resp = transport.send(
            &HttpRequest::get(&url)
                .with_bypass_proxy(true)
                .with_disable_cookies(true)
                .with_header("Cookie", "sid=secret")
                .with_header("User-Agent", "TokenPlanMonitor/0.4"),
        )?;
        assert_eq!(resp.status, 200);
        let req_wire = rx.recv()?;
        assert!(!req_wire.contains("\ncookie:"));
        assert_eq!(req_wire.matches("\nuser-agent:").count(), 1);
        let _ = handle.join();
        Ok(())
    }
}
