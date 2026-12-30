#![forbid(unsafe_code)]

//! Targeted regression tests for `collector_live` (exact `Decimal` aggregation,
//! `reasoning_included_in_output`, and billing-timezone `daily`/`monthly`/`10m` alert isolation).

use std::str::FromStr;

use crate::schema::metered::{MeteredAccountConfig, MeteredPreferences};
use chrono::{TimeZone, Utc};
use rust_decimal::Decimal;

use crate::providers::models::{Credentials, QuotaWindow, UsageSnapshot};
use crate::runtime::alerts::AlertEvaluator;
use crate::runtime::collector_live::{
    load_cached_snapshot, load_plan_history, load_plan_history_filtered, nested_history_path,
    nested_snapshot_path, persist_snapshot_and_history, quota_account_hash,
};
use crate::runtime::collector_metered::{
    compute_pure_output, ingest_into_rollup, materialize_agg, CompactRollup, MeteredLedgerAgg,
    TzContext,
};
use crate::runtime::collector_metered_balance::add_currency_amount;
use crate::runtime::state_m3::TokenDims;
use crate::schema::config::{ConfigFile, PlanAccountConfig};
use std::collections::{BTreeMap, HashMap};

#[derive(Debug, Clone)]
struct RawLedgerRow {
    model: String,
    account_id: String,
    provider: String,
    source: String,
    input_tokens: u64,
    output_tokens: u64,
    cache_read_tokens: u64,
    cache_write_tokens: u64,
    reasoning_tokens: u64,
    reasoning_included_in_output: Option<bool>,
    requests: u64,
    ts_epoch_ms: i64,
    estimated_cost: Decimal,
}

fn aggregate_ledger_rows(
    rows: &[RawLedgerRow],
    prefs: &MeteredPreferences,
    now: chrono::DateTime<Utc>,
    local_tz_offset_sec: i32,
) -> MeteredLedgerAgg {
    let now_ms = now.timestamp_millis();
    let mut tz_ctx = TzContext::new(prefs, now, local_tz_offset_sec);
    let mut rollup = CompactRollup::default();
    let mut spend_10m: HashMap<String, BTreeMap<String, Decimal>> = HashMap::new();
    for r in rows {
        let pure_output = compute_pure_output(
            r.output_tokens,
            r.reasoning_tokens,
            r.reasoning_included_in_output,
        );
        let d = TokenDims {
            input: r.input_tokens,
            cache_read: r.cache_read_tokens,
            cache_write: r.cache_write_tokens,
            pure_output,
            reasoning: r.reasoning_tokens,
        };
        let (ev_day, today_ymd, now_ym) =
            tz_ctx.classify(&r.account_id, &r.provider, r.ts_epoch_ms);
        ingest_into_rollup(
            &mut rollup,
            r.model.clone(),
            r.account_id.clone(),
            r.provider.clone(),
            r.source.clone(),
            d,
            r.requests,
            r.ts_epoch_ms,
            r.estimated_cost,
            "CNY",
            ev_day,
            today_ymd,
            now_ym,
        );
        let age_ms = now_ms.saturating_sub(r.ts_epoch_ms);
        if (0..=600_000).contains(&age_ms) {
            add_currency_amount(
                spend_10m.entry(r.account_id.clone()).or_default(),
                "CNY",
                r.estimated_cost,
            );
        }
    }
    materialize_agg(
        &rollup,
        &spend_10m,
        prefs,
        &HashMap::new(),
        now,
        local_tz_offset_sec,
    )
}

fn make_prefs(account_id: &str, provider: &str) -> MeteredPreferences {
    let mut p = MeteredPreferences::default();
    p.accounts.push(MeteredAccountConfig {
        account_id: account_id.to_string(),
        provider: provider.to_string(),
        label: "DeepSeek Test".to_string(),
        enabled: true,
        region: "cn-beijing".to_string(),
        base_url: String::new(),
        reuse_plan_credentials: false,
        currency: "CNY".to_string(),
        daily_budget: Some("10".to_string()),
        monthly_budget: Some("50".to_string()),
        balance_alert_threshold: None,
        spike_10m_threshold: Some("5".to_string()),
        proxy_inject_key: false,
        refresh_minutes: 15,
        allow_unauthenticated_passthrough: false,
        extra: Default::default(),
    });
    p
}

