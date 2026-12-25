#![forbid(unsafe_code)]

mod ddl;
pub mod dual_write;

pub use dual_write::compute_events_dir_fingerprint;

use std::collections::{BTreeMap, HashMap};
use std::fs::{self, File};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::time::Instant;

use chrono::Utc;
use rusqlite::{params, Connection, OpenFlags, TransactionBehavior};
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};

use crate::decimal::{decimal_to_str, parse_decimal_str};
use crate::error::{CoreError, CoreResult};
use ddl::{
    bump_mutation_seq_tx, parse_jsonl_event_fast, read_mutation_seq, SCHEMA_SQL, UPSERT_EVENT_SQL,
};

/// Exact verification summary used to assert zero-error JSONL -> SQLite migration.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct LedgerTotals {
    pub distinct_count: i64,
    pub sum_total_tokens: i64,
    pub per_currency_cost_decimal: BTreeMap<String, String>,
}

/// Summary returned by [`MeteredLedger::migrate_jsonl_dir`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct MigrationReport {
    pub files_scanned: usize,
    pub lines_read: usize,
    pub lines_skipped: usize,
    pub elapsed_ms: u64,
    pub totals: LedgerTotals,
    pub verified: bool,
    pub jsonl_dual_write_compat: bool,
}

/// SQLite WAL ledger (`data/metered/ledger.sqlite3`) with STRICT tables and exact Decimal text.
pub struct MeteredLedger {
    pub(crate) conn: Connection,
}

impl MeteredLedger {
    /// Open or initialize `data/metered/ledger.sqlite3` under `data_dir`.
    pub fn open_in_data_dir(data_dir: &Path) -> CoreResult<Self> {
        let db_path = data_dir.join("metered").join("ledger.sqlite3");
        Self::open(&db_path)
    }

