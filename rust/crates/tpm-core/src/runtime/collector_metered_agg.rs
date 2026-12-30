#![forbid(unsafe_code)]

//! Metered `ledger.sqlite3` rollup ingestion, timezone classification, and view-model
//! materialization (extracted from `collector_metered.rs` to keep both files under 520 LOC).

use std::collections::{BTreeMap, HashMap};

use crate::metered::reconciler_dedup::{billing_tz_offset_for_provider, fixed_offset_from_sec};
use crate::presentation::brand::metered_account_brand_icon;
use crate::schema::metered::MeteredPreferences;
use chrono::{DateTime, Datelike, NaiveDate, Timelike, Utc};
use rust_decimal::Decimal;

use crate::runtime::alerts::MeteredBudgetInput;
use crate::runtime::collector_metered::{CompactRollup, MeteredLedgerAgg};
use crate::runtime::collector_metered_balance::{
    add_currency_amount, build_sparkline_buckets, build_windowed_token_models,
    convert_currency_map, DayKey,
};
use crate::runtime::state::{MeteredAccountView, MeteredSummaryView};
use crate::runtime::state_m3::{MeteredModelRowView, TokenDims, TokenModelRow, TokenStatsViewData};

/// Parse an optional finite `Decimal` string (`<= 0` disables alert override in `alerts.rs`).
pub(crate) fn parse_opt_decimal(raw: Option<&str>) -> Option<Decimal> {
    raw.map(str::trim)
        .filter(|s| !s.is_empty())
        .and_then(|s| s.parse::<Decimal>().ok())
}

/// Parse a `Decimal` fallback stored as string or number inside `extra`.
pub(crate) fn parse_extra_decimal(
    extra: &BTreeMap<String, serde_json::Value>,
    key: &str,
) -> Option<Decimal> {
    let val = extra.get(key)?;
    match val {
        serde_json::Value::String(s) => parse_opt_decimal(Some(s.as_str())),
        serde_json::Value::Number(n) => n.to_string().parse::<Decimal>().ok(),
        _ => None,
    }
}

type TzDayCache = (chrono::FixedOffset, DayKey, Option<DayKey>, (i32, u32));

pub struct TzContext {
    now: DateTime<Utc>,
    local_tz_offset_sec: i32,
    by_acc: HashMap<String, i32>,
    by_off: HashMap<i32, TzDayCache>,
}

