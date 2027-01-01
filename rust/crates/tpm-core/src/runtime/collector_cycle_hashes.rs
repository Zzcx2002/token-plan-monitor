#![forbid(unsafe_code)]

//! Cached `quota_account_hash` resolver keyed by `(account_id, provider, vault_revision)`
//! plus account config digest (`D1-P1-04`), eliminating redundant credential IPC per cycle.

use std::collections::{HashMap, HashSet};
use std::hash::{Hash, Hasher};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};

use crate::runtime::alerts::AlertEvaluator;
use crate::runtime::collector::{AlertMailbox, CycleState};
use crate::runtime::collector_cycle::run_one_cycle;
use crate::runtime::collector_history_io::quota_account_hash;
use crate::runtime::collector_proxy::LazyProxyHandle;
use crate::runtime::proc_platform::{DataDirWatcher, ProcessSampler};
use crate::runtime::state::SharedStateHandle;
use crate::runtime::WakeSink;
use crate::schema::config::{ConfigFile, PlanAccountConfig};
use crate::vault::{vault_revision, CredentialVault, SecretBackend};

/// Bundled context for one background collector polling cycle (`DC-7`, `D1-P2-09`).
pub struct CycleCtx<'a> {
    pub data_dir: &'a Path,
    pub wake_sink: &'a WakeSink,
    pub mailbox: &'a SharedStateHandle,
    pub alerts: &'a AlertMailbox,
    pub evaluator: &'a mut AlertEvaluator,
    pub spi: &'a mut dyn ProcessSampler,
    pub watcher: &'a mut DataDirWatcher,
    pub proxy_handle: &'a mut Option<LazyProxyHandle>,
    pub last_proxy_error: &'a mut Option<String>,
    pub cycle_state: &'a mut CycleState,
    pub secret_backend: &'a dyn SecretBackend,
    pub default_island_show_idle: bool,
    pub system_is_dark: bool,
    pub allow_live_credentials: bool,
    pub force_plan_poll: bool,
    pub stop_flag: &'a AtomicBool,
}

/// Execute one background collector cycle using [`CycleCtx`].
pub fn run_one_cycle_with_ctx(ctx: &mut CycleCtx<'_>) {
    run_one_cycle(
        ctx.data_dir,
        ctx.wake_sink,
        ctx.mailbox,
        ctx.alerts,
        ctx.evaluator,
        ctx.spi,
        ctx.watcher,
        ctx.proxy_handle,
        ctx.last_proxy_error,
        ctx.cycle_state,
        ctx.secret_backend,
        ctx.default_island_show_idle,
        ctx.system_is_dark,
        ctx.allow_live_credentials,
        ctx.force_plan_poll,
        ctx.stop_flag,
    );
}

fn account_config_digest(acc: &PlanAccountConfig) -> u64 {
    let mut h = std::collections::hash_map::DefaultHasher::new();
    acc.account_id.hash(&mut h);
    acc.provider.hash(&mut h);
    acc.region.hash(&mut h);
    acc.plan_scope.trim().hash(&mut h);
    acc.extra
        .get("base_url")
        .and_then(serde_json::Value::as_str)
        .map(str::trim)
        .unwrap_or("")
        .hash(&mut h);
    h.finish()
}

