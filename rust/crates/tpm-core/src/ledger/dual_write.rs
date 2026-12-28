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
    crate::small_sort::sort_by(&mut entries, |a, b| a.0.cmp(&b.0));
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
    rows: &[&NormalizedLedgerRow],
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

/// Upsert new events into `ledger.sqlite3` and dual-write only genuinely inserted
/// or higher-rank upgraded rows to `events/*.jsonl` when `jsonl_dual_write_compat` is enabled.
/// Both SQLite and JSONL persist the exact same normalized fields and canonical UTC timestamp.
pub fn upsert_events_dual_write(
    ledger: &mut MeteredLedger,
    events_dir: &Path,
    events: &[MeteredLedgerEvent],
) -> CoreResult<usize> {
    upsert_events_dual_write_with_cancel(ledger, events_dir, events, &|| false)?
        .ok_or_else(|| CoreError::LedgerVerification("dual-write unexpectedly cancelled".into()))
}

/// Cooperative-cancel variant of [`upsert_events_dual_write`].
/// Rolls back the uncommitted SQLite transaction and skips JSONL append and
/// fingerprint update on cancel, returning `Ok(None)`.
pub fn upsert_events_dual_write_with_cancel(
    ledger: &mut MeteredLedger,
    events_dir: &Path,
    events: &[MeteredLedgerEvent],
    is_cancelled: &dyn Fn() -> bool,
) -> CoreResult<Option<usize>> {
    if is_cancelled() {
        return Ok(None);
    }
    if events.is_empty() {
        return Ok(Some(0));
    }
    let mut normalized: Vec<NormalizedLedgerRow> = Vec::with_capacity(events.len());
    for (idx, ev) in events.iter().enumerate() {
        if (idx & 0xFF) == 0 && is_cancelled() {
            return Ok(None);
        }
        normalized.push(normalize_event_for_ledger(ev)?);
    }
    if is_cancelled() {
        return Ok(None);
    }

    let mut changed_indices = Vec::new();
    let mut cancelled = false;
    let tx = ledger
        .conn
        .transaction_with_behavior(TransactionBehavior::Immediate)?;
    {
        let mut stmt = tx.prepare_cached(UPSERT_EVENT_SQL)?;
        for (idx, row) in normalized.iter().enumerate() {
            if (idx & 0xFF) == 0 && is_cancelled() {
                cancelled = true;
                break;
            }
            let ev = &row.event;
            let changed = stmt.execute(params![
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
            if changed > 0 {
                changed_indices.push(idx);
            }
        }
    }
    if cancelled || is_cancelled() {
        tx.rollback()?;
        return Ok(None);
    }
    if !changed_indices.is_empty() {
        let now = Utc::now().to_rfc3339();
        bump_mutation_seq_tx(&tx, &now)?;
    }
    tx.commit()?;

    if !changed_indices.is_empty() && ledger.jsonl_dual_write_compat()? {
        let to_append: Vec<&NormalizedLedgerRow> =
            changed_indices.iter().map(|&i| &normalized[i]).collect();
        append_normalized_events_jsonl(events_dir, &to_append)?;
        let fp = compute_events_dir_fingerprint(events_dir)?;
        ledger.set_imported_jsonl_fingerprint(&fp)?;
    }
    Ok(Some(changed_indices.len()))
}

#[cfg(test)]
#[path = "dual_write_tests.rs"]
mod tests;
