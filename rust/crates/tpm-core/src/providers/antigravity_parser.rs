#![forbid(unsafe_code)]

//! Pure payload parsers for Antigravity Language Server quota responses
//! (parity with `src/token_plan_monitor/providers/antigravity_parser.py`).

use std::collections::HashMap;

use chrono::{DateTime, Utc};
use serde_json::{Map, Value};

use crate::providers::models::{parse_reset_time, QuotaWindow, UsageSnapshot};

/// Round a finite f64 to 2 decimal places using IEEE-754 round-half-to-even
/// (matching Python `round(x, 2)`).
pub fn round_half_even_2dp(value: f64) -> f64 {
    let scaled = value * 100.0;
    let floor = scaled.floor();
    let diff = scaled - floor;
    let rounded = if (diff - 0.5).abs() <= 1e-12 {
        if (floor as i64) % 2 == 0 {
            floor
        } else {
            floor + 1.0
        }
    } else {
        scaled.round()
    };
    rounded / 100.0
}

fn parse_fraction(value: Option<&Value>) -> Option<f64> {
    let n = value?.as_f64()?;
    if !n.is_finite() {
        return None;
    }
    Some(n.clamp(0.0, 1.0))
}

fn parse_reset(raw: Option<&Value>) -> Option<DateTime<Utc>> {
    parse_reset_time(raw).ok().flatten()
}

fn extract_quota_fraction(obj: &Map<String, Value>) -> Option<(f64, Option<DateTime<Utc>>)> {
    let reset_at = parse_reset(obj.get("resetTime"));
    let frac = if let Some(raw_frac) = obj.get("remainingFraction") {
        if raw_frac.is_null() {
            return None;
        }
        parse_fraction(Some(raw_frac))?
    } else if reset_at.is_some_and(|dt| dt.timestamp() > 0) {
        0.0
    } else {
        return None;
    };
    Some((frac, reset_at))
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

/// Match `(?:^|[^a-z0-9])o[34](?:$|[^a-z0-9])` on an already lowercased string.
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

fn classify_model_group(name: &str) -> &'static str {
    let lower = name.to_ascii_lowercase();
    if ["claude", "sonnet", "opus", "haiku", "gpt"]
        .iter()
        .any(|k| lower.contains(k))
        || contains_openai_o_series(&lower)
    {
        return "claude_gpt";
    }
    if lower.contains("flash") || lower.contains("lite") {
        return "gemini_flash";
    }
    "gemini_pro"
}

fn extract_model_buckets(configs: &[Value]) -> HashMap<&'static str, (f64, Option<DateTime<Utc>>)> {
    let mut buckets: HashMap<&'static str, (f64, Option<DateTime<Utc>>)> = HashMap::new();
    for item in configs {
        let Some(obj) = item.as_object() else {
            continue;
        };
        let Some(quota_info) = obj.get("quotaInfo").and_then(Value::as_object) else {
            continue;
        };
        let Some((frac, reset_at)) = extract_quota_fraction(quota_info) else {
            continue;
        };
        let used_percent = round_half_even_2dp(((1.0 - frac) * 100.0).clamp(0.0, 100.0));
        let alias_model = obj
            .get("modelOrAlias")
            .and_then(Value::as_object)
            .and_then(|a| a.get("model"))
            .and_then(Value::as_str);
        let name = obj
            .get("label")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .or(alias_model.filter(|s| !s.is_empty()))
            .or_else(|| {
                obj.get("model")
                    .and_then(Value::as_str)
                    .filter(|s| !s.is_empty())
            })
            .unwrap_or("");
        let group = classify_model_group(name);
        let candidate = (used_percent, reset_at);
        if is_tighter(candidate, buckets.get(group).copied()) {
            buckets.insert(group, candidate);
        }
    }
    buckets
}

fn first_nonempty_str(obj: &Map<String, Value>, keys: &[&str]) -> Option<String> {
    for &key in keys {
        if let Some(val) = obj.get(key) {
            if let Some(s) = val.as_str() {
                let trimmed = s.trim();
                if !trimmed.is_empty() {
                    return Some(trimmed.chars().take(40).collect());
                }
            }
        }
    }
    None
}

