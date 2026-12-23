#![forbid(unsafe_code)]

//! Lazy loopback `MeteredLocalProxy` lifecycle and hot-reconfiguration helper.
//!
//! Extracted from `collector.rs` to stay well under the 600 LOC ceiling and to
//! allow deterministic unit testing of route/token/pricing hot updates without
//! touching real Windows Credential Manager entries.

use std::collections::HashMap;
use std::path::Path;
use std::sync::Arc;

use tpm_core::ledger::dual_write::upsert_events_dual_write;
use tpm_core::ledger::MeteredLedger;
use tpm_core::metered::pricing::PriceRule;
use tpm_core::metered::proxy::server::{MeteredLocalProxy, ProxyOptions};
use tpm_core::schema::metered::{MeteredPreferences, ModelPriceRule};
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

pub(crate) struct LazyProxyHandle {
    rt: tokio::runtime::Runtime,
    proxy: Option<MeteredLocalProxy>,
    pub(crate) port: u16,
    last_config_sig: u64,
}

impl LazyProxyHandle {
    pub(crate) fn shutdown(mut self) {
        if let Some(p) = self.proxy.take() {
            let _ = self.rt.block_on(p.shutdown());
        }
    }
}

pub(crate) fn reconcile_lazy_proxy(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    handle: &mut Option<LazyProxyHandle>,
    last_error: &mut Option<String>,
) {
    let vault = CredentialVault::new(WinVaultKeyring::production());
    reconcile_lazy_proxy_with(
        data_dir,
        prefs,
        handle,
        last_error,
        |account_id| {
            vault
                .load_metered_secret(account_id, "api_key")
                .ok()
                .flatten()
        },
        || vault.load_metered_proxy_token().ok().flatten(),
    );
}

fn parse_price_rule_value(v: &serde_json::Value) -> Option<PriceRule> {
    let o = v.as_object()?;
    let str_field = |k: &str| {
        o.get(k)
            .and_then(serde_json::Value::as_str)
            .map(str::to_string)
    };
    let schema = ModelPriceRule {
        rule_id: str_field("rule_id")?,
        provider: str_field("provider")?,
        model_prefix: str_field("model_prefix")?,
        currency: str_field("currency")?,
        input_per_m: str_field("input_per_m")?,
        output_per_m: str_field("output_per_m")?,
        cache_read_per_m: str_field("cache_read_per_m"),
        cache_write_per_m: str_field("cache_write_per_m"),
        reasoning_per_m: str_field("reasoning_per_m"),
        off_peak_multiplier: str_field("off_peak_multiplier"),
        off_peak_fn: str_field("off_peak_fn"),
        catalog_date: str_field("catalog_date")?,
        extra: Default::default(),
    };
    PriceRule::from_schema(&schema).ok()
}

#[inline(never)]
pub(crate) fn load_pricing_overrides_from_path(path: &Path) -> Vec<PriceRule> {
    let Ok(Some(val)) = tpm_core::schema::read_json_value(path) else {
        return Vec::new();
    };
    let Some(rules) = val.get("rules").and_then(serde_json::Value::as_array) else {
        return Vec::new();
    };
    rules.iter().filter_map(parse_price_rule_value).collect()
}

pub(crate) fn load_pricing_overrides(data_dir: &Path) -> Vec<PriceRule> {
    load_pricing_overrides_from_path(&data_dir.join("metered_pricing.json"))
}

