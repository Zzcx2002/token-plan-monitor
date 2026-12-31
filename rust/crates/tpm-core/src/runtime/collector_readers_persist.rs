#![forbid(unsafe_code)]

//! Cursor merging/atomic persistence and O(N) cancel-aware event deduplication
//! extracted from `collector_readers.rs` to keep both files well under 600 LOC.

use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::Path;

use crate::atomic_io::{atomic_write_bytes, is_unsafe_path};
use crate::metered::readers::hermes_reader::HermesSqliteTokenReader;
use crate::metered::readers::jsonl_reader::{JsonlLogReader, MAX_TRACKED_CURSORS};
use crate::metered::readers::sqlite_reader::SqliteSessionTokenReader;
use crate::schema::metered::JsonlCursorEntry;
use crate::schema::metered_ledger::MeteredLedgerEvent;
use serde_json::{Map, Value};

use crate::runtime::log_err_display;

pub(super) fn poll_dsh_and_watchers(
    dsh_hydrated: &mut bool,
    cur_watermarks: &BTreeMap<String, Value>,
    roots: &crate::agent::log_watchers::LogWatcherRoots,
    log_watchers: &mut crate::agent::log_watchers::LogWatcherState,
    enabled_agents: &[String],
    now: chrono::DateTime<chrono::Utc>,
) -> (
    Vec<MeteredLedgerEvent>,
    bool,
    Option<BTreeMap<String, Value>>,
) {
    if !*dsh_hydrated {
        log_watchers.load_dsh_watermarks_map(cur_watermarks);
        *dsh_hydrated = true;
    }
    let lw_out = log_watchers.poll(roots, enabled_agents, None, now);
    let new_wm = log_watchers.dump_dsh_watermarks();
    let changed = &new_wm != cur_watermarks;
    (lw_out.token_events, changed, changed.then_some(new_wm))
}

#[inline(never)]
pub(super) fn load_cursors_from_disk(
    cursor_path: &Path,
    jsonl: &mut JsonlLogReader,
    sqlite: &mut SqliteSessionTokenReader,
    hermes: &mut HermesSqliteTokenReader,
    dsh_watermarks: &mut BTreeMap<String, Value>,
    extra_top: &mut Map<String, Value>,
) -> bool {
    if is_unsafe_path(cursor_path) {
        return true;
    }
    let bytes = match fs::read(cursor_path) {
        Ok(b) => b,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return true,
        Err(_) => {
            // Transient IO/lock error: keep `loaded = false` so next cycle retries.
            return false;
        }
    };
    let Ok(raw_val) = serde_json::from_slice::<Value>(&bytes) else {
        return true;
    };
    let Some(obj) = raw_val.as_object() else {
        return true;
    };
    if let Some(entries_val) = obj.get("cursors").and_then(Value::as_object) {
        let mut parsed: BTreeMap<String, JsonlCursorEntry> = BTreeMap::new();
        for (k, v) in entries_val {
            if let Ok(e) = serde_json::from_value::<JsonlCursorEntry>(v.clone()) {
                parsed.insert(k.clone(), e);
            }
        }
        jsonl.load_cursors(&parsed);
    }
    if let Some(sq) = obj.get("sqlite_cursors") {
        sqlite.load_cursors(sq);
    }
    if let Some(hm) = obj.get("hermes_cursors") {
        hermes.load_cursors(hm);
    }
    if let Some(dw) = obj.get("dsh_watermarks").and_then(Value::as_object) {
        for (k, v) in dw {
            if v.is_object() {
                dsh_watermarks.insert(k.clone(), v.clone());
            }
        }
    }
    for (k, v) in obj {
        if !matches!(
            k.as_str(),
            "v" | "cursors" | "sqlite_cursors" | "hermes_cursors" | "dsh_watermarks"
        ) {
            extra_top.insert(k.clone(), v.clone());
        }
    }
    true
}

