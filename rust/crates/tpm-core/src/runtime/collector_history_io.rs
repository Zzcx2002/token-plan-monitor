#![forbid(unsafe_code)]

//! Python-compatible `history/{provider}.{region}.jsonl` append helpers:
//! - `should_append` dedup/throttle matching `core/history.py` (`HISTORY_MIN_GAP_SECONDS = 900`)
//! - Torn-tail newline repair matching `core/storage_history.py::_append_rows_to_file`
//! - Account-hash filtering so multi-account rows never mix on the same curve.

use std::collections::{HashMap, HashSet};
use std::fs::{self, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

use crate::atomic_io::atomic_write_bytes;
use crate::paths::sha256_prefix12;
use crate::providers::models::{datetime_to_iso, Credentials, UsageSnapshot};
use crate::schema::config::{ConfigFile, PlanAccountConfig};
use crate::schema::read_json_value;
use chrono::{DateTime, Utc};
use serde_json::Value;

use crate::runtime::log_err_display;
use crate::runtime::state_m3::HistoryViewData;

/// Match Python `core/history.py::QuotaSource.for_credentials` 12-hex account fingerprint.
pub(crate) fn quota_account_hash(provider: &str, creds: Option<&Credentials>) -> Option<String> {
    if let Some(c) = creds {
        return Some(sha256_prefix12(c.access_key_id.as_bytes()));
    }
    match provider {
        "antigravity" => Some(sha256_prefix12(b"antigravity:local")),
        "codex" => Some(sha256_prefix12(b"codex:local")),
        _ => None,
    }
}

pub(crate) fn nested_snapshot_path(
    data_dir: &Path,
    provider: &str,
    region: &str,
    account_hash: &str,
) -> PathBuf {
    data_dir
        .join("snapshots")
        .join(provider)
        .join(region)
        .join(crate::runtime::str_kit::concat2(account_hash, ".json"))
}

pub(crate) fn nested_history_path(data_dir: &Path, provider: &str, region: &str) -> PathBuf {
    data_dir
        .join("history")
        .join(crate::runtime::str_kit::concat3(
            provider,
            ".",
            &crate::runtime::str_kit::concat2(region, ".jsonl"),
        ))
}

pub const HISTORY_MIN_GAP_SECONDS: i64 = 15 * 60;
const TAIL_SCAN_BYTES: u64 = 64 * 1024;

fn push_sep(out: &mut String, part: &str) {
    out.push('|');
    out.push_str(part);
}

fn values_signature_from_windows_map(w_map: &serde_json::Map<String, Value>) -> Vec<String> {
    let mut keys: Vec<&String> = w_map.keys().collect();
    crate::small_sort::sort_by(&mut keys, |a, b| a.cmp(b));
    keys.into_iter()
        .map(|k| {
            let w = &w_map[k];
            let mut s = String::with_capacity(k.len() + 48);
            s.push_str(k);
            let used_pct = w
                .get("used_percent")
                .and_then(Value::as_f64)
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default();
            push_sep(&mut s, &used_pct);
            push_sep(
                &mut s,
                w.get("reset_at").and_then(Value::as_str).unwrap_or(""),
            );
            let quota = w
                .get("quota")
                .and_then(Value::as_f64)
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default();
            push_sep(&mut s, &quota);
            let used = w
                .get("used")
                .and_then(Value::as_f64)
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default();
            push_sep(&mut s, &used);
            s
        })
        .collect()
}

fn find_last_account_entry(
    path: &Path,
    account_hash: &str,
) -> Option<(DateTime<Utc>, String, Vec<String>)> {
    let mut f = OpenOptions::new().read(true).open(path).ok()?;
    let len = f.metadata().ok()?.len();
    if len == 0 {
        return None;
    }
    let start = len.saturating_sub(TAIL_SCAN_BYTES);
    let _ = f.seek(SeekFrom::Start(start)).ok()?;
    let mut buf = Vec::with_capacity((len - start) as usize);
    let _ = f.read_to_end(&mut buf).ok()?;
    let text = String::from_utf8_lossy(&buf);
    for line in text.lines().rev() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let Ok(v) = serde_json::from_str::<Value>(trimmed) else {
            continue;
        };
        if v.get("account").and_then(Value::as_str) != Some(account_hash) {
            continue;
        }
        let Some(plan_type) = v.get("plan_type").and_then(Value::as_str) else {
            continue;
        };
        let Some(ts_s) = v.get("t").and_then(Value::as_str) else {
            continue;
        };
        let Ok(dt) = DateTime::parse_from_rfc3339(ts_s) else {
            continue;
        };
        let sig = v
            .get("windows")
            .and_then(Value::as_object)
            .map(values_signature_from_windows_map)
            .unwrap_or_default();
        return Some((dt.with_timezone(&Utc), plan_type.to_string(), sig));
    }
    None
}

