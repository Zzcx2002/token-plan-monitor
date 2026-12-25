#![forbid(unsafe_code)]

//! Targeted unit tests for Wave R3-B polish, audit fixes (H-1..H-4, M-1..M-4, L-1), and invariants.

use tpm_core::schema::config::is_valid_provider_region;
use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences};
use tpm_core::schema::{read_json_value, write_schema_json};

use crate::main_window::controls::HitAction;
use crate::main_window::settings::async_ops::apply_models_results;
use crate::main_window::settings::dispatch::dispatch_settings_hit;
use crate::main_window::settings::page_account::{
    is_keyless_provider, region_options_for_provider, PLAN_PROVIDERS,
};
use crate::main_window::settings::page_hookup_adv::{
    effective_hookup_base_url, region_overrides_for_provider,
};
use crate::main_window::settings::{SettingsState, EDIT_MET_BALANCE_ALERT, EDIT_MET_FX_USD};
use crate::state::CardTabMode;
use crate::state_load::load_live_view_state;

struct TempDirGuard(std::path::PathBuf);
impl Drop for TempDirGuard {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn sample_metered_account() -> MeteredAccountConfig {
    MeteredAccountConfig {
        account_id: "m1".to_string(),
        provider: "deepseek".to_string(),
        label: "DS".to_string(),
        enabled: true,
        region: "cn-beijing".to_string(),
        base_url: String::new(),
        reuse_plan_credentials: false,
        currency: "CNY".to_string(),
        daily_budget: None,
        monthly_budget: None,
        balance_alert_threshold: None,
        spike_10m_threshold: None,
        proxy_inject_key: false,
        refresh_minutes: 15,
        allow_unauthenticated_passthrough: false,
        extra: Default::default(),
    }
}

#[test]
fn m14_and_m4_keyless_hiding_and_valid_l1_region_options() {
    assert!(is_keyless_provider("antigravity"));
    assert!(is_keyless_provider("codex"));
    assert!(!is_keyless_provider("volcengine"));
    assert!(!is_keyless_provider("bailian"));
    assert!(!is_keyless_provider("xiaomi_mimo"));

    let bailian_regs: Vec<&str> = region_options_for_provider("bailian")
        .iter()
        .map(|(v, _)| *v)
        .collect();
    assert_eq!(bailian_regs, vec!["cn-beijing"]);

    for (prov, _) in PLAN_PROVIDERS {
        let opts = region_options_for_provider(prov);
        assert!(!opts.is_empty(), "empty region options for {prov}");
        for (reg, _) in opts {
            assert!(
                is_valid_provider_region(prov, reg),
                "invalid region {reg} for provider {prov}"
            );
        }
    }
}

#[test]
fn m17_and_m2_hookup_l2_fields_and_region_override() {
    assert!(region_overrides_for_provider("volcengine").is_empty());
    assert!(region_overrides_for_provider("bailian").is_empty());
    assert!(!region_overrides_for_provider("xiaomi_mimo").is_empty());

    let mut st = SettingsState {
        hookup_provider: "xiaomi_mimo".to_string(),
        hookup_base_url: "https://token-plan-cn.xiaomimimo.com/anthropic".to_string(),
        ..SettingsState::default()
    };
    st.update_edit_value(
        crate::main_window::settings::EDIT_HOOK_SUBAGENT_MODEL,
        "claude-haiku-4-5".to_string(),
    );
    st.update_edit_value(
        crate::main_window::settings::EDIT_HOOK_AUTO_MODE_MODEL,
        "claude-sonnet-4-6".to_string(),
    );
    assert_eq!(st.hookup_subagent_model, "claude-haiku-4-5");
    assert_eq!(st.hookup_auto_mode_model, "claude-sonnet-4-6");

    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupRegion("sgp".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(
        st.hookup_base_url,
        "https://token-plan-sgp.xiaomimimo.com/anthropic"
    );
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupRegion(String::new()),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(
        st.hookup_base_url,
        "https://token-plan-cn.xiaomimimo.com/anthropic"
    );
    assert_eq!(
        effective_hookup_base_url("volcengine", "", "https://custom.invalid"),
        "https://ark.cn-beijing.volces.com/api/plan"
    );
}

#[test]
fn h1_h2_m26_non_empty_label_preserves_adv_fields_and_respect_env_proxy() -> Result<(), String> {
    let mut st = SettingsState::default();
    assert!(!st.met_allow_unauth_passthrough);
    assert!(st.met_proxy_respect_env_proxy);
    assert!(!st.is_expanded("metered:pipeline"));

    let mut prefs = MeteredPreferences::default();
    prefs.accounts.push(sample_metered_account());
    st.metered_accounts = prefs.accounts.clone();
    st.selected_metered_idx = 0;
    // H-1: non-empty met_edit_label triggers upsert_metered_account_in_prefs overwrite path.
    st.met_edit_label = "DeepSeek 主号".to_string();
    st.met_edit_base_url = "https://api.deepseek.com".to_string();

    for act in [
        HitAction::SettingsToggleMeteredUnauthPassthrough,
        HitAction::SettingsToggleMeteredRespectEnvProxy,
        HitAction::SettingsToggleMeteredOrca,
        HitAction::SettingsToggleMeteredFxEnabled,
        HitAction::SettingsToggleMeteredIncludeUsage,
    ] {
        let _ = dispatch_settings_hit(&mut st, &act, None, std::ptr::null_mut());
    }
    st.met_balance_alert_threshold = "12.5".to_string();
    st.met_fx_usd = "7.30".to_string();

    let dir = std::env::temp_dir().join(format!("tpm-r3b-m26-{}", uuid::Uuid::new_v4().simple()));
    let _cleanup = TempDirGuard(dir.clone());
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    write_schema_json(&dir.join("metered.json"), &prefs, true).map_err(|e| e.to_string())?;
    assert!(crate::main_window::settings::apply::save_metered_action(
        &mut st, &dir
    ));
    let val = read_json_value(&dir.join("metered.json"))
        .map_err(|e| e.to_string())?
        .ok_or_else(|| "missing metered.json".to_string())?;
    let reloaded = MeteredPreferences::from_json_tolerant(&val);
    assert!(reloaded.accounts[0].allow_unauthenticated_passthrough);
    assert_eq!(
        reloaded.accounts[0].balance_alert_threshold.as_deref(),
        Some("12.5")
    );
    assert!(!reloaded.proxy_respect_env_proxy);
    assert!(!reloaded.log_reader.orca_enabled);
    assert!(reloaded.fx.enabled);
    assert_eq!(
        reloaded.fx.rates.get("USD").map(String::as_str),
        Some("7.3")
    );
    assert!(!reloaded.proxy.inject_stream_usage);

    let mut st2 = SettingsState::default();
    st2.hydrate_from_data_dir(&dir);
    assert!(st2.met_allow_unauth_passthrough);
    assert!(!st2.met_proxy_respect_env_proxy);
    assert_eq!(st2.met_balance_alert_threshold, "12.5");
    assert!(!st2.met_orca_enabled);
    assert!(st2.met_fx_enabled);
    assert_eq!(st2.met_fx_usd, "7.3");
    assert!(!st2.met_include_usage);
    Ok(())
}

#[test]
fn h3_add_account_and_hydrate_else_reset_unauth_passthrough() -> Result<(), String> {
    let mut st = SettingsState {
        met_allow_unauth_passthrough: true,
        met_balance_alert_threshold: "99".to_string(),
        metered_accounts: vec![sample_metered_account()],
        selected_metered_idx: 0,
        ..SettingsState::default()
    };
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsAddMeteredAccount,
        None,
        std::ptr::null_mut(),
    );
    assert!(!st.met_allow_unauth_passthrough);
    assert!(st.met_balance_alert_threshold.is_empty());

    let dir = std::env::temp_dir().join(format!("tpm-r3b-h3-{}", uuid::Uuid::new_v4().simple()));
    let _cleanup = TempDirGuard(dir.clone());
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    write_schema_json(
        &dir.join("metered.json"),
        &MeteredPreferences::default(),
        true,
    )
    .map_err(|e| e.to_string())?;
    st.met_allow_unauth_passthrough = true;
    st.met_balance_alert_threshold = "50".to_string();
    st.hydrate_from_data_dir(&dir);
    assert!(!st.met_allow_unauth_passthrough);
    assert!(st.met_balance_alert_threshold.is_empty());
    Ok(())
}

#[test]
fn h4_validates_balance_alert_and_fx_usd_and_clears_removed_rate() {
    let mut st = SettingsState {
        met_balance_alert_threshold: "-1".to_string(),
        ..SettingsState::default()
    };
    assert!(!st.validate_metered());
    assert_eq!(
        st.validation_error.as_ref().map(|e| e.field_id),
        Some(EDIT_MET_BALANCE_ALERT)
    );
    st.met_balance_alert_threshold = "abc".to_string();
    assert!(!st.validate_metered());
    st.met_balance_alert_threshold.clear();

    st.met_fx_usd = "0".to_string();
    assert!(!st.validate_metered());
    assert_eq!(
        st.validation_error.as_ref().map(|e| e.field_id),
        Some(EDIT_MET_FX_USD)
    );
    st.met_fx_usd = "-7.2".to_string();
    assert!(!st.validate_metered());
    st.met_fx_usd.clear();
    assert!(st.validate_metered());

    let mut prefs = MeteredPreferences::default();
    assert!(prefs.fx.rates.contains_key("USD"));
    crate::main_window::settings::page_metered_adv::apply_metered_adv_fields(&st, &mut prefs);
    assert!(!prefs.fx.rates.contains_key("USD"));
}

#[test]
fn m1_island_menu_persists_show_idle_and_ui_state() -> Result<(), String> {
    let dir = std::env::temp_dir().join(format!("tpm-r3b-m1-{}", uuid::Uuid::new_v4().simple()));
    let _cleanup = TempDirGuard(dir.clone());
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    crate::surfaces::island_menu::persist_island_show_idle(&dir, true);
    crate::surfaces::island_menu::persist_island_ui_state(&dir, true, true);
    let vs = load_live_view_state(&dir, true);
    assert!(vs.agent_island_show_idle);
    let ap = read_json_value(&dir.join("appearance.json"))
        .map_err(|e| e.to_string())?
        .ok_or_else(|| "missing appearance.json".to_string())?;
    assert_eq!(
        ap.get("island_pinned").and_then(|v| v.as_bool()),
        Some(true)
    );
    assert_eq!(
        ap.get("island_expanded").and_then(|v| v.as_bool()),
        Some(true)
    );
    Ok(())
}

#[test]
fn card_tab_mode_persists_in_appearance_json() -> Result<(), String> {
    let dir = std::env::temp_dir().join(format!("tpm-r3b-tab-{}", uuid::Uuid::new_v4().simple()));
    let _cleanup = TempDirGuard(dir.clone());
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let mut p = crate::state::AppPersistence::load(&dir);
    p.appearance.extra.insert(
        "card_tab_mode".to_string(),
        serde_json::Value::String("metered".to_string()),
    );
    p.save_all().map_err(|e| e.to_string())?;
    let vs = load_live_view_state(&dir, true);
    assert_eq!(vs.card_tab_mode, CardTabMode::Metered);
    Ok(())
}

#[test]
fn f30_models_async_discards_stale_generation() {
    use tpm_core::hookup::catalog::CatalogFetchOutcome;
    use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
    let mut st = SettingsState {
        hookup_models_gen: 2,
        ..SettingsState::default()
    };
    let stale = CatalogFetchOutcome {
        models: vec![CatalogModelEntry {
            id: "stale-model".to_string(),
            label: "stale-model".to_string(),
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
    let fresh = CatalogFetchOutcome {
        models: vec![CatalogModelEntry {
            id: "fresh-model".to_string(),
            label: "fresh-model".to_string(),
            lightweight: false,
            multiplier: None,
        }],
        ..stale.clone()
    };
    assert!(!apply_models_results(&mut st, 1, stale));
    assert!(st.hookup_catalog_models.is_empty());
    assert!(apply_models_results(&mut st, 2, fresh));
    assert_eq!(
        st.hookup_catalog_models
            .iter()
            .map(|m| m.id.as_str())
            .collect::<Vec<_>>(),
        vec!["fresh-model"]
    );
}

#[test]
fn vk_escape_closes_dropdown_before_hiding_window() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mut mw = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;
    mw.tokens.model_dropdown_open = true;
    assert!(mw.on_key_down(0x1B));
    assert!(!mw.tokens.model_dropdown_open);
    mw.history.account_dropdown_open = true;
    assert!(mw.on_key_down(0x1B));
    assert!(!mw.history.account_dropdown_open);
    assert!(!mw.on_key_down(0x1B));
    Ok(())
}

#[test]
fn island_delta_pulse_auto_stops_and_respects_reduced_motion() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = crate::surfaces::SharedRenderer::new();
    let waiting = crate::state::fixture_view_state(true, true);
    let mut island = crate::surfaces::island::IslandSurface::new(120, 10, true, false)?;
    island.show(&waiting, &renderer)?;
    assert!(!island.note_tokens(100, 1000, &waiting));
    assert_eq!(island.delta_tokens(), 0);
    assert!(island.note_tokens(250, 1200, &waiting));
    assert_eq!(island.delta_tokens(), 150);
    assert!(island.delta_pulse_active());
    assert!(island.timer_armed());
    island.on_timer_tick(3600, &waiting, &renderer)?;
    assert!(!island.delta_pulse_active());
    assert_eq!(island.delta_tokens(), 0);
    assert!(!island.timer_armed());
    island.set_reduce_motion(true, &waiting);
    assert!(island.note_tokens(500, 4000, &waiting));
    assert_eq!(island.delta_tokens(), 250);
    assert!(!island.delta_pulse_active());
    assert!(!island.timer_armed());
    island.hide();
    Ok(())
}

#[test]
fn openclaw_box_downsample_is_symmetric() -> Result<(), String> {
    let pool = crate::render::brand_icons::BrandIconPool::global();
    let mut pm =
        tiny_skia::Pixmap::new(16, 16).ok_or_else(|| "Pixmap::new(16, 16) failed".to_string())?;
    let mut view = pm.as_mut();
    assert!(pool.draw_into(&mut view, "openclaw", false, 0.0, 0.0, 16.0));
    let data = pm.data();
    let mut diff_sum = 0i32;
    for y in 0..16 {
        for x in 0..8 {
            let l = data[(y * 16 + x) * 4 + 3] as i32;
            let r = data[(y * 16 + (15 - x)) * 4 + 3] as i32;
            diff_sum += (l - r).abs();
        }
    }
    assert!(
        diff_sum <= 16,
        "openclaw 16px alpha asymmetry too large: {diff_sum}"
    );
    Ok(())
}