#[inline(never)]
pub(super) fn save_cursors_merged(
    cursor_path: &Path,
    extra_top: &Map<String, Value>,
    jsonl: &JsonlLogReader,
    sqlite: &SqliteSessionTokenReader,
    hermes: &HermesSqliteTokenReader,
    dsh_watermarks: &BTreeMap<String, Value>,
) -> bool {
    if is_unsafe_path(cursor_path) {
        return false;
    }
    let disk_val = fs::read(cursor_path)
        .ok()
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok());
    let disk_obj = disk_val.as_ref().and_then(Value::as_object);

    let mut merged_jsonl: BTreeMap<String, JsonlCursorEntry> = jsonl.dump_cursors();
    if let Some(disk_cursors) = disk_obj
        .and_then(|o| o.get("cursors"))
        .and_then(Value::as_object)
    {
        for (k, v) in disk_cursors {
            if !merged_jsonl.contains_key(k) {
                if let Ok(entry) = serde_json::from_value::<JsonlCursorEntry>(v.clone()) {
                    merged_jsonl.insert(k.clone(), entry);
                }
            }
        }
    }
    let mut ranked: Vec<(String, JsonlCursorEntry)> = merged_jsonl.into_iter().collect();
    crate::small_sort::sort_by(&mut ranked, |a, b| {
        b.1.mtime_ns.cmp(&a.1.mtime_ns).then_with(|| a.0.cmp(&b.0))
    });
    ranked.truncate(MAX_TRACKED_CURSORS);
    let mut cursors_obj = Map::new();
    for (k, e) in ranked {
        if let Ok(v) = serde_json::to_value(&e) {
            cursors_obj.insert(k, v);
        }
    }
    let mut root = extra_top.clone();
    root.insert("v".to_string(), Value::from(1u32));
    root.insert("cursors".to_string(), Value::Object(cursors_obj));
    if let Some(m) = merge_cursor_maps(
        sqlite.dump_cursors(),
        disk_obj.and_then(|o| o.get("sqlite_cursors")),
    ) {
        root.insert("sqlite_cursors".to_string(), Value::Object(m));
    }
    if let Some(m) = merge_cursor_maps(
        hermes.dump_cursors(),
        disk_obj.and_then(|o| o.get("hermes_cursors")),
    ) {
        root.insert("hermes_cursors".to_string(), Value::Object(m));
    }
    if let Some(m) = merge_cursor_maps(
        dsh_watermarks.clone(),
        disk_obj.and_then(|o| o.get("dsh_watermarks")),
    ) {
        root.insert("dsh_watermarks".to_string(), Value::Object(m));
    }
    let bytes = match serde_json::to_vec(&Value::Object(root)) {
        Ok(b) => b,
        Err(err) => {
            log_err_display("collector_readers", "cursor serialize failed", &err);
            return false;
        }
    };
    if let Some(parent) = cursor_path.parent() {
        if let Err(err) = fs::create_dir_all(parent) {
            log_err_display("collector_readers", "cursor mkdir failed", &err);
            return false;
        }
    }
    match atomic_write_bytes(cursor_path, &bytes, false) {
        Ok(()) => true,
        Err(err) => {
            log_err_display("collector_readers", "cursor write failed", &err);
            false
        }
    }
}

fn merge_cursor_maps(
    current: BTreeMap<String, Value>,
    disk: Option<&Value>,
) -> Option<Map<String, Value>> {
    let mut merged = Map::new();
    if let Some(obj) = disk.and_then(Value::as_object) {
        for (k, v) in obj {
            if v.is_object() {
                merged.insert(k.clone(), v.clone());
            }
        }
    }
    for (k, v) in current {
        if v.is_object() {
            merged.insert(k, v);
        }
    }
    (!merged.is_empty()).then_some(merged)
}

#[inline(never)]
pub(super) fn dedup_events_by_rank_with_cancel(
    events: Vec<MeteredLedgerEvent>,
    is_cancelled: &dyn Fn() -> bool,
) -> Option<Vec<MeteredLedgerEvent>> {
    let mut out: Vec<MeteredLedgerEvent> = Vec::with_capacity(events.len());
    let mut index_by_id: HashMap<String, usize> = HashMap::with_capacity(events.len());
    for (idx, ev) in events.into_iter().enumerate() {
        if (idx & 0xFF) == 0 && is_cancelled() {
            return None;
        }
        if let Some(&pos) = index_by_id.get(&ev.id) {
            if event_dedup_rank(&ev) > event_dedup_rank(&out[pos]) {
                out[pos] = ev;
            }
        } else {
            index_by_id.insert(ev.id.clone(), out.len());
            out.push(ev);
        }
    }
    Some(out)
}

fn event_dedup_rank(ev: &MeteredLedgerEvent) -> (i64, i64, i64) {
    let source_rank = if ev.source == "local_proxy" { 1 } else { 0 };
    let u = &ev.usage;
    let reas_extra = match u.reasoning_included_in_output {
        Some(true) => (u.reasoning_tokens - u.output_tokens).max(0),
        Some(false) => u.reasoning_tokens,
        None => {
            if u.reasoning_tokens > u.output_tokens {
                u.reasoning_tokens
            } else {
                0
            }
        }
    };
    let total =
        u.input_tokens + u.output_tokens + u.cache_read_tokens + u.cache_write_tokens + reas_extra;
    (source_rank, u.output_tokens, total)
}

#[cfg(test)]
#[allow(clippy::expect_used)]
mod tests {
    use super::*;
    use crate::agent::log_watchers::{LogWatcherRoots, LogWatcherState};
    use crate::ledger::MeteredLedger;
    use crate::runtime::collector_readers::{LocalLogReaderState, LocalLogRoots};
    use crate::schema::metered::MeteredLogReaderConfig;

