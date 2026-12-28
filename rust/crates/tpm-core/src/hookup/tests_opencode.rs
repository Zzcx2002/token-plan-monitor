#![forbid(unsafe_code)]

//! Offline unit tests for `opencode_cli.rs`, 5-CLI registry/matrix integration,
//! JSONC merge/backup/restore, fail-closed validation, and secret redaction.

use std::fs;
use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use crate::atomic_io::BACKUP_KEEP_COUNT;
use crate::error::{CoreError, CoreResult};
use crate::hookup::diff_preview::{
    build_dry_run_preview, inspect_existing_cli_state, PreviewEntryInput,
};
use crate::hookup::matrix::{
    evaluate_quota_guard, is_official_plan_host_for_provider, lookup_plan_cli_route,
    resolve_route_base_url, PlanScopeKind, QuotaGuardInput, QuotaGuardVerdict, PLAN_CLI_MATRIX,
};
use crate::hookup::opencode_cli::{
    apply_opencode_config, inspect_opencode_document, normalize_opencode_base_url,
    opencode_npm_for_mode, opencode_provider_id, parse_opencode_document, plan_opencode_patch,
    resolve_opencode_config_path, restore_opencode_default, OpenCodeApplyRequest,
    OPENCODE_NPM_COMPATIBLE, OPENCODE_NPM_OPENAI, OPENCODE_SCHEMA_URL,
};
use crate::hookup::targets::{
    get_hookup_target, GENERIC_HOOKUP_TARGET_IDS, HOOKUP_TARGETS, HOOKUP_TARGET_ORDER,
};
use crate::hookup::url_util::{is_exact_official_remote_host, split_url};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

const SENTINEL_SECRET: &str = "ark-SENTINEL-SECRET-9999";

struct TempDirGuard(PathBuf);

