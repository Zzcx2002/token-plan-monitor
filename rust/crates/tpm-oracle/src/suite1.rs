#![forbid(unsafe_code)]

//! Golden Oracle Suite 1 runner: Volcengine SigV4 + Aliyun ACS3-HMAC-SHA256 signing,
//! 5-provider response parsing/normalization, 3-tier Antigravity fallback, Codex JSONL
//! fallback, and HTTP error classification.

use std::collections::BTreeMap;

use chrono::{DateTime, Utc};
use serde_json::{json, Map, Value};
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::http::{HttpResponse, MockTransport};
use tpm_core::providers::antigravity::{
    parse_csrf_and_ports_from_args, AntigravityClient, LocalServerEndpoint, StaticServerDiscovery,
};
use tpm_core::providers::bailian::{
    classify_bailian_gateway_response, classify_bailian_pop_response, parse_coding_plan_snapshot,
    parse_token_plan_snapshot, unwrap_console_payload, GatewayResponseOutcome,
};
use tpm_core::providers::codex::{
    classify_codex_rpc_error, extract_latest_rate_limits_from_jsonl_lines, parse_codex_rate_limits,
};
use tpm_core::providers::mimo::{classify_mimo_http_response, parse_mimo_token_plan_snapshot};
use tpm_core::providers::signing::{
    sign_aliyun_acs3_request, sign_volcengine_request, VOLCENGINE_API_VERSION, VOLCENGINE_SERVICE,
};
use tpm_core::providers::volcengine::{
    classify_volcengine_http_response, parse_agent_snapshot, parse_coding_snapshot,
};
use tpm_core::providers::{datetime_to_iso, ProviderErrorDetail, UsageSnapshot};

fn parse_utc(raw: &str) -> CoreResult<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(raw)
        .map(|d| d.with_timezone(&Utc))
        .map_err(|e| CoreError::Validation(format!("invalid RFC3339 timestamp {raw}: {e}")))
}

fn req_str<'a>(obj: &'a Map<String, Value>, key: &str) -> CoreResult<&'a str> {
    obj.get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| CoreError::Validation(format!("missing string field '{key}'")))
}

fn opt_str<'a>(obj: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    obj.get(key).and_then(Value::as_str)
}

fn parse_headers(val: Option<&Value>) -> Vec<(String, String)> {
    let mut out = Vec::new();
    if let Some(Value::Object(map)) = val {
        for (k, v) in map {
            if let Some(s) = v.as_str() {
                out.push((k.clone(), s.to_string()));
            }
        }
    } else if let Some(Value::Array(arr)) = val {
        for pair in arr {
            if let Some(items) = pair.as_array() {
                if items.len() == 2 {
                    if let (Some(k), Some(v)) = (items[0].as_str(), items[1].as_str()) {
                        out.push((k.to_string(), v.to_string()));
                    }
                }
            }
        }
    }
    out
}

fn err_json(err: &ProviderErrorDetail) -> Value {
    json!({
        "ok": false,
        "category": err.category.as_str(),
        "retry_after": err.retry_after,
    })
}

fn snap_opt_json(res: Result<Option<UsageSnapshot>, ProviderErrorDetail>) -> Value {
    match res {
        Ok(Some(snap)) => json!({ "ok": true, "snapshot": snap.to_json_value() }),
        Ok(None) => json!({ "ok": true, "snapshot": Value::Null }),
        Err(err) => err_json(&err),
    }
}

fn snap_json(res: Result<UsageSnapshot, ProviderErrorDetail>) -> Value {
    match res {
        Ok(snap) => json!({ "ok": true, "snapshot": snap.to_json_value() }),
        Err(err) => err_json(&err),
    }
}

