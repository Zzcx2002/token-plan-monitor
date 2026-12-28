#![forbid(unsafe_code)]

//! Pure zero-I/O parser for headless `agy --no-server usage --json` output.
//! Never echoes raw JSON, email addresses, account IDs, or credentials in errors.

use chrono::{DateTime, Utc};
use serde_json::{Map, Value};

use crate::providers::antigravity_parser::round_half_even_2dp;
use crate::providers::models::{ProviderErrorDetail, ProviderResult, QuotaWindow, UsageSnapshot};

const AUTH_MARKERS: &[&str] = &[
    "unauth",
    "login",
    "not_logged_in",
    "not logged in",
    "auth",
    "forbidden",
    "401",
    "403",
    "sign_in",
    "signin",
    "credential",
    "expired",
];

fn normalize_remaining_fraction(value: f64) -> Option<f64> {
    if !value.is_finite() {
        return None;
    }
    Some(value.clamp(0.0, 1.0))
}

fn parse_remaining_fraction(value: Option<&Value>) -> Option<f64> {
    match value? {
        Value::Number(num) => normalize_remaining_fraction(num.as_f64()?),
        _ => None,
    }
}

fn parse_strict_rfc3339(value: Option<&Value>) -> Option<DateTime<Utc>> {
    let text = value?.as_str()?.trim();
    if text.is_empty() {
        return None;
    }
    DateTime::parse_from_rfc3339(text)
        .ok()
        .map(|dt| dt.with_timezone(&Utc))
}

fn contains_openai_o_series(lower: &str) -> bool {
    let bytes = lower.as_bytes();
    for i in 0..bytes.len().saturating_sub(1) {
        if bytes[i] == b'o' && matches!(bytes[i + 1], b'3' | b'4') {
            let left_ok = i == 0 || !bytes[i - 1].is_ascii_alphanumeric();
            let right_ok = i + 2 >= bytes.len() || !bytes[i + 2].is_ascii_alphanumeric();
            if left_ok && right_ok {
                return true;
            }
        }
    }
    false
}

fn is_third_party_group(group: &Map<String, Value>, buckets: &[Value]) -> bool {
    let name = group.get("name").and_then(Value::as_str).unwrap_or("");
    let display = group
        .get("displayName")
        .and_then(Value::as_str)
        .unwrap_or("");
    let desc = group
        .get("description")
        .and_then(Value::as_str)
        .unwrap_or("");
    let text = format!("{name} {display} {desc}").to_ascii_lowercase();
    if ["claude", "gpt", "sonnet", "opus", "haiku"]
        .iter()
        .any(|k| text.contains(k))
        || contains_openai_o_series(&text)
    {
        return true;
    }
    buckets.iter().any(|b| {
        b.as_object()
            .and_then(|o| o.get("id").or_else(|| o.get("bucketId")))
            .and_then(Value::as_str)
            .is_some_and(|s| s.trim().to_ascii_lowercase().starts_with("3p"))
    })
}

fn bucket_window_kind(bucket: &Map<String, Value>) -> Option<&'static str> {
    let win = bucket
        .get("window")
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    let bid = bucket
        .get("id")
        .or_else(|| bucket.get("bucketId"))
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    if matches!(win.as_str(), "5h" | "five_hour" | "5_hour") || bid.contains("5h") {
        return Some("five_hour");
    }
    if matches!(win.as_str(), "weekly" | "week" | "7d") || bid.contains("weekly") {
        return Some("weekly");
    }
    None
}

fn is_tighter(
    candidate: (f64, Option<DateTime<Utc>>),
    current: Option<(f64, Option<DateTime<Utc>>)>,
) -> bool {
    let Some(cur) = current else {
        return true;
    };
    if candidate.0 != cur.0 {
        return candidate.0 > cur.0;
    }
    match (candidate.1, cur.1) {
        (None, _) => false,
        (Some(_), None) => true,
        (Some(a), Some(b)) => a < b,
    }
}

fn pick_tighter(
    current: Option<(f64, Option<DateTime<Utc>>)>,
    candidate: (f64, Option<DateTime<Utc>>),
) -> Option<(f64, Option<DateTime<Utc>>)> {
    if is_tighter(candidate, current) {
        Some(candidate)
    } else {
        current
    }
}

