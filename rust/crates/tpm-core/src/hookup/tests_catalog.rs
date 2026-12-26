#![forbid(unsafe_code)]

//! Offline unit tests for `catalog.rs`, `catalog_parse.rs`,
//! `catalog_endpoint.rs`, `catalog_cache.rs`, and sentinel redaction.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use chrono::{TimeZone, Utc};

use crate::error::{CoreError, CoreResult};
use crate::hookup::catalog::{
    fetch_hookup_models, load_models_cache, resolve_catalog_endpoint, save_models_cache,
    CatalogFetchRequest, CatalogProtocol, CATALOG_MAX_BODY_BYTES,
};
use crate::hookup::catalog_parse::{is_chat_model, is_valid_model_id, ModelListSource};
use crate::http::{HttpError, HttpResponse, MockTransport};
use crate::vault::{
    CredentialVault, Credentials, RawCredentialStore, SecretBackend, WinVaultKeyring,
};

const SENTINEL_SECRET: &str = "ark-SENTINEL-SECRET-9999";

struct TempDirGuard(PathBuf);

impl TempDirGuard {
    fn new(tag: &str) -> CoreResult<Self> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-r80-cat-{tag}-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&dir)?;
        Ok(Self(dir))
    }

    fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for TempDirGuard {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[derive(Default)]
struct MemRawStore(Mutex<BTreeMap<String, (String, Vec<u8>)>>);

impl RawCredentialStore for MemRawStore {
    fn read_raw(&self, target: &str) -> CoreResult<Option<(String, Vec<u8>)>> {
        let guard = self.0.lock().map_err(|_| CoreError::Vault("lock".into()))?;
        Ok(guard.get(target).cloned())
    }

    fn write_raw(&self, target: &str, username: &str, blob: &[u8]) -> CoreResult<()> {
        let mut guard = self.0.lock().map_err(|_| CoreError::Vault("lock".into()))?;
        guard.insert(target.to_string(), (username.to_string(), blob.to_vec()));
        Ok(())
    }

    fn delete_raw(&self, target: &str) -> CoreResult<bool> {
        let mut guard = self.0.lock().map_err(|_| CoreError::Vault("lock".into()))?;
        Ok(guard.remove(target).is_some())
    }
}

fn new_ring() -> WinVaultKeyring<MemRawStore> {
    WinVaultKeyring::with_service("TpmR8Test", MemRawStore::default())
}

fn sample_time() -> chrono::DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 12, 26, 0, 0, 0)
        .single()
        .unwrap_or_else(Utc::now)
}

