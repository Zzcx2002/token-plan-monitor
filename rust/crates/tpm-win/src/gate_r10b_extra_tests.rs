#![forbid(unsafe_code)]

//! Wave R10B-2 Round-2 Blind Review regression tests (`H-1..H-4`, `M-1..M-4`, `L-1..L-3`).
//! Strictly isolated: in-memory `MockBackend`, temp dirs, and `HookupEnv::empty()`.

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::path::PathBuf;

use tiny_skia::Pixmap;
use tpm_core::error::CoreResult;
use tpm_core::hookup::catalog::resolve_catalog_endpoint;
use tpm_core::hookup::matrix::PlanScopeKind;
use tpm_core::presentation::{DARK_PALETTE, LIGHT_PALETTE};
use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::vault::{CredentialVault, Credentials, SecretBackend};

use crate::main_window::action_types::{close_all_dropdowns, dismiss_outside_dropdowns};
use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply_hookup::{
    execute_hookup_confirm_with_vault, hookup_vault_snapshot, load_hookup_key_from_vault,
    prepare_hookup_apply_confirm_with, prepare_hookup_batch_confirm_with, save_hookup_key_to_vault,
};
use crate::main_window::settings::components::{draw_vault_edit_field, VaultEditMeta};
use crate::main_window::settings::hookup_drafts::build_catalog_fetch_request;
use crate::main_window::settings::hookup_paths::HookupEnv;
use crate::main_window::settings::page_hookup::render_hookup_page;
use crate::main_window::settings::page_hookup_confirm::HookupConfirmState;
use crate::main_window::settings::vault_status::{
    current_hookup_clear_target, vault_scope_slug, ClearSecretTarget, CLEAR_SECRET_BUTTON_LABEL,
};
use crate::main_window::settings::{
    SettingsState, EDIT_HOOK_AUTO_MODE_MODEL, EDIT_HOOK_ENV_KEY, EDIT_HOOK_KEY,
    EDIT_HOOK_SUBAGENT_MODEL,
};
use crate::main_window::MainWindowSurface;
use crate::win32_sys::window_class::should_forward_edit_keydown;

#[derive(Default)]
struct MockBackend {
    map: RefCell<BTreeMap<String, String>>,
}

impl SecretBackend for MockBackend {
    fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
        Ok(self.map.borrow().get(username).cloned())
    }
    fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
        self.map
            .borrow_mut()
            .insert(username.to_string(), secret.to_string());
        Ok(())
    }
    fn delete_password(&self, username: &str) -> CoreResult<bool> {
        Ok(self.map.borrow_mut().remove(username).is_some())
    }
}

fn plan_acc(id: &str, prov: &str, scope: &str) -> PlanAccountConfig {
    PlanAccountConfig {
        account_id: id.to_string(),
        provider: prov.to_string(),
        region: "cn-beijing".to_string(),
        label: id.to_string(),
        enabled: true,
        plan_scope: scope.to_string(),
        extra: BTreeMap::new(),
    }
}

fn temp_dir(tag: &str) -> PathBuf {
    let p = std::env::temp_dir().join(format!(
        "tpm-r10b2-r2-{}-{}-{}",
        tag,
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0)
    ));
    let _ = std::fs::create_dir_all(&p);
    p
}

