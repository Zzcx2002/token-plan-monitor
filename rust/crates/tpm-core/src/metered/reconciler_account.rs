#![forbid(unsafe_code)]

//! Per-account reconciliation and monthly model breakdown with Decimal conservation.

use std::collections::{BTreeMap, HashMap, HashSet};

use chrono::{DateTime, Utc};
use rust_decimal::Decimal;

use crate::metered::reconciler_dedup::{
    bill_actual_cost, billing_tz_offset_for_provider, deduplicate_events, event_timestamp,
    format_date_in_offset, format_month_in_offset, system_local_offset_sec, DailyCostBucket,
    MeteredAccountState, ModelCostSummary,
};
use crate::schema::metered::{normalize_currency, MeteredAccountConfig};
use crate::schema::metered_ledger::{
    MeteredBalance, MeteredLedgerEvent, OfficialDailyBill, TokenUsageBreakdown,
};

pub(crate) fn fold_model_rows(
    rows: &[ModelCostSummary],
    top_n: Option<usize>,
) -> Vec<ModelCostSummary> {
    let mut merged_cost: HashMap<(String, String), Decimal> = HashMap::new();
    let mut merged_usage: HashMap<(String, String), TokenUsageBreakdown> = HashMap::new();
    let mut display_model: HashMap<(String, String), String> = HashMap::new();
    let mut unpriced: HashSet<(String, String)> = HashSet::new();

    for row in rows {
        let key = (row.currency.clone(), row.model.trim().to_ascii_lowercase());
        display_model
            .entry(key.clone())
            .or_insert_with(|| row.model.clone());
        *merged_cost.entry(key.clone()).or_insert(Decimal::ZERO) += row.cost;
        let next_u = merged_usage
            .get(&key)
            .map_or_else(|| row.usage.clone(), |prev| prev.add_usage(&row.usage));
        merged_usage.insert(key.clone(), next_u);
        if row.has_unpriced {
            unpriced.insert(key);
        }
    }

    let mut by_currency: BTreeMap<String, Vec<ModelCostSummary>> = BTreeMap::new();
    for (key, cost) in merged_cost {
        let usage = merged_usage.remove(&key).unwrap_or_default();
        let model = display_model.remove(&key).unwrap_or_else(|| key.1.clone());
        let has_unpriced = unpriced.contains(&key);
        let currency = key.0;
        by_currency
            .entry(currency.clone())
            .or_default()
            .push(ModelCostSummary {
                model,
                currency,
                cost,
                usage,
                is_other: false,
                has_unpriced,
            });
    }

    let mut result = Vec::new();
    for (currency, mut ordered) in by_currency {
        crate::small_sort::sort_by(&mut ordered, |a, b| {
            b.cost
                .cmp(&a.cost)
                .then(b.usage.total_tokens().cmp(&a.usage.total_tokens()))
                .then(b.model.cmp(&a.model))
        });
        let Some(limit) = top_n else {
            result.extend(ordered);
            continue;
        };
        if ordered.len() <= limit {
            result.extend(ordered);
        } else {
            let tail = ordered.split_off(limit);
            result.extend(ordered);
            let mut tail_cost = Decimal::ZERO;
            let mut tail_usage = TokenUsageBreakdown::default();
            let mut tail_unpriced = false;
            for r in tail {
                tail_cost += r.cost;
                tail_usage = tail_usage.add_usage(&r.usage);
                tail_unpriced = tail_unpriced || r.has_unpriced;
            }
            result.push(ModelCostSummary {
                model: "其他".to_string(),
                currency,
                cost: tail_cost,
                usage: tail_usage,
                is_other: true,
                has_unpriced: tail_unpriced,
            });
        }
    }
    result
}

