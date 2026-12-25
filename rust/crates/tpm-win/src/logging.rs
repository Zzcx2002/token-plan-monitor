#![forbid(unsafe_code)]

//! Lightweight redacted rolling file logger (`logs/app.log`, 2 MiB x 2 backups)
//! and panic hook (`logs/fatal.log`) aligned with Python log path resolution:
//! portable `<exe_dir>/logs` if writable, otherwise `<data_dir>/logs`.
//!
//! Security invariant: NEVER logs API keys, tokens, CSRF values, cookies, or message bodies.

use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use chrono::Utc;
use tpm_core::paths::dir_is_writable;

pub const MAX_LOG_BYTES: u64 = 2 * 1024 * 1024;
pub const MAX_LOG_BACKUPS: usize = 2;
const MAX_LINE_CHARS: usize = 512;
const MAX_RATE_LIMIT_KEYS: usize = 64;

static LOG_DIR: OnceLock<PathBuf> = OnceLock::new();
static LOG_LOCK: Mutex<()> = Mutex::new(());
static RATE_LIMIT_MAP: Mutex<Option<HashMap<String, Instant>>> = Mutex::new(None);

/// Resolve log directory aligned with Python: portable `<exe_dir>/logs` if writable,
/// otherwise `<data_dir>/logs`.
pub fn resolve_log_dir(exe_dir: Option<&Path>, data_dir: &Path) -> PathBuf {
    if let Some(dir) = exe_dir {
        let candidate = dir.join("logs");
        if dir_is_writable(&candidate) {
            return candidate;
        }
    }
    data_dir.join("logs")
}

/// Initialize the global log directory (idempotent) for resident mode.
pub fn init_for_data_dir(data_dir: &Path) {
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_path_buf));
    let resolved = resolve_log_dir(exe_dir.as_deref(), data_dir);
    let _ = LOG_DIR.set(resolved);
}

/// Install a panic hook writing redacted panic summary (location + truncated message)
/// to `<log_dir>/fatal.log` without dumping environment or raw arbitrary buffers.
pub fn install_panic_hook(data_dir: &Path) {
    init_for_data_dir(data_dir);
    let prev = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        let loc = info
            .location()
            .map(|l| format!("{}:{}:{}", l.file(), l.line(), l.column()))
            .unwrap_or_else(|| "unknown".to_string());
        let raw_msg = if let Some(s) = info.payload().downcast_ref::<&str>() {
            *s
        } else if let Some(s) = info.payload().downcast_ref::<String>() {
            s.as_str()
        } else {
            "non-string panic payload"
        };
        let redacted = redact_log_message(raw_msg);
        if let Some(dir) = LOG_DIR.get() {
            let entry = format!(
                "{} [FATAL] panic at {loc}: {redacted}\n",
                Utc::now().to_rfc3339()
            );
            // Use try_lock so panicking while LOG_LOCK is held on this thread never deadlocks.
            if let Ok(_guard) = LOG_LOCK.try_lock() {
                write_rotated_line_unlocked(
                    dir,
                    "fatal.log",
                    &entry,
                    MAX_LOG_BYTES,
                    MAX_LOG_BACKUPS,
                );
            } else {
                let _ = fs::create_dir_all(dir);
                if let Ok(mut f) = OpenOptions::new()
                    .create(true)
                    .append(true)
                    .open(dir.join("fatal.log"))
                {
                    let _ = f.write_all(entry.as_bytes());
                    let _ = f.flush();
                }
            }
        }
        prev(info);
    }));
}

pub fn log_info(component: &str, msg: &str) {
    write_entry("INFO", component, msg);
}

pub fn log_warn(component: &str, msg: &str) {
    write_entry("WARN", component, msg);
}

/// Emit a warning log line at most once per `min_interval` for a given `component::key`.
pub fn log_warn_rate_limited(component: &str, key: &str, min_interval: Duration, msg: &str) {
    let bucket = crate::render::layout_kit::concat3(component, "::", key);
    let now = Instant::now();
    let emit = {
        let mut guard = RATE_LIMIT_MAP.lock().unwrap_or_else(|e| e.into_inner());
        let map = guard.get_or_insert_with(HashMap::new);
        if map.len() >= MAX_RATE_LIMIT_KEYS && !map.contains_key(&bucket) {
            map.retain(|_, last| now.saturating_duration_since(*last) < min_interval);
        }
        match map.get(&bucket).copied() {
            Some(last) if now.saturating_duration_since(last) < min_interval => false,
            _ => {
                if map.len() < MAX_RATE_LIMIT_KEYS || map.contains_key(&bucket) {
                    map.insert(bucket, now);
                }
                true
            }
        }
    };
    if emit {
        write_entry("WARN", component, msg);
    }
}

