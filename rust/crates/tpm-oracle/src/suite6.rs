#![forbid(unsafe_code)]

//! Golden Oracle Suite 6 runner: loopback HTTP/SSE proxy routing, double-decode
//! traversal defense, Host/Origin/auth checks, `stream_options` injection &
//! `> 2 MiB` fast scan, OpenAI/Responses/Anthropic chunked SSE accumulator,
//! oversized 64 KiB tail buffer, aborted-stream suppression, and spool dedup.

use std::fs;

use serde_json::{json, Map, Value};
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::metered::proxy::{
    authorize_request, extract_usage_from_payload, is_allowed_loopback_host,
    is_forbidden_origin_or_fetch, maybe_inject_stream_usage, parse_proxy_route_path,
    resolve_account_upstream_url, resolve_target_url, EventSpool, ProxyAccountRoute,
    SseUsageAccumulator,
};
use tpm_core::schema::metered::MeteredAccountConfig;
use tpm_core::schema::metered_ledger::TokenUsageBreakdown;

pub fn cmd_suite6_proxy(args: &[String]) -> CoreResult<Value> {
    let mut file_path: Option<String> = None;
    for (idx, arg) in args.iter().enumerate() {
        if arg == "--file" {
            file_path = args.get(idx + 1).cloned();
        } else if let Some(val) = arg.strip_prefix("--file=") {
            file_path = Some(val.to_string());
        }
    }
    let path = file_path
        .ok_or_else(|| CoreError::Validation("suite6-proxy requires --file <path>".to_string()))?;
    let raw = fs::read_to_string(&path)?;
    let fixture: Value = serde_json::from_str(&raw)?;
    let op = fixture
        .get("op")
        .and_then(Value::as_str)
        .ok_or_else(|| CoreError::Validation("missing fixture op".to_string()))?;
    let inp = fixture
        .get("input")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::Validation("missing fixture input object".to_string()))?;

    run_op(op, inp)
}

fn usage_to_json(usage: Option<&TokenUsageBreakdown>) -> Value {
    let Some(u) = usage else {
        return Value::Null;
    };
    json!({
        "input_tokens": u.input_tokens,
        "output_tokens": u.output_tokens,
        "cache_read_tokens": u.cache_read_tokens,
        "cache_write_tokens": u.cache_write_tokens,
        "reasoning_tokens": u.reasoning_tokens,
        "requests": u.requests,
        "reasoning_included_in_output": u.reasoning_included_in_output,
    })
}

fn parse_headers(val: Option<&Value>) -> Vec<(String, String)> {
    let Some(arr) = val.and_then(Value::as_array) else {
        if let Some(obj) = val.and_then(Value::as_object) {
            return obj
                .iter()
                .filter_map(|(k, v)| v.as_str().map(|s| (k.clone(), s.to_string())))
                .collect();
        }
        return Vec::new();
    };
    arr.iter()
        .filter_map(|item| {
            let pair = item.as_array()?;
            let k = pair.first()?.as_str()?;
            let v = pair.get(1)?.as_str()?;
            Some((k.to_string(), v.to_string()))
        })
        .collect()
}

fn build_account(inp: &Map<String, Value>) -> CoreResult<MeteredAccountConfig> {
    let acct_val = inp
        .get("account")
        .ok_or_else(|| CoreError::Validation("missing account".to_string()))?;
    MeteredAccountConfig::from_json_tolerant(acct_val)
}