pub(crate) fn resolve_cached_account_hashes(
    cfg: &ConfigFile,
    secret_backend: &dyn SecretBackend,
    cycle_state: &mut CycleState,
    force_refresh: bool,
    stop_flag: &AtomicBool,
) -> HashMap<String, String> {
    if force_refresh {
        cycle_state.cached_account_hash_meta.clear();
    }
    let cur_vault_rev = vault_revision();
    let mut out = HashMap::new();
    let mut active_keys = HashSet::new();
    let vault = CredentialVault::new(secret_backend);

    for acc in cfg.settings.accounts.iter().filter(|a| a.enabled) {
        if stop_flag.load(Ordering::Acquire) {
            return cycle_state.cached_account_hashes.clone();
        }
        let key = (acc.account_id.clone(), acc.provider.clone());
        let digest = account_config_digest(acc);
        active_keys.insert(key.clone());
        if let Some((cached_rev, cached_digest, cached_hash)) =
            cycle_state.cached_account_hash_meta.get(&key)
        {
            if *cached_rev == cur_vault_rev && *cached_digest == digest {
                if let Some(h) = cached_hash {
                    out.insert(acc.account_id.clone(), h.clone());
                }
                continue;
            }
        }
        let creds = vault
            .load_plan_credentials(&acc.provider, Some(&acc.account_id))
            .ok()
            .flatten()
            .and_then(|c| {
                crate::providers::models::Credentials::new(&c.access_key_id, &c.secret_access_key)
                    .ok()
            });
        let computed = quota_account_hash(&acc.provider, creds.as_ref());
        if let Some(ref h) = computed {
            out.insert(acc.account_id.clone(), h.clone());
        }
        cycle_state
            .cached_account_hash_meta
            .insert(key, (cur_vault_rev, digest, computed));
    }
    cycle_state
        .cached_account_hash_meta
        .retain(|k, _| active_keys.contains(k));
    cycle_state.cached_account_hashes = out.clone();
    out
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::AtomicUsize;

    use super::*;
    use crate::error::CoreResult;
    use crate::schema::config::PlanAccountConfig;
    use crate::vault::bump_vault_revision;

    struct CountingBackend {
        reads: AtomicUsize,
        secret: std::sync::Mutex<String>,
    }

    impl SecretBackend for CountingBackend {
        fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
            self.reads.fetch_add(1, Ordering::Relaxed);
            if username.ends_with(":credentials") {
                let sk = self
                    .secret
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .clone();
                return Ok(Some(format!(r#"{{"ak":"AK1","sk":"{sk}"}}"#)));
            }
            Ok(None)
        }

        fn set_password(&self, _username: &str, secret: &str) -> CoreResult<()> {
            *self.secret.lock().unwrap_or_else(|e| e.into_inner()) = secret.to_string();
            bump_vault_revision();
            Ok(())
        }

        fn delete_password(&self, _username: &str) -> CoreResult<bool> {
            bump_vault_revision();
            Ok(true)
        }
    }

    #[test]
    fn account_hash_cache_avoids_redundant_reads_and_invalidates_on_changes() {
        let mut cfg = ConfigFile::default();
        let Some(acc) = PlanAccountConfig::from_json_tolerant(&serde_json::json!({
            "account_id": "volc-1",
            "provider": "volcengine",
            "region": "cn-beijing",
            "enabled": true
        })) else {
            panic!("acc");
        };
        cfg.settings.accounts.push(acc);
        let backend = CountingBackend {
            reads: AtomicUsize::new(0),
            secret: std::sync::Mutex::new("SK-A".to_string()),
        };
        let stop = AtomicBool::new(false);
        let tmp =
            std::env::temp_dir().join(format!("tpm-hcache-{}", uuid::Uuid::new_v4().simple()));
        let mut cs = CycleState::new(&tmp);

        let h1 = resolve_cached_account_hashes(&cfg, &backend, &mut cs, false, &stop);
        let reads_after_first = backend.reads.load(Ordering::Relaxed);
        assert!(reads_after_first > 0);

        // Unchanged cycle -> strictly 0 extra secret reads.
        let h2 = resolve_cached_account_hashes(&cfg, &backend, &mut cs, false, &stop);
        assert_eq!(backend.reads.load(Ordering::Relaxed), reads_after_first);
        assert_eq!(h1, h2);

        // Vault write bumps revision -> recomputes immediately.
        let _ = backend.set_password("plan:volc-1:credentials", "SK-B");
        let h3 = resolve_cached_account_hashes(&cfg, &backend, &mut cs, false, &stop);
        let reads_after_vault = backend.reads.load(Ordering::Relaxed);
        assert!(reads_after_vault > reads_after_first);
        assert_eq!(h3.get("volc-1"), h1.get("volc-1")); // AK unchanged or recomputed

        // Config change (region) -> recomputes immediately.
        cfg.settings.accounts[0].region = "cn-shanghai".to_string();
        let _ = resolve_cached_account_hashes(&cfg, &backend, &mut cs, false, &stop);
        let reads_after_cfg = backend.reads.load(Ordering::Relaxed);
        assert!(reads_after_cfg > reads_after_vault);

        // Explicit manual refresh (`force_refresh = true`) -> recomputes immediately.
        let _ = resolve_cached_account_hashes(&cfg, &backend, &mut cs, true, &stop);
        assert!(backend.reads.load(Ordering::Relaxed) > reads_after_cfg);
    }
}
