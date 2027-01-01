use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;

use crate::error::{CoreError, CoreResult};
use crate::hookup::batch::{
    plan_multi_cli_apply_with_zcode_probe, MultiCliApplyRequest, MultiCliTargetInput,
};
use crate::hookup::batch_exec::execute_multi_cli_apply_with_zcode_probe;
use crate::hookup::matrix::PlanScopeKind;
use crate::hookup::prefs::{
    read_scoped_hookup_pref, reset_for_cli_or_mode_change, reset_for_provider_switch,
    write_scoped_hookup_pref,
};
use crate::hookup::probe::HookupEnv;
use crate::hookup::probe_auth::{
    probe_hookup_auth_with_transport, HookupProbeAuthRequest, HookupProbeAuthStatus,
    PROBE_AUTH_MAX_BODY_BYTES, PROBE_AUTH_TIMEOUT_MS,
};
use crate::hookup::resolve_context::{
    resolve_hookup_context_with_env, HookupResolveContextRequest,
};
use crate::hookup::zcode_probe::ZCodeProbeResult;
use crate::http::{HttpResponse, MockTransport};
use crate::schema::hookup::{GenericHookupPrefs, HookupPrefsFile};
use crate::vault::tests::MockRawStore;
use crate::vault::{CredentialVault, SecretBackend, WinVaultKeyring};

struct FailingBackend;
impl SecretBackend for FailingBackend {
    fn get_password(&self, _u: &str) -> CoreResult<Option<String>> {
        Err(CoreError::Vault("keychain locked".into()))
    }
    fn set_password(&self, _u: &str, _s: &str) -> CoreResult<()> {
        Err(CoreError::Vault("keychain locked".into()))
    }
    fn delete_password(&self, _u: &str) -> CoreResult<bool> {
        Err(CoreError::Vault("keychain locked".into()))
    }
}

fn mock_vault() -> CredentialVault<WinVaultKeyring<MockRawStore>> {
    CredentialVault::new(WinVaultKeyring::with_service(
        "H1TestSvc",
        MockRawStore::default(),
    ))
}

fn temp_dir(tag: &str) -> PathBuf {
    let p = std::env::temp_dir().join(format!("tpm-h1-{tag}-{}", uuid::Uuid::new_v4().simple()));
    let _ = fs::create_dir_all(&p);
    p
}