    fn write_dsh_doc(dsh_home: &Path, uncached: i64, out: i64, cr: i64) -> std::io::Result<()> {
        let dir = dsh_home
            .join("storages")
            .join("session_projcache")
            .join("sessions");
        fs::create_dir_all(&dir)?;
        let doc = serde_json::json!({
            "identity": {"createdAt": chrono::Utc::now().timestamp_millis()},
            "rows": {
                "timeContext": {"val": {"lastMessageTime": chrono::Utc::now().timestamp_millis()}},
                "modelSelection": {"val": {"lastUsed": {"model": "deepseek-v3.2"}}},
                "tokenUsage": {"val": {"totals": {
                    "uncachedInputTokens": uncached,
                    "outputTokens": out,
                    "cacheReadTokens": cr,
                    "cacheWriteTokens": 0
                }}}
            }
        });
        fs::write(dir.join("session-cold-1.json"), doc.to_string())
    }

    #[test]
    fn dsh_cold_restart_restores_watermarks_from_log_cursors_with_zero_inflation() {
        let tmp =
            std::env::temp_dir().join(format!("tpm-dsh-cr-{}", uuid::Uuid::new_v4().simple()));
        let data = tmp.join("data");
        let dsh_home = tmp.join("dsh");
        fs::create_dir_all(&data).expect("mkdir data");
        let ledger_path = data.join("ledger.sqlite3");
        let mut ledger = MeteredLedger::open(&ledger_path).expect("open ledger");
        let cfg = MeteredLogReaderConfig {
            enabled: true,
            ..Default::default()
        };
        let empty_roots = LocalLogRoots::default();
        let lw_roots = LogWatcherRoots {
            dsh_home: Some(dsh_home.clone()),
            ..Default::default()
        };
        let now = chrono::Utc::now();
        let enabled = vec!["dsh".to_string()];

        let sum_tokens = |p: &Path| -> (i64, i64, i64) {
            let conn = rusqlite::Connection::open(p).expect("open ro");
            conn.query_row(
                "SELECT COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0), COALESCE(SUM(cache_read_tokens),0) FROM events",
                [],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .expect("sum")
        };

        let mut reader = LocalLogReaderState::new(&data);
        let mut lw = LogWatcherState::new();
        write_dsh_doc(&dsh_home, 100, 50, 10).expect("write t1");
        reader.poll_log_watchers_into_pending(&lw_roots, &mut lw, &enabled, now);
        let o1 = reader.poll_with_roots(&data, &cfg, &empty_roots, &mut ledger, &[], now);
        assert!(o1.cursors_saved);
        assert_eq!(sum_tokens(&ledger_path), (100, 50, 10));

        write_dsh_doc(&dsh_home, 250, 120, 30).expect("write t2");
        reader.poll_log_watchers_into_pending(
            &lw_roots,
            &mut lw,
            &enabled,
            now + chrono::Duration::seconds(2),
        );
        let o2 = reader.poll_with_roots(
            &data,
            &cfg,
            &empty_roots,
            &mut ledger,
            &[],
            now + chrono::Duration::seconds(2),
        );
        assert!(o2.cursors_saved);
        assert_eq!(sum_tokens(&ledger_path), (250, 120, 30));
        drop(reader);
        drop(lw);

        // Cold restart: fresh LocalLogReaderState + fresh LogWatcherState from disk.
        let mut reader2 = LocalLogReaderState::new(&data);
        let mut lw2 = LogWatcherState::new();
        reader2.poll_log_watchers_into_pending(
            &lw_roots,
            &mut lw2,
            &enabled,
            now + chrono::Duration::seconds(4),
        );
        let o3 = reader2.poll_with_roots(
            &data,
            &cfg,
            &empty_roots,
            &mut ledger,
            &[],
            now + chrono::Duration::seconds(4),
        );
        assert_eq!(o3.events_written, 0);
        assert_eq!(sum_tokens(&ledger_path), (250, 120, 30));

        // New Turn 3 after cold restart emits strictly delta (50, 20, 10).
        write_dsh_doc(&dsh_home, 300, 140, 40).expect("write t3");
        reader2.poll_log_watchers_into_pending(
            &lw_roots,
            &mut lw2,
            &enabled,
            now + chrono::Duration::seconds(6),
        );
        let o4 = reader2.poll_with_roots(
            &data,
            &cfg,
            &empty_roots,
            &mut ledger,
            &[],
            now + chrono::Duration::seconds(6),
        );
        assert_eq!(o4.events_written, 1);
        assert_eq!(sum_tokens(&ledger_path), (300, 140, 40));
        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn log_watchers_respects_enabled_agents_exclusion() {
        let tmp = std::env::temp_dir().join(format!("tpm-lw-en-{}", uuid::Uuid::new_v4().simple()));
        let dsh_home = tmp.join("dsh");
        write_dsh_doc(&dsh_home, 100, 50, 10).expect("write dsh");
        let roots = LogWatcherRoots {
            dsh_home: Some(dsh_home),
            ..Default::default()
        };
        let mut lw = LogWatcherState::new();
        let out = lw.poll(
            &roots,
            &["claude_code".to_string()],
            None,
            chrono::Utc::now(),
        );
        assert!(out.sessions.is_empty());
        assert!(out.token_events.is_empty());
        let _ = fs::remove_dir_all(&tmp);
    }
}
