#![forbid(unsafe_code)]

//! Request metadata fast-scan, `stream_options.include_usage` injection, and
//! OpenAI Chat / OpenAI Responses / Anthropic usage payload extractors
//! (parity with `proxy_parser.py`).

use serde_json::{json, Value};

use crate::schema::metered_ledger::TokenUsageBreakdown;

pub const MAX_REQUEST_BODY_BYTES: usize = 32 * 1024 * 1024;
pub const MAX_FULL_JSON_PARSE_BYTES: usize = 2 * 1024 * 1024;
pub const MAX_NON_STREAM_CAPTURE_BYTES: usize = 2 * 1024 * 1024;
pub const ROLLING_TAIL_BYTES: usize = 64 * 1024;
const CHEAP_SCAN_WINDOW_BYTES: usize = 65_536;

/// Extract `(model, is_stream)` from head/tail 64 KiB slices without allocating
/// a full JSON DOM (used for bodies `> 2 MiB`).
pub fn extract_metadata_cheap(body: &[u8]) -> (Option<String>, bool) {
    let head_len = body.len().min(CHEAP_SCAN_WINDOW_BYTES);
    let head = body.get(..head_len).unwrap_or(&[]);
    let tail = if body.len() > CHEAP_SCAN_WINDOW_BYTES {
        body.get(body.len() - CHEAP_SCAN_WINDOW_BYTES..)
            .unwrap_or(&[])
    } else {
        &[]
    };

    let mut req_model: Option<String> = None;
    for window in [head, tail] {
        if window.is_empty() {
            continue;
        }
        if let Some(m) = find_first_json_string_field(window, b"\"model\"") {
            let trimmed = m.trim();
            if !trimmed.is_empty() {
                req_model = Some(trimmed.to_string());
                break;
            }
        }
    }

    let mut is_stream = false;
    for window in [head, tail] {
        if window.is_empty() {
            continue;
        }
        if let Some(val) = find_first_json_bool_field(window, b"\"stream\"") {
            is_stream = val;
            break;
        }
    }

    (req_model, is_stream)
}

/// Read-only extraction of `(request_model, is_stream)` without re-serializing JSON.
pub fn extract_request_metadata(body: &[u8]) -> (Option<String>, bool) {
    if body.is_empty() {
        return (None, false);
    }
    if body.len() > MAX_FULL_JSON_PARSE_BYTES {
        return extract_metadata_cheap(body);
    }
    let Ok(payload) = serde_json::from_slice::<Value>(body) else {
        return (None, false);
    };
    let Some(obj) = payload.as_object() else {
        return (None, false);
    };
    let req_model = obj
        .get("model")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);
    let is_stream = python_truthy(obj.get("stream"));
    (req_model, is_stream)
}

/// Inject `stream_options.include_usage = true` for streaming OpenAI
/// `chat/completions` POST bodies when absent (preserving all unrelated fields).
/// Bodies `> 2 MiB` take the zero-DOM head/tail fast scan and are forwarded verbatim.
pub fn maybe_inject_stream_usage(body: &[u8], rest_path: &str) -> (Vec<u8>, Option<String>, bool) {
    if body.is_empty() {
        return (Vec::new(), None, false);
    }
    if body.len() > MAX_FULL_JSON_PARSE_BYTES {
        let (req_model, is_stream) = extract_metadata_cheap(body);
        return (body.to_vec(), req_model, is_stream);
    }
    let Ok(mut payload) = serde_json::from_slice::<Value>(body) else {
        return (body.to_vec(), None, false);
    };
    let Some(obj) = payload.as_object_mut() else {
        return (body.to_vec(), None, false);
    };

    let req_model = obj
        .get("model")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);
    let is_stream = python_truthy(obj.get("stream"));

    if is_stream
        && rest_path.to_ascii_lowercase().contains("chat/completions")
        && !obj.contains_key("stream_options")
    {
        obj.insert("stream_options".to_string(), json!({"include_usage": true}));
        if let Ok(updated) = serde_json::to_vec(&payload) {
            return (updated, req_model, true);
        }
        return (body.to_vec(), req_model, true);
    }

    (body.to_vec(), req_model, is_stream)
}

fn python_truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => {
            if let Some(i) = n.as_i64() {
                i != 0
            } else if let Some(u) = n.as_u64() {
                u != 0
            } else if let Some(f) = n.as_f64() {
                f != 0.0
            } else {
                false
            }
        }
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(m)) => !m.is_empty(),
    }
}

/// Convert a JSON value to a non-negative `i64`, rejecting bools/floats/strings.
pub fn non_neg(value: Option<&Value>) -> i64 {
    match value {
        Some(Value::Number(n)) => n.as_i64().filter(|&v| v >= 0).unwrap_or(0),
        _ => 0,
    }
}