impl TempDirGuard {
    fn new(prefix: &str) -> CoreResult<Self> {
        let dir = std::env::temp_dir().join(format!("{prefix}-{}", uuid::Uuid::new_v4().simple()));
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

fn sample_req(provider: &str, base_url: &str, model: &str) -> OpenCodeApplyRequest {
    OpenCodeApplyRequest {
        provider: provider.to_string(),
        provider_id: opencode_provider_id(provider).to_string(),
        provider_name: "火山方舟".to_string(),
        base_url: base_url.to_string(),
        model: model.to_string(),
        api_mode: "openai-completions".to_string(),
        auth_style: "api_key".to_string(),
        api_key: SENTINEL_SECRET.to_string(),
        env_key: String::new(),
        rewritten_from: None,
        base_url_verified: true,
    }
}

#[test]
fn resolve_path_precedence_jsonc_fallback_and_fail_closed_targets() -> CoreResult<()> {
    let tmp = TempDirGuard::new("tpm-oc-path")?;
    let home = tmp.path().join("home");
    let xdg = tmp.path().join("xdg");
    let custom = tmp.path().join("custom").join("my-opencode.jsonc");
    let default_dir = home.join(".config").join("opencode");
    let xdg_dir = xdg.join("opencode");
    fs::create_dir_all(&default_dir)?;
    fs::create_dir_all(&xdg_dir)?;

    // Default fallback when nothing exists.
    assert_eq!(
        resolve_opencode_config_path(None, None, &home),
        default_dir.join("opencode.json")
    );
    // Tilde expansion for both env vars.
    assert_eq!(
        resolve_opencode_config_path(Some("~/alt/oc.jsonc"), Some("~/xdg"), &home),
        home.join("alt").join("oc.jsonc")
    );
    assert_eq!(
        resolve_opencode_config_path(None, Some("~/myxdg"), &home),
        home.join("myxdg").join("opencode").join("opencode.json")
    );
    // Explicit OPENCODE_CONFIG beats XDG_CONFIG_HOME.
    let custom_str = custom.to_string_lossy().into_owned();
    let xdg_str = xdg.to_string_lossy().into_owned();
    assert_eq!(
        resolve_opencode_config_path(Some(&custom_str), Some(&xdg_str), &home),
        custom
    );
    // Fallback to existing safe opencode.jsonc when opencode.json is absent.
    let jsonc = xdg_dir.join("opencode.jsonc");
    fs::write(&jsonc, "{ // comment\n }\n")?;
    assert_eq!(
        resolve_opencode_config_path(None, Some(&xdg_str), &home),
        jsonc
    );
    // Prefer opencode.json when both exist.
    let json = xdg_dir.join("opencode.json");
    fs::write(&json, "{}\n")?;
    assert_eq!(
        resolve_opencode_config_path(None, Some(&xdg_str), &home),
        json
    );

    // Fail closed on existing directory, trailing slash, empty path, and root path.
    let data_dir = tmp.path().join("data");
    let req = sample_req(
        PROVIDER_VOLCENGINE,
        "https://ark.cn-beijing.volces.com/api/coding/v3",
        "ark-code-latest",
    );
    for bad in [
        xdg_dir.as_path(),
        Path::new(""),
        Path::new("/"),
        Path::new("dir/"),
    ] {
        let err_apply = apply_opencode_config(&data_dir, bad, &req, 1_700_000_000.0, None);
        assert!(err_apply.is_err(), "apply should reject {bad:?}");
        let err_restore = restore_opencode_default(&data_dir, bad, 1_700_000_001.0, None);
        assert!(err_restore.is_err(), "restore should reject {bad:?}");
        let err_inspect = inspect_existing_cli_state("opencode", bad);
        assert!(err_inspect.is_err(), "inspect should reject {bad:?}");
    }
    Ok(())
}

#[test]
fn jsonc_merge_preserves_unmanaged_fields_and_rotates_five_backups() -> CoreResult<()> {
    let tmp = TempDirGuard::new("tpm-oc-merge")?;
    let data_dir = tmp.path().join("data");
    let cfg_path = tmp.path().join("opencode.jsonc");
    let raw_jsonc = concat!(
        "// top comment\n",
        "{\n",
        "  /* block comment */\n",
        "  \"mcp\": { \"fs\": { \"type\": \"local\", }, },\n",
        "  \"permission\": { \"bash\": \"ask\" },\n",
        "  \"agent\": { \"build\": { \"mode\": \"primary\" } },\n",
        "  \"tools\": { \"read\": true },\n",
        "  \"instructions\": [\"AGENTS.md\"],\n",
        "  \"theme\": \"dark\",\n",
        "  \"keybinds\": { \"submit\": \"enter\" },\n",
        "  \"small_model\": \"openai/gpt-4o-mini\",\n",
        "  \"provider\": {\n",
        "    \"anthropic\": { \"options\": { \"apiKey\": \"keep-me\" } },\n",
        "    \"tpm-volcengine\": {\n",
        "      \"options\": { \"timeout\": 30000 },\n",
        "      \"models\": { \"legacy-model\": { \"name\": \"Legacy\" } }\n",
        "    }\n",
        "  },\n",
        "}\n",
    );
    fs::write(&cfg_path, raw_jsonc)?;

    let req = sample_req(
        PROVIDER_VOLCENGINE,
        "https://ark.cn-beijing.volces.com/api/coding/v3/chat/completions",
        "ark-code-latest",
    );
    let (norm_url, rewritten) = normalize_opencode_base_url(&req.base_url, &req.provider)?;
    assert_eq!(norm_url, "https://ark.cn-beijing.volces.com/api/coding/v3");
    assert!(rewritten.is_some());
    let mut norm_req = req.clone();
    norm_req.base_url = norm_url;

    let res = apply_opencode_config(&data_dir, &cfg_path, &norm_req, 1_700_000_100.0, None)?;
    assert!(!res.created);
    assert_eq!(res.npm_package, OPENCODE_NPM_COMPATIBLE);
    let bak = res
        .backup_path
        .ok_or_else(|| CoreError::Validation("expected backup".into()))?;
    assert_eq!(fs::read_to_string(&bak)?, raw_jsonc);

    let written_text = fs::read_to_string(&cfg_path)?;
    let parsed: Value = serde_json::from_str(&written_text)?;
    assert_eq!(parsed["$schema"], OPENCODE_SCHEMA_URL);
    assert_eq!(parsed["model"], "tpm-volcengine/ark-code-latest");
    assert_eq!(
        parsed["provider"]["tpm-volcengine"]["npm"],
        OPENCODE_NPM_COMPATIBLE
    );
    assert_eq!(
        parsed["provider"]["tpm-volcengine"]["options"]["baseURL"],
        "https://ark.cn-beijing.volces.com/api/coding/v3"
    );
    assert_eq!(
        parsed["provider"]["tpm-volcengine"]["options"]["apiKey"],
        SENTINEL_SECRET
    );
    assert_eq!(
        parsed["provider"]["tpm-volcengine"]["options"]["timeout"],
        30000
    );
    assert_eq!(
        parsed["provider"]["tpm-volcengine"]["models"]["legacy-model"]["name"],
        "Legacy"
    );
    assert_eq!(
        parsed["provider"]["tpm-volcengine"]["models"]["ark-code-latest"]["name"],
        "ark-code-latest"
    );
    assert_eq!(
        parsed["provider"]["anthropic"]["options"]["apiKey"],
        "keep-me"
    );
    for k in [
        "mcp",
        "permission",
        "agent",
        "tools",
        "instructions",
        "theme",
        "keybinds",
        "small_model",
    ] {
        assert!(parsed.get(k).is_some(), "missing preserved key {k}");
    }

    // Existing custom $schema must be preserved verbatim.
    let mut custom_doc = parsed
        .as_object()
        .cloned()
        .ok_or_else(|| CoreError::Validation("expected object".into()))?;
    custom_doc.insert(
        "$schema".to_string(),
        Value::String("https://example.invalid/custom-schema.json".to_string()),
    );
    let patched = plan_opencode_patch(Some(&custom_doc), &norm_req)?;
    assert_eq!(
        patched["$schema"],
        "https://example.invalid/custom-schema.json"
    );

    // Inspect reads split model and baseURL.
    let snap = inspect_existing_cli_state("opencode", &cfg_path)?;
    assert_eq!(snap.old_model.as_deref(), Some("ark-code-latest"));
    assert_eq!(
        snap.old_base_url.as_deref(),
        Some("https://ark.cn-beijing.volces.com/api/coding/v3")
    );

    // Rotate 6 more writes -> retain at most BACKUP_KEEP_COUNT (5) backup files.
    for i in 1..=6u32 {
        let mut r = norm_req.clone();
        r.model = format!("ark-code-v{i}");
        let _ = apply_opencode_config(
            &data_dir,
            &cfg_path,
            &r,
            1_700_000_200.0 + f64::from(i),
            None,
        )?;
    }
    let bak_count = fs::read_dir(tmp.path())?
        .filter_map(Result::ok)
        .filter(|e| {
            e.file_name()
                .to_str()
                .is_some_and(|n| n.starts_with("opencode.jsonc.bak."))
        })
        .count();
    assert_eq!(bak_count, BACKUP_KEEP_COUNT);
    Ok(())
}

#[test]
fn non_object_shapes_fail_closed_with_opencode_zh_error() -> CoreResult<()> {
    let req = sample_req(
        PROVIDER_VOLCENGINE,
        "https://ark.cn-beijing.volces.com/api/coding/v3",
        "ark-code-latest",
    );
    for bad_root in ["[]", "\"str\"", "42", "null"] {
        let err = parse_opencode_document(bad_root);
        let msg = err
            .err()
            .ok_or_else(|| CoreError::Validation(format!("expected err for {bad_root}")))?
            .to_user_zh();
        assert!(msg.contains("OpenCode 配置文件"), "{msg}");
        assert!(!msg.contains("settings.json"), "{msg}");
    }
    let bad_docs = [
        json!({ "provider": [] }),
        json!({ "provider": { "tpm-volcengine": "bad" } }),
        json!({ "provider": { "tpm-volcengine": { "options": [] } } }),
        json!({ "provider": { "tpm-volcengine": { "models": 123 } } }),
        json!({ "provider": { "tpm-volcengine": { "models": { "ark-code-latest": true } } } }),
    ];
    for val in bad_docs {
        let map = val
            .as_object()
            .ok_or_else(|| CoreError::Validation("expected object fixture".into()))?;
        let msg = plan_opencode_patch(Some(map), &req)
            .err()
            .ok_or_else(|| CoreError::Validation("expected patch rejection".into()))?
            .to_user_zh();
        assert!(msg.contains("OpenCode 配置文件"), "{msg}");
        assert!(!msg.contains("settings.json"), "{msg}");
    }
    assert!(inspect_opencode_document(r#"{"provider":"bad"}"#).is_err());
    Ok(())
}

#[test]
fn five_cli_registry_matrix_modes_auth_and_d38_guards() -> CoreResult<()> {
    assert_eq!(HOOKUP_TARGETS.len(), 9);
    assert!(HOOKUP_TARGET_ORDER.starts_with(&["claude", "codex", "hermes", "openclaw", "opencode"]));
    assert!(GENERIC_HOOKUP_TARGET_IDS.contains(&"opencode"));
    assert_eq!(PLAN_CLI_MATRIX.len(), 63);

    let spec = get_hookup_target("opencode")?;
    assert_eq!(
        spec.managed_provider_id(PROVIDER_VOLCENGINE),
        "tpm-volcengine"
    );
    assert_eq!(spec.managed_provider_id(PROVIDER_BAILIAN), "tpm-bailian");
    assert_eq!(spec.managed_provider_id(PROVIDER_XIAOMI_MIMO), "tpm-mimo");
    assert_eq!(spec.default_api_mode, "openai-completions");
    assert_eq!(spec.default_auth_style, "api_key");

    for &scope in PlanScopeKind::ALL {
        let route = lookup_plan_cli_route(scope, "opencode").ok_or_else(|| {
            CoreError::Validation(format!("missing opencode route for {scope:?}"))
        })?;
        let url = resolve_route_base_url(route, "")?;
        let parsed = split_url(&url).map_err(CoreError::Validation)?;
        let host = parsed.hostname.as_deref().unwrap_or("");
        assert!(is_official_plan_host_for_provider(scope.provider(), host));
        assert!(is_exact_official_remote_host(&parsed));
    }

    assert_eq!(
        opencode_npm_for_mode("openai-completions")?,
        OPENCODE_NPM_COMPATIBLE
    );
    assert_eq!(
        opencode_npm_for_mode("openai-responses")?,
        OPENCODE_NPM_OPENAI
    );
    assert!(opencode_npm_for_mode("anthropic-messages").is_err());
    assert!(opencode_npm_for_mode("@ai-sdk/anthropic").is_err());

    let mk_guard = |scope, url, mode, auth, key, env_key, model| QuotaGuardInput {
        plan_scope: scope,
        cli_target: "opencode",
        base_url: url,
        api_mode: mode,
        auth_style: auth,
        api_key: key,
        env_key,
        model,
        known_allowlist: None,
        custom_headers: &[],
        plan_agreement_required: false,
    };
    let volc_url = "https://ark.cn-beijing.volces.com/api/coding/v3";
    assert!(matches!(
        evaluate_quota_guard(&mk_guard(
            PlanScopeKind::VolcCodingPersonal,
            volc_url,
            "openai-responses",
            "api_key",
            SENTINEL_SECRET,
            "",
            "ark-code-latest",
        )),
        QuotaGuardVerdict::Allow { .. }
    ));
    // BailianCoding blocks Responses.
    assert!(matches!(
        evaluate_quota_guard(&mk_guard(
            PlanScopeKind::BailianCoding,
            "https://coding.dashscope.aliyuncs.com/v1",
            "openai-responses",
            "api_key",
            "sk-sp-test123",
            "",
            "qwen3-coder-plus",
        )),
        QuotaGuardVerdict::Block(_)
    ));
    // @ai-sdk/anthropic and anthropic-messages blocked.
    for bad_mode in ["anthropic-messages", "@ai-sdk/anthropic"] {
        assert!(matches!(
            evaluate_quota_guard(&mk_guard(
                PlanScopeKind::VolcCodingPersonal,
                volc_url,
                bad_mode,
                "api_key",
                SENTINEL_SECRET,
                "",
                "ark-code-latest",
            )),
            QuotaGuardVerdict::Block(_)
        ));
    }
    // D-38 hard blocks: PAYG, local proxy, auto, ep-*, non sk-sp-, MiMo sk-.
    let blocked_cases = [
        mk_guard(
            PlanScopeKind::VolcCodingPersonal,
            "https://ark.cn-beijing.volces.com/api/v3",
            "",
            "",
            SENTINEL_SECRET,
            "",
            "ark-code-latest",
        ),
        mk_guard(
            PlanScopeKind::VolcCodingPersonal,
            "http://127.0.0.1:8787/p/acct/v1",
            "",
            "",
            SENTINEL_SECRET,
            "",
            "ark-code-latest",
        ),
        mk_guard(
            PlanScopeKind::VolcCodingPersonal,
            volc_url,
            "",
            "",
            SENTINEL_SECRET,
            "",
            "auto",
        ),
        mk_guard(
            PlanScopeKind::VolcCodingPersonal,
            volc_url,
            "",
            "",
            SENTINEL_SECRET,
            "",
            "ep-123456",
        ),
        mk_guard(
            PlanScopeKind::BailianCoding,
            "https://coding.dashscope.aliyuncs.com/v1",
            "",
            "",
            "sk-wrong-prefix",
            "",
            "qwen3-coder-plus",
        ),
        mk_guard(
            PlanScopeKind::MimoToken,
            "https://token-plan-cn.xiaomimimo.com/v1",
            "",
            "",
            "sk-wrong-prefix",
            "",
            "mimo-v2.6-pro",
        ),
        mk_guard(
            PlanScopeKind::VolcCodingPersonal,
            volc_url,
            "",
            "env_key",
            "",
            "BAD-KEY!",
            "ark-code-latest",
        ),
    ];
    for case in &blocked_cases {
        let verdict = evaluate_quota_guard(case);
        assert!(
            matches!(verdict, QuotaGuardVerdict::Block(_)),
            "{verdict:?}"
        );
        assert!(!format!("{verdict:?}").contains(SENTINEL_SECRET));
    }

    // env_key writes "{env:ARK_API_KEY}" cleanly.
    let mut env_req = sample_req(PROVIDER_VOLCENGINE, volc_url, "ark-code-latest");
    env_req.auth_style = "env_key".to_string();
    env_req.api_key.clear();
    env_req.env_key = "ARK_API_KEY".to_string();
    env_req.api_mode = "openai-responses".to_string();
    let doc = plan_opencode_patch(None, &env_req)?;
    assert_eq!(
        doc["provider"]["tpm-volcengine"]["npm"],
        OPENCODE_NPM_OPENAI
    );
    assert_eq!(
        doc["provider"]["tpm-volcengine"]["options"]["apiKey"],
        "{env:ARK_API_KEY}"
    );
    let mut bad_env = env_req.clone();
    bad_env.env_key = "1INVALID".to_string();
    assert!(plan_opencode_patch(None, &bad_env).is_err());
    Ok(())
}

#[test]
fn toctou_restore_scope_and_secret_redaction() -> CoreResult<()> {
    let tmp = TempDirGuard::new("tpm-oc-restore")?;
    let data_dir = tmp.path().join("data");
    let cfg_path = tmp.path().join("opencode.json");

    // Restoring missing file is a safe no-op.
    let missing_rb = restore_opencode_default(&data_dir, &cfg_path, 1_700_000_000.0, None)?;
    assert!(missing_rb.restored_default && missing_rb.written_digest.is_empty());

    let req = sample_req(
        PROVIDER_VOLCENGINE,
        "https://ark.cn-beijing.volces.com/api/coding/v3",
        "ark-code-latest",
    );
    // Sentinel secret must never leak into Debug or preview.
    assert!(!format!("{req:?}").contains(SENTINEL_SECRET));
    let res = apply_opencode_config(&data_dir, &cfg_path, &req, 1_700_000_010.0, Some(""))?;
    assert!(res.created);
    assert!(!format!("{res:?}").contains(SENTINEL_SECRET));

    let snap = inspect_existing_cli_state("opencode", &cfg_path)?;
    let verdict = QuotaGuardVerdict::Allow {
        tier: crate::hookup::matrix::ComplianceTier::GreenOfficialDirect,
        notices: Vec::new(),
    };
    let preview = build_dry_run_preview(
        PlanScopeKind::VolcCodingPersonal,
        &[PreviewEntryInput {
            cli_target: "opencode",
            resolved_path: &cfg_path,
            snapshot: &snap,
            normalized_base_url: &req.base_url,
            api_mode: &req.api_mode,
            new_model: &req.model,
            api_key: SENTINEL_SECRET,
            verdict: &verdict,
        }],
    )?;
    assert!(!format!("{preview:?}").contains(SENTINEL_SECRET));

    // Stale expected_version rejected on apply & restore.
    assert!(
        apply_opencode_config(&data_dir, &cfg_path, &req, 1_700_000_020.0, Some("stale")).is_err()
    );
    assert!(
        restore_opencode_default(&data_dir, &cfg_path, 1_700_000_020.0, Some("stale")).is_err()
    );

    // Restore removes only tpm-* providers and tpm-*/... model.
    let mut doc: Value = serde_json::from_str(&fs::read_to_string(&cfg_path)?)?;
    doc["provider"]["openai"] = json!({ "options": { "apiKey": "keep-openai" } });
    doc["provider"]["tpm-bailian"] = json!({ "options": { "apiKey": "remove-me" } });
    let raw = serde_json::to_string_pretty(&doc)?;
    fs::write(&cfg_path, &raw)?;
    let v = sha256_hex(raw.as_bytes());
    let restored = restore_opencode_default(&data_dir, &cfg_path, 1_700_000_030.0, Some(&v))?;
    assert!(restored.restored_default && restored.backup_path.is_some());
    let after: Value = serde_json::from_str(&fs::read_to_string(&cfg_path)?)?;
    assert!(after.get("model").is_none());
    assert!(after["provider"].get("tpm-volcengine").is_none());
    assert!(after["provider"].get("tpm-bailian").is_none());
    assert_eq!(
        after["provider"]["openai"]["options"]["apiKey"],
        "keep-openai"
    );

    // Preserve unmanaged "openai/gpt-4o" and "tpm-noslash".
    for keep_model in ["openai/gpt-4o", "tpm-noslash"] {
        let content = serde_json::to_string(&json!({
            "model": keep_model,
            "provider": { "tpm-volcengine": {} }
        }))?;
        fs::write(&cfg_path, &content)?;
        let _ = restore_opencode_default(&data_dir, &cfg_path, 1_700_000_040.0, None)?;
        let checked: Value = serde_json::from_str(&fs::read_to_string(&cfg_path)?)?;
        assert_eq!(checked["model"], keep_model);
        assert!(checked["provider"].get("tpm-volcengine").is_none());
    }
    Ok(())
}