#[test]
fn h1_and_h3_scoped_plan_and_manual_custom_save_then_empty_draft_reuse() {
    let backend = MockBackend::default();
    let tmp = temp_dir("h1h3");
    let (data, home) = (tmp.join("data"), tmp.join("home"));
    let _ = std::fs::create_dir_all(&data);
    let _ = std::fs::create_dir_all(home.join(".claude"));
    let claude_cfg = HookupEnv::empty().claude_settings_path(&home);
    let _ = std::fs::write(&claude_cfg, r#"{"env":{}}"#);

    // Scoped plan apply saves key; empty-draft preview+apply reloads via scoped loader.
    let mut plan = SettingsState {
        hookup_cli: "claude".into(),
        hookup_source_kind: "plan".into(),
        hookup_provider: "bailian".into(),
        hookup_plan_account_id: Some("bl-r2".into()),
        hookup_plan_scope_override: "coding_plan".into(),
        hookup_model: "qwen3-coder-plus".into(),
        hookup_base_url: "https://coding.dashscope.aliyuncs.com/apps/anthropic".into(),
        hookup_api_key: "sk-sp-r2-bailian-key-9999".into(),
        hookup_save_inference_key: true,
        plan_accounts: vec![plan_acc("bl-r2", "bailian", "coding_plan")],
        ..SettingsState::default()
    };
    let snap = hookup_vault_snapshot(&plan);
    let Some(HookupConfirmState::Apply(mut c1)) =
        prepare_hookup_apply_confirm_with(&mut plan, Some(&home), |p, a| {
            load_hookup_key_from_vault(&snap, &backend, p, a)
        })
    else {
        panic!("expected plan apply confirm");
    };
    assert!(c1.save_inference_key);
    c1.interactive_checked = true;
    c1.out_of_allowlist_checked = true;
    plan.hookup_confirm = Some(HookupConfirmState::Apply(c1));
    assert!(execute_hookup_confirm_with_vault(
        &mut plan,
        &data,
        Some(&home),
        &backend
    ));
    assert!(plan.hookup_api_key.is_empty());
    let snap2 = hookup_vault_snapshot(&plan);
    let Some(HookupConfirmState::Apply(c2)) =
        prepare_hookup_apply_confirm_with(&mut plan, Some(&home), |p, a| {
            load_hookup_key_from_vault(&snap2, &backend, p, a)
        })
    else {
        panic!("expected plan empty-draft reload confirm");
    };
    assert_eq!(c2.key_source_note, "已存推理密钥（瞬时读取）");
    assert!(!c2.masked_key.is_empty());

    plan.hookup_batch.selection_initialized = true;
    plan.hookup_batch.selected_clis.insert("claude".into());
    let Some(HookupConfirmState::Batch(b)) =
        prepare_hookup_batch_confirm_with(&mut plan, Some(&home), |p, a| {
            load_hookup_key_from_vault(&snap2, &backend, p, a)
        })
    else {
        panic!("expected plan batch empty-draft reload confirm");
    };
    assert_eq!(b.key_source_note, "已存推理密钥（瞬时读取）");
    assert!(!b.masked_key.is_empty());

    // Manual/custom URL saves on apply (with unofficial_domain_checked), reloads on same origin,
    // and stays isolated on another origin (and never reads plan_inference slots).
    let mut manual = SettingsState {
        hookup_cli: "claude".into(),
        hookup_source_kind: "manual".into(),
        hookup_provider: "custom".into(),
        hookup_base_url: "https://a.example/apps/anthropic".into(),
        hookup_model: "custom-model".into(),
        hookup_api_key: "sk-custom-origin-a-1234".into(),
        hookup_save_inference_key: true,
        ..SettingsState::default()
    };
    let msnap = hookup_vault_snapshot(&manual);
    let Some(HookupConfirmState::Apply(mut m1)) =
        prepare_hookup_apply_confirm_with(&mut manual, Some(&home), |p, a| {
            load_hookup_key_from_vault(&msnap, &backend, p, a)
        })
    else {
        panic!("expected manual confirm");
    };
    assert!(m1.save_inference_key);
    m1.interactive_checked = true;
    m1.unofficial_domain_checked = true;
    manual.hookup_confirm = Some(HookupConfirmState::Apply(m1));
    assert!(execute_hookup_confirm_with_vault(
        &mut manual,
        &data,
        Some(&home),
        &backend
    ));
    assert!(manual.vault_status.hookup_key.saved);
    let msnap2 = hookup_vault_snapshot(&manual);
    let Some(HookupConfirmState::Apply(m2)) =
        prepare_hookup_apply_confirm_with(&mut manual, Some(&home), |p, a| {
            load_hookup_key_from_vault(&msnap2, &backend, p, a)
        })
    else {
        panic!("expected manual reload confirm");
    };
    assert_eq!(m2.key_source_note, "已存推理密钥（瞬时读取）");
    assert!(m2.hard_blocked_reason.is_none());

    manual.hookup_base_url = "https://b.example/apps/anthropic".into();
    let msnap3 = hookup_vault_snapshot(&manual);
    let Some(HookupConfirmState::Apply(m3)) =
        prepare_hookup_apply_confirm_with(&mut manual, Some(&home), |p, a| {
            load_hookup_key_from_vault(&msnap3, &backend, p, a)
        })
    else {
        panic!("expected isolated origin confirm");
    };
    assert_eq!(m3.key_source_note, "未填写密钥");
    assert!(m3.hard_blocked_reason.is_some());

    let _ = std::fs::remove_dir_all(&tmp);
}

#[test]
fn h2_volc_personal_vs_team_vault_and_catalog_scope_isolation() {
    assert_eq!(
        vault_scope_slug(PlanScopeKind::VolcCodingPersonal),
        "coding_plan"
    );
    assert_eq!(
        vault_scope_slug(PlanScopeKind::VolcCodingTeam),
        "coding_plan_team"
    );
    assert_eq!(
        vault_scope_slug(PlanScopeKind::VolcAgentPersonal),
        "agent_plan"
    );
    assert_eq!(
        vault_scope_slug(PlanScopeKind::VolcAgentTeam),
        "agent_plan_team"
    );
    assert_eq!(
        vault_scope_slug(PlanScopeKind::BailianCoding),
        "coding_plan"
    );
    assert_eq!(vault_scope_slug(PlanScopeKind::BailianToken), "token_plan");
    assert_eq!(vault_scope_slug(PlanScopeKind::MimoToken), "token_plan");

    let backend = MockBackend::default();
    let mut personal = SettingsState {
        hookup_source_kind: "plan".into(),
        hookup_provider: "volcengine".into(),
        hookup_plan_account_id: Some("v-all".into()),
        hookup_plan_scope_override: "coding_plan".into(),
        hookup_plan_is_team: false,
        plan_accounts: vec![plan_acc("v-all", "volcengine", "all")],
        ..SettingsState::default()
    };
    let mut team = SettingsState {
        hookup_source_kind: "plan".into(),
        hookup_provider: "volcengine".into(),
        hookup_plan_account_id: Some("v-all".into()),
        hookup_plan_scope_override: "coding_plan".into(),
        hookup_plan_is_team: true,
        plan_accounts: vec![plan_acc("v-all", "volcengine", "all")],
        ..SettingsState::default()
    };
    assert!(save_hookup_key_to_vault(
        &personal,
        &backend,
        "volcengine",
        Some("v-all"),
        "ark-personal-1111"
    )
    .is_ok());
    assert!(save_hookup_key_to_vault(
        &team,
        &backend,
        "volcengine",
        Some("v-all"),
        "ark-team-2222"
    )
    .is_ok());
    assert_eq!(
        load_hookup_key_from_vault(&personal, &backend, "volcengine", Some("v-all")),
        Ok(Some("ark-personal-1111".into()))
    );
    assert_eq!(
        load_hookup_key_from_vault(&team, &backend, "volcengine", Some("v-all")),
        Ok(Some("ark-team-2222".into()))
    );
    assert!(matches!(
        current_hookup_clear_target(&team),
        Some(ClearSecretTarget::HookupPlanInference { ref scope_slug, .. }) if scope_slug == "coding_plan_team"
    ));
    let req_team = build_catalog_fetch_request(&team, false);
    assert_eq!(req_team.plan_scope, "coding_plan_team");
    personal.hookup_plan_scope_override = "agent_plan".into();
    team.hookup_plan_scope_override = "agent_plan".into();
    assert_eq!(
        build_catalog_fetch_request(&team, false).plan_scope,
        "agent_plan_team"
    );

    let ep_a = resolve_catalog_endpoint(
        "https://ark.cn-beijing.volces.com/api/v3",
        "volcengine",
        "agent_plan_team",
        None,
    );
    let ep_c = resolve_catalog_endpoint(
        "https://ark.cn-beijing.volces.com/api/v3",
        "volcengine",
        "coding_plan_team",
        None,
    );
    assert_eq!(
        ep_a.ok().and_then(|e| e.volc_action),
        Some("ListArkAgentPlanModel")
    );
    assert_eq!(
        ep_c.ok().and_then(|e| e.volc_action),
        Some("ListArkCodingPlanModel")
    );
}

#[test]
fn h4_vault_saved_row_clears_input_top_border_by_at_least_4dp() {
    for (is_dark, pal) in [(true, &DARK_PALETTE), (false, &LIGHT_PALETTE)] {
        let mut pm = Pixmap::new(640, 240).unwrap_or_else(|| unreachable!("static pixmap"));
        let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
        let meta = VaultEditMeta {
            saved: true,
            masked_hint: Some("sk-a•••f2c"),
            clear_slot_kind: Some(2),
            clear_armed: false,
            vault_error_zh: None,
        };
        let _ = draw_vault_edit_field(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &mut edits,
            EDIT_HOOK_KEY,
            "推理 API Key",
            "",
            "sk-...",
            meta,
            20.0,
            40.0,
            520.0,
            false,
            None,
            0.0,
            0.0,
            240.0,
            1.0,
            pal,
        );
        let clear_hit = hits
            .iter()
            .find(|h| matches!(h.action, HitAction::SettingsArmClearSecret(2)))
            .map(|h| h.y + h.h);
        let input_top = edits.first().map(|e| e.y_px as f32 - 5.0);
        assert!(
            clear_hit.zip(input_top).is_some_and(|(cb, it)| it - cb >= 4.0),
            "dark={is_dark} expected >=4dp clearance between pill/button and input border: clear_bot={clear_hit:?} input_top={input_top:?}"
        );
        assert!(texts.iter().any(|t| t.text == CLEAR_SECRET_BUTTON_LABEL));
    }
}

#[test]
fn m1_drawer_edits_persist_to_cli_overrides_and_m2_vk_return_forwarded() {
    assert!(should_forward_edit_keydown(0x0D, false));
    assert!(should_forward_edit_keydown(0x0D, true));

    let mut st = SettingsState {
        hookup_source_kind: "plan".into(),
        hookup_provider: "bailian".into(),
        hookup_plan_scope_override: "coding_plan".into(),
        hookup_model: "qwen3-coder-plus".into(),
        ..SettingsState::default()
    };
    st.hookup_batch.expanded_drawer_cli = Some("claude".into());
    st.update_edit_value(EDIT_HOOK_SUBAGENT_MODEL, "claude-sub-ovr".into());
    st.update_edit_value(EDIT_HOOK_AUTO_MODE_MODEL, "claude-auto-ovr".into());
    st.hookup_batch.expanded_drawer_cli = Some("kimi_code".into());
    st.update_edit_value(EDIT_HOOK_ENV_KEY, "KIMI_CUSTOM_ENV".into());

    let c_ovr = st.hookup_batch.cli_overrides.get("claude");
    assert_eq!(
        c_ovr.and_then(|o| o.subagent_model.as_deref()),
        Some("claude-sub-ovr")
    );
    assert_eq!(
        c_ovr.and_then(|o| o.auto_mode_model.as_deref()),
        Some("claude-auto-ovr")
    );
    let k_ovr = st.hookup_batch.cli_overrides.get("kimi_code");
    assert_eq!(
        k_ovr.and_then(|o| o.env_key.as_deref()),
        Some("KIMI_CUSTOM_ENV")
    );

    // Clearing via empty string drops override cleanly to None.
    st.update_edit_value(EDIT_HOOK_ENV_KEY, String::new());
    assert_eq!(
        st.hookup_batch
            .cli_overrides
            .get("kimi_code")
            .and_then(|o| o.env_key.as_deref()),
        None
    );
}

#[test]
fn m3_account_dropdown_closes_on_outside_click_and_escape() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    mw.settings.hookup_batch.account_dropdown_open = true;
    dismiss_outside_dropdowns(&mut mw, &HitAction::SettingsToggleHookupAccountDropdown);
    assert!(mw.settings.hookup_batch.account_dropdown_open);
    dismiss_outside_dropdowns(&mut mw, &HitAction::SettingsSelectHookupPlanAccount(0));
    assert!(mw.settings.hookup_batch.account_dropdown_open);
    dismiss_outside_dropdowns(&mut mw, &HitAction::None);
    assert!(!mw.settings.hookup_batch.account_dropdown_open);

    mw.settings.hookup_batch.account_dropdown_open = true;
    assert!(close_all_dropdowns(&mut mw));
    assert!(!mw.settings.hookup_batch.account_dropdown_open);
    mw.hide();
    Ok(())
}

