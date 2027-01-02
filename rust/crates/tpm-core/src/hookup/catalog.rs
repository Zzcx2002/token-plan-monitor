#![forbid(unsafe_code)]

//! Deep module for live Plan model catalog fetching (`Volcengine SigV4`,
//! `MiMo`, `Bailian`, `Anthropic`, `OpenAI`, own local proxy).

use std::time::{Duration, Instant};

use chrono::{DateTime, Utc};

pub use crate::hookup::catalog_cache::{
    load_models_cache, save_models_cache, CachedModelsSnapshot, CATALOG_CACHE_STALE_SECS,
};
pub use crate::hookup::catalog_endpoint::{
    is_own_local_proxy_url, resolve_catalog_endpoint, resolve_catalog_endpoint_for_source,
    CatalogEndpoint, CatalogProtocol,
};
use crate::hookup::catalog_http::{
    append_query_param, decode_response_json, map_non_200, map_parse_err, map_transport_err,
    outcome_from_fallback, validate_ascii_secret,
};
use crate::hookup::catalog_parse::{
    merge_with_static_catalog, parse_openai_or_anthropic_models, parse_volcengine_plan_models,
    CatalogModelEntry, ModelListSource,
};
pub use crate::hookup::catalog_pinned::{
    PinnedCatalogTransport, PinnedSocketSender, CUSTOM_CATALOG_MAX_BODY_BYTES,
    CUSTOM_CATALOG_TIMEOUT_MS,
};
use crate::hookup::diff_preview::redact_secret_in_text;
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

fn fetch_volc_openapi(
    ep: &CatalogEndpoint,
    req: &CatalogFetchRequest,
    transport: &dyn HttpTransport,
    ak: &str,
    sk: &str,
    now: DateTime<Utc>,
) -> Result<Vec<CatalogModelEntry>, (String, bool)> {
    let action = ep.volc_action.unwrap_or("ListArkCodingPlanModel");
    let region = match (req.region.trim(), ep.volc_region.as_str()) {
        (r, _) if !r.is_empty() => r,
        (_, e) if !e.is_empty() => e,
        _ => "cn-beijing",
    };
    let bad = |m: &str| Err((m.to_string(), false));
    if !validate_ascii_secret(ak)
        || !is_valid_cloud_region_label(region)
        || sk.bytes().any(|b| !(32..=126).contains(&b))
    {
        return bad("火山方舟凭据或地域包含非法或非 ASCII 字符");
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
        return bad("已拦截：拒绝访问非官方火山方舟控制面地址");
    }
    let http_req = HttpRequest::post(signed.url, signed.body)
        .with_headers(signed.headers)
        .with_timeouts(CATALOG_CONNECT_TIMEOUT_MS, CATALOG_READ_TIMEOUT_MS)
        .with_max_response_bytes(CATALOG_MAX_BODY_BYTES);
    let resp = transport
        .send(&http_req)
        .map_err(|e| (map_transport_err(&e, CATALOG_MAX_BODY_BYTES), false))?;
    if resp.status != 200 {
        return Err(map_non_200(&resp, true));
    }
    let payload = decode_response_json(&resp).map_err(|m| (m, false))?;
    parse_volcengine_plan_models(&payload, true, CATALOG_MAX_MODELS).map_err(map_parse_err)
}

