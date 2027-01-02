//! Shared runtime state, redacted log ring sink, mock-vault guard, and callback dispatch
//! extracted from `lib.rs` so every `tpm-ffi` source file stays well under 600 LOC.

use std::collections::{HashMap, VecDeque};
use std::ffi::c_void;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, OnceLock};

use serde_json::Value;
use tpm_core::agent::install_scan::InstallScanSnapshot;
use tpm_core::agent::version_check::AgentUpdateCheckReport;
use tpm_core::hookup::diff_preview::mask_secret_for_display;
use tpm_core::runtime::alerts::AlertNotification;
use tpm_core::runtime::collector::{AlertMailbox, BackgroundCollector};
use tpm_core::runtime::state::{SharedStateHandle, ViewState};
use tpm_core::runtime::{
    default_secret_backend_arc, install_log_sink, CollectorOptions, LogLevel, LogSink,
    MemorySecretBackend, WakeSink,
};
use tpm_core::schema::agents::AgentsFile;
use tpm_core::schema::config::{AppearancePreferences, ConfigFile, WidgetFile};
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::read_json_value;
use tpm_core::vault::{vault_revision, CredentialVault, SecretBackend};

use crate::dispatch_hookup::HookupSessionStore;
use crate::{
    TpmEventCallback, TPM_EVENT_ALERT_TRIGGERED, TPM_EVENT_PROXY_STATUS_CHANGED,
    TPM_EVENT_REFRESH_FAILED, TPM_EVENT_SNAPSHOT_UPDATED,
};

static FFI_LOG_RING: OnceLock<Mutex<VecDeque<String>>> = OnceLock::new();
static FFI_LOG_INIT: OnceLock<()> = OnceLock::new();

fn redact_log_text(raw: &str) -> String {
    let mut s: String = raw
        .chars()
        .map(|c| if c == '\r' || c == '\n' { ' ' } else { c })
        .collect();
    for prefix in [
        "Bearer ", "bearer ", "AKLT", "AKTP", "LTAI", "sk-", "ttp-", "tp-", "ak-",
    ] {
        let mut out = String::with_capacity(s.len());
        let mut rest = s.as_str();
        while let Some(idx) = rest.find(prefix) {
            out.push_str(&rest[..idx]);
            out.push_str(prefix);
            out.push_str("<redacted>");
            let after = &rest[idx + prefix.len()..];
            let end = after
                .find(|c: char| {
                    c.is_whitespace() || matches!(c, '"' | '\'' | ',' | ';' | '&' | ')' | '}')
                })
                .unwrap_or(after.len());
            rest = &after[end..];
        }
        out.push_str(rest);
        s = out;
    }
    if s.len() > 512 {
        let mut end = 512;
        while !s.is_char_boundary(end) {
            end -= 1;
        }
        s.truncate(end);
    }
    s
}

struct FfiLogSink;

impl LogSink for FfiLogSink {
    fn log(&self, level: LogLevel, component: &str, msg: &str) {
        let ring = FFI_LOG_RING.get_or_init(|| Mutex::new(VecDeque::with_capacity(64)));
        let tag = match level {
            LogLevel::Info => "INFO",
            LogLevel::Warn => "WARN",
            LogLevel::Error => "ERROR",
        };
        let entry = format!("[{tag}] [{component}] {}", redact_log_text(msg));
        if let Ok(mut q) = ring.lock() {
            while q.len() >= 128 {
                q.pop_front();
            }
            q.push_back(entry);
        }
    }
}

pub(crate) fn ensure_ffi_log_sink() {
    FFI_LOG_INIT.get_or_init(|| {
        install_log_sink(Arc::new(FfiLogSink));
    });
}

#[cfg(test)]
pub(crate) fn recent_ffi_logs() -> Vec<String> {
    FFI_LOG_RING
        .get()
        .and_then(|m| m.lock().ok())
        .map(|q| q.iter().cloned().collect())
        .unwrap_or_default()
}

#[derive(Clone, Copy)]
pub(crate) struct CallbackSlot {
    pub(crate) func: TpmEventCallback,
    pub(crate) ctx: usize,
}

