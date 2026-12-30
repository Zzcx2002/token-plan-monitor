#![forbid(unsafe_code)]

//! Pure-Chinese plan view formatting, strict RFC3339 per-window expiry evaluation,
//! and sanitized offline cache metadata helpers (Wave R10C).

use crate::presentation::labels::sanitize_display_label;
use crate::providers::models::{
    extract_plan_tier, ErrorCategory, ProviderErrorDetail, UsageSnapshot,
};
#[cfg(test)]
use chrono::FixedOffset;
use chrono::{DateTime, Local, Utc};
use serde_json::Value;

use crate::runtime::collector_history_io::format_reset_countdown;
use crate::runtime::plan_projection::{project_window_burn_rate, window_time_progress};
use crate::runtime::state::{PlanAccountView, WindowQuotaView};

pub const RESET_PENDING_LABEL: &str = "重置待确认";
pub const RESET_PENDING_LONG: &str = "重置时间已过，等待同步";
pub const RESET_SOON_LABEL: &str = "即将重置";

fn is_bare_iso_date(s: &str) -> bool {
    let b = s.as_bytes();
    b.len() == 10
        && b[4] == b'-'
        && b[7] == b'-'
        && b[0..4].iter().all(u8::is_ascii_digit)
        && b[5..7].iter().all(u8::is_ascii_digit)
        && b[8..10].iter().all(u8::is_ascii_digit)
}

fn is_unit_char(c: char) -> bool {
    "dDhHmMsS天小时分钟秒".contains(c)
}

fn is_valid_relative_countdown(s: &str) -> bool {
    let t = s.trim();
    !t.is_empty()
        && !is_bare_iso_date(t)
        && t.bytes().any(|b| b.is_ascii_digit())
        && t.chars().any(is_unit_char)
        && t.chars()
            .all(|c| c.is_ascii_digit() || c.is_whitespace() || c == '<' || is_unit_char(c))
}

/// Normalize reset label without appending `" 后重置"` to special states or bare dates.
pub fn format_reset_after(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let no_suffix = trimmed
        .strip_suffix("后重置")
        .map_or(trimmed, str::trim_end);
    let clean = match no_suffix {
        RESET_PENDING_LABEL | RESET_PENDING_LONG => return RESET_PENDING_LABEL.to_string(),
        RESET_SOON_LABEL => return RESET_SOON_LABEL.to_string(),
        s => s.strip_prefix("重置").map_or(s, str::trim_start).trim(),
    };
    match clean {
        "" => String::new(),
        RESET_PENDING_LABEL | RESET_PENDING_LONG => RESET_PENDING_LABEL.to_string(),
        RESET_SOON_LABEL => RESET_SOON_LABEL.to_string(),
        s if is_bare_iso_date(s) || !is_valid_relative_countdown(s) => s.to_string(),
        s => format!("{s} 后重置"),
    }
}

/// Strictly parse full RFC3339 timestamps into UTC (never truncates to `YYYY-MM-DD`).
pub(crate) fn parse_rfc3339_utc(raw: &str) -> Option<DateTime<Utc>> {
    let trimmed = raw.trim();
    (!trimmed.is_empty())
        .then(|| {
            DateTime::parse_from_rfc3339(trimmed)
                .ok()
                .map(|dt| dt.with_timezone(&Utc))
        })
        .flatten()
}

