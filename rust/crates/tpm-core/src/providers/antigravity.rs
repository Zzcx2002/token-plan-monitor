#![forbid(unsafe_code)]

//! Local Antigravity Language Server client (3-tier Connect RPC fallback and
//! loopback process discovery abstraction; parity with `providers/antigravity.py`).

use std::collections::HashMap;
use std::fmt;

use chrono::{DateTime, Utc};
use serde_json::{json, Value};

use crate::http::{
    is_loopback_host, HttpError, HttpRequest, HttpTransport, DEFAULT_MAX_RESPONSE_BYTES,
};
pub use crate::providers::antigravity_discovery::{
    default_daemon_dirs, discover_daemon_file_servers, is_antigravity_process,
};
use crate::providers::antigravity_parser::{
    extract_antigravity_plan_name, parse_antigravity_model_configs,
    parse_antigravity_quota_summary, parse_antigravity_user_status,
};
use crate::providers::models::{ProviderErrorDetail, ProviderResult, UsageSnapshot};

pub const RPC_RETRIEVE_QUOTA_SUMMARY: &str =
    "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary";
pub const RPC_GET_USER_STATUS: &str = "/exa.language_server_pb.LanguageServerService/GetUserStatus";
pub const RPC_GET_MODEL_CONFIGS: &str =
    "/exa.language_server_pb.LanguageServerService/GetCommandModelConfigs";

const LOOPBACK_RPC_TIMEOUT_MS: u32 = 3_000;

/// Validated loopback Connect RPC target for a local Antigravity Language Server.
#[derive(Clone, PartialEq, Eq)]
pub struct LocalServerEndpoint {
    pub pid: u32,
    pub host: String,
    pub port: u16,
    pub csrf_token: String,
    pub scheme: String,
}

impl fmt::Debug for LocalServerEndpoint {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("LocalServerEndpoint")
            .field("pid", &self.pid)
            .field("host", &self.host)
            .field("port", &self.port)
            .field("csrf_token", &"<redacted>")
            .field("scheme", &self.scheme)
            .finish()
    }
}

impl LocalServerEndpoint {
    pub fn new(
        pid: u32,
        host: impl Into<String>,
        port: u16,
        csrf_token: impl Into<String>,
        scheme: impl Into<String>,
    ) -> ProviderResult<Self> {
        let host = host.into();
        let token = csrf_token.into().trim().to_string();
        let scheme = scheme.into().trim().to_ascii_lowercase();
        if pid == 0 {
            return Err(ProviderErrorDetail::configuration(
                "Invalid local server pid",
            ));
        }
        if !is_loopback_host(&host) {
            return Err(ProviderErrorDetail::network(
                "Antigravity local client only permits loopback hosts",
            ));
        }
        if port == 0 {
            return Err(ProviderErrorDetail::configuration(
                "Invalid local server port",
            ));
        }
        if token.is_empty() {
            return Err(ProviderErrorDetail::configuration(
                "Local server csrf_token must be non-empty",
            ));
        }
        if !matches!(scheme.as_str(), "https" | "http") {
            return Err(ProviderErrorDetail::configuration(
                "Unsupported local server scheme",
            ));
        }
        Ok(Self {
            pid,
            host,
            port,
            csrf_token: token,
            scheme,
        })
    }

    pub fn base_url(&self) -> String {
        let host = if self.host.contains(':') && !self.host.starts_with('[') {
            format!("[{}]", self.host)
        } else {
            self.host.clone()
        };
        format!("{}://{}:{}", self.scheme, host, self.port)
    }
}

/// Discovery abstraction for locating local Antigravity Language Server instances.
pub trait ServerDiscovery: Send + Sync {
    fn discover(&self) -> Vec<LocalServerEndpoint>;
}

/// Static list discovery for deterministic testing and Golden Oracle verification.
#[derive(Debug, Clone, Default)]
pub struct StaticServerDiscovery {
    pub endpoints: Vec<LocalServerEndpoint>,
}

