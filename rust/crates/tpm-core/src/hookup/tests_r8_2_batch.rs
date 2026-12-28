#![forbid(unsafe_code)]

//! Offline 5-CLI batch apply, strict reverse rollback, and undo pre-flight TOCTOU tests.

use std::fs;
use std::path::{Path, PathBuf};

use crate::error::{CoreError, CoreResult};
use crate::hookup::batch::{
    execute_multi_cli_apply, plan_multi_cli_apply, rollback_batch_journal, MultiCliApplyRequest,
    MultiCliTargetInput, BATCH_CLI_ORDER,
};
use crate::hookup::matrix::PlanScopeKind;
use crate::hookup::openclaw_cli::resolve_openclaw_paths;
use crate::providers::signing::sha256_hex;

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

fn build_five_cli_req(
    root: &Path,
) -> CoreResult<(
    MultiCliApplyRequest,
    PathBuf,
    PathBuf,
    PathBuf,
    PathBuf,
    PathBuf,
)> {
    let claude_path = root.join(".claude").join("settings.json");
    let codex_path = root.join(".codex").join("config.toml");
    let hermes_path = root.join(".hermes").join("config.yaml");
    let oc = resolve_openclaw_paths(None, None, None, root, "main")?;
    let opencode_path = root.join(".config").join("opencode").join("opencode.jsonc");

    if let Some(p) = claude_path.parent() {
        fs::create_dir_all(p)?;
    }
    if let Some(p) = opencode_path.parent() {
        fs::create_dir_all(p)?;
    }
    fs::write(
        &claude_path,
        "{\n  \"env\": { \"USER_KEEP\": \"1\" },\n  \"hooks\": {}\n}\n",
    )?;
    fs::write(
        &opencode_path,
        "// preserve jsonc\n{\n  \"theme\": \"dark\",\n  \"mcp\": { \"local\": {}, },\n}\n",
    )?;

    let mk = |cli: &'static str, path: &Path, oc_opt, mode: Option<&str>| MultiCliTargetInput {
        cli_target: cli,
        config_path: path.to_path_buf(),
        openclaw_paths: oc_opt,
        model: "ark-code-latest".to_string(),
        base_url: None,
        api_mode: mode.map(ToString::to_string),
        auth_style: None,
        api_key: SENTINEL_SECRET.to_string(),
        env_key: String::new(),
        reasoning_effort: String::new(),
        subagent_model: String::new(),
        auto_mode_model: String::new(),
        known_allowlist: None,
        custom_headers: Vec::new(),
    };

    // Intentionally shuffled order to verify strict BATCH_CLI_ORDER sorting.
    let oc_cfg = oc.config_path.clone();
    let req = MultiCliApplyRequest {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        region: "cn-beijing".to_string(),
        targets: vec![
            mk("opencode", &opencode_path, None, Some("openai-completions")),
            mk("hermes", &hermes_path, None, None),
            mk("openclaw", &oc_cfg, Some(oc), None),
            mk("codex", &codex_path, None, None),
            mk("claude", &claude_path, None, None),
        ],
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    Ok((
        req,
        claude_path,
        codex_path,
        hermes_path,
        oc_cfg,
        opencode_path,
    ))
}

fn assert_sanitized_zh_errors(errors: &[String]) {
    assert!(!errors.is_empty());
    for err in errors {
        for raw in [
            "validation error:",
            "I/O error:",
            "unsafe path rejected:",
            "lock timeout:",
            SENTINEL_SECRET,
        ] {
            assert!(!err.contains(raw), "leaked `{raw}` in `{err}`");
        }
    }
}

#[test]
fn five_cli_batch_apply_order_redaction_and_clean_undo() -> CoreResult<()> {
    assert_eq!(
        &BATCH_CLI_ORDER[..5],
        &["claude", "codex", "hermes", "openclaw", "opencode"]
    );
    let tmp = TempDirGuard::new("tpm-r8-2-batch-ok")?;
    let data_dir = tmp.path().join("data");
    let home = tmp.path().join("home");
    let (req, claude_p, codex_p, hermes_p, oc_p, opencode_p) = build_five_cli_req(&home)?;

    let orig_claude_digest = sha256_hex(&fs::read(&claude_p)?);
    let orig_opencode_bytes = fs::read(&opencode_p)?;
    let orig_opencode_digest = sha256_hex(&orig_opencode_bytes);

    let plan = plan_multi_cli_apply(&req)?;
    assert!(!format!("{plan:?}").contains(SENTINEL_SECRET));
    let planned_order: Vec<&str> = plan.preview.entries.iter().map(|e| e.cli_target).collect();
    assert_eq!(planned_order, &BATCH_CLI_ORDER[..5]);

    let report = execute_multi_cli_apply(&data_dir, &plan, 1_700_000_500.0);
    assert!(report.succeeded, "{report:?}");
    assert_eq!(
        report.applied_clis,
        vec!["claude", "codex", "hermes", "openclaw", "opencode"]
    );
    assert!(!format!("{report:?}").contains(SENTINEL_SECRET));
    assert!(
        claude_p.exists()
            && codex_p.exists()
            && hermes_p.exists()
            && oc_p.exists()
            && opencode_p.exists()
    );

    let journal = report
        .journal
        .ok_or_else(|| CoreError::Validation("missing journal".into()))?;
    assert!(!format!("{journal:?}").contains(SENTINEL_SECRET));

    let rb = rollback_batch_journal(&data_dir, &journal);
    assert!(rb.succeeded, "{rb:?}");
    assert_eq!(sha256_hex(&fs::read(&claude_p)?), orig_claude_digest);
    assert_eq!(fs::read(&opencode_p)?, orig_opencode_bytes);
    assert_eq!(sha256_hex(&fs::read(&opencode_p)?), orig_opencode_digest);
    assert!(!codex_p.exists());
    assert!(!hermes_p.exists());
    assert!(!oc_p.exists());
    Ok(())
}

