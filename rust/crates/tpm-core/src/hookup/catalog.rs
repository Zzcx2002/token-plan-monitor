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
    resolved_url_key: String,
    notice: String,
    is_error: bool,
    plan_agreement_required: bool,
) -> CatalogFetchOutcome {
    let (models, source) = if !cached_ids.is_empty() {
        let m = cached_ids
            .iter()
            .filter(|id| is_valid_model_id(id))
            .map(|id| CatalogModelEntry {
                id: id.clone(),
                label: id.clone(),
                lightweight: false,
                multiplier: None,
            })
            .collect();
        (m, ModelListSource::LocalCache)
    } else {
        let fb = static_fallback_models(provider);
        let s = if fb.is_empty() {
            ModelListSource::Empty
        } else {
            ModelListSource::StaticFallback
        };
        (fb, s)
    };
    let source_badge = source.badge_label();
    CatalogFetchOutcome {
        models,
        source,
        source_badge,
        resolved_url_key,
        notice,
        is_error,
        plan_agreement_required,
    }
}

fn map_non_200(resp: &crate::http::HttpResponse, is_volc: bool) -> (String, bool) {
    let (reason, agree) = extract_http_error_snippet(resp, is_volc);
    if agree {
        (PLAN_AGREEMENT_REQUIRED_NOTICE.to_string(), true)
    } else {
        (classify_http_status(resp.status, reason), false)
    }
}