#[test]
fn multi_row_aggregation_conserves_exact_decimal_precision() {
    let now = Utc
        .with_ymd_and_hms(2026, 12, 23, 4, 0, 0)
        .single()
        .unwrap_or_else(Utc::now);
    let prefs = make_prefs("m1", "deepseek");
    let rows: Vec<RawLedgerRow> = ["0.100001", "0.200002", "0.300003"]
        .into_iter()
        .map(|c| RawLedgerRow {
            model: "deepseek-v4".to_string(),
            account_id: "m1".to_string(),
            provider: "deepseek".to_string(),
            source: "local_proxy".to_string(),
            input_tokens: 100,
            output_tokens: 50,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
            reasoning_tokens: 10,
            reasoning_included_in_output: Some(true),
            requests: 1,
            ts_epoch_ms: now.timestamp_millis(),
            estimated_cost: Decimal::from_str(c).unwrap_or(Decimal::ZERO),
        })
        .collect();
    let agg = aggregate_ledger_rows(&rows, &prefs, now, 0);
    let expected = Decimal::from_str("0.600006").unwrap_or(Decimal::ZERO);
    assert_eq!(agg.summary.today_cost, expected);
    assert_eq!(agg.models[0].cost, expected);
    assert_eq!(agg.token_stats.models[0].requests, 3);
}

#[test]
fn pure_output_honors_reasoning_included_in_output_without_double_count() {
    // True: output already includes reasoning.
    assert_eq!(compute_pure_output(100, 40, Some(true)), 60);
    assert_eq!(compute_pure_output(100, 40, Some(true)) + 40, 100);
    // False: output excludes reasoning.
    assert_eq!(compute_pure_output(100, 40, Some(false)), 100);
    assert_eq!(compute_pure_output(100, 40, Some(false)) + 40, 140);
    // None: matches DDL generated-column rule.
    assert_eq!(compute_pure_output(30, 50, None), 30);
    assert_eq!(compute_pure_output(100, 40, None), 60);
}

#[test]
fn budget_alerts_isolate_yesterday_and_last_month_in_billing_tz() {
    // 2026-12-23 00:30 UTC == 2026-12-23 08:30 UTC+8 (DeepSeek CN billing TZ).
    let now = Utc
        .with_ymd_and_hms(2026, 12, 23, 0, 30, 0)
        .single()
        .unwrap_or_else(Utc::now);
    let prefs = make_prefs("m1", "deepseek");

    let yesterday_ms = Utc
        .with_ymd_and_hms(2026, 12, 22, 15, 0, 0)
        .single()
        .map(|d| d.timestamp_millis())
        .unwrap_or(0); // 2026-12-22 23:00 UTC+8 -> yesterday!
    let last_month_ms = Utc
        .with_ymd_and_hms(2026, 11, 28, 12, 0, 0)
        .single()
        .map(|d| d.timestamp_millis())
        .unwrap_or(0);

    let old_rows = vec![
        RawLedgerRow {
            model: "deepseek-v4".to_string(),
            account_id: "m1".to_string(),
            provider: "deepseek".to_string(),
            source: "local_proxy".to_string(),
            input_tokens: 10,
            output_tokens: 10,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
            reasoning_tokens: 0,
            reasoning_included_in_output: Some(false),
            requests: 1,
            ts_epoch_ms: yesterday_ms,
            estimated_cost: Decimal::from(25), // > daily budget 10, but yesterday!
        },
        RawLedgerRow {
            model: "deepseek-v4".to_string(),
            account_id: "m1".to_string(),
            provider: "deepseek".to_string(),
            source: "local_proxy".to_string(),
            input_tokens: 10,
            output_tokens: 10,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
            reasoning_tokens: 0,
            reasoning_included_in_output: Some(false),
            requests: 1,
            ts_epoch_ms: last_month_ms,
            estimated_cost: Decimal::from(99), // > monthly budget 50, but last month!
        },
    ];
    let agg_old = aggregate_ledger_rows(&old_rows, &prefs, now, 0);
    assert_eq!(agg_old.budget_inputs[0].daily_spend, Decimal::ZERO);
    assert_eq!(agg_old.budget_inputs[0].monthly_spend, Decimal::from(25));
    assert_eq!(agg_old.budget_inputs[0].spend_10m, Decimal::ZERO);
    let mut ev = AlertEvaluator::new();
    assert!(ev.evaluate_metered(&agg_old.budget_inputs, now).is_empty());

    // Now add today + last-10m spend crossing daily (10) and spike (5) thresholds.
    let mut mixed = old_rows;
    mixed.push(RawLedgerRow {
        model: "deepseek-v4".to_string(),
        account_id: "m1".to_string(),
        provider: "deepseek".to_string(),
        source: "local_proxy".to_string(),
        input_tokens: 10,
        output_tokens: 10,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        reasoning_tokens: 0,
        reasoning_included_in_output: Some(false),
        requests: 1,
        ts_epoch_ms: now.timestamp_millis() - 120_000, // 2 minutes ago
        estimated_cost: Decimal::from(12),
    });
    let agg_now = aggregate_ledger_rows(&mixed, &prefs, now, 0);
    assert_eq!(agg_now.budget_inputs[0].daily_spend, Decimal::from(12));
    assert_eq!(agg_now.budget_inputs[0].spend_10m, Decimal::from(12));
    let fired = ev.evaluate_metered(&agg_now.budget_inputs, now);
    assert!(fired.iter().any(|a| a.dedup_key == "daily_budget_100:m1"));
    assert!(fired.iter().any(|a| a.dedup_key == "spend_spike:m1"));
}

