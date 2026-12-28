#![forbid(unsafe_code)]

//! Codex plan quota parser and client: Tier 1 live `account/rateLimits/read` JSON-RPC
//! with Tier 2 read-only `~/.codex/sessions/*.jsonl` tail fallback.
//!
//! Privacy invariant: NEVER reads `~/.codex/auth.json` or any OAuth credential file.

use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::time::SystemTime;

use chrono::{DateTime, Utc};
use serde_json::{Map, Value};

use crate::atomic_io::is_unsafe_path;
use crate::providers::common::{optional_number, safe_error};
use crate::providers::models::{
    parse_reset_time, ErrorCategory, ProviderErrorDetail, ProviderResult, QuotaWindow,
    UsageSnapshot,
};

const MAX_TAIL_BYTES: usize = 512 * 1024;
const MAX_LOG_FILES_TO_SCAN: usize = 20;

const AUTH_MARKERS: &[&str] = &[
    "login",
    "unauth",
    "unauthorized",
    "401",
    "not authenticated",
    "not logged in",
];
const NO_PLAN_MARKERS: &[&str] = &["no_plan", "no plan", "api_key", "api key", "no rate limit"];

fn title_case_ascii(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut start = true;
    for ch in s.chars() {
        if ch.is_ascii_alphabetic() {
            if start {
                out.push(ch.to_ascii_uppercase());
                start = false;
            } else {
                out.push(ch.to_ascii_lowercase());
            }
        } else {
            out.push(ch);
            start = true;
        }
    }
    out
}

fn format_codex_plan_name(plan_type: Option<&Value>) -> String {
    let Some(raw) = plan_type.and_then(Value::as_str) else {
        return "Codex".to_string();
    };
    let cleaned = raw.trim();
    if cleaned.is_empty() {
        return "Codex".to_string();
    }
    match cleaned.to_ascii_lowercase().as_str() {
        "plus" => "Codex Plus".to_string(),
        "pro" => "Codex Pro".to_string(),
        "ultra" => "Codex Ultra".to_string(),
        "max" => "Codex Max".to_string(),
        "team" => "Codex Team".to_string(),
        "business" => "Codex Business".to_string(),
        "enterprise" => "Codex Enterprise".to_string(),
        "edu" => "Codex Edu".to_string(),
        "lite" => "Codex Lite".to_string(),
        "go" => "Codex Go".to_string(),
        "free" => "Codex Free".to_string(),
        _ => {
            if cleaned.is_ascii() && cleaned.bytes().all(|b| !b.is_ascii_uppercase()) {
                format!("Codex {}", title_case_ascii(cleaned))
            } else {
                format!("Codex {cleaned}")
            }
        }
    }
}

fn round_half_even_i64(value: f64) -> i64 {
    let floor = value.floor();
    let diff = value - floor;
    if (diff - 0.5).abs() <= 1e-12 {
        let f = floor as i64;
        if f % 2 == 0 {
            f
        } else {
            f + 1
        }
    } else {
        value.round() as i64
    }
}

fn format_window_label(minutes: f64, expected_minutes: i64) -> Option<String> {
    if (minutes - expected_minutes as f64).abs() <= 5.0 {
        return None;
    }
    let whole = round_half_even_i64(minutes);
    if whole <= 0 {
        return None;
    }
    if whole >= 1440 && whole % 1440 == 0 {
        return Some(format!("{} 天", whole / 1440));
    }
    if whole >= 60 && whole % 60 == 0 {
        return Some(format!("{} 小时", whole / 60));
    }
    Some(format!("{whole} 分钟"))
}

fn extract_window(
    bucket: Option<&Value>,
    default_kind: &str,
    expected_minutes: i64,
) -> Option<QuotaWindow> {
    let obj = bucket?.as_object()?;
    let used_val = if obj.contains_key("used_percent") {
        obj.get("used_percent")
    } else {
        obj.get("usedPercent")
    };
    let used_pct = optional_number(used_val)?;
    if used_pct < 0.0 {
        return None;
    }
    let mins_val = if obj.contains_key("window_minutes") {
        obj.get("window_minutes")
    } else {
        obj.get("windowDurationMins")
    };
    let label = optional_number(mins_val).and_then(|m| format_window_label(m, expected_minutes));
    let raw_reset = if obj.contains_key("resets_at") {
        obj.get("resets_at")
    } else {
        obj.get("resetsAt")
    };
    let reset_at = parse_reset_time(raw_reset).ok().flatten();
    QuotaWindow::new(default_kind, used_pct, reset_at, None, None, label).ok()
}

