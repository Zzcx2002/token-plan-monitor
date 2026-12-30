#![forbid(unsafe_code)]

//! Metered `ledger.sqlite3` exact `Decimal` streaming aggregation (O(1) row memory,
//! zero `Vec<RawLedgerRow>`, zero SQL `GROUP BY` bare columns, zero `f64` money math,
//! honors `reasoning_included_in_output`, and caches rollup keyed by
//! `(ledger_row_count, max_rowid, billing_today_ymd)`).

use std::collections::{BTreeMap, HashMap};
use std::path::{Path, PathBuf};

use chrono::{DateTime, Datelike, Local, Utc};
use rusqlite::{params, Connection};
use rust_decimal::Decimal;
use tpm_core::ledger::MeteredLedger;
use tpm_core::metered::reconciler_dedup::{billing_tz_offset_for_provider, fixed_offset_from_sec};
use tpm_core::schema::metered::MeteredPreferences;

#[cfg(test)]
pub(crate) use crate::collector_metered_agg::ingest_into_rollup;
pub(crate) use crate::collector_metered_agg::{ingest_into_rollup_ext, materialize_agg, TzContext};
pub use crate::collector_metered_balance::fetch_metered_balances;
use crate::collector_metered_balance::{
    add_currency_amount, compute_prefs_digest, DayKey, GroupAgg, GroupDayAgg, GroupKey,
};

use crate::alerts::MeteredBudgetInput;
use crate::state::MeteredSummaryView;
use crate::state_m3::{MeteredHistoryPoint, MeteredModelRowView, TokenDims, TokenStatsViewData};

const ROLLING_10M_MS: i64 = 600_000;

pub(crate) use crate::collector_metered_balance::compute_pure_output;

pub struct MeteredLedgerAgg {
    pub summary: MeteredSummaryView,
    pub models: Vec<MeteredModelRowView>,
    pub token_stats: TokenStatsViewData,
    pub metered_points: Vec<MeteredHistoryPoint>,
    pub metered_points_by_account: BTreeMap<String, Vec<MeteredHistoryPoint>>,
    pub metered_account_options: Vec<(String, String)>,
    pub budget_inputs: Vec<MeteredBudgetInput>,
    pub dashboard: crate::state_dashboard::DashboardViewData,
}

/// Cache key and compact rollup buckets eliminating repeated full-table scans while
/// invalidating on in-place updates (`mutation_seq`, `PRAGMA data_version`), config edits,
/// and per-provider billing-timezone midnight rollovers.
#[derive(Debug, Clone, PartialEq, Eq)]
struct RollupCacheKey {
    db_path: PathBuf,
    row_count: i64,
    max_rowid: i64,
    mutation_seq: i64,
    data_version: i64,
    billing_days_key: Vec<(i32, DayKey)>,
    prefs_digest: String,
}

#[derive(Default)]
pub struct MeteredAggCache {
    ledger_path: Option<PathBuf>,
    ledger: Option<MeteredLedger>,
    key: Option<RollupCacheKey>,
    rollup: Option<CompactRollup>,
    #[cfg(test)]
    pub scan_count: usize,
}

impl MeteredAggCache {
    pub fn new() -> Self {
        Self::default()
    }
}

#[derive(Default, Clone)]
pub(crate) struct AccWindow {
    pub(crate) daily_spend: BTreeMap<String, Decimal>,
    pub(crate) monthly_spend: BTreeMap<String, Decimal>,
    pub(crate) today_tokens: u64,
}

/// Fixed-stack per-hour bucket for Today/Yesterday (`< 4 KB` stack when empty).
#[derive(Default, Clone)]
pub(crate) struct HourlyBucket {
    pub(crate) dims: TokenDims,
    pub(crate) cost: BTreeMap<String, Decimal>,
    pub(crate) cache_saved: BTreeMap<String, Decimal>,
    pub(crate) requests: u64,
}

/// Compact O(days + models + accounts) rollup accumulated strictly row-by-row.
#[derive(Clone)]
pub(crate) struct CompactRollup {
    pub(crate) by_group: BTreeMap<GroupKey, GroupAgg>,
    pub(crate) by_group_day: BTreeMap<(DayKey, GroupKey), GroupDayAgg>,
    pub(crate) by_day_model: BTreeMap<DayKey, BTreeMap<String, u64>>,
    pub(crate) by_acc: HashMap<String, AccWindow>,
    pub(crate) by_day: BTreeMap<DayKey, (BTreeMap<String, Decimal>, TokenDims)>,
    pub(crate) by_day_cache_saved: BTreeMap<DayKey, BTreeMap<String, Decimal>>,
    pub(crate) by_day_requests: BTreeMap<DayKey, u64>,
    pub(crate) by_acc_day: BTreeMap<(String, DayKey), (BTreeMap<String, Decimal>, TokenDims)>,
    pub(crate) by_hour_group: BTreeMap<(u8, String, String), HourlyBucket>,
    pub(crate) today_hours: [HourlyBucket; 24],
    pub(crate) yesterday_hours: [HourlyBucket; 24],
    pub(crate) total_today_cost: BTreeMap<String, Decimal>,
    pub(crate) total_today_cache_saved: BTreeMap<String, Decimal>,
    pub(crate) total_today_tokens: u64,
    pub(crate) total_today_dims: TokenDims,
    pub(crate) total_tokens: u64,
}

