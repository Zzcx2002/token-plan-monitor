#![forbid(unsafe_code)]

//! Live 5-provider quota polling (`HttpTransport` + atomic snapshot/history persistence)
//! and plan history cycle loader. Metered exact-`Decimal` aggregation lives in `collector_metered.rs`.

use std::collections::HashSet;
use std::fs;
use std::net::IpAddr;
use std::path::{Path, PathBuf};

use crate::collector_history_io::format_reset_countdown;
pub use crate::collector_history_io::load_plan_history_for_account;
#[cfg(test)]
pub(crate) use crate::collector_history_io::nested_history_path;
#[cfg(test)]
pub use crate::collector_history_io::{load_plan_history, load_plan_history_filtered};
pub(crate) use crate::collector_history_io::{
    nested_snapshot_path, persist_snapshot_and_history, quota_account_hash,
};

use chrono::{DateTime, Utc};
use serde_json::Value;
use tpm_core::http::{
    parse_and_validate_http_url, HttpError, HttpRequest, HttpResponse, HttpTransport,
};
use tpm_core::metered::proxy::is_forbidden_host;
use tpm_core::presentation::brand::{brand_display_name, canonical_brand_icon_id};
use tpm_core::providers::antigravity::{
    default_daemon_dirs, discover_daemon_file_servers, parse_csrf_and_endpoints_from_args,
    AntigravityClient, LocalServerEndpoint, ServerDiscovery,
};
use tpm_core::providers::bailian_client::BailianClient;
use tpm_core::providers::codex::{CodexClient, CodexRpcSource};
use tpm_core::providers::mimo::XiaomiMiMoClient;
use tpm_core::providers::models::{
    Credentials, ProviderErrorDetail, ProviderResult, UsageSnapshot,
};
use tpm_core::providers::signing::{ALIYUN_OFFICIAL_HOSTS, VOLCENGINE_OPENAPI_HOST};
use tpm_core::providers::volcengine::VolcengineClient;
use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::schema::read_json_value;
use tpm_core::sys_win::process_spi::{SpiProcessRow, SpiProcessSampler};

use crate::state::{PlanAccountView, WindowQuotaView};

pub(crate) const ANTIGRAVITY_EXES: &[&str] = &[
    "language_server.exe",
    "language_server_windows_x64.exe",
    "antigravity.exe",
];

/// Reuse already-polled `SpiProcessRow` entries for Antigravity loopback discovery.
pub(crate) struct SliceAntigravityDiscovery<'a>(pub(crate) &'a [SpiProcessRow]);

impl ServerDiscovery for SliceAntigravityDiscovery<'_> {
    fn discover(&self) -> Vec<LocalServerEndpoint> {
        let live: Vec<(u32, &str, &str)> = self
            .0
            .iter()
            .filter(|r| ANTIGRAVITY_EXES.contains(&r.image_name.to_ascii_lowercase().as_str()))
            .map(|r| (r.pid, r.image_name.as_str(), r.args.as_str()))
            .collect();
        if live.is_empty() {
            return Vec::new();
        }
        let mut endpoints = discover_daemon_file_servers(&live, &default_daemon_dirs());
        let daemon_pids: HashSet<u32> = endpoints.iter().map(|ep| ep.pid).collect();
        for (pid, _name, args) in live {
            if daemon_pids.contains(&pid) {
                continue;
            }
            let (Some(csrf), port_schemes) = parse_csrf_and_endpoints_from_args(args) else {
                continue;
            };
            for (port, scheme) in port_schemes {
                if let Ok(ep) =
                    LocalServerEndpoint::new(pid, "127.0.0.1", port, csrf.clone(), scheme)
                {
                    endpoints.push(ep);
                }
            }
        }
        endpoints
    }
}

const MIMO_OFFICIAL_HOSTS: &[&str] = &[
    "token-plan-cn.xiaomimimo.com",
    "token-plan-sgp.xiaomimimo.com",
    "token-plan-ams.xiaomimimo.com",
];

