#![forbid(unsafe_code)]

//! Hookup sub-tab dispatch & connectivity test preflight extracted from `settings/dispatch.rs`.

use std::path::Path;

use tpm_core::vault::slots::guard_mimo_plan_key;

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply::confirm_fetch_models_action;
use crate::main_window::settings::apply_hookup::{
    execute_hookup_batch_undo_action, prepare_hookup_apply_confirm_with,
    prepare_hookup_batch_confirm_with, prepare_hookup_restore_confirm,
};
use crate::main_window::settings::connectivity::{
    spawn_connectivity_test_async, ConnectivityProbeRequest,
};
use crate::main_window::settings::dispatch::SettingsEffect;
use crate::main_window::settings::hookup_drafts::{
    build_catalog_fetch_request, derive_hookup_url_from_matrix, save_current_hookup_draft,
    seed_hookup_fields_for_context,
};
use crate::main_window::settings::hookup_probe::{
    hookup_eligible_plan_accounts, is_hookup_eligible_provider,
};
use crate::main_window::settings::page_hookup_confirm::HookupConfirmState;
use crate::main_window::settings::page_hookup_ide::{
    resolve_ide_copy_base_url, resolve_ide_copy_model,
};
use crate::main_window::settings::security::{
    is_non_official_https, normalize_plan_scope, validate_plan_base_url,
};
use crate::main_window::settings::{
    friendly_provider_label, SettingsState, EDIT_ACC_BASE_URL, EDIT_ACC_KEY, EDIT_ACC_SK,
};
use crate::win32_sys::clipboard::set_clipboard_text;
use crate::win32_sys::dynload::Hwnd;

/// Pre-flight validation and single-shot async dispatch for `"测试连通性"` (`P0-7`/`B-07`/`B-08`).
pub(super) fn handle_test_connectivity(st: &mut SettingsState, owner: Hwnd) {
    if let Err(msg) = validate_plan_base_url(&st.acc_provider, &st.acc_base_url) {
        st.raise_validation_error(EDIT_ACC_BASE_URL, msg);
        return;
    }
    let scope = match normalize_plan_scope(&st.acc_provider, &st.acc_plan_scope) {
        Ok(s) => s,
        Err(msg) => {
            st.status_feedback = Some((msg, true));
            return;
        }
    };
    let saved_account_id = st
        .plan_accounts
        .get(st.selected_plan_idx)
        .filter(|a| a.provider == st.acc_provider)
        .map(|a| a.account_id.clone());
    let ak_empty = st.acc_key.trim().is_empty();
    let sk_empty = st.acc_sk.trim().is_empty();
    match st.acc_provider.as_str() {
        "volcengine" | "bailian" => {
            if ak_empty && !sk_empty {
                st.raise_validation_error(
                    EDIT_ACC_KEY,
                    "填写 Secret Access Key 时必须同时填写 Access Key ID",
                );
                return;
            }
            if !ak_empty && sk_empty {
                st.raise_validation_error(
                    EDIT_ACC_SK,
                    "填写 Access Key ID 时必须同时填写 Secret Access Key",
                );
                return;
            }
            if ak_empty && saved_account_id.is_none() {
                st.status_feedback = Some((
                    "请先填写 Access Key ID 和 Secret Access Key 再测试连通性。".to_string(),
                    true,
                ));
                return;
            }
        }
        "xiaomi_mimo" => {
            if !ak_empty {
                if let Err(e) = guard_mimo_plan_key(&st.acc_key) {
                    st.raise_validation_error(EDIT_ACC_KEY, e.to_string());
                    return;
                }
            } else if saved_account_id.is_none() {
                st.status_feedback = Some(("请先填写 API Key 再测试连通性。".to_string(), true));
                return;
            }
        }
        "antigravity" | "codex" => {}
        _ => {
            st.status_feedback = Some(("暂不支持测试该服务商连通性。".to_string(), true));
            return;
        }
    }
    st.acc_connectivity_gen = st.acc_connectivity_gen.saturating_add(1);
    let label = friendly_provider_label(&st.acc_provider);
    st.status_feedback = Some((format!("正在测试 {label} 连通性…"), false));
    let req = ConnectivityProbeRequest {
        provider: st.acc_provider.clone(),
        region: st.acc_region.clone(),
        plan_scope: scope.to_string(),
        base_url: st.acc_base_url.trim().to_string(),
        saved_account_id,
        draft_ak: st.acc_key.trim().to_string(),
        draft_sk: st.acc_sk.trim().to_string(),
    };
    spawn_connectivity_test_async(st.acc_connectivity_gen, req, owner as usize);
}

