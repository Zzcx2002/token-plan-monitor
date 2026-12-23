#![forbid(unsafe_code)]

//! Non-destructive JSONL integrity helpers, Python v0.4.0-compatible dual-write
//! appender, and `--migrate-only` orchestration for `MeteredLedger`.

use std::collections::BTreeMap;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use chrono::{DateTime, SecondsFormat, Utc};
use rusqlite::{params, TransactionBehavior};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::atomic_io::is_unsafe_path;
use crate::error::{CoreError, CoreResult};
use crate::ledger::ddl::{bump_mutation_seq_tx, UPSERT_EVENT_SQL};
use crate::ledger::{LedgerTotals, MeteredLedger};
use crate::schema::metered::normalize_currency;
use crate::schema::metered_ledger::MeteredLedgerEvent;
use crate::vault::validate_metered_account_id;

/// Outcome of an integrity-verified `--migrate-only` run.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct VerifiedMigrationSummary {
    pub files_scanned: usize,
    pub lines_read: usize,
    pub lines_skipped: usize,
    pub elapsed_ms: u64,
    pub totals: LedgerTotals,
    pub verified: bool,
    pub jsonl_dual_write_compat: bool,
    pub jsonl_intact: bool,
}

/// Compute lowercase hex SHA-256 digest of a regular file.
pub fn sha256_file(path: &Path) -> CoreResult<String> {
    let mut file = File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 16 * 1024];
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    let digest = hasher.finalize();
    let mut hex = String::with_capacity(64);
    for b in digest {
        use std::fmt::Write as _;
        let _ = write!(hex, "{b:02x}");
    }
    Ok(hex)
}

/// Deterministic fingerprint of `events_dir/*.jsonl` computed from sorted
/// `(filename, byte_len, mtime_ms)` tuples. Zero file content reads.
pub fn compute_events_dir_fingerprint(events_dir: &Path) -> CoreResult<String> {
    let mut entries: Vec<(String, u64, u128)> = Vec::new();
    if events_dir.is_dir() {
        for entry in fs::read_dir(events_dir)? {
            let entry = entry?;
            let path = entry.path();
            if path.extension().and_then(|e| e.to_str()) != Some("jsonl") {
                continue;
            }
            let meta = match fs::metadata(&path) {
                Ok(m) if m.is_file() => m,
                _ => continue,
            };
            let name = entry.file_name().to_string_lossy().into_owned();
            let mtime_ms = meta
                .modified()
                .ok()
                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                .map_or(0, |d| d.as_millis());
            entries.push((name, meta.len(), mtime_ms));
        }
    }
    entries.sort_by(|a, b| a.0.cmp(&b.0));
    let mut hasher = Sha256::new();
    for (name, len, mtime_ms) in entries {
        hasher.update(name.as_bytes());
        hasher.update(b"\t");
        hasher.update(len.to_string().as_bytes());
        hasher.update(b"\t");
        hasher.update(mtime_ms.to_string().as_bytes());
        hasher.update(b"\n");
    }
    let digest = hasher.finalize();
    let mut hex = String::with_capacity(64);
    for b in digest {
        use std::fmt::Write as _;
        let _ = write!(hex, "{b:02x}");
    }
    Ok(hex)
}

/// Snapshot sorted `*.jsonl` file paths and their SHA-256 digests under `events_dir`.
pub fn snapshot_jsonl_hashes(events_dir: &Path) -> CoreResult<BTreeMap<PathBuf, String>> {
    let mut out = BTreeMap::new();
    if !events_dir.is_dir() {
        return Ok(out);
    }
    for entry in fs::read_dir(events_dir)? {
        let path = entry?.path();
        if path.extension().and_then(|e| e.to_str()) == Some("jsonl") && path.is_file() {
            let hash = sha256_file(&path)?;
            out.insert(path, hash);
        }
    }
    Ok(out)
}

/// Run idempotent JSONL -> SQLite migration honoring `jsonl_dual_write_compat`
/// (defaults to `1` on new databases via `INSERT OR IGNORE`; preserves explicit `0`)
/// and confirm every source `.jsonl` SHA-256 is byte-for-byte unchanged.
pub fn migrate_with_integrity_check(
    ledger: &mut MeteredLedger,
    events_dir: &Path,
) -> CoreResult<VerifiedMigrationSummary> {
    let before = snapshot_jsonl_hashes(events_dir)?;
    let report = ledger.migrate_jsonl_dir(events_dir)?;
    let after = snapshot_jsonl_hashes(events_dir)?;
    if before != after {
        return Err(CoreError::LedgerVerification(
            "source .jsonl files changed during migration".to_string(),
        ));
    }
    Ok(VerifiedMigrationSummary {
        files_scanned: report.files_scanned,
        lines_read: report.lines_read,
        lines_skipped: report.lines_skipped,
        elapsed_ms: report.elapsed_ms,
        totals: report.totals,
        verified: report.verified,
        jsonl_dual_write_compat: report.jsonl_dual_write_compat,
        jsonl_intact: true,
    })
}

