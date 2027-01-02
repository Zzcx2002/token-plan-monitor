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
use crate::main_window::settings::page_hookup_models::{
    draw_catalog_meta_and_dropdown, is_current_model_out_of_allowlist,
};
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
    assert_eq!(key_ph, "tp- / ttp- / tpp-...");

    // D-51 / H-3: proxy mode must never invoke Vault load_inf_key, and manual mode
    // must never read plan_inference slots when isolated behind execute_hookup_confirm_with_vault.
    let data = TempGuard::new("l5d")?;
    let home = TempGuard::new("l5h")?;
    let mut proxy = SettingsState {
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "proxy".to_string(),
        hookup_base_url: "http://127.0.0.1:8787/p/volcengine/anthropic".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_auth_style: "api_key".to_string(),
        hookup_api_key: String::new(),
        ..SettingsState::default()
    };
    let Some(mut confirm) =
        prepare_hookup_apply_confirm_with(&mut proxy, Some(home.path()), |_, _| Ok(None))
    else {
        return Err("expected proxy confirm".to_string());
    };
    if let HookupConfirmState::Apply(ref mut c) = confirm {
        c.hard_blocked_reason = None;
        c.interactive_checked = true;
        c.unofficial_domain_checked = true;
    }
    proxy.hookup_confirm = Some(confirm);
    let mut called = false;
    let _ = execute_hookup_confirm_with(
        &mut proxy,
        data.path(),
        Some(home.path()),
        |_, _| {
            called = true;
            Ok(Some("sk-should-not-load".to_string()))
        },
        |_, _, _| Ok(()),
    );
    assert!(!called, "proxy mode must not call load_inf_key");
    Ok(())
}

#[test]
fn h_arch_1_l_arch_2_l_arch_3_and_f2_ui_regressions() -> Result<(), String> {
    let data = TempGuard::new("r81bd")?;
    let home = TempGuard::new("r81bh")?;
    let claude_dir = home.path().join(".claude");
    std::fs::create_dir_all(&claude_dir).map_err(|e| e.to_string())?;
    let settings = claude_dir.join("settings.json");
    let claude_json = home.path().join(".claude.json");
    std::fs::write(&settings, r#"{"env":{"USER_KEEP":"yes"}}"#).map_err(|e| e.to_string())?;
    std::fs::write(&claude_json, r#"{"existing":"preserve","num":42}"#)
        .map_err(|e| e.to_string())?;

    let mut st = SettingsState {
        plan_accounts: vec![mk_plan("va", "volcengine", "cn-beijing", "coding_plan")],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("va".to_string()),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_api_key: "ark-demo-key-1234".to_string(),
        hookup_catalog_models: vec![CatalogModelEntry {
            id: "kimi-k2.5".to_string(),
            label: "kimi-k2.5".to_string(),
            lightweight: false,
            multiplier: None,
        }],
        ..SettingsState::default()
    };
    // L-ARCH-3: volcengine exempts `ark-code-latest`; bailian does not.
    assert!(!is_current_model_out_of_allowlist(&st));
    st.hookup_provider = "bailian".to_string();
    assert!(is_current_model_out_of_allowlist(&st));
    st.hookup_provider = "volcengine".to_string();

    let Some(confirm) =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None))
    else {
        return Err("expected claude confirm".to_string());
    };
    st.hookup_confirm = Some(confirm);
    approve_apply(&mut st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    assert!(st.hookup_claude_baseline.is_some());
    let onb: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&claude_json).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    assert_eq!(onb["hasCompletedOnboarding"], true);
    assert_eq!(onb["existing"], "preserve");
    assert_eq!(onb["num"], 42);

    // Corrupt .claude.json must not fail Claude apply or overwrite .claude.json.
    std::fs::write(&claude_json, "{broken").map_err(|e| e.to_string())?;
    // D-51 clears hookup_api_key after apply success; re-supply key or saved Vault slot for 2nd apply.
    st.hookup_api_key = "ark-demo-key-1234".to_string();
    let Some(confirm2) =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None))
    else {
        return Err("expected second claude confirm".to_string());
    };
    st.hookup_confirm = Some(confirm2);
    approve_apply(&mut st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    assert_eq!(
        std::fs::read_to_string(&claude_json).map_err(|e| e.to_string())?,
        "{broken"
    );

    // F-2: corrupt Codex TOML & OpenClaw JSON yield pure-Chinese hard_blocked_reason.
    let codex_cfg = resolve_codex_config_path(None, home.path());
    if let Some(p) = codex_cfg.parent() {
        std::fs::create_dir_all(p).map_err(|e| e.to_string())?;
    }
    std::fs::write(&codex_cfg, "model = [unclosed\n").map_err(|e| e.to_string())?;
    let mut c_st = SettingsState {
        hookup_cli: "codex".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "manual".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
        hookup_model: "kimi-k2.5".to_string(),
        hookup_api_key: "ark-demo-key".to_string(),
        ..SettingsState::default()
    };
    let oc_dir = home.path().join(".openclaw");
    std::fs::create_dir_all(&oc_dir).map_err(|e| e.to_string())?;
    std::fs::write(oc_dir.join("openclaw.json"), "{broken_json").map_err(|e| e.to_string())?;
    let mut o_st = SettingsState {
        hookup_cli: "openclaw".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "manual".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
        hookup_model: "kimi-k2.5".to_string(),
        hookup_api_key: "ark-demo-key".to_string(),
        ..SettingsState::default()
    };
    for s in [&mut c_st, &mut o_st] {
        let Some(HookupConfirmState::Apply(c)) =
            prepare_hookup_apply_confirm_with(s, Some(home.path()), |_, _| Ok(None))
        else {
            return Err("expected blocked confirm".to_string());
        };
        let reason = c.hard_blocked_reason.unwrap_or_default();
        assert!(
            !reason.is_empty() && !reason.contains('_'),
            "leaked `_`: {reason}"
        );
        assert_eq!(
            crate::gate9_display_text_tests::check_display_text(&reason, false),
            None
        );
        for bad in [
            "expected",
            "invalid",
            "line ",
            "column",
            "EOF",
            "validation error",
            "unsafe path",
            "lock timeout",
            "I/O error",
            "JSON error",
            "refusing symlink",
        ] {
            assert!(!reason.contains(bad), "leaked `{bad}` in {reason}");
        }
    }
    Ok(())
}

