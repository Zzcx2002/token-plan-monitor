#![forbid(unsafe_code)]

//! Wave R8-1 extra offline tests (disclosure slots, MiMo isolation, IDE copy, cache, B-21, D-33)
//! split from `r8_lane_ui_tests.rs` so both stay well under `600 LOC`.

use tpm_core::hookup::catalog::{save_models_cache, CatalogFetchOutcome};
use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
use tpm_core::hookup::matrix::{
    ENTERPRISE_DATA_PRIVACY_NOTICE, PERSONAL_DATA_PRIVACY_NOTICE, PLAN_AGREEMENT_REQUIRED_NOTICE,
    VOLC_AGENT_OVERAGE_NOTICE,
};

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply_hookup::prepare_hookup_apply_confirm_with;
use crate::main_window::settings::async_ops::{apply_models_results, SettingsAsyncMailbox};
use crate::main_window::settings::dispatch::dispatch_settings_hit;
use crate::main_window::settings::hookup_drafts::{
    build_catalog_fetch_request, reload_cached_or_static_models,
};
use crate::main_window::settings::page_hookup_ide::{
    resolve_ide_copy_base_url, resolve_ide_copy_model,
};
use crate::main_window::settings::r8_lane_ui_tests::{mk_plan, render_hookup_texts, TempGuard};
use crate::main_window::settings::security::{
    install_claude_hook_file_in, is_non_official_https, is_official_mimo_https,
    remove_claude_hook_file_in,
};
use crate::main_window::settings::{SettingsState, EDIT_HOOK_BASE_URL};
use crate::win32_sys::confirm_dialog::{confirm_modal, ConfirmDialogSpec};

