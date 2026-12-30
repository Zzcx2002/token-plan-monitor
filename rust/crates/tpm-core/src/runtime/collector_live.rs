#![forbid(unsafe_code)]

//! Live 5-provider quota polling (`HttpTransport` + atomic snapshot/history persistence)
//! and plan history cycle loader. Metered exact-`Decimal` aggregation lives in `collector_metered.rs`.

#[path = "collector_live_local.rs"]
mod collector_live_local;

use std::fs;
use std::net::IpAddr;
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicBool;

pub use self::collector_live_local::{
    has_live_antigravity_process, query_antigravity_local, query_antigravity_tier1_only,
    query_antigravity_with_cli, query_codex_local, query_codex_with_rpc, sanitized_codex_error,
    sanitized_provider_error, ANTIGRAVITY_EXES,
};
pub use self::collector_live_local::{normalize_exe_stem, SliceAntigravityDiscovery};
pub use crate::runtime::collector_history_io::load_plan_history_for_account;
#[cfg(test)]
pub(crate) use crate::runtime::collector_history_io::nested_history_path;
#[cfg(test)]
pub use crate::runtime::collector_history_io::{load_plan_history, load_plan_history_filtered};
pub(crate) use crate::runtime::collector_history_io::{
    nested_snapshot_path, persist_snapshot_and_history, quota_account_hash,
};
use crate::runtime::collector_local_providers::LocalProviderAccountCache;
use crate::runtime::collector_plan_view::{cached_json_to_plan_view, snapshot_to_plan_view};
use crate::runtime::plan_projection::apply_plan_tier_override;

use crate::http::{
    parse_and_validate_http_url, HttpError, HttpRequest, HttpResponse, HttpTransport,
};
use crate::metered::proxy::is_forbidden_host;
use crate::presentation::brand::{brand_display_name, canonical_brand_icon_id};
use crate::providers::bailian_client::BailianClient;
use crate::providers::mimo::XiaomiMiMoClient;
use crate::providers::models::{
    Credentials, ErrorCategory, ProviderErrorDetail, ProviderResult, UsageSnapshot,
};
use crate::providers::signing::{ALIYUN_OFFICIAL_HOSTS, VOLCENGINE_OPENAPI_HOST};
use crate::providers::volcengine::VolcengineClient;
use crate::runtime::proc_platform::ProcessRow;
use crate::schema::config::PlanAccountConfig;
use crate::schema::read_json_value;
use chrono::{DateTime, Utc};
use serde_json::Value;

use crate::runtime::state::PlanAccountView;

const MIMO_OFFICIAL_HOSTS: &[&str] = &[
    "token-plan-cn.xiaomimimo.com",
    "token-plan-sgp.xiaomimimo.com",
    "token-plan-ams.xiaomimimo.com",
];

/// Validated HTTPS endpoint override restricted to official provider hosts (Anti-SSRF `B-07`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ValidatedBaseUrl {
    pub origin: String,
    pub host: String,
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
pub fn validate_plan_base_url(provider: &str, raw_url: &str) -> Result<ValidatedBaseUrl, String> {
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
        origin: crate::runtime::str_kit::concat2("https://", host),
        host: host.to_string(),
    })
}

pub struct DynHttpTransport<'a> {
    pub inner: &'a dyn HttpTransport,
    pub base: Option<ValidatedBaseUrl>,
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
        let rewritten_url = crate::runtime::str_kit::concat2(&base.origin, &orig.path_and_query);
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
    spi_rows: Option<&[ProcessRow]>,
    now: DateTime<Utc>,
) -> PlanAccountView
where
    T: HttpTransport,
    F: Fn(&str, &str) -> Option<Credentials>,
{
    let stop = AtomicBool::new(false);
    poll_plan_account_full(
        data_dir,
        acc,
        threshold_pct,
        transport,
        load_cred,
        spi_rows,
        None,
        &stop,
        now,
    )
}

