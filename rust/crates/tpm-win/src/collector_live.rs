#![forbid(unsafe_code)]

//! Live 5-provider quota polling (`HttpTransport` + atomic snapshot/history persistence)
//! and plan history cycle loader. Metered exact-`Decimal` aggregation lives in `collector_metered.rs`.

use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use serde_json::Value;
use tpm_core::atomic_io::atomic_write_bytes;
use tpm_core::http::HttpTransport;
use tpm_core::providers::antigravity::{
    parse_csrf_and_ports_from_args, AntigravityClient, LocalServerEndpoint, ServerDiscovery,
};
use tpm_core::providers::bailian_client::BailianClient;
use tpm_core::providers::codex::{CodexClient, CodexRpcSource};
use tpm_core::providers::mimo::XiaomiMiMoClient;
use tpm_core::providers::models::{
    Credentials, ProviderErrorDetail, ProviderResult, UsageSnapshot,
};
use tpm_core::providers::volcengine::VolcengineClient;
use tpm_core::schema::config::{ConfigFile, PlanAccountConfig};
use tpm_core::schema::read_json_value;
use tpm_core::sys_win::process_spi::SpiProcessSampler;

use crate::state::{PlanAccountView, WindowQuotaView};
use crate::state_m3::{HistoryCycle, HistorySample, HistoryViewData};

pub fn poll_plan_account<T, F>(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    threshold_pct: f64,
    transport: T,
    load_cred: &F,
    now: DateTime<Utc>,
) -> PlanAccountView
where
    T: HttpTransport,
    F: Fn(&str, &str) -> Option<Credentials>,
{
    let name = if !acc.label.trim().is_empty() {
        acc.label.trim().to_string()
    } else {
        acc.provider.clone()
    };
    let brand_id = provider_brand(&acc.provider).to_string();
    let snap_opt = match acc.provider.as_str() {
        "antigravity" => query_antigravity_local(transport, now),
        "codex" => query_codex_local(now),
        _ => load_cred(&acc.provider, &acc.account_id)
            .and_then(|creds| query_provider(&acc.provider, &acc.region, creds, transport, now)),
    };
    if let Some(snap) = snap_opt {
        persist_snapshot_and_history(data_dir, &acc.account_id, &snap);
        return snapshot_to_view(&acc.account_id, &name, &brand_id, &snap, threshold_pct, now);
    }
    if let Some(cached) =
        load_cached_snapshot(data_dir, &acc.account_id, &name, &brand_id, threshold_pct)
    {
        return cached;
    }
    PlanAccountView {
        id: acc.account_id.clone(),
        name,
        brand_id,
        tone: "unconfigured".to_string(),
        windows: Vec::new(),
    }
}

fn query_provider<T: HttpTransport>(
    provider: &str,
    region: &str,
    creds: Credentials,
    transport: T,
    now: DateTime<Utc>,
) -> Option<UsageSnapshot> {
    match provider {
        "volcengine" => VolcengineClient::new(region, creds, transport)
            .query(now)
            .ok(),
        "bailian" => BailianClient::new(region, creds, transport).query(now).ok(),
        "xiaomi_mimo" => XiaomiMiMoClient::new(region, Some(creds), transport)
            .query(now)
            .ok(),
        _ => None,
    }
}

struct SpiAntigravityDiscovery;

impl ServerDiscovery for SpiAntigravityDiscovery {
    fn discover(&self) -> Vec<LocalServerEndpoint> {
        let mut spi = SpiProcessSampler::new();
        let mut targets = HashSet::new();
        for name in [
            "language_server.exe",
            "language_server_windows_x64.exe",
            "antigravity.exe",
        ] {
            targets.insert(name.to_string());
        }
        let Ok(rows) = spi.poll(&targets, Some(std::process::id())) else {
            return Vec::new();
        };
        let mut endpoints = Vec::new();
        for row in rows {
            let (csrf_opt, ports) = parse_csrf_and_ports_from_args(&row.args);
            let Some(csrf) = csrf_opt else {
                continue;
            };
            for port in ports {
                if let Ok(ep) =
                    LocalServerEndpoint::new(row.pid, "127.0.0.1", port, csrf.clone(), "http")
                {
                    endpoints.push(ep);
                }
            }
        }
        endpoints
    }
}

