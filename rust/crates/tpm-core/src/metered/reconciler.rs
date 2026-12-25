#![forbid(unsafe_code)]

//! Global view-state assembly (`build_view_state`) across all configured
//! metered accounts with partial official-bill suppression (`suppressed_acct_dates`)
//! and cross-timezone daily bucketing.

use std::collections::{BTreeMap, HashMap, HashSet};

use chrono::{DateTime, Duration, Utc};
use rust_decimal::Decimal;

use crate::metered::readers::is_local_log_account_id;
use crate::metered::reconciler_account::summarize_account_buckets;
pub use crate::metered::reconciler_account::{
    build_model_breakdown, reconcile_account, ReconcileAccountOptions,
};
pub use crate::metered::reconciler_dedup::{
    approx_converted, billing_tz_offset_for_provider, deduplicate_events, fixed_offset_from_sec,
    normalize_model_for_dedup, system_local_offset_sec, DailyCostBucket, MeteredAccountState,
    MeteredViewState, ModelCostSummary, CN_BILLING_TZ_OFFSET_SEC, DEDUP_WINDOW_SECONDS,
    REQUEST_ID_DEDUP_WINDOW_SECONDS,
};
use crate::metered::reconciler_dedup::{
    event_timestamp, format_date_in_offset, format_month_in_offset,
};
use crate::schema::metered::{FxConversionConfig, DEFAULT_PROXY_PORT};
use crate::schema::metered_ledger::{MeteredLedgerEvent, OfficialDailyBill, TokenUsageBreakdown};

#[derive(Debug, Clone)]
pub struct BuildViewStateOptions {
    pub fx_config: FxConversionConfig,
    pub proxy_running: bool,
    pub proxy_port: u16,
    pub proxy_error: Option<String>,
    pub log_reader_active: bool,
    pub is_refreshing: bool,
    pub revision: u64,
    pub already_deduped: bool,
    pub now: DateTime<Utc>,
    pub local_tz_offset_sec: i32,
}

impl Default for BuildViewStateOptions {
    fn default() -> Self {
        Self {
            fx_config: FxConversionConfig::default(),
            proxy_running: false,
            proxy_port: DEFAULT_PROXY_PORT,
            proxy_error: None,
            log_reader_active: false,
            is_refreshing: false,
            revision: 0,
            already_deduped: false,
            now: Utc::now(),
            local_tz_offset_sec: system_local_offset_sec(),
        }
    }
}

