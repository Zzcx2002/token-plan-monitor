#![forbid(unsafe_code)]

//! Live metered account balance fetching via `crate::metered::clients` + `WinVaultKeyring`.

use std::collections::{BTreeMap, HashMap};

use crate::http::HttpTransport;
use crate::metered::clients::{
    bailian::BailianMeteredClient, deepseek::DeepSeekMeteredClient, mimo::XiaomiMiMoMeteredClient,
    openai_compat::OpenAiCompatMeteredClient, volcengine::VolcengineMeteredClient,
};
use crate::metered::readers::content_fingerprint;
use crate::schema::metered::{FxConversionConfig, MeteredAccountConfig, MeteredPreferences};
use crate::vault::{default_secret_backend, CredentialVault, SecretBackend};
use chrono::{DateTime, Utc};
use rust_decimal::Decimal;

/// Compute non-reasoning `pure_output` matching `ledger/ddl.rs` so reasoning is never double-counted.
pub(crate) fn compute_pure_output(
    output_tokens: u64,
    reasoning_tokens: u64,
    reasoning_included_in_output: Option<bool>,
) -> u64 {
    match reasoning_included_in_output {
        Some(true) => output_tokens.saturating_sub(reasoning_tokens),
        Some(false) => output_tokens,
        None if reasoning_tokens > output_tokens => output_tokens,
        None => output_tokens.saturating_sub(reasoning_tokens),
    }
}

pub(crate) fn add_token_dims(
    acc: &mut crate::runtime::state_m3::TokenDims,
    d: crate::runtime::state_m3::TokenDims,
) {
    acc.input = acc.input.saturating_add(d.input);
    acc.cache_read = acc.cache_read.saturating_add(d.cache_read);
    acc.cache_write = acc.cache_write.saturating_add(d.cache_write);
    acc.pure_output = acc.pure_output.saturating_add(d.pure_output);
    acc.reasoning = acc.reasoning.saturating_add(d.reasoning);
}

/// Deterministic digest over metered preferences affecting rollup/cache validity.
pub(crate) fn compute_prefs_digest(prefs: &MeteredPreferences) -> String {
    let mut raw = String::with_capacity(256);
    raw.push_str(if prefs.fx.enabled { "1|" } else { "0|" });
    raw.push_str(&prefs.fx.target_currency.trim().to_ascii_uppercase());
    raw.push('|');
    let mut rates: Vec<(&String, &String)> = prefs.fx.rates.iter().collect();
    crate::small_sort::sort_by_key(&mut rates, |(k, _)| *k);
    for (k, v) in rates {
        raw.push_str(&k.trim().to_ascii_uppercase());
        raw.push('=');
        raw.push_str(v.trim());
        raw.push(';');
    }
    raw.push('|');
    let mut accs: Vec<(&str, &str, bool)> = prefs
        .accounts
        .iter()
        .map(|a| (a.account_id.as_str(), a.provider.as_str(), a.enabled))
        .collect();
    crate::small_sort::sort_by(&mut accs, |a, b| a.cmp(b));
    for (id, prov, enabled) in accs {
        raw.push_str(id);
        raw.push(':');
        raw.push_str(prov);
        raw.push_str(if enabled { ":1;" } else { ":0;" });
    }
    content_fingerprint(&raw)
}

/// Convert a per-currency exact `Decimal` bucket map into `target_currency` without
/// silently summing incompatible currencies when FX conversion is disabled or rate is missing.
pub(crate) fn convert_currency_map(
    by_cur: &BTreeMap<String, Decimal>,
    fx: &FxConversionConfig,
) -> Decimal {
    let target = {
        let t = fx.target_currency.trim().to_ascii_uppercase();
        if t.is_empty() {
            "CNY".to_string()
        } else {
            t
        }
    };
    let mut total = Decimal::ZERO;
    for (cur_raw, &amt) in by_cur {
        let cur = cur_raw.trim().to_ascii_uppercase();
        if cur == target {
            total += amt;
            continue;
        }
        if !fx.enabled {
            continue;
        }
        if let Some(rate) = fx
            .rates
            .get(&cur)
            .and_then(|s| s.trim().parse::<Decimal>().ok())
            .filter(|&r| r > Decimal::ZERO)
        {
            total += amt * rate;
        } else if cur == "CNY" {
            if let Some(inv_base) = fx
                .rates
                .get(&target)
                .and_then(|s| s.trim().parse::<Decimal>().ok())
                .filter(|&r| r > Decimal::ZERO)
            {
                total += amt / inv_base;
            }
        }
    }
    total
}