#[test]
fn m4_manual_multi_cli_rejected_and_single_override_projected() {
    let tmp = temp_dir("m4");
    let mut st = SettingsState {
        hookup_source_kind: "manual".into(),
        hookup_provider: "custom".into(),
        hookup_base_url: "https://a.example/apps/anthropic".into(),
        hookup_model: "base-model".into(),
        hookup_api_key: "sk-m4-test-1234".into(),
        hookup_cli: "claude".into(),
        ..SettingsState::default()
    };
    st.hookup_batch.selection_initialized = true;
    st.hookup_batch.selected_clis.insert("claude".into());
    st.hookup_batch.selected_clis.insert("codex".into());
    assert!(prepare_hookup_batch_confirm_with(&mut st, Some(&tmp), |_, _| Ok(None)).is_none());
    assert!(st
        .hookup_feedback
        .as_ref()
        .is_some_and(|(m, err)| *err && m.contains("仅勾选 1 个客户端")));

    st.hookup_batch.cli_overrides.insert(
        "claude".into(),
        crate::main_window::settings::hookup_batch_state::CliDrawerOverride {
            model_override: Some("single-override-model".into()),
            ..Default::default()
        },
    );
    let Some(HookupConfirmState::Apply(c)) =
        prepare_hookup_apply_confirm_with(&mut st, Some(&tmp), |_, _| Ok(None))
    else {
        panic!("expected manual single confirm");
    };
    assert!(c.hard_blocked_reason.is_none());
    assert_eq!(c.new_model, "single-override-model");
    let _ = std::fs::remove_dir_all(&tmp);
}