#[test]
fn gate9_hookup_underscore_model_id_sanitized_in_ui_and_preserved_in_config() -> Result<(), String>
{
    use crate::gate9_display_text_tests::check_display_text;
    use crate::main_window::settings::page_hookup_ide::resolve_ide_copy_model;
    use crate::main_window::settings::EDIT_HOOK_MODEL;

    let data = TempGuard::new("g9f1d")?;
    let home = TempGuard::new("g9f1h")?;
    let settings = home.path().join(".claude").join("settings.json");
    std::fs::create_dir_all(home.path().join(".claude")).map_err(|e| e.to_string())?;
    std::fs::write(&settings, r#"{"env":{"ANTHROPIC_MODEL":"old_model_v1"}}"#)
        .map_err(|e| e.to_string())?;
    let mut st = SettingsState {
        hookup_cli: "claude".into(),
        hookup_provider: "volcengine".into(),
        hookup_source_kind: "plan".into(),
        hookup_plan_scope_override: "coding_plan".into(),
        hookup_model: "doubao_seed_code".into(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding".into(),
        hookup_api_key: "ark-test-key-123456".into(),
        hookup_model_dropdown_open: true,
        hookup_models_source: ModelListSource::LiveOnline,
        hookup_catalog_models: vec![CatalogModelEntry {
            id: "doubao_seed_code".into(),
            label: "doubao_seed_code".into(),
            lightweight: false,
            multiplier: None,
        }],
        ..SettingsState::default()
    };
    st.expanded_sections.insert("hookup:closed_ide".into());
    let mut pm = Pixmap::new(760, 1200).ok_or("pixmap alloc failed")?;
    let pal = resolve_palette(false);
    let home_str = home.path().to_string_lossy().into_owned();
    let temp_str = std::env::temp_dir().to_string_lossy().into_owned();
    let temp_trim = temp_str.trim_end_matches(['\\', '/']).to_string();
    let render = |pm: &mut Pixmap, s: &SettingsState| {
        let (mut t, mut h, mut e) = (Vec::new(), Vec::new(), Vec::new());
        render_hookup_page(
            &mut pm.as_mut(),
            &mut t,
            &mut h,
            &mut e,
            s,
            None,
            false,
            16.0,
            0.0,
            680.0,
            0.0,
            1200.0,
            1.0,
            pal,
        );
        let mut raw_copy_model_hits = 0usize;
        for item in &t {
            if item.role == crate::win32_sys::dwrite::TextRole::Numeric
                && item.text == "doubao_seed_code"
            {
                raw_copy_model_hits += 1;
                continue;
            }
            let mut cleaned = item
                .text
                .replace(&home_str, "<home>")
                .replace(&temp_trim, "<tmp>");
            if let Some(pref) = cleaned.strip_suffix('…') {
                if pref.len() >= 4 && (home_str.starts_with(pref) || temp_trim.starts_with(pref)) {
                    cleaned = "<tmp>…".to_string();
                }
            }
            assert!(!cleaned.contains('_'), "UI leaked `_` in {:?}", item.text);
            assert_eq!(check_display_text(&item.text, true), None);
        }
        assert_eq!(
            raw_copy_model_hits,
            usize::from(s.hookup_confirm.is_none()),
            "HIG-44 closed-IDE copy row must display exact copyable model ID once"
        );
        (h, e)
    };
    let (hits, edits) = render(&mut pm, &st);
    assert!(hits.iter().any(|h| matches!(
        &h.action,
        HitAction::SettingsSelectHookupModel(id) if id == "doubao_seed_code"
    )));
    assert_eq!(
        edits
            .iter()
            .find(|e| e.id == EDIT_HOOK_MODEL)
            .map(|e| e.value.as_str()),
        Some("doubao_seed_code")
    );
    assert_eq!(resolve_ide_copy_model(&st), "doubao_seed_code");
    let confirm = prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None))
        .ok_or("no confirm")?;
    st.hookup_confirm = Some(confirm);
    approve_apply(&mut st);
    let _ = render(&mut pm, &st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    let saved: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&settings).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    assert_eq!(saved["env"]["ANTHROPIC_MODEL"], "doubao_seed_code");
    assert_eq!(saved["model"], "doubao_seed_code");
    Ok(())
}
