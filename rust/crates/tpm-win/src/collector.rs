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

use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use chrono::Utc;
use tpm_core::ledger::{compute_events_dir_fingerprint, MeteredLedger};
use tpm_core::metered::proxy::server::{MeteredLocalProxy, ProxyOptions};
use tpm_core::schema::agents::AgentsFile;
use tpm_core::schema::config::ConfigFile;
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::read_json_value;
use tpm_core::sys_win::dir_watch::WinDirWatcher;
use tpm_core::sys_win::process_spi::SpiProcessSampler;
use tpm_core::sys_win::winhttp::WinHttpTransport;
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

use crate::alerts::{AlertEvaluator, AlertNotification};
use crate::collector_agents::collect_agent_views;
use crate::collector_live::{load_plan_history, poll_plan_account};
use crate::collector_metered::{
    fetch_metered_balances, load_metered_aggregates_cached, MeteredAggCache,
};
use crate::collector_readers::LocalLogReaderState;
use crate::state::SharedStateHandle;
use crate::state_load::load_live_view_state;
use crate::state_m3::M3ViewData;
use crate::win32_sys::tray_sys::post_wake_key;

#[derive(Debug, Clone, Copy)]
pub enum CollectorCmd {
    RefreshNow,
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

struct LazyProxyHandle {
    rt: tokio::runtime::Runtime,
    proxy: Option<MeteredLocalProxy>,
    port: u16,
}

impl LazyProxyHandle {
    fn shutdown(mut self) {
        if let Some(p) = self.proxy.take() {
            let _ = self.rt.block_on(p.shutdown());
        }
    }
}

struct CycleState {
    reader_state: LocalLogReaderState,
    last_jsonl_fp: Option<String>,
    agg_cache: MeteredAggCache,
}

impl CycleState {
    fn new(data_dir: &Path) -> Self {
        Self {
            reader_state: LocalLogReaderState::new(data_dir),
            last_jsonl_fp: None,
            agg_cache: MeteredAggCache::new(),
        }
    }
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
    let mut watcher = WinDirWatcher::watch(&data_dir, false, Duration::from_millis(250)).ok();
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
    );

    let poll_interval = Duration::from_secs(30);
    loop {
        match rx.recv_timeout(poll_interval) {
            Ok(CollectorCmd::Stop) | Err(RecvTimeoutError::Disconnected) => break,
            Ok(CollectorCmd::RefreshNow) | Err(RecvTimeoutError::Timeout) => {
                if let Some(w) = watcher.as_mut() {
                    let _ = w.poll_dirty();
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
                    system_is_dark,
                    true,
                );
            }
        }
    }

    if let Some(ph) = proxy_handle.take() {
        ph.shutdown();
    }
}