    /// Open or initialize the SQLite ledger at `db_path`.
    pub fn open(db_path: &Path) -> CoreResult<Self> {
        if let Some(parent) = db_path.parent() {
            fs::create_dir_all(parent)?;
        }
        let conn = Connection::open_with_flags(
            db_path,
            OpenFlags::SQLITE_OPEN_READ_WRITE
                | OpenFlags::SQLITE_OPEN_CREATE
                | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        Self::configure_and_init(conn)
    }

    /// Open an existing SQLite ledger strictly read-only with bounded page cache (<= 1 MB).
    pub fn open_readonly(db_path: &Path) -> CoreResult<Self> {
        let conn = Connection::open_with_flags(
            db_path,
            OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        conn.execute_batch(
            "PRAGMA query_only = ON;
             PRAGMA busy_timeout = 3000;
             PRAGMA cache_size = -1024;
             PRAGMA mmap_size = 0;",
        )?;
        Ok(Self { conn })
    }

    /// Open an in-memory ledger (for fast unit tests).
    pub fn open_in_memory() -> CoreResult<Self> {
        let conn = Connection::open_in_memory()?;
        Self::configure_and_init(conn)
    }

    fn configure_and_init(conn: Connection) -> CoreResult<Self> {
        conn.execute_batch(
            "PRAGMA journal_mode = WAL;
             PRAGMA synchronous = NORMAL;
             PRAGMA foreign_keys = ON;
             PRAGMA busy_timeout = 3000;
             PRAGMA cache_size = -1024;
             PRAGMA mmap_size = 0;",
        )?;
        conn.execute_batch(SCHEMA_SQL)?;
        let now = Utc::now().to_rfc3339();
        conn.execute(
            "INSERT OR IGNORE INTO schema_meta (key, value, updated_at) VALUES (?1, ?2, ?3)",
            params!["schema_version", "1", &now],
        )?;
        conn.execute(
            "INSERT OR IGNORE INTO schema_meta (key, value, updated_at) VALUES (?1, ?2, ?3)",
            params!["jsonl_dual_write_compat", "1", &now],
        )?;
        Ok(Self { conn })
    }

    pub fn get_meta(&self, key: &str) -> CoreResult<Option<String>> {
        let mut stmt = self
            .conn
            .prepare_cached("SELECT value FROM schema_meta WHERE key = ?1")?;
        let mut rows = stmt.query(params![key])?;
        if let Some(row) = rows.next()? {
            Ok(Some(row.get::<_, String>(0)?))
        } else {
            Ok(None)
        }
    }

    /// Run non-blocking `PRAGMA wal_checkpoint(PASSIVE)` to flush WAL pages.
    pub fn checkpoint_passive(&self) -> CoreResult<(i64, i64, i64)> {
        Ok(self
            .conn
            .query_row("PRAGMA wal_checkpoint(PASSIVE)", [], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?))
            })?)
    }
    /// Borrow the underlying SQLite connection.
    pub fn conn(&self) -> &Connection {
        &self.conn
    }
    /// Monotonic write sequence persisted in `schema_meta['mutation_seq']`.
    pub fn mutation_seq(&self) -> i64 {
        read_mutation_seq(&self.conn)
    }
    pub fn set_meta(&self, key: &str, value: &str) -> CoreResult<()> {
        let now = Utc::now().to_rfc3339();
        self.conn.execute(
            "INSERT INTO schema_meta (key, value, updated_at) VALUES (?1, ?2, ?3)
             ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            params![key, value, &now],
        )?;
        Ok(())
    }

    pub fn imported_jsonl_fingerprint(&self) -> CoreResult<Option<String>> {
        self.get_meta("imported_jsonl_fingerprint")
    }
    pub fn set_imported_jsonl_fingerprint(&self, fingerprint: &str) -> CoreResult<()> {
        self.set_meta("imported_jsonl_fingerprint", fingerprint)
    }
    pub fn jsonl_dual_write_compat(&self) -> CoreResult<bool> {
        Ok(self.get_meta("jsonl_dual_write_compat")?.as_deref() != Some("0"))
    }
    pub fn set_jsonl_dual_write_compat(&self, enabled: bool) -> CoreResult<()> {
        self.set_meta("jsonl_dual_write_compat", if enabled { "1" } else { "0" })
    }

    /// Query exact `(distinct_count, sum_total_tokens, per_currency_cost_decimal)` from SQLite.
    pub fn compute_totals(&self) -> CoreResult<LedgerTotals> {
        compute_totals_on_conn(&self.conn)
    }

    /// Single-transaction, idempotent, strictly read-only JSONL -> `ledger.sqlite3` migrator.
    ///
    /// Preloads existing rows from `events` inside the `Immediate` transaction, merges scanned
    /// JSONL rows using the exact `ON CONFLICT` rank rules, and unconditionally verifies
    /// `db_totals == expected_totals` before writing `imported_jsonl_watermark`. Never modifies
    /// or deletes any source `.jsonl` file.
    pub fn migrate_jsonl_dir(&mut self, events_dir: &Path) -> CoreResult<MigrationReport> {
        let started = Instant::now();
        let fingerprint = compute_events_dir_fingerprint(events_dir)?;
        let mut files: Vec<PathBuf> = Vec::new();
        if events_dir.is_dir() {
            for entry in fs::read_dir(events_dir)? {
                let path = entry?.path();
                if path.extension().and_then(|e| e.to_str()) == Some("jsonl") && path.is_file() {
                    files.push(path);
                }
            }
        }
        crate::small_sort::sort_by(&mut files, |a, b| a.cmp(b));

        let tx = self
            .conn
            .transaction_with_behavior(TransactionBehavior::Immediate)?;

        let mut expected_by_id = preload_existing_events(&tx)?;
        let mut lines_read = 0usize;
        let mut lines_skipped = 0usize;
        let mut total_bytes = 0u64;

        {
            let mut stmt = tx.prepare_cached(UPSERT_EVENT_SQL)?;
            let mut line_buf = String::with_capacity(512);

            for path in &files {
                let meta = fs::metadata(path)?;
                total_bytes = total_bytes.saturating_add(meta.len());
                let file = File::open(path)?;
                let mut reader = BufReader::with_capacity(64 * 1024, file);

                loop {
                    line_buf.clear();
                    let n = reader.read_line(&mut line_buf)?;
                    if n == 0 {
                        break;
                    }
                    let trimmed = line_buf.trim();
                    if trimmed.is_empty() {
                        continue;
                    }
                    lines_read += 1;

                    let parsed = match parse_jsonl_event_fast(trimmed) {
                        Some(ev) => ev,
                        None => {
                            lines_skipped += 1;
                            continue;
                        }
                    };

                    stmt.execute(params![
                        parsed.event_id,
                        parsed.ts_utc,
                        parsed.ts_epoch_ms,
                        parsed.utc_month,
                        parsed.account_id,
                        parsed.provider,
                        parsed.model,
                        parsed.usage.input_tokens,
                        parsed.usage.output_tokens,
                        parsed.usage.cache_read_tokens,
                        parsed.usage.cache_write_tokens,
                        parsed.usage.reasoning_tokens,
                        parsed.usage.requests,
                        parsed.reasoning_flag_sql,
                        parsed.estimated_cost_str,
                        parsed.cache_saved_cost_str,
                        parsed.currency,
                        parsed.pricing_rule_id,
                        parsed.status_code,
                        parsed.latency_ms,
                        parsed.source,
                        parsed.request_id,
                        parsed.host,
                    ])?;

                    let new_rank = (
                        parsed.source_rank,
                        parsed.usage.output_tokens,
                        parsed.total_tokens,
                    );
                    match expected_by_id.get_mut(&parsed.event_id) {
                        Some(existing) => {
                            if new_rank > existing.rank {
                                existing.rank = new_rank;
                                existing.total_tokens = parsed.total_tokens;
                                existing.currency = parsed.currency;
                                existing.estimated_cost = parsed.estimated_cost_dec;
                                existing.from_db_only = false;
                            } else if new_rank == existing.rank && existing.from_db_only {
                                // At equal rank against a preloaded DB row, require the DB row's
                                // currency/cost to match the source JSONL (catches DB tampering).
                                existing.currency = parsed.currency;
                                existing.estimated_cost = parsed.estimated_cost_dec;
                                existing.from_db_only = false;
                            }
                        }
                        None => {
                            expected_by_id.insert(
                                parsed.event_id,
                                ExpectedEventRow {
                                    rank: new_rank,
                                    total_tokens: parsed.total_tokens,
                                    currency: parsed.currency,
                                    estimated_cost: parsed.estimated_cost_dec,
                                    from_db_only: false,
                                },
                            );
                        }
                    }
                }
            }
        }

        let expected_totals = summarize_expected(&expected_by_id);
        let db_totals = compute_totals_on_conn(&tx)?;

        if db_totals != expected_totals {
            return Err(CoreError::LedgerVerification(format!(
                "expected {expected_totals:?}, got {db_totals:?}"
            )));
        }

        let now = Utc::now().to_rfc3339();
        let watermark = serde_json::json!({
            "files_scanned": files.len(),
            "total_bytes": total_bytes,
            "distinct_count": db_totals.distinct_count,
            "sum_total_tokens": db_totals.sum_total_tokens,
            "imported_at": now,
        })
        .to_string();
        tx.execute(
            "INSERT INTO schema_meta (key, value, updated_at) VALUES (?1, ?2, ?3)
             ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            params!["imported_jsonl_watermark", watermark, &now],
        )?;
        tx.execute(
            "INSERT INTO schema_meta (key, value, updated_at) VALUES (?1, ?2, ?3)
             ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            params!["imported_jsonl_fingerprint", fingerprint, &now],
        )?;
        bump_mutation_seq_tx(&tx, &now)?;

        tx.commit()?;

        let dual_write = self.jsonl_dual_write_compat()?;
        Ok(MigrationReport {
            files_scanned: files.len(),
            lines_read,
            lines_skipped,
            elapsed_ms: started.elapsed().as_millis() as u64,
            totals: db_totals,
            verified: true,
            jsonl_dual_write_compat: dual_write,
        })
    }
}