pub(crate) fn notify_callback(slot_lock: &Mutex<CallbackSlot>, kind: u32, revision: u64) {
    let slot = slot_lock.lock().ok().map(|g| *g);
    if let Some(cb_slot) = slot {
        if let Some(cb) = cb_slot.func {
            // SAFETY: Foreign caller registered a valid callback pointer and context.
            unsafe {
                cb(cb_slot.ctx as *mut c_void, kind, revision);
            }
        }
    }
}

fn should_use_mock_vault() -> bool {
    if cfg!(test) {
        return true;
    }
    let is_one = |k: &str| {
        std::env::var(k)
            .ok()
            .is_some_and(|v| v.trim() == "1" || v.trim().eq_ignore_ascii_case("true"))
    };
    is_one("TPM_TEST_NO_ACTIVATE") || is_one("TPM_MOCK_VAULT")
}

pub(crate) struct CachedPlanVaultStatus {
    pub(crate) saved: bool,
    pub(crate) masked_suffix: Option<String>,
    pub(crate) ak_masked_suffix: Option<String>,
    pub(crate) error_zh: Option<String>,
}

pub(crate) struct CachedMeteredVaultStatus {
    pub(crate) saved: bool,
    pub(crate) masked_suffix: Option<String>,
    pub(crate) error_zh: Option<String>,
}

/// Cached read-only config metadata & vault-presence snapshot on [`TpmRuntime`] (`D1-P1-03`).
pub(crate) struct RuntimeMetaCache {
    pub(crate) vault_revision: u64,
    pub(crate) files_sig: [Option<(u64, u128)>; 5],
    pub(crate) cfg: ConfigFile,
    pub(crate) appearance: AppearancePreferences,
    pub(crate) agents_file: AgentsFile,
    pub(crate) widget: WidgetFile,
    pub(crate) metered_prefs: MeteredPreferences,
    pub(crate) config_settings: Option<Value>,
    pub(crate) metered_prefs_value: Option<Value>,
    pub(crate) prefs_warning_zh: Option<String>,
    pub(crate) plan_vault: HashMap<String, CachedPlanVaultStatus>,
    pub(crate) metered_vault: HashMap<String, CachedMeteredVaultStatus>,
    pub(crate) first_vault_error: Option<String>,
}

const META_FILE_NAMES: [&str; 5] = [
    "config.json",
    "appearance.json",
    "agents.json",
    "widget.json",
    "metered.json",
];

fn meta_files_sig(data_dir: &std::path::Path) -> [Option<(u64, u128)>; 5] {
    let mut sig = [None; 5];
    for (idx, name) in META_FILE_NAMES.iter().enumerate() {
        sig[idx] = std::fs::metadata(data_dir.join(name)).ok().map(|m| {
            let mtime = m
                .modified()
                .ok()
                .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
                .map(|d| d.as_nanos())
                .unwrap_or(0);
            (m.len(), mtime)
        });
    }
    sig
}

fn is_secret_key(key: &str) -> bool {
    matches!(
        key.trim().to_ascii_lowercase().as_str(),
        "api_key"
            | "apikey"
            | "secret_access_key"
            | "access_key_id"
            | "access_key"
            | "secret_key"
            | "secret"
            | "password"
            | "token"
            | "bearer"
            | "authorization"
            | "private_key"
    )
}

fn strip_secret_like_keys(value: &mut Value) {
    match value {
        Value::Object(map) => {
            map.retain(|k, _| !is_secret_key(k));
            map.values_mut().for_each(strip_secret_like_keys);
        }
        Value::Array(items) => items.iter_mut().for_each(strip_secret_like_keys),
        _ => {}
    }
}

fn sanitized_value<T: tpm_core::__serde::Serialize>(v: &T) -> Option<Value> {
    let mut val = serde_json::to_value(v).ok()?;
    strip_secret_like_keys(&mut val);
    Some(val)
}

fn read_pref_or_warn<T: Default>(
    path: &std::path::Path,
    filename: &str,
    warnings: &mut Vec<String>,
    parse: impl FnOnce(&Value) -> T,
) -> T {
    match read_json_value(path) {
        Ok(Some(v)) => parse(&v),
        Ok(None) => T::default(),
        Err(err) => {
            warnings.push(format!("读取 {filename} 失败：{}", err.to_user_zh()));
            T::default()
        }
    }
}

