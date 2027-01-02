#![forbid(unsafe_code)]

//! Suite 2 reader runners: 4 JSONL readers + 3 strictly read-only SQLite readers.

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{Duration, UNIX_EPOCH};

use chrono::{DateTime, Utc};
use rusqlite::Connection;
use serde_json::{json, Map, Value};
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::metered::pricing::PriceRule;
use tpm_core::metered::readers::hermes_reader::HermesSqliteTokenReader;
use tpm_core::metered::readers::jsonl_parsers::{
    parse_antigravity_line, parse_claude_line, parse_codex_line_with_state, parse_openclaw_line,
};
use tpm_core::metered::readers::jsonl_reader::{JsonlLogKind, JsonlLogReader};
use tpm_core::metered::readers::sqlite_reader::{SqliteAgentKind, SqliteSessionTokenReader};
use tpm_core::metered::readers::{companion_sqlite_path, OrcaHintIndex};
use tpm_core::schema::metered::ModelPriceRule;
use tpm_core::schema::metered_ledger::MeteredLedgerEvent;

fn parse_utc(raw: &str) -> CoreResult<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(raw)
        .map(|d| d.with_timezone(&Utc))
        .map_err(|e| CoreError::Validation(format!("invalid RFC3339 timestamp {raw}: {e}")))
}

fn req_str<'a>(obj: &'a Map<String, Value>, key: &str) -> CoreResult<&'a str> {
    obj.get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| CoreError::Validation(format!("missing string field '{key}'")))
}

fn opt_str<'a>(obj: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    obj.get(key).and_then(Value::as_str)
}

fn events_json(events: &[MeteredLedgerEvent]) -> CoreResult<Value> {
    serde_json::to_value(events).map_err(CoreError::from)
}

fn parse_overrides(input: &Map<String, Value>) -> CoreResult<Vec<PriceRule>> {
    let Some(arr) = input.get("overrides").and_then(Value::as_array) else {
        return Ok(Vec::new());
    };
    let mut out = Vec::with_capacity(arr.len());
    for item in arr {
        let schema_rule: ModelPriceRule = serde_json::from_value(item.clone())?;
        out.push(PriceRule::from_schema(&schema_rule)?);
    }
    Ok(out)
}

fn make_temp_dir(tag: &str) -> CoreResult<PathBuf> {
    let dir = std::env::temp_dir().join(format!(
        "tpm-oracle-s2-{tag}-{}",
        uuid::Uuid::new_v4().simple()
    ));
    fs::create_dir_all(&dir)?;
    Ok(dir)
}

fn set_mtime_secs(path: &Path, secs: u64) -> CoreResult<()> {
    let file = OpenOptions::new().write(true).open(path)?;
    file.set_modified(UNIX_EPOCH + Duration::from_secs(secs))?;
    Ok(())
}

fn build_orca_index(step: &Map<String, Value>) -> Option<OrcaHintIndex> {
    let has_any = step.contains_key("orca_native_ids")
        || step.contains_key("orca_workspace_roots")
        || step.contains_key("orca_user_data_dir");
    if !has_any {
        return None;
    }
    let user_dir = opt_str(step, "orca_user_data_dir").map(PathBuf::from);
    let ws_roots: Vec<PathBuf> = step
        .get("orca_workspace_roots")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_str)
                .map(PathBuf::from)
                .collect()
        })
        .unwrap_or_default();
    let native_entries: Vec<(String, String, String)> = step
        .get("orca_native_ids")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_array)
                .filter(|t| t.len() == 3)
                .filter_map(|t| {
                    Some((
                        t[0].as_str()?.to_string(),
                        t[1].as_str()?.to_string(),
                        t[2].as_str()?.to_string(),
                    ))
                })
                .collect()
        })
        .unwrap_or_default();
    Some(OrcaHintIndex::new(
        user_dir.as_deref(),
        &ws_roots,
        &native_entries,
    ))
}

