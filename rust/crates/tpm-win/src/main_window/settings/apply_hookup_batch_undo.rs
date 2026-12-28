#![forbid(unsafe_code)]

//! Multi-CLI batch draft resolution, banner mapping, undo execution, and
//! OpenCode/restore helpers split from `apply_hookup_batch.rs`.

use std::path::Path;

use tpm_core::hookup::batch::{rollback_batch_journal, MultiCliApplyReport, BATCH_CLI_ORDER};
use tpm_core::hookup::claude_restore::restore_claude_managed_default;
use tpm_core::hookup::codex_cli::restore_codex_openai_default;
use tpm_core::hookup::diff_preview::redact_secret_in_text;
use tpm_core::hookup::hermes_cli::restore_hermes_default;
use tpm_core::hookup::matrix::{lookup_plan_cli_route, PlanScopeKind};
use tpm_core::hookup::openclaw_io::{restore_openclaw_default_checked, OpenClawExpectedVersions};
use tpm_core::hookup::opencode_cli::{
    apply_opencode_config, opencode_provider_id, restore_opencode_default, OpenCodeApplyRequest,
};
use tpm_core::hookup::zcode_probe::{
    probe_zcode_running, ZCodeProbeResult, ZCODE_RUNNING_BLOCK_MSG,
};

use crate::main_window::settings::apply_hookup::{auth_style_for, LoadInfKeyFn};
use crate::main_window::settings::hookup_batch_state::{
    BatchBannerKind, BatchBannerRow, BatchRowOutcomeKind, HookupBatchBanner,
};
use crate::main_window::settings::hookup_paths::HookupEnv;
use crate::main_window::settings::hookup_probe::cli_capabilities;
use crate::main_window::settings::page_hookup_confirm::{
    HookupApplyConfirmState, HookupRestoreConfirmState,
};
use crate::main_window::settings::{friendly_provider_label, SettingsState};

pub(super) fn cli_label_static(cli_id: &str) -> &'static str {
    cli_capabilities(cli_id).display_name
}

fn target_static_or_err(cli_id: &str) -> Result<&'static str, String> {
    BATCH_CLI_ORDER
        .iter()
        .copied()
        .find(|&id| id == cli_id)
        .ok_or_else(|| format!("未知的接入目标：{cli_id}"))
}

pub(super) struct PerCliDraftFields {
    pub(super) model: String,
    pub(super) api_mode: String,
    pub(super) auth_style: String,
    pub(super) env_key: String,
    pub(super) reasoning_effort: String,
    pub(super) subagent_model: String,
    pub(super) auto_mode_model: String,
}

/// Resolve per-CLI batch fields strictly from explicit Zone 2 drawer overrides
/// or Zone 1 unified plan/model/endpoint (`FR-R10-11`: NEVER reads stale `hookup_drafts`).
pub(super) fn resolve_per_cli_fields(
    st: &SettingsState,
    cli_id: &str,
    scope: PlanScopeKind,
) -> PerCliDraftFields {
    let caps = cli_capabilities(cli_id);
    let spec = lookup_plan_cli_route(scope, cli_id);
    let ovr = st.hookup_batch.cli_overrides.get(cli_id);
    let pick = |raw: &str, allowed: &[&str], def: &str| -> String {
        if allowed.is_empty() {
            def.to_string()
        } else if !raw.is_empty() && allowed.contains(&raw) {
            raw.to_string()
        } else if !def.is_empty() && allowed.contains(&def) {
            def.to_string()
        } else {
            allowed[0].to_string()
        }
    };
    let model = if let Some(m) = ovr
        .and_then(|o| o.model_override.as_deref())
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        m.to_string()
    } else if !st.hookup_model.trim().is_empty() {
        st.hookup_model.trim().to_string()
    } else {
        spec.map(|s| s.default_model.to_string())
            .unwrap_or_default()
    };
    let raw_mode = ovr
        .and_then(|o| o.api_mode.as_deref())
        .unwrap_or(spec.map_or("", |s| s.api_mode));
    let raw_auth = ovr
        .and_then(|o| o.auth_style.as_deref())
        .unwrap_or(spec.map_or("", |s| s.auth_style));
    let env_key = if caps.auth_styles.contains(&"env_key") {
        ovr.and_then(|o| o.env_key.clone()).unwrap_or_default()
    } else {
        String::new()
    };
    let reasoning_effort = if caps.has_reasoning_effort {
        ovr.and_then(|o| o.reasoning_effort.clone())
            .unwrap_or_default()
    } else {
        String::new()
    };
    let subagent_model = if cli_id == "claude" {
        ovr.and_then(|o| o.subagent_model.clone())
            .unwrap_or_default()
    } else {
        String::new()
    };
    let auto_mode_model = if cli_id == "claude" {
        ovr.and_then(|o| o.auto_mode_model.clone())
            .unwrap_or_default()
    } else {
        String::new()
    };
    PerCliDraftFields {
        model,
        api_mode: pick(raw_mode, caps.api_modes, spec.map_or("", |s| s.api_mode)),
        auth_style: pick(
            raw_auth,
            caps.auth_styles,
            spec.map_or("", |s| s.auth_style),
        ),
        env_key,
        reasoning_effort,
        subagent_model,
        auto_mode_model,
    }
}

