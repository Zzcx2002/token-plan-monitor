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

#[test]
fn m1_l2_user_zh_errors_hermes_empty_model_symlink_and_non_ascii_confirm() -> Result<(), String> {
    use crate::gate9_display_text_tests::check_display_text;
    use crate::main_window::settings::apply_hookup::execute_hookup_confirm_with;
    use crate::main_window::settings::page_hookup_confirm::{
        render_hookup_confirm_card, HookupApplyConfirmState, HookupConfirmState,
    };
    use tpm_core::hookup::catalog::fetch_hookup_models;
    use tpm_core::http::MockTransport;
    use tpm_core::presentation::resolve_palette;
    use tpm_core::vault::{RawCredentialStore, WinVaultKeyring};

    struct EmptyStore;
    impl RawCredentialStore for EmptyStore {
        fn read_raw(&self, _: &str) -> tpm_core::error::CoreResult<Option<(String, Vec<u8>)>> {
            Ok(None)
        }
        fn write_raw(&self, _: &str, _: &str, _: &[u8]) -> tpm_core::error::CoreResult<()> {
            Ok(())
        }
        fn delete_raw(&self, _: &str) -> tpm_core::error::CoreResult<bool> {
            Ok(false)
        }
    }
    struct JunctionGuard(std::path::PathBuf);
    impl Drop for JunctionGuard {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir(&self.0);
        }
    }

    let assert_pure_zh = |msg: &str, ctx: &str| {
        assert!(!msg.is_empty(), "{ctx}: empty error");
        assert_eq!(check_display_text(msg, false), None, "{ctx}: {msg}");
        for bad in [
            "validation error",
            "unsafe path",
            "lock timeout",
            "I/O error",
            "JSON error",
            "refusing symlink",
            "api_mode",
            "reasoning_effort",
            "wire_api",
            "model_provider",
            "agent_id",
        ] {
            assert!(!msg.contains(bad), "{ctx}: leaked `{bad}` in `{msg}`");
        }
    };

    let tmp = TempGuard::new("m1l2")?;
    let data = tmp.path().join("data");
    let home = tmp.path().join("home");
    std::fs::create_dir_all(&data).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&home).map_err(|e| e.to_string())?;

    // M-1: Hermes empty-model manual apply surfaces pure-Chinese feedback with zero slugs.
    let mut hermes = SettingsState {
        hookup_cli: "hermes".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "manual".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
        hookup_api_mode: "chat_completions".to_string(),
        hookup_auth_style: "api_key".to_string(),
        hookup_api_key: "ark-demo-key".to_string(),
        hookup_model: String::new(),
        ..SettingsState::default()
    };
    let Some(mut h_confirm) =
        prepare_hookup_apply_confirm_with(&mut hermes, Some(&home), |_, _| Ok(None))
    else {
        return Err("expected hermes confirm".to_string());
    };
    if let HookupConfirmState::Apply(ref mut c) = h_confirm {
        c.interactive_checked = true;
        c.unofficial_domain_checked = true;
    }
    hermes.hookup_confirm = Some(h_confirm);
    assert!(!execute_hookup_confirm_with(
        &mut hermes,
        &data,
        Some(&home),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    let (h_msg, h_err) = hermes
        .hookup_feedback
        .as_ref()
        .ok_or("missing hermes feedback")?;
    assert!(*h_err);
    assert_pure_zh(h_msg, "hermes empty model");

    // M-1: Junction/symlink path yields pure-Chinese hard_blocked_reason.
    #[cfg(windows)]
    {
        let real_claude = tmp.path().join("real_claude");
        std::fs::create_dir_all(&real_claude).map_err(|e| e.to_string())?;
        let link_claude = home.join(".claude");
        let status = std::process::Command::new("cmd")
            .args([
                "/C",
                "mklink",
                "/J",
                &link_claude.to_string_lossy(),
                &real_claude.to_string_lossy(),
            ])
            .status()
            .map_err(|e| e.to_string())?;
        assert!(status.success(), "mklink /J failed");
        let _junc = JunctionGuard(link_claude);
        let mut sym_st = SettingsState {
            hookup_cli: "claude".to_string(),
            hookup_provider: "volcengine".to_string(),
            hookup_source_kind: "manual".to_string(),
            hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
            hookup_model: "kimi-k2.5".to_string(),
            hookup_api_key: "ark-demo-key".to_string(),
            ..SettingsState::default()
        };
        let Some(HookupConfirmState::Apply(c)) =
            prepare_hookup_apply_confirm_with(&mut sym_st, Some(&home), |_, _| Ok(None))
        else {
            return Err("expected symlink blocked confirm".to_string());
        };
        let reason = c.hard_blocked_reason.as_deref().unwrap_or("");
        assert_eq!(reason, "检测到不安全的符号链接或路径，已拒绝操作");
        assert_pure_zh(reason, "symlink hard_blocked_reason");
    }

    // M-1: Catalog SSRF outcome.notice is pure Chinese.
    let ssrf_st = SettingsState {
        hookup_provider: "deepseek".to_string(),
        hookup_source_kind: "manual".to_string(),
        hookup_base_url: "http://127.0.0.1:9999/v1".to_string(),
        hookup_api_key: "sk-demo".to_string(),
        ..SettingsState::default()
    };
    let req = build_catalog_fetch_request(&ssrf_st, false);
    let ring = WinVaultKeyring::with_service("tpm-test", EmptyStore);
    let out = fetch_hookup_models(
        &req,
        &MockTransport::from_responses(vec![]),
        &ring,
        &[],
        chrono::Utc::now(),
    );
    assert!(out.is_error);
    assert_pure_zh(&out.notice, "catalog ssrf notice");

    // L-2: non-ASCII underscore model name is sanitized in confirm card display.
    let confirm = HookupConfirmState::Apply(Box::new(HookupApplyConfirmState {
        cli_target: "claude",
        cli_label: "Claude Code",
        resolved_path: std::path::PathBuf::from(r"C:\Users\demo\.claude\settings.json"),
        will_create: false,
        expected_digest: "abc".to_string(),
        expected_auth_digest: None,
        expected_models_digest: None,
        protocol_label: "Anthropic",
        canonical_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
        billing_attribution: "套餐抵扣",
        old_model: Some("旧_模型".to_string()),
        new_model: "中文_模型".to_string(),
        masked_key: "ark-•••demo".to_string(),
        key_source_note: "当前输入密钥",
        backup_policy: "自动备份",
        is_personal_data_auth: true,
        out_of_allowlist: false,
        base_url_verified: true,
        hard_blocked_reason: None,
        interactive_checked: false,
        out_of_allowlist_checked: false,
        unofficial_domain_checked: false,
        in_progress: false,
        eff_provider: "volcengine".to_string(),
        eff_api_mode: "anthropic_messages".to_string(),
        eff_auth_style: "api_key".to_string(),
        eff_env_key: String::new(),
        eff_reasoning_effort: String::new(),
        eff_subagent_model: String::new(),
        eff_auto_mode_model: String::new(),
        eff_openclaw_agent_id: "default".to_string(),
        save_inference_key: false,
    }));
    let mut pm = tiny_skia::Pixmap::new(720, 760).ok_or("pixmap alloc failed")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let _ = render_hookup_confirm_card(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &confirm,
        None,
        false,
        16.0,
        16.0,
        640.0,
        1.0,
        resolve_palette(false),
    );
    for t in &texts {
        assert!(!t.text.contains('_'), "confirm leaked `_` in {:?}", t.text);
        assert_eq!(check_display_text(&t.text, true), None);
    }
    Ok(())
}