impl ServerDiscovery for StaticServerDiscovery {
    fn discover(&self) -> Vec<LocalServerEndpoint> {
        self.endpoints.clone()
    }
}

/// Extract `--csrf_token` and explicit `(port, scheme)` endpoints from process arguments.
/// `--https_server_port` maps to `"https"`, `--http_server_port` maps to `"http"`,
/// and `--extension_server_port` probes `"https"` then `"http"`.
pub fn parse_csrf_and_endpoints_from_args(
    args: &str,
) -> (Option<String>, Vec<(u16, &'static str)>) {
    if args.is_empty() {
        return (None, Vec::new());
    }
    let mut token = None;
    for flag in ["--csrf_token", "--extension_server_csrf_token"] {
        if let Some(val) = extract_flag_value(args, flag) {
            let clean = val.trim_matches(|c| c == '"' || c == '\'');
            if !clean.is_empty() {
                token = Some(clean.to_string());
                break;
            }
        }
    }
    let mut endpoints = Vec::new();
    let specs: &[(&str, &[&str])] = &[
        ("--https_server_port", &["https"]),
        ("--http_server_port", &["http"]),
        ("--extension_server_port", &["https", "http"]),
    ];
    for &(flag, schemes) in specs {
        for val in extract_all_flag_values(args, flag) {
            let digits_end = val.bytes().take_while(|b| b.is_ascii_digit()).count();
            if digits_end == 0 {
                continue;
            }
            if let Ok(p) = val[..digits_end].parse::<u16>() {
                if p > 0 {
                    for &scheme in schemes {
                        if !endpoints.contains(&(p, scheme)) {
                            endpoints.push((p, scheme));
                        }
                    }
                }
            }
        }
    }
    (token, endpoints)
}

/// Extract `--csrf_token` and positive explicit server ports from process arguments.
pub fn parse_csrf_and_ports_from_args(args: &str) -> (Option<String>, Vec<u16>) {
    let (token, endpoints) = parse_csrf_and_endpoints_from_args(args);
    let mut ports = Vec::new();
    for (p, _scheme) in endpoints {
        if !ports.contains(&p) {
            ports.push(p);
        }
    }
    (token, ports)
}

fn extract_flag_value<'a>(args: &'a str, flag: &str) -> Option<&'a str> {
    extract_all_flag_values(args, flag).into_iter().next()
}

fn extract_all_flag_values<'a>(args: &'a str, flag: &str) -> Vec<&'a str> {
    let mut results = Vec::new();
    let mut rest = args;
    while let Some(pos) = rest.find(flag) {
        let after = &rest[pos + flag.len()..];
        let trimmed = if let Some(eq_rest) = after.strip_prefix('=') {
            eq_rest
        } else if after.starts_with(char::is_whitespace) {
            after.trim_start()
        } else {
            rest = after;
            continue;
        };
        let end = trimmed
            .find(|c: char| c.is_whitespace() || c == '"' || c == '\'')
            .unwrap_or(trimmed.len());
        if end > 0 {
            results.push(&trimmed[..end]);
        }
        rest = &trimmed[end..];
    }
    results
}

fn metadata_payload() -> Value {
    json!({
        "metadata": {
            "ideName": "antigravity",
            "extensionName": "antigravity",
            "locale": "en",
        }
    })
}

