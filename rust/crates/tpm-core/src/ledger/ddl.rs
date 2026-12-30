#![forbid(unsafe_code)]

use chrono::{DateTime, Utc};
use rust_decimal::Decimal;
use serde::Deserialize;

use crate::decimal::{decimal_to_str, parse_decimal_str};
use crate::schema::metered::{normalize_currency, TokenUsageBreakdown, METERED_LEDGER_VERSION};

use rusqlite::{params, Connection, Transaction};

pub(crate) fn bump_mutation_seq_tx(
    tx: &Transaction<'_>,
    now_rfc3339: &str,
) -> crate::error::CoreResult<()> {
    let cur: i64 = tx
        .query_row(
            "SELECT CAST(value AS INTEGER) FROM schema_meta WHERE key = 'mutation_seq'",
            [],
            |r| r.get(0),
        )
        .unwrap_or(0);
    let next = (cur + 1).to_string();
    tx.execute(
        "INSERT INTO schema_meta (key, value, updated_at) VALUES ('mutation_seq', ?1, ?2)
         ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        params![next, now_rfc3339],
    )?;
    Ok(())
}

pub(crate) fn read_mutation_seq(conn: &Connection) -> i64 {
    conn.query_row(
        "SELECT CAST(value AS INTEGER) FROM schema_meta WHERE key = 'mutation_seq'",
        [],
        |r| r.get(0),
    )
    .unwrap_or(0)
}

pub const SCHEMA_SQL: &str = r#"
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    ts_utc TEXT NOT NULL,
    ts_epoch_ms INTEGER NOT NULL,
    utc_month TEXT NOT NULL,
    account_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    requests INTEGER NOT NULL DEFAULT 0,
    reasoning_included_in_output INTEGER,
    total_tokens INTEGER GENERATED ALWAYS AS (
        input_tokens + output_tokens + cache_read_tokens + cache_write_tokens +
        CASE
            WHEN reasoning_included_in_output = 1 THEN MAX(0, reasoning_tokens - output_tokens)
            WHEN reasoning_included_in_output = 0 THEN reasoning_tokens
            ELSE CASE WHEN reasoning_tokens > output_tokens THEN reasoning_tokens ELSE 0 END
        END
    ) STORED,
    estimated_cost_dec TEXT,
    cache_saved_cost_dec TEXT,
    currency TEXT NOT NULL,
    pricing_rule_id TEXT,
    status_code INTEGER NOT NULL DEFAULT 200,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    source_rank INTEGER GENERATED ALWAYS AS (
        CASE WHEN source = 'local_proxy' THEN 1 ELSE 0 END
    ) STORED,
    request_id TEXT,
    host TEXT
) STRICT;

CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts_epoch_ms);
CREATE INDEX IF NOT EXISTS idx_events_account_ts ON events(account_id, ts_epoch_ms);
CREATE INDEX IF NOT EXISTS idx_events_month_account ON events(utc_month, account_id);
CREATE INDEX IF NOT EXISTS idx_events_request_id ON events(request_id) WHERE request_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_events_model_ts ON events(model, ts_epoch_ms);

CREATE TABLE IF NOT EXISTS daily_model_rollup (
    utc_date TEXT NOT NULL,
    account_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    currency TEXT NOT NULL,
    source TEXT NOT NULL,
    host TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    requests INTEGER NOT NULL DEFAULT 0,
    estimated_cost_dec TEXT NOT NULL DEFAULT '0',
    cache_saved_cost_dec TEXT NOT NULL DEFAULT '0',
    event_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (utc_date, account_id, provider, model, currency, source, host)
) STRICT;

CREATE TABLE IF NOT EXISTS log_cursors (
    cursor_kind TEXT NOT NULL,
    cursor_key TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (cursor_kind, cursor_key)
) STRICT;
"#;