/// Return `true` when `new_row` should be appended under Python `history.should_append` rules.
pub(crate) fn should_append_history_row(
    hist_path: &Path,
    account_hash: &str,
    snap: &UsageSnapshot,
    new_windows_map: &serde_json::Map<String, Value>,
) -> bool {
    let Some((last_dt, last_plan, last_sig)) = find_last_account_entry(hist_path, account_hash)
    else {
        return true;
    };
    if last_plan != snap.plan_type {
        return true;
    }
    let new_sig = values_signature_from_windows_map(new_windows_map);
    if last_sig != new_sig {
        return true;
    }
    (snap.queried_at - last_dt).num_seconds() >= HISTORY_MIN_GAP_SECONDS
}

/// Append one serialized JSON line, repairing any torn tail missing a trailing `\n`.
pub(crate) fn append_jsonl_line_repair_tail(path: &Path, line: &str) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let mut f = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(path)?;
    let end = f.seek(SeekFrom::End(0))?;
    if end > 0 {
        f.seek(SeekFrom::End(-1))?;
        let mut last = [0u8; 1];
        if f.read(&mut last)? == 1 && last[0] != b'\n' {
            f.write_all(b"\n")?;
        }
    }
    f.seek(SeekFrom::End(0))?;
    f.write_all(line.as_bytes())?;
    f.write_all(b"\n")?;
    f.flush()
}

/// Return `true` if a parsed history JSONL row matches `account_filter` (when present).
pub(crate) fn row_matches_account(v: &Value, account_filter: Option<&str>) -> bool {
    let Some(target) = account_filter else {
        return true;
    };
    match v.get("account").and_then(Value::as_str) {
        Some(row_acc) => row_acc == target,
        None => true,
    }
}

pub(crate) fn format_reset_countdown(secs: i64) -> String {
    if secs <= 0 {
        return "即将重置".to_string();
    }
    let (h, m) = (secs / 3600, (secs % 3600) / 60);
    let mut out = String::with_capacity(12);
    if h >= 24 {
        crate::runtime::str_kit::push_u64_dec(&mut out, (h / 24) as u64);
        out.push('d');
        crate::runtime::str_kit::push_u64_dec(&mut out, (h % 24) as u64);
        out.push('h');
    } else if h > 0 {
        crate::runtime::str_kit::push_u64_dec(&mut out, h as u64);
        out.push('h');
        crate::runtime::str_kit::push_u64_dec2(&mut out, m as u64);
        out.push('m');
    } else {
        crate::runtime::str_kit::push_u64_dec(&mut out, m as u64);
        out.push('m');
    }
    out
}

pub(crate) type RawPlanHistoryRow = (String, f64, String, String, String);