/// Poll local Antigravity language server via Connect loopback RPC (never reads `auth.json`).
fn query_antigravity_local<T: HttpTransport>(
    transport: T,
    now: DateTime<Utc>,
) -> Option<UsageSnapshot> {
    AntigravityClient::new(transport, SpiAntigravityDiscovery)
        .query(now)
        .ok()
}

struct CodexSessionOnlyRpc;

impl CodexRpcSource for CodexSessionOnlyRpc {
    fn read_rate_limits(&self) -> ProviderResult<Value> {
        Err(ProviderErrorDetail::transient(
            "codex app-server rpc disabled in passive poll",
            None,
        ))
    }
}

/// Poll local Codex rate limits from session JSONL fallback (NEVER reads `~/.codex/auth.json`).
fn query_codex_local(now: DateTime<Utc>) -> Option<UsageSnapshot> {
    let sessions_root = std::env::var_os("CODEX_HOME")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("USERPROFILE").map(|h| PathBuf::from(h).join(".codex")))
        .map(|base| base.join("sessions"));
    CodexClient::new(CodexSessionOnlyRpc, sessions_root)
        .query(now)
        .ok()
}

fn persist_snapshot_and_history(data_dir: &Path, account_id: &str, snap: &UsageSnapshot) {
    let snap_dir = data_dir.join("snapshots");
    let hist_dir = data_dir.join("history");
    let _ = fs::create_dir_all(&snap_dir);
    let _ = fs::create_dir_all(&hist_dir);
    let val = snap.to_json_value();
    if let Ok(bytes) = serde_json::to_vec_pretty(&val) {
        let _ = atomic_write_bytes(&snap_dir.join(format!("{account_id}.json")), &bytes, true);
    }
    if let Ok(line) = serde_json::to_string(&val) {
        if let Ok(mut f) = OpenOptions::new()
            .create(true)
            .append(true)
            .open(hist_dir.join(format!("{account_id}.jsonl")))
        {
            let _ = writeln!(f, "{line}");
        }
    }
}

fn load_cached_snapshot(
    data_dir: &Path,
    account_id: &str,
    name: &str,
    brand_id: &str,
    threshold_pct: f64,
) -> Option<PlanAccountView> {
    let raw = read_json_value(
        &data_dir
            .join("snapshots")
            .join(format!("{account_id}.json")),
    )
    .ok()
    .flatten()?;
    let windows_arr = raw.get("windows")?.as_array()?;
    let mut windows = Vec::with_capacity(windows_arr.len());
    let mut worst = "ok";
    for w in windows_arr {
        let used = w.get("used_percent").and_then(Value::as_f64).unwrap_or(0.0);
        let label = w
            .get("label")
            .and_then(Value::as_str)
            .or_else(|| w.get("kind").and_then(Value::as_str))
            .unwrap_or("window")
            .to_string();
        let rem = (100.0 - used).clamp(0.0, 100.0);
        let tone = classify_tone(rem, threshold_pct, &mut worst);
        windows.push(WindowQuotaView {
            label,
            used_percent: used,
            tone: tone.to_string(),
            risk: String::new(),
            threshold_percent: threshold_pct,
            reset_label: w
                .get("reset_at")
                .and_then(Value::as_str)
                .map(|s| s.chars().take(10).collect())
                .unwrap_or_default(),
        });
    }
    Some(PlanAccountView {
        id: account_id.to_string(),
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        tone: worst.to_string(),
        windows,
    })
}

fn snapshot_to_view(
    account_id: &str,
    name: &str,
    brand_id: &str,
    snap: &UsageSnapshot,
    threshold_pct: f64,
    now: DateTime<Utc>,
) -> PlanAccountView {
    let mut worst = "ok";
    let windows = snap
        .windows
        .iter()
        .map(|w| {
            let rem = w.remaining_percent().clamp(0.0, 100.0);
            let tone = classify_tone(rem, threshold_pct, &mut worst);
            WindowQuotaView {
                label: w.label.clone().unwrap_or_else(|| w.kind.clone()),
                used_percent: w.used_percent,
                tone: tone.to_string(),
                risk: String::new(),
                threshold_percent: threshold_pct,
                reset_label: w
                    .reset_at
                    .map(|ts| format_reset_countdown((ts - now).num_seconds()))
                    .unwrap_or_default(),
            }
        })
        .collect();
    PlanAccountView {
        id: account_id.to_string(),
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        tone: worst.to_string(),
        windows,
    }
}

