#![forbid(unsafe_code)]

//! Automated Regression Gates #1 & #2 + Addendum tests (`R-01`/`R-03`/`M-04`/`M-09`/`M-19`).

use std::collections::BTreeMap;
use std::path::PathBuf;

use chrono::{DateTime, Datelike, Duration, Utc};
use rust_decimal::Decimal;
use serde_json::json;
use tpm_core::schema::config::ConfigFile;
use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences, DEFAULT_PROXY_PORT};
use tpm_core::schema::{read_json_value, write_schema_json};

use crate::collector_metered::{ingest_into_rollup, materialize_agg, CompactRollup, TzContext};
use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply::{
    delete_plan_account_with, save_metered_action, save_plan_account_with,
};
use crate::main_window::settings::apply_hookup::validate_hookup_key_with;
use crate::main_window::settings::dispatch::{dispatch_settings_hit, SettingsEffect};
use crate::main_window::settings::page_metered_crud::upsert_metered_account_with;
use crate::main_window::settings::{SettingsState, EDIT_HOOK_BASE_URL, EDIT_HOOK_KEY};
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::AppPersistence;
use crate::state_m3::{TokenDims, TokenRange};

fn temp_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("tpm-r1-{tag}-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    dir
}

// ---------------------------------------------------------------------------
// Gate #2: Settings round-trip, P1/P2 fixes, R-01, R-03, M-04, M-09, M-19
// ---------------------------------------------------------------------------