/// Validated HTTPS endpoint override restricted to official provider hosts (Anti-SSRF `B-07`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct ValidatedBaseUrl {
    pub(crate) origin: String,
    pub(crate) host: String,
}

fn is_allowed_provider_host(provider: &str, host: &str) -> Result<bool, &'static str> {
    match provider {
        "volcengine" => Ok(host == VOLCENGINE_OPENAPI_HOST),
        "bailian" => Ok(ALIYUN_OFFICIAL_HOSTS.contains(&host)),
        "xiaomi_mimo" => Ok(MIMO_OFFICIAL_HOSTS.contains(&host)),
        "antigravity" | "codex" => Err("当前服务商不支持自定义接口地址"),
        _ => Ok(false),
    }
}

#[inline(never)]
pub(crate) fn validate_plan_base_url(
    provider: &str,
    raw_url: &str,
) -> Result<ValidatedBaseUrl, String> {
    let parsed = parse_and_validate_http_url(raw_url, false)
        .map_err(|_| "自定义接口地址格式无效".to_string())?;
    if !parsed.is_https {
        return Err("自定义接口地址仅支持加密连接".to_string());
    }
    if parsed.port != 443 {
        return Err("自定义接口地址仅支持 443 默认端口".to_string());
    }
    if parsed.path_and_query.contains('?') || raw_url.contains('#') {
        return Err("自定义接口地址不允许包含查询参数或锚点".to_string());
    }
    if parsed.path_and_query != "/" {
        return Err("自定义接口地址不允许包含附加路径".to_string());
    }
    let lowered = parsed.host.trim().to_ascii_lowercase();
    let host = lowered.strip_suffix('.').unwrap_or(&lowered);
    if host.is_empty() || host.split('.').any(str::is_empty) {
        return Err("自定义接口地址主机名无效".to_string());
    }
    if is_forbidden_host(&parsed.host)
        || is_forbidden_host(host)
        || host.trim_matches(['[', ']']).parse::<IpAddr>().is_ok()
    {
        return Err("自定义接口地址禁止指向本机或内网地址".to_string());
    }
    if !is_allowed_provider_host(provider, host).map_err(str::to_string)? {
        return Err("自定义接口地址主机不在官方白名单内".to_string());
    }
    Ok(ValidatedBaseUrl {
        origin: crate::render::layout_kit::concat2("https://", host),
        host: host.to_string(),
    })
}

pub(crate) struct DynHttpTransport<'a> {
    pub(crate) inner: &'a dyn HttpTransport,
    pub(crate) base: Option<ValidatedBaseUrl>,
}

impl HttpTransport for DynHttpTransport<'_> {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        let Some(ref base) = self.base else {
            return self.inner.send(req);
        };
        let has_signed_auth = req.headers.iter().any(|(k, v)| {
            if !k.eq_ignore_ascii_case("authorization") {
                return false;
            }
            let auth = v.trim().to_ascii_lowercase();
            auth.starts_with("hmac-sha256") || auth.starts_with("acs3-hmac-sha256")
        });
        if has_signed_auth {
            return Err(HttpError::InvalidUrl(
                "禁止修改已签名请求的目标地址".to_string(),
            ));
        }
        if !MIMO_OFFICIAL_HOSTS.contains(&base.host.as_str()) {
            return Err(HttpError::InvalidUrl(
                "自定义接口重定向目标未通过安全校验".to_string(),
            ));
        }
        let orig = parse_and_validate_http_url(&req.url, false)?;
        let rewritten_url = crate::render::layout_kit::concat2(&base.origin, &orig.path_and_query);
        let checked = parse_and_validate_http_url(&rewritten_url, false)?;
        let checked_host = checked.host.trim().to_ascii_lowercase();
        let checked_host = checked_host.strip_suffix('.').unwrap_or(&checked_host);
        if !checked.is_https
            || checked.port != 443
            || is_forbidden_host(checked_host)
            || !MIMO_OFFICIAL_HOSTS.contains(&checked_host)
        {
            return Err(HttpError::InvalidUrl(
                "自定义接口重定向目标未通过安全校验".to_string(),
            ));
        }
        let mut next = req.clone();
        next.url = rewritten_url;
        if !orig.host.eq_ignore_ascii_case(&base.host) {
            for (k, v) in &mut next.headers {
                if k.eq_ignore_ascii_case("host") {
                    *v = base.host.clone();
                }
            }
        }
        self.inner.send(&next)
    }
}