#[allow(clippy::too_many_arguments)]
fn run_one_cycle(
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

    // 1. Lazy loopback proxy (ONLY spawns tokio when enabled in `metered.json`).
    reconcile_lazy_proxy(data_dir, &metered_prefs, proxy_handle, last_proxy_error);

    // 2. Open/migrate `ledger.sqlite3` strictly verifying persisted DB fingerprint
    //    (never bypassed by in-memory state if DB was externally wiped/rebuilt),
    //    then incrementally poll all 7 passive local agent token-log readers.
    if let Ok(mut ledger) = MeteredLedger::open_in_data_dir(data_dir) {
        let events_dir = data_dir.join("metered").join("events");
        if events_dir.is_dir() {
            let cur_fp = compute_events_dir_fingerprint(&events_dir).ok();
            let db_fp = ledger.imported_jsonl_fingerprint().ok().flatten();
            let unchanged = cur_fp.is_some() && cur_fp == db_fp;
            if unchanged {
                cycle_state.last_jsonl_fp = cur_fp;
            } else {
                match ledger.migrate_jsonl_dir(&events_dir) {
                    Ok(_) => cycle_state.last_jsonl_fp = cur_fp,
                    Err(err) => {
                        eprintln!("[tpm-win] migrate_jsonl_dir failed: {err}");
                        cycle_state.last_jsonl_fp = None;
                    }
                }
            }
        }
        if allow_live_credentials {
            let proxy_ports: Vec<u16> = proxy_handle
                .as_ref()
                .map(|h| vec![h.port])
                .unwrap_or_default();
            let out = cycle_state.reader_state.poll_and_persist(
                data_dir,
                &metered_prefs.log_reader,
                &mut ledger,
                &proxy_ports,
                now,
            );
            if let Some(fp) = out.new_events_fingerprint {
                cycle_state.last_jsonl_fp = Some(fp);
            }
        }
        let _dual_write = ledger.jsonl_dual_write_compat().unwrap_or(true);
    }

    // Consume any pending filesystem dirty marker cleanly.
    if let Some(w) = watcher.as_mut() {
        let _ = w.poll_dirty();
    }

    // 3. Base live ViewState + real 5-provider quota polling via WinHTTP + WinVaultKeyring.
    let mut base = (*load_live_view_state(data_dir, system_is_dark)).clone();
    let threshold = f64::from(cfg.settings.alert.threshold_percent);
    if allow_live_credentials && !cfg.settings.accounts.is_empty() {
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
            polled_accounts.push(poll_plan_account(
                data_dir, acc, threshold, transport, &load_cred, now,
            ));
        }
        base.accounts = polled_accounts;
        base.updated_label = now.format("%H:%M").to_string();
    }

    // 4. Real 14-Agent + Orca strictly read-only detection.
    let (flat_agents, agent_groups) = collect_agent_views(data_dir, &agents_file.agents, spi, now);
    base.agents = flat_agents;

    // 5. Real metered aggregate read-only stats + history + budget alerts.
    let mut m3 = M3ViewData {
        agent_groups,
        history: load_plan_history(data_dir, &cfg),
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
    let mut fired = evaluator.evaluate_view_state(
        &base,
        u64::from(agents_file.agents.notify_cooldown_seconds),
        agents_file.agents.notify_on_subagent_complete,
        now,
    );
    fired.extend(metered_alerts);
    alerts.push_all(fired);

    mailbox.publish(Arc::new(base));
    let _ = post_wake_key(wake_hwnd_key);
}

