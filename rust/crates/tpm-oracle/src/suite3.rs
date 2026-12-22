#![forbid(unsafe_code)]

//! Golden Oracle Suite 3 runner: 68-rule pricing catalog & off-peak estimator,
//! 3-Pass deduplication, dual-track reconciler, Decimal conservation, cross-TZ
//! bucketing, `TokenStats`, `TokenIslandSummary` (+ O(1) incremental verifier),
//! and formula-injection-safe CSV export.

use std::collections::HashMap;

use chrono::{DateTime, Utc};
use rust_decimal::Decimal;
use serde_json::{json, Map, Value};
use tpm_core::decimal::{decimal_to_str, optional_decimal_to_str, parse_decimal_str};
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::metered::csv_export::{
    export_metered_daily_buckets_csv, export_metered_events_csv, format_token_stats_csv,
    sanitize_csv_cell,
};
use tpm_core::metered::pricing::{builtin_price_rules, estimate_cost, PriceRule};
use tpm_core::metered::reconciler::{
    approx_converted, build_model_breakdown, build_view_state, deduplicate_events,
    reconcile_account, system_local_offset_sec, BuildViewStateOptions, DailyCostBucket,
    MeteredAccountState, MeteredViewState, ModelCostSummary, ReconcileAccountOptions,
};
use tpm_core::metered::token_stats::{
    build_token_island_summary, build_token_stats, ModelTokenStats, TodayTokenAccumulator,
    TokenActivityBucket, TokenDimensionCounts, TokenIslandSummary, TokenStatsOptions,
    TokenStatsSnapshot,
};
use tpm_core::providers::datetime_to_iso;
use tpm_core::schema::metered::{FxConversionConfig, MeteredAccountConfig, ModelPriceRule};
use tpm_core::schema::metered_ledger::{
    MeteredBalance, MeteredLedgerEvent, OfficialDailyBill, TokenUsageBreakdown,
};

fn parse_utc(raw: &str) -> CoreResult<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(raw)
        .map(|d| d.with_timezone(&Utc))
        .map_err(|e| CoreError::Validation(format!("invalid RFC3339 timestamp {raw}: {e}")))
}

fn req_str<'a>(obj: &'a Map<String, Value>, key: &str) -> CoreResult<&'a str> {
    obj.get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| CoreError::Validation(format!("missing string field '{key}'")))
}

fn opt_str<'a>(obj: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    obj.get(key).and_then(Value::as_str)
}

fn parse_events(val: Option<&Value>) -> CoreResult<Vec<MeteredLedgerEvent>> {
    let Some(arr) = val.and_then(Value::as_array) else {
        return Ok(Vec::new());
    };
    let mut out = Vec::with_capacity(arr.len());
    for item in arr {
        let mut ev: MeteredLedgerEvent = serde_json::from_value(item.clone())?;
        ev.normalize_in_place();
        out.push(ev);
    }
    Ok(out)
}

fn parse_bills(val: Option<&Value>) -> CoreResult<Vec<OfficialDailyBill>> {
    let Some(arr) = val.and_then(Value::as_array) else {
        return Ok(Vec::new());
    };
    let mut out = Vec::with_capacity(arr.len());
    for item in arr {
        out.push(serde_json::from_value(item.clone())?);
    }
    Ok(out)
}

fn parse_accounts(val: Option<&Value>) -> CoreResult<Vec<MeteredAccountConfig>> {
    let Some(arr) = val.and_then(Value::as_array) else {
        return Ok(Vec::new());
    };
    let mut out = Vec::with_capacity(arr.len());
    for item in arr {
        out.push(MeteredAccountConfig::from_json_tolerant(item)?);
    }
    Ok(out)
}

fn parse_overrides(input: &Map<String, Value>) -> CoreResult<Vec<PriceRule>> {
    let Some(arr) = input.get("overrides").and_then(Value::as_array) else {
        return Ok(Vec::new());
    };
    let mut out = Vec::with_capacity(arr.len());
    for item in arr {
        let s: ModelPriceRule = serde_json::from_value(item.clone())?;
        out.push(PriceRule::from_schema(&s)?);
    }
    Ok(out)
}

