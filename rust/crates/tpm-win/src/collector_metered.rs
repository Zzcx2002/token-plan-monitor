#![forbid(unsafe_code)]

//! Metered `ledger.sqlite3` exact `Decimal` row-level aggregation (zero SQL `GROUP BY`
//! bare columns, zero `REAL` casts, honors `reasoning_included_in_output`, and scopes
//! `daily_spend` / `monthly_spend` / `spend_10m` strictly to each provider's billing TZ).

use std::collections::{BTreeMap, HashMap};
use std::path::Path;

use chrono::{DateTime, Local, Utc};
use rusqlite::{Connection, OpenFlags};
use rust_decimal::Decimal;
use tpm_core::http::HttpTransport;
use tpm_core::metered::clients::{
    bailian::BailianMeteredClient, deepseek::DeepSeekMeteredClient, mimo::XiaomiMiMoMeteredClient,
    openai_compat::OpenAiCompatMeteredClient, volcengine::VolcengineMeteredClient,
};
use tpm_core::metered::reconciler_dedup::{billing_tz_offset_for_provider, fixed_offset_from_sec};
use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences};
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

use crate::alerts::MeteredBudgetInput;
use crate::collector_live::provider_brand;
use crate::state::{MeteredAccountView, MeteredSummaryView};
use crate::state_m3::{
    MeteredHistoryPoint, MeteredModelRowView, SparklineBucket, TokenDims, TokenModelRow,
    TokenStatsViewData,
};

const ROLLING_10M_MS: i64 = 600_000;

/// Raw event row read strictly without text/prompt/body columns.
#[derive(Debug, Clone)]
pub(crate) struct RawLedgerRow {
    pub model: String,
    pub account_id: String,
    pub provider: String,
    pub source: String,
    pub input_tokens: u64,
    pub output_tokens: u64,
    pub cache_read_tokens: u64,
    pub cache_write_tokens: u64,
    pub reasoning_tokens: u64,
    pub reasoning_included_in_output: Option<bool>,
    pub requests: u64,
    pub ts_epoch_ms: i64,
    pub estimated_cost: Decimal,
}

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

/// Fetch live metered account balances via `tpm_core::metered::clients` + `WinVaultKeyring`.
pub fn fetch_metered_balances<T: HttpTransport>(
    prefs: &MeteredPreferences,
    transport: &T,
    now: DateTime<Utc>,
) -> HashMap<String, Decimal> {
    let mut out = HashMap::new();
    let vault = CredentialVault::new(WinVaultKeyring::production());
    for acc in prefs.accounts.iter().filter(|a| a.enabled) {
        if let Some(bal) = fetch_one_balance(acc, &vault, transport, now) {
            out.insert(acc.account_id.clone(), bal);
        }
    }
    out
}

fn fetch_one_balance<T: HttpTransport>(
    acc: &MeteredAccountConfig,
    vault: &CredentialVault<WinVaultKeyring<tpm_core::vault::Win32RawStore>>,
    transport: &T,
    now: DateTime<Utc>,
) -> Option<Decimal> {
    let parse_bal = |b: tpm_core::schema::metered_ledger::MeteredBalance| {
        b.total_available
            .or(b.cash_balance)
            .or(b.credit_balance)
            .and_then(|s| s.parse::<Decimal>().ok())
    };
    match acc.provider.as_str() {
        "deepseek" => {
            let key = vault
                .load_metered_secret(&acc.account_id, "api_key")
                .ok()
                .flatten()?;
            DeepSeekMeteredClient::new(acc, &key, transport)
                .ok()?
                .fetch_balance(now)
                .ok()
                .and_then(parse_bal)
        }
        "xiaomi_mimo" => {
            let key = vault
                .load_metered_secret(&acc.account_id, "api_key")
                .ok()
                .flatten()?;
            XiaomiMiMoMeteredClient::new(acc, &key, transport)
                .ok()?
                .fetch_balance(now)
                .ok()
                .and_then(parse_bal)
        }
        "bailian" => {
            let ak = vault
                .load_metered_secret(&acc.account_id, "access_key_id")
                .ok()
                .flatten()?;
            let sk = vault
                .load_metered_secret(&acc.account_id, "secret_access_key")
                .ok()
                .flatten()?;
            BailianMeteredClient::new(acc, ak, sk, transport)
                .fetch_balance(now)
                .ok()
                .and_then(parse_bal)
        }
        "volcengine" => {
            let ak = vault
                .load_metered_secret(&acc.account_id, "access_key_id")
                .ok()
                .flatten()?;
            let sk = vault
                .load_metered_secret(&acc.account_id, "secret_access_key")
                .ok()
                .flatten()?;
            VolcengineMeteredClient::new(acc, ak, sk, transport)
                .fetch_balance(now)
                .ok()
                .and_then(parse_bal)
        }
        "openai_compatible" => {
            let key = vault
                .load_metered_secret(&acc.account_id, "api_key")
                .ok()
                .flatten()?;
            OpenAiCompatMeteredClient::new(acc, &key, transport)
                .ok()?
                .fetch_balance(now)
                .ok()
                .flatten()
                .and_then(parse_bal)
        }
        _ => None,
    }
}

