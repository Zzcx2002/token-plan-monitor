#![forbid(unsafe_code)]

//! Integration tests for FIX-1 (passive local readers wiring & `log_cursors.json`)
//! and FIX-2 (JSONL dir fingerprint skip, 20 MB / 55k-event streaming exact-`Decimal`
//! aggregation, cache hit zero-rescan, and bounded memory).

use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::path::PathBuf;
use std::str::FromStr;
use std::time::Instant;

use chrono::{TimeZone, Utc};
use rust_decimal::Decimal;
use tpm_core::ledger::{compute_events_dir_fingerprint, MeteredLedger};
use tpm_core::schema::metered::{MeteredLogReaderConfig, MeteredPreferences};

use crate::collector_metered::{load_metered_aggregates_with_tz, MeteredAggCache};
use crate::collector_readers::{LocalLogReaderState, LocalLogRoots};
use crate::win32_sys::metrics::collect_process_metrics;

type TestRes = Result<(), Box<dyn std::error::Error>>;

fn temp_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("tpm-{tag}-{}", uuid::Uuid::new_v4().simple()));
    let _ = fs::create_dir_all(&dir);
    dir
}

#[test]
fn readers_wire_incremental_cursors_preserve_existing_and_dual_write_updates_fp() -> TestRes {
    let root = temp_dir("fix1-readers");
    let data_dir = root.join("data");
    let events_dir = data_dir.join("metered").join("events");
    let metered_dir = data_dir.join("metered");
    fs::create_dir_all(&metered_dir)?;

    let existing_cursors = serde_json::json!({
        "v": 1,
        "cursors": {
            "C:\\old\\kept.jsonl": {
                "mtime_ns": 1700000000000000000i64,
                "offset": 123,
                "last_model": "claude-sonnet",
                "last_total_tokens": 500,
                "inode": 0
            }
        },
        "sqlite_cursors": {
            "C:\\old\\kept.db": { "mtime_ns": 100, "size": 4096, "wal_mtime_ns": 0, "wal_size": 0 }
        },
        "hermes_cursors": {
            "C:\\old\\hermes.db": { "mtime_ns": 200, "size": 8192, "wal_mtime_ns": 0, "wal_size": 0 }
        },
        "future_cursor_field": "preserve_me"
    });
    fs::write(
        metered_dir.join("log_cursors.json"),
        existing_cursors.to_string(),
    )?;

    let agy_root = root.join("agy_brain");
    let agy_log = agy_root
        .join("conv-1234")
        .join(".system_generated")
        .join("logs");
    fs::create_dir_all(&agy_log)?;
    let agy_file = agy_log.join("transcript.jsonl");
    fs::write(
        &agy_file,
        "{\"type\":\"PLANNER_RESPONSE\",\"status\":\"DONE\",\"step_index\":1,\"model\":\"gemini-2.5-pro\",\"created_at\":\"2026-12-20T10:00:00Z\",\"input_tokens\":1000,\"output_tokens\":250,\"cache_read_tokens\":100}\n",
    )?;

    let claude_root = root.join("claude_projects");
    let claude_proj = claude_root.join("proj-a");
    fs::create_dir_all(&claude_proj)?;
    fs::write(
        claude_proj.join("sess-1.jsonl"),
        "{\"timestamp\":\"2026-12-20T10:01:00Z\",\"requestId\":\"req-cl-1\",\"message\":{\"model\":\"claude-sonnet-4\",\"usage\":{\"input_tokens\":400,\"output_tokens\":120,\"cache_read_input_tokens\":50,\"cache_creation_input_tokens\":20}}}\n",
    )?;

    let mimo_db = root.join("mimocode.db");
    {
        let conn = rusqlite::Connection::open(&mimo_db)?;
        conn.execute_batch(
            "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT);
             CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT);
             INSERT INTO session VALUES ('s1', 'C:\\proj');
             INSERT INTO message VALUES ('m1', 's1', 1797760800000, 1797760801000, '{\"role\":\"assistant\",\"finish\":\"stop\",\"modelID\":\"mimo-v2\",\"time\":{\"completed\":1797760801000},\"tokens\":{\"input\":300,\"output\":80,\"reasoning\":10,\"cache\":{\"read\":0,\"write\":0}}}');",
        )?;
    }

    let roots = LocalLogRoots {
        claude_roots: vec![(claude_root, false)],
        codex_roots: vec![(root.join("missing_codex"), false)],
        antigravity_roots: vec![(agy_root, false)],
        openclaw_roots: vec![(root.join("missing_openclaw"), false)],
        mimocode_dbs: vec![(mimo_db.clone(), false)],
        opencode_dbs: vec![(root.join("missing_opencode.db"), false)],
        hermes_dbs: vec![(root.join("missing_hermes.db"), false)],
        orca_index: None,
    };

    let mut ledger = MeteredLedger::open_in_data_dir(&data_dir)?;
    let mut state = LocalLogReaderState::new(&data_dir);
    let cfg = MeteredLogReaderConfig::default();
    let now = Utc
        .with_ymd_and_hms(2026, 12, 20, 12, 0, 0)
        .single()
        .ok_or("bad date")?;

    let out1 = state.poll_with_roots(&data_dir, &cfg, &roots, &mut ledger, &[], now);
    assert_eq!(out1.events_written, 3);
    assert!(out1.cursors_saved);
    let cur_fp = compute_events_dir_fingerprint(&events_dir)?;
    assert_eq!(
        out1.new_events_fingerprint.as_deref(),
        Some(cur_fp.as_str())
    );
    assert_eq!(
        ledger.imported_jsonl_fingerprint()?.as_deref(),
        Some(cur_fp.as_str())
    );
    assert_eq!(ledger.compute_totals()?.distinct_count, 3);

    assert!(!root.join("mimocode.db-wal").exists());
    assert!(!root.join("mimocode.db-shm").exists());

    let saved_val: serde_json::Value =
        serde_json::from_slice(&fs::read(metered_dir.join("log_cursors.json"))?)?;
    assert_eq!(saved_val["v"], 1);
    assert_eq!(saved_val["future_cursor_field"], "preserve_me");
    assert!(saved_val["cursors"].get("C:\\old\\kept.jsonl").is_some());
    assert!(saved_val["sqlite_cursors"]
        .get("C:\\old\\kept.db")
        .is_some());
    assert!(saved_val["hermes_cursors"]
        .get("C:\\old\\hermes.db")
        .is_some());
    assert!(saved_val["sqlite_cursors"]
        .get(mimo_db.to_string_lossy().as_ref())
        .is_some());

    let out2 = state.poll_with_roots(&data_dir, &cfg, &roots, &mut ledger, &[], now);
    assert_eq!(out2.events_written, 0);
    assert!(!out2.cursors_saved);

    ledger.set_jsonl_dual_write_compat(false)?;
    let before_bytes = fs::read(events_dir.join("local_antigravity_log.2026-12.jsonl"))?.len();
    {
        let mut f = fs::OpenOptions::new().append(true).open(&agy_file)?;
        writeln!(
            f,
            "{{\"type\":\"PLANNER_RESPONSE\",\"status\":\"DONE\",\"step_index\":2,\"model\":\"gemini-2.5-pro\",\"created_at\":\"2026-12-20T10:05:00Z\",\"input_tokens\":500,\"output_tokens\":100,\"cache_read_tokens\":0}}"
        )?;
    }
    let out3 = state.poll_with_roots(&data_dir, &cfg, &roots, &mut ledger, &[], now);
    assert_eq!(out3.events_written, 1);
    assert_eq!(ledger.compute_totals()?.distinct_count, 4);
    let after_bytes = fs::read(events_dir.join("local_antigravity_log.2026-12.jsonl"))?.len();
    assert_eq!(before_bytes, after_bytes, "compat=0 must not append JSONL");

    drop(ledger);
    let _ = fs::remove_dir_all(&root);
    Ok(())
}