/// Assemble the global [`MeteredViewState`] across all configured accounts.
pub fn build_view_state(
    account_states: &[MeteredAccountState],
    events: &[MeteredLedgerEvent],
    bills: &[OfficialDailyBill],
    opts: &BuildViewStateOptions,
) -> MeteredViewState {
    let default_today_str = format_date_in_offset(opts.now, opts.local_tz_offset_sec);
    let month_prefix = format_month_in_offset(opts.now, opts.local_tz_offset_sec);

    let deduped = if opts.already_deduped {
        events.to_vec()
    } else {
        deduplicate_events(events)
    };

    let mut tz_by_account: HashMap<String, i32> = HashMap::new();
    let mut disabled_ids: HashSet<String> = HashSet::new();
    let mut enabled_ids: HashSet<String> = HashSet::new();
    for acct in account_states {
        let aid = acct.config.account_id.clone();
        let off = billing_tz_offset_for_provider(&acct.config.provider)
            .unwrap_or(opts.local_tz_offset_sec);
        tz_by_account.insert(aid.clone(), off);
        if acct.config.enabled {
            enabled_ids.insert(aid);
        } else {
            disabled_ids.insert(aid);
        }
    }

    let mut today_by_account: HashMap<String, String> = HashMap::new();
    let mut month_prefix_by_account: HashMap<String, String> = HashMap::new();
    for (aid, &off) in &tz_by_account {
        today_by_account.insert(aid.clone(), format_date_in_offset(opts.now, off));
        month_prefix_by_account.insert(aid.clone(), format_month_in_offset(opts.now, off));
    }

    let event_date = |ev: &MeteredLedgerEvent| -> String {
        let off = tz_by_account
            .get(&ev.account_id)
            .copied()
            .unwrap_or_else(|| {
                billing_tz_offset_for_provider(&ev.provider).unwrap_or(opts.local_tz_offset_sec)
            });
        format_date_in_offset(event_timestamp(ev), off)
    };

    let mut official_models_by_date: HashMap<(i32, String), HashSet<String>> = HashMap::new();
    let mut needed_bill_tzs: Vec<i32> = Vec::new();
    for bill in bills {
        if disabled_ids.contains(&bill.account_id) {
            continue;
        }
        let bill_tz = tz_by_account
            .get(&bill.account_id)
            .copied()
            .unwrap_or(opts.local_tz_offset_sec);
        official_models_by_date
            .entry((bill_tz, bill.date.clone()))
            .or_default()
            .insert(bill.model.trim().to_ascii_lowercase());
        if !needed_bill_tzs.contains(&bill_tz) {
            needed_bill_tzs.push(bill_tz);
        }
    }

    let mut suppressed_event_ids: HashSet<String> = HashSet::new();
    let mut suppressed_acct_dates: HashSet<(String, String)> = HashSet::new();
    if !official_models_by_date.is_empty() {
        let official_model_names: HashSet<&str> = official_models_by_date
            .values()
            .flat_map(|s| s.iter().map(String::as_str))
            .collect();
        for ev in &deduped {
            if is_local_log_account_id(&ev.account_id) && tz_by_account.contains_key(&ev.account_id)
            {
                let m_lower = ev.model.trim().to_ascii_lowercase();
                if !official_model_names.contains(m_lower.as_str()) {
                    continue;
                }
                let ev_ts = event_timestamp(ev);
                for &bill_tz in &needed_bill_tzs {
                    let bill_date = format_date_in_offset(ev_ts, bill_tz);
                    if official_models_by_date
                        .get(&(bill_tz, bill_date))
                        .is_some_and(|set| set.contains(&m_lower))
                    {
                        suppressed_event_ids.insert(ev.id.clone());
                        suppressed_acct_dates.insert((ev.account_id.clone(), event_date(ev)));
                        break;
                    }
                }
            }
        }
    }

    let mut all_buckets: Vec<DailyCostBucket> = Vec::new();
    for acct in account_states {
        for b in &acct.daily_buckets {
            if suppressed_acct_dates.contains(&(b.account_id.clone(), b.date.clone())) {
                continue;
            }
            all_buckets.push(b.clone());
        }
    }

    if !suppressed_acct_dates.is_empty() {
        let mut surv_cost: HashMap<(String, String, String), Decimal> = HashMap::new();
        let mut surv_has_priced: HashSet<(String, String, String)> = HashSet::new();
        let mut surv_saved: HashMap<(String, String, String), Decimal> = HashMap::new();
        let mut surv_usage: HashMap<(String, String, String), TokenUsageBreakdown> = HashMap::new();
        for ev in &deduped {
            if !tz_by_account.contains_key(&ev.account_id) || suppressed_event_ids.contains(&ev.id)
            {
                continue;
            }
            let ev_d = event_date(ev);
            if !suppressed_acct_dates.contains(&(ev.account_id.clone(), ev_d.clone())) {
                continue;
            }
            let k = (ev.account_id.clone(), ev_d, ev.currency.clone());
            if let Some(c) = ev.estimated_cost_decimal().ok().flatten() {
                *surv_cost.entry(k.clone()).or_insert(Decimal::ZERO) += c;
                surv_has_priced.insert(k.clone());
            }
            if let Some(s) = ev.cache_saved_cost_decimal().ok().flatten() {
                *surv_saved.entry(k.clone()).or_insert(Decimal::ZERO) += s;
            }
            let next_u = surv_usage
                .get(&k)
                .map_or_else(|| ev.usage.clone(), |prev| prev.add_usage(&ev.usage));
            surv_usage.insert(k, next_u);
        }
        for ((acct_id, d_str, currency), usage) in surv_usage {
            let k = (acct_id.clone(), d_str.clone(), currency.clone());
            let est_c = if surv_has_priced.contains(&k) {
                surv_cost.get(&k).copied()
            } else {
                None
            };
            all_buckets.push(DailyCostBucket {
                date: d_str,
                account_id: acct_id,
                currency,
                official_cost: None,
                estimated_cost: est_c,
                primary_cost: est_c.unwrap_or(Decimal::ZERO),
                cache_saved_cost: surv_saved.get(&k).copied().unwrap_or(Decimal::ZERO),
                status: "estimated".to_string(),
                usage,
            });
        }
    }
    crate::small_sort::sort_by(&mut all_buckets, |a, b| {
        a.date
            .cmp(&b.date)
            .then(a.account_id.cmp(&b.account_id))
            .then(a.currency.cmp(&b.currency))
    });

    let agg_buckets: Vec<DailyCostBucket> = all_buckets
        .iter()
        .filter(|b| enabled_ids.contains(&b.account_id))
        .cloned()
        .collect();

    let mut totals_today_map: BTreeMap<String, Decimal> = BTreeMap::new();
    let mut totals_month_map: BTreeMap<String, Decimal> = BTreeMap::new();
    let mut saved_month_map: BTreeMap<String, Decimal> = BTreeMap::new();
    let mut total_tokens_month: i64 = 0;

    for b in &agg_buckets {
        let acct_today = today_by_account
            .get(&b.account_id)
            .map(String::as_str)
            .unwrap_or(&default_today_str);
        let acct_month = month_prefix_by_account
            .get(&b.account_id)
            .map(String::as_str)
            .unwrap_or(&month_prefix);
        if b.date == acct_today {
            *totals_today_map
                .entry(b.currency.clone())
                .or_insert(Decimal::ZERO) += b.primary_cost;
        }
        if b.date.starts_with(acct_month) {
            *totals_month_map
                .entry(b.currency.clone())
                .or_insert(Decimal::ZERO) += b.primary_cost;
            if b.cache_saved_cost > Decimal::ZERO {
                *saved_month_map
                    .entry(b.currency.clone())
                    .or_insert(Decimal::ZERO) += b.cache_saved_cost;
            }
            total_tokens_month += b.usage.total_tokens();
        }
    }

    let totals_today: Vec<(String, Decimal)> = totals_today_map.into_iter().collect();
    let totals_month: Vec<(String, Decimal)> = totals_month_map.into_iter().collect();
    let cache_saved_month: Vec<(String, Decimal)> = saved_month_map.into_iter().collect();

    let is_event_enabled = |aid: &str| -> bool {
        enabled_ids.contains(aid)
            || (opts.log_reader_active
                && is_local_log_account_id(aid)
                && !disabled_ids.contains(aid))
    };

    let one_min_ago = opts.now - Duration::seconds(60);
    let live_tokens: i64 = deduped
        .iter()
        .filter(|ev| event_timestamp(ev) >= one_min_ago && is_event_enabled(&ev.account_id))
        .map(|ev| ev.usage.total_tokens())
        .sum();

    let reconciled_events: Vec<MeteredLedgerEvent> = if suppressed_event_ids.is_empty() {
        deduped
    } else {
        deduped
            .into_iter()
            .filter(|ev| !suppressed_event_ids.contains(&ev.id))
            .collect()
    };

    let adjusted_accounts: Vec<MeteredAccountState> = if suppressed_acct_dates.is_empty() {
        account_states.to_vec()
    } else {
        let affected_ids: HashSet<&str> = suppressed_acct_dates
            .iter()
            .map(|(aid, _)| aid.as_str())
            .collect();
        account_states
            .iter()
            .map(|acct| {
                let aid = &acct.config.account_id;
                if !affected_ids.contains(aid.as_str()) {
                    return acct.clone();
                }
                let acct_buckets: Vec<DailyCostBucket> = all_buckets
                    .iter()
                    .filter(|b| &b.account_id == aid)
                    .cloned()
                    .collect();
                let acct_today = today_by_account
                    .get(aid)
                    .map(String::as_str)
                    .unwrap_or(&default_today_str);
                let acct_month = month_prefix_by_account
                    .get(aid)
                    .map(String::as_str)
                    .unwrap_or(&month_prefix);
                let primary_curr = acct
                    .balance
                    .as_ref()
                    .map(|b| b.currency.as_str())
                    .unwrap_or(&acct.config.currency);
                let (tc, ts, tu, mc, ms, mu, sm, dc) =
                    summarize_account_buckets(&acct_buckets, primary_curr, acct_today, acct_month);
                let acct_events: Vec<MeteredLedgerEvent> = reconciled_events
                    .iter()
                    .filter(|ev| &ev.account_id == aid)
                    .cloned()
                    .collect();
                let acct_breakdown = build_model_breakdown(
                    &acct_events,
                    &[],
                    acct_month,
                    Some(4),
                    Some(&tz_by_account),
                    None,
                    None,
                    None,
                    opts.local_tz_offset_sec,
                );
                let mut updated = acct.clone();
                updated.today_cost = tc;
                updated.today_status = ts;
                updated.today_usage = tu;
                updated.month_cost = mc;
                updated.month_status = ms;
                updated.month_usage = mu;
                updated.cache_saved_month = sm;
                updated.display_currency = dc;
                updated.daily_buckets = acct_buckets;
                updated.model_breakdown = acct_breakdown;
                updated
            })
            .collect()
    };

    let enabled_events: Vec<MeteredLedgerEvent> = reconciled_events
        .into_iter()
        .filter(|ev| is_event_enabled(&ev.account_id))
        .collect();
    let enabled_bills: Vec<OfficialDailyBill> = bills
        .iter()
        .filter(|b| enabled_ids.contains(&b.account_id))
        .cloned()
        .collect();

    let model_summaries = build_model_breakdown(
        &enabled_events,
        &enabled_bills,
        &month_prefix,
        Some(6),
        Some(&tz_by_account),
        Some(&month_prefix_by_account),
        None,
        None,
        opts.local_tz_offset_sec,
    );

    let official_token_bills = enabled_bills
        .into_iter()
        .filter(|b| b.usage.total_tokens() > 0)
        .collect();

    MeteredViewState {
        revision: opts.revision,
        accounts: adjusted_accounts,
        daily_buckets: agg_buckets,
        events: enabled_events,
        official_token_bills,
        model_summaries,
        approx_today: approx_converted(&totals_today, &opts.fx_config),
        approx_month: approx_converted(&totals_month, &opts.fx_config),
        totals_today,
        totals_month,
        cache_saved_month,
        total_tokens_month,
        proxy_running: opts.proxy_running,
        proxy_port: opts.proxy_port,
        proxy_error: opts.proxy_error.clone(),
        log_reader_active: opts.log_reader_active,
        live_tokens_per_min: live_tokens,
        updated_at: Some(opts.now),
        fx_config: opts.fx_config.clone(),
        is_refreshing: opts.is_refreshing,
    }
}