/// Evaluate one window's `(reset_label, risk)` against `now` (`reset_at <= now` -> `"重置待确认"`).
pub(crate) fn evaluate_window_reset(
    reset_at: Option<DateTime<Utc>>,
    now: DateTime<Utc>,
) -> (String, String) {
    let Some(ts) = reset_at else {
        return (String::new(), String::new());
    };
    if ts <= now {
        return (
            RESET_PENDING_LABEL.to_string(),
            RESET_PENDING_LABEL.to_string(),
        );
    }
    let secs = (ts - now).num_seconds();
    if secs < 60 {
        ("< 1m".to_string(), String::new())
    } else {
        (format_reset_countdown(secs), String::new())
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

fn default_window_label(kind: &str) -> String {
    match kind {
        "five_hour" => "5 小时".to_string(),
        "weekly" | "seven_day" => "每周".to_string(),
        "monthly" => "每月".to_string(),
        other => sanitize_display_label(other),
    }
}

/// Convert a live or Tier 2 [`UsageSnapshot`] into a [`PlanAccountView`] with per-window expiry.
pub fn snapshot_to_plan_view(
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
            let tone = classify_tone(
                w.remaining_percent().clamp(0.0, 100.0),
                threshold_pct,
                &mut worst,
            );
            let (reset_label, risk) = evaluate_window_reset(w.reset_at, now);
            let proj = project_window_burn_rate(&w.kind, w.used_percent, w.reset_at, now);
            let time_progress = proj
                .and_then(|p| p.time_progress)
                .or_else(|| window_time_progress(&w.kind, w.reset_at, now));
            WindowQuotaView {
                label: w
                    .label
                    .clone()
                    .unwrap_or_else(|| default_window_label(&w.kind)),
                used_percent: w.used_percent,
                tone: tone.to_string(),
                risk,
                threshold_percent: threshold_pct,
                reset_label,
                quota: w.quota.filter(|v| v.is_finite() && *v >= 0.0),
                used: w.used.filter(|v| v.is_finite() && *v >= 0.0),
                burn_rate_pct_per_hour: proj.map(|p| p.rate_pct_per_hour),
                eta_seconds: proj.and_then(|p| p.eta_seconds),
                time_progress,
            }
        })
        .collect();
    let plan_tier = extract_plan_tier(snap.plan_name.as_deref(), &snap.plan_type);
    let plan_tier_source = plan_tier.as_ref().map(|_| "parsed".to_string());
    PlanAccountView {
        id: account_id.into(),
        name: name.into(),
        brand_id: brand_id.into(),
        tone: worst.into(),
        windows,
        last_error: None,
        is_stale: false,
        stale_hint: None,
        updated_hint: None,
        plan_name: snap.plan_name.clone(),
        plan_tier,
        plan_tier_source,
    }
}

/// Format `"上次更新 MM-DD HH:MM"` with an explicit offset.
#[cfg(test)]
pub(crate) fn format_updated_hint_with_offset(
    queried_at: DateTime<Utc>,
    offset: FixedOffset,
) -> String {
    queried_at
        .with_timezone(&offset)
        .format("上次更新 %m-%d %H:%M")
        .to_string()
}

pub(crate) fn format_updated_hint(queried_at: DateTime<Utc>) -> String {
    queried_at
        .with_timezone(&Local)
        .format("上次更新 %m-%d %H:%M")
        .to_string()
}

/// Format `"缓存 · HH:MM"` with an explicit offset.
#[cfg(test)]
pub(crate) fn format_compact_updated_hint_with_offset(
    queried_at: DateTime<Utc>,
    offset: FixedOffset,
) -> String {
    queried_at
        .with_timezone(&offset)
        .format("缓存 · %H:%M")
        .to_string()
}

pub(crate) fn format_compact_updated_hint(queried_at: DateTime<Utc>) -> String {
    queried_at
        .with_timezone(&Local)
        .format("缓存 · %H:%M")
        .to_string()
}