fn has_valid_window(rl: &Map<String, Value>) -> bool {
    extract_window(rl.get("primary"), "five_hour", 300).is_some()
        || extract_window(rl.get("secondary"), "weekly", 10080).is_some()
}

fn unwrap_rate_limits(raw: &Map<String, Value>) -> Option<&Map<String, Value>> {
    let root = raw.get("result").and_then(Value::as_object).unwrap_or(raw);
    if let Some(by_id) = root.get("rateLimitsByLimitId").and_then(Value::as_object) {
        if !by_id.is_empty() {
            if let Some(codex) = by_id.get("codex").and_then(Value::as_object) {
                if has_valid_window(codex) {
                    return Some(codex);
                }
            }
            for val in by_id.values() {
                if let Some(obj) = val.as_object() {
                    if has_valid_window(obj) {
                        return Some(obj);
                    }
                }
            }
        }
    }
    for key in ["rateLimits", "rate_limits"] {
        if let Some(cand) = root.get(key).and_then(Value::as_object) {
            if has_valid_window(cand) {
                return Some(cand);
            }
        }
    }
    if let Some(payload) = root.get("payload").and_then(Value::as_object) {
        let rl = payload
            .get("rate_limits")
            .filter(|v| !v.is_null())
            .or_else(|| payload.get("rateLimits"))
            .and_then(Value::as_object);
        if let Some(cand) = rl {
            if has_valid_window(cand) {
                return Some(cand);
            }
        }
    }
    if has_valid_window(root) {
        return Some(root);
    }
    None
}

/// Classify a JSON-RPC `error` object returned by `codex app-server`.
pub fn classify_codex_rpc_error(resp: &Value) -> ProviderResult<()> {
    let Some(err) = resp
        .as_object()
        .and_then(|o| o.get("error"))
        .and_then(Value::as_object)
    else {
        return Ok(());
    };
    let code = match err.get("code") {
        Some(Value::String(s)) => s.trim().to_string(),
        Some(Value::Number(n)) => n.to_string(),
        _ => String::new(),
    };
    let message = err
        .get("message")
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim()
        .to_string();
    let lowered = format!("{code} {message}").to_ascii_lowercase();
    if matches!(code.as_str(), "-32601" | "method_not_found")
        || lowered.contains("method not found")
        || lowered.contains("unsupported method")
    {
        return Err(ProviderErrorDetail::provider(format!(
            "codex app-server 不支持限流查询方法：{}",
            safe_error(&code, &message)
        )));
    }
    if AUTH_MARKERS.iter().any(|m| lowered.contains(m)) {
        return Err(ProviderErrorDetail::authentication(
            "Codex 未登录 ChatGPT 订阅账号，请先在终端执行 codex login",
        ));
    }
    if NO_PLAN_MARKERS.iter().any(|m| lowered.contains(m)) {
        return Err(ProviderErrorDetail::no_active_plan(
            "当前 Codex 账号暂无 ChatGPT 订阅套餐配额",
        ));
    }
    Err(ProviderErrorDetail::provider(format!(
        "codex app-server 返回错误：{}",
        safe_error(&code, &message)
    )))
}