struct NormalizedLedgerRow {
    event: MeteredLedgerEvent,
    ts_epoch_ms: i64,
    utc_month: String,
    reasoning_flag: Option<i64>,
    source: &'static str,
}

fn normalize_event_for_ledger(event: &MeteredLedgerEvent) -> CoreResult<NormalizedLedgerRow> {
    let dt = DateTime::parse_from_rfc3339(event.t.trim())
        .map_err(|e| CoreError::Validation(format!("invalid event timestamp: {e}")))?
        .with_timezone(&Utc);
    let mut normalized = event.clone();
    normalized.id = normalized.id.trim().to_string();
    normalized.t = dt.to_rfc3339_opts(SecondsFormat::AutoSi, true);
    normalized.normalize_in_place();
    let (est, saved) = normalized.normalized_costs()?;
    normalized.estimated_cost = est;
    normalized.cache_saved_cost = saved;
    normalized.currency = normalize_currency(Some(&normalized.currency), "CNY");
    let source = if normalized.source == "local_log" {
        "local_log"
    } else {
        "local_proxy"
    };
    normalized.source = source.to_string();
    normalized.usage.input_tokens = normalized.usage.input_tokens.max(0);
    normalized.usage.output_tokens = normalized.usage.output_tokens.max(0);
    normalized.usage.cache_read_tokens = normalized.usage.cache_read_tokens.max(0);
    normalized.usage.cache_write_tokens = normalized.usage.cache_write_tokens.max(0);
    normalized.usage.reasoning_tokens = normalized.usage.reasoning_tokens.max(0);
    normalized.usage.requests = normalized.usage.requests.max(0);
    normalized.latency_ms = normalized.latency_ms.max(0);
    let reasoning_flag =
        normalized
            .usage
            .reasoning_included_in_output
            .map(|b| if b { 1i64 } else { 0i64 });
    Ok(NormalizedLedgerRow {
        event: normalized,
        ts_epoch_ms: dt.timestamp_millis(),
        utc_month: dt.format("%Y-%m").to_string(),
        reasoning_flag,
        source,
    })
}

/// Format a [`MeteredLedgerEvent`] as a single compact Python v0.4.0-compatible JSONL line.
pub fn format_event_jsonl_line(event: &MeteredLedgerEvent) -> CoreResult<String> {
    let normalized = normalize_event_for_ledger(event)?;
    serde_json::to_string(&normalized.event)
        .map_err(|e| CoreError::Validation(format!("serialize ledger event: {e}")))
}

/// Append events to Python v0.4.0-compatible `{account_id}.{YYYY-MM}.jsonl` files.
/// Rejects symlinks / unsafe Windows reparse points.
pub fn append_events_jsonl(events_dir: &Path, events: &[MeteredLedgerEvent]) -> CoreResult<usize> {
    if events.is_empty() {
        return Ok(0);
    }
    let mut by_path: BTreeMap<PathBuf, Vec<String>> = BTreeMap::new();
    for event in events {
        let safe_id = validate_metered_account_id(&event.account_id)?;
        let dt = DateTime::parse_from_rfc3339(event.t.trim())
            .map_err(|e| CoreError::Validation(format!("invalid event timestamp: {e}")))?
            .with_timezone(&Utc);
        let month_tag = dt.format("%Y-%m").to_string();
        let path = events_dir.join(format!("{safe_id}.{month_tag}.jsonl"));
        let line = format_event_jsonl_line(event)?;
        by_path.entry(path).or_default().push(line);
    }

    write_grouped_jsonl_atomic(events_dir, by_path)
}