fn bucket_to_json(b: &DailyCostBucket) -> CoreResult<Value> {
    Ok(json!({
        "date": b.date,
        "account_id": b.account_id,
        "currency": b.currency,
        "official_cost": optional_decimal_to_str(b.official_cost),
        "estimated_cost": optional_decimal_to_str(b.estimated_cost),
        "primary_cost": decimal_to_str(b.primary_cost),
        "cache_saved_cost": decimal_to_str(b.cache_saved_cost),
        "status": b.status,
        "usage": serde_json::to_value(&b.usage)?,
    }))
}

fn model_cost_to_json(m: &ModelCostSummary) -> CoreResult<Value> {
    Ok(json!({
        "model": m.model,
        "currency": m.currency,
        "cost": decimal_to_str(m.cost),
        "usage": serde_json::to_value(&m.usage)?,
        "is_other": m.is_other,
        "has_unpriced": m.has_unpriced,
    }))
}

fn dim_counts_to_json(c: TokenDimensionCounts) -> Value {
    json!({
        "input_tokens": c.input_tokens,
        "pure_output_tokens": c.pure_output_tokens,
        "reasoning_tokens": c.reasoning_tokens,
        "output_tokens": c.output_tokens,
        "cache_read_tokens": c.cache_read_tokens,
        "cache_write_tokens": c.cache_write_tokens,
        "total_tokens": c.total_tokens(),
        "requests": c.requests,
    })
}

fn model_token_stats_to_json(m: &ModelTokenStats) -> Value {
    json!({
        "model": m.model,
        "model_key": m.model_key,
        "short_label": m.short_label,
        "display_name": m.display_name,
        "sources": m.sources,
        "hosts": m.hosts,
        "usage": dim_counts_to_json(m.usage),
        "share_of_total": m.share_of_total,
        "last_event_at": m.last_event_at.map(datetime_to_iso),
        "is_active": m.is_active,
        "recent_delta_tokens": m.recent_delta_tokens,
    })
}

fn activity_bucket_to_json(b: &TokenActivityBucket) -> Value {
    let by_model: Vec<Value> = b
        .by_model
        .iter()
        .map(|(mk, u)| json!([mk, dim_counts_to_json(*u)]))
        .collect();
    json!({
        "label": b.label,
        "start_at": datetime_to_iso(b.start_at),
        "end_at": datetime_to_iso(b.end_at),
        "usage": dim_counts_to_json(b.usage),
        "by_model": by_model,
        "is_current": b.is_current,
    })
}

fn token_stats_to_json(s: &TokenStatsSnapshot) -> Value {
    json!({
        "range_key": s.range_key,
        "source_filter": s.source_filter,
        "model_filter": s.model_filter,
        "sort_key": s.sort_key,
        "generated_at": datetime_to_iso(s.generated_at),
        "session_started_at": datetime_to_iso(s.session_started_at),
        "totals": dim_counts_to_json(s.totals),
        "all_totals": dim_counts_to_json(s.all_totals),
        "models": s.models.iter().map(model_token_stats_to_json).collect::<Vec<_>>(),
        "all_models": s.all_models.iter().map(model_token_stats_to_json).collect::<Vec<_>>(),
        "buckets": s.buckets.iter().map(activity_bucket_to_json).collect::<Vec<_>>(),
        "live_tokens_per_min": s.live_tokens_per_min,
        "live_active": s.live_active,
        "active_model": s.active_model,
        "recent_delta_tokens": s.recent_delta_tokens,
        "available_sources": s.available_sources,
        "available_models": s.available_models,
        "has_any_data": s.has_any_data,
        "log_reader_active": s.log_reader_active,
        "proxy_running": s.proxy_running,
    })
}

fn island_summary_to_json(s: &TokenIslandSummary) -> Value {
    let top_models: Vec<Value> = s
        .top_models
        .iter()
        .map(|r| {
            json!({
                "model": r.model,
                "short_label": r.short_label,
                "total_tokens": r.total_tokens,
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
                "cache_tokens": r.cache_tokens,
                "is_active": r.is_active,
                "recent_delta": r.recent_delta,
            })
        })
        .collect();
    json!({
        "today_total": s.today_total,
        "session_total": s.session_total,
        "live_tokens_per_min": s.live_tokens_per_min,
        "recent_delta": s.recent_delta,
        "active_model": s.active_model,
        "active_model_short": s.active_model_short,
        "cache_hit_ratio": s.cache_hit_ratio,
        "is_live": s.is_live,
        "has_data": s.has_data,
        "top_models": top_models,
    })
}

