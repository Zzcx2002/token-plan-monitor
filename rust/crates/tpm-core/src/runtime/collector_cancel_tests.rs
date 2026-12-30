#![forbid(unsafe_code)]

//! Wave R10B-3 `H-1` cooperative shutdown cancellation & atomic rollback tests.

use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use crate::ledger::MeteredLedger;
use crate::schema::metered::MeteredLogReaderConfig;
use chrono::{TimeZone, Utc};

use crate::runtime::collector::BackgroundCollector;
use crate::runtime::collector_readers::{LocalLogReaderState, LocalLogRoots};
use crate::runtime::state::SharedStateHandle;

type TestRes = Result<(), Box<dyn std::error::Error>>;

fn temp_dir(tag: &str) -> PathBuf {
    let dir =
        std::env::temp_dir().join(format!("tpm-r10b3-{tag}-{}", uuid::Uuid::new_v4().simple()));
    let _ = fs::create_dir_all(&dir);
    dir
}

#[test]
fn cancel_interrupts_mid_import_rolls_back_sqlite_and_preserves_cursors() -> TestRes {
    let root = temp_dir("h1-cancel");
    let data_dir = root.join("data");
    let metered_dir = data_dir.join("metered");
    fs::create_dir_all(&metered_dir)?;

    let sentinel_cursors = serde_json::json!({
        "v": 1,
        "cursors": {
            "C:\\sentinel\\keep.jsonl": {
                "mtime_ns": 1700000000000000000i64,
                "offset": 42,
                "last_model": "claude-sonnet-4",
                "last_total_tokens": 100,
                "inode": 0
            }
        },
        "sqlite_cursors": {},
        "hermes_cursors": {}
    });
    let cursor_path = metered_dir.join("log_cursors.json");
    let sentinel_bytes = serde_json::to_vec(&sentinel_cursors)?;
    fs::write(&cursor_path, &sentinel_bytes)?;

    let claude_root = root.join("claude_projects");
    let proj = claude_root.join("proj-heavy");
    fs::create_dir_all(&proj)?;
    for fidx in 0..4usize {
        let mut w = BufWriter::new(File::create(proj.join(format!("sess-{fidx}.jsonl")))?);
        for i in 0..1000usize {
            writeln!(
                w,
                "{{\"timestamp\":\"2026-12-20T10:01:00Z\",\"requestId\":\"req-{fidx}-{i}\",\"message\":{{\"model\":\"claude-sonnet-4\",\"usage\":{{\"input_tokens\":10,\"output_tokens\":5,\"cache_read_input_tokens\":0,\"cache_creation_input_tokens\":0}}}}}}"
            )?;
        }
        w.flush()?;
    }

    let agy_root = root.join("agy_brain");
    let agy_log = agy_root
        .join("conv-heavy")
        .join(".system_generated")
        .join("logs");
    fs::create_dir_all(&agy_log)?;
    {
        let mut w = BufWriter::new(File::create(agy_log.join("transcript.jsonl"))?);
        for i in 0..600usize {
            writeln!(
                w,
                "{{\"type\":\"PLANNER_RESPONSE\",\"status\":\"DONE\",\"step_index\":{i},\"model\":\"gemini-2.5-pro\",\"created_at\":\"2026-12-20T10:02:00Z\",\"input_tokens\":20,\"output_tokens\":10,\"cache_read_tokens\":0}}"
            )?;
        }
        w.flush()?;
    }

    let roots = LocalLogRoots {
        claude_roots: vec![(claude_root, false)],
        codex_roots: Vec::new(),
        antigravity_roots: vec![(agy_root, false)],
        openclaw_roots: Vec::new(),
        mimocode_dbs: Vec::new(),
        opencode_dbs: Vec::new(),
        hermes_dbs: Vec::new(),
        orca_index: None,
    };

    let mut ledger = MeteredLedger::open_in_data_dir(&data_dir)?;
    let mut reader = LocalLogReaderState::new(&data_dir);
    let cfg = MeteredLogReaderConfig::default();
    let now = Utc
        .with_ymd_and_hms(2026, 12, 20, 12, 0, 0)
        .single()
        .ok_or("bad date")?;

    // (a) Pre-set stop_flag interrupts promptly before importing any rows or advancing cursors.
    let stop_now = AtomicBool::new(true);
    let t0 = Instant::now();
    let out_cancel = reader.poll_with_roots_with_cancel(
        &data_dir,
        &cfg,
        &roots,
        &mut ledger,
        &[],
        now,
        &stop_now,
    );
    assert!(out_cancel.cancelled);
    assert_eq!(out_cancel.events_written, 0);
    assert!(!out_cancel.cursors_saved);
    assert!(t0.elapsed() < Duration::from_millis(200));
    assert_eq!(ledger.compute_totals()?.distinct_count, 0);
    assert_eq!(fs::read(&cursor_path)?, sentinel_bytes);

    // (b) Trigger stop_flag mid-import from another thread while reader parses 4,600 lines.
    // On fast SSDs the poll may finish first; assert invariant strictly whenever cancelled.
    let stop_race = Arc::new(AtomicBool::new(false));
    let stop_bg = Arc::clone(&stop_race);
    let kicker = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(2));
        stop_bg.store(true, Ordering::Release);
    });
    let t1 = Instant::now();
    let out_race = reader.poll_with_roots_with_cancel(
        &data_dir,
        &cfg,
        &roots,
        &mut ledger,
        &[],
        now,
        &stop_race,
    );
    let _ = kicker.join();
    assert!(t1.elapsed() < Duration::from_millis(1000));
    if out_race.cancelled {
        assert_eq!(out_race.events_written, 0);
        assert!(!out_race.cursors_saved);
        assert_eq!(ledger.compute_totals()?.distinct_count, 0);
        assert_eq!(fs::read(&cursor_path)?, sentinel_bytes);
    }

    // (c) Subsequent uncancelled poll imports all 4,600 events and advances cursors with zero loss.
    let stop_off = AtomicBool::new(false);
    let out_full = reader.poll_with_roots_with_cancel(
        &data_dir,
        &cfg,
        &roots,
        &mut ledger,
        &[],
        now,
        &stop_off,
    );
    assert!(!out_full.cancelled);
    assert_eq!(ledger.compute_totals()?.distinct_count, 4600);
    if !out_race.cancelled {
        assert_eq!(out_race.events_written, 4600);
    } else {
        assert_eq!(out_full.events_written, 4600);
        assert!(out_full.cursors_saved);
    }
    let after_cursors: serde_json::Value = serde_json::from_slice(&fs::read(&cursor_path)?)?;
    assert!(after_cursors["cursors"]
        .get("C:\\sentinel\\keep.jsonl")
        .is_some());
    assert!(after_cursors["cursors"]
        .as_object()
        .is_some_and(|m| m.len() >= 6));

    drop(ledger);
    let _ = fs::remove_dir_all(&root);
    Ok(())
}

