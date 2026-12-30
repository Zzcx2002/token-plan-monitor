#![forbid(unsafe_code)]

//! Shared OS-agnostic runtime, collector, state, and alert engine (`#![forbid(unsafe_code)]`).
//!
//! Platform-specific seams are injected via [`WakeSink`], [`ThemeProbe`], [`LogSink`],
//! [`ProcessSampler`], [`DataDirWatcher`], and [`crate::vault::SecretBackend`].
//! View structs NEVER derive `serde::Serialize` here; JSON DTO serialization stays
//! strictly isolated in `tpm-ffi` to protect the `release-win <= 5.85 MiB` budget.

pub mod agent_ops;
pub mod alerts;
pub mod collector;
pub mod collector_agent_signals;
pub mod collector_agents;
pub mod collector_cycle;
pub mod collector_history_io;
pub mod collector_live;
#[cfg(test)]
mod collector_live_tests;
pub mod collector_local_providers;
pub mod collector_metered;
pub mod collector_metered_agg;
pub mod collector_metered_balance;
pub mod collector_metered_dashboard;
pub mod collector_orca_agents;
pub mod collector_orca_remote;
pub mod collector_plan_view;
pub mod collector_proxy;
pub mod collector_readers;
pub mod collector_retention;
#[cfg(test)]
mod collector_tests;
pub mod export_helper;
pub mod plan_projection;
pub mod proc_platform;
pub mod state;
pub mod state_dashboard;
pub mod state_load;
pub mod state_m3;
pub mod str_kit;

use std::fmt::Display;
use std::fs;
use std::path::Path;
use std::sync::{Arc, RwLock};
use std::time::Duration;

use serde_json::json;

use crate::error::{CoreError, CoreResult};
use crate::paths::dir_is_writable;
use crate::schema::config::ConfigFile;
use crate::schema::{read_json_value, write_schema_json};
use crate::vault::SecretBackend;

/// Platform default for `agents.island_show_idle` (`D-34`: `true` on Windows, `false` on macOS).
pub const DEFAULT_ISLAND_SHOW_IDLE: bool = cfg!(windows);

/// Notification callback fired after a background cycle publishes a new `ViewState` snapshot.
pub type WakeSink = Arc<dyn Fn() + Send + Sync>;

/// Probe returning effective OS dark mode given a cached fallback boolean.
pub type ThemeProbe = Arc<dyn Fn(bool) -> bool + Send + Sync>;

/// Structured log severity accepted by [`LogSink`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LogLevel {
    Info,
    Warn,
    Error,
}

/// Platform-agnostic logging sink decoupled from `tpm-win::logging`.
pub trait LogSink: Send + Sync {
    fn log(&self, level: LogLevel, component: &str, msg: &str);

    fn log_warn_rate_limited(&self, component: &str, key: &str, min_interval: Duration, msg: &str) {
        let _ = (key, min_interval);
        self.log(LogLevel::Warn, component, msg);
    }
}

/// Silent default sink used when no host logger is installed.
pub struct NoopLogSink;

impl LogSink for NoopLogSink {
    fn log(&self, _level: LogLevel, _component: &str, _msg: &str) {}
}

static LOG_SINK: RwLock<Option<Arc<dyn LogSink>>> = RwLock::new(None);

/// Install or replace the global runtime [`LogSink`].
pub fn install_log_sink(sink: Arc<dyn LogSink>) {
    let mut guard = LOG_SINK.write().unwrap_or_else(|e| e.into_inner());
    *guard = Some(sink);
}

#[allow(dead_code)]
pub(crate) fn runtime_log_info(component: &str, msg: &str) {
    if let Some(sink) = LOG_SINK.read().unwrap_or_else(|e| e.into_inner()).as_ref() {
        sink.log(LogLevel::Info, component, msg);
    }
}

pub(crate) fn runtime_log_warn(component: &str, msg: &str) {
    if let Some(sink) = LOG_SINK.read().unwrap_or_else(|e| e.into_inner()).as_ref() {
        sink.log(LogLevel::Warn, component, msg);
    }
}

pub(crate) fn runtime_log_error(component: &str, msg: &str) {
    if let Some(sink) = LOG_SINK.read().unwrap_or_else(|e| e.into_inner()).as_ref() {
        sink.log(LogLevel::Error, component, msg);
    }
}

pub(crate) fn runtime_log_warn_rate_limited(
    component: &str,
    key: &str,
    min_interval: Duration,
    msg: &str,
) {
    if let Some(sink) = LOG_SINK.read().unwrap_or_else(|e| e.into_inner()).as_ref() {
        sink.log_warn_rate_limited(component, key, min_interval, msg);
    }
}

#[inline(never)]
pub(crate) fn log_err_display(component: &str, op: &str, err: &dyn Display) {
    runtime_log_error(component, &format!("{op}: {err}"));
}

#[allow(dead_code)]
#[inline(never)]
pub(crate) fn log_warn_display(component: &str, op: &str, err: &dyn Display) {
    runtime_log_warn(component, &format!("{op}: {err}"));
}