struct ExpectedEventRow {
    rank: (i64, i64, i64),
    total_tokens: i64,
    currency: String,
    estimated_cost: Option<Decimal>,
    from_db_only: bool,
}

fn preload_existing_events(conn: &Connection) -> CoreResult<HashMap<String, ExpectedEventRow>> {
    let mut map = HashMap::new();
    let mut stmt = conn.prepare_cached(
        "SELECT event_id, source_rank, output_tokens, total_tokens, currency, estimated_cost_dec FROM events",
    )?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        let event_id: String = row.get(0)?;
        let source_rank: i64 = row.get(1)?;
        let output_tokens: i64 = row.get(2)?;
        let total_tokens: i64 = row.get(3)?;
        let currency: String = row.get(4)?;
        let raw_cost: Option<String> = row.get(5)?;
        let estimated_cost = match raw_cost.as_deref().map(str::trim) {
            None | Some("") => None,
            Some(s) => Some(parse_decimal_str(s, "estimated_cost_dec")?),
        };
        map.insert(
            event_id,
            ExpectedEventRow {
                rank: (source_rank, output_tokens, total_tokens),
                total_tokens,
                currency,
                estimated_cost,
                from_db_only: true,
            },
        );
    }
    Ok(map)
}

fn summarize_expected(map: &HashMap<String, ExpectedEventRow>) -> LedgerTotals {
    let mut sum_tokens: i64 = 0;
    let mut by_currency: BTreeMap<String, Decimal> = BTreeMap::new();
    for row in map.values() {
        sum_tokens += row.total_tokens;
        if let Some(cost) = row.estimated_cost {
            *by_currency
                .entry(row.currency.clone())
                .or_insert(Decimal::ZERO) += cost;
        }
    }
    let per_currency_cost_decimal = by_currency
        .into_iter()
        .map(|(k, v)| (k, decimal_to_str(v)))
        .collect();
    LedgerTotals {
        distinct_count: map.len() as i64,
        sum_total_tokens: sum_tokens,
        per_currency_cost_decimal,
    }
}