fn normalize_plan_scope<'a>(provider: &str, raw: &'a str) -> &'a str {
    let s = raw.trim();
    if s.is_empty() {
        return "all";
    }
    match (provider, s) {
        ("volcengine", "coding") => "coding_plan",
        ("volcengine", "token" | "token_plan") => "agent_plan",
        ("bailian", "coding") => "coding_plan",
        ("bailian", "token") => "token_plan",
        ("xiaomi_mimo", "token") => "token_plan",
        _ => s,
    }
}

#[allow(dead_code)]
pub fn poll_plan_account<T, F>(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    threshold_pct: f64,
    transport: T,
    load_cred: &F,
    now: DateTime<Utc>,
) -> PlanAccountView
where
    T: HttpTransport,
    F: Fn(&str, &str) -> Option<Credentials>,
{
    poll_plan_account_with_spi_rows(
        data_dir,
        acc,
        threshold_pct,
        transport,
        load_cred,
        None,
        now,
    )
}

pub(crate) fn poll_plan_account_with_spi_rows<T, F>(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    threshold_pct: f64,
    transport: T,
    load_cred: &F,
    spi_rows: Option<&[SpiProcessRow]>,
    now: DateTime<Utc>,
) -> PlanAccountView
where
    T: HttpTransport,
    F: Fn(&str, &str) -> Option<Credentials>,
{
    let name = if !acc.label.trim().is_empty() {
        acc.label.trim().to_string()
    } else {
        let bn = brand_display_name(&acc.provider);
        if !bn.is_empty() {
            bn.to_string()
        } else {
            tpm_core::presentation::labels::sanitize_display_label(&acc.provider)
        }
    };
    let brand_id = canonical_brand_icon_id(&acc.provider)
        .unwrap_or("")
        .to_string();
    let mut account_hash = quota_account_hash(&acc.provider, None);
    let plan_scope = normalize_plan_scope(&acc.provider, &acc.plan_scope);
    let raw_base_url = acc
        .extra
        .get("base_url")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let custom_base = match raw_base_url {
        Some(raw_url) => match validate_plan_base_url(&acc.provider, raw_url) {
            Ok(v) => Some(v),
            Err(msg) => {
                crate::logging::log_warn(
                    "collector",
                    &format!("rejected custom base_url for {}: {msg}", acc.provider),
                );
                return PlanAccountView {
                    id: acc.account_id.clone(),
                    name,
                    brand_id,
                    tone: "error".to_string(),
                    windows: Vec::new(),
                    last_error: Some(msg),
                    is_stale: false,
                };
            }
        },
        None => None,
    };
    let snap_opt = match acc.provider.as_str() {
        "antigravity" => query_antigravity_local(transport, spi_rows, plan_scope, now),
        "codex" => query_codex_local(plan_scope, now),
        _ => match load_cred(&acc.provider, &acc.account_id) {
            Some(creds) => {
                account_hash = quota_account_hash(&acc.provider, Some(&creds));
                query_provider(
                    &acc.provider,
                    &acc.region,
                    plan_scope,
                    custom_base,
                    creds,
                    transport,
                    now,
                )
            }
            None => None,
        },
    };
    if let Some(snap) = snap_opt {
        persist_snapshot_and_history(data_dir, acc, account_hash.as_deref(), &snap);
        return snapshot_to_view(&acc.account_id, &name, &brand_id, &snap, threshold_pct, now);
    }
    if let Some(cached) = load_cached_snapshot(
        data_dir,
        acc,
        account_hash.as_deref(),
        &name,
        &brand_id,
        threshold_pct,
    ) {
        return cached;
    }
    PlanAccountView {
        id: acc.account_id.clone(),
        name,
        brand_id,
        tone: "unconfigured".to_string(),
        windows: Vec::new(),
        last_error: Some("无法获取配额数据".to_string()),
        is_stale: false,
    }
}