pub fn run_jsonl_lines(input: &Map<String, Value>, kind: JsonlLogKind) -> CoreResult<Value> {
    let lines = input
        .get("lines")
        .and_then(Value::as_array)
        .ok_or_else(|| CoreError::Validation("missing 'lines' array".to_string()))?;
    let fallback_ts = parse_utc(req_str(input, "fallback_ts")?)?;
    let host = opt_str(input, "host");
    let overrides = parse_overrides(input)?;
    let mut events = Vec::new();
    for item in lines {
        let Some(line) = item.as_str() else {
            continue;
        };
        let ev = match kind {
            JsonlLogKind::Claude => parse_claude_line(
                line,
                opt_str(input, "file_name").unwrap_or("session.jsonl"),
                &overrides,
                fallback_ts,
                host,
            ),
            JsonlLogKind::Antigravity => {
                let raw_path = opt_str(input, "path_display").unwrap_or("transcript.jsonl");
                let canonical_path = raw_path
                    .split(['/', '\\'])
                    .filter(|seg| !seg.is_empty())
                    .collect::<Vec<_>>()
                    .join("\\");
                parse_antigravity_line(
                    line,
                    &canonical_path,
                    opt_str(input, "conv_id").unwrap_or("conv-1"),
                    &overrides,
                    fallback_ts,
                    host,
                )
            }
            JsonlLogKind::OpenClaw => parse_openclaw_line(
                line,
                opt_str(input, "file_name").unwrap_or("session.jsonl"),
                &overrides,
                fallback_ts,
                host,
            ),
            JsonlLogKind::Codex => None,
        };
        if let Some(e) = ev {
            events.push(e);
        }
    }
    Ok(json!({ "events": events_json(&events)? }))
}

pub fn run_jsonl_codex(input: &Map<String, Value>) -> CoreResult<Value> {
    let lines = input
        .get("lines")
        .and_then(Value::as_array)
        .ok_or_else(|| CoreError::Validation("missing 'lines' array".to_string()))?;
    let file_name = opt_str(input, "file_name").unwrap_or("rollout.jsonl");
    let fallback_ts = parse_utc(req_str(input, "fallback_ts")?)?;
    let host = opt_str(input, "host");
    let overrides = parse_overrides(input)?;
    let mut model = String::new();
    let mut last_total: i64 = -1;
    let mut events = Vec::new();
    for item in lines {
        let Some(line) = item.as_str() else {
            continue;
        };
        let (ev, next_model, next_total) = parse_codex_line_with_state(
            line,
            file_name,
            &overrides,
            &model,
            last_total,
            fallback_ts,
            host,
        );
        model = next_model;
        last_total = next_total;
        if let Some(e) = ev {
            events.push(e);
        }
    }
    Ok(json!({
        "events": events_json(&events)?,
        "final_model": model,
        "final_total_tokens": last_total,
    }))
}

pub fn run_jsonl_incremental(input: &Map<String, Value>) -> CoreResult<Value> {
    let kind = match req_str(input, "kind")? {
        "claude" => JsonlLogKind::Claude,
        "codex" => JsonlLogKind::Codex,
        "antigravity" => JsonlLogKind::Antigravity,
        "openclaw" => JsonlLogKind::OpenClaw,
        other => {
            return Err(CoreError::Validation(format!(
                "unknown jsonl kind: {other}"
            )))
        }
    };
    let rel_path = req_str(input, "rel_path")?;
    let initial = req_str(input, "initial_content")?;
    let append = opt_str(input, "append_content");
    let root_is_orca = input
        .get("root_is_orca")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let overrides = parse_overrides(input)?;

    let dir = make_temp_dir("jsonl")?;
    let file_path = dir.join(rel_path);
    if let Some(parent) = file_path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(&file_path, initial.as_bytes())?;
    set_mtime_secs(&file_path, 1_797_940_000)?;

    let mut reader = JsonlLogReader::new();
    let (poll1, _) = reader.scan_root(&dir, kind, &overrides, None, root_is_orca);

    if let Some(extra) = append {
        let mut handle = OpenOptions::new().append(true).open(&file_path)?;
        handle.write_all(extra.as_bytes())?;
        handle.flush()?;
        drop(handle);
        set_mtime_secs(&file_path, 1_797_940_020)?;
    }

    let (poll2, _) = reader.scan_root(&dir, kind, &overrides, None, root_is_orca);
    let cursor_offset = reader.get_cursor(&file_path).map(|c| c.offset).unwrap_or(0);
    let _ = fs::remove_dir_all(&dir);

    Ok(json!({
        "poll1_events": events_json(&poll1)?,
        "poll2_events": events_json(&poll2)?,
        "cursor_offset": cursor_offset,
    }))
}

