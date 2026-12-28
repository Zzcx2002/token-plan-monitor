#![forbid(unsafe_code)]

//! Local provider runners extracted from `collector_live.rs` (Wave R10C):
//! - Extensionless `normalize_exe_stem` matching `process_spi.rs`
//! - `SliceAntigravityDiscovery` with `GetExtendedTcpTable` loopback port fallback
//! - Tier 1/2 Antigravity & Codex helpers with `stop_flag` checks and sanitized errors.

use std::collections::HashSet;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};

use chrono::{DateTime, Utc};
use tpm_core::http::HttpTransport;
use tpm_core::providers::antigravity::{
    default_daemon_dirs, parse_csrf_and_endpoints_from_args, AntigravityClient,
    LocalServerEndpoint, ServerDiscovery,
};
use tpm_core::providers::antigravity_discovery::discover_daemon_file_servers_with_ports;
pub(crate) use tpm_core::providers::antigravity_discovery::ANTIGRAVITY_EXES;
use tpm_core::providers::codex::{CodexClient, CodexRpcSource};
use tpm_core::providers::models::{
    ErrorCategory, ProviderErrorDetail, ProviderResult, UsageSnapshot,
};
use tpm_core::sys_win::process_spi::{SpiProcessRow, SpiProcessSampler};
use tpm_core::sys_win::tcp_ports::listening_loopback_ports_for_pid;

use crate::collector_live::DynHttpTransport;
use crate::collector_local_providers::{
    codex_session_roots, AgyCliQuotaSource, CodexAppServerRpc, LocalProviderAccountCache,
};

/// Normalize an executable name to a lowercase extensionless stem matching `process_spi.rs`.
pub(crate) fn normalize_exe_stem(raw: &str) -> String {
    let trimmed = raw.trim().trim_matches('"').trim_matches('\'');
    let base = trimmed
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or(trimmed)
        .to_ascii_lowercase();
    base.strip_suffix(".exe").unwrap_or(&base).to_string()
}

pub(crate) fn has_live_antigravity_process(rows: &[SpiProcessRow]) -> bool {
    rows.iter()
        .any(|r| ANTIGRAVITY_EXES.contains(&normalize_exe_stem(&r.image_name).as_str()))
}

struct StaticDiscovery(Vec<LocalServerEndpoint>);

impl ServerDiscovery for StaticDiscovery {
    fn discover(&self) -> Vec<LocalServerEndpoint> {
        self.0.clone()
    }
}

/// Reuse already-polled `SpiProcessRow` entries for Antigravity loopback discovery.
pub(crate) struct SliceAntigravityDiscovery<'a> {
    rows: &'a [SpiProcessRow],
    cached_endpoint: Option<&'a LocalServerEndpoint>,
}

impl<'a> SliceAntigravityDiscovery<'a> {
    #[allow(dead_code)]
    pub(crate) fn new(rows: &'a [SpiProcessRow]) -> Self {
        Self {
            rows,
            cached_endpoint: None,
        }
    }

    pub(crate) fn with_cached(
        rows: &'a [SpiProcessRow],
        cached_endpoint: Option<&'a LocalServerEndpoint>,
    ) -> Self {
        Self {
            rows,
            cached_endpoint,
        }
    }

