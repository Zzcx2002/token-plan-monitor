#![forbid(unsafe_code)]

//! JSONL line parsers for Claude Code, Codex (with cumulative state delta),
//! Antigravity transcripts, and OpenClaw sessions.
//!
//! Exact parity with `src/token_plan_monitor/metered/log_line_parsers.py`.

use std::collections::BTreeMap;

use chrono::{DateTime, Utc};
use serde_json::{Map, Value};

use crate::metered::pricing::{estimate_cost, PriceRule};
use crate::metered::pricing_catalog::METERED_PROVIDER_OPENAI_COMPAT;
use crate::metered::readers::{
    build_local_log_event, content_fingerprint, non_neg, parse_log_timestamp, sha256_hex_prefix,
    ANTIGRAVITY_LOG_ACCOUNT_ID, CLAUDE_LOG_ACCOUNT_ID, CODEX_LOG_ACCOUNT_ID,
    OPENCLAW_LOG_ACCOUNT_ID,
};
use crate::schema::metered_ledger::{MeteredLedgerEvent, TokenUsageBreakdown};

fn first_non_neg(obj: &Map<String, Value>, keys: &[&str]) -> i64 {
    for &key in keys {
        if let Some(val) = obj.get(key) {
            if !val.is_null() {
                return non_neg(Some(val));
            }
        }
    }
    0
}

fn value_as_non_empty_id(val: Option<&Value>) -> Option<String> {
    match val {
        None | Some(Value::Null) | Some(Value::Bool(false)) => None,
        Some(Value::String(s)) if s.is_empty() => None,
        Some(Value::String(s)) => Some(s.clone()),
        Some(Value::Number(n)) if n.as_i64() == Some(0) => None,
        Some(Value::Number(n)) => Some(n.to_string()),
        Some(Value::Bool(true)) => Some("True".to_string()),
        _ => None,
    }
}

/// Parse one Claude Code JSONL line into a [`MeteredLedgerEvent`].
pub fn parse_claude_line(
    line: &str,
    file_name: &str,
    overrides: &[PriceRule],
    fallback_ts: DateTime<Utc>,
    host: Option<&str>,
) -> Option<MeteredLedgerEvent> {
    let val: Value = serde_json::from_str(line).ok()?;
    let obj = val.as_object()?;
    let message = obj.get("message")?.as_object()?;
    let usage_obj = message.get("usage")?.as_object()?;

    let in_tok = non_neg(usage_obj.get("input_tokens"));
    let out_tok = non_neg(usage_obj.get("output_tokens"));
    let cache_read = non_neg(usage_obj.get("cache_read_input_tokens"));
    let mut cache_write = non_neg(usage_obj.get("cache_creation_input_tokens"));
    if cache_write == 0 {
        if let Some(cc) = usage_obj.get("cache_creation").and_then(Value::as_object) {
            cache_write = cc.values().map(|v| non_neg(Some(v))).sum();
        }
    }
    if in_tok + out_tok + cache_read + cache_write == 0 {
        return None;
    }

    let model = message
        .get("model")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("claude");
    let ts = parse_log_timestamp(obj.get("timestamp"), fallback_ts);
    let explicit_id = value_as_non_empty_id(obj.get("requestId"))
        .or_else(|| value_as_non_empty_id(obj.get("uuid")));
    let raw_id = explicit_id
        .clone()
        .unwrap_or_else(|| format!("{file_name}:{}", content_fingerprint(line)));
    let event_id = format!("cl-{}", sha256_hex_prefix(&raw_id, 16));
    let request_id = explicit_id
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty());

    let usage = TokenUsageBreakdown {
        input_tokens: in_tok,
        output_tokens: out_tok,
        cache_read_tokens: cache_read,
        cache_write_tokens: cache_write,
        reasoning_tokens: 0,
        requests: 1,
        reasoning_included_in_output: Some(false),
        extra: BTreeMap::new(),
    };
    let est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        &usage,
        ts,
        overrides,
        "USD",
    );
    Some(build_local_log_event(
        event_id,
        ts,
        CLAUDE_LOG_ACCOUNT_ID,
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        &est,
        request_id,
        host,
    ))
}

fn extract_codex_model(
    obj: &Map<String, Value>,
    payload: &Map<String, Value>,
    info_obj: Option<&Map<String, Value>>,
) -> String {
    let mut candidates: Vec<Option<&Value>> = vec![payload.get("model")];
    if let Some(info) = info_obj {
        candidates.push(info.get("model"));
    }
    candidates.push(obj.get("model"));
    if let Some(settings) = payload
        .get("collaboration_mode")
        .and_then(Value::as_object)
        .and_then(|c| c.get("settings"))
        .and_then(Value::as_object)
    {
        candidates.push(settings.get("model"));
    }
    for raw in candidates.into_iter().flatten() {
        if let Some(s) = raw.as_str() {
            let trimmed = s.trim();
            if !trimmed.is_empty() {
                return trimmed.to_string();
            }
        }
    }
    String::new()
}