fn query_plan_vault(
    backend: &dyn SecretBackend,
    provider: &str,
    account_id: &str,
) -> CachedPlanVaultStatus {
    if matches!(provider.trim(), "antigravity" | "codex") {
        return CachedPlanVaultStatus {
            saved: false,
            masked_suffix: None,
            ak_masked_suffix: None,
            error_zh: None,
        };
    }
    let cv = CredentialVault::new(backend);
    match cv.load_plan_credentials(provider, Some(account_id)) {
        Ok(Some(creds)) => {
            let sk = mask_secret_for_display(&creds.secret_access_key);
            let ak = if provider.trim() == "xiaomi_mimo" {
                None
            } else {
                let m = mask_secret_for_display(&creds.access_key_id);
                (!m.is_empty()).then_some(m)
            };
            CachedPlanVaultStatus {
                saved: true,
                masked_suffix: (!sk.is_empty()).then_some(sk),
                ak_masked_suffix: ak,
                error_zh: None,
            }
        }
        Ok(None) => CachedPlanVaultStatus {
            saved: false,
            masked_suffix: None,
            ak_masked_suffix: None,
            error_zh: None,
        },
        Err(err) => CachedPlanVaultStatus {
            saved: false,
            masked_suffix: None,
            ak_masked_suffix: None,
            error_zh: Some(format!("读取凭据库失败：{}", err.to_user_zh())),
        },
    }
}

fn query_metered_vault(backend: &dyn SecretBackend, account_id: &str) -> CachedMeteredVaultStatus {
    let cv = CredentialVault::new(backend);
    match cv.load_metered_secret(account_id, "api_key") {
        Ok(Some(val)) => {
            let m = mask_secret_for_display(&val);
            CachedMeteredVaultStatus {
                saved: true,
                masked_suffix: (!m.is_empty()).then_some(m),
                error_zh: None,
            }
        }
        Ok(None) => CachedMeteredVaultStatus {
            saved: false,
            masked_suffix: None,
            error_zh: None,
        },
        Err(err) => CachedMeteredVaultStatus {
            saved: false,
            masked_suffix: None,
            error_zh: Some(format!("读取凭据库失败：{}", err.to_user_zh())),
        },
    }
}

/// Opaque runtime handle owned by foreign callers and freed via [`crate::tpm_runtime_free`].
pub struct TpmRuntime {
    pub(crate) data_dir: PathBuf,
    pub(crate) revision: Arc<AtomicU64>,
    pub(crate) callback: Arc<Mutex<CallbackSlot>>,
    pub(crate) mailbox: Arc<SharedStateHandle>,
    pub(crate) current_state: Arc<Mutex<Option<Arc<ViewState>>>>,
    pub(crate) collector: Mutex<Option<BackgroundCollector>>,
    pub(crate) pending_alerts: Arc<Mutex<Vec<AlertNotification>>>,
    pub(crate) last_proxy_error: Arc<Mutex<Option<String>>>,
    pub(crate) vault: Arc<dyn SecretBackend + Send + Sync>,
    pub(crate) uses_mock_vault: bool,
    pub(crate) hookup_state: Mutex<HookupSessionStore>,
    pub(crate) last_agent_scan: Mutex<Option<InstallScanSnapshot>>,
    pub(crate) last_agent_updates: Mutex<Option<AgentUpdateCheckReport>>,
    pub(crate) meta_cache: Mutex<Option<Arc<RuntimeMetaCache>>>,
    #[cfg(target_os = "macos")]
    pub(crate) instance_lock: Mutex<Option<tpm_core::sys_mac::instance_posix::PosixInstanceLock>>,
}

impl TpmRuntime {
    pub(crate) fn new(data_dir: PathBuf) -> Self {
        let uses_mock_vault = should_use_mock_vault();
        let vault: Arc<dyn SecretBackend + Send + Sync> = if uses_mock_vault {
            Arc::new(MemorySecretBackend::new())
        } else {
            default_secret_backend_arc()
        };
        Self::with_vault(data_dir, vault, uses_mock_vault)
    }

    #[cfg(test)]
    pub(crate) fn new_for_test(
        data_dir: PathBuf,
        vault: Arc<dyn SecretBackend + Send + Sync>,
    ) -> Self {
        Self::with_vault(data_dir, vault, true)
    }

