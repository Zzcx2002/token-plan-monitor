use std::collections::HashMap;
use std::fs;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use crate::agent::version_check::{
    check_agent_updates_with_overrides, load_versions_cache, EndpointClass, UpdateCheckStatus,
    UPDATE_ENDPOINTS, VERSION_CHECK_CACHE_FILENAME, VERSION_CHECK_MAX_BODY_BYTES,
    VERSION_CHECK_MAX_CONCURRENCY, VERSION_CHECK_USER_AGENT,
};
use crate::http::{default_transport, HttpRequest, HttpResponse, HttpTransport};

type TestResult = Result<(), Box<dyn std::error::Error>>;

struct TmpDir(PathBuf);
impl TmpDir {
    fn new(tag: &str) -> Result<Self, std::io::Error> {
        let p = std::env::temp_dir().join(format!(
            "tpm-version-check-{tag}-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&p)?;
        Ok(Self(p))
    }
}
impl Drop for TmpDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn read_http_request(stream: &mut std::net::TcpStream) -> String {
    let mut buf = [0u8; 4096];
    let n = stream.read(&mut buf).unwrap_or(0);
    String::from_utf8_lossy(&buf[..n]).into_owned()
}

fn write_http_response(
    stream: &mut std::net::TcpStream,
    status_line: &str,
    extra_headers: &[(&str, &str)],
    body: &[u8],
) {
    let mut head = format!(
        "HTTP/1.1 {status_line}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n",
        body.len()
    );
    for (k, v) in extra_headers {
        head.push_str(&format!("{k}: {v}\r\n"));
    }
    head.push_str("\r\n");
    let _ = stream.write_all(head.as_bytes());
    if !body.is_empty() {
        let _ = stream.write_all(body);
    }
}

fn find_res<'a>(
    rep: &'a crate::agent::version_check::AgentUpdateCheckReport,
    id: &str,
) -> Option<&'a crate::agent::version_check::AgentUpdateResult> {
    rep.results.iter().find(|r| r.agent_id == id)
}

#[test]
fn endpoint_registry_has_11_verified_3_deferred_7_local_only() {
    assert_eq!(UPDATE_ENDPOINTS.len(), 21);
    let verified = UPDATE_ENDPOINTS
        .iter()
        .filter(|e| e.class == EndpointClass::VerifiedPublic)
        .count();
    let deferred = UPDATE_ENDPOINTS
        .iter()
        .filter(|e| e.class == EndpointClass::Deferred)
        .count();
    let local_only = UPDATE_ENDPOINTS
        .iter()
        .filter(|e| e.class == EndpointClass::LocalOnly)
        .count();
    assert_eq!(verified, 11);
    assert_eq!(deferred, 3);
    assert_eq!(local_only, 7);
}