fn compute_totals_on_conn(conn: &Connection) -> CoreResult<LedgerTotals> {
    let (distinct_count, sum_total_tokens): (i64, i64) = conn.query_row(
        "SELECT COUNT(*), COALESCE(SUM(total_tokens), 0) FROM events",
        [],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;

    let mut by_currency: BTreeMap<String, Decimal> = BTreeMap::new();
    let mut stmt = conn.prepare_cached(
        "SELECT currency, estimated_cost_dec FROM events WHERE estimated_cost_dec IS NOT NULL",
    )?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        let currency: String = row.get(0)?;
        let raw_cost: String = row.get(1)?;
        let dec = parse_decimal_str(&raw_cost, "estimated_cost_dec")?;
        *by_currency.entry(currency).or_insert(Decimal::ZERO) += dec;
    }
    let per_currency_cost_decimal = by_currency
        .into_iter()
        .map(|(k, v)| (k, decimal_to_str(v)))
        .collect();

    Ok(LedgerTotals {
        distinct_count,
        sum_total_tokens,
        per_currency_cost_decimal,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn migration_dedup_rank_exact_decimal_and_idempotent() -> CoreResult<()> {
        let tmp =
            std::env::temp_dir().join(format!("tpm-ledger-test-{}", uuid::Uuid::new_v4().simple()));
        let events_dir = tmp.join("events");
        fs::create_dir_all(&events_dir)?;

        let jsonl = events_dir.join("local_claude_log.2026-12.jsonl");
        {
            let mut f = File::create(&jsonl)?;
            writeln!(
                f,
                r#"{{"v":1,"id":"ev-1","t":"2026-12-01T00:00:01Z","account_id":"ds_1","provider":"deepseek","model":"deepseek-chat","usage":{{"input_tokens":100,"output_tokens":50,"cache_read_tokens":0,"cache_write_tokens":0,"reasoning_tokens":0,"requests":1}},"estimated_cost":"0.000100","cache_saved_cost":null,"currency":"CNY","source":"local_log"}}"#
            )?;
            writeln!(
                f,
                r#"{{"v":1,"id":"ev-1","t":"2026-12-01T00:00:01Z","account_id":"ds_1","provider":"deepseek","model":"deepseek-chat","usage":{{"input_tokens":100,"output_tokens":60,"cache_read_tokens":0,"cache_write_tokens":0,"reasoning_tokens":0,"requests":1}},"estimated_cost":"0.000125","cache_saved_cost":"0.000010","currency":"CNY","source":"local_proxy"}}"#
            )?;
            writeln!(
                f,
                r#"{{"v":1,"id":"ev-2","t":"2026-12-01T00:00:02Z","account_id":"oa_1","provider":"openai_compatible","model":"o3","usage":{{"input_tokens":200,"output_tokens":40,"cache_read_tokens":10,"cache_write_tokens":0,"reasoning_tokens":30,"requests":1,"reasoning_included_in_output":false}},"estimated_cost":"0.003333","cache_saved_cost":null,"currency":"USD","source":"local_log"}}"#
            )?;
        }

        let db_path = tmp.join("ledger.sqlite3");
        let mut ledger = MeteredLedger::open(&db_path)?;
        let r1 = ledger.migrate_jsonl_dir(&events_dir)?;
        assert!(r1.verified);
        assert!(r1.jsonl_dual_write_compat);
        assert_eq!(r1.totals.distinct_count, 2);
        assert_eq!(r1.totals.sum_total_tokens, 440);
        assert_eq!(
            r1.totals
                .per_currency_cost_decimal
                .get("CNY")
                .map(String::as_str),
            Some("0.000125")
        );
        assert_eq!(
            r1.totals
                .per_currency_cost_decimal
                .get("USD")
                .map(String::as_str),
            Some("0.003333")
        );
        assert!(ledger.get_meta("imported_jsonl_watermark")?.is_some());
        assert!(jsonl.is_file());

        let r2 = ledger.migrate_jsonl_dir(&events_dir)?;
        assert_eq!(r2.totals, r1.totals);

        drop(ledger);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn migration_handles_unicode_ws_ascii_ws_and_escaped_timestamps() -> CoreResult<()> {
        let tmp =
            std::env::temp_dir().join(format!("tpm-ledger-ts-{}", uuid::Uuid::new_v4().simple()));
        let events_dir = tmp.join("events");
        fs::create_dir_all(&events_dir)?;

        let jsonl = events_dir.join("local_claude_log.2026-12.jsonl");
        {
            let mut f = File::create(&jsonl)?;
            // Leading full-width Unicode whitespace U+3000 (3 bytes each in UTF-8).
            writeln!(
                f,
                "{{\"v\":1,\"id\":\"ev-u3000\",\"t\":\"\u{3000}\u{3000}\u{3000}2026-12-01T00:00:01Z\",\"account_id\":\"ds_1\",\"provider\":\"deepseek\",\"model\":\"deepseek-chat\",\"usage\":{{\"input_tokens\":10,\"output_tokens\":5,\"requests\":1}},\"estimated_cost\":\"0.01\",\"currency\":\"CNY\",\"source\":\"local_log\"}}"
            )?;
            // Leading ASCII whitespace.
            writeln!(
                f,
                r#"{{"v":1,"id":"ev-ascii-ws","t":"  2026-12-02T00:00:01Z","account_id":"ds_1","provider":"deepseek","model":"deepseek-chat","usage":{{"input_tokens":20,"output_tokens":5,"requests":1}},"estimated_cost":"0.02","currency":"CNY","source":"local_log"}}"#
            )?;
            // Valid JSON-escaped timestamp (`\u005a` == 'Z').
            writeln!(
                f,
                r#"{{"v":1,"id":"ev-escaped","t":"2026-12-03T00:00:01\u005a","account_id":"ds_1","provider":"deepseek","model":"deepseek-chat","usage":{{"input_tokens":30,"output_tokens":5,"requests":1}},"estimated_cost":"0.03","currency":"CNY","source":"local_log"}}"#
            )?;
        }

        let db_path = tmp.join("ledger.sqlite3");
        let mut ledger = MeteredLedger::open(&db_path)?;
        let report = ledger.migrate_jsonl_dir(&events_dir)?;
        assert_eq!(
            (
                report.lines_skipped,
                report.totals.distinct_count,
                report.totals.sum_total_tokens
            ),
            (0, 3, 75)
        );
        let months: Vec<String> = ledger
            .conn
            .prepare("SELECT utc_month FROM events ORDER BY event_id")?
            .query_map([], |r| r.get::<_, String>(0))?
            .collect::<Result<Vec<_>, _>>()?;
        assert_eq!(months, vec!["2026-12", "2026-12", "2026-12"]);
        drop(ledger);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn migration_preserves_higher_rank_and_catches_tampered_db_with_extra_rows() -> CoreResult<()> {
        let tmp = std::env::temp_dir().join(format!(
            "tpm-ledger-high1-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let events_dir = tmp.join("events");
        fs::create_dir_all(&events_dir)?;
        let db_path = tmp.join("ledger.sqlite3");
        let jsonl = events_dir.join("local_claude_log.2026-12.jsonl");
        writeln!(
            File::create(&jsonl)?,
            r#"{{"v":1,"id":"ev-1","t":"2026-12-01T00:00:01Z","account_id":"ds_1","provider":"deepseek","model":"deepseek-chat","usage":{{"input_tokens":100,"output_tokens":50,"requests":1}},"estimated_cost":"0.1","currency":"CNY","source":"local_log"}}"#
        )?;
        let mut ledger = MeteredLedger::open(&db_path)?;
        ledger.conn.execute(
            "INSERT INTO events (event_id, ts_utc, ts_epoch_ms, utc_month, account_id, provider, model, input_tokens, output_tokens, requests, estimated_cost_dec, currency, source)
             VALUES ('ev-1', '2026-12-01T00:00:01Z', 1796083201000, '2026-12', 'ds_1', 'deepseek', 'deepseek-chat', 100, 60, 1, '0.125', 'CNY', 'local_proxy')",
            [],
        )?;
        let r1 = ledger.migrate_jsonl_dir(&events_dir)?;
        assert!(r1.verified && r1.totals.sum_total_tokens == 160);
        assert_eq!(
            r1.totals
                .per_currency_cost_decimal
                .get("CNY")
                .map(String::as_str),
            Some("0.125")
        );

        // Case 2: Insert an extra DB-only row + tamper an equal-rank row's cost -> MUST fail & rollback.
        {
            let mut f = File::create(&jsonl)?;
            writeln!(
                f,
                r#"{{"v":1,"id":"ev-jsonl","t":"2026-12-01T00:00:02Z","account_id":"ds_1","provider":"deepseek","model":"deepseek-chat","usage":{{"input_tokens":100,"output_tokens":50,"requests":1}},"estimated_cost":"0.1","currency":"CNY","source":"local_log"}}"#
            )?;
        }
        let r2 = ledger.migrate_jsonl_dir(&events_dir)?;
        assert!(r2.verified);
        ledger.conn.execute(
            "INSERT INTO events (event_id, ts_utc, ts_epoch_ms, utc_month, account_id, provider, model, input_tokens, output_tokens, requests, estimated_cost_dec, currency, source)
             VALUES ('ev-extra', '2026-12-01T00:00:03Z', 1796083203000, '2026-12', 'ds_1', 'deepseek', 'deepseek-chat', 10, 5, 1, '0.5', 'CNY', 'local_proxy')",
            [],
        )?;
        ledger.conn.execute(
            "UPDATE events SET estimated_cost_dec = '999.99' WHERE event_id = 'ev-jsonl'",
            [],
        )?;

        let err = ledger.migrate_jsonl_dir(&events_dir);
        assert!(matches!(err, Err(CoreError::LedgerVerification(_))));

        drop(ledger);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }
}
