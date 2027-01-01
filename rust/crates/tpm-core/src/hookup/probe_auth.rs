#![forbid(unsafe_code)]

//! Bounded HTTPS preflight auth probe (`GET <base>/models`) before writing 9 CLI configs
//! (`item:262 #2`). Enforces `D-39` URL guard, `<= 5s` timeout, `<= 32 KiB` body cap,
//! zero retries, disabled redirects/cookies, immediate key zeroization, and zero key echo.

use std::sync::atomic::{fence, Ordering};
use std::time::Instant;

use crate::hookup::catalog_http::validate_ascii_secret;
use crate::hookup::catalog_parse::strip_endpoint_suffixes;
use crate::hookup::diff_preview::redact_secret_in_text;
use crate::hookup::matrix::{is_official_plan_host_for_provider, PlanScopeKind};
use crate::hookup::resolve_context::resolve_plan_scope_kind;
use crate::hookup::url_util::{
    is_exact_bailian_coding_host, is_exact_bailian_token_host, is_exact_official_remote_host,
    is_exact_volc_ark_host, normalize_single_trailing_dot, split_url, MIMO_TOKEN_PLAN_HOSTS,
};
use crate::http::{is_loopback_host, HttpError, HttpRequest, HttpTransport};
use crate::metered::proxy::ssrf::is_forbidden_host;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};
use crate::vault::{CredentialVault, SecretBackend};

pub const PROBE_AUTH_TIMEOUT_MS: u32 = 5_000;
pub const PROBE_AUTH_MAX_BODY_BYTES: usize = 32 * 1024;
const ANTHROPIC_VERSION: &str = "2023-06-01";

/// Move a `String`'s backing bytes out and wipe them with zeros.
pub(crate) fn zeroize_string(s: &mut String) {
    let mut bytes = std::mem::take(s).into_bytes();
    bytes.fill(0);
    std::hint::black_box(bytes.as_slice());
    fence(Ordering::SeqCst);
}

#[derive(Clone, Default)]
pub struct HookupProbeAuthRequest {
    pub provider: String,
    pub plan_scope: String,
    pub account_id: Option<String>,
    pub account_plan_scope: Option<String>,
    pub api_mode: String,
    pub base_url: String,
    pub api_key: Option<String>,
    pub env_key: Option<String>,
    pub model: Option<String>,
    pub allow_unofficial_manual: bool,
    pub is_manual_mode: bool,
}

impl std::fmt::Debug for HookupProbeAuthRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("HookupProbeAuthRequest")
            .field("provider", &self.provider)
            .field("plan_scope", &self.plan_scope)
            .field("account_id", &self.account_id)
            .field("api_mode", &self.api_mode)
            .field("base_url", &self.base_url)
            .field("api_key", &self.api_key.as_ref().map(|_| "<redacted>"))
            .field("env_key", &self.env_key)
            .field("model", &self.model)
            .field("allow_unofficial_manual", &self.allow_unofficial_manual)
            .field("is_manual_mode", &self.is_manual_mode)
            .finish()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HookupProbeAuthStatus {
    Verified,
    AuthFailed,
    WrongKeyPool,
    NetworkError,
    BlockedUrl,
    SkippedEnvKey,
}

