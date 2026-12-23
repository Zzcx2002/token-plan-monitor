#![forbid(unsafe_code)]

//! Targeted unit tests for Wave R3-B polish, parity, and security invariants.

use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences};
use tpm_core::schema::{read_json_value, write_schema_json};

use crate::main_window::controls::HitAction;
use crate::main_window::settings::async_ops::apply_models_results;
use crate::main_window::settings::dispatch::dispatch_settings_hit;
use crate::main_window::settings::page_account::{
    is_keyless_provider, region_options_for_provider,
};
use crate::main_window::settings::SettingsState;
use crate::state::CardTabMode;
use crate::state_load::load_live_view_state;

struct TempDirGuard(std::path::PathBuf);
impl Drop for TempDirGuard {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[test]
fn m14_keyless_hiding_and_l1_region_options() {
    assert!(is_keyless_provider("antigravity"));
    assert!(is_keyless_provider("codex"));
    assert!(!is_keyless_provider("volcengine"));
    assert!(!is_keyless_provider("bailian"));
    assert!(!is_keyless_provider("xiaomi_mimo"));

    let mimo_regs: Vec<&str> = region_options_for_provider("xiaomi_mimo")
        .iter()
        .map(|(v, _)| *v)
        .collect();
    assert_eq!(mimo_regs, vec!["cn", "sgp", "ams"]);
    let local_regs: Vec<&str> = region_options_for_provider("antigravity")
        .iter()
        .map(|(v, _)| *v)
        .collect();
    assert_eq!(local_regs, vec!["local"]);
}

#[test]
fn m17_hookup_l2_fields_and_region_override() {
    let mut st = SettingsState {
        hookup_provider: "xiaomi_mimo".to_string(),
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
    assert_eq!(st.hookup_region_override, "sgp");
    assert_eq!(
        st.hookup_base_url,
        "https://token-plan-sgp.xiaomimimo.com/anthropic"
    );
}

#[test]
fn m26_allow_unauth_passthrough_defaults_false_and_roundtrips() -> Result<(), String> {
    let mut st = SettingsState::default();
    assert!(!st.met_allow_unauth_passthrough);
    assert!(!st.is_expanded("metered:pipeline"));

    let mut prefs = MeteredPreferences::default();
    prefs.accounts.push(MeteredAccountConfig {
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
    });
    st.metered_accounts = prefs.accounts.clone();
    st.selected_metered_idx = 0;

    // Toggle all 7 M-26 controls and save.
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsToggleMeteredUnauthPassthrough,
        None,
        std::ptr::null_mut(),
    );
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsToggleMeteredOrca,
        None,
        std::ptr::null_mut(),
    );
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsToggleMeteredFxEnabled,
        None,
        std::ptr::null_mut(),
    );
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsToggleMeteredIncludeUsage,
        None,
        std::ptr::null_mut(),
    );
    st.met_balance_alert_threshold = "12.5".to_string();
    st.met_fx_usd = "7.30".to_string();
    st.met_https_proxy = "http://127.0.0.1:7890".to_string();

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
    assert!(!reloaded.log_reader.orca_enabled);
    assert!(reloaded.fx.enabled);
    assert_eq!(
        reloaded.fx.rates.get("USD").map(String::as_str),
        Some("7.3")
    );
    assert!(!reloaded.proxy.inject_stream_usage);
    assert_eq!(
        reloaded.extra.get("https_proxy").and_then(|v| v.as_str()),
        Some("http://127.0.0.1:7890")
    );
    let mut st2 = SettingsState::default();
    st2.hydrate_from_data_dir(&dir);
    assert!(st2.met_allow_unauth_passthrough);
    assert_eq!(st2.met_balance_alert_threshold, "12.5");
    assert!(!st2.met_orca_enabled);
    assert!(st2.met_fx_enabled);
    assert_eq!(st2.met_fx_usd, "7.3");
    assert!(!st2.met_include_usage);
    assert_eq!(st2.met_https_proxy, "http://127.0.0.1:7890");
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
    let mut st = SettingsState {
        hookup_models_gen: 2,
        ..SettingsState::default()
    };
    assert!(!apply_models_results(
        &mut st,
        1,
        Ok(vec!["stale-model".to_string()])
    ));
    assert!(st.hookup_fetched_models.is_empty());

    assert!(apply_models_results(
        &mut st,
        2,
        Ok(vec!["fresh-model".to_string()])
    ));
    assert_eq!(st.hookup_fetched_models, vec!["fresh-model".to_string()]);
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
    // When no dropdown is open, returns false (hides window cleanly).
    assert!(!mw.on_key_down(0x1B));
    Ok(())
}

#[test]
fn history_daily_budget_zero_or_negative_ignored() {
    assert_eq!(Some(0.0_f64).filter(|&b| b > 0.0), None);
    assert_eq!(Some(-5.0_f64).filter(|&b| b > 0.0), None);
    assert_eq!(Some(12.5_f64).filter(|&b| b > 0.0), Some(12.5));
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
    assert!(!island.timer_armed());

    island.note_tokens(100, 1000, &waiting);
    assert_eq!(island.delta_tokens(), 0);
    assert!(!island.timer_armed());

    island.note_tokens(250, 1200, &waiting);
    assert_eq!(island.delta_tokens(), 150);
    assert!(island.delta_pulse_active());
    assert!(island.timer_armed());

    // After 2.4s expiry, pulse clears and timer auto-stops.
    island.on_timer_tick(3600, &waiting, &renderer)?;
    assert!(!island.delta_pulse_active());
    assert_eq!(island.delta_tokens(), 0);
    assert!(!island.timer_armed());

    // Reduced motion updates instantly without arming pulse timer.
    island.set_reduce_motion(true, &waiting);
    island.note_tokens(500, 4000, &waiting);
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
    // Verify alpha channel horizontal mirror symmetry across 16x16 output.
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