/// Host options passed to [`collector::BackgroundCollector::start_with_options`].
pub struct CollectorOptions {
    pub wake_sink: WakeSink,
    pub theme_probe: ThemeProbe,
    pub secret_backend: Arc<dyn SecretBackend + Send + Sync>,
    pub default_island_show_idle: bool,
    pub system_is_dark: bool,
}

/// Thread-safe in-memory [`SecretBackend`] used in tests and mock-vault sessions.
#[derive(Default)]
pub struct MemorySecretBackend {
    entries: RwLock<std::collections::BTreeMap<String, String>>,
}

impl MemorySecretBackend {
    pub fn new() -> Self {
        Self::default()
    }
}

impl SecretBackend for MemorySecretBackend {
    fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
        Ok(self
            .entries
            .read()
            .unwrap_or_else(|e| e.into_inner())
            .get(username)
            .cloned())
    }

    fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
        self.entries
            .write()
            .unwrap_or_else(|e| e.into_inner())
            .insert(username.to_string(), secret.to_string());
        Ok(())
    }

    fn delete_password(&self, username: &str) -> CoreResult<bool> {
        Ok(self
            .entries
            .write()
            .unwrap_or_else(|e| e.into_inner())
            .remove(username)
            .is_some())
    }
}

/// Wrap the platform default production [`SecretBackend`] inside an `Arc`.
#[cfg(any(windows, target_os = "macos"))]
pub fn default_secret_backend_arc() -> Arc<dyn SecretBackend + Send + Sync> {
    Arc::new(crate::vault::default_secret_backend())
}

/// Fallback backend for unsupported platforms (pure in-memory, zero plaintext files).
#[cfg(not(any(windows, target_os = "macos")))]
pub fn default_secret_backend_arc() -> Arc<dyn SecretBackend + Send + Sync> {
    Arc::new(MemorySecretBackend::new())
}

/// Shared zero-GUI core self-check reused by `tpm-win` and `tpm-ffi`.
/// When `custom_vault` is provided, the probe runs strictly against it and never touches
/// the OS keychain / Windows Credential Manager.
pub fn self_check_core(
    data_dir: &Path,
    skip_vault: bool,
    custom_vault: Option<&dyn SecretBackend>,
) -> CoreResult<serde_json::Value> {
    let mut vault_ok = false;
    let mut dual_write_compat = true;

    if !dir_is_writable(data_dir) {
        return Err(CoreError::Validation(format!(
            "data_dir is not writable: {}",
            data_dir.display()
        )));
    }

    let conn = rusqlite::Connection::open_in_memory()?;
    let probe: i64 = conn.query_row("SELECT 1", [], |r| r.get(0))?;
    if probe != 1 {
        return Err(CoreError::Validation(
            "sqlite3 in-memory probe failed".to_string(),
        ));
    }

    let ledger_path = data_dir.join("metered").join("ledger.sqlite3");
    if ledger_path.is_file() {
        if let Ok(lconn) = rusqlite::Connection::open_with_flags(
            &ledger_path,
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY | rusqlite::OpenFlags::SQLITE_OPEN_NO_MUTEX,
        ) {
            if let Ok(val) = lconn.query_row(
                "SELECT value FROM schema_meta WHERE key = 'jsonl_dual_write_compat'",
                [],
                |r| r.get::<_, String>(0),
            ) {
                dual_write_compat = val != "0";
            }
        }
    }

    let tmp =
        std::env::temp_dir().join(format!("tpm-self-check-{}", uuid::Uuid::new_v4().simple()));
    fs::create_dir_all(&tmp)?;
    let cfg_path = tmp.join("config.json");
    let cfg = ConfigFile::default();
    write_schema_json(&cfg_path, &cfg, true)?;
    let loaded = read_json_value(&cfg_path)?
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    let _ = fs::remove_dir_all(&tmp);
    if loaded != cfg {
        return Err(CoreError::Validation(
            "config JSON roundtrip mismatch".to_string(),
        ));
    }

    if !skip_vault {
        if let Some(vault) = custom_vault {
            let key = "__tpm_self_check_probe__";
            let token = format!("self-check-{}", uuid::Uuid::new_v4().simple());
            vault.set_password(key, &token)?;
            let got = vault.get_password(key);
            let _ = vault.delete_password(key);
            if got?.as_deref() != Some(token.as_str()) {
                return Err(CoreError::Vault(
                    "self-check mock vault readback mismatch".to_string(),
                ));
            }
            vault_ok = true;
        } else {
            #[cfg(any(windows, target_os = "macos"))]
            {
                crate::vault::run_self_check_probe()?;
                vault_ok = true;
            }
        }
    }

    Ok(json!({
        "ok": true,
        "version": env!("CARGO_PKG_VERSION"),
        "data_dir": data_dir.display().to_string(),
        "vault_ok": vault_ok,
        "vault_skipped": skip_vault,
        "dual_write_compat": dual_write_compat,
    }))
}