pub(crate) fn reconcile_lazy_proxy_with<FS, FT>(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    handle: &mut Option<LazyProxyHandle>,
    last_error: &mut Option<String>,
    load_secret: FS,
    load_proxy_token: FT,
) where
    FS: Fn(&str) -> Option<String>,
    FT: Fn() -> Option<String>,
{
    if !prefs.proxy.enabled {
        if let Some(old) = handle.take() {
            old.shutdown();
        }
        *last_error = None;
        return;
    }

    let want_port = prefs.proxy.port;
    let proxy_token = load_proxy_token();
    let mut secrets: HashMap<String, Option<String>> = HashMap::new();
    for acct in prefs.accounts.iter().filter(|a| a.enabled) {
        secrets.insert(acct.account_id.clone(), load_secret(&acct.account_id));
    }
    let pricing_overrides = load_pricing_overrides(data_dir);
    let config_sig = compute_proxy_config_sig(
        want_port,
        prefs.proxy.inject_stream_usage,
        prefs.proxy_respect_env_proxy,
        proxy_token.as_deref(),
        prefs,
        &secrets,
        &pricing_overrides,
    );

    if let Some(existing) = handle.as_mut() {
        let same_port = existing.port == want_port || (want_port == 0 && existing.port > 0);
        if same_port {
            if existing.last_config_sig != config_sig {
                if let Some(proxy) = existing.proxy.as_ref() {
                    proxy.set_inject_stream_usage(prefs.proxy.inject_stream_usage);
                    proxy.set_respect_env_proxy(prefs.proxy_respect_env_proxy);
                    proxy.set_proxy_token(proxy_token);
                    proxy.set_pricing_overrides(pricing_overrides);
                    proxy.update_routes(&prefs.accounts, &secrets);
                }
                existing.last_config_sig = config_sig;
            }
            *last_error = None;
            return;
        }
    }

    if let Some(old) = handle.take() {
        old.shutdown();
    }

    let rt = match tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
    {
        Ok(r) => r,
        Err(e) => {
            *last_error = Some(format!("tokio runtime init failed: {e}"));
            return;
        }
    };

    let sink_dir = data_dir.to_path_buf();
    let events_dir = sink_dir.join("metered").join("events");
    let mut opts = ProxyOptions::default();
    opts.inject_stream_usage = prefs.proxy.inject_stream_usage;
    opts.respect_env_proxy = prefs.proxy_respect_env_proxy;
    opts.proxy_token = proxy_token;
    opts.pricing_overrides = pricing_overrides;
    opts.spool_dir = Some(sink_dir.join("metered").join("spool"));
    opts.event_sink = Some(Arc::new(move |batch| {
        MeteredLedger::open_in_data_dir(&sink_dir)
            .and_then(|mut ledger| upsert_events_dual_write(&mut ledger, &events_dir, batch))
            .is_ok()
    }));

    match rt.block_on(MeteredLocalProxy::start(want_port, opts)) {
        Ok(proxy) => {
            proxy.update_routes(&prefs.accounts, &secrets);
            let bound = proxy.port();
            *handle = Some(LazyProxyHandle {
                rt,
                proxy: Some(proxy),
                port: bound,
                last_config_sig: config_sig,
            });
            *last_error = None;
        }
        Err(e) => {
            crate::logging::log_error("proxy", &format!("proxy start failed: {e}"));
            *last_error = Some(e.to_string());
        }
    }
}