#[test]
fn disclosure_slots_mimo_isolation_ide_copy_and_invalidation() -> Result<(), String> {
    let tmp = TempGuard::new("slots")?;
    let data = tmp.path().join("data");
    std::fs::create_dir_all(&data).map_err(|e| e.to_string())?;

    // Slot 1 overage (read-only) + Slot 3 agreement guidance + Slot 2 personal vs enterprise.
    let mut st = SettingsState {
        plan_accounts: vec![mk_plan(
            "va",
            "volcengine",
            "cn-beijing",
            "agent_plan",
            false,
        )],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("va".to_string()),
        hookup_plan_scope_override: "agent_plan".to_string(),
        hookup_plan_agreement_required: true,
        hookup_model: "ark-code-latest".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/plan".to_string(),
        ..SettingsState::default()
    };
    let (texts, _) = render_hookup_texts(&st)?;
    let overage_prefix: String = VOLC_AGENT_OVERAGE_NOTICE.chars().take(6).collect();
    let agree_prefix: String = PLAN_AGREEMENT_REQUIRED_NOTICE.chars().take(6).collect();
    assert!(texts.iter().any(|t| t.contains(&overage_prefix)));
    assert!(texts.iter().any(|t| t.contains(&agree_prefix)));

    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(tmp.path()), |_, _| Ok(None));
    let (personal_txt, _) = render_hookup_texts(&st)?;
    let personal_prefix: String = PERSONAL_DATA_PRIVACY_NOTICE.chars().take(6).collect();
    assert!(personal_txt.iter().any(|t| t.contains(&personal_prefix)));

    st.hookup_confirm = None;
    st.hookup_plan_is_team = true;
    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(tmp.path()), |_, _| Ok(None));
    let (team_txt, _) = render_hookup_texts(&st)?;
    let team_prefix: String = ENTERPRISE_DATA_PRIVACY_NOTICE.chars().take(6).collect();
    assert!(team_txt.iter().any(|t| t.contains(&team_prefix)));

    // Closed-source IDE read-only copy returns canonical URL & model only (zero secret).
    assert_eq!(
        resolve_ide_copy_base_url(&st),
        "https://ark.cn-beijing.volces.com/api/plan/v3"
    );
    assert_eq!(resolve_ide_copy_model(&st), "ark-code-latest");

    // MiMo D-HM-3: read-only fetch request carries empty manual key; EDIT_HOOK_KEY untouched.
    let mut mimo = SettingsState {
        plan_accounts: vec![mk_plan("m1", "xiaomi_mimo", "cn", "token_plan", false)],
        hookup_provider: "xiaomi_mimo".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("m1".to_string()),
        hookup_base_url: "https://token-plan-cn.xiaomimimo.com/anthropic".to_string(),
        ..SettingsState::default()
    };
    let mimo_req = build_catalog_fetch_request(&mimo, false);
    assert!(mimo_req.manual_api_key.is_empty());
    assert!(mimo.hookup_api_key.is_empty());
    assert!(is_official_mimo_https(&mimo.hookup_base_url));
    assert!(is_non_official_https("https://api.xiaomimimo.com/v1"));
    mimo.hookup_reuse_mimo_key = true;
    let _ = dispatch_settings_hit(
        &mut mimo,
        &HitAction::SettingsToggleMimoReuse,
        None,
        std::ptr::null_mut(),
    );
    assert!(!mimo.hookup_reuse_mimo_key);

    // Bailian/Volcengine ephemeral inference key reuse never back-fills EDIT_HOOK_KEY.
    let mut bailian = SettingsState {
        plan_accounts: vec![mk_plan("b1", "bailian", "cn-beijing", "coding_plan", false)],
        hookup_cli: "codex".to_string(),
        hookup_provider: "bailian".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("b1".to_string()),
        hookup_api_mode: "chat".to_string(),
        hookup_model: "qwen3.7-plus".to_string(),
        hookup_base_url: "https://coding.dashscope.aliyuncs.com/v1".to_string(),
        ..SettingsState::default()
    };
    let _ = prepare_hookup_apply_confirm_with(&mut bailian, Some(tmp.path()), |_, _| {
        Ok(Some("sk-sp-ephemeral-123456".to_string()))
    });
    assert!(bailian.hookup_api_key.is_empty());

    // Cache-first stale badge + 9-point invalidation (incl. EDIT_HOOK_BASE_URL) + CON-2.
    let cache_url = "https://ark.cn-beijing.volces.com/api/plan/v3/models";
    save_models_cache(
        &data,
        "volcengine",
        "claude",
        cache_url,
        &["kimi-k2.5".to_string()],
        1_000.0,
    )
    .map_err(|e| e.to_string())?;
    let mut c_st = SettingsState {
        plan_accounts: vec![mk_plan(
            "va",
            "volcengine",
            "cn-beijing",
            "agent_plan",
            false,
        )],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("va".to_string()),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/plan".to_string(),
        ..SettingsState::default()
    };
    reload_cached_or_static_models(&mut c_st, Some(&data));
    assert_eq!(c_st.hookup_models_source_badge, "已缓存");
    assert!(c_st.hookup_models_cache_stale);

    let g0 = c_st.hookup_models_gen;
    c_st.hookup_models_in_flight = true;
    c_st.update_edit_value(
        EDIT_HOOK_BASE_URL,
        "https://ark.cn-beijing.volces.com/api/coding".to_string(),
    );
    assert!(c_st.hookup_models_gen > g0 && !c_st.hookup_models_in_flight);

    let mb = SettingsAsyncMailbox::default();
    let out_live = CatalogFetchOutcome {
        models: vec![CatalogModelEntry {
            id: "kimi-k2.5".to_string(),
            label: "Kimi K2.5".to_string(),
            lightweight: false,
            multiplier: Some(1.5),
        }],
        source: ModelListSource::LiveOnline,
        source_badge: "实时查询",
        resolved_url_key: cache_url.to_string(),
        notice: String::new(),
        is_error: false,
        plan_agreement_required: false,
    };
    mb.push_models(c_st.hookup_models_gen, out_live.clone());
    let cur_gen = c_st.hookup_models_gen;
    assert!(apply_models_results(&mut c_st, cur_gen, out_live));
    assert_eq!(c_st.hookup_models_source_badge, "实时查询");

    // B-21 Claude hook write/remove creates .bak and parses JSONC.
    let hook_file = tmp.path().join("claude_hook.json");
    std::fs::write(&hook_file, "// comment\n{\"theme\":\"dark\"}\n").map_err(|e| e.to_string())?;
    install_claude_hook_file_in(
        Some(&data),
        &hook_file,
        "\"tpm\" agent-hook --agent claude_code",
    )?;
    assert!(remove_claude_hook_file_in(Some(&data), &hook_file)? == 3);
    let baks: Vec<_> = std::fs::read_dir(tmp.path())
        .map_err(|e| e.to_string())?
        .filter_map(Result::ok)
        .filter(|e| e.file_name().to_string_lossy().contains(".bak."))
        .collect();
    assert!(
        !baks.is_empty(),
        "B-21 must write .bak before modifying settings.json"
    );

    // D-33: confirm_modal stub returns false without invoking MessageBoxW in tests.
    assert!(!confirm_modal(
        std::ptr::null_mut(),
        &ConfirmDialogSpec {
            title: "t".to_string(),
            body: "b".to_string(),
            warning: true,
        }
    ));
    Ok(())
}