    fn with_vault(
        data_dir: PathBuf,
        vault: Arc<dyn SecretBackend + Send + Sync>,
        uses_mock_vault: bool,
    ) -> Self {
        Self {
            data_dir,
            revision: Arc::new(AtomicU64::new(1)),
            callback: Arc::new(Mutex::new(CallbackSlot { func: None, ctx: 0 })),
            mailbox: Arc::new(SharedStateHandle::new()),
            current_state: Arc::new(Mutex::new(None)),
            collector: Mutex::new(None),
            pending_alerts: Arc::new(Mutex::new(Vec::new())),
            last_proxy_error: Arc::new(Mutex::new(None)),
            vault,
            uses_mock_vault,
            hookup_state: Mutex::new(HookupSessionStore::default()),
            last_agent_scan: Mutex::new(None),
            last_agent_updates: Mutex::new(None),
            meta_cache: Mutex::new(None),
            #[cfg(target_os = "macos")]
            instance_lock: Mutex::new(None),
        }
    }

    pub(crate) fn invalidate_meta_cache(&self) {
        if let Ok(mut guard) = self.meta_cache.lock() {
            *guard = None;
        }
    }

    pub(crate) fn get_or_build_meta_cache(&self) -> Arc<RuntimeMetaCache> {
        let cur_vault_rev = vault_revision();
        let cur_files_sig = meta_files_sig(&self.data_dir);
        if let Ok(guard) = self.meta_cache.lock() {
            if let Some(ref cached) = *guard {
                if cached.vault_revision == cur_vault_rev && cached.files_sig == cur_files_sig {
                    return Arc::clone(cached);
                }
            }
        }
        let mut prefs_warnings = Vec::new();
        let cfg = read_pref_or_warn(
            &self.data_dir.join("config.json"),
            "config.json",
            &mut prefs_warnings,
            ConfigFile::from_json_tolerant,
        );
        let appearance = read_pref_or_warn(
            &self.data_dir.join("appearance.json"),
            "appearance.json",
            &mut prefs_warnings,
            AppearancePreferences::from_json_tolerant,
        );
        let agents_file = read_pref_or_warn(
            &self.data_dir.join("agents.json"),
            "agents.json",
            &mut prefs_warnings,
            |v| AgentsFile::from_json_with_migration(v).0,
        );
        let widget = read_pref_or_warn(
            &self.data_dir.join("widget.json"),
            "widget.json",
            &mut prefs_warnings,
            WidgetFile::from_json_tolerant,
        );
        let metered_prefs = read_pref_or_warn(
            &self.data_dir.join("metered.json"),
            "metered.json",
            &mut prefs_warnings,
            MeteredPreferences::from_json_tolerant,
        );
        let mut first_vault_error = None;
        let mut plan_vault = HashMap::with_capacity(cfg.settings.accounts.len());
        for acc in &cfg.settings.accounts {
            let st = query_plan_vault(self.vault.as_ref(), &acc.provider, &acc.account_id);
            if first_vault_error.is_none() {
                first_vault_error.clone_from(&st.error_zh);
            }
            plan_vault.insert(acc.account_id.clone(), st);
        }
        let mut metered_vault = HashMap::with_capacity(metered_prefs.accounts.len());
        for acc in &metered_prefs.accounts {
            let st = query_metered_vault(self.vault.as_ref(), &acc.account_id);
            if first_vault_error.is_none() {
                first_vault_error.clone_from(&st.error_zh);
            }
            metered_vault.insert(acc.account_id.clone(), st);
        }
        let config_settings = sanitized_value(&cfg.settings);
        let metered_prefs_value = sanitized_value(&metered_prefs);
        let built = Arc::new(RuntimeMetaCache {
            vault_revision: cur_vault_rev,
            files_sig: cur_files_sig,
            cfg,
            appearance,
            agents_file,
            widget,
            metered_prefs,
            config_settings,
            metered_prefs_value,
            prefs_warning_zh: (!prefs_warnings.is_empty()).then(|| prefs_warnings.join("；")),
            plan_vault,
            metered_vault,
            first_vault_error,
        });
        if let Ok(mut guard) = self.meta_cache.lock() {
            *guard = Some(Arc::clone(&built));
        }
        built
    }