#[test]
fn catalog_volc_sigv4_multiplier_agreement_and_filtering() -> CoreResult<()> {
    let ep = resolve_catalog_endpoint(
        "https://ark.cn-beijing.volces.com/api/coding",
        "volcengine",
        "coding_plan",
        None,
    )?;
    assert_eq!(ep.protocol, CatalogProtocol::VolcengineOpenApi);
    assert_eq!(ep.volc_action, Some("ListArkCodingPlanModel"));
    let ep_agent = resolve_catalog_endpoint(
        "https://ark.cn-beijing.volces.com/api/plan/v3",
        "volcengine",
        "agent_plan",
        None,
    )?;
    assert_eq!(ep_agent.volc_action, Some("ListArkAgentPlanModel"));

    let ring = new_ring();
    let cv = CredentialVault::new(&ring);
    cv.save_plan_credentials(
        "volcengine",
        &Credentials::new("AKTEST", "SKTEST")?,
        Some("acct1"),
    )?;

    let body = serde_json::json!({
        "Result": {
            "Datas": [
                { "ModelID": "kimi-k2.5", "Multiplier": 1.5 },
                { "ModelID": "glm-5.3", "domain": "Text" },
                { "ModelID": "seedream-4.0" },
                { "ModelID": "seedance-1.0" },
                { "ModelID": "custom-audio", "modalities": { "output_modalities": ["audio"] } }
            ]
        }
    })
    .to_string();
    let mock = MockTransport::from_responses(vec![Ok(HttpResponse::json(200, &body))]);
    let req = CatalogFetchRequest {
        provider: "volcengine".into(),
        cli_id: "claude".into(),
        api_mode: "".into(),
        source_kind: "plan".into(),
        base_url: "https://ark.cn-beijing.volces.com/api/coding".into(),
        region: "cn-beijing".into(),
        plan_scope: "coding_plan".into(),
        plan_account_id: Some("acct1".into()),
        manual_api_key: SENTINEL_SECRET.to_string(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    assert!(!format!("{req:?}").contains(SENTINEL_SECRET));
    let secret_backend: &dyn SecretBackend = &ring;
    let out = fetch_hookup_models(&req, &mock, secret_backend, &[], sample_time());
    assert!(!out.is_error);
    assert_eq!(out.source, ModelListSource::LiveOnline);
    assert_eq!(out.source_badge, "实时查询");
    assert_eq!(out.models[0].id, "ark-code-latest");
    assert_eq!(out.models[0].multiplier, None);
    let kimi = out
        .models
        .iter()
        .find(|m| m.id == "kimi-k2.5")
        .ok_or_else(|| CoreError::Validation("missing kimi".into()))?;
    assert_eq!(kimi.multiplier, Some(1.5));
    assert!(!out
        .models
        .iter()
        .any(|m| m.id.contains("seedream") || m.id.contains("seedance") || m.id == "custom-audio"));
    let sent = mock.recorded_requests();
    assert_eq!(sent.len(), 1);
    assert!(sent[0].url.starts_with("https://open.volcengineapi.com/"));
    assert!(sent[0].url.contains("Action=ListArkCodingPlanModel"));
    assert!(!sent[0]
        .headers
        .iter()
        .any(|(k, _)| k.eq_ignore_ascii_case("user-agent")
            || k.to_ascii_lowercase().starts_with("x-client-")));

    // plan_agreement_required surfaced cleanly & sentinel key redacted from error notice.
    let agree_err = r#"{"ResponseMetadata":{"Error":{"Code":"PlanAgreementRequired","Message":"plan_agreement_required"}}}"#;
    let mock2 = MockTransport::from_responses(vec![Ok(HttpResponse::json(200, agree_err))]);
    let out2 = fetch_hookup_models(&req, &mock2, secret_backend, &[], sample_time());
    assert!(out2.is_error && out2.plan_agreement_required);
    assert!(!out2.notice.contains("ARKCLI_ALLOW_HEADLESS_PLAN_AGREEMENT"));
    let leak_err = format!(
        r#"{{"ResponseMetadata":{{"Error":{{"Code":"BadKey","Message":"bad {SENTINEL_SECRET}"}}}}}}"#
    );
    let mock3 = MockTransport::from_responses(vec![Ok(HttpResponse::json(401, &leak_err))]);
    let out3 = fetch_hookup_models(&req, &mock3, secret_backend, &[], sample_time());
    assert!(out3.is_error && !out3.notice.contains(SENTINEL_SECRET));
    assert_eq!(ModelListSource::Empty.badge_label(), "内置目录回退");
    Ok(())
}

#[test]
fn catalog_mimo_bailian_tier3_anthropic_errors_and_cache() -> CoreResult<()> {
    let ring = new_ring();
    let cv = CredentialVault::new(&ring);
    cv.save_plan_credentials(
        "xiaomi_mimo",
        &Credentials::new("k", "tp-mimo-ok")?,
        Some("m1"),
    )?;
    let secret_backend: &dyn SecretBackend = &ring;

    // MiMo: Bearer only, filters asr/tts, does not fabricate unreturned supplemental IDs in LiveOnline.
    let mimo_body = r#"{"data":[{"id":"mimo-v2.6-pro"},{"id":"mimo-v2.5-asr"},{"id":"mimo-v2.5-tts-voiceclone"}]}"#;
    let mimo_mock = MockTransport::from_responses(vec![Ok(HttpResponse::json(200, mimo_body))]);
    let mimo_req = CatalogFetchRequest {
        provider: "xiaomi_mimo".into(),
        cli_id: "claude".into(),
        api_mode: "".into(),
        source_kind: "plan".into(),
        base_url: "https://token-plan-cn.xiaomimimo.com/anthropic".into(),
        region: "cn".into(),
        plan_scope: "token_plan".into(),
        plan_account_id: Some("m1".into()),
        manual_api_key: String::new(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    let mimo_out = fetch_hookup_models(&mimo_req, &mimo_mock, secret_backend, &[], sample_time());
    assert!(!mimo_out.is_error);
    assert_eq!(mimo_out.source, ModelListSource::LiveOnline);
    assert!(mimo_out.models.iter().any(|m| m.id == "mimo-v2.6-pro"));
    assert!(!mimo_out.models.iter().any(|m| m.id == "mimo-v2.6-flash"));
    assert!(!mimo_out
        .models
        .iter()
        .any(|m| m.id == "mimo-v2.6-pro-ultraspeed"));
    assert!(!mimo_out
        .models
        .iter()
        .any(|m| m.id.contains("asr") || m.id.contains("tts")));
    let req0 = &mimo_mock.recorded_requests()[0];
    assert_eq!(req0.url, "https://token-plan-cn.xiaomimimo.com/v1/models");
    assert!(req0
        .headers
        .iter()
        .any(|(k, _)| k.eq_ignore_ascii_case("authorization")));
    assert!(!req0
        .headers
        .iter()
        .any(|(k, _)| k.eq_ignore_ascii_case("x-api-key")));

    // Bailian: zero-network when empty key -> static fallback; uses inference key when present.
    let bl_empty_mock = MockTransport::from_responses(vec![]);
    let bl_req = CatalogFetchRequest {
        provider: "bailian".into(),
        cli_id: "claude".into(),
        api_mode: "".into(),
        source_kind: "plan".into(),
        base_url: "https://coding.dashscope.aliyuncs.com/apps/anthropic".into(),
        region: "cn-beijing".into(),
        plan_scope: "coding_plan".into(),
        plan_account_id: Some("b1".into()),
        manual_api_key: String::new(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    let bl_empty = fetch_hookup_models(&bl_req, &bl_empty_mock, secret_backend, &[], sample_time());
    assert!(bl_empty_mock.recorded_requests().is_empty());
    assert_eq!(bl_empty.source, ModelListSource::StaticFallback);
    assert_eq!(bl_empty.source_badge, "内置目录回退");

    cv.save_inference_key("bailian", "sk-sp-bailian-inf", Some("b1"))?;
    let bl_mock = MockTransport::from_responses(vec![Ok(HttpResponse::json(
        200,
        r#"{"data":[{"id":"qwen3.7-plus"}]}"#,
    ))]);
    let bl_live = fetch_hookup_models(&bl_req, &bl_mock, secret_backend, &[], sample_time());
    assert_eq!(bl_live.source, ModelListSource::LiveOnline);
    assert_eq!(
        bl_mock.recorded_requests()[0].url,
        "https://coding.dashscope.aliyuncs.com/v1/models"
    );

    // Tier 3 codex/antigravity -> zero network.
    let t3_mock = MockTransport::from_responses(vec![]);
    let t3_req = CatalogFetchRequest {
        provider: "codex".into(),
        ..bl_req.clone()
    };
    let t3_out = fetch_hookup_models(&t3_req, &t3_mock, secret_backend, &[], sample_time());
    assert!(!t3_out.is_error && t3_mock.recorded_requests().is_empty());

    // Anthropic pagination (<= 5 pages) & headers.
    let anth_mock = MockTransport::from_responses(vec![
        Ok(HttpResponse::json(
            200,
            r#"{"data":[{"id":"claude-a"}],"has_more":true,"last_id":"c1"}"#,
        )),
        Ok(HttpResponse::json(
            200,
            r#"{"data":[{"id":"claude-b"}],"has_more":true,"last_id":"c2"}"#,
        )),
        Ok(HttpResponse::json(
            200,
            r#"{"data":[{"id":"claude-c"}],"has_more":true,"last_id":"c3"}"#,
        )),
        Ok(HttpResponse::json(
            200,
            r#"{"data":[{"id":"claude-d"}],"has_more":true,"last_id":"c4"}"#,
        )),
        Ok(HttpResponse::json(
            200,
            r#"{"data":[{"id":"claude-e"}],"has_more":true,"last_id":"c5"}"#,
        )),
        Ok(HttpResponse::json(
            200,
            r#"{"data":[{"id":"claude-f"}],"has_more":false}"#,
        )),
    ]);
    let anth_req = CatalogFetchRequest {
        provider: "anthropic".into(),
        cli_id: "claude".into(),
        api_mode: "".into(),
        source_kind: "manual".into(),
        base_url: "https://api.anthropic.com".into(),
        region: "".into(),
        plan_scope: "".into(),
        plan_account_id: None,
        manual_api_key: "sk-ant-test".into(),
        running_proxy_port: None,
        allow_unofficial_manual: true,
    };
    let anth_out = fetch_hookup_models(&anth_req, &anth_mock, secret_backend, &[], sample_time());
    assert_eq!(anth_mock.recorded_requests().len(), 5);
    assert_eq!(anth_out.models.len(), 5);
    let first_anth = &anth_mock.recorded_requests()[0];
    assert!(first_anth
        .headers
        .iter()
        .any(|(k, v)| k == "x-api-key" && v == "sk-ant-test"));
    assert!(first_anth
        .headers
        .iter()
        .any(|(k, v)| k == "anthropic-version" && v == "2023-06-01"));
    assert!(!first_anth
        .headers
        .iter()
        .any(|(k, _)| k.eq_ignore_ascii_case("authorization")));

    // 3xx redirect, text/html, and > 2 MiB rejection.
    let redir_mock = MockTransport::from_responses(vec![Ok(HttpResponse {
        status: 302,
        headers: vec![],
        body: vec![],
    })]);
    let redir_out = fetch_hookup_models(
        &anth_req,
        &redir_mock,
        secret_backend,
        &["cached-1".into()],
        sample_time(),
    );
    assert!(
        redir_out.is_error
            && redir_out.source == ModelListSource::LocalCache
            && redir_out.source_badge == "已缓存"
    );

    let html_mock = MockTransport::from_responses(vec![Ok(HttpResponse {
        status: 200,
        headers: vec![("content-type".into(), "text/html".into())],
        body: b"<html>login</html>".to_vec(),
    })]);
    assert!(
        fetch_hookup_models(&anth_req, &html_mock, secret_backend, &[], sample_time()).is_error
    );

    let big_mock = MockTransport::from_responses(vec![Err(HttpError::ResponseTooLarge {
        limit: CATALOG_MAX_BODY_BYTES,
    })]);
    assert!(fetch_hookup_models(&anth_req, &big_mock, secret_backend, &[], sample_time()).is_error);

    assert!(is_valid_model_id("ark-code-latest"));
    assert!(!is_valid_model_id("bad model"));
    assert!(!is_chat_model("qwen-embedding-v1", None));

    // Cache roundtrip + 24h soft stale flag + zero sentinel secret in cache file.
    let tmp = TempDirGuard::new("cache")?;
    let url_key = "https://ark.cn-beijing.volces.com/api/coding/v3/models";
    save_models_cache(
        tmp.path(),
        "volcengine",
        "claude",
        url_key,
        &["kimi-k2.5".into()],
        1_000.0,
    )?;
    let fresh = load_models_cache(tmp.path(), "volcengine", "claude", url_key, 2_000.0)?;
    assert_eq!(fresh.ids, vec!["kimi-k2.5"]);
    assert!(!fresh.is_stale);
    assert_eq!(fresh.source_badge, "已缓存");
    let stale = load_models_cache(tmp.path(), "volcengine", "claude", url_key, 90_000.0)?;
    assert!(stale.is_stale);
    let cache_raw = fs::read_to_string(tmp.path().join("models.json"))?;
    assert!(!cache_raw.contains(SENTINEL_SECRET));
    Ok(())
}

#[test]
fn f2_http_and_parse_errors_are_pure_chinese_without_snake_case_leaks() -> CoreResult<()> {
    let ring = new_ring();
    let cv = CredentialVault::new(&ring);
    cv.save_plan_credentials("volcengine", &Credentials::new("ak", "sk")?, Some("v1"))?;
    let sb: &dyn SecretBackend = &ring;
    let ds_req = CatalogFetchRequest {
        provider: "deepseek".into(),
        cli_id: "codex".into(),
        api_mode: "".into(),
        source_kind: "manual".into(),
        base_url: "https://api.deepseek.com".into(),
        region: "".into(),
        plan_scope: "".into(),
        plan_account_id: None,
        manual_api_key: "sk-secret-123".into(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    let rest_cases = [
        (
            401u16,
            r#"{"error":{"code":"invalid_api_key","message":"Incorrect API key provided: sk-secret-123"}}"#,
            "密钥无效或已过期",
        ),
        (
            403,
            r#"{"error":{"code":"permission_denied","message":"Forbidden access_denied"}}"#,
            "当前凭据无权访问该接口",
        ),
        (
            429,
            r#"{"error":{"code":"rate_limit_exceeded","message":"Rate limit reached"}}"#,
            "请求过于频繁",
        ),
        (
            500,
            r#"{"error":{"code":"internal_server_error","message":"upstream_crash"}}"#,
            "服务端异常",
        ),
        (
            200,
            r#"{"error":{"code":"invalid_api_key","message":"bad key"}}"#,
            "密钥无效或已过期",
        ),
        (
            200,
            r#"{"error":{"code":"rate_limit_exceeded","message":"slow down"}}"#,
            "触发服务端频率限制",
        ),
    ];
    let forbidden = [
        "_",
        "invalid_api_key",
        "rate_limit_exceeded",
        "Incorrect",
        "Forbidden",
        "upstream",
        "signature",
        "sk-secret-123",
    ];
    for (status, body, expected_zh) in rest_cases {
        let mock = MockTransport::from_responses(vec![Ok(HttpResponse::json(status, body))]);
        let out = fetch_hookup_models(&ds_req, &mock, sb, &[], sample_time());
        assert!(out.is_error, "status={status} body={body}");
        assert!(
            out.notice.contains(expected_zh),
            "expected `{expected_zh}` in `{}`",
            out.notice
        );
        for tok in forbidden {
            assert!(
                !out.notice.contains(tok),
                "leaked `{tok}` in `{}`",
                out.notice
            );
        }
    }
    let volc_req = CatalogFetchRequest {
        provider: "volcengine".into(),
        cli_id: "claude".into(),
        api_mode: "".into(),
        source_kind: "plan".into(),
        base_url: "https://ark.cn-beijing.volces.com/api/coding".into(),
        region: "cn-beijing".into(),
        plan_scope: "coding_plan".into(),
        plan_account_id: Some("v1".into()),
        manual_api_key: String::new(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    let volc_cases = [
        r#"{"ResponseMetadata":{"Error":{"Code":"InvalidAccessKeyId","Message":"signature_mismatch"}}}"#,
        r#"{"ResponseMetadata":{"Error":{"Code":"Throttling","Message":"rate_limit_exceeded"}}}"#,
    ];
    for body in volc_cases {
        let mock = MockTransport::from_responses(vec![Ok(HttpResponse::json(200, body))]);
        let out = fetch_hookup_models(&volc_req, &mock, sb, &[], sample_time());
        assert!(out.is_error);
        for tok in forbidden {
            assert!(
                !out.notice.contains(tok),
                "leaked `{tok}` in `{}`",
                out.notice
            );
        }
    }
    let ssrf_req = CatalogFetchRequest {
        base_url: "http://127.0.0.1:9999/v1".into(),
        ..ds_req
    };
    let ssrf_mock = MockTransport::from_responses(vec![]);
    let ssrf_out = fetch_hookup_models(&ssrf_req, &ssrf_mock, sb, &[], sample_time());
    assert!(ssrf_out.is_error && ssrf_mock.recorded_requests().is_empty());
    for tok in [
        "validation error",
        "unsafe path",
        "lock timeout",
        "I/O error",
        "JSON error",
        "refusing symlink",
        "_",
    ] {
        assert!(
            !ssrf_out.notice.contains(tok),
            "leaked `{tok}` in `{}`",
            ssrf_out.notice
        );
    }
    Ok(())
}

#[test]
fn f3_rest_validate_ascii_secret_preflight_blocks_before_http() -> CoreResult<()> {
    let ring = new_ring();
    let sb: &dyn SecretBackend = &ring;
    for bad_key in ["密钥-123", "sk-bad key", " sk-leading", "sk-crlf\r\n"] {
        let req = CatalogFetchRequest {
            provider: "deepseek".into(),
            cli_id: "codex".into(),
            api_mode: "".into(),
            source_kind: "manual".into(),
            base_url: "https://api.deepseek.com".into(),
            region: "".into(),
            plan_scope: "".into(),
            plan_account_id: None,
            manual_api_key: bad_key.into(),
            running_proxy_port: None,
            allow_unofficial_manual: false,
        };
        let mock = MockTransport::from_responses(vec![]);
        let out = fetch_hookup_models(&req, &mock, sb, &[], sample_time());
        assert!(out.is_error);
        assert!(
            mock.recorded_requests().is_empty(),
            "sent HTTP for {bad_key:?}"
        );
        assert!(!out.notice.contains(bad_key) && !out.notice.contains('_'));
        assert!(out.notice.contains("推理密钥包含空白或非 ASCII 字符"));
    }
    // Proxy token pre-flight validation.
    let cv = CredentialVault::new(&ring);
    for bad_tok in ["令牌-123", "tok with space"] {
        cv.save_metered_proxy_token(bad_tok)?;
        let req = CatalogFetchRequest {
            provider: "deepseek".into(),
            cli_id: "codex".into(),
            api_mode: "".into(),
            source_kind: "proxy".into(),
            base_url: "http://127.0.0.1:4190/p/acct1".into(),
            region: "".into(),
            plan_scope: "".into(),
            plan_account_id: None,
            manual_api_key: String::new(),
            running_proxy_port: Some(4190),
            allow_unofficial_manual: false,
        };
        let mock = MockTransport::from_responses(vec![]);
        let out = fetch_hookup_models(&req, &mock, sb, &[], sample_time());
        assert!(out.is_error);
        assert!(mock.recorded_requests().is_empty());
        assert!(!out.notice.contains(bad_tok) && !out.notice.contains('_'));
        assert!(out.notice.contains("本地代理令牌包含空白或非 ASCII 字符"));
    }
    Ok(())
}
