#![forbid(unsafe_code)]

//! Formula-injection-safe CSV exporter for metered events, daily buckets, and
//! per-model `TokenStatsSnapshot` tables.
//!
//! Exact parity with frozen Python `core/export.py` and `metered/token_presentation.py`:
//! - Neutralizes spreadsheet formula prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`),
//!   including after leading whitespace, by prepending `'`.
//! - RFC-4180 / Python `csv.writer` minimal quoting (`lineterminator="\n"`).

use std::fmt::Write as _;

use rust_decimal::Decimal;

use crate::metered::datetime_from_iso;
use crate::metered::reconciler::DailyCostBucket;
use crate::metered::token_stats::TokenStatsSnapshot;
use crate::providers::models::datetime_to_iso;
use crate::schema::metered_ledger::MeteredLedgerEvent;

const FORMULA_PREFIXES: &[char] = &['=', '+', '-', '@', '\t', '\r'];

/// Neutralize spreadsheet formula injection prefixes (exact parity with `core/export.py::_csv_cell`).
pub fn sanitize_csv_cell(value: &str) -> String {
    let starts_unsafe = value
        .chars()
        .next()
        .is_some_and(|c| FORMULA_PREFIXES.contains(&c));
    let trimmed_starts_unsafe = value
        .trim_start()
        .chars()
        .next()
        .is_some_and(|c| FORMULA_PREFIXES.contains(&c));
    if starts_unsafe || trimmed_starts_unsafe {
        format!("'{value}")
    } else {
        value.to_string()
    }
}

/// Escape one CSV field using RFC-4180 / Python `csv.writer` (`QUOTE_MINIMAL`) rules.
pub fn csv_escape_field(field: &str) -> String {
    if field.contains([',', '"', '\n', '\r']) {
        let mut out = String::with_capacity(field.len() + 2);
        out.push('"');
        for ch in field.chars() {
            if ch == '"' {
                out.push('"');
            }
            out.push(ch);
        }
        out.push('"');
        out
    } else {
        field.to_string()
    }
}

fn push_csv_row(buf: &mut String, cells: &[String]) {
    for (idx, cell) in cells.iter().enumerate() {
        if idx > 0 {
            buf.push(',');
        }
        buf.push_str(&csv_escape_field(cell));
    }
    buf.push('\n');
}

fn format_dec_cell(val: Option<Decimal>) -> String {
    match val {
        None => String::new(),
        Some(d) => {
            if d.is_zero() && d.is_sign_negative() {
                "0".to_string()
            } else {
                d.to_string()
            }
        }
    }
}

/// Export [`MeteredLedgerEvent`] rows to formula-safe CSV text
/// (matching `core/export.py::export_metered_csv`; set `with_bom = true` for UTF-8-SIG).
pub fn export_metered_events_csv(events: &[MeteredLedgerEvent], with_bom: bool) -> String {
    let mut buf = String::new();
    if with_bom {
        buf.push('\u{feff}');
    }
    push_csv_row(
        &mut buf,
        &[
            "timestamp",
            "event_id",
            "account_id",
            "provider",
            "model",
            "input_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "output_tokens",
            "reasoning_tokens",
            "total_tokens",
            "estimated_cost",
            "cache_saved_cost",
            "currency",
            "status_code",
            "latency_ms",
            "source",
        ]
        .map(str::to_string),
    );
    for ev in events {
        let ts_iso = datetime_from_iso(&ev.t)
            .map(datetime_to_iso)
            .unwrap_or_else(|| ev.t.clone());
        let u = &ev.usage;
        let row = [
            sanitize_csv_cell(&ts_iso),
            sanitize_csv_cell(&ev.id),
            sanitize_csv_cell(&ev.account_id),
            sanitize_csv_cell(&ev.provider),
            sanitize_csv_cell(&ev.model),
            u.input_tokens.to_string(),
            u.cache_read_tokens.to_string(),
            u.cache_write_tokens.to_string(),
            u.output_tokens.to_string(),
            u.reasoning_tokens.to_string(),
            u.total_tokens().to_string(),
            sanitize_csv_cell(ev.estimated_cost.as_deref().unwrap_or("")),
            sanitize_csv_cell(ev.cache_saved_cost.as_deref().unwrap_or("")),
            sanitize_csv_cell(&ev.currency),
            ev.status_code.to_string(),
            ev.latency_ms.to_string(),
            sanitize_csv_cell(&ev.source),
        ];
        push_csv_row(&mut buf, &row);
    }
    buf
}