/// Aggregate monthly model costs and fold tail into `"其他"` with exact Decimal conservation.
#[allow(clippy::too_many_arguments)]
pub fn build_model_breakdown(
    events: &[MeteredLedgerEvent],
    bills: &[OfficialDailyBill],
    month_prefix: &str,
    top_n: Option<usize>,
    tz_by_account: Option<&HashMap<String, i32>>,
    month_prefix_by_account: Option<&HashMap<String, String>>,
    date_lt: Option<&str>,
    date_gte: Option<&str>,
    default_local_offset_sec: i32,
) -> Vec<ModelCostSummary> {
    let mut official_keys: HashSet<(String, String, String)> = HashSet::new();
    let mut official_dates: HashSet<(String, String)> = HashSet::new();
    let mut official_bill_tokens: HashMap<(String, String, String), i64> = HashMap::new();
    let mut official_all_tokens: HashMap<(String, String), i64> = HashMap::new();
    let mut official_model_cost: HashMap<(String, String), Decimal> = HashMap::new();
    let mut official_model_usage: HashMap<(String, String), TokenUsageBreakdown> = HashMap::new();
    let mut display_model: HashMap<(String, String), String> = HashMap::new();

    let month_for = |aid: &str| -> &str {
        month_prefix_by_account
            .and_then(|m| m.get(aid))
            .map(String::as_str)
            .unwrap_or(month_prefix)
    };

    for bill in bills {
        if !bill.date.starts_with(month_for(&bill.account_id)) {
            continue;
        }
        if date_lt.is_some_and(|lt| bill.date.as_str() >= lt)
            || date_gte.is_some_and(|gte| bill.date.as_str() < gte)
        {
            continue;
        }
        official_keys.insert((
            bill.account_id.clone(),
            bill.date.clone(),
            bill.currency.clone(),
        ));
        official_dates.insert((bill.account_id.clone(), bill.date.clone()));
        let norm_m = bill.model.trim().to_ascii_lowercase();
        let tot = bill.usage.total_tokens();
        *official_bill_tokens
            .entry((bill.account_id.clone(), bill.date.clone(), norm_m.clone()))
            .or_insert(0) += tot;
        if norm_m == "all" && tot > 0 {
            *official_all_tokens
                .entry((bill.account_id.clone(), bill.date.clone()))
                .or_insert(0) += tot;
        }
        let key = (bill.currency.clone(), norm_m);
        display_model
            .entry(key.clone())
            .or_insert_with(|| bill.model.clone());
        *official_model_cost
            .entry(key.clone())
            .or_insert(Decimal::ZERO) += bill_actual_cost(bill);
        let next_u = official_model_usage
            .get(&key)
            .map_or_else(|| bill.usage.clone(), |prev| prev.add_usage(&bill.usage));
        official_model_usage.insert(key, next_u);
    }

    let mut est_model_cost: HashMap<(String, String), Decimal> = HashMap::new();
    let mut est_model_usage: HashMap<(String, String), TokenUsageBreakdown> = HashMap::new();
    let mut est_unpriced: HashSet<(String, String)> = HashSet::new();

    for ev in events {
        let ev_offset = tz_by_account
            .and_then(|m| m.get(&ev.account_id).copied())
            .unwrap_or_else(|| {
                billing_tz_offset_for_provider(&ev.provider).unwrap_or(default_local_offset_sec)
            });
        let local_date = format_date_in_offset(event_timestamp(ev), ev_offset);
        if !local_date.starts_with(month_for(&ev.account_id)) {
            continue;
        }
        if date_lt.is_some_and(|lt| local_date.as_str() >= lt)
            || date_gte.is_some_and(|gte| local_date.as_str() < gte)
        {
            continue;
        }
        let norm_m = ev.model.trim().to_ascii_lowercase();
        let key = (ev.currency.clone(), norm_m.clone());
        let covered = official_keys.contains(&(
            ev.account_id.clone(),
            local_date.clone(),
            ev.currency.clone(),
        )) || official_dates.contains(&(ev.account_id.clone(), local_date.clone()));
        if covered {
            let all_tok = official_all_tokens
                .get(&(ev.account_id.clone(), local_date.clone()))
                .copied()
                .unwrap_or(0);
            let m_tok = official_bill_tokens
                .get(&(ev.account_id.clone(), local_date.clone(), norm_m))
                .copied()
                .unwrap_or(0);
            if all_tok == 0 && m_tok == 0 {
                display_model
                    .entry(key.clone())
                    .or_insert_with(|| ev.model.clone());
                let next_u = est_model_usage
                    .get(&key)
                    .map_or_else(|| ev.usage.clone(), |prev| prev.add_usage(&ev.usage));
                est_model_usage.insert(key, next_u);
            }
            continue;
        }
        display_model
            .entry(key.clone())
            .or_insert_with(|| ev.model.clone());
        match ev.estimated_cost_decimal().ok().flatten() {
            Some(c) => {
                *est_model_cost.entry(key.clone()).or_insert(Decimal::ZERO) += c;
            }
            None => {
                est_unpriced.insert(key.clone());
            }
        }
        let next_u = est_model_usage
            .get(&key)
            .map_or_else(|| ev.usage.clone(), |prev| prev.add_usage(&ev.usage));
        est_model_usage.insert(key, next_u);
    }

    let mut combined_keys: HashSet<(String, String)> = HashSet::new();
    combined_keys.extend(official_model_cost.keys().cloned());
    combined_keys.extend(est_model_cost.keys().cloned());
    combined_keys.extend(est_model_usage.keys().cloned());

    let raw_rows: Vec<ModelCostSummary> = combined_keys
        .into_iter()
        .map(|key| {
            let off_c = official_model_cost
                .get(&key)
                .copied()
                .unwrap_or(Decimal::ZERO);
            let est_c = est_model_cost.get(&key).copied().unwrap_or(Decimal::ZERO);
            let off_u = official_model_usage.get(&key).cloned().unwrap_or_default();
            let est_u = est_model_usage.get(&key).cloned().unwrap_or_default();
            let model = display_model
                .get(&key)
                .cloned()
                .unwrap_or_else(|| key.1.clone());
            ModelCostSummary {
                model,
                currency: key.0.clone(),
                cost: off_c + est_c,
                usage: off_u.add_usage(&est_u),
                is_other: false,
                has_unpriced: est_unpriced.contains(&key),
            }
        })
        .collect();

    fold_model_rows(&raw_rows, top_n)
}

