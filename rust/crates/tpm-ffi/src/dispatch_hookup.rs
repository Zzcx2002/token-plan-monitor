#![forbid(unsafe_code)]

//! Hookup sub-commands for `tpm_runtime_dispatch_json`:
//! `hookup_probe_targets`, `hookup_preview_batch`, `hookup_apply_batch`,
//! `hookup_rollback`, `hookup_claude_restore`.

use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{json, Value};
use tpm_core::hookup::batch::{
    execute_multi_cli_apply, plan_multi_cli_apply, rollback_batch_journal, BatchRollbackJournal,
    MultiCliApplyPlan, MultiCliApplyRequest, MultiCliTargetInput,
};
use tpm_core::hookup::claude_restore::{restore_claude_managed_default, ClaudeManagedBaseline};
use tpm_core::hookup::diff_preview::redact_secret_in_text;
use tpm_core::hookup::matrix::PlanScopeKind;
use tpm_core::hookup::openclaw_cli::OpenClawPaths;
use tpm_core::hookup::targets::HOOKUP_TARGETS;
use tpm_core::hookup::zcode_probe::{probe_zcode_running, ZCODE_RUNNING_BLOCK_MSG};
use tpm_core::vault::CredentialVault;

use crate::dispatch_hookup_h1::{
    classify_core_error_kind, classify_report_error_kind, typed_err_json,
};
use crate::vault_write::zeroize_string;
use crate::TpmRuntime;

#[derive(Default)]
pub(crate) struct HookupSessionStore {
    next_id: u64,
    plans: HashMap<String, MultiCliApplyPlan>,
    journals: HashMap<String, BatchRollbackJournal>,
    latest_journal_id: Option<String>,
}

impl HookupSessionStore {
    fn insert_plan(&mut self, plan: MultiCliApplyPlan) -> String {
        self.next_id = self.next_id.saturating_add(1);
        let id = format!("plan-{}", self.next_id);
        if self.plans.len() >= 16 {
            if let Some(old_k) = self.plans.keys().next().cloned() {
                self.plans.remove(&old_k);
            }
        }
        self.plans.insert(id.clone(), plan);
        id
    }

    fn take_plan(&mut self, id: &str) -> Option<MultiCliApplyPlan> {
        self.plans.remove(id)
    }

    fn insert_journal(&mut self, journal: BatchRollbackJournal) -> String {
        self.next_id = self.next_id.saturating_add(1);
        let id = format!("journal-{}", self.next_id);
        if self.journals.len() >= 16 {
            if let Some(old_k) = self.journals.keys().next().cloned() {
                self.journals.remove(&old_k);
            }
        }
        self.journals.insert(id.clone(), journal);
        self.latest_journal_id = Some(id.clone());
        id
    }

    fn get_journal(&self, id: Option<&str>) -> Option<(String, BatchRollbackJournal)> {
        let key = id.or(self.latest_journal_id.as_deref())?;
        self.journals.get(key).map(|j| (key.to_string(), j.clone()))
    }
}

fn now_epoch_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn parse_plan_scope(payload: &serde_json::Map<String, Value>) -> Result<PlanScopeKind, String> {
    if let Some(kind_str) = opt_str(payload, "plan_scope_kind") {
        return match kind_str.to_ascii_lowercase().as_str() {
            "volc_coding_personal" => Ok(PlanScopeKind::VolcCodingPersonal),
            "volc_coding_team" => Ok(PlanScopeKind::VolcCodingTeam),
            "volc_agent_personal" => Ok(PlanScopeKind::VolcAgentPersonal),
            "volc_agent_team" => Ok(PlanScopeKind::VolcAgentTeam),
            "bailian_coding" => Ok(PlanScopeKind::BailianCoding),
            "bailian_token" => Ok(PlanScopeKind::BailianToken),
            "mimo_token" => Ok(PlanScopeKind::MimoToken),
            other => Err(format!("不支持的套餐作用域：{other}")),
        };
    }
    let scope = opt_str(payload, "plan_scope").unwrap_or("coding_plan");
    let provider = opt_str(payload, "provider")
        .or_else(|| {
            payload
                .get("targets")
                .and_then(Value::as_array)
                .and_then(|arr| arr.first())
                .and_then(Value::as_object)
                .and_then(|o| opt_str(o, "provider"))
        })
        .unwrap_or("volcengine");
    let is_team = payload
        .get("is_team")
        .and_then(Value::as_bool)
        .unwrap_or(false)
        || scope.eq_ignore_ascii_case("agent_plan_team")
        || scope.eq_ignore_ascii_case("coding_plan_team");
    let norm_scope = match scope.to_ascii_lowercase().as_str() {
        "coding" | "coding_plan" | "coding_plan_team" => "coding_plan".to_string(),
        "agent" | "agent_plan" | "agent_plan_team" => "agent_plan".to_string(),
        "token" | "token_plan" => "token_plan".to_string(),
        other => other.to_string(),
    };
    PlanScopeKind::from_provider_and_scope(provider, &norm_scope, is_team)
        .ok_or_else(|| format!("不支持的服务商与套餐组合：{provider}/{scope}"))
}