    pub(crate) fn discover_with_ports(
        &self,
        daemon_dirs: &[PathBuf],
        port_lookup: impl Fn(u32) -> Vec<u16>,
    ) -> Vec<LocalServerEndpoint> {
        let live: Vec<(u32, &str, &str)> = self
            .rows
            .iter()
            .filter(|r| ANTIGRAVITY_EXES.contains(&normalize_exe_stem(&r.image_name).as_str()))
            .map(|r| (r.pid, r.image_name.as_str(), r.args.as_str()))
            .collect();
        if live.is_empty() {
            return Vec::new();
        }
        let mut seen: HashSet<(u32, String, u16, String)> = HashSet::new();
        let mut endpoints = Vec::new();
        let mut push_ep = |ep: LocalServerEndpoint| {
            if seen.insert((ep.pid, ep.host.clone(), ep.port, ep.scheme.clone())) {
                endpoints.push(ep);
            }
        };
        if let Some(cached) = self.cached_endpoint {
            if live.iter().any(|(pid, _, _)| *pid == cached.pid) {
                push_ep(cached.clone());
            }
        }
        let daemon_eps = discover_daemon_file_servers_with_ports(&live, daemon_dirs, &port_lookup);
        let daemon_pids: HashSet<u32> = daemon_eps.iter().map(|ep| ep.pid).collect();
        for ep in daemon_eps {
            push_ep(ep);
        }
        for (pid, _name, args) in live {
            if daemon_pids.contains(&pid) {
                continue;
            }
            let (Some(csrf), mut port_schemes) = parse_csrf_and_endpoints_from_args(args) else {
                continue;
            };
            if port_schemes.is_empty() {
                for port in port_lookup(pid).into_iter().filter(|&p| p != 0) {
                    port_schemes.push((port, "https"));
                    port_schemes.push((port, "http"));
                }
            }
            for (port, scheme) in port_schemes {
                if let Ok(ep) =
                    LocalServerEndpoint::new(pid, "127.0.0.1", port, csrf.clone(), scheme)
                {
                    push_ep(ep);
                }
            }
        }
        endpoints
    }
}

impl ServerDiscovery for SliceAntigravityDiscovery<'_> {
    fn discover(&self) -> Vec<LocalServerEndpoint> {
        self.discover_with_ports(&default_daemon_dirs(), listening_loopback_ports_for_pid)
    }
}

pub(crate) fn sanitized_codex_error(err: &ProviderErrorDetail) -> &'static str {
    match err.category {
        ErrorCategory::Authentication => "Codex 未登录或会话已过期，请先完成登录",
        ErrorCategory::NoActivePlan => "当前 Codex 账号暂无活跃套餐",
        ErrorCategory::Configuration => "未找到本机 Codex 命令行工具",
        ErrorCategory::Parse => "Codex 响应格式异常",
        _ => "无法获取 Codex 配额数据",
    }
}

pub(crate) fn sanitized_provider_error(provider: &str, err: &ProviderErrorDetail) -> &'static str {
    if provider == "codex" {
        return sanitized_codex_error(err);
    }
    match err.category {
        ErrorCategory::Authentication => "凭据无效或已过期",
        ErrorCategory::Configuration if provider == "antigravity" => "未安装命令行工具",
        ErrorCategory::Configuration => "账号配置未完成",
        ErrorCategory::NoActivePlan => "当前账号暂无活跃套餐",
        ErrorCategory::Parse => "响应格式异常",
        _ => "无法获取配额数据",
    }
}

/// Tier 1 loopback RPC only for Antigravity (used by `0 -> >0` early refresh, zero `agy` spawn).
pub(crate) fn query_antigravity_tier1_only<T: HttpTransport>(
    transport: T,
    spi_rows: &[SpiProcessRow],
    plan_scope: &str,
    mut cache: Option<&mut LocalProviderAccountCache>,
    now: DateTime<Utc>,
) -> ProviderResult<UsageSnapshot> {
    let cached_ep = cache.as_deref().and_then(|c| c.cached_endpoint.as_ref());
    let endpoints = SliceAntigravityDiscovery::with_cached(spi_rows, cached_ep).discover();
    if endpoints.is_empty() {
        return Err(ProviderErrorDetail::network(
            "未检测到运行中的 Antigravity 进程",
        ));
    }
    let mut last_err = ProviderErrorDetail::network("未检测到运行中的 Antigravity 服务");
    for ep in endpoints {
        let dyn_t = DynHttpTransport {
            inner: &transport,
            base: None,
        };
        match AntigravityClient::new(dyn_t, StaticDiscovery(vec![ep.clone()]))
            .query_all(plan_scope, now)
        {
            Ok(mut snaps) => {
                if let Some(snap) = snaps.pop() {
                    if let Some(c) = cache.as_deref_mut() {
                        c.last_live_queried_at = Some(snap.queried_at);
                        c.cached_endpoint = Some(ep.clone());
                        if let Some(ref pn) = snap.plan_name {
                            c.remember_plan_name(ep.pid, ep.port, pn.clone());
                        }
                    }
                    return Ok(snap);
                }
            }
            Err(err) => {
                if err.category == ErrorCategory::Configuration {
                    return Err(err);
                }
                last_err = err;
            }
        }
    }
    if let Some(c) = cache {
        c.cached_endpoint = None;
    }
    Err(last_err)
}

