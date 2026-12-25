#![forbid(unsafe_code)]

//! 3-Pass event deduplication, FX conversion, timezone helpers, and reconciled
//! metered view data structures.

use std::collections::{HashMap, HashSet};

use chrono::{DateTime, Duration, FixedOffset, Local, Offset, Utc};
use rust_decimal::Decimal;

use crate::decimal::{parse_decimal_str, quantize_fx_2dp};
use crate::metered::datetime_from_iso;
use crate::metered::pricing_catalog::{
    METERED_PROVIDER_BAILIAN, METERED_PROVIDER_DEEPSEEK, METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_XIAOMI_MIMO,
};
use crate::schema::metered::{FxConversionConfig, MeteredAccountConfig};
use crate::schema::metered_ledger::{
    MeteredBalance, MeteredLedgerEvent, OfficialDailyBill, TokenUsageBreakdown,
};

pub const DEDUP_WINDOW_SECONDS: f64 = 120.0;
pub const REQUEST_ID_DEDUP_WINDOW_SECONDS: f64 = 600.0;
pub const CN_BILLING_TZ_OFFSET_SEC: i32 = 8 * 3600;

/// Return system local timezone UTC offset in seconds.
pub fn system_local_offset_sec() -> i32 {
    Local::now().offset().local_minus_utc()
}

/// Return `Some(UTC+8)` for CN billing providers, `None` (caller's local TZ) otherwise.
pub fn billing_tz_offset_for_provider(provider: &str) -> Option<i32> {
    match provider {
        METERED_PROVIDER_VOLCENGINE
        | METERED_PROVIDER_BAILIAN
        | METERED_PROVIDER_DEEPSEEK
        | METERED_PROVIDER_XIAOMI_MIMO => Some(CN_BILLING_TZ_OFFSET_SEC),
        _ => None,
    }
}

pub fn fixed_offset_from_sec(offset_sec: i32) -> FixedOffset {
    FixedOffset::east_opt(offset_sec).unwrap_or_else(|| Utc.fix())
}

pub(crate) fn format_date_in_offset(ts: DateTime<Utc>, offset_sec: i32) -> String {
    ts.with_timezone(&fixed_offset_from_sec(offset_sec))
        .format("%Y-%m-%d")
        .to_string()
}

pub(crate) fn format_month_in_offset(ts: DateTime<Utc>, offset_sec: i32) -> String {
    ts.with_timezone(&fixed_offset_from_sec(offset_sec))
        .format("%Y-%m")
        .to_string()
}

pub(crate) fn event_timestamp(ev: &MeteredLedgerEvent) -> DateTime<Utc> {
    datetime_from_iso(&ev.t).unwrap_or(DateTime::<Utc>::UNIX_EPOCH)
}

pub(crate) fn bill_actual_cost(bill: &OfficialDailyBill) -> Decimal {
    parse_decimal_str(&bill.actual_cost, "actual_cost").unwrap_or(Decimal::ZERO)
}

/// Normalize model IDs across proxy and local-log sources for dedup matching.
pub fn normalize_model_for_dedup(model: &str) -> String {
    let raw = model.trim().to_ascii_lowercase();
    let mut text = raw.as_str();
    if let Some((_, tail)) = text.rsplit_once('/') {
        text = tail;
    }
    if let Some((head, _)) = text.split_once(':') {
        text = head;
    }
    text = strip_dedup_date_suffix(text);
    if text.is_empty() {
        raw
    } else {
        text.to_string()
    }
}

fn strip_dedup_date_suffix(text: &str) -> &str {
    // Matches -(?:\d{8}|\d{4}-\d{2}-\d{2})$
    let b = text.as_bytes();
    if b.len() >= 11
        && b[b.len() - 11] == b'-'
        && b[b.len() - 10..b.len() - 6].iter().all(u8::is_ascii_digit)
        && b[b.len() - 6] == b'-'
        && b[b.len() - 5..b.len() - 3].iter().all(u8::is_ascii_digit)
        && b[b.len() - 3] == b'-'
        && b[b.len() - 2..].iter().all(u8::is_ascii_digit)
    {
        return &text[..b.len() - 11];
    }
    if b.len() >= 9 && b[b.len() - 9] == b'-' && b[b.len() - 8..].iter().all(u8::is_ascii_digit) {
        return &text[..b.len() - 9];
    }
    text
}