pub(crate) fn build_plan_cycles(
    all_samples: Vec<RawPlanHistoryRow>,
    threshold_pct: f64,
) -> crate::runtime::state_m3::HistoryViewData {
    use crate::runtime::state_m3::{HistoryCycle, HistorySample, HistoryViewData};
    if all_samples.is_empty() {
        return HistoryViewData::default();
    }
    // Balance the 128-row cap across distinct accounts, keeping each account's newest rows
    // so alphabetically earliest (or slightly older) accounts are never starved/dropped.
    let mut by_acc: std::collections::BTreeMap<String, Vec<RawPlanHistoryRow>> =
        std::collections::BTreeMap::new();
    for s in all_samples {
        by_acc.entry(s.4.clone()).or_default().push(s);
    }
    let per_acc_cap = (128 / by_acc.len().max(1)).max(1);
    let mut kept = Vec::with_capacity(128);
    for (_, mut rows) in by_acc {
        crate::small_sort::sort_by(&mut rows, |a, b| {
            a.0.cmp(&b.0)
                .then_with(|| a.1.total_cmp(&b.1))
                .then_with(|| a.2.cmp(&b.2))
                .then_with(|| a.3.cmp(&b.3))
                .then_with(|| a.4.cmp(&b.4))
        });
        if rows.len() > per_acc_cap {
            rows.drain(0..(rows.len() - per_acc_cap));
        }
        kept.extend(rows);
    }
    crate::small_sort::sort_by(&mut kept, |a, b| {
        a.4.cmp(&b.4)
            .then_with(|| a.0.cmp(&b.0))
            .then_with(|| a.1.total_cmp(&b.1))
            .then_with(|| a.2.cmp(&b.2))
            .then_with(|| a.3.cmp(&b.3))
    });
    let n = kept.len().max(2) - 1;
    let (mut cycles, mut cur, mut reset_marks_x) = (Vec::new(), Vec::new(), Vec::new());
    let mut prev: Option<(String, f64, String)> = None;
    for (i, (_, used, ts, rst, acc_id)) in kept.into_iter().enumerate() {
        let x_norm = i as f64 / n as f64;
        if let Some((pa, pu, pr)) = prev.as_ref() {
            let split = *pa != acc_id
                || (!pr.is_empty() && !rst.is_empty() && *pr != rst && (*pu - used) >= 5.0)
                || ((*pu - used) >= 20.0);
            if split && !cur.is_empty() {
                cycles.push(HistoryCycle {
                    account_id: Some(pa.clone()),
                    samples: std::mem::take(&mut cur),
                });
                if *pa == acc_id {
                    reset_marks_x.push(x_norm);
                }
            }
        }
        cur.push(HistorySample {
            timestamp_label: ts,
            x_norm,
            remaining_pct: (100.0 - used).clamp(0.0, 100.0),
            used_pct: used.clamp(0.0, 100.0),
            absolute_label: None,
        });
        prev = Some((acc_id, used, rst));
    }
    if let (Some((last_acc, _, _)), false) = (prev, cur.is_empty()) {
        cycles.push(HistoryCycle {
            account_id: Some(last_acc),
            samples: cur,
        });
    }
    HistoryViewData {
        cycles,
        reset_marks_x,
        threshold_pct,
        ..HistoryViewData::default()
    }
}

fn parse_history_line(v: &Value) -> Option<(String, f64, String, String)> {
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

#[cfg(test)]
pub fn load_plan_history(data_dir: &Path, cfg: &ConfigFile) -> HistoryViewData {
    load_plan_history_filtered(data_dir, cfg, &HashMap::new())
}

#[cfg(test)]
#[inline(never)]
pub fn load_plan_history_filtered(
    data_dir: &Path,
    cfg: &ConfigFile,
    account_hashes: &HashMap<String, String>,
) -> HistoryViewData {
    load_plan_history_for_account(data_dir, cfg, account_hashes, None)
}

pub fn load_plan_history_for_account(
    data_dir: &Path,
    cfg: &ConfigFile,
    hashes: &HashMap<String, String>,
    filter: Option<&str>,
) -> HistoryViewData {
    load_plan_history_for_account_with_days(data_dir, cfg, hashes, filter, None, Utc::now())
}

/// Load plan history with optional `days` window (`24h`/`7d`/`30d`/`90d` for macOS `P1-3`).
#[inline(never)]
pub fn load_plan_history_for_account_with_days(
    data_dir: &Path,
    cfg: &ConfigFile,
    account_hashes: &HashMap<String, String>,
    account_filter: Option<&str>,
    days: Option<i64>,
    now: DateTime<Utc>,
) -> HistoryViewData {
    let mut seen_keys: HashSet<(PathBuf, Option<String>)> = HashSet::new();
    let mut all_samples: Vec<(String, f64, String, String, String)> = Vec::new();
    let cutoff = days
        .filter(|&d| d > 0)
        .map(|d| (now - chrono::Duration::days(d)).to_rfc3339());
    let max_per_account = if days.is_some_and(|d| d > 7) { 512 } else { 64 };
    let effective_filter = account_filter.filter(|f| {
        cfg.settings
            .accounts
            .iter()
            .any(|a| a.enabled && a.account_id == *f)
    });
    for acc in cfg
        .settings
        .accounts
        .iter()
        .filter(|a| a.enabled && effective_filter.is_none_or(|f| a.account_id == f))
    {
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
            if matched_for_acc >= max_per_account {
                break;
            }
            let Ok(v) = serde_json::from_str::<Value>(line) else {
                continue;
            };
            if !row_matches_account(&v, acct_filter.as_deref()) {
                continue;
            }
            if let Some((sort_k, used, ts, rst)) = parse_history_line(&v) {
                if let (Some(ref min_dt), Ok(parsed_dt)) = (
                    &cutoff,
                    DateTime::parse_from_rfc3339(&sort_k.replace('Z', "+00:00")),
                ) {
                    if let Ok(cut_dt) = DateTime::parse_from_rfc3339(min_dt) {
                        if parsed_dt < cut_dt {
                            continue;
                        }
                    }
                }
                all_samples.push((sort_k, used, ts, rst, acc.account_id.clone()));
                matched_for_acc += 1;
            }
        }
    }
    build_plan_cycles(all_samples, f64::from(cfg.settings.alert.threshold_percent))
}