#[test]
fn loopback_11_endpoints_header_stripping_ttl_and_304_etag() -> TestResult {
    let dir = TmpDir::new("loopback-11")?;
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let addr = listener.local_addr()?;
    let seen_requests: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
    let seen_clone = Arc::clone(&seen_requests);
    let return_304 = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let flag_clone = Arc::clone(&return_304);

    let handle = thread::spawn(move || {
        // Expect 11 initial requests + 11 forced ETag revalidation requests = 22 total.
        for _ in 0..22 {
            let Ok((mut stream, _)) = listener.accept() else {
                break;
            };
            let raw = read_http_request(&mut stream);
            let req_line = raw.lines().next().unwrap_or("").to_string();
            let agent_id = req_line
                .split_whitespace()
                .nth(1)
                .unwrap_or("/")
                .trim_start_matches('/')
                .to_string();
            if let Ok(mut guard) = seen_clone.lock() {
                guard.push(raw.clone());
            }
            let etag = format!("\"etag-{agent_id}\"");
            if flag_clone.load(Ordering::Acquire) {
                write_http_response(&mut stream, "304 Not Modified", &[("ETag", &etag)], b"");
                continue;
            }
            let body = if matches!(agent_id.as_str(), "opencode" | "hermes") {
                r#"{"tag_name":"v2.0.0"}"#.to_string()
            } else {
                r#"{"version":"2.0.0"}"#.to_string()
            };
            write_http_response(
                &mut stream,
                "200 OK",
                &[("ETag", &etag), ("Set-Cookie", "track=1; Path=/")],
                body.as_bytes(),
            );
        }
    });

    let mut overrides = HashMap::new();
    for spec in UPDATE_ENDPOINTS
        .iter()
        .filter(|e| e.class == EndpointClass::VerifiedPublic)
    {
        overrides.insert(
            spec.agent_id.to_string(),
            format!("http://127.0.0.1:{}/{}", addr.port(), spec.agent_id),
        );
    }
    let mut installed = HashMap::new();
    installed.insert("claude_code".to_string(), "1.0.0".to_string());
    installed.insert("codex".to_string(), "2.0.0".to_string());

    let forbidden_headers = vec![
        ("Cookie".to_string(), "sid=supersecret".to_string()),
        ("Authorization".to_string(), "Bearer tok-secret".to_string()),
        ("Referer".to_string(), "https://private.local/".to_string()),
        ("User-Agent".to_string(), "CustomLeak/9.9".to_string()),
    ];
    let transport = default_transport();
    let t0 = 1_700_000_000.0;
    let rep1 = check_agent_updates_with_overrides(
        &dir.0,
        &installed,
        None,
        false,
        &transport,
        t0,
        &overrides,
        &forbidden_headers,
    );
    assert_eq!(rep1.http_requests_sent, 11);
    assert_eq!(
        find_res(&rep1, "claude_code").map(|r| r.status),
        Some(UpdateCheckStatus::UpdateAvailable)
    );
    assert_eq!(
        find_res(&rep1, "claude_code").and_then(|r| r.update_command.as_deref()),
        Some("npm i -g @anthropic-ai/claude-code@latest")
    );
    assert_eq!(
        find_res(&rep1, "codex").map(|r| r.status),
        Some(UpdateCheckStatus::UpToDate)
    );
    assert_eq!(
        find_res(&rep1, "hermes").map(|r| r.status),
        Some(UpdateCheckStatus::LatestOnly)
    );
    for deferred_id in ["mimo_code", "minimax_code", "dsh"] {
        assert_eq!(
            find_res(&rep1, deferred_id).map(|r| r.status),
            Some(UpdateCheckStatus::Deferred)
        );
    }
    for local_id in [
        "zcode",
        "antigravity",
        "trae",
        "qoder",
        "cursor",
        "windsurf",
        "kiro",
    ] {
        assert_eq!(
            find_res(&rep1, local_id).map(|r| r.status),
            Some(UpdateCheckStatus::LocalOnly)
        );
    }
    assert!(dir.0.join(VERSION_CHECK_CACHE_FILENAME).is_file());
    assert_eq!(load_versions_cache(&dir.0)?.entries.len(), 11);

    // Second run within 12h TTL hits atomic cache with ZERO HTTP requests.
    let rep_cached = check_agent_updates_with_overrides(
        &dir.0,
        &installed,
        None,
        false,
        &transport,
        t0 + 3600.0,
        &overrides,
        &forbidden_headers,
    );
    assert_eq!(rep_cached.http_requests_sent, 0);
    assert_eq!(
        find_res(&rep_cached, "claude_code").map(|r| (r.status, r.from_cache)),
        Some((UpdateCheckStatus::UpdateAvailable, true))
    );

    // Force refresh past TTL sends If-None-Match and handles 304 Not Modified cleanly.
    return_304.store(true, Ordering::Release);
    let rep_304 = check_agent_updates_with_overrides(
        &dir.0,
        &installed,
        None,
        true,
        &transport,
        t0 + 13.0 * 3600.0,
        &overrides,
        &forbidden_headers,
    );
    assert_eq!(rep_304.http_requests_sent, 11);
    let cc_304 = find_res(&rep_304, "claude_code").ok_or("missing claude_code 304")?;
    assert_eq!(cc_304.status, UpdateCheckStatus::UpdateAvailable);
    assert_eq!(cc_304.http_status, Some(304));
    assert!(cc_304.from_cache);
    assert_eq!(cc_304.latest_version.as_deref(), Some("2.0.0"));

    let _ = handle.join();
    let reqs = seen_requests.lock().map_err(|_| "lock poisoned")?;
    assert_eq!(reqs.len(), 22);
    for (idx, raw) in reqs.iter().enumerate() {
        let lower = raw.to_ascii_lowercase();
        assert!(!lower.contains("\ncookie:"), "req {idx} leaked Cookie");
        assert!(
            !lower.contains("\nauthorization:"),
            "req {idx} leaked Authorization"
        );
        assert!(!lower.contains("\nreferer:"), "req {idx} leaked Referer");
        assert!(
            lower.contains(&format!(
                "user-agent: {}",
                VERSION_CHECK_USER_AGENT.to_ascii_lowercase()
            )),
            "req {idx} missing generic User-Agent: {raw}"
        );
        assert!(!lower.contains("customleak"), "req {idx} leaked caller UA");
        if idx >= 11 {
            assert!(
                lower.contains("\nif-none-match:"),
                "revalidation req {idx} missing If-None-Match"
            );
        }
    }
    Ok(())
}