impl Default for CompactRollup {
    fn default() -> Self {
        Self {
            by_group: BTreeMap::new(),
            by_group_day: BTreeMap::new(),
            by_day_model: BTreeMap::new(),
            by_acc: HashMap::new(),
            by_day: BTreeMap::new(),
            by_day_cache_saved: BTreeMap::new(),
            by_day_requests: BTreeMap::new(),
            by_acc_day: BTreeMap::new(),
            by_hour_group: BTreeMap::new(),
            today_hours: std::array::from_fn(|_| HourlyBucket::default()),
            yesterday_hours: std::array::from_fn(|_| HourlyBucket::default()),
            total_today_cost: BTreeMap::new(),
            total_today_cache_saved: BTreeMap::new(),
            total_today_tokens: 0,
            total_today_dims: TokenDims::default(),
            total_tokens: 0,
        }
    }
}

fn billing_days_key(
    prefs: &MeteredPreferences,
    now: DateTime<Utc>,
    local_tz_offset_sec: i32,
) -> Vec<(i32, DayKey)> {
    let mut offsets = vec![local_tz_offset_sec];
    for acc in prefs.accounts.iter().filter(|a| a.enabled) {
        let off = billing_tz_offset_for_provider(&acc.provider).unwrap_or(local_tz_offset_sec);
        if !offsets.contains(&off) {
            offsets.push(off);
        }
    }
    tpm_core::small_sort::sort_by(&mut offsets, |a, b| a.cmp(b));
    offsets
        .into_iter()
        .map(|off| {
            let nl = now.with_timezone(&fixed_offset_from_sec(off));
            (off, (nl.year(), nl.month(), nl.day()))
        })
        .collect()
}

fn read_data_version(conn: &Connection) -> i64 {
    conn.query_row("PRAGMA data_version", [], |r| r.get(0))
        .unwrap_or(0)
}

/// Read-only exact `Decimal` streaming scan over `ledger.sqlite3` without caching.
#[allow(dead_code)]
pub fn load_metered_aggregates(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    balances: &HashMap<String, Decimal>,
    now: DateTime<Utc>,
) -> Option<MeteredLedgerAgg> {
    let mut cache = MeteredAggCache::new();
    load_metered_aggregates_cached(data_dir, prefs, balances, now, &mut cache)
}

/// Cached read-only exact `Decimal` streaming scan keyed by
/// `(ledger_row_count, max_rowid, billing_today_ymd)`. Skips full table scan when unchanged.
#[inline(never)]
pub fn load_metered_aggregates_cached(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    balances: &HashMap<String, Decimal>,
    now: DateTime<Utc>,
    cache: &mut MeteredAggCache,
) -> Option<MeteredLedgerAgg> {
    let local_off = Local::now().offset().local_minus_utc();
    load_metered_aggregates_with_tz(data_dir, prefs, balances, now, local_off, cache)
}

