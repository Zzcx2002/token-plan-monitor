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

    let summary = migrate_with_integrity_check(&mut ledger, &events_dir)?;
    assert!(summary.verified && summary.jsonl_intact && summary.jsonl_dual_write_compat);
    assert_eq!(summary.totals, totals);

    drop(ledger);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

#[test]
fn dual_write_deduplicates_repeated_batches_and_appends_higher_rank_upgrades() -> CoreResult<()> {
    let tmp = std::env::temp_dir().join(format!(
        "tpm-dual-write-dedup-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let events_dir = tmp.join("metered").join("events");
    let db_path = tmp.join("metered").join("ledger.sqlite3");
    let mut ledger = MeteredLedger::open(&db_path)?;

    let mut log_ev = sample_event("ev-dedup-1", "2026-12-15T08:30:00Z");
    log_ev.source = "local_log".to_string();
    let other_ev = sample_event("ev-dedup-2", "2026-12-15T08:31:00Z");
    let batch = vec![log_ev.clone(), other_ev];

    assert_eq!(
        upsert_events_dual_write(&mut ledger, &events_dir, &batch)?,
        2
    );
    assert_eq!(
        upsert_events_dual_write(&mut ledger, &events_dir, &batch)?,
        0
    );
    assert_eq!(
        upsert_events_dual_write(&mut ledger, &events_dir, &batch)?,
        0
    );

    let jsonl_path = events_dir.join("ds_main.2026-12.jsonl");
    let text = fs::read_to_string(&jsonl_path)?;
    assert_eq!(text.lines().count(), 2);
    assert_eq!(ledger.compute_totals()?.distinct_count, 2);

    // Strictly higher source_rank (`local_proxy` over `local_log`) updates SQLite and appends.
    let mut upgraded = log_ev.clone();
    upgraded.source = "local_proxy".to_string();
    upgraded.usage.output_tokens = 99;
    assert_eq!(
        upsert_events_dual_write(&mut ledger, &events_dir, &[upgraded])?,
        1
    );
    let src: String = ledger.conn.query_row(
        "SELECT source FROM events WHERE event_id = 'ev-dedup-1'",
        [],
        |r| r.get(0),
    )?;
    assert_eq!(src, "local_proxy");
    assert_eq!(fs::read_to_string(&jsonl_path)?.lines().count(), 3);

    // Lower-rank re-submission is a strict no-op in both SQLite and JSONL.
    assert_eq!(
        upsert_events_dual_write(&mut ledger, &events_dir, &[log_ev])?,
        0
    );
    assert_eq!(fs::read_to_string(&jsonl_path)?.lines().count(), 3);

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
    let parsed: serde_json::Value = serde_json::from_str(fs::read_to_string(&jsonl_path)?.trim())?;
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

#[test]
fn dual_write_with_cancel_rolls_back_after_256_rows_and_writes_no_jsonl() -> CoreResult<()> {
    use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

    let tmp = std::env::temp_dir().join(format!(
        "tpm-dual-write-cancel-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let events_dir = tmp.join("metered").join("events");
    let db_path = tmp.join("metered").join("ledger.sqlite3");
    let mut ledger = MeteredLedger::open(&db_path)?;

    let batch: Vec<MeteredLedgerEvent> = (0..600usize)
        .map(|i| sample_event(&format!("ev-dwc-{i}"), "2026-12-15T10:00:00Z"))
        .collect();
    // 3 checks during normalization (idx 0, 256, 512) + 1 after normalization;
    // fire cancel inside the SQLite transaction loop (after idx 0 has already inserted).
    let checks = AtomicUsize::new(0);
    let cancelled = AtomicBool::new(false);
    let res = upsert_events_dual_write_with_cancel(&mut ledger, &events_dir, &batch, &|| {
        let n = checks.fetch_add(1, Ordering::Relaxed);
        if n >= 6 {
            cancelled.store(true, Ordering::Release);
        }
        cancelled.load(Ordering::Acquire)
    })?;
    assert!(res.is_none(), "expected cancel to return Ok(None)");
    assert_eq!(ledger.compute_totals()?.distinct_count, 0);
    assert!(!events_dir.join("ds_main.2026-12.jsonl").exists());
    assert!(ledger.imported_jsonl_fingerprint()?.is_none());

    let written =
        upsert_events_dual_write_with_cancel(&mut ledger, &events_dir, &batch, &|| false)?;
    assert_eq!(written, Some(600));
    assert_eq!(ledger.compute_totals()?.distinct_count, 600);
    assert!(events_dir.join("ds_main.2026-12.jsonl").is_file());

    drop(ledger);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}