pub fn run_suite1_fixture(fixture: &Value) -> CoreResult<Value> {
    let obj = fixture
        .as_object()
        .ok_or_else(|| CoreError::Validation("fixture must be JSON object".to_string()))?;
    let op = req_str(obj, "op")?;
    let input = obj
        .get("input")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::Validation("fixture missing 'input' object".to_string()))?;

    match op {
        "sign_volcengine" => run_sign_volcengine(input),
        "sign_aliyun_acs3" => run_sign_aliyun_acs3(input),
        "volcengine_parse_agent" => {
            let body = input.get("body").unwrap_or(&Value::Null);
            let now = parse_utc(req_str(input, "queried_at")?)?;
            Ok(snap_opt_json(parse_agent_snapshot(body, now)))
        }
        "volcengine_parse_coding" => {
            let body = input.get("body").unwrap_or(&Value::Null);
            let now = parse_utc(req_str(input, "queried_at")?)?;
            Ok(snap_opt_json(parse_coding_snapshot(body, now)))
        }
        "volcengine_http_classify" => run_http_classify(input, classify_volcengine_http_response),
        "bailian_parse_token_plan" => {
            let env = input.get("envelope").unwrap_or(&Value::Null);
            let unwrapped = unwrap_console_payload(env);
            let sub_unwrapped = input
                .get("subscription_envelope")
                .filter(|v| !v.is_null())
                .map(unwrap_console_payload);
            let now = parse_utc(req_str(input, "queried_at")?)?;
            Ok(snap_opt_json(parse_token_plan_snapshot(
                &unwrapped,
                sub_unwrapped.as_ref(),
                now,
            )))
        }
        "bailian_parse_coding_plan" => {
            let env = input.get("envelope").unwrap_or(&Value::Null);
            let unwrapped = unwrap_console_payload(env);
            let now = parse_utc(req_str(input, "queried_at")?)?;
            Ok(snap_opt_json(parse_coding_plan_snapshot(&unwrapped, now)))
        }
        "bailian_pop_classify" => run_http_classify(input, classify_bailian_pop_response),
        "bailian_gateway_classify" => run_bailian_gateway_classify(input),
        "mimo_parse_snapshot" => {
            let body = input.get("body").unwrap_or(&Value::Null);
            let now = parse_utc(req_str(input, "queried_at")?)?;
            Ok(snap_json(parse_mimo_token_plan_snapshot(body, now)))
        }
        "mimo_http_classify" => run_http_classify(input, classify_mimo_http_response),
        "antigravity_client_query" => run_antigravity_client(input),
        "antigravity_parse_args" => {
            let args = req_str(input, "args")?;
            let (token, ports) = parse_csrf_and_ports_from_args(args);
            Ok(json!({ "csrf_token": token, "ports": ports }))
        }
        "codex_parse_rate_limits" => {
            let raw = input.get("raw").unwrap_or(&Value::Null);
            let now = parse_utc(req_str(input, "queried_at")?)?;
            Ok(snap_json(parse_codex_rate_limits(raw, now)))
        }
        "codex_rpc_error_classify" => {
            let resp = input.get("resp").unwrap_or(&Value::Null);
            match classify_codex_rpc_error(resp) {
                Ok(()) => Ok(json!({ "ok": true })),
                Err(err) => Ok(err_json(&err)),
            }
        }
        "codex_parse_jsonl" => run_codex_parse_jsonl(input),
        other => Err(CoreError::Validation(format!("unknown suite1 op: {other}"))),
    }
}

fn run_sign_volcengine(input: &Map<String, Value>) -> CoreResult<Value> {
    let ak = opt_str(input, "access_key_id").unwrap_or("");
    let sk = opt_str(input, "secret_access_key").unwrap_or("");
    let action = opt_str(input, "action").unwrap_or("");
    let region = opt_str(input, "region").unwrap_or("");
    let now = parse_utc(req_str(input, "now")?)?;
    let service = opt_str(input, "service").unwrap_or(VOLCENGINE_SERVICE);
    let version = opt_str(input, "version").unwrap_or(VOLCENGINE_API_VERSION);
    let body = opt_str(input, "body").unwrap_or("").as_bytes();
    let extra = input
        .get("extra_query")
        .and_then(Value::as_object)
        .map(|m| {
            m.iter()
                .filter_map(|(k, v)| v.as_str().map(|s| (k.clone(), s.to_string())))
                .collect::<BTreeMap<_, _>>()
        });
    match sign_volcengine_request(
        ak,
        sk,
        action,
        region,
        now,
        service,
        version,
        body,
        extra.as_ref(),
    ) {
        Ok(signed) => Ok(json!({
            "ok": true,
            "method": signed.method,
            "url": signed.url,
            "headers": signed.headers,
            "body_utf8": String::from_utf8_lossy(&signed.body),
        })),
        Err(err) => Ok(err_json(&err)),
    }
}

fn run_sign_aliyun_acs3(input: &Map<String, Value>) -> CoreResult<Value> {
    let ak = opt_str(input, "access_key_id").unwrap_or("");
    let sk = opt_str(input, "secret_access_key").unwrap_or("");
    let host = opt_str(input, "host").unwrap_or("");
    let path = opt_str(input, "path").unwrap_or("");
    let action = opt_str(input, "action").unwrap_or("");
    let version = opt_str(input, "version").unwrap_or("");
    let now = parse_utc(req_str(input, "now")?)?;
    let nonce = opt_str(input, "nonce").unwrap_or("");
    let body = opt_str(input, "body").unwrap_or("").as_bytes();
    let query = opt_str(input, "query").unwrap_or("");
    let method = opt_str(input, "method").unwrap_or("POST");
    let sec_tok = opt_str(input, "security_token");
    match sign_aliyun_acs3_request(
        ak, sk, host, path, action, version, body, query, method, sec_tok, now, nonce,
    ) {
        Ok(signed) => Ok(json!({
            "ok": true,
            "method": signed.method,
            "url": signed.url,
            "headers": signed.headers,
            "body_utf8": String::from_utf8_lossy(&signed.body),
        })),
        Err(err) => Ok(err_json(&err)),
    }
}

