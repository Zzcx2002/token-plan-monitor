#![forbid(unsafe_code)]

//! Non-blocking background operations for Settings:
//! - Async `/models` catalog fetch (`WinHttpTransport` -> `WM_APP_WAKE`)
//! - 60s cached async local agent probe (`SpiProcessSampler` + config markers -> `WM_APP_WAKE`
//!   with monotonic generation guard).

use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;

use serde_json::Value;
use tpm_core::agent::AGENT_CATALOG;
use tpm_core::http::{HttpRequest, HttpTransport};
use tpm_core::sys_win::process_spi::SpiProcessSampler;
use tpm_core::sys_win::winhttp::WinHttpTransport;

use crate::main_window::settings::AgentProbeEntry;
use crate::win32_sys::tray_sys::post_wake_key;

const CONNECTIVITY_WAKE_SENTINEL: u64 = u64::MAX;

type ModelsMailboxEntry = (u64, Result<Vec<String>, String>);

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

    pub fn push_models(&self, gen: u64, res: Result<Vec<String>, String>) {
        if let Ok(mut g) = self.models.lock() {
            if g.as_ref().is_none_or(|(prev, _)| gen >= *prev) {
                *g = Some((gen, res));
            }
        }
    }

    pub fn take_models(&self) -> Option<ModelsMailboxEntry> {
        if let Some(entry) = self.models.lock().ok().and_then(|mut g| g.take()) {
            return Some(entry);
        }
        if super::connectivity::global_connectivity_mailbox().has_pending() {
            return Some((CONNECTIVITY_WAKE_SENTINEL, Ok(Vec::new())));
        }
        None
    }
}

/// Apply async `/models` result ONLY if generation matches (monotonic guard, `F-30`).
/// Also drains pending connectivity-test results without requiring edits outside `settings/**`.
pub fn apply_models_results(
    st: &mut crate::main_window::settings::SettingsState,
    gen: u64,
    res: Result<Vec<String>, String>,
) -> bool {
    let conn_dirty = super::connectivity::drain_connectivity_results(st);
    if gen == CONNECTIVITY_WAKE_SENTINEL {
        return conn_dirty;
    }
    if gen != st.hookup_models_gen {
        return conn_dirty;
    }
    match res {
        Ok(ids) if !ids.is_empty() => {
            if st.hookup_model.trim().is_empty() {
                st.hookup_model = ids[0].clone();
            }
            let n = ids.len();
            st.hookup_fetched_models = ids;
            st.hookup_feedback = Some((format!("已获取 {n} 个可用模型。"), false));
        }
        Ok(_) => {
            st.hookup_feedback = Some(("接口未返回模型列表。".to_string(), false));
        }
        Err(e) => {
            st.hookup_feedback = Some((e, true));
        }
    }
    true
}

/// Build `{base_url}/models` URL cleanly without duplicating `/models`.
pub fn build_models_url(base_url: &str) -> String {
    let trimmed = base_url.trim().trim_end_matches('/');
    if trimmed.ends_with("/models") {
        trimmed.to_string()
    } else {
        format!("{trimmed}/models")
    }
}

