#![forbid(unsafe_code)]

//! Manual-only official public update checker (11 verified read-only endpoints,
//! 3 conditional deferred, 7 closed-source `Local-Only`) with `12h` TTL + `ETag` `304`
//! atomic cache, cookie/credential stripping, `<= 4` concurrency, `<= 5s` timeout,
//! and `<= 64 KiB` body cap. Zero startup/idle requests.

use std::collections::{BTreeMap, HashMap, VecDeque};
use std::path::Path;
use std::sync::Mutex;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::agent::version_cmp::{is_newer_version, normalize_version_display, parse_version};
use crate::atomic_io::{
    atomic_write_bytes, guard_safe_config_path, read_file_bounded, with_external_config_lock,
    MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::http::{
    is_loopback_host, parse_and_validate_http_url, HttpError, HttpRequest, HttpTransport,
};

pub const VERSION_CHECK_CACHE_FILENAME: &str = "agent_versions_cache.json";
pub const VERSION_CHECK_CACHE_VERSION: u32 = 1;
pub const VERSION_CHECK_CACHE_TTL_SECS: f64 = 12.0 * 3600.0;
pub const VERSION_CHECK_MAX_CONCURRENCY: usize = 4;
pub const VERSION_CHECK_TIMEOUT_MS: u32 = 5_000;
pub const VERSION_CHECK_MAX_BODY_BYTES: usize = 64 * 1024;
pub const VERSION_CHECK_USER_AGENT: &str = "TokenPlanMonitor/0.4";

pub use crate::agent::version_endpoints::{
    endpoint_spec_for, AgentUpdateEndpointSpec, EndpointClass, VersionJsonField, UPDATE_ENDPOINTS,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UpdateCheckStatus {
    UpdateAvailable,
    UpToDate,
    LatestOnly,
    LocalOnly,
    Deferred,
    Offline,
    CheckFailed,
}

impl UpdateCheckStatus {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::UpdateAvailable => "update_available",
            Self::UpToDate => "up_to_date",
            Self::LatestOnly => "latest_only",
            Self::LocalOnly => "local_only",
            Self::Deferred => "deferred",
            Self::Offline => "offline",
            Self::CheckFailed => "check_failed",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct AgentUpdateResult {
    pub agent_id: String,
    pub status: UpdateCheckStatus,
    pub installed_version: Option<String>,
    pub latest_version: Option<String>,
    pub update_command: Option<String>,
    pub release_url: Option<String>,
    pub from_cache: bool,
    pub http_status: Option<u16>,
    pub error_reason: Option<String>,
    pub checked_at_secs: Option<f64>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct AgentUpdateCheckReport {
    pub checked_at_secs: f64,
    pub http_requests_sent: usize,
    pub results: Vec<AgentUpdateResult>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct VersionCacheEntry {
    pub url: String,
    pub latest_version: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub etag: Option<String>,
    pub checked_at_secs: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AgentVersionsCacheFile {
    pub schema_version: u32,
    #[serde(default)]
    pub entries: BTreeMap<String, VersionCacheEntry>,
}

impl Default for AgentVersionsCacheFile {
    fn default() -> Self {
        Self {
            schema_version: VERSION_CHECK_CACHE_VERSION,
            entries: BTreeMap::new(),
        }
    }
}

fn is_forbidden_sensitive_header(name: &str) -> bool {
    name.eq_ignore_ascii_case("cookie")
        || name.eq_ignore_ascii_case("authorization")
        || name.eq_ignore_ascii_case("referer")
        || name.eq_ignore_ascii_case("user-agent")
}

fn is_valid_etag(tag: &str) -> bool {
    let t = tag.trim();
    !t.is_empty() && t.len() <= 256 && t.bytes().all(|b| (0x20..=0x7E).contains(&b))
}

/// Build a strictly sanitized cookie-free HTTP GET request with stripped sensitive headers,
/// fixed generic `User-Agent`, `<= 5s` timeout, and `<= 64 KiB` response cap.
pub fn build_sanitized_update_request(
    url: &str,
    etag: Option<&str>,
    extra_headers: &[(String, String)],
) -> HttpRequest {
    let is_loopback =
        parse_and_validate_http_url(url, false).is_ok_and(|parsed| is_loopback_host(&parsed.host));
    let mut req = HttpRequest::get(url)
        .with_disable_cookies(true)
        .with_bypass_proxy(is_loopback)
        .with_timeouts(VERSION_CHECK_TIMEOUT_MS, VERSION_CHECK_TIMEOUT_MS)
        .with_max_response_bytes(VERSION_CHECK_MAX_BODY_BYTES)
        .with_header("User-Agent", VERSION_CHECK_USER_AGENT)
        .with_header("Accept", "application/json");
    if let Some(tag) = etag.map(str::trim).filter(|t| is_valid_etag(t)) {
        req = req.with_header("If-None-Match", tag);
    }
    for (k, v) in extra_headers {
        if !is_forbidden_sensitive_header(k) {
            req = req.with_header(k.clone(), v.clone());
        }
    }
    req
}

pub fn load_versions_cache(data_dir: &Path) -> CoreResult<AgentVersionsCacheFile> {
    let path = data_dir.join(VERSION_CHECK_CACHE_FILENAME);
    guard_safe_config_path(&path)?;
    if !path.is_file() {
        return Ok(AgentVersionsCacheFile::default());
    }
    let raw = read_file_bounded(&path, MAX_CONFIG_FILE_BYTES)?;
    let parsed: AgentVersionsCacheFile = serde_json::from_slice(&raw)
        .map_err(|_| CoreError::Validation("版本缓存文件格式无效".to_string()))?;
    if parsed.schema_version != VERSION_CHECK_CACHE_VERSION {
        return Ok(AgentVersionsCacheFile::default());
    }
    Ok(parsed)
}

pub fn save_versions_cache(data_dir: &Path, cache: &AgentVersionsCacheFile) -> CoreResult<()> {
    let path = data_dir.join(VERSION_CHECK_CACHE_FILENAME);
    with_external_config_lock(data_dir, &path, Duration::from_secs(5), |_| {
        guard_safe_config_path(&path)?;
        let mut encoded = serde_json::to_string_pretty(cache).map_err(CoreError::Json)?;
        encoded.push('\n');
        atomic_write_bytes(&path, encoded.as_bytes(), true)
    })
}

fn parse_latest_version_body(body: &[u8], field: VersionJsonField) -> Option<String> {
    let val: Value = serde_json::from_slice(body).ok()?;
    let key = match field {
        VersionJsonField::Version => "version",
        VersionJsonField::TagName => "tag_name",
    };
    let raw = val.get(key)?.as_str()?.trim();
    if parse_version(raw).is_some() {
        Some(normalize_version_display(raw))
    } else {
        None
    }
}

fn classify_with_latest(installed: Option<&str>, latest: &str) -> UpdateCheckStatus {
    match installed.filter(|s| !s.trim().is_empty()) {
        Some(cur) if parse_version(cur).is_some() => {
            if is_newer_version(cur, latest) {
                UpdateCheckStatus::UpdateAvailable
            } else {
                UpdateCheckStatus::UpToDate
            }
        }
        _ => UpdateCheckStatus::LatestOnly,
    }
}

fn is_offline_error(err: &HttpError) -> bool {
    matches!(
        err,
        HttpError::Timeout(_) | HttpError::ConnectionReset(_) | HttpError::Transport(_)
    )
}

struct FetchJob {
    spec: &'static AgentUpdateEndpointSpec,
    url: String,
    json_field: VersionJsonField,
    installed: Option<String>,
    cached: Option<VersionCacheEntry>,
}

fn execute_fetch_job(
    job: FetchJob,
    transport: &dyn HttpTransport,
    extra_headers: &[(String, String)],
    now_secs: f64,
) -> (AgentUpdateResult, Option<VersionCacheEntry>) {
    let etag = job
        .cached
        .as_ref()
        .filter(|c| c.url == job.url)
        .and_then(|c| c.etag.as_deref());
    let req = build_sanitized_update_request(&job.url, etag, extra_headers);
    let make_err =
        |status: UpdateCheckStatus, http_status: Option<u16>, reason: String| AgentUpdateResult {
            agent_id: job.spec.agent_id.to_string(),
            status,
            installed_version: job.installed.clone(),
            latest_version: job
                .cached
                .as_ref()
                .filter(|c| c.url == job.url)
                .map(|c| c.latest_version.clone()),
            update_command: job.spec.update_command.map(ToString::to_string),
            release_url: job.spec.release_url.map(ToString::to_string),
            from_cache: false,
            http_status,
            error_reason: Some(reason),
            checked_at_secs: job.cached.as_ref().map(|c| c.checked_at_secs),
        };
    let resp = match transport.send(&req) {
        Ok(r) => r,
        Err(HttpError::ResponseTooLarge { limit }) => {
            return (
                make_err(
                    UpdateCheckStatus::CheckFailed,
                    None,
                    format!("响应超过 {limit} 字节上限"),
                ),
                None,
            );
        }
        Err(err) => {
            let status = if is_offline_error(&err) {
                UpdateCheckStatus::Offline
            } else {
                UpdateCheckStatus::CheckFailed
            };
            return (make_err(status, None, err.to_string()), None);
        }
    };
    if resp.status == 304 {
        if let Some(prev) = job.cached.as_ref().filter(|c| c.url == job.url) {
            let next_etag = resp
                .header("etag")
                .map(str::trim)
                .filter(|t| is_valid_etag(t))
                .map(ToString::to_string)
                .or_else(|| prev.etag.clone());
            let updated = VersionCacheEntry {
                url: job.url,
                latest_version: prev.latest_version.clone(),
                etag: next_etag,
                checked_at_secs: now_secs,
            };
            let st = classify_with_latest(job.installed.as_deref(), &prev.latest_version);
            return (
                AgentUpdateResult {
                    agent_id: job.spec.agent_id.to_string(),
                    status: st,
                    installed_version: job.installed,
                    latest_version: Some(prev.latest_version.clone()),
                    update_command: job.spec.update_command.map(ToString::to_string),
                    release_url: job.spec.release_url.map(ToString::to_string),
                    from_cache: true,
                    http_status: Some(304),
                    error_reason: None,
                    checked_at_secs: Some(now_secs),
                },
                Some(updated),
            );
        }
        return (
            make_err(
                UpdateCheckStatus::CheckFailed,
                Some(304),
                "收到 304 但本地无匹配缓存".to_string(),
            ),
            None,
        );
    }
    if !(200..300).contains(&resp.status) {
        return (
            make_err(
                UpdateCheckStatus::CheckFailed,
                Some(resp.status),
                format!("HTTP {}", resp.status),
            ),
            None,
        );
    }
    let Some(latest) = parse_latest_version_body(&resp.body, job.json_field) else {
        return (
            make_err(
                UpdateCheckStatus::CheckFailed,
                Some(resp.status),
                "响应 JSON 缺少有效版本号".to_string(),
            ),
            None,
        );
    };
    let etag = resp
        .header("etag")
        .map(str::trim)
        .filter(|t| is_valid_etag(t))
        .map(ToString::to_string);
    let cache_entry = VersionCacheEntry {
        url: job.url,
        latest_version: latest.clone(),
        etag,
        checked_at_secs: now_secs,
    };
    let status = classify_with_latest(job.installed.as_deref(), &latest);
    (
        AgentUpdateResult {
            agent_id: job.spec.agent_id.to_string(),
            status,
            installed_version: job.installed,
            latest_version: Some(latest),
            update_command: job.spec.update_command.map(ToString::to_string),
            release_url: job.spec.release_url.map(ToString::to_string),
            from_cache: false,
            http_status: Some(resp.status),
            error_reason: None,
            checked_at_secs: Some(now_secs),
        },
        Some(cache_entry),
    )
}

/// Check agent updates strictly on manual user request (never called on startup or idle).
pub fn check_agent_updates(
    data_dir: &Path,
    installed_versions: &HashMap<String, String>,
    target_agent_ids: Option<&[String]>,
    force_refresh: bool,
    transport: &dyn HttpTransport,
    now_secs: f64,
) -> AgentUpdateCheckReport {
    check_agent_updates_with_overrides(
        data_dir,
        installed_versions,
        target_agent_ids,
        force_refresh,
        transport,
        now_secs,
        &HashMap::new(),
        &[],
    )
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn check_agent_updates_with_overrides(
    data_dir: &Path,
    installed_versions: &HashMap<String, String>,
    target_agent_ids: Option<&[String]>,
    force_refresh: bool,
    transport: &dyn HttpTransport,
    now_secs: f64,
    url_overrides: &HashMap<String, String>,
    extra_headers: &[(String, String)],
) -> AgentUpdateCheckReport {
    let mut cache = load_versions_cache(data_dir).unwrap_or_default();
    let mut results: Vec<AgentUpdateResult> = Vec::with_capacity(UPDATE_ENDPOINTS.len());
    let mut jobs: VecDeque<FetchJob> = VecDeque::new();

    for spec in UPDATE_ENDPOINTS {
        if let Some(filter) = target_agent_ids {
            if !filter.iter().any(|id| id == spec.agent_id) {
                continue;
            }
        }
        let installed = installed_versions.get(spec.agent_id).cloned();
        match spec.class {
            EndpointClass::LocalOnly => {
                results.push(AgentUpdateResult {
                    agent_id: spec.agent_id.to_string(),
                    status: UpdateCheckStatus::LocalOnly,
                    installed_version: installed,
                    latest_version: None,
                    update_command: None,
                    release_url: None,
                    from_cache: false,
                    http_status: None,
                    error_reason: None,
                    checked_at_secs: None,
                });
            }
            EndpointClass::Deferred => {
                results.push(AgentUpdateResult {
                    agent_id: spec.agent_id.to_string(),
                    status: UpdateCheckStatus::Deferred,
                    installed_version: installed,
                    latest_version: None,
                    update_command: None,
                    release_url: None,
                    from_cache: false,
                    http_status: None,
                    error_reason: None,
                    checked_at_secs: None,
                });
            }
            EndpointClass::VerifiedPublic => {
                let Some(default_url) = spec.url else {
                    continue;
                };
                let Some(json_field) = spec.json_field else {
                    continue;
                };
                let url = url_overrides
                    .get(spec.agent_id)
                    .cloned()
                    .unwrap_or_else(|| default_url.to_string());
                let cached = cache.entries.get(spec.agent_id).cloned();
                let cache_fresh = !force_refresh
                    && cached.as_ref().is_some_and(|c| {
                        c.url == url
                            && (now_secs - c.checked_at_secs).abs() < VERSION_CHECK_CACHE_TTL_SECS
                    });
                if cache_fresh {
                    if let Some(c) = cached {
                        let st = classify_with_latest(installed.as_deref(), &c.latest_version);
                        results.push(AgentUpdateResult {
                            agent_id: spec.agent_id.to_string(),
                            status: st,
                            installed_version: installed,
                            latest_version: Some(c.latest_version),
                            update_command: spec.update_command.map(ToString::to_string),
                            release_url: spec.release_url.map(ToString::to_string),
                            from_cache: true,
                            http_status: None,
                            error_reason: None,
                            checked_at_secs: Some(c.checked_at_secs),
                        });
                        continue;
                    }
                }
                jobs.push_back(FetchJob {
                    spec,
                    url,
                    json_field,
                    installed,
                    cached,
                });
            }
        }
    }

    let http_requests_sent = jobs.len();
    let workers = http_requests_sent.clamp(1, VERSION_CHECK_MAX_CONCURRENCY);
    if http_requests_sent > 0 {
        let queue = Mutex::new(jobs);
        let outputs: Mutex<Vec<(AgentUpdateResult, Option<VersionCacheEntry>)>> =
            Mutex::new(Vec::with_capacity(http_requests_sent));
        std::thread::scope(|scope| {
            for _ in 0..workers {
                scope.spawn(|| loop {
                    let next = queue.lock().ok().and_then(|mut q| q.pop_front());
                    let Some(job) = next else { break };
                    let pair = execute_fetch_job(job, transport, extra_headers, now_secs);
                    if let Ok(mut out) = outputs.lock() {
                        out.push(pair);
                    }
                });
            }
        });
        let mut cache_dirty = false;
        if let Ok(mut out) = outputs.into_inner() {
            for (res, cache_opt) in out.drain(..) {
                if let Some(entry) = cache_opt {
                    cache.entries.insert(res.agent_id.clone(), entry);
                    cache_dirty = true;
                }
                results.push(res);
            }
        }
        if cache_dirty {
            let _ = save_versions_cache(data_dir, &cache);
        }
    }

    // Keep deterministic registry order.
    let order: HashMap<&str, usize> = UPDATE_ENDPOINTS
        .iter()
        .enumerate()
        .map(|(i, s)| (s.agent_id, i))
        .collect();
    results.sort_by_key(|r| {
        order
            .get(r.agent_id.as_str())
            .copied()
            .unwrap_or(usize::MAX)
    });

    AgentUpdateCheckReport {
        checked_at_secs: now_secs,
        http_requests_sent,
        results,
    }
}
