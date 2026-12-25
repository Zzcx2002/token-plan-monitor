#![forbid(unsafe_code)]

//! Deep module for live Plan model catalog fetching (`Volcengine SigV4`,
//! `MiMo`, `Bailian`, `Anthropic`, `OpenAI`, own local proxy).

use std::time::{Duration, Instant};

use chrono::{DateTime, Utc};

pub use crate::hookup::catalog_cache::{
    load_models_cache, save_models_cache, CachedModelsSnapshot, CATALOG_CACHE_STALE_SECS,
};
pub use crate::hookup::catalog_endpoint::{
    is_own_local_proxy_url, resolve_catalog_endpoint, CatalogEndpoint, CatalogProtocol,
};
use crate::hookup::catalog_http::{
    append_query_param, classify_http_status, decode_response_json, extract_http_error_snippet,
    map_transport_err, validate_ascii_secret,
};
use crate::hookup::catalog_parse::{
    is_valid_model_id, merge_with_static_catalog, parse_openai_or_anthropic_models,
    parse_volcengine_plan_models, static_fallback_models, CatalogModelEntry, CatalogParseError,
    ModelListSource,
};
use crate::hookup::diff_preview::redact_secret_in_text;
use crate::hookup::matrix::PLAN_AGREEMENT_REQUIRED_NOTICE;
use crate::hookup::url_util::{is_valid_cloud_region_label, VOLCENGINE_OPENAPI_EXACT_HOST};
use crate::http::{HttpRequest, HttpTransport};
use crate::providers::models::{
    PROVIDER_ANTIGRAVITY, PROVIDER_BAILIAN, PROVIDER_CODEX, PROVIDER_VOLCENGINE,
    PROVIDER_XIAOMI_MIMO,
};
use crate::providers::signing::{
    sign_volcengine_request, VOLCENGINE_API_VERSION, VOLCENGINE_SERVICE,
};
use crate::vault::{guard_mimo_plan_key, CredentialVault, SecretBackend};

pub const CATALOG_CONNECT_TIMEOUT_MS: u32 = 5_000;
pub const CATALOG_READ_TIMEOUT_MS: u32 = 6_000;
pub const CATALOG_TOTAL_DEADLINE_SECS: u64 = 15;
pub const CATALOG_MAX_BODY_BYTES: usize = 2 * 1024 * 1024;
pub const CATALOG_MAX_PAGES: usize = 5;
pub const CATALOG_MAX_MODELS: usize = 500;
const ANTHROPIC_API_VERSION: &str = "2023-06-01";

/// Request payload carrying user-entered key only (Vault secrets stay ephemeral).
#[derive(Clone)]
pub struct CatalogFetchRequest {
    pub provider: String,
    pub cli_id: String,
    pub api_mode: String,
    pub source_kind: String,
    pub base_url: String,
    pub region: String,
    pub plan_scope: String,
    pub plan_account_id: Option<String>,
    pub manual_api_key: String,
    pub running_proxy_port: Option<u16>,
    pub allow_unofficial_manual: bool,
}

impl std::fmt::Debug for CatalogFetchRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("CatalogFetchRequest")
            .field("provider", &self.provider)
            .field("cli_id", &self.cli_id)
            .field("source_kind", &self.source_kind)
            .field("base_url", &self.base_url)
            .field("region", &self.region)
            .field("plan_scope", &self.plan_scope)
            .field("manual_api_key", &"<redacted>")
            .finish()
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct CatalogFetchOutcome {
    pub models: Vec<CatalogModelEntry>,
    pub source: ModelListSource,
    pub source_badge: &'static str,
    pub resolved_url_key: String,
    pub notice: String,
    pub is_error: bool,
    pub plan_agreement_required: bool,
}