fn scope_slug_for_kind(kind: PlanScopeKind) -> &'static str {
    match kind {
        PlanScopeKind::VolcCodingPersonal => "coding_plan",
        PlanScopeKind::VolcCodingTeam => "coding_plan_team",
        PlanScopeKind::VolcAgentPersonal => "agent_plan",
        PlanScopeKind::VolcAgentTeam => "agent_plan_team",
        PlanScopeKind::BailianCoding => "coding_plan",
        PlanScopeKind::BailianToken | PlanScopeKind::MimoToken => "token_plan",
    }
}

fn opt_str<'a>(obj: &'a serde_json::Map<String, Value>, key: &str) -> Option<&'a str> {
    obj.get(key)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
}

fn parse_target_input(
    rt: &TpmRuntime,
    raw: &Value,
    plan_scope: PlanScopeKind,
    is_manual_mode: bool,
    secrets_to_wipe: &mut Vec<String>,
) -> Result<MultiCliTargetInput, (&'static str, String)> {
    let Some(obj) = raw.as_object() else {
        return Err((
            "validation_error",
            "接入目标配置必须是 JSON 对象".to_string(),
        ));
    };
    let cli_id = opt_str(obj, "cli_target")
        .ok_or_else(|| ("validation_error", "缺少 cli_target".to_string()))?;
    let spec = tpm_core::hookup::targets::get_hookup_target(cli_id)
        .map_err(|e| (classify_core_error_kind(&e), e.to_user_zh()))?;
    let cfg_path = opt_str(obj, "config_path")
        .map(PathBuf::from)
        .ok_or_else(|| {
            (
                "validation_error",
                format!("{} 缺少 config_path", spec.display_name),
            )
        })?;
    let openclaw_paths = if cli_id == "openclaw" {
        let auth_path = opt_str(obj, "auth_profiles_path").map(PathBuf::from);
        let models_path = opt_str(obj, "models_path").map(PathBuf::from);
        match (auth_path, models_path) {
            (Some(a), Some(m)) => Some(OpenClawPaths {
                state_dir: cfg_path
                    .parent()
                    .map(PathBuf::from)
                    .unwrap_or_else(|| PathBuf::from(".")),
                config_path: cfg_path.clone(),
                auth_profiles_path: a,
                models_path: m,
                agent_id: opt_str(obj, "agent_id").unwrap_or("main").to_string(),
            }),
            _ => None,
        }
    } else {
        None
    };

    let mut api_key = obj
        .get("api_key")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    if api_key.trim().is_empty() {
        let cv = CredentialVault::new(rt.vault.as_ref());
        let provider = opt_str(obj, "provider");
        let account_id = opt_str(obj, "account_id");
        let custom_url = opt_str(obj, "base_url");
        if let Some(prov) = provider {
            let loaded = if is_manual_mode {
                cv.load_manual_hookup_key(prov, custom_url)
            } else {
                cv.load_inference_key_scoped(
                    prov,
                    account_id,
                    scope_slug_for_kind(plan_scope),
                    opt_str(obj, "account_plan_scope").unwrap_or("all"),
                )
            };
            match loaded {
                Ok(Some(k)) => api_key = k,
                Ok(None) => {}
                Err(err) => {
                    return Err((
                        "vault_error",
                        format!("读取本地密钥库失败：{}", err.to_user_zh()),
                    ));
                }
            }
        }
    }
    if !api_key.is_empty() {
        secrets_to_wipe.push(api_key.clone());
    }
    let known_allowlist = obj
        .get("known_allowlist")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_str)
                .map(ToString::to_string)
                .collect()
        });
    let custom_headers = obj
        .get("custom_headers")
        .and_then(Value::as_object)
        .map(|m| {
            m.iter()
                .filter_map(|(k, v)| v.as_str().map(|s| (k.clone(), s.to_string())))
                .collect()
        })
        .unwrap_or_default();

    Ok(MultiCliTargetInput {
        cli_target: spec.id,
        config_path: cfg_path,
        openclaw_paths,
        model: opt_str(obj, "model").unwrap_or("").to_string(),
        base_url: opt_str(obj, "base_url").map(ToString::to_string),
        api_mode: opt_str(obj, "api_mode").map(ToString::to_string),
        auth_style: opt_str(obj, "auth_style").map(ToString::to_string),
        api_key,
        env_key: opt_str(obj, "env_key").unwrap_or("").to_string(),
        reasoning_effort: opt_str(obj, "reasoning_effort").unwrap_or("").to_string(),
        subagent_model: opt_str(obj, "subagent_model").unwrap_or("").to_string(),
        auto_mode_model: opt_str(obj, "auto_mode_model").unwrap_or("").to_string(),
        known_allowlist,
        custom_headers,
    })
}