/// Read-only exact `Decimal` row-level scan over `ledger.sqlite3` (no SQL `GROUP BY` bare cols).
pub fn load_metered_aggregates(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    balances: &HashMap<String, Decimal>,
    now: DateTime<Utc>,
) -> Option<MeteredLedgerAgg> {
    let db_path = data_dir.join("metered").join("ledger.sqlite3");
    if !db_path.is_file() {
        return None;
    }
    let conn = Connection::open_with_flags(&db_path, OpenFlags::SQLITE_OPEN_READ_ONLY).ok()?;
    let _ = conn.pragma_update(None, "query_only", "ON");
    let mut stmt = conn
        .prepare(
            "SELECT model, account_id, provider, source, input_tokens, output_tokens, \
             cache_read_tokens, cache_write_tokens, reasoning_tokens, \
             reasoning_included_in_output, requests, ts_epoch_ms, \
             COALESCE(estimated_cost_dec, '0') FROM events",
        )
        .ok()?;
    let mut rows = Vec::new();
    if let Ok(iter) = stmt.query_map([], |r| {
        let ri = r.get::<_, Option<i64>>(9)?.map(|v| v != 0);
        let cost_s: String = r.get(12)?;
        Ok(RawLedgerRow {
            model: r.get(0)?,
            account_id: r.get(1)?,
            provider: r.get(2)?,
            source: r.get(3)?,
            input_tokens: r.get::<_, i64>(4)?.max(0) as u64,
            output_tokens: r.get::<_, i64>(5)?.max(0) as u64,
            cache_read_tokens: r.get::<_, i64>(6)?.max(0) as u64,
            cache_write_tokens: r.get::<_, i64>(7)?.max(0) as u64,
            reasoning_tokens: r.get::<_, i64>(8)?.max(0) as u64,
            reasoning_included_in_output: ri,
            requests: r.get::<_, i64>(10)?.max(0) as u64,
            ts_epoch_ms: r.get(11)?,
            estimated_cost: cost_s.parse::<Decimal>().unwrap_or(Decimal::ZERO),
        })
    }) {
        rows.extend(iter.flatten());
    }
    let local_off = Local::now().offset().local_minus_utc();
    Some(aggregate_ledger_rows_with_balances(
        &rows, prefs, balances, now, local_off,
    ))
}

#[derive(Default)]
struct AccWindow {
    daily_spend: Decimal,
    monthly_spend: Decimal,
    spend_10m: Decimal,
    today_tokens: u64,
}

type GroupKey = (String, String, String);

struct GroupAgg {
    provider: String,
    dims: TokenDims,
    requests: u64,
    max_ep_ms: i64,
    cost: Decimal,
}

impl Default for GroupAgg {
    fn default() -> Self {
        Self {
            provider: String::new(),
            dims: TokenDims::default(),
            requests: 0,
            max_ep_ms: i64::MIN,
            cost: Decimal::ZERO,
        }
    }
}

/// Pure exact-`Decimal`, timezone-scoped aggregation over raw event rows.
#[allow(dead_code)]
pub(crate) fn aggregate_ledger_rows(
    rows: &[RawLedgerRow],
    prefs: &MeteredPreferences,
    now: DateTime<Utc>,
    local_tz_offset_sec: i32,
) -> MeteredLedgerAgg {
    aggregate_ledger_rows_with_balances(rows, prefs, &HashMap::new(), now, local_tz_offset_sec)
}

