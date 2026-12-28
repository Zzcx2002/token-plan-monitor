#![forbid(unsafe_code)]

//! Live background collector for `tpm-win`:
//! - Runs off the UI thread, pushing immutable `Arc<ViewState>` snapshots via
//!   `PostMessageW(wake_hwnd, WM_APP_WAKE, 0, 0)` (zero main-thread polling).
//! - Cooperative stop + `JoinHandle::join()` on shutdown (`WM_QUIT`).
//! - Wires `collector_live`: 5-provider polling (`WinHttpTransport` + `WinVaultKeyring`),
//!   14-Agent + Orca strictly read-only detection (`SpiProcessSampler` + `WinDirWatcher`),
//!   `MeteredLedger` reconciliation (honoring `jsonl_dual_write_compat`), lazy loopback
//!   `MeteredLocalProxy` (non-destructive `proxy_error`), and all 8 alert categories.
//! - NEVER started in `--render-bench`, `--m2-telemetry`, `--m3-telemetry`, `agent-hook`, or `--self-check`.

#[cfg(test)]
#[path = "collector_audit_tests.rs"]
mod collector_audit_tests;
#[cfg(test)]
#[path = "collector_cancel_tests.rs"]
mod collector_cancel_tests;
#[path = "collector_perf.rs"]
pub(crate) mod collector_perf;
#[cfg(test)]
#[path = "collector_perf_tests.rs"]
mod collector_perf_tests;

use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use tpm_core::sys_win::dir_watch::WinDirWatcher;
use tpm_core::sys_win::process_spi::SpiProcessSampler;

use self::collector_perf::{OrcaSqliteCache, PersistentLedgerState, DEFAULT_LOCAL_POLL_SECS};
use crate::alerts::{AlertEvaluator, AlertNotification};
use crate::collector_agents::AgentSignalState;
use crate::collector_metered::MeteredAggCache;
use crate::collector_proxy::LazyProxyHandle;
use crate::collector_readers::LocalLogReaderState;
use crate::state::{PlanAccountView, SharedStateHandle};

#[derive(Debug, Clone)]
pub enum CollectorCmd {
    RefreshNow,
    SetHistoryAccountFilter(Option<String>),
    Stop,
}

/// Thread-safe alert mailbox drained by the UI thread on `WM_APP_WAKE`.
#[derive(Default)]
pub struct AlertMailbox {
    queue: Mutex<VecDeque<AlertNotification>>,
}

impl AlertMailbox {
    pub fn push_all(&self, items: Vec<AlertNotification>) {
        if items.is_empty() {
            return;
        }
        if let Ok(mut q) = self.queue.lock() {
            for item in items {
                if let Some(pos) = q.iter().position(|x| x.dedup_key == item.dedup_key) {
                    q.remove(pos);
                }
                while q.len() >= 8 {
                    q.pop_front();
                }
                q.push_back(item);
            }
        }
    }

    pub fn drain_all(&self) -> Vec<AlertNotification> {
        self.queue
            .lock()
            .ok()
            .map(|mut q| q.drain(..).collect())
            .unwrap_or_default()
    }
}

/// Cooperative background worker owning the optional lazy `tokio` runtime + loopback proxy.
pub struct BackgroundCollector {
    tx: Sender<CollectorCmd>,
    stop_flag: Arc<AtomicBool>,
    worker: Option<JoinHandle<()>>,
    pub alerts: Arc<AlertMailbox>,
}

impl BackgroundCollector {
    /// Start the live collector bound to `data_dir`. Call ONLY in live resident mode.
    pub fn start(
        data_dir: PathBuf,
        wake_hwnd_key: usize,
        mailbox: Arc<SharedStateHandle>,
        system_is_dark: bool,
    ) -> Self {
        let (tx, rx) = mpsc::channel();
        let stop_flag = Arc::new(AtomicBool::new(false));
        let stop_bg = Arc::clone(&stop_flag);
        let alerts = Arc::new(AlertMailbox::default());
        let alerts_bg = Arc::clone(&alerts);
        let worker = thread::Builder::new()
            .name("tpm-collector".to_string())
            .spawn(move || {
                collector_loop(
                    data_dir,
                    wake_hwnd_key,
                    mailbox,
                    alerts_bg,
                    rx,
                    stop_bg,
                    system_is_dark,
                );
            })
            .ok();
        Self {
            tx,
            stop_flag,
            worker,
            alerts,
        }
    }