fn closest_candidate(
    candidates: &[(DateTime<Utc>, usize)],
    ts: DateTime<Utc>,
    consumed: &HashSet<usize>,
    window_seconds: f64,
) -> Option<usize> {
    let window = Duration::microseconds((window_seconds * 1_000_000.0).round() as i64);
    let mut best_idx = None;
    let mut best_diff: Option<Duration> = None;
    for &(stamp, idx) in candidates {
        if consumed.contains(&idx) {
            continue;
        }
        let diff = if ts >= stamp { ts - stamp } else { stamp - ts };
        if diff <= window && best_diff.is_none_or(|b| diff < b) {
            best_diff = Some(diff);
            best_idx = Some(idx);
        }
    }
    best_idx
}

/// 3-Pass deduplication: `event_id` -> `request_id` (±600s, 1:1 + host inheritance)
/// -> normalized model + 4-dim token ±1 tolerance (±120s).
pub fn deduplicate_events(events: &[MeteredLedgerEvent]) -> Vec<MeteredLedgerEvent> {
    let mut by_id: HashMap<&str, &MeteredLedgerEvent> = HashMap::new();
    for ev in events {
        match by_id.get(ev.id.as_str()) {
            None => {
                by_id.insert(ev.id.as_str(), ev);
            }
            Some(&existing) => {
                let replace = (existing.source != "local_proxy" && ev.source == "local_proxy")
                    || (existing.source == ev.source
                        && (ev.usage.output_tokens, ev.usage.total_tokens())
                            > (existing.usage.output_tokens, existing.usage.total_tokens()));
                if replace {
                    by_id.insert(ev.id.as_str(), ev);
                }
            }
        }
    }

    let mut ordered: Vec<(DateTime<Utc>, MeteredLedgerEvent)> = by_id
        .into_values()
        .map(|ev| (event_timestamp(ev), ev.clone()))
        .collect();
    crate::small_sort::sort_by(&mut ordered, |a, b| {
        let sa = if a.1.source == "local_proxy" {
            0u8
        } else {
            1u8
        };
        let sb = if b.1.source == "local_proxy" {
            0u8
        } else {
            1u8
        };
        a.0.cmp(&b.0).then(sa.cmp(&sb)).then(a.1.id.cmp(&b.1.id))
    });

    let mut proxy_events: Vec<(DateTime<Utc>, MeteredLedgerEvent)> = Vec::new();
    let mut log_events: Vec<(DateTime<Utc>, MeteredLedgerEvent)> = Vec::new();
    for item in ordered {
        if item.1.source == "local_proxy" {
            proxy_events.push(item);
        } else {
            log_events.push(item);
        }
    }

    let mut consumed_proxy: HashSet<usize> = HashSet::new();
    let mut by_request_id: HashMap<String, Vec<(DateTime<Utc>, usize)>> = HashMap::new();
    for (idx, (ts, ev)) in proxy_events.iter().enumerate() {
        if let Some(rid) = ev.rid.as_deref().filter(|s| !s.is_empty()) {
            by_request_id
                .entry(rid.to_string())
                .or_default()
                .push((*ts, idx));
        }
    }
    let mut surviving_logs: Vec<(DateTime<Utc>, MeteredLedgerEvent)> = Vec::new();
    for (ts, ev) in log_events {
        let matched = ev
            .rid
            .as_deref()
            .and_then(|rid| by_request_id.get(rid))
            .and_then(|cands| {
                closest_candidate(cands, ts, &consumed_proxy, REQUEST_ID_DEDUP_WINDOW_SECONDS)
            });
        if let Some(best_idx) = matched {
            consumed_proxy.insert(best_idx);
            if ev.host.is_some() && proxy_events[best_idx].1.host.is_none() {
                proxy_events[best_idx].1.host = ev.host;
            }
            continue;
        }
        surviving_logs.push((ts, ev));
    }

    type SigKey = (String, i64, i64, i64, i64);
    let mut proxy_buckets: HashMap<SigKey, Vec<(DateTime<Utc>, usize)>> = HashMap::new();
    for (idx, (ts, ev)) in proxy_events.iter().enumerate() {
        let key = (
            normalize_model_for_dedup(&ev.model),
            ev.usage.input_tokens,
            ev.usage.output_tokens,
            ev.usage.cache_read_tokens,
            ev.usage.cache_write_tokens,
        );
        proxy_buckets.entry(key).or_default().push((*ts, idx));
    }

    let mut kept: Vec<(DateTime<Utc>, MeteredLedgerEvent)> = proxy_events;
    for (ts, ev) in surviving_logs {
        let norm_model = normalize_model_for_dedup(&ev.model);
        let u = &ev.usage;
        let mut tolerant: Vec<(DateTime<Utc>, usize)> = Vec::new();
        for d_in in -1..=1 {
            for d_out in -1..=1 {
                for d_read in -1..=1 {
                    for d_write in -1..=1 {
                        let key = (
                            norm_model.clone(),
                            u.input_tokens + d_in,
                            u.output_tokens + d_out,
                            u.cache_read_tokens + d_read,
                            u.cache_write_tokens + d_write,
                        );
                        if let Some(bucket) = proxy_buckets.get(&key) {
                            tolerant.extend_from_slice(bucket);
                        }
                    }
                }
            }
        }
        let matched = if tolerant.is_empty() {
            None
        } else {
            closest_candidate(&tolerant, ts, &consumed_proxy, DEDUP_WINDOW_SECONDS)
        };
        if let Some(best_idx) = matched {
            consumed_proxy.insert(best_idx);
            if ev.host.is_some() && kept[best_idx].1.host.is_none() {
                kept[best_idx].1.host = ev.host;
            }
            continue;
        }
        kept.push((ts, ev));
    }

    crate::small_sort::sort_by_key(&mut kept, |a| a.0);
    kept.into_iter().map(|(_, ev)| ev).collect()
}