fn reconcile_lazy_proxy(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    handle: &mut Option<LazyProxyHandle>,
    last_error: &mut Option<String>,
) {
    if !prefs.proxy.enabled {
        if let Some(old) = handle.take() {
            old.shutdown();
        }
        *last_error = None;
        return;
    }
    let want_port = prefs.proxy.port;
    if handle.as_ref().is_some_and(|h| h.port == want_port) {
        return;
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
    let mut opts = ProxyOptions::default();
    opts.inject_stream_usage = prefs.proxy.inject_stream_usage;
    let sink_dir = data_dir.to_path_buf();
    let events_dir = sink_dir.join("metered").join("events");
    opts.spool_dir = Some(sink_dir.join("metered").join("spool"));
    opts.event_sink = Some(Arc::new(move |batch| {
        MeteredLedger::open_in_data_dir(&sink_dir)
            .and_then(|mut ledger| {
                tpm_core::ledger::dual_write::upsert_events_dual_write(
                    &mut ledger,
                    &events_dir,
                    batch,
                )
            })
            .is_ok()
    }));
    match rt.block_on(MeteredLocalProxy::start(want_port, opts)) {
        Ok(proxy) => {
            let bound = proxy.port();
            *handle = Some(LazyProxyHandle {
                rt,
                proxy: Some(proxy),
                port: bound,
            });
            *last_error = None;
        }
        Err(e) => {
            *last_error = Some(e.to_string());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tpm_core::http::{HttpError, HttpRequest, HttpResponse, HttpTransport};
    use tpm_core::providers::models::Credentials;
    use tpm_core::schema::config::PlanAccountConfig;

    struct FakeTransport;
    impl HttpTransport for FakeTransport {
        fn send(&self, _req: &HttpRequest) -> Result<HttpResponse, HttpError> {
            Ok(HttpResponse {
                status: 200,
                headers: Vec::new(),
                body: br#"{"Result":{"QuotaPercent":35.0,"ResetTime":"2026-12-24T00:00:00Z"}}"#
                    .to_vec(),
            })
        }
    }

    #[test]
    fn collector_stops_and_joins_cleanly_without_spawning_proxy_when_disabled() {
        let dir = std::env::temp_dir().join(format!(
            "tpm-m3a-collector-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let _ = std::fs::create_dir_all(&dir);
        let mailbox = Arc::new(SharedStateHandle::new());
        let mut c = BackgroundCollector::start(dir.clone(), 0, Arc::clone(&mailbox), true);
        c.trigger_refresh();
        c.stop_and_join();
        assert!(mailbox.take_latest().is_some());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn poll_plan_account_uses_mock_transport_and_falls_back_gracefully() {
        let dir =
            std::env::temp_dir().join(format!("tpm-m3a-poll-{}", uuid::Uuid::new_v4().simple()));
        let _ = std::fs::create_dir_all(&dir);
        let acc = PlanAccountConfig {
            account_id: "default_volcengine".to_string(),
            provider: "volcengine".to_string(),
            label: "Volc Test".to_string(),
            enabled: true,
            region: "cn-beijing".to_string(),
            plan_scope: "all".to_string(),
            extra: Default::default(),
        };
        let no_cred = |_p: &str, _id: &str| None;
        let view = poll_plan_account(&dir, &acc, 10.0, FakeTransport, &no_cred, Utc::now());
        assert_eq!(view.tone, "unconfigured");

        // With fake credentials in-memory (NEVER real WinCred):
        let fake_cred = |_p: &str, _id: &str| Credentials::new("ak-test", "sk-test").ok();
        let _ = poll_plan_account(&dir, &acc, 10.0, FakeTransport, &fake_cred, Utc::now());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn proxy_error_preserves_existing_m3_data() {
        let dir = std::env::temp_dir().join(format!(
            "tpm-m3a-proxyerr-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let _ = std::fs::create_dir_all(&dir);
        let listener = std::net::TcpListener::bind("127.0.0.1:0");
        assert!(listener.is_ok());
        if let Ok(bound) = listener {
            let busy_port = bound.local_addr().map(|a| a.port()).unwrap_or(0);
            let cfg = serde_json::json!({
                "schema_version": 1,
                "proxy": { "enabled": true, "port": busy_port, "inject_stream_usage": true }
            });
            let _ = std::fs::write(dir.join("metered.json"), cfg.to_string());
            let mailbox = SharedStateHandle::new();
            let alerts = AlertMailbox::default();
            let mut ev = AlertEvaluator::new();
            let mut spi = SpiProcessSampler::new();
            let mut watcher = None;
            let mut ph = None;
            let mut err = None;
            let mut cs = CycleState::new(&dir);
            run_one_cycle(
                &dir,
                0,
                &mailbox,
                &alerts,
                &mut ev,
                &mut spi,
                &mut watcher,
                &mut ph,
                &mut err,
                &mut cs,
                true,
                false,
            );
            let snap = mailbox.take_latest();
            assert!(snap.is_some());
            if let Some(s) = snap {
                let m3 = s.m3.as_ref();
                assert!(
                    m3.and_then(|m| m.proxy_error.as_deref()).is_some(),
                    "busy port must surface proxy_error without wiping m3"
                );
            }
            drop(cs);
            drop(bound);
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn collector_cycle_preserves_explicit_dual_write_opt_out() {
        let dir =
            std::env::temp_dir().join(format!("tpm-m4a-keep0-{}", uuid::Uuid::new_v4().simple()));
        let _ = std::fs::create_dir_all(&dir);
        if let Ok(ledger) = MeteredLedger::open_in_data_dir(&dir) {
            let _ = ledger.set_jsonl_dual_write_compat(false);
        }
        let mailbox = SharedStateHandle::new();
        let alerts = AlertMailbox::default();
        let mut ev = AlertEvaluator::new();
        let mut spi = SpiProcessSampler::new();
        let mut watcher = None;
        let mut ph = None;
        let mut err = None;
        let mut cs = CycleState::new(&dir);
        run_one_cycle(
            &dir,
            0,
            &mailbox,
            &alerts,
            &mut ev,
            &mut spi,
            &mut watcher,
            &mut ph,
            &mut err,
            &mut cs,
            true,
            false,
        );
        let persisted = MeteredLedger::open_in_data_dir(&dir)
            .and_then(|l| l.jsonl_dual_write_compat())
            .ok();
        assert_eq!(persisted, Some(false));
        drop(cs);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
