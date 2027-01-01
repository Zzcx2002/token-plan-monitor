#![forbid(unsafe_code)]

//! Wave H2 Core unit tests: SSRF DNS resolve-and-pin (`D4-P1-03`), D-39 Plan
//! `/api/v3` & `/api/compatible` catalog block (`D4-P1-04`), honest Vault errors (`D4-P1-13`),
//! Bailian Coding Plan `cn`/`intl` endpoint toggle (`M7`), and relocated catalog isolation test.

use std::cell::RefCell;
use std::collections::{BTreeMap, VecDeque};
use std::fs;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};
use std::sync::{Arc, Mutex};

use chrono::Utc;

use crate::error::{CoreError, CoreResult};
use crate::hookup::catalog::{
    fetch_hookup_models, fetch_hookup_models_with_pinned, CatalogFetchRequest,
    PinnedCatalogTransport, PinnedSocketSender, CUSTOM_CATALOG_MAX_BODY_BYTES,
    CUSTOM_CATALOG_TIMEOUT_MS,
};
use crate::hookup::catalog_parse::ModelListSource;
use crate::hookup::matrix::{
    lookup_plan_cli_route, resolve_route_base_url, resolve_route_base_url_for_mode, PlanScopeKind,
    BAILIAN_CODING_HOST_CN, BAILIAN_CODING_HOST_INTL,
};
use crate::hookup::prefs::{
    load_hookup_prefs_file, read_bailian_coding_endpoint_pref, save_hookup_prefs_file,
    validate_and_sanitize_pref, write_bailian_coding_endpoint_pref,
};
use crate::hookup::probe::HookupEnv;
use crate::hookup::resolve_context::{
    resolve_hookup_context_with_env, HookupResolveContextRequest,
};
use crate::http::{HttpError, HttpRequest, HttpResponse, MockTransport};
use crate::metered::proxy::ssrf::{DnsResolver, PinnedUpstreamTarget, ResolveFuture, SsrfError};
use crate::providers::models::validate_region;
use crate::schema::hookup::{GenericHookupPrefs, HookupPrefsFile};
use crate::vault::{CredentialVault, Credentials, SecretBackend};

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

struct FailingVault;

impl SecretBackend for FailingVault {
    fn get_password(&self, _u: &str) -> CoreResult<Option<String>> {
        Err(CoreError::Vault("credential store locked".into()))
    }
    fn set_password(&self, _u: &str, _s: &str) -> CoreResult<()> {
        Err(CoreError::Vault("credential store locked".into()))
    }
    fn delete_password(&self, _u: &str) -> CoreResult<bool> {
        Err(CoreError::Vault("credential store locked".into()))
    }
}

struct SeqResolver {
    answers: Mutex<VecDeque<Result<Vec<IpAddr>, SsrfError>>>,
}

impl SeqResolver {
    fn from(items: Vec<Result<Vec<IpAddr>, SsrfError>>) -> Arc<Self> {
        Arc::new(Self {
            answers: Mutex::new(items.into()),
        })
    }
}

impl DnsResolver for SeqResolver {
    fn resolve(&self, _host: &str, _port: u16) -> ResolveFuture {
        let next = self
            .answers
            .lock()
            .ok()
            .and_then(|mut q| q.pop_front())
            .unwrap_or_else(|| Err(SsrfError::new("resolver queue empty")));
        Box::pin(async move { next })
    }
}

struct RecordingPinnedSender {
    responses: Mutex<VecDeque<Result<HttpResponse, HttpError>>>,
    calls: Mutex<Vec<(PinnedUpstreamTarget, HttpRequest)>>,
}

impl RecordingPinnedSender {
    fn from(resps: Vec<Result<HttpResponse, HttpError>>) -> Arc<Self> {
        Arc::new(Self {
            responses: Mutex::new(resps.into()),
            calls: Mutex::new(Vec::new()),
        })
    }

    fn calls(&self) -> Vec<(PinnedUpstreamTarget, HttpRequest)> {
        self.calls.lock().map(|c| c.clone()).unwrap_or_default()
    }
}

impl PinnedSocketSender for RecordingPinnedSender {
    fn send_pinned(
        &self,
        target: &PinnedUpstreamTarget,
        req: &HttpRequest,
    ) -> Result<HttpResponse, HttpError> {
        if let Ok(mut calls) = self.calls.lock() {
            calls.push((target.clone(), req.clone()));
        }
        let next = self
            .responses
            .lock()
            .ok()
            .and_then(|mut q| q.pop_front())
            .unwrap_or_else(|| Err(HttpError::Transport("sender queue empty".into())));
        match next {
            Ok(r) if r.body.len() > req.max_response_bytes => Err(HttpError::ResponseTooLarge {
                limit: req.max_response_bytes,
            }),
            other => other,
        }
    }
}