fn build_view_from_input(
    input: &Map<String, Value>,
) -> CoreResult<(MeteredViewState, DateTime<Utc>, i32)> {
    let accounts = parse_accounts(input.get("accounts"))?;
    let events = parse_events(input.get("events"))?;
    let bills = parse_bills(input.get("bills"))?;
    let now = parse_utc(req_str(input, "now")?)?;
    let tz_offset_sec = input
        .get("tz_offset_sec")
        .and_then(Value::as_i64)
        .and_then(|v| i32::try_from(v).ok())
        .unwrap_or_else(system_local_offset_sec);
    let fx_config = FxConversionConfig::from_json_tolerant(input.get("fx"));
    let log_reader_active = input
        .get("log_reader_active")
        .and_then(Value::as_bool)
        .unwrap_or(true);
    let proxy_running = input
        .get("proxy_running")
        .and_then(Value::as_bool)
        .unwrap_or(false);

    let balances_map = input.get("balances").and_then(Value::as_object);
    let mut acct_states: Vec<MeteredAccountState> = Vec::with_capacity(accounts.len());
    for cfg in &accounts {
        let bal: Option<MeteredBalance> = match balances_map.and_then(|m| m.get(&cfg.account_id)) {
            Some(v) if !v.is_null() => Some(serde_json::from_value(v.clone())?),
            _ => None,
        };
        let state = reconcile_account(
            cfg,
            bal,
            &bills,
            &events,
            &ReconcileAccountOptions {
                now,
                local_tz_offset_sec: tz_offset_sec,
                ..Default::default()
            },
        );
        acct_states.push(state);
    }

    let mut view = build_view_state(
        &acct_states,
        &events,
        &bills,
        &BuildViewStateOptions {
            fx_config,
            proxy_running,
            log_reader_active,
            now,
            local_tz_offset_sec: tz_offset_sec,
            ..Default::default()
        },
    );
    if let Some(extra_bills_val) = input.get("official_token_bills") {
        view.official_token_bills = parse_bills(Some(extra_bills_val))?;
    }
    Ok((view, now, tz_offset_sec))
}

pub fn run_suite3_fixture(fixture: &Value) -> CoreResult<Value> {
    let obj = fixture
        .as_object()
        .ok_or_else(|| CoreError::Validation("fixture must be JSON object".to_string()))?;
    let op = req_str(obj, "op")?;
    let input = obj
        .get("input")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::Validation("fixture missing 'input' object".to_string()))?;

    match op {
        "pricing_catalog_summary" => {
            let rules: Vec<Value> = builtin_price_rules()
                .iter()
                .map(|r| serde_json::to_value(r.to_schema()))
                .collect::<Result<_, _>>()?;
            Ok(json!({ "count": rules.len(), "rules": rules }))
        }
        "pricing_estimate" => {
            let provider = req_str(input, "provider")?;
            let model = req_str(input, "model")?;
            let usage: TokenUsageBreakdown =
                serde_json::from_value(input.get("usage").cloned().unwrap_or_else(|| json!({})))?;
            let ts = parse_utc(req_str(input, "timestamp")?)?;
            let fallback_currency = opt_str(input, "fallback_currency").unwrap_or("CNY");
            let overrides = parse_overrides(input)?;
            let est = estimate_cost(provider, model, &usage, ts, &overrides, fallback_currency);
            Ok(json!({
                "cost": optional_decimal_to_str(est.cost),
                "cache_saved": optional_decimal_to_str(est.cache_saved),
                "currency": est.currency,
                "rule_id": est.rule_id,
                "off_peak_applied": est.off_peak_applied,
            }))
        }
        "dedup_events" => {
            let events = parse_events(input.get("events"))?;
            let deduped = deduplicate_events(&events);
            Ok(json!({ "events": serde_json::to_value(deduped)? }))
        }
        "approx_converted" => {
            let fx = FxConversionConfig::from_json_tolerant(input.get("fx"));
            let mut totals: Vec<(String, Decimal)> = Vec::new();
            if let Some(arr) = input.get("totals").and_then(Value::as_array) {
                for item in arr {
                    if let Some(pair) = item.as_array() {
                        if pair.len() == 2 {
                            let curr = pair[0].as_str().unwrap_or("").to_string();
                            let amt = parse_decimal_str(pair[1].as_str().unwrap_or("0"), "amount")?;
                            totals.push((curr, amt));
                        }
                    }
                }
            }
            let converted =
                approx_converted(&totals, &fx).map(|(c, d)| json!([c, decimal_to_str(d)]));
            Ok(json!({ "converted": converted }))
        }
        "model_breakdown" => {
            let events = parse_events(input.get("events"))?;
            let bills = parse_bills(input.get("bills"))?;
            let month_prefix = req_str(input, "month_prefix")?;
            let top_n = match input.get("top_n") {
                None => Some(4),
                Some(Value::Null) => None,
                Some(v) => v.as_u64().map(|n| n as usize),
            };
            let tz_map: Option<HashMap<String, i32>> = input
                .get("tz_by_account")
                .and_then(Value::as_object)
                .map(|m| {
                    m.iter()
                        .filter_map(|(k, v)| Some((k.clone(), i32::try_from(v.as_i64()?).ok()?)))
                        .collect()
                });
            let mp_map: Option<HashMap<String, String>> = input
                .get("month_prefix_by_account")
                .and_then(Value::as_object)
                .map(|m| {
                    m.iter()
                        .filter_map(|(k, v)| Some((k.clone(), v.as_str()?.to_string())))
                        .collect()
                });
            let default_off = input
                .get("default_tz_offset_sec")
                .and_then(Value::as_i64)
                .and_then(|v| i32::try_from(v).ok())
                .unwrap_or(0);
            let rows = build_model_breakdown(
                &events,
                &bills,
                month_prefix,
                top_n,
                tz_map.as_ref(),
                mp_map.as_ref(),
                opt_str(input, "date_lt"),
                opt_str(input, "date_gte"),
                default_off,
            );
            let serialized: Vec<Value> = rows
                .iter()
                .map(model_cost_to_json)
                .collect::<CoreResult<_>>()?;
            Ok(json!({ "rows": serialized }))
        }
        "reconcile_view" => run_reconcile_view(input),
        "token_stats" => run_token_stats(input),
        "token_island_summary" => run_token_island_summary(input),
        "csv_export" => run_csv_export(input),
        other => Err(CoreError::Validation(format!(
            "unsupported suite3 op: {other}"
        ))),
    }
}

