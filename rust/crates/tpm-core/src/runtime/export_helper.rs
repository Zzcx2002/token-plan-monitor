#![forbid(unsafe_code)]

//! Thin query/CSV export helpers reused by `tpm-ffi` so `tpm-ffi/Cargo.toml`
//! needs zero extra dependencies (`rusqlite` / `chrono` stay inside `tpm-core`).

use std::collections::HashMap;
use std::path::Path;

use chrono::{Duration as ChronoDuration, Utc};
use rusqlite::params;

use crate::error::CoreResult;
use crate::ledger::MeteredLedger;
use crate::metered::csv_export::export_metered_events_csv;
use crate::runtime::collector_history_io::load_plan_history_for_account_with_days;
use crate::runtime::collector_live::poll_plan_account_full;
use crate::runtime::collector_metered::{load_metered_aggregates_cached, MeteredAggCache};
use crate::runtime::state::PlanAccountView;
use crate::runtime::state_m3::{HistoryViewData, MeteredHistoryPoint};
use crate::schema::config::{ConfigFile, PlanAccountConfig};
use crate::schema::metered::MeteredPreferences;
use crate::schema::metered_ledger::{MeteredLedgerEvent, TokenUsageBreakdown};

/// Export filtered `MeteredLedger` events to formula-safe CSV text (`UTF-8-SIG` when `with_bom`).
pub fn export_metered_csv_from_data_dir(
    data_dir: &Path,
    account_filter: Option<&str>,
    days: Option<i64>,
    with_bom: bool,
) -> CoreResult<(usize, String)> {
    let since_ms = days
        .filter(|&d| d > 0)
        .map(|d| (Utc::now() - ChronoDuration::days(d)).timestamp_millis())
        .unwrap_or(0);
    let db_path = data_dir.join("metered").join("ledger.sqlite3");
    let events: Vec<MeteredLedgerEvent> = if db_path.is_file() {
        let ledger = MeteredLedger::open_readonly(&db_path)?;
        let mut stmt = ledger.conn().prepare(
            "SELECT event_id, ts_utc, account_id, provider, model, input_tokens, cache_read_tokens,
                    cache_write_tokens, output_tokens, reasoning_tokens, requests,
                    reasoning_included_in_output, estimated_cost_dec, cache_saved_cost_dec,
                    currency, pricing_rule_id, status_code, latency_ms, source, request_id, host
             FROM events
             WHERE ts_epoch_ms >= ?1 AND (?2 IS NULL OR account_id = ?2)
             ORDER BY ts_epoch_ms ASC
             LIMIT 50000",
        )?;
        let iter = stmt.query_map(params![since_ms, account_filter], |r| {
            Ok(MeteredLedgerEvent {
                v: 1,
                id: r.get(0)?,
                t: r.get(1)?,
                account_id: r.get(2)?,
                provider: r.get(3)?,
                model: r.get(4)?,
                usage: TokenUsageBreakdown {
                    input_tokens: r.get(5)?,
                    cache_read_tokens: r.get(6)?,
                    cache_write_tokens: r.get(7)?,
                    output_tokens: r.get(8)?,
                    reasoning_tokens: r.get(9)?,
                    requests: r.get(10)?,
                    reasoning_included_in_output: r.get::<_, Option<i64>>(11)?.map(|v| v != 0),
                    extra: Default::default(),
                },
                estimated_cost: r.get(12)?,
                cache_saved_cost: r.get(13)?,
                currency: r.get(14)?,
                pricing_rule_id: r.get(15)?,
                status_code: r.get(16)?,
                latency_ms: r.get(17)?,
                source: r.get(18)?,
                rid: r.get(19)?,
                host: r.get(20)?,
                extra: Default::default(),
            })
        })?;
        iter.filter_map(Result::ok).collect()
    } else {
        Vec::new()
    };
    let count = events.len();
    Ok((count, export_metered_events_csv(&events, with_bom)))
}

/// Query combined plan history and metered history points with optional `days` window (`P1-3`).
pub fn query_history_snapshot_with_days(
    data_dir: &Path,
    cfg: &ConfigFile,
    metered_prefs: &MeteredPreferences,
    selected_account: Option<&str>,
    days: Option<i64>,
) -> (
    HistoryViewData,
    Vec<MeteredHistoryPoint>,
    Vec<(String, String)>,
) {
    let now = Utc::now();
    let plan_hist = load_plan_history_for_account_with_days(
        data_dir,
        cfg,
        &HashMap::new(),
        selected_account,
        days,
        now,
    );
    let mut agg_cache = MeteredAggCache::new();
    let balances = HashMap::new();
    let cutoff_ymd = days.filter(|&d| d > 0).map(|d| {
        (now - ChronoDuration::days(d - 1))
            .format("%Y-%m-%d")
            .to_string()
    });
    let (mut metered_points, opts) =
        load_metered_aggregates_cached(data_dir, metered_prefs, &balances, now, &mut agg_cache)
            .map(|agg| {
                let pts = match selected_account {
                    Some(sel) if agg.metered_points_by_account.contains_key(sel) => agg
                        .metered_points_by_account
                        .get(sel)
                        .cloned()
                        .unwrap_or_default(),
                    _ => agg.metered_points,
                };
                (pts, agg.metered_account_options)
            })
            .unwrap_or_default();
    if let Some(ref min_day) = cutoff_ymd {
        metered_points.retain(|p| p.bucket.as_str() >= min_day.as_str());
    }
    (plan_hist, metered_points, opts)
}

/// Query combined plan history and metered history points at current UTC time.
pub fn query_history_snapshot(
    data_dir: &Path,
    cfg: &ConfigFile,
    metered_prefs: &MeteredPreferences,
    selected_account: Option<&str>,
) -> (HistoryViewData, Vec<MeteredHistoryPoint>) {
    let (plan_hist, metered_points, _) =
        query_history_snapshot_with_days(data_dir, cfg, metered_prefs, selected_account, None);
    (plan_hist, metered_points)
}

/// Refresh a local offline provider (`codex` or `antigravity`) at current UTC time.
pub fn refresh_local_provider_now(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    threshold_pct: f64,
) -> PlanAccountView {
    let stop = std::sync::atomic::AtomicBool::new(false);
    let no_cred = |_p: &str, _id: &str| None;
    poll_plan_account_full(
        data_dir,
        acc,
        threshold_pct,
        crate::http::default_transport(),
        &no_cred,
        None,
        None,
        &stop,
        Utc::now(),
    )
}