/// Optional reference FX conversion (2dp `MidpointNearestEven`).
pub fn approx_converted(
    totals: &[(String, Decimal)],
    fx: &FxConversionConfig,
) -> Option<(String, Decimal)> {
    if !fx.enabled || totals.is_empty() {
        return None;
    }
    let mut total = Decimal::ZERO;
    let mut any = false;
    for (currency, amount) in totals {
        any = true;
        if currency == &fx.target_currency {
            total += *amount;
        } else {
            let rate_str = fx.rates.get(currency)?;
            let rate = parse_decimal_str(rate_str, currency).ok()?;
            if rate <= Decimal::ZERO {
                return None;
            }
            total += *amount * rate;
        }
    }
    if !any {
        return None;
    }
    Some((fx.target_currency.clone(), quantize_fx_2dp(total)))
}

#[derive(Debug, Clone, PartialEq)]
pub struct DailyCostBucket {
    pub date: String,
    pub account_id: String,
    pub currency: String,
    pub official_cost: Option<Decimal>,
    pub estimated_cost: Option<Decimal>,
    pub primary_cost: Decimal,
    pub cache_saved_cost: Decimal,
    pub status: String,
    pub usage: TokenUsageBreakdown,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ModelCostSummary {
    pub model: String,
    pub currency: String,
    pub cost: Decimal,
    pub usage: TokenUsageBreakdown,
    pub is_other: bool,
    pub has_unpriced: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct MeteredAccountState {
    pub config: MeteredAccountConfig,
    pub status: String,
    pub balance: Option<MeteredBalance>,
    pub today_cost: Decimal,
    pub today_status: String,
    pub month_cost: Decimal,
    pub month_status: String,
    pub month_usage: TokenUsageBreakdown,
    pub today_usage: TokenUsageBreakdown,
    pub cache_saved_month: Decimal,
    pub model_breakdown: Vec<ModelCostSummary>,
    pub daily_buckets: Vec<DailyCostBucket>,
    pub last_synced_at: Option<DateTime<Utc>>,
    pub error: Option<String>,
    pub error_category: Option<String>,
    pub bills_truncated: bool,
    pub display_currency: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct MeteredViewState {
    pub revision: u64,
    pub accounts: Vec<MeteredAccountState>,
    pub daily_buckets: Vec<DailyCostBucket>,
    pub events: Vec<MeteredLedgerEvent>,
    pub official_token_bills: Vec<OfficialDailyBill>,
    pub model_summaries: Vec<ModelCostSummary>,
    pub totals_today: Vec<(String, Decimal)>,
    pub totals_month: Vec<(String, Decimal)>,
    pub approx_today: Option<(String, Decimal)>,
    pub approx_month: Option<(String, Decimal)>,
    pub cache_saved_month: Vec<(String, Decimal)>,
    pub total_tokens_month: i64,
    pub proxy_running: bool,
    pub proxy_port: u16,
    pub proxy_error: Option<String>,
    pub log_reader_active: bool,
    pub live_tokens_per_min: i64,
    pub updated_at: Option<DateTime<Utc>>,
    pub fx_config: FxConversionConfig,
    pub is_refreshing: bool,
}