#[test]
fn gate2_proxy_default_port_is_18765_and_no_18432_fallback() {
    assert_eq!(DEFAULT_PROXY_PORT, 18765);
    let mut st = SettingsState {
        met_proxy_port: String::new(),
        hookup_reuse_mimo_key: true,
        ..SettingsState::default()
    };
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupSource("proxy".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(st.hookup_base_url, "http://127.0.0.1:18765");
    assert!(!st.hookup_base_url.contains("18432"));
    assert!(!st.hookup_reuse_mimo_key);
}

#[test]
fn gate2_prefs_retention_single_source_and_default_show_card_survives_save_all(
) -> Result<(), String> {
    let dir = temp_dir("prefs-m19");
    let mut cfg = ConfigFile::default();
    cfg.settings.refresh_minutes = 45;
    cfg.settings.region = "ap-southeast-1".to_string();
    cfg.settings
        .extra
        .insert("custom_top".to_string(), json!("keep"));
    write_schema_json(&dir.join("config.json"), &cfg, true).map_err(|e| e.to_string())?;
    std::fs::write(
        dir.join("appearance.json"),
        json!({ "theme": "dark" }).to_string(),
    )
    .map_err(|e| e.to_string())?;

    let mut st = SettingsState {
        default_show_card: false,
        prefs_retention_days: "180".to_string(),
        ..SettingsState::default()
    };
    let eff = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSavePrefs,
        Some(&dir),
        std::ptr::null_mut(),
    );
    assert_eq!(
        eff,
        Some(SettingsEffect::PrefsSaved {
            default_show_card: false,
            retention_days: 180,
        })
    );

    // M-19: retention_days strictly in config.json, NOT appearance.json.
    let app = read_json_value(&dir.join("appearance.json"))
        .map_err(|e| e.to_string())?
        .unwrap_or_default();
    assert!(app.get("retention_days").is_none());
    let cfg_disk = ConfigFile::from_json_tolerant(
        &read_json_value(&dir.join("config.json"))
            .map_err(|e| e.to_string())?
            .unwrap_or_default(),
    );
    assert_eq!(cfg_disk.settings.refresh_minutes, 45);
    assert_eq!(cfg_disk.settings.region, "ap-southeast-1");
    assert_eq!(
        cfg_disk.settings.extra.get("custom_top"),
        Some(&json!("keep"))
    );
    assert_eq!(
        cfg_disk.settings.extra.get("retention_days"),
        Some(&json!(180))
    );
    assert_eq!(crate::collector_retention::load_retention_days(&dir), 180);

    // P1-2: AppPersistence synced from settings prevents stale save_all() overwrite.
    let mut persistence = AppPersistence::load(&dir);
    persistence.widget.widget.visible = true; // simulate stale in-memory state before sync
    persistence.sync_prefs_from_settings(false, 180);
    persistence.save_all().map_err(|e| e.to_string())?;

    let mut hydrated = SettingsState::default();
    hydrated.hydrate_from_data_dir(&dir);
    assert!(!hydrated.default_show_card);
    assert_eq!(hydrated.prefs_retention_days, "180");

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn gate2_plan_scope_r03_and_draft_credentials_and_delete_errors() -> Result<(), String> {
    let dir = temp_dir("r03-p24-p25");
    // Legacy "coding" / "token" read compatibility.
    let legacy = json!({
        "schema_version": 1,
        "settings": {
            "provider": "volcengine",
            "region": "cn-beijing",
            "refresh_minutes": 15,
            "alert": { "enabled": true, "threshold_percent": 10, "notify_on_reset": false },
            "accounts": [
                { "account_id": "a1", "provider": "volcengine", "region": "cn-beijing", "label": "V1", "enabled": true, "plan_scope": "coding", "extra_k": "keep" },
                { "account_id": "a2", "provider": "bailian", "region": "cn-beijing", "label": "B1", "enabled": true, "plan_scope": "token" }
            ]
        }
    });
    let parsed = ConfigFile::from_json_tolerant(&legacy);
    assert_eq!(parsed.settings.accounts[0].plan_scope, "coding_plan");
    assert_eq!(parsed.settings.accounts[1].plan_scope, "token_plan");
    assert_eq!(
        parsed.settings.accounts[0].extra.get("extra_k"),
        Some(&json!("keep"))
    );

    // P2-5: saving clears acc_key/acc_sk; switching provider clears draft creds.
    let mut st = SettingsState {
        acc_provider: "volcengine".to_string(),
        acc_region: "ap-southeast-1".to_string(),
        acc_plan_scope: "coding_plan".to_string(),
        acc_key: "ak-draft".to_string(),
        acc_sk: "sk-draft".to_string(),
        ..SettingsState::default()
    };
    assert!(save_plan_account_with(&mut st, &dir, |_p, _a, _s, _i| Ok(
        ()
    )));
    assert!(st.acc_key.is_empty());
    assert!(st.acc_sk.is_empty());
    assert_eq!(st.plan_accounts[0].plan_scope, "coding_plan");

    st.acc_key = "ak-temp".to_string();
    st.acc_sk = "sk-temp".to_string();
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectAccountProvider("bailian".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert!(st.acc_key.is_empty());
    assert!(st.acc_sk.is_empty());

    // P2-4: delete_plan_account_with propagates false on vault error.
    st.selected_plan_idx = 0;
    assert!(!delete_plan_account_with(&mut st, &dir, |_p, _id| {
        Err("vault denied".to_string())
    }));
    assert!(st
        .status_feedback
        .as_ref()
        .is_some_and(|(m, is_err)| *is_err && m.contains("vault denied")));

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn gate2_r01_metered_edit_preserves_all_six_non_ui_fields_and_log_sources() -> Result<(), String> {
    let dir = temp_dir("r01");
    let mut extra = BTreeMap::new();
    extra.insert("vendor_note".to_string(), json!("keep-extra"));
    let mut prefs = MeteredPreferences::default();
    prefs.accounts.push(MeteredAccountConfig {
        account_id: "m1".to_string(),
        provider: "deepseek".to_string(),
        label: "DS Original".to_string(),
        enabled: false,
        region: "cn-shanghai".to_string(),
        base_url: "https://api.deepseek.com".to_string(),
        reuse_plan_credentials: true,
        currency: "CNY".to_string(),
        daily_budget: Some("10".to_string()),
        monthly_budget: Some("100".to_string()),
        balance_alert_threshold: Some("5.5".to_string()),
        spike_10m_threshold: Some("3".to_string()),
        proxy_inject_key: true,
        refresh_minutes: 17,
        allow_unauthenticated_passthrough: true,
        extra,
    });
    write_schema_json(&dir.join("metered.json"), &prefs, true).map_err(|e| e.to_string())?;

    let mut st = SettingsState::default();
    st.hydrate_from_data_dir(&dir);
    st.selected_metered_idx = 0;
    st.met_edit_label = "DS Edited".to_string();
    st.met_edit_base_url = "https://api.deepseek.com/v1".to_string();
    st.met_edit_currency = "USD".to_string();
    st.met_log_sources = [true, false, true, false, true, false, true];
    let _ = upsert_metered_account_with(&mut st, &mut prefs, |_| Ok(None), |_, _, _| Ok(()))?;
    assert!(save_metered_action(&mut st, &dir));

    let reloaded = MeteredPreferences::from_json_tolerant(
        &read_json_value(&dir.join("metered.json"))
            .map_err(|e| e.to_string())?
            .unwrap_or_default(),
    );
    let a = &reloaded.accounts[0];
    assert_eq!(a.label, "DS Edited");
    assert_eq!(a.currency, "USD");
    assert!(!a.enabled);
    assert_eq!(a.region, "cn-shanghai");
    assert!(a.reuse_plan_credentials);
    assert_eq!(a.balance_alert_threshold.as_deref(), Some("5.5"));
    assert!(a.proxy_inject_key);
    assert_eq!(a.refresh_minutes, 17);
    assert!(a.allow_unauthenticated_passthrough);
    assert_eq!(a.extra.get("vendor_note"), Some(&json!("keep-extra")));
    assert_eq!(
        [
            reloaded.log_reader.claude_enabled,
            reloaded.log_reader.codex_enabled,
            reloaded.log_reader.antigravity_enabled,
            reloaded.log_reader.mimocode_enabled,
            reloaded.log_reader.opencode_enabled,
            reloaded.log_reader.hermes_enabled,
            reloaded.log_reader.openclaw_enabled,
        ],
        [true, false, true, false, true, false, true]
    );

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn gate2_m04_mimo_reuse_validator_and_auto_clear() {
    let mut st = SettingsState {
        hookup_provider: "xiaomi_mimo".to_string(),
        hookup_reuse_mimo_key: true,
        hookup_base_url: "https://evil.example/anthropic".to_string(),
        ..SettingsState::default()
    };
    // Rejects non-official URL when reuse is enabled.
    assert!(!validate_hookup_key_with(&mut st, || Ok(Some(
        "tp-ok".to_string()
    ))));
    assert!(st.field_error(EDIT_HOOK_BASE_URL).is_some());

    // Rejects missing Vault key even on official URL.
    st.hookup_base_url = "https://token-plan-cn.xiaomimimo.com/anthropic".to_string();
    st.validation_error = None;
    assert!(!validate_hookup_key_with(&mut st, || Ok(None)));
    assert!(st.field_error(EDIT_HOOK_KEY).is_some());

    // Passes on official URL + valid tp- Vault key.
    st.validation_error = None;
    assert!(validate_hookup_key_with(&mut st, || Ok(Some(
        "tp-valid".to_string()
    ))));

    // Editing URL away from official MiMo domain auto-clears reuse flag.
    st.update_edit_value(EDIT_HOOK_BASE_URL, "https://other.example/v1".to_string());
    assert!(!st.hookup_reuse_mimo_key);

    // Switching provider auto-clears reuse flag.
    st.hookup_reuse_mimo_key = true;
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupProvider("volcengine".to_string()),
        None,
        std::ptr::null_mut(),
    );
    assert!(!st.hookup_reuse_mimo_key);

    // P2-3: SettingsFetchHookupModels rejects non-official MiMo reuse URL.
    st.hookup_provider = "xiaomi_mimo".to_string();
    st.hookup_reuse_mimo_key = true;
    st.hookup_base_url = "https://evil.example/anthropic".to_string();
    let eff = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsFetchHookupModels,
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(eff, Some(SettingsEffect::None));
    assert!(st.hookup_feedback.as_ref().is_some_and(|(_, err)| *err));
}

#[test]
fn gate2_m09_windowed_token_aggregation_and_sparkline_by_model() -> Result<(), String> {
    let now: DateTime<Utc> = Utc::now();
    let mut rollup = CompactRollup::default();
    let today = (
        now.date_naive().year(),
        now.date_naive().month(),
        now.date_naive().day(),
    );
    let now_ym = (today.0, today.1);

    for (days_ago, model, tok) in [
        (0_i64, "claude-opus-4-6", 100_u64),
        (3_i64, "claude-opus-4-6", 200_u64),
        (12_i64, "claude-opus-4-6", 400_u64),
        (45_i64, "claude-opus-4-6", 800_u64),
        (0_i64, "gpt-5.3-codex", 50_u64),
    ] {
        let ev_dt = now - Duration::days(days_ago);
        let ev_day = (
            ev_dt.date_naive().year(),
            ev_dt.date_naive().month(),
            ev_dt.date_naive().day(),
        );
        ingest_into_rollup(
            &mut rollup,
            model.to_string(),
            "acc1".to_string(),
            "anthropic".to_string(),
            "claude_code".to_string(),
            TokenDims {
                input: tok,
                ..TokenDims::default()
            },
            1,
            ev_dt.timestamp_millis(),
            Decimal::ONE,
            "CNY",
            ev_day,
            today,
            now_ym,
        );
    }

    let agg = materialize_agg(
        &rollup,
        &std::collections::HashMap::new(),
        &MeteredPreferences::default(),
        &std::collections::HashMap::new(),
        now,
        0,
    );
    assert!(agg.token_stats.has_windowed_models);

    let sum_for = |range: TokenRange| -> u64 {
        let ts = TokensTabState {
            range,
            model_filter: Some("claude-opus-4-6".to_string()),
            ..TokensTabState::default()
        };
        ts.filtered_models_for_stats(&agg.token_stats)
            .iter()
            .map(|m| m.dims.total())
            .sum()
    };
    let (v_today, v_7d, v_30d, v_90d) = (
        sum_for(TokenRange::Today),
        sum_for(TokenRange::Days7),
        sum_for(TokenRange::Days30),
        sum_for(TokenRange::Days90),
    );
    assert_eq!((v_today, v_7d, v_30d, v_90d), (100, 300, 700, 1500));
    assert!(v_today < v_7d && v_7d < v_30d && v_30d < v_90d);

    let today_bucket = agg
        .token_stats
        .buckets
        .last()
        .ok_or_else(|| "today bucket missing".to_string())?;
    assert_eq!(
        today_bucket.by_model,
        vec![
            ("claude-opus-4-6".to_string(), 100),
            ("gpt-5.3-codex".to_string(), 50),
        ]
    );
    Ok(())
}

#[test]
fn gate2_materialize_agg_today_ymd_matches_tz_context_across_utc_midnight() -> Result<(), String> {
    // 2026-12-23T18:00:00Z falls on 2026-12-23 in UTC (0) and 2026-12-24 in UTC+8 (+28800).
    let now = DateTime::parse_from_rfc3339("2026-12-23T18:00:00Z")
        .map_err(|e| e.to_string())?
        .with_timezone(&Utc);
    let ev_utc_only = DateTime::parse_from_rfc3339("2026-12-23T10:00:00Z")
        .map_err(|e| e.to_string())?
        .with_timezone(&Utc);
    let ev_cn_next_day = DateTime::parse_from_rfc3339("2026-12-23T17:00:00Z")
        .map_err(|e| e.to_string())?
        .with_timezone(&Utc);
    let prefs = MeteredPreferences::default();

    for (tz_off, expected_today, expected_today_tok, expected_7d_tok) in [
        (0_i32, (2026, 12, 23), 300_u64, 300_u64),
        (8 * 3600_i32, (2026, 12, 24), 200_u64, 300_u64),
    ] {
        let mut tz_ctx = TzContext::new(&prefs, now, tz_off);
        let mut rollup = CompactRollup::default();
        for (ev_dt, tok) in [(ev_utc_only, 100_u64), (ev_cn_next_day, 200_u64)] {
            let (ev_day, today_ymd, now_ym) =
                tz_ctx.classify("acc1", "anthropic", ev_dt.timestamp_millis());
            assert_eq!(today_ymd, expected_today);
            ingest_into_rollup(
                &mut rollup,
                "claude-opus-4-6".to_string(),
                "acc1".to_string(),
                "anthropic".to_string(),
                "claude_code".to_string(),
                TokenDims {
                    input: tok,
                    ..TokenDims::default()
                },
                1,
                ev_dt.timestamp_millis(),
                Decimal::ONE,
                "USD",
                ev_day,
                today_ymd,
                now_ym,
            );
        }
        let agg = materialize_agg(
            &rollup,
            &std::collections::HashMap::new(),
            &prefs,
            &std::collections::HashMap::new(),
            now,
            tz_off,
        );
        assert_eq!(agg.summary.today_tokens, expected_today_tok);
        let sum_for = |range: TokenRange| -> u64 {
            TokensTabState {
                range,
                ..TokensTabState::default()
            }
            .filtered_models_for_stats(&agg.token_stats)
            .iter()
            .map(|m| m.dims.total())
            .sum()
        };
        assert_eq!(sum_for(TokenRange::Today), expected_today_tok);
        assert_eq!(sum_for(TokenRange::Days7), expected_7d_tok);
    }
    Ok(())
}

#[test]
fn gate2_island_manually_hidden_blocks_wake_until_cfg_change_or_manual_show() -> Result<(), String>
{
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = crate::surfaces::SharedRenderer::new();
    let mut island = crate::surfaces::island::IslandSurface::new(20, 20, true, true)?;
    let mut st = (*crate::state::fixture_view_state(true, false)).clone();

    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(island.is_visible());

    // Manual hide via MenuAction::ToggleIsland / CardHitAction::AgentFooter sets manually_hidden.
    island.toggle_manual(&st, &renderer);
    assert!(!island.is_visible());
    assert!(island.is_manually_hidden());

    // Subsequent Wake with unchanged config MUST NOT re-show island.
    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(!island.is_visible());
    assert!(island.is_manually_hidden());

    // Config toggle clears manually_hidden and re-applies config.
    st.agent_show_island = false;
    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(!island.is_visible());
    assert!(!island.is_manually_hidden());

    st.agent_show_island = true;
    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(island.is_visible());
    Ok(())
}
