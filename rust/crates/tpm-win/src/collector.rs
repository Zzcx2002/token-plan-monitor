#![forbid(unsafe_code)]

//! Thin Windows adapter delegating background collection to `tpm_core::runtime::collector`.
//! Binds Win32 wake (`PostMessageW`), system theme probe, `WinVaultKeyring`, and `logging`.

use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use tpm_core::runtime::{install_log_sink, CollectorOptions, LogLevel, LogSink};

pub use tpm_core::runtime::collector::AlertMailbox;
#[cfg(test)]
pub use tpm_core::runtime::collector::{
    should_trigger_agy_early_refresh, CycleState, AGY_EARLY_REFRESH_COOLDOWN,
};

/// Windows [`LogSink`] forwarding runtime logs to `crate::logging`.
pub struct WinLogSink;

impl LogSink for WinLogSink {
    fn log(&self, level: LogLevel, component: &str, msg: &str) {
        match level {
            LogLevel::Info => crate::logging::log_info(component, msg),
            LogLevel::Warn => crate::logging::log_warn(component, msg),
            LogLevel::Error => crate::logging::log_error(component, msg),
        }
    }

    fn log_warn_rate_limited(&self, component: &str, key: &str, min_interval: Duration, msg: &str) {
        crate::logging::log_warn_rate_limited(component, key, min_interval, msg);
    }
}

/// Install `WinLogSink` as the global `tpm_core::runtime` log sink.
pub fn install_win_log_sink() {
    install_log_sink(Arc::new(WinLogSink));
}

/// Cooperative Windows background collector wrapping `tpm_core::runtime::collector::BackgroundCollector`.
pub struct BackgroundCollector {
    inner: tpm_core::runtime::collector::BackgroundCollector,
    pub alerts: Arc<AlertMailbox>,
}

impl BackgroundCollector {
    /// Start the live collector bound to `data_dir` and `wake_hwnd_key`.
    pub fn start(
        data_dir: PathBuf,
        wake_hwnd_key: usize,
        mailbox: Arc<crate::state::SharedStateHandle>,
        system_is_dark: bool,
    ) -> Self {
        install_win_log_sink();
        let wake_sink: tpm_core::runtime::WakeSink = Arc::new(move || {
            let _ = crate::win32_sys::tray_sys::post_wake_key(wake_hwnd_key);
        });
        let theme_probe: tpm_core::runtime::ThemeProbe = Arc::new(|fallback| {
            crate::win32_sys::tray_sys::read_system_apps_use_light_theme()
                .map(|use_light| !use_light)
                .unwrap_or(fallback)
        });
        let inner = tpm_core::runtime::collector::BackgroundCollector::start_with_options(
            data_dir,
            mailbox,
            CollectorOptions {
                wake_sink,
                theme_probe,
                secret_backend: tpm_core::runtime::default_secret_backend_arc(),
                default_island_show_idle: true, // Windows D-34
                system_is_dark,
            },
        );
        let alerts = Arc::clone(&inner.alerts);
        Self { inner, alerts }
    }

    pub fn trigger_refresh(&self) {
        self.inner.trigger_refresh();
    }

    pub fn set_history_account_filter(&self, account_id: Option<String>) {
        self.inner.set_history_account_filter(account_id);
    }

    pub fn stop_and_join(&mut self) {
        self.inner.stop_and_join();
    }
}

/// Test adapter preserving the exact Windows 14-arg `run_one_cycle` signature
/// used by `gate_r10c_tests.rs` (zero diff to non-whitelisted tests).
#[cfg(test)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn run_one_cycle(
    data_dir: &std::path::Path,
    wake_hwnd_key: usize,
    mailbox: &crate::state::SharedStateHandle,
    alerts: &AlertMailbox,
    evaluator: &mut crate::alerts::AlertEvaluator,
    spi: &mut tpm_core::sys_win::process_spi::SpiProcessSampler,
    watcher: &mut Option<tpm_core::sys_win::dir_watch::WinDirWatcher>,
    proxy_handle: &mut Option<tpm_core::runtime::collector_proxy::LazyProxyHandle>,
    last_proxy_error: &mut Option<String>,
    cycle_state: &mut CycleState,
    system_is_dark: bool,
    allow_live_credentials: bool,
    force_plan_poll: bool,
    stop_flag: &std::sync::atomic::AtomicBool,
) {
    let wake_sink: tpm_core::runtime::WakeSink = Arc::new(move || {
        let _ = crate::win32_sys::tray_sys::post_wake_key(wake_hwnd_key);
    });
    let vault = tpm_core::runtime::MemorySecretBackend::new();
    tpm_core::runtime::collector_cycle::run_one_cycle_with_ctx(
        &mut tpm_core::runtime::collector_cycle::CycleCtx {
            data_dir,
            wake_sink: &wake_sink,
            mailbox,
            alerts,
            evaluator,
            spi,
            watcher,
            proxy_handle,
            last_proxy_error,
            cycle_state,
            secret_backend: &vault,
            default_island_show_idle: true,
            system_is_dark,
            allow_live_credentials,
            force_plan_poll,
            stop_flag,
        },
    );
}
