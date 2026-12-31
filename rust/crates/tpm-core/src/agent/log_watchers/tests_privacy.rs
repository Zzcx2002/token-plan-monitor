#![forbid(unsafe_code)]

//! Strict negative privacy-decoy tests (`tempdir` only; zero real user files touched).

use std::fs;
use std::path::PathBuf;

use chrono::Utc;
use rusqlite::Connection;

use super::*;
use crate::atomic_io::is_unsafe_path;

const DECOY: &str = "DECOY_SECRET_NEVER_READ";

type TestResult = Result<(), Box<dyn std::error::Error>>;

struct TmpDir(PathBuf);
impl TmpDir {
    fn new(tag: &str) -> Self {
        let p = std::env::temp_dir().join(format!(
            "tpm-r12b-priv-{tag}-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let _ = fs::create_dir_all(&p);
        Self(p)
    }
}
impl Drop for TmpDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn assert_no_decoy(out: &LogWatcherOutput) {
    let sess_dbg = format!("{:?}", out.sessions);
    let ev_dbg = format!("{:?}", out.token_events);
    assert!(
        !sess_dbg.contains(DECOY),
        "decoy leaked into sessions: {sess_dbg}"
    );
    assert!(
        !ev_dbg.contains(DECOY),
        "decoy leaked into events: {ev_dbg}"
    );
}

#[test]
fn watchers_ignore_all_forbidden_decoy_files_tables_and_columns() -> TestResult {
    let dir = TmpDir::new("decoys");
    let now = Utc::now();
    let ms = now.timestamp_millis();

    // Kimi forbidden files + forbidden SQLite columns (`title`, `last_prompt`).
    let kimi = dir.0.join("kimi");
    fs::create_dir_all(kimi.join("user-history"))?;
    fs::create_dir_all(kimi.join("database"))?;
    fs::write(kimi.join("user-history").join("h.jsonl"), DECOY)?;
    fs::write(kimi.join("config.toml"), DECOY)?;
    fs::write(kimi.join("device_id"), DECOY)?;
    let kconn = Connection::open(kimi.join("database").join("session-index-v5.sqlite"))?;
    kconn.execute_batch(&format!(
        "CREATE TABLE session_summary (id TEXT, archived INT, parent_id TEXT, cwd TEXT, title TEXT, last_prompt TEXT);
         INSERT INTO session_summary VALUES ('k1', 0, '', 'C:/ws/k', '{DECOY}', '{DECOY}');"
    ))?;
    drop(kconn);

    // ZCode forbidden files + forbidden tables (`part`, `message`, `input_history`).
    let zcode = dir.0.join("zcode");
    fs::create_dir_all(zcode.join("v2").join("certs"))?;
    fs::create_dir_all(zcode.join("cli").join("db"))?;
    fs::write(zcode.join("v2").join("provider_config.json"), DECOY)?;
    fs::create_dir_all(zcode.join("v2").join("provider_config.json.lock"))?;
    fs::write(zcode.join("v2").join("certs").join("k.pem"), DECOY)?;
    let zconn = Connection::open(zcode.join("cli").join("db").join("db.sqlite"))?;
    zconn.execute_batch(&format!(
        "CREATE TABLE part (body TEXT); INSERT INTO part VALUES ('{DECOY}');
         CREATE TABLE message (body TEXT); INSERT INTO message VALUES ('{DECOY}');
         CREATE TABLE input_history (text TEXT); INSERT INTO input_history VALUES ('{DECOY}');
         CREATE TABLE session (id TEXT, time_updated INT, last_outcome TEXT);
         INSERT INTO session VALUES ('zs1', {ms}, '');"
    ))?;
    drop(zconn);

    // MiniMax forbidden files + forbidden message tables.
    let minimax = dir.0.join("minimax");
    fs::create_dir_all(minimax.join("auth"))?;
    fs::create_dir_all(minimax.join("v2").join("sqlite"))?;
    fs::write(minimax.join("auth").join("tok.json"), DECOY)?;
    fs::write(minimax.join("minimax-agent-config.json"), DECOY)?;
    let mconn = Connection::open(
        minimax
            .join("v2")
            .join("sqlite")
            .join("runtime-state.sqlite"),
    )?;
    mconn.execute_batch(&format!(
        "CREATE TABLE local_runtime_message_rows (body TEXT); INSERT INTO local_runtime_message_rows VALUES ('{DECOY}');
         CREATE TABLE local_runtime_messages (body TEXT); INSERT INTO local_runtime_messages VALUES ('{DECOY}');
         CREATE TABLE local_runtime_message_search_idx (body TEXT); INSERT INTO local_runtime_message_search_idx VALUES ('{DECOY}');"
    ))?;
    drop(mconn);

    // dsh forbidden files + forbidden text keys.
    let dsh = dir.0.join("dsh");
    let dsh_sess = dsh
        .join("storages")
        .join("session_projcache")
        .join("sessions");
    fs::create_dir_all(&dsh_sess)?;
    fs::write(dsh.join(".credentials.yaml"), DECOY)?;
    fs::write(dsh.join("settings.yaml.imported"), DECOY)?;
    fs::write(
        dsh_sess.join("session-priv.json"),
        serde_json::json!({
            "identity": {"createdAt": ms, "cwd": "C:/ws/d"},
            "rows": {
                "turnOutline": {"val": DECOY},
                "title": DECOY,
                "titleInput": DECOY,
                "titleSnapshot": DECOY,
                "systemSections": [DECOY],
                "todos": [DECOY],
                "timeContext": {"val": {"lastMessageTime": ms}},
                "sessionStats": {"val": {"openStep": true}}
            }
        })
        .to_string(),
    )?;

    // Cline/Roo forbidden `api_conversation_history.json` + global decoys.
    let cline = dir.0.join("cline");
    let ctask = cline.join("tasks").join("t1");
    fs::create_dir_all(&ctask)?;
    fs::write(ctask.join("api_conversation_history.json"), DECOY)?;
    fs::write(dir.0.join("auth.json"), DECOY)?;
    fs::write(dir.0.join(".credentials.json"), DECOY)?;
    fs::write(dir.0.join("state.vscdb"), DECOY)?;
    fs::write(dir.0.join("cascade.pb"), DECOY)?;

    // Hermes benchmark eval decoy (never scanned by log_watchers).
    let hermes_eval = dir.0.join("hermes").join("evals").join("bench");
    fs::create_dir_all(&hermes_eval)?;
    fs::write(hermes_eval.join("run.jsonl"), DECOY)?;

    let roots = LogWatcherRoots {
        kimi_home: Some(kimi),
        zcode_home: Some(zcode),
        minimax_home: Some(minimax),
        qwen_home: None,
        dsh_home: Some(dsh),
        gemini_home: None,
        copilot_home: None,
        cline_storage: Some(cline),
        roo_storage: None,
    };
    let mut state = LogWatcherState::new();
    let out = state.poll(&roots, &[], None, now);
    assert_no_decoy(&out);
    assert_eq!(out.sessions.len(), 1);
    assert_eq!(out.sessions[0].agent_id, "dsh");
    Ok(())
}

#[cfg(unix)]
#[test]
fn symlink_rejected_by_tail_and_sqlite_cursors() -> TestResult {
    let dir = TmpDir::new("symlink-unix");
    let target = dir.0.join("real.jsonl");
    let link = dir.0.join("link.jsonl");
    fs::write(&target, "{\"a\":1}\n")?;
    std::os::unix::fs::symlink(&target, &link)?;
    assert!(is_unsafe_path(&link));
    let mut tc = TailCursor::new();
    assert!(tc.read_new_lines(&link).is_empty());

    let db_real = dir.0.join("real.sqlite");
    let db_link = dir.0.join("link.sqlite");
    let _ = Connection::open(&db_real)?;
    std::os::unix::fs::symlink(&db_real, &db_link)?;
    let mut sc = SqliteRoPollCursor::new();
    assert!(matches!(
        sc.open_if_changed(&db_link),
        SqlitePollOpen::MissingOrUnsafe
    ));
    Ok(())
}

#[cfg(windows)]
#[test]
fn windows_junction_and_symlink_guard_rejects_reparse_point() -> TestResult {
    let dir = TmpDir::new("junction-win");
    let real = dir.0.join("real_dir");
    let junc = dir.0.join("junc_dir");
    fs::create_dir_all(&real)?;
    let target_file = real.join("wire.jsonl");
    fs::write(&target_file, "{\"a\":1}\n")?;
    let ok = std::process::Command::new("cmd")
        .args(["/C", "mklink", "/J"])
        .arg(&junc)
        .arg(&real)
        .status()
        .map(|s| s.success())
        .unwrap_or(false);
    if ok {
        let via_junc = junc.join("wire.jsonl");
        assert!(is_unsafe_path(&junc));
        let mut tc = TailCursor::new();
        assert!(tc.read_new_lines(&via_junc).is_empty());
        let db_via_junc = junc.join("test.sqlite");
        let _ = Connection::open(real.join("test.sqlite"))?;
        let mut sc = SqliteRoPollCursor::new();
        assert!(matches!(
            sc.open_if_changed(&db_via_junc),
            SqlitePollOpen::MissingOrUnsafe
        ));
        let _ = fs::remove_dir(&junc);
    }
    Ok(())
}