fn extract_plan_name_inner(
    plan_info: Option<&Map<String, Value>>,
    user_tier: Option<&Map<String, Value>>,
) -> String {
    if let Some(ut) = user_tier {
        if let Some(name) = first_nonempty_str(ut, &["name", "description"]) {
            return name;
        }
    }
    if let Some(pi) = plan_info {
        if let Some(name) = first_nonempty_str(pi, &["planName", "teamsTier"]) {
            return name;
        }
    }
    "Antigravity".to_string()
}

/// Return a non-generic Antigravity tier/plan name from `GetUserStatus`/summary payload.
pub fn extract_antigravity_plan_name(payload: &Value) -> Option<String> {
    let obj = payload.as_object()?;
    let root = obj
        .get("userStatus")
        .and_then(Value::as_object)
        .unwrap_or(obj);
    let plan_status = root.get("planStatus").and_then(Value::as_object);
    let plan_info = plan_status
        .and_then(|ps| ps.get("planInfo"))
        .and_then(Value::as_object)
        .or_else(|| root.get("planInfo").and_then(Value::as_object));
    let user_tier = root.get("userTier").and_then(Value::as_object);
    let name = extract_plan_name_inner(plan_info, user_tier);
    if name.is_empty() || name.eq_ignore_ascii_case("antigravity") {
        None
    } else {
        Some(name)
    }
}

fn has_google_one_credits(user_tier: Option<&Map<String, Value>>) -> bool {
    let Some(credits) = user_tier
        .and_then(|ut| ut.get("availableCredits"))
        .and_then(Value::as_array)
    else {
        return false;
    };
    credits.iter().any(|item| {
        item.as_object()
            .and_then(|o| o.get("creditType"))
            .and_then(Value::as_str)
            .is_some_and(|s| s.trim().eq_ignore_ascii_case("GOOGLE_ONE_AI"))
    })
}

fn build_windows_from_payload(
    configs: &[Value],
    plan_status: Option<&Map<String, Value>>,
    plan_info: Option<&Map<String, Value>>,
    queried_at: DateTime<Utc>,
    explicit_five_hour: Option<&Map<String, Value>>,
    explicit_weekly: Option<&Map<String, Value>>,
    user_tier: Option<&Map<String, Value>>,
) -> Option<UsageSnapshot> {
    let mut windows = Vec::new();
    let buckets = extract_model_buckets(configs);

    if let Some(exp_5h) = explicit_five_hour {
        if let Some((frac, reset_at)) = extract_quota_fraction(exp_5h) {
            if let Ok(w) = QuotaWindow::new(
                "five_hour",
                round_half_even_2dp((1.0 - frac) * 100.0),
                reset_at,
                None,
                None,
                Some("5 小时".to_string()),
            ) {
                windows.push(w);
            }
        }
    } else if let Some(&(used_p, reset_at)) = buckets.get("gemini_pro") {
        if let Ok(w) = QuotaWindow::new(
            "five_hour",
            used_p,
            reset_at,
            None,
            None,
            Some("Gemini 主模型".to_string()),
        ) {
            windows.push(w);
        }
    }

    if let Some(exp_wk) = explicit_weekly {
        if let Some((frac, reset_at)) = extract_quota_fraction(exp_wk) {
            if let Ok(w) = QuotaWindow::new(
                "weekly",
                round_half_even_2dp((1.0 - frac) * 100.0),
                reset_at,
                None,
                None,
                Some("每周".to_string()),
            ) {
                windows.push(w);
            }
        }
    } else if let Some(&(used_p, reset_at)) = buckets.get("claude_gpt") {
        if let Ok(w) = QuotaWindow::new(
            "weekly",
            used_p,
            reset_at,
            None,
            None,
            Some("Claude · GPT".to_string()),
        ) {
            windows.push(w);
        }
    }

    let mut credits_added = false;
    if !has_google_one_credits(user_tier) {
        if let (Some(ps), Some(pi)) = (plan_status, plan_info) {
            let avail = ps
                .get("availablePromptCredits")
                .filter(|v| !v.is_boolean())
                .and_then(Value::as_f64);
            let monthly = pi
                .get("monthlyPromptCredits")
                .filter(|v| !v.is_boolean())
                .and_then(Value::as_f64);
            if let (Some(a), Some(m)) = (avail, monthly) {
                if m > 0.0 && a.is_finite() && m.is_finite() {
                    let used = (m - a.max(0.0)).max(0.0);
                    let used_p = round_half_even_2dp((used / m * 100.0).min(100.0));
                    if let Ok(w) = QuotaWindow::new(
                        "monthly",
                        used_p,
                        None,
                        Some(m),
                        Some(used),
                        Some("AI Credits".to_string()),
                    ) {
                        windows.push(w);
                        credits_added = true;
                    }
                }
            }
        }
    }

    if !credits_added {
        if let Some(&(used_p, reset_at)) = buckets.get("gemini_flash") {
            if let Ok(w) = QuotaWindow::new(
                "monthly",
                used_p,
                reset_at,
                None,
                None,
                Some("Gemini Flash".to_string()),
            ) {
                windows.push(w);
            }
        }
    }

    if windows.is_empty() {
        return None;
    }
    UsageSnapshot::new(
        "antigravity_plan",
        Some(extract_plan_name_inner(plan_info, user_tier)),
        queried_at,
        windows,
    )
    .ok()
}