pub(super) fn load_ephemeral_batch_key(
    st: &SettingsState,
    provider: &str,
    all_env_key: bool,
    load_inf_key: &mut LoadInfKeyFn<'_>,
) -> (String, &'static str) {
    if all_env_key {
        return (String::new(), "环境变量引用");
    }
    let manual = st.hookup_api_key.trim();
    if !manual.is_empty() {
        return (manual.to_string(), "当前输入密钥");
    }
    if matches!(st.hookup_source_kind.as_str(), "plan" | "manual") {
        if let Ok(Some(k)) = load_inf_key(provider, st.hookup_plan_account_id.as_deref()) {
            let trimmed = k.trim();
            if !trimmed.is_empty() {
                return (trimmed.to_string(), "已存推理密钥（瞬时读取）");
            }
        }
    }
    (String::new(), "未填写密钥")
}

pub(super) fn run_opencode_apply(
    data_dir: &Path,
    ts: f64,
    c: &HookupApplyConfirmState,
    effective_key: &str,
) -> Result<(), String> {
    let expected = Some(c.expected_digest.as_str());
    let verified = c.base_url_verified || c.unofficial_domain_checked;
    let req = OpenCodeApplyRequest {
        provider: c.eff_provider.clone(),
        provider_id: opencode_provider_id(&c.eff_provider).to_string(),
        provider_name: friendly_provider_label(&c.eff_provider),
        base_url: c.canonical_base_url.clone(),
        model: c.new_model.clone(),
        api_mode: c.eff_api_mode.clone(),
        auth_style: auth_style_for(&c.eff_auth_style, "api_key"),
        api_key: effective_key.to_string(),
        env_key: c.eff_env_key.clone(),
        rewritten_from: None,
        base_url_verified: verified,
    };
    apply_opencode_config(data_dir, &c.resolved_path, &req, ts, expected)
        .map(|_| ())
        .map_err(|e| e.to_user_zh())
}

#[inline(never)]
pub(super) fn run_cli_restore(
    st: &SettingsState,
    data_dir: &Path,
    home: &Path,
    env: &HookupEnv,
    ts: f64,
    r: &HookupRestoreConfirmState,
) -> Result<(), String> {
    let expected = Some(r.expected_digest.as_str());
    match r.cli_target {
        "claude" => restore_claude_managed_default(
            data_dir,
            &r.resolved_path,
            st.hookup_claude_baseline.as_ref(),
            ts,
            expected,
        )
        .map(|_| ())
        .map_err(|e| e.to_user_zh()),
        "codex" => restore_codex_openai_default(data_dir, &r.resolved_path, ts, expected)
            .map(|_| ())
            .map_err(|e| e.to_user_zh()),
        "hermes" => restore_hermes_default(data_dir, &r.resolved_path, ts, expected)
            .map(|_| ())
            .map_err(|e| e.to_user_zh()),
        "openclaw" => {
            let paths = env.openclaw_paths(home, &r.openclaw_agent_id)?;
            restore_openclaw_default_checked(
                data_dir,
                &paths,
                ts,
                OpenClawExpectedVersions {
                    config: expected,
                    auth_profiles: r.expected_auth_digest.as_deref(),
                    models: r.expected_models_digest.as_deref(),
                },
            )
            .map(|_| ())
            .map_err(|e| e.to_user_zh())
        }
        "opencode" => restore_opencode_default(data_dir, &r.resolved_path, ts, expected)
            .map(|_| ())
            .map_err(|e| e.to_user_zh()),
        "kimi_code" | "zcode" | "minimax_code" | "qwen_code" => {
            crate::main_window::settings::apply_hookup_ext::run_ext_cli_restore(
                data_dir,
                ts,
                r,
                st.hookup_batch.zcode_running,
            )
        }
        other => Err(format!("未知的接入目标：{other}")),
    }
}