fn classify_non_success(obj: &Map<String, Value>) -> ProviderErrorDetail {
    let mut probe = String::new();
    for key in ["status", "error", "message"] {
        match obj.get(key) {
            Some(Value::String(s)) => {
                probe.push(' ');
                probe.push_str(s);
            }
            Some(Value::Object(inner)) => {
                for sub in ["code", "status", "message"] {
                    if let Some(Value::String(s)) = inner.get(sub) {
                        probe.push(' ');
                        probe.push_str(s);
                    }
                }
            }
            _ => {}
        }
    }
    let lowered = probe.to_ascii_lowercase();
    if AUTH_MARKERS.iter().any(|m| lowered.contains(m)) {
        ProviderErrorDetail::authentication("Antigravity CLI 未登录或会话已过期，请先完成登录")
    } else {
        ProviderErrorDetail::transient("Antigravity CLI 查询未成功，请稍后重试", None)
    }
}

fn push_window(
    windows: &mut Vec<QuotaWindow>,
    kind: &str,
    used_percent: f64,
    reset_at: Option<DateTime<Utc>>,
    label: &str,
) {
    if let Ok(w) = QuotaWindow::new(
        kind,
        used_percent,
        reset_at,
        None,
        None,
        Some(label.to_string()),
    ) {
        windows.push(w);
    }
}

/// Parse raw JSON text returned by `agy --no-server usage --json`.
pub fn parse_agy_usage_json(raw: &str, queried_at: DateTime<Utc>) -> ProviderResult<UsageSnapshot> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err(ProviderErrorDetail::parse("Antigravity CLI 输出为空"));
    }
    let val: Value = serde_json::from_str(trimmed)
        .map_err(|_| ProviderErrorDetail::parse("Antigravity CLI 输出不是有效 JSON"))?;
    parse_agy_usage_value(&val, queried_at)
}