/// Extract normalized `(model, TokenUsageBreakdown)` from OpenAI Chat,
/// OpenAI Responses API, or Anthropic Messages JSON objects.
pub fn extract_usage_from_payload(
    payload: &Value,
) -> (Option<String>, Option<TokenUsageBreakdown>) {
    let Some(obj) = payload.as_object() else {
        return (None, None);
    };
    let mut model_str = obj
        .get("model")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);

    // Anthropic `message_start` embeds usage inside `message`;
    // OpenAI Responses API `response.completed` embeds inside `response`.
    let mut usage_val: Option<&Value> = None;
    if let Some(msg) = obj.get("message").and_then(Value::as_object) {
        if model_str.is_none() {
            model_str = msg
                .get("model")
                .and_then(Value::as_str)
                .map(|s| s.trim().to_string());
        }
        usage_val = msg.get("usage");
    }
    if !usage_val.is_some_and(Value::is_object) {
        if let Some(resp_obj) = obj.get("response").and_then(Value::as_object) {
            if model_str.is_none() {
                model_str = resp_obj
                    .get("model")
                    .and_then(Value::as_str)
                    .map(|s| s.trim().to_string());
            }
            usage_val = resp_obj.get("usage");
        }
    }
    if !usage_val.is_some_and(Value::is_object) {
        usage_val = obj.get("usage");
    }

    let Some(usage_obj) = usage_val.and_then(Value::as_object) else {
        return (model_str, None);
    };

    // OpenAI / DeepSeek / Volcengine / MiMo Chat Completions style
    if usage_obj.contains_key("prompt_tokens") || usage_obj.contains_key("completion_tokens") {
        let prompt_tokens = non_neg(usage_obj.get("prompt_tokens"));
        let completion_tokens = non_neg(usage_obj.get("completion_tokens"));

        let mut cached = non_neg(usage_obj.get("prompt_cache_hit_tokens"));
        let mut cache_write = non_neg(usage_obj.get("cache_creation_input_tokens"));
        if let Some(details) = usage_obj
            .get("prompt_tokens_details")
            .and_then(Value::as_object)
        {
            cached = cached.max(non_neg(details.get("cached_tokens")));
            cache_write = cache_write.max(non_neg(details.get("cache_creation_input_tokens")));
        }

        let mut uncached_input = if cached.saturating_add(cache_write) <= prompt_tokens {
            (prompt_tokens - cached - cache_write).max(0)
        } else if cached <= prompt_tokens {
            (prompt_tokens - cached).max(0)
        } else {
            prompt_tokens
        };
        if let Some(miss_val) = usage_obj.get("prompt_cache_miss_tokens") {
            if !miss_val.is_null() {
                uncached_input = non_neg(Some(miss_val));
            }
        }

        let reasoning = usage_obj
            .get("completion_tokens_details")
            .and_then(Value::as_object)
            .map(|d| non_neg(d.get("reasoning_tokens")))
            .unwrap_or(0);

        return (
            model_str,
            Some(TokenUsageBreakdown {
                input_tokens: uncached_input,
                output_tokens: completion_tokens,
                cache_read_tokens: cached,
                cache_write_tokens: cache_write,
                reasoning_tokens: reasoning,
                requests: 1,
                reasoning_included_in_output: Some(true),
                ..Default::default()
            }),
        );
    }

    // OpenAI Responses API & Anthropic Messages style
    if usage_obj.contains_key("input_tokens") || usage_obj.contains_key("output_tokens") {
        let in_tok = non_neg(usage_obj.get("input_tokens"));
        let out_tok = non_neg(usage_obj.get("output_tokens"));
        if usage_obj.contains_key("input_tokens_details")
            || usage_obj.contains_key("output_tokens_details")
        {
            let cached = usage_obj
                .get("input_tokens_details")
                .and_then(Value::as_object)
                .map(|d| non_neg(d.get("cached_tokens")))
                .unwrap_or(0);
            let uncached_in = if cached <= in_tok {
                (in_tok - cached).max(0)
            } else {
                in_tok
            };
            let reasoning = usage_obj
                .get("output_tokens_details")
                .and_then(Value::as_object)
                .map(|d| non_neg(d.get("reasoning_tokens")))
                .unwrap_or(0);
            return (
                model_str,
                Some(TokenUsageBreakdown {
                    input_tokens: uncached_in,
                    output_tokens: out_tok,
                    cache_read_tokens: cached,
                    cache_write_tokens: non_neg(usage_obj.get("cache_creation_input_tokens")),
                    reasoning_tokens: reasoning,
                    requests: 1,
                    reasoning_included_in_output: Some(true),
                    ..Default::default()
                }),
            );
        }
        return (
            model_str,
            Some(TokenUsageBreakdown {
                input_tokens: in_tok,
                output_tokens: out_tok,
                cache_read_tokens: non_neg(usage_obj.get("cache_read_input_tokens")),
                cache_write_tokens: non_neg(usage_obj.get("cache_creation_input_tokens")),
                reasoning_tokens: non_neg(usage_obj.get("thinking_tokens")),
                requests: 1,
                reasoning_included_in_output: Some(false),
                ..Default::default()
            }),
        );
    }

    (model_str, None)
}