fn build_request(
    rt: &TpmRuntime,
    payload: &serde_json::Map<String, Value>,
    secrets_to_wipe: &mut Vec<String>,
) -> Result<MultiCliApplyRequest, (&'static str, String)> {
    let plan_scope = parse_plan_scope(payload).map_err(|e| ("validation_error", e))?;
    let is_manual_mode = opt_str(payload, "mode").is_some_and(|m| m.eq_ignore_ascii_case("manual"));
    let region = if let Some(r) = opt_str(payload, "region") {
        r.to_string()
    } else if plan_scope == PlanScopeKind::BailianCoding {
        if let Some(ep) = opt_str(payload, "bailian_coding_endpoint") {
            tpm_core::hookup::matrix::normalize_bailian_coding_endpoint(ep)
                .map_err(|e| ("validation_error", e.to_user_zh()))?
                .to_string()
        } else {
            tpm_core::hookup::prefs::load_hookup_prefs_file(&rt.data_dir)
                .map(|pf| tpm_core::hookup::prefs::read_bailian_coding_endpoint_pref(&pf))
                .unwrap_or(tpm_core::hookup::matrix::BAILIAN_CODING_ENDPOINT_CN)
                .to_string()
        }
    } else {
        String::new()
    };
    let arr = payload
        .get("targets")
        .and_then(Value::as_array)
        .ok_or_else(|| ("validation_error", "targets 必须为数组".to_string()))?;
    let mut targets = Vec::with_capacity(arr.len());
    for item in arr {
        targets.push(parse_target_input(
            rt,
            item,
            plan_scope,
            is_manual_mode,
            secrets_to_wipe,
        )?);
    }
    Ok(MultiCliApplyRequest {
        plan_scope,
        region,
        targets,
        confirm_out_of_allowlist: payload
            .get("confirm_out_of_allowlist")
            .and_then(Value::as_bool)
            .unwrap_or(false),
        plan_agreement_required: payload
            .get("plan_agreement_required")
            .and_then(Value::as_bool)
            .unwrap_or(false),
    })
}

fn preview_to_json(plan_id: &str, plan: &MultiCliApplyPlan) -> Value {
    let entries: Vec<Value> = plan
        .preview
        .entries
        .iter()
        .map(|e| {
            json!({
                "cli_target": e.cli_target,
                "resolved_path": e.resolved_path.display().to_string(),
                "will_create": e.will_create,
                "protocol_label": e.protocol_label,
                "normalized_base_url": e.normalized_base_url,
                "billing_attribution": e.billing_attribution,
                "old_model": e.old_model,
                "new_model": e.new_model,
                "out_of_allowlist": e.out_of_allowlist,
                "masked_key": e.masked_key,
                "backup_policy": e.backup_policy,
                "warnings": e.warnings,
            })
        })
        .collect();
    json!({
        "ok": true,
        "plan_id": plan_id,
        "plan_scope": scope_slug_for_kind(plan.plan_scope),
        "entries": entries,
        "disclosures": plan.preview.disclosures,
    })
}