#[inline(never)]
fn query_provider<T: HttpTransport>(
    provider: &str,
    region: &str,
    plan_scope: &str,
    custom_base: Option<ValidatedBaseUrl>,
    creds: Credentials,
    transport: T,
    now: DateTime<Utc>,
) -> Option<UsageSnapshot> {
    let wrapped = DynHttpTransport {
        inner: &transport,
        base: custom_base,
    };
    query_provider_dyn(provider, region, plan_scope, creds, wrapped, now)
}

#[inline(never)]
pub(crate) fn query_provider_dyn(
    provider: &str,
    region: &str,
    plan_scope: &str,
    creds: Credentials,
    transport: DynHttpTransport<'_>,
    now: DateTime<Utc>,
) -> Option<UsageSnapshot> {
    let plain = DynHttpTransport {
        inner: transport.inner,
        base: None,
    };
    let res = match provider {
        "volcengine" => {
            VolcengineClient::new(region, creds, plain).query_all(plan_scope, true, now)
        }
        "bailian" => BailianClient::new(region, creds, plain).query_all(plan_scope, true, now),
        "xiaomi_mimo" => {
            XiaomiMiMoClient::new(region, Some(creds), transport).query_all(plan_scope, now)
        }
        _ => return None,
    };
    res.ok().and_then(|v| v.into_iter().next())
}

/// Poll local Antigravity language server via Connect loopback RPC (never reads `auth.json`).
#[inline(never)]
fn query_antigravity_local<T: HttpTransport>(
    transport: T,
    spi_rows: Option<&[SpiProcessRow]>,
    plan_scope: &str,
    now: DateTime<Utc>,
) -> Option<UsageSnapshot> {
    let owned_rows;
    let rows = if let Some(r) = spi_rows {
        r
    } else {
        let mut spi = SpiProcessSampler::new();
        let targets: HashSet<String> = ANTIGRAVITY_EXES.iter().map(|s| (*s).to_string()).collect();
        owned_rows = spi.poll(&targets, Some(std::process::id())).ok()?;
        &owned_rows
    };
    AntigravityClient::new(transport, SliceAntigravityDiscovery(rows))
        .query_all(plan_scope, now)
        .ok()
        .and_then(|v| v.into_iter().next())
}

struct CodexSessionOnlyRpc;

impl CodexRpcSource for CodexSessionOnlyRpc {
    fn read_rate_limits(&self) -> ProviderResult<Value> {
        Err(ProviderErrorDetail::transient(
            "codex app-server rpc disabled in passive poll",
            None,
        ))
    }
}

/// Poll local Codex rate limits from session JSONL fallback (NEVER reads `~/.codex/auth.json`).
#[inline(never)]
fn query_codex_local(plan_scope: &str, now: DateTime<Utc>) -> Option<UsageSnapshot> {
    let sessions_root = std::env::var_os("CODEX_HOME")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("USERPROFILE").map(|h| PathBuf::from(h).join(".codex")))
        .map(|base| base.join("sessions"));
    CodexClient::new(CodexSessionOnlyRpc, sessions_root)
        .query_all(plan_scope, now)
        .ok()
        .and_then(|v| v.into_iter().next())
}

#[inline(never)]
fn resolve_cached_snapshot_json(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    account_hash: Option<&str>,
) -> Option<Value> {
    if let Some(hash) = account_hash {
        let nested = nested_snapshot_path(data_dir, &acc.provider, &acc.region, hash);
        if let Ok(Some(v)) = read_json_value(&nested) {
            return Some(v);
        }
    } else {
        let dir = data_dir
            .join("snapshots")
            .join(&acc.provider)
            .join(&acc.region);
        if dir.is_dir() {
            if let Ok(entries) = fs::read_dir(&dir) {
                let json_files: Vec<PathBuf> = entries
                    .flatten()
                    .map(|e| e.path())
                    .filter(|p| {
                        p.extension().and_then(|e| e.to_str()) == Some("json") && p.is_file()
                    })
                    .collect();
                if json_files.len() == 1 {
                    if let Ok(Some(v)) = read_json_value(&json_files[0]) {
                        return Some(v);
                    }
                }
            }
        }
    }
    let flat = data_dir
        .join("snapshots")
        .join(format!("{}.json", acc.account_id));
    read_json_value(&flat).ok().flatten()
}

