#![forbid(unsafe_code)]

//! Regression tests for Batch 1 Settings P0/P1 data integrity, security, and validation fixes.

use std::collections::BTreeMap;
use std::path::PathBuf;

use serde_json::json;
use tpm_core::schema::agents::{AgentsFile, CustomAgentSpec};
use tpm_core::schema::config::ConfigFile;
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::{read_json_value, write_schema_json};

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply::{
    save_agents_action, save_metered_action, save_plan_account_with, save_prefs_action,
};
use crate::main_window::settings::apply_hookup::resolve_hookup_api_key_with;
use crate::main_window::settings::dispatch::{dispatch_settings_hit, SettingsEffect};
use crate::main_window::settings::security::{has_tpm_claude_hook, install_claude_hook_file};
use crate::main_window::settings::{SettingsState, EDIT_ACC_INTERVAL, EDIT_PREFS_RETENTION};

fn temp_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("tpm-b1-{tag}-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    dir
}

#[test]
fn xiaomi_mimo_single_key_save_succeeds_and_second_account_gets_unique_id() -> Result<(), String> {
    let dir = temp_dir("mimo");
    let mut st = SettingsState {
        acc_provider: "xiaomi_mimo".to_string(),
        acc_remark: "Primary".to_string(),
        acc_key: "tp-primary-key".to_string(),
        acc_poll_interval: "90".to_string(),
        acc_base_url: "https://token-plan-cn.xiaomimimo.com".to_string(),
        acc_notify_enabled: false,
        ..SettingsState::default()
    };
    let mut captured_1 = (String::new(), String::new(), String::new());
    assert!(save_plan_account_with(&mut st, &dir, |p, ak, sk, id| {
        captured_1 = (p.to_string(), ak.to_string(), format!("{id}:{sk}"));
        Ok(())
    }));
    assert_eq!(captured_1.0, "xiaomi_mimo");
    assert!(
        !captured_1.1.is_empty(),
        "single-key provider must pass non-empty ak"
    );
    assert!(captured_1.2.ends_with(":tp-primary-key"));

    // Simulate adding a 2nd xiaomi_mimo account: must NOT overwrite default_xiaomi_mimo.
    st.selected_plan_idx = st.plan_accounts.len();
    st.acc_remark = "Secondary".to_string();
    st.acc_key = "tp-second-key".to_string();
    assert!(save_plan_account_with(
        &mut st,
        &dir,
        |_p, _ak, _sk, _id| Ok(())
    ));
    assert_eq!(st.plan_accounts.len(), 2);
    assert_ne!(
        st.plan_accounts[0].account_id,
        st.plan_accounts[1].account_id
    );

    // Edit existing account preserving custom region/plan_scope/enabled/extra.
    let mut cfg = ConfigFile::from_json_tolerant(
        &read_json_value(&dir.join("config.json"))
            .map_err(|e| e.to_string())?
            .unwrap_or_default(),
    );
    cfg.settings.accounts[0].region = "sgp".to_string();
    cfg.settings.accounts[0].plan_scope = "token_plan".to_string();
    cfg.settings.accounts[0].enabled = false;
    cfg.settings.accounts[0]
        .extra
        .insert("custom_keep".to_string(), json!("yes"));
    write_schema_json(&dir.join("config.json"), &cfg, true).map_err(|e| e.to_string())?;

    let mut st2 = SettingsState::default();
    st2.hydrate_from_data_dir(&dir);
    assert_eq!(st2.plan_accounts.len(), 2);
    st2.selected_plan_idx = 0;
    st2.acc_remark = "Primary Renamed".to_string();
    st2.acc_poll_interval = "120".to_string();
    st2.acc_key.clear();
    assert!(save_plan_account_with(
        &mut st2,
        &dir,
        |_p, _ak, _sk, _id| Ok(())
    ));

    let saved = ConfigFile::from_json_tolerant(
        &read_json_value(&dir.join("config.json"))
            .map_err(|e| e.to_string())?
            .unwrap_or_default(),
    );
    let a0 = &saved.settings.accounts[0];
    assert_eq!(a0.region, "sgp");
    assert_eq!(a0.plan_scope, "token_plan");
    assert!(!a0.enabled);
    assert_eq!(a0.extra.get("custom_keep"), Some(&json!("yes")));
    assert_eq!(a0.extra.get("poll_interval_seconds"), Some(&json!(120)));
    assert_eq!(a0.extra.get("notify_enabled"), Some(&json!(false)));

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn select_plan_account_clears_secrets_and_validation_failure_returns_none() {
    let mut st = SettingsState::default();
    st.plan_accounts
        .push(tpm_core::schema::config::PlanAccountConfig {
            account_id: "default_volcengine".to_string(),
            provider: "volcengine".to_string(),
            region: "cn-beijing".to_string(),
            label: "A1".to_string(),
            enabled: true,
            plan_scope: "all".to_string(),
            extra: BTreeMap::new(),
        });
    st.acc_key = "ak-secret".to_string();
    st.acc_sk = "sk-secret".to_string();
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectPlanAccount(0),
        None,
        std::ptr::null_mut(),
    );
    assert!(st.acc_key.is_empty());
    assert!(st.acc_sk.is_empty());

    // Invalid interval must yield SettingsEffect::None (not RefreshNow).
    st.acc_poll_interval = "5".to_string();
    let eff = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSaveAccount,
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(eff, Some(SettingsEffect::None));
    assert!(st.field_error(EDIT_ACC_INTERVAL).is_some());

    // Toggling owning section clears its validation error.
    st.toggle_section("account:advanced");
    assert!(st.field_error(EDIT_ACC_INTERVAL).is_none());
}