#[allow(clippy::type_complexity)]
pub(crate) fn summarize_account_buckets(
    buckets: &[DailyCostBucket],
    primary_currency: &str,
    today_str: &str,
    month_prefix: &str,
) -> (
    Decimal,
    String,
    TokenUsageBreakdown,
    Decimal,
    String,
    TokenUsageBreakdown,
    Decimal,
    String,
) {
    let today_buckets: Vec<&DailyCostBucket> =
        buckets.iter().filter(|b| b.date == today_str).collect();
    let mut today_primary: Vec<&DailyCostBucket> = today_buckets
        .iter()
        .copied()
        .filter(|b| b.currency == primary_currency)
        .collect();
    if today_primary.is_empty() {
        if let Some(first) = today_buckets.first() {
            today_primary = today_buckets
                .iter()
                .copied()
                .filter(|b| b.currency == first.currency)
                .collect();
        }
    }
    let today_cost = today_primary
        .iter()
        .fold(Decimal::ZERO, |acc, b| acc + b.primary_cost);
    let today_usage = today_buckets
        .iter()
        .fold(TokenUsageBreakdown::default(), |acc, b| {
            acc.add_usage(&b.usage)
        });
    let today_status = if today_primary
        .iter()
        .any(|b| b.status == "official" || b.status == "reconciled")
    {
        "official".to_string()
    } else {
        "estimated".to_string()
    };

    let month_buckets: Vec<&DailyCostBucket> = buckets
        .iter()
        .filter(|b| b.date.starts_with(month_prefix))
        .collect();
    let mut month_primary: Vec<&DailyCostBucket> = month_buckets
        .iter()
        .copied()
        .filter(|b| b.currency == primary_currency)
        .collect();
    if month_primary.is_empty() {
        if let Some(first) = month_buckets.first() {
            month_primary = month_buckets
                .iter()
                .copied()
                .filter(|b| b.currency == first.currency)
                .collect();
        }
    }
    let month_cost = month_primary
        .iter()
        .fold(Decimal::ZERO, |acc, b| acc + b.primary_cost);
    let display_currency = month_primary
        .first()
        .or_else(|| today_primary.first())
        .map(|b| b.currency.clone())
        .unwrap_or_else(|| primary_currency.to_string());
    let mut month_usage = TokenUsageBreakdown::default();
    let mut cache_saved_month = Decimal::ZERO;
    for b in &month_buckets {
        month_usage = month_usage.add_usage(&b.usage);
        if b.currency == display_currency {
            cache_saved_month += b.cache_saved_cost;
        }
    }
    let month_status = if month_primary
        .iter()
        .any(|b| b.status == "official" || b.status == "reconciled")
    {
        if month_primary.iter().any(|b| b.status == "estimated") {
            "reconciled".to_string()
        } else {
            "official".to_string()
        }
    } else {
        "estimated".to_string()
    };

    (
        today_cost,
        today_status,
        today_usage,
        month_cost,
        month_status,
        month_usage,
        cache_saved_month,
        display_currency,
    )
}