/// Parse Codex `account/rateLimits/read` or session JSONL `rate_limits` payload into [`UsageSnapshot`].
pub fn parse_codex_rate_limits(
    raw: &Value,
    queried_at: DateTime<Utc>,
) -> ProviderResult<UsageSnapshot> {
    let Some(raw_obj) = raw.as_object() else {
        return Err(ProviderErrorDetail::parse(
            "Codex 配额响应缺少有效的限流窗口",
        ));
    };
    let Some(rl) = unwrap_rate_limits(raw_obj) else {
        return Err(ProviderErrorDetail::parse(
            "Codex 配额响应缺少有效的限流窗口",
        ));
    };
    let mut windows = Vec::new();
    if let Some(primary) = extract_window(rl.get("primary"), "five_hour", 300) {
        windows.push(primary);
    }
    if let Some(secondary) = extract_window(rl.get("secondary"), "weekly", 10080) {
        windows.push(secondary);
    }
    if windows.is_empty() {
        return Err(ProviderErrorDetail::parse(
            "Codex 配额响应缺少有效的限流窗口",
        ));
    }

    let mut plan_type = if rl.contains_key("plan_type") {
        rl.get("plan_type")
    } else {
        rl.get("planType")
    };
    if plan_type.is_none() || plan_type.is_some_and(Value::is_null) {
        let containers = [
            Some(raw_obj),
            raw_obj.get("result").and_then(Value::as_object),
            raw_obj.get("payload").and_then(Value::as_object),
            raw_obj.get("rateLimits").and_then(Value::as_object),
            raw_obj.get("rate_limits").and_then(Value::as_object),
        ];
        for container in containers.into_iter().flatten() {
            let candidate = if container.contains_key("plan_type") {
                container.get("plan_type")
            } else {
                container.get("planType")
            };
            if candidate.is_some_and(|v| !v.is_null()) {
                plan_type = candidate;
                break;
            }
        }
    }

    UsageSnapshot::new(
        "codex_plan",
        Some(format_codex_plan_name(plan_type)),
        queried_at,
        windows,
    )
}

