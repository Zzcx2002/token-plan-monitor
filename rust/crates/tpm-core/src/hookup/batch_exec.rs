#![forbid(unsafe_code)]

//! Fixed-lock-order multi-CLI batch executor (`BATCH_CLI_ORDER`:
//! `claude -> codex -> hermes -> openclaw -> opencode -> kimi_code -> zcode -> minimax_code -> qwen_code`)
//! with `D-49` ZCode running-process guard, mandatory TOCTOU `expected_version` checks,
//! and strict full reverse rollback on failure.

use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::atomic_io::{
    acquire_external_config_lock, guard_safe_config_path, read_file_bounded, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::batch::{MultiCliApplyPlan, MultiCliApplyReport};
use crate::hookup::batch_rollback::{
    find_backup_for, reverse_rollback_snapshots, BatchRollbackEntry, BatchRollbackJournal,
    CapturedPreState, BATCH_LOCK_NAME,
};
use crate::hookup::claude_code::{
    apply_claude_request, mark_onboarding_completed, resolve_onboarding_path, ClaudeApplyRequest,
};
use crate::hookup::codex_cli::{apply_codex_request, CodexApplyRequest};
use crate::hookup::diff_preview::redact_secret_in_text;
use crate::hookup::hermes_cli::{apply_hermes_config, hermes_provider_slug, HermesApplyRequest};
use crate::hookup::kimi_cli::{apply_kimi_config, kimi_provider_id, KimiApplyRequest};
use crate::hookup::minimax_cli::{apply_minimax_config, minimax_provider_id, MiniMaxApplyRequest};
use crate::hookup::openclaw_cli::{openclaw_provider_id, OpenClawApplyRequest};
use crate::hookup::openclaw_io::{apply_openclaw_config_checked, OpenClawExpectedVersions};
use crate::hookup::opencode_cli::{
    apply_opencode_config, opencode_provider_id, OpenCodeApplyRequest,
};
use crate::hookup::qwen_cli::{apply_qwen_config, qwen_provider_id, QwenApplyRequest};
use crate::hookup::zcode_cli::{
    apply_zcode_config_with_probe, zcode_provider_id, ZCodeApplyRequest,
};
use crate::hookup::zcode_probe::{probe_zcode_running, ZCodeProbeResult, ZCODE_RUNNING_BLOCK_MSG};
use crate::providers::signing::sha256_hex;

fn claude_onboarding_path(settings_path: &Path) -> Option<PathBuf> {
    let parent = settings_path.parent()?;
    let home = if parent
        .file_name()
        .and_then(|s| s.to_str())
        .is_some_and(|n| n.eq_ignore_ascii_case(".claude"))
    {
        parent.parent()?
    } else {
        parent
    };
    Some(resolve_onboarding_path(home))
}

/// Execute a validated `MultiCliApplyPlan` in fixed 9-CLI order with mandatory TOCTOU
/// `expected_version` checks, `D-49` ZCode running-process guard, and reverse rollback.
#[inline(never)]
pub fn execute_multi_cli_apply(
    data_dir: &Path,
    plan: &MultiCliApplyPlan,
    now_secs: f64,
) -> MultiCliApplyReport {
    execute_multi_cli_apply_with_zcode_probe(data_dir, plan, now_secs, |p| {
        probe_zcode_running(Some(p))
    })
}

/// Execute a validated `MultiCliApplyPlan` with an injectable ZCode process probe (`D-49`).
#[inline(never)]
pub fn execute_multi_cli_apply_with_zcode_probe<F>(
    data_dir: &Path,
    plan: &MultiCliApplyPlan,
    now_secs: f64,
    zcode_probe: F,
) -> MultiCliApplyReport
where
    F: Fn(&Path) -> CoreResult<ZCodeProbeResult>,
{
    let _batch_lock = match acquire_external_config_lock(
        data_dir,
        &data_dir.join(BATCH_LOCK_NAME),
        Duration::from_secs(10),
    ) {
        Ok(guard) => guard,
        Err(err) => {
            return MultiCliApplyReport {
                succeeded: false,
                applied_clis: Vec::new(),
                failed_cli: None,
                error_message: Some(err.to_user_zh()),
                rolled_back: false,
                rollback_errors: Vec::new(),
                journal: None,
            };
        }
    };

    if let Some(z_target) = plan.targets.iter().find(|t| t.cli_target == "zcode") {
        let blocked = match zcode_probe(&z_target.config_path) {
            Ok(r) => r.running || r.lock_dir_present,
            Err(_) => true,
        };
        if blocked {
            return MultiCliApplyReport {
                succeeded: false,
                applied_clis: Vec::new(),
                failed_cli: Some("zcode".to_string()),
                error_message: Some(ZCODE_RUNNING_BLOCK_MSG.to_string()),
                rolled_back: false,
                rollback_errors: Vec::new(),
                journal: None,
            };
        }
    }

    let secrets: Vec<&str> = plan.targets.iter().map(|t| t.api_key.as_str()).collect();
    let mut applied_clis: Vec<String> = Vec::new();
    let mut snapshots: Vec<CapturedPreState> = Vec::new();
    let mut journal_entries: Vec<BatchRollbackEntry> = Vec::new();
    let mut claude_onboarding_target: Option<PathBuf> = None;

    for target in &plan.targets {
        let exp = Some(target.expected_version.as_str());
        let apply_res: CoreResult<(Vec<CapturedPreState>, Vec<BatchRollbackEntry>)> =
            match target.cli_target {
                "claude" => {
                    let req = ClaudeApplyRequest {
                        provider: target.provider.to_string(),
                        base_url: target.normalized_base_url.clone(),
                        model: target.model.clone(),
                        api_key: target.api_key.clone(),
                        rewritten_from: None,
                        base_url_verified: true,
                        auto_mode_model: target.auto_mode_model.clone(),
                        auto_mode_model_lightweight: true,
                        subagent_model: target.subagent_model.clone(),
                    };
                    apply_claude_request(data_dir, &req, &target.config_path, now_secs, exp)
                        .and_then(|r| {
                            record_single_file_apply(
                                target.cli_target,
                                &target.config_path,
                                &target.expected_version,
                                &r.written_digest,
                                r.backup_path,
                            )
                        })
                }
                "codex" => {
                    let req = CodexApplyRequest {
                        provider: target.provider.to_string(),
                        provider_id: match target.provider {
                            "xiaomi_mimo" => "tpm-mimo".to_string(),
                            other => format!("tpm-{other}"),
                        },
                        provider_name: target.provider_label.to_string(),
                        base_url: target.normalized_base_url.clone(),
                        model: target.model.clone(),
                        wire_api: target.api_mode.clone(),
                        auth_style: target.auth_style.clone(),
                        api_key: target.api_key.clone(),
                        env_key: target.env_key.clone(),
                        reasoning_effort: target.reasoning_effort.clone(),
                        rewritten_from: None,
                        base_url_verified: true,
                    };
                    apply_codex_request(data_dir, &target.config_path, &req, now_secs, exp)
                        .and_then(|r| {
                            record_single_file_apply(
                                target.cli_target,
                                &target.config_path,
                                &target.expected_version,
                                &r.written_digest,
                                r.backup_path,
                            )
                        })
                }
                "hermes" => {
                    let req = HermesApplyRequest {
                        provider: target.provider.to_string(),
                        slug: hermes_provider_slug(target.provider).to_string(),
                        provider_name: target.provider_label.to_string(),
                        base_url: target.normalized_base_url.clone(),
                        model: target.model.clone(),
                        api_mode: target.api_mode.clone(),
                        auth_style: target.auth_style.clone(),
                        api_key: target.api_key.clone(),
                        env_key: target.env_key.clone(),
                        reasoning_effort: target.reasoning_effort.clone(),
                        rewritten_from: None,
                        base_url_verified: true,
                    };
                    apply_hermes_config(data_dir, &target.config_path, &req, now_secs, exp)
                        .and_then(|r| {
                            record_single_file_apply(
                                target.cli_target,
                                &target.config_path,
                                &target.expected_version,
                                &r.written_digest,
                                r.backup_path,
                            )
                        })
                }
                "openclaw" => match &target.openclaw_paths {
                    Some(oc) => {
                        let req = OpenClawApplyRequest {
                            provider: target.provider.to_string(),
                            provider_id: openclaw_provider_id(target.provider).to_string(),
                            provider_name: target.provider_label.to_string(),
                            base_url: target.normalized_base_url.clone(),
                            model: target.model.clone(),
                            api: target.api_mode.clone(),
                            auth_style: target.auth_style.clone(),
                            api_key: target.api_key.clone(),
                            env_key: target.env_key.clone(),
                            agent_id: oc.agent_id.clone(),
                            rewritten_from: None,
                            base_url_verified: true,
                        };
                        let expected_oc = OpenClawExpectedVersions {
                            config: Some(&target.expected_version),
                            auth_profiles: target.expected_auth_version.as_deref(),
                            models: target.expected_models_version.as_deref(),
                        };
                        apply_openclaw_config_checked(data_dir, oc, &req, now_secs, expected_oc)
                            .map(|checked| {
                                let backups = checked.result.backup_paths;
                                let mut snaps = Vec::with_capacity(checked.snapshots.len());
                                let mut entries = Vec::with_capacity(checked.snapshots.len());
                                for fs in checked.snapshots {
                                    let existed_before = fs.raw_before.is_some();
                                    let changed =
                                        !existed_before || fs.pre_digest != fs.post_digest;
                                    if changed {
                                        let backup_path = find_backup_for(&backups, &fs.path);
                                        entries.push(BatchRollbackEntry {
                                            cli_target: target.cli_target.to_string(),
                                            file_path: fs.path.clone(),
                                            lock_path: oc.config_path.clone(),
                                            backup_path,
                                            existed_before,
                                            pre_write_digest: fs.pre_digest,
                                            post_write_digest: fs.post_digest,
                                        });
                                        snaps.push(CapturedPreState {
                                            path: fs.path,
                                            lock_path: oc.config_path.clone(),
                                            raw_before: fs.raw_before,
                                        });
                                    }
                                }
                                (snaps, entries)
                            })
                    }
                    None => Err(CoreError::Validation(
                        "缺少 OpenClaw 三文件路径".to_string(),
                    )),
                },
                "opencode" => {
                    let req = OpenCodeApplyRequest {
                        provider: target.provider.to_string(),
                        provider_id: opencode_provider_id(target.provider).to_string(),
                        provider_name: target.provider_label.to_string(),
                        base_url: target.normalized_base_url.clone(),
                        model: target.model.clone(),
                        api_mode: target.api_mode.clone(),
                        auth_style: target.auth_style.clone(),
                        api_key: target.api_key.clone(),
                        env_key: target.env_key.clone(),
                        rewritten_from: None,
                        base_url_verified: true,
                    };
                    apply_opencode_config(data_dir, &target.config_path, &req, now_secs, exp)
                        .and_then(|r| {
                            record_single_file_apply(
                                target.cli_target,
                                &target.config_path,
                                &target.expected_version,
                                &r.written_digest,
                                r.backup_path,
                            )
                        })
                }
                "kimi_code" => {
                    let req = KimiApplyRequest {
                        provider: target.provider.to_string(),
                        provider_id: kimi_provider_id(target.provider).to_string(),
                        provider_name: target.provider_label.to_string(),
                        base_url: target.normalized_base_url.clone(),
                        model: target.model.clone(),
                        api_mode: target.api_mode.clone(),
                        auth_style: target.auth_style.clone(),
                        api_key: target.api_key.clone(),
                        env_key: target.env_key.clone(),
                        max_context_size: None,
                        base_url_verified: true,
                    };
                    apply_kimi_config(data_dir, &target.config_path, &req, now_secs, exp).and_then(
                        |r| {
                            record_single_file_apply(
                                target.cli_target,
                                &target.config_path,
                                &target.expected_version,
                                &r.written_digest,
                                r.backup_path,
                            )
                        },
                    )
                }
                "zcode" => {
                    let req = ZCodeApplyRequest {
                        provider: target.provider.to_string(),
                        provider_id: zcode_provider_id(target.provider).to_string(),
                        provider_name: target.provider_label.to_string(),
                        base_url: target.normalized_base_url.clone(),
                        model: target.model.clone(),
                        api_mode: target.api_mode.clone(),
                        auth_style: target.auth_style.clone(),
                        api_key: target.api_key.clone(),
                        base_url_verified: true,
                    };
                    apply_zcode_config_with_probe(
                        data_dir,
                        &target.config_path,
                        &req,
                        now_secs,
                        exp,
                        || zcode_probe(&target.config_path),
                    )
                    .and_then(|r| {
                        record_single_file_apply(
                            target.cli_target,
                            &target.config_path,
                            &target.expected_version,
                            &r.written_digest,
                            r.backup_path,
                        )
                    })
                }
                "minimax_code" => {
                    let req = MiniMaxApplyRequest {
                        provider: target.provider.to_string(),
                        provider_id: minimax_provider_id(target.provider).to_string(),
                        provider_name: target.provider_label.to_string(),
                        base_url: target.normalized_base_url.clone(),
                        model: target.model.clone(),
                        api_mode: target.api_mode.clone(),
                        auth_style: target.auth_style.clone(),
                        api_key: target.api_key.clone(),
                        base_url_verified: true,
                    };
                    apply_minimax_config(data_dir, &target.config_path, &req, now_secs, exp)
                        .and_then(|r| {
                            record_single_file_apply(
                                target.cli_target,
                                &target.config_path,
                                &target.expected_version,
                                &r.written_digest,
                                r.backup_path,
                            )
                        })
                }
                "qwen_code" => {
                    let req = QwenApplyRequest {
                        provider: target.provider.to_string(),
                        provider_id: qwen_provider_id(target.provider).to_string(),
                        provider_name: target.provider_label.to_string(),
                        base_url: target.normalized_base_url.clone(),
                        model: target.model.clone(),
                        api_mode: target.api_mode.clone(),
                        auth_style: target.auth_style.clone(),
                        api_key: target.api_key.clone(),
                        env_key: target.env_key.clone(),
                        base_url_verified: true,
                    };
                    apply_qwen_config(data_dir, &target.config_path, &req, now_secs, exp).and_then(
                        |r| {
                            record_single_file_apply(
                                target.cli_target,
                                &target.config_path,
                                &target.expected_version,
                                &r.written_digest,
                                r.backup_path,
                            )
                        },
                    )
                }
                other => Err(CoreError::Validation(format!("未知的 CLI 目标：{other}"))),
            };

        match apply_res {
            Ok((snaps, entries)) => {
                snapshots.extend(snaps);
                journal_entries.extend(entries);
                if target.cli_target == "claude" {
                    claude_onboarding_target = claude_onboarding_path(&target.config_path);
                }
                applied_clis.push(target.cli_target.to_string());
            }
            Err(err) => {
                let rb_errors = reverse_rollback_snapshots(data_dir, &snapshots);
                return MultiCliApplyReport {
                    succeeded: false,
                    applied_clis,
                    failed_cli: Some(target.cli_target.to_string()),
                    error_message: Some(redact_secret_in_text(&err.to_user_zh(), &secrets)),
                    rolled_back: !snapshots.is_empty() && rb_errors.is_empty(),
                    rollback_errors: rb_errors,
                    journal: None,
                };
            }
        }
    }

    if let Some(ref onb_path) = claude_onboarding_target {
        let _ = mark_onboarding_completed(data_dir, onb_path, now_secs);
    }

    MultiCliApplyReport {
        succeeded: true,
        applied_clis,
        failed_cli: None,
        error_message: None,
        rolled_back: false,
        rollback_errors: Vec::new(),
        journal: Some(BatchRollbackJournal {
            plan_scope: plan.plan_scope,
            applied_at_secs: now_secs,
            entries: journal_entries,
        }),
    }
}

fn record_single_file_apply(
    cli_target: &str,
    path: &Path,
    pre_digest: &str,
    post_digest: &str,
    backup_path: Option<PathBuf>,
) -> CoreResult<(Vec<CapturedPreState>, Vec<BatchRollbackEntry>)> {
    let existed_before = !pre_digest.is_empty();
    let changed = !existed_before || pre_digest != post_digest;
    if !changed {
        return Ok((Vec::new(), Vec::new()));
    }
    let raw_before = if existed_before {
        let Some(ref bak) = backup_path else {
            return Err(CoreError::Validation(format!(
                "缺少 {} 的备份文件，无法构建回滚日志",
                path.display()
            )));
        };
        guard_safe_config_path(bak)?;
        let bytes = read_file_bounded(bak, MAX_CONFIG_FILE_BYTES)?;
        if sha256_hex(&bytes) != pre_digest {
            return Err(CoreError::Validation(format!(
                "备份 {} 校验摘要与写入前快照不一致",
                bak.display()
            )));
        }
        Some(bytes)
    } else {
        None
    };
    let entry = BatchRollbackEntry {
        cli_target: cli_target.to_string(),
        file_path: path.to_path_buf(),
        lock_path: path.to_path_buf(),
        backup_path,
        existed_before,
        pre_write_digest: pre_digest.to_string(),
        post_write_digest: post_digest.to_string(),
    };
    let snap = CapturedPreState {
        path: path.to_path_buf(),
        lock_path: path.to_path_buf(),
        raw_before,
    };
    Ok((vec![snap], vec![entry]))
}
