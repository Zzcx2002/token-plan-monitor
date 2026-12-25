#![forbid(unsafe_code)]

//! Adversarial regression tests for Wave R8-0 blind-review fixes (`H-1..H-5`, `M-1..M-9`, `L-1..L-4`).

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use chrono::{TimeZone, Utc};
use serde_json::{json, Map, Value};

use crate::error::{CoreError, CoreResult};
use crate::hookup::batch::{
    execute_multi_cli_apply, plan_multi_cli_apply, rollback_batch_journal, MultiCliApplyRequest,
    MultiCliTargetInput,
};
use crate::hookup::batch_rollback::{reverse_rollback_snapshots, CapturedPreState};
use crate::hookup::catalog::{
    fetch_hookup_models, is_own_local_proxy_url, load_models_cache, resolve_catalog_endpoint,
    save_models_cache, CatalogFetchRequest, CatalogProtocol, CATALOG_MAX_BODY_BYTES,
    CATALOG_MAX_MODELS,
};
use crate::hookup::catalog_http::append_query_param;
use crate::hookup::catalog_parse::{
    merge_with_static_catalog, parse_openai_or_anthropic_models, static_fallback_models,
    CatalogModelEntry, ModelListSource,
};
use crate::hookup::claude_code::{ENV_AUTH_TOKEN, ENV_MODEL, ENV_SHADOWING_KEY};
use crate::hookup::claude_restore::{plan_claude_managed_restore, ClaudeManagedBaseline};
use crate::hookup::diff_preview::inspect_existing_cli_state;
use crate::hookup::matrix::{
    canonicalize_plan_base_url, evaluate_quota_guard, is_plan_endpoint_for_proxy_blacklist,
    PlanScopeKind, QuotaGuardInput, QuotaGuardVerdict,
};
use crate::hookup::openclaw_cli::OpenClawPaths;
use crate::http::{HttpResponse, MockTransport};
use crate::metered::proxy::router::resolve_account_upstream_url;
use crate::vault::{
    CredentialVault, Credentials, RawCredentialStore, SecretBackend, WinVaultKeyring,
};

const SENTINEL_SECRET: &str = "ark-SENTINEL-SECRET-9999";

struct TempDirGuard(PathBuf);

impl TempDirGuard {
    fn new(tag: &str) -> CoreResult<Self> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-r80-reg-{tag}-{}",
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
        let g = self.0.lock().map_err(|_| CoreError::Vault("lock".into()))?;
        Ok(g.get(target).cloned())
    }
    fn write_raw(&self, target: &str, username: &str, blob: &[u8]) -> CoreResult<()> {
        let mut g = self.0.lock().map_err(|_| CoreError::Vault("lock".into()))?;
        g.insert(target.to_string(), (username.to_string(), blob.to_vec()));
        Ok(())
    }
    fn delete_raw(&self, target: &str) -> CoreResult<bool> {
        let mut g = self.0.lock().map_err(|_| CoreError::Vault("lock".into()))?;
        Ok(g.remove(target).is_some())
    }
}

fn new_ring() -> WinVaultKeyring<MemRawStore> {
    WinVaultKeyring::with_service("TokenPlanMonitor.TestR80Reg", MemRawStore::default())
}

fn sample_time() -> chrono::DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 4, 15, 12, 0, 0)
        .single()
        .unwrap_or_else(Utc::now)
}

fn openclaw_paths(root: &Path) -> OpenClawPaths {
    let state_dir = root.join(".openclaw");
    let agent_dir = state_dir.join("agents").join("main").join("agent");
    OpenClawPaths {
        config_path: state_dir.join("openclaw.json"),
        auth_profiles_path: agent_dir.join("auth-profiles.json"),
        models_path: agent_dir.join("models.json"),
        state_dir,
        agent_id: "main".to_string(),
    }
}

fn base_target(cli: &'static str, path: PathBuf, oc: Option<OpenClawPaths>) -> MultiCliTargetInput {
    MultiCliTargetInput {
        cli_target: cli,
        config_path: path,
        openclaw_paths: oc,
        model: "ark-code-latest".to_string(),
        base_url: None,
        api_mode: None,
        auth_style: None,
        api_key: "valid-plan-key-1234".to_string(),
        env_key: String::new(),
        reasoning_effort: String::new(),
        subagent_model: String::new(),
        auto_mode_model: String::new(),
        known_allowlist: None,
        custom_headers: Vec::new(),
    }
}

