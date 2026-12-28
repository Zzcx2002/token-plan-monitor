#![forbid(unsafe_code)]

//! Cursor merging/atomic persistence and O(N) cancel-aware event deduplication
//! extracted from `collector_readers.rs` to keep both files well under 600 LOC.

use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::Path;

use serde_json::{Map, Value};
use tpm_core::atomic_io::{atomic_write_bytes, is_unsafe_path};
use tpm_core::metered::readers::hermes_reader::HermesSqliteTokenReader;
use tpm_core::metered::readers::jsonl_reader::{JsonlLogReader, MAX_TRACKED_CURSORS};
use tpm_core::metered::readers::sqlite_reader::SqliteSessionTokenReader;
use tpm_core::schema::metered::JsonlCursorEntry;
use tpm_core::schema::metered_ledger::MeteredLedgerEvent;

use crate::collector::collector_perf::log_err_display;

#[inline(never)]
pub(super) fn load_cursors_from_disk(
    cursor_path: &Path,
    jsonl: &mut JsonlLogReader,
    sqlite: &mut SqliteSessionTokenReader,
    hermes: &mut HermesSqliteTokenReader,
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
    for (k, v) in obj {
        if !matches!(
            k.as_str(),
            "v" | "cursors" | "sqlite_cursors" | "hermes_cursors"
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
    tpm_core::small_sort::sort_by(&mut ranked, |a, b| {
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
