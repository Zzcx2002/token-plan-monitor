#![forbid(unsafe_code)]

use super::*;
use crate::runtime::collector_metered::load_metered_aggregates_with_tz;
use crate::runtime::collector_metered_agg::{ingest_into_rollup_ext, TzContext};
use crate::schema::metered::MeteredAccountConfig;

fn make_acc(id: &str, budget: Option<&str>) -> MeteredAccountConfig {
    MeteredAccountConfig {
        account_id: id.into(),
        provider: "deepseek".into(),
        label: id.into(),
        enabled: true,
        region: "cn-beijing".into(),
        base_url: String::new(),
        reuse_plan_credentials: false,
        currency: "CNY".into(),
        daily_budget: budget.map(str::to_string),
        monthly_budget: None,
        balance_alert_threshold: None,
        spike_10m_threshold: None,
        proxy_inject_key: false,
        refresh_minutes: 15,
        allow_unauthenticated_passthrough: false,
        extra: BTreeMap::new(),
    }
}

#[test]
fn sqlite_reads_cache_saved_fx_and_projects_heatmap_and_deltas() -> Result<(), String> {
    let dir = std::env::temp_dir().join(format!("tpm-r11-dash-{}", uuid::Uuid::new_v4().simple()));
    let metered_dir = dir.join("metered");
    std::fs::create_dir_all(&metered_dir).map_err(|e| e.to_string())?;
    let ledger = crate::ledger::MeteredLedger::open(&metered_dir.join("ledger.sqlite3"))
        .map_err(|e| e.to_string())?;
    let now = DateTime::parse_from_rfc3339("2026-12-20T12:00:00Z")
        .map_err(|e| e.to_string())?
        .with_timezone(&Utc);
    let yest = now - Duration::days(1);
    for (id, dt, tok, cost, saved) in [
        ("t1", now, 1000_i64, "2.00", "0.50"),
        ("y1", yest, 500_i64, "1.00", "0.25"),
    ] {
        ledger
            .conn()
            .execute(
                "INSERT INTO events (event_id, ts_utc, ts_epoch_ms, utc_month, account_id, provider, model, input_tokens, output_tokens, cache_read_tokens, requests, estimated_cost_dec, cache_saved_cost_dec, currency, source)
                 VALUES (?1, ?2, ?3, '2026-12', 'a1', 'deepseek', 'deepseek-chat', ?4, 100, 400, 1, ?5, ?6, 'USD', 'local_log')",
                rusqlite::params![id, dt.to_rfc3339(), dt.timestamp_millis(), tok, cost, saved],
            )
            .map_err(|e| e.to_string())?;
    }
    drop(ledger);

    let mut prefs = MeteredPreferences::default();
    prefs.fx.enabled = true;
    prefs.fx.target_currency = "CNY".into();
    prefs.fx.rates.insert("USD".into(), "7.0".into());
    prefs.accounts.push(make_acc("a1", Some("20.0")));
    prefs.accounts.push(make_acc("a2", Some("10.0")));
    let mut cache = crate::runtime::collector_metered::MeteredAggCache::new();
    let agg = load_metered_aggregates_with_tz(&dir, &prefs, &HashMap::new(), now, 0, &mut cache)
        .ok_or("expected agg")?;
    let dash = &agg.dashboard;
    assert_eq!(dash.hero.today_cost, Decimal::new(140, 1));
    assert_eq!(dash.hero.today_cache_saved, Decimal::new(35, 1));
    assert_eq!(dash.hero.effective_daily_budget, Some(Decimal::new(300, 1)));
    let pct = dash.hero.daily_budget_pct.ok_or("expected budget pct")?;
    assert!((pct - 46.666_668).abs() < 0.01);
    assert_eq!(dash.windows[0].tokens_delta_pct, Some(50.0));
    assert_eq!(dash.windows[1].tokens_delta_pct, None);
    // `deepseek` uses UTC+8 billing TZ, so `12:00Z` lands in hour `20`.
    assert_eq!(dash.today_hourly[20].cache_saved, Decimal::new(35, 1));
    assert_eq!(dash.earliest_day, Some((2026, 12, 19)));
    assert_eq!(dash.heatmap[0].tier, HeatmapTier::BeforeCollection);
    assert_eq!(dash.heatmap[82].tier, HeatmapTier::Level3);
    assert_eq!(dash.heatmap[83].tier, HeatmapTier::Level4);
    assert_eq!((dash.hourly_cells.len(), dash.daily_cells.len()), (1, 2));
    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn overflow_models_fold_to_other_and_respect_caps_and_budget_fallback() -> Result<(), String> {
    let now = DateTime::parse_from_rfc3339("2026-12-20T10:00:00Z")
        .map_err(|e| e.to_string())?
        .with_timezone(&Utc);
    let mut prefs = MeteredPreferences::default();
    prefs.fx.target_currency = "CNY".into();
    prefs
        .extra
        .insert("default_daily_budget".into(), serde_json::json!("12.5"));
    prefs.accounts.push(make_acc("a1", None));

    let mut tz = TzContext::new(&prefs, now, 0);
    let mut rollup = CompactRollup::default();
    for mi in 0..40_u64 {
        let (ev_day, ev_hour, today_ymd, yest_ymd, now_ym) =
            tz.classify_with_hour("a1", "deepseek", now.timestamp_millis());
        ingest_into_rollup_ext(
            &mut rollup,
            format!("m-{mi:02}"),
            "a1".into(),
            "deepseek".into(),
            "local_log".into(),
            TokenDims {
                input: 1000 - mi * 10,
                ..TokenDims::default()
            },
            1,
            now.timestamp_millis(),
            Decimal::ONE,
            Decimal::ZERO,
            "CNY",
            ev_day,
            ev_hour,
            today_ymd,
            yest_ymd,
            now_ym,
        );
    }
    let dash = build_dashboard_projection(&rollup, &prefs, now, 0);
    assert_eq!(dash.hero.effective_daily_budget, Some(Decimal::new(125, 1)));
    assert_eq!(dash.model_dict.len(), MAX_DASHBOARD_MODELS + 1);
    assert!(dash.model_dict.len() <= MAX_MODEL_DICT && dash.source_dict.len() <= MAX_SOURCE_DICT);
    assert!(
        dash.daily_cells.len() <= MAX_DAILY_CELLS && dash.hourly_cells.len() <= MAX_HOURLY_CELLS
    );
    assert!(dash
        .model_dict
        .iter()
        .any(|m| m.model_key == OTHER_MODEL_KEY));
    Ok(())
}