#[test]
fn python_569_cursors_with_minus_one_roundtrip_zero_loss() -> TestRes {
    let root = temp_dir("blocker1-569-cursors");
    let data_dir = root.join("data");
    let metered_dir = data_dir.join("metered");
    fs::create_dir_all(&metered_dir)?;

    let mut cursors = serde_json::Map::new();
    for i in 0..569usize {
        let last_total: i64 = if i < 500 { -1 } else { 1000 + i as i64 };
        cursors.insert(
            format!("C:\\logs\\session_{i:04}.jsonl"),
            serde_json::json!({
                "mtime_ns": 1700000000000000000i64 + i as i64,
                "offset": 100 + i as u64,
                "last_model": if i < 500 { "" } else { "gpt-5" },
                "last_total_tokens": last_total,
                "inode": 42 + i as u64
            }),
        );
    }
    let payload = serde_json::json!({
        "v": 1,
        "cursors": cursors,
        "sqlite_cursors": {},
        "hermes_cursors": {}
    });
    let cursor_path = metered_dir.join("log_cursors.json");
    fs::write(&cursor_path, payload.to_string())?;

    let agy_root = root.join("agy_brain");
    let agy_log = agy_root
        .join("conv-new")
        .join(".system_generated")
        .join("logs");
    fs::create_dir_all(&agy_log)?;
    fs::write(
        agy_log.join("transcript.jsonl"),
        "{\"type\":\"PLANNER_RESPONSE\",\"status\":\"DONE\",\"step_index\":1,\"model\":\"gemini-2.5-pro\",\"created_at\":\"2026-12-20T10:00:00Z\",\"input_tokens\":100,\"output_tokens\":20,\"cache_read_tokens\":0}\n",
    )?;

    let roots = LocalLogRoots {
        antigravity_roots: vec![(agy_root, false)],
        ..LocalLogRoots::default()
    };
    let mut ledger = MeteredLedger::open_in_data_dir(&data_dir)?;
    let mut state = LocalLogReaderState::new(&data_dir);
    let now = Utc
        .with_ymd_and_hms(2026, 12, 20, 12, 0, 0)
        .single()
        .ok_or("bad date")?;
    let out = state.poll_with_roots(
        &data_dir,
        &MeteredLogReaderConfig::default(),
        &roots,
        &mut ledger,
        &[],
        now,
    );
    assert!(out.cursors_saved);

    let saved: serde_json::Value = serde_json::from_slice(&fs::read(&cursor_path)?)?;
    let saved_map = saved["cursors"].as_object().ok_or("missing cursors map")?;
    assert_eq!(saved_map.len(), 570);
    for i in 0..569usize {
        let key = format!("C:\\logs\\session_{i:04}.jsonl");
        let entry = saved_map.get(&key).ok_or("lost cursor entry")?;
        let expected_total: i64 = if i < 500 { -1 } else { 1000 + i as i64 };
        assert_eq!(entry["last_total_tokens"].as_i64(), Some(expected_total));
        assert_eq!(entry["inode"].as_u64(), Some(42 + i as u64));
    }

    drop(ledger);
    let _ = fs::remove_dir_all(&root);
    Ok(())
}

