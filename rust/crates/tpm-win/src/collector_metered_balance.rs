#![forbid(unsafe_code)]

//! Live metered account balance fetching via `tpm_core::metered::clients` + `WinVaultKeyring`.

use std::collections::HashMap;

use chrono::{DateTime, Utc};
use rust_decimal::Decimal;
use tpm_core::http::HttpTransport;
use tpm_core::metered::clients::{
    bailian::BailianMeteredClient, deepseek::DeepSeekMeteredClient, mimo::XiaomiMiMoMeteredClient,
    openai_compat::OpenAiCompatMeteredClient, volcengine::VolcengineMeteredClient,
};
use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences};
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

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
