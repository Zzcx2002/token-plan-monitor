#![forbid(unsafe_code)]

//! Lazy loopback `MeteredLocalProxy` lifecycle and hot-reconfiguration helper.
//!
//! Extracted from `collector.rs` to stay well under the 600 LOC ceiling and to
//! allow deterministic unit testing of route/token/pricing hot updates without
//! touching real Windows Credential Manager entries.

use std::collections::HashMap;
use std::path::Path;
use std::sync::Arc;

use crate::ledger::dual_write::upsert_events_dual_write;
use crate::ledger::MeteredLedger;
use crate::metered::pricing::PriceRule;
use crate::metered::proxy::server::{MeteredLocalProxy, ProxyOptions};
use crate::schema::metered::{MeteredPreferences, ModelPriceRule};
use crate::vault::{CredentialVault, SecretBackend};

struct ProxyReconfig {
    inject_stream_usage: bool,
    respect_env_proxy: bool,
    proxy_token: Option<String>,
    pricing_overrides: Vec<PriceRule>,
    accounts: Vec<crate::schema::metered::MeteredAccountConfig>,
    secrets: HashMap<String, Option<String>>,
}

enum ProxyCmd {
    Reconfig(ProxyReconfig),
    Shutdown,
}

pub struct LazyProxyHandle {
    cmd_tx: tokio::sync::mpsc::UnboundedSender<ProxyCmd>,
    thread: Option<std::thread::JoinHandle<()>>,
    pub(crate) port: u16,
    last_config_sig: u64,
}

