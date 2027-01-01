#![forbid(unsafe_code)]

//! Multi-CLI batch preview builder and TOCTOU-guarded executor split from `apply_hookup.rs`.

use std::cell::Cell;
use std::path::Path;

use tpm_core::hookup::batch::{
    execute_multi_cli_apply_with_zcode_probe, plan_multi_cli_apply_with_zcode_probe,
    MultiCliApplyRequest, MultiCliTargetInput,
};
use tpm_core::hookup::diff_preview::{
    inspect_existing_cli_state, inspect_optional_json_object, mask_secret_for_display,
    redact_secret_in_text, BACKUP_POLICY_LABEL,
};
use tpm_core::hookup::matrix::lookup_plan_cli_route;
use tpm_core::hookup::zcode_probe::{probe_zcode_running, ZCodeProbeResult};

use crate::main_window::settings::apply_hookup::{
    now_secs, resolve_openclaw_agent_id, LoadInfKeyFn, SaveInfKeyFn,
};
#[cfg(test)]
pub use crate::main_window::settings::apply_hookup_batch_undo::execute_hookup_batch_undo_with;
pub use crate::main_window::settings::apply_hookup_batch_undo::{
    build_batch_banner_from_report, execute_hookup_batch_undo_action,
};
use crate::main_window::settings::apply_hookup_batch_undo::{
    cli_label_static, load_ephemeral_batch_key, resolve_per_cli_fields, PerCliDraftFields,
};
use crate::main_window::settings::hookup_drafts::{
    persist_hookup_prefs, resolve_plan_region, resolve_plan_scope_kind,
};
use crate::main_window::settings::hookup_paths::{resolve_home, HookupEnv};
use crate::main_window::settings::page_hookup_confirm::{
    can_confirm_hookup_batch, HookupBatchConfirmRow, HookupBatchConfirmState, HookupConfirmState,
};
use crate::main_window::settings::security::is_non_official_https;
use crate::main_window::settings::SettingsState;

/// Returns `true` when `cli_id` has an official route in the current plan scope (never proxy).
pub fn is_cli_route_supported_for_batch(st: &SettingsState, cli_id: &str) -> bool {
    if st.hookup_source_kind == "proxy" {
        return false;
    }
    resolve_plan_scope_kind(st)
        .and_then(|scope| lookup_plan_cli_route(scope, cli_id))
        .is_some()
}

/// Build a read-only multi-CLI batch diff/compliance confirm state (zero writes, zero raw keys retained).
pub fn prepare_hookup_batch_confirm_with<F>(
    st: &mut SettingsState,
    home_override: Option<&Path>,
    load_inf_key: F,
) -> Option<HookupConfirmState>
where
    F: FnOnce(&str, Option<&str>) -> Result<Option<String>, String>,
{
    let mut opt = Some(load_inf_key);
    prepare_hookup_batch_confirm_dyn(st, home_override, &mut |p, a| match opt.take() {
        Some(f) => f(p, a),
        None => Ok(None),
    })
}

