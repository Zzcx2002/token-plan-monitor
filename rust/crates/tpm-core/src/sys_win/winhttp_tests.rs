use std::io::{Read, Write};
use std::net::TcpListener;
use std::thread;

use super::*;

#[test]
fn winhttp_rejects_insecure_flag_for_non_loopback() {
    let transport = WinHttpTransport::new();
    let req = HttpRequest::get("https://open.volcengineapi.com/").with_localhost_insecure(true);
    let res = transport.send(&req);
    assert!(matches!(res, Err(HttpError::InsecureNonLoopback(_))));
}

#[test]
fn winhttp_roundtrips_local_http_server_and_enforces_size_limit(
) -> Result<(), Box<dyn std::error::Error>> {
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let addr = listener.local_addr()?;

    let handle = thread::spawn(move || {
        for _ in 0..2 {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut buf = [0u8; 1024];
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

    let transport = WinHttpTransport::new();
    let url = format!("http://127.0.0.1:{}/probe", addr.port());
    let resp = transport.send(
        &HttpRequest::get(&url)
            .with_bypass_proxy(true)
            .with_header("X-Test", "winhttp"),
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
fn winhttp_roundtrips_ipv6_loopback_server() -> Result<(), Box<dyn std::error::Error>> {
    let listener = TcpListener::bind("[::1]:0")?;
    let addr = listener.local_addr()?;

    let handle = thread::spawn(move || {
        if let Ok((mut stream, _)) = listener.accept() {
            let mut buf = [0u8; 1024];
            let _ = stream.read(&mut buf);
            let body = r#"{"ipv6":"ok"}"#;
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                body.len(),
                body
            );
            let _ = stream.write_all(resp.as_bytes());
        }
    });

    let transport = WinHttpTransport::new();
    let url = format!("http://[::1]:{}/v6", addr.port());
    let resp = transport.send(&HttpRequest::get(&url).with_bypass_proxy(true))?;
    assert_eq!(resp.status, 200);
    assert_eq!(std::str::from_utf8(&resp.body)?, r#"{"ipv6":"ok"}"#);

    let _ = handle.join();
    Ok(())
}

#[test]
fn winhttp_policy_forces_no_proxy_for_insecure_localhost_and_clamps_zero_timeout() {
    let normal = HttpRequest::get("https://open.volcengineapi.com/");
    assert_eq!(
        resolve_access_type(&normal),
        WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY
    );

    let insecure_only =
        HttpRequest::get("https://127.0.0.1:54321/rpc").with_localhost_insecure(true);
    assert!(!insecure_only.bypass_proxy);
    assert_eq!(
        resolve_access_type(&insecure_only),
        WINHTTP_ACCESS_TYPE_NO_PROXY
    );

    assert_eq!(clamp_winhttp_timeout_ms(0), 1);
    assert_eq!(clamp_winhttp_timeout_ms(5000), 5000);
    assert_eq!(format_connect_host("::1"), "[::1]");
    assert_eq!(format_connect_host("[::1]"), "[::1]");
    assert_eq!(format_connect_host("127.0.0.1"), "127.0.0.1");
    assert_eq!(
        resolve_disable_features(&normal),
        WINHTTP_DISABLE_REDIRECTS | WINHTTP_DISABLE_COOKIES_FLAG
    );
    let allow_cookie = normal.clone().with_disable_cookies(false);
    assert_eq!(
        resolve_disable_features(&allow_cookie),
        WINHTTP_DISABLE_REDIRECTS
    );
}

#[test]
fn winhttp_disable_cookies_strips_cookie_header_on_wire() -> Result<(), Box<dyn std::error::Error>>
{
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
    let transport = WinHttpTransport::new();
    let url = format!("http://127.0.0.1:{}/nocookie", addr.port());
    let resp = transport.send(
        &HttpRequest::get(&url)
            .with_bypass_proxy(true)
            .with_disable_cookies(true)
            .with_header("Cookie", "sid=secret"),
    )?;
    assert_eq!(resp.status, 200);
    let req_wire = rx.recv()?;
    assert!(!req_wire.contains("\ncookie:"), "leaked cookie: {req_wire}");
    let _ = handle.join();
    Ok(())
}