fn wipe_all(secrets: &mut [String]) {
    for s in secrets.iter_mut() {
        zeroize_string(s);
    }
}

pub(crate) fn handle_hookup_cmd(
    rt: &TpmRuntime,
    cmd: &str,
    payload: &serde_json::Map<String, Value>,
) -> Option<String> {
    if let Some(out) = crate::dispatch_hookup_h1::handle_hookup_h1_cmd(rt, cmd, payload) {
        return Some(out);
    }
    match cmd {
        "hookup_probe_targets" => {
            let zcode_path = opt_str(payload, "zcode_config_path").map(PathBuf::from);
            let zcode_probe = probe_zcode_running(zcode_path.as_deref());
            let (zcode_running, zcode_lock, zcode_pids, zcode_probe_error) = match zcode_probe {
                Ok(r) => (r.running, r.lock_dir_present, r.matched_pids, false),
                Err(_) => (true, false, Vec::new(), true),
            };
            let targets: Vec<Value> = HOOKUP_TARGETS
                .iter()
                .map(|spec| {
                    json!({
                        "id": spec.id,
                        "display_name": spec.display_name,
                        "brand_icon": spec.brand_icon,
                        "catalog_scope": spec.catalog_scope,
                        "supports_restore_default": spec.supports_restore_default,
                        "requires_process_stopped": spec.requires_process_stopped,
                        "primary_button_label": spec.primary_button_label,
                        "restore_button_label": spec.restore_button_label,
                        "env_override_hint": spec.env_override_hint,
                    })
                })
                .collect();
            let mut body = json!({
                "ok": true,
                "targets": targets,
                "zcode_running": zcode_running,
                "zcode_lock_present": zcode_lock,
                "zcode_pids": zcode_pids,
                "zcode_block_message": if zcode_running { Some(ZCODE_RUNNING_BLOCK_MSG) } else { None },
            });
            if zcode_probe_error {
                if let Some(obj) = body.as_object_mut() {
                    obj.insert("zcode_probe_error".to_string(), Value::Bool(true));
                }
            }
            Some(body.to_string())
        }
        "hookup_preview_batch" => {
            let mut secrets = Vec::new();
            let req = match build_request(rt, payload, &mut secrets) {
                Ok(r) => r,
                Err((kind, msg)) => {
                    let refs: Vec<&str> = secrets.iter().map(String::as_str).collect();
                    let safe = redact_secret_in_text(&msg, &refs);
                    wipe_all(&mut secrets);
                    return Some(typed_err_json(kind, &safe).to_string());
                }
            };
            let res = plan_multi_cli_apply(&req);
            let refs: Vec<&str> = secrets.iter().map(String::as_str).collect();
            let out = match res {
                Ok(plan) => {
                    let plan_id = rt
                        .hookup_state
                        .lock()
                        .ok()
                        .map(|mut s| s.insert_plan(plan.clone()))
                        .unwrap_or_default();
                    preview_to_json(&plan_id, &plan)
                }
                Err(e) => {
                    let safe = redact_secret_in_text(&e.to_user_zh(), &refs);
                    typed_err_json(classify_core_error_kind(&e), &safe)
                }
            };
            wipe_all(&mut secrets);
            Some(out.to_string())
        }
        "hookup_apply_batch" => {
            let mut secrets = Vec::new();
            let plan = if let Some(pid) = opt_str(payload, "plan_id") {
                match rt
                    .hookup_state
                    .lock()
                    .ok()
                    .and_then(|mut s| s.take_plan(pid))
                {
                    Some(p) => p,
                    None => {
                        return Some(
                            typed_err_json("validation_error", "预检计划已失效，请重新预览")
                                .to_string(),
                        );
                    }
                }
            } else {
                let req = match build_request(rt, payload, &mut secrets) {
                    Ok(r) => r,
                    Err((kind, msg)) => {
                        let refs: Vec<&str> = secrets.iter().map(String::as_str).collect();
                        let safe = redact_secret_in_text(&msg, &refs);
                        wipe_all(&mut secrets);
                        return Some(typed_err_json(kind, &safe).to_string());
                    }
                };
                match plan_multi_cli_apply(&req) {
                    Ok(p) => p,
                    Err(e) => {
                        let refs: Vec<&str> = secrets.iter().map(String::as_str).collect();
                        let safe = redact_secret_in_text(&e.to_user_zh(), &refs);
                        wipe_all(&mut secrets);
                        return Some(
                            typed_err_json(classify_core_error_kind(&e), &safe).to_string(),
                        );
                    }
                }
            };
            for key in plan.target_api_keys() {
                if !secrets.iter().any(|s| s == key) {
                    secrets.push(key.to_string());
                }
            }
            let report = execute_multi_cli_apply(&rt.data_dir, &plan, now_epoch_secs());
            let refs: Vec<&str> = secrets.iter().map(String::as_str).collect();
            let journal_id = report.journal.as_ref().and_then(|j| {
                rt.hookup_state
                    .lock()
                    .ok()
                    .map(|mut s| s.insert_journal(j.clone()))
            });
            let safe_err = report
                .error_message
                .as_deref()
                .map(|m| redact_secret_in_text(m, &refs));
            let safe_rb_errs: Vec<String> = report
                .rollback_errors
                .iter()
                .map(|m| redact_secret_in_text(m, &refs))
                .collect();
            wipe_all(&mut secrets);
            let mut body = json!({
                "ok": report.succeeded,
                "applied_clis": report.applied_clis,
                "failed_cli": report.failed_cli,
                "error_zh": safe_err,
                "rolled_back": report.rolled_back,
                "rollback_errors": safe_rb_errs,
                "journal_id": journal_id,
            });
            if !report.succeeded {
                if let (Some(msg), Some(obj)) = (safe_err.as_deref(), body.as_object_mut()) {
                    let kind = classify_report_error_kind(msg);
                    obj.insert("error_kind".to_string(), Value::String(kind.to_string()));
                    if kind == "vault_error" {
                        obj.insert("vault_error_zh".to_string(), Value::String(msg.to_string()));
                    }
                }
            }
            Some(body.to_string())
        }
        "hookup_rollback" => {
            let requested = opt_str(payload, "journal_id");
            let found = rt
                .hookup_state
                .lock()
                .ok()
                .and_then(|s| s.get_journal(requested));
            let Some((jid, journal)) = found else {
                return Some(
                    json!({"ok": false, "error_zh": "未找到可回滚的批量接入记录"}).to_string(),
                );
            };
            let report = rollback_batch_journal(&rt.data_dir, &journal);
            Some(
                json!({
                    "ok": report.succeeded,
                    "journal_id": jid,
                    "restored_files": report.restored_files.iter().map(|p| p.display().to_string()).collect::<Vec<_>>(),
                    "removed_files": report.removed_files.iter().map(|p| p.display().to_string()).collect::<Vec<_>>(),
                    "errors": report.errors,
                })
                .to_string(),
            )
        }
        "hookup_claude_restore" => {
            let Some(settings_path) = opt_str(payload, "settings_path").map(PathBuf::from) else {
                return Some(json!({"ok": false, "error_zh": "缺少 settings_path"}).to_string());
            };
            let baseline = payload.get("baseline").and_then(Value::as_object).map(|b| {
                let prior_top_model = opt_str(b, "prior_top_model").map(ToString::to_string);
                let prior_env: BTreeMap<String, Option<String>> = b
                    .get("prior_env")
                    .and_then(Value::as_object)
                    .map(|m| {
                        m.iter()
                            .map(|(k, v)| (k.clone(), v.as_str().map(ToString::to_string)))
                            .collect()
                    })
                    .unwrap_or_default();
                ClaudeManagedBaseline {
                    prior_top_model,
                    prior_env,
                }
            });
            let expected = opt_str(payload, "expected_version");
            match restore_claude_managed_default(
                &rt.data_dir,
                &settings_path,
                baseline.as_ref(),
                now_epoch_secs(),
                expected,
            ) {
                Ok(res) => Some(
                    json!({
                        "ok": true,
                        "settings_path": res.settings_path.display().to_string(),
                        "backup_path": res.backup_path.map(|p| p.display().to_string()),
                        "restored_keys": res.restored_keys,
                        "removed_keys": res.removed_keys,
                        "written_digest": res.written_digest,
                        "changed": res.changed,
                    })
                    .to_string(),
                ),
                Err(e) => {
                    Some(typed_err_json(classify_core_error_kind(&e), &e.to_user_zh()).to_string())
                }
            }
        }
        _ => None,
    }
}