/// Add `amt` into a normalized currency bucket map.
pub(crate) fn add_currency_amount(
    by_cur: &mut BTreeMap<String, Decimal>,
    currency: &str,
    amt: Decimal,
) {
    let key = {
        let k = currency.trim().to_ascii_uppercase();
        if k.is_empty() {
            "CNY".to_string()
        } else {
            k
        }
    };
    *by_cur.entry(key).or_insert(Decimal::ZERO) += amt;
}

/// Fetch live metered account balances via `crate::metered::clients` + platform default vault.
#[inline(never)]
pub fn fetch_metered_balances<T: HttpTransport>(
    prefs: &MeteredPreferences,
    transport: &T,
    now: DateTime<Utc>,
) -> HashMap<String, Decimal> {
    #[cfg(any(windows, target_os = "macos"))]
    {
        let backend = default_secret_backend();
        fetch_metered_balances_with_vault(prefs, &backend, transport, now)
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = (prefs, transport, now);
        HashMap::new()
    }
}

/// Fetch live metered account balances using an explicit [`SecretBackend`].
#[inline(never)]
pub fn fetch_metered_balances_with_vault<T: HttpTransport, B: SecretBackend + ?Sized>(
    prefs: &MeteredPreferences,
    backend: &B,
    transport: &T,
    now: DateTime<Utc>,
) -> HashMap<String, Decimal> {
    let mut out = HashMap::new();
    let vault = CredentialVault::new(backend);
    for acc in prefs.accounts.iter().filter(|a| a.enabled) {
        if let Some(bal) = fetch_one_balance(acc, &vault, transport, now) {
            out.insert(acc.account_id.clone(), bal);
        }
    }
    out
}