/// Map a `MultiCliApplyReport` into the honest 3-state batch banner (`v1.1-frozen`).
pub fn build_batch_banner_from_report(
    report: &MultiCliApplyReport,
    secret_to_redact: &str,
) -> HookupBatchBanner {
    let clean = |s: &str| redact_secret_in_text(s, &[secret_to_redact]);
    if report.succeeded && !report.applied_clis.is_empty() {
        let rows = report
            .applied_clis
            .iter()
            .filter_map(|id| {
                let target = target_static_or_err(id).ok()?;
                Some(BatchBannerRow {
                    cli_target: target,
                    cli_label: cli_label_static(target),
                    kind: BatchRowOutcomeKind::Written,
                    detail: "已安全写入".to_string(),
                })
            })
            .collect();
        return HookupBatchBanner {
            kind: BatchBannerKind::Success {
                written_count: report.applied_clis.len(),
            },
            rows,
        };
    }
    let failed_target = report
        .failed_cli
        .as_deref()
        .and_then(|id| target_static_or_err(id).ok());
    let failed_label = failed_target.map_or("目标客户端", cli_label_static);
    let reason = report
        .error_message
        .as_deref()
        .map(clean)
        .unwrap_or_else(|| "写入过程中发生未知错误".to_string());
    let mut rows = Vec::new();
    for id in &report.applied_clis {
        if let Ok(target) = target_static_or_err(id) {
            rows.push(BatchBannerRow {
                cli_target: target,
                cli_label: cli_label_static(target),
                kind: if report.rolled_back {
                    BatchRowOutcomeKind::RolledBack
                } else {
                    BatchRowOutcomeKind::Failed
                },
                detail: if report.rolled_back {
                    "已自动回滚".to_string()
                } else {
                    "未能确认回滚".to_string()
                },
            });
        }
    }
    if let Some(target) = failed_target {
        rows.push(BatchBannerRow {
            cli_target: target,
            cli_label: failed_label,
            kind: BatchRowOutcomeKind::Failed,
            detail: reason.clone(),
        });
    }
    if report.rolled_back && report.rollback_errors.is_empty() {
        HookupBatchBanner {
            kind: BatchBannerKind::RolledBack {
                failed_cli_label: failed_label,
                reason,
                reverted_count: report.applied_clis.len(),
            },
            rows,
        }
    } else {
        let rb_note = if !report.rollback_errors.is_empty() {
            format!(
                "（回滚异常：{}）",
                clean(&report.rollback_errors.join("；"))
            )
        } else {
            String::new()
        };
        HookupBatchBanner {
            kind: BatchBannerKind::Error {
                message: format!("写入 {failed_label} 失败：{reason}{rb_note}"),
            },
            rows,
        }
    }
}

/// Undo the live in-memory batch journal with injectable `zcode_probe` (`D-49`).
/// Preserves the journal if ZCode is running or its `.lock` dir exists (`0` bytes changed).
#[inline(never)]
pub fn execute_hookup_batch_undo_with_zcode_probe<F>(
    st: &mut SettingsState,
    data_dir: &Path,
    home_override: Option<&Path>,
    zcode_probe: F,
) -> bool
where
    F: Fn(&Path) -> tpm_core::error::CoreResult<ZCodeProbeResult>,
{
    let zcode_path_opt = st.hookup_batch.journal.as_ref().and_then(|j| {
        j.entries
            .iter()
            .find(|e| e.cli_target == "zcode")
            .map(|e| e.file_path.clone())
    });
    if let Some(ref zp) = zcode_path_opt {
        let blocked = match zcode_probe(zp) {
            Ok(r) => r.running || r.lock_dir_present,
            Err(_) => true,
        };
        if blocked {
            st.hookup_batch.zcode_running = true;
            st.hookup_feedback = Some((ZCODE_RUNNING_BLOCK_MSG.to_string(), true));
            return false;
        }
    }
    let Some(journal) = st.hookup_batch.journal.take() else {
        st.hookup_batch.banner = None;
        return false;
    };
    if journal.total_files() == 0 {
        st.hookup_batch.banner = None;
        return false;
    }
    let touched_claude = journal.entries.iter().any(|e| e.cli_target == "claude");
    let report = rollback_batch_journal(data_dir, &journal);
    st.hookup_batch.banner = None;
    if report.succeeded {
        if touched_claude {
            st.hookup_claude_baseline = None;
        }
        let total = report.restored_files.len() + report.removed_files.len();
        st.hookup_feedback = Some((
            format!("已撤销本次批量写入（共还原 {total} 个文件）。"),
            false,
        ));
        st.trigger_hookup_success_pulse();
        st.refresh_batch_cli_probes(home_override);
        true
    } else {
        let reason = if report.errors.is_empty() {
            "部分文件校验不一致，已拒绝覆盖".to_string()
        } else {
            report.errors.join("；")
        };
        st.hookup_feedback = Some((format!("撤销未执行：{reason}"), true));
        st.refresh_batch_cli_probes(home_override);
        false
    }
}

/// Undo the live in-memory batch journal via `rollback_batch_journal` (test-safe probe).
#[inline(never)]
pub fn execute_hookup_batch_undo_with(
    st: &mut SettingsState,
    data_dir: &Path,
    home_override: Option<&Path>,
) -> bool {
    let ui_running = st.hookup_batch.zcode_running;
    execute_hookup_batch_undo_with_zcode_probe(st, data_dir, home_override, |p| {
        if ui_running {
            return Ok(ZCodeProbeResult {
                running: true,
                matched_pids: Vec::new(),
                matched_labels: Vec::new(),
                lock_dir_present: false,
            });
        }
        if cfg!(test)
            || cfg!(feature = "ui-snapshot")
            || crate::win32_sys::window::no_activate_test_mode()
        {
            return Ok(ZCodeProbeResult {
                running: false,
                matched_pids: Vec::new(),
                matched_labels: Vec::new(),
                lock_dir_present: false,
            });
        }
        probe_zcode_running(Some(p))
    })
}

pub fn execute_hookup_batch_undo_action(st: &mut SettingsState, data_dir: &Path) -> bool {
    execute_hookup_batch_undo_with(st, data_dir, None)
}
