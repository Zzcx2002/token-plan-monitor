#![forbid(unsafe_code)]

//! Targeted regression tests for `collector_live` (exact `Decimal` aggregation,
//! `reasoning_included_in_output`, and billing-timezone `daily`/`monthly`/`10m` alert isolation).

use std::str::FromStr;

use chrono::{TimeZone, Utc};
use rust_decimal::Decimal;
use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences};

use crate::alerts::AlertEvaluator;
use crate::collector_metered::{aggregate_ledger_rows, compute_pure_output, RawLedgerRow};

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