fn write_grouped_jsonl_atomic(
    events_dir: &Path,
    by_path: BTreeMap<PathBuf, Vec<String>>,
) -> CoreResult<usize> {
    if is_unsafe_path(events_dir) {
        return Err(CoreError::Validation(
            "refusing unsafe metered events directory".to_string(),
        ));
    }
    fs::create_dir_all(events_dir)?;

    let mut written = 0usize;
    let mut touched: Vec<(PathBuf, u64)> = Vec::new();
    for (path, lines) in by_path {
        if is_unsafe_path(&path) {
            rollback_jsonl_files(&touched);
            return Err(CoreError::Validation(format!(
                "refusing unsafe metered event file: {}",
                path.display()
            )));
        }
        let mut chunk = String::new();
        for line in &lines {
            chunk.push_str(line);
            chunk.push('\n');
        }
        match append_chunk_repair_tail(&path, chunk.as_bytes()) {
            Ok(orig_len) => {
                touched.push((path, orig_len));
                written += lines.len();
            }
            Err(err) => {
                rollback_jsonl_files(&touched);
                return Err(CoreError::Io(err));
            }
        }
    }
    Ok(written)
}

fn append_chunk_repair_tail(path: &Path, chunk: &[u8]) -> std::io::Result<u64> {
    use std::io::{Read, Seek, SeekFrom};
    let mut opts = OpenOptions::new();
    opts.read(true).write(true).create(true).truncate(false);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600);
    }
    let mut handle = opts.open(path)?;
    let orig_len = handle.seek(SeekFrom::End(0))?;
    let write_res = (|| -> std::io::Result<()> {
        if orig_len > 0 {
            handle.seek(SeekFrom::End(-1))?;
            let mut last = [0u8; 1];
            if handle.read(&mut last)? == 1 && last[0] != b'\n' {
                handle.write_all(b"\n")?;
            }
        }
        handle.seek(SeekFrom::End(0))?;
        handle.write_all(chunk)?;
        handle.flush()
    })();
    if let Err(err) = write_res {
        let _ = handle.set_len(orig_len);
        return Err(err);
    }
    Ok(orig_len)
}

fn rollback_jsonl_files(touched: &[(PathBuf, u64)]) {
    for (path, orig_len) in touched {
        if let Ok(file) = OpenOptions::new().write(true).open(path) {
            let _ = file.set_len(*orig_len);
        }
    }
}

fn append_normalized_events_jsonl(
    events_dir: &Path,
    rows: &[NormalizedLedgerRow],
) -> CoreResult<usize> {
    if rows.is_empty() {
        return Ok(0);
    }
    let mut by_path: BTreeMap<PathBuf, Vec<String>> = BTreeMap::new();
    for row in rows {
        let safe_id = validate_metered_account_id(&row.event.account_id)?;
        let path = events_dir.join(format!("{safe_id}.{}.jsonl", row.utc_month));
        let line = serde_json::to_string(&row.event)
            .map_err(|e| CoreError::Validation(format!("serialize ledger event: {e}")))?;
        by_path.entry(path).or_default().push(line);
    }
    write_grouped_jsonl_atomic(events_dir, by_path)
}

