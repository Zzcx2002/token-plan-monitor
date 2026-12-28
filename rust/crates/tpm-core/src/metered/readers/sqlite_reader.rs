#![forbid(unsafe_code)]

//! Strictly read-only incremental SQLite token reader for MiMo Code (`mimocode.db`)
//! and OpenCode (`opencode.db`) sessions.
//!
//! Exact parity with `src/token_plan_monitor/metered/sqlite_log_reader.py`:
//! - Opens via `SQLITE_OPEN_READ_ONLY | SQLITE_OPEN_URI` (`?mode=ro`) + `PRAGMA query_only=ON`.
//! - Never reads message/prompt text bodies (`part` table untouched).
//! - Tracks `pending_ids` for in-progress assistant turns with 30-minute stale window
//!   and bounded cursor pagination (`MAX_ROWS_PER_POLL = 500`).

use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};

use chrono::Utc;
use rusqlite::types::Value as SqlValue;
use serde_json::{json, Value};

use crate::atomic_io::is_unsafe_path;
use crate::metered::pricing::{estimate_cost, PriceRule};
use crate::metered::pricing_catalog::METERED_PROVIDER_OPENAI_COMPAT;
use crate::metered::readers::{
    build_local_log_event, non_neg, open_sqlite_readonly, parse_log_timestamp, sha256_hex_prefix,
    sqlite_mtime_signature, OrcaHintIndex, MIMOCODE_LOG_ACCOUNT_ID, OPENCODE_LOG_ACCOUNT_ID,
};
use crate::schema::metered_ledger::{MeteredLedgerEvent, TokenUsageBreakdown};

pub const MAX_ROWS_PER_POLL: usize = 500;
pub const MAX_SEEN_AT_WATERMARK: usize = 128;
pub const MAX_PENDING_IDS: usize = 64;
pub const STALE_UNFINISHED_MS: i64 = 30 * 60 * 1000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SqliteAgentKind {
    MimoCode,
    OpenCode,
}

