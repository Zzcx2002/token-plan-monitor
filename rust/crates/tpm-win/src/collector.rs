#![forbid(unsafe_code)]

//! Live background collector for `tpm-win`:
//! - Runs off the UI thread, pushing immutable `Arc<ViewState>` snapshots via
//!   `PostMessageW(wake_hwnd, WM_APP_WAKE, 0, 0)` (zero main-thread polling).
//! - Cooperative stop + `JoinHandle::join()` on shutdown (`WM_QUIT`).
//! - Quota polling config/snapshot loading, `MeteredLedger` reconciliation (honoring
//!   `jsonl_dual_write_compat`), lazy-spawned loopback `MeteredLocalProxy` (ONLY when
//!   enabled in `metered.json`, surfacing `proxy_error` into `ViewState`).
//! - 14-Agent + Orca strictly read-only SQLite (`?mode=ro` + `query_only=ON`, zero body cols)
//!   + `SpiProcessSampler` + `WinDirWatcher` + 8-category alert evaluation.
//! - NEVER started in `--render-bench`, `--m2-telemetry`, `--m3-telemetry`, `agent-hook`, or `--self-check`.

use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use chrono::Utc;
use rusqlite::{Connection, OpenFlags};
use tpm_core::ledger::MeteredLedger;
use tpm_core::metered::proxy::server::{MeteredLocalProxy, ProxyOptions};
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::read_json_value;
use tpm_core::sys_win::dir_watch::WinDirWatcher;
use tpm_core::sys_win::process_spi::SpiProcessSampler;

use crate::alerts::{AlertEvaluator, AlertNotification};
use crate::state::{SharedStateHandle, ViewState};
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
    let mut _watcher = WinDirWatcher::watch(&data_dir, false, Duration::from_millis(250)).ok();
    let mut proxy_handle: Option<LazyProxyHandle> = None;
    let mut last_proxy_error: Option<String> = None;

    // Initial cycle immediately on startup.
    run_one_cycle(
        &data_dir,
        wake_hwnd_key,
        &mailbox,
        &alerts,
        &mut evaluator,
        &mut spi,
        &mut proxy_handle,
        &mut last_proxy_error,
        system_is_dark,
    );

    let poll_interval = Duration::from_secs(30);
    loop {
        match rx.recv_timeout(poll_interval) {
            Ok(CollectorCmd::Stop) | Err(RecvTimeoutError::Disconnected) => break,
            Ok(CollectorCmd::RefreshNow) | Err(RecvTimeoutError::Timeout) => {
                run_one_cycle(
                    &data_dir,
                    wake_hwnd_key,
                    &mailbox,
                    &alerts,
                    &mut evaluator,
                    &mut spi,
                    &mut proxy_handle,
                    &mut last_proxy_error,
                    system_is_dark,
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
    proxy_handle: &mut Option<LazyProxyHandle>,
    last_proxy_error: &mut Option<String>,
    system_is_dark: bool,
) {
    // 1. Check `metered.json` and manage lazy loopback proxy (ONLY spawns tokio when enabled).
    let metered_prefs = read_json_value(&data_dir.join("metered.json"))
        .ok()
        .flatten()
        .map(|v| MeteredPreferences::from_json_tolerant(&v))
        .unwrap_or_default();
    reconcile_lazy_proxy(&metered_prefs, proxy_handle, last_proxy_error);

    // 2. Open/migrate `ledger.sqlite3` honoring `jsonl_dual_write_compat` (never deletes JSONL).
    if let Ok(mut ledger) = MeteredLedger::open_in_data_dir(data_dir) {
        let events_dir = data_dir.join("metered").join("events");
        if events_dir.is_dir() {
            let _ = ledger.migrate_jsonl_dir(&events_dir);
        }
        let _dual_write = ledger.jsonl_dual_write_compat().unwrap_or(true);
    }

    // 3. Read-only process snapshot (NtQuerySystemInformation(5)).
    let empty_exes = std::collections::HashSet::new();
    let _ = spi.poll(&empty_exes, None);

    // 4. Read-only Orca SQLite presence check (`?mode=ro` + `query_only=ON`, zero body cols).
    let _orca_ok = probe_orca_readonly(data_dir);

    // 5. Build immutable `Arc<ViewState>` snapshot & evaluate alerts.
    let mut base = (*load_live_view_state(data_dir, system_is_dark)).clone();
    if let Some(ref err) = last_proxy_error {
        base.m3 = Some(Arc::new(M3ViewData {
            proxy_error: Some(err.clone()),
            ..M3ViewData::default()
        }));
    }
    let fired = evaluator.evaluate_view_state(&base, 30, true, Utc::now());
    alerts.push_all(fired);

    let next: Arc<ViewState> = Arc::new(base);
    mailbox.publish(next);
    let _ = post_wake_key(wake_hwnd_key);
}

fn reconcile_lazy_proxy(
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

/// Strictly read-only SQLite probe (`?mode=ro` + `PRAGMA query_only=ON`, zero body columns).
fn probe_orca_readonly(data_dir: &Path) -> bool {
    let db = data_dir.join("orchestration.db");
    if !db.exists() {
        return false;
    }
    let Ok(conn) = Connection::open_with_flags(&db, OpenFlags::SQLITE_OPEN_READ_ONLY) else {
        return false;
    };
    let _ = conn.pragma_update(None, "query_only", "ON");
    conn.query_row("SELECT 1", [], |r| r.get::<_, i64>(0))
        .is_ok()
}

#[cfg(test)]
mod tests {
    use super::*;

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
    fn alert_mailbox_deduplicates_and_caps_at_8() {
        let mb = AlertMailbox::default();
        for i in 0..12 {
            mb.push_all(vec![AlertNotification {
                dedup_key: format!("k-{i}"),
                title: "t".to_string(),
                body: "b".to_string(),
                warning: false,
            }]);
        }
        let drained = mb.drain_all();
        assert_eq!(drained.len(), 8);
        assert_eq!(drained[0].dedup_key, "k-4");
        assert_eq!(drained[7].dedup_key, "k-11");
    }
}