fn map_parse_err(err: CatalogParseError) -> (String, bool) {
    match err {
        CatalogParseError::PlanAgreementRequired => {
            (PLAN_AGREEMENT_REQUIRED_NOTICE.to_string(), true)
        }
        CatalogParseError::Auth(m) | CatalogParseError::Invalid(m) => (m, false),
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
        .map_err(|e| (map_transport_err(&e), false))?;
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
) -> Result<Vec<CatalogModelEntry>, (String, bool)> {
    let err = |m: &str| Err((m.to_string(), false));
    if !api_key.is_empty() && !validate_ascii_secret(api_key) {
        return err("推理密钥包含空白或非 ASCII 字符，请检查后重试");
    }
    if !proxy_token.is_empty() && ep.is_own_local_proxy && !validate_ascii_secret(proxy_token) {
        return err("本地代理令牌包含空白或非 ASCII 字符，请检查后重试");
    }
    let deadline = Instant::now() + Duration::from_secs(CATALOG_TOTAL_DEADLINE_SECS);
    let mut remaining = CATALOG_MAX_BODY_BYTES;
    let anth = ep.protocol == CatalogProtocol::Anthropic;
    let base_anth = || append_query_param(&ep.models_url, "limit", "100");
    let mut next_url = if anth {
        base_anth()
    } else {
        ep.models_url.clone()
    };
    let (mut all, mut seen_cursors) = (Vec::new(), Vec::new());

    for _ in 0..CATALOG_MAX_PAGES {
        let left_ms = deadline
            .saturating_duration_since(Instant::now())
            .as_millis();
        if left_ms == 0 || remaining == 0 {
            break;
        }
        let clamped_ms = left_ms.min(u32::MAX as u128) as u32;
        let mut req = HttpRequest::get(next_url.clone())
            .with_header("Accept", "application/json")
            .with_timeouts(
                CATALOG_CONNECT_TIMEOUT_MS.min(clamped_ms).max(1),
                CATALOG_READ_TIMEOUT_MS.min(clamped_ms).max(1),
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
            .map_err(|e| (map_transport_err(&e), false))?;
        if resp.body.len() > remaining {
            return err("模型列表响应体超过 2 MiB 上限");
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

/// Fetch live Plan models using `&dyn` dispatch to prevent LLVM monomorphization bloat.
#[inline(never)]
pub fn fetch_hookup_models(
    req: &CatalogFetchRequest,
    transport: &dyn HttpTransport,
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
    let ep = match resolve_catalog_endpoint(
        &req.base_url,
        &req.provider,
        &req.plan_scope,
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
        let tok = cv
            .load_metered_proxy_token()
            .ok()
            .flatten()
            .unwrap_or_default();
        if !tok.is_empty() {
            secrets.push(tok.clone());
        }
        let res = fetch_rest_models(&ep, manual_key, &tok, transport);
        return finalize_fetch(&req.provider, cached_ids, ep.models_url, res, &secrets);
    }
    let (acct, is_plan) = (req.plan_account_id.as_deref(), req.source_kind == "plan");
    let load_scoped = |prov, slug| {
        cv.load_inference_key_scoped(prov, acct, slug, &req.plan_scope)
            .ok()
            .flatten()
    };
    let manual_opt = (!manual_key.is_empty()).then(|| manual_key.to_string());
    let is_volc_api =
        is_plan && ep.protocol == CatalogProtocol::VolcengineOpenApi && ep.is_official_for_provider;
    if is_volc_api {
        if let Some(c) = cv
            .load_plan_credentials(PROVIDER_VOLCENGINE, acct)
            .ok()
            .flatten()
        {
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
    }
    let resolved: Result<String, (&'static str, bool)> = (|| {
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
            return manual_opt
                .or_else(|| slug.and_then(|s| load_scoped(PROVIDER_VOLCENGINE, s)))
                .ok_or((
                    "需先在账号页配置火山方舟凭据或填入推理密钥后再刷新模型列表。",
                    true,
                ));
        }
        if is_plan && req.provider == PROVIDER_XIAOMI_MIMO {
            if !ep.is_official_for_provider {
                return Err(("已拦截：小米 MiMo 套餐凭据仅允许发往官方三个区域域名", true));
            }
            let k = manual_opt
                .or_else(|| load_scoped(PROVIDER_XIAOMI_MIMO, "token_plan"))
                .or_else(|| {
                    cv.load_plan_credentials(PROVIDER_XIAOMI_MIMO, acct)
                        .ok()
                        .flatten()
                        .map(|c| c.secret_access_key)
                });
            return k.ok_or(("未找到小米 MiMo 套餐密钥，当前显示缓存或内置目录。", false));
        }
        if is_plan && req.provider == PROVIDER_BAILIAN {
            if !ep.is_official_for_provider {
                return Err(("已拦截：阿里云百炼套餐仅允许查询官方专属域名", true));
            }
            let slug = match req.plan_scope.trim() {
                "coding_plan" => "coding_plan",
                "token_plan" => "token_plan",
                _ if ep.origin.contains("coding") => "coding_plan",
                _ => "token_plan",
            };
            return manual_opt.or_else(|| load_scoped(PROVIDER_BAILIAN, slug))
                .ok_or(("阿里云百炼监控密钥与推理密钥独立；填入推理密钥后可刷新最新模型，当前显示缓存或内置目录。", false));
        }
        if !ep.is_official_for_provider
            && !ep.is_official_remote_host
            && !req.allow_unofficial_manual
        {
            return Err(("已拦截：非官方自定义地址需先确认后才能查询模型列表", true));
        }
        let can_load = req.provider.trim().eq_ignore_ascii_case("custom")
            || ep.is_official_remote_host
            || ep.is_official_for_provider;
        manual_opt
            .or_else(|| {
                can_load
                    .then(|| {
                        cv.load_manual_hookup_key(&req.provider, Some(&req.base_url))
                            .ok()
                            .flatten()
                    })
                    .flatten()
            })
            .ok_or(("请先填写推理密钥后再查询模型列表。", true))
    })();
    let key = match resolved {
        Ok(k) => k,
        Err((msg, err)) => return fb(ep.models_url, msg, err),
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
    let res = fetch_rest_models(&ep, &key, "", transport);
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        error::CoreResult,
        http::{HttpResponse, MockTransport},
        vault::Credentials,
    };
    use std::{cell::RefCell, collections::BTreeMap};

    #[derive(Default)]
    struct MemVault(RefCell<BTreeMap<String, String>>);
    impl SecretBackend for MemVault {
        fn get_password(&self, u: &str) -> CoreResult<Option<String>> {
            Ok(self.0.borrow().get(u).cloned())
        }
        fn set_password(&self, u: &str, s: &str) -> CoreResult<()> {
            self.0.borrow_mut().insert(u.into(), s.into());
            Ok(())
        }
        fn delete_password(&self, u: &str) -> CoreResult<bool> {
            Ok(self.0.borrow_mut().remove(u).is_some())
        }
    }

    #[test]
    fn volc_scoped_fallback_mimo_override_and_manual_isolation() -> CoreResult<()> {
        let mv = MemVault::default();
        let cv = CredentialVault::new(&mv);
        let run = |spec: &str, st: u16, body: &str| {
            let f: Vec<&str> = spec.split('|').collect();
            let req = CatalogFetchRequest {
                source_kind: f[0].into(),
                provider: f[1].into(),
                base_url: f[2].into(),
                plan_scope: f[3].into(),
                plan_account_id: (!f[4].is_empty()).then(|| f[4].into()),
                manual_api_key: f[5].into(),
                allow_unofficial_manual: f[6] == "1",
                cli_id: "claude".into(),
                api_mode: String::new(),
                region: "cn-beijing".into(),
                running_proxy_port: None,
            };
            let mock = MockTransport::from_responses(if st == 0 {
                vec![]
            } else {
                vec![Ok(HttpResponse::json(st, body))]
            });
            let out = fetch_hookup_models(&req, &mock, &mv, &[], Utc::now());
            let hdrs = mock.recorded_requests();
            let auth = hdrs.first().and_then(|r| {
                r.headers
                    .iter()
                    .find(|(k, _)| k.eq_ignore_ascii_case("authorization"))
                    .map(|(_, v)| v.clone())
            });
            (out, auth, hdrs.len())
        };
        let mb = r#"{"data":[{"id":"mimo-v2.6-pro"}]}"#;
        cv.save_plan_credentials("xiaomi_mimo", &Credentials::new("t", "tp-mon")?, Some("m1"))?;
        cv.save_plan_credentials(
            "volcengine",
            &Credentials::new("a", "s")?,
            Some("default_volcengine"),
        )?;
        for (p, k, a, s) in [
            ("volcengine", "vk-sc", "v1", "coding_plan"),
            ("bailian", "sk-sp-d", "default_bailian", "coding_plan"),
            ("xiaomi_mimo", "tp-d", "default_xiaomi_mimo", "token_plan"),
        ] {
            cv.save_inference_key_scoped(p, k, Some(a), s)?;
        }
        mv.set_password("plan_inference:v2", "vk-leg")?;
        cv.save_manual_hookup_key("deepseek", None, "sk-ds-s")?;
        cv.save_manual_hookup_key("custom", Some("https://a.example/v1"), "sk-ca-s")?;
        let vu_s = "plan|volcengine|https://ark.cn-beijing.volces.com/api/coding|coding_plan|v1||0";
        let mu_s =
            "plan|xiaomi_mimo|https://token-plan-cn.xiaomimimo.com/anthropic|token_plan|m1||0";
        let ca_s = "manual|custom|https://a.example/v1||||1";
        for (spec, want) in [
            (vu_s, "Bearer vk-sc"),
            ("plan|xiaomi_mimo|https://token-plan-cn.xiaomimimo.com/anthropic|token_plan|m1|tp-ovr|0", "Bearer tp-ovr"),
            (mu_s, "Bearer tp-mon"),
            ("manual|deepseek|https://api.deepseek.com||||0", "Bearer sk-ds-s"),
            (ca_s, "Bearer sk-ca-s"),
        ] {
            assert_eq!(run(spec, 200, mb).1.as_deref(), Some(want), "{spec}");
        }
        cv.save_inference_key_scoped("xiaomi_mimo", "tp-inf", Some("m1"), "token_plan")?;
        assert_eq!(run(mu_s, 200, mb).1.as_deref(), Some("Bearer tp-inf"));
        let e1 = run(vu_s, 401, r#"{"error":{"message":"vk-sc"}}"#).0.notice;
        let e2 = run(ca_s, 401, r#"{"error":{"message":"sk-ca-s"}}"#)
            .0
            .notice;
        assert!(!e1.contains("vk-sc") && !e2.contains("sk-ca-s"));
        for spec in [
            "plan|volcengine|https://ark.cn-beijing.volces.com/api/coding|all|v2||0",
            "manual|volcengine|https://ark.cn-beijing.volces.com/api/coding|coding_plan|||0",
            "manual|bailian|https://coding.dashscope.aliyuncs.com/apps/anthropic|coding_plan|||0",
            "manual|xiaomi_mimo|https://token-plan-cn.xiaomimimo.com/anthropic|token_plan|||0",
            "manual|custom|https://b.example/v1||||1",
            "manual|deepseek|https://evil.example/v1||||1",
        ] {
            let (out, _, n) = run(spec, 0, "");
            assert!(out.is_error && n == 0, "expected block for {spec}");
        }
        Ok(())
    }
}