fn run_reconcile_view(input: &Map<String, Value>) -> CoreResult<Value> {
    let (view, _, _) = build_view_from_input(input)?;
    let accounts_json: Vec<Value> = view
        .accounts
        .iter()
        .map(|a| {
            let bd: Vec<Value> = a
                .model_breakdown
                .iter()
                .map(model_cost_to_json)
                .collect::<CoreResult<_>>()?;
            let db: Vec<Value> = a
                .daily_buckets
                .iter()
                .map(bucket_to_json)
                .collect::<CoreResult<_>>()?;
            Ok(json!({
                "account_id": a.config.account_id,
                "display_currency": a.display_currency,
                "today_cost": decimal_to_str(a.today_cost),
                "today_status": a.today_status,
                "month_cost": decimal_to_str(a.month_cost),
                "month_status": a.month_status,
                "cache_saved_month": decimal_to_str(a.cache_saved_month),
                "today_usage": serde_json::to_value(&a.today_usage)?,
                "month_usage": serde_json::to_value(&a.month_usage)?,
                "model_breakdown": bd,
                "daily_buckets": db,
            }))
        })
        .collect::<CoreResult<_>>()?;
    let daily_buckets: Vec<Value> = view
        .daily_buckets
        .iter()
        .map(bucket_to_json)
        .collect::<CoreResult<_>>()?;
    let model_summaries: Vec<Value> = view
        .model_summaries
        .iter()
        .map(model_cost_to_json)
        .collect::<CoreResult<_>>()?;
    let pairs = |v: &[(String, Decimal)]| -> Vec<Value> {
        v.iter()
            .map(|(c, d)| json!([c, decimal_to_str(*d)]))
            .collect()
    };
    let opt_pair = |p: &Option<(String, Decimal)>| -> Value {
        match p {
            Some((c, d)) => json!([c, decimal_to_str(*d)]),
            None => Value::Null,
        }
    };
    let event_ids: Vec<&str> = view.events.iter().map(|e| e.id.as_str()).collect();
    Ok(json!({
        "accounts": accounts_json,
        "daily_buckets": daily_buckets,
        "model_summaries": model_summaries,
        "totals_today": pairs(&view.totals_today),
        "totals_month": pairs(&view.totals_month),
        "approx_today": opt_pair(&view.approx_today),
        "approx_month": opt_pair(&view.approx_month),
        "cache_saved_month": pairs(&view.cache_saved_month),
        "total_tokens_month": view.total_tokens_month,
        "live_tokens_per_min": view.live_tokens_per_min,
        "event_ids": event_ids,
    }))
}