pub const UPSERT_EVENT_SQL: &str = r#"
INSERT INTO events (
    event_id, ts_utc, ts_epoch_ms, utc_month, account_id, provider, model,
    input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
    reasoning_tokens, requests, reasoning_included_in_output,
    estimated_cost_dec, cache_saved_cost_dec, currency, pricing_rule_id,
    status_code, latency_ms, source, request_id, host
) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19, ?20, ?21, ?22, ?23)
ON CONFLICT(event_id) DO UPDATE SET
    ts_utc = excluded.ts_utc,
    ts_epoch_ms = excluded.ts_epoch_ms,
    utc_month = excluded.utc_month,
    account_id = excluded.account_id,
    provider = excluded.provider,
    model = excluded.model,
    input_tokens = excluded.input_tokens,
    output_tokens = excluded.output_tokens,
    cache_read_tokens = excluded.cache_read_tokens,
    cache_write_tokens = excluded.cache_write_tokens,
    reasoning_tokens = excluded.reasoning_tokens,
    requests = excluded.requests,
    reasoning_included_in_output = excluded.reasoning_included_in_output,
    estimated_cost_dec = excluded.estimated_cost_dec,
    cache_saved_cost_dec = excluded.cache_saved_cost_dec,
    currency = excluded.currency,
    pricing_rule_id = excluded.pricing_rule_id,
    status_code = excluded.status_code,
    latency_ms = excluded.latency_ms,
    source = excluded.source,
    request_id = COALESCE(excluded.request_id, events.request_id),
    host = COALESCE(excluded.host, events.host)
WHERE (excluded.source_rank, excluded.output_tokens, excluded.total_tokens)
    > (events.source_rank, events.output_tokens, events.total_tokens);
"#;

#[derive(Deserialize)]
struct RawEventLine {
    v: u32,
    id: String,
    t: String,
    account_id: String,
    provider: String,
    #[serde(default)]
    model: Option<String>,
    #[serde(default)]
    usage: TokenUsageBreakdown,
    #[serde(default, deserialize_with = "de_opt_scalar_str")]
    estimated_cost: Option<String>,
    #[serde(default, deserialize_with = "de_opt_scalar_str")]
    cache_saved_cost: Option<String>,
    #[serde(default)]
    currency: Option<String>,
    #[serde(default)]
    pricing_rule_id: Option<String>,
    #[serde(default)]
    status_code: Option<i64>,
    #[serde(default)]
    latency_ms: Option<i64>,
    #[serde(default)]
    source: Option<String>,
    #[serde(default)]
    rid: Option<String>,
    #[serde(default)]
    host: Option<String>,
}

pub(crate) struct ParsedEventRow {
    pub event_id: String,
    pub ts_utc: String,
    pub ts_epoch_ms: i64,
    pub utc_month: String,
    pub account_id: String,
    pub provider: String,
    pub model: String,
    pub usage: TokenUsageBreakdown,
    pub reasoning_flag_sql: Option<i64>,
    pub total_tokens: i64,
    pub estimated_cost_dec: Option<Decimal>,
    pub estimated_cost_str: Option<String>,
    pub cache_saved_cost_str: Option<String>,
    pub currency: String,
    pub pricing_rule_id: Option<String>,
    pub status_code: i64,
    pub latency_ms: i64,
    pub source: String,
    pub source_rank: i64,
    pub request_id: Option<String>,
    pub host: Option<String>,
}