/// Best-effort extraction of `(model, usage)` from a bounded 64 KiB tail buffer
/// of an oversized JSON body or SSE `data:` line.
pub fn extract_usage_from_tail(tail_bytes: &[u8]) -> (Option<String>, Option<TokenUsageBreakdown>) {
    if tail_bytes.is_empty() {
        return (None, None);
    }
    let text = String::from_utf8_lossy(tail_bytes);

    let mut model_str: Option<String> = None;
    let mut scan_pos = 0;
    let bytes = text.as_bytes();
    while let Some((after_colon, end_pos)) = find_field_colon_from(bytes, scan_pos, b"\"model\"") {
        if let Some((val_bytes, val_end)) = parse_simple_json_string(bytes, after_colon) {
            if let Ok(s) = std::str::from_utf8(val_bytes) {
                let trimmed = s.trim();
                if !trimmed.is_empty() {
                    model_str = Some(trimmed.to_string());
                }
            }
            scan_pos = val_end;
        } else {
            scan_pos = end_pos;
        }
    }

    let mut brace_positions: Vec<usize> = Vec::new();
    let mut upos = 0;
    while let Some((after_colon, end_pos)) = find_field_colon_from(bytes, upos, b"\"usage\"") {
        if bytes.get(after_colon) == Some(&b'{') {
            brace_positions.push(after_colon);
            upos = after_colon + 1;
        } else {
            upos = end_pos;
        }
    }

    for brace_idx in brace_positions.into_iter().rev() {
        let Some(slice) = text.get(brace_idx..) else {
            continue;
        };
        let mut iter = serde_json::Deserializer::from_str(slice).into_iter::<Value>();
        if let Some(Ok(usage_obj)) = iter.next() {
            if usage_obj.is_object() {
                let envelope = json!({ "usage": usage_obj });
                let (_, usage) = extract_usage_from_payload(&envelope);
                if usage.is_some() {
                    return (model_str, usage);
                }
            }
        }
    }

    (model_str, None)
}

fn skip_ascii_ws(bytes: &[u8], mut idx: usize) -> usize {
    while let Some(&b) = bytes.get(idx) {
        if matches!(b, b' ' | b'\t' | b'\r' | b'\n') {
            idx += 1;
        } else {
            break;
        }
    }
    idx
}

fn find_bytes(haystack: &[u8], needle: &[u8], from: usize) -> Option<usize> {
    let sub = haystack.get(from..)?;
    if needle.is_empty() || needle.len() > sub.len() {
        return None;
    }
    let first = needle[0];
    let mut offset = 0;
    while offset + needle.len() <= sub.len() {
        if sub[offset] == first && sub.get(offset..offset + needle.len()) == Some(needle) {
            return Some(from + offset);
        }
        offset += 1;
    }
    None
}

fn find_field_colon_from(bytes: &[u8], from: usize, key_literal: &[u8]) -> Option<(usize, usize)> {
    let mut cursor = from;
    while let Some(pos) = find_bytes(bytes, key_literal, cursor) {
        let after_key = pos + key_literal.len();
        let colon_pos = skip_ascii_ws(bytes, after_key);
        if bytes.get(colon_pos) == Some(&b':') {
            let value_pos = skip_ascii_ws(bytes, colon_pos + 1);
            return Some((value_pos, after_key));
        }
        cursor = after_key;
    }
    None
}

fn parse_simple_json_string(bytes: &[u8], start: usize) -> Option<(&[u8], usize)> {
    if bytes.get(start) != Some(&b'"') {
        return None;
    }
    let content_start = start + 1;
    let mut i = content_start;
    let max_end = (content_start + 120).min(bytes.len());
    while i < max_end {
        match bytes.get(i).copied()? {
            b'"' => {
                if i == content_start {
                    return None;
                }
                return Some((bytes.get(content_start..i)?, i + 1));
            }
            b'\\' => return None,
            _ => i += 1,
        }
    }
    None
}

fn find_first_json_string_field(bytes: &[u8], key_literal: &[u8]) -> Option<String> {
    let mut cursor = 0;
    while let Some((val_pos, next_pos)) = find_field_colon_from(bytes, cursor, key_literal) {
        if let Some((raw, _)) = parse_simple_json_string(bytes, val_pos) {
            return Some(String::from_utf8_lossy(raw).into_owned());
        }
        cursor = next_pos;
    }
    None
}

fn find_first_json_bool_field(bytes: &[u8], key_literal: &[u8]) -> Option<bool> {
    let mut cursor = 0;
    while let Some((val_pos, next_pos)) = find_field_colon_from(bytes, cursor, key_literal) {
        let rest = bytes.get(val_pos..).unwrap_or(&[]);
        if rest.starts_with(b"true") {
            return Some(true);
        }
        if rest.starts_with(b"false") {
            return Some(false);
        }
        cursor = next_pos;
    }
    None
}