fn classify_tone(rem: f64, threshold_pct: f64, worst: &mut &str) -> &'static str {
    if rem <= 0.0 {
        *worst = "error";
        "error"
    } else if rem < threshold_pct {
        if *worst != "error" {
            *worst = "warning";
        }
        "warning"
    } else {
        "ok"
    }
}

pub fn load_plan_history(data_dir: &Path, cfg: &ConfigFile) -> HistoryViewData {
    let Some(acc) = cfg.settings.accounts.iter().find(|a| a.enabled) else {
        return HistoryViewData::default();
    };
    let path = data_dir
        .join("history")
        .join(format!("{}.jsonl", acc.account_id));
    let Ok(text) = fs::read_to_string(&path) else {
        return HistoryViewData::default();
    };
    let mut samples = Vec::new();
    for line in text
        .lines()
        .rev()
        .take(64)
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
    {
        let Ok(v) = serde_json::from_str::<Value>(line) else {
            continue;
        };
        if let Some(w) = v
            .get("windows")
            .and_then(Value::as_array)
            .and_then(|arr| arr.first())
        {
            let used = w.get("used_percent").and_then(Value::as_f64).unwrap_or(0.0);
            let ts: String = v
                .get("queried_at")
                .and_then(Value::as_str)
                .unwrap_or("")
                .chars()
                .take(16)
                .collect();
            let rst = w
                .get("reset_at")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            samples.push((used, ts, rst));
        }
    }
    if samples.is_empty() {
        return HistoryViewData::default();
    }
    let n = samples.len().max(2) - 1;
    let mut cycles = Vec::new();
    let mut cur = Vec::new();
    let mut reset_marks_x = Vec::new();
    let mut prev: Option<(f64, String)> = None;
    for (i, (used, ts, rst)) in samples.into_iter().enumerate() {
        let x_norm = i as f64 / n as f64;
        if let Some((pu, pr)) = prev.as_ref() {
            let reset = (!pr.is_empty() && !rst.is_empty() && *pr != rst && (*pu - used) >= 5.0)
                || ((*pu - used) >= 20.0);
            if reset && !cur.is_empty() {
                cycles.push(HistoryCycle {
                    samples: std::mem::take(&mut cur),
                });
                reset_marks_x.push(x_norm);
            }
        }
        cur.push(HistorySample {
            timestamp_label: ts,
            x_norm,
            remaining_pct: (100.0 - used).clamp(0.0, 100.0),
            used_pct: used.clamp(0.0, 100.0),
            absolute_label: None,
        });
        prev = Some((used, rst));
    }
    if !cur.is_empty() {
        cycles.push(HistoryCycle { samples: cur });
    }
    HistoryViewData {
        cycles,
        reset_marks_x,
        threshold_pct: f64::from(cfg.settings.alert.threshold_percent),
        ..HistoryViewData::default()
    }
}

fn format_reset_countdown(secs: i64) -> String {
    if secs <= 0 {
        return "即将重置".to_string();
    }
    let (h, m) = (secs / 3600, (secs % 3600) / 60);
    if h >= 24 {
        format!("{}d{}h", h / 24, h % 24)
    } else if h > 0 {
        format!("{h}h{m:02}m")
    } else {
        format!("{m}m")
    }
}

pub(crate) fn provider_brand(provider: &str) -> &'static str {
    let p = provider.to_ascii_lowercase();
    if p.contains("claude") || p.contains("anthropic") {
        "claude"
    } else if p.contains("kimi") {
        "kimi"
    } else if p.contains("mimo") || p.contains("xiaomi") {
        "xiaomi_mimo"
    } else if p.contains("bailian") || p.contains("qwen") {
        "bailian"
    } else if p.contains("deepseek") {
        "deepseek"
    } else if p.contains("volc") || p.contains("ark") {
        "volcengine"
    } else {
        "openai"
    }
}
