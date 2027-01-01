#![forbid(unsafe_code)]

//! Non-blocking background operations for Settings:
//! - Async Plan model catalog fetch (`tpm_core::hookup::catalog::fetch_hookup_models` -> `WM_APP_WAKE`)
//! - 60s cached async local agent probe (`SpiProcessSampler` + config markers -> `WM_APP_WAKE`
//!   with monotonic generation guard).

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{SystemTime, UNIX_EPOCH};

use chrono::Utc;
use tpm_core::agent::install_scan::InstallScanSnapshot;
use tpm_core::agent::version_check::AgentUpdateCheckReport;
use tpm_core::hookup::catalog::{
    fetch_hookup_models, load_models_cache, resolve_catalog_endpoint, save_models_cache,
    CatalogFetchOutcome, CatalogFetchRequest,
};
use tpm_core::hookup::catalog_parse::ModelListSource;
use tpm_core::sys_win::winhttp::WinHttpTransport;
use tpm_core::vault::WinVaultKeyring;

use crate::main_window::settings::AgentProbeEntry;
use crate::win32_sys::tray_sys::post_wake_key;

type ModelsMailboxEntry = (u64, CatalogFetchOutcome);
type ProbeMailboxEntry = (
    u64,
    Option<InstallScanSnapshot>,
    HashMap<String, AgentProbeEntry>,
);
type UpdatesMailboxEntry = (u64, AgentUpdateCheckReport);
type ProbeAuthMailboxEntry = (u64, tpm_core::hookup::probe_auth::HookupProbeAuthResponse);

fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

/// Thread-safe result mailbox drained by the UI thread on `WM_APP_WAKE`.
#[derive(Default)]
pub struct SettingsAsyncMailbox {
    probe: Mutex<Option<ProbeMailboxEntry>>,
    models: Mutex<Option<ModelsMailboxEntry>>,
    updates: Mutex<Option<UpdatesMailboxEntry>>,
    probe_auth: Mutex<Option<ProbeAuthMailboxEntry>>,
}

impl SettingsAsyncMailbox {
    pub fn push_probe(
        &self,
        gen: u64,
        snap: Option<InstallScanSnapshot>,
        map: HashMap<String, AgentProbeEntry>,
    ) {
        if let Ok(mut g) = self.probe.lock() {
            if g.as_ref().is_none_or(|(prev, _, _)| gen >= *prev) {
                *g = Some((gen, snap, map));
            }
        }
    }

    pub fn take_probe(&self) -> Option<ProbeMailboxEntry> {
        self.probe.lock().ok().and_then(|mut g| g.take())
    }

    pub fn push_updates(&self, gen: u64, report: AgentUpdateCheckReport) {
        if let Ok(mut g) = self.updates.lock() {
            if g.as_ref().is_none_or(|(prev, _)| gen >= *prev) {
                *g = Some((gen, report));
            }
        }
    }

    pub fn take_updates(&self) -> Option<UpdatesMailboxEntry> {
        self.updates.lock().ok().and_then(|mut g| g.take())
    }

    pub fn push_models(&self, gen: u64, outcome: CatalogFetchOutcome) {
        if let Ok(mut g) = self.models.lock() {
            if g.as_ref().is_none_or(|(prev, _)| gen >= *prev) {
                *g = Some((gen, outcome));
            }
        }
    }

    pub fn take_models(&self) -> Option<ModelsMailboxEntry> {
        self.models.lock().ok().and_then(|mut g| g.take())
    }

    pub fn push_probe_auth(
        &self,
        gen: u64,
        resp: tpm_core::hookup::probe_auth::HookupProbeAuthResponse,
    ) {
        if let Ok(mut g) = self.probe_auth.lock() {
            if g.as_ref().is_none_or(|(prev, _)| gen >= *prev) {
                *g = Some((gen, resp));
            }
        }
    }

    pub fn take_probe_auth(&self) -> Option<ProbeAuthMailboxEntry> {
        self.probe_auth.lock().ok().and_then(|mut g| g.take())
    }
}

/// Apply async catalog fetch result ONLY if generation matches (monotonic guard, `CON-2`).
pub fn apply_models_results(
    st: &mut crate::main_window::settings::SettingsState,
    gen: u64,
    outcome: CatalogFetchOutcome,
) -> bool {
    if gen != st.hookup_models_gen {
        return false;
    }
    st.hookup_models_in_flight = false;
    st.hookup_models_cache_stale = false;
    st.hookup_plan_agreement_required = outcome.plan_agreement_required;
    st.hookup_models_source = outcome.source;
    st.hookup_models_source_badge = outcome.source_badge;
    if !outcome.models.is_empty() {
        if st.hookup_model.trim().is_empty() {
            st.hookup_model = outcome.models[0].id.clone();
        }
        st.hookup_catalog_models = outcome.models;
    } else if outcome.source == ModelListSource::Empty {
        st.hookup_catalog_models.clear();
    }
    st.hookup_feedback = if outcome.notice.is_empty() {
        None
    } else {
        Some((outcome.notice, outcome.is_error))
    };
    true
}

