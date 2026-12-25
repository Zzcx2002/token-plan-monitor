#![forbid(unsafe_code)]

//! Python-compatible `history/{provider}.{region}.jsonl` append helpers:
//! - `should_append` dedup/throttle matching `core/history.py` (`HISTORY_MIN_GAP_SECONDS = 900`)
//! - Torn-tail newline repair matching `core/storage_history.py::_append_rows_to_file`
//! - Account-hash filtering so multi-account rows never mix on the same curve.

use std::fs::{self, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use serde_json::Value;
use tpm_core::paths::sha256_prefix12;
use tpm_core::providers::models::{Credentials, UsageSnapshot};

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
        .join(crate::render::layout_kit::concat2(account_hash, ".json"))
}

pub(crate) fn nested_history_path(data_dir: &Path, provider: &str, region: &str) -> PathBuf {
    data_dir
        .join("history")
        .join(crate::render::layout_kit::concat3(
            provider,
            ".",
            &crate::render::layout_kit::concat2(region, ".jsonl"),
        ))
}

pub const HISTORY_MIN_GAP_SECONDS: i64 = 15 * 60;
const TAIL_SCAN_BYTES: u64 = 64 * 1024;

fn values_signature_from_windows_map(w_map: &serde_json::Map<String, Value>) -> Vec<String> {
    let mut keys: Vec<&String> = w_map.keys().collect();
    keys.sort();
    keys.into_iter()
        .map(|k| {
            let w = &w_map[k];
            let used_pct = w
                .get("used_percent")
                .and_then(Value::as_f64)
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default();
            let rst = w.get("reset_at").and_then(Value::as_str).unwrap_or("");
            let quota = w
                .get("quota")
                .and_then(Value::as_f64)
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default();
            let used = w
                .get("used")
                .and_then(Value::as_f64)
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default();
            format!("{k}|{used_pct}|{rst}|{quota}|{used}")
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
        crate::render::layout_kit::push_u64_dec(&mut out, (h / 24) as u64);
        out.push('d');
        crate::render::layout_kit::push_u64_dec(&mut out, (h % 24) as u64);
        out.push('h');
    } else if h > 0 {
        crate::render::layout_kit::push_u64_dec(&mut out, h as u64);
        out.push('h');
        crate::render::layout_kit::push_u64_dec2(&mut out, m as u64);
        out.push('m');
    } else {
        crate::render::layout_kit::push_u64_dec(&mut out, m as u64);
        out.push('m');
    }
    out
}

pub(crate) type RawPlanHistoryRow = (String, f64, String, String, String);

pub(crate) fn build_plan_cycles(
    all_samples: Vec<RawPlanHistoryRow>,
    threshold_pct: f64,
) -> crate::state_m3::HistoryViewData {
    use crate::state_m3::{HistoryCycle, HistorySample, HistoryViewData};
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
        rows.sort_unstable_by(|a, b| {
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
    kept.sort_unstable_by(|a, b| {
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
        let kept_accs: std::collections::HashSet<&str> = balanced
            .cycles
            .iter()
            .filter_map(|c| c.account_id.as_deref())
            .collect();
        assert!(kept_accs.contains("acc_a"));
        assert!(kept_accs.contains("acc_b"));
        assert!(kept_accs.contains("acc_c"));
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
