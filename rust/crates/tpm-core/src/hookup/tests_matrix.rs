#![forbid(unsafe_code)]

//! Offline unit tests for `matrix.rs`, `url_util.rs` exact host helpers,
//! and `metered/proxy/router.rs` Plan-domain blacklist.

use crate::error::{CoreError, CoreResult};
use crate::hookup::matrix::{
    compliance_disclosures_for, evaluate_quota_guard, is_official_plan_host_for_provider,
    is_plan_endpoint_for_proxy_blacklist, lookup_plan_cli_route, resolve_route_base_url,
    resolve_route_base_url_for_mode, PlanScopeKind, QuotaGuardInput, QuotaGuardVerdict,
};
use crate::hookup::url_util::{is_exact_official_remote_host, split_url};
use crate::metered::proxy::router::resolve_account_upstream_url;

fn base_guard_input<'a>(
    scope: PlanScopeKind,
    cli: &'static str,
    url: &'a str,
    key: &'a str,
    model: &'a str,
) -> QuotaGuardInput<'a> {
    QuotaGuardInput {
        plan_scope: scope,
        cli_target: cli,
        base_url: url,
        api_mode: "",
        auth_style: "",
        api_key: key,
        env_key: "",
        model,
        known_allowlist: None,
        custom_headers: &[],
        plan_agreement_required: false,
    }
}

#[test]
fn matrix_covers_all_scopes_and_clis_with_region_validation() -> CoreResult<()> {
    for &scope in PlanScopeKind::ALL {
        for cli in ["claude", "codex", "hermes", "openclaw"] {
            let spec = lookup_plan_cli_route(scope, cli)
                .ok_or_else(|| CoreError::Validation(format!("missing {scope:?}/{cli}")))?;
            let url = resolve_route_base_url(spec, "")?;
            assert!(url.starts_with("https://"));
            let parsed = split_url(&url).map_err(CoreError::Validation)?;
            let host = parsed.hostname.as_deref().unwrap_or("");
            assert!(is_official_plan_host_for_provider(scope.provider(), host));
            assert!(is_exact_official_remote_host(&parsed));
        }
        let notices = compliance_disclosures_for(scope);
        assert!(notices.len() >= 2);
        for n in &notices {
            assert!(!n.contains('_'));
            assert!(!n.contains("ARKCLI_ALLOW_HEADLESS_PLAN_AGREEMENT"));
        }
        if scope.is_team() {
            assert!(notices.iter().any(|n| n.contains("企业版")));
        } else {
            assert!(notices.iter().any(|n| n.contains("数据授权协议")));
        }
        if scope.is_volc_agent() {
            assert!(notices.iter().any(|n| n.contains("超额后付费")));
        }
    }
    let volc_hermes = lookup_plan_cli_route(PlanScopeKind::VolcCodingPersonal, "hermes")
        .ok_or_else(|| CoreError::Validation("missing volc hermes".into()))?;
    assert_eq!(
        resolve_route_base_url_for_mode(volc_hermes, "cn-shanghai", "anthropic_messages")?,
        "https://ark.cn-shanghai.volces.com/api/coding"
    );
    assert!(resolve_route_base_url(volc_hermes, "bad/host").is_err());
    let bailian_codex = lookup_plan_cli_route(PlanScopeKind::BailianCoding, "codex")
        .ok_or_else(|| CoreError::Validation("missing bailian codex".into()))?;
    assert_eq!(bailian_codex.api_mode, "chat");
    assert_eq!(
        resolve_route_base_url(bailian_codex, "cn-beijing")?,
        "https://coding.dashscope.aliyuncs.com/v1"
    );
    let mimo_claude = lookup_plan_cli_route(PlanScopeKind::MimoToken, "claude")
        .ok_or_else(|| CoreError::Validation("missing mimo claude".into()))?;
    assert_eq!(
        resolve_route_base_url(mimo_claude, "sgp")?,
        "https://token-plan-sgp.xiaomimimo.com/anthropic"
    );
    assert!(resolve_route_base_url(mimo_claude, "cn-beijing").is_err());
    Ok(())
}