fn run_op(op: &str, inp: &Map<String, Value>) -> CoreResult<Value> {
    match op {
        "parse_route" => {
            let raw_path = inp.get("raw_path").and_then(Value::as_str).unwrap_or("");
            let parsed = parse_proxy_route_path(raw_path).map(|p| {
                json!({
                    "account_id": p.account_id,
                    "rest_path": p.rest_path,
                    "query": p.query,
                })
            });
            Ok(json!({ "parsed": parsed }))
        }
        "resolve_target_url" => {
            let acct = build_account(inp)?;
            let rest_path = inp.get("rest_path").and_then(Value::as_str).unwrap_or("");
            let query = inp.get("query").and_then(Value::as_str).unwrap_or("");
            let headers = parse_headers(inp.get("headers"));
            let upstream_url =
                match resolve_account_upstream_url(&acct.provider, &acct.base_url, false) {
                    Ok(u) => u,
                    Err(_) => {
                        return Ok(json!({
                            "ok": false,
                            "category": "configuration",
                        }));
                    }
                };
            let anthropic_upstream_url =
                resolve_account_upstream_url(&acct.provider, &acct.base_url, true)
                    .unwrap_or_else(|_| upstream_url.clone());
            let route = ProxyAccountRoute {
                config: acct,
                upstream_url,
                anthropic_upstream_url,
                api_key: None,
            };
            match resolve_target_url(&route, rest_path, query, &headers) {
                Ok(url) => Ok(json!({ "ok": true, "url": url })),
                Err(_) => Ok(json!({ "ok": false, "category": "configuration" })),
            }
        }
        "host_check" => {
            let host = inp.get("host").and_then(Value::as_str);
            Ok(json!({ "allowed": is_allowed_loopback_host(host) }))
        }
        "auth_check" => {
            let headers = parse_headers(inp.get("headers"));
            let host = headers
                .iter()
                .find(|(k, _)| k.eq_ignore_ascii_case("host"))
                .map(|(_, v)| v.as_str());
            if !is_allowed_loopback_host(host) {
                return Ok(json!({ "status": 403 }));
            }
            if is_forbidden_origin_or_fetch(&headers) {
                return Ok(json!({ "status": 403 }));
            }
            let acct = build_account(inp)?;
            let api_key = inp
                .get("api_key")
                .and_then(Value::as_str)
                .map(str::to_string);
            let proxy_token = inp.get("proxy_token").and_then(Value::as_str);
            let route = ProxyAccountRoute {
                config: acct,
                upstream_url: "https://example.com/v1".to_string(),
                anthropic_upstream_url: "https://example.com/anthropic".to_string(),
                api_key,
            };
            match authorize_request(&route, proxy_token, &headers) {
                Ok(()) => Ok(json!({ "status": 200 })),
                Err(err) => Ok(json!({ "status": err.status_code })),
            }
        }
        "maybe_inject_stream" => {
            let rest_path = inp.get("rest_path").and_then(Value::as_str).unwrap_or("");
            let body = if let Some(prefix) = inp.get("prefix").and_then(Value::as_str) {
                let filler_len =
                    inp.get("filler_bytes").and_then(Value::as_u64).unwrap_or(0) as usize;
                let suffix = inp.get("suffix").and_then(Value::as_str).unwrap_or("");
                let mut buf = Vec::with_capacity(prefix.len() + filler_len + suffix.len());
                buf.extend_from_slice(prefix.as_bytes());
                buf.resize(buf.len() + filler_len, b'a');
                buf.extend_from_slice(suffix.as_bytes());
                buf
            } else {
                inp.get("body")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .as_bytes()
                    .to_vec()
            };
            let orig_len = body.len();
            let orig_body = body.clone();
            let (out_body, model, is_stream) = maybe_inject_stream_usage(body, rest_path);
            let include_usage = if out_body.len() <= 2 * 1024 * 1024 {
                serde_json::from_slice::<Value>(&out_body)
                    .ok()
                    .and_then(|v| {
                        v.get("stream_options")
                            .and_then(|so| so.get("include_usage"))
                            .and_then(Value::as_bool)
                    })
            } else {
                None
            };
            let mutated = out_body != orig_body;
            let forwarded_json = if inp
                .get("return_json")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            {
                serde_json::from_slice::<Value>(&out_body).ok()
            } else {
                None
            };
            Ok(json!({
                "model": model,
                "is_stream": is_stream,
                "mutated": mutated,
                "include_usage": include_usage,
                "orig_len": orig_len,
                "out_len": out_body.len(),
                "forwarded_json": forwarded_json,
            }))
        }
        "extract_usage" => {
            let payload = inp.get("payload").cloned().unwrap_or(Value::Null);
            let (model, usage) = extract_usage_from_payload(&payload);
            Ok(json!({
                "model": model,
                "usage": usage_to_json(usage.as_ref()),
            }))
        }
        "sse_stream" => {
            let fallback_model = inp
                .get("fallback_model")
                .and_then(Value::as_str)
                .map(str::to_string);
            let aborted = inp.get("aborted").and_then(Value::as_bool).unwrap_or(false);
            let mut acc = SseUsageAccumulator::new(fallback_model);
            if let Some(chunks) = inp.get("chunks_hex").and_then(Value::as_array) {
                for ch in chunks {
                    let hex_str = ch.as_str().unwrap_or("");
                    let bytes = decode_hex(hex_str)?;
                    acc.feed_bytes(&bytes);
                }
            } else if let Some(chunks) = inp.get("chunks").and_then(Value::as_array) {
                for ch in chunks {
                    if let Some(s) = ch.as_str() {
                        acc.feed_bytes(s.as_bytes());
                    } else if let Some(obj) = ch.as_object() {
                        if let Some(count) = obj.get("repeat_byte").and_then(Value::as_u64) {
                            let byte_val = obj
                                .get("byte")
                                .and_then(Value::as_str)
                                .and_then(|s| s.as_bytes().first().copied())
                                .unwrap_or(b'x');
                            acc.feed_bytes(&vec![byte_val; count as usize]);
                        }
                    }
                }
            }
            let (model, usage) = acc.finish(aborted);
            Ok(json!({
                "model": model,
                "has_usage": acc.has_usage,
                "aborted": acc.aborted,
                "usage": usage_to_json(usage.as_ref()),
            }))
        }
        "spool_replay_dedup" => {
            let lines: Vec<String> = inp
                .get("lines")
                .and_then(Value::as_array)
                .map(|arr| {
                    arr.iter()
                        .filter_map(Value::as_str)
                        .map(str::to_string)
                        .collect()
                })
                .unwrap_or_default();
            let events = EventSpool::dedup_replay_lines(&lines);
            let ids: Vec<String> = events.into_iter().map(|e| e.id).collect();
            Ok(json!({
                "count": ids.len(),
                "event_ids": ids,
            }))
        }
        other => Err(CoreError::Validation(format!(
            "unsupported suite6 op: {other}"
        ))),
    }
}

fn decode_hex(s: &str) -> CoreResult<Vec<u8>> {
    let clean = s.trim();
    if !clean.len().is_multiple_of(2) {
        return Err(CoreError::Validation("odd hex string length".to_string()));
    }
    let bytes = clean.as_bytes();
    let mut out = Vec::with_capacity(bytes.len() / 2);
    let mut i = 0;
    while i < bytes.len() {
        let pair = clean
            .get(i..i + 2)
            .ok_or_else(|| CoreError::Validation("hex slice error".to_string()))?;
        let val = u8::from_str_radix(pair, 16)
            .map_err(|_| CoreError::Validation(format!("invalid hex byte: {pair}")))?;
        out.push(val);
        i += 2;
    }
    Ok(out)
}
