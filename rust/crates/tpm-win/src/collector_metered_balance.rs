#![forbid(unsafe_code)]

//! Live metered account balance fetching via `tpm_core::metered::clients` + `WinVaultKeyring`.

use std::collections::{BTreeMap, HashMap};

use chrono::{DateTime, Utc};
use rust_decimal::Decimal;
use tpm_core::http::HttpTransport;
use tpm_core::metered::clients::{
    bailian::BailianMeteredClient, deepseek::DeepSeekMeteredClient, mimo::XiaomiMiMoMeteredClient,
    openai_compat::OpenAiCompatMeteredClient, volcengine::VolcengineMeteredClient,
};
use tpm_core::metered::readers::content_fingerprint;
use tpm_core::schema::metered::{FxConversionConfig, MeteredAccountConfig, MeteredPreferences};
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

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

pub(crate) fn add_token_dims(acc: &mut crate::state_m3::TokenDims, d: crate::state_m3::TokenDims) {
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
    rates.sort_by_key(|(k, _)| *k);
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
    accs.sort();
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