/// Map a refresh error into a sanitized pure-Chinese tooltip string (never echoes raw details).
pub(crate) fn format_stale_hint(provider: &str, err: Option<&ProviderErrorDetail>) -> String {
    match err.map(|e| e.category) {
        Some(ErrorCategory::Authentication) => "未登录或会话已过期，展示最近缓存",
        Some(ErrorCategory::Configuration) if matches!(provider, "antigravity" | "codex") => {
            "未安装命令行工具，展示最近缓存"
        }
        Some(ErrorCategory::Configuration) => "账号配置未完成，展示最近缓存",
        Some(ErrorCategory::NoActivePlan) => "当前账号暂无活跃套餐，展示最近缓存",
        Some(ErrorCategory::Parse) => "响应格式异常，展示最近缓存",
        Some(ErrorCategory::Network | ErrorCategory::TransientProvider)
            if provider == "antigravity" =>
        {
            "客户端未运行或刷新超时，展示最近缓存"
        }
        Some(ErrorCategory::Network | ErrorCategory::TransientProvider) => {
            "刷新超时或网络异常，展示最近缓存"
        }
        _ => "暂时无法刷新，展示最近缓存",
    }
    .to_string()
}

/// Offline cached snapshot view bundled with non-error cache timestamps and sanitized hint.
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct CachedPlanViewMeta {
    pub(crate) view: PlanAccountView,
    pub(crate) queried_at: Option<DateTime<Utc>>,
    pub(crate) updated_hint: Option<String>,
    pub(crate) compact_updated_hint: Option<String>,
    pub(crate) stale_hint: String,
}

fn extract_snapshot_object(raw: &Value) -> Option<&Value> {
    if let Some(s) = raw
        .get("snapshot")
        .filter(|s| s.get("windows").and_then(Value::as_array).is_some())
    {
        return Some(s);
    }
    if let Some(m) = raw.get("snapshots").and_then(Value::as_object) {
        if let Some(v) = m
            .values()
            .find(|v| v.get("windows").and_then(Value::as_array).is_some())
        {
            return Some(v);
        }
    }
    raw.get("windows").and_then(Value::as_array).map(|_| raw)
}

/// Build an honest offline [`CachedPlanViewMeta`] using full RFC3339 `reset_at` and `queried_at`.
#[allow(clippy::too_many_arguments)]
pub(crate) fn cached_json_to_plan_view(
    raw: &Value,
    provider: &str,
    account_id: &str,
    name: &str,
    brand_id: &str,
    threshold_pct: f64,
    now: DateTime<Utc>,
    err: Option<&ProviderErrorDetail>,
) -> Option<CachedPlanViewMeta> {
    let snap = extract_snapshot_object(raw)?;
    let arr = snap.get("windows").and_then(Value::as_array)?;
    let queried_at = snap
        .get("queried_at")
        .or_else(|| raw.get("queried_at"))
        .and_then(Value::as_str)
        .and_then(parse_rfc3339_utc);
    let mut worst = "ok";
    let windows = arr
        .iter()
        .map(|w| {
            let used = w
                .get("used_percent")
                .and_then(Value::as_f64)
                .filter(|v| v.is_finite())
                .map_or(0.0, |v| v.clamp(0.0, 100.0));
            let kind = w.get("kind").and_then(Value::as_str).unwrap_or("window");
            let label = w
                .get("label")
                .and_then(Value::as_str)
                .map(sanitize_display_label)
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| default_window_label(kind));
            let tone = classify_tone((100.0 - used).clamp(0.0, 100.0), threshold_pct, &mut worst);
            let reset_at = w
                .get("reset_at")
                .and_then(Value::as_str)
                .and_then(parse_rfc3339_utc);
            let (reset_label, risk) = evaluate_window_reset(reset_at, now);
            let ref_now = queried_at.unwrap_or(now);
            let proj = project_window_burn_rate(kind, used, reset_at, ref_now);
            let time_progress = proj
                .and_then(|p| p.time_progress)
                .or_else(|| window_time_progress(kind, reset_at, ref_now));
            WindowQuotaView {
                label,
                used_percent: used,
                tone: tone.into(),
                risk,
                threshold_percent: threshold_pct,
                reset_label,
                quota: w
                    .get("quota")
                    .and_then(Value::as_f64)
                    .filter(|v| v.is_finite() && *v >= 0.0),
                used: w
                    .get("used")
                    .and_then(Value::as_f64)
                    .filter(|v| v.is_finite() && *v >= 0.0),
                burn_rate_pct_per_hour: proj.map(|p| p.rate_pct_per_hour),
                eta_seconds: proj.and_then(|p| p.eta_seconds),
                time_progress,
            }
        })
        .collect();
    let updated_hint = queried_at.map(format_updated_hint);
    let compact_updated_hint = queried_at.map(format_compact_updated_hint);
    let stale_hint = format_stale_hint(provider, err);
    let plan_name = snap
        .get("plan_name")
        .and_then(Value::as_str)
        .map(sanitize_display_label)
        .filter(|s| !s.is_empty());
    let plan_type = snap.get("plan_type").and_then(Value::as_str).unwrap_or("");
    let plan_tier = if provider == "volcengine" && plan_type == "coding_plan" {
        None
    } else {
        extract_plan_tier(plan_name.as_deref(), plan_type)
    };
    let plan_tier_source = plan_tier.as_ref().map(|_| "parsed".to_string());
    let view = PlanAccountView {
        id: account_id.into(),
        name: name.into(),
        brand_id: brand_id.into(),
        tone: worst.into(),
        windows,
        last_error: None,
        is_stale: true,
        stale_hint: Some(stale_hint.clone()),
        updated_hint: updated_hint.clone(),
        plan_name,
        plan_tier,
        plan_tier_source,
    };
    Some(CachedPlanViewMeta {
        view,
        queried_at,
        updated_hint,
        compact_updated_hint,
        stale_hint,
    })
}