/// Parse one Codex JSONL line while maintaining model & cumulative token state.
#[allow(clippy::too_many_arguments)]
pub fn parse_codex_line_with_state(
    line: &str,
    file_name: &str,
    overrides: &[PriceRule],
    fallback_model: &str,
    last_total_tokens: i64,
    fallback_ts: DateTime<Utc>,
    host: Option<&str>,
) -> (Option<MeteredLedgerEvent>, String, i64) {
    let Ok(val) = serde_json::from_str::<Value>(line) else {
        return (None, fallback_model.to_string(), last_total_tokens);
    };
    let Some(obj) = val.as_object() else {
        return (None, fallback_model.to_string(), last_total_tokens);
    };

    let payload = obj.get("payload").and_then(Value::as_object).unwrap_or(obj);
    let info_obj = payload.get("info").and_then(Value::as_object);
    let extracted_model = extract_codex_model(obj, payload, info_obj);
    let updated_model = if extracted_model.is_empty() {
        fallback_model.to_string()
    } else {
        extracted_model
    };

    let usage_obj = info_obj
        .and_then(|info| info.get("last_token_usage"))
        .and_then(Value::as_object)
        .or_else(|| payload.get("usage").and_then(Value::as_object))
        .or_else(|| {
            if obj.get("type").and_then(Value::as_str) == Some("token_count") {
                obj.get("usage").and_then(Value::as_object)
            } else {
                None
            }
        });

    let Some(usage_obj) = usage_obj else {
        return (None, updated_model, last_total_tokens);
    };

    let mut cur_total: i64 = -1;
    if let Some(tot_u) = info_obj
        .and_then(|info| info.get("total_token_usage"))
        .and_then(Value::as_object)
    {
        let mut tot_val = non_neg(tot_u.get("total_tokens"));
        if tot_val == 0 {
            tot_val = non_neg(tot_u.get("input_tokens"))
                + non_neg(tot_u.get("output_tokens"))
                + non_neg(tot_u.get("reasoning_output_tokens"));
        }
        if tot_val > 0 {
            if tot_val == last_total_tokens {
                return (None, updated_model, last_total_tokens);
            }
            cur_total = tot_val;
        }
    }

    let mut in_tok = first_non_neg(usage_obj, &["input_tokens", "prompt_tokens"]);
    let mut cached = first_non_neg(
        usage_obj,
        &["cached_input_tokens", "cache_read_input_tokens"],
    );
    for details_key in ["input_tokens_details", "prompt_tokens_details"] {
        if let Some(details) = usage_obj.get(details_key).and_then(Value::as_object) {
            cached = cached.max(non_neg(details.get("cached_tokens")));
        }
    }
    if cached > 0 && cached <= in_tok {
        in_tok -= cached;
    }
    let out_tok = first_non_neg(usage_obj, &["output_tokens", "completion_tokens"]);
    let mut reasoning = first_non_neg(usage_obj, &["reasoning_output_tokens", "reasoning_tokens"]);
    for details_key in ["output_tokens_details", "completion_tokens_details"] {
        if let Some(details) = usage_obj.get(details_key).and_then(Value::as_object) {
            reasoning = reasoning.max(non_neg(details.get("reasoning_tokens")));
        }
    }

    let next_total = if cur_total >= 0 {
        cur_total
    } else {
        last_total_tokens
    };
    if in_tok + out_tok + cached + reasoning == 0 {
        return (None, updated_model, next_total);
    }

    let model = if updated_model.is_empty() {
        "unknown"
    } else {
        updated_model.as_str()
    };
    let ts = parse_log_timestamp(
        obj.get("timestamp").or_else(|| payload.get("timestamp")),
        fallback_ts,
    );
    let explicit_id =
        value_as_non_empty_id(obj.get("id")).or_else(|| value_as_non_empty_id(payload.get("id")));
    let raw_id = explicit_id.clone().unwrap_or_else(|| {
        if cur_total >= 0 {
            format!("{file_name}:tot:{cur_total}")
        } else {
            format!("{file_name}:{}", content_fingerprint(line))
        }
    });
    let event_id = format!("cx-{}", sha256_hex_prefix(&raw_id, 16));

    let usage = TokenUsageBreakdown {
        input_tokens: in_tok,
        output_tokens: out_tok,
        cache_read_tokens: cached,
        cache_write_tokens: 0,
        reasoning_tokens: reasoning,
        requests: 1,
        reasoning_included_in_output: Some(true),
        extra: BTreeMap::new(),
    };
    let est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        &usage,
        ts,
        overrides,
        "USD",
    );
    let ev = build_local_log_event(
        event_id,
        ts,
        CODEX_LOG_ACCOUNT_ID,
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        &est,
        explicit_id.as_deref(),
        host,
    );
    (Some(ev), updated_model, next_total)
}

/// Parse one stateless Codex JSONL line.
pub fn parse_codex_line(
    line: &str,
    file_name: &str,
    overrides: &[PriceRule],
    fallback_ts: DateTime<Utc>,
    host: Option<&str>,
) -> Option<MeteredLedgerEvent> {
    parse_codex_line_with_state(line, file_name, overrides, "", -1, fallback_ts, host).0
}