impl TzContext {
    pub fn new(prefs: &MeteredPreferences, now: DateTime<Utc>, local_tz_offset_sec: i32) -> Self {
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

    pub(crate) fn classify_with_hour(
        &mut self,
        account_id: &str,
        provider: &str,
        ts_epoch_ms: i64,
    ) -> (DayKey, u8, DayKey, Option<DayKey>, (i32, u32)) {
        let off = self
            .by_acc
            .get(account_id)
            .copied()
            .or_else(|| billing_tz_offset_for_provider(provider))
            .unwrap_or(self.local_tz_offset_sec);
        let (fo, today_ymd, yest_ymd, now_ym) = *self.by_off.entry(off).or_insert_with(|| {
            let fo = fixed_offset_from_sec(off);
            let nl = self.now.with_timezone(&fo);
            let yest = NaiveDate::from_ymd_opt(nl.year(), nl.month(), nl.day())
                .and_then(|d| d.pred_opt())
                .map(|d| (d.year(), d.month(), d.day()));
            (
                fo,
                (nl.year(), nl.month(), nl.day()),
                yest,
                (nl.year(), nl.month()),
            )
        });
        let ev_dt = DateTime::<Utc>::from_timestamp_millis(ts_epoch_ms)
            .unwrap_or(self.now)
            .with_timezone(&fo);
        let ev_day = (ev_dt.year(), ev_dt.month(), ev_dt.day());
        let ev_hour = ev_dt.hour().min(23) as u8;
        (ev_day, ev_hour, today_ymd, yest_ymd, now_ym)
    }

    pub fn classify(
        &mut self,
        account_id: &str,
        provider: &str,
        ts_epoch_ms: i64,
    ) -> (DayKey, DayKey, (i32, u32)) {
        let (ev_day, _, today_ymd, _, now_ym) =
            self.classify_with_hour(account_id, provider, ts_epoch_ms);
        (ev_day, today_ymd, now_ym)
    }
}

#[allow(clippy::too_many_arguments)]
pub fn ingest_into_rollup(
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
    let yest_ymd = NaiveDate::from_ymd_opt(today_ymd.0, today_ymd.1, today_ymd.2)
        .and_then(|dt| dt.pred_opt())
        .map(|dt| (dt.year(), dt.month(), dt.day()));
    ingest_into_rollup_ext(
        rollup,
        model,
        account_id,
        provider,
        source,
        d,
        requests,
        ts_epoch_ms,
        estimated_cost,
        Decimal::ZERO,
        currency,
        ev_day,
        0,
        today_ymd,
        yest_ymd,
        now_ym,
    );
}

#[allow(clippy::too_many_arguments)]
pub fn ingest_into_rollup_ext(
    rollup: &mut CompactRollup,
    model: String,
    account_id: String,
    provider: String,
    source: String,
    d: TokenDims,
    requests: u64,
    ts_epoch_ms: i64,
    estimated_cost: Decimal,
    cache_saved_cost: Decimal,
    currency: &str,
    ev_day: DayKey,
    ev_hour: u8,
    today_ymd: DayKey,
    yesterday_ymd: Option<DayKey>,
    now_ym: (i32, u32),
) {
    let dt_tok = d.total();
    rollup.total_tokens = rollup.total_tokens.saturating_add(dt_tok);

    let key = (model.clone(), account_id.clone(), source.clone());
    let grp = rollup.by_group.entry(key.clone()).or_default();
    if grp.provider.is_empty() {
        grp.provider = provider.clone();
    }
    crate::runtime::collector_metered_balance::add_token_dims(&mut grp.dims, d);
    grp.requests = grp.requests.saturating_add(requests);
    grp.max_ep_ms = grp.max_ep_ms.max(ts_epoch_ms);
    add_currency_amount(&mut grp.cost, currency, estimated_cost);
    add_currency_amount(&mut grp.cache_saved, currency, cache_saved_cost);
    let gday = rollup.by_group_day.entry((ev_day, key)).or_default();
    if gday.provider.is_empty() {
        gday.provider = provider;
    }
    crate::runtime::collector_metered_balance::add_token_dims(&mut gday.dims, d);
    gday.requests = gday.requests.saturating_add(requests);
    gday.max_ep_ms = gday.max_ep_ms.max(ts_epoch_ms);
    add_currency_amount(&mut gday.cost, currency, estimated_cost);
    add_currency_amount(&mut gday.cache_saved, currency, cache_saved_cost);
    *rollup
        .by_day_model
        .entry(ev_day)
        .or_default()
        .entry(model.clone())
        .or_insert(0) += dt_tok;
    add_currency_amount(
        rollup.by_day_cache_saved.entry(ev_day).or_default(),
        currency,
        cache_saved_cost,
    );
    *rollup.by_day_requests.entry(ev_day).or_insert(0) = rollup
        .by_day_requests
        .get(&ev_day)
        .copied()
        .unwrap_or(0)
        .saturating_add(requests);

    let aw = rollup.by_acc.entry(account_id.clone()).or_default();
    let h_idx = usize::from(ev_hour.min(23));
    if ev_day == today_ymd {
        add_currency_amount(&mut aw.daily_spend, currency, estimated_cost);
        aw.today_tokens = aw.today_tokens.saturating_add(dt_tok);
        add_currency_amount(&mut rollup.total_today_cost, currency, estimated_cost);
        add_currency_amount(
            &mut rollup.total_today_cache_saved,
            currency,
            cache_saved_cost,
        );
        rollup.total_today_tokens = rollup.total_today_tokens.saturating_add(dt_tok);
        crate::runtime::collector_metered_balance::add_token_dims(&mut rollup.total_today_dims, d);
        let hb = &mut rollup.today_hours[h_idx];
        crate::runtime::collector_metered_balance::add_token_dims(&mut hb.dims, d);
        add_currency_amount(&mut hb.cost, currency, estimated_cost);
        add_currency_amount(&mut hb.cache_saved, currency, cache_saved_cost);
        hb.requests = hb.requests.saturating_add(requests);
        let hg = rollup
            .by_hour_group
            .entry((ev_hour.min(23), model, source))
            .or_default();
        crate::runtime::collector_metered_balance::add_token_dims(&mut hg.dims, d);
        add_currency_amount(&mut hg.cost, currency, estimated_cost);
        add_currency_amount(&mut hg.cache_saved, currency, cache_saved_cost);
        hg.requests = hg.requests.saturating_add(requests);
    } else if Some(ev_day) == yesterday_ymd {
        let hb = &mut rollup.yesterday_hours[h_idx];
        crate::runtime::collector_metered_balance::add_token_dims(&mut hb.dims, d);
        add_currency_amount(&mut hb.cost, currency, estimated_cost);
        add_currency_amount(&mut hb.cache_saved, currency, cache_saved_cost);
        hb.requests = hb.requests.saturating_add(requests);
    }
    if (ev_day.0, ev_day.1) == now_ym {
        add_currency_amount(&mut aw.monthly_spend, currency, estimated_cost);
    }

    let bd = rollup
        .by_day
        .entry(ev_day)
        .or_insert_with(|| (BTreeMap::new(), TokenDims::default()));
    add_currency_amount(&mut bd.0, currency, estimated_cost);
    crate::runtime::collector_metered_balance::add_token_dims(&mut bd.1, d);
    let bad = rollup
        .by_acc_day
        .entry((account_id, ev_day))
        .or_insert_with(|| (BTreeMap::new(), TokenDims::default()));
    add_currency_amount(&mut bad.0, currency, estimated_cost);
    crate::runtime::collector_metered_balance::add_token_dims(&mut bad.1, d);
}

pub fn materialize_agg(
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
            crate::runtime::collector_metered_balance::format_model_group_meta(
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
    crate::small_sort::sort_by(&mut models, |a, b| {
        b.tokens
            .cmp(&a.tokens)
            .then_with(|| a.model_key.cmp(&b.model_key))
    });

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
        let lbl = crate::runtime::collector_metered_balance::account_display_label(
            &acc.label,
            &acc.provider,
        );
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
    let metered_points = crate::runtime::collector_metered_balance::build_metered_history_points(
        &rollup.by_day,
        &prefs.fx,
    );
    let metered_points_by_account =
        crate::runtime::collector_metered_balance::build_metered_points_by_account(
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
            usd_to_cny_rate: crate::runtime::str_kit::parse_usd_to_cny_rate(&prefs.fx.rates),
            is_estimated: false,
            today_tokens: rollup.total_today_tokens,
            today_dims: rollup.total_today_dims,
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
        dashboard: crate::runtime::collector_metered_dashboard::build_dashboard_projection(
            rollup,
            prefs,
            now,
            local_tz_offset_sec,
        ),
    }
}
