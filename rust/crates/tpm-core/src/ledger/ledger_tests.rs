use super::*;
use std::io::Write;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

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
    let tmp = std::env::temp_dir().join(format!("tpm-ledger-ts-{}", uuid::Uuid::new_v4().simple()));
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

#[test]
fn migrate_jsonl_dir_with_cancel_rolls_back_uncommitted_rows_and_resumes_cleanly() -> CoreResult<()>
{
    let tmp = std::env::temp_dir().join(format!(
        "tpm-ledger-cancel-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let events_dir = tmp.join("events");
    fs::create_dir_all(&events_dir)?;
    let jsonl = events_dir.join("local_claude_log.2026-12.jsonl");
    {
        let mut f = File::create(&jsonl)?;
        for i in 0..600usize {
            writeln!(
                f,
                r#"{{"v":1,"id":"ev-c-{i}","t":"2026-12-01T00:00:01Z","account_id":"ds_1","provider":"deepseek","model":"deepseek-chat","usage":{{"input_tokens":10,"output_tokens":5,"requests":1}},"estimated_cost":"0.01","currency":"CNY","source":"local_log"}}"#
            )?;
        }
    }

    let db_path = tmp.join("ledger.sqlite3");
    let mut ledger = MeteredLedger::open(&db_path)?;
    let checks = AtomicUsize::new(0);
    let cancelled = AtomicBool::new(false);
    let res = ledger.migrate_jsonl_dir_with_cancel(&events_dir, &|| {
        // Trigger cancel mid-transaction after the first batch of rows has been inserted.
        let n = checks.fetch_add(1, Ordering::Relaxed);
        if n >= 3 {
            cancelled.store(true, Ordering::Release);
        }
        cancelled.load(Ordering::Acquire)
    })?;
    assert!(res.is_none(), "expected cancellation to return Ok(None)");
    assert_eq!(ledger.compute_totals()?.distinct_count, 0);
    assert!(ledger.imported_jsonl_fingerprint()?.is_none());
    assert!(ledger.get_meta("imported_jsonl_watermark")?.is_none());

    let done = ledger.migrate_jsonl_dir_with_cancel(&events_dir, &|| false)?;
    assert!(done.is_some());
    assert_eq!(ledger.compute_totals()?.distinct_count, 600);
    assert!(ledger.imported_jsonl_fingerprint()?.is_some());

    drop(ledger);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

#[test]
fn idx_events_model_ts_uses_search_in_explain_query_plan() -> CoreResult<()> {
    let tmp = std::env::temp_dir().join(format!(
        "tpm-ledger-idx-plan-{}",
        uuid::Uuid::new_v4().simple()
    ));
    fs::create_dir_all(&tmp)?;
    let db_path = tmp.join("ledger.sqlite3");
    let ledger = MeteredLedger::open(&db_path)?;
    for (id, model, ts) in [
        ("e1", "claude-opus-4-6", 1_796_083_201_000_i64),
        ("e2", "claude-opus-4-6", 1_796_086_801_000_i64),
        ("e3", "deepseek-chat", 1_796_090_401_000_i64),
    ] {
        ledger.conn.execute(
            "INSERT INTO events (event_id, ts_utc, ts_epoch_ms, utc_month, account_id, provider, model, input_tokens, output_tokens, requests, estimated_cost_dec, cache_saved_cost_dec, currency, source)
             VALUES (?1, '2026-12-01T00:00:01Z', ?2, '2026-12', 'a1', 'deepseek', ?3, 100, 50, 1, '0.10', '0.02', 'CNY', 'local_log')",
            params![id, ts, model],
        )?;
    }
    drop(ledger);
    // Re-open to verify CREATE INDEX IF NOT EXISTS idempotency.
    let ledger = MeteredLedger::open(&db_path)?;

    for sql in [
        "EXPLAIN QUERY PLAN SELECT SUM(total_tokens) FROM events WHERE model = ?1 AND ts_epoch_ms >= ?2 AND ts_epoch_ms <= ?3",
        "EXPLAIN QUERY PLAN SELECT ts_epoch_ms, total_tokens FROM events WHERE model = ?1 AND ts_epoch_ms >= ?2 ORDER BY ts_epoch_ms",
    ] {
        let mut stmt = ledger.conn.prepare(sql)?;
        let rows = if sql.contains("?3") {
            stmt.query_map(
                params!["claude-opus-4-6", 1_796_080_000_000_i64, 1_796_090_000_000_i64],
                |r| r.get::<_, String>(3),
            )?
            .collect::<Result<Vec<_>, _>>()?
        } else {
            stmt.query_map(
                params!["claude-opus-4-6", 1_796_080_000_000_i64],
                |r| r.get::<_, String>(3),
            )?
            .collect::<Result<Vec<_>, _>>()?
        };
        assert!(!rows.is_empty(), "empty query plan for: {sql}");
        let joined = rows.join(" | ");
        assert!(joined.contains("SEARCH"), "expected SEARCH in plan: {joined}");
        assert!(
            joined.contains("idx_events_model_ts"),
            "expected idx_events_model_ts in plan: {joined}"
        );
        assert!(!joined.contains("SCAN"), "unexpected SCAN in plan: {joined}");
    }

    drop(ledger);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}
