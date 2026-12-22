//! Windows native WinHTTP transport (`winhttp.dll`).
//!
//! Zero OpenSSL/rustls overhead, automatically inherits OS proxy & Windows Root CA
//! trust store, uses RAII `HINTERNET` guards, disables auto-redirects, enforces
//! timeouts and response body caps, and permits self-signed TLS ONLY when
//! `allow_localhost_insecure` is explicitly set for a validated loopback host.

use std::ffi::c_void;
use std::ptr::{null, null_mut};

use windows_sys::Win32::Foundation::GetLastError;
use windows_sys::Win32::Networking::WinHttp::{
    WinHttpAddRequestHeaders, WinHttpCloseHandle, WinHttpConnect, WinHttpOpen, WinHttpOpenRequest,
    WinHttpQueryDataAvailable, WinHttpQueryHeaders, WinHttpReadData, WinHttpReceiveResponse,
    WinHttpSendRequest, WinHttpSetOption, WinHttpSetTimeouts, ERROR_WINHTTP_CANNOT_CONNECT,
    ERROR_WINHTTP_CLIENT_AUTH_CERT_NEEDED, ERROR_WINHTTP_CONNECTION_ERROR,
    ERROR_WINHTTP_NAME_NOT_RESOLVED, ERROR_WINHTTP_SECURE_CERT_CN_INVALID,
    ERROR_WINHTTP_SECURE_CERT_DATE_INVALID, ERROR_WINHTTP_SECURE_CERT_REVOKED,
    ERROR_WINHTTP_SECURE_CERT_REV_FAILED, ERROR_WINHTTP_SECURE_CHANNEL_ERROR,
    ERROR_WINHTTP_SECURE_FAILURE, ERROR_WINHTTP_SECURE_INVALID_CA,
    ERROR_WINHTTP_SECURE_INVALID_CERT, ERROR_WINHTTP_TIMEOUT, SECURITY_FLAG_IGNORE_CERT_CN_INVALID,
    SECURITY_FLAG_IGNORE_CERT_DATE_INVALID, SECURITY_FLAG_IGNORE_CERT_WRONG_USAGE,
    SECURITY_FLAG_IGNORE_UNKNOWN_CA, WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
    WINHTTP_ACCESS_TYPE_NO_PROXY, WINHTTP_ADDREQ_FLAG_ADD, WINHTTP_ADDREQ_FLAG_REPLACE,
    WINHTTP_DISABLE_REDIRECTS, WINHTTP_FLAG_SECURE, WINHTTP_OPTION_DISABLE_FEATURE,
    WINHTTP_OPTION_SECURITY_FLAGS, WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_QUERY_RAW_HEADERS_CRLF,
    WINHTTP_QUERY_STATUS_CODE,
};

use crate::http::{
    is_loopback_host, parse_and_validate_http_url, validate_request_headers, HttpError,
    HttpRequest, HttpResponse, HttpTransport,
};
use crate::sys_win::to_wide_nul;

const DEFAULT_USER_AGENT: &str = "TokenPlanMonitor/1.0 (WinHTTP)";
const READ_CHUNK_SIZE: usize = 16 * 1024;
const MAX_RESPONSE_HEADER_BYTES: usize = 256 * 1024;
const ERROR_INSUFFICIENT_BUFFER: u32 = 122;

fn resolve_access_type(req: &HttpRequest) -> u32 {
    if req.bypass_proxy || req.allow_localhost_insecure {
        WINHTTP_ACCESS_TYPE_NO_PROXY
    } else {
        WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY
    }
}

fn clamp_winhttp_timeout_ms(timeout_ms: u32) -> i32 {
    timeout_ms.clamp(1, i32::MAX as u32) as i32
}

fn format_connect_host(host: &str) -> String {
    if host.contains(':') && !host.starts_with('[') {
        format!("[{host}]")
    } else {
        host.to_string()
    }
}

/// RAII wrapper around a WinHTTP `HINTERNET` handle.
struct HInternet(*mut c_void);

impl HInternet {
    fn new(handle: *mut c_void, context: &str) -> Result<Self, HttpError> {
        if handle.is_null() {
            // SAFETY: `GetLastError` reads the calling thread's last-error slot.
            let code = unsafe { GetLastError() };
            return Err(map_winhttp_error(code, context));
        }
        Ok(Self(handle))
    }

    fn raw(&self) -> *mut c_void {
        self.0
    }
}

impl Drop for HInternet {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: `self.0` is a valid non-null WinHTTP handle owned uniquely by `Self`.
            unsafe {
                WinHttpCloseHandle(self.0);
            }
            self.0 = null_mut();
        }
    }
}