#[test]
fn probe_auth_covers_200_401_403_redirect_oversize_d39_env_skip_and_vault() -> CoreResult<()> {
    let v = mock_vault();
    let canary = "sk-sp-canary-secret-123456";

    // OpenAI 200 verified: Bearer header, cookies disabled, 5s timeout, 32 KiB cap, 1 attempt.
    let t200 = MockTransport::from_responses(vec![Ok(HttpResponse::json(200, r#"{"data":[]}"#))]);
    let req_oai = HookupProbeAuthRequest {
        provider: "bailian".into(),
        plan_scope: "coding_plan".into(),
        api_mode: "openai".into(),
        base_url: "https://coding.dashscope.aliyuncs.com/v1".into(),
        api_key: Some(canary.into()),
        ..Default::default()
    };
    let r200 = probe_hookup_auth_with_transport(&req_oai, v.backend(), &t200);
    assert_eq!(r200.status, HookupProbeAuthStatus::Verified);
    assert_eq!(r200.http_status, Some(200));
    assert!(!r200.message_zh.contains(canary));
    let sent = t200.recorded_requests();
    assert_eq!(sent.len(), 1);
    assert!(sent[0].disable_cookies);
    assert_eq!(sent[0].connect_timeout_ms, PROBE_AUTH_TIMEOUT_MS);
    assert_eq!(sent[0].read_timeout_ms, PROBE_AUTH_TIMEOUT_MS);
    assert_eq!(sent[0].max_response_bytes, PROBE_AUTH_MAX_BODY_BYTES);
    assert!(sent[0]
        .headers
        .iter()
        .any(|(k, val)| k.eq_ignore_ascii_case("authorization")
            && val == &format!("Bearer {canary}")));

    // Anthropic 200 verified: x-api-key + anthropic-version.
    let t_ant = MockTransport::from_responses(vec![Ok(HttpResponse::json(200, r#"{"data":[]}"#))]);
    let req_ant = HookupProbeAuthRequest {
        provider: "volcengine".into(),
        plan_scope: "agent_plan".into(),
        api_mode: "anthropic_messages".into(),
        base_url: "https://ark.cn-beijing.volces.com/api/plan".into(),
        api_key: Some("vk-ant-canary".into()),
        ..Default::default()
    };
    let r_ant = probe_hookup_auth_with_transport(&req_ant, v.backend(), &t_ant);
    assert_eq!(r_ant.status, HookupProbeAuthStatus::Verified);
    let ant_hdrs = &t_ant.recorded_requests()[0].headers;
    assert!(ant_hdrs
        .iter()
        .any(|(k, val)| k.eq_ignore_ascii_case("x-api-key") && val == "vk-ant-canary"));
    assert!(ant_hdrs
        .iter()
        .any(|(k, val)| k.eq_ignore_ascii_case("anthropic-version") && val == "2023-06-01"));

    // 401 and 403 return AuthFailed without echoing secret.
    for code in [401u16, 403u16] {
        let tc =
            MockTransport::from_responses(vec![Ok(HttpResponse::json(code, r#"{"error":"bad"}"#))]);
        let rc = probe_hookup_auth_with_transport(&req_oai, v.backend(), &tc);
        assert_eq!(rc.status, HookupProbeAuthStatus::AuthFailed);
        assert_eq!(rc.http_status, Some(code));
        assert!(!rc.message_zh.contains(canary));
    }

    // 302 redirect refused (1 attempt).
    let t302 = MockTransport::from_responses(vec![Ok(HttpResponse {
        status: 302,
        headers: vec![("location".into(), "https://evil.example".into())],
        body: Vec::new(),
    })]);
    let r302 = probe_hookup_auth_with_transport(&req_oai, v.backend(), &t302);
    assert_eq!(r302.status, HookupProbeAuthStatus::BlockedUrl);
    assert_eq!(r302.http_status, Some(302));
    assert_eq!(t302.recorded_requests().len(), 1);

    // Oversized body (> 32 KiB) returns NetworkError.
    let t_big = MockTransport::from_responses(vec![Ok(HttpResponse {
        status: 200,
        headers: Vec::new(),
        body: vec![b'a'; PROBE_AUTH_MAX_BODY_BYTES + 1024],
    })]);
    let r_big = probe_hookup_auth_with_transport(&req_oai, v.backend(), &t_big);
    assert_eq!(r_big.status, HookupProbeAuthStatus::NetworkError);

    // D-39 /api/v3 on Plan blocked with ZERO requests.
    let t_zero = MockTransport::new();
    let req_v3 = HookupProbeAuthRequest {
        provider: "volcengine".into(),
        plan_scope: "agent_plan".into(),
        api_mode: "openai".into(),
        base_url: "https://ark.cn-beijing.volces.com/api/v3".into(),
        api_key: Some("vk-test".into()),
        ..Default::default()
    };
    assert_eq!(
        probe_hookup_auth_with_transport(&req_v3, v.backend(), &t_zero).status,
        HookupProbeAuthStatus::BlockedUrl
    );
    assert!(t_zero.recorded_requests().is_empty());

    // env_key with omitted api_key skips network completely.
    let req_env = HookupProbeAuthRequest {
        provider: "volcengine".into(),
        plan_scope: "coding_plan".into(),
        api_mode: "openai".into(),
        base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".into(),
        api_key: None,
        env_key: Some("ARK_API_KEY".into()),
        ..Default::default()
    };
    assert_eq!(
        probe_hookup_auth_with_transport(&req_env, v.backend(), &t_zero).status,
        HookupProbeAuthStatus::SkippedEnvKey
    );
    assert!(t_zero.recorded_requests().is_empty());

    // Wrong key pool blocked with ZERO requests.
    let req_pool = HookupProbeAuthRequest {
        api_key: Some("sk-wrong-pool".into()),
        ..req_oai.clone()
    };
    assert_eq!(
        probe_hookup_auth_with_transport(&req_pool, v.backend(), &t_zero).status,
        HookupProbeAuthStatus::WrongKeyPool
    );
    assert!(t_zero.recorded_requests().is_empty());

    // Omitted api_key reads Vault strictly by (account_id, plan_scope).
    v.save_inference_key_scoped("bailian", canary, Some("b_acc"), "coding_plan")?;
    let t_vault =
        MockTransport::from_responses(vec![Ok(HttpResponse::json(200, r#"{"data":[]}"#))]);
    let req_v = HookupProbeAuthRequest {
        provider: "bailian".into(),
        plan_scope: "coding_plan".into(),
        account_id: Some("b_acc".into()),
        account_plan_scope: Some("coding_plan".into()),
        api_mode: "openai".into(),
        base_url: "https://coding.dashscope.aliyuncs.com/v1".into(),
        api_key: None,
        ..Default::default()
    };
    let rv = probe_hookup_auth_with_transport(&req_v, v.backend(), &t_vault);
    assert_eq!(rv.status, HookupProbeAuthStatus::Verified);
    assert!(!rv.message_zh.contains(canary));
    Ok(())
}

#[test]
fn resolve_context_honors_all_9_env_overrides_openclaw_main_and_vault_errors() -> CoreResult<()> {
    let dir = temp_dir("ctx");
    let home = dir.join("home");
    let env = HookupEnv {
        claude_config_dir: Some(dir.join("cl").display().to_string()),
        codex_home: Some(dir.join("cx").display().to_string()),
        hermes_home: Some(dir.join("hm").display().to_string()),
        openclaw_state_dir: Some(dir.join("oc").display().to_string()),
        opencode_config: Some(dir.join("opencode.json").display().to_string()),
        kimi_code_home: Some(dir.join("km").display().to_string()),
        zcode_personal_provider_config_file: Some(dir.join("zc.json").display().to_string()),
        minimax_data_dir: Some(dir.join("mm").display().to_string()),
        qwen_home: Some(dir.join("qw").display().to_string()),
        ..Default::default()
    };
    let v = mock_vault();
    v.save_inference_key_scoped("bailian", "sk-sp-1234567890", Some("b1"), "coding_plan")?;
    let req = HookupResolveContextRequest {
        provider: "bailian".into(),
        plan_scope: "coding_plan".into(),
        account_id: Some("b1".into()),
        account_plan_scope: Some("coding_plan".into()),
        ..Default::default()
    };
    let ctx = resolve_hookup_context_with_env(&req, v.backend(), Some(&dir), &home, &env)?;
    assert_eq!(ctx.canonical_scope_slug, "coding_plan");
    assert_eq!(ctx.key_placeholder, "sk-sp-...");
    assert!(ctx.vault_saved);
    assert!(ctx.vault_masked_suffix.is_some());
    assert!(!ctx
        .vault_masked_suffix
        .as_deref()
        .unwrap_or("")
        .contains("123456"));
    assert!(ctx.vault_read_error.is_none());
    assert_eq!(ctx.resolved_targets.len(), 9);
    for t in &ctx.resolved_targets {
        assert!(
            t.env_override_used.is_some(),
            "missing override for {}",
            t.cli_target
        );
        if t.cli_target == "openclaw" {
            let auth = t.auth_profiles_path.as_deref().unwrap_or("");
            let models = t.models_path.as_deref().unwrap_or("");
            assert!(auth.contains("main") && auth.ends_with("auth-profiles.json"));
            assert!(models.contains("main") && models.ends_with("models.json"));
        }
    }

    // Failing backend MUST report honest vault_read_error (never folded to unsaved).
    let err_ctx = resolve_hookup_context_with_env(&req, &FailingBackend, None, &home, &env)?;
    assert!(!err_ctx.vault_saved);
    assert!(err_ctx.vault_read_error.is_some());

    // Volcengine & MiMo placeholders never fall back to generic "sk-...".
    let volc = resolve_hookup_context_with_env(
        &HookupResolveContextRequest {
            provider: "volcengine".into(),
            plan_scope: "agent_plan".into(),
            ..Default::default()
        },
        v.backend(),
        None,
        &home,
        &HookupEnv::empty(),
    )?;
    assert!(volc.key_placeholder.contains("UUID") && !volc.key_placeholder.contains("sk-..."));
    let _ = fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn hookup_prefs_isolation_and_atomic_provider_switch() -> CoreResult<()> {
    let mut file = HookupPrefsFile::default();
    let poisoned = GenericHookupPrefs {
        model: "kimi-k2".into(),
        api_mode: "anthropic_messages".into(),
        base_url: "https://ark.cn-beijing.volces.com/api/plan".into(),
        ..Default::default()
    };
    let written = write_scoped_hookup_pref(
        &mut file,
        "kimi_code",
        "volcengine",
        PlanScopeKind::VolcCodingPersonal,
        "cn-beijing",
        &poisoned,
    )?;
    assert_eq!(written.api_mode, "openai");
    assert_eq!(
        written.base_url,
        "https://ark.cn-beijing.volces.com/api/coding/v3"
    );

    // Legacy entry pointing to /api/plan must NOT leak into coding_plan.
    file.targets
        .entry("kimi_code".into())
        .or_default()
        .insert("volcengine".into(), poisoned);
    assert!(read_scoped_hookup_pref(
        &file,
        "kimi_code",
        "volcengine",
        PlanScopeKind::VolcAgentPersonal,
        "cn-beijing"
    )
    .is_some());
    assert!(read_scoped_hookup_pref(
        &file,
        "kimi_code",
        "volcengine",
        PlanScopeKind::VolcCodingPersonal,
        "cn-beijing"
    )
    .is_some());
    let mut legacy_only = HookupPrefsFile::default();
    legacy_only
        .targets
        .entry("kimi_code".into())
        .or_default()
        .insert(
            "volcengine".into(),
            GenericHookupPrefs {
                base_url: "https://ark.cn-beijing.volces.com/api/plan".into(),
                ..Default::default()
            },
        );
    assert!(read_scoped_hookup_pref(
        &legacy_only,
        "kimi_code",
        "volcengine",
        PlanScopeKind::VolcCodingPersonal,
        "cn-beijing"
    )
    .is_none());

    // Atomic provider switch clears is_team and recomputes api_mode + base_url together.
    let switched =
        reset_for_provider_switch("kimi_code", "bailian", Some("coding_plan"), "cn-beijing")?;
    assert!(!switched.is_team);
    assert_eq!(switched.api_mode, "openai");
    assert_eq!(
        switched.base_url,
        "https://coding.dashscope.aliyuncs.com/v1"
    );
    let ant = reset_for_cli_or_mode_change(
        PlanScopeKind::VolcAgentTeam,
        "kimi_code",
        Some("anthropic"),
        "cn-beijing",
    )?;
    assert_eq!(ant.base_url, "https://ark.cn-beijing.volces.com/api/plan");
    Ok(())
}

#[test]
fn batch_exec_reports_rolled_back_false_when_rollback_fails() -> CoreResult<()> {
    let dir = temp_dir("rb-fail");
    let data = dir.join("data");
    let claude_path = dir.join("claude").join("settings.json");
    let zcode_path = dir.join("zcode").join("provider_config.json");
    fs::create_dir_all(claude_path.parent().unwrap_or(&dir))?;
    fs::create_dir_all(zcode_path.parent().unwrap_or(&dir))?;
    fs::create_dir_all(&data)?;
    fs::write(&claude_path, b"{\"theme\":\"dark\"}\n")?;
    fs::write(&zcode_path, b"{\"schemaVersion\":1,\"config\":{}}\n")?;

    let req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![
            MultiCliTargetInput {
                cli_target: "claude",
                config_path: claude_path.clone(),
                openclaw_paths: None,
                model: "ark-code-latest".into(),
                base_url: None,
                api_mode: None,
                auth_style: None,
                api_key: "vk-rb-test".into(),
                env_key: String::new(),
                reasoning_effort: String::new(),
                subagent_model: String::new(),
                auto_mode_model: String::new(),
                known_allowlist: None,
                custom_headers: Vec::new(),
            },
            MultiCliTargetInput {
                cli_target: "zcode",
                config_path: zcode_path,
                openclaw_paths: None,
                model: "ark-code-latest".into(),
                base_url: None,
                api_mode: None,
                auth_style: None,
                api_key: "vk-rb-test".into(),
                env_key: String::new(),
                reasoning_effort: String::new(),
                subagent_model: String::new(),
                auto_mode_model: String::new(),
                known_allowlist: None,
                custom_headers: Vec::new(),
            },
        ],
        confirm_out_of_allowlist: true,
        plan_agreement_required: false,
    };

    let plan = plan_multi_cli_apply_with_zcode_probe(&req, |_| {
        Ok(ZCodeProbeResult {
            running: false,
            lock_dir_present: false,
            matched_pids: Vec::new(),
            matched_labels: Vec::new(),
        })
    })?;
    let calls = Arc::new(AtomicUsize::new(0));
    let calls_cb = Arc::clone(&calls);
    let claude_cb = claude_path.clone();
    let report = execute_multi_cli_apply_with_zcode_probe(&data, &plan, 1_700_000_000.0, |_| {
        let n = calls_cb.fetch_add(1, Ordering::SeqCst);
        if n == 0 {
            return Ok(ZCodeProbeResult {
                running: false,
                lock_dir_present: false,
                matched_pids: Vec::new(),
                matched_labels: Vec::new(),
            });
        }
        // Corrupt claude_path into a directory so reverse atomic rename fails.
        let _ = fs::remove_file(&claude_cb);
        let _ = fs::create_dir_all(&claude_cb);
        Err(CoreError::Validation("zcode probe failed mid-batch".into()))
    });
    assert!(!report.succeeded);
    assert!(!report.rollback_errors.is_empty());
    assert!(!report.rolled_back);
    let _ = fs::remove_dir_all(&dir);
    Ok(())
}
