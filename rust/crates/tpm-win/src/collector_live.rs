#![forbid(unsafe_code)]

//! Live 5-provider quota polling (`HttpTransport` + atomic snapshot/history persistence)
//! and plan history cycle loader. Metered exact-`Decimal` aggregation lives in `collector_metered.rs`.

use std::collections::{HashMap, HashSet};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

use crate::collector_history_io::{
    append_jsonl_line_repair_tail, row_matches_account, should_append_history_row,
};
pub(crate) use crate::collector_history_io::{
    nested_history_path, nested_snapshot_path, quota_account_hash,
};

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
    datetime_to_iso, Credentials, ProviderErrorDetail, ProviderResult, UsageSnapshot,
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
    let mut account_hash = quota_account_hash(&acc.provider, None);
    let snap_opt = match acc.provider.as_str() {
        "antigravity" => query_antigravity_local(transport, now),
        "codex" => query_codex_local(now),
        _ => match load_cred(&acc.provider, &acc.account_id) {
            Some(creds) => {
                account_hash = quota_account_hash(&acc.provider, Some(&creds));
                query_provider(&acc.provider, &acc.region, creds, transport, now)
            }
            None => None,
        },
    };
    if let Some(snap) = snap_opt {
        persist_snapshot_and_history(data_dir, acc, account_hash.as_deref(), &snap);
        return snapshot_to_view(&acc.account_id, &name, &brand_id, &snap, threshold_pct, now);
    }
    if let Some(cached) = load_cached_snapshot(
        data_dir,
        acc,
        account_hash.as_deref(),
        &name,
        &brand_id,
        threshold_pct,
    ) {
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

pub(crate) fn persist_snapshot_and_history(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    account_hash: Option<&str>,
    snap: &UsageSnapshot,
) {
    let snap_val = snap.to_json_value();
    if let Some(hash) = account_hash {
        let snap_path = nested_snapshot_path(data_dir, &acc.provider, &acc.region, hash);
        if let Some(parent) = snap_path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let mut snapshots_map = serde_json::Map::new();
        if let Ok(Some(existing)) = read_json_value(&snap_path) {
            let src_ok = existing
                .get("source")
                .and_then(Value::as_object)
                .is_some_and(|s| {
                    s.get("provider").and_then(Value::as_str) == Some(acc.provider.as_str())
                        && s.get("region").and_then(Value::as_str) == Some(acc.region.as_str())
                        && s.get("account").and_then(Value::as_str) == Some(hash)
                });
            if src_ok {
                if let Some(prev_map) = existing.get("snapshots").and_then(Value::as_object) {
                    for (k, v) in prev_map {
                        snapshots_map.insert(k.clone(), v.clone());
                    }
                }
            }
        }
        snapshots_map.insert(snap.plan_type.clone(), snap_val.clone());
        let envelope = serde_json::json!({
            "schema_version": 1,
            "source": {
                "provider": acc.provider,
                "region": acc.region,
                "account": hash,
            },
            "snapshot": snap_val,
            "snapshots": Value::Object(snapshots_map),
        });
        if let Ok(bytes) = serde_json::to_vec_pretty(&envelope) {
            let _ = atomic_write_bytes(&snap_path, &bytes, true);
        }

        let hist_path = nested_history_path(data_dir, &acc.provider, &acc.region);
        let mut windows_map = serde_json::Map::new();
        for w in &snap.windows {
            windows_map.insert(w.kind.clone(), w.to_json_value());
        }
        if should_append_history_row(&hist_path, hash, snap, &windows_map) {
            let hist_row = serde_json::json!({
                "v": 1,
                "t": datetime_to_iso(snap.queried_at),
                "account": hash,
                "plan_type": snap.plan_type,
                "windows": Value::Object(windows_map),
            });
            if let Ok(line) = serde_json::to_string(&hist_row) {
                let _ = append_jsonl_line_repair_tail(&hist_path, &line);
            }
        }
        return;
    }

    // Legacy fallback when no account hash can be derived.
    let snap_dir = data_dir.join("snapshots");
    let hist_dir = data_dir.join("history");
    let _ = fs::create_dir_all(&snap_dir);
    let _ = fs::create_dir_all(&hist_dir);
    if let Ok(bytes) = serde_json::to_vec_pretty(&snap_val) {
        let _ = atomic_write_bytes(
            &snap_dir.join(format!("{}.json", acc.account_id)),
            &bytes,
            true,
        );
    }
    if let Ok(line) = serde_json::to_string(&snap_val) {
        if let Ok(mut f) = OpenOptions::new()
            .create(true)
            .append(true)
            .open(hist_dir.join(format!("{}.jsonl", acc.account_id)))
        {
            let _ = writeln!(f, "{line}");
        }
    }
}

fn resolve_cached_snapshot_json(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    account_hash: Option<&str>,
) -> Option<Value> {
    if let Some(hash) = account_hash {
        let nested = nested_snapshot_path(data_dir, &acc.provider, &acc.region, hash);
        if let Ok(Some(v)) = read_json_value(&nested) {
            return Some(v);
        }
    } else {
        let dir = data_dir
            .join("snapshots")
            .join(&acc.provider)
            .join(&acc.region);
        if dir.is_dir() {
            if let Ok(entries) = fs::read_dir(&dir) {
                let json_files: Vec<PathBuf> = entries
                    .flatten()
                    .map(|e| e.path())
                    .filter(|p| {
                        p.extension().and_then(|e| e.to_str()) == Some("json") && p.is_file()
                    })
                    .collect();
                if json_files.len() == 1 {
                    if let Ok(Some(v)) = read_json_value(&json_files[0]) {
                        return Some(v);
                    }
                }
            }
        }
    }
    let flat = data_dir
        .join("snapshots")
        .join(format!("{}.json", acc.account_id));
    read_json_value(&flat).ok().flatten()
}

fn extract_snapshot_windows(raw: &Value) -> Option<&Vec<Value>> {
    if let Some(arr) = raw
        .get("snapshot")
        .and_then(|s| s.get("windows"))
        .and_then(Value::as_array)
    {
        return Some(arr);
    }
    if let Some(map) = raw.get("snapshots").and_then(Value::as_object) {
        for v in map.values() {
            if let Some(arr) = v.get("windows").and_then(Value::as_array) {
                return Some(arr);
            }
        }
    }
    raw.get("windows").and_then(Value::as_array)
}

pub(crate) fn load_cached_snapshot(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    account_hash: Option<&str>,
    name: &str,
    brand_id: &str,
    threshold_pct: f64,
) -> Option<PlanAccountView> {
    let raw = resolve_cached_snapshot_json(data_dir, acc, account_hash)?;
    let windows_arr = extract_snapshot_windows(&raw)?;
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
        id: acc.account_id.clone(),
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

fn parse_history_line(v: &Value) -> Option<(String, f64, String, String)> {
    // Support both Python `HistoryEntry` (map `windows`, `t`) and legacy flat (array `windows`, `queried_at`).
    let w = if let Some(w_map) = v.get("windows").and_then(Value::as_object) {
        ["five_hour", "weekly", "monthly"]
            .iter()
            .find_map(|k| w_map.get(*k))
            .or_else(|| w_map.values().next())?
    } else {
        v.get("windows")
            .and_then(Value::as_array)
            .and_then(|arr| arr.first())?
    };
    let used = w.get("used_percent").and_then(Value::as_f64).unwrap_or(0.0);
    let raw_ts = v
        .get("t")
        .or_else(|| v.get("queried_at"))
        .and_then(Value::as_str)
        .unwrap_or("");
    let rst = w
        .get("reset_at")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    Some((
        raw_ts.to_string(),
        used,
        raw_ts.chars().take(16).collect(),
        rst,
    ))
}

fn infer_single_snapshot_hash(data_dir: &Path, acc: &PlanAccountConfig) -> Option<String> {
    if let Some(h) = quota_account_hash(&acc.provider, None) {
        return Some(h);
    }
    let dir = data_dir
        .join("snapshots")
        .join(&acc.provider)
        .join(&acc.region);
    let entries = fs::read_dir(&dir).ok()?;
    let stems: Vec<String> = entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("json") && p.is_file())
        .filter_map(|p| p.file_stem().and_then(|s| s.to_str()).map(str::to_string))
        .collect();
    (stems.len() == 1).then(|| stems[0].clone())
}

pub fn load_plan_history(data_dir: &Path, cfg: &ConfigFile) -> HistoryViewData {
    load_plan_history_filtered(data_dir, cfg, &HashMap::new())
}

pub fn load_plan_history_filtered(
    data_dir: &Path,
    cfg: &ConfigFile,
    account_hashes: &HashMap<String, String>,
) -> HistoryViewData {
    let mut seen_keys: HashSet<(PathBuf, Option<String>)> = HashSet::new();
    let mut all_samples: Vec<(String, f64, String, String)> = Vec::new();
    for acc in cfg.settings.accounts.iter().filter(|a| a.enabled) {
        let nested = nested_history_path(data_dir, &acc.provider, &acc.region);
        let flat = data_dir
            .join("history")
            .join(format!("{}.jsonl", acc.account_id));
        let (candidate, acct_filter) = if nested.is_file() {
            let filter = account_hashes
                .get(&acc.account_id)
                .cloned()
                .or_else(|| infer_single_snapshot_hash(data_dir, acc));
            (nested, filter)
        } else if flat.is_file() {
            (flat, None)
        } else {
            continue;
        };
        if !seen_keys.insert((candidate.clone(), acct_filter.clone())) {
            continue;
        }
        let Ok(text) = fs::read_to_string(&candidate) else {
            continue;
        };
        let mut matched_for_acc = 0usize;
        for line in text.lines().rev() {
            if matched_for_acc >= 64 {
                break;
            }
            let Ok(v) = serde_json::from_str::<Value>(line) else {
                continue;
            };
            if !row_matches_account(&v, acct_filter.as_deref()) {
                continue;
            }
            if let Some(sample) = parse_history_line(&v) {
                all_samples.push(sample);
                matched_for_acc += 1;
            }
        }
    }
    if all_samples.is_empty() {
        return HistoryViewData::default();
    }
    all_samples.sort_by(|a, b| a.0.cmp(&b.0));
    if all_samples.len() > 64 {
        let drop_n = all_samples.len() - 64;
        all_samples.drain(0..drop_n);
    }
    let samples: Vec<(f64, String, String)> = all_samples
        .into_iter()
        .map(|(_, used, ts, rst)| (used, ts, rst))
        .collect();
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
