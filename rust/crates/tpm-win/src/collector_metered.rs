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
use tpm_core::presentation::brand::metered_account_brand_icon;
use tpm_core::schema::metered::MeteredPreferences;

pub use crate::collector_metered_balance::fetch_metered_balances;
use crate::collector_metered_balance::{
    add_currency_amount, build_sparkline_buckets, build_windowed_token_models,
    compute_prefs_digest, convert_currency_map, DayKey, GroupAgg, GroupDayAgg, GroupKey,
};

use crate::alerts::MeteredBudgetInput;
use crate::collector::collector_perf::{parse_extra_decimal, parse_opt_decimal};
use crate::state::{MeteredAccountView, MeteredSummaryView};
use crate::state_m3::{
    MeteredHistoryPoint, MeteredModelRowView, TokenDims, TokenModelRow, TokenStatsViewData,
};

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

/// Compact O(days + models + accounts) rollup accumulated strictly row-by-row.
#[derive(Default, Clone)]
pub(crate) struct CompactRollup {
    by_group: BTreeMap<GroupKey, GroupAgg>,
    by_group_day: BTreeMap<(DayKey, GroupKey), GroupDayAgg>,
    by_day_model: BTreeMap<DayKey, BTreeMap<String, u64>>,
    by_acc: HashMap<String, AccWindow>,
    by_day: BTreeMap<DayKey, (BTreeMap<String, Decimal>, TokenDims)>,
    by_acc_day: BTreeMap<(String, DayKey), (BTreeMap<String, Decimal>, TokenDims)>,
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

    let key = (model.clone(), account_id.clone(), source);
    let grp = rollup.by_group.entry(key.clone()).or_default();
    if grp.provider.is_empty() {
        grp.provider = provider.clone();
    }
    crate::collector_metered_balance::add_token_dims(&mut grp.dims, d);
    grp.requests = grp.requests.saturating_add(requests);
    grp.max_ep_ms = grp.max_ep_ms.max(ts_epoch_ms);
    add_currency_amount(&mut grp.cost, currency, estimated_cost);
    let gday = rollup.by_group_day.entry((ev_day, key)).or_default();
    if gday.provider.is_empty() {
        gday.provider = provider;
    }
    crate::collector_metered_balance::add_token_dims(&mut gday.dims, d);
    gday.requests = gday.requests.saturating_add(requests);
    gday.max_ep_ms = gday.max_ep_ms.max(ts_epoch_ms);
    *rollup
        .by_day_model
        .entry(ev_day)
        .or_default()
        .entry(model)
        .or_insert(0) += dt_tok;

    let aw = rollup.by_acc.entry(account_id.clone()).or_default();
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
    crate::collector_metered_balance::add_token_dims(&mut bd.1, d);
    let bad = rollup
        .by_acc_day
        .entry((account_id, ev_day))
        .or_insert_with(|| (BTreeMap::new(), TokenDims::default()));
    add_currency_amount(&mut bad.0, currency, estimated_cost);
    crate::collector_metered_balance::add_token_dims(&mut bad.1, d);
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
    for ((model, acc_id, src), grp) in &rollup.by_group {
        let tok = grp.dims.total();
        let (brand_id, display_name, src_lbl) =
            crate::collector_metered_balance::format_model_group_meta(
                model,
                &grp.provider,
                acc_id,
                src,
            );
        models.push(MeteredModelRowView {
            model_key: model.clone(),
            display_name: display_name.clone(),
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
            display_name,
            brand_id,
            source_id: src.clone(),
            source_label: src_lbl,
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
        let lbl =
            crate::collector_metered_balance::account_display_label(&acc.label, &acc.provider);
        let bal = balances.get(&acc.account_id).copied();
        let bal_thresh = parse_opt_decimal(acc.balance_alert_threshold.as_deref());
        let balance_alert = matches!((bal, bal_thresh), (Some(b), Some(t)) if b <= t);
        let aid_icon = metered_account_brand_icon(&acc.provider, Some(&acc.account_id));
        accounts.push(MeteredAccountView {
            name: lbl.clone(),
            brand_id: aid_icon.unwrap_or("").to_string(),
            today_cost: daily,
            today_tokens: ttok,
            live_tok_s: 0.0,
            balance: bal,
            balance_alert,
            points_balance: None,
            is_estimated: false,
        });
        budget_inputs.push(MeteredBudgetInput {
            account_id: acc.account_id.clone(),
            label: lbl,
            currency_symbol: currency_symbol.to_string(),
            balance: bal,
            balance_threshold: bal_thresh,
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

    let buckets = build_sparkline_buckets(&rollup.by_day, &rollup.by_day_model);
    let local_now = now.with_timezone(&fixed_offset_from_sec(local_tz_offset_sec));
    let today_ymd = (local_now.year(), local_now.month(), local_now.day());
    let models_by_range = build_windowed_token_models(&rollup.by_group_day, today_ymd);
    let metered_points =
        crate::collector_metered_balance::build_metered_history_points(&rollup.by_day, &prefs.fx);
    let metered_points_by_account =
        crate::collector_metered_balance::build_metered_points_by_account(
            &rollup.by_acc_day,
            &prefs.fx,
        );
    let metered_account_options: Vec<(String, String)> = budget_inputs
        .iter()
        .map(|b| (b.account_id.clone(), b.label.clone()))
        .collect();
    let currency_code = if prefs.fx.target_currency == "USD" {
        "USD"
    } else {
        "CNY"
    }
    .to_string();
    let month_cost: Decimal = budget_inputs.iter().map(|b| b.monthly_spend).sum();
    MeteredLedgerAgg {
        summary: MeteredSummaryView {
            enabled: !accounts.is_empty() || rollup.total_tokens > 0,
            today_cost: convert_currency_map(&rollup.total_today_cost, &prefs.fx),
            month_cost,
            currency_symbol: currency_symbol.to_string(),
            currency_code,
            usd_to_cny_rate: crate::main_window::tab_tokens::chart_axis::parse_usd_to_cny_rate(
                &prefs.fx.rates,
            ),
            is_estimated: false,
            today_tokens: rollup.total_today_tokens,
            live_tok_s: 0.0,
            accounts,
        },
        models,
        token_stats: TokenStatsViewData {
            models: token_models,
            models_by_range,
            has_windowed_models: true,
            buckets,
            delta_tokens: rollup.total_today_tokens,
        },
        metered_points,
        metered_points_by_account,
        metered_account_options,
        budget_inputs,
    }
}