/// Fetch and parse model IDs via any [`HttpTransport`] (pure & unit-testable with MockTransport).
pub fn fetch_models_via_transport<T: HttpTransport>(
    base_url: &str,
    api_key: &str,
    transport: &T,
) -> Result<Vec<String>, String> {
    let trimmed = base_url.trim();
    if trimmed.is_empty() {
        return Err("Base URL 不能为空".to_string());
    }
    let url = build_models_url(trimmed);
    let mut req = HttpRequest::get(url)
        .with_header("Accept", "application/json")
        .with_timeouts(5_000, 8_000)
        .with_max_response_bytes(2 * 1024 * 1024);
    let key = api_key.trim();
    if !key.is_empty() {
        req = req
            .with_header("Authorization", format!("Bearer {key}"))
            .with_header("x-api-key", key.to_string());
    }
    let resp = transport
        .send(&req)
        .map_err(|e| format!("拉取模型列表失败：{e}"))?;
    if !(200..300).contains(&resp.status) {
        return Err(format!("模型接口返回 HTTP {}", resp.status));
    }
    let body: Value =
        serde_json::from_slice(&resp.body).map_err(|e| format!("模型响应 JSON 无效：{e}"))?;
    let mut ids = Vec::new();
    for key_name in ["data", "models"] {
        if let Some(arr) = body.get(key_name).and_then(Value::as_array) {
            for item in arr {
                if let Some(id) = item
                    .get("id")
                    .or_else(|| item.get("name"))
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                {
                    if !ids.iter().any(|x| x == id) {
                        ids.push(id.to_string());
                    }
                }
            }
        }
    }
    Ok(ids)
}

pub fn spawn_fetch_models_async(
    gen: u64,
    base_url: String,
    api_key: String,
    wake_hwnd_key: usize,
    mailbox: Arc<SettingsAsyncMailbox>,
) {
    let _ = thread::Builder::new()
        .name("tpm-fetch-models".to_string())
        .spawn(move || {
            let transport = WinHttpTransport::new();
            let res = fetch_models_via_transport(&base_url, &api_key, &transport);
            mailbox.push_models(gen, res);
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
    for entry in AGENT_CATALOG {
        let proc_hit = entry.process_names.iter().any(|n| {
            let low = n.to_ascii_lowercase();
            running.contains(&low) || running.contains(&format!("{low}.exe"))
        });
        let (file_hit, channel) = match (entry.agent_id, home.as_ref()) {
            ("claude_code", Some(h)) => {
                let hooked = crate::main_window::settings::security::has_tpm_claude_hook(
                    &h.join(".claude").join("settings.json"),
                );
                (hooked, if hooked { "Hook" } else { "进程" })
            }
            ("codex", Some(h)) => (h.join(".codex").join("config.toml").is_file(), "JSONL"),
            ("antigravity", Some(h)) => {
                let hooked = super::security::has_tpm_antigravity_hook(
                    &h.join(".gemini").join("config").join("hooks.json"),
                );
                (hooked, if hooked { "Hook" } else { "进程" })
            }
            ("opencode", Some(h)) => (h.join(".opencode").exists(), "SQLite"),
            ("hermes", Some(h)) => {
                let cfg_path = super::hookup_probe::resolve_hermes_config_path_env(h);
                let exists =
                    cfg_path.parent().is_some_and(|p| p.exists()) || h.join(".hermes").exists();
                (exists, "SQLite")
            }
            ("openclaw", Some(h)) => (h.join(".openclaw").exists(), "JSONL"),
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
    use tpm_core::http::{HttpError, HttpResponse};

    struct MockModelsTransport {
        status: u16,
        body: Vec<u8>,
    }

    impl HttpTransport for MockModelsTransport {
        fn send(&self, _req: &HttpRequest) -> Result<HttpResponse, HttpError> {
            Ok(HttpResponse {
                status: self.status,
                headers: Vec::new(),
                body: self.body.clone(),
            })
        }
    }

    #[test]
    fn fetch_models_parses_openai_and_errors_cleanly() -> Result<(), String> {
        let ok = MockModelsTransport {
            status: 200,
            body: br#"{"data":[{"id":"gpt-5"},{"id":"claude-sonnet-4-6"},{"id":"gpt-5"}]}"#
                .to_vec(),
        };
        let ids = fetch_models_via_transport("https://api.openai.com/v1", "sk-test", &ok)?;
        assert_eq!(
            ids,
            vec!["gpt-5".to_string(), "claude-sonnet-4-6".to_string()]
        );

        let err = MockModelsTransport {
            status: 401,
            body: b"{}".to_vec(),
        };
        assert!(fetch_models_via_transport("https://api.openai.com/v1", "bad", &err).is_err());
        Ok(())
    }
}