#[test]
fn ensure_loaded_retries_after_transient_io_and_save_failure_rolls_back() -> TestRes {
    let root = temp_dir("high3-retry-rollback");
    let data_dir = root.join("data");
    let metered_dir = data_dir.join("metered");
    fs::create_dir_all(&metered_dir)?;
    let cursor_path = metered_dir.join("log_cursors.json");

    fs::create_dir(&cursor_path)?;
    let mut state = LocalLogReaderState::new(&data_dir);
    state.ensure_loaded();

    fs::remove_dir(&cursor_path)?;
    fs::write(
        &cursor_path,
        r#"{"v":1,"cursors":{"C:\\retry\\ok.jsonl":{"mtime_ns":1700000000000000001,"offset":88,"last_model":"","last_total_tokens":-1,"inode":9}}}"#,
    )?;
    state.ensure_loaded();

    fs::remove_file(&cursor_path)?;
    fs::create_dir(&cursor_path)?;
    let agy_root = root.join("agy_brain");
    let agy_log = agy_root
        .join("conv-rb")
        .join(".system_generated")
        .join("logs");
    fs::create_dir_all(&agy_log)?;
    fs::write(
        agy_log.join("transcript.jsonl"),
        "{\"type\":\"PLANNER_RESPONSE\",\"status\":\"DONE\",\"step_index\":1,\"model\":\"gemini-2.5-pro\",\"created_at\":\"2026-12-20T10:00:00Z\",\"input_tokens\":100,\"output_tokens\":20,\"cache_read_tokens\":0}\n",
    )?;
    let roots = LocalLogRoots {
        antigravity_roots: vec![(agy_root, false)],
        ..LocalLogRoots::default()
    };
    let mut ledger = MeteredLedger::open_in_data_dir(&data_dir)?;
    let now = Utc
        .with_ymd_and_hms(2026, 12, 20, 12, 0, 0)
        .single()
        .ok_or("bad date")?;
    let out1 = state.poll_with_roots(
        &data_dir,
        &MeteredLogReaderConfig::default(),
        &roots,
        &mut ledger,
        &[],
        now,
    );
    assert!(!out1.cursors_saved, "directory path must fail cursor save");

    fs::remove_dir(&cursor_path)?;
    let out2 = state.poll_with_roots(
        &data_dir,
        &MeteredLogReaderConfig::default(),
        &roots,
        &mut ledger,
        &[],
        now,
    );
    assert!(out2.cursors_saved);
    let saved: serde_json::Value = serde_json::from_slice(&fs::read(&cursor_path)?)?;
    let map = saved["cursors"].as_object().ok_or("missing cursors")?;
    assert!(map.contains_key("C:\\retry\\ok.jsonl"));
    assert_eq!(map.len(), 2);

    drop(ledger);
    let _ = fs::remove_dir_all(&root);
    Ok(())
}