/// Scan JSONL lines in reverse and return the newest valid `rate_limits` object and timestamp.
pub fn extract_latest_rate_limits_from_jsonl_lines<'a, I>(
    lines: I,
) -> Option<(Value, Option<DateTime<Utc>>)>
where
    I: IntoIterator<Item = &'a str>,
{
    let buffered: Vec<&str> = lines.into_iter().collect();
    let mut fallback: Option<(Value, Option<DateTime<Utc>>)> = None;
    for line in buffered.into_iter().rev() {
        if !line.contains("rate_limits") {
            continue;
        }
        let text = line.trim();
        if text.is_empty() {
            continue;
        }
        let Ok(Value::Object(obj)) = serde_json::from_str::<Value>(text) else {
            continue;
        };
        let payload = obj.get("payload").and_then(Value::as_object);
        let rl_opt = if obj.get("type").and_then(Value::as_str) == Some("event_msg") {
            match payload {
                Some(p) if p.get("type").and_then(Value::as_str) == Some("token_count") => {
                    p.get("rate_limits").and_then(Value::as_object)
                }
                _ => None,
            }
        } else if let Some(p_rl) = payload
            .and_then(|p| p.get("rate_limits"))
            .and_then(Value::as_object)
        {
            Some(p_rl)
        } else {
            obj.get("rate_limits").and_then(Value::as_object)
        };

        let Some(rl) = rl_opt else {
            continue;
        };
        if !has_valid_window(rl) {
            continue;
        }
        let ts = parse_reset_time(obj.get("timestamp")).ok().flatten();
        let limit_id = rl
            .get("limit_id")
            .or_else(|| rl.get("limitId"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_ascii_lowercase();
        if limit_id.is_empty() || limit_id == "codex" {
            return Some((Value::Object(rl.clone()), ts));
        }
        if fallback.is_none() {
            fallback = Some((Value::Object(rl.clone()), ts));
        }
    }
    fallback
}

fn collect_jsonl_files(dir: &Path, out: &mut Vec<(PathBuf, SystemTime)>) {
    if is_unsafe_path(dir) {
        return;
    }
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if is_unsafe_path(&path) {
            continue;
        }
        let Ok(meta) = fs::symlink_metadata(&path) else {
            continue;
        };
        if meta.is_dir() {
            collect_jsonl_files(&path, out);
        } else if meta.is_file()
            && path
                .extension()
                .and_then(|e| e.to_str())
                .is_some_and(|e| e.eq_ignore_ascii_case("jsonl"))
        {
            let mtime = meta.modified().unwrap_or(SystemTime::UNIX_EPOCH);
            out.push((path, mtime));
        }
    }
}

/// Read-only tail scan of `sessions_root` (e.g. `~/.codex/sessions`) for `rate_limits`.
/// Never reads `auth.json` and rejects symlinks / unsafe reparse points.
pub fn read_codex_session_rate_limits(
    sessions_root: &Path,
) -> Option<(Value, Option<DateTime<Utc>>)> {
    read_codex_session_rate_limits_multi(std::slice::from_ref(&sessions_root.to_path_buf()))
}

/// Read-only tail scan across multiple session roots (e.g. primary + Orca runtime sessions).
pub fn read_codex_session_rate_limits_multi(
    roots: &[PathBuf],
) -> Option<(Value, Option<DateTime<Utc>>)> {
    let mut seen_roots = std::collections::HashSet::new();
    let mut files = Vec::new();
    for root in roots {
        let key = root
            .to_string_lossy()
            .replace('\\', "/")
            .to_ascii_lowercase();
        if !seen_roots.insert(key) || is_unsafe_path(root) || !root.is_dir() {
            continue;
        }
        collect_jsonl_files(root, &mut files);
    }
    crate::small_sort::sort_by_key(&mut files, |a| std::cmp::Reverse(a.1));
    let mut seen_files = std::collections::HashSet::new();
    for (path, _) in files
        .into_iter()
        .filter(|(p, _)| seen_files.insert(p.clone()))
        .take(MAX_LOG_FILES_TO_SCAN)
    {
        if is_unsafe_path(&path) {
            continue;
        }
        let Ok(mut fh) = File::open(&path) else {
            continue;
        };
        let Ok(len) = fh.seek(SeekFrom::End(0)) else {
            continue;
        };
        let start = len.saturating_sub(MAX_TAIL_BYTES as u64);
        if fh.seek(SeekFrom::Start(start)).is_err() {
            continue;
        }
        let mut raw = Vec::new();
        if fh
            .take(MAX_TAIL_BYTES as u64)
            .read_to_end(&mut raw)
            .is_err()
        {
            continue;
        }
        let text = String::from_utf8_lossy(&raw);
        let mut lines: Vec<&str> = text.lines().collect();
        if start > 0 && !lines.is_empty() {
            lines.remove(0);
        }
        if let Some(hit) = extract_latest_rate_limits_from_jsonl_lines(lines) {
            return Some(hit);
        }
    }
    None
}

/// Abstraction for Tier 1 live `codex app-server` JSON-RPC invocation.
pub trait CodexRpcSource: Send + Sync {
    fn read_rate_limits(&self) -> ProviderResult<Value>;
}

pub struct CodexClient<R: CodexRpcSource> {
    rpc_source: R,
    session_roots: Vec<PathBuf>,
    last_live_queried_at: Option<DateTime<Utc>>,
}

impl<R: CodexRpcSource> CodexClient<R> {
    pub fn new(rpc_source: R, sessions_root: Option<PathBuf>) -> Self {
        Self::with_session_roots(rpc_source, sessions_root.into_iter().collect())
    }

    pub fn with_session_roots(rpc_source: R, session_roots: Vec<PathBuf>) -> Self {
        Self {
            rpc_source,
            session_roots,
            last_live_queried_at: None,
        }
    }

    pub fn with_last_live_queried_at(mut self, ts: Option<DateTime<Utc>>) -> Self {
        self.last_live_queried_at = ts;
        self
    }

    pub fn last_live_queried_at(&self) -> Option<DateTime<Utc>> {
        self.last_live_queried_at
    }

    pub fn query(&mut self, now: DateTime<Utc>) -> ProviderResult<UsageSnapshot> {
        let tier1_err = match self.rpc_source.read_rate_limits() {
            Ok(raw) => match classify_codex_rpc_error(&raw)
                .and_then(|()| parse_codex_rate_limits(&raw, now))
            {
                Ok(snap) => {
                    self.last_live_queried_at = Some(snap.queried_at);
                    return Ok(snap);
                }
                Err(err) => err,
            },
            Err(err) => err,
        };

        if matches!(
            tier1_err.category,
            ErrorCategory::Authentication | ErrorCategory::NoActivePlan
        ) {
            return Err(tier1_err);
        }

        if !self.session_roots.is_empty() {
            if let Some((rl, ts)) = read_codex_session_rate_limits_multi(&self.session_roots) {
                let observed_at = ts.unwrap_or(now);
                if let Ok(snap) = parse_codex_rate_limits(&rl, observed_at) {
                    let regressed = self
                        .last_live_queried_at
                        .is_some_and(|prev| snap.queried_at < prev);
                    let expired = !snap.windows.is_empty()
                        && snap
                            .windows
                            .iter()
                            .all(|w| w.reset_at.is_some_and(|r| r <= now));
                    if !regressed && !expired {
                        return Ok(snap);
                    }
                }
            }
        }

        Err(tier1_err)
    }

    pub fn query_all(
        &mut self,
        plan_scope: &str,
        now: DateTime<Utc>,
    ) -> ProviderResult<Vec<UsageSnapshot>> {
        if !matches!(plan_scope, "all" | "codex_plan") {
            return Err(ProviderErrorDetail::configuration(format!(
                "Codex 不支持套餐范围：{plan_scope}"
            )));
        }
        Ok(vec![self.query(now)?])
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rl_line(used: u32, ts: &str) -> String {
        format!("{{\"type\":\"event_msg\",\"timestamp\":\"{ts}\",\"payload\":{{\"type\":\"token_count\",\"rate_limits\":{{\"primary\":{{\"used_percent\":{used},\"window_minutes\":300}}}}}}}}\n")
    }

    fn pct(h: &Option<(Value, Option<DateTime<Utc>>)>) -> Option<u64> {
        h.as_ref()?.0["primary"]["used_percent"].as_u64()
    }

    #[test]
    fn multi_root_picks_newest_respects_file_cap_and_tail_limit() {
        let base = std::env::temp_dir().join(format!("tpm-cx-{}", uuid::Uuid::new_v4().simple()));
        let (r1, r2) = (base.join("p"), base.join("orca").join("sessions"));
        let (cap, tail) = (base.join("cap"), base.join("tail"));
        for d in [&r1, &r2, &cap, &tail] {
            let _ = fs::create_dir_all(d);
        }
        let _ = fs::write(r1.join("a.jsonl"), rl_line(11, "2026-12-28T01:00:00Z"));
        let _ = fs::write(r2.join("x.txt"), rl_line(99, "2026-12-28T09:00:00Z"));
        std::thread::sleep(std::time::Duration::from_millis(25));
        let _ = fs::write(r2.join("b.jsonl"), rl_line(44, "2026-12-28T02:00:00Z"));
        let roots = vec![r1, r2.clone(), r2, base.join("missing")];
        assert_eq!(pct(&read_codex_session_rate_limits_multi(&roots)), Some(44));
        let _ = fs::write(cap.join("00.jsonl"), rl_line(77, "2026-12-28T03:00:00Z"));
        std::thread::sleep(std::time::Duration::from_millis(25));
        for i in 0..MAX_LOG_FILES_TO_SCAN {
            let _ = fs::write(cap.join(format!("{i:02}.jsonl")), "{}\n");
        }
        assert!(read_codex_session_rate_limits_multi(&[cap]).is_none());
        let pad = format!("{}\n", "x".repeat(MAX_TAIL_BYTES + 16 * 1024));
        let _ = fs::write(
            tail.join("a.jsonl"),
            format!("{}{pad}", rl_line(55, "2026-12-28T04:00:00Z")),
        );
        assert!(read_codex_session_rate_limits_multi(std::slice::from_ref(&tail)).is_none());
        let _ = fs::write(
            tail.join("b.jsonl"),
            format!("{pad}{}", rl_line(66, "2026-12-28T05:00:00Z")),
        );
        assert_eq!(
            pct(&read_codex_session_rate_limits_multi(&[tail])),
            Some(66)
        );
        let _ = fs::remove_dir_all(&base);
    }
}