impl HookupProbeAuthStatus {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Verified => "verified",
            Self::AuthFailed => "auth_failed",
            Self::WrongKeyPool => "wrong_key_pool",
            Self::NetworkError => "network_error",
            Self::BlockedUrl => "blocked_url",
            Self::SkippedEnvKey => "skipped_env_key",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HookupProbeAuthResponse {
    pub status: HookupProbeAuthStatus,
    pub http_status: Option<u16>,
    pub endpoint_probed: Option<String>,
    pub latency_ms: Option<u64>,
    pub message_zh: String,
}

fn resp_with(
    status: HookupProbeAuthStatus,
    http_status: Option<u16>,
    endpoint_probed: Option<String>,
    latency_ms: Option<u64>,
    msg: impl Into<String>,
) -> HookupProbeAuthResponse {
    HookupProbeAuthResponse {
        status,
        http_status,
        endpoint_probed,
        latency_ms,
        message_zh: msg.into(),
    }
}

fn is_plan_provider(provider: &str) -> bool {
    matches!(
        provider.trim(),
        PROVIDER_VOLCENGINE | PROVIDER_BAILIAN | PROVIDER_XIAOMI_MIMO
    )
}

fn is_anthropic_probe(api_mode: &str, host: &str, path_lower: &str) -> bool {
    let m = api_mode.trim().to_ascii_lowercase();
    if matches!(
        m.as_str(),
        "anthropic" | "anthropic_messages" | "anthropic-messages"
    ) {
        return true;
    }
    if !m.is_empty() {
        return false;
    }
    host == "api.anthropic.com"
        || path_lower.ends_with("/anthropic")
        || path_lower.ends_with("/apps/anthropic")
        || path_lower == "/api/coding"
        || path_lower == "/api/plan"
}

fn build_models_probe_url(
    scheme: &str,
    netloc: &str,
    host: &str,
    raw_path: &str,
) -> (String, String) {
    let stripped = strip_endpoint_suffixes(raw_path);
    let lower = stripped.to_ascii_lowercase();
    let probe_path = if host == "api.anthropic.com" && (lower.is_empty() || lower == "/") {
        "/v1/models".to_string()
    } else if lower.ends_with("/models") {
        stripped.to_string()
    } else if stripped.is_empty() || stripped == "/" {
        "/v1/models".to_string()
    } else {
        format!("{}/models", stripped.trim_end_matches('/'))
    };
    (format!("{scheme}://{netloc}{probe_path}"), lower)
}

fn validate_probe_url(
    req: &HookupProbeAuthRequest,
    plan_scope_kind: Option<PlanScopeKind>,
) -> Result<(String, String, String), String> {
    let raw = req.base_url.trim();
    if raw.is_empty()
        || raw
            .chars()
            .any(|c| c.is_whitespace() || (c as u32) < 32 || (c as u32) == 127)
        || raw.contains('?')
        || raw.contains('#')
        || raw.contains('\\')
    {
        return Err("已拦截：探测地址为空或包含非法字符".to_string());
    }
    let parsed = split_url(raw).map_err(|_| "已拦截：探测地址格式无效".to_string())?;
    if parsed.has_userinfo || parsed.scheme != "https" || !parsed.port.is_none_or(|p| p == 443) {
        return Err("已拦截：鉴权探活仅允许无凭据的 HTTPS 默认 443 端口地址".to_string());
    }
    let Some(host) = parsed
        .hostname
        .as_deref()
        .and_then(normalize_single_trailing_dot)
    else {
        return Err("已拦截：探测地址缺少主机名".to_string());
    };
    if host.contains('%')
        || host.ends_with(".internal")
        || is_loopback_host(&host)
        || is_forbidden_host(&host)
    {
        return Err("已拦截：禁止向本机、内网或保留地址发起鉴权探活".to_string());
    }
    let path_lower = parsed.path.trim_end_matches('/').to_ascii_lowercase();
    if path_lower.starts_with("/p/") {
        return Err("已拦截：禁止向本地代理路径发起套餐鉴权探活".to_string());
    }
    let prov = req.provider.trim();
    let is_plan = !req.is_manual_mode && is_plan_provider(prov);
    if is_plan {
        if (host.ends_with(".volces.com")
            && (path_lower == "/api/v3"
                || path_lower.starts_with("/api/v3/")
                || path_lower == "/api/compatible"
                || path_lower.starts_with("/api/compatible/")))
            || host == "dashscope.aliyuncs.com"
            || host == "api.xiaomimimo.com"
            || path_lower == "/api/paas/v4"
            || path_lower.starts_with("/api/paas/v4/")
        {
            return Err(
                "已拦截：检测到按量计费端点，套餐模式禁止向 /api/v3 或按量地址探活".to_string(),
            );
        }
        if !is_official_plan_host_for_provider(prov, &host) {
            return Err("已拦截：套餐模式仅允许向官方套餐域名发起鉴权探活".to_string());
        }
        if let Some(kind) = plan_scope_kind {
            match kind {
                PlanScopeKind::VolcCodingPersonal | PlanScopeKind::VolcCodingTeam => {
                    if !is_exact_volc_ark_host(&host)
                        || path_lower == "/api/plan"
                        || path_lower.starts_with("/api/plan/")
                    {
                        return Err("已拦截：Coding Plan 与 Agent Plan 端点不匹配".to_string());
                    }
                }
                PlanScopeKind::VolcAgentPersonal | PlanScopeKind::VolcAgentTeam => {
                    if !is_exact_volc_ark_host(&host)
                        || path_lower == "/api/coding"
                        || path_lower.starts_with("/api/coding/")
                    {
                        return Err("已拦截：Agent Plan 与 Coding Plan 端点不匹配".to_string());
                    }
                }
                PlanScopeKind::BailianCoding => {
                    if !is_exact_bailian_coding_host(&host) {
                        return Err(
                            "已拦截：百炼 Coding Plan 仅允许访问 coding 官方域名".to_string()
                        );
                    }
                }
                PlanScopeKind::BailianToken => {
                    if !is_exact_bailian_token_host(&host) {
                        return Err(
                            "已拦截：百炼 Token Plan 仅允许访问 token-plan 官方域名".to_string()
                        );
                    }
                }
                PlanScopeKind::MimoToken => {
                    if !MIMO_TOKEN_PLAN_HOSTS.contains(&host.as_str()) {
                        return Err("已拦截：小米 MiMo 套餐仅允许访问官方三个区域域名".to_string());
                    }
                }
            }
        }
    } else if !is_official_plan_host_for_provider(prov, &host)
        && !is_exact_official_remote_host(&parsed)
        && !req.allow_unofficial_manual
    {
        return Err("已拦截：非官方自定义地址需显式确认后才允许发起鉴权探活".to_string());
    }
    let (probe_url, norm_path) =
        build_models_probe_url(&parsed.scheme, &parsed.netloc, &host, &parsed.path);
    Ok((probe_url, host, norm_path))
}

fn check_key_pool_prefix(kind: PlanScopeKind, key: &str) -> Result<(), &'static str> {
    let lower = key.to_ascii_lowercase();
    match kind {
        PlanScopeKind::BailianCoding if !lower.starts_with("sk-sp-") => {
            Err("密钥池不匹配：百炼 Coding Plan 须使用专属 sk-sp- 前缀密钥")
        }
        PlanScopeKind::BailianToken if lower.starts_with("sk-sp-") => {
            Err("密钥池不匹配：百炼 Token Plan 不能混用 Coding Plan 的 sk-sp- 密钥")
        }
        PlanScopeKind::MimoToken
            if lower.starts_with("sk-")
                || !matches!(
                    lower.as_str(),
                    s if s.starts_with("tp-") || s.starts_with("ttp-") || s.starts_with("tpp-")
                ) =>
        {
            Err("密钥池不匹配：小米 MiMo 套餐须使用 tp-/ttp-/tpp- 前缀密钥，严禁混用按量 sk- 密钥")
        }
        _ => Ok(()),
    }
}