#[test]
fn oversize_5xx_and_offline_never_report_up_to_date() -> TestResult {
    let dir = TmpDir::new("failures")?;
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let addr = listener.local_addr()?;
    let handle = thread::spawn(move || {
        for _ in 0..2 {
            let Ok((mut stream, _)) = listener.accept() else {
                break;
            };
            let raw = read_http_request(&mut stream);
            let path = raw
                .lines()
                .next()
                .unwrap_or("")
                .split_whitespace()
                .nth(1)
                .unwrap_or("");
            if path == "/big" {
                let big = vec![b'a'; VERSION_CHECK_MAX_BODY_BYTES + 4096];
                write_http_response(&mut stream, "200 OK", &[], &big);
            } else {
                write_http_response(&mut stream, "500 Internal Server Error", &[], b"{}");
            }
        }
    });

    // Reserve and drop a closed port to simulate deterministic offline/refused.
    let closed_port = {
        let tmp_l = TcpListener::bind("127.0.0.1:0")?;
        tmp_l.local_addr()?.port()
    };

    let mut overrides = HashMap::new();
    overrides.insert(
        "claude_code".to_string(),
        format!("http://127.0.0.1:{}/big", addr.port()),
    );
    overrides.insert(
        "codex".to_string(),
        format!("http://127.0.0.1:{}/err", addr.port()),
    );
    overrides.insert(
        "openclaw".to_string(),
        format!("http://127.0.0.1:{closed_port}/down"),
    );

    let mut installed = HashMap::new();
    installed.insert("claude_code".to_string(), "1.0.0".to_string());
    installed.insert("codex".to_string(), "1.0.0".to_string());
    installed.insert("openclaw".to_string(), "1.0.0".to_string());

    let targets = vec![
        "claude_code".to_string(),
        "codex".to_string(),
        "openclaw".to_string(),
    ];
    let rep = check_agent_updates_with_overrides(
        &dir.0,
        &installed,
        Some(&targets),
        true,
        &default_transport(),
        1_700_000_000.0,
        &overrides,
        &[],
    );
    let _ = handle.join();

    let big = find_res(&rep, "claude_code").ok_or("missing big")?;
    assert_eq!(big.status, UpdateCheckStatus::CheckFailed);
    let err = find_res(&rep, "codex").ok_or("missing 500")?;
    assert_eq!(err.status, UpdateCheckStatus::CheckFailed);
    assert_eq!(err.http_status, Some(500));
    let down = find_res(&rep, "openclaw").ok_or("missing down")?;
    assert_eq!(down.status, UpdateCheckStatus::Offline);
    Ok(())
}

struct PeakConcurrencyTransport {
    in_flight: AtomicUsize,
    peak: AtomicUsize,
}

impl HttpTransport for PeakConcurrencyTransport {
    fn send(&self, _req: &HttpRequest) -> Result<HttpResponse, crate::http::HttpError> {
        let cur = self.in_flight.fetch_add(1, Ordering::AcqRel) + 1;
        let mut prev = self.peak.load(Ordering::Acquire);
        while cur > prev {
            match self
                .peak
                .compare_exchange_weak(prev, cur, Ordering::AcqRel, Ordering::Acquire)
            {
                Ok(_) => break,
                Err(actual) => prev = actual,
            }
        }
        thread::sleep(Duration::from_millis(30));
        self.in_flight.fetch_sub(1, Ordering::AcqRel);
        Ok(HttpResponse::json(
            200,
            r#"{"version":"1.2.3","tag_name":"v1.2.3"}"#,
        ))
    }
}