/// Native Windows WinHTTP implementation of [`HttpTransport`].
#[derive(Debug, Clone)]
pub struct WinHttpTransport {
    user_agent: String,
}

impl Default for WinHttpTransport {
    fn default() -> Self {
        Self::new()
    }
}

impl WinHttpTransport {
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
}

impl HttpTransport for WinHttpTransport {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        let parsed = parse_and_validate_http_url(&req.url, req.allow_localhost_insecure)?;
        validate_request_headers(&req.headers)?;

        let ua_wide = to_wide_nul(&self.user_agent);
        let access_type = resolve_access_type(req);
        // SAFETY: `ua_wide` is a NUL-terminated UTF-16 string; proxy pointers are null when using
        // AUTOMATIC_PROXY or NO_PROXY.
        let session = HInternet::new(
            unsafe { WinHttpOpen(ua_wide.as_ptr(), access_type, null(), null(), 0) },
            "WinHttpOpen",
        )?;

        let connect_ms = clamp_winhttp_timeout_ms(req.connect_timeout_ms);
        let read_ms = clamp_winhttp_timeout_ms(req.read_timeout_ms);
        // SAFETY: `session.raw()` is a valid WinHTTP session handle.
        let timeout_ok =
            unsafe { WinHttpSetTimeouts(session.raw(), connect_ms, connect_ms, read_ms, read_ms) };
        if timeout_ok == 0 {
            // SAFETY: `GetLastError` reads the calling thread's last-error slot.
            let code = unsafe { GetLastError() };
            return Err(map_winhttp_error(code, "WinHttpSetTimeouts"));
        }

        let connect_host = format_connect_host(&parsed.host);
        let host_wide = to_wide_nul(&connect_host);
        // SAFETY: `session.raw()` is valid and `host_wide` is NUL-terminated UTF-16.
        let connect = HInternet::new(
            unsafe { WinHttpConnect(session.raw(), host_wide.as_ptr(), parsed.port, 0) },
            "WinHttpConnect",
        )?;

        let method_wide = to_wide_nul(req.method.as_str());
        let path_wide = to_wide_nul(&parsed.path_and_query);
        let open_flags = if parsed.is_https {
            WINHTTP_FLAG_SECURE
        } else {
            0
        };
        // SAFETY: `connect.raw()` is valid; `method_wide` and `path_wide` are NUL-terminated UTF-16.
        let request = HInternet::new(
            unsafe {
                WinHttpOpenRequest(
                    connect.raw(),
                    method_wide.as_ptr(),
                    path_wide.as_ptr(),
                    null(),
                    null(),
                    null(),
                    open_flags,
                )
            },
            "WinHttpOpenRequest",
        )?;

        // Disable automatic redirects so bearer/CSRF headers can never leak across origins.
        let disable_redirects: u32 = WINHTTP_DISABLE_REDIRECTS;
        // SAFETY: `request.raw()` is valid and `disable_redirects` is a valid `u32` buffer.
        let redir_ok = unsafe {
            WinHttpSetOption(
                request.raw(),
                WINHTTP_OPTION_DISABLE_FEATURE,
                (&disable_redirects as *const u32).cast::<c_void>(),
                std::mem::size_of::<u32>() as u32,
            )
        };
        if redir_ok == 0 {
            // SAFETY: `GetLastError` reads the calling thread's last-error slot.
            let code = unsafe { GetLastError() };
            return Err(map_winhttp_error(
                code,
                "WinHttpSetOption(DISABLE_REDIRECTS)",
            ));
        }

        // Strict TLS guard: ignore self-signed cert flags ONLY for explicit loopback RPCs.
        if parsed.is_https && req.allow_localhost_insecure {
            if !is_loopback_host(&parsed.host) {
                return Err(HttpError::InsecureNonLoopback(parsed.host));
            }
            let sec_flags: u32 = SECURITY_FLAG_IGNORE_UNKNOWN_CA
                | SECURITY_FLAG_IGNORE_CERT_CN_INVALID
                | SECURITY_FLAG_IGNORE_CERT_DATE_INVALID
                | SECURITY_FLAG_IGNORE_CERT_WRONG_USAGE;
            // SAFETY: `request.raw()` is valid and `sec_flags` is a valid `u32` buffer.
            let sec_ok = unsafe {
                WinHttpSetOption(
                    request.raw(),
                    WINHTTP_OPTION_SECURITY_FLAGS,
                    (&sec_flags as *const u32).cast::<c_void>(),
                    std::mem::size_of::<u32>() as u32,
                )
            };
            if sec_ok == 0 {
                // SAFETY: `GetLastError` reads the calling thread's last-error slot.
                let code = unsafe { GetLastError() };
                return Err(map_winhttp_error(code, "WinHttpSetOption(SECURITY_FLAGS)"));
            }
        }

