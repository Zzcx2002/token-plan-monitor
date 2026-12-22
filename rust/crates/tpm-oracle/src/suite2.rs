#![forbid(unsafe_code)]

//! Golden Oracle Suite 2 runner: 5 metered API clients (balance + daily bills + HTTP
//! error classification) and dispatch to 7 local JSONL & read-only SQLite readers.

use std::collections::BTreeMap;

use chrono::{DateTime, NaiveDate, Utc};
use serde_json::{json, Map, Value};
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::http::{HttpResponse, MockTransport};
use tpm_core::metered::clients::bailian::{parse_bailian_balance, BailianMeteredClient};
use tpm_core::metered::clients::deepseek::DeepSeekMeteredClient;
use tpm_core::metered::clients::mimo::{parse_mimo_balance, XiaomiMiMoMeteredClient};
use tpm_core::metered::clients::openai_compat::OpenAiCompatMeteredClient;
use tpm_core::metered::clients::volcengine::{
    classify_volcengine_billing_response, parse_volcengine_balance, VolcengineMeteredClient,
};
use tpm_core::metered::readers::jsonl_reader::JsonlLogKind;
use tpm_core::providers::ProviderErrorDetail;
use tpm_core::schema::metered::MeteredAccountConfig;
use tpm_core::schema::metered_ledger::{MeteredBalance, OfficialDailyBill};

use crate::suite2_readers::{
    run_hermes_sqlite_poll, run_jsonl_codex, run_jsonl_incremental, run_jsonl_lines,
    run_sqlite_session_poll,
};

fn parse_utc(raw: &str) -> CoreResult<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(raw)
        .map(|d| d.with_timezone(&Utc))
        .map_err(|e| CoreError::Validation(format!("invalid RFC3339 timestamp {raw}: {e}")))
}