#[inline(never)]
fn prepare_hookup_batch_confirm_dyn(
    st: &mut SettingsState,
    home_override: Option<&Path>,
    load_inf_key: &mut LoadInfKeyFn<'_>,
) -> Option<HookupConfirmState> {
    if st.hookup_source_kind != "plan" {
        st.hookup_feedback = Some((
            "批量同步仅支持官方套餐模式，自定义或代理模式请仅勾选 1 个客户端后再预览。".into(),
            true,
        ));
        return None;
    }
    let Some(scope) = resolve_plan_scope_kind(st) else {
        st.hookup_feedback = Some(("请先选择有效的官方套餐服务商后再批量同步。".into(), true));
        return None;
    };
    let selected: Vec<&'static str> = st
        .hookup_batch
        .selected_ordered()
        .into_iter()
        .filter(|id| lookup_plan_cli_route(scope, id).is_some())
        .collect();
    if selected.is_empty() {
        st.hookup_feedback = Some(("请先勾选至少一个要同步的客户端。".into(), true));
        return None;
    }

    let env = HookupEnv::for_home(home_override);
    let home = resolve_home(home_override);
    let region = resolve_plan_region(st, scope);
    let agent_id = resolve_openclaw_agent_id(st).to_string();
    let known_ids: Vec<String> = st
        .hookup_catalog_models
        .iter()
        .map(|m| m.id.clone())
        .collect();
    let allowlist_opt = (!known_ids.is_empty()).then_some(known_ids);

    let per_cli: Vec<(&'static str, PerCliDraftFields)> = selected
        .iter()
        .map(|&id| (id, resolve_per_cli_fields(st, id, scope)))
        .collect();
    let all_env = per_cli.iter().all(|(_, f)| f.auth_style == "env_key");
    let (ephemeral_key, key_source_note) =
        load_ephemeral_batch_key(st, &st.hookup_provider, all_env, load_inf_key);

    let mut targets = Vec::with_capacity(per_cli.len());
    let mut digests: Vec<(Option<String>, Option<String>, String)> =
        Vec::with_capacity(per_cli.len());
    for (cli_id, f) in &per_cli {
        let (cfg_path, oc_paths) = match env.resolve_target_path(cli_id, &home, &agent_id) {
            Ok(p) => p,
            Err(e) => {
                st.hookup_feedback = Some((e, true));
                return None;
            }
        };
        let (exp_auth, exp_models) = if let Some(ref oc) = oc_paths {
            let a =
                inspect_optional_json_object(&oc.auth_profiles_path, "OpenClaw auth-profiles.json")
                    .map_err(|e| e.to_user_zh());
            let m = inspect_optional_json_object(&oc.models_path, "OpenClaw models.json")
                .map_err(|e| e.to_user_zh());
            match (a, m) {
                (Ok(ad), Ok(md)) => (Some(ad), Some(md)),
                (Err(e), _) | (_, Err(e)) => {
                    st.hookup_feedback = Some((e, true));
                    return None;
                }
            }
        } else {
            (None, None)
        };
        let snap = match inspect_existing_cli_state(cli_id, &cfg_path) {
            Ok(s) => s,
            Err(e) => {
                st.hookup_feedback = Some((e.to_user_zh(), true));
                return None;
            }
        };
        digests.push((exp_auth, exp_models, snap.digest));
        targets.push(MultiCliTargetInput {
            cli_target: cli_id,
            config_path: cfg_path,
            openclaw_paths: oc_paths,
            model: f.model.clone(),
            base_url: None,
            api_mode: (!f.api_mode.is_empty()).then(|| f.api_mode.clone()),
            auth_style: (!f.auth_style.is_empty()).then(|| f.auth_style.clone()),
            api_key: if f.auth_style == "env_key" {
                String::new()
            } else {
                ephemeral_key.clone()
            },
            env_key: f.env_key.clone(),
            reasoning_effort: f.reasoning_effort.clone(),
            subagent_model: f.subagent_model.clone(),
            auto_mode_model: f.auto_mode_model.clone(),
            known_allowlist: allowlist_opt.clone(),
            custom_headers: Vec::new(),
        });
    }

    let req = MultiCliApplyRequest {
        plan_scope: scope,
        region: region.clone(),
        targets,
        confirm_out_of_allowlist: true,
        plan_agreement_required: st.hookup_plan_agreement_required,
    };
    let ui_zcode_running = st.hookup_batch.zcode_running;
    let plan = match plan_multi_cli_apply_with_zcode_probe(&req, |p| {
        if ui_zcode_running {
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
    }) {
        Ok(p) => p,
        Err(e) => {
            let safe = redact_secret_in_text(&e.to_user_zh(), &[ephemeral_key.as_str()]);
            st.hookup_feedback = Some((safe, true));
            return None;
        }
    };

    let mut rows = Vec::with_capacity(plan.preview.entries.len());
    let (mut any_out_of_allowlist, mut all_verified, mut is_personal) = (false, true, false);
    for ((entry, (_, f)), (exp_auth, exp_models, exp_digest)) in
        plan.preview.entries.iter().zip(per_cli.iter()).zip(digests)
    {
        any_out_of_allowlist |= entry.out_of_allowlist;
        all_verified &= !is_non_official_https(&entry.normalized_base_url);
        is_personal |=
            lookup_plan_cli_route(scope, entry.cli_target).is_some_and(|s| s.is_personal_data_auth);
        rows.push(HookupBatchConfirmRow {
            cli_target: entry.cli_target,
            cli_label: cli_label_static(entry.cli_target),
            resolved_path: entry.resolved_path.clone(),
            will_create: entry.will_create,
            expected_digest: exp_digest,
            expected_auth_digest: exp_auth,
            expected_models_digest: exp_models,
            protocol_label: entry.protocol_label,
            canonical_base_url: entry.normalized_base_url.clone(),
            old_model: entry.old_model.clone(),
            new_model: entry.new_model.clone(),
            out_of_allowlist: entry.out_of_allowlist,
            hard_blocked_reason: None,
            eff_api_mode: f.api_mode.clone(),
            eff_auth_style: f.auth_style.clone(),
            eff_env_key: f.env_key.clone(),
            eff_reasoning_effort: f.reasoning_effort.clone(),
            eff_subagent_model: f.subagent_model.clone(),
            eff_auto_mode_model: f.auto_mode_model.clone(),
            eff_openclaw_agent_id: agent_id.clone(),
        });
    }

    st.hookup_feedback = None;
    Some(HookupConfirmState::Batch(Box::new(
        HookupBatchConfirmState {
            plan_scope: scope,
            region,
            eff_provider: st.hookup_provider.clone(),
            rows,
            masked_key: mask_secret_for_display(&ephemeral_key),
            key_source_note,
            backup_policy: BACKUP_POLICY_LABEL,
            is_personal_data_auth: is_personal,
            any_out_of_allowlist,
            base_url_verified: all_verified,
            hard_blocked_reason: None,
            interactive_checked: false,
            out_of_allowlist_checked: false,
            unofficial_domain_checked: false,
            in_progress: false,
            save_inference_key: st.hookup_save_inference_key,
            scroll_y: 0.0,
            well_max_scroll_dp: Cell::new(0.0),
            well_rect_dp: Cell::new(None),
        },
    )))
}

#[inline(never)]
pub(super) fn execute_hookup_batch_confirm_dyn(
    st: &mut SettingsState,
    data_dir: &Path,
    home_override: Option<&Path>,
    b: HookupBatchConfirmState,
    load_inf_key: &mut LoadInfKeyFn<'_>,
    save_inf_key: &mut SaveInfKeyFn<'_>,
) -> bool {
    if !can_confirm_hookup_batch(&b) {
        st.hookup_confirm = Some(HookupConfirmState::Batch(Box::new(b)));
        st.hookup_feedback = Some(("请先完成合规风险勾选后再确认写入。".into(), true));
        return false;
    }
    let env = HookupEnv::for_home(home_override);
    let home = resolve_home(home_override);
    let all_env = b.rows.iter().all(|r| r.eff_auth_style == "env_key");
    let (effective_key, _) = load_ephemeral_batch_key(st, &b.eff_provider, all_env, load_inf_key);
    let known_ids: Vec<String> = st
        .hookup_catalog_models
        .iter()
        .map(|m| m.id.clone())
        .collect();
    let allowlist_opt = (!known_ids.is_empty()).then_some(known_ids);

    let mut targets = Vec::with_capacity(b.rows.len());
    for row in &b.rows {
        let (cfg_path, oc_paths) =
            match env.resolve_target_path(row.cli_target, &home, &row.eff_openclaw_agent_id) {
                Ok(p) => p,
                Err(e) => {
                    st.hookup_confirm = Some(HookupConfirmState::Batch(Box::new(b)));
                    st.hookup_feedback = Some((e, true));
                    return false;
                }
            };
        let snap = match inspect_existing_cli_state(row.cli_target, &cfg_path) {
            Ok(s) => s,
            Err(e) => {
                st.hookup_confirm = Some(HookupConfirmState::Batch(Box::new(b)));
                st.hookup_feedback = Some((e.to_user_zh(), true));
                return false;
            }
        };
        if snap.digest != row.expected_digest {
            let label = row.cli_label;
            st.hookup_confirm = Some(HookupConfirmState::Batch(Box::new(b)));
            st.hookup_feedback = Some((
                format!("{label} 配置在预览后已被其他程序修改，请重新预览。"),
                true,
            ));
            return false;
        }
        if let Some(ref oc) = oc_paths {
            let ad =
                inspect_optional_json_object(&oc.auth_profiles_path, "OpenClaw auth-profiles.json")
                    .ok();
            let md = inspect_optional_json_object(&oc.models_path, "OpenClaw models.json").ok();
            if ad != row.expected_auth_digest || md != row.expected_models_digest {
                st.hookup_confirm = Some(HookupConfirmState::Batch(Box::new(b)));
                st.hookup_feedback = Some((
                    "OpenClaw 附属配置在预览后已被其他程序修改，请重新预览。".into(),
                    true,
                ));
                return false;
            }
        }
        targets.push(MultiCliTargetInput {
            cli_target: row.cli_target,
            config_path: cfg_path,
            openclaw_paths: oc_paths,
            model: row.new_model.clone(),
            base_url: None,
            api_mode: (!row.eff_api_mode.is_empty()).then(|| row.eff_api_mode.clone()),
            auth_style: (!row.eff_auth_style.is_empty()).then(|| row.eff_auth_style.clone()),
            api_key: if row.eff_auth_style == "env_key" {
                String::new()
            } else {
                effective_key.clone()
            },
            env_key: row.eff_env_key.clone(),
            reasoning_effort: row.eff_reasoning_effort.clone(),
            subagent_model: row.eff_subagent_model.clone(),
            auto_mode_model: row.eff_auto_mode_model.clone(),
            known_allowlist: allowlist_opt.clone(),
            custom_headers: Vec::new(),
        });
    }

    let req = MultiCliApplyRequest {
        plan_scope: b.plan_scope,
        region: b.region.clone(),
        targets,
        confirm_out_of_allowlist: b.out_of_allowlist_checked,
        plan_agreement_required: st.hookup_plan_agreement_required,
    };
    let ui_zcode_running = st.hookup_batch.zcode_running;
    let zcode_fn = |p: &Path| {
        if ui_zcode_running {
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
    };
    let plan = match plan_multi_cli_apply_with_zcode_probe(&req, zcode_fn) {
        Ok(p) => p,
        Err(e) => {
            let safe = redact_secret_in_text(&e.to_user_zh(), &[effective_key.as_str()]);
            st.hookup_confirm = Some(HookupConfirmState::Batch(Box::new(b)));
            st.hookup_feedback = Some((safe, true));
            return false;
        }
    };
    let report = execute_multi_cli_apply_with_zcode_probe(data_dir, &plan, now_secs(), zcode_fn);
    let banner = build_batch_banner_from_report(&report, &effective_key);
    st.hookup_confirm = None;
    st.hookup_feedback = None;
    if report.succeeded && !report.applied_clis.is_empty() {
        if b.save_inference_key && b.base_url_verified && !effective_key.trim().is_empty() {
            let _ = save_inf_key(
                &b.eff_provider,
                st.hookup_plan_account_id.as_deref(),
                &effective_key,
            );
        }
        let _ = persist_hookup_prefs(st, data_dir);
        for row in &b.rows {
            let p = tpm_core::schema::hookup::GenericHookupPrefs {
                model: row.new_model.clone(),
                custom_model: String::new(),
                base_url: row.canonical_base_url.clone(),
                api_mode: row.eff_api_mode.clone(),
                auth_style: row.eff_auth_style.clone(),
                env_key: row.eff_env_key.clone(),
                reasoning_effort: row.eff_reasoning_effort.clone(),
                extra: std::collections::BTreeMap::new(),
            };
            let _ = crate::main_window::settings::hookup_prefs_io::persist_batch_target_pref(
                st,
                data_dir,
                row.cli_target,
                &b.eff_provider,
                b.plan_scope,
                &b.region,
                &p,
            );
        }
        st.hookup_api_key.clear();
        st.revealed_fields.clear();
        st.vault_status.cancel_clear();
        st.hookup_batch.journal = report.journal.filter(|j| j.total_files() > 0);
        st.hookup_batch.banner = Some(banner);
        st.trigger_hookup_success_pulse();
        st.refresh_batch_cli_probes(home_override);
        true
    } else {
        st.hookup_batch.journal = None;
        st.hookup_batch.banner = Some(banner);
        st.refresh_batch_cli_probes(home_override);
        false
    }
}