#[test]
fn quota_guard_blocks_all_payg_ssrf_mismatch_and_forged_cases() {
    use PlanScopeKind::{BailianCoding as BC, MimoToken as MT, VolcCodingPersonal as VC};
    let ark = "https://ark.cn-beijing.volces.com";
    let blocked_cases = [
        (
            VC,
            "claude",
            format!("{ark}/api/v3"),
            "",
            "ark-demo-key",
            "kimi-k2.5",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/compatible"),
            "",
            "ark-demo-key",
            "kimi-k2.5",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/plan"),
            "",
            "ark-demo-key",
            "kimi-k2.5",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/coding"),
            "",
            "ark-demo-key",
            "auto",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/coding"),
            "",
            "ark-demo-key",
            "ep-20261226-xyz",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/coding/v3"),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "codex",
            format!("{ark}/api/coding"),
            "responses",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            "http://127.0.0.1:18765/p/a1/anthropic".into(),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            "https://localhost/api/coding".into(),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            "https://[::1]/api/coding".into(),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            "https://169.254.169.254/api/coding".into(),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            "https://10.0.0.1/api/coding".into(),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            "https://[::ffff:127.0.0.1]/api/coding".into(),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            "https://user:pass@ark.cn-beijing.volces.com/api/coding".into(),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/coding?foo=1"),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/coding#frag"),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            "https://ark.cn-beijing.volces.com:8443/api/coding".into(),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            "http://ark.cn-beijing.volces.com/api/coding".into(),
            "",
            "ark-demo-key",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/coding"),
            "",
            "ark-bad\nkey",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/coding"),
            "",
            "   ",
            "ark-code-latest",
        ),
        (
            VC,
            "claude",
            format!("{ark}/api/coding"),
            "",
            "ark-中文",
            "ark-code-latest",
        ),
        (
            BC,
            "claude",
            "https://dashscope.aliyuncs.com/apps/anthropic".into(),
            "",
            "sk-sp-valid",
            "qwen3.7-plus",
        ),
        (
            BC,
            "claude",
            "https://coding.dashscope.aliyuncs.com/apps/anthropic".into(),
            "",
            "sk-normal-payg",
            "qwen3.7-plus",
        ),
        (
            BC,
            "codex",
            "https://coding.dashscope.aliyuncs.com/v1".into(),
            "responses",
            "sk-sp-valid",
            "qwen3.7-plus",
        ),
        (
            BC,
            "claude",
            "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic".into(),
            "",
            "sk-sp-valid",
            "qwen3.7-plus",
        ),
        (
            MT,
            "claude",
            "https://api.xiaomimimo.com/anthropic".into(),
            "",
            "tp-valid",
            "mimo-v2.6-pro",
        ),
        (
            MT,
            "claude",
            "https://token-plan-cn.xiaomimimo.com/anthropic".into(),
            "",
            "sk-payg",
            "mimo-v2.6-pro",
        ),
        (
            MT,
            "claude",
            "https://open.bigmodel.cn/api/paas/v4".into(),
            "",
            "tp-valid",
            "glm-5",
        ),
    ];
    for (scope, cli, url, mode, key, model) in &blocked_cases {
        let mut input = base_guard_input(*scope, cli, url, key, model);
        input.api_mode = mode;
        assert!(
            matches!(evaluate_quota_guard(&input), QuotaGuardVerdict::Block(_)),
            "expected Block for {scope:?} {cli} {url} {mode} {model}"
        );
    }

    let ok_url = format!("{ark}/api/coding");
    let forged_headers = vec![("User-Agent".to_string(), "FakeCli/1.0".to_string())];
    let mut input = base_guard_input(VC, "claude", &ok_url, "ark-valid", "ark-code-latest");
    input.custom_headers = &forged_headers;
    assert!(matches!(
        evaluate_quota_guard(&input),
        QuotaGuardVerdict::Block(_)
    ));

    let x_client = vec![("X-Client-Id".to_string(), "spoof".to_string())];
    input.custom_headers = &x_client;
    assert!(matches!(
        evaluate_quota_guard(&input),
        QuotaGuardVerdict::Block(_)
    ));

    input.custom_headers = &[];
    input.plan_agreement_required = true;
    assert!(matches!(
        evaluate_quota_guard(&input),
        QuotaGuardVerdict::Block(_)
    ));

    input.plan_agreement_required = false;
    let allowlist = vec!["kimi-k2.5".to_string(), "glm-5.3".to_string()];
    input.model = "new-preview-model";
    input.known_allowlist = Some(&allowlist);
    assert!(matches!(
        evaluate_quota_guard(&input),
        QuotaGuardVerdict::AllowWithWarning {
            out_of_allowlist: true,
            ..
        }
    ));
}

#[test]
fn proxy_blacklist_and_exact_official_host_helpers() -> CoreResult<()> {
    for bad in [
        "https://ark.cn-beijing.volces.com/api/coding",
        "https://ark.cn-beijing.volces.com/api/coding/v3",
        "https://ark.cn-beijing.volces.com/api/plan",
        "https://coding.dashscope.aliyuncs.com/v1",
        "https://coding-intl.dashscope.aliyuncs.com/v1",
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
        "https://token-plan-cn.xiaomimimo.com/v1",
        "https://token-plan-sgp.xiaomimimo.com/v1",
        "https://open.bigmodel.cn/api/coding/paas/v4",
    ] {
        assert!(
            is_plan_endpoint_for_proxy_blacklist(bad),
            "expected blacklist: {bad}"
        );
        assert!(resolve_account_upstream_url("openai_compatible", bad, false).is_err());
    }
    assert!(!is_plan_endpoint_for_proxy_blacklist(
        "https://ark.cn-beijing.volces.com/api/v3"
    ));
    assert!(resolve_account_upstream_url(
        "volcengine_metered",
        "https://ark.cn-beijing.volces.com/api/v3",
        false
    )
    .is_ok());

    for ok_url in [
        "https://open.volcengineapi.com/",
        "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1",
        "https://api.deepseek.com/models",
    ] {
        assert!(is_exact_official_remote_host(
            &split_url(ok_url).map_err(CoreError::Validation)?
        ));
    }
    for bad_host in [
        "https://evil.volces.com/api/coding",
        "https://oss.aliyuncs.com/bucket",
        "https://evil.qianwenaiapi.com/",
    ] {
        assert!(!is_exact_official_remote_host(
            &split_url(bad_host).map_err(CoreError::Validation)?
        ));
    }
    Ok(())
}
