#![forbid(unsafe_code)]

//! History retention cleanup driven by `config.json`'s `retention_days` (`7..=365`).

use std::fs;
use std::path::Path;

use chrono::{DateTime, Duration, Utc};
use serde_json::Value;

/// Read `retention_days` from `config.json` (`settings.retention_days` or top-level,
/// clamped to `7..=365`, default `90`).
pub fn load_retention_days(data_dir: &Path) -> u32 {
    tpm_core::schema::read_json_value(&data_dir.join("config.json"))
        .ok()
        .flatten()
        .and_then(|v| {
            v.get("settings")
                .and_then(|s| s.get("retention_days"))
                .or_else(|| v.get("retention_days"))
                .and_then(Value::as_u64)
        })
        .map(|d| (d as u32).clamp(7, 365))
        .unwrap_or(90)
}

/// Remove JSONL history lines older than `retention_days` from `data_dir/history/`.
/// Preserves malformed lines and never panics on missing directories.
#[inline(never)]
pub fn prune_history_by_retention(
    data_dir: &Path,
    retention_days: u32,
    now: DateTime<Utc>,
) -> usize {
    let hist_dir = data_dir.join("history");
    if !hist_dir.is_dir() {
        return 0;
    }
    let cutoff = now - Duration::days(i64::from(retention_days.clamp(7, 365)));
    let mut removed = 0usize;
    let mut stack = vec![hist_dir];
    while let Some(dir) = stack.pop() {
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                stack.push(path);
                continue;
            }
            if path.extension().and_then(|e| e.to_str()) != Some("jsonl") {
                continue;
            }
            let Ok(text) = fs::read_to_string(&path) else {
                continue;
            };
            let mut kept: Vec<&str> = Vec::new();
            let mut file_removed = 0usize;
            for line in text.lines() {
                if let Some(ts) = parse_line_ts(line) {
                    if ts < cutoff {
                        file_removed += 1;
                        continue;
                    }
                }
                kept.push(line);
            }
            if file_removed > 0 {
                let mut out = kept.join("\n");
                if !out.is_empty() {
                    out.push('\n');
                }
                if tpm_core::atomic_io::atomic_write_text(&path, &out, true).is_ok() {
                    removed += file_removed;
                }
            }
        }
    }
    removed
}

fn parse_line_ts(line: &str) -> Option<DateTime<Utc>> {
    let v: Value = serde_json::from_str(line).ok()?;
    let raw = v
        .get("t")
        .or_else(|| v.get("timestamp"))
        .or_else(|| v.get("ts"))
        .or_else(|| v.get("recorded_at"))
        .and_then(Value::as_str)?;
    DateTime::parse_from_rfc3339(raw)
        .ok()
        .map(|dt| dt.with_timezone(&Utc))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prune_history_removes_only_expired_jsonl_rows() -> Result<(), String> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-retention-test-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let hdir = dir.join("history");
        fs::create_dir_all(&hdir).map_err(|e| e.to_string())?;
        let now = Utc::now();
        let old = (now - Duration::days(120)).to_rfc3339();
        let fresh = (now - Duration::days(5)).to_rfc3339();
        let p = hdir.join("acc.jsonl");
        fs::write(
            &p,
            format!("{{\"timestamp\":\"{old}\",\"used_percent\":10}}\n{{\"timestamp\":\"{fresh}\",\"used_percent\":20}}\n"),
        )
        .map_err(|e| e.to_string())?;
        let removed = prune_history_by_retention(&dir, 30, now);
        assert_eq!(removed, 1);
        let after = fs::read_to_string(&p).map_err(|e| e.to_string())?;
        assert!(after.contains(&fresh));
        assert!(!after.contains(&old));
        let _ = fs::remove_dir_all(&dir);
        Ok(())
    }

    #[test]
    fn prune_history_uses_t_key_and_leaves_metered_untouched() -> Result<(), String> {
        let dir =
            std::env::temp_dir().join(format!("tpm-retention-t-{}", uuid::Uuid::new_v4().simple()));
        let hdir = dir.join("history");
        let mdir = dir.join("metered").join("events");
        fs::create_dir_all(&hdir).map_err(|e| e.to_string())?;
        fs::create_dir_all(&mdir).map_err(|e| e.to_string())?;
        let now = Utc::now();
        let old = (now - Duration::days(45)).to_rfc3339();
        let fresh = (now - Duration::days(2)).to_rfc3339();
        let p = hdir.join("volcengine.cn-beijing.jsonl");
        let db = dir.join("metered").join("ledger.sqlite3");
        let ev = mdir.join("e1.jsonl");
        fs::write(
            &p,
            format!("{{\"t\":\"{old}\",\"u\":80}}\n{{\"t\":\"{fresh}\",\"u\":10}}\n"),
        )
        .map_err(|e| e.to_string())?;
        fs::write(&db, b"sqlite-keep").map_err(|e| e.to_string())?;
        fs::write(&ev, format!("{{\"t\":\"{old}\"}}\n")).map_err(|e| e.to_string())?;
        assert_eq!(prune_history_by_retention(&dir, 30, now), 1);
        let after = fs::read_to_string(&p).map_err(|e| e.to_string())?;
        assert!(after.contains(&fresh) && !after.contains(&old));
        assert_eq!(fs::read(&db).map_err(|e| e.to_string())?, b"sqlite-keep");
        assert!(fs::read_to_string(&ev)
            .map_err(|e| e.to_string())?
            .contains(&old));
        let _ = fs::remove_dir_all(&dir);
        Ok(())
    }
}