/// Pure exact-`Decimal`, timezone-scoped aggregation attaching live balances when present.
pub(crate) fn aggregate_ledger_rows_with_balances(
    rows: &[RawLedgerRow],
    prefs: &MeteredPreferences,
    balances: &HashMap<String, Decimal>,
    now: DateTime<Utc>,
    local_tz_offset_sec: i32,
) -> MeteredLedgerAgg {
    let now_ms = now.timestamp_millis();
    let currency_symbol = if prefs.fx.target_currency == "USD" {
        "$"
    } else {
        "¥"
    };
    let tz_by_acc: HashMap<String, i32> = prefs
        .accounts
        .iter()
        .map(|a| {
            (
                a.account_id.clone(),
                billing_tz_offset_for_provider(&a.provider).unwrap_or(local_tz_offset_sec),
            )
        })
        .collect();

    let mut by_group: BTreeMap<GroupKey, GroupAgg> = BTreeMap::new();
    let mut by_acc: HashMap<String, AccWindow> = HashMap::new();
    let mut by_day: BTreeMap<String, (Decimal, TokenDims)> = BTreeMap::new();
    let mut total_today_cost = Decimal::ZERO;
    let mut total_today_tokens = 0u64;
    let mut total_tokens = 0u64;

    for r in rows {
        let pure_output = compute_pure_output(
            r.output_tokens,
            r.reasoning_tokens,
            r.reasoning_included_in_output,
        );
        let d = TokenDims {
            input: r.input_tokens,
            cache_read: r.cache_read_tokens,
            cache_write: r.cache_write_tokens,
            pure_output,
            reasoning: r.reasoning_tokens,
        };
        let dt_tok = d.total();
        total_tokens = total_tokens.saturating_add(dt_tok);

        let off = tz_by_acc
            .get(&r.account_id)
            .copied()
            .or_else(|| billing_tz_offset_for_provider(&r.provider))
            .unwrap_or(local_tz_offset_sec);
        let fo = fixed_offset_from_sec(off);
        let now_local = now.with_timezone(&fo);
        let ev_dt = DateTime::<Utc>::from_timestamp_millis(r.ts_epoch_ms)
            .unwrap_or(now)
            .with_timezone(&fo);
        let ev_day = ev_dt.format("%Y-%m-%d").to_string();
        let ev_month = ev_dt.format("%Y-%m").to_string();

        let grp = by_group
            .entry((r.model.clone(), r.account_id.clone(), r.source.clone()))
            .or_default();
        if grp.provider.is_empty() {
            grp.provider = r.provider.clone();
        }
        add_dims(&mut grp.dims, d);
        grp.requests = grp.requests.saturating_add(r.requests);
        grp.max_ep_ms = grp.max_ep_ms.max(r.ts_epoch_ms);
        grp.cost += r.estimated_cost;

        let aw = by_acc.entry(r.account_id.clone()).or_default();
        if ev_day == now_local.format("%Y-%m-%d").to_string() {
            aw.daily_spend += r.estimated_cost;
            aw.today_tokens = aw.today_tokens.saturating_add(dt_tok);
            total_today_cost += r.estimated_cost;
            total_today_tokens = total_today_tokens.saturating_add(dt_tok);
        }
        if ev_month == now_local.format("%Y-%m").to_string() {
            aw.monthly_spend += r.estimated_cost;
        }
        let age_ms = now_ms.saturating_sub(r.ts_epoch_ms);
        if (0..=ROLLING_10M_MS).contains(&age_ms) {
            aw.spend_10m += r.estimated_cost;
        }

        let bd = by_day
            .entry(ev_day)
            .or_insert_with(|| (Decimal::ZERO, TokenDims::default()));
        bd.0 += r.estimated_cost;
        add_dims(&mut bd.1, d);
    }

    let mut token_models = Vec::new();
    let mut models = Vec::new();
    for ((model, _acc_id, src), grp) in by_group {
        let tok = grp.dims.total();
        let brand_id = provider_brand(&grp.provider).to_string();
        models.push(MeteredModelRowView {
            model_key: model.clone(),
            display_name: model.clone(),
            brand_id: brand_id.clone(),
            cost: grp.cost,
            tokens: tok,
            share_pct: if total_tokens == 0 {
                0.0
            } else {
                tok as f64 / total_tokens as f64 * 100.0
            },
        });
        token_models.push(TokenModelRow {
            model_key: model.clone(),
            display_name: model,
            brand_id,
            source_id: src.clone(),
            source_label: src,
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

    let mut accounts = Vec::new();
    let mut budget_inputs = Vec::new();
    for acc in prefs.accounts.iter().filter(|a| a.enabled) {
        let aw = by_acc.get(&acc.account_id);
        let (daily, monthly, s10m, ttok) = aw
            .map(|a| (a.daily_spend, a.monthly_spend, a.spend_10m, a.today_tokens))
            .unwrap_or((Decimal::ZERO, Decimal::ZERO, Decimal::ZERO, 0));
        let off = tz_by_acc
            .get(&acc.account_id)
            .copied()
            .unwrap_or(local_tz_offset_sec);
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
            balance_threshold: acc
                .balance_alert_threshold
                .as_deref()
                .and_then(|s| s.parse().ok()),
            billing_day: nl.format("%Y-%m-%d").to_string(),
            billing_month: nl.format("%Y-%m").to_string(),
            daily_spend: daily,
            daily_budget: acc.daily_budget.as_deref().and_then(|s| s.parse().ok()),
            monthly_spend: monthly,
            monthly_budget: acc.monthly_budget.as_deref().and_then(|s| s.parse().ok()),
            spend_10m: s10m,
            spike_10m_threshold: acc
                .spike_10m_threshold
                .as_deref()
                .and_then(|s| s.parse().ok()),
        });
    }

    let metered_points = by_day
        .into_iter()
        .map(|(bucket, (cost_dec, dims))| MeteredHistoryPoint {
            bucket,
            is_official: false,
            cost: cost_dec.to_string().parse::<f64>().unwrap_or(0.0),
            cost_dec,
            dims,
            cache_rate_pct: dims.cache_hit_rate(),
        })
        .collect();

    MeteredLedgerAgg {
        summary: MeteredSummaryView {
            enabled: !accounts.is_empty() || total_tokens > 0,
            today_cost: total_today_cost,
            currency_symbol: currency_symbol.to_string(),
            today_tokens: total_today_tokens,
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