pub(crate) fn query_antigravity_with_cli<T: HttpTransport>(
    transport: T,
    spi_rows: &[SpiProcessRow],
    plan_scope: &str,
    mut cache: Option<&mut LocalProviderAccountCache>,
    stop_flag: &AtomicBool,
    now: DateTime<Utc>,
    cli_query: impl FnOnce(DateTime<Utc>) -> ProviderResult<UsageSnapshot>,
) -> ProviderResult<UsageSnapshot> {
    let tier1 =
        query_antigravity_tier1_only(transport, spi_rows, plan_scope, cache.as_deref_mut(), now);
    match tier1 {
        Ok(snap) => Ok(snap),
        Err(err)
            if matches!(
                err.category,
                ErrorCategory::Authentication | ErrorCategory::Configuration
            ) =>
        {
            Err(err)
        }
        Err(tier1_err) => {
            if stop_flag.load(Ordering::Acquire) {
                return Err(tier1_err);
            }
            let snap = cli_query(now)?;
            if let Some(c) = cache {
                c.last_live_queried_at = Some(snap.queried_at);
            }
            Ok(snap)
        }
    }
}

/// Poll local Antigravity (Tier 1 loopback Connect RPC -> Tier 2 headless `agy --no-server usage --json`).
#[inline(never)]
pub(crate) fn query_antigravity_local<T: HttpTransport>(
    transport: T,
    spi_rows: Option<&[SpiProcessRow]>,
    plan_scope: &str,
    cache: Option<&mut LocalProviderAccountCache>,
    stop_flag: &AtomicBool,
    now: DateTime<Utc>,
) -> ProviderResult<UsageSnapshot> {
    let owned_rows;
    let rows = if let Some(r) = spi_rows {
        r
    } else {
        let mut spi = SpiProcessSampler::new();
        let targets: HashSet<String> = ANTIGRAVITY_EXES.iter().map(|s| (*s).to_string()).collect();
        owned_rows = spi
            .poll(&targets, Some(std::process::id()))
            .unwrap_or_default();
        &owned_rows
    };
    query_antigravity_with_cli(transport, rows, plan_scope, cache, stop_flag, now, |ts| {
        AgyCliQuotaSource::default().query(ts)
    })
}

pub(crate) fn query_codex_with_rpc<R: CodexRpcSource>(
    rpc: R,
    roots: Vec<PathBuf>,
    plan_scope: &str,
    cache: Option<&mut LocalProviderAccountCache>,
    now: DateTime<Utc>,
) -> ProviderResult<UsageSnapshot> {
    let prev_ts = cache.as_deref().and_then(|c| c.last_live_queried_at);
    let mut client = CodexClient::with_session_roots(rpc, roots).with_last_live_queried_at(prev_ts);
    let res = client.query_all(plan_scope, now).and_then(|mut v| {
        v.pop()
            .ok_or_else(|| ProviderErrorDetail::parse("未返回配额窗口"))
    });
    if let Some(c) = cache {
        if let Some(ts) = client.last_live_queried_at() {
            c.last_live_queried_at = Some(ts);
        }
    }
    res
}

/// Poll local Codex (Tier 1 headless `codex app-server` -> Tier 2 multi-root incl. Orca sessions).
/// NEVER reads `~/.codex/auth.json`.
#[inline(never)]
pub(crate) fn query_codex_local(
    plan_scope: &str,
    cache: Option<&mut LocalProviderAccountCache>,
    stop_flag: &AtomicBool,
    now: DateTime<Utc>,
) -> ProviderResult<UsageSnapshot> {
    if stop_flag.load(Ordering::Acquire) {
        return Err(ProviderErrorDetail::network("采集任务已取消"));
    }
    query_codex_with_rpc(
        CodexAppServerRpc::default(),
        codex_session_roots(),
        plan_scope,
        cache,
        now,
    )
}