#[inline(never)]
fn write_history_row_if_needed(hist_path: &Path, account_key: &str, snap: &UsageSnapshot) {
    let mut windows_map = serde_json::Map::new();
    for w in &snap.windows {
        windows_map.insert(w.kind.clone(), w.to_json_value());
    }
    if !should_append_history_row(hist_path, account_key, snap, &windows_map) {
        return;
    }
    let hist_row = serde_json::json!({
        "v": 1,
        "t": datetime_to_iso(snap.queried_at),
        "account": account_key,
        "plan_type": snap.plan_type,
        "windows": Value::Object(windows_map),
    });
    match serde_json::to_string(&hist_row) {
        Ok(line) => {
            if let Err(err) = append_jsonl_line_repair_tail(hist_path, &line) {
                log_err_display("collector_live", "history append failed", &err);
            }
        }
        Err(err) => log_err_display("collector_live", "history serialize failed", &err),
    }
}

#[inline(never)]
fn write_snapshot_json(path: &Path, val: &Value, label: &str) {
    if let Some(parent) = path.parent() {
        if let Err(err) = fs::create_dir_all(parent) {
            log_err_display("collector_live", label, &err);
            return;
        }
    }
    match serde_json::to_vec_pretty(val) {
        Ok(bytes) => {
            if let Err(err) = atomic_write_bytes(path, &bytes, true) {
                log_err_display("collector_live", label, &err);
            }
        }
        Err(err) => log_err_display("collector_live", label, &err),
    }
}

#[inline(never)]
pub(crate) fn persist_snapshot_and_history(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    account_hash: Option<&str>,
    snap: &UsageSnapshot,
) {
    let snap_val = snap.to_json_value();
    if let Some(hash) = account_hash {
        let snap_path = nested_snapshot_path(data_dir, &acc.provider, &acc.region, hash);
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
            "source": { "provider": acc.provider, "region": acc.region, "account": hash },
            "snapshot": snap_val,
            "snapshots": Value::Object(snapshots_map),
        });
        write_snapshot_json(&snap_path, &envelope, "snapshot");
        let hist_path = nested_history_path(data_dir, &acc.provider, &acc.region);
        write_history_row_if_needed(&hist_path, hash, snap);
        return;
    }
    let snap_path = data_dir
        .join("snapshots")
        .join(format!("{}.json", acc.account_id));
    write_snapshot_json(&snap_path, &snap_val, "legacy snapshot");
    let hist_path = data_dir
        .join("history")
        .join(format!("{}.jsonl", acc.account_id));
    write_history_row_if_needed(&hist_path, &acc.account_id, snap);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn build_plan_cycles_balances_three_accounts_times_64_samples() {
        let mut many = Vec::new();
        for (acc_idx, acc_id) in ["acc_a", "acc_b", "acc_c"].iter().enumerate() {
            for s in 0..64usize {
                many.push((
                    format!(
                        "2026-12-{:02}T{:02}:00:00Z",
                        1 + acc_idx * 4 + s / 24,
                        s % 24
                    ),
                    (s % 80) as f64,
                    format!("{:02}:00", s % 24),
                    "r".to_string(),
                    (*acc_id).to_string(),
                ));
            }
        }
        let balanced = build_plan_cycles(many, 10.0);
        let kept: HashSet<_> = balanced
            .cycles
            .iter()
            .filter_map(|c| c.account_id.as_deref())
            .collect();
        for id in ["acc_a", "acc_b", "acc_c"] {
            assert!(kept.contains(id));
        }
        assert!(
            balanced
                .cycles
                .iter()
                .map(|c| c.samples.len())
                .sum::<usize>()
                <= 128
        );
    }
}