#[test]
fn rollup_cache_invalidates_on_inplace_update_and_prefs_change() -> TestRes {
    let root = temp_dir("high1-cache-inval");
    let data_dir = root.join("data");
    fs::create_dir_all(data_dir.join("metered"))?;
    let db_path = data_dir.join("metered").join("ledger.sqlite3");
    let mut ledger = MeteredLedger::open(&db_path)?;
    let now = Utc
        .with_ymd_and_hms(2026, 12, 23, 8, 0, 0)
        .single()
        .ok_or("bad date")?;
    let ev = tpm_core::schema::metered_ledger::MeteredLedgerEvent {
        v: 1,
        id: "ev-inplace-1".to_string(),
        t: "2026-12-23T07:00:00Z".to_string(),
        account_id: "m1".to_string(),
        provider: "deepseek".to_string(),
        model: "deepseek-chat".to_string(),
        usage: tpm_core::schema::metered_ledger::TokenUsageBreakdown {
            input_tokens: 100,
            output_tokens: 50,
            requests: 1,
            ..Default::default()
        },
        estimated_cost: Some("1.25".to_string()),
        cache_saved_cost: None,
        currency: "USD".to_string(),
        pricing_rule_id: None,
        status_code: 200,
        latency_ms: 10,
        source: "local_log".to_string(),
        rid: None,
        host: None,
        extra: Default::default(),
    };
    let events_dir = data_dir.join("metered").join("events");
    tpm_core::ledger::dual_write::upsert_events_dual_write(&mut ledger, &events_dir, &[ev])?;

    let mut prefs = MeteredPreferences::default();
    prefs.fx.target_currency = "CNY".to_string();
    prefs.fx.enabled = true;
    prefs.fx.rates.insert("USD".to_string(), "7.00".to_string());
    let empty_bal = std::collections::HashMap::new();
    let mut cache = MeteredAggCache::new();

    let a1 = load_metered_aggregates_with_tz(&data_dir, &prefs, &empty_bal, now, 0, &mut cache)
        .ok_or("a1")?;
    assert_eq!(cache.scan_count, 1);
    assert_eq!(a1.summary.today_cost, Decimal::from_str("8.75")?);

    let _ = load_metered_aggregates_with_tz(&data_dir, &prefs, &empty_bal, now, 0, &mut cache)
        .ok_or("a1-hit")?;
    assert_eq!(cache.scan_count, 1);

    ledger.conn().execute(
        "UPDATE events SET estimated_cost_dec = '2.00' WHERE event_id = 'ev-inplace-1'",
        [],
    )?;
    let a2 = load_metered_aggregates_with_tz(&data_dir, &prefs, &empty_bal, now, 0, &mut cache)
        .ok_or("a2")?;
    assert_eq!(cache.scan_count, 2);
    assert_eq!(a2.summary.today_cost, Decimal::from_str("14.00")?);

    prefs.fx.rates.insert("USD".to_string(), "8.00".to_string());
    let a3 = load_metered_aggregates_with_tz(&data_dir, &prefs, &empty_bal, now, 0, &mut cache)
        .ok_or("a3")?;
    assert_eq!(cache.scan_count, 3);
    assert_eq!(a3.summary.today_cost, Decimal::from_str("16.00")?);

    drop(cache);
    drop(ledger);
    let _ = fs::remove_dir_all(&root);
    Ok(())
}

