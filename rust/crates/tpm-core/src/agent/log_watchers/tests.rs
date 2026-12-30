#![forbid(unsafe_code)]

use std::collections::HashSet;
use std::fs;
use std::path::PathBuf;

use chrono::{Duration, Utc};
use rusqlite::Connection;

use super::*;

type TestResult = Result<(), Box<dyn std::error::Error>>;

struct TmpDir(PathBuf);
impl TmpDir {
    fn new(tag: &str) -> Self {
        let p = std::env::temp_dir().join(format!(
            "tpm-r12b-lw-{tag}-{}",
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

#[test]
fn tail_cursor_incremental_bounds_rotation_and_long_line_skip() -> TestResult {
    let dir = TmpDir::new("tail");
    let log = dir.0.join("wire.jsonl");
    let mut cur = TailCursor::new();

    fs::write(&log, "{\"a\":1}\n{\"part\":")?;
    assert_eq!(cur.read_new_lines(&log), vec!["{\"a\":1}"]);
    let opens = cur.open_count;
    // Unchanged stat skips opening entirely.
    assert!(cur.read_new_lines(&log).is_empty());
    assert_eq!(cur.open_count, opens);

    // Complete previous partial line and append another.
    let mut content = fs::read_to_string(&log)?;
    content.push_str("2}\n{\"b\":3}\n");
    fs::write(&log, content)?;
    assert_eq!(cur.read_new_lines(&log), vec!["{\"part\":2}", "{\"b\":3}"]);

    // Truncation resets offset to 0.
    fs::write(&log, "{\"reset\":true}\n")?;
    assert_eq!(cur.read_new_lines(&log), vec!["{\"reset\":true}"]);

    // Oversized line (> 128 KiB) is safely skipped without stalling subsequent lines.
    let huge = format!(
        "{{\"blob\":\"{}\"}}\n{{\"ok\":1}}\n",
        "x".repeat(MAX_TAIL_LINE_BYTES + 64)
    );
    let log2 = dir.0.join("huge.jsonl");
    fs::write(&log2, &huge)?;
    assert_eq!(cur.read_new_lines(&log2), vec!["{\"ok\":1}"]);

    // First read of file larger than MAX_TAIL_READ_BYTES caps read size.
    let log3 = dir.0.join("big.jsonl");
    let big = format!("{{\"head\":1}}\n{}", "{\"pad\":12345}\n".repeat(22_000));
    assert!(big.len() as u64 > MAX_TAIL_READ_BYTES);
    fs::write(&log3, big)?;
    let mut cur3 = TailCursor::new();
    let tail_lines = cur3.read_new_lines(&log3);
    assert!(!tail_lines.is_empty());
    assert!(tail_lines.iter().all(|l| l == "{\"pad\":12345}"));
    assert!(cur3.offset_for(&log3).unwrap_or(0) > MAX_TAIL_READ_BYTES / 2);
    Ok(())
}

#[test]
fn sqlite_cursor_skips_unchanged_reopens_on_wal_and_soft_skips_busy() -> TestResult {
    let dir = TmpDir::new("sqlite-wal");
    let db = dir.0.join("test.sqlite");
    let conn = Connection::open(&db)?;
    conn.execute_batch(
        "PRAGMA journal_mode=WAL;
         CREATE TABLE t (id INTEGER PRIMARY KEY, val TEXT);
         INSERT INTO t VALUES (1, 'a');",
    )?;
    drop(conn);

    let mut cur = SqliteRoPollCursor::new();
    let (conn, sig) = match cur.open_if_changed(&db) {
        SqlitePollOpen::Opened { conn, sig } => (conn, sig),
        _ => return Err("expected first open".into()),
    };
    assert_eq!(cur.open_count, 1);
    let q_only: i64 = conn.query_row("PRAGMA query_only", [], |r| r.get(0))?;
    assert_eq!(q_only, 1);
    drop(conn);
    cur.commit_sig(&db, sig);

    // Unchanged (db, wal) triggers zero opens.
    assert!(matches!(
        cur.open_if_changed(&db),
        SqlitePollOpen::Unchanged
    ));
    assert_eq!(cur.open_count, 1);

    // Write via WAL without checkpointing -> signature changes -> reopen.
    let writer = Connection::open(&db)?;
    writer.execute_batch("PRAGMA journal_mode=WAL;")?;
    writer.execute("INSERT INTO t VALUES (2, 'b')", [])?;
    let sig2 = match cur.open_if_changed(&db) {
        SqlitePollOpen::Opened { conn, sig } => {
            let cnt: i64 = conn.query_row("SELECT COUNT(*) FROM t", [], |r| r.get(0))?;
            assert_eq!(cnt, 2);
            sig
        }
        _ => return Err("expected WAL reopen".into()),
    };
    cur.commit_sig(&db, sig2);
    assert_eq!(cur.open_count, 2);

    // Exclusive write lock triggers SQLITE_BUSY soft-skip without corrupting stored sig.
    writer.execute_batch("BEGIN EXCLUSIVE; INSERT INTO t VALUES (3, 'c');")?;
    let mut busy_cur = SqliteRoPollCursor::new();
    if let SqlitePollOpen::Opened { conn, .. } = busy_cur.open_if_changed(&db) {
        let cnt: i64 = conn.query_row("SELECT COUNT(*) FROM t", [], |r| r.get(0))?;
        assert!(cnt >= 2);
    }
    writer.execute_batch("ROLLBACK;")?;

    // Verify rollback-journal exclusive lock strictly yields SqlitePollOpen::Busy.
    let db_rb = dir.0.join("rb.sqlite");
    let rb_w = Connection::open(&db_rb)?;
    rb_w.execute_batch("CREATE TABLE t (id INT); BEGIN EXCLUSIVE; INSERT INTO t VALUES (1);")?;
    let mut rb_cur = SqliteRoPollCursor::new();
    match rb_cur.open_if_changed(&db_rb) {
        SqlitePollOpen::Busy => {
            assert!(rb_cur.last_sig(&db_rb).is_none());
        }
        SqlitePollOpen::Opened { conn, .. } => {
            let res: rusqlite::Result<i64> =
                conn.query_row("SELECT COUNT(*) FROM t", [], |r| r.get(0));
            assert!(res.is_err_and(|e| cursors::is_sqlite_busy(&e)));
            assert!(rb_cur.last_sig(&db_rb).is_none());
        }
        SqlitePollOpen::Unchanged | SqlitePollOpen::MissingOrUnsafe => {
            return Err("expected Busy on exclusive lock".into());
        }
    }
    rb_w.execute_batch("COMMIT;")?;
    assert!(matches!(
        rb_cur.open_if_changed(&db_rb),
        SqlitePollOpen::Opened { .. }
    ));
    Ok(())
}

#[test]
fn kimi_zcode_minimax_watchers_extract_3cat_tokens_and_states() -> TestResult {
    let dir = TmpDir::new("stage1a");
    let now = Utc::now();
    let ms = now.timestamp_millis();

    // Kimi Code fixture: session-index-v5.sqlite + presence + wire.jsonl (Shape A + Shape B).
    let kimi_home = dir.0.join("kimi");
    let kimi_db_dir = kimi_home.join("database");
    let kimi_sess = kimi_home.join("sessions").join("wd1").join("session_k1");
    fs::create_dir_all(&kimi_db_dir)?;
    fs::create_dir_all(kimi_sess.join("presence"))?;
    fs::create_dir_all(kimi_sess.join("agents").join("main"))?;
    let kconn = Connection::open(kimi_db_dir.join("session-index-v5.sqlite"))?;
    kconn.execute_batch(
        "CREATE TABLE session_summary (id TEXT, archived INT, parent_id TEXT, cwd TEXT);
         INSERT INTO session_summary VALUES ('k1', 0, 'parent-k', 'C:/ws/demo-kimi');",
    )?;
    drop(kconn);
    fs::write(
        kimi_sess.join("presence").join("4321-uuid.json"),
        serde_json::json!({"pid": 4321, "liveness": "live", "startedAt": ms}).to_string(),
    )?;
    let wire = format!(
        "{}\n{}\n",
        serde_json::json!({"agentId":"main","model":"kimi-k2","time":ms,"type":"usage","usage":{"inputOther":100,"output":40,"inputCacheRead":50,"extraFourthCat":999}}),
        serde_json::json!({"agentId":"main","time":ms,"type":"event","event":{"type":"tool_call","name":"rg","requestId":"r2","model":"kimi-k2","usage":{"inputOther":20,"output":10,"inputCacheRead":5}}})
    );
    fs::write(
        kimi_sess.join("agents").join("main").join("wire.jsonl"),
        wire,
    )?;

    let mut kimi = KimiWatcherState::default();
    let alive: HashSet<u32> = [4321].into_iter().collect();
    let (ks, ke) = kimi.poll(&kimi_home, Some(&alive), now);
    assert_eq!(ks.len(), 1);
    assert_eq!(ks[0].pid, Some(4321));
    assert_eq!(ks[0].workspace_label, "demo-kimi");
    assert_eq!(ks[0].parent_session_id.as_deref(), Some("parent-k"));
    assert_eq!(ke.len(), 2);
    assert_eq!(ke.iter().map(|e| e.usage.input_tokens).sum::<i64>(), 120);
    assert_eq!(ke.iter().map(|e| e.usage.output_tokens).sum::<i64>(), 50);
    assert_eq!(
        ke.iter().map(|e| e.usage.cache_read_tokens).sum::<i64>(),
        55
    );
    assert!(ke.iter().all(|e| e.usage.cache_write_tokens == 0));

    // ZCode fixture: model_usage + tool_usage waiting_approval + session_runtime_presence.
    let zc_home = dir.0.join("zcode");
    fs::create_dir_all(zc_home.join("cli").join("db"))?;
    let zconn = Connection::open(zc_home.join("cli").join("db").join("db.sqlite"))?;
    zconn.execute_batch(&format!(
        "CREATE TABLE model_usage (id TEXT, model_id TEXT, started_at INT, completed_at INT, input_tokens INT, output_tokens INT, cache_read_input_tokens INT, reasoning_tokens INT, logical_request_id TEXT);
         INSERT INTO model_usage VALUES ('m1', 'glm-4.5', {ms}, {ms}, 200, 80, 30, 10, 'lr1');
         CREATE TABLE tool_usage (session_id TEXT, tool_name TEXT, approval_status TEXT, status TEXT, completed_at INT);
         INSERT INTO tool_usage VALUES ('zs1', 'shell', 'pending', 'running', 0);
         CREATE TABLE session_runtime_presence (session_id TEXT, process_id INT);
         INSERT INTO session_runtime_presence VALUES ('zs1', 7777);
         CREATE TABLE session_task_link (parent_session_id TEXT, child_session_id TEXT, role TEXT);
         INSERT INTO session_task_link VALUES ('zp0', 'zs1', 'Coder');
         CREATE TABLE session (id TEXT, parent_id TEXT, directory TEXT, time_updated INT, last_outcome TEXT);
         INSERT INTO session VALUES ('zs1', '', 'C:/ws/zc-app', {ms}, '');"
    ))?;
    drop(zconn);
    let mut zc = ZCodeWatcherState::default();
    let (zs, ze) = zc.poll(&zc_home, now);
    assert_eq!(zs.len(), 1);
    assert_eq!(zs[0].phase, "waiting_approval");
    assert_eq!(zs[0].pid, Some(7777));
    assert_eq!(zs[0].parent_session_id.as_deref(), Some("zp0"));
    assert_eq!(ze.len(), 1);
    assert_eq!(ze[0].usage.input_tokens, 200);
    assert_eq!(ze[0].usage.cache_write_tokens, 0);

    // MiniMax Code fixture: anti-double-count ignores rollup table.
    let mm_home = dir.0.join("minimax");
    fs::create_dir_all(mm_home.join("v2").join("sqlite"))?;
    let mconn = Connection::open(
        mm_home
            .join("v2")
            .join("sqlite")
            .join("runtime-state.sqlite"),
    )?;
    mconn.execute_batch(&format!(
        "CREATE TABLE local_runtime_token_usage (id TEXT, model TEXT, ts INT, input_tokens INT, output_tokens INT, cache_read_tokens INT, reasoning_tokens INT);
         INSERT INTO local_runtime_token_usage VALUES ('u1', 'MiniMax-M2', {ms}, 50, 25, 10, 5);
         CREATE TABLE local_runtime_v2_goal_token_charges (id TEXT, input_tokens INT, output_tokens INT);
         INSERT INTO local_runtime_v2_goal_token_charges VALUES ('g1', 99999, 99999);
         CREATE TABLE agents (agent_name TEXT, pid INT, process_alive INT);
         INSERT INTO agents VALUES ('mavis', 8888, 1);
         CREATE TABLE questionnaire_requests (session_id TEXT, status TEXT, answered_at INT, dismissed_at INT);
         INSERT INTO questionnaire_requests VALUES ('ms1', 'pending', 0, 0);
         CREATE TABLE local_runtime_sessions (session_id TEXT, updated_at_ms INT, agent_name TEXT, status TEXT, archived INT, parent_session_id TEXT, workspace_dir TEXT);
         INSERT INTO local_runtime_sessions VALUES ('ms1', {ms}, 'mavis', 'running', 0, '', 'C:/ws/mm-app');"
    ))?;
    drop(mconn);
    let mut mm = MiniMaxWatcherState::default();
    let (mms, mme) = mm.poll(&mm_home, now);
    assert_eq!(mms.len(), 1);
    assert_eq!(mms[0].phase, "waiting_approval");
    assert_eq!(mms[0].pid, Some(8888));
    assert_eq!(mme.len(), 1);
    assert_eq!(mme[0].usage.input_tokens, 50);
    assert_eq!(mme[0].usage.output_tokens, 25);
    assert_eq!(mme[0].usage.cache_read_tokens, 10);
    Ok(())
}

#[test]
fn dsh_whitelist_3cat_monotonic_watermark_and_regression_reset() -> TestResult {
    let dir = TmpDir::new("dsh");
    let now = Utc::now();
    let ms = now.timestamp_millis();
    let sess_dir = dir
        .0
        .join("storages")
        .join("session_projcache")
        .join("sessions");
    fs::create_dir_all(&sess_dir)?;
    // `.zstd` must be ignored completely.
    fs::write(
        sess_dir.join("session-ignored.jsonl.zstd"),
        [0x28, 0xb5, 0x2f, 0xfd],
    )?;

    let json_path = sess_dir.join("session-u1.json");
    let write_doc = |uncached: i64, out: i64, cr: i64, cw: i64, q_active: bool| -> TestResult {
        let active_items = if q_active {
            vec![serde_json::json!({"id":"q1"})]
        } else {
            vec![]
        };
        let doc = serde_json::json!({
            "identity": {"createdAt": ms, "cwd": "C:/ws/dsh-proj"},
            "rows": {
                "turnBoundary": {"val": {"openTurnStartSeq": 1}},
                "approvalState": {"val": {"turnOpen": true}},
                "userQuestions": {"val": {"questions": {"active": active_items}}},
                "sessionStats": {"val": {"openStep": true, "pendingCalls": 1}},
                "timeContext": {"val": {"lastMessageTime": ms}},
                "workingDirectory": {"val": "C:/ws/dsh-proj"},
                "modelSelection": {"val": {"lastUsed": {"model": "deepseek-v3.2"}}},
                "tokenUsage": {"val": {"totals": {
                    "uncachedInputTokens": uncached,
                    "outputTokens": out,
                    "cacheReadTokens": cr,
                    "cacheWriteTokens": cw
                }}},
                "turnOutline": {"val": "DECOY_OUTLINE_IGNORED"},
                "title": "DECOY_TITLE_IGNORED",
                "systemSections": "DECOY_SYS_IGNORED",
                "todos": ["DECOY_TODO_IGNORED"]
            }
        });
        fs::write(&json_path, doc.to_string())?;
        Ok(())
    };

    let mut dsh = DshWatcherState::default();
    write_doc(100, 40, 20, 777, false)?;
    let (s1, e1) = dsh.poll(&dir.0, now);
    assert_eq!(s1.len(), 1);
    assert_eq!(s1[0].phase, "running");
    assert_eq!(e1.len(), 1);
    assert_eq!(e1[0].usage.input_tokens, 100);
    assert_eq!(e1[0].usage.output_tokens, 40);
    assert_eq!(e1[0].usage.cache_read_tokens, 20);
    assert_eq!(e1[0].usage.cache_write_tokens, 0);

    // Monotonic advance emits ONLY delta.
    write_doc(150, 70, 50, 999, true)?;
    let (s2, e2) = dsh.poll(&dir.0, now + Duration::seconds(1));
    assert_eq!(s2.len(), 1);
    assert_eq!(s2[0].phase, "waiting_approval");
    assert_eq!(e2.len(), 1);
    assert_eq!(e2[0].usage.input_tokens, 50);
    assert_eq!(e2[0].usage.output_tokens, 30);
    assert_eq!(e2[0].usage.cache_read_tokens, 30);
    assert_eq!(e2[0].usage.cache_write_tokens, 0);

    // Counter regression resets baseline with 0 emitted delta (prevents double-count).
    write_doc(10, 5, 2, 111, false)?;
    let (_, e3) = dsh.poll(&dir.0, now + Duration::seconds(2));
    assert!(e3.is_empty());
    write_doc(25, 12, 6, 111, false)?;
    let (_, e4) = dsh.poll(&dir.0, now + Duration::seconds(3));
    assert_eq!(e4.len(), 1);
    assert_eq!(e4[0].usage.input_tokens, 15);
    assert_eq!(e4[0].usage.output_tokens, 7);
    assert_eq!(e4[0].usage.cache_read_tokens, 4);
    Ok(())
}

#[test]
fn stage1b_qwen_gemini_copilot_and_throttled_cline_roo() -> TestResult {
    let dir = TmpDir::new("stage1b");
    let now = Utc::now();
    let ms = now.timestamp_millis();

    // Qwen Code defensive JSONL.
    let qwen_chats = dir.0.join("qwen").join("projects").join("p1").join("chats");
    fs::create_dir_all(&qwen_chats)?;
    fs::write(
        qwen_chats.join("qs1.jsonl"),
        format!(
            "{}\n",
            serde_json::json!({"type":"PreToolUse","timestamp":ms,"model":"qwen3-coder","usage":{"input_tokens":30,"output_tokens":12,"cache_read_input_tokens":8}})
        ),
    )?;
    let mut qw = QwenWatcherState::default();
    let (qs, qe) = qw.poll(&dir.0.join("qwen"), now);
    assert_eq!(qs.len(), 1);
    assert_eq!(qe.len(), 1);

    // Gemini CLI skips `antigravity` directory.
    let gm_home = dir.0.join("gemini");
    let gm_chats = gm_home.join("tmp").join("hash1").join("chats");
    let agy_chats = gm_home.join("tmp").join("antigravity").join("chats");
    fs::create_dir_all(&gm_chats)?;
    fs::create_dir_all(&agy_chats)?;
    fs::write(
        gm_chats.join("g1.json"),
        serde_json::json!({"lastUpdated":ms,"messages":[{"timestamp":ms,"model":"gemini-2.5-pro","tokens":{"input":44,"output":11,"cached":22}}]}).to_string(),
    )?;
    fs::write(
        agy_chats.join("skip.json"),
        serde_json::json!({"lastUpdated":ms,"messages":[{"timestamp":ms,"tokens":{"input":999,"output":999,"cached":999}}]}).to_string(),
    )?;
    let mut gm = GeminiWatcherState::default();
    let (gs, ge) = gm.poll(&gm_home, now);
    assert_eq!(gs.len(), 1);
    assert_eq!(ge.len(), 1);
    assert_eq!(ge[0].usage.input_tokens, 44);

    // Copilot CLI events.jsonl + optional session-store.db.
    let cp_home = dir.0.join("copilot");
    let cp_sess = cp_home.join("session-state").join("cs1");
    fs::create_dir_all(&cp_sess)?;
    fs::write(
        cp_sess.join("events.jsonl"),
        format!(
            "{}\n",
            serde_json::json!({"type":"assistant.turn_start","timestamp":ms,"data":{"model":"gpt-5","usage":{"inputTokens":60,"outputTokens":20,"cacheReadTokens":15}}})
        ),
    )?;
    let mut cp = CopilotWatcherState::default();
    let (cps, cpe) = cp.poll(&cp_home, now);
    assert_eq!(cps.len(), 1);
    assert_eq!(cpe.len(), 1);

    // Cline & Roo Code process-free >= 10s throttle + ask -> waiting_approval.
    let cline_task = dir.0.join("cline").join("tasks").join("t1");
    fs::create_dir_all(&cline_task)?;
    let ui_path = cline_task.join("ui_messages.json");
    let make_ui = |ts_ms: i64, ask: &str| {
        serde_json::json!([
            {"ts": ts_ms, "say": "api_req_started", "text": serde_json::json!({"tokensIn":80,"tokensOut":20,"cacheReads":10,"cacheWrites":555}).to_string()},
            {"ts": ts_ms, "type": "ask", "ask": ask}
        ])
        .to_string()
    };
    fs::write(&ui_path, make_ui(ms, "command"))?;
    let mut cline = VscodeExtTaskWatcher::cline();
    let (cs1, ce1) = cline.poll(&dir.0.join("cline"), now);
    assert_eq!(cs1.len(), 1);
    assert_eq!(cs1[0].phase, "waiting_approval");
    assert_eq!(ce1.len(), 1);
    assert_eq!(ce1[0].usage.cache_write_tokens, 0);

    // Update file within 10s -> throttled (no new token event emitted, cached session kept).
    fs::write(&ui_path, make_ui(ms + 5000, "tool"))?;
    let (cs2, ce2) = cline.poll(&dir.0.join("cline"), now + Duration::seconds(5));
    assert_eq!(cs2.len(), 1);
    assert!(ce2.is_empty());

    // After >= 10s -> re-reads and emits new token event.
    let (cs3, ce3) = cline.poll(&dir.0.join("cline"), now + Duration::seconds(11));
    assert_eq!(cs3.len(), 1);
    assert_eq!(ce3.len(), 1);
    Ok(())
}

#[test]
fn zcode_and_minimax_expire_cached_sessions_past_ttl_when_db_unchanged_or_busy() -> TestResult {
    let dir = TmpDir::new("ttl-cache");
    let now = Utc::now();
    let ms = now.timestamp_millis();

    let zhome = dir.0.join("zcode");
    let zdb = zhome.join("cli").join("db").join("db.sqlite");
    fs::create_dir_all(zdb.parent().ok_or("z parent")?)?;
    let zconn = Connection::open(&zdb)?;
    zconn.execute_batch(&format!(
        "CREATE TABLE session (id TEXT, parent_id TEXT, directory TEXT, time_updated INT, last_outcome TEXT);
         CREATE TABLE session_runtime_presence (session_id TEXT, process_id INT);
         INSERT INTO session VALUES ('z-run', NULL, 'C:/ws/a', {ms}, 'working');
         INSERT INTO session VALUES ('z-done', NULL, 'C:/ws/b', {ms}, 'completed');
         INSERT INTO session_runtime_presence VALUES ('z-run', 4242);"
    ))?;
    drop(zconn);

    let mhome = dir.0.join("minimax");
    let mdb = mhome.join("v2").join("sqlite").join("runtime-state.sqlite");
    fs::create_dir_all(mdb.parent().ok_or("m parent")?)?;
    let mconn = Connection::open(&mdb)?;
    mconn.execute_batch(&format!(
        "CREATE TABLE local_runtime_sessions (session_id TEXT, updated_at_ms INT, agent_name TEXT, status TEXT, archived INT, parent_session_id TEXT, workspace_dir TEXT);
         INSERT INTO local_runtime_sessions VALUES ('m-run', {ms}, 'm', 'running', 0, NULL, 'C:/ws/a');
         INSERT INTO local_runtime_sessions VALUES ('m-done', {ms}, 'm', 'completed', 0, NULL, 'C:/ws/b');"
    ))?;
    drop(mconn);

    let mut zw = ZCodeWatcherState::default();
    let mut mw = MiniMaxWatcherState::default();
    assert_eq!(zw.poll(&zhome, now).0.len(), 2);
    assert_eq!(mw.poll(&mhome, now).0.len(), 2);

    // Unchanged DB past completed TTL (15s) keeps only running session.
    let (zs1, _) = zw.poll(&zhome, now + Duration::seconds(20));
    let (ms1, _) = mw.poll(&mhome, now + Duration::seconds(20));
    assert_eq!(
        zs1.iter().map(|s| s.phase.as_str()).collect::<Vec<_>>(),
        vec!["running"]
    );
    assert_eq!(
        ms1.iter().map(|s| s.phase.as_str()).collect::<Vec<_>>(),
        vec!["running"]
    );

    // Unchanged DB past active lookback TTL (180s) drops all cached sessions.
    assert!(zw.poll(&zhome, now + Duration::seconds(200)).0.is_empty());
    assert!(mw.poll(&mhome, now + Duration::seconds(200)).0.is_empty());

    // Exclusive lock (Busy) also respects TTL expiration.
    let zlock = Connection::open(&zdb)?;
    zlock.execute_batch("BEGIN EXCLUSIVE; UPDATE session SET time_updated = time_updated;")?;
    let mlock = Connection::open(&mdb)?;
    mlock.execute_batch(
        "BEGIN EXCLUSIVE; UPDATE local_runtime_sessions SET updated_at_ms = updated_at_ms;",
    )?;
    assert!(zw.poll(&zhome, now + Duration::seconds(205)).0.is_empty());
    assert!(mw.poll(&mhome, now + Duration::seconds(205)).0.is_empty());
    let _ = zlock.execute_batch("ROLLBACK;");
    let _ = mlock.execute_batch("ROLLBACK;");
    Ok(())
}

#[test]
fn copilot_store_db_skips_null_unparseable_and_stale_updated_at() -> TestResult {
    let dir = TmpDir::new("cp-ts");
    let now = Utc::now();
    let cp_home = dir.0.join("copilot");
    fs::create_dir_all(&cp_home)?;
    let db = cp_home.join("session-store.db");
    let conn = Connection::open(&db)?;
    let stale_rfc = (now - Duration::seconds(600)).to_rfc3339();
    let fresh_rfc = (now - Duration::seconds(10)).to_rfc3339();
    conn.execute_batch("CREATE TABLE sessions (id TEXT, updated_at);")?;
    conn.execute("INSERT INTO sessions VALUES ('s-null', NULL)", [])?;
    conn.execute("INSERT INTO sessions VALUES ('s-bad', 'not-a-ts')", [])?;
    conn.execute("INSERT INTO sessions VALUES ('s-stale', ?1)", [&stale_rfc])?;
    conn.execute("INSERT INTO sessions VALUES ('s-fresh', ?1)", [&fresh_rfc])?;
    drop(conn);

    let mut cp = CopilotWatcherState::default();
    let (sessions, _) = cp.poll(&cp_home, now);
    assert_eq!(sessions.len(), 1);
    assert_eq!(sessions[0].session_key, "log:copilot_cli:s-fresh");
    Ok(())
}
