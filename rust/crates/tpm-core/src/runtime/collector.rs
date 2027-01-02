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

use crate::runtime::alerts::{AlertEvaluator, AlertNotification};
use crate::runtime::collector_agents::AgentSignalState;
use crate::runtime::collector_metered::MeteredAggCache;
use crate::runtime::collector_proxy::LazyProxyHandle;
use crate::runtime::collector_readers::LocalLogReaderState;
use crate::runtime::proc_platform::{
    watch_data_dir, DataDirWatcher, PlatformProcessSampler, ProcessRow,
};
use crate::runtime::state::{PlanAccountView, SharedStateHandle};
use crate::runtime::{default_secret_backend_arc, CollectorOptions, ThemeProbe, WakeSink};
use crate::vault::SecretBackend;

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
    /// Start the live collector bound to `data_dir` using injected platform hooks.
    pub fn start_with_options(
        data_dir: PathBuf,
        mailbox: Arc<SharedStateHandle>,
        opts: CollectorOptions,
    ) -> Self {
        let (tx, rx) = mpsc::channel();
        let stop_flag = Arc::new(AtomicBool::new(false));
        let stop_bg = Arc::clone(&stop_flag);
        let alerts = Arc::new(AlertMailbox::default());
        let alerts_bg = Arc::clone(&alerts);
        let worker = thread::Builder::new()
            .name("tpm-collector".to_string())
            .spawn(move || {
                collector_loop(data_dir, mailbox, alerts_bg, rx, stop_bg, opts);
            })
            .ok();
        Self {
            tx,
            stop_flag,
            worker,
            alerts,
        }
    }

    /// Start the live collector with default platform backend and no-op wake/theme hooks.
    pub fn start(data_dir: PathBuf, mailbox: Arc<SharedStateHandle>, system_is_dark: bool) -> Self {
        Self::start_with_options(
            data_dir,
            mailbox,
            CollectorOptions {
                wake_sink: Arc::new(|| {}),
                theme_probe: Arc::new(|fallback| fallback),
                secret_backend: default_secret_backend_arc(),
                default_island_show_idle: crate::runtime::DEFAULT_ISLAND_SHOW_IDLE,
                system_is_dark,
            },
        )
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

use self::collector_perf::{OrcaSqliteCache, PersistentLedgerState, DEFAULT_LOCAL_POLL_SECS};

pub type PlanPollSig = (String, String, String, String, String);

pub struct CycleState {
    pub reader_state: LocalLogReaderState,
    pub last_jsonl_fp: Option<String>,
    pub agg_cache: MeteredAggCache,
    pub rw_ledger: PersistentLedgerState,
    pub orca_cache: OrcaSqliteCache,
    pub agent_signals: AgentSignalState,
    pub poll_interval: Duration,
    pub next_plan_poll_at: Option<Instant>,
    pub cached_plan_sig: Vec<PlanPollSig>,
    pub cached_plan_accounts: Option<Vec<PlanAccountView>>,
    pub cached_plan_updated_label: Option<String>,
    pub cached_metered_balances: std::collections::HashMap<String, rust_decimal::Decimal>,
    pub last_good_agents_prefs: Option<crate::schema::agents::AgentsFile>,
    pub last_good_spi_rows: Vec<ProcessRow>,
    pub selected_history_account: Option<String>,
    pub cached_account_hashes: std::collections::HashMap<String, String>,
    /// `(account_id, provider) -> (vault_revision, config_digest, hash)` cache (`D1-P1-04`).
    pub cached_account_hash_meta:
        std::collections::HashMap<(String, String), (u64, u64, Option<String>)>,
    pub local_provider_caches: std::collections::HashMap<
        String,
        crate::runtime::collector_local_providers::LocalProviderAccountCache,
    >,
    pub prev_agy_alive: bool,
    pub last_agy_early_refresh_at: Option<Instant>,
}

impl CycleState {
    pub fn new(data_dir: &Path) -> Self {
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
            cached_account_hash_meta: std::collections::HashMap::new(),
            local_provider_caches: std::collections::HashMap::new(),
            prev_agy_alive: false,
            last_agy_early_refresh_at: None,
        }
    }
}

pub const AGY_EARLY_REFRESH_COOLDOWN: Duration = Duration::from_secs(60);

/// Pure gate for Antigravity `0 -> >0` launch early refresh (`FR-R10C-05`).
pub fn should_trigger_agy_early_refresh(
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

pub fn should_poll_plans(
    force: bool,
    now: Instant,
    next_poll_at: Option<Instant>,
    cached_sig: &[PlanPollSig],
    cur_sig: &[PlanPollSig],
) -> bool {
    force || cached_sig != cur_sig || next_poll_at.is_none_or(|t| now >= t)
}

pub fn plan_poll_interval(refresh_minutes: u32) -> Duration {
    Duration::from_secs(u64::from(refresh_minutes.max(1)) * 60)
}

fn collector_loop(
    data_dir: PathBuf,
    mailbox: Arc<SharedStateHandle>,
    alerts: Arc<AlertMailbox>,
    rx: Receiver<CollectorCmd>,
    stop_flag: Arc<AtomicBool>,
    opts: CollectorOptions,
) {
    let mut evaluator = AlertEvaluator::new();
    let mut spi = PlatformProcessSampler::new();
    let mut watcher: DataDirWatcher = watch_data_dir(&data_dir);
    let mut proxy_handle: Option<LazyProxyHandle> = None;
    let mut last_proxy_error: Option<String> = None;
    let mut cycle_state = CycleState::new(&data_dir);
    let theme_probe: &ThemeProbe = &opts.theme_probe;
    let wake_sink: &WakeSink = &opts.wake_sink;
    let secret_backend: &dyn SecretBackend = opts.secret_backend.as_ref();
    let default_idle = opts.default_island_show_idle;
    let fallback_dark = opts.system_is_dark;

    if !stop_flag.load(Ordering::Acquire) {
        run_one_cycle(
            &data_dir,
            wake_sink,
            &mailbox,
            &alerts,
            &mut evaluator,
            &mut spi,
            &mut watcher,
            &mut proxy_handle,
            &mut last_proxy_error,
            &mut cycle_state,
            secret_backend,
            default_idle,
            (theme_probe)(fallback_dark),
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
                    wake_sink,
                    &mailbox,
                    &alerts,
                    &mut evaluator,
                    &mut spi,
                    &mut watcher,
                    &mut proxy_handle,
                    &mut last_proxy_error,
                    &mut cycle_state,
                    secret_backend,
                    default_idle,
                    (theme_probe)(fallback_dark),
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
                    wake_sink,
                    &mailbox,
                    &alerts,
                    &mut evaluator,
                    &mut spi,
                    &mut watcher,
                    &mut proxy_handle,
                    &mut last_proxy_error,
                    &mut cycle_state,
                    secret_backend,
                    default_idle,
                    (theme_probe)(fallback_dark),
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
                    wake_sink,
                    &mailbox,
                    &alerts,
                    &mut evaluator,
                    &mut spi,
                    &mut watcher,
                    &mut proxy_handle,
                    &mut last_proxy_error,
                    &mut cycle_state,
                    secret_backend,
                    default_idle,
                    (theme_probe)(fallback_dark),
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

pub use crate::runtime::collector_cycle::{run_one_cycle, run_one_cycle_with_ctx, CycleCtx};