/// Parse one Antigravity `PLANNER_RESPONSE` JSONL line.
pub fn parse_antigravity_line(
    line: &str,
    path_display: &str,
    conv_id: &str,
    overrides: &[PriceRule],
    fallback_ts: DateTime<Utc>,
    host: Option<&str>,
) -> Option<MeteredLedgerEvent> {
    let val: Value = serde_json::from_str(line).ok()?;
    let obj = val.as_object()?;
    if obj.get("type").and_then(Value::as_str) != Some("PLANNER_RESPONSE") {
        return None;
    }
    let status = obj
        .get("status")
        .and_then(Value::as_str)
        .map(|s| s.trim().to_ascii_uppercase())
        .unwrap_or_default();
    if status != "DONE" {
        return None;
    }

    let in_tok = non_neg(obj.get("input_tokens"));
    let out_tok = non_neg(obj.get("output_tokens"));
    let cache_read = non_neg(obj.get("cache_read_tokens"));
    let cache_write = first_non_neg(obj, &["cache_write_tokens", "cache_creation_input_tokens"]);
    let reasoning = first_non_neg(obj, &["reasoning_tokens", "thinking_tokens"]);
    if in_tok + out_tok + cache_read + cache_write + reasoning == 0 {
        return None;
    }

    let model = ["model", "model_name"]
        .iter()
        .find_map(|k| {
            obj.get(*k)
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
        })
        .unwrap_or("antigravity");
    let ts = parse_log_timestamp(obj.get("created_at"), fallback_ts);

    let raw_id = match obj.get("step_index").and_then(Value::as_i64) {
        Some(step_idx) => format!("antigravity:{conv_id}:{step_idx}"),
        None => format!("antigravity:{path_display}:{}", content_fingerprint(line)),
    };
    let event_id = format!("agy_{}", sha256_hex_prefix(&raw_id, 24));
    let usage = TokenUsageBreakdown {
        input_tokens: in_tok,
        output_tokens: out_tok,
        cache_read_tokens: cache_read,
        cache_write_tokens: cache_write,
        reasoning_tokens: reasoning,
        requests: 1,
        reasoning_included_in_output: Some(false),
        extra: BTreeMap::new(),
    };
    let est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        &usage,
        ts,
        overrides,
        "USD",
    );
    Some(build_local_log_event(
        event_id,
        ts,
        ANTIGRAVITY_LOG_ACCOUNT_ID,
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        &est,
        None,
        host,
    ))
}

/// Parse one OpenClaw session JSONL line (never `*.trajectory.jsonl`).
pub fn parse_openclaw_line(
    line: &str,
    file_name: &str,
    overrides: &[PriceRule],
    fallback_ts: DateTime<Utc>,
    host: Option<&str>,
) -> Option<MeteredLedgerEvent> {
    if file_name
        .to_ascii_lowercase()
        .ends_with(".trajectory.jsonl")
    {
        return None;
    }
    let val: Value = serde_json::from_str(line).ok()?;
    let obj = val.as_object()?;
    if obj.get("type").and_then(Value::as_str) != Some("message") {
        return None;
    }
    let message = obj.get("message")?.as_object()?;
    let role = message
        .get("role")
        .and_then(Value::as_str)
        .map(|s| s.trim().to_ascii_lowercase())
        .unwrap_or_default();
    if role != "assistant" {
        return None;
    }
    let usage_obj = message.get("usage")?.as_object()?;

    let in_tok = non_neg(usage_obj.get("input"));
    let out_tok = non_neg(usage_obj.get("output"));
    let cache_read = non_neg(usage_obj.get("cacheRead"));
    let cache_write = non_neg(usage_obj.get("cacheWrite"));
    if in_tok + out_tok + cache_read + cache_write == 0 {
        return None;
    }

    let raw_model = message
        .get("model")
        .or_else(|| obj.get("model"))
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let raw_provider = message
        .get("provider")
        .or_else(|| obj.get("provider"))
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let model = raw_model.or(raw_provider).unwrap_or("openclaw");

    let ts = parse_log_timestamp(
        obj.get("timestamp").or_else(|| message.get("timestamp")),
        fallback_ts,
    );
    let clean_resp_id = message
        .get("responseId")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let raw_id = clean_resp_id
        .map(str::to_string)
        .or_else(|| value_as_non_empty_id(obj.get("id")))
        .unwrap_or_else(|| format!("{file_name}:{}", content_fingerprint(line)));
    let event_id = format!("ocl-{}", sha256_hex_prefix(&raw_id, 16));

    let usage = TokenUsageBreakdown {
        input_tokens: in_tok,
        output_tokens: out_tok,
        cache_read_tokens: cache_read,
        cache_write_tokens: cache_write,
        reasoning_tokens: 0,
        requests: 1,
        reasoning_included_in_output: Some(false),
        extra: BTreeMap::new(),
    };
    let est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        &usage,
        ts,
        overrides,
        "USD",
    );
    Some(build_local_log_event(
        event_id,
        ts,
        OPENCLAW_LOG_ACCOUNT_ID,
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        &est,
        clean_resp_id,
        host,
    ))
}