#[test]
fn jsonl_reader_cancel_mid_file_leaves_cursors_untouched() -> TestRes {
    use crate::metered::readers::jsonl_reader::{JsonlLogKind, JsonlLogReader};
    use std::sync::atomic::AtomicUsize;

    let root = temp_dir("h1-jsonl-mid");
    let proj = root.join("proj");
    fs::create_dir_all(&proj)?;
    let f1 = proj.join("sess-a.jsonl");
    let mut w = BufWriter::new(File::create(&f1)?);
    for i in 0..700usize {
        writeln!(
            w,
            "{{\"timestamp\":\"2026-12-20T10:01:00Z\",\"requestId\":\"req-m-{i}\",\"message\":{{\"model\":\"claude-sonnet-4\",\"usage\":{{\"input_tokens\":10,\"output_tokens\":5}}}}}}"
        )?;
    }
    w.flush()?;

    let mut reader = JsonlLogReader::new();
    let checks = AtomicUsize::new(0);
    let res = reader.scan_root_with_cancel(&root, JsonlLogKind::Claude, &[], None, false, &|| {
        checks.fetch_add(1, Ordering::Relaxed) >= 4
    });
    assert!(
        res.is_none(),
        "expected deterministic mid-file cancellation"
    );
    assert!(
        reader.dump_cursors().is_empty(),
        "cursor must not advance on cancel"
    );

    let full =
        reader.scan_root_with_cancel(&root, JsonlLogKind::Claude, &[], None, false, &|| false);
    let (evs, dirty) = full.ok_or("expected full scan after cancel")?;
    assert!(dirty && evs.len() == 700);
    assert_eq!(reader.dump_cursors().len(), 1);

    let _ = fs::remove_dir_all(&root);
    Ok(())
}

#[test]
fn background_collector_stop_and_join_exits_under_one_second() {
    let dir = temp_dir("h1-bg-stop");
    let mailbox = Arc::new(SharedStateHandle::new());
    let mut c = BackgroundCollector::start(dir.clone(), mailbox, true);
    let t0 = Instant::now();
    c.stop_and_join();
    assert!(
        t0.elapsed() < Duration::from_millis(1000),
        "collector shutdown took {:?}",
        t0.elapsed()
    );
    let _ = fs::remove_dir_all(&dir);
}