pub(crate) fn load_metered_aggregates_with_tz(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    balances: &HashMap<String, Decimal>,
    now: DateTime<Utc>,
    local_tz_offset_sec: i32,
    cache: &mut MeteredAggCache,
) -> Option<MeteredLedgerAgg> {
    let db_path = data_dir.join("metered").join("ledger.sqlite3");
    if !db_path.is_file() {
        cache.ledger = None;
        cache.ledger_path = None;
        cache.key = None;
        cache.rollup = None;
        return None;
    }
    if cache.ledger_path.as_ref() != Some(&db_path) || cache.ledger.is_none() {
        let opened = MeteredLedger::open_readonly(&db_path).ok()?;
        cache.ledger_path = Some(db_path.clone());
        cache.ledger = Some(opened);
        cache.key = None;
        cache.rollup = None;
    }
    let ledger = cache.ledger.as_ref()?;
    let conn = ledger.conn();
    let (row_count, max_rowid): (i64, i64) = conn
        .query_row(
            "SELECT COUNT(*), COALESCE(MAX(rowid), 0) FROM events",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .ok()?;
    let key = RollupCacheKey {
        db_path,
        row_count,
        max_rowid,
        mutation_seq: ledger.mutation_seq(),
        data_version: read_data_version(conn),
        billing_days_key: billing_days_key(prefs, now, local_tz_offset_sec),
        prefs_digest: compute_prefs_digest(prefs),
    };

    if cache.key.as_ref() != Some(&key) || cache.rollup.is_none() {
        let rollup = stream_rollup_from_conn(conn, prefs, now, local_tz_offset_sec)?;
        #[cfg(test)]
        {
            cache.scan_count += 1;
        }
        cache.key = Some(key);
        cache.rollup = Some(rollup);
    }

    // Recompute rolling 10m spend via indexed `idx_events_ts` (tiny result set).
    let spend_10m_by_acc = query_recent_10m_spend(conn, now.timestamp_millis());
    let rollup = cache.rollup.as_ref()?;
    Some(materialize_agg(
        rollup,
        &spend_10m_by_acc,
        prefs,
        balances,
        now,
        local_tz_offset_sec,
    ))
}

fn query_recent_10m_spend(
    conn: &Connection,
    now_ms: i64,
) -> HashMap<String, BTreeMap<String, Decimal>> {
    let cutoff = now_ms.saturating_sub(ROLLING_10M_MS);
    let mut out: HashMap<String, BTreeMap<String, Decimal>> = HashMap::new();
    let Ok(mut stmt) = conn.prepare(
        "SELECT account_id, COALESCE(estimated_cost_dec, '0'), COALESCE(currency, 'CNY') \
         FROM events WHERE ts_epoch_ms >= ?1 AND ts_epoch_ms <= ?2",
    ) else {
        return out;
    };
    let Ok(mut rows) = stmt.query(params![cutoff, now_ms]) else {
        return out;
    };
    while let Ok(Some(r)) = rows.next() {
        let (Ok(acc_id), Ok(cost_s), Ok(cur)) = (
            r.get::<_, String>(0),
            r.get::<_, String>(1),
            r.get::<_, String>(2),
        ) else {
            continue;
        };
        let dec = cost_s.trim().parse::<Decimal>().unwrap_or(Decimal::ZERO);
        add_currency_amount(out.entry(acc_id).or_default(), &cur, dec);
    }
    out
}

fn stream_rollup_from_conn(
    conn: &Connection,
    prefs: &MeteredPreferences,
    now: DateTime<Utc>,
    local_tz_offset_sec: i32,
) -> Option<CompactRollup> {
    let mut stmt = conn
        .prepare(
            "SELECT model, account_id, provider, source, input_tokens, output_tokens, \
             cache_read_tokens, cache_write_tokens, reasoning_tokens, \
             reasoning_included_in_output, requests, ts_epoch_ms, \
             COALESCE(estimated_cost_dec, '0'), COALESCE(currency, 'CNY'), \
             COALESCE(cache_saved_cost_dec, '0') FROM events",
        )
        .ok()?;
    let mut tz_ctx = TzContext::new(prefs, now, local_tz_offset_sec);
    let mut rollup = CompactRollup::default();

    let mut rows = stmt.query([]).ok()?;
    while let Ok(Some(r)) = rows.next() {
        let (Ok(model), Ok(account_id), Ok(provider), Ok(source)) = (
            r.get::<_, String>(0),
            r.get::<_, String>(1),
            r.get::<_, String>(2),
            r.get::<_, String>(3),
        ) else {
            continue;
        };
        let input_tokens = r.get::<_, i64>(4).unwrap_or(0).max(0) as u64;
        let output_tokens = r.get::<_, i64>(5).unwrap_or(0).max(0) as u64;
        let cache_read_tokens = r.get::<_, i64>(6).unwrap_or(0).max(0) as u64;
        let cache_write_tokens = r.get::<_, i64>(7).unwrap_or(0).max(0) as u64;
        let reasoning_tokens = r.get::<_, i64>(8).unwrap_or(0).max(0) as u64;
        let ri = r.get::<_, Option<i64>>(9).ok().flatten().map(|v| v != 0);
        let requests = r.get::<_, i64>(10).unwrap_or(0).max(0) as u64;
        let ts_epoch_ms = r.get::<_, i64>(11).unwrap_or(0);
        let cost_s = r.get::<_, String>(12).unwrap_or_default();
        let currency = r.get::<_, String>(13).unwrap_or_else(|_| "CNY".to_string());
        let saved_s = r.get::<_, String>(14).unwrap_or_default();
        let estimated_cost = cost_s.trim().parse::<Decimal>().unwrap_or(Decimal::ZERO);
        let cache_saved_cost = saved_s.trim().parse::<Decimal>().unwrap_or(Decimal::ZERO);

        let pure_output = compute_pure_output(output_tokens, reasoning_tokens, ri);
        let d = TokenDims {
            input: input_tokens,
            cache_read: cache_read_tokens,
            cache_write: cache_write_tokens,
            pure_output,
            reasoning: reasoning_tokens,
        };
        let (ev_day, ev_hour, today_ymd, yesterday_ymd, now_ym) =
            tz_ctx.classify_with_hour(&account_id, &provider, ts_epoch_ms);
        ingest_into_rollup_ext(
            &mut rollup,
            model,
            account_id,
            provider,
            source,
            d,
            requests,
            ts_epoch_ms,
            estimated_cost,
            cache_saved_cost,
            &currency,
            ev_day,
            ev_hour,
            today_ymd,
            yesterday_ymd,
            now_ym,
        );
    }
    Some(rollup)
}