#[test]
fn h1_blacklist_canonicalizes_encoding_slashes_and_dot_segments() {
    let bypassed = [
        "https://ark.cn-beijing.volces.com/api/%63oding/v3",
        "https://ark.cn-beijing.volces.com/api/%2563oding/v3",
        "https://ark.cn-beijing.volces.com/api//coding/v3",
        "https://ark.cn-beijing.volces.com/api/./plan",
        "https://ark.cn-beijing.volces.com/api/v3/../coding/v3",
        "https://ark.cn-beijing.volces.com/api\\coding\\v3",
        "https://ark.cn-beijing.volces.com\\api\\plan",
        "https://open.bigmodel.cn/api/%63oding/paas/v4",
    ];
    for url in bypassed {
        assert!(is_plan_endpoint_for_proxy_blacklist(url), "missed {url}");
        assert!(
            resolve_account_upstream_url("openai_compat", url, false).is_err(),
            "router allowed {url}"
        );
    }
    assert!(!is_plan_endpoint_for_proxy_blacklist(
        "https://ark.cn-beijing.volces.com/api/v3"
    ));
}

#[test]
fn h2_anthropic_cursor_validation_and_rfc3986_encoding() {
    for bad in ["a&b=1", "x?y=2", "z#f", "pct%20", "has space", "ctrl\n"] {
        let payload = json!({
            "data": [{"id": "claude-sonnet-4"}],
            "has_more": true,
            "last_id": bad
        });
        assert!(
            parse_openai_or_anthropic_models(&payload, 100).is_err(),
            "cursor accepted {bad:?}"
        );
    }
    let ok = json!({
        "data": [{"id": "claude-sonnet-4"}],
        "has_more": true,
        "last_id": "msg_01:abc-def.ghi"
    });
    assert!(parse_openai_or_anthropic_models(&ok, 100).is_ok());
    assert_eq!(
        append_query_param("https://api.anthropic.com/v1/models", "after_id", "a&b=1 c"),
        "https://api.anthropic.com/v1/models?after_id=a%26b%3D1%20c"
    );
}

#[test]
fn h3_and_m9_claude_baseline_redacts_and_restores_absent_or_shadowing_keys() {
    let mut prior_env = BTreeMap::new();
    prior_env.insert(
        ENV_AUTH_TOKEN.to_string(),
        Some(SENTINEL_SECRET.to_string()),
    );
    prior_env.insert(
        ENV_SHADOWING_KEY.to_string(),
        Some(SENTINEL_SECRET.to_string()),
    );
    prior_env.insert(ENV_MODEL.to_string(), Some("old-model".to_string()));
    let baseline = ClaudeManagedBaseline {
        prior_top_model: Some("top-old".to_string()),
        prior_env,
    };
    let dbg = format!("{baseline:?}");
    assert!(!dbg.contains(SENTINEL_SECRET));
    assert!(dbg.contains("<redacted>"));

    // Absent env object gets recreated when baseline holds Some(prev), and matching keys are not duplicated in restored.
    let current = Map::new();
    let (next, restored, removed) = plan_claude_managed_restore(&current, Some(&baseline));
    assert!(removed.is_empty());
    assert_eq!(next.get("model").and_then(Value::as_str), Some("top-old"));
    let env = next.get("env").and_then(Value::as_object);
    assert_eq!(
        env.and_then(|e| e.get(ENV_SHADOWING_KEY))
            .and_then(Value::as_str),
        Some(SENTINEL_SECRET)
    );
    assert!(restored.contains(&ENV_SHADOWING_KEY.to_string()));

    let (same_next, same_restored, same_removed) =
        plan_claude_managed_restore(&next, Some(&baseline));
    assert_eq!(same_next, next);
    assert!(same_restored.is_empty());
    assert!(same_removed.is_empty());
}