impl SqliteAgentKind {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::MimoCode => "mimo_code",
            Self::OpenCode => "opencode",
        }
    }

    pub const fn account_id(self) -> &'static str {
        match self {
            Self::MimoCode => MIMOCODE_LOG_ACCOUNT_ID,
            Self::OpenCode => OPENCODE_LOG_ACCOUNT_ID,
        }
    }

    pub const fn id_prefix(self) -> &'static str {
        match self {
            Self::MimoCode => "mc-",
            Self::OpenCode => "oc-",
        }
    }

    pub const fn default_model(self) -> &'static str {
        match self {
            Self::MimoCode => "mimo",
            Self::OpenCode => "opencode",
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SqliteDbCursor {
    pub mtime_ns: i64,
    pub size: u64,
    pub wal_mtime_ns: i64,
    pub wal_size: u64,
    pub last_time_updated_ms: i64,
    pub seen_ids: Vec<String>,
    pub last_id: String,
    pub pending_ids: Vec<String>,
}

impl SqliteDbCursor {
    pub const fn signature(&self) -> (i64, u64, i64, u64) {
        (self.mtime_ns, self.size, self.wal_mtime_ns, self.wal_size)
    }

    pub fn to_json(&self) -> Value {
        json!({
            "mtime_ns": self.mtime_ns,
            "size": self.size,
            "wal_mtime_ns": self.wal_mtime_ns,
            "wal_size": self.wal_size,
            "last_time_updated_ms": self.last_time_updated_ms,
            "seen_ids": self.seen_ids,
            "last_id": self.last_id,
            "pending_ids": self.pending_ids,
        })
    }

    pub fn from_json(raw: &Value) -> Option<Self> {
        let obj = raw.as_object()?;
        let mtime_ns = req_non_neg_i64(obj.get("mtime_ns"))?;
        let size = req_non_neg_u64(obj.get("size"))?;
        let wal_mtime_ns = opt_non_neg_i64(obj.get("wal_mtime_ns"), 0)?;
        let wal_size = opt_non_neg_u64(obj.get("wal_size"), 0)?;
        let last_ms = opt_non_neg_i64(obj.get("last_time_updated_ms"), 0)?;

        let seen_ids = extract_bounded_str_vec(obj.get("seen_ids"), MAX_SEEN_AT_WATERMARK);
        let last_id = obj
            .get("last_id")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let pending_ids = extract_bounded_str_vec(obj.get("pending_ids"), MAX_PENDING_IDS);

        Some(Self {
            mtime_ns,
            size,
            wal_mtime_ns,
            wal_size,
            last_time_updated_ms: last_ms,
            seen_ids,
            last_id,
            pending_ids,
        })
    }
}

fn req_non_neg_i64(val: Option<&Value>) -> Option<i64> {
    val.and_then(Value::as_i64).filter(|&v| v >= 0)
}

fn req_non_neg_u64(val: Option<&Value>) -> Option<u64> {
    val.and_then(Value::as_u64)
}

fn opt_non_neg_i64(val: Option<&Value>, default: i64) -> Option<i64> {
    match val {
        None => Some(default),
        Some(v) => v.as_i64().filter(|&n| n >= 0),
    }
}

fn opt_non_neg_u64(val: Option<&Value>, default: u64) -> Option<u64> {
    match val {
        None => Some(default),
        Some(v) => v.as_u64(),
    }
}

fn extract_bounded_str_vec(val: Option<&Value>, max_len: usize) -> Vec<String> {
    let Some(arr) = val.and_then(Value::as_array) else {
        return Vec::new();
    };
    let all: Vec<String> = arr
        .iter()
        .filter_map(Value::as_str)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
        .collect();
    if all.len() > max_len {
        all[all.len() - max_len..].to_vec()
    } else {
        all
    }
}

fn extract_tokens(data: &serde_json::Map<String, Value>) -> Option<TokenUsageBreakdown> {
    let tokens = data.get("tokens")?.as_object()?;
    let in_tok = non_neg(tokens.get("input"));
    let out_tok = non_neg(tokens.get("output"));
    let reasoning = non_neg(tokens.get("reasoning"));
    let (cache_read, cache_write) = match tokens.get("cache").and_then(Value::as_object) {
        Some(cache) => (non_neg(cache.get("read")), non_neg(cache.get("write"))),
        None => (0, 0),
    };
    if in_tok + out_tok + reasoning + cache_read + cache_write == 0 {
        return None;
    }
    Some(TokenUsageBreakdown {
        input_tokens: in_tok,
        output_tokens: out_tok,
        cache_read_tokens: cache_read,
        cache_write_tokens: cache_write,
        reasoning_tokens: reasoning,
        requests: 1,
        reasoning_included_in_output: Some(false),
        extra: BTreeMap::new(),
    })
}

struct MessageRow {
    msg_id: String,
    session_id: String,
    time_created: i64,
    time_updated: i64,
    data_raw: String,
    directory: Option<String>,
}

fn map_message_row(row: &rusqlite::Row<'_>) -> rusqlite::Result<MessageRow> {
    let msg_id = sql_val_to_string(row.get_ref(0)?);
    let session_id = sql_val_to_string(row.get_ref(1)?);
    let time_created = sql_val_to_i64(row.get_ref(2)?);
    let time_updated = sql_val_to_i64(row.get_ref(3)?);
    let data_raw = sql_val_to_string(row.get_ref(4)?);
    let dir_str = sql_val_to_string(row.get_ref(5)?);
    let directory = if dir_str.is_empty() {
        None
    } else {
        Some(dir_str)
    };
    Ok(MessageRow {
        msg_id,
        session_id,
        time_created,
        time_updated,
        data_raw,
        directory,
    })
}

fn sql_val_to_string(val: rusqlite::types::ValueRef<'_>) -> String {
    match val {
        rusqlite::types::ValueRef::Null => String::new(),
        rusqlite::types::ValueRef::Integer(i) => i.to_string(),
        rusqlite::types::ValueRef::Real(f) => f.to_string(),
        rusqlite::types::ValueRef::Text(b) => String::from_utf8_lossy(b).into_owned(),
        rusqlite::types::ValueRef::Blob(b) => String::from_utf8_lossy(b).into_owned(),
    }
}

fn sql_val_to_i64(val: rusqlite::types::ValueRef<'_>) -> i64 {
    match val {
        rusqlite::types::ValueRef::Integer(i) => i,
        rusqlite::types::ValueRef::Real(f) if f.is_finite() => f as i64,
        rusqlite::types::ValueRef::Text(b) => String::from_utf8_lossy(b)
            .trim()
            .parse::<i64>()
            .unwrap_or(0),
        _ => 0,
    }
}

#[derive(Debug, Clone, Default)]
pub struct SqliteSessionTokenReader {
    cursors: BTreeMap<PathBuf, SqliteDbCursor>,
}

impl SqliteSessionTokenReader {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn load_cursors(&mut self, raw: &Value) {
        let Some(obj) = raw.as_object() else {
            return;
        };
        for (raw_path, info) in obj {
            if let Some(parsed) = SqliteDbCursor::from_json(info) {
                self.cursors.insert(PathBuf::from(raw_path), parsed);
            }
        }
    }

    pub fn dump_cursors(&self) -> BTreeMap<String, Value> {
        self.cursors
            .iter()
            .map(|(p, c)| (p.to_string_lossy().into_owned(), c.to_json()))
            .collect()
    }

    pub fn get_cursor(&self, path: &Path) -> Option<&SqliteDbCursor> {
        self.cursors.get(path)
    }

    pub fn set_cursor(&mut self, path: PathBuf, cursor: SqliteDbCursor) {
        self.cursors.insert(path, cursor);
    }

    /// Poll one `mimocode.db` or `opencode.db` SQLite database strictly read-only.
    pub fn poll_db(
        &mut self,
        db_path: &Path,
        kind: SqliteAgentKind,
        overrides: &[PriceRule],
        orca_index: Option<&OrcaHintIndex>,
        root_is_orca: bool,
    ) -> (Vec<MeteredLedgerEvent>, bool) {
        self.poll_db_with_cancel(db_path, kind, overrides, orca_index, root_is_orca, &|| {
            false
        })
        .unwrap_or_default()
    }

    /// Poll one `mimocode.db` or `opencode.db` SQLite database with cooperative cancellation.
    /// Returns `None` without mutating any cursor if `is_cancelled()` fires.
    pub fn poll_db_with_cancel(
        &mut self,
        db_path: &Path,
        kind: SqliteAgentKind,
        overrides: &[PriceRule],
        orca_index: Option<&OrcaHintIndex>,
        root_is_orca: bool,
        is_cancelled: &dyn Fn() -> bool,
    ) -> Option<(Vec<MeteredLedgerEvent>, bool)> {
        if is_cancelled() {
            return None;
        }
        if is_unsafe_path(db_path) {
            return Some((Vec::new(), false));
        }
        let sig = sqlite_mtime_signature(db_path);
        if sig.0 == 0 && sig.1 == 0 {
            return Some((Vec::new(), false));
        }
        if let Some(cur) = self.cursors.get(db_path) {
            if cur.signature() == sig {
                return Some((Vec::new(), false));
            }
        }
        if is_cancelled() {
            return None;
        }
        let Some(conn) = open_sqlite_readonly(db_path, 250) else {
            return Some((Vec::new(), false));
        };

        let cur = self.cursors.get(db_path);
        let prev_ms = cur.map_or(0, |c| c.last_time_updated_ms);
        let prev_last_id = cur.map(|c| c.last_id.clone()).unwrap_or_default();
        let prev_seen: HashSet<String> = cur
            .map(|c| c.seen_ids.iter().cloned().collect())
            .unwrap_or_default();
        let prev_pending: Vec<String> = cur
            .map(|c| {
                c.pending_ids
                    .iter()
                    .take(MAX_PENDING_IDS)
                    .cloned()
                    .collect()
            })
            .unwrap_or_default();

        let base_select = "SELECT m.id, m.session_id, COALESCE(m.time_created, 0), \
             COALESCE(m.time_updated, 0), m.data, s.directory \
             FROM message m LEFT JOIN session s ON s.id = m.session_id ";

        let mut pending_rows = Vec::new();
        if !prev_pending.is_empty() {
            if is_cancelled() {
                return None;
            }
            let ph = vec!["?"; prev_pending.len()].join(",");
            let pending_sql =
                format!("{base_select}WHERE m.id IN ({ph}) ORDER BY m.time_updated ASC, m.id ASC");
            let params: Vec<SqlValue> = prev_pending
                .iter()
                .map(|s| SqlValue::Text(s.clone()))
                .collect();
            let Ok(mut stmt) = conn.prepare(&pending_sql) else {
                return Some((Vec::new(), false));
            };
            let Ok(iter) = stmt.query_map(rusqlite::params_from_iter(params), map_message_row)
            else {
                return Some((Vec::new(), false));
            };
            for r in iter {
                let Ok(row) = r else {
                    return Some((Vec::new(), false));
                };
                pending_rows.push(row);
            }
        }

        if is_cancelled() {
            return None;
        }
        let mut rows = Vec::new();
        let main_res: rusqlite::Result<()> = (|| {
            if !prev_last_id.is_empty() {
                let sql = format!(
                    "{base_select}WHERE (m.time_updated > ?1 OR (m.time_updated = ?2 AND m.id > ?3)) \
                     ORDER BY m.time_updated ASC, m.id ASC LIMIT ?4"
                );
                let mut stmt = conn.prepare(&sql)?;
                let iter = stmt.query_map(
                    rusqlite::params![prev_ms, prev_ms, prev_last_id, MAX_ROWS_PER_POLL as i64],
                    map_message_row,
                )?;
                for r in iter {
                    rows.push(r?);
                }
            } else {
                let sql = format!(
                    "{base_select}WHERE m.time_updated >= ?1 \
                     ORDER BY m.time_updated ASC, m.id ASC LIMIT ?2"
                );
                let mut stmt = conn.prepare(&sql)?;
                let iter = stmt.query_map(
                    rusqlite::params![prev_ms, MAX_ROWS_PER_POLL as i64],
                    map_message_row,
                )?;
                for r in iter {
                    rows.push(r?);
                }
            }
            Ok(())
        })();
        drop(conn);
        if main_res.is_err() {
            return Some((Vec::new(), false));
        }

        let hit_limit = rows.len() >= MAX_ROWS_PER_POLL;
        let mut events = Vec::new();
        let mut emitted_ids: HashSet<String> = HashSet::new();
        let mut next_pending: Vec<String> = Vec::new();
        let mut max_scanned_ms = prev_ms;
        let mut max_scanned_id = prev_last_id.clone();
        let mut seen_at_max: Vec<String> = cur.map(|c| c.seen_ids.clone()).unwrap_or_default();

        let db_is_orca =
            root_is_orca || orca_index.is_some_and(|idx| idx.is_orca_managed_path(db_path));
        let latest_db_ms = pending_rows
            .iter()
            .chain(rows.iter())
            .map(|r| r.time_updated)
            .fold(prev_ms, i64::max);

        let mut process_row = |row: &MessageRow, advance_cursor: bool| {
            if advance_cursor {
                if row.time_updated > max_scanned_ms {
                    max_scanned_ms = row.time_updated;
                    max_scanned_id = row.msg_id.clone();
                    seen_at_max = vec![row.msg_id.clone()];
                } else if row.time_updated == max_scanned_ms {
                    if row.msg_id > max_scanned_id {
                        max_scanned_id = row.msg_id.clone();
                    }
                    if !seen_at_max.contains(&row.msg_id) {
                        seen_at_max.push(row.msg_id.clone());
                    }
                }
                if prev_last_id.is_empty()
                    && row.time_updated == prev_ms
                    && prev_seen.contains(&row.msg_id)
                {
                    return;
                }
            }
            if emitted_ids.contains(&row.msg_id) {
                return;
            }
            let Ok(data_val) = serde_json::from_str::<Value>(&row.data_raw) else {
                return;
            };
            let Some(data) = data_val.as_object() else {
                return;
            };
            let role = data
                .get("role")
                .and_then(Value::as_str)
                .map(|s| s.trim().to_ascii_lowercase())
                .unwrap_or_default();
            if role != "assistant" {
                return;
            }

            let time_obj = data.get("time").and_then(Value::as_object);
            let completed_raw = time_obj.and_then(|t| t.get("completed"));
            let is_truthy_json = |val: Option<&Value>| match val {
                None | Some(Value::Null) | Some(Value::Bool(false)) => false,
                Some(Value::String(s)) => !s.is_empty(),
                Some(Value::Number(n)) => n.as_f64().is_some_and(|v| v != 0.0),
                Some(Value::Bool(true)) => true,
                Some(Value::Array(a)) => !a.is_empty(),
                Some(Value::Object(o)) => !o.is_empty(),
            };
            let has_finish = is_truthy_json(data.get("finish"));
            let has_completed = completed_raw
                .and_then(Value::as_f64)
                .is_some_and(|v| v > 0.0);
            if !has_finish && !has_completed {
                if (latest_db_ms - row.time_updated) <= STALE_UNFINISHED_MS
                    && !next_pending.contains(&row.msg_id)
                {
                    next_pending.push(row.msg_id.clone());
                }
                return;
            }

            let Some(usage) = extract_tokens(data) else {
                return;
            };
            let model = data
                .get("modelID")
                .or_else(|| data.get("model"))
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .unwrap_or(kind.default_model());

            let ts_val = if is_truthy_json(completed_raw) {
                completed_raw.cloned()
            } else if row.time_updated > 0 {
                Some(json!(row.time_updated))
            } else if row.time_created > 0 {
                Some(json!(row.time_created))
            } else {
                None
            };
            let ts = parse_log_timestamp(ts_val.as_ref(), Utc::now());
            let event_id = format!("{}{}", kind.id_prefix(), sha256_hex_prefix(&row.msg_id, 16));

            let mut host = if db_is_orca { Some("orca") } else { None };
            if host.is_none() {
                if let Some(idx) = orca_index {
                    let match_session = idx
                        .lookup_by_native_id(kind.as_str(), &row.session_id)
                        .is_some();
                    let match_dir = row
                        .directory
                        .as_deref()
                        .is_some_and(|d| idx.is_orca_managed_path(Path::new(d)));
                    if match_session || match_dir {
                        host = Some("orca");
                    }
                }
            }

            let est = estimate_cost(
                METERED_PROVIDER_OPENAI_COMPAT,
                model,
                &usage,
                ts,
                overrides,
                "USD",
            );
            emitted_ids.insert(row.msg_id.clone());
            events.push(build_local_log_event(
                event_id,
                ts,
                kind.account_id(),
                METERED_PROVIDER_OPENAI_COMPAT,
                model,
                usage,
                &est,
                Some(&row.msg_id),
                host,
            ));
        };

        for (idx, p_row) in pending_rows.iter().enumerate() {
            if (idx & 0x3F) == 0 && is_cancelled() {
                return None;
            }
            process_row(p_row, false);
        }
        for (idx, m_row) in rows.iter().enumerate() {
            if (idx & 0x3F) == 0 && is_cancelled() {
                return None;
            }
            process_row(m_row, true);
        }
        if is_cancelled() {
            return None;
        }

        let stored_sig = if hit_limit { (0, 0, 0, 0) } else { sig };
        let bounded_seen = if seen_at_max.len() > MAX_SEEN_AT_WATERMARK {
            seen_at_max[seen_at_max.len() - MAX_SEEN_AT_WATERMARK..].to_vec()
        } else {
            seen_at_max
        };
        let bounded_pending = if next_pending.len() > MAX_PENDING_IDS {
            next_pending[next_pending.len() - MAX_PENDING_IDS..].to_vec()
        } else {
            next_pending
        };

        self.cursors.insert(
            db_path.to_path_buf(),
            SqliteDbCursor {
                mtime_ns: stored_sig.0,
                size: stored_sig.1,
                wal_mtime_ns: stored_sig.2,
                wal_size: stored_sig.3,
                last_time_updated_ms: max_scanned_ms,
                seen_ids: bounded_seen,
                last_id: max_scanned_id,
                pending_ids: bounded_pending,
            },
        );
        Some((events, true))
    }
}