#[test]
fn fifth_cli_opencode_failure_triggers_full_reverse_rollback() -> CoreResult<()> {
    let tmp = TempDirGuard::new("tpm-r8-2-batch-rb5")?;
    let data_dir = tmp.path().join("data");
    let home = tmp.path().join("home");
    let (req, claude_p, codex_p, hermes_p, oc_p, opencode_p) = build_five_cli_req(&home)?;

    let orig_claude_bytes = fs::read(&claude_p)?;
    let plan = plan_multi_cli_apply(&req)?;

    // Mutate 5th CLI (opencode) after planning to trigger TOCTOU CAS failure.
    let external_opencode = "// external edit\n{ \"theme\": \"light\" }\n";
    fs::write(&opencode_p, external_opencode)?;

    let report = execute_multi_cli_apply(&data_dir, &plan, 1_700_000_600.0);
    assert!(!report.succeeded);
    assert_eq!(report.failed_cli.as_deref(), Some("opencode"));
    assert_eq!(
        report.applied_clis,
        vec!["claude", "codex", "hermes", "openclaw"]
    );
    assert!(report.rolled_back);
    assert!(
        report.rollback_errors.is_empty(),
        "{:?}",
        report.rollback_errors
    );
    assert!(report.journal.is_none());
    if let Some(msg) = &report.error_message {
        assert!(!msg.contains(SENTINEL_SECRET));
        assert!(!msg.contains("validation error:"));
    }

    // All 4 prior CLIs restored verbatim; external opencode edit untouched.
    assert_eq!(fs::read(&claude_p)?, orig_claude_bytes);
    assert!(!codex_p.exists());
    assert!(!hermes_p.exists());
    assert!(!oc_p.exists());
    assert_eq!(fs::read_to_string(&opencode_p)?, external_opencode);
    Ok(())
}

#[test]
fn undo_preflight_leaves_zero_files_mutated_on_external_edit_or_corrupt_backup() -> CoreResult<()> {
    let cases = [
        "edit_entry_2_codex",
        "edit_entry_5_opencode",
        "corrupt_entry_1_backup",
    ];
    for case in cases {
        let tmp = TempDirGuard::new("tpm-r8-2-preflight")?;
        let data_dir = tmp.path().join("data");
        let home = tmp.path().join("home");
        let (req, claude_p, codex_p, hermes_p, oc_p, opencode_p) = build_five_cli_req(&home)?;
        let plan = plan_multi_cli_apply(&req)?;
        let report = execute_multi_cli_apply(&data_dir, &plan, 1_700_000_700.0);
        assert!(report.succeeded, "{case}: {report:?}");
        let journal = report
            .journal
            .ok_or_else(|| CoreError::Validation("missing journal".into()))?;

        match case {
            "edit_entry_2_codex" => fs::write(&codex_p, "# external edit\n")?,
            "edit_entry_5_opencode" => fs::write(&opencode_p, "{\"external\":true}\n")?,
            "corrupt_entry_1_backup" => {
                let bak = journal
                    .entries
                    .iter()
                    .find(|e| e.cli_target == "claude")
                    .and_then(|e| e.backup_path.as_ref())
                    .ok_or_else(|| CoreError::Validation("missing claude backup".into()))?;
                fs::write(bak, b"{\"corrupted\":true}")?;
            }
            _ => {}
        }

        let before = [
            fs::read(&claude_p)?,
            fs::read(&codex_p)?,
            fs::read(&hermes_p)?,
            fs::read(&oc_p)?,
            fs::read(&opencode_p)?,
        ];

        let rb = rollback_batch_journal(&data_dir, &journal);
        assert!(!rb.succeeded, "{case}: expected rejection");
        assert!(
            rb.restored_files.is_empty(),
            "{case}: {:?}",
            rb.restored_files
        );
        assert!(
            rb.removed_files.is_empty(),
            "{case}: {:?}",
            rb.removed_files
        );
        assert_sanitized_zh_errors(&rb.errors);

        let after = [
            fs::read(&claude_p)?,
            fs::read(&codex_p)?,
            fs::read(&hermes_p)?,
            fs::read(&oc_p)?,
            fs::read(&opencode_p)?,
        ];
        assert_eq!(
            before, after,
            "{case}: pre-flight mutated at least one file"
        );
    }
    Ok(())
}