#[test]
fn l1_l2_l3_provider_switch_copy_and_empty_reveal_relock() -> CoreResult<()> {
    let backend = MockBackend::default();
    let cv = CredentialVault::new(&backend);
    cv.save_plan_credentials("volcengine", &Credentials::new("ak-v", "sk-v")?, Some("v1"))?;

    // L-1: mismatched acc_provider clears stale plan_account Vault badge.
    let mut st = SettingsState {
        plan_accounts: vec![plan_acc("v1", "volcengine", "coding_plan")],
        selected_plan_idx: 0,
        acc_provider: "volcengine".into(),
        ..SettingsState::default()
    };
    st.refresh_plan_vault_status_with(&backend);
    assert!(st.vault_status.plan_account.saved);
    st.acc_provider = "bailian".into();
    st.refresh_plan_vault_status_with(&backend);
    assert!(!st.vault_status.plan_account.saved && st.vault_status.plan_ak_hint.is_none());

    // L-2: MiMo plan URL hint omits /api/v3 while Volcengine displays it.
    let mut pm = Pixmap::new(820, 900).unwrap_or_else(|| unreachable!("static pixmap"));
    let mut render_texts = |s: &SettingsState| -> Vec<String> {
        let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
        let _ = render_hookup_page(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &mut edits,
            s,
            None,
            true,
            16.0,
            16.0,
            700.0,
            0.0,
            900.0,
            1.0,
            &DARK_PALETTE,
        );
        texts.into_iter().map(|t| t.text).collect()
    };
    let mut hk = SettingsState {
        hookup_source_kind: "plan".into(),
        hookup_provider: "xiaomi_mimo".into(),
        hookup_base_url: "https://token-plan-cn.xiaomimimo.com/anthropic".into(),
        ..SettingsState::default()
    };
    let mimo_t = render_texts(&hk);
    assert!(mimo_t.iter().any(|t| t.contains("官方套餐专属端点")));
    assert!(!mimo_t.iter().any(|t| t.contains("/api/v3")));
    hk.hookup_provider = "volcengine".into();
    hk.hookup_base_url = "https://ark.cn-beijing.volces.com/api/coding".into();
    assert!(render_texts(&hk).iter().any(|t| t.contains("/api/v3")));

    // L-3: clearing a sensitive EDIT removes it from revealed_fields.
    hk.hookup_api_key = "secret".into();
    hk.revealed_fields.insert(EDIT_HOOK_KEY);
    hk.update_edit_value(EDIT_HOOK_KEY, String::new());
    assert!(!hk.revealed_fields.contains(&EDIT_HOOK_KEY));
    Ok(())
}