/// Run bounded single-attempt HTTPS auth preflight against an injectable transport & vault.
pub fn probe_hookup_auth_with_transport<T: HttpTransport, B: SecretBackend + ?Sized>(
    req: &HookupProbeAuthRequest,
    vault: &B,
    transport: &T,
) -> HookupProbeAuthResponse {
    let is_plan = !req.is_manual_mode && is_plan_provider(&req.provider);
    let plan_scope_kind = if is_plan {
        resolve_plan_scope_kind(&req.provider, &req.plan_scope, None).ok()
    } else {
        None
    };

    // 1. Run D-39 URL guard FIRST whenever base_url is present (or non-env_key mode).
    let has_inline_key = req.api_key.as_deref().is_some_and(|k| !k.trim().is_empty());
    let has_env_key = req.env_key.as_deref().is_some_and(|e| !e.trim().is_empty());
    let (probe_url, host, path_lower) = match validate_probe_url(req, plan_scope_kind) {
        Ok(parts) => parts,
        Err(msg) => {
            if !has_inline_key && has_env_key && req.base_url.trim().is_empty() {
                return resp_with(
                    HookupProbeAuthStatus::SkippedEnvKey,
                    None,
                    None,
                    None,
                    "当前使用环境变量密钥模式，已跳过在线鉴权探活（未发起网络请求）",
                );
            }
            return resp_with(HookupProbeAuthStatus::BlockedUrl, None, None, None, msg);
        }
    };

    // 2. env_key mode with no inline api_key skips network & Vault completely.
    if !has_inline_key && has_env_key {
        return resp_with(
            HookupProbeAuthStatus::SkippedEnvKey,
            None,
            Some(probe_url),
            None,
            "当前使用环境变量密钥模式，已跳过在线鉴权探活（未发起网络请求）",
        );
    }

    // 3. Resolve key from inline input or strictly scoped Vault slot.
    let mut key = if has_inline_key {
        req.api_key.as_deref().unwrap_or("").trim().to_string()
    } else {
        let cv = CredentialVault::new(vault);
        let load_res = if let Some(kind) = plan_scope_kind {
            let acct_scope = req.account_plan_scope.as_deref().unwrap_or("all");
            cv.load_inference_key_scoped(
                &req.provider,
                req.account_id.as_deref(),
                kind.canonical_scope_slug(),
                acct_scope,
            )
        } else {
            cv.load_manual_hookup_key(&req.provider, Some(&req.base_url))
        };
        match load_res {
            Ok(Some(k)) => k.trim().to_string(),
            Ok(None) => {
                return resp_with(
                    HookupProbeAuthStatus::AuthFailed,
                    None,
                    Some(probe_url),
                    None,
                    "未找到可用的推理密钥，请先输入或保存对应密钥池的密钥",
                );
            }
            Err(_) => {
                return resp_with(
                    HookupProbeAuthStatus::AuthFailed,
                    None,
                    Some(probe_url),
                    None,
                    "读取本地密钥库失败，请检查系统凭据访问权限后重试",
                );
            }
        }
    };

    if !validate_ascii_secret(&key) {
        zeroize_string(&mut key);
        return resp_with(
            HookupProbeAuthStatus::AuthFailed,
            None,
            Some(probe_url),
            None,
            "推理密钥包含空白或非法字符，请检查后重试",
        );
    }

    // 4. Key-pool prefix check before any network traffic.
    if let Some(kind) = plan_scope_kind {
        if let Err(msg) = check_key_pool_prefix(kind, &key) {
            zeroize_string(&mut key);
            return resp_with(
                HookupProbeAuthStatus::WrongKeyPool,
                None,
                Some(probe_url),
                None,
                msg,
            );
        }
    }

    // 5. Build bounded single-attempt read-only GET <base>/models request.
    let use_anthropic = is_anthropic_probe(&req.api_mode, &host, &path_lower);
    let mut http_req = HttpRequest::get(probe_url.clone())
        .with_timeouts(PROBE_AUTH_TIMEOUT_MS, PROBE_AUTH_TIMEOUT_MS)
        .with_max_response_bytes(PROBE_AUTH_MAX_BODY_BYTES)
        .with_disable_cookies(true)
        .with_localhost_insecure(false)
        .with_header("Accept", "application/json");
    if use_anthropic {
        http_req = http_req
            .with_header("x-api-key", key.clone())
            .with_header("anthropic-version", ANTHROPIC_VERSION);
    } else {
        http_req = http_req.with_header("Authorization", format!("Bearer {key}"));
    }

    // 6. Execute ONCE (zero retries), then immediately zeroize temporary buffers.
    let started = Instant::now();
    let result = transport.send(&http_req);
    let latency_ms = u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX);
    let secret_ref = key.clone();
    zeroize_string(&mut key);
    for (_, val) in &mut http_req.headers {
        zeroize_string(val);
    }

    let mut resp = match result {
        Ok(http_resp) => {
            let code = http_resp.status;
            match code {
                200..=299 => resp_with(
                    HookupProbeAuthStatus::Verified,
                    Some(code),
                    Some(probe_url),
                    Some(latency_ms),
                    "推理端点鉴权预检通过，可继续预览与写入",
                ),
                300..=399 => resp_with(
                    HookupProbeAuthStatus::BlockedUrl,
                    Some(code),
                    Some(probe_url),
                    Some(latency_ms),
                    format!("鉴权预检触发重定向（HTTP {code}），已拒绝跟随重定向"),
                ),
                401 | 403 => resp_with(
                    HookupProbeAuthStatus::AuthFailed,
                    Some(code),
                    Some(probe_url),
                    Some(latency_ms),
                    format!("推理端点鉴权失败（HTTP {code}），已阻止写入，请核对密钥池与权限"),
                ),
                _ => resp_with(
                    HookupProbeAuthStatus::NetworkError,
                    Some(code),
                    Some(probe_url),
                    Some(latency_ms),
                    format!("鉴权预检收到异常响应（HTTP {code}），请稍后重试或确认端点地址"),
                ),
            }
        }
        Err(HttpError::InvalidUrl(_) | HttpError::InsecureNonLoopback(_)) => resp_with(
            HookupProbeAuthStatus::BlockedUrl,
            None,
            Some(probe_url),
            Some(latency_ms),
            "已拦截：探测地址未通过安全校验",
        ),
        Err(HttpError::ResponseTooLarge { .. }) => resp_with(
            HookupProbeAuthStatus::NetworkError,
            None,
            Some(probe_url),
            Some(latency_ms),
            "鉴权预检响应体超过 32 KiB 上限，已中止读取",
        ),
        Err(HttpError::Timeout(_)) => resp_with(
            HookupProbeAuthStatus::NetworkError,
            None,
            Some(probe_url),
            Some(latency_ms),
            "鉴权预检超时（5s），请检查网络连通性",
        ),
        Err(HttpError::Tls(_)) => resp_with(
            HookupProbeAuthStatus::NetworkError,
            None,
            Some(probe_url),
            Some(latency_ms),
            "TLS 证书校验失败，请检查网络或代理设置",
        ),
        Err(_) => resp_with(
            HookupProbeAuthStatus::NetworkError,
            None,
            Some(probe_url),
            Some(latency_ms),
            "无法连接推理端点完成鉴权预检",
        ),
    };
    let mut secret_wipe = secret_ref;
    resp.message_zh = redact_secret_in_text(&resp.message_zh, &[secret_wipe.as_str()]);
    zeroize_string(&mut secret_wipe);
    resp
}

/// Run bounded single-attempt HTTPS auth preflight using the platform default transport.
#[cfg(any(windows, target_os = "macos"))]
pub fn probe_hookup_auth<B: SecretBackend + ?Sized>(
    req: &HookupProbeAuthRequest,
    vault: &B,
) -> HookupProbeAuthResponse {
    let transport = crate::http::default_transport();
    probe_hookup_auth_with_transport(req, vault, &transport)
}