        for (name, value) in &req.headers {
            // WinHTTP supplies its own Host header from WinHttpConnect; skipping duplicate
            // Host avoids invalid-parameter errors on some Windows builds when Host matches.
            if name.eq_ignore_ascii_case("host") {
                continue;
            }
            let line = format!("{name}: {value}\r\n");
            let wide = to_wide_nul(&line);
            let len_chars = u32::try_from(wide.len().saturating_sub(1))
                .map_err(|_| HttpError::InvalidHeader(name.clone()))?;
            // SAFETY: `request.raw()` is valid and `wide` has at least `len_chars` UTF-16 code units.
            let added = unsafe {
                WinHttpAddRequestHeaders(
                    request.raw(),
                    wide.as_ptr(),
                    len_chars,
                    WINHTTP_ADDREQ_FLAG_ADD | WINHTTP_ADDREQ_FLAG_REPLACE,
                )
            };
            if added == 0 {
                // SAFETY: `GetLastError` reads the calling thread's last-error slot.
                let code = unsafe { GetLastError() };
                return Err(map_winhttp_error(code, "WinHttpAddRequestHeaders"));
            }
        }

        let body_len = u32::try_from(req.body.len())
            .map_err(|_| HttpError::Transport("request body exceeds u32 length".to_string()))?;
        let body_ptr: *const c_void = if req.body.is_empty() {
            null()
        } else {
            req.body.as_ptr().cast::<c_void>()
        };
        // SAFETY: `request.raw()` is valid and `body_ptr` points to `body_len` readable bytes
        // (or is null when `body_len == 0`).
        let sent = unsafe {
            WinHttpSendRequest(request.raw(), null(), 0, body_ptr, body_len, body_len, 0)
        };
        if sent == 0 {
            // SAFETY: `GetLastError` reads the calling thread's last-error slot.
            let code = unsafe { GetLastError() };
            return Err(map_winhttp_error(code, "WinHttpSendRequest"));
        }

        // SAFETY: `request.raw()` is a sent WinHTTP request handle.
        let received = unsafe { WinHttpReceiveResponse(request.raw(), null_mut()) };
        if received == 0 {
            // SAFETY: `GetLastError` reads the calling thread's last-error slot.
            let code = unsafe { GetLastError() };
            return Err(map_winhttp_error(code, "WinHttpReceiveResponse"));
        }

        let status = query_status_code(request.raw())?;
        let headers = query_response_headers(request.raw())?;
        let body = read_response_body(request.raw(), req.max_response_bytes)?;

        Ok(HttpResponse {
            status,
            headers,
            body,
        })
    }
}

fn query_status_code(request: *mut c_void) -> Result<u16, HttpError> {
    let mut status_code: u32 = 0;
    let mut size: u32 = std::mem::size_of::<u32>() as u32;
    // SAFETY: `request` is a received WinHTTP request handle and `status_code` is writable `u32`.
    let ok = unsafe {
        WinHttpQueryHeaders(
            request,
            WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
            null(),
            (&mut status_code as *mut u32).cast::<c_void>(),
            &mut size,
            null_mut(),
        )
    };
    if ok == 0 {
        // SAFETY: `GetLastError` reads the calling thread's last-error slot.
        let code = unsafe { GetLastError() };
        return Err(map_winhttp_error(code, "WinHttpQueryHeaders(STATUS_CODE)"));
    }
    u16::try_from(status_code)
        .map_err(|_| HttpError::Transport(format!("invalid HTTP status: {status_code}")))
}

fn query_response_headers(request: *mut c_void) -> Result<Vec<(String, String)>, HttpError> {
    let mut byte_len: u32 = 0;
    // SAFETY: Size probe call with null buffer returns required byte size in `byte_len`.
    let first = unsafe {
        WinHttpQueryHeaders(
            request,
            WINHTTP_QUERY_RAW_HEADERS_CRLF,
            null(),
            null_mut(),
            &mut byte_len,
            null_mut(),
        )
    };
    if first == 0 {
        // SAFETY: `GetLastError` reads the calling thread's last-error slot.
        let code = unsafe { GetLastError() };
        if code != ERROR_INSUFFICIENT_BUFFER || byte_len == 0 {
            return Ok(Vec::new());
        }
    }
    let raw_bytes = byte_len as usize;
    if raw_bytes > MAX_RESPONSE_HEADER_BYTES {
        return Err(HttpError::ResponseTooLarge {
            limit: MAX_RESPONSE_HEADER_BYTES,
        });
    }
    let u16_len = raw_bytes.div_ceil(2);
    let mut buf = vec![0u16; u16_len];
    let mut actual_bytes =
        u32::try_from(buf.len().saturating_mul(2)).map_err(|_| HttpError::ResponseTooLarge {
            limit: MAX_RESPONSE_HEADER_BYTES,
        })?;
    // SAFETY: `buf` has capacity `actual_bytes` writable bytes for UTF-16 header text.
    let ok = unsafe {
        WinHttpQueryHeaders(
            request,
            WINHTTP_QUERY_RAW_HEADERS_CRLF,
            null(),
            buf.as_mut_ptr().cast::<c_void>(),
            &mut actual_bytes,
            null_mut(),
        )
    };
    if ok == 0 {
        return Ok(Vec::new());
    }
    let written_u16 = (actual_bytes as usize) / 2;
    let slice = &buf[..written_u16.min(buf.len())];
    let text = String::from_utf16_lossy(slice);
    Ok(parse_raw_headers_crlf(&text))
}