    pub fn trigger_refresh(&self) {
        let _ = self.tx.send(CollectorCmd::RefreshNow);
    }

    pub fn set_history_account_filter(&self, account_id: Option<String>) {
        let _ = self
            .tx
            .send(CollectorCmd::SetHistoryAccountFilter(account_id));
    }

    pub fn stop_and_join(&mut self) {
        self.stop_flag.store(true, Ordering::Release);
        let _ = self.tx.send(CollectorCmd::Stop);
        if let Some(handle) = self.worker.take() {
            let _ = handle.join();
        }
    }
}

impl Drop for BackgroundCollector {
    fn drop(&mut self) {
        self.stop_and_join();
    }
}

pub(crate) type PlanPollSig = (String, String, String, String, String);

pub(crate) struct CycleState {
    pub(crate) reader_state: LocalLogReaderState,
    pub(crate) last_jsonl_fp: Option<String>,
    pub(crate) agg_cache: MeteredAggCache,
    pub(crate) rw_ledger: PersistentLedgerState,
    pub(crate) orca_cache: OrcaSqliteCache,
    pub(crate) agent_signals: AgentSignalState,
    pub(crate) poll_interval: Duration,
    pub(crate) next_plan_poll_at: Option<Instant>,
    pub(crate) cached_plan_sig: Vec<PlanPollSig>,
    pub(crate) cached_plan_accounts: Option<Vec<PlanAccountView>>,
    pub(crate) cached_plan_updated_label: Option<String>,
    pub(crate) cached_metered_balances: std::collections::HashMap<String, rust_decimal::Decimal>,
    pub(crate) last_good_agents_prefs: Option<tpm_core::schema::agents::AgentsFile>,
    pub(crate) last_good_spi_rows: Vec<tpm_core::sys_win::process_spi::SpiProcessRow>,
    pub(crate) selected_history_account: Option<String>,
    pub(crate) cached_account_hashes: std::collections::HashMap<String, String>,
    pub(crate) local_provider_caches: std::collections::HashMap<
        String,
        crate::collector_local_providers::LocalProviderAccountCache,
    >,
    pub(crate) prev_agy_alive: bool,
    pub(crate) last_agy_early_refresh_at: Option<Instant>,
}

impl CycleState {
    pub(crate) fn new(data_dir: &Path) -> Self {
        Self {
            reader_state: LocalLogReaderState::new(data_dir),
            last_jsonl_fp: None,
            agg_cache: MeteredAggCache::new(),
            rw_ledger: PersistentLedgerState::new(),
            orca_cache: OrcaSqliteCache::new(),
            agent_signals: AgentSignalState::new(),
            poll_interval: Duration::from_secs(DEFAULT_LOCAL_POLL_SECS),
            next_plan_poll_at: None,
            cached_plan_sig: Vec::new(),
            cached_plan_accounts: None,
            cached_plan_updated_label: None,
            cached_metered_balances: std::collections::HashMap::new(),
            last_good_agents_prefs: None,
            last_good_spi_rows: Vec::new(),
            selected_history_account: None,
            cached_account_hashes: std::collections::HashMap::new(),
            local_provider_caches: std::collections::HashMap::new(),
            prev_agy_alive: false,
            last_agy_early_refresh_at: None,
        }
    }
}

pub(crate) const AGY_EARLY_REFRESH_COOLDOWN: Duration = Duration::from_secs(60);

/// Pure gate for Antigravity `0 -> >0` launch early refresh (`FR-R10C-05`).
pub(crate) fn should_trigger_agy_early_refresh(
    has_stale_agy: bool,
    prev_alive: bool,
    cur_alive: bool,
    now: Instant,
    last_trigger: Option<Instant>,
) -> bool {
    has_stale_agy
        && !prev_alive
        && cur_alive
        && last_trigger
            .is_none_or(|t| now.saturating_duration_since(t) >= AGY_EARLY_REFRESH_COOLDOWN)
}