/// Parse a decoded JSON value returned by `agy --no-server usage --json`.
pub fn parse_agy_usage_value(
    val: &Value,
    queried_at: DateTime<Utc>,
) -> ProviderResult<UsageSnapshot> {
    let Some(obj) = val.as_object() else {
        return Err(ProviderErrorDetail::parse(
            "Antigravity CLI 输出不是有效 JSON",
        ));
    };
    if obj.get("status").and_then(Value::as_str) != Some("SUCCESS") {
        return Err(classify_non_success(obj));
    }
    let Some(groups) = obj
        .get("command")
        .and_then(Value::as_object)
        .and_then(|c| c.get("data"))
        .and_then(Value::as_object)
        .and_then(|d| d.get("groups"))
        .and_then(Value::as_array)
    else {
        return Err(ProviderErrorDetail::parse(
            "Antigravity CLI 输出缺少配额分组数据",
        ));
    };

    let mut primary_5h = None;
    let mut primary_weekly = None;
    let mut tp_5h = None;
    let mut tp_weekly = None;
    let mut tp_tightest = None;
    let mut has_third_party = false;

    for g in groups {
        let Some(group) = g.as_object() else {
            continue;
        };
        let Some(buckets) = group.get("buckets").and_then(Value::as_array) else {
            continue;
        };
        let is_3p = is_third_party_group(group, buckets);
        if is_3p {
            has_third_party = true;
        }
        for b in buckets {
            let Some(bucket) = b.as_object() else {
                continue;
            };
            let Some(frac) = parse_remaining_fraction(bucket.get("remaining_fraction")) else {
                continue;
            };
            let reset_at = parse_strict_rfc3339(bucket.get("reset_time"));
            let entry = (
                round_half_even_2dp(((1.0 - frac) * 100.0).clamp(0.0, 100.0)),
                reset_at,
            );
            let kind = bucket_window_kind(bucket);
            if is_3p {
                tp_tightest = pick_tighter(tp_tightest, entry);
                match kind {
                    Some("five_hour") => tp_5h = pick_tighter(tp_5h, entry),
                    Some("weekly") => tp_weekly = pick_tighter(tp_weekly, entry),
                    _ => {}
                }
            } else {
                match kind {
                    Some("five_hour") => primary_5h = pick_tighter(primary_5h, entry),
                    Some("weekly") => primary_weekly = pick_tighter(primary_weekly, entry),
                    _ => {}
                }
            }
        }
    }

    let mut windows = Vec::new();
    if primary_5h.is_some() || primary_weekly.is_some() {
        if let Some((pct, reset)) = primary_5h {
            let label = if has_third_party {
                "Gemini 5 小时"
            } else {
                "5 小时"
            };
            push_window(&mut windows, "five_hour", pct, reset, label);
        }
        if let Some((pct, reset)) = primary_weekly {
            let label = if has_third_party {
                "Gemini 每周"
            } else {
                "每周"
            };
            push_window(&mut windows, "weekly", pct, reset, label);
        }
        if let Some((pct, reset)) = tp_tightest {
            push_window(&mut windows, "monthly", pct, reset, "Claude · GPT");
        }
    } else if tp_5h.is_some() || tp_weekly.is_some() {
        if let Some((p5, r5)) = tp_5h {
            push_window(&mut windows, "five_hour", p5, r5, "Claude · GPT 5 小时");
        }
        if let Some((pw, rw)) = tp_weekly {
            push_window(&mut windows, "weekly", pw, rw, "Claude · GPT 每周");
        }
    } else if let Some((pct, reset)) = tp_tightest {
        push_window(&mut windows, "monthly", pct, reset, "Claude · GPT");
    }

    if windows.is_empty() {
        return Err(ProviderErrorDetail::parse(
            "Antigravity CLI 未返回有效的配额窗口",
        ));
    }
    UsageSnapshot::new(
        "antigravity_plan",
        Some("Antigravity".to_string()),
        queried_at,
        windows,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::providers::models::ErrorCategory;
    use serde_json::json;

    fn sample_now() -> DateTime<Utc> {
        DateTime::parse_from_rfc3339("2026-12-28T08:00:00Z")
            .map(|dt| dt.with_timezone(&Utc))
            .unwrap_or_else(|_| Utc::now())
    }

    #[test]
    fn parses_dual_group_usage_and_ignores_account_pii() {
        let raw = r#"{
            "status": "SUCCESS",
            "num_turns": 0,
            "email": "user@example.invalid",
            "account_id": "acct-secret-123",
            "command": {
                "name": "usage",
                "data": {
                    "email": "nested@example.invalid",
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                { "id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.50, "reset_time": "2027-01-03T00:00:00Z" },
                                { "id": "gemini-5h", "window": "5h", "remaining_fraction": 0.75, "reset_time": "2026-12-28T10:00:00Z" }
                            ]
                        },
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                { "id": "3p-weekly", "window": "weekly", "remaining_fraction": 0.80, "reset_time": "2026-12-30T00:00:00Z" },
                                { "id": "3p-5h", "window": "5h", "remaining_fraction": 0.40, "reset_time": "2026-12-28T12:00:00Z" }
                            ]
                        }
                    ]
                }
            }
        }"#;
        let snap = parse_agy_usage_json(raw, sample_now());
        assert!(snap.is_ok());
        if let Ok(s) = snap {
            assert_eq!(s.plan_type, "antigravity_plan");
            assert_eq!(s.plan_name.as_deref(), Some("Antigravity"));
            assert_eq!(s.windows.len(), 3);
            assert_eq!(s.windows[0].label.as_deref(), Some("Gemini 5 小时"));
            assert_eq!(s.windows[0].used_percent, 25.0);
            assert!(s.windows[0].reset_at.is_some());
            assert_eq!(s.windows[1].label.as_deref(), Some("Gemini 每周"));
            assert_eq!(s.windows[1].used_percent, 50.0);
            assert_eq!(s.windows[2].label.as_deref(), Some("Claude · GPT"));
            assert_eq!(s.windows[2].used_percent, 60.0);
            let serialized = s.to_json_value().to_string();
            assert!(!serialized.contains("example.invalid"));
            assert!(!serialized.contains("acct-secret-123"));
            for w in &s.windows {
                let lbl = w.label.as_deref().unwrap_or("");
                assert!(!lbl.contains('_'));
                assert!(!lbl.contains('\u{2192}'));
            }
        }
    }

    #[test]
    fn normalizes_fractions_and_rejects_non_finite_and_invalid_rfc3339() {
        assert_eq!(normalize_remaining_fraction(f64::NAN), None);
        assert_eq!(normalize_remaining_fraction(f64::INFINITY), None);
        assert_eq!(normalize_remaining_fraction(f64::NEG_INFINITY), None);
        assert_eq!(normalize_remaining_fraction(-0.25), Some(0.0));
        assert_eq!(normalize_remaining_fraction(1.5), Some(1.0));
        assert_eq!(normalize_remaining_fraction(0.5), Some(0.5));

        assert_eq!(parse_strict_rfc3339(Some(&json!("2026-12-28"))), None);
        assert_eq!(
            parse_strict_rfc3339(Some(&json!("2026-12-28T10:00:00"))),
            None
        );
        assert_eq!(parse_strict_rfc3339(Some(&json!("bad-date"))), None);
        assert_eq!(parse_strict_rfc3339(Some(&json!(1_700_000_000))), None);
        assert!(parse_strict_rfc3339(Some(&json!("2026-12-28T10:00:00+08:00"))).is_some());

        let payload = json!({
            "status": "SUCCESS",
            "command": {
                "data": {
                    "groups": [{
                        "name": "Gemini Models",
                        "buckets": [
                            { "id": "gemini-5h", "window": "5h", "remaining_fraction": -0.2, "reset_time": "2026-12-28" },
                            { "id": "gemini-weekly", "window": "weekly", "remaining_fraction": 1.4, "reset_time": "2026-12-28T10:00:00" },
                            { "id": "gemini-5h-bad-str", "window": "5h", "remaining_fraction": "NaN" },
                            { "id": "gemini-5h-bad-bool", "window": "5h", "remaining_fraction": true }
                        ]
                    }]
                }
            }
        });
        let snap = parse_agy_usage_value(&payload, sample_now());
        assert!(snap.is_ok());
        if let Ok(s) = snap {
            assert_eq!(s.windows[0].label.as_deref(), Some("5 小时"));
            assert_eq!(s.windows[0].used_percent, 100.0);
            assert_eq!(s.windows[0].reset_at, None);
            assert_eq!(s.windows[1].label.as_deref(), Some("每周"));
            assert_eq!(s.windows[1].used_percent, 0.0);
            assert_eq!(s.windows[1].reset_at, None);
        }
    }

    #[test]
    fn non_success_and_parse_errors_redact_raw_payload_and_pii() {
        let auth_raw = r#"{"status":"UNAUTHENTICATED","email":"alice@example.invalid","account_id":"id-999","token":"tok-xyz"}"#;
        let auth_err = parse_agy_usage_json(auth_raw, sample_now());
        assert!(auth_err.is_err());
        if let Err(e) = auth_err {
            assert_eq!(e.category, ErrorCategory::Authentication);
            assert!(!e.message.contains("alice@example.invalid"));
            assert!(!e.message.contains("id-999"));
            assert!(!e.message.contains("tok-xyz"));
        }

        let transient_raw =
            r#"{"status":"ERROR","message":"boom for bob@example.invalid acct-777"}"#;
        let transient_err = parse_agy_usage_json(transient_raw, sample_now());
        assert!(transient_err.is_err());
        if let Err(e) = transient_err {
            assert_eq!(e.category, ErrorCategory::TransientProvider);
            assert!(!e.message.contains("bob@example.invalid"));
            assert!(!e.message.contains("acct-777"));
        }

        let bad_json = r#"not-json alice@example.invalid tok-secret"#;
        let parse_err = parse_agy_usage_json(bad_json, sample_now());
        assert!(parse_err.is_err());
        if let Err(e) = parse_err {
            assert_eq!(e.category, ErrorCategory::Parse);
            assert!(!e.message.contains("alice@example.invalid"));
            assert!(!e.message.contains("tok-secret"));
        }
    }
}