fn fetch_rest_models(
    ep: &CatalogEndpoint,
    api_key: &str,
    proxy_token: &str,
    transport: &dyn HttpTransport,
    max_body_bytes: usize,
    timeout_ms: u32,
    max_pages: usize,
) -> Result<Vec<CatalogModelEntry>, (String, bool)> {
    let err = |m: &str| Err((m.to_string(), false));
    if !api_key.is_empty() && !validate_ascii_secret(api_key) {
        return err("推理密钥包含空白或非 ASCII 字符，请检查后重试");
    }
    if !proxy_token.is_empty() && ep.is_own_local_proxy && !validate_ascii_secret(proxy_token) {
        return err("本地代理令牌包含空白或非 ASCII 字符，请检查后重试");
    }
    let deadline_secs = if timeout_ms <= CUSTOM_CATALOG_TIMEOUT_MS {
        u64::from(timeout_ms).div_ceil(1000).max(1)
    } else {
        CATALOG_TOTAL_DEADLINE_SECS
    };
    let deadline = Instant::now() + Duration::from_secs(deadline_secs);
    let mut remaining = max_body_bytes;
    let anth = ep.protocol == CatalogProtocol::Anthropic;
    let base_anth = || append_query_param(&ep.models_url, "limit", "100");
    let mut next_url = if anth {
        base_anth()
    } else {
        ep.models_url.clone()
    };
    let (mut all, mut seen_cursors) = (Vec::new(), Vec::new());

    for _ in 0..max_pages.max(1) {
        let left_ms = deadline
            .saturating_duration_since(Instant::now())
            .as_millis();
        if left_ms == 0 || remaining == 0 {
            break;
        }
        let clamped_ms = left_ms.min(u32::MAX as u128) as u32;
        let mut req = HttpRequest::get(next_url.clone())
            .with_header("Accept", "application/json")
            .with_disable_cookies(true)
            .with_timeouts(
                CATALOG_CONNECT_TIMEOUT_MS
                    .min(timeout_ms)
                    .min(clamped_ms)
                    .max(1),
                timeout_ms.min(clamped_ms).max(1),
            )
            .with_max_response_bytes(remaining);
        if !api_key.is_empty() {
            req = if anth {
                req.with_header("x-api-key", api_key)
                    .with_header("anthropic-version", ANTHROPIC_API_VERSION)
            } else {
                req.with_header("Authorization", format!("Bearer {api_key}"))
            };
        }
        if !proxy_token.is_empty() && ep.is_own_local_proxy {
            req = req.with_header("X-TPM-Proxy-Token", proxy_token);
        }
        let resp = transport
            .send(&req)
            .map_err(|e| (map_transport_err(&e, max_body_bytes), false))?;
        if resp.body.len() > remaining {
            return Err((
                if max_body_bytes <= CUSTOM_CATALOG_MAX_BODY_BYTES {
                    "模型列表响应体超过 64 KiB 上限".to_string()
                } else {
                    "模型列表响应体超过 2 MiB 上限".to_string()
                },
                false,
            ));
        }
        if resp.status != 200 {
            return Err(map_non_200(&resp, false));
        }
        remaining = remaining.saturating_sub(resp.body.len());
        let payload = decode_response_json(&resp).map_err(|m| (m, false))?;
        let (page_models, cursor) = parse_openai_or_anthropic_models(&payload, CATALOG_MAX_MODELS)
            .map_err(map_parse_err)?;
        for m in page_models {
            if all.len() >= CATALOG_MAX_MODELS {
                break;
            }
            if !all.iter().any(|x: &CatalogModelEntry| x.id == m.id) {
                all.push(m);
            }
        }
        let Some(cur) =
            cursor.filter(|c| anth && !seen_cursors.contains(c) && all.len() < CATALOG_MAX_MODELS)
        else {
            break;
        };
        seen_cursors.push(cur.clone());
        next_url = append_query_param(&base_anth(), "after_id", &cur);
    }
    if all.is_empty() {
        return err("模型列表为空");
    }
    Ok(all)
}

/// Convenience wrapper using `Utc::now()` so `tpm-ffi` needs no `chrono` dependency.
#[inline(never)]
pub fn fetch_hookup_models_now(
    req: &CatalogFetchRequest,
    transport: &dyn HttpTransport,
    vault: &dyn SecretBackend,
    cached_ids: &[String],
) -> CatalogFetchOutcome {
    fetch_hookup_models(req, transport, vault, cached_ids, Utc::now())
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
    if transport.uses_system_dns() {
        let pinned = PinnedCatalogTransport::system();
        fetch_hookup_models_with_pinned(req, transport, &pinned, vault, cached_ids, now)
    } else {
        fetch_hookup_models_with_pinned(req, transport, transport, vault, cached_ids, now)
    }
}