fn is_third_party_group(group: &Map<String, Value>, buckets: &[Value]) -> bool {
    let display = group
        .get("displayName")
        .and_then(Value::as_str)
        .unwrap_or("");
    let desc = group
        .get("description")
        .and_then(Value::as_str)
        .unwrap_or("");
    let text = format!("{display} {desc}").to_ascii_lowercase();
    if ["claude", "gpt", "sonnet", "opus", "haiku"]
        .iter()
        .any(|k| text.contains(k))
        || contains_openai_o_series(&text)
    {
        return true;
    }
    buckets.iter().any(|b| {
        b.as_object()
            .and_then(|o| o.get("bucketId"))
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
        .get("bucketId")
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

fn parse_quota_summary_groups(
    groups: &[Value],
    queried_at: DateTime<Utc>,
    plan_info: Option<&Map<String, Value>>,
    user_tier: Option<&Map<String, Value>>,
) -> Option<UsageSnapshot> {
    let mut primary_5h = None;
    let mut primary_weekly = None;
    let mut tp_5h = None;
    let mut tp_weekly = None;
    let mut third_party_buckets: Vec<(f64, Option<DateTime<Utc>>)> = Vec::new();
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
            let Some((frac, reset_at)) = extract_quota_fraction(bucket) else {
                continue;
            };
            let entry = (
                round_half_even_2dp(((1.0 - frac) * 100.0).clamp(0.0, 100.0)),
                reset_at,
            );
            let kind = bucket_window_kind(bucket);
            if is_3p {
                third_party_buckets.push(entry);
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

    let tightest_3p = || -> Option<QuotaWindow> {
        let mut iter = third_party_buckets.iter().copied();
        let mut best = iter.next()?;
        for cand in iter {
            if is_tighter(cand, Some(best)) {
                best = cand;
            }
        }
        QuotaWindow::new(
            "monthly",
            best.0,
            best.1,
            None,
            None,
            Some("Claude · GPT".to_string()),
        )
        .ok()
    };

    let mut windows = Vec::new();
    if primary_5h.is_some() || primary_weekly.is_some() {
        if let Some((pct, reset)) = primary_5h {
            let label = if has_third_party {
                "Gemini 5 小时"
            } else {
                "5 小时"
            };
            if let Ok(w) =
                QuotaWindow::new("five_hour", pct, reset, None, None, Some(label.to_string()))
            {
                windows.push(w);
            }
        }
        if let Some((pct, reset)) = primary_weekly {
            let label = if has_third_party {
                "Gemini 每周"
            } else {
                "每周"
            };
            if let Ok(w) =
                QuotaWindow::new("weekly", pct, reset, None, None, Some(label.to_string()))
            {
                windows.push(w);
            }
        }
        if let Some(w) = tightest_3p() {
            windows.push(w);
        }
    } else if !third_party_buckets.is_empty() {
        if let Some((pct, reset)) = tp_5h {
            if let Ok(w) = QuotaWindow::new(
                "five_hour",
                pct,
                reset,
                None,
                None,
                Some("Claude · GPT 5 小时".to_string()),
            ) {
                windows.push(w);
            }
        }
        if let Some((pct, reset)) = tp_weekly {
            if let Ok(w) = QuotaWindow::new(
                "weekly",
                pct,
                reset,
                None,
                None,
                Some("Claude · GPT 每周".to_string()),
            ) {
                windows.push(w);
            }
        }
        if windows.is_empty() {
            if let Some(w) = tightest_3p() {
                windows.push(w);
            }
        }
    }

    if windows.is_empty() {
        return None;
    }
    UsageSnapshot::new(
        "antigravity_plan",
        Some(extract_plan_name_inner(plan_info, user_tier)),
        queried_at,
        windows,
    )
    .ok()
}

pub fn parse_antigravity_quota_summary(
    payload: &Value,
    queried_at: DateTime<Utc>,
) -> Option<UsageSnapshot> {
    let obj = payload.as_object()?;
    let summary = obj
        .get("response")
        .and_then(Value::as_object)
        .or_else(|| obj.get("quotaSummary").and_then(Value::as_object))
        .unwrap_or(obj);
    let plan_status = summary.get("planStatus").and_then(Value::as_object);
    let plan_info = summary.get("planInfo").and_then(Value::as_object);
    let user_tier = summary.get("userTier").and_then(Value::as_object);
    if let Some(groups) = summary.get("groups").and_then(Value::as_array) {
        if let Some(snap) = parse_quota_summary_groups(groups, queried_at, plan_info, user_tier) {
            return Some(snap);
        }
    }
    let empty: Vec<Value> = Vec::new();
    let configs = summary
        .get("clientModelConfigs")
        .and_then(Value::as_array)
        .or_else(|| summary.get("modelQuotas").and_then(Value::as_array))
        .unwrap_or(&empty);
    let five_h = summary.get("fiveHourQuota").and_then(Value::as_object);
    let weekly = summary.get("weeklyQuota").and_then(Value::as_object);
    build_windows_from_payload(
        configs,
        plan_status,
        plan_info,
        queried_at,
        five_h,
        weekly,
        user_tier,
    )
}

pub fn parse_antigravity_user_status(
    payload: &Value,
    queried_at: DateTime<Utc>,
) -> Option<UsageSnapshot> {
    let obj = payload.as_object()?;
    let user_status = obj
        .get("userStatus")
        .and_then(Value::as_object)
        .unwrap_or(obj);
    let empty: Vec<Value> = Vec::new();
    let configs = user_status
        .get("cascadeModelConfigData")
        .and_then(Value::as_object)
        .and_then(|c| c.get("clientModelConfigs"))
        .and_then(Value::as_array)
        .unwrap_or(&empty);
    let plan_status = user_status.get("planStatus").and_then(Value::as_object);
    let plan_info = plan_status
        .and_then(|ps| ps.get("planInfo"))
        .and_then(Value::as_object)
        .or_else(|| user_status.get("planInfo").and_then(Value::as_object));
    let user_tier = user_status.get("userTier").and_then(Value::as_object);
    build_windows_from_payload(
        configs,
        plan_status,
        plan_info,
        queried_at,
        None,
        None,
        user_tier,
    )
}

pub fn parse_antigravity_model_configs(
    payload: &Value,
    queried_at: DateTime<Utc>,
) -> Option<UsageSnapshot> {
    let obj = payload.as_object()?;
    let configs = obj.get("clientModelConfigs").and_then(Value::as_array)?;
    build_windows_from_payload(configs, None, None, queried_at, None, None, None)
}
