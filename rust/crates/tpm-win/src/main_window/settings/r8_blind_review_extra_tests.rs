#![forbid(unsafe_code)]

//! Adversarial regression tests for Wave R8-1 blind-review fixes (`M-3..M-5`, `L-1..L-5`).

use std::path::PathBuf;

use tiny_skia::Pixmap;
use tpm_core::hookup::catalog::save_models_cache;
use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
use tpm_core::hookup::codex_cli::resolve_codex_config_path;
use tpm_core::hookup::matrix::{
    ENTERPRISE_DATA_PRIVACY_NOTICE, GENERAL_INTERACTIVE_NOTICE, PERSONAL_DATA_PRIVACY_NOTICE,
};
use tpm_core::presentation::resolve_palette;

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply_hookup::{
    execute_hookup_confirm_with, prepare_hookup_apply_confirm_with,
};
use crate::main_window::settings::dispatch::dispatch_settings_hit;
use crate::main_window::settings::page_hookup::render_hookup_page;
use crate::main_window::settings::page_hookup_confirm::{
    render_hookup_confirm_card, HookupApplyConfirmState, HookupConfirmState,
};
use crate::main_window::settings::page_hookup_models::draw_catalog_meta_and_dropdown;
use crate::main_window::settings::r8_blind_review_tests::{approve_apply, mk_plan, TempGuard};
use crate::main_window::settings::{SettingsState, EDIT_HOOK_KEY};

#[test]
fn m3_confirm_card_600dp_slot2_footer_not_truncated() -> Result<(), String> {
    let mut pm = Pixmap::new(700, 900).ok_or_else(|| "pixmap alloc failed".to_string())?;
    for is_personal in [true, false] {
        let confirm = HookupConfirmState::Apply(Box::new(HookupApplyConfirmState {
            cli_target: "claude",
            cli_label: "Claude Code",
            resolved_path: PathBuf::from("C:\\demo\\.claude\\settings.json"),
            will_create: false,
            expected_digest: "abc".to_string(),
            expected_auth_digest: None,
            expected_models_digest: None,
            protocol_label: "Anthropic",
            canonical_base_url: "https://ark.cn-beijing.volces.com/api/plan".to_string(),
            billing_attribution: "套餐抵扣",
            old_model: None,
            new_model: "custom-model".to_string(),
            masked_key: "sk-ab•••9f2c".to_string(),
            key_source_note: "当前输入密钥",
            backup_policy: "备份",
            is_personal_data_auth: is_personal,
            out_of_allowlist: true,
            base_url_verified: true,
            hard_blocked_reason: Some("该账号已禁用".to_string()),
            interactive_checked: false,
            out_of_allowlist_checked: false,
            unofficial_domain_checked: false,
            in_progress: false,
            eff_provider: "volcengine".to_string(),
            eff_api_mode: String::new(),
            eff_auth_style: "api_key".to_string(),
            eff_env_key: String::new(),
            eff_reasoning_effort: String::new(),
            eff_subagent_model: String::new(),
            eff_auto_mode_model: String::new(),
            eff_openclaw_agent_id: "default".to_string(),
            save_inference_key: false,
        }));
        let (mut texts, mut hits) = (Vec::new(), Vec::new());
        let h = render_hookup_confirm_card(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &confirm,
            None,
            false,
            16.0,
            12.0,
            600.0,
            1.0,
            resolve_palette(false),
        );
        let joined: String = texts.iter().map(|t| t.text.as_str()).collect();
        let expected_privacy = if is_personal {
            PERSONAL_DATA_PRIVACY_NOTICE
        } else {
            ENTERPRISE_DATA_PRIVACY_NOTICE
        };
        assert!(joined.contains(expected_privacy));
        assert!(joined.contains(GENERAL_INTERACTIVE_NOTICE));
        let max_bottom = texts.iter().map(|t| t.y + t.max_h).fold(0.0_f32, f32::max);
        assert!(12.0 + h >= max_bottom + 8.0);
    }
    Ok(())
}

#[test]
fn m4_plan_source_and_account_push_load_models_cache() -> Result<(), String> {
    let data = TempGuard::new("m4")?;
    let url = "https://ark.cn-beijing.volces.com/api/coding/v3/models";
    save_models_cache(
        data.path(),
        "volcengine",
        "claude",
        url,
        &["cached-alpha-1".to_string()],
        1_700_000_000.0,
    )
    .map_err(|e| e.to_string())?;
    let acc = mk_plan("volc", "volcengine", "cn-beijing", "coding_plan");
    let mut st = SettingsState {
        plan_accounts: vec![acc],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "manual".to_string(),
        ..SettingsState::default()
    };

    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupSource("plan".to_string()),
        Some(data.path()),
        std::ptr::null_mut(),
    );
    assert_eq!(st.hookup_models_source, ModelListSource::LocalCache);
    assert!(st
        .hookup_catalog_models
        .iter()
        .any(|m| m.id == "cached-alpha-1"));

    st.hookup_models_source = ModelListSource::Empty;
    st.hookup_catalog_models.clear();
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsPushPlanToHookup(0),
        Some(data.path()),
        std::ptr::null_mut(),
    );
    assert_eq!(st.hookup_models_source, ModelListSource::LocalCache);
    assert!(st
        .hookup_catalog_models
        .iter()
        .any(|m| m.id == "cached-alpha-1"));
    Ok(())
}