#[test]
fn h4_h5_m8_openclaw_plan_validation_locked_reverse_rollback_and_post_batch_toctou(
) -> CoreResult<()> {
    let tmp = TempDirGuard::new("oc")?;
    let data_dir = tmp.path().join("data");
    fs::create_dir_all(&data_dir)?;
    let oc = openclaw_paths(tmp.path());
    if let Some(parent) = oc.auth_profiles_path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(&oc.config_path, r#"{"meta":{"ok":true}}"#)?;
    fs::write(&oc.auth_profiles_path, "{broken json")?;

    // M-8: missing openclaw_paths or corrupt auth-profiles.json fails during plan.
    let missing_oc = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![base_target("openclaw", oc.config_path.clone(), None)],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    assert!(plan_multi_cli_apply(&missing_oc).is_err());

    let corrupt_oc = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![base_target(
            "openclaw",
            oc.config_path.clone(),
            Some(oc.clone()),
        )],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    assert!(plan_multi_cli_apply(&corrupt_oc).is_err());

    // Valid auth-profiles.json, then edit auth-profiles.json before execute -> TOCTOU abort.
    fs::write(&oc.auth_profiles_path, r#"{"profiles":{}}"#)?;
    let plan = plan_multi_cli_apply(&corrupt_oc)?;
    fs::write(&oc.auth_profiles_path, r#"{"profiles":{"external":true}}"#)?;
    let toctou_rep = execute_multi_cli_apply(&data_dir, &plan, 1_700_000_000.0);
    assert!(!toctou_rep.succeeded);
    assert_eq!(toctou_rep.failed_cli.as_deref(), Some("openclaw"));

    // Clean apply -> journal uses canonical openclaw.json lock for all OpenClaw entries.
    let plan2 = plan_multi_cli_apply(&corrupt_oc)?;
    let ok_rep = execute_multi_cli_apply(&data_dir, &plan2, 1_700_000_001.0);
    assert!(ok_rep.succeeded);
    let journal = ok_rep
        .journal
        .ok_or_else(|| CoreError::Validation("missing journal".into()))?;
    assert!(journal
        .entries
        .iter()
        .all(|e| e.lock_path == oc.config_path));

    // H-5: modify openclaw.json post-batch -> rollback_batch_journal refuses to overwrite.
    let edited = r#"{"user":"kept"}"#;
    fs::write(&oc.config_path, edited)?;
    let rb = rollback_batch_journal(&data_dir, &journal);
    assert!(!rb.succeeded);
    assert_eq!(fs::read_to_string(&oc.config_path)?, edited);

    // H-4: locked reverse_rollback_snapshots restores pre-write bytes cleanly.
    let snaps = vec![CapturedPreState {
        path: oc.config_path.clone(),
        lock_path: oc.config_path.clone(),
        raw_before: Some(br#"{"meta":{"ok":true}}"#.to_vec()),
    }];
    let errs = reverse_rollback_snapshots(&data_dir, &snaps);
    assert!(errs.is_empty());
    assert_eq!(
        fs::read_to_string(&oc.config_path)?,
        r#"{"meta":{"ok":true}}"#
    );
    Ok(())
}

#[test]
fn m1_m5_m6_m7_catalog_enrichment_cap_budget_cache_and_proxy_account_validation() -> CoreResult<()>
{
    // M-1: enrichment only in LiveOnline, unconditional in static_fallback_models, truncated to 500.
    let live = vec![CatalogModelEntry {
        id: "mimo-v2.6-flash".into(),
        label: "raw".into(),
        lightweight: false,
        multiplier: Some(1.5),
    }];
    let enriched = merge_with_static_catalog("xiaomi_mimo", live, true);
    assert_eq!(enriched.len(), 1);
    assert_eq!(enriched[0].multiplier, Some(1.5));
    assert!(enriched[0].lightweight);
    assert!(static_fallback_models("xiaomi_mimo")
        .iter()
        .any(|m| m.id == "mimo-v2.6-pro-ultraspeed"));

    let big: Vec<CatalogModelEntry> = (0..540)
        .map(|i| CatalogModelEntry {
            id: format!("m-{i}"),
            label: format!("m-{i}"),
            lightweight: false,
            multiplier: None,
        })
        .collect();
    assert_eq!(
        merge_with_static_catalog("bailian", big, false).len(),
        CATALOG_MAX_MODELS
    );

    // M-5: cumulative >2 MiB body fails closed before decoding page 2.
    let page1_len = CATALOG_MAX_BODY_BYTES - 10;
    let pad1 = "a".repeat(page1_len - 80);
    let body1 =
        format!(r#"{{"data":[{{"id":"m1"}}],"has_more":true,"last_id":"m1","pad":"{pad1}"}}"#);
    let body2 = r#"{"data":[{"id":"m2"}],"has_more":false,"pad":"12345678901234567890"}"#;
    let mock = MockTransport::from_responses(vec![
        Ok(HttpResponse::json(200, &body1)),
        Ok(HttpResponse::json(200, body2)),
    ]);
    let ring = new_ring();
    let req = CatalogFetchRequest {
        provider: "anthropic".into(),
        cli_id: "claude".into(),
        api_mode: "".into(),
        source_kind: "manual".into(),
        base_url: "https://api.anthropic.com/v1".into(),
        region: "".into(),
        plan_scope: "".into(),
        plan_account_id: None,
        manual_api_key: "sk-ant-test-1234".into(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    let out = fetch_hookup_models(&req, &mock, &ring, &[], sample_time());
    assert!(out.is_error);
    assert!(out.notice.contains("2 MiB"));

    // M-6: cache rejects unsafe url_key and evicts oldest fetched_at excluding newly saved url_key.
    let tmp = TempDirGuard::new("cache")?;
    for bad in [
        "https://u:p@h/v1",
        "https://h/v1?a=1",
        "https://h/v1#x",
        "https://h/v1 bad",
    ] {
        assert!(
            save_models_cache(tmp.path(), "volcengine", "claude", bad, &["m1".into()], 1.0)
                .is_err()
        );
        assert!(load_models_cache(tmp.path(), "volcengine", "claude", bad, 1.0).is_err());
    }
    save_models_cache(
        tmp.path(),
        "volcengine",
        "claude",
        "https://z-oldest.test/v1",
        &["m0".into()],
        10.0,
    )?;
    for i in 1..=15 {
        let u = format!("https://m-{i:02}.test/v1");
        save_models_cache(
            tmp.path(),
            "volcengine",
            "claude",
            &u,
            &["m1".into()],
            100.0 + i as f64,
        )?;
    }
    save_models_cache(
        tmp.path(),
        "volcengine",
        "claude",
        "https://a-newest.test/v1",
        &["m2".into()],
        500.0,
    )?;
    assert!(load_models_cache(
        tmp.path(),
        "volcengine",
        "claude",
        "https://z-oldest.test/v1",
        500.0
    )?
    .ids
    .is_empty());
    assert_eq!(
        load_models_cache(
            tmp.path(),
            "volcengine",
            "claude",
            "https://a-newest.test/v1",
            500.0
        )?
        .ids,
        vec!["m2"]
    );

    // M-7: local proxy account validation blocks traversal and invalid IDs.
    assert!(!is_own_local_proxy_url(
        "http://127.0.0.1:8765/p/..",
        Some(8765)
    ));
    assert!(!is_own_local_proxy_url(
        "http://127.0.0.1:8765/p/%2e%2e",
        Some(8765)
    ));
    assert!(!is_own_local_proxy_url(
        "http://127.0.0.1:8765/p/acct/../other",
        Some(8765)
    ));
    assert!(
        resolve_catalog_endpoint("http://127.0.0.1:8765/p/..", "volcengine", "", Some(8765))
            .is_err()
    );
    Ok(())
}

#[test]
fn m2_m3_m4_l1_l2_l3_l4_matrix_preview_toml_and_catalog_guards() -> CoreResult<()> {
    // M-2: uppercase RESPONSES on BailianCoding, cross-CLI mismatches, multi-dot host, canonicalization.
    let guard_base = QuotaGuardInput {
        plan_scope: PlanScopeKind::BailianCoding,
        cli_target: "codex",
        base_url: "https://coding.dashscope.aliyuncs.com/v1",
        api_mode: "RESPONSES",
        auth_style: "bearer",
        api_key: "sk-sp-1234567890",
        env_key: "",
        model: "qwen3-coder-plus",
        known_allowlist: None,
        custom_headers: &[],
        plan_agreement_required: false,
    };
    assert!(matches!(
        evaluate_quota_guard(&guard_base),
        QuotaGuardVerdict::Block(_)
    ));

    let mut bad_auth = guard_base.clone();
    bad_auth.cli_target = "claude";
    bad_auth.base_url = "https://coding.dashscope.aliyuncs.com/apps/anthropic";
    bad_auth.api_mode = "anthropic";
    bad_auth.auth_style = "env_key";
    bad_auth.env_key = "MY_KEY";
    assert!(matches!(
        evaluate_quota_guard(&bad_auth),
        QuotaGuardVerdict::Block(_)
    ));

    let mut multi_dot = guard_base.clone();
    multi_dot.api_mode = "chat";
    multi_dot.base_url = "https://coding.dashscope.aliyuncs.com../v1";
    assert!(matches!(
        evaluate_quota_guard(&multi_dot),
        QuotaGuardVerdict::Block(_)
    ));

    assert_eq!(
        canonicalize_plan_base_url("https://ARK.CN-BEIJING.VOLCES.COM:443/API/CODING/")?,
        "https://ark.cn-beijing.volces.com/api/coding"
    );

    // M-3: DryRunPreview protocol_label derives from (cli_target, api_mode).
    let tmp = TempDirGuard::new("m3m4")?;
    let mut hermes = base_target("hermes", tmp.path().join("config.yaml"), None);
    hermes.api_mode = Some("ANTHROPIC_MESSAGES".into());
    let plan = plan_multi_cli_apply(&MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![hermes],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    })?;
    assert_eq!(plan.preview.entries[0].protocol_label, "Anthropic");
    assert_eq!(
        plan.preview.entries[0].normalized_base_url,
        "https://ark.cn-beijing.volces.com/api/coding"
    );

    // M-4: corrupt TOML error must never leak raw line containing sentinel secret.
    let toml_path = tmp.path().join("config.toml");
    fs::write(&toml_path, format!("bearer = \"{SENTINEL_SECRET}\n"))?;
    let err_msg = inspect_existing_cli_state("codex", &toml_path)
        .err()
        .map(|e| e.to_string())
        .unwrap_or_default();
    assert!(!err_msg.contains(SENTINEL_SECRET));

    // L-1: invalid Volc region rejected.
    let ring = new_ring();
    let cv = CredentialVault::new(&ring);
    cv.save_plan_credentials("volcengine", &Credentials::new("ak1", "sk1")?, Some("v1"))?;
    let volc_bad = CatalogFetchRequest {
        provider: "volcengine".into(),
        cli_id: "claude".into(),
        api_mode: "".into(),
        source_kind: "plan".into(),
        base_url: "https://ark.cn-beijing.volces.com/api/coding".into(),
        region: "BAD_REGION".into(),
        plan_scope: "coding_plan".into(),
        plan_account_id: Some("v1".into()),
        manual_api_key: String::new(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    let volc_out = fetch_hookup_models(
        &volc_bad,
        &MockTransport::from_responses(vec![]),
        &ring,
        &[],
        sample_time(),
    );
    assert!(volc_out.is_error);

    // L-2: MiMo sk- key returns pure-Chinese error.
    let mimo_sk = CatalogFetchRequest {
        provider: "xiaomi_mimo".into(),
        cli_id: "claude".into(),
        api_mode: "".into(),
        source_kind: "plan".into(),
        base_url: "https://token-plan-cn.xiaomimimo.com/anthropic".into(),
        region: "cn".into(),
        plan_scope: "token_plan".into(),
        plan_account_id: None,
        manual_api_key: "sk-payg-wrong".into(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    let secret_backend: &dyn SecretBackend = &ring;
    let mimo_out = fetch_hookup_models(
        &mimo_sk,
        &MockTransport::from_responses(vec![]),
        secret_backend,
        &[],
        sample_time(),
    );
    assert!(mimo_out.is_error);
    assert_eq!(
        mimo_out.notice,
        "已拦截：小米 MiMo 套餐须使用 tp-/ttp- 前缀密钥，不能混用按量 sk- 密钥"
    );

    // L-3: api.anthropic.com and api.deepseek.com allowed without allow_unofficial_manual.
    let ds_ep = resolve_catalog_endpoint("https://api.deepseek.com", "deepseek", "", None)?;
    assert!(ds_ep.is_official_remote_host);
    assert!(!ds_ep.is_official_for_provider);
    let ds_mock = MockTransport::from_responses(vec![Ok(HttpResponse::json(
        200,
        r#"{"data":[{"id":"deepseek-chat"}]}"#,
    ))]);
    let ds_req = CatalogFetchRequest {
        provider: "deepseek".into(),
        cli_id: "codex".into(),
        api_mode: "".into(),
        source_kind: "manual".into(),
        base_url: "https://api.deepseek.com".into(),
        region: "".into(),
        plan_scope: "".into(),
        plan_account_id: None,
        manual_api_key: "sk-ds-manual-1234".into(),
        running_proxy_port: None,
        allow_unofficial_manual: false,
    };
    let ds_out = fetch_hookup_models(&ds_req, &ds_mock, secret_backend, &[], sample_time());
    assert_eq!(ds_out.source, ModelListSource::LiveOnline);

    // L-4: uppercase /API/CODING resolves to lowercase /api/coding/v3/models.
    let upper_ep = resolve_catalog_endpoint(
        "https://ARK.CN-BEIJING.VOLCES.COM/API/CODING",
        "volcengine",
        "coding_plan",
        None,
    )?;
    assert_eq!(upper_ep.protocol, CatalogProtocol::VolcengineOpenApi);
    assert_eq!(
        upper_ep.models_url,
        "https://ARK.CN-BEIJING.VOLCES.COM/api/coding/v3/models"
    );
    Ok(())
}