#[allow(clippy::too_many_arguments)]
pub fn poll_plan_account_full<T, F>(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    threshold_pct: f64,
    transport: T,
    load_cred: &F,
    spi_rows: Option<&[ProcessRow]>,
    mut local_cache: Option<&mut LocalProviderAccountCache>,
    stop_flag: &AtomicBool,
    now: DateTime<Utc>,
) -> PlanAccountView
where
    T: HttpTransport,
    F: Fn(&str, &str) -> Option<Credentials>,
{
    let (name, brand_id) = resolve_account_display(acc);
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
                crate::runtime::runtime_log_warn(
                    "collector",
                    &format!("rejected custom base_url for {}: {msg}", acc.provider),
                );
                return {
                    let mut v = error_plan_view(&acc.account_id, &name, &brand_id, msg);
                    apply_plan_tier_override(&mut v, acc);
                    v
                };
            }
        },
        None => None,
    };
    let poll_res: Result<UsageSnapshot, Option<ProviderErrorDetail>> = match acc.provider.as_str() {
        "antigravity" => query_antigravity_local(
            transport,
            spi_rows,
            plan_scope,
            local_cache.as_deref_mut(),
            stop_flag,
            now,
        )
        .map_err(Some),
        "codex" => query_codex_local(plan_scope, local_cache, stop_flag, now).map_err(Some),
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
                .map_err(Some)
            }
            None => Err(None),
        },
    };
    match poll_res {
        Ok(snap) => {
            persist_snapshot_and_history(data_dir, acc, account_hash.as_deref(), &snap);
            let mut view =
                snapshot_to_plan_view(&acc.account_id, &name, &brand_id, &snap, threshold_pct, now);
            apply_plan_tier_override(&mut view, acc);
            view
        }
        Err(Some(err))
            if acc.provider == "codex"
                && matches!(
                    err.category,
                    ErrorCategory::Authentication | ErrorCategory::NoActivePlan
                ) =>
        {
            let mut view = error_plan_view(
                &acc.account_id,
                &name,
                &brand_id,
                sanitized_codex_error(&err).to_string(),
            );
            apply_plan_tier_override(&mut view, acc);
            view
        }
        Err(err_opt) => {
            if let Some(cached) = load_cached_snapshot_at(
                data_dir,
                acc,
                account_hash.as_deref(),
                &name,
                &brand_id,
                threshold_pct,
                now,
                err_opt.as_ref(),
            ) {
                return cached;
            }
            let (tone, msg) = match err_opt {
                None => ("unconfigured", "无法获取配额数据".to_string()),
                Some(ref e) => (
                    "error",
                    sanitized_provider_error(&acc.provider, e).to_string(),
                ),
            };
            let mut view = PlanAccountView {
                id: acc.account_id.clone(),
                name,
                brand_id,
                tone: tone.to_string(),
                windows: Vec::new(),
                last_error: Some(msg),
                ..Default::default()
            };
            apply_plan_tier_override(&mut view, acc);
            view
        }
    }
}

pub(crate) fn resolve_account_display(acc: &PlanAccountConfig) -> (String, String) {
    let name = if !acc.label.trim().is_empty() {
        acc.label.trim().to_string()
    } else {
        let bn = brand_display_name(&acc.provider);
        if !bn.is_empty() {
            bn.to_string()
        } else {
            crate::presentation::labels::sanitize_display_label(&acc.provider)
        }
    };
    let brand_id = canonical_brand_icon_id(&acc.provider)
        .unwrap_or("")
        .to_string();
    (name, brand_id)
}

fn error_plan_view(account_id: &str, name: &str, brand_id: &str, msg: String) -> PlanAccountView {
    PlanAccountView {
        id: account_id.to_string(),
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        tone: "error".to_string(),
        last_error: Some(msg),
        ..Default::default()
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
) -> ProviderResult<UsageSnapshot> {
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
) -> ProviderResult<UsageSnapshot> {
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
        _ => {
            return Err(ProviderErrorDetail::configuration("不支持的服务商"));
        }
    };
    res?.into_iter()
        .next()
        .ok_or_else(|| ProviderErrorDetail::parse("未返回配额窗口"))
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

#[cfg(test)]
#[inline(never)]
pub(crate) fn load_cached_snapshot(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    account_hash: Option<&str>,
    name: &str,
    brand_id: &str,
    threshold_pct: f64,
) -> Option<PlanAccountView> {
    load_cached_snapshot_at(
        data_dir,
        acc,
        account_hash,
        name,
        brand_id,
        threshold_pct,
        Utc::now(),
        None,
    )
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn load_cached_snapshot_at(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    account_hash: Option<&str>,
    name: &str,
    brand_id: &str,
    threshold_pct: f64,
    now: DateTime<Utc>,
    err: Option<&ProviderErrorDetail>,
) -> Option<PlanAccountView> {
    let raw = resolve_cached_snapshot_json(data_dir, acc, account_hash)?;
    cached_json_to_plan_view(
        &raw,
        &acc.provider,
        &acc.account_id,
        name,
        brand_id,
        threshold_pct,
        now,
        err,
    )
    .map(|mut meta| {
        apply_plan_tier_override(&mut meta.view, acc);
        meta.view
    })
}