fn build_mock_response(input: &Map<String, Value>) -> CoreResult<(HttpResponse, DateTime<Utc>)> {
    let status = input
        .get("status")
        .and_then(Value::as_u64)
        .ok_or_else(|| CoreError::Validation("missing integer 'status'".to_string()))?
        as u16;
    let headers = parse_headers(input.get("headers"));
    let body = opt_str(input, "body_text")
        .unwrap_or("")
        .as_bytes()
        .to_vec();
    let now = parse_utc(req_str(input, "now")?)?;
    Ok((
        HttpResponse {
            status,
            headers,
            body,
        },
        now,
    ))
}

fn run_http_classify<F>(input: &Map<String, Value>, f: F) -> CoreResult<Value>
where
    F: FnOnce(&HttpResponse, DateTime<Utc>) -> Result<Value, ProviderErrorDetail>,
{
    let (resp, now) = build_mock_response(input)?;
    match f(&resp, now) {
        Ok(body) => Ok(json!({ "ok": true, "body": body })),
        Err(err) => Ok(err_json(&err)),
    }
}

fn run_bailian_gateway_classify(input: &Map<String, Value>) -> CoreResult<Value> {
    let (resp, now) = build_mock_response(input)?;
    match classify_bailian_gateway_response(&resp, now) {
        Ok(GatewayResponseOutcome::Payload(payload)) => Ok(json!({
            "ok": true,
            "outcome": "payload",
            "payload": payload,
        })),
        Ok(GatewayResponseOutcome::TokenExpired) => Ok(json!({
            "ok": true,
            "outcome": "token_expired",
        })),
        Err(err) => Ok(err_json(&err)),
    }
}

fn run_antigravity_client(input: &Map<String, Value>) -> CoreResult<Value> {
    let now = parse_utc(req_str(input, "now")?)?;
    let mut endpoints = Vec::new();
    if let Some(arr) = input.get("endpoints").and_then(Value::as_array) {
        for item in arr {
            let obj = item
                .as_object()
                .ok_or_else(|| CoreError::Validation("endpoint must be object".to_string()))?;
            let pid = obj.get("pid").and_then(Value::as_u64).unwrap_or(1) as u32;
            let host = opt_str(obj, "host").unwrap_or("127.0.0.1");
            let port = obj.get("port").and_then(Value::as_u64).unwrap_or(44300) as u16;
            let csrf = opt_str(obj, "csrf_token").unwrap_or("tok");
            let scheme = opt_str(obj, "scheme").unwrap_or("https");
            let ep = LocalServerEndpoint::new(pid, host, port, csrf, scheme)
                .map_err(|e| CoreError::Validation(e.message))?;
            endpoints.push(ep);
        }
    }

    let mut routes: BTreeMap<String, (u16, String)> = BTreeMap::new();
    if let Some(arr) = input.get("responses").and_then(Value::as_array) {
        for item in arr {
            if let Some(obj) = item.as_object() {
                let path = opt_str(obj, "method_path").unwrap_or("").to_string();
                let status = obj.get("status").and_then(Value::as_u64).unwrap_or(200) as u16;
                let body = match obj.get("body") {
                    Some(Value::String(s)) => s.clone(),
                    Some(other) => serde_json::to_string(other).unwrap_or_default(),
                    None => "{}".to_string(),
                };
                routes.insert(path, (status, body));
            }
        }
    }

    let transport = MockTransport::with_handler(move |req| {
        for (path, (status, body)) in &routes {
            if req.url.ends_with(path) {
                return Ok(HttpResponse::json(*status, body));
            }
        }
        Ok(HttpResponse::json(404, "{}"))
    });
    let discovery = StaticServerDiscovery { endpoints };
    let mut client = AntigravityClient::new(transport, discovery);
    Ok(snap_json(client.query(now)))
}

fn run_codex_parse_jsonl(input: &Map<String, Value>) -> CoreResult<Value> {
    let now = parse_utc(req_str(input, "now")?)?;
    let lines: Vec<String> = input
        .get("lines")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_str)
                .map(ToString::to_string)
                .collect()
        })
        .unwrap_or_default();
    let refs: Vec<&str> = lines.iter().map(String::as_str).collect();
    match extract_latest_rate_limits_from_jsonl_lines(refs) {
        None => Ok(json!({ "found": false })),
        Some((rl, ts)) => {
            let observed = ts.unwrap_or(now);
            match parse_codex_rate_limits(&rl, observed) {
                Ok(snap) => Ok(json!({
                    "found": true,
                    "observed_at": ts.map(datetime_to_iso),
                    "snapshot": snap.to_json_value(),
                })),
                Err(err) => Ok(err_json(&err)),
            }
        }
    }
}
