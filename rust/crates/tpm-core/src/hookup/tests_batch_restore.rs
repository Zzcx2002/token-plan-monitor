#![forbid(unsafe_code)]

//! Offline unit, TOCTOU, partial-failure rollback, concurrency, sentinel leak,
//! and surgical-fix tests for `diff_preview.rs`, `batch.rs`, `claude_restore.rs`,
//! `codex_cli.rs`, and `claude_code.rs`.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::thread;

use crate::error::{CoreError, CoreResult};
use crate::hookup::batch::{
    execute_multi_cli_apply, plan_multi_cli_apply, rollback_batch_journal, MultiCliApplyRequest,
    MultiCliTargetInput,
};
use crate::hookup::claude_code::{
    apply_claude_request, mark_onboarding_completed, ClaudeApplyRequest,
};
use crate::hookup::claude_restore::{restore_claude_managed_default, ClaudeManagedBaseline};
use crate::hookup::codex_cli::{normalize_codex_base_url, restore_codex_openai_default};
use crate::hookup::diff_preview::{mask_secret_for_display, redact_secret_in_text};
use crate::hookup::matrix::PlanScopeKind;
use crate::hookup::openclaw_cli::OpenClawPaths;
use crate::providers::signing::sha256_hex;

const SENTINEL_SECRET: &str = "ark-SENTINEL-SECRET-9999";

struct TempDirGuard(PathBuf);