pub(crate) fn parse_jsonl_event_fast(line: &str) -> Option<ParsedEventRow> {
    let raw: RawEventLine = serde_json::from_str(line).ok()?;
    if raw.v != METERED_LEDGER_VERSION {
        return None;
    }
    let event_id = raw.id.trim().to_string();
    if event_id.is_empty() {
        return None;
    }
    let ts_utc = raw.t.trim().to_string();
    let dt = DateTime::parse_from_rfc3339(&ts_utc).ok()?;
    let dt_utc = dt.with_timezone(&Utc);
    let ts_epoch_ms = dt_utc.timestamp_millis();
    let utc_month = dt_utc.format("%Y-%m").to_string();

    let source = raw.source.unwrap_or_else(|| "local_proxy".to_string());
    if source != "local_proxy" && source != "local_log" {
        return None;
    }
    let source_rank = if source == "local_proxy" { 1 } else { 0 };

    let estimated_cost_dec = match raw.estimated_cost.as_deref().map(str::trim) {
        None | Some("") => None,
        Some(s) => Some(parse_decimal_str(s, "estimated_cost").ok()?),
    };
    let cache_saved_cost_dec = match raw.cache_saved_cost.as_deref().map(str::trim) {
        None | Some("") => None,
        Some(s) => Some(parse_decimal_str(s, "cache_saved_cost").ok()?),
    };

    let usage = TokenUsageBreakdown {
        input_tokens: raw.usage.input_tokens.max(0),
        output_tokens: raw.usage.output_tokens.max(0),
        cache_read_tokens: raw.usage.cache_read_tokens.max(0),
        cache_write_tokens: raw.usage.cache_write_tokens.max(0),
        reasoning_tokens: raw.usage.reasoning_tokens.max(0),
        requests: raw.usage.requests.max(0),
        reasoning_included_in_output: raw.usage.reasoning_included_in_output,
        extra: raw.usage.extra,
    };
    let total_tokens = usage.total_tokens();
    let reasoning_flag_sql = usage
        .reasoning_included_in_output
        .map(|b| if b { 1 } else { 0 });

    let model = raw
        .model
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("unknown")
        .chars()
        .take(120)
        .collect();
    let currency = normalize_currency(raw.currency.as_deref(), "CNY");
    let request_id = raw
        .rid
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|s| s.chars().take(128).collect());
    let host = raw
        .host
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|s| s.to_ascii_lowercase().chars().take(32).collect());

    Some(ParsedEventRow {
        event_id,
        ts_utc,
        ts_epoch_ms,
        utc_month,
        account_id: raw.account_id,
        provider: raw.provider,
        model,
        usage,
        reasoning_flag_sql,
        total_tokens,
        estimated_cost_dec,
        estimated_cost_str: estimated_cost_dec.map(decimal_to_str),
        cache_saved_cost_str: cache_saved_cost_dec.map(decimal_to_str),
        currency,
        pricing_rule_id: raw.pricing_rule_id,
        status_code: raw.status_code.unwrap_or(200),
        latency_ms: raw.latency_ms.unwrap_or(0).max(0),
        source,
        source_rank,
        request_id,
        host,
    })
}

fn de_opt_scalar_str<'de, D>(deserializer: D) -> Result<Option<String>, D::Error>
where
    D: serde::Deserializer<'de>,
{
    struct Visitor;
    impl<'de> serde::de::Visitor<'de> for Visitor {
        type Value = Option<String>;

        fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str("null, string, or numeric decimal")
        }

        fn visit_none<E>(self) -> Result<Self::Value, E> {
            Ok(None)
        }

        fn visit_unit<E>(self) -> Result<Self::Value, E> {
            Ok(None)
        }

        fn visit_str<E>(self, v: &str) -> Result<Self::Value, E> {
            Ok(Some(v.to_string()))
        }

        fn visit_string<E>(self, v: String) -> Result<Self::Value, E> {
            Ok(Some(v))
        }

        fn visit_i64<E>(self, v: i64) -> Result<Self::Value, E> {
            Ok(Some(v.to_string()))
        }

        fn visit_u64<E>(self, v: u64) -> Result<Self::Value, E> {
            Ok(Some(v.to_string()))
        }

        fn visit_f64<E>(self, v: f64) -> Result<Self::Value, E>
        where
            E: serde::de::Error,
        {
            if !v.is_finite() {
                return Err(E::custom("non-finite decimal"));
            }
            Ok(Some(v.to_string()))
        }
    }
    deserializer.deserialize_any(Visitor)
}
