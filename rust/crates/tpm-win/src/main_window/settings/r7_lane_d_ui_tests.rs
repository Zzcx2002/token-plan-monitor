#![forbid(unsafe_code)]

//! Offline UI/binding/seam regression tests for Wave R7-1 Lane D (split from `r7_lane_d_tests.rs`).

use std::collections::BTreeMap;
use std::path::PathBuf;

use tiny_skia::Pixmap;
use tpm_core::hookup::hermes_cli::resolve_hermes_config_path;
use tpm_core::presentation::resolve_palette;
use tpm_core::schema::config::{ConfigFile, PlanAccountConfig};
use tpm_core::schema::{read_json_value, write_schema_json};

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply::delete_plan_account_with;
use crate::main_window::settings::apply_hookup::resolve_mimo_plan_account_id;
use crate::main_window::settings::async_ops::SettingsAsyncMailbox;
use crate::main_window::settings::dispatch::{dispatch_settings_hit, SettingsEffect};
use crate::main_window::settings::hookup_probe::{
    active_hookup_plan_picker_index, cli_config_path, hookup_eligible_plan_accounts,
    resolve_hermes_config_path_env,
};
use crate::main_window::settings::page_agents::render_agents_page;
use crate::main_window::settings::page_hookup_adv::render_hookup_advanced_section;
use crate::main_window::settings::page_prefs::render_prefs_page;
use crate::main_window::settings::security::has_tpm_antigravity_hook;
use crate::main_window::settings::{SettingsState, EDIT_HOOK_ENV_KEY};
use crate::state::{fixture_view_state, AgentPhase, AgentRowView};

fn temp_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("tpm-r7d-{tag}-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    dir
}

fn mk_plan(id: &str, provider: &str, region: &str) -> PlanAccountConfig {
    PlanAccountConfig {
        account_id: id.to_string(),
        provider: provider.to_string(),
        region: region.to_string(),
        label: id.to_string(),
        enabled: true,
        plan_scope: "all".to_string(),
        extra: BTreeMap::new(),
    }
}

#[test]
fn p06_hermes_path_precedence() {
    let home = PathBuf::from("C:\\Users\\demo");
    let p_env = resolve_hermes_config_path(
        Some("D:\\custom-hermes"),
        Some("C:\\Users\\demo\\AppData\\Local"),
        &home,
        true,
    );
    assert_eq!(
        p_env,
        PathBuf::from("D:\\custom-hermes").join("config.yaml")
    );

    let p_win =
        resolve_hermes_config_path(None, Some("C:\\Users\\demo\\AppData\\Local"), &home, true);
    assert_eq!(
        p_win,
        PathBuf::from("C:\\Users\\demo\\AppData\\Local")
            .join("hermes")
            .join("config.yaml")
    );
    assert_eq!(
        cli_config_path("hermes"),
        resolve_hermes_config_path_env(
            &std::env::var_os("USERPROFILE")
                .or_else(|| std::env::var_os("HOME"))
                .map(PathBuf::from)
                .unwrap_or_else(|| PathBuf::from("."))
        )
    );
}

#[test]
fn p16_r8_seam_and_con2_monotonic_mailbox() {
    use tpm_core::hookup::catalog::CatalogFetchOutcome;
    use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
    let mk_out = |id: &str| CatalogFetchOutcome {
        models: vec![CatalogModelEntry {
            id: id.to_string(),
            label: id.to_string(),
            lightweight: false,
            multiplier: None,
        }],
        source: ModelListSource::LiveOnline,
        source_badge: "实时查询",
        resolved_url_key: String::new(),
        notice: String::new(),
        is_error: false,
        plan_agreement_required: false,
    };
    let mailbox = SettingsAsyncMailbox::default();
    mailbox.push_models(2, mk_out("new"));
    mailbox.push_models(1, mk_out("old"));
    let got = mailbox.take_models();
    assert_eq!(got.as_ref().map(|(g, _)| *g), Some(2));
    assert_eq!(
        got.as_ref()
            .and_then(|(_, o)| o.models.first())
            .map(|m| m.id.as_str()),
        Some("new")
    );

    let mut st = SettingsState {
        plan_accounts: vec![
            mk_plan("local_codex", "codex", "local"),
            mk_plan("local_agy", "antigravity", "local"),
            mk_plan("mimo_1", "xiaomi_mimo", "cn"),
            mk_plan("mimo_2", "xiaomi_mimo", "sgp"),
        ],
        ..SettingsState::default()
    };
    {
        let eligible = hookup_eligible_plan_accounts(&st);
        assert_eq!(eligible.len(), 2);
        assert_eq!(eligible[0].0, 2);
        assert_eq!(eligible[1].0, 3);
    }

    st.hookup_plan_account_id = Some("mimo_2".to_string());
    let eligible = hookup_eligible_plan_accounts(&st);
    assert_eq!(active_hookup_plan_picker_index(&st, &eligible), 1);
    assert_eq!(resolve_mimo_plan_account_id(&st).as_deref(), Some("mimo_2"));

    // All 6 context switches bump `hookup_models_gen` and clear stale catalog entries.
    for action in [
        HitAction::SettingsSelectHookupCli("hermes".to_string()),
        HitAction::SettingsSelectHookupProvider("xiaomi_mimo".to_string()),
        HitAction::SettingsSelectHookupSource("plan".to_string()),
        HitAction::SettingsSelectHookupPlanAccount(3),
        HitAction::SettingsSelectHookupApiMode("anthropic_messages".to_string()),
        HitAction::SettingsSelectHookupRegion("ams".to_string()),
    ] {
        st.hookup_catalog_models = vec![tpm_core::hookup::catalog_parse::CatalogModelEntry {
            id: "stale-model".to_string(),
            label: "stale-model".to_string(),
            lightweight: false,
            multiplier: None,
        }];
        let before = st.hookup_models_gen;
        let _ = dispatch_settings_hit(&mut st, &action, None, std::ptr::null_mut());
        assert!(st.hookup_models_gen > before, "failed bump on {action:?}");
        assert!(st
            .hookup_catalog_models
            .iter()
            .all(|m| m.id != "stale-model"));
    }
}