fn parse_date(raw: &str) -> CoreResult<NaiveDate> {
    NaiveDate::parse_from_str(raw, "%Y-%m-%d")
        .map_err(|e| CoreError::Validation(format!("invalid date {raw}: {e}")))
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

fn balance_json(res: Result<MeteredBalance, ProviderErrorDetail>) -> CoreResult<Value> {
    match res {
        Ok(bal) => Ok(json!({ "ok": true, "balance": serde_json::to_value(bal)? })),
        Err(err) => Ok(err_json(&err)),
    }
}

fn bills_json(
    res: Result<Vec<OfficialDailyBill>, ProviderErrorDetail>,
    truncated: bool,
) -> CoreResult<Value> {
    match res {
        Ok(bills) => Ok(json!({
            "ok": true,
            "bills": serde_json::to_value(bills)?,
            "truncated": truncated,
        })),
        Err(err) => Ok(err_json(&err)),
    }
}

fn dummy_account(
    id: &str,
    provider: &str,
    currency: &str,
    region: &str,
    base_url: &str,
) -> MeteredAccountConfig {
    MeteredAccountConfig {
        account_id: id.to_string(),
        provider: provider.to_string(),
        label: id.to_string(),
        enabled: true,
        region: region.to_string(),
        base_url: base_url.to_string(),
        reuse_plan_credentials: false,
        currency: currency.to_string(),
        daily_budget: None,
        monthly_budget: None,
        balance_alert_threshold: None,
        spike_10m_threshold: None,
        proxy_inject_key: false,
        refresh_minutes: 15,
        allow_unauthenticated_passthrough: true,
        extra: BTreeMap::new(),
    }
}

fn push_mock_pages(transport: &MockTransport, input: &Map<String, Value>) -> CoreResult<()> {
    let pages = input
        .get("pages")
        .and_then(Value::as_array)
        .ok_or_else(|| CoreError::Validation("missing 'pages' array".to_string()))?;
    for page in pages {
        let obj = page
            .as_object()
            .ok_or_else(|| CoreError::Validation("page must be object".to_string()))?;
        let status = obj.get("status").and_then(Value::as_u64).unwrap_or(200) as u16;
        let headers = parse_headers(obj.get("headers"));
        let body_bytes = match obj.get("body") {
            Some(Value::String(s)) => s.as_bytes().to_vec(),
            Some(other) => serde_json::to_vec(other)?,
            None => Vec::new(),
        };
        transport.push_response(Ok(HttpResponse {
            status,
            headers,
            body: body_bytes,
        }));
    }
    Ok(())
}

pub fn run_suite2_fixture(fixture: &Value) -> CoreResult<Value> {
    let obj = fixture
        .as_object()
        .ok_or_else(|| CoreError::Validation("fixture must be JSON object".to_string()))?;
    let op = req_str(obj, "op")?;
    let input = obj
        .get("input")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::Validation("fixture missing 'input' object".to_string()))?;

    match op {
        "volcengine_balance" => {
            let body = input.get("body").unwrap_or(&Value::Null);
            let now = parse_utc(req_str(input, "queried_at")?)?;
            balance_json(parse_volcengine_balance(body, now))
        }
        "volcengine_http_classify" => {
            let action = opt_str(input, "action").unwrap_or("QueryBalanceAcct");
            let status = input.get("status").and_then(Value::as_u64).unwrap_or(200) as u16;
            let headers = parse_headers(input.get("headers"));
            let body_text = opt_str(input, "body_text").unwrap_or("");
            let now = parse_utc(req_str(input, "now")?)?;
            let resp = HttpResponse {
                status,
                headers,
                body: body_text.as_bytes().to_vec(),
            };
            match classify_volcengine_billing_response(action, &resp, now) {
                Ok(body) => Ok(json!({ "ok": true, "body": body })),
                Err(err) => Ok(err_json(&err)),
            }
        }
        "volcengine_bills" => {
            let aid = opt_str(input, "account_id").unwrap_or("volc_1");
            let region = opt_str(input, "region").unwrap_or("cn-beijing");
            let start = parse_date(req_str(input, "start_date")?)?;
            let end = parse_date(req_str(input, "end_date")?)?;
            let now = parse_utc(req_str(input, "now")?)?;
            let transport = MockTransport::new();
            push_mock_pages(&transport, input)?;
            let cfg = dummy_account(aid, "volcengine_metered", "CNY", region, "");
            let mut client = VolcengineMeteredClient::new(&cfg, "ak-demo", "sk-demo", &transport);
            let res = client.fetch_daily_bills(start, end, now);
            bills_json(res, client.last_bills_truncated())
        }
        "bailian_balance" => {
            let body = input.get("body").unwrap_or(&Value::Null);
            let now = parse_utc(req_str(input, "queried_at")?)?;
            balance_json(parse_bailian_balance(body, now))
        }
        "bailian_bills" => {
            let aid = opt_str(input, "account_id").unwrap_or("bailian_1");
            let start = parse_date(req_str(input, "start_date")?)?;
            let end = parse_date(req_str(input, "end_date")?)?;
            let now = parse_utc(req_str(input, "now")?)?;
            let transport = MockTransport::new();
            push_mock_pages(&transport, input)?;
            let cfg = dummy_account(aid, "bailian_metered", "CNY", "cn-beijing", "");
            let mut client = BailianMeteredClient::new(&cfg, "ak-demo", "sk-demo", &transport);
            let res = client.fetch_daily_bills(start, end, now);
            bills_json(res, client.last_bills_truncated())
        }
        "deepseek_balance" => {
            let curr = opt_str(input, "currency").unwrap_or("CNY");
            let status = input.get("status").and_then(Value::as_u64).unwrap_or(200) as u16;
            let headers = parse_headers(input.get("headers"));
            let body_text = opt_str(input, "body_text").unwrap_or("");
            let now = parse_utc(req_str(input, "queried_at")?)?;
            let transport = MockTransport::new();
            transport.push_response(Ok(HttpResponse {
                status,
                headers,
                body: body_text.as_bytes().to_vec(),
            }));
            let cfg = dummy_account("ds_1", "deepseek", curr, "cn", "");
            let client = match DeepSeekMeteredClient::new(&cfg, "sk-ds-demo", &transport) {
                Ok(c) => c,
                Err(err) => return Ok(err_json(&err)),
            };
            balance_json(client.fetch_balance(now))
        }
        "mimo_balance" => {
            let curr = opt_str(input, "currency").unwrap_or("CNY");
            let body = input.get("body").unwrap_or(&Value::Null);
            let now = parse_utc(req_str(input, "queried_at")?)?;
            balance_json(parse_mimo_balance(body, curr, now))
        }
        "mimo_bills" => {
            let aid = opt_str(input, "account_id").unwrap_or("mimo_1");
            let start = parse_date(req_str(input, "start_date")?)?;
            let end = parse_date(req_str(input, "end_date")?)?;
            let now = parse_utc(req_str(input, "now")?)?;
            let transport = MockTransport::new();
            push_mock_pages(&transport, input)?;
            let cfg = dummy_account(aid, "xiaomi_mimo", "CNY", "cn", "");
            let mut client = match XiaomiMiMoMeteredClient::new(&cfg, "sk-mimo-demo", &transport) {
                Ok(c) => c,
                Err(err) => return Ok(err_json(&err)),
            };
            let res = client.fetch_daily_bills(start, end, now);
            bills_json(res, client.last_bills_truncated())
        }
        "openai_compat_balance" => {
            let base_url = opt_str(input, "base_url").unwrap_or("");
            let api_key = opt_str(input, "api_key").unwrap_or("");
            let now = parse_utc(req_str(input, "queried_at")?)?;
            let transport = MockTransport::new();
            if let Some(body_text) = opt_str(input, "body_text") {
                let status = input.get("status").and_then(Value::as_u64).unwrap_or(200) as u16;
                transport.push_response(Ok(HttpResponse::json(status, body_text)));
            }
            let cfg = dummy_account("oai_1", "openai_compatible", "USD", "global", base_url);
            let client = match OpenAiCompatMeteredClient::new(&cfg, api_key, &transport) {
                Ok(c) => c,
                Err(err) => return Ok(err_json(&err)),
            };
            match client.fetch_balance(now) {
                Ok(Some(bal)) => Ok(json!({ "ok": true, "balance": serde_json::to_value(bal)? })),
                Ok(None) => Ok(json!({ "ok": true, "balance": Value::Null })),
                Err(err) => Ok(err_json(&err)),
            }
        }
        "jsonl_claude" => run_jsonl_lines(input, JsonlLogKind::Claude),
        "jsonl_codex" => run_jsonl_codex(input),
        "jsonl_antigravity" => run_jsonl_lines(input, JsonlLogKind::Antigravity),
        "jsonl_openclaw" => run_jsonl_lines(input, JsonlLogKind::OpenClaw),
        "jsonl_incremental_file" => run_jsonl_incremental(input),
        "sqlite_session_poll" => run_sqlite_session_poll(input),
        "hermes_sqlite_poll" => run_hermes_sqlite_poll(input),
        other => Err(CoreError::Validation(format!(
            "unsupported suite2 op: {other}"
        ))),
    }
}