pub fn run_sqlite_session_poll(input: &Map<String, Value>) -> CoreResult<Value> {
    let kind = match req_str(input, "kind")? {
        "mimo_code" => SqliteAgentKind::MimoCode,
        "opencode" => SqliteAgentKind::OpenCode,
        other => {
            return Err(CoreError::Validation(format!(
                "unknown sqlite kind: {other}"
            )))
        }
    };
    let db_name = opt_str(input, "db_name").unwrap_or("opencode.db");
    let init_sql = req_str(input, "init_sql")?;
    let steps = input
        .get("steps")
        .and_then(Value::as_array)
        .ok_or_else(|| CoreError::Validation("missing 'steps' array".to_string()))?;
    let overrides = parse_overrides(input)?;

    let dir = make_temp_dir("sqlite")?;
    let db_path = dir.join(db_name);
    {
        let conn = Connection::open(&db_path)?;
        conn.execute_batch(init_sql)?;
    }
    set_mtime_secs(&db_path, 1_797_940_000)?;

    let wal = companion_sqlite_path(&db_path, "-wal");
    let shm = companion_sqlite_path(&db_path, "-shm");
    let mut reader = SqliteSessionTokenReader::new();
    let mut polls = Vec::new();
    let mut sidecar_absent = true;

    for (idx, step_val) in steps.iter().enumerate() {
        let step = step_val
            .as_object()
            .ok_or_else(|| CoreError::Validation("step must be object".to_string()))?;
        if let Some(upd_sql) = opt_str(step, "update_sql") {
            let conn = Connection::open(&db_path)?;
            conn.execute_batch(upd_sql)?;
            drop(conn);
            set_mtime_secs(&db_path, 1_797_940_010 + (idx as u64) * 10)?;
        }
        let root_is_orca = step
            .get("root_is_orca")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let orca_idx = build_orca_index(step);
        let (evs, dirty) =
            reader.poll_db(&db_path, kind, &overrides, orca_idx.as_ref(), root_is_orca);
        if wal.exists() || shm.exists() {
            sidecar_absent = false;
        }
        let cur = reader.get_cursor(&db_path);
        polls.push(json!({
            "events": events_json(&evs)?,
            "dirty": dirty,
            "pending_ids": cur.map(|c| c.pending_ids.clone()).unwrap_or_default(),
            "last_id": cur.map(|c| c.last_id.clone()).unwrap_or_default(),
        }));
    }

    let _ = fs::remove_dir_all(&dir);
    Ok(json!({
        "polls": polls,
        "sidecar_files_absent": sidecar_absent,
    }))
}

pub fn run_hermes_sqlite_poll(input: &Map<String, Value>) -> CoreResult<Value> {
    let init_sql = req_str(input, "init_sql")?;
    let steps = input
        .get("steps")
        .and_then(Value::as_array)
        .ok_or_else(|| CoreError::Validation("missing 'steps' array".to_string()))?;
    let overrides = parse_overrides(input)?;

    let dir = make_temp_dir("hermes")?;
    let db_path = dir.join("state.db");
    {
        let conn = Connection::open(&db_path)?;
        conn.execute_batch(init_sql)?;
    }
    set_mtime_secs(&db_path, 1_797_940_000)?;

    let wal = companion_sqlite_path(&db_path, "-wal");
    let shm = companion_sqlite_path(&db_path, "-shm");
    let mut reader = HermesSqliteTokenReader::new();
    let mut polls = Vec::new();
    let mut sidecar_absent = true;

    for (idx, step_val) in steps.iter().enumerate() {
        let step = step_val
            .as_object()
            .ok_or_else(|| CoreError::Validation("step must be object".to_string()))?;
        if let Some(upd_sql) = opt_str(step, "update_sql") {
            let conn = Connection::open(&db_path)?;
            conn.execute_batch(upd_sql)?;
            drop(conn);
            set_mtime_secs(&db_path, 1_797_940_010 + (idx as u64) * 10)?;
        }
        let now_utc = parse_utc(req_str(step, "now_utc")?)?;
        let root_is_orca = step
            .get("root_is_orca")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let ports: Vec<u16> = step
            .get("local_proxy_ports")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(Value::as_u64)
                    .filter_map(|p| u16::try_from(p).ok())
                    .collect()
            })
            .unwrap_or_default();
        let orca_idx = build_orca_index(step);
        let (evs, dirty) = reader.poll_db(
            &db_path,
            &overrides,
            orca_idx.as_ref(),
            root_is_orca,
            &ports,
            now_utc,
        );
        if wal.exists() || shm.exists() {
            sidecar_absent = false;
        }
        let wm_count = reader
            .get_cursor(&db_path)
            .map(|c| c.watermarks.len())
            .unwrap_or(0);
        polls.push(json!({
            "events": events_json(&evs)?,
            "dirty": dirty,
            "watermark_count": wm_count,
        }));
    }

    let _ = fs::remove_dir_all(&dir);
    Ok(json!({
        "polls": polls,
        "sidecar_files_absent": sidecar_absent,
    }))
}
