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

pub use crate::collector_metered_balance::fetch_metered_balances;
use crate::collector_metered_balance::{
    add_currency_amount, compute_prefs_digest, convert_currency_map,
};

use crate::alerts::MeteredBudgetInput;
use crate::collector::collector_perf::{parse_extra_decimal, parse_opt_decimal};
use crate::collector_live::provider_brand;
use crate::state::{MeteredAccountView, MeteredSummaryView};
use crate::state_m3::{
    MeteredHistoryPoint, MeteredModelRowView, SparklineBucket, TokenDims, TokenModelRow,
    TokenStatsViewData,
};

const ROLLING_10M_MS: i64 = 600_000;

/// Compute non-reasoning `pure_output` matching `ledger/ddl.rs` so reasoning is never double-counted.
pub(crate) fn compute_pure_output(
    output_tokens: u64,
    reasoning_tokens: u64,
    reasoning_included_in_output: Option<bool>,
) -> u64 {
    match reasoning_included_in_output {
        Some(true) => output_tokens.saturating_sub(reasoning_tokens),
        Some(false) => output_tokens,
        None => {
            if reasoning_tokens > output_tokens {
                output_tokens
            } else {
                output_tokens.saturating_sub(reasoning_tokens)
            }
        }
    }
}

pub struct MeteredLedgerAgg {
    pub summary: MeteredSummaryView,
    pub models: Vec<MeteredModelRowView>,
    pub token_stats: TokenStatsViewData,
    pub metered_points: Vec<MeteredHistoryPoint>,
    pub budget_inputs: Vec<MeteredBudgetInput>,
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
struct AccWindow {
    daily_spend: BTreeMap<String, Decimal>,
    monthly_spend: BTreeMap<String, Decimal>,
    today_tokens: u64,
}

type GroupKey = (String, String, String);
type DayKey = (i32, u32, u32);

#[derive(Clone)]
struct GroupAgg {
    provider: String,
    dims: TokenDims,
    requests: u64,
    max_ep_ms: i64,
    cost: BTreeMap<String, Decimal>,
}

impl Default for GroupAgg {
    fn default() -> Self {
        Self {
            provider: String::new(),
            dims: TokenDims::default(),
            requests: 0,
            max_ep_ms: i64::MIN,
            cost: BTreeMap::new(),
        }
    }
}

/// Compact O(days + models + accounts) rollup accumulated strictly row-by-row.
#[derive(Default, Clone)]
pub(crate) struct CompactRollup {
    by_group: BTreeMap<GroupKey, GroupAgg>,
    by_acc: HashMap<String, AccWindow>,
    by_day: BTreeMap<DayKey, (BTreeMap<String, Decimal>, TokenDims)>,
    total_today_cost: BTreeMap<String, Decimal>,
    total_today_tokens: u64,
    total_tokens: u64,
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
    offsets.sort();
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
             COALESCE(estimated_cost_dec, '0'), COALESCE(currency, 'CNY') FROM events",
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
        let estimated_cost = cost_s.trim().parse::<Decimal>().unwrap_or(Decimal::ZERO);

        let pure_output = compute_pure_output(output_tokens, reasoning_tokens, ri);
        let d = TokenDims {
            input: input_tokens,
            cache_read: cache_read_tokens,
            cache_write: cache_write_tokens,
            pure_output,
            reasoning: reasoning_tokens,
        };
        let (ev_day, today_ymd, now_ym) = tz_ctx.classify(&account_id, &provider, ts_epoch_ms);
        ingest_into_rollup(
            &mut rollup,
            model,
            account_id,
            provider,
            source,
            d,
            requests,
            ts_epoch_ms,
            estimated_cost,
            &currency,
            ev_day,
            today_ymd,
            now_ym,
        );
    }
    Some(rollup)
}

pub(crate) struct TzContext {
    now: DateTime<Utc>,
    local_tz_offset_sec: i32,
    by_acc: HashMap<String, i32>,
    by_off: HashMap<i32, (chrono::FixedOffset, DayKey, (i32, u32))>,
}

impl TzContext {
    pub(crate) fn new(
        prefs: &MeteredPreferences,
        now: DateTime<Utc>,
        local_tz_offset_sec: i32,
    ) -> Self {
        let by_acc = prefs
            .accounts
            .iter()
            .map(|a| {
                (
                    a.account_id.clone(),
                    billing_tz_offset_for_provider(&a.provider).unwrap_or(local_tz_offset_sec),
                )
            })
            .collect();
        Self {
            now,
            local_tz_offset_sec,
            by_acc,
            by_off: HashMap::new(),
        }
    }