fn custom_req(base_url: &str) -> CatalogFetchRequest {
    CatalogFetchRequest {
        provider: "custom".into(),
        cli_id: "claude".into(),
        api_mode: String::new(),
        source_kind: "manual".into(),
        base_url: base_url.into(),
        region: String::new(),
        plan_scope: String::new(),
        plan_account_id: None,
        manual_api_key: "sk-custom-canary".into(),
        running_proxy_port: None,
        allow_unofficial_manual: true,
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
    let mu_s = "plan|xiaomi_mimo|https://token-plan-cn.xiaomimimo.com/anthropic|token_plan|m1||0";
    let ca_s = "manual|custom|https://a.example/v1||||1";
    for (spec, want) in [
        (vu_s, "Bearer vk-sc"),
        (
            "plan|xiaomi_mimo|https://token-plan-cn.xiaomimimo.com/anthropic|token_plan|m1|tp-ovr|0",
            "Bearer tp-ovr",
        ),
        (mu_s, "Bearer tp-mon"),
        (
            "manual|deepseek|https://api.deepseek.com||||0",
            "Bearer sk-ds-s",
        ),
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

#[test]
fn custom_catalog_pins_dns_preserves_sni_and_blocks_ssrf_and_rebinding() -> CoreResult<()> {
    let mv = MemVault::default();
    let official_unused = MockTransport::from_responses(vec![]);
    let pub_ip = IpAddr::V4(Ipv4Addr::new(93, 184, 216, 34));

    let blocked_ips: Vec<Vec<IpAddr>> = vec![
        vec![IpAddr::V4(Ipv4Addr::new(10, 0, 0, 1))],
        vec![IpAddr::V4(Ipv4Addr::new(192, 168, 1, 5))],
        vec![IpAddr::V4(Ipv4Addr::new(172, 16, 0, 9))],
        vec![IpAddr::V4(Ipv4Addr::LOCALHOST)],
        vec![IpAddr::V6(Ipv6Addr::LOCALHOST)],
        vec![IpAddr::V4(Ipv4Addr::new(169, 254, 169, 254))],
        vec![IpAddr::V4(Ipv4Addr::new(100, 64, 0, 1))],
        vec![IpAddr::V6(Ipv6Addr::new(0, 0, 0, 0, 0, 0xffff, 0x7f00, 1))],
        vec![IpAddr::V6(Ipv6Addr::new(
            0, 0, 0, 0, 0, 0xffff, 0x0808, 0x0808,
        ))],
        vec![],
        vec![pub_ip, IpAddr::V4(Ipv4Addr::LOCALHOST)],
    ];
    for ips in blocked_ips {
        let resolver = SeqResolver::from(vec![Ok(ips.clone())]);
        let sender = RecordingPinnedSender::from(vec![]);
        let pinned = PinnedCatalogTransport::with_resolver_and_sender(resolver, sender.clone());
        let out = fetch_hookup_models_with_pinned(
            &custom_req("https://gw.example.com/v1"),
            &official_unused,
            &pinned,
            &mv,
            &[],
            Utc::now(),
        );
        assert!(out.is_error, "expected SSRF block for {ips:?}");
        assert!(sender.calls().is_empty(), "sender called for {ips:?}");
    }

    // Rebinding sequence: #1 resolves public IP (pinned + SNI preserved), #2 rebinds to 127.0.0.1.
    let rebind_resolver = SeqResolver::from(vec![
        Ok(vec![pub_ip]),
        Ok(vec![IpAddr::V4(Ipv4Addr::LOCALHOST)]),
    ]);
    let rebind_sender = RecordingPinnedSender::from(vec![Ok(HttpResponse::json(
        200,
        r#"{"data":[{"id":"gpt-test"}]}"#,
    ))]);
    let pinned =
        PinnedCatalogTransport::with_resolver_and_sender(rebind_resolver, rebind_sender.clone());
    let r1 = fetch_hookup_models_with_pinned(
        &custom_req("https://rebind.example.com/v1"),
        &official_unused,
        &pinned,
        &mv,
        &[],
        Utc::now(),
    );
    assert_eq!(r1.source, ModelListSource::LiveOnline);
    assert_eq!(rebind_sender.calls().len(), 1);
    let (target, sent_req) = &rebind_sender.calls()[0];
    assert_eq!(target.sni_hostname, "rebind.example.com");
    assert_eq!(target.addrs, vec![std::net::SocketAddr::new(pub_ip, 443)]);
    assert!(sent_req.disable_cookies);
    assert!(!sent_req.allow_localhost_insecure);
    assert!(sent_req.connect_timeout_ms <= CUSTOM_CATALOG_TIMEOUT_MS);
    assert!(sent_req.max_response_bytes <= CUSTOM_CATALOG_MAX_BODY_BYTES);
    assert!(official_unused.recorded_requests().is_empty());

    let r2 = fetch_hookup_models_with_pinned(
        &custom_req("https://rebind.example.com/v1"),
        &official_unused,
        &pinned,
        &mv,
        &[],
        Utc::now(),
    );
    assert!(r2.is_error);
    assert_eq!(rebind_sender.calls().len(), 1);

    // 302 redirect rejected; > 64 KiB rejected with 64 KiB message.
    let redir_sender = RecordingPinnedSender::from(vec![Ok(HttpResponse {
        status: 302,
        headers: vec![("location".into(), "https://evil.example/".into())],
        body: Vec::new(),
    })]);
    let redir_pinned = PinnedCatalogTransport::with_resolver_and_sender(
        SeqResolver::from(vec![Ok(vec![pub_ip])]),
        redir_sender.clone(),
    );
    let r302 = fetch_hookup_models_with_pinned(
        &custom_req("https://gw.example.com/v1"),
        &official_unused,
        &redir_pinned,
        &mv,
        &[],
        Utc::now(),
    );
    assert!(r302.is_error && r302.notice.contains("302"));
    assert_eq!(redir_sender.calls().len(), 1);

    let big_sender = RecordingPinnedSender::from(vec![Ok(HttpResponse {
        status: 200,
        headers: Vec::new(),
        body: vec![b'x'; CUSTOM_CATALOG_MAX_BODY_BYTES + 128],
    })]);
    let big_pinned = PinnedCatalogTransport::with_resolver_and_sender(
        SeqResolver::from(vec![Ok(vec![pub_ip])]),
        big_sender,
    );
    let r_big = fetch_hookup_models_with_pinned(
        &custom_req("https://gw.example.com/v1"),
        &official_unused,
        &big_pinned,
        &mv,
        &[],
        Utc::now(),
    );
    assert!(r_big.is_error && r_big.notice.contains("64 KiB"));

    // Official allowlisted host uses official transport path (not custom_pinned).
    let off_mock = MockTransport::from_responses(vec![Ok(HttpResponse::json(
        200,
        r#"{"data":[{"id":"deepseek-chat"}]}"#,
    ))]);
    let unused_sender = RecordingPinnedSender::from(vec![]);
    let unused_pinned = PinnedCatalogTransport::with_resolver_and_sender(
        SeqResolver::from(vec![]),
        unused_sender.clone(),
    );
    let ds_req = CatalogFetchRequest {
        provider: "deepseek".into(),
        base_url: "https://api.deepseek.com".into(),
        allow_unofficial_manual: false,
        ..custom_req("https://api.deepseek.com")
    };
    let ds_out =
        fetch_hookup_models_with_pinned(&ds_req, &off_mock, &unused_pinned, &mv, &[], Utc::now());
    assert_eq!(ds_out.source, ModelListSource::LiveOnline);
    assert_eq!(off_mock.recorded_requests().len(), 1);
    assert!(unused_sender.calls().is_empty());
    Ok(())
}

#[test]
fn plan_catalog_blocks_payg_v3_and_compatible_with_zero_http_and_honest_vault_err() -> CoreResult<()>
{
    let mv = MemVault::default();
    let cv = CredentialVault::new(&mv);
    cv.save_inference_key_scoped("volcengine", "vk-sc", Some("v1"), "coding_plan")?;
    let mock = MockTransport::from_responses(vec![]);
    for bad_url in [
        "https://ark.cn-beijing.volces.com/api/v3",
        "https://ark.cn-beijing.volces.com/api/compatible",
        "https://ark.cn-beijing.volces.com/api/coding/../v3",
        "https://ark.cn-beijing.volces.com/api/./v3",
        "https://ark.cn-beijing.volces.com/api\\v3",
        "https://ark.cn-beijing.volces.com/api/coding/%252e%252e/v3",
        "https://ark.cn-beijing.volces.com/api/%25763",
        "https://ark.cn-beijing.volces.com/api/%2563ompatible",
    ] {
        let req = CatalogFetchRequest {
            provider: "volcengine".into(),
            cli_id: "claude".into(),
            api_mode: String::new(),
            source_kind: "plan".into(),
            base_url: bad_url.into(),
            region: "cn-beijing".into(),
            plan_scope: "coding_plan".into(),
            plan_account_id: Some("v1".into()),
            manual_api_key: String::new(),
            running_proxy_port: None,
            allow_unofficial_manual: false,
        };
        let out = fetch_hookup_models(&req, &mock, &mv, &[], Utc::now());
        assert!(out.is_error, "expected block for {bad_url}");
    }
    assert!(mock.recorded_requests().is_empty());

    // Honest vault read failure surfaces distinct error instead of "未找到".
    let fail_req = CatalogFetchRequest {
        provider: "bailian".into(),
        cli_id: "claude".into(),
        api_mode: String::new(),
        source_kind: "plan".into(),
        base_url: "https://coding.dashscope.aliyuncs.com/apps/anthropic".into(),
        region: "cn".into(),
        plan_scope: "coding_plan".into(),
        plan_account_id: Some("b1".into()),
        manual_api_key: String::new(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    let fail_out = fetch_hookup_models(&fail_req, &mock, &FailingVault, &[], Utc::now());
    assert!(fail_out.is_error);
    assert!(fail_out.notice.contains("读取本地密钥库失败"));
    Ok(())
}

#[test]
fn bailian_coding_cn_intl_toggle_keeps_quota_monitoring_beijing_only() -> CoreResult<()> {
    let claude = lookup_plan_cli_route(PlanScopeKind::BailianCoding, "claude")
        .ok_or_else(|| CoreError::Validation("missing bailian claude".into()))?;
    let codex = lookup_plan_cli_route(PlanScopeKind::BailianCoding, "codex")
        .ok_or_else(|| CoreError::Validation("missing bailian codex".into()))?;
    assert_eq!(
        resolve_route_base_url(claude, "")?,
        format!("https://{BAILIAN_CODING_HOST_CN}/apps/anthropic")
    );
    assert_eq!(
        resolve_route_base_url(claude, "cn-beijing")?,
        format!("https://{BAILIAN_CODING_HOST_CN}/apps/anthropic")
    );
    assert_eq!(
        resolve_route_base_url(claude, "intl")?,
        format!("https://{BAILIAN_CODING_HOST_INTL}/apps/anthropic")
    );
    assert_eq!(
        resolve_route_base_url_for_mode(codex, "intl", "chat")?,
        format!("https://{BAILIAN_CODING_HOST_INTL}/v1")
    );
    assert!(resolve_route_base_url(claude, "us-east-1").is_err());
    // Quota monitoring remains strictly Beijing-only!
    assert!(validate_region("bailian", "intl").is_err());
    assert_eq!(
        validate_region("bailian", "cn-beijing").ok().as_deref(),
        Some("cn-beijing")
    );

    // Sanitizer re-derives host when toggling cn -> intl.
    let stale_cn = GenericHookupPrefs {
        api_mode: "chat".into(),
        base_url: format!("https://{BAILIAN_CODING_HOST_CN}/v1"),
        ..Default::default()
    };
    let clean_intl =
        validate_and_sanitize_pref("codex", PlanScopeKind::BailianCoding, "intl", &stale_cn)
            .ok_or_else(|| CoreError::Validation("sanitize failed".into()))?;
    assert_eq!(
        clean_intl.base_url,
        format!("https://{BAILIAN_CODING_HOST_INTL}/v1")
    );

    let dir =
        std::env::temp_dir().join(format!("tpm-h2-bailian-{}", uuid::Uuid::new_v4().simple()));
    fs::create_dir_all(&dir)?;
    let mut pf = HookupPrefsFile::default();
    assert_eq!(write_bailian_coding_endpoint_pref(&mut pf, "intl")?, "intl");
    save_hookup_prefs_file(&dir, &pf)?;
    let loaded = load_hookup_prefs_file(&dir)?;
    assert_eq!(read_bailian_coding_endpoint_pref(&loaded), "intl");

    let mv = MemVault::default();
    let ctx = resolve_hookup_context_with_env(
        &HookupResolveContextRequest {
            provider: "bailian".into(),
            plan_scope: "coding_plan".into(),
            ..Default::default()
        },
        &mv,
        Some(&dir),
        &dir,
        &HookupEnv::empty(),
    )?;
    assert_eq!(ctx.bailian_coding_endpoint.as_deref(), Some("intl"));
    assert!(ctx
        .quota_region_hint_zh
        .as_deref()
        .is_some_and(|s| s.contains("北京")));
    assert_eq!(ctx.resolved_targets.len(), 9);
    for t in &ctx.resolved_targets {
        assert!(
            t.base_url.contains(BAILIAN_CODING_HOST_INTL),
            "target {} had {}",
            t.cli_target,
            t.base_url
        );
    }
    let _ = fs::remove_dir_all(&dir);
    Ok(())
}