/// Fetch live Plan models with an explicit SSRF-pinned transport for custom/unofficial hosts.
#[inline(never)]
pub fn fetch_hookup_models_with_pinned(
    req: &CatalogFetchRequest,
    transport: &dyn HttpTransport,
    custom_pinned: &dyn HttpTransport,
    vault: &dyn SecretBackend,
    cached_ids: &[String],
    now: DateTime<Utc>,
) -> CatalogFetchOutcome {
    let fb = |url, msg: &str, err| {
        outcome_from_fallback(&req.provider, cached_ids, url, msg.into(), err, false)
    };
    if matches!(req.provider.as_str(), PROVIDER_CODEX | PROVIDER_ANTIGRAVITY) {
        return fb(
            String::new(),
            "该本地账号不支持对外查询模型目录，请直接使用原生客户端或恢复默认。",
            false,
        );
    }
    let ep = match resolve_catalog_endpoint_for_source(
        &req.base_url,
        &req.provider,
        &req.plan_scope,
        &req.source_kind,
        req.running_proxy_port,
    ) {
        Ok(ep) => ep,
        Err(e) => return fb(String::new(), &e.to_user_zh(), true),
    };
    let (manual_key, cv) = (req.manual_api_key.as_str(), CredentialVault::new(vault));
    let mut secrets: Vec<String> = (!manual_key.is_empty())
        .then(|| manual_key.to_string())
        .into_iter()
        .collect();
    if ep.is_own_local_proxy {
        if req.source_kind != "proxy" {
            return fb(
                ep.models_url,
                "已拦截：套餐模式禁止向本地代理查询模型目录",
                true,
            );
        }
        let tok = match cv.load_metered_proxy_token() {
            Ok(Some(t)) => t,
            Ok(None) => String::new(),
            Err(e) => {
                return fb(
                    ep.models_url,
                    &format!("读取本地密钥库失败：{}", e.to_user_zh()),
                    true,
                );
            }
        };
        if !tok.is_empty() {
            secrets.push(tok.clone());
        }
        let res = fetch_rest_models(
            &ep,
            manual_key,
            &tok,
            transport,
            CATALOG_MAX_BODY_BYTES,
            CATALOG_READ_TIMEOUT_MS,
            CATALOG_MAX_PAGES,
        );
        return finalize_fetch(&req.provider, cached_ids, ep.models_url, res, &secrets);
    }
    let (acct, is_plan) = (req.plan_account_id.as_deref(), req.source_kind == "plan");
    let manual_opt = (!manual_key.is_empty()).then(|| manual_key.to_string());
    let is_volc_api =
        is_plan && ep.protocol == CatalogProtocol::VolcengineOpenApi && ep.is_official_for_provider;
    let mut vault_err: Option<String> = None;
    let load_scoped = |prov, slug, err_slot: &mut Option<String>| -> Option<String> {
        match cv.load_inference_key_scoped(prov, acct, slug, &req.plan_scope) {
            Ok(v) => v,
            Err(e) => {
                *err_slot = Some(format!("读取本地密钥库失败：{}", e.to_user_zh()));
                None
            }
        }
    };
    if is_volc_api {
        match cv.load_plan_credentials(PROVIDER_VOLCENGINE, acct) {
            Ok(Some(c)) => {
                secrets.extend([c.access_key_id.clone(), c.secret_access_key.clone()]);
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
            Ok(None) => {}
            Err(e) => {
                if manual_opt.is_none() {
                    return fb(
                        ep.models_url,
                        &format!("读取本地密钥库失败：{}", e.to_user_zh()),
                        true,
                    );
                }
            }
        }
    }
    let resolved: Result<String, (String, bool)> = (|| {
        if is_volc_api {
            let slug = if crate::vault::slots::is_valid_scope_slug(&req.plan_scope) {
                Some(req.plan_scope.trim())
            } else {
                match ep.volc_action {
                    Some("ListArkAgentPlanModel") => Some("agent_plan"),
                    Some("ListArkCodingPlanModel") => Some("coding_plan"),
                    _ => None,
                }
            };
            if let Some(k) = manual_opt
                .or_else(|| slug.and_then(|s| load_scoped(PROVIDER_VOLCENGINE, s, &mut vault_err)))
            {
                return Ok(k);
            }
            if let Some(msg) = vault_err {
                return Err((msg, true));
            }
            return Err((
                "需先在账号页配置火山方舟凭据或填入推理密钥后再刷新模型列表。".to_string(),
                true,
            ));
        }
        if is_plan && req.provider == PROVIDER_XIAOMI_MIMO {
            if !ep.is_official_for_provider {
                return Err((
                    "已拦截：小米 MiMo 套餐凭据仅允许发往官方三个区域域名".to_string(),
                    true,
                ));
            }
            let k = manual_opt
                .or_else(|| load_scoped(PROVIDER_XIAOMI_MIMO, "token_plan", &mut vault_err))
                .or_else(|| {
                    if vault_err.is_some() {
                        return None;
                    }
                    match cv.load_plan_credentials(PROVIDER_XIAOMI_MIMO, acct) {
                        Ok(opt) => opt.map(|c| c.secret_access_key),
                        Err(e) => {
                            vault_err = Some(format!("读取本地密钥库失败：{}", e.to_user_zh()));
                            None
                        }
                    }
                });
            if let Some(k) = k {
                return Ok(k);
            }
            if let Some(msg) = vault_err {
                return Err((msg, true));
            }
            return Err((
                "未找到小米 MiMo 套餐密钥，当前显示缓存或内置目录。".to_string(),
                false,
            ));
        }
        if is_plan && req.provider == PROVIDER_BAILIAN {
            if !ep.is_official_for_provider {
                return Err((
                    "已拦截：阿里云百炼套餐仅允许查询官方专属域名".to_string(),
                    true,
                ));
            }
            let slug = match req.plan_scope.trim() {
                "coding_plan" => "coding_plan",
                "token_plan" => "token_plan",
                _ if ep.origin.contains("coding") => "coding_plan",
                _ => "token_plan",
            };
            if let Some(k) =
                manual_opt.or_else(|| load_scoped(PROVIDER_BAILIAN, slug, &mut vault_err))
            {
                return Ok(k);
            }
            if let Some(msg) = vault_err {
                return Err((msg, true));
            }
            return Err((
                "阿里云百炼监控密钥与推理密钥独立；填入推理密钥后可刷新最新模型，当前显示缓存或内置目录。"
                    .to_string(),
                false,
            ));
        }
        if !ep.is_official_for_provider
            && !ep.is_official_remote_host
            && !req.allow_unofficial_manual
        {
            return Err((
                "已拦截：非官方自定义地址需先确认后才能查询模型列表".to_string(),
                true,
            ));
        }
        let can_load = req.provider.trim().eq_ignore_ascii_case("custom")
            || ep.is_official_remote_host
            || ep.is_official_for_provider;
        let k = manual_opt.or_else(|| {
            if !can_load {
                return None;
            }
            match cv.load_manual_hookup_key(&req.provider, Some(&req.base_url)) {
                Ok(v) => v,
                Err(e) => {
                    vault_err = Some(format!("读取本地密钥库失败：{}", e.to_user_zh()));
                    None
                }
            }
        });
        if let Some(k) = k {
            return Ok(k);
        }
        if let Some(msg) = vault_err {
            return Err((msg, true));
        }
        Err(("请先填写推理密钥后再查询模型列表。".to_string(), true))
    })();
    let key = match resolved {
        Ok(k) => k,
        Err((msg, err)) => return fb(ep.models_url, &msg, err),
    };
    secrets.push(key.clone());
    if is_plan && req.provider == PROVIDER_XIAOMI_MIMO {
        if !validate_ascii_secret(&key) {
            return fb(
                ep.models_url,
                "推理密钥包含空白或非 ASCII 字符，请检查后重试",
                true,
            );
        }
        if guard_mimo_plan_key(&key).is_err() {
            return fb(
                ep.models_url,
                "已拦截：小米 MiMo 套餐须使用 tp-/ttp- 前缀密钥，不能混用按量 sk- 密钥",
                true,
            );
        }
    }
    let is_custom_unofficial =
        !ep.is_own_local_proxy && !ep.is_official_for_provider && !ep.is_official_remote_host;
    let res = if is_custom_unofficial {
        fetch_rest_models(
            &ep,
            &key,
            "",
            custom_pinned,
            CUSTOM_CATALOG_MAX_BODY_BYTES,
            CUSTOM_CATALOG_TIMEOUT_MS,
            1,
        )
    } else {
        fetch_rest_models(
            &ep,
            &key,
            "",
            transport,
            CATALOG_MAX_BODY_BYTES,
            CATALOG_READ_TIMEOUT_MS,
            CATALOG_MAX_PAGES,
        )
    };
    finalize_fetch(&req.provider, cached_ids, ep.models_url, res, &secrets)
}

fn finalize_fetch(
    provider: &str,
    cached_ids: &[String],
    resolved_url_key: String,
    result: Result<Vec<CatalogModelEntry>, (String, bool)>,
    secrets: &[String],
) -> CatalogFetchOutcome {
    match result {
        Ok(raw_models) => {
            let models = merge_with_static_catalog(provider, raw_models, true);
            let notice = format!("已获取 {} 个最新可用模型。", models.len());
            let source = ModelListSource::LiveOnline;
            CatalogFetchOutcome {
                models,
                source,
                source_badge: source.badge_label(),
                resolved_url_key,
                notice,
                is_error: false,
                plan_agreement_required: false,
            }
        }
        Err((msg, agree)) => {
            let refs: Vec<&str> = secrets.iter().map(String::as_str).collect();
            outcome_from_fallback(
                provider,
                cached_ids,
                resolved_url_key,
                redact_secret_in_text(&msg, &refs),
                true,
                agree,
            )
        }
    }
}