/// Derive a compact `"缓存 · HH:MM"` label for desktop cards from a stale `PlanAccountView`.
pub fn compact_updated_hint_from_plan(acc: &PlanAccountView) -> Option<String> {
    if !acc.is_stale {
        return None;
    }
    let Some(raw) = acc.updated_hint.as_deref() else {
        return Some("缓存".to_string());
    };
    let trimmed = raw.trim();
    if trimmed.starts_with("缓存 ·") {
        return Some(trimmed.to_string());
    }
    if let Some(tok) = trimmed.split_whitespace().last() {
        let b = tok.as_bytes();
        if b.len() == 5
            && b[2] == b':'
            && b[0].is_ascii_digit()
            && b[1].is_ascii_digit()
            && b[3].is_ascii_digit()
            && b[4].is_ascii_digit()
        {
            return Some(format!("缓存 · {tok}"));
        }
    }
    Some("缓存".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn utc(iso: &str) -> DateTime<Utc> {
        DateTime::parse_from_rfc3339(iso)
            .map(|d| d.with_timezone(&Utc))
            .unwrap_or_else(|_| Utc::now())
    }

    #[test]
    fn format_reset_after_and_expiry_rules() {
        for (raw, exp) in [
            ("", ""),
            ("   ", ""),
            ("重置待确认", "重置待确认"),
            ("重置时间已过，等待同步", "重置待确认"),
            ("即将重置", "即将重置"),
            ("即将重置 后重置", "即将重置"),
            ("2026-12-28", "2026-12-28"),
            ("2026-12-28 后重置", "2026-12-28"),
            ("2h14m", "2h14m 后重置"),
            ("3d06h 后重置", "3d06h 后重置"),
            ("< 1m", "< 1m 后重置"),
            ("重置 45m 后重置", "45m 后重置"),
            ("3 小时", "3 小时 后重置"),
            ("已同步", "已同步"),
        ] {
            assert_eq!(format_reset_after(raw), exp);
        }
        let now = utc("2026-12-28T08:00:00Z");
        assert_eq!(evaluate_window_reset(None, now), ("".into(), "".into()));
        assert_eq!(
            evaluate_window_reset(Some(now), now),
            ("重置待确认".into(), "重置待确认".into())
        );
        assert_eq!(
            evaluate_window_reset(Some(utc("2026-12-28T08:00:30Z")), now),
            ("< 1m".into(), "".into())
        );
        assert_eq!(
            evaluate_window_reset(Some(utc("2026-12-28T10:15:00Z")), now),
            ("2h15m".into(), "".into())
        );
    }

    #[test]
    fn cached_json_and_offline_hints_redact_pii() {
        let now = utc("2026-12-28T08:00:00Z");
        let raw = json!({"schema_version":1,"snapshot":{"plan_type":"codex_plan","queried_at":"2026-12-28T06:30:00Z","windows":[{"kind":"five_hour","used_percent":40.0,"reset_at":"2026-12-28T07:59:59Z"},{"kind":"weekly","used_percent":20.0,"reset_at":"2026-12-30T08:00:00Z"}]}});
        let err = ProviderErrorDetail::network(
            "raw {\"email\":\"secret@example.invalid\",\"id\":\"123\"}",
        );
        let meta =
            cached_json_to_plan_view(&raw, "codex", "c1", "Codex", "codex", 10.0, now, Some(&err));
        assert!(meta.is_some());
        if let Some(m) = meta {
            assert!(m.view.is_stale && m.view.last_error.is_none());
            assert_eq!(m.queried_at, Some(utc("2026-12-28T06:30:00Z")));
            assert_eq!(
                (
                    m.view.windows[0].risk.as_str(),
                    m.view.windows[0].reset_label.as_str()
                ),
                ("重置待确认", "重置待确认")
            );
            assert_eq!(
                (
                    m.view.windows[1].risk.as_str(),
                    m.view.windows[1].reset_label.as_str()
                ),
                ("", "2d0h")
            );
            assert!(
                !m.stale_hint.contains("secret@example.invalid") && !m.stale_hint.contains('{')
            );
        }
        let Some(off) = FixedOffset::east_opt(8 * 3600) else {
            return;
        };
        let ts = utc("2026-12-28T06:30:00Z");
        assert_eq!(
            format_updated_hint_with_offset(ts, off),
            "上次更新 12-28 14:30"
        );
        assert_eq!(
            format_compact_updated_hint_with_offset(ts, off),
            "缓存 · 14:30"
        );
        let auth = ProviderErrorDetail::authentication("tok-secret alice@example.invalid");
        let cfg = ProviderErrorDetail::configuration("missing acct-9");
        for (p, e, exp) in [
            (
                "antigravity",
                Some(&auth),
                "未登录或会话已过期，展示最近缓存",
            ),
            ("antigravity", Some(&cfg), "未安装命令行工具，展示最近缓存"),
            ("codex", Some(&cfg), "未安装命令行工具，展示最近缓存"),
            ("volcengine", Some(&cfg), "账号配置未完成，展示最近缓存"),
            ("bailian", Some(&cfg), "账号配置未完成，展示最近缓存"),
            ("xiaomi_mimo", Some(&cfg), "账号配置未完成，展示最近缓存"),
            (
                "antigravity",
                Some(&err),
                "客户端未运行或刷新超时，展示最近缓存",
            ),
            ("codex", Some(&err), "刷新超时或网络异常，展示最近缓存"),
            ("codex", None, "暂时无法刷新，展示最近缓存"),
        ] {
            let h = format_stale_hint(p, e);
            assert_eq!(h, exp);
            assert!(
                !h.contains("tok-secret")
                    && !h.contains("alice@example.invalid")
                    && !h.contains('_')
                    && !h.contains('\u{2192}')
            );
        }
        let clamp_raw = json!({"windows":[{"kind":"five_hour","used_percent":150.0},{"kind":"weekly","used_percent":-12.0}]});
        let clamped = cached_json_to_plan_view(
            &clamp_raw,
            "volcengine",
            "v1",
            "Volc",
            "volcengine",
            10.0,
            now,
            None,
        );
        assert!(clamped.is_some());
        if let Some(m) = clamped {
            assert_eq!(m.view.windows[0].used_percent, 100.0);
            assert_eq!(m.view.windows[1].used_percent, 0.0);
        }
    }
}