pub fn spawn_fetch_models_async(
    gen: u64,
    req: Box<CatalogFetchRequest>,
    data_dir: Option<PathBuf>,
    wake_hwnd_key: usize,
    mailbox: Arc<SettingsAsyncMailbox>,
) {
    let _ = thread::Builder::new()
        .name("tpm-fetch-models".to_string())
        .spawn(move || {
            let scope = super::hookup_drafts::cache_scope_for(&req.cli_id, &req.api_mode);
            let url_key = resolve_catalog_endpoint(
                &req.base_url,
                &req.provider,
                &req.plan_scope,
                req.running_proxy_port,
            )
            .map(|ep| ep.models_url)
            .unwrap_or_default();
            let now_f = now_secs();
            let cached_ids = data_dir
                .as_deref()
                .and_then(|dir| load_models_cache(dir, &req.provider, scope, &url_key, now_f).ok())
                .map(|s| s.ids)
                .unwrap_or_default();
            let transport = WinHttpTransport::new();
            let vault = WinVaultKeyring::production();
            let outcome = fetch_hookup_models(&req, &transport, &vault, &cached_ids, Utc::now());
            if outcome.source == ModelListSource::LiveOnline
                && !outcome.models.is_empty()
                && !outcome.resolved_url_key.is_empty()
            {
                if let Some(dir) = data_dir.as_deref() {
                    let ids: Vec<String> = outcome.models.iter().map(|m| m.id.clone()).collect();
                    let _ = save_models_cache(
                        dir,
                        &req.provider,
                        scope,
                        &outcome.resolved_url_key,
                        &ids,
                        now_f,
                    );
                }
            }
            mailbox.push_models(gen, outcome);
            let _ = post_wake_key(wake_hwnd_key);
        });
}

/// Probe locally installed/running agents by delegating to `tpm_core::runtime::agent_ops`.
pub fn probe_local_agents_with_snapshot() -> (InstallScanSnapshot, HashMap<String, AgentProbeEntry>)
{
    let snap = tpm_core::runtime::agent_ops::run_scan_installed_agents(None, true);
    let map = snap
        .agents
        .iter()
        .map(|rec| {
            (
                rec.agent_id.clone(),
                AgentProbeEntry {
                    detected: rec.installed || rec.running,
                    channel: rec.detected_channel.clone(),
                },
            )
        })
        .collect();
    (snap, map)
}

#[allow(dead_code)]
pub fn probe_local_agents_snapshot() -> HashMap<String, AgentProbeEntry> {
    probe_local_agents_with_snapshot().1
}

pub fn spawn_agent_probe_async(gen: u64, wake_hwnd_key: usize, mailbox: Arc<SettingsAsyncMailbox>) {
    let _ = thread::Builder::new()
        .name("tpm-agent-probe".to_string())
        .spawn(move || {
            let (snap, map) = probe_local_agents_with_snapshot();
            mailbox.push_probe(gen, Some(snap), map);
            let _ = post_wake_key(wake_hwnd_key);
        });
}

/// Manual-only update check spawned strictly upon explicit user click (`0` startup/idle HTTP).
pub fn spawn_probe_hookup_auth_async(
    gen: u64,
    req: Box<tpm_core::hookup::probe_auth::HookupProbeAuthRequest>,
    wake_hwnd_key: usize,
    mailbox: Arc<SettingsAsyncMailbox>,
) {
    let _ = thread::Builder::new()
        .name("tpm-probe-auth".to_string())
        .spawn(move || {
            let vault = WinVaultKeyring::production();
            let resp = tpm_core::hookup::probe_auth::probe_hookup_auth(&req, &vault);
            mailbox.push_probe_auth(gen, resp);
            let _ = post_wake_key(wake_hwnd_key);
        });
}

pub fn spawn_agent_update_check_async(
    gen: u64,
    installed_versions: HashMap<String, String>,
    force_refresh: bool,
    data_dir: PathBuf,
    wake_hwnd_key: usize,
    mailbox: Arc<SettingsAsyncMailbox>,
) {
    let _ = thread::Builder::new()
        .name("tpm-agent-updates".to_string())
        .spawn(move || {
            let transport = WinHttpTransport::new();
            let report = tpm_core::runtime::agent_ops::run_check_agent_updates(
                &data_dir,
                &installed_versions,
                None,
                force_refresh,
                &transport,
                now_secs(),
            );
            mailbox.push_updates(gen, report);
            let _ = post_wake_key(wake_hwnd_key);
        });
}

#[cfg(test)]
mod tests {
    use super::*;
    use tpm_core::hookup::catalog_parse::CatalogModelEntry;

    #[test]
    fn apply_models_results_updates_badge_and_clears_in_flight() {
        let mut st = crate::main_window::settings::SettingsState {
            hookup_models_gen: 3,
            hookup_models_in_flight: true,
            ..Default::default()
        };
        let ok = CatalogFetchOutcome {
            models: vec![CatalogModelEntry {
                id: "ark-code-latest".to_string(),
                label: "ark-code-latest".to_string(),
                lightweight: false,
                multiplier: Some(1.5),
            }],
            source: ModelListSource::LiveOnline,
            source_badge: "实时查询",
            resolved_url_key: "https://ark.cn-beijing.volces.com/api/coding/v3/models".to_string(),
            notice: "已获取 1 个最新可用模型。".to_string(),
            is_error: false,
            plan_agreement_required: false,
        };
        assert!(!apply_models_results(&mut st, 2, ok.clone()));
        assert!(st.hookup_models_in_flight);
        assert!(apply_models_results(&mut st, 3, ok));
        assert!(!st.hookup_models_in_flight);
        assert_eq!(st.hookup_models_source_badge, "实时查询");
        assert_eq!(st.hookup_catalog_models.len(), 1);
    }
}