/// Invoke one local Connect HTTP+JSON RPC method over `transport` with strict loopback guards.
pub fn call_connect_rpc<T: HttpTransport>(
    transport: &T,
    endpoint: &LocalServerEndpoint,
    method_path: &str,
    payload: &Value,
) -> ProviderResult<(u16, Value, bool)> {
    if !is_loopback_host(&endpoint.host) {
        return Err(ProviderErrorDetail::network("拒绝访问非本机回环地址"));
    }
    let url = format!("{}{}", endpoint.base_url(), method_path);
    let body =
        serde_json::to_vec(payload).map_err(|e| ProviderErrorDetail::parse(e.to_string()))?;
    let req = HttpRequest::post(url, body)
        .with_header("Content-Type", "application/json")
        .with_header("Connect-Protocol-Version", "1")
        .with_header("X-Codeium-Csrf-Token", endpoint.csrf_token.clone())
        .with_header("x-antigravity-csrf-token", endpoint.csrf_token.clone())
        .with_timeouts(LOOPBACK_RPC_TIMEOUT_MS, LOOPBACK_RPC_TIMEOUT_MS)
        .with_max_response_bytes(DEFAULT_MAX_RESPONSE_BYTES)
        .with_localhost_insecure(endpoint.scheme == "https")
        .with_bypass_proxy(true);

    let resp = transport.send(&req).map_err(|err| match err {
        HttpError::ResponseTooLarge { .. } => {
            ProviderErrorDetail::parse("本机 Antigravity 响应体过大")
        }
        HttpError::InsecureNonLoopback(_) => ProviderErrorDetail::network("拒绝访问非本机回环地址"),
        _ => ProviderErrorDetail::transient("本机 Antigravity 端口连接失败", None),
    })?;

    if resp.body.is_empty() {
        return Ok((
            resp.status,
            Value::Object(Default::default()),
            (200..300).contains(&resp.status),
        ));
    }
    match serde_json::from_slice::<Value>(&resp.body) {
        Ok(val) if val.is_object() => Ok((resp.status, val, true)),
        _ => Ok((resp.status, Value::Object(Default::default()), false)),
    }
}

pub struct AntigravityClient<T: HttpTransport, D: ServerDiscovery> {
    transport: T,
    discovery: D,
    cached_endpoint: Option<LocalServerEndpoint>,
    cached_plan_names: HashMap<(u32, u16), String>,
}

impl<T: HttpTransport, D: ServerDiscovery> AntigravityClient<T, D> {
    pub fn new(transport: T, discovery: D) -> Self {
        Self {
            transport,
            discovery,
            cached_endpoint: None,
            cached_plan_names: HashMap::new(),
        }
    }

    fn query_endpoint(
        &mut self,
        endpoint: &LocalServerEndpoint,
        now: DateTime<Utc>,
    ) -> ProviderResult<(Option<UsageSnapshot>, u16, bool)> {
        let methods = [
            (RPC_RETRIEVE_QUOTA_SUMMARY, json!({})),
            (RPC_GET_USER_STATUS, metadata_payload()),
            (RPC_GET_MODEL_CONFIGS, metadata_payload()),
        ];
        let mut last_status = 200;
        let mut saw_valid_json = false;

        for (method_path, body) in methods {
            let (status, payload, valid_json) =
                call_connect_rpc(&self.transport, endpoint, method_path, &body)?;
            last_status = status;
            if matches!(status, 401 | 403) {
                return Ok((None, status, saw_valid_json));
            }
            if !(200..300).contains(&status) {
                continue;
            }
            if valid_json {
                saw_valid_json = true;
            }
            let parsed = match method_path {
                RPC_RETRIEVE_QUOTA_SUMMARY => parse_antigravity_quota_summary(&payload, now),
                RPC_GET_USER_STATUS => parse_antigravity_user_status(&payload, now),
                RPC_GET_MODEL_CONFIGS => parse_antigravity_model_configs(&payload, now),
                _ => None,
            };
            if let Some(mut snapshot) = parsed {
                let summary_obj = payload
                    .as_object()
                    .and_then(|o| o.get("response").or_else(|| o.get("quotaSummary")))
                    .and_then(Value::as_object)
                    .or_else(|| payload.as_object());
                let has_groups = summary_obj
                    .and_then(|s| s.get("groups"))
                    .and_then(Value::as_array)
                    .is_some();
                let needs_tier = snapshot
                    .plan_name
                    .as_deref()
                    .map(|n| n.trim().is_empty() || n.trim().eq_ignore_ascii_case("antigravity"))
                    .unwrap_or(true);
                if method_path == RPC_RETRIEVE_QUOTA_SUMMARY && has_groups && needs_tier {
                    let ep_key = (endpoint.pid, endpoint.port);
                    let tier_name = if let Some(cached) = self.cached_plan_names.get(&ep_key) {
                        Some(cached.clone())
                    } else if let Ok((st_code, st_payload, _)) = call_connect_rpc(
                        &self.transport,
                        endpoint,
                        RPC_GET_USER_STATUS,
                        &metadata_payload(),
                    ) {
                        if (200..300).contains(&st_code) {
                            let extracted = extract_antigravity_plan_name(&st_payload);
                            if let Some(ref name) = extracted {
                                self.cached_plan_names.insert(ep_key, name.clone());
                            }
                            extracted
                        } else {
                            None
                        }
                    } else {
                        None
                    };
                    if let Some(tier) = tier_name {
                        snapshot.plan_name = Some(tier);
                    }
                }
                return Ok((Some(snapshot), status, saw_valid_json));
            }
        }
        Ok((None, last_status, saw_valid_json))
    }