#[derive(Debug, Clone)]
pub struct ReconcileAccountOptions {
    pub status: String,
    pub last_synced_at: Option<DateTime<Utc>>,
    pub error: Option<String>,
    pub error_category: Option<String>,
    pub bills_truncated: bool,
    pub already_deduped: bool,
    pub now: DateTime<Utc>,
    pub local_tz_offset_sec: i32,
}

impl Default for ReconcileAccountOptions {
    fn default() -> Self {
        Self {
            status: "ok".to_string(),
            last_synced_at: None,
            error: None,
            error_category: None,
            bills_truncated: false,
            already_deduped: false,
            now: Utc::now(),
            local_tz_offset_sec: system_local_offset_sec(),
        }
    }
}

/// Fuse Track A official bills & balance with Track B real-time events for one account.
pub fn reconcile_account(
    config: &MeteredAccountConfig,
    balance: Option<MeteredBalance>,
    bills: &[OfficialDailyBill],
    events: &[MeteredLedgerEvent],
    opts: &ReconcileAccountOptions,
) -> MeteredAccountState {
    let billing_offset =
        billing_tz_offset_for_provider(&config.provider).unwrap_or(opts.local_tz_offset_sec);
    let today_str = format_date_in_offset(opts.now, billing_offset);
    let month_prefix = format_month_in_offset(opts.now, billing_offset);

    let bill_list: Vec<OfficialDailyBill> = bills
        .iter()
        .filter(|b| b.account_id == config.account_id)
        .cloned()
        .collect();
    let deduped_owned;
    let source_events: &[MeteredLedgerEvent] = if opts.already_deduped {
        events
    } else {
        deduped_owned = deduplicate_events(events);
        &deduped_owned
    };
    let ev_list: Vec<MeteredLedgerEvent> = source_events
        .iter()
        .filter(|e| e.account_id == config.account_id)
        .cloned()
        .collect();

    let mut bill_cost_map: BTreeMap<(String, String), Decimal> = BTreeMap::new();
    let mut bill_usage_map: HashMap<(String, String), TokenUsageBreakdown> = HashMap::new();
    let mut official_dates: HashSet<String> = HashSet::new();
    for bill in &bill_list {
        let key = (bill.date.clone(), bill.currency.clone());
        *bill_cost_map.entry(key.clone()).or_insert(Decimal::ZERO) += bill_actual_cost(bill);
        let next_u = bill_usage_map
            .get(&key)
            .map_or_else(|| bill.usage.clone(), |prev| prev.add_usage(&bill.usage));
        bill_usage_map.insert(key, next_u);
        official_dates.insert(bill.date.clone());
    }

    let mut ev_cost_map: HashMap<(String, String), Decimal> = HashMap::new();
    let mut ev_has_priced: HashSet<(String, String)> = HashSet::new();
    let mut ev_saved_map: HashMap<(String, String), Decimal> = HashMap::new();
    let mut ev_usage_map: BTreeMap<(String, String), TokenUsageBreakdown> = BTreeMap::new();
    for ev in &ev_list {
        let d_str = format_date_in_offset(event_timestamp(ev), billing_offset);
        let key = (d_str, ev.currency.clone());
        if let Some(c) = ev.estimated_cost_decimal().ok().flatten() {
            *ev_cost_map.entry(key.clone()).or_insert(Decimal::ZERO) += c;
            ev_has_priced.insert(key.clone());
        }
        if let Some(s) = ev.cache_saved_cost_decimal().ok().flatten() {
            *ev_saved_map.entry(key.clone()).or_insert(Decimal::ZERO) += s;
        }
        let next_u = ev_usage_map
            .get(&key)
            .map_or_else(|| ev.usage.clone(), |prev| prev.add_usage(&ev.usage));
        ev_usage_map.insert(key, next_u);
    }

    let mut all_keys: Vec<(String, String)> = bill_cost_map
        .keys()
        .chain(ev_usage_map.keys())
        .cloned()
        .collect::<HashSet<_>>()
        .into_iter()
        .collect();
    crate::small_sort::sort_by(&mut all_keys, |a, b| a.cmp(b));

    let mut buckets = Vec::new();
    for (d_str, currency) in all_keys {
        let key = (d_str.clone(), currency.clone());
        let has_bill = bill_cost_map.contains_key(&key);
        if !has_bill && official_dates.contains(&d_str) {
            continue;
        }
        let has_ev = ev_usage_map.contains_key(&key);
        let official_c = if has_bill {
            bill_cost_map.get(&key).copied()
        } else {
            None
        };
        let estimated_c = if ev_has_priced.contains(&key) {
            ev_cost_map.get(&key).copied()
        } else {
            None
        };
        let (bucket_status, primary, usage) = if has_bill && has_ev {
            let mut u = bill_usage_map.get(&key).cloned().unwrap_or_default();
            if u.total_tokens() == 0 {
                u = ev_usage_map.get(&key).cloned().unwrap_or_default();
            }
            (
                "reconciled".to_string(),
                official_c.unwrap_or(Decimal::ZERO),
                u,
            )
        } else if has_bill {
            (
                "official".to_string(),
                official_c.unwrap_or(Decimal::ZERO),
                bill_usage_map.get(&key).cloned().unwrap_or_default(),
            )
        } else {
            (
                "estimated".to_string(),
                estimated_c.unwrap_or(Decimal::ZERO),
                ev_usage_map.get(&key).cloned().unwrap_or_default(),
            )
        };
        buckets.push(DailyCostBucket {
            date: d_str,
            account_id: config.account_id.clone(),
            currency,
            official_cost: official_c,
            estimated_cost: estimated_c,
            primary_cost: primary,
            cache_saved_cost: ev_saved_map.get(&key).copied().unwrap_or(Decimal::ZERO),
            status: bucket_status,
            usage,
        });
    }

    let primary_currency = balance
        .as_ref()
        .map(|b| b.currency.as_str())
        .unwrap_or(&config.currency);
    let (
        today_cost,
        today_status,
        today_usage,
        month_cost,
        month_status,
        month_usage,
        cache_saved_month,
        display_currency,
    ) = summarize_account_buckets(&buckets, primary_currency, &today_str, &month_prefix);

    let mut tz_map = HashMap::new();
    tz_map.insert(config.account_id.clone(), billing_offset);
    let model_breakdown = build_model_breakdown(
        &ev_list,
        &bill_list,
        &month_prefix,
        Some(4),
        Some(&tz_map),
        None,
        None,
        None,
        opts.local_tz_offset_sec,
    );

    MeteredAccountState {
        config: config.clone(),
        status: opts.status.clone(),
        balance,
        today_cost,
        today_status,
        month_cost,
        month_status,
        month_usage,
        today_usage,
        cache_saved_month,
        model_breakdown,
        daily_buckets: buckets,
        last_synced_at: opts.last_synced_at,
        error: opts.error.clone(),
        error_category: opts.error_category.clone(),
        bills_truncated: opts.bills_truncated,
        display_currency: normalize_currency(Some(&display_currency), &config.currency),
    }
}