fn outcome_from_fallback(
    provider: &str,
    cached_ids: &[String],
    url_key: String,
    notice: String,
    is_error: bool,
    plan_agreement_required: bool,
) -> CatalogFetchOutcome {
    if !cached_ids.is_empty() {
        let models = cached_ids
            .iter()
            .filter(|id| is_valid_model_id(id))
            .map(|id| CatalogModelEntry {
                id: id.clone(),
                label: id.clone(),
                lightweight: false,
                multiplier: None,
            })
            .collect();
        return CatalogFetchOutcome {
            models,
            source: ModelListSource::LocalCache,
            source_badge: ModelListSource::LocalCache.badge_label(),
            resolved_url_key: url_key,
            notice,
            is_error,
            plan_agreement_required,
        };
    }
    let fallback = static_fallback_models(provider);
    let source = if fallback.is_empty() {
        ModelListSource::Empty
    } else {
        ModelListSource::StaticFallback
    };
    CatalogFetchOutcome {
        models: fallback,
        source,
        source_badge: source.badge_label(),
        resolved_url_key: url_key,
        notice,
        is_error,
        plan_agreement_required,
    }
}

fn fetch_volc_openapi(
    ep: &CatalogEndpoint,
    req: &CatalogFetchRequest,
    transport: &dyn HttpTransport,
    ak: &str,
    sk: &str,
    now: DateTime<Utc>,
) -> Result<Vec<CatalogModelEntry>, (String, bool)> {
    let action = ep.volc_action.unwrap_or("ListArkCodingPlanModel");
    let region = if !req.region.trim().is_empty() {
        req.region.trim()
    } else if !ep.volc_region.is_empty() {
        ep.volc_region.as_str()
    } else {
        "cn-beijing"
    };
    if !validate_ascii_secret(ak)
        || !is_valid_cloud_region_label(region)
        || sk.bytes().any(|b| !(32..=126).contains(&b))
    {
        return Err((
            "火山方舟凭据或地域包含非法或非 ASCII 字符".to_string(),
            false,
        ));
    }
    let signed = sign_volcengine_request(
        ak,
        sk,
        action,
        region,
        now,
        VOLCENGINE_SERVICE,
        VOLCENGINE_API_VERSION,
        b"{}",
        None,
    )
    .map_err(|e| (e.message, false))?;
    if !signed
        .url
        .starts_with(&format!("https://{VOLCENGINE_OPENAPI_EXACT_HOST}/"))
    {
        return Err((
            "已拦截：拒绝访问非官方火山方舟控制面地址".to_string(),
            false,
        ));
    }
    let http_req = HttpRequest::post(signed.url, signed.body)
        .with_headers(signed.headers)
        .with_timeouts(CATALOG_CONNECT_TIMEOUT_MS, CATALOG_READ_TIMEOUT_MS)
        .with_max_response_bytes(CATALOG_MAX_BODY_BYTES);
    let resp = transport
        .send(&http_req)
        .map_err(|e| (map_transport_err(&e), false))?;
    if resp.status != 200 {
        let (reason, agree) = extract_http_error_snippet(&resp, true);
        if agree {
            return Err((PLAN_AGREEMENT_REQUIRED_NOTICE.to_string(), true));
        }
        return Err((classify_http_status(resp.status, reason), false));
    }
    let payload = decode_response_json(&resp).map_err(|m| (m, false))?;
    match parse_volcengine_plan_models(&payload, true, CATALOG_MAX_MODELS) {
        Ok(models) => Ok(models),
        Err(CatalogParseError::PlanAgreementRequired) => {
            Err((PLAN_AGREEMENT_REQUIRED_NOTICE.to_string(), true))
        }
        Err(CatalogParseError::Auth(m) | CatalogParseError::Invalid(m)) => Err((m, false)),
    }
}