pub fn log_error(component: &str, msg: &str) {
    write_entry("ERROR", component, msg);
}

fn write_entry(level: &str, component: &str, msg: &str) {
    let Some(dir) = LOG_DIR.get() else {
        return;
    };
    let clean = redact_log_message(msg);
    let ts = Utc::now().to_rfc3339();
    let mut line =
        String::with_capacity(ts.len() + level.len() + component.len() + clean.len() + 8);
    line.push_str(&ts);
    line.push_str(" [");
    line.push_str(level);
    line.push_str("] [");
    line.push_str(component);
    line.push_str("] ");
    line.push_str(&clean);
    line.push('\n');
    write_rotated_line(dir, "app.log", &line, MAX_LOG_BYTES, MAX_LOG_BACKUPS);
}

/// Write one log line to `<dir>/<filename>`, rotating up to `max_backups` when size exceeds `max_bytes`.
pub fn write_rotated_line(
    dir: &Path,
    filename: &str,
    line: &str,
    max_bytes: u64,
    max_backups: usize,
) {
    let _guard = LOG_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    write_rotated_line_unlocked(dir, filename, line, max_bytes, max_backups);
}

fn write_rotated_line_unlocked(
    dir: &Path,
    filename: &str,
    line: &str,
    max_bytes: u64,
    max_backups: usize,
) {
    let _ = fs::create_dir_all(dir);
    let path = dir.join(filename);
    let cur_len = fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
    if cur_len > 0 && cur_len.saturating_add(line.len() as u64) > max_bytes {
        rotate_files(dir, filename, max_backups);
    }
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(&path) {
        let _ = f.write_all(line.as_bytes());
        let _ = f.flush();
    }
}

fn rotate_files(dir: &Path, filename: &str, max_backups: usize) {
    if max_backups == 0 {
        let _ = fs::remove_file(dir.join(filename));
        return;
    }
    let backup_path = |idx: usize| {
        let mut name = String::with_capacity(filename.len() + 8);
        name.push_str(filename);
        name.push('.');
        crate::render::layout_kit::push_u64_dec(&mut name, idx as u64);
        dir.join(name)
    };
    let oldest = backup_path(max_backups);
    let _ = fs::remove_file(&oldest);
    for i in (1..max_backups).rev() {
        let src = backup_path(i);
        let dst = backup_path(i + 1);
        if src.exists() {
            let _ = fs::rename(&src, &dst);
        }
    }
    let active = dir.join(filename);
    if active.exists() {
        let _ = fs::rename(&active, backup_path(1));
    }
}

/// Redact common credential/token/key patterns and flatten/truncate log messages.
pub fn redact_log_message(raw: &str) -> String {
    let mut s: String = raw
        .chars()
        .map(|c| if c == '\r' || c == '\n' { ' ' } else { c })
        .collect();
    for prefix in ["sk-", "ttp-", "tp-", "Bearer ", "bearer "] {
        s = mask_after_prefix(&s, prefix);
    }
    for key in [
        "api_key=",
        "apikey=",
        "secret=",
        "access_key=",
        "access_key_id=",
        "secret_access_key=",
        "token=",
        "csrf_token=",
        "password=",
        "authorization:",
    ] {
        s = mask_key_value(&s, key);
    }
    for json_key in [
        "\"api_key\":",
        "\"apikey\":",
        "\"secret\":",
        "\"access_key\":",
        "\"access_key_id\":",
        "\"secret_access_key\":",
        "\"token\":",
        "\"csrf_token\":",
        "\"password\":",
        "\"authorization\":",
    ] {
        s = mask_key_value(&s, json_key);
    }
    let mut out = String::new();
    for (idx, ch) in s.chars().enumerate() {
        if idx >= MAX_LINE_CHARS {
            out.push_str("...(truncated)");
            break;
        }
        out.push(ch);
    }
    out
}