pub(crate) fn should_poll_plans(
    force: bool,
    now: Instant,
    next_poll_at: Option<Instant>,
    cached_sig: &[PlanPollSig],
    cur_sig: &[PlanPollSig],
) -> bool {
    force || cached_sig != cur_sig || next_poll_at.is_none_or(|t| now >= t)
}

pub(crate) fn plan_poll_interval(refresh_minutes: u32) -> Duration {
    Duration::from_secs(u64::from(refresh_minutes.max(1)) * 60)
}

fn resolve_live_system_is_dark(fallback: bool) -> bool {
    crate::win32_sys::tray_sys::read_system_apps_use_light_theme()
        .map(|use_light| !use_light)
        .unwrap_or(fallback)
}

fn collector_loop(
    data_dir: PathBuf,
    wake_hwnd_key: usize,
    mailbox: Arc<SharedStateHandle>,
    alerts: Arc<AlertMailbox>,
    rx: Receiver<CollectorCmd>,
    stop_flag: Arc<AtomicBool>,
    system_is_dark: bool,
) {
    let mut evaluator = AlertEvaluator::new();
    let mut spi = SpiProcessSampler::new();
    // Recursive watch covers `data_dir/metered/` without forcing unrelated cold external roots.
    let mut watcher = WinDirWatcher::watch(&data_dir, true, Duration::from_millis(250)).ok();
    let mut proxy_handle: Option<LazyProxyHandle> = None;
    let mut last_proxy_error: Option<String> = None;
    let mut cycle_state = CycleState::new(&data_dir);

    if !stop_flag.load(Ordering::Acquire) {
        run_one_cycle(
            &data_dir,
            wake_hwnd_key,
            &mailbox,
            &alerts,
            &mut evaluator,
            &mut spi,
            &mut watcher,
            &mut proxy_handle,
            &mut last_proxy_error,
            &mut cycle_state,
            resolve_live_system_is_dark(system_is_dark),
            true,
            true,
            &stop_flag,
        );
    }

    while !stop_flag.load(Ordering::Acquire) {
        match rx.recv_timeout(cycle_state.poll_interval) {
            Ok(CollectorCmd::Stop) | Err(RecvTimeoutError::Disconnected) => break,
            Ok(CollectorCmd::SetHistoryAccountFilter(acc_id)) => {
                if stop_flag.load(Ordering::Acquire) {
                    break;
                }
                cycle_state.selected_history_account = acc_id;
                run_one_cycle(
                    &data_dir,
                    wake_hwnd_key,
                    &mailbox,
                    &alerts,
                    &mut evaluator,
                    &mut spi,
                    &mut watcher,
                    &mut proxy_handle,
                    &mut last_proxy_error,
                    &mut cycle_state,
                    resolve_live_system_is_dark(system_is_dark),
                    false,
                    false,
                    &stop_flag,
                );
            }
            Ok(CollectorCmd::RefreshNow) => {
                if stop_flag.load(Ordering::Acquire) {
                    break;
                }
                run_one_cycle(
                    &data_dir,
                    wake_hwnd_key,
                    &mailbox,
                    &alerts,
                    &mut evaluator,
                    &mut spi,
                    &mut watcher,
                    &mut proxy_handle,
                    &mut last_proxy_error,
                    &mut cycle_state,
                    resolve_live_system_is_dark(system_is_dark),
                    true,
                    true,
                    &stop_flag,
                );
            }
            Err(RecvTimeoutError::Timeout) => {
                if stop_flag.load(Ordering::Acquire) {
                    break;
                }
                run_one_cycle(
                    &data_dir,
                    wake_hwnd_key,
                    &mailbox,
                    &alerts,
                    &mut evaluator,
                    &mut spi,
                    &mut watcher,
                    &mut proxy_handle,
                    &mut last_proxy_error,
                    &mut cycle_state,
                    resolve_live_system_is_dark(system_is_dark),
                    true,
                    false,
                    &stop_flag,
                );
            }
        }
    }

    cycle_state.rw_ledger.checkpoint_on_shutdown();
    if let Some(ph) = proxy_handle.take() {
        ph.shutdown();
    }
}

pub(crate) use crate::collector_cycle::run_one_cycle;
