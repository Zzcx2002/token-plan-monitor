#![forbid(unsafe_code)]

//! Multi-CLI atomic batch planner and fixed-lock-order executor with automatic
//! reverse rollback on partial failure.

use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::atomic_io::{
    acquire_external_config_lock, guard_safe_config_path, read_file_bounded, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::batch_rollback::{
    find_backup_for, reverse_rollback_snapshots, CapturedPreState, BATCH_LOCK_NAME,
};
pub use crate::hookup::batch_rollback::{
    rollback_batch_journal, BatchRollbackEntry, BatchRollbackJournal, BatchRollbackReport,
};
use crate::hookup::claude_code::{
    apply_claude_request, mark_onboarding_completed, resolve_onboarding_path, ClaudeApplyRequest,
};
use crate::hookup::codex_cli::{apply_codex_request, CodexApplyRequest};
use crate::hookup::diff_preview::{
    build_dry_run_preview, inspect_existing_cli_state, inspect_optional_json_object,
    redact_secret_in_text, DryRunPreview, PreviewEntryInput,
};
use crate::hookup::hermes_cli::{apply_hermes_config, hermes_provider_slug, HermesApplyRequest};
use crate::hookup::matrix::{
    canonicalize_plan_base_url, evaluate_quota_guard, lookup_plan_cli_route,
    resolve_route_base_url_for_mode, PlanScopeKind, QuotaGuardInput, QuotaGuardVerdict,
};
use crate::hookup::openclaw_cli::{openclaw_provider_id, OpenClawApplyRequest, OpenClawPaths};
use crate::hookup::openclaw_io::{apply_openclaw_config_checked, OpenClawExpectedVersions};
use crate::providers::get_provider;
use crate::providers::signing::sha256_hex;

/// Fixed total lock/execution order preventing cross-CLI deadlocks.
pub const BATCH_CLI_ORDER: &[&str] = &["claude", "codex", "hermes", "openclaw"];

#[derive(Clone)]
pub struct MultiCliTargetInput {
    pub cli_target: &'static str,
    pub config_path: PathBuf,
    pub openclaw_paths: Option<OpenClawPaths>,
    pub model: String,
    pub base_url: Option<String>,
    pub api_mode: Option<String>,
    pub auth_style: Option<String>,
    pub api_key: String,
    pub env_key: String,
    pub reasoning_effort: String,
    pub subagent_model: String,
    pub auto_mode_model: String,
    pub known_allowlist: Option<Vec<String>>,
    pub custom_headers: Vec<(String, String)>,
}

impl std::fmt::Debug for MultiCliTargetInput {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("MultiCliTargetInput")
            .field("cli_target", &self.cli_target)
            .field("config_path", &self.config_path)
            .field("model", &self.model)
            .field("api_mode", &self.api_mode)
            .field("api_key", &"<redacted>")
            .finish()
    }
}

#[derive(Clone)]
pub struct MultiCliApplyRequest {
    pub plan_scope: PlanScopeKind,
    pub region: String,
    pub targets: Vec<MultiCliTargetInput>,
    pub confirm_out_of_allowlist: bool,
    pub plan_agreement_required: bool,
}

impl std::fmt::Debug for MultiCliApplyRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("MultiCliApplyRequest")
            .field("plan_scope", &self.plan_scope)
            .field("region", &self.region)
            .field("targets", &self.targets)
            .field("confirm_out_of_allowlist", &self.confirm_out_of_allowlist)
            .field("plan_agreement_required", &self.plan_agreement_required)
            .finish()
    }
}

#[derive(Clone)]
struct PlannedTargetWrite {
    cli_target: &'static str,
    config_path: PathBuf,
    openclaw_paths: Option<OpenClawPaths>,
    expected_version: String,
    expected_auth_version: Option<String>,
    expected_models_version: Option<String>,
    provider: &'static str,
    provider_label: &'static str,
    normalized_base_url: String,
    model: String,
    api_mode: String,
    auth_style: String,
    api_key: String,
    env_key: String,
    reasoning_effort: String,
    subagent_model: String,
    auto_mode_model: String,
}

impl std::fmt::Debug for PlannedTargetWrite {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("PlannedTargetWrite")
            .field("cli_target", &self.cli_target)
            .field("config_path", &self.config_path)
            .field("normalized_base_url", &self.normalized_base_url)
            .field("model", &self.model)
            .field("api_mode", &self.api_mode)
            .field("api_key", &"<redacted>")
            .finish()
    }
}

#[derive(Debug, Clone)]
pub struct MultiCliApplyPlan {
    pub plan_scope: PlanScopeKind,
    pub preview: DryRunPreview,
    targets: Vec<PlannedTargetWrite>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct MultiCliApplyReport {
    pub succeeded: bool,
    pub applied_clis: Vec<String>,
    pub failed_cli: Option<String>,
    pub error_message: Option<String>,
    pub rolled_back: bool,
    pub rollback_errors: Vec<String>,
    pub journal: Option<BatchRollbackJournal>,
}

fn cli_order_rank(cli: &str) -> Option<usize> {
    BATCH_CLI_ORDER.iter().position(|&c| c == cli)
}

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

fn provider_display(provider: &str) -> &'static str {
    get_provider(provider)
        .map(|s| s.label)
        .unwrap_or("官方套餐")
}