fn compute_proxy_config_sig(
    port: u16,
    inject_stream_usage: bool,
    respect_env_proxy: bool,
    proxy_token: Option<&str>,
    prefs: &MeteredPreferences,
    secrets: &HashMap<String, Option<String>>,
    pricing_overrides: &[PriceRule],
) -> u64 {
    use std::collections::hash_map::DefaultHasher;
    use std::hash::{Hash, Hasher};

    let mut hasher = DefaultHasher::new();
    port.hash(&mut hasher);
    inject_stream_usage.hash(&mut hasher);
    respect_env_proxy.hash(&mut hasher);
    proxy_token.hash(&mut hasher);
    for acct in &prefs.accounts {
        acct.account_id.hash(&mut hasher);
        acct.provider.hash(&mut hasher);
        acct.enabled.hash(&mut hasher);
        acct.base_url.hash(&mut hasher);
        acct.currency.hash(&mut hasher);
        acct.proxy_inject_key.hash(&mut hasher);
        acct.allow_unauthenticated_passthrough.hash(&mut hasher);
        secrets.get(&acct.account_id).hash(&mut hasher);
    }
    for rule in pricing_overrides {
        rule.rule_id.hash(&mut hasher);
        rule.provider.hash(&mut hasher);
        rule.model_prefix.hash(&mut hasher);
        rule.currency.hash(&mut hasher);
        rule.input_per_m.to_string().hash(&mut hasher);
        rule.output_per_m.to_string().hash(&mut hasher);
    }
    hasher.finish()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use tpm_core::schema::metered::MeteredAccountConfig;

    fn sample_prefs(port: u16, base_url: &str) -> MeteredPreferences {
        let mut p = MeteredPreferences::default();
        p.proxy.enabled = true;
        p.proxy.port = port;
        p.proxy.inject_stream_usage = true;
        p.accounts.push(MeteredAccountConfig {
            account_id: "ds_main".to_string(),
            provider: "deepseek".to_string(),
            label: "DeepSeek".to_string(),
            enabled: true,
            region: String::new(),
            base_url: base_url.to_string(),
            reuse_plan_credentials: false,
            currency: "CNY".to_string(),
            daily_budget: None,
            monthly_budget: None,
            balance_alert_threshold: None,
            spike_10m_threshold: None,
            proxy_inject_key: true,
            refresh_minutes: 5,
            allow_unauthenticated_passthrough: false,
            extra: Default::default(),
        });
        p
    }

    #[test]
    fn reconcile_loads_routes_and_token_and_hot_updates_same_port() {
        let dir =
            std::env::temp_dir().join(format!("tpm-proxy-hot-{}", uuid::Uuid::new_v4().simple()));
        let _ = fs::create_dir_all(&dir);
        let prefs = sample_prefs(0, "https://api.deepseek.com");
        let mut handle = None;
        let mut err = None;

        reconcile_lazy_proxy_with(
            &dir,
            &prefs,
            &mut handle,
            &mut err,
            |id| (id == "ds_main").then(|| "sk-route-v1".to_string()),
            || Some("tok-v1".to_string()),
        );
        assert!(err.is_none(), "unexpected proxy error: {err:?}");
        let bound_port = handle.as_ref().map(|h| h.port).unwrap_or(0);
        assert!(bound_port > 0);
        let sig1 = handle.as_ref().map(|h| h.last_config_sig).unwrap_or(0);

        // Hot update token + secret on the same port (must NOT restart/change port).
        reconcile_lazy_proxy_with(
            &dir,
            &prefs,
            &mut handle,
            &mut err,
            |id| (id == "ds_main").then(|| "sk-route-v2".to_string()),
            || Some("tok-v2".to_string()),
        );
        assert!(err.is_none());
        assert_eq!(handle.as_ref().map(|h| h.port), Some(bound_port));
        let sig2 = handle.as_ref().map(|h| h.last_config_sig).unwrap_or(0);
        assert_ne!(
            sig1, sig2,
            "hot update must advance config_sig on same port"
        );

        if let Some(h) = handle.take() {
            h.shutdown();
        }
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn proxy_config_sig_tracks_security_flags() {
        let mut p = sample_prefs(18765, "https://api.deepseek.com");
        let secrets = HashMap::new();
        let s0 = compute_proxy_config_sig(18765, true, true, None, &p, &secrets, &[]);
        p.accounts[0].proxy_inject_key = false;
        let s1 = compute_proxy_config_sig(18765, true, true, None, &p, &secrets, &[]);
        assert_ne!(s0, s1, "proxy_inject_key change must invalidate config sig");
        p.accounts[0].allow_unauthenticated_passthrough = true;
        let s2 = compute_proxy_config_sig(18765, true, true, None, &p, &secrets, &[]);
        assert_ne!(
            s1, s2,
            "allow_unauthenticated_passthrough change must invalidate config sig"
        );
    }
}
