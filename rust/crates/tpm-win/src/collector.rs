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
#[path = "collector_perf.rs"]
pub(crate) mod collector_perf;
#[cfg(test)]
#[path = "collector_perf_tests.rs"]
mod collector_perf_tests;

use std::collections::{HashSet, VecDeque};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use chrono::Utc;
use tpm_core::ledger::compute_events_dir_fingerprint;
use tpm_core::schema::agents::AgentsFile;
use tpm_core::schema::config::ConfigFile;
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::read_json_value;
use tpm_core::sys_win::dir_watch::WinDirWatcher;
use tpm_core::sys_win::process_spi::SpiProcessSampler;
use tpm_core::sys_win::winhttp::WinHttpTransport;
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

use self::collector_perf::{
    disabled_quota_account_ids, log_err_display, resolve_local_poll_interval, OrcaSqliteCache,
    PersistentLedgerState, ANTIGRAVITY_EXES, DEFAULT_LOCAL_POLL_SECS,
};
use crate::alerts::{AlertEvaluator, AlertNotification, AlertPolicy};
use crate::collector_agents::{build_candidate_exes, sync_and_collect_agents, AgentSignalState};
use crate::collector_live::{load_plan_history_for_account, poll_plan_account_with_spi_rows};
use crate::collector_metered::{
    fetch_metered_balances, load_metered_aggregates_cached, MeteredAggCache,
};
use crate::collector_proxy::{reconcile_lazy_proxy, LazyProxyHandle};
use crate::collector_readers::LocalLogReaderState;
use crate::state::{PlanAccountView, SharedStateHandle};
use crate::state_load::load_live_view_state;
use crate::state_m3::M3ViewData;
use crate::win32_sys::tray_sys::post_wake_key;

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
                    system_is_dark,
                );
            })
            .ok();
        Self { tx, worker, alerts }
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

pub(crate) struct CycleState {
    reader_state: LocalLogReaderState,
    last_jsonl_fp: Option<String>,
    agg_cache: MeteredAggCache,
    rw_ledger: PersistentLedgerState,
    orca_cache: OrcaSqliteCache,
    agent_signals: AgentSignalState,
    poll_interval: Duration,
    next_plan_poll_at: Option<Instant>,
    cached_plan_sig: Vec<(String, String, String)>,
    cached_plan_accounts: Option<Vec<PlanAccountView>>,
    cached_plan_updated_label: Option<String>,
    selected_history_account: Option<String>,
    cached_account_hashes: std::collections::HashMap<String, String>,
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
            selected_history_account: None,
            cached_account_hashes: std::collections::HashMap::new(),
        }
    }
}

pub(crate) fn should_poll_plans(
    force: bool,
    now: Instant,
    next_poll_at: Option<Instant>,
    cached_sig: &[(String, String, String)],
    cur_sig: &[(String, String, String)],
) -> bool {
    force || cached_sig != cur_sig || next_poll_at.is_none_or(|t| now >= t)
}

pub(crate) fn plan_poll_interval(refresh_minutes: u32) -> Duration {
    Duration::from_secs(u64::from(refresh_minutes.max(1)) * 60)
}

