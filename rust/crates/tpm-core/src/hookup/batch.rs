#![forbid(unsafe_code)]

//! Multi-CLI atomic batch planner and fixed-lock-order executor with automatic
//! reverse rollback on partial failure.

use std::path::PathBuf;

use crate::error::{CoreError, CoreResult};
pub use crate::hookup::batch_exec::{
    execute_multi_cli_apply, execute_multi_cli_apply_with_zcode_probe,
};
pub use crate::hookup::batch_rollback::{
    rollback_batch_journal, BatchRollbackEntry, BatchRollbackJournal, BatchRollbackReport,
};
use crate::hookup::diff_preview::{
    build_dry_run_preview, inspect_existing_cli_state, inspect_optional_json_object,
    redact_secret_in_text, DryRunPreview, PreviewEntryInput,
};
use crate::hookup::matrix::{
    canonicalize_plan_base_url, evaluate_quota_guard, lookup_plan_cli_route,
    resolve_route_base_url_for_mode, PlanScopeKind, QuotaGuardInput, QuotaGuardVerdict,
};
use crate::hookup::openclaw_cli::OpenClawPaths;
use crate::hookup::zcode_probe::{probe_zcode_running, ZCodeProbeResult, ZCODE_RUNNING_BLOCK_MSG};
use crate::providers::get_provider;

/// Fixed 9-CLI total lock/execution order preventing cross-CLI deadlocks.
pub const BATCH_CLI_ORDER: &[&str] = &[
    "claude",
    "codex",
    "hermes",
    "openclaw",
    "opencode",
    "kimi_code",
    "zcode",
    "minimax_code",
    "qwen_code",
];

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
pub(crate) struct PlannedTargetWrite {
    pub(crate) cli_target: &'static str,
    pub(crate) config_path: PathBuf,
    pub(crate) openclaw_paths: Option<OpenClawPaths>,
    pub(crate) expected_version: String,
    pub(crate) expected_auth_version: Option<String>,
    pub(crate) expected_models_version: Option<String>,
    pub(crate) provider: &'static str,
    pub(crate) provider_label: &'static str,
    pub(crate) normalized_base_url: String,
    pub(crate) model: String,
    pub(crate) api_mode: String,
    pub(crate) auth_style: String,
    pub(crate) api_key: String,
    pub(crate) env_key: String,
    pub(crate) reasoning_effort: String,
    pub(crate) subagent_model: String,
    pub(crate) auto_mode_model: String,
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
    pub(crate) targets: Vec<PlannedTargetWrite>,
}

impl MultiCliApplyPlan {
    /// Non-empty API keys carried by the planned targets for error redaction.
    pub fn target_api_keys(&self) -> Vec<&str> {
        self.targets
            .iter()
            .map(|target| target.api_key.as_str())
            .filter(|key| !key.is_empty())
            .collect()
    }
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

fn provider_display(provider: &str) -> &'static str {
    get_provider(provider)
        .map(|s| s.label)
        .unwrap_or("官方套餐")
}

/// Validate all targets, check existing syntax and digests, and build a redacted `DryRunPreview`.
#[inline(never)]
pub fn plan_multi_cli_apply(req: &MultiCliApplyRequest) -> CoreResult<MultiCliApplyPlan> {
    plan_multi_cli_apply_with_zcode_probe(req, |p| probe_zcode_running(Some(p)))
}

/// Validate all targets using an injectable ZCode running-process probe (`D-49`).
#[inline(never)]
pub fn plan_multi_cli_apply_with_zcode_probe<F>(
    req: &MultiCliApplyRequest,
    zcode_probe: F,
) -> CoreResult<MultiCliApplyPlan>
where
    F: FnOnce(&std::path::Path) -> CoreResult<ZCodeProbeResult>,
{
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

    if let Some(z_target) = ordered.iter().find(|t| t.cli_target == "zcode") {
        let res = zcode_probe(&z_target.config_path)
            .map_err(|_| CoreError::Validation(ZCODE_RUNNING_BLOCK_MSG.to_string()))?;
        if res.running || res.lock_dir_present {
            return Err(CoreError::Validation(ZCODE_RUNNING_BLOCK_MSG.to_string()));
        }
    }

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