fn fetch_rest_models(
    ep: &CatalogEndpoint,
    api_key: &str,
    proxy_token: &str,
    transport: &dyn HttpTransport,
) -> Result<Vec<CatalogModelEntry>, (String, bool)> {
    if !api_key.is_empty() && !validate_ascii_secret(api_key) {
        return Err((
            "推理密钥包含空白或非 ASCII 字符，请检查后重试".to_string(),
            false,
        ));
    }
    if !proxy_token.is_empty() && ep.is_own_local_proxy && !validate_ascii_secret(proxy_token) {
        return Err((
            "本地代理令牌包含空白或非 ASCII 字符，请检查后重试".to_string(),
            false,
        ));
    }
    let deadline = Instant::now() + Duration::from_secs(CATALOG_TOTAL_DEADLINE_SECS);
    let mut remaining = CATALOG_MAX_BODY_BYTES;
    let mut next_url = if ep.protocol == CatalogProtocol::Anthropic {
        append_query_param(&ep.models_url, "limit", "100")
    } else {
        ep.models_url.clone()
    };
    let mut all = Vec::new();
    let mut seen_cursors = Vec::new();

    for _ in 0..CATALOG_MAX_PAGES {
        let left_ms = deadline
            .saturating_duration_since(Instant::now())
            .as_millis();
        if left_ms == 0 || remaining == 0 {
            break;
        }
        let clamped_ms = left_ms.min(u32::MAX as u128) as u32;
        let connect_ms = CATALOG_CONNECT_TIMEOUT_MS.min(clamped_ms).max(1);
        let read_ms = CATALOG_READ_TIMEOUT_MS.min(clamped_ms).max(1);
        let mut req = HttpRequest::get(next_url.clone())
            .with_header("Accept", "application/json")
            .with_timeouts(connect_ms, read_ms)
            .with_max_response_bytes(remaining);
        if !api_key.is_empty() {
            if ep.protocol == CatalogProtocol::Anthropic {
                req = req
                    .with_header("x-api-key", api_key)
                    .with_header("anthropic-version", ANTHROPIC_API_VERSION);
            } else {
                req = req.with_header("Authorization", format!("Bearer {api_key}"));
            }
        }
        if !proxy_token.is_empty() && ep.is_own_local_proxy {
            req = req.with_header("X-TPM-Proxy-Token", proxy_token);
        }
        let resp = transport
            .send(&req)
            .map_err(|e| (map_transport_err(&e), false))?;
        if resp.body.len() > remaining {
            return Err(("模型列表响应体超过 2 MiB 上限".to_string(), false));
        }
        if resp.status != 200 {
            let (reason, agree) = extract_http_error_snippet(&resp, false);
            if agree {
                return Err((PLAN_AGREEMENT_REQUIRED_NOTICE.to_string(), true));
            }
            return Err((classify_http_status(resp.status, reason), false));
        }
        remaining = remaining.saturating_sub(resp.body.len());
        let payload = decode_response_json(&resp).map_err(|m| (m, false))?;
        let (page_models, cursor) = parse_openai_or_anthropic_models(&payload, CATALOG_MAX_MODELS)
            .map_err(|e| match e {
                CatalogParseError::PlanAgreementRequired => {
                    (PLAN_AGREEMENT_REQUIRED_NOTICE.to_string(), true)
                }
                CatalogParseError::Auth(m) | CatalogParseError::Invalid(m) => (m, false),
            })?;
        for m in page_models {
            if all.len() >= CATALOG_MAX_MODELS {
                break;
            }
            if !all.iter().any(|x: &CatalogModelEntry| x.id == m.id) {
                all.push(m);
            }
        }
        if ep.protocol != CatalogProtocol::Anthropic {
            break;
        }
        let Some(cur) = cursor else {
            break;
        };
        if seen_cursors.contains(&cur) || all.len() >= CATALOG_MAX_MODELS {
            break;
        }
        seen_cursors.push(cur.clone());
        next_url = append_query_param(
            &append_query_param(&ep.models_url, "limit", "100"),
            "after_id",
            &cur,
        );
    }
    if all.is_empty() {
        return Err(("模型列表为空".to_string(), false));
    }
    Ok(all)
}