fn extract_snapshot_windows(raw: &Value) -> Option<&Vec<Value>> {
    if let Some(arr) = raw
        .get("snapshot")
        .and_then(|s| s.get("windows"))
        .and_then(Value::as_array)
    {
        return Some(arr);
    }
    if let Some(map) = raw.get("snapshots").and_then(Value::as_object) {
        for v in map.values() {
            if let Some(arr) = v.get("windows").and_then(Value::as_array) {
                return Some(arr);
            }
        }
    }
    raw.get("windows").and_then(Value::as_array)
}

#[inline(never)]
pub(crate) fn load_cached_snapshot(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    account_hash: Option<&str>,
    name: &str,
    brand_id: &str,
    threshold_pct: f64,
) -> Option<PlanAccountView> {
    let raw = resolve_cached_snapshot_json(data_dir, acc, account_hash)?;
    let windows_arr = extract_snapshot_windows(&raw)?;
    let mut windows = Vec::with_capacity(windows_arr.len());
    let mut worst = "ok";
    for w in windows_arr {
        let used = w.get("used_percent").and_then(Value::as_f64).unwrap_or(0.0);
        let label = w
            .get("label")
            .and_then(Value::as_str)
            .or_else(|| w.get("kind").and_then(Value::as_str))
            .unwrap_or("window")
            .to_string();
        let rem = (100.0 - used).clamp(0.0, 100.0);
        let tone = classify_tone(rem, threshold_pct, &mut worst);
        windows.push(WindowQuotaView {
            label,
            used_percent: used,
            tone: tone.to_string(),
            risk: String::new(),
            threshold_percent: threshold_pct,
            reset_label: w
                .get("reset_at")
                .and_then(Value::as_str)
                .map(|s| s.chars().take(10).collect())
                .unwrap_or_default(),
        });
    }
    Some(PlanAccountView {
        id: acc.account_id.clone(),
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        tone: worst.to_string(),
        windows,
        last_error: None,
        is_stale: true,
    })
}

#[inline(never)]
fn snapshot_to_view(
    account_id: &str,
    name: &str,
    brand_id: &str,
    snap: &UsageSnapshot,
    threshold_pct: f64,
    now: DateTime<Utc>,
) -> PlanAccountView {
    let mut worst = "ok";
    let windows = snap
        .windows
        .iter()
        .map(|w| {
            let rem = w.remaining_percent().clamp(0.0, 100.0);
            let tone = classify_tone(rem, threshold_pct, &mut worst);
            WindowQuotaView {
                label: w.label.clone().unwrap_or_else(|| match w.kind.as_str() {
                    "five_hour" => "5 小时".to_string(),
                    "weekly" | "seven_day" => "每周".to_string(),
                    "monthly" => "每月".to_string(),
                    other => tpm_core::presentation::labels::sanitize_display_label(other),
                }),
                used_percent: w.used_percent,
                tone: tone.to_string(),
                risk: String::new(),
                threshold_percent: threshold_pct,
                reset_label: w
                    .reset_at
                    .map(|ts| format_reset_countdown((ts - now).num_seconds()))
                    .unwrap_or_default(),
            }
        })
        .collect();
    PlanAccountView {
        id: account_id.to_string(),
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        tone: worst.to_string(),
        windows,
        last_error: None,
        is_stale: false,
    }
}

fn classify_tone(rem: f64, threshold_pct: f64, worst: &mut &str) -> &'static str {
    if rem <= 0.0 {
        *worst = "error";
        "error"
    } else if rem < threshold_pct {
        if *worst != "error" {
            *worst = "warning";
        }
        "warning"
    } else {
        "ok"
    }
}