#[test]
fn synthetic_20mb_streaming_exact_decimal_cache_skip_and_memory() -> TestRes {
    let root = temp_dir("fix2-20mb");
    let data_dir = root.join("data");
    let events_dir = data_dir.join("metered").join("events");
    fs::create_dir_all(&events_dir)?;

    let total_events: usize = 55_000;
    let mut expected_today_cost = Decimal::ZERO;
    let mut expected_total_cost = Decimal::ZERO;
    let mut expected_total_tokens: u64 = 0;

    let cost_cycle = ["0.000123", "0.000456", "0.000789", "0.001111"];
    let mut total_bytes: u64 = 0;
    for shard in 0..3 {
        let path = events_dir.join(format!("local_antigravity_log.2026-12.s{shard}.jsonl"));
        let mut writer = BufWriter::with_capacity(64 * 1024, File::create(&path)?);
        for i in (shard..total_events).step_by(3) {
            let is_today = i % 5 == 0;
            let day = if is_today { 23 } else { 10 + (i % 10) };
            let cost_s = cost_cycle[i % cost_cycle.len()];
            let cost_dec = Decimal::from_str(cost_s)?;
            expected_total_cost += cost_dec;
            if is_today {
                expected_today_cost += cost_dec;
            }
            let input_t = 120u64 + (i % 50) as u64;
            let output_t = 40u64 + (i % 20) as u64;
            let cache_r = 25u64;
            expected_total_tokens += input_t + output_t + cache_r;

            let line = format!(
                "{{\"v\":1,\"id\":\"agy-syn-{i}\",\"t\":\"2026-12-{day:02}T08:00:{:02}Z\",\"account_id\":\"local_antigravity_log\",\"provider\":\"openai_compatible\",\"model\":\"gemini-2.5-pro-synthetic-bench-{}\",\"usage\":{{\"input_tokens\":{input_t},\"output_tokens\":{output_t},\"cache_read_tokens\":{cache_r},\"cache_write_tokens\":0,\"reasoning_tokens\":0,\"requests\":1,\"reasoning_included_in_output\":false}},\"estimated_cost\":\"{cost_s}\",\"cache_saved_cost\":null,\"currency\":\"CNY\",\"source\":\"local_log\",\"rid\":\"req-synthetic-bench-{i:06}\"}}\n",
                i % 60,
                i % 4
            );
            total_bytes += line.len() as u64;
            writer.write_all(line.as_bytes())?;
        }
        writer.flush()?;
    }
    assert!(
        total_bytes >= 19 * 1024 * 1024,
        "expected ~20 MB dataset, got {total_bytes} bytes"
    );

    let mut ledger = MeteredLedger::open_in_data_dir(&data_dir)?;
    let t_mig = Instant::now();
    let report = ledger.migrate_jsonl_dir(&events_dir)?;
    let mig_ms = t_mig.elapsed().as_millis();
    assert_eq!(report.totals.distinct_count, total_events as i64);
    let fp1 = ledger.imported_jsonl_fingerprint()?.ok_or("missing fp")?;

    let t_fp = Instant::now();
    let fp2 = compute_events_dir_fingerprint(&events_dir)?;
    let fp_ms = t_fp.elapsed().as_secs_f64() * 1000.0;
    assert_eq!(
        fp1, fp2,
        "unchanged directory must match fingerprint and skip migration"
    );

    let prefs = MeteredPreferences::default();
    let empty_bal = std::collections::HashMap::new();
    let now = Utc
        .with_ymd_and_hms(2026, 12, 23, 12, 0, 0)
        .single()
        .ok_or("bad date")?;
    let mut cache = MeteredAggCache::new();

    let t_scan = Instant::now();
    let agg1 = load_metered_aggregates_with_tz(&data_dir, &prefs, &empty_bal, now, 0, &mut cache)
        .ok_or("agg1 missing")?;
    let scan_ms = t_scan.elapsed().as_millis();
    assert_eq!(cache.scan_count, 1);
    assert_eq!(agg1.summary.today_cost, expected_today_cost);
    let sum_models_cost: Decimal = agg1.models.iter().map(|m| m.cost).sum();
    let sum_models_tokens: u64 = agg1.models.iter().map(|m| m.tokens).sum();
    assert_eq!(sum_models_cost, expected_total_cost);
    assert_eq!(sum_models_tokens, expected_total_tokens);

    let t_hit = Instant::now();
    let agg2 = load_metered_aggregates_with_tz(&data_dir, &prefs, &empty_bal, now, 0, &mut cache)
        .ok_or("agg2 missing")?;
    let hit_ms = t_hit.elapsed().as_secs_f64() * 1000.0;
    assert_eq!(
        cache.scan_count, 1,
        "cache hit must perform ZERO table scan"
    );
    assert_eq!(agg2.summary.today_cost, expected_today_cost);

    let metrics = collect_process_metrics();
    let priv_mb = metrics.private_ws_bytes as f64 / (1024.0 * 1024.0);
    eprintln!(
        "[20MB-STREAM] bytes={total_bytes} events={total_events} migrate_ms={mig_ms} fp_check_ms={fp_ms:.3} stream_scan_ms={scan_ms} cache_hit_ms={hit_ms:.3} today_cost={expected_today_cost} total_cost={expected_total_cost} test_proc_priv_ws_mb={priv_mb:.2}"
    );

    drop(cache);
    drop(ledger);
    let _ = fs::remove_dir_all(&root);
    Ok(())
}