impl TempDirGuard {
    fn new(tag: &str) -> CoreResult<Self> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-r80-br-{tag}-{}",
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

fn make_target(
    cli: &'static str,
    path: PathBuf,
    oc: Option<OpenClawPaths>,
    model: &str,
    api_key: &str,
) -> MultiCliTargetInput {
    MultiCliTargetInput {
        cli_target: cli,
        config_path: path,
        openclaw_paths: oc,
        model: model.to_string(),
        base_url: None,
        api_mode: None,
        auth_style: None,
        api_key: api_key.to_string(),
        env_key: String::new(),
        reasoning_effort: String::new(),
        subagent_model: String::new(),
        auto_mode_model: String::new(),
        known_allowlist: None,
        custom_headers: Vec::new(),
    }
}

#[test]
fn diff_preview_zero_writes_masking_and_sentinel_redaction() -> CoreResult<()> {
    let tmp = TempDirGuard::new("preview")?;
    let claude_path = tmp.path().join(".claude").join("settings.json");
    assert_eq!(mask_secret_for_display(""), "");
    assert_eq!(mask_secret_for_display("sk-12345"), "••••");
    assert_eq!(mask_secret_for_display("sk-a3123456789f2c"), "sk-a3•••9f2c");
    assert!(!mask_secret_for_display(SENTINEL_SECRET).contains("SENTINEL"));
    assert!(
        !redact_secret_in_text(&format!("err {SENTINEL_SECRET}"), &[SENTINEL_SECRET])
            .contains(SENTINEL_SECRET)
    );

    let req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![make_target(
            "claude",
            claude_path.clone(),
            None,
            "kimi-k2.5",
            SENTINEL_SECRET,
        )],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    let req_dbg = format!("{req:?}");
    assert!(!req_dbg.contains(SENTINEL_SECRET));
    let plan = plan_multi_cli_apply(&req)?;
    assert!(!claude_path.exists());
    let plan_dbg = format!("{plan:?}");
    assert!(!plan_dbg.contains(SENTINEL_SECRET));
    assert_eq!(plan.preview.entries[0].billing_attribution, "套餐抵扣");
    assert!(!plan.preview.entries[0].masked_key.contains("SENTINEL"));
    Ok(())
}

#[test]
fn batch_four_cli_apply_different_models_and_full_rollback() -> CoreResult<()> {
    let tmp = TempDirGuard::new("four-cli")?;
    let data_dir = tmp.path().join("data");
    let claude_path = tmp.path().join(".claude").join("settings.json");
    let codex_path = tmp.path().join(".codex").join("config.toml");
    let hermes_path = tmp.path().join("hermes").join("config.yaml");
    let oc = openclaw_paths(tmp.path());

    if let Some(p) = claude_path.parent() {
        fs::create_dir_all(p)?;
    }
    let init_claude = br#"{"env":{"USER_FLAG":"keep"},"hooks":{"pre":["echo ok"]}}"#;
    fs::write(&claude_path, init_claude)?;
    let init_claude_digest = sha256_hex(init_claude);

    let req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![
            make_target(
                "openclaw",
                oc.config_path.clone(),
                Some(oc.clone()),
                "minimax-m2.5",
                SENTINEL_SECRET,
            ),
            make_target(
                "hermes",
                hermes_path.clone(),
                None,
                "doubao-seed-code",
                SENTINEL_SECRET,
            ),
            make_target(
                "codex",
                codex_path.clone(),
                None,
                "glm-4.7",
                SENTINEL_SECRET,
            ),
            make_target(
                "claude",
                claude_path.clone(),
                None,
                "kimi-k2.5",
                SENTINEL_SECRET,
            ),
        ],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    let plan = plan_multi_cli_apply(&req)?;
    let report = execute_multi_cli_apply(&data_dir, &plan, 1_700_000_500.0);
    assert!(report.succeeded, "{report:?}");
    assert_eq!(
        report.applied_clis,
        vec!["claude", "codex", "hermes", "openclaw"]
    );

    let claude_text = fs::read_to_string(&claude_path)?;
    assert!(claude_text.contains("https://ark.cn-beijing.volces.com/api/coding"));
    assert!(claude_text.contains("kimi-k2.5"));
    assert!(claude_text.contains("USER_FLAG"));
    let codex_text = fs::read_to_string(&codex_path)?;
    assert!(codex_text.contains("https://ark.cn-beijing.volces.com/api/coding/v3"));
    assert!(codex_text.contains("glm-4.7"));
    let hermes_text = fs::read_to_string(&hermes_path)?;
    assert!(hermes_text.contains("doubao-seed-code"));
    let oc_text = fs::read_to_string(&oc.config_path)?;
    assert!(oc_text.contains("minimax-m2.5"));

    let journal = report
        .journal
        .ok_or_else(|| CoreError::Validation("missing journal".into()))?;
    assert!(!format!("{journal:?}").contains(SENTINEL_SECRET));

    let rb = rollback_batch_journal(&data_dir, &journal);
    assert!(rb.succeeded, "{rb:?}");
    assert_eq!(sha256_hex(&fs::read(&claude_path)?), init_claude_digest);
    assert!(!codex_path.exists());
    assert!(!hermes_path.exists());
    assert!(!oc.config_path.exists());
    Ok(())
}

#[test]
fn batch_rejects_corrupt_syntax_and_out_of_allowlist_and_rolls_back_toctou() -> CoreResult<()> {
    let tmp = TempDirGuard::new("toctou")?;
    let data_dir = tmp.path().join("data");
    let claude_path = tmp.path().join("settings.json");
    let codex_path = tmp.path().join("config.toml");
    let hermes_path = tmp.path().join("config.yaml");

    // Corrupt JSON, TOML, and YAML leave bytes unchanged.
    let corrupt = b"{not-json";
    fs::write(&claude_path, corrupt)?;
    let corrupt_digest = sha256_hex(corrupt);
    let corrupt_req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![make_target(
            "claude",
            claude_path.clone(),
            None,
            "kimi-k2.5",
            "ark-k",
        )],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    assert!(plan_multi_cli_apply(&corrupt_req).is_err());
    assert_eq!(sha256_hex(&fs::read(&claude_path)?), corrupt_digest);

    let corrupt_toml = b"model = [unclosed";
    fs::write(&codex_path, corrupt_toml)?;
    let corrupt_toml_digest = sha256_hex(corrupt_toml);
    let corrupt_toml_req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![make_target(
            "codex",
            codex_path.clone(),
            None,
            "glm-4.7",
            "ark-k",
        )],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    assert!(plan_multi_cli_apply(&corrupt_toml_req).is_err());
    assert_eq!(sha256_hex(&fs::read(&codex_path)?), corrupt_toml_digest);
    let _ = fs::remove_file(&codex_path);

    for bad_yaml in [
        b"providers: { inline: true }\n".as_slice(),
        b"[[[corrupt\n".as_slice(),
    ] {
        fs::write(&hermes_path, bad_yaml)?;
        let bad_yaml_digest = sha256_hex(bad_yaml);
        let bad_yaml_req = MultiCliApplyRequest {
            plan_scope: PlanScopeKind::VolcCodingPersonal,
            region: "cn-beijing".into(),
            targets: vec![make_target(
                "hermes",
                hermes_path.clone(),
                None,
                "doubao-seed-code",
                "ark-k",
            )],
            confirm_out_of_allowlist: false,
            plan_agreement_required: false,
        };
        assert!(plan_multi_cli_apply(&bad_yaml_req).is_err());
        assert_eq!(sha256_hex(&fs::read(&hermes_path)?), bad_yaml_digest);
    }

    // Out-of-allowlist requires explicit confirmation.
    fs::write(&claude_path, b"{}\n")?;
    let mut t_wl = make_target(
        "claude",
        claude_path.clone(),
        None,
        "custom-new-model",
        "ark-k",
    );
    t_wl.known_allowlist = Some(vec!["kimi-k2.5".into()]);
    let wl_req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![t_wl],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    assert!(plan_multi_cli_apply(&wl_req).is_err());
    let wl_req_ok = MultiCliApplyRequest {
        confirm_out_of_allowlist: true,
        ..wl_req
    };
    assert!(plan_multi_cli_apply(&wl_req_ok).is_ok());

    // Partial failure via TOCTOU triggers automatic reverse rollback for both modified & created files.
    let orig_claude = br#"{"env":{"KEEP":"1"}}"#;
    fs::write(&claude_path, orig_claude)?;
    let orig_claude_digest = sha256_hex(orig_claude);
    let orig_hermes = b"telemetry: false\n";
    fs::write(&hermes_path, orig_hermes)?;

    let batch_req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![
            make_target("claude", claude_path.clone(), None, "kimi-k2.5", "ark-k"),
            make_target("codex", codex_path.clone(), None, "glm-4.7", "ark-k"),
            make_target(
                "hermes",
                hermes_path.clone(),
                None,
                "doubao-seed-code",
                "ark-k",
            ),
        ],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    let plan = plan_multi_cli_apply(&batch_req)?;
    // External modification to hermes after plan and before execute.
    let external_hermes = b"telemetry: true\n";
    fs::write(&hermes_path, external_hermes)?;
    let report = execute_multi_cli_apply(&data_dir, &plan, 1_700_000_600.0);
    assert!(!report.succeeded);
    assert!(report.rolled_back);
    assert_eq!(report.failed_cli.as_deref(), Some("hermes"));
    assert_eq!(sha256_hex(&fs::read(&claude_path)?), orig_claude_digest);
    assert!(!codex_path.exists());
    assert_eq!(fs::read(&hermes_path)?, external_hermes);
    Ok(())
}

#[test]
fn batch_four_thread_concurrent_apply_zero_corruption() -> CoreResult<()> {
    let tmp = TempDirGuard::new("conc")?;
    let data_dir = Arc::new(tmp.path().join("data"));
    let claude_path = Arc::new(tmp.path().join("settings.json"));
    let codex_path = Arc::new(tmp.path().join("config.toml"));
    fs::write(claude_path.as_path(), b"{}\n")?;
    fs::write(codex_path.as_path(), b"")?;

    let mut handles = Vec::new();
    for i in 0..4 {
        let dd = Arc::clone(&data_dir);
        let cp = Arc::clone(&claude_path);
        let tp = Arc::clone(&codex_path);
        let model = format!("kimi-k2.{i}");
        handles.push(thread::spawn(move || -> CoreResult<()> {
            let req = MultiCliApplyRequest {
                plan_scope: PlanScopeKind::VolcCodingPersonal,
                region: "cn-beijing".into(),
                targets: vec![
                    make_target("claude", (*cp).clone(), None, &model, "ark-k"),
                    make_target("codex", (*tp).clone(), None, &model, "ark-k"),
                ],
                confirm_out_of_allowlist: false,
                plan_agreement_required: false,
            };
            if let Ok(plan) = plan_multi_cli_apply(&req) {
                let _ = execute_multi_cli_apply(&dd, &plan, 1_700_000_700.0 + f64::from(i));
            }
            Ok(())
        }));
    }
    for h in handles {
        h.join()
            .map_err(|_| CoreError::Validation("thread panicked".into()))??;
    }
    let _: serde_json::Value = serde_json::from_str(&fs::read_to_string(claude_path.as_path())?)?;
    let _: toml::Table = toml::from_str(&fs::read_to_string(codex_path.as_path())?)
        .map_err(|e| CoreError::Validation(e.to_string()))?;
    Ok(())
}

#[test]
fn codex_tpm_restore_and_volc_normalize_and_claude_three_way_restore() -> CoreResult<()> {
    let tmp = TempDirGuard::new("surgical")?;
    let data_dir = tmp.path().join("data");
    fs::create_dir_all(&data_dir)?;

    // Codex Volc /api/coding -> /api/coding/v3 normalization.
    let (norm, rewritten) =
        normalize_codex_base_url("https://ark.cn-beijing.volces.com/api/coding", "volcengine")?;
    assert_eq!(norm, "https://ark.cn-beijing.volces.com/api/coding/v3");
    assert!(rewritten.is_some());

    // Codex restore removes orphan model for `tpm-volcengine` without touching auth.json.
    let codex_dir = tmp.path().join(".codex");
    fs::create_dir_all(&codex_dir)?;
    let cfg = codex_dir.join("config.toml");
    let auth = codex_dir.join("auth.json");
    let auth_bytes = br#"{"auth_mode":"chatgpt","keep":true}"#;
    fs::write(&auth, auth_bytes)?;
    fs::write(
        &cfg,
        "model_provider = \"tpm-volcengine\"\nmodel = \"ark-code-latest\"\napproval_policy = \"on-request\"\n",
    )?;
    let res = restore_codex_openai_default(&data_dir, &cfg, 1_700_000_800.0, None)?;
    assert!(res.restored_default);
    assert!(res.model.is_empty());
    let after = fs::read_to_string(&cfg)?;
    assert!(!after.contains("model_provider"));
    assert!(!after.contains("ark-code-latest"));
    assert_eq!(fs::read(&auth)?, auth_bytes);

    // Claude empty key rejected.
    let claude_path = tmp.path().join(".claude").join("settings.json");
    let empty_req = ClaudeApplyRequest {
        provider: "volcengine".into(),
        base_url: "https://ark.cn-beijing.volces.com/api/coding".into(),
        model: "kimi-k2.5".into(),
        api_key: "   ".into(),
        rewritten_from: None,
        base_url_verified: true,
        auto_mode_model: String::new(),
        auto_mode_model_lightweight: true,
        subagent_model: String::new(),
    };
    assert!(apply_claude_request(&data_dir, &empty_req, &claude_path, 1.0, None).is_err());

    // Claude 3-way restore preserves hooks & unrelated env keys, idempotent when missing.
    let missing_res = restore_claude_managed_default(&data_dir, &claude_path, None, 1.0, None)?;
    assert!(!missing_res.changed && !claude_path.exists());

    fs::create_dir_all(tmp.path().join(".claude"))?;
    fs::write(
        &claude_path,
        r#"{"model":"old-user-model","hooks":{"PostToolUse":["lint"]},"env":{"USER_KEY":"keep","ANTHROPIC_MODEL":"old-user-model"}}"#,
    )?;
    let baseline_doc: serde_json::Map<String, serde_json::Value> =
        serde_json::from_str(&fs::read_to_string(&claude_path)?)?;
    let baseline = ClaudeManagedBaseline::capture(Some(&baseline_doc));
    let valid_req = ClaudeApplyRequest {
        api_key: "ark-demo".into(),
        ..empty_req
    };
    apply_claude_request(&data_dir, &valid_req, &claude_path, 10.0, None)?;
    let restored =
        restore_claude_managed_default(&data_dir, &claude_path, Some(&baseline), 20.0, None)?;
    assert!(restored.changed);
    let val: serde_json::Value = serde_json::from_str(&fs::read_to_string(&claude_path)?)?;
    assert_eq!(val["model"], "old-user-model");
    assert_eq!(val["hooks"]["PostToolUse"][0], "lint");
    assert_eq!(val["env"]["USER_KEY"], "keep");
    assert!(val["env"].get("ANTHROPIC_BASE_URL").is_none());
    assert!(val["env"].get("ANTHROPIC_AUTH_TOKEN").is_none());

    // Onboarding helper.
    let onb = tmp.path().join(".claude.json");
    assert!(mark_onboarding_completed(&data_dir, &onb, 30.0));
    let onb_val: serde_json::Value = serde_json::from_str(&fs::read_to_string(&onb)?)?;
    assert_eq!(onb_val["hasCompletedOnboarding"], true);
    Ok(())
}

#[test]
fn h_arch_1_l_arch_1_and_f2_batch_onboarding_mimo_id_and_pure_zh_syntax_err() -> CoreResult<()> {
    let tmp = TempDirGuard::new("r81b")?;
    let data_dir = tmp.path().join("data");
    let claude_path = tmp.path().join(".claude").join("settings.json");
    let claude_json = tmp.path().join(".claude.json");
    fs::write(
        &claude_json,
        r#"{"existingKey":"keep","projects":{"/a":1}}"#,
    )?;
    let req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".into(),
        targets: vec![make_target(
            "claude",
            claude_path.clone(),
            None,
            "kimi-k2.5",
            "ark-demo-key",
        )],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    let report = execute_multi_cli_apply(&data_dir, &plan_multi_cli_apply(&req)?, 40.0);
    assert!(report.succeeded, "{report:?}");
    let onb_val: serde_json::Value = serde_json::from_str(&fs::read_to_string(&claude_json)?)?;
    assert_eq!(onb_val["hasCompletedOnboarding"], true);
    assert_eq!(onb_val["existingKey"], "keep");
    assert_eq!(onb_val["projects"]["/a"], 1);

    // Corrupt .claude.json must not fail apply or overwrite existing bytes.
    fs::write(&claude_json, "{corrupt")?;
    let report2 = execute_multi_cli_apply(&data_dir, &plan_multi_cli_apply(&req)?, 50.0);
    assert!(report2.succeeded, "{report2:?}");
    assert_eq!(fs::read_to_string(&claude_json)?, "{corrupt");

    // L-ARCH-1: Codex MiMo batch writes `tpm-mimo` (not `tpm-xiaomi_mimo`).
    let codex_path = tmp.path().join(".codex").join("config.toml");
    let mimo_req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::MimoToken,
        region: "cn".into(),
        targets: vec![make_target(
            "codex",
            codex_path.clone(),
            None,
            "mimo-v2-pro",
            "tp-mimo-demo-1234",
        )],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    let mimo_rep = execute_multi_cli_apply(&data_dir, &plan_multi_cli_apply(&mimo_req)?, 60.0);
    assert!(mimo_rep.succeeded, "{mimo_rep:?}");
    let codex_text = fs::read_to_string(&codex_path)?;
    assert!(codex_text.contains(r#"model_provider = "tpm-mimo""#));
    assert!(codex_text.contains("[model_providers.tpm-mimo]"));
    assert!(!codex_text.contains("tpm-xiaomi_mimo"));

    // F-2: corrupt TOML/JSON errors must be pure Chinese without raw parser English/snake_case.
    let bad_toml = tmp.path().join("bad.toml");
    let bad_json = tmp.path().join("bad.json");
    fs::write(&bad_toml, "model = [unclosed\n")?;
    fs::write(&bad_json, "{invalid_json")?;
    let toml_err = crate::hookup::diff_preview::inspect_existing_cli_state("codex", &bad_toml)
        .err()
        .map(|e| e.to_user_zh())
        .unwrap_or_default();
    let json_err = crate::hookup::diff_preview::inspect_existing_cli_state("openclaw", &bad_json)
        .err()
        .map(|e| e.to_user_zh())
        .unwrap_or_default();
    let oc = openclaw_paths(tmp.path());
    if let Some(parent) = oc.config_path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(&oc.config_path, "{invalid_json")?;
    let oc_err = crate::hookup::openclaw_io::apply_openclaw_config_checked(
        &data_dir,
        &oc,
        &crate::hookup::openclaw_cli::OpenClawApplyRequest {
            provider: "volcengine".into(),
            provider_id: "tpm-volcengine".into(),
            provider_name: "火山方舟".into(),
            base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".into(),
            model: "kimi-k2.5".into(),
            api: "openai-completions".into(),
            auth_style: "api_key".into(),
            api_key: "ark-k".into(),
            env_key: String::new(),
            agent_id: "main".into(),
            rewritten_from: None,
            base_url_verified: true,
        },
        70.0,
        crate::hookup::openclaw_io::OpenClawExpectedVersions {
            config: None,
            auth_profiles: None,
            models: None,
        },
    )
    .err()
    .map(|e| e.to_user_zh())
    .unwrap_or_default();
    let codex_err = crate::hookup::codex_cli::patch_restore_openai_default("model = [unclosed")
        .err()
        .map(|e| e.to_user_zh())
        .unwrap_or_default();
    for msg in [&toml_err, &json_err, &oc_err, &codex_err] {
        assert!(!msg.is_empty() && !msg.contains('_'), "leaked `_`: {msg}");
        for bad in [
            "expected",
            "invalid",
            "line ",
            "column",
            "EOF",
            "parse",
            "validation error",
            "unsafe path",
            "lock timeout",
            "I/O error",
            "JSON error",
            "refusing symlink",
        ] {
            assert!(!msg.contains(bad), "leaked `{bad}` in {msg}");
        }
    }
    Ok(())
}