#[test]
fn m5_codex_mimo_provider_id_non_beijing_volc_claude_and_custom_source() -> Result<(), String> {
    let data = TempGuard::new("m5d")?;
    let home = TempGuard::new("m5h")?;
    let mut st = SettingsState {
        plan_accounts: vec![mk_plan("mimo", "xiaomi_mimo", "cn", "token_plan")],
        hookup_cli: "codex".to_string(),
        hookup_provider: "xiaomi_mimo".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("mimo".to_string()),
        hookup_plan_scope_override: "token_plan".to_string(),
        hookup_base_url: "https://token-plan-cn.xiaomimimo.com/v1".to_string(),
        hookup_model: "mimo-v2-pro".to_string(),
        hookup_api_mode: "chat".to_string(),
        hookup_auth_style: "bearer".to_string(),
        hookup_api_key: "tp-test-codex-1234".to_string(),
        ..SettingsState::default()
    };
    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None));
    approve_apply(&mut st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    let codex_cfg = std::fs::read_to_string(resolve_codex_config_path(None, home.path()))
        .map_err(|e| e.to_string())?;
    assert!(codex_cfg.contains("[model_providers.tpm-mimo]"));

    let mut sh_st = SettingsState {
        plan_accounts: vec![mk_plan("vsh", "volcengine", "cn-shanghai", "coding_plan")],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("vsh".to_string()),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_base_url: "https://ark.cn-shanghai.volces.com/api/coding".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_auth_style: "api_key".to_string(),
        hookup_api_key: "sk-shanghai-1234".to_string(),
        ..SettingsState::default()
    };
    let Some(HookupConfirmState::Apply(c)) =
        prepare_hookup_apply_confirm_with(&mut sh_st, Some(home.path()), |_, _| Ok(None))
    else {
        return Err("expected claude shanghai preview".to_string());
    };
    assert!(
        c.hard_blocked_reason.is_none(),
        "blocked: {:?}",
        c.hard_blocked_reason
    );

    let _ = dispatch_settings_hit(
        &mut sh_st,
        &HitAction::SettingsSelectHookupProvider("custom".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(sh_st.hookup_source_kind, "manual");
    assert!(sh_st.hookup_plan_account_id.is_none());
    Ok(())
}

#[test]
fn l1_l3_l4_l5_alignment_placeholder_badge_and_key_guard() -> Result<(), String> {
    let mut pm = Pixmap::new(760, 700).ok_or_else(|| "pixmap alloc failed".to_string())?;
    let mut st = SettingsState {
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_model_dropdown_open: true,
        hookup_models_source: ModelListSource::Empty,
        hookup_catalog_models: vec![
            CatalogModelEntry {
                id: "model-with-mult".to_string(),
                label: "model-with-mult".to_string(),
                lightweight: false,
                multiplier: Some(1.5),
            },
            CatalogModelEntry {
                id: "model-no-mult".to_string(),
                label: "model-no-mult".to_string(),
                lightweight: false,
                multiplier: None,
            },
        ],
        ..SettingsState::default()
    };
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let _ = draw_catalog_meta_and_dropdown(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        None,
        false,
        16.0,
        16.0,
        640.0,
        1.0,
        resolve_palette(false),
    );
    assert!(texts.iter().any(|t| t.text == "内置目录回退"));
    assert!(texts.iter().all(|t| t.text != "未查询"));
    let x1 = texts
        .iter()
        .find(|t| t.text == "model-with-mult")
        .map(|t| t.x);
    let x2 = texts
        .iter()
        .find(|t| t.text == "model-no-mult")
        .map(|t| t.x);
    assert!(
        x1.is_some() && x1 == x2,
        "expected aligned model_id x: {x1:?} vs {x2:?}"
    );

    st.hookup_provider = "xiaomi_mimo".to_string();
    st.hookup_model_dropdown_open = false;
    let (mut th, mut hh, mut eh) = (Vec::new(), Vec::new(), Vec::new());
    let _ = render_hookup_page(
        &mut pm.as_mut(),
        &mut th,
        &mut hh,
        &mut eh,
        &st,
        None,
        false,
        16.0,
        0.0,
        640.0,
        0.0,
        680.0,
        1.0,
        resolve_palette(false),
    );
    let key_ph = eh
        .iter()
        .find(|e| e.id == EDIT_HOOK_KEY)
        .map(|e| e.placeholder.as_str())
        .unwrap_or("");
    assert_eq!(key_ph, "手动填写写入 CLI 的 tp-... 密钥");

    // L-5: manual mode must never invoke Vault load_inf_key.
    let data = TempGuard::new("l5d")?;
    let home = TempGuard::new("l5h")?;
    let mut manual = SettingsState {
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "manual".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_auth_style: "api_key".to_string(),
        hookup_api_key: String::new(),
        ..SettingsState::default()
    };
    let Some(mut confirm) =
        prepare_hookup_apply_confirm_with(&mut manual, Some(home.path()), |_, _| Ok(None))
    else {
        return Err("expected manual confirm".to_string());
    };
    if let HookupConfirmState::Apply(ref mut c) = confirm {
        c.hard_blocked_reason = None;
        c.interactive_checked = true;
        c.unofficial_domain_checked = true;
    }
    manual.hookup_confirm = Some(confirm);
    let mut called = false;
    let _ = execute_hookup_confirm_with(
        &mut manual,
        data.path(),
        Some(home.path()),
        |_, _| {
            called = true;
            Ok(Some("sk-should-not-load".to_string()))
        },
        |_, _, _| Ok(()),
    );
    assert!(!called, "manual mode must not call load_inf_key");
    Ok(())
}