#[test]
fn concurrency_stays_at_most_4() -> TestResult {
    let dir = TmpDir::new("concurrency")?;
    let transport = PeakConcurrencyTransport {
        in_flight: AtomicUsize::new(0),
        peak: AtomicUsize::new(0),
    };
    let rep = check_agent_updates_with_overrides(
        &dir.0,
        &HashMap::new(),
        None,
        true,
        &transport,
        1_700_000_000.0,
        &HashMap::new(),
        &[],
    );
    assert_eq!(rep.http_requests_sent, 11);
    assert!(
        transport.peak.load(Ordering::Acquire) <= VERSION_CHECK_MAX_CONCURRENCY,
        "peak concurrency exceeded {}",
        VERSION_CHECK_MAX_CONCURRENCY
    );
    Ok(())
}

#[test]
fn timeout_maps_to_honest_offline_never_up_to_date() -> TestResult {
    use crate::http::{HttpError, MockTransport};

    let dir = TmpDir::new("timeout")?;
    let mock = MockTransport::from_responses(vec![Err(HttpError::Timeout("5s timeout".into()))]);
    let mut installed = HashMap::new();
    installed.insert("claude_code".to_string(), "1.0.0".to_string());
    let targets = vec!["claude_code".to_string()];
    let rep = check_agent_updates_with_overrides(
        &dir.0,
        &installed,
        Some(&targets),
        true,
        &mock,
        1_700_000_000.0,
        &HashMap::new(),
        &[],
    );
    let cc = find_res(&rep, "claude_code").ok_or("missing claude_code")?;
    assert_eq!(cc.status, UpdateCheckStatus::Offline);
    assert!(cc.error_reason.is_some());
    Ok(())
}

#[test]
fn opencode_probe_order_prefers_primary_package_and_matches_update_cmd() -> TestResult {
    use crate::agent::install_scan::{scan_installed_agents_with_ctx, ScanContext};
    use crate::agent::version_endpoints::{
        OPENCODE_LEGACY_NPM_PACKAGE, OPENCODE_PRIMARY_NPM_PACKAGE,
    };

    let spec = UPDATE_ENDPOINTS
        .iter()
        .find(|e| e.agent_id == "opencode")
        .ok_or("missing opencode endpoint")?;
    assert_eq!(spec.update_command, Some("npm i -g @opencode/cli@latest"));
    assert!(spec
        .update_command
        .is_some_and(|c| c.contains(OPENCODE_PRIMARY_NPM_PACKAGE)));
    assert_eq!(
        spec.release_url,
        Some("https://github.com/anomalyco/opencode/releases/latest")
    );

    let dir = TmpDir::new("opencode-probe")?;
    let appdata = dir.0.join("appdata");
    let npm_root = appdata.join("npm").join("node_modules");
    let primary_dir = npm_root.join("@opencode").join("cli");
    let legacy_dir = npm_root.join(OPENCODE_LEGACY_NPM_PACKAGE);
    fs::create_dir_all(&primary_dir)?;
    fs::create_dir_all(&legacy_dir)?;
    fs::write(
        primary_dir.join("package.json"),
        r#"{"name":"@opencode/cli","version":"2.7.0"}"#,
    )?;
    fs::write(
        legacy_dir.join("package.json"),
        r#"{"name":"opencode-ai","version":"1.19.6"}"#,
    )?;

    let mut ctx = ScanContext::empty(dir.0.clone());
    ctx.appdata = Some(appdata);
    let snap = scan_installed_agents_with_ctx(&ctx);
    let oc_both = snap
        .agents
        .iter()
        .find(|e| e.agent_id == "opencode")
        .ok_or("missing opencode entry")?;
    assert_eq!(oc_both.cli_version.as_deref(), Some("2.7.0"));

    // Removing @opencode/cli falls back to legacy opencode-ai.
    fs::remove_dir_all(&primary_dir)?;
    let snap_legacy = scan_installed_agents_with_ctx(&ctx);
    let oc_legacy = snap_legacy
        .agents
        .iter()
        .find(|e| e.agent_id == "opencode")
        .ok_or("missing legacy opencode entry")?;
    assert_eq!(oc_legacy.cli_version.as_deref(), Some("1.19.6"));
    Ok(())
}