    pub fn query(&mut self, now: DateTime<Utc>) -> ProviderResult<UsageSnapshot> {
        let mut auth_failed = false;
        let mut had_transient = false;
        let mut saw_valid_json = false;

        for attempt in 0..2 {
            auth_failed = false;
            had_transient = false;
            saw_valid_json = false;
            let used_cached = attempt == 0 && self.cached_endpoint.is_some();
            let endpoints = if used_cached {
                self.cached_endpoint.clone().into_iter().collect()
            } else {
                self.discovery.discover()
            };
            if endpoints.is_empty() {
                if used_cached {
                    self.cached_endpoint = None;
                    continue;
                }
                return Err(ProviderErrorDetail::network(
                    "未检测到运行中的 Antigravity 进程，请启动 Antigravity 后重试",
                ));
            }
            for ep in endpoints {
                match self.query_endpoint(&ep, now) {
                    Ok((Some(snap), _, _)) => {
                        self.cached_endpoint = Some(ep);
                        return Ok(snap);
                    }
                    Ok((None, status, ep_valid)) => {
                        saw_valid_json |= ep_valid;
                        if matches!(status, 401 | 403) {
                            auth_failed = true;
                        }
                    }
                    Err(err)
                        if err.category == crate::providers::ErrorCategory::TransientProvider =>
                    {
                        had_transient = true;
                    }
                    Err(err) => return Err(err),
                }
            }
            if used_cached {
                self.cached_endpoint = None;
                continue;
            }
            self.cached_endpoint = None;
            break;
        }

        if saw_valid_json {
            return Err(ProviderErrorDetail::parse(
                "本地 Antigravity 接口未返回可识别的配额数据",
            ));
        }
        if auth_failed {
            return Err(ProviderErrorDetail::authentication(
                "本地 Antigravity 会话校验失败，请重试",
            ));
        }
        if had_transient {
            return Err(ProviderErrorDetail::transient(
                "无法连接本机 Antigravity 服务，请稍后重试",
                None,
            ));
        }
        Err(ProviderErrorDetail::parse(
            "本地 Antigravity 接口未返回可识别的配额数据",
        ))
    }

    pub fn query_all(
        &mut self,
        plan_scope: &str,
        now: DateTime<Utc>,
    ) -> ProviderResult<Vec<UsageSnapshot>> {
        if !matches!(plan_scope, "all" | "antigravity_plan") {
            return Err(ProviderErrorDetail::configuration(format!(
                "Antigravity 不支持套餐范围：{plan_scope}"
            )));
        }
        Ok(vec![self.query(now)?])
    }
}