impl SettingsState {
    /// Discrete blur/Enter refresh for custom-URL Vault presence (`D-51`, zero per-keystroke I/O).
    pub fn on_edit_blur(&mut self, id: u16) -> bool {
        if id == crate::main_window::settings::EDIT_HOOK_BASE_URL
            && self.hookup_source_kind == "manual"
            && self.hookup_provider == "custom"
        {
            self.refresh_hookup_vault_status_prod();
            return true;
        }
        false
    }
}

/// Dispatch all Settings Page 5 (`Agent 接入`) hit actions with 9-point invalidation.
#[inline(never)]
pub(super) fn dispatch_hookup_hit(
    st: &mut SettingsState,
    hit: &HitAction,
    data_dir: Option<&Path>,
    owner: Hwnd,
) -> Option<SettingsEffect> {
    let eff = match hit {
        HitAction::SettingsSelectHookupCli(cli) => {
            save_current_hookup_draft(st);
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            st.hookup_cli = cli.clone();
            st.hookup_status_badge =
                crate::main_window::settings::hookup_probe::probe_cli_hookup_badge(cli);
            st.hookup_feedback = None;
            crate::main_window::settings::hookup_prefs_io::apply_cli_or_mode_reset(st, cli, None);
            seed_hookup_fields_for_context(st, None, data_dir);
            st.invalidate_hookup_models_fetch(data_dir);
            st.reset_hookup_dd_scroll();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupProvider(p) => {
            save_current_hookup_draft(st);
            st.hookup_api_key.clear();
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            st.hookup_batch.account_dropdown_open = false;
            st.hookup_provider = p.clone();
            st.hookup_reuse_mimo_key = false;
            crate::main_window::settings::hookup_prefs_io::apply_provider_switch_reset(st, p);
            if p == "custom" && st.hookup_source_kind == "plan" {
                st.hookup_source_kind = "manual".to_string();
                st.hookup_plan_account_id = None;
            } else if st.hookup_source_kind == "plan" {
                let matched = {
                    let eligible = hookup_eligible_plan_accounts(st);
                    eligible
                        .iter()
                        .find(|(_, a)| a.provider == *p && a.enabled)
                        .or_else(|| eligible.iter().find(|(_, a)| a.provider == *p))
                        .map(|(_, a)| a.account_id.clone())
                };
                st.hookup_plan_account_id = matched;
            } else {
                st.hookup_plan_account_id = None;
            }
            seed_hookup_fields_for_context(st, None, data_dir);
            st.invalidate_hookup_models_fetch(data_dir);
            st.reset_hookup_dd_scroll();
            st.hookup_batch.clear_journal_and_banner();
            st.refresh_hookup_vault_status_prod();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupSource(s) => {
            save_current_hookup_draft(st);
            st.hookup_api_key.clear();
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            st.hookup_batch.account_dropdown_open = false;
            st.hookup_source_kind = s.clone();
            st.hookup_batch.clear_journal_and_banner();
            if s == "proxy" {
                st.hookup_plan_account_id = None;
                st.hookup_reuse_mimo_key = false;
                st.hookup_base_url = derive_hookup_url_from_matrix(st);
                st.invalidate_hookup_models_fetch(data_dir);
                st.reset_hookup_dd_scroll();
                st.hookup_feedback = Some((
                    "已填入本地按量代理地址（套餐模式禁止接入本地代理）。".to_string(),
                    false,
                ));
            } else if s == "plan" {
                let target = {
                    let eligible = hookup_eligible_plan_accounts(st);
                    st.hookup_plan_account_id
                        .as_deref()
                        .and_then(|id| eligible.iter().find(|(_, a)| a.account_id == id))
                        .or_else(|| {
                            eligible
                                .iter()
                                .find(|(idx, _)| *idx == st.selected_plan_idx)
                        })
                        .or_else(|| eligible.first())
                        .map(|(_, acc)| (*acc).clone())
                };
                if let Some(acc) = target {
                    let cli = st.hookup_cli.clone();
                    st.apply_plan_account_to_hookup(&acc, Some(&cli), data_dir);
                    st.reset_hookup_dd_scroll();
                } else {
                    st.hookup_plan_account_id = None;
                    st.hookup_base_url = derive_hookup_url_from_matrix(st);
                    st.invalidate_hookup_models_fetch(data_dir);
                    st.reset_hookup_dd_scroll();
                }
            } else {
                st.hookup_plan_account_id = None;
                st.invalidate_hookup_models_fetch(data_dir);
                st.reset_hookup_dd_scroll();
            }
            st.refresh_hookup_vault_status_prod();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupPlanAccount(i) => {
            st.hookup_batch.account_dropdown_open = false;
            if let Some(acc) = st
                .plan_accounts
                .get(*i)
                .filter(|a| is_hookup_eligible_provider(&a.provider))
                .cloned()
            {
                let cli = st.hookup_cli.clone();
                st.apply_plan_account_to_hookup(&acc, Some(&cli), data_dir);
                st.reset_hookup_dd_scroll();
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupPlanScope(sc) => {
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            st.hookup_plan_scope_override = sc.clone();
            let cli = st.hookup_cli.clone();
            crate::main_window::settings::hookup_prefs_io::apply_cli_or_mode_reset(st, &cli, None);
            st.invalidate_hookup_models_fetch(data_dir);
            st.reset_hookup_dd_scroll();
            st.hookup_batch.clear_journal_and_banner();
            st.refresh_hookup_vault_status_prod();
            SettingsEffect::None
        }
        HitAction::SettingsSelectBailianCodingEndpoint(ep) => {
            crate::main_window::settings::hookup_prefs_io::select_bailian_coding_endpoint(
                st, ep, data_dir,
            );
            st.invalidate_hookup_models_fetch(data_dir);
            st.reset_hookup_dd_scroll();
            st.hookup_batch.clear_journal_and_banner();
            SettingsEffect::None
        }
        HitAction::SettingsToggleHookupTeamPlan => {
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            st.hookup_plan_is_team = !st.hookup_plan_is_team;
            let cli = st.hookup_cli.clone();
            crate::main_window::settings::hookup_prefs_io::apply_cli_or_mode_reset(st, &cli, None);
            st.invalidate_hookup_models_fetch(data_dir);
            st.reset_hookup_dd_scroll();
            st.hookup_batch.clear_journal_and_banner();
            st.refresh_hookup_vault_status_prod();
            SettingsEffect::None
        }
        HitAction::SettingsToggleHookupSaveInferenceKey => {
            st.hookup_save_inference_key = !st.hookup_save_inference_key;
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupOpenclawAgent(id) => {
            st.hookup_openclaw_agent_id = id.clone();
            SettingsEffect::None
        }
        HitAction::SettingsOpenHookupConfigDir => {
            match crate::main_window::settings::hookup_probe::open_cli_config_dir(&st.hookup_cli) {
                Ok(dir) => {
                    st.hookup_feedback = Some((format!("已打开配置目录：{}", dir.display()), false))
                }
                Err(e) => st.hookup_feedback = Some((e, true)),
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleMimoReuse => {
            // D-HM-3: write reuse is disabled for Xiaomi MiMo.
            st.hookup_reuse_mimo_key = false;
            SettingsEffect::None
        }
        HitAction::SettingsFetchHookupModels => {
            if st.hookup_models_in_flight {
                return Some(SettingsEffect::None);
            }
            let is_non_official =
                st.hookup_source_kind != "proxy" && is_non_official_https(&st.hookup_base_url);
            if !confirm_fetch_models_action(st, owner) {
                return Some(SettingsEffect::None);
            }
            st.hookup_models_gen = st.hookup_models_gen.saturating_add(1);
            st.hookup_models_in_flight = true;
            st.hookup_plan_agreement_required = false;
            let req = build_catalog_fetch_request(st, is_non_official);
            SettingsEffect::FetchModelsAsync {
                gen: st.hookup_models_gen,
                req: Box::new(req),
            }
        }
        HitAction::SettingsToggleHookupModelDropdown => {
            let next = !st.hookup_model_dropdown_open;
            st.set_hookup_model_dropdown(next);
            st.reset_hookup_dd_scroll();
            SettingsEffect::None
        }
        HitAction::SettingsToggleHookupMixedModels => {
            st.hookup_mixed_models_expanded = !st.hookup_mixed_models_expanded;
            st.reset_hookup_dd_scroll();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupModel(m) => {
            st.hookup_model = m.clone();
            st.set_hookup_model_dropdown(false);
            st.reset_hookup_dd_scroll();
            SettingsEffect::None
        }
        HitAction::SettingsRestoreHookup => {
            st.hookup_confirm = prepare_hookup_restore_confirm(st, None);
            SettingsEffect::None
        }
        HitAction::SettingsToggleConfirmInteractive => {
            match st.hookup_confirm.as_mut() {
                Some(HookupConfirmState::Apply(c)) => {
                    c.interactive_checked = !c.interactive_checked
                }
                Some(HookupConfirmState::Batch(b)) => {
                    b.interactive_checked = !b.interactive_checked
                }
                _ => {}
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleConfirmOutOfAllowlist => {
            match st.hookup_confirm.as_mut() {
                Some(HookupConfirmState::Apply(c)) => {
                    c.out_of_allowlist_checked = !c.out_of_allowlist_checked
                }
                Some(HookupConfirmState::Batch(b)) => {
                    b.out_of_allowlist_checked = !b.out_of_allowlist_checked
                }
                _ => {}
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleConfirmUnofficialDomain => {
            match st.hookup_confirm.as_mut() {
                Some(HookupConfirmState::Apply(c)) => {
                    c.unofficial_domain_checked = !c.unofficial_domain_checked
                }
                Some(HookupConfirmState::Batch(b)) => {
                    b.unofficial_domain_checked = !b.unofficial_domain_checked
                }
                _ => {}
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleBatchCli(cli_id) => {
            st.hookup_batch.toggle_cli(cli_id);
            if let Some(dir) = data_dir {
                let _ =
                    crate::main_window::settings::hookup_prefs_io::persist_batch_selection(st, dir);
            }
            SettingsEffect::None
        }
        HitAction::SettingsBatchSelectInstalled => {
            st.hookup_batch.select_installed_only();
            if let Some(dir) = data_dir {
                let _ =
                    crate::main_window::settings::hookup_prefs_io::persist_batch_selection(st, dir);
            }
            SettingsEffect::None
        }
        HitAction::SettingsBatchSelectAll => {
            st.hookup_batch.select_all();
            if let Some(dir) = data_dir {
                let _ =
                    crate::main_window::settings::hookup_prefs_io::persist_batch_selection(st, dir);
            }
            SettingsEffect::None
        }
        HitAction::SettingsBatchClearAll => {
            st.hookup_batch.clear_all();
            if let Some(dir) = data_dir {
                let _ =
                    crate::main_window::settings::hookup_prefs_io::persist_batch_selection(st, dir);
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleTargetDrawer(cli_id) => {
            st.revealed_fields.clear();
            st.vault_status.cancel_clear();
            st.hookup_batch.toggle_drawer(cli_id);
            if st.hookup_batch.expanded_drawer_cli.as_deref() == Some(cli_id.as_str()) {
                st.hookup_cli = cli_id.clone();
                crate::main_window::settings::hookup_prefs_io::apply_cli_or_mode_reset(
                    st, cli_id, None,
                );
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleCliModelOverride(cli_id) => {
            let entry = st
                .hookup_batch
                .cli_overrides
                .entry(cli_id.clone())
                .or_default();
            if entry.model_override.is_some() {
                entry.model_override = None;
            } else {
                entry.model_override = Some(st.hookup_model.clone());
            }
            SettingsEffect::None
        }
        HitAction::SettingsClearCliOverride(cli_id) => {
            st.hookup_batch.cli_overrides.remove(cli_id);
            SettingsEffect::None
        }
        HitAction::SettingsReprobeZcode => {
            st.refresh_batch_cli_probes(None);
            if st.hookup_batch.zcode_running {
                st.hookup_feedback = Some((
                    tpm_core::hookup::zcode_probe::ZCODE_RUNNING_BLOCK_MSG.to_string(),
                    true,
                ));
            } else {
                st.hookup_feedback = Some((
                    "已重新检测：ZCode 未运行，可以安全写入。".to_string(),
                    false,
                ));
            }
            SettingsEffect::None
        }
        HitAction::SettingsToggleHookupKeyRow => {
            st.hookup_key_row_collapsed = !st.hookup_key_row_collapsed;
            SettingsEffect::None
        }
        HitAction::SettingsToggleHookupAccountDropdown => {
            st.hookup_batch.account_dropdown_open = !st.hookup_batch.account_dropdown_open;
            SettingsEffect::None
        }
        HitAction::SettingsToggleBatchUninstalledExpand(cli_id) => {
            st.hookup_batch.toggle_expand_uninstalled(cli_id);
            SettingsEffect::None
        }
        HitAction::SettingsPreviewBatchHookup => {
            let snap = crate::main_window::settings::apply_hookup_ext::hookup_vault_snapshot(st);
            let loader = |p: &str, a: Option<&str>| {
                if !crate::main_window::settings::vault_status::can_touch_real_vault() {
                    return Ok(None);
                }
                let kr = tpm_core::vault::WinVaultKeyring::production();
                crate::main_window::settings::apply_hookup_ext::load_hookup_key_from_vault(
                    &snap, &kr, p, a,
                )
            };
            if st.hookup_source_kind != "plan" && st.hookup_batch.selected_ordered().len() == 1 {
                st.hookup_cli = st.hookup_batch.selected_ordered()[0].to_string();
                st.hookup_confirm = prepare_hookup_apply_confirm_with(st, None, loader);
            } else {
                st.hookup_confirm = prepare_hookup_batch_confirm_with(st, None, loader);
            }
            SettingsEffect::None
        }
        HitAction::SettingsUndoBatchHookup => {
            if let Some(dir) = data_dir {
                let _ = execute_hookup_batch_undo_action(st, dir);
            }
            SettingsEffect::None
        }
        HitAction::SettingsDismissBatchBanner => {
            st.hookup_batch.clear_journal_and_banner();
            SettingsEffect::None
        }
        HitAction::SettingsConfirmHookup => {
            crate::main_window::settings::apply_hookup_probe_gate::dispatch_confirm_hookup(
                st, data_dir,
            )
        }
        HitAction::SettingsCancelHookupConfirm => {
            st.hookup_confirm = None;
            st.hookup_feedback = Some(("已取消操作".to_string(), false));
            SettingsEffect::None
        }
        HitAction::SettingsCopyIdeBaseUrl => {
            let url = resolve_ide_copy_base_url(st);
            if url.is_empty() {
                st.hookup_feedback = Some(("当前未选择官方套餐，无法复制端点。".to_string(), true));
            } else {
                let _ = set_clipboard_text(owner, &url);
                st.hookup_feedback =
                    Some(("已复制官方套餐专属端点（不含密钥）。".to_string(), false));
            }
            SettingsEffect::None
        }
        HitAction::SettingsCopyIdeModel => {
            let model = resolve_ide_copy_model(st);
            if model.is_empty() {
                st.hookup_feedback = Some(("当前未选择模型 ID。".to_string(), true));
            } else {
                let _ = set_clipboard_text(owner, model);
                st.hookup_feedback = Some(("已复制模型 ID（不含密钥）。".to_string(), false));
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupApiMode(m) => {
            st.hookup_api_mode = m.clone();
            if let Some(cli) = st.hookup_batch.expanded_drawer_cli.clone() {
                st.hookup_batch
                    .cli_overrides
                    .entry(cli)
                    .or_default()
                    .api_mode = Some(m.clone());
            }
            if st.hookup_source_kind == "plan" || st.hookup_source_kind == "proxy" {
                let cli = st.hookup_cli.clone();
                crate::main_window::settings::hookup_prefs_io::apply_cli_or_mode_reset(
                    st,
                    &cli,
                    Some(m),
                );
            }
            st.invalidate_hookup_models_fetch(data_dir);
            st.reset_hookup_dd_scroll();
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupAuthStyle(a) => {
            st.hookup_auth_style = a.clone();
            if let Some(cli) = st.hookup_batch.expanded_drawer_cli.clone() {
                st.hookup_batch
                    .cli_overrides
                    .entry(cli)
                    .or_default()
                    .auth_style = Some(a.clone());
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupEffort(e) => {
            st.hookup_reasoning_effort = e.clone();
            if let Some(cli) = st.hookup_batch.expanded_drawer_cli.clone() {
                st.hookup_batch
                    .cli_overrides
                    .entry(cli)
                    .or_default()
                    .reasoning_effort = Some(e.clone());
            }
            SettingsEffect::None
        }
        HitAction::SettingsSelectHookupRegion(r) => {
            st.hookup_region_override = r.clone();
            let scope = crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind(st)
                .map(tpm_core::hookup::matrix::PlanScopeKind::plan_type_str)
                .unwrap_or("");
            st.hookup_base_url =
                crate::main_window::settings::page_hookup_adv::effective_hookup_base_url_for_mode(
                    &st.hookup_provider,
                    &st.hookup_cli,
                    &st.hookup_api_mode,
                    scope,
                    r,
                    &st.hookup_base_url,
                );
            st.invalidate_hookup_models_fetch(data_dir);
            st.reset_hookup_dd_scroll();
            SettingsEffect::None
        }
        _ => return None,
    };
    Some(eff)
}