fn run_token_stats(input: &Map<String, Value>) -> CoreResult<Value> {
    let (view, now, tz_offset_sec) = build_view_from_input(input)?;
    let session_started_at = opt_str(input, "session_started_at")
        .map(parse_utc)
        .transpose()?;
    let opts = TokenStatsOptions {
        range_key: opt_str(input, "range_key").unwrap_or("today").to_string(),
        source_filter: opt_str(input, "source_filter").unwrap_or("all").to_string(),
        model_filter: opt_str(input, "model_filter").map(str::to_string),
        sort_key: opt_str(input, "sort_key").unwrap_or("total").to_string(),
        now,
        session_started_at,
        recent_window_sec: input
            .get("recent_window_sec")
            .and_then(Value::as_f64)
            .unwrap_or(15.0),
        tz_offset_sec,
    };
    let snap = build_token_stats(&view, &opts);
    Ok(token_stats_to_json(&snap))
}

fn run_token_island_summary(input: &Map<String, Value>) -> CoreResult<Value> {
    let (view, now, tz_offset_sec) = build_view_from_input(input)?;
    let session_started_at = opt_str(input, "session_started_at")
        .map(parse_utc)
        .transpose()?;
    let summary = build_token_island_summary(&view, now, session_started_at, tz_offset_sec);

    if input
        .get("verify_incremental")
        .and_then(Value::as_bool)
        .unwrap_or(false)
    {
        let mut acc = TodayTokenAccumulator::new(now, session_started_at, tz_offset_sec);
        let inc_events = if input
            .get("push_raw_for_incremental")
            .and_then(Value::as_bool)
            .unwrap_or(false)
        {
            parse_events(input.get("events"))?
        } else {
            view.events.clone()
        };
        for ev in &inc_events {
            acc.push_event(ev);
        }
        let inc = acc.summary(now);
        if inc != summary {
            return Err(CoreError::Validation(format!(
                "TodayTokenAccumulator mismatch: inc={inc:?} vs batch={summary:?}"
            )));
        }
    }

    Ok(island_summary_to_json(&summary))
}

fn run_csv_export(input: &Map<String, Value>) -> CoreResult<Value> {
    match req_str(input, "kind")? {
        "cells" => {
            let cells: Vec<String> = input
                .get("cells")
                .and_then(Value::as_array)
                .map(|arr| {
                    arr.iter()
                        .filter_map(Value::as_str)
                        .map(sanitize_csv_cell)
                        .collect()
                })
                .unwrap_or_default();
            Ok(json!({ "cells": cells }))
        }
        "events" => {
            let events = parse_events(input.get("events"))?;
            let with_bom = input
                .get("with_bom")
                .and_then(Value::as_bool)
                .unwrap_or(true);
            Ok(json!({ "csv": export_metered_events_csv(&events, with_bom) }))
        }
        "daily_buckets" => {
            let (view, _, _) = build_view_from_input(input)?;
            let curr = opt_str(input, "currency_code").unwrap_or("USD");
            Ok(json!({ "csv": export_metered_daily_buckets_csv(&view.daily_buckets, curr) }))
        }
        "token_stats" => {
            let (view, now, tz_offset_sec) = build_view_from_input(input)?;
            let opts = TokenStatsOptions {
                range_key: opt_str(input, "range_key").unwrap_or("today").to_string(),
                source_filter: opt_str(input, "source_filter").unwrap_or("all").to_string(),
                model_filter: opt_str(input, "model_filter").map(str::to_string),
                sort_key: opt_str(input, "sort_key").unwrap_or("total").to_string(),
                now,
                session_started_at: opt_str(input, "session_started_at")
                    .map(parse_utc)
                    .transpose()?,
                recent_window_sec: 15.0,
                tz_offset_sec,
            };
            let snap = build_token_stats(&view, &opts);
            Ok(json!({ "csv": format_token_stats_csv(&snap) }))
        }
        other => Err(CoreError::Validation(format!(
            "unknown csv_export kind: {other}"
        ))),
    }
}