impl LazyProxyHandle {
    pub(crate) fn shutdown(mut self) {
        let _ = self.cmd_tx.send(ProxyCmd::Shutdown);
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}

#[inline(never)]
pub(crate) fn reconcile_lazy_proxy_with_backend(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    handle: &mut Option<LazyProxyHandle>,
    last_error: &mut Option<String>,
    backend: &dyn SecretBackend,
) {
    let vault = CredentialVault::new(backend);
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

#[cfg(any(windows, target_os = "macos"))]
#[allow(dead_code)]
#[inline(never)]
pub(crate) fn reconcile_lazy_proxy(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    handle: &mut Option<LazyProxyHandle>,
    last_error: &mut Option<String>,
) {
    let backend = crate::vault::default_secret_backend();
    reconcile_lazy_proxy_with_backend(data_dir, prefs, handle, last_error, &backend);
}

fn parse_price_rule_value(v: &serde_json::Value) -> Option<PriceRule> {
    let o = v.as_object()?;
    let req_str = |k: &str| {
        o.get(k)
            .and_then(serde_json::Value::as_str)
            .map(str::to_string)
    };
    let opt_str = |k: &str| -> Option<Option<String>> {
        match o.get(k) {
            None | Some(serde_json::Value::Null) => Some(None),
            Some(serde_json::Value::String(s)) => Some(Some(s.clone())),
            Some(_) => None,
        }
    };
    let schema = ModelPriceRule {
        rule_id: req_str("rule_id")?,
        provider: req_str("provider")?,
        model_prefix: req_str("model_prefix")?,
        currency: req_str("currency")?,
        input_per_m: req_str("input_per_m")?,
        output_per_m: req_str("output_per_m")?,
        cache_read_per_m: opt_str("cache_read_per_m")?,
        cache_write_per_m: opt_str("cache_write_per_m")?,
        reasoning_per_m: opt_str("reasoning_per_m")?,
        off_peak_multiplier: opt_str("off_peak_multiplier")?,
        off_peak_fn: opt_str("off_peak_fn")?,
        catalog_date: req_str("catalog_date")?,
        extra: Default::default(),
    };
    PriceRule::from_schema(&schema).ok()
}

fn parse_pricing_overrides_value(val: &serde_json::Value) -> Option<Vec<PriceRule>> {
    let obj = val.as_object()?;
    let ver = obj.get("schema_version")?.as_u64()?;
    let ver_u32 = u32::try_from(ver).ok()?;
    if ver_u32 != crate::schema::METERED_SCHEMA_VERSION {
        crate::runtime::runtime_log_warn_rate_limited(
            "pricing",
            "schema_version_mismatch",
            std::time::Duration::from_secs(300),
            &format!(
                "metered_pricing.json schema_version={ver_u32} != expected {}",
                crate::schema::METERED_SCHEMA_VERSION
            ),
        );
        return None;
    }
    let Some(rules_val) = obj.get("rules") else {
        return Some(Vec::new());
    };
    let rules = rules_val.as_array()?;
    rules.iter().map(parse_price_rule_value).collect()
}

#[inline(never)]
pub(crate) fn load_pricing_overrides_from_path(path: &Path) -> Vec<PriceRule> {
    let val = match crate::schema::read_json_value(path) {
        Ok(Some(v)) => v,
        Ok(None) => return Vec::new(),
        Err(err) => {
            crate::runtime::runtime_log_warn_rate_limited(
                "pricing",
                "read_failed",
                std::time::Duration::from_secs(300),
                &format!("metered_pricing.json read failed: {err}"),
            );
            return Vec::new();
        }
    };
    parse_pricing_overrides_value(&val).unwrap_or_default()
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
                let _ = existing.cmd_tx.send(ProxyCmd::Reconfig(ProxyReconfig {
                    inject_stream_usage: prefs.proxy.inject_stream_usage,
                    respect_env_proxy: prefs.proxy_respect_env_proxy,
                    proxy_token,
                    pricing_overrides,
                    accounts: prefs.accounts.clone(),
                    secrets,
                }));
                existing.last_config_sig = config_sig;
            }
            *last_error = None;
            return;
        }
    }

    if let Some(old) = handle.take() {
        old.shutdown();
    }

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

    let init_accounts = prefs.accounts.clone();
    let (cmd_tx, mut cmd_rx) = tokio::sync::mpsc::unbounded_channel::<ProxyCmd>();
    let (ready_tx, ready_rx) = std::sync::mpsc::sync_channel::<Result<u16, String>>(1);

    let thread = match std::thread::Builder::new()
        .name("tpm-proxy".to_string())
        .spawn(move || {
            let rt = match tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
            {
                Ok(r) => r,
                Err(e) => {
                    let _ = ready_tx.send(Err(crate::runtime::str_kit::concat2(
                        "tokio runtime init failed: ",
                        &e.to_string(),
                    )));
                    return;
                }
            };
            rt.block_on(async move {
                let proxy = match MeteredLocalProxy::start(want_port, opts).await {
                    Ok(p) => p,
                    Err(e) => {
                        let _ = ready_tx.send(Err(e.to_string()));
                        return;
                    }
                };
                proxy.update_routes(&init_accounts, &secrets);
                let _ = ready_tx.send(Ok(proxy.port()));
                while let Some(cmd) = cmd_rx.recv().await {
                    match cmd {
                        ProxyCmd::Reconfig(cfg) => {
                            proxy.set_inject_stream_usage(cfg.inject_stream_usage);
                            proxy.set_respect_env_proxy(cfg.respect_env_proxy);
                            proxy.set_proxy_token(cfg.proxy_token);
                            proxy.set_pricing_overrides(cfg.pricing_overrides);
                            proxy.update_routes(&cfg.accounts, &cfg.secrets);
                        }
                        ProxyCmd::Shutdown => break,
                    }
                }
                let _ = proxy.shutdown().await;
            });
        }) {
        Ok(t) => t,
        Err(e) => {
            *last_error = Some(crate::runtime::str_kit::concat2(
                "proxy thread spawn failed: ",
                &e.to_string(),
            ));
            return;
        }
    };

    match ready_rx.recv() {
        Ok(Ok(bound)) => {
            *handle = Some(LazyProxyHandle {
                cmd_tx,
                thread: Some(thread),
                port: bound,
                last_config_sig: config_sig,
            });
            *last_error = None;
        }
        Ok(Err(msg)) => {
            let _ = thread.join();
            crate::runtime::runtime_log_error(
                "proxy",
                &crate::runtime::str_kit::concat2("proxy start failed: ", &msg),
            );
            *last_error = Some(msg);
        }
        Err(_) => {
            let _ = thread.join();
            *last_error = Some("proxy thread exited before startup".to_string());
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
    use crate::schema::metered::MeteredAccountConfig;
    use std::fs;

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

    #[test]
    fn pricing_overrides_strict_validation_matches_schema() {
        let good_rule = serde_json::json!({
            "rule_id": "r1",
            "provider": "deepseek",
            "model_prefix": "deepseek-chat",
            "currency": "CNY",
            "input_per_m": "2.0",
            "output_per_m": "8.0",
            "cache_read_per_m": null,
            "catalog_date": "2026-12-01"
        });
        let valid = serde_json::json!({ "schema_version": 1, "rules": [good_rule.clone()] });
        assert_eq!(
            parse_pricing_overrides_value(&valid).map(|v| v.len()),
            Some(1)
        );

        for bad_ver in [
            serde_json::json!({ "rules": [] }),
            serde_json::json!({ "schema_version": -1, "rules": [] }),
            serde_json::json!({ "schema_version": 1.5, "rules": [] }),
            serde_json::json!({ "schema_version": "1", "rules": [] }),
            serde_json::json!({ "schema_version": u64::from(u32::MAX) + 1, "rules": [] }),
        ] {
            assert!(parse_pricing_overrides_value(&bad_ver).is_none());
        }

        let mut bad_opt = good_rule.clone();
        bad_opt["off_peak_multiplier"] = serde_json::json!(0.5);
        assert!(parse_pricing_overrides_value(
            &serde_json::json!({ "schema_version": 1, "rules": [bad_opt.clone()] })
        )
        .is_none());

        let mut bad_fn = good_rule.clone();
        bad_fn["off_peak_fn"] = serde_json::json!(["deepseek_utc"]);
        assert!(parse_pricing_overrides_value(
            &serde_json::json!({ "schema_version": 1, "rules": [bad_fn] })
        )
        .is_none());

        let mixed = serde_json::json!({ "schema_version": 1, "rules": [good_rule, bad_opt] });
        assert!(parse_pricing_overrides_value(&mixed).is_none());
    }
}