fn mask_after_prefix(input: &str, prefix: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut rest = input;
    while let Some(pos) = rest.find(prefix) {
        out.push_str(&rest[..pos + prefix.len()]);
        out.push_str("[REDACTED]");
        let after = &rest[pos + prefix.len()..];
        let skip = after
            .find(|c: char| {
                c.is_whitespace() || matches!(c, ',' | ';' | '"' | '\'' | ')' | '}' | '&')
            })
            .unwrap_or(after.len());
        rest = &after[skip..];
    }
    out.push_str(rest);
    out
}

fn mask_key_value(input: &str, key_lower: &str) -> String {
    let lower = input.to_ascii_lowercase();
    let mut out = String::with_capacity(input.len());
    let mut cursor = 0usize;
    while let Some(rel) = lower[cursor..].find(key_lower) {
        let start = cursor + rel;
        let val_start = start + key_lower.len();
        out.push_str(&input[cursor..val_start]);
        let after = &input[val_start..];
        let trimmed_ws = after
            .find(|c: char| !c.is_whitespace())
            .unwrap_or(after.len());
        out.push_str(&after[..trimmed_ws]);
        let val_tail = &after[trimmed_ws..];
        let (quote_ch, inner) = match val_tail.chars().next() {
            Some(q @ ('"' | '\'')) => (Some(q), &val_tail[q.len_utf8()..]),
            _ => (None, val_tail),
        };
        if let Some(q) = quote_ch {
            out.push(q);
            out.push_str("[REDACTED]");
            let val_len = inner.find([q, '\r', '\n']).unwrap_or(inner.len());
            cursor = val_start + trimmed_ws + q.len_utf8() + val_len;
        } else {
            out.push_str("[REDACTED]");
            let val_len = val_tail
                .find(|c: char| {
                    c.is_whitespace() || matches!(c, ',' | ';' | '&' | '"' | '\'' | ')' | '}')
                })
                .unwrap_or(val_tail.len());
            cursor = val_start + trimmed_ws + val_len;
        }
    }
    out.push_str(&input[cursor..]);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn redact_masks_tokens_keys_and_bearer_secrets() {
        let raw = "auth failed Bearer eyJabc.def.ghi sk-1234567890 tp-secretkey api_key=abc123 {\"token\":\"tokjson99\",\"api_key\": \"akjson88\",\"authorization\":\"rawauth77\"}\nnext";
        let clean = redact_log_message(raw);
        assert!(!clean.contains("eyJabc"));
        assert!(!clean.contains("1234567890"));
        assert!(!clean.contains("secretkey"));
        assert!(!clean.contains("abc123"));
        assert!(!clean.contains("tokjson99"));
        assert!(!clean.contains("akjson88"));
        assert!(!clean.contains("rawauth77"));
        assert!(!clean.contains('\n'));
        assert!(clean.contains("[REDACTED]"));
    }

    #[test]
    fn rotation_keeps_bounded_backups() {
        let dir =
            std::env::temp_dir().join(format!("tpm-log-rot-{}", uuid::Uuid::new_v4().simple()));
        let line = "2026-12-23T00:00:00Z [ERROR] [test] payload-bytes-1234567890\n";
        for _ in 0..8 {
            write_rotated_line(&dir, "app.log", line, 60, 2);
        }
        assert!(dir.join("app.log").is_file());
        assert!(dir.join("app.log.1").is_file());
        assert!(dir.join("app.log.2").is_file());
        assert!(!dir.join("app.log.3").exists());
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn resolve_log_dir_prefers_writable_exe_dir_else_data_dir() {
        let dir =
            std::env::temp_dir().join(format!("tpm-log-dir-{}", uuid::Uuid::new_v4().simple()));
        let exe_dir = dir.join("exe");
        let data_dir = dir.join("data");
        let _ = fs::create_dir_all(&exe_dir);
        let _ = fs::create_dir_all(&data_dir);
        assert_eq!(
            resolve_log_dir(Some(&exe_dir), &data_dir),
            exe_dir.join("logs")
        );
        assert_eq!(resolve_log_dir(None, &data_dir), data_dir.join("logs"));
        let _ = fs::remove_dir_all(&dir);
    }
}
