#![forbid(unsafe_code)]

//! Non-blocking background operations for Settings:
//! - Async Plan model catalog fetch (`tpm_core::hookup::catalog::fetch_hookup_models` -> `WM_APP_WAKE`)
//! - 60s cached async local agent probe (`SpiProcessSampler` + config markers -> `WM_APP_WAKE`
//!   with monotonic generation guard).

use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{SystemTime, UNIX_EPOCH};

use chrono::Utc;
use tpm_core::agent::AGENT_CATALOG;
use tpm_core::hookup::catalog::{
    fetch_hookup_models, load_models_cache, resolve_catalog_endpoint, save_models_cache,
    CatalogFetchOutcome, CatalogFetchRequest,
};
use tpm_core::hookup::catalog_parse::ModelListSource;
use tpm_core::sys_win::process_spi::SpiProcessSampler;
use tpm_core::sys_win::winhttp::WinHttpTransport;
use tpm_core::vault::WinVaultKeyring;

use crate::main_window::settings::AgentProbeEntry;
use crate::win32_sys::tray_sys::post_wake_key;

type ModelsMailboxEntry = (u64, CatalogFetchOutcome);

fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

/// Thread-safe result mailbox drained by the UI thread on `WM_APP_WAKE`.
#[derive(Default)]
pub struct SettingsAsyncMailbox {
    probe: Mutex<Option<(u64, HashMap<String, AgentProbeEntry>)>>,
    models: Mutex<Option<ModelsMailboxEntry>>,
}

impl SettingsAsyncMailbox {
    pub fn push_probe(&self, gen: u64, map: HashMap<String, AgentProbeEntry>) {
        if let Ok(mut g) = self.probe.lock() {
            if g.as_ref().is_none_or(|(prev, _)| gen >= *prev) {
                *g = Some((gen, map));
            }
        }
    }

    pub fn take_probe(&self) -> Option<(u64, HashMap<String, AgentProbeEntry>)> {
        self.probe.lock().ok().and_then(|mut g| g.take())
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

/// Probe locally running processes & known CLI marker files for all 14 catalog agents.
pub fn probe_local_agents_snapshot() -> HashMap<String, AgentProbeEntry> {
    let mut out = HashMap::new();
    let mut spi = SpiProcessSampler::new();
    let mut targets = HashSet::new();
    for entry in AGENT_CATALOG {
        for &n in entry.process_names {
            let low = n.to_ascii_lowercase();
            targets.insert(low.clone());
            if !low.ends_with(".exe") {
                targets.insert(format!("{low}.exe"));
            }
        }
    }
    let running: HashSet<String> = spi
        .poll(&targets, Some(std::process::id()))
        .unwrap_or_default()
        .into_iter()
        .map(|r| r.image_name.to_ascii_lowercase())
        .collect();
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from);
    let hookup_env = super::hookup_paths::HookupEnv::from_process();
    for entry in AGENT_CATALOG {
        let proc_hit = entry.process_names.iter().any(|n| {
            let low = n.to_ascii_lowercase();
            running.contains(&low) || running.contains(&format!("{low}.exe"))
        });
        let (file_hit, channel) = match (entry.agent_id, home.as_ref()) {
            ("claude_code", Some(h)) => {
                let hooked = crate::main_window::settings::security::has_tpm_claude_hook(
                    &hookup_env.claude_settings_path(h),
                );
                (hooked, if hooked { "Hook" } else { "进程" })
            }
            ("codex", Some(h)) => (hookup_env.codex_config_path(h).is_file(), "JSONL"),
            ("antigravity", Some(h)) => {
                let hooked = super::security::has_tpm_antigravity_hook(
                    &h.join(".gemini").join("config").join("hooks.json"),
                );
                (hooked, if hooked { "Hook" } else { "进程" })
            }
            ("opencode", Some(h)) => {
                let oc_cfg = hookup_env.opencode_config_path(h);
                let hit = oc_cfg.parent().is_some_and(std::path::Path::exists)
                    || hookup_env.opencode_db_path(h).exists();
                (hit, "SQLite")
            }
            ("hermes", Some(h)) => {
                let cfg_path = hookup_env.hermes_config_path(h);
                let exists = cfg_path.parent().is_some_and(std::path::Path::exists)
                    || h.join(".hermes").exists();
                (exists, "SQLite")
            }
            ("openclaw", Some(h)) => (hookup_env.is_cli_installed("openclaw", h), "JSONL"),
            _ => (false, "进程"),
        };
        out.insert(
            entry.agent_id.to_string(),
            AgentProbeEntry {
                detected: proc_hit || file_hit,
                channel: channel.to_string(),
            },
        );
    }
    out
}

pub fn spawn_agent_probe_async(gen: u64, wake_hwnd_key: usize, mailbox: Arc<SettingsAsyncMailbox>) {
    let _ = thread::Builder::new()
        .name("tpm-agent-probe".to_string())
        .spawn(move || {
            let map = probe_local_agents_snapshot();
            mailbox.push_probe(gen, map);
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