fn collector_loop(
    data_dir: PathBuf,
    wake_hwnd_key: usize,
    mailbox: Arc<SharedStateHandle>,
    alerts: Arc<AlertMailbox>,
    rx: Receiver<CollectorCmd>,
    system_is_dark: bool,
) {
    let mut evaluator = AlertEvaluator::new();
    let mut spi = SpiProcessSampler::new();
    // Recursive watch covers `data_dir/metered/` without forcing unrelated cold external roots.
    let mut watcher = WinDirWatcher::watch(&data_dir, true, Duration::from_millis(250)).ok();
    let mut proxy_handle: Option<LazyProxyHandle> = None;
    let mut last_proxy_error: Option<String> = None;
    let mut cycle_state = CycleState::new(&data_dir);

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
        system_is_dark,
        true,
        true,
    );

    loop {
        match rx.recv_timeout(cycle_state.poll_interval) {
            Ok(CollectorCmd::Stop) | Err(RecvTimeoutError::Disconnected) => break,
            Ok(CollectorCmd::SetHistoryAccountFilter(acc_id)) => {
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
                    system_is_dark,
                    false,
                    false,
                );
            }
            Ok(CollectorCmd::RefreshNow) => {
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
                    system_is_dark,
                    true,
                    true,
                );
            }
            Err(RecvTimeoutError::Timeout) => {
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
                    system_is_dark,
                    true,
                    false,
                );
            }
        }
    }

    cycle_state.rw_ledger.checkpoint_on_shutdown();
    if let Some(ph) = proxy_handle.take() {
        ph.shutdown();
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn run_one_cycle(
    data_dir: &Path,
    wake_hwnd_key: usize,
    mailbox: &SharedStateHandle,
    alerts: &AlertMailbox,
    evaluator: &mut AlertEvaluator,
    spi: &mut SpiProcessSampler,
    watcher: &mut Option<WinDirWatcher>,
    proxy_handle: &mut Option<LazyProxyHandle>,
    last_proxy_error: &mut Option<String>,
    cycle_state: &mut CycleState,
    system_is_dark: bool,
    allow_live_credentials: bool,
    force_plan_poll: bool,
) {
    let now = Utc::now();
    let cfg = read_json_value(&data_dir.join("config.json"))
        .ok()
        .flatten()
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    let agents_file = read_json_value(&data_dir.join("agents.json"))
        .ok()
        .flatten()
        .map(|v| AgentsFile::from_json_with_migration(&v).0)
        .unwrap_or_default();
    let metered_prefs = read_json_value(&data_dir.join("metered.json"))
        .ok()
        .flatten()
        .map(|v| MeteredPreferences::from_json_tolerant(&v))
        .unwrap_or_default();

    let now_inst = Instant::now();
    // Drain `data_dir` recursive watcher; external log roots have their own recursive watchers.
    let _dir_dirty = watcher
        .as_mut()
        .is_some_and(|w| w.poll_dirty().unwrap_or(false));
    let force_scan = force_plan_poll;
    cycle_state.poll_interval = resolve_local_poll_interval(&cfg);

    // 1. Lazy loopback proxy (ONLY spawns tokio when enabled in `metered.json`).
    reconcile_lazy_proxy(data_dir, &metered_prefs, proxy_handle, last_proxy_error);

    // 2. Reuse persistent RW `ledger.sqlite3`, verify persisted DB fingerprint,
    //    then incrementally poll passive local agent token-log readers (hot/cold tiered).
    let mut invalidate_ledger = false;
    if let Some(ledger) = cycle_state.rw_ledger.ensure_open(data_dir) {
        let mut writes = 0u64;
        let events_dir = data_dir.join("metered").join("events");
        if events_dir.is_dir() {
            let cur_fp = compute_events_dir_fingerprint(&events_dir).ok();
            let db_fp = ledger.imported_jsonl_fingerprint().ok().flatten();
            let unchanged = cur_fp.is_some() && cur_fp == db_fp;
            if unchanged {
                cycle_state.last_jsonl_fp = cur_fp;
            } else {
                match ledger.migrate_jsonl_dir(&events_dir) {
                    Ok(rep) => {
                        cycle_state.last_jsonl_fp = cur_fp;
                        writes = writes.saturating_add(rep.lines_read as u64);
                    }
                    Err(err) => {
                        log_err_display("collector", "migrate_jsonl_dir failed", &err);
                        cycle_state.last_jsonl_fp = None;
                        invalidate_ledger = true;
                    }
                }
            }
        }
        if allow_live_credentials && !invalidate_ledger {
            let proxy_ports: Vec<u16> = proxy_handle
                .as_ref()
                .map(|h| vec![h.port])
                .unwrap_or_default();
            let out = cycle_state.reader_state.poll_and_persist_cached(
                data_dir,
                &metered_prefs.log_reader,
                ledger,
                &proxy_ports,
                now,
                &mut cycle_state.orca_cache,
                force_scan,
                now_inst,
            );
            writes = writes.saturating_add(out.events_written as u64);
            if out.ledger_error {
                invalidate_ledger = true;
            }
            if let Some(fp) = out.new_events_fingerprint {
                cycle_state.last_jsonl_fp = Some(fp);
            }
        }
        if invalidate_ledger {
            cycle_state.rw_ledger.invalidate();
        } else {
            cycle_state.rw_ledger.record_writes(writes);
            cycle_state.rw_ledger.maybe_checkpoint_passive(now_inst);
        }
    }

    // 3. Single shared `SpiProcessSampler::poll` for both agents and Antigravity discovery.
    let enabled_sig: Vec<(String, String, String)> = cfg
        .settings
        .accounts
        .iter()
        .filter(|a| a.enabled)
        .map(|a| (a.account_id.clone(), a.provider.clone(), a.region.clone()))
        .collect();
    let do_plan_poll = allow_live_credentials
        && !cfg.settings.accounts.is_empty()
        && should_poll_plans(
            force_plan_poll,
            now_inst,
            cycle_state.next_plan_poll_at,
            &cycle_state.cached_plan_sig,
            &enabled_sig,
        );
    let need_agy_spi = do_plan_poll
        && cfg
            .settings
            .accounts
            .iter()
            .any(|a| a.enabled && a.provider == "antigravity");
    let mut combined_targets: HashSet<String> = if agents_file.agents.enabled {
        build_candidate_exes(&agents_file.agents)
    } else {
        HashSet::new()
    };
    if need_agy_spi {
        for exe in ANTIGRAVITY_EXES {
            combined_targets.insert((*exe).to_string());
        }
    }
    let spi_rows = if combined_targets.is_empty() {
        Vec::new()
    } else {
        spi.poll(&combined_targets, Some(std::process::id()))
            .unwrap_or_default()
    };

    // 4. Base live ViewState + real 5-provider quota polling via WinHTTP + WinVaultKeyring.
    let mut base = (*load_live_view_state(data_dir, system_is_dark)).clone();
    let threshold = f64::from(cfg.settings.alert.threshold_percent);
    if allow_live_credentials && !cfg.settings.accounts.is_empty() {
        if do_plan_poll {
            let vault = CredentialVault::new(WinVaultKeyring::production());
            let load_cred = |provider: &str, account_id: &str| {
                vault
                    .load_plan_credentials(provider, Some(account_id))
                    .ok()
                    .flatten()
                    .and_then(|c| {
                        tpm_core::providers::models::Credentials::new(
                            &c.access_key_id,
                            &c.secret_access_key,
                        )
                        .ok()
                    })
            };
            let mut polled_accounts = Vec::new();
            for acc in cfg.settings.accounts.iter().filter(|a| a.enabled) {
                let transport = WinHttpTransport::new();
                polled_accounts.push(poll_plan_account_with_spi_rows(
                    data_dir,
                    acc,
                    threshold,
                    transport,
                    &load_cred,
                    Some(&spi_rows),
                    now,
                ));
            }
            let updated_label = now.format("%H:%M").to_string();
            cycle_state.cached_plan_accounts = Some(polled_accounts.clone());
            cycle_state.cached_plan_updated_label = Some(updated_label.clone());
            cycle_state.cached_plan_sig = enabled_sig;
            cycle_state.next_plan_poll_at =
                Some(now_inst + plan_poll_interval(cfg.settings.refresh_minutes));
            base.accounts = polled_accounts;
            base.updated_label = updated_label;
        } else if let Some(cached) = cycle_state.cached_plan_accounts.as_ref() {
            base.accounts = cached.clone();
            if let Some(ref lbl) = cycle_state.cached_plan_updated_label {
                base.updated_label = lbl.clone();
            }
        }
    }

    // 5. Real 14-Agent + Orca strictly read-only detection reusing shared SPI rows & Orca cache.
    let agent_bundle = sync_and_collect_agents(
        data_dir,
        &agents_file.agents,
        &spi_rows,
        &mut cycle_state.orca_cache,
        &mut cycle_state.agent_signals,
        &mut base,
        now,
    );

    // 5. Real metered aggregate read-only stats + history + budget alerts.
    let retention_days = crate::collector_retention::load_retention_days(data_dir);
    let _ = crate::collector_retention::prune_history_by_retention(data_dir, retention_days, now);
    let mut account_hashes = cycle_state.cached_account_hashes.clone();
    if allow_live_credentials {
        account_hashes.clear();
        let vault = CredentialVault::new(WinVaultKeyring::production());
        for acc in cfg.settings.accounts.iter().filter(|a| a.enabled) {
            let creds = vault
                .load_plan_credentials(&acc.provider, Some(&acc.account_id))
                .ok()
                .flatten()
                .and_then(|c| {
                    tpm_core::providers::models::Credentials::new(
                        &c.access_key_id,
                        &c.secret_access_key,
                    )
                    .ok()
                });
            if let Some(h) =
                crate::collector_history_io::quota_account_hash(&acc.provider, creds.as_ref())
            {
                account_hashes.insert(acc.account_id.clone(), h);
            }
        }
        cycle_state.cached_account_hashes = account_hashes.clone();
    }
    if let Some(ref sel) = cycle_state.selected_history_account {
        let still_enabled = cfg
            .settings
            .accounts
            .iter()
            .any(|a| a.enabled && a.account_id == *sel);
        if !still_enabled {
            cycle_state.selected_history_account = None;
        }
    }
    let mut m3 = M3ViewData {
        agent_groups: agent_bundle.overview_groups,
        agent_summary_text: agent_bundle.summary_pill_text,
        agent_summary_tone: agent_bundle.summary_pill_tone,
        history: load_plan_history_for_account(
            data_dir,
            &cfg,
            &account_hashes,
            cycle_state.selected_history_account.as_deref(),
        ),
        ..M3ViewData::default()
    };
    let mut metered_alerts = Vec::new();
    let metered_balances = if allow_live_credentials && !metered_prefs.accounts.is_empty() {
        let transport = WinHttpTransport::new();
        fetch_metered_balances(&metered_prefs, &transport, now)
    } else {
        std::collections::HashMap::new()
    };
    if let Some(agg) = load_metered_aggregates_cached(
        data_dir,
        &metered_prefs,
        &metered_balances,
        now,
        &mut cycle_state.agg_cache,
    ) {
        base.metered = agg.summary;
        m3.metered_models = agg.models;
        m3.token_stats = agg.token_stats;
        m3.history.metered_points = agg.metered_points;
        m3.history.metered_points_by_account = agg.metered_points_by_account;
        m3.history.metered_account_options = agg.metered_account_options;
        m3.history.currency_symbol = base.metered.currency_symbol.clone();
        if metered_prefs.alert_enabled {
            metered_alerts = evaluator.evaluate_metered(&agg.budget_inputs, now);
        }
    }

    // Non-destructive `proxy_error` merge: NEVER wipes `m3` data!
    if let Some(ref err) = last_proxy_error {
        m3.proxy_error = Some(err.clone());
    }
    base.m3 = Some(Arc::new(m3));

    // 6. Evaluate quota + agent alerts alongside metered budget alerts (all 8 categories).
    let policy = AlertPolicy {
        quota_enabled: cfg.settings.alert.enabled,
        notify_on_reset: cfg.settings.alert.notify_on_reset,
        agent_enabled: agents_file.agents.enabled,
        notify_on_complete: agents_file.agents.notify_on_complete,
        notify_on_approval: agents_file.agents.notify_on_approval,
        notify_subagent_complete: agents_file.agents.notify_on_subagent_complete,
        agent_cooldown_secs: u64::from(agents_file.agents.notify_cooldown_seconds),
    };
    let disabled_quota = disabled_quota_account_ids(&cfg);
    let mut fired =
        evaluator.evaluate_view_state_with_disabled(&base, policy, &disabled_quota, now);
    fired.extend(metered_alerts);
    alerts.push_all(fired);

    mailbox.publish(Arc::new(base));
    let _ = post_wake_key(wake_hwnd_key);
}