#[test]
fn p19_delete_plan_rehydrates_and_p110_p111_prefs_behave() -> Result<(), String> {
    let dir = temp_dir("p19-p111");
    let mut cfg = ConfigFile::default();
    cfg.settings.accounts = vec![
        mk_plan("acc_a", "volcengine", "cn-beijing"),
        mk_plan("acc_b", "xiaomi_mimo", "sgp"),
    ];
    write_schema_json(&dir.join("config.json"), &cfg, true).map_err(|e| e.to_string())?;
    let mut st = SettingsState::default();
    st.hydrate_from_data_dir(&dir);
    st.selected_plan_idx = 0;
    assert!(delete_plan_account_with(&mut st, &dir, |_, _| Ok(())));
    assert_eq!(st.plan_accounts.len(), 1);
    assert_eq!(st.acc_remark, "acc_b");
    assert_eq!(st.acc_provider, "xiaomi_mimo");

    // P1-11: SettingsToggleDefaultCard persists widget.json immediately.
    let eff = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsToggleDefaultCard,
        Some(&dir),
        std::ptr::null_mut(),
    );
    assert!(matches!(
        eff,
        Some(SettingsEffect::PrefsSaved {
            default_show_card: false,
            ..
        })
    ));
    let wid = read_json_value(&dir.join("widget.json"))
        .map_err(|e| e.to_string())?
        .unwrap_or_default();
    assert_eq!(wid["widget"]["visible"], false);

    // P1-10: Prefs page copy.
    st.expanded_sections.insert("prefs:advanced".to_string());
    let view = fixture_view_state(false, false);
    let mut pm = Pixmap::new(800, 600).ok_or("pixmap")?;
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
    let _ = render_prefs_page(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &mut edits,
        &st,
        &view,
        16.0,
        0.0,
        640.0,
        0.0,
        600.0,
        1.0,
        resolve_palette(false),
    );
    assert!(texts.iter().any(|t| t.text.contains("云端套餐轮询间隔")));
    assert!(texts.iter().all(|t| !t.text.contains("托盘提示")));
    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn d34_d35_and_p2_checks() -> Result<(), String> {
    let dir = temp_dir("d34-d35");
    let mut st = SettingsState::default();
    st.hydrate_from_data_dir(&dir);
    assert!(st.agent_island_show_idle);

    std::fs::write(
        dir.join("agents.json"),
        r#"{"schema_version":1,"agents":{"enabled":true}}"#,
    )
    .map_err(|e| e.to_string())?;
    let mut st2 = SettingsState::default();
    st2.hydrate_from_data_dir(&dir);
    assert!(st2.agent_island_show_idle);

    std::fs::write(
        dir.join("agents.json"),
        r#"{"schema_version":1,"agents":{"enabled":true,"island_show_idle":false}}"#,
    )
    .map_err(|e| e.to_string())?;
    let mut st3 = SettingsState::default();
    st3.hydrate_from_data_dir(&dir);
    assert!(!st3.agent_island_show_idle);

    let hooks_path = dir.join("hooks.json");
    assert!(!has_tpm_antigravity_hook(&hooks_path));
    std::fs::write(&hooks_path, r#"{"token-plan-monitor":{"Stop":[]}}"#)
        .map_err(|e| e.to_string())?;
    assert!(has_tpm_antigravity_hook(&hooks_path));

    let bot_active = AgentRowView {
        title: "Orca 巡检".to_string(),
        brand_id: "orca".to_string(),
        phase: AgentPhase::Running,
        status_text: "执行中".to_string(),
        is_subagent: false,
        is_last_child: false,
        elapsed_label: String::new(),
        subagent_count: 0,
        subagent_kind: String::new(),
        elapsed_base_secs: None,
        is_orca: true,
        is_bot: true,
        source: "orca_session".to_string(),
        workspace: None,
        remote_host: None,
    };
    let mut bot_idle = bot_active.clone();
    bot_idle.phase = AgentPhase::Idle;
    let mut pm = Pixmap::new(800, 600).ok_or("pixmap")?;
    let (mut t1, mut h1, mut e1) = (Vec::new(), Vec::new(), Vec::new());
    let _ = render_agents_page(
        &mut pm.as_mut(),
        &mut t1,
        &mut h1,
        &mut e1,
        &st,
        &[bot_active],
        None,
        false,
        16.0,
        0.0,
        640.0,
        0.0,
        600.0,
        1.0,
        resolve_palette(false),
    );
    assert!(t1
        .iter()
        .any(|t| t.text == "Bot" && (t.font_dp - 10.0).abs() < 1e-4));
    assert!(h1.iter().any(|h| h
        .tooltip
        .as_ref()
        .is_some_and(|v| v == &vec!["Orca 机器人".to_string()])));

    let (mut t2, mut h2, mut e2) = (Vec::new(), Vec::new(), Vec::new());
    let _ = render_agents_page(
        &mut pm.as_mut(),
        &mut t2,
        &mut h2,
        &mut e2,
        &st,
        &[bot_idle],
        None,
        false,
        16.0,
        0.0,
        640.0,
        0.0,
        600.0,
        1.0,
        resolve_palette(false),
    );
    assert!(t2.iter().all(|t| t.text != "Bot"));

    let mut hk = SettingsState {
        hookup_cli: "claude".to_string(),
        hookup_api_mode: "chat_completions".to_string(),
        hookup_auth_style: "api_key".to_string(),
        status_feedback: Some(("旧状态".to_string(), false)),
        ..SettingsState::default()
    };
    hk.expanded_sections.insert("hookup:advanced".to_string());
    let (mut th, mut hh, mut eh) = (Vec::new(), Vec::new(), Vec::new());
    let caps = crate::main_window::settings::page_hookup::cli_capabilities("claude");
    let _ = render_hookup_advanced_section(
        &mut pm.as_mut(),
        &mut th,
        &mut hh,
        &mut eh,
        &hk,
        &caps,
        16.0,
        0.0,
        640.0,
        0.0,
        600.0,
        1.0,
        resolve_palette(false),
    );
    assert!(eh.iter().all(|e| e.id != EDIT_HOOK_ENV_KEY));
    hk.apply_plan_to_hookup("xiaomi_mimo", Some("openclaw"), None);
    assert_eq!(hk.hookup_api_mode, "openai-completions");
    assert!(!hk.hookup_status_badge.is_empty());
    let _ = dispatch_settings_hit(
        &mut hk,
        &HitAction::SelectSettingsSubtab(1),
        None,
        std::ptr::null_mut(),
    );
    assert!(hk.status_feedback.is_none());

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn h3_page5_selection_and_provider_switch_preserve_page1_state() {
    let volc = mk_plan("volc_0", "volcengine", "cn-beijing");
    let mimo = mk_plan("mimo_1", "xiaomi_mimo", "cn");
    let mut st = SettingsState {
        plan_accounts: vec![volc, mimo],
        selected_plan_idx: 0,
        acc_provider: "volcengine".to_string(),
        acc_remark: "主力火山".to_string(),
        hookup_cli: "claude".to_string(),
        ..SettingsState::default()
    };

    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupSource("plan".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(st.hookup_plan_account_id.as_deref(), Some("volc_0"));
    assert_eq!(st.selected_plan_idx, 0);
    assert_eq!(st.acc_provider, "volcengine");
    assert_eq!(st.acc_remark, "主力火山");

    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupPlanAccount(1),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(st.hookup_plan_account_id.as_deref(), Some("mimo_1"));
    assert_eq!(st.selected_plan_idx, 0);
    assert_eq!(st.acc_provider, "volcengine");
    assert_eq!(st.acc_remark, "主力火山");

    st.selected_plan_idx = 2;
    st.hookup_plan_account_id = None;
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupSource("plan".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(st.selected_plan_idx, 2);
    assert_eq!(st.hookup_plan_account_id.as_deref(), Some("volc_0"));

    // LOW-3: switching provider under source == "plan" re-matches enabled account or clears.
    st.plan_accounts[0].enabled = false;
    st.plan_accounts
        .push(mk_plan("volc_2", "volcengine", "cn-beijing"));
    st.hookup_plan_account_id = Some("mimo_1".to_string());
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupProvider("volcengine".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(st.hookup_plan_account_id.as_deref(), Some("volc_2"));
    assert_eq!(st.selected_plan_idx, 2);

    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupProvider("bailian".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert!(st.hookup_plan_account_id.is_none());
    assert_eq!(st.selected_plan_idx, 2);
}