/// Export reconciled [`DailyCostBucket`] rows to formula-safe CSV text
/// (matching `core/export.py::export_metered_daily_buckets_csv`).
pub fn export_metered_daily_buckets_csv(
    buckets: &[DailyCostBucket],
    currency_code: &str,
) -> String {
    let mut buf = String::new();
    push_csv_row(
        &mut buf,
        &[
            "date",
            "account_id",
            "currency",
            "status",
            "primary_cost",
            "official_cost",
            "estimated_cost",
            "cache_saved_cost",
            "input_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "output_tokens",
            "reasoning_tokens",
            "total_tokens",
            "requests",
        ]
        .map(str::to_string),
    );
    for b in buckets {
        let curr = if b.currency.is_empty() {
            currency_code
        } else {
            b.currency.as_str()
        };
        let u = &b.usage;
        let row = [
            sanitize_csv_cell(&b.date),
            sanitize_csv_cell(&b.account_id),
            sanitize_csv_cell(curr),
            sanitize_csv_cell(&b.status),
            sanitize_csv_cell(&format_dec_cell(Some(b.primary_cost))),
            sanitize_csv_cell(&format_dec_cell(b.official_cost)),
            sanitize_csv_cell(&format_dec_cell(b.estimated_cost)),
            sanitize_csv_cell(&format_dec_cell(Some(b.cache_saved_cost))),
            u.input_tokens.to_string(),
            u.cache_read_tokens.to_string(),
            u.cache_write_tokens.to_string(),
            u.output_tokens.to_string(),
            u.reasoning_tokens.to_string(),
            u.total_tokens().to_string(),
            u.requests.to_string(),
        ];
        push_csv_row(&mut buf, &row);
    }
    buf
}

/// Export per-model [`TokenStatsSnapshot`] rows to formula-safe CSV text
/// (matching `metered/token_presentation.py::format_token_stats_csv`).
pub fn format_token_stats_csv(snap: &TokenStatsSnapshot) -> String {
    let mut buf = String::new();
    push_csv_row(
        &mut buf,
        &[
            "model",
            "sources",
            "total_tokens",
            "share_pct",
            "input_tokens",
            "output_tokens",
            "pure_output_tokens",
            "reasoning_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "cache_hit_pct",
            "requests",
        ]
        .map(str::to_string),
    );
    for m in &snap.models {
        let u = m.usage;
        let mut tags = m.sources.clone();
        for h in &m.hosts {
            if !tags.contains(h) {
                tags.push(h.clone());
            }
        }
        let mut share_pct = String::new();
        let _ = write!(&mut share_pct, "{:.2}", m.share_of_total * 100.0);
        let mut hit_pct = String::new();
        let _ = write!(&mut hit_pct, "{:.2}", u.cache_hit_ratio() * 100.0);
        let row = [
            sanitize_csv_cell(&m.model),
            sanitize_csv_cell(&tags.join(";")),
            u.total_tokens().to_string(),
            share_pct,
            u.input_tokens.to_string(),
            u.output_tokens.to_string(),
            u.pure_output_tokens.to_string(),
            u.reasoning_tokens.to_string(),
            u.cache_read_tokens.to_string(),
            u.cache_write_tokens.to_string(),
            hit_pct,
            u.requests.to_string(),
        ];
        push_csv_row(&mut buf, &row);
    }
    buf
}