/// Fetch live Plan models using `&dyn` dispatch to prevent LLVM monomorphization bloat.
#[inline(never)]
pub fn fetch_hookup_models(
    req: &CatalogFetchRequest,
    transport: &dyn HttpTransport,
    vault: &dyn SecretBackend,
    cached_ids: &[String],
    now: DateTime<Utc>,
) -> CatalogFetchOutcome {
    if matches!(req.provider.as_str(), PROVIDER_CODEX | PROVIDER_ANTIGRAVITY) {
        return outcome_from_fallback(
            &req.provider,
            cached_ids,
            String::new(),
            "该本地账号不支持对外查询模型目录，请直接使用原生客户端或恢复默认。".to_string(),
            false,
            false,
        );
    }
    let ep = match resolve_catalog_endpoint(
        &req.base_url,
        &req.provider,
        &req.plan_scope,
        req.running_proxy_port,
    ) {
        Ok(ep) => ep,
        Err(e) => {
            return outcome_from_fallback(
                &req.provider,
                cached_ids,
                String::new(),
                e.to_user_zh(),
                true,
                false,
            );
        }
    };
    let manual_key = req.manual_api_key.as_str();
    let cred_vault = CredentialVault::new(vault);
    let mut secrets: Vec<String> = Vec::new();
    if !manual_key.is_empty() {
        secrets.push(manual_key.to_string());
    }
    if ep.is_own_local_proxy {
        if req.source_kind != "proxy" {
            return outcome_from_fallback(
                &req.provider,
                cached_ids,
                ep.models_url,
                "已拦截：套餐模式禁止向本地代理查询模型目录".to_string(),
                true,
                false,
            );
        }
        let proxy_tok = cred_vault
            .load_metered_proxy_token()
            .ok()
            .flatten()
            .unwrap_or_default();
        if !proxy_tok.is_empty() {
            secrets.push(proxy_tok.clone());
        }
        let res = fetch_rest_models(&ep, manual_key, &proxy_tok, transport);
        return finalize_fetch(&req.provider, cached_ids, ep.models_url, res, &secrets);
    }
    if ep.protocol == CatalogProtocol::VolcengineOpenApi && ep.is_official_for_provider {
        if let Some(c) = cred_vault
            .load_plan_credentials(PROVIDER_VOLCENGINE, req.plan_account_id.as_deref())
            .ok()
            .flatten()
        {
            secrets.push(c.access_key_id.clone());
            secrets.push(c.secret_access_key.clone());
            let res = fetch_volc_openapi(
                &ep,
                req,
                transport,
                &c.access_key_id,
                &c.secret_access_key,
                now,
            );
            return finalize_fetch(&req.provider, cached_ids, ep.models_url, res, &secrets);
        }
        if manual_key.is_empty() {
            return outcome_from_fallback(
                &req.provider,
                cached_ids,
                ep.models_url,
                "需先在账号页配置火山方舟凭据或填入推理密钥后再刷新模型列表。".to_string(),
                true,
                false,
            );
        }
        let res = fetch_rest_models(&ep, manual_key, "", transport);
        return finalize_fetch(&req.provider, cached_ids, ep.models_url, res, &secrets);
    }
    if req.provider == PROVIDER_XIAOMI_MIMO {
        if !ep.is_official_for_provider {
            return outcome_from_fallback(
                &req.provider,
                cached_ids,
                ep.models_url,
                "已拦截：小米 MiMo 套餐凭据仅允许发往官方三个区域域名".to_string(),
                true,
                false,
            );
        }
        let key = if !manual_key.is_empty() {
            manual_key.to_string()
        } else {
            cred_vault
                .load_plan_credentials(PROVIDER_XIAOMI_MIMO, req.plan_account_id.as_deref())
                .ok()
                .flatten()
                .map(|c| c.secret_access_key)
                .unwrap_or_default()
        };
        if key.is_empty() {
            return outcome_from_fallback(
                &req.provider,
                cached_ids,
                ep.models_url,
                "未找到小米 MiMo 套餐密钥，当前显示缓存或内置目录。".to_string(),
                false,
                false,
            );
        }
        secrets.push(key.clone());
        if !validate_ascii_secret(&key) {
            return outcome_from_fallback(
                &req.provider,
                cached_ids,
                ep.models_url,
                "推理密钥包含空白或非 ASCII 字符，请检查后重试".to_string(),
                true,
                false,
            );
        }
        if guard_mimo_plan_key(&key).is_err() {
            return outcome_from_fallback(
                &req.provider,
                cached_ids,
                ep.models_url,
                "已拦截：小米 MiMo 套餐须使用 tp-/ttp- 前缀密钥，不能混用按量 sk- 密钥".to_string(),
                true,
                false,
            );
        }
        let res = fetch_rest_models(&ep, &key, "", transport);
        return finalize_fetch(&req.provider, cached_ids, ep.models_url, res, &secrets);
    }
    if req.provider == PROVIDER_BAILIAN {
        if !ep.is_official_for_provider {
            return outcome_from_fallback(
                &req.provider,
                cached_ids,
                ep.models_url,
                "已拦截：阿里云百炼套餐仅允许查询官方专属域名".to_string(),
                true,
                false,
            );
        }
        let key = if !manual_key.is_empty() {
            manual_key.to_string()
        } else {
            cred_vault
                .load_inference_key(PROVIDER_BAILIAN, req.plan_account_id.as_deref())
                .ok()
                .flatten()
                .unwrap_or_default()
        };
        if key.is_empty() {
            return outcome_from_fallback(
                &req.provider,
                cached_ids,
                ep.models_url,
                "阿里云百炼监控密钥与推理密钥独立；填入推理密钥后可刷新最新模型，当前显示缓存或内置目录。".to_string(),
                false,
                false,
            );
        }
        secrets.push(key.clone());
        let res = fetch_rest_models(&ep, &key, "", transport);
        return finalize_fetch(&req.provider, cached_ids, ep.models_url, res, &secrets);
    }
    if !ep.is_official_for_provider && !ep.is_official_remote_host && !req.allow_unofficial_manual {
        return outcome_from_fallback(
            &req.provider,
            cached_ids,
            ep.models_url,
            "已拦截：非官方自定义地址需先确认后才能查询模型列表".to_string(),
            true,
            false,
        );
    }
    if manual_key.is_empty() {
        return outcome_from_fallback(
            &req.provider,
            cached_ids,
            ep.models_url,
            "请先填写推理密钥后再查询模型列表。".to_string(),
            true,
            false,
        );
    }
    let res = fetch_rest_models(&ep, manual_key, "", transport);
    finalize_fetch(&req.provider, cached_ids, ep.models_url, res, &secrets)
}

fn finalize_fetch(
    provider: &str,
    cached_ids: &[String],
    url_key: String,
    result: Result<Vec<CatalogModelEntry>, (String, bool)>,
    secrets: &[String],
) -> CatalogFetchOutcome {
    match result {
        Ok(raw_models) => {
            let merged = merge_with_static_catalog(provider, raw_models, true);
            let count = merged.len();
            CatalogFetchOutcome {
                models: merged,
                source: ModelListSource::LiveOnline,
                source_badge: ModelListSource::LiveOnline.badge_label(),
                resolved_url_key: url_key,
                notice: format!("已获取 {count} 个最新可用模型。"),
                is_error: false,
                plan_agreement_required: false,
            }
        }
        Err((msg, agree)) => {
            let refs: Vec<&str> = secrets.iter().map(String::as_str).collect();
            let safe_msg = redact_secret_in_text(&msg, &refs);
            outcome_from_fallback(provider, cached_ids, url_key, safe_msg, true, agree)
        }
    }
}
