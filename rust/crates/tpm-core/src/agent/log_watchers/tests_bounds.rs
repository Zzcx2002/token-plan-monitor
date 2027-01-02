#![forbid(unsafe_code)]

//! Bounded-memory, `TailCursor::retain_paths`, and SQLite watermark regression tests (`DC-3`).

use std::fs;

use chrono::Utc;
use rusqlite::Connection;

use crate::agent::log_watchers::dsh::DshWatcherState;
use crate::agent::log_watchers::stage1b::QwenWatcherState;
use crate::agent::log_watchers::watcher_common::BoundedSeenSet;
use crate::agent::log_watchers::zcode::ZCodeWatcherState;

fn tmp_dir(tag: &str) -> std::path::PathBuf {
    let dir = std::env::temp_dir().join(format!(
        "tpm-wbound-{tag}-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let _ = fs::create_dir_all(&dir);
    dir
}

#[test]
fn bounded_seen_set_evicts_oldest_at_cap() {
    let mut set = BoundedSeenSet::with_cap(3);
    assert!(set.insert("a".into()));
    assert!(!set.insert("a".into()));
    assert!(set.insert("b".into()));
    assert!(set.insert("c".into()));
    assert_eq!(set.len(), 3);
    assert!(set.insert("d".into()));
    assert_eq!(set.len(), 3);
    assert!(!set.contains("a"));
    assert!(set.contains("b") && set.contains("c") && set.contains("d"));
}

#[test]
fn qwen_watcher_prunes_deleted_jsonl_paths_via_retain_paths() {
    let dir = tmp_dir("qwen");
    let chats = dir.join("projects").join("p1").join("chats");
    let _ = fs::create_dir_all(&chats);
    let file = chats.join("s1.jsonl");
    let _ = fs::write(&file, "{\"type\":\"turn\"}\n");
    let mut w = QwenWatcherState::default();
    let now = Utc::now();
    let (s1, _) = w.poll(&dir, now);
    assert_eq!(s1.len(), 1);
    let _ = fs::remove_file(&file);
    let (s2, _) = w.poll(&dir, now);
    assert!(s2.is_empty());
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn zcode_watcher_tracks_rowid_watermark_and_resets_on_db_recreate() {
    let dir = tmp_dir("zcode");
    let db_dir = dir.join("cli").join("db");
    let _ = fs::create_dir_all(&db_dir);
    let db = db_dir.join("db.sqlite");
    let now = Utc::now();
    let now_ms = now.timestamp_millis();

    let conn = Connection::open(&db).unwrap_or_else(|e| panic!("open db: {e}"));
    conn.execute_batch(
        "CREATE TABLE model_usage (id TEXT, model_id TEXT, completed_at INT, started_at INT, input_tokens INT, output_tokens INT, cache_read_input_tokens INT, reasoning_tokens INT, logical_request_id TEXT);
         CREATE TABLE session (id TEXT, parent_id TEXT, directory TEXT, time_updated INT, last_outcome TEXT);",
    )
    .unwrap_or_else(|e| panic!("ddl: {e}"));
    let _ = conn.execute(
        "INSERT INTO model_usage VALUES ('u1','glm-5',?1,?1,10,5,2,0,'r1')",
        [now_ms],
    );
    drop(conn);

    let mut w = ZCodeWatcherState::default();
    let (_, e1) = w.poll(&dir, now);
    assert_eq!(e1.len(), 1);

    let conn = Connection::open(&db).unwrap_or_else(|e| panic!("reopen db: {e}"));
    let _ = conn.execute(
        "INSERT INTO model_usage VALUES ('u2','glm-5',?1,?1,20,5,2,0,'r2')",
        [now_ms],
    );
    drop(conn);
    let (_, e2) = w.poll(&dir, now);
    assert_eq!(e2.len(), 1);
    assert_eq!(e2[0].id, "zc-u2");

    // Recreate DB with a smaller MAX(rowid)=1; watcher resets watermark and ingests new row.
    let _ = fs::remove_file(&db);
    let conn = Connection::open(&db).unwrap_or_else(|e| panic!("recreate db: {e}"));
    conn.execute_batch(
        "CREATE TABLE model_usage (id TEXT, model_id TEXT, completed_at INT, started_at INT, input_tokens INT, output_tokens INT, cache_read_input_tokens INT, reasoning_tokens INT, logical_request_id TEXT);
         CREATE TABLE session (id TEXT, parent_id TEXT, directory TEXT, time_updated INT, last_outcome TEXT);",
    )
    .unwrap_or_else(|e| panic!("ddl2: {e}"));
    let _ = conn.execute(
        "INSERT INTO model_usage VALUES ('u-new','glm-5',?1,?1,30,5,2,0,'r3')",
        [now_ms],
    );
    drop(conn);
    let (_, e3) = w.poll(&dir, now);
    assert_eq!(e3.len(), 1);
    assert_eq!(e3[0].id, "zc-u-new");
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn dsh_watcher_prunes_deleted_session_files_using_hashset() {
    let dir = tmp_dir("dsh");
    let sess_dir = dir
        .join("storages")
        .join("session_projcache")
        .join("sessions");
    let _ = fs::create_dir_all(&sess_dir);
    let f = sess_dir.join("session-abc.json");
    let now_ms = Utc::now().timestamp_millis();
    let payload = format!(
        r#"{{"identity":{{"sessionId":"abc","cwd":"/tmp/proj"}},"rows":{{"turnBoundary":{{"value":{{"state":"running","updatedAt":{now_ms}}}}}}}}}"#
    );
    let _ = fs::write(&f, payload);
    let mut w = DshWatcherState::default();
    let now = Utc::now();
    let (s1, _) = w.poll(&dir, now);
    assert_eq!(s1.len(), 1);
    let _ = fs::remove_file(&f);
    let (s2, _) = w.poll(&dir, now);
    assert!(s2.is_empty());
    let _ = fs::remove_dir_all(&dir);
}