/// Upsert new events into `ledger.sqlite3` and dual-write them to `events/*.jsonl`
/// when `jsonl_dual_write_compat` is enabled (preserving Python v0.4.0 rollback fidelity).
/// Both SQLite and JSONL persist the exact same normalized fields and canonical UTC timestamp.
pub fn upsert_events_dual_write(
    ledger: &mut MeteredLedger,
    events_dir: &Path,
    events: &[MeteredLedgerEvent],
) -> CoreResult<usize> {
    if events.is_empty() {
        return Ok(0);
    }
    let normalized: Vec<NormalizedLedgerRow> = events
        .iter()
        .map(normalize_event_for_ledger)
        .collect::<CoreResult<Vec<_>>>()?;

    let tx = ledger
        .conn
        .transaction_with_behavior(TransactionBehavior::Immediate)?;
    {
        let mut stmt = tx.prepare_cached(UPSERT_EVENT_SQL)?;
        for row in &normalized {
            let ev = &row.event;
            stmt.execute(params![
                ev.id,
                ev.t,
                row.ts_epoch_ms,
                row.utc_month,
                ev.account_id,
                ev.provider,
                ev.model,
                ev.usage.input_tokens,
                ev.usage.output_tokens,
                ev.usage.cache_read_tokens,
                ev.usage.cache_write_tokens,
                ev.usage.reasoning_tokens,
                ev.usage.requests,
                row.reasoning_flag,
                ev.estimated_cost,
                ev.cache_saved_cost,
                ev.currency,
                ev.pricing_rule_id,
                ev.status_code,
                ev.latency_ms,
                row.source,
                ev.rid,
                ev.host,
            ])?;
        }
    }
    let now = Utc::now().to_rfc3339();
    bump_mutation_seq_tx(&tx, &now)?;
    tx.commit()?;

    if ledger.jsonl_dual_write_compat()? {
        append_normalized_events_jsonl(events_dir, &normalized)?;
        let fp = compute_events_dir_fingerprint(events_dir)?;
        ledger.set_imported_jsonl_fingerprint(&fp)?;
    }
    Ok(events.len())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::schema::metered_ledger::TokenUsageBreakdown;

    fn sample_event(id: &str, ts: &str) -> MeteredLedgerEvent {
        MeteredLedgerEvent {
            v: 1,
            id: id.to_string(),
            t: ts.to_string(),
            account_id: "ds_main".to_string(),
            provider: "deepseek".to_string(),
            model: "deepseek-chat".to_string(),
            usage: TokenUsageBreakdown {
                input_tokens: 120,
                output_tokens: 45,
                cache_read_tokens: 20,
                cache_write_tokens: 0,
                reasoning_tokens: 0,
                requests: 1,
                reasoning_included_in_output: Some(false),
                extra: BTreeMap::new(),
            },
            estimated_cost: Some("0.001250".to_string()),
            cache_saved_cost: Some("0.000100".to_string()),
            currency: "rmb".to_string(),
            pricing_rule_id: Some("deepseek-chat".to_string()),
            status_code: 200,
            latency_ms: 342,
            source: "local_proxy".to_string(),
            rid: Some("req-abc".to_string()),
            host: Some("API.DEEPSEEK.COM".to_string()),
            extra: BTreeMap::new(),
        }
    }

    #[test]
    fn dual_write_appends_python_v040_compatible_jsonl_and_sqlite() -> CoreResult<()> {
        let tmp =
            std::env::temp_dir().join(format!("tpm-dual-write-{}", uuid::Uuid::new_v4().simple()));
        let events_dir = tmp.join("metered").join("events");
        let db_path = tmp.join("metered").join("ledger.sqlite3");
        let mut ledger = MeteredLedger::open(&db_path)?;
        assert!(ledger.jsonl_dual_write_compat()?);

        let ev = sample_event("ev-dw-1", "2026-12-15T08:30:00Z");
        let written = upsert_events_dual_write(&mut ledger, &events_dir, &[ev])?;
        assert_eq!(written, 1);

        // SQLite received the event with exact decimal and normalized currency.
        let totals = ledger.compute_totals()?;
        assert_eq!(totals.distinct_count, 1);
        assert_eq!(totals.sum_total_tokens, 185);
        assert_eq!(
            totals
                .per_currency_cost_decimal
                .get("CNY")
                .map(String::as_str),
            Some("0.00125")
        );

        // JSONL matches Python v0.4.0 filename `{account_id}.{YYYY-MM}.jsonl` & fields.
        let jsonl_path = events_dir.join("ds_main.2026-12.jsonl");
        assert!(jsonl_path.is_file());
        let line = fs::read_to_string(&jsonl_path)?;
        let parsed: serde_json::Value = serde_json::from_str(line.trim())?;
        assert_eq!(parsed["v"], 1);
        assert_eq!(parsed["id"], "ev-dw-1");
        assert_eq!(parsed["account_id"], "ds_main");
        assert_eq!(parsed["currency"], "CNY");
        assert_eq!(parsed["host"], "api.deepseek.com");
        assert_eq!(parsed["rid"], "req-abc");
        assert_eq!(parsed["usage"]["input_tokens"], 120);
        assert_eq!(parsed["estimated_cost"], "0.00125");
        assert_eq!(parsed["cache_saved_cost"], "0.0001");

        // Re-running migration reads the dual-written JSONL back cleanly without changing its hash.
        let summary = migrate_with_integrity_check(&mut ledger, &events_dir)?;
        assert!(summary.verified && summary.jsonl_intact && summary.jsonl_dual_write_compat);
        assert_eq!(summary.totals, totals);

        drop(ledger);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn dual_write_skips_jsonl_when_disabled() -> CoreResult<()> {
        let tmp = std::env::temp_dir().join(format!(
            "tpm-dual-write-off-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let events_dir = tmp.join("metered").join("events");
        let db_path = tmp.join("metered").join("ledger.sqlite3");
        let mut ledger = MeteredLedger::open(&db_path)?;
        ledger.set_jsonl_dual_write_compat(false)?;

        let ev = sample_event("ev-dw-off", "2026-12-15T09:00:00Z");
        upsert_events_dual_write(&mut ledger, &events_dir, &[ev])?;
        assert_eq!(ledger.compute_totals()?.distinct_count, 1);
        assert!(!events_dir.join("ds_main.2026-12.jsonl").exists());

        drop(ledger);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn migrate_preserves_explicit_dual_write_opt_out() -> CoreResult<()> {
        let tmp = std::env::temp_dir().join(format!(
            "tpm-dual-write-keep0-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let events_dir = tmp.join("metered").join("events");
        let db_path = tmp.join("metered").join("ledger.sqlite3");
        let mut ledger = MeteredLedger::open(&db_path)?;
        ledger.set_jsonl_dual_write_compat(false)?;
        assert!(!ledger.jsonl_dual_write_compat()?);

        let summary = migrate_with_integrity_check(&mut ledger, &events_dir)?;
        assert!(summary.verified && summary.jsonl_intact);
        assert!(!summary.jsonl_dual_write_compat);
        assert!(!ledger.jsonl_dual_write_compat()?);

        drop(ledger);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn dual_write_sqlite_and_jsonl_field_for_field_parity() -> CoreResult<()> {
        let tmp = std::env::temp_dir().join(format!(
            "tpm-dual-write-parity-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let events_dir = tmp.join("metered").join("events");
        let db_path = tmp.join("metered").join("ledger.sqlite3");
        let mut ledger = MeteredLedger::open(&db_path)?;

        let mut ev = sample_event("  ev-parity-1  ", "2026-12-15T16:30:00+08:00");
        ev.model = "   deepseek-chat   ".to_string();
        ev.rid = Some("   req-parity   ".to_string());
        ev.host = Some("  API.DEEPSEEK.COM  ".to_string());
        ev.currency = "rmb".to_string();
        upsert_events_dual_write(&mut ledger, &events_dir, &[ev])?;

        struct DbRow {
            id: String,
            t: String,
            model: String,
            rid: Option<String>,
            host: Option<String>,
            cur: String,
            cost: Option<String>,
            saved: Option<String>,
        }
        let db: DbRow = ledger.conn.query_row(
            "SELECT event_id, ts_utc, model, request_id, host, currency, estimated_cost_dec, cache_saved_cost_dec FROM events",
            [],
            |r| {
                Ok(DbRow {
                    id: r.get(0)?,
                    t: r.get(1)?,
                    model: r.get(2)?,
                    rid: r.get(3)?,
                    host: r.get(4)?,
                    cur: r.get(5)?,
                    cost: r.get(6)?,
                    saved: r.get(7)?,
                })
            },
        )?;

        let jsonl_path = events_dir.join("ds_main.2026-12.jsonl");
        let parsed: serde_json::Value =
            serde_json::from_str(fs::read_to_string(&jsonl_path)?.trim())?;
        assert_eq!(db.id, "ev-parity-1");
        assert_eq!(db.t, "2026-12-15T08:30:00Z");
        assert_eq!(db.model, "deepseek-chat");
        assert_eq!(db.rid.as_deref(), Some("req-parity"));
        assert_eq!(db.host.as_deref(), Some("api.deepseek.com"));
        assert_eq!(db.cur, "CNY");
        assert_eq!(db.cost.as_deref(), Some("0.00125"));
        assert_eq!(db.saved.as_deref(), Some("0.0001"));

        assert_eq!(parsed["id"].as_str(), Some(db.id.as_str()));
        assert_eq!(parsed["t"].as_str(), Some(db.t.as_str()));
        assert_eq!(parsed["model"].as_str(), Some(db.model.as_str()));
        assert_eq!(parsed["rid"].as_str(), db.rid.as_deref());
        assert_eq!(parsed["host"].as_str(), db.host.as_deref());
        assert_eq!(parsed["currency"].as_str(), Some(db.cur.as_str()));
        assert_eq!(parsed["estimated_cost"].as_str(), db.cost.as_deref());
        assert_eq!(parsed["cache_saved_cost"].as_str(), db.saved.as_deref());

        drop(ledger);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn append_events_jsonl_repairs_torn_tail_without_corrupting_lines() -> CoreResult<()> {
        let tmp = std::env::temp_dir().join(format!(
            "tpm-dual-write-tail-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let events_dir = tmp.join("events");
        fs::create_dir_all(&events_dir)?;
        let path = events_dir.join("ds_main.2026-12.jsonl");
        fs::write(&path, br#"{"id":"torn"}"#)?;
        let ev = sample_event("ev-after-torn", "2026-12-15T10:00:00Z");
        append_events_jsonl(&events_dir, &[ev])?;
        let text = fs::read_to_string(&path)?;
        let lines: Vec<&str> = text.lines().collect();
        assert_eq!(lines.len(), 2);
        assert_eq!(lines[0], r#"{"id":"torn"}"#);
        let parsed: serde_json::Value = serde_json::from_str(lines[1])?;
        assert_eq!(parsed["id"], "ev-after-torn");
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }
}