#[test]
fn metered_typed_log_sources_accounts_and_budgets_round_trip() -> Result<(), String> {
    let dir = temp_dir("metered");
    let mut prefs = MeteredPreferences::default();
    prefs
        .accounts
        .push(tpm_core::schema::metered::MeteredAccountConfig {
            account_id: "ds_1".to_string(),
            provider: "deepseek".to_string(),
            label: "DS".to_string(),
            enabled: true,
            region: String::new(),
            base_url: "https://api.deepseek.com".to_string(),
            reuse_plan_credentials: false,
            currency: "CNY".to_string(),
            daily_budget: None,
            monthly_budget: None,
            balance_alert_threshold: None,
            spike_10m_threshold: None,
            proxy_inject_key: true,
            refresh_minutes: 5,
            allow_unauthenticated_passthrough: false,
            extra: BTreeMap::new(),
        });
    write_schema_json(&dir.join("metered.json"), &prefs, true).map_err(|e| e.to_string())?;

    let mut st = SettingsState::default();
    st.hydrate_from_data_dir(&dir);
    st.met_log_sources = [false, true, false, true, false, true, false];
    st.metered_accounts[0].enabled = false;
    st.met_daily_budget = "88.5".to_string();
    st.met_monthly_budget = "900".to_string();
    st.met_spike_10m = "25".to_string();
    assert!(save_metered_action(&mut st, &dir));

    let reloaded = MeteredPreferences::from_json_tolerant(
        &read_json_value(&dir.join("metered.json"))
            .map_err(|e| e.to_string())?
            .unwrap_or_default(),
    );
    assert!(!reloaded.log_reader.claude_enabled);
    assert!(reloaded.log_reader.codex_enabled);
    assert!(!reloaded.log_reader.antigravity_enabled);
    assert!(reloaded.log_reader.mimocode_enabled);
    assert!(!reloaded.log_reader.opencode_enabled);
    assert!(reloaded.log_reader.hermes_enabled);
    assert!(!reloaded.log_reader.openclaw_enabled);
    assert!(reloaded.log_reader.extra.is_empty());
    assert!(!reloaded.accounts[0].enabled);

    let mut st2 = SettingsState::default();
    st2.hydrate_from_data_dir(&dir);
    assert_eq!(
        st2.met_log_sources,
        [false, true, false, true, false, true, false]
    );
    assert_eq!(st2.met_daily_budget, "88.5");
    assert_eq!(st2.met_monthly_budget, "900");
    assert_eq!(st2.met_spike_10m, "25");

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn prefs_retention_validation_and_agents_approval_custom_preserve() -> Result<(), String> {
    let dir = temp_dir("prefs-agents");
    let mut st = SettingsState {
        prefs_retention_days: "3".to_string(),
        ..SettingsState::default()
    };
    assert!(!save_prefs_action(&mut st, &dir));
    assert!(st.field_error(EDIT_PREFS_RETENTION).is_some());

    let mut af = AgentsFile::default();
    af.agents.custom_agents.push(CustomAgentSpec {
        agent_id: "custom:aider".to_string(),
        label: "Aider".to_string(),
        pattern: "aider".to_string(),
        extra: BTreeMap::from([("note".to_string(), json!("keep-me"))]),
    });
    write_schema_json(&dir.join("agents.json"), &af, true).map_err(|e| e.to_string())?;

    let mut st2 = SettingsState::default();
    st2.hydrate_from_data_dir(&dir);
    st2.agent_notify_approval = false;
    st2.agent_custom_keywords = "aider, mybot".to_string();
    assert!(save_agents_action(&mut st2, &dir));

    let (reloaded, _) = AgentsFile::from_json_with_migration(
        &read_json_value(&dir.join("agents.json"))
            .map_err(|e| e.to_string())?
            .unwrap_or_default(),
    );
    assert!(!reloaded.agents.notify_on_approval);
    assert_eq!(reloaded.agents.custom_agents.len(), 2);
    assert_eq!(reloaded.agents.custom_agents[0].agent_id, "custom:aider");
    assert_eq!(
        reloaded.agents.custom_agents[0].extra.get("note"),
        Some(&json!("keep-me"))
    );

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn mimo_reuse_key_guards_official_https_and_claude_hook_parses_entries() -> Result<(), String> {
    let mk = |url: &str| SettingsState {
        hookup_provider: "xiaomi_mimo".to_string(),
        hookup_reuse_mimo_key: true,
        hookup_base_url: url.to_string(),
        ..SettingsState::default()
    };
    let st_ok = mk("https://token-plan-cn.xiaomimimo.com/anthropic");
    let key = resolve_hookup_api_key_with(&st_ok, || Ok(Some("tp-vault-key".to_string())))?;
    assert_eq!(key, "tp-vault-key");

    let st_bad_http = mk("http://token-plan-cn.xiaomimimo.com/anthropic");
    assert!(
        resolve_hookup_api_key_with(&st_bad_http, || Ok(Some("tp-vault".to_string()))).is_err()
    );

    let st_bad_host = mk("https://evil.example/xiaomimimo.com");
    assert!(
        resolve_hookup_api_key_with(&st_bad_host, || Ok(Some("tp-vault".to_string()))).is_err()
    );

    let dir = temp_dir("claude-hook");
    let path = dir.join("settings.json");
    std::fs::write(&path, r#"{"theme":"dark"}"#).map_err(|e| e.to_string())?;
    assert!(!has_tpm_claude_hook(&path));
    install_claude_hook_file(
        &path,
        "\"TokenPlanMonitor.exe\" agent-hook --agent claude_code",
    )?;
    assert!(has_tpm_claude_hook(&path));
    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn resolve_mimo_plan_account_id_prefers_selected_then_first_enabled_then_legacy() {
    use crate::main_window::settings::apply_hookup::resolve_mimo_plan_account_id;
    use tpm_core::schema::config::PlanAccountConfig;

    let mut st = SettingsState::default();
    assert_eq!(resolve_mimo_plan_account_id(&st), None);

    let mk_acc = |id: &str, prov: &str, enabled: bool| PlanAccountConfig {
        account_id: id.to_string(),
        provider: prov.to_string(),
        region: "cn".to_string(),
        label: id.to_string(),
        enabled,
        plan_scope: "all".to_string(),
        extra: BTreeMap::new(),
    };
    st.plan_accounts = vec![
        mk_acc("default_volcengine", "volcengine", true),
        mk_acc("xiaomi_mimo_abcd1234", "xiaomi_mimo", true),
        mk_acc("xiaomi_mimo_efgh5678", "xiaomi_mimo", true),
    ];
    st.selected_plan_idx = 0;
    assert_eq!(
        resolve_mimo_plan_account_id(&st).as_deref(),
        Some("xiaomi_mimo_abcd1234")
    );
    st.selected_plan_idx = 2;
    assert_eq!(
        resolve_mimo_plan_account_id(&st).as_deref(),
        Some("xiaomi_mimo_efgh5678")
    );
    st.selected_plan_idx = 0;
    st.plan_accounts[1].enabled = false;
    st.plan_accounts[2].enabled = false;
    assert_eq!(resolve_mimo_plan_account_id(&st), None);
}

#[test]
fn mimo_reuse_disclosure_uses_overridden_region_domain() -> Result<(), String> {
    use crate::main_window::settings::apply_hookup::{
        mimo_reuse_disclosure, resolve_effective_hookup_url,
    };

    for (region, expected_host) in [
        ("", "token-plan-cn.xiaomimimo.com"),
        ("sgp", "token-plan-sgp.xiaomimimo.com"),
        ("ams", "token-plan-ams.xiaomimimo.com"),
    ] {
        let st = SettingsState {
            hookup_provider: "xiaomi_mimo".to_string(),
            hookup_base_url: "https://token-plan-cn.xiaomimimo.com/anthropic".to_string(),
            hookup_region_override: region.to_string(),
            hookup_reuse_mimo_key: true,
            ..SettingsState::default()
        };
        let eff_url = resolve_effective_hookup_url(&st);
        let text = mimo_reuse_disclosure(&st, "小米 MiMo · 主号", &eff_url)
            .ok_or_else(|| format!("expected reuse disclosure line for region={region}"))?;
        assert!(
            text.contains(expected_host),
            "region={region} disclosure={text} missing {expected_host}"
        );
        if !region.is_empty() {
            assert!(
                !text.contains("token-plan-cn.xiaomimimo.com"),
                "region={region} unexpectedly leaked CN host: {text}"
            );
        }
    }
    Ok(())
}