    pub(crate) fn bump_and_notify(&self, kind: u32) -> u64 {
        let next_rev = self
            .revision
            .fetch_add(1, Ordering::AcqRel)
            .saturating_add(1);
        notify_callback(&self.callback, kind, next_rev);
        next_rev
    }

    pub(crate) fn start_collector(&self) -> i32 {
        let Ok(mut guard) = self.collector.lock() else {
            return -1;
        };
        if guard.is_some() {
            return 0;
        }
        let mailbox_cb = Arc::clone(&self.mailbox);
        let state_cb = Arc::clone(&self.current_state);
        let rev_cb = Arc::clone(&self.revision);
        let cb_slot = Arc::clone(&self.callback);
        let alerts_store = Arc::clone(&self.pending_alerts);
        let proxy_err_store = Arc::clone(&self.last_proxy_error);
        let alert_holder: Arc<OnceLock<Arc<AlertMailbox>>> = Arc::new(OnceLock::new());
        let alert_holder_cb = Arc::clone(&alert_holder);
        let wake_sink: WakeSink = Arc::new(move || {
            let Some(next) = mailbox_cb.take_latest() else {
                return;
            };
            let next_proxy_err = next.m3.as_ref().and_then(|m| m.proxy_error.clone());
            let all_errored = !next.accounts.is_empty()
                && next
                    .accounts
                    .iter()
                    .all(|a| a.last_error.is_some() && !a.is_stale);
            if let Ok(mut g) = state_cb.lock() {
                *g = Some(next);
            }
            let proxy_changed = proxy_err_store
                .lock()
                .ok()
                .map(|mut prev| {
                    let changed = *prev != next_proxy_err;
                    *prev = next_proxy_err;
                    changed
                })
                .unwrap_or(false);
            let new_alerts = alert_holder_cb
                .get()
                .map(|m| m.drain_all())
                .unwrap_or_default();
            let has_alerts = !new_alerts.is_empty();
            if has_alerts {
                if let Ok(mut store) = alerts_store.lock() {
                    store.extend(new_alerts);
                    let len = store.len();
                    if len > 16 {
                        store.drain(..(len - 16));
                    }
                }
            }
            let rev = rev_cb.fetch_add(1, Ordering::AcqRel).saturating_add(1);
            let primary_kind = if all_errored {
                TPM_EVENT_REFRESH_FAILED
            } else {
                TPM_EVENT_SNAPSHOT_UPDATED
            };
            notify_callback(&cb_slot, primary_kind, rev);
            if has_alerts {
                notify_callback(&cb_slot, TPM_EVENT_ALERT_TRIGGERED, rev);
            }
            if proxy_changed {
                notify_callback(&cb_slot, TPM_EVENT_PROXY_STATUS_CHANGED, rev);
            }
        });
        let collector = BackgroundCollector::start_with_options(
            self.data_dir.clone(),
            Arc::clone(&self.mailbox),
            CollectorOptions {
                wake_sink,
                theme_probe: Arc::new(|fallback| fallback),
                secret_backend: Arc::clone(&self.vault),
                default_island_show_idle: false,
                system_is_dark: false,
            },
        );
        let _ = alert_holder.set(Arc::clone(&collector.alerts));
        *guard = Some(collector);
        0
    }

    pub(crate) fn stop_collector(&self) {
        let taken = self.collector.lock().ok().and_then(|mut g| g.take());
        if let Some(mut c) = taken {
            c.stop_and_join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::redact_log_text;

    #[test]
    fn redacts_extended_credential_prefixes_and_limits_length() {
        let raw = "AKLT-demo-secret AKTP-demo-secret LTAI5tDemoSecret sk-test tp-test";
        let redacted = redact_log_text(raw);
        assert!(!redacted.contains("AKLT-demo-secret"));
        assert!(!redacted.contains("AKTP-demo-secret"));
        assert!(!redacted.contains("LTAI5tDemoSecret"));
        assert!(!redacted.contains("sk-test"));
        assert!(!redacted.contains("tp-test"));
        assert!(redacted.contains("AKLT<redacted>"));
        assert!(redacted.contains("AKTP<redacted>"));
        assert!(redacted.contains("LTAI<redacted>"));
        let long = redact_log_text(&"a".repeat(900));
        assert_eq!(long.len(), 512);
    }
}