    pub(crate) fn classify(
        &mut self,
        account_id: &str,
        provider: &str,
        ts_epoch_ms: i64,
    ) -> (DayKey, DayKey, (i32, u32)) {
        let off = self
            .by_acc
            .get(account_id)
            .copied()
            .or_else(|| billing_tz_offset_for_provider(provider))
            .unwrap_or(self.local_tz_offset_sec);
        let (fo, today_ymd, now_ym) = *self.by_off.entry(off).or_insert_with(|| {
            let fo = fixed_offset_from_sec(off);
            let nl = self.now.with_timezone(&fo);
            (
                fo,
                (nl.year(), nl.month(), nl.day()),
                (nl.year(), nl.month()),
            )
        });
        let ev_dt = DateTime::<Utc>::from_timestamp_millis(ts_epoch_ms)
            .unwrap_or(self.now)
            .with_timezone(&fo);
        let ev_day = (ev_dt.year(), ev_dt.month(), ev_dt.day());
        (ev_day, today_ymd, now_ym)
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn ingest_into_rollup(
    rollup: &mut CompactRollup,
    model: String,
    account_id: String,
    provider: String,
    source: String,
    d: TokenDims,
    requests: u64,
    ts_epoch_ms: i64,
    estimated_cost: Decimal,
    currency: &str,
    ev_day: DayKey,
    today_ymd: DayKey,
    now_ym: (i32, u32),
) {
    let dt_tok = d.total();
    rollup.total_tokens = rollup.total_tokens.saturating_add(dt_tok);

    let key = (model, account_id.clone(), source);
    let grp = rollup.by_group.entry(key).or_default();
    if grp.provider.is_empty() {
        grp.provider = provider;
    }
    add_dims(&mut grp.dims, d);
    grp.requests = grp.requests.saturating_add(requests);
    grp.max_ep_ms = grp.max_ep_ms.max(ts_epoch_ms);
    add_currency_amount(&mut grp.cost, currency, estimated_cost);

    let aw = rollup.by_acc.entry(account_id).or_default();
    if ev_day == today_ymd {
        add_currency_amount(&mut aw.daily_spend, currency, estimated_cost);
        aw.today_tokens = aw.today_tokens.saturating_add(dt_tok);
        add_currency_amount(&mut rollup.total_today_cost, currency, estimated_cost);
        rollup.total_today_tokens = rollup.total_today_tokens.saturating_add(dt_tok);
    }
    if (ev_day.0, ev_day.1) == now_ym {
        add_currency_amount(&mut aw.monthly_spend, currency, estimated_cost);
    }

    let bd = rollup
        .by_day
        .entry(ev_day)
        .or_insert_with(|| (BTreeMap::new(), TokenDims::default()));
    add_currency_amount(&mut bd.0, currency, estimated_cost);
    add_dims(&mut bd.1, d);
}

pub(crate) fn materialize_agg(
    rollup: &CompactRollup,
    spend_10m_by_acc: &HashMap<String, BTreeMap<String, Decimal>>,
    prefs: &MeteredPreferences,
    balances: &HashMap<String, Decimal>,
    now: DateTime<Utc>,
    local_tz_offset_sec: i32,
) -> MeteredLedgerAgg {
    let currency_symbol = if prefs.fx.target_currency.eq_ignore_ascii_case("USD") {
        "$"
    } else {
        "¥"
    };

    let mut token_models = Vec::with_capacity(rollup.by_group.len());
    let mut models = Vec::with_capacity(rollup.by_group.len());
    for ((model, _acc_id, src), grp) in &rollup.by_group {
        let tok = grp.dims.total();
        let brand_id = provider_brand(&grp.provider).to_string();
        models.push(MeteredModelRowView {
            model_key: model.clone(),
            display_name: model.clone(),
            brand_id: brand_id.clone(),
            cost: convert_currency_map(&grp.cost, &prefs.fx),
            tokens: tok,
            share_pct: if rollup.total_tokens == 0 {
                0.0
            } else {
                tok as f64 / rollup.total_tokens as f64 * 100.0
            },
        });
        token_models.push(TokenModelRow {
            model_key: model.clone(),
            display_name: model.clone(),
            brand_id,
            source_id: src.clone(),
            source_label: src.clone(),
            requests: grp.requests,
            dims: grp.dims,
            recent_epoch: if grp.max_ep_ms == i64::MIN {
                0
            } else {
                grp.max_ep_ms / 1000
            },
            active_live: false,
        });
    }

    let default_daily = parse_extra_decimal(&prefs.extra, "default_daily_budget");
    let default_monthly = parse_extra_decimal(&prefs.extra, "default_monthly_budget");
    let default_spike = parse_extra_decimal(&prefs.extra, "default_spike_10m_threshold");
    let mut accounts = Vec::new();
    let mut budget_inputs = Vec::new();
    for acc in prefs.accounts.iter().filter(|a| a.enabled) {
        let aw = rollup.by_acc.get(&acc.account_id);
        let (daily, monthly, ttok) = aw
            .map(|a| {
                (
                    convert_currency_map(&a.daily_spend, &prefs.fx),
                    convert_currency_map(&a.monthly_spend, &prefs.fx),
                    a.today_tokens,
                )
            })
            .unwrap_or((Decimal::ZERO, Decimal::ZERO, 0));
        let s10m = spend_10m_by_acc
            .get(&acc.account_id)
            .map(|m| convert_currency_map(m, &prefs.fx))
            .unwrap_or(Decimal::ZERO);
        let off = billing_tz_offset_for_provider(&acc.provider).unwrap_or(local_tz_offset_sec);
        let nl = now.with_timezone(&fixed_offset_from_sec(off));
        let lbl = if acc.label.trim().is_empty() {
            acc.provider.clone()
        } else {
            acc.label.clone()
        };
        accounts.push(MeteredAccountView {
            name: lbl.clone(),
            brand_id: provider_brand(&acc.provider).to_string(),
            today_cost: daily,
            today_tokens: ttok,
            live_tok_s: 0.0,
        });
        budget_inputs.push(MeteredBudgetInput {
            account_id: acc.account_id.clone(),
            label: lbl,
            currency_symbol: currency_symbol.to_string(),
            balance: balances.get(&acc.account_id).copied(),
            balance_threshold: parse_opt_decimal(acc.balance_alert_threshold.as_deref()),
            billing_day: nl.format("%Y-%m-%d").to_string(),
            billing_month: nl.format("%Y-%m").to_string(),
            daily_spend: daily,
            daily_budget: parse_opt_decimal(acc.daily_budget.as_deref()).or(default_daily),
            monthly_spend: monthly,
            monthly_budget: parse_opt_decimal(acc.monthly_budget.as_deref()).or(default_monthly),
            spend_10m: s10m,
            spike_10m_threshold: parse_opt_decimal(acc.spike_10m_threshold.as_deref())
                .or(default_spike),
        });
    }

    let metered_points = rollup
        .by_day
        .iter()
        .map(|(&(y, m, d), (cost_map, dims))| {
            let cost_dec = convert_currency_map(cost_map, &prefs.fx);
            MeteredHistoryPoint {
                bucket: format!("{y:04}-{m:02}-{d:02}"),
                is_official: false,
                cost: cost_dec.to_string().parse::<f64>().unwrap_or(0.0),
                cost_dec,
                dims: *dims,
                cache_rate_pct: dims.cache_hit_rate(),
            }
        })
        .collect();

    MeteredLedgerAgg {
        summary: MeteredSummaryView {
            enabled: !accounts.is_empty() || rollup.total_tokens > 0,
            today_cost: convert_currency_map(&rollup.total_today_cost, &prefs.fx),
            currency_symbol: currency_symbol.to_string(),
            today_tokens: rollup.total_today_tokens,
            live_tok_s: 0.0,
            accounts,
        },
        models,
        token_stats: TokenStatsViewData {
            models: token_models,
            buckets: Vec::<SparklineBucket>::new(),
            delta_tokens: 0,
        },
        metered_points,
        budget_inputs,
    }
}

fn add_dims(acc: &mut TokenDims, d: TokenDims) {
    acc.input = acc.input.saturating_add(d.input);
    acc.cache_read = acc.cache_read.saturating_add(d.cache_read);
    acc.cache_write = acc.cache_write.saturating_add(d.cache_write);
    acc.pure_output = acc.pure_output.saturating_add(d.pure_output);
    acc.reasoning = acc.reasoning.saturating_add(d.reasoning);
}