fn parse_raw_headers_crlf(raw: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for line in raw.split("\r\n").skip(1) {
        let trimmed = line.trim_end_matches('\0').trim();
        if trimmed.is_empty() {
            continue;
        }
        if let Some((name, value)) = trimmed.split_once(':') {
            let k = name.trim();
            let v = value.trim();
            if !k.is_empty() {
                out.push((k.to_string(), v.to_string()));
            }
        }
    }
    out
}

fn read_response_body(request: *mut c_void, max_bytes: usize) -> Result<Vec<u8>, HttpError> {
    let mut out = Vec::new();
    let mut chunk = vec![0u8; READ_CHUNK_SIZE];
    loop {
        let mut available: u32 = 0;
        // SAFETY: `request` is valid and `available` is writable `u32`.
        let avail_ok = unsafe { WinHttpQueryDataAvailable(request, &mut available) };
        if avail_ok == 0 {
            // SAFETY: `GetLastError` reads the calling thread's last-error slot.
            let code = unsafe { GetLastError() };
            return Err(map_winhttp_error(code, "WinHttpQueryDataAvailable"));
        }
        if available == 0 {
            break;
        }
        let mut remaining = available as usize;
        while remaining > 0 {
            let to_read = remaining.min(chunk.len());
            let mut read_len: u32 = 0;
            // SAFETY: `chunk` has at least `to_read` writable bytes and `read_len` is writable.
            let read_ok = unsafe {
                WinHttpReadData(
                    request,
                    chunk.as_mut_ptr().cast::<c_void>(),
                    to_read as u32,
                    &mut read_len,
                )
            };
            if read_ok == 0 {
                // SAFETY: `GetLastError` reads the calling thread's last-error slot.
                let code = unsafe { GetLastError() };
                return Err(map_winhttp_error(code, "WinHttpReadData"));
            }
            if read_len == 0 {
                return Ok(out);
            }
            let n = read_len as usize;
            if out.len().saturating_add(n) > max_bytes {
                return Err(HttpError::ResponseTooLarge { limit: max_bytes });
            }
            out.extend_from_slice(&chunk[..n]);
            remaining = remaining.saturating_sub(n);
        }
    }
    Ok(out)
}

fn map_winhttp_error(code: u32, context: &str) -> HttpError {
    match code {
        ERROR_WINHTTP_TIMEOUT => HttpError::Timeout(format!("{context} timed out (winerr={code})")),
        ERROR_WINHTTP_CONNECTION_ERROR => {
            HttpError::ConnectionReset(format!("{context} connection reset (winerr={code})"))
        }
        ERROR_WINHTTP_CANNOT_CONNECT | ERROR_WINHTTP_NAME_NOT_RESOLVED => {
            HttpError::Transport(format!("{context} connect failed (winerr={code})"))
        }
        ERROR_WINHTTP_SECURE_FAILURE
        | ERROR_WINHTTP_SECURE_CERT_DATE_INVALID
        | ERROR_WINHTTP_SECURE_CERT_CN_INVALID
        | ERROR_WINHTTP_SECURE_INVALID_CA
        | ERROR_WINHTTP_SECURE_CERT_REV_FAILED
        | ERROR_WINHTTP_SECURE_CHANNEL_ERROR
        | ERROR_WINHTTP_SECURE_INVALID_CERT
        | ERROR_WINHTTP_SECURE_CERT_REVOKED
        | ERROR_WINHTTP_CLIENT_AUTH_CERT_NEEDED => {
            HttpError::Tls(format!("{context} TLS verification failed (winerr={code})"))
        }
        other => HttpError::Transport(format!("{context} failed (winerr={other})")),
    }
}

#[cfg(test)]
mod tests {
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
    }
}