/// Validate all targets, check existing syntax and digests, and build a redacted `DryRunPreview`.
#[inline(never)]
pub fn plan_multi_cli_apply(req: &MultiCliApplyRequest) -> CoreResult<MultiCliApplyPlan> {
    if req.targets.is_empty() {
        return Err(CoreError::Validation(
            "请至少选择一个要配置的 CLI".to_string(),
        ));
    }
    let mut ordered: Vec<&MultiCliTargetInput> = Vec::with_capacity(req.targets.len());
    for target in &req.targets {
        if cli_order_rank(target.cli_target).is_none() {
            return Err(CoreError::Validation(format!(
                "不支持的 CLI 目标：{}",
                target.cli_target
            )));
        }
        if ordered.iter().any(|t| t.cli_target == target.cli_target) {
            return Err(CoreError::Validation(format!(
                "目标列表存在重复项：{}",
                target.cli_target
            )));
        }
        ordered.push(target);
    }
    ordered.sort_by_key(|t| cli_order_rank(t.cli_target).unwrap_or(usize::MAX));

    let mut planned = Vec::with_capacity(ordered.len());
    let mut snapshots = Vec::with_capacity(ordered.len());
    let mut verdicts = Vec::with_capacity(ordered.len());

    for target in &ordered {
        let spec = lookup_plan_cli_route(req.plan_scope, target.cli_target)
            .ok_or_else(|| CoreError::Validation("未找到对应的套餐与客户端路由规则".to_string()))?;
        let api_mode = target
            .api_mode
            .as_deref()
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(spec.api_mode)
            .trim()
            .to_ascii_lowercase();
        let auth_style = target
            .auth_style
            .as_deref()
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(spec.auth_style)
            .trim()
            .to_ascii_lowercase();
        let resolved_url = match target.base_url.as_deref().filter(|s| !s.trim().is_empty()) {
            Some(custom) => custom.trim().trim_end_matches('/').to_string(),
            None => resolve_route_base_url_for_mode(spec, &req.region, &api_mode)?,
        };
        let guard_in = QuotaGuardInput {
            plan_scope: req.plan_scope,
            cli_target: target.cli_target,
            base_url: &resolved_url,
            api_mode: &api_mode,
            auth_style: &auth_style,
            api_key: &target.api_key,
            env_key: &target.env_key,
            model: &target.model,
            known_allowlist: target.known_allowlist.as_deref(),
            custom_headers: &target.custom_headers,
            plan_agreement_required: req.plan_agreement_required,
        };
        let verdict = evaluate_quota_guard(&guard_in);
        match &verdict {
            QuotaGuardVerdict::Block(msg) => {
                let safe = redact_secret_in_text(msg, &[target.api_key.as_str()]);
                return Err(CoreError::Validation(safe));
            }
            QuotaGuardVerdict::AllowWithWarning {
                out_of_allowlist: true,
                warnings,
                ..
            } if !req.confirm_out_of_allowlist => {
                let hint = warnings
                    .first()
                    .map(String::as_str)
                    .unwrap_or("模型不在当前目录中");
                return Err(CoreError::Validation(hint.to_string()));
            }
            _ => {}
        }
        let canonical_url = canonicalize_plan_base_url(&resolved_url)?;
        let (cfg_path, expected_auth_version, expected_models_version) = if target.cli_target
            == "openclaw"
        {
            let Some(oc) = &target.openclaw_paths else {
                return Err(CoreError::Validation(
                    "缺少 OpenClaw 三文件路径".to_string(),
                ));
            };
            let auth_d = inspect_optional_json_object(
                &oc.auth_profiles_path,
                "OpenClaw auth-profiles.json",
            )?;
            let models_d = inspect_optional_json_object(&oc.models_path, "OpenClaw models.json")?;
            (&oc.config_path, Some(auth_d), Some(models_d))
        } else {
            (&target.config_path, None, None)
        };
        let snap = inspect_existing_cli_state(target.cli_target, cfg_path)?;
        let expected_version = snap.digest.clone();
        planned.push(PlannedTargetWrite {
            cli_target: target.cli_target,
            config_path: cfg_path.to_path_buf(),
            openclaw_paths: target.openclaw_paths.clone(),
            expected_version,
            expected_auth_version,
            expected_models_version,
            provider: spec.provider,
            provider_label: provider_display(spec.provider),
            normalized_base_url: canonical_url,
            model: target.model.trim().to_string(),
            api_mode,
            auth_style,
            api_key: target.api_key.clone(),
            env_key: target.env_key.clone(),
            reasoning_effort: target.reasoning_effort.clone(),
            subagent_model: target.subagent_model.clone(),
            auto_mode_model: target.auto_mode_model.clone(),
        });
        snapshots.push(snap);
        verdicts.push(verdict);
    }

    let preview_inputs: Vec<PreviewEntryInput<'_>> = planned
        .iter()
        .zip(snapshots.iter())
        .zip(verdicts.iter())
        .map(|((p, s), v)| PreviewEntryInput {
            cli_target: p.cli_target,
            resolved_path: &p.config_path,
            snapshot: s,
            normalized_base_url: &p.normalized_base_url,
            api_mode: &p.api_mode,
            new_model: &p.model,
            api_key: &p.api_key,
            verdict: v,
        })
        .collect();
    let preview = build_dry_run_preview(req.plan_scope, &preview_inputs)?;
    Ok(MultiCliApplyPlan {
        plan_scope: req.plan_scope,
        preview,
        targets: planned,
    })
}

/// Execute a validated `MultiCliApplyPlan` in fixed order (`claude -> codex -> hermes -> openclaw`)
/// with mandatory TOCTOU `expected_version` checks and automatic reverse rollback on failure.
#[inline(never)]
pub fn execute_multi_cli_apply(
    data_dir: &Path,
    plan: &MultiCliApplyPlan,
    now_secs: f64,
) -> MultiCliApplyReport {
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
                error_message: Some(err.to_string()),
                rolled_back: false,
                rollback_errors: Vec::new(),
                journal: None,
            };
        }
    };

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
                    error_message: Some(redact_secret_in_text(&err.to_string(), &secrets)),
                    rolled_back: !snapshots.is_empty(),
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