#[test]
fn snapshot_and_history_python_envelope_roundtrip_and_legacy_fallback(
) -> Result<(), Box<dyn std::error::Error>> {
    assert_eq!(
        quota_account_hash("antigravity", None).as_deref(),
        Some("beb63a329eeb")
    );
    assert_eq!(
        quota_account_hash("codex", None).as_deref(),
        Some("c0491bedd7b1")
    );

    let dir = std::env::temp_dir().join(format!(
        "tpm-fix4-snap-hist-{}",
        uuid::Uuid::new_v4().simple()
    ));
    std::fs::create_dir_all(&dir)?;
    let now = Utc
        .with_ymd_and_hms(2026, 12, 23, 3, 0, 0)
        .single()
        .ok_or("invalid date")?;
    let creds = Credentials::new("AK-FAKE-VOLC", "SK-FAKE-VOLC")?;
    let hash = quota_account_hash("volcengine", Some(&creds)).ok_or("missing hash")?;
    let acc = PlanAccountConfig {
        account_id: "default_volcengine".to_string(),
        provider: "volcengine".to_string(),
        label: "Volc".to_string(),
        enabled: true,
        region: "cn-beijing".to_string(),
        plan_scope: "all".to_string(),
        extra: Default::default(),
    };
    let w_agent = QuotaWindow {
        kind: "five_hour".to_string(),
        used_percent: 32.5,
        reset_at: Some(now + chrono::Duration::hours(2)),
        quota: Some(100.0),
        used: Some(32.5),
        label: Some("5h".to_string()),
    };
    let snap_agent =
        UsageSnapshot::new("agent_plan", Some("Agent".to_string()), now, vec![w_agent])?;
    persist_snapshot_and_history(&dir, &acc, Some(&hash), &snap_agent);

    let w_coding = QuotaWindow {
        kind: "weekly".to_string(),
        used_percent: 12.0,
        reset_at: None,
        quota: Some(100.0),
        used: Some(12.0),
        label: Some("7d".to_string()),
    };
    let snap_coding = UsageSnapshot::new(
        "coding_plan",
        Some("Coding".to_string()),
        now,
        vec![w_coding],
    )?;
    persist_snapshot_and_history(&dir, &acc, Some(&hash), &snap_coding);

    let sp = nested_snapshot_path(&dir, "volcengine", "cn-beijing", &hash);
    assert!(sp.is_file());
    let env_val: serde_json::Value = serde_json::from_slice(&std::fs::read(&sp)?)?;
    assert_eq!(env_val["schema_version"], 1);
    assert_eq!(env_val["source"]["provider"], "volcengine");
    assert_eq!(env_val["source"]["region"], "cn-beijing");
    assert_eq!(env_val["source"]["account"], hash);
    assert!(env_val["snapshot"]["windows"].is_array());
    assert!(env_val["snapshots"]["agent_plan"].is_object());
    assert!(env_val["snapshots"]["coding_plan"].is_object());

    let hp = nested_history_path(&dir, "volcengine", "cn-beijing");
    assert!(hp.is_file());
    let h_text = std::fs::read_to_string(&hp)?;
    let first_line: serde_json::Value =
        serde_json::from_str(h_text.lines().next().ok_or("empty history")?)?;
    assert_eq!(first_line["v"], 1);
    assert_eq!(first_line["account"], hash);
    assert!(first_line["windows"]["five_hour"].is_object());

    let view = load_cached_snapshot(&dir, &acc, Some(&hash), "Volc", "volcengine", 10.0)
        .ok_or("missing cached snapshot")?;
    assert_eq!(view.windows.len(), 1);
    let view_no_hash = load_cached_snapshot(&dir, &acc, None, "Volc", "volcengine", 10.0)
        .ok_or("missing fallback snapshot")?;
    assert_eq!(view_no_hash.windows.len(), 1);

    let legacy_acc = PlanAccountConfig {
        account_id: "legacy_flat".to_string(),
        provider: "codex".to_string(),
        label: "Legacy".to_string(),
        enabled: true,
        region: "local".to_string(),
        plan_scope: "all".to_string(),
        extra: Default::default(),
    };
    std::fs::write(
        dir.join("snapshots").join("legacy_flat.json"),
        r#"{"windows":[{"kind":"five_hour","used_percent":40.0,"label":"5h"}]}"#,
    )?;
    std::fs::write(
        dir.join("history").join("legacy_flat.jsonl"),
        r#"{"queried_at":"2026-12-23T04:00:00Z","windows":[{"kind":"five_hour","used_percent":40.0}]}"#,
    )?;
    let legacy_view = load_cached_snapshot(&dir, &legacy_acc, None, "Legacy", "openai", 10.0)
        .ok_or("missing legacy snapshot")?;
    assert_eq!(legacy_view.windows[0].used_percent, 40.0);

    let mut cfg = ConfigFile::default();
    cfg.settings.accounts = vec![acc, legacy_acc];
    let hist = load_plan_history(&dir, &cfg);
    let total_samples: usize = hist.cycles.iter().map(|c| c.samples.len()).sum();
    assert_eq!(total_samples, 3);

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn history_append_throttles_unchanged_repairs_torn_tail_and_filters_by_account(
) -> Result<(), Box<dyn std::error::Error>> {
    let dir = std::env::temp_dir().join(format!(
        "tpm-med1-history-{}",
        uuid::Uuid::new_v4().simple()
    ));
    std::fs::create_dir_all(&dir)?;
    let t0 = Utc
        .with_ymd_and_hms(2026, 12, 23, 1, 0, 0)
        .single()
        .ok_or("bad date")?;
    let acc_a = PlanAccountConfig {
        account_id: "volc_a".to_string(),
        provider: "volcengine".to_string(),
        label: "A".to_string(),
        enabled: true,
        region: "cn-beijing".to_string(),
        plan_scope: "all".to_string(),
        extra: Default::default(),
    };
    let hash_a = "aaaaaaaaaaaa";
    let hash_b = "bbbbbbbbbbbb";
    let make_snap = |ts, pct| -> Result<UsageSnapshot, Box<dyn std::error::Error>> {
        let w = QuotaWindow {
            kind: "five_hour".to_string(),
            used_percent: pct,
            reset_at: None,
            quota: Some(100.0),
            used: Some(pct),
            label: Some("5h".to_string()),
        };
        Ok(UsageSnapshot::new(
            "agent_plan",
            Some("A".to_string()),
            ts,
            vec![w],
        )?)
    };

    let hp = nested_history_path(&dir, "volcengine", "cn-beijing");
    std::fs::create_dir_all(hp.parent().ok_or("missing parent")?)?;
    // Seed a torn tail line missing trailing '\n' to verify repair on append.
    std::fs::write(
        &hp,
        r#"{"v":1,"t":"2026-12-23T00:00:00Z","account":"bbbbbbbbbbbb","plan_type":"agent_plan","windows":{"five_hour":{"kind":"five_hour","used_percent":99.0}}}"#,
    )?;

    persist_snapshot_and_history(&dir, &acc_a, Some(hash_a), &make_snap(t0, 20.0)?);
    // Same value 5 minutes later (< 15 min) must be throttled.
    persist_snapshot_and_history(
        &dir,
        &acc_a,
        Some(hash_a),
        &make_snap(t0 + chrono::Duration::minutes(5), 20.0)?,
    );
    // Changed value 6 minutes later MUST append immediately.
    persist_snapshot_and_history(
        &dir,
        &acc_a,
        Some(hash_a),
        &make_snap(t0 + chrono::Duration::minutes(6), 25.0)?,
    );
    // Same value 16 minutes later (>= 15 min) MUST append.
    persist_snapshot_and_history(
        &dir,
        &acc_a,
        Some(hash_a),
        &make_snap(t0 + chrono::Duration::minutes(22), 25.0)?,
    );
    persist_snapshot_and_history(
        &dir,
        &acc_a,
        Some(hash_b),
        &make_snap(t0 + chrono::Duration::minutes(3), 88.0)?,
    );

    let text = std::fs::read_to_string(&hp)?;
    let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
    assert_eq!(lines.len(), 5);
    for l in &lines {
        let _: serde_json::Value = serde_json::from_str(l)?;
    }

    let mut cfg = ConfigFile::default();
    cfg.settings.accounts = vec![acc_a];
    let mut hashes = HashMap::new();
    hashes.insert("volc_a".to_string(), hash_a.to_string());
    let hist = load_plan_history_filtered(&dir, &cfg, &hashes);
    let samples: Vec<f64> = hist
        .cycles
        .iter()
        .flat_map(|c| c.samples.iter().map(|s| s.used_pct))
        .collect();
    assert_eq!(samples, vec![20.0, 25.0, 25.0]);
    assert_eq!(hist.cycles[0].account_id.as_deref(), Some("volc_a"));

    // Specific account filter returns only that account; None restores all accounts.
    let mut acc_b = acc_a_copy(&cfg.settings.accounts[0]);
    acc_b.account_id = "volc_b".to_string();
    acc_b.enabled = true;
    cfg.settings.accounts = vec![acc_a_copy(&cfg.settings.accounts[0]), acc_b];
    hashes.insert("volc_b".to_string(), hash_b.to_string());
    let all_h =
        crate::runtime::collector_live::load_plan_history_for_account(&dir, &cfg, &hashes, None);
    let acc_ids: Vec<&str> = all_h
        .cycles
        .iter()
        .filter_map(|c| c.account_id.as_deref())
        .collect();
    assert!(acc_ids.contains(&"volc_a") && acc_ids.contains(&"volc_b"));
    let only_b = crate::runtime::collector_live::load_plan_history_for_account(
        &dir,
        &cfg,
        &hashes,
        Some("volc_b"),
    );
    assert!(!only_b.cycles.is_empty());
    assert!(only_b
        .cycles
        .iter()
        .all(|c| c.account_id.as_deref() == Some("volc_b")));

    // MEDIUM-3: stale/deleted account selection falls back to all enabled accounts instead of empty.
    let stale_h = crate::runtime::collector_live::load_plan_history_for_account(
        &dir,
        &cfg,
        &hashes,
        Some("deleted_account"),
    );
    assert!(stale_h.cycles.len() >= 2);

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

fn acc_a_copy(
    a: &crate::schema::config::PlanAccountConfig,
) -> crate::schema::config::PlanAccountConfig {
    a.clone()
}

#[test]
fn mixed_currency_fx_conversion_and_isolation() -> Result<(), Box<dyn std::error::Error>> {
    let now = Utc
        .with_ymd_and_hms(2026, 12, 23, 6, 0, 0)
        .single()
        .ok_or("bad date")?;
    let mut prefs = make_prefs("m1", "deepseek");
    prefs.fx.target_currency = "CNY".to_string();
    prefs.fx.enabled = false;
    prefs.fx.rates.insert("USD".to_string(), "7.25".to_string());

    let mut rollup = CompactRollup::default();
    let d = TokenDims {
        input: 100,
        ..TokenDims::default()
    };
    let day = (2026, 12, 23);
    ingest_into_rollup(
        &mut rollup,
        "m-cny".to_string(),
        "m1".to_string(),
        "deepseek".to_string(),
        "local_log".to_string(),
        d,
        1,
        now.timestamp_millis(),
        Decimal::from_str("10.00")?,
        "CNY",
        day,
        day,
        (2026, 12),
    );
    ingest_into_rollup(
        &mut rollup,
        "m-usd".to_string(),
        "m1".to_string(),
        "openai_compatible".to_string(),
        "local_log".to_string(),
        d,
        1,
        now.timestamp_millis(),
        Decimal::from_str("2.00")?,
        "USD",
        day,
        day,
        (2026, 12),
    );

    let no_fx = materialize_agg(&rollup, &HashMap::new(), &prefs, &HashMap::new(), now, 0);
    assert_eq!(no_fx.summary.today_cost, Decimal::from_str("10.00")?);

    prefs.fx.enabled = true;
    let with_fx = materialize_agg(&rollup, &HashMap::new(), &prefs, &HashMap::new(), now, 0);
    assert_eq!(with_fx.summary.today_cost, Decimal::from_str("24.50")?);
    assert_eq!(
        with_fx.budget_inputs[0].daily_spend,
        Decimal::from_str("24.50")?
    );
    Ok(())
}