fn fetch_one_balance<T: HttpTransport, B: SecretBackend + ?Sized>(
    acc: &MeteredAccountConfig,
    vault: &CredentialVault<&B>,
    transport: &T,
    now: DateTime<Utc>,
) -> Option<Decimal> {
    let parse_bal = |b: crate::schema::metered_ledger::MeteredBalance| {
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

pub(crate) type GroupKey = (String, String, String);
pub(crate) type DayKey = (i32, u32, u32);

#[derive(Clone)]
pub(crate) struct GroupAgg {
    pub(crate) provider: String,
    pub(crate) dims: crate::runtime::state_m3::TokenDims,
    pub(crate) requests: u64,
    pub(crate) max_ep_ms: i64,
    pub(crate) cost: BTreeMap<String, Decimal>,
    pub(crate) cache_saved: BTreeMap<String, Decimal>,
}

impl Default for GroupAgg {
    fn default() -> Self {
        Self {
            provider: String::new(),
            dims: crate::runtime::state_m3::TokenDims::default(),
            requests: 0,
            max_ep_ms: i64::MIN,
            cost: BTreeMap::new(),
            cache_saved: BTreeMap::new(),
        }
    }
}

#[derive(Clone)]
pub(crate) struct GroupDayAgg {
    pub(crate) provider: String,
    pub(crate) dims: crate::runtime::state_m3::TokenDims,
    pub(crate) requests: u64,
    pub(crate) max_ep_ms: i64,
    pub(crate) cost: BTreeMap<String, Decimal>,
    pub(crate) cache_saved: BTreeMap<String, Decimal>,
}

impl Default for GroupDayAgg {
    fn default() -> Self {
        Self {
            provider: String::new(),
            dims: crate::runtime::state_m3::TokenDims::default(),
            requests: 0,
            max_ep_ms: i64::MIN,
            cost: BTreeMap::new(),
            cache_saved: BTreeMap::new(),
        }
    }
}

pub(crate) type DayBucketMap = (
    BTreeMap<String, Decimal>,
    crate::runtime::state_m3::TokenDims,
);

pub(crate) fn build_metered_history_points(
    by_day: &BTreeMap<DayKey, DayBucketMap>,
    fx: &FxConversionConfig,
) -> Vec<crate::runtime::state_m3::MeteredHistoryPoint> {
    by_day
        .iter()
        .map(|(&(y, m, d), (cost_map, dims))| {
            let cost_dec = convert_currency_map(cost_map, fx);
            crate::runtime::state_m3::MeteredHistoryPoint {
                bucket: format!("{y:04}-{m:02}-{d:02}"),
                is_official: false,
                cost: cost_dec.to_string().parse::<f64>().unwrap_or(0.0),
                cost_dec,
                dims: *dims,
                cache_rate_pct: dims.cache_hit_rate(),
            }
        })
        .collect()
}

pub(crate) fn build_metered_points_by_account(
    by_acc_day: &BTreeMap<(String, DayKey), DayBucketMap>,
    fx: &FxConversionConfig,
) -> BTreeMap<String, Vec<crate::runtime::state_m3::MeteredHistoryPoint>> {
    let mut out: BTreeMap<String, Vec<crate::runtime::state_m3::MeteredHistoryPoint>> =
        BTreeMap::new();
    for ((acc_id, (y, m, d)), (cost_map, dims)) in by_acc_day {
        let cost_dec = convert_currency_map(cost_map, fx);
        out.entry(acc_id.clone()).or_default().push(
            crate::runtime::state_m3::MeteredHistoryPoint {
                bucket: format!("{y:04}-{m:02}-{d:02}"),
                is_official: false,
                cost: cost_dec.to_string().parse::<f64>().unwrap_or(0.0),
                cost_dec,
                dims: *dims,
                cache_rate_pct: dims.cache_hit_rate(),
            },
        );
    }
    out
}

pub(crate) fn account_display_label(label: &str, provider: &str) -> String {
    if !label.trim().is_empty() {
        return label.to_string();
    }
    let bn = crate::presentation::brand::brand_display_name(provider);
    if !bn.is_empty() {
        bn.into()
    } else {
        crate::presentation::labels::sanitize_display_label(provider)
    }
}

pub(crate) fn format_model_group_meta(
    model: &str,
    provider: &str,
    acc_id: &str,
    src: &str,
) -> (String, String, String) {
    use crate::presentation::brand::{
        format_model_display_name, metered_account_brand_icon, model_brand_icon_id,
        token_source_display_name,
    };
    let brand_id = model_brand_icon_id(model)
        .or_else(|| metered_account_brand_icon(provider, Some(acc_id)))
        .unwrap_or("")
        .to_string();
    let f = format_model_display_name(model);
    let display_name = if f.is_empty() {
        crate::presentation::labels::format_model_label_ui(model)
    } else {
        f
    };
    let s = token_source_display_name(src);
    let src_lbl = if s.is_empty() {
        crate::presentation::labels::sanitize_display_label(src)
    } else {
        s.into()
    };
    (brand_id, display_name, src_lbl)
}

/// Build per-window `[Today, 7d, 30d, 90d]` `TokenModelRow` aggregates from daily rollups.
pub(crate) fn build_windowed_token_models(
    by_group_day: &BTreeMap<(DayKey, GroupKey), GroupDayAgg>,
    today_ymd: DayKey,
) -> [Vec<crate::runtime::state_m3::TokenModelRow>; 4] {
    use chrono::NaiveDate;
    let today_date = NaiveDate::from_ymd_opt(today_ymd.0, today_ymd.1, today_ymd.2);
    let max_days: [i64; 4] = [0, 6, 29, 89];
    let mut maps: [BTreeMap<&GroupKey, GroupDayAgg>; 4] = Default::default();
    for ((ev_day, gkey), agg) in by_group_day {
        let Some(days_ago) = today_date.and_then(|td| {
            NaiveDate::from_ymd_opt(ev_day.0, ev_day.1, ev_day.2).map(|ed| (td - ed).num_days())
        }) else {
            continue;
        };
        if days_ago < 0 {
            continue;
        }
        for (wi, &limit) in max_days.iter().enumerate() {
            if days_ago <= limit {
                let dst = maps[wi].entry(gkey).or_default();
                if dst.provider.is_empty() {
                    dst.provider = agg.provider.clone();
                }
                add_token_dims(&mut dst.dims, agg.dims);
                dst.requests = dst.requests.saturating_add(agg.requests);
                dst.max_ep_ms = dst.max_ep_ms.max(agg.max_ep_ms);
            }
        }
    }
    maps.map(|m| {
        m.into_iter()
            .map(|((model, acc_id, src), grp)| {
                let (brand_id, display_name, src_lbl) =
                    format_model_group_meta(model, &grp.provider, acc_id, src);
                crate::runtime::state_m3::TokenModelRow {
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
                }
            })
            .collect()
    })
}

/// Build daily `SparklineBucket` series with descending per-model token stacks.
pub(crate) fn build_sparkline_buckets(
    by_day: &BTreeMap<
        DayKey,
        (
            BTreeMap<String, Decimal>,
            crate::runtime::state_m3::TokenDims,
        ),
    >,
    by_day_model: &BTreeMap<DayKey, BTreeMap<String, u64>>,
) -> Vec<crate::runtime::state_m3::SparklineBucket> {
    by_day
        .iter()
        .map(|(day_key @ &(_, m, d), (_, dims))| {
            let mut by_model: Vec<(String, u64)> = by_day_model
                .get(day_key)
                .map(|mm| mm.iter().map(|(k, &v)| (k.clone(), v)).collect())
                .unwrap_or_default();
            crate::small_sort::sort_by(&mut by_model, |a, b| {
                b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0))
            });
            crate::runtime::state_m3::SparklineBucket {
                label: format!("{m:02}-{d:02}"),
                dims: *dims,
                by_model,
            }
        })
        .collect()
}
