#![forbid(unsafe_code)]

//! Strictly read-only incremental SQLite token reader for Hermes `state.db`.
//!
//! Exact parity with `src/token_plan_monitor/metered/hermes_sqlite_reader.py`:
//! - Opens via `SQLITE_OPEN_READ_ONLY | SQLITE_OPEN_URI` (`?mode=ro`) + `PRAGMA query_only=ON`.
//! - Per-PK 6-tuple watermark delta (`[in, out, cache_read, cache_write, reasoning, requests]`)
//!   with counter-decrease rollback reset.
//! - Missing `session_model_usage` fallback to `sessions` table.
//! - `reasoning_included_in_output = Some(true)`.
//! - `is_local_proxy_base_url` loopback self-exclusion.
//! - Orca host attribution by DB path, native session ID, or `sessions.cwd`.

use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};

use chrono::{DateTime, Duration, TimeZone, Utc};
use rusqlite::Connection;
use serde_json::{json, Map, Value};

use crate::atomic_io::is_unsafe_path;
use crate::http::parse_and_validate_http_url;
use crate::metered::pricing::{estimate_cost, PriceRule};
use crate::metered::pricing_catalog::METERED_PROVIDER_OPENAI_COMPAT;
use crate::metered::readers::{
    build_local_log_event, open_sqlite_readonly, parse_log_timestamp, sha256_hex_prefix,
    sqlite_mtime_signature, OrcaHintIndex, HERMES_LOG_ACCOUNT_ID, METERED_RETENTION_DAYS,
};
use crate::schema::metered_ledger::{MeteredLedgerEvent, TokenUsageBreakdown};

pub const MAX_HERMES_PK_CURSORS: usize = 2000;

pub type HermesWatermark = [i64; 6];

/// Return `true` when `base_url` targets `localhost` or `127.0.0.1` on one of `proxy_ports`.
pub fn is_local_proxy_base_url(base_url: &str, proxy_ports: &[u16]) -> bool {
    let raw = base_url.trim();
    if raw.is_empty() || proxy_ports.is_empty() {
        return false;
    }
    let Ok(parsed) = parse_and_validate_http_url(raw, true) else {
        return false;
    };
    let host = parsed.host.trim().to_ascii_lowercase();
    if host != "127.0.0.1" && host != "localhost" {
        return false;
    }
    // Check that an explicit port was specified (matching Python urlparse().port is not None).
    let Some((_, after_scheme)) = raw.split_once("://") else {
        return false;
    };
    let authority = after_scheme.split(['/', '?', '#']).next().unwrap_or("");
    if !authority.contains(':') {
        return false;
    }
    proxy_ports.contains(&parsed.port)
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct HermesDbCursor {
    pub mtime_ns: i64,
    pub size: u64,
    pub wal_mtime_ns: i64,
    pub wal_size: u64,
    /// Insertion/recency-ordered watermark entries (LRU bounded to `MAX_HERMES_PK_CURSORS`).
    pub watermarks: Vec<(String, HermesWatermark)>,
}

impl HermesDbCursor {
    pub const fn signature(&self) -> (i64, u64, i64, u64) {
        (self.mtime_ns, self.size, self.wal_mtime_ns, self.wal_size)
    }

    pub fn get_watermark(&self, key: &str) -> Option<HermesWatermark> {
        self.watermarks
            .iter()
            .find(|(k, _)| k == key)
            .map(|(_, v)| *v)
    }

    pub fn set_watermark(&mut self, key: String, values: HermesWatermark) {
        if let Some(pos) = self.watermarks.iter().position(|(k, _)| k == &key) {
            self.watermarks.remove(pos);
        }
        self.watermarks.push((key, values));
        while self.watermarks.len() > MAX_HERMES_PK_CURSORS {
            self.watermarks.remove(0);
        }
    }

    pub fn to_json(&self) -> Value {
        let mut wm_map = Map::new();
        for (k, v) in &self.watermarks {
            wm_map.insert(k.clone(), json!(v));
        }
        json!({
            "mtime_ns": self.mtime_ns,
            "size": self.size,
            "wal_mtime_ns": self.wal_mtime_ns,
            "wal_size": self.wal_size,
            "watermarks": Value::Object(wm_map),
        })
    }

    pub fn from_json(raw: &Value) -> Option<Self> {
        let obj = raw.as_object()?;
        let mtime_ns = opt_non_neg_i64(obj.get("mtime_ns"), 0)?;
        let size = opt_non_neg_u64(obj.get("size"), 0)?;
        let wal_mtime_ns = opt_non_neg_i64(obj.get("wal_mtime_ns"), 0)?;
        let wal_size = opt_non_neg_u64(obj.get("wal_size"), 0)?;
        let mut cursor = Self {
            mtime_ns,
            size,
            wal_mtime_ns,
            wal_size,
            watermarks: Vec::new(),
        };
        if let Some(wm_obj) = obj.get("watermarks").and_then(Value::as_object) {
            for (k, arr_val) in wm_obj {
                let Some(arr) = arr_val.as_array() else {
                    continue;
                };
                if arr.len() != 6 {
                    continue;
                }
                let mut vals = [0i64; 6];
                let mut valid = true;
                for (i, v) in arr.iter().enumerate() {
                    if let Some(n) = v.as_i64().filter(|&x| x >= 0) {
                        vals[i] = n;
                    } else {
                        valid = false;
                        break;
                    }
                }
                if valid {
                    cursor.set_watermark(k.clone(), vals);
                }
            }
        }
        Some(cursor)
    }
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

struct HermesRow {
    session_id: String,
    model: String,
    billing_provider: String,
    billing_base_url: String,
    billing_mode: String,
    task: String,
    input_tokens: i64,
    output_tokens: i64,
    cache_read_tokens: i64,
    cache_write_tokens: i64,
    reasoning_tokens: i64,
    requests: i64,
    raw_ts: Option<Value>,
    cwd: String,
}

fn table_columns(conn: &Connection, table: &str) -> HashSet<String> {
    let mut cols = HashSet::new();
    let Ok(mut stmt) = conn.prepare(&format!("PRAGMA table_info({table})")) else {
        return cols;
    };
    let Ok(rows) = stmt.query_map([], |r| r.get::<_, String>(1)) else {
        return cols;
    };
    for name in rows.flatten() {
        if !name.is_empty() {
            cols.insert(name.to_ascii_lowercase());
        }
    }
    cols
}

fn pick_col(cols: &HashSet<String>, names: &[&str], prefix: &str) -> String {
    for &name in names {
        if cols.contains(name) {
            return format!("{prefix}{name}");
        }
    }
    "NULL".to_string()
}

fn sql_str_trimmed(val: rusqlite::types::ValueRef<'_>) -> String {
    match val {
        rusqlite::types::ValueRef::Null => String::new(),
        rusqlite::types::ValueRef::Integer(i) => i.to_string(),
        rusqlite::types::ValueRef::Real(f) => f.to_string(),
        rusqlite::types::ValueRef::Text(b) => String::from_utf8_lossy(b).trim().to_string(),
        rusqlite::types::ValueRef::Blob(b) => String::from_utf8_lossy(b).trim().to_string(),
    }
}

fn sql_non_neg(val: rusqlite::types::ValueRef<'_>) -> i64 {
    match val {
        rusqlite::types::ValueRef::Integer(i) if i >= 0 => i,
        _ => 0,
    }
}

fn sql_to_json_opt(val: rusqlite::types::ValueRef<'_>) -> Option<Value> {
    match val {
        rusqlite::types::ValueRef::Null => None,
        rusqlite::types::ValueRef::Integer(i) => Some(json!(i)),
        rusqlite::types::ValueRef::Real(f) if f.is_finite() => Some(json!(f)),
        rusqlite::types::ValueRef::Text(b) => {
            Some(Value::String(String::from_utf8_lossy(b).into_owned()))
        }
        _ => None,
    }
}

fn map_hermes_row(r: &rusqlite::Row<'_>) -> rusqlite::Result<HermesRow> {
    Ok(HermesRow {
        session_id: sql_str_trimmed(r.get_ref(0)?),
        model: sql_str_trimmed(r.get_ref(1)?),
        billing_provider: sql_str_trimmed(r.get_ref(2)?),
        billing_base_url: sql_str_trimmed(r.get_ref(3)?),
        billing_mode: sql_str_trimmed(r.get_ref(4)?),
        task: sql_str_trimmed(r.get_ref(5)?),
        input_tokens: sql_non_neg(r.get_ref(6)?),
        output_tokens: sql_non_neg(r.get_ref(7)?),
        cache_read_tokens: sql_non_neg(r.get_ref(8)?),
        cache_write_tokens: sql_non_neg(r.get_ref(9)?),
        reasoning_tokens: sql_non_neg(r.get_ref(10)?),
        requests: sql_non_neg(r.get_ref(11)?),
        raw_ts: sql_to_json_opt(r.get_ref(12)?),
        cwd: sql_str_trimmed(r.get_ref(13)?),
    })
}

fn query_hermes_rows(conn: &Connection) -> rusqlite::Result<Option<Vec<HermesRow>>> {
    let smu = table_columns(conn, "session_model_usage");
    let sess = table_columns(conn, "sessions");
    if smu.contains("session_id") {
        let has_s = sess.contains("id");
        let join = if has_s {
            " LEFT JOIN sessions s ON s.id = u.session_id"
        } else {
            ""
        };
        let mut ts_cols = Vec::new();
        let u_ts = pick_col(&smu, &["last_seen", "last_activity_at", "updated_at"], "u.");
        if u_ts != "NULL" {
            ts_cols.push(u_ts);
        }
        if has_s {
            let s_ts = pick_col(&sess, &["last_activity_at", "ended_at", "started_at"], "s.");
            if s_ts != "NULL" {
                ts_cols.push(s_ts);
            }
        }
        let ts_expr = if ts_cols.len() > 1 {
            format!("COALESCE({})", ts_cols.join(", "))
        } else if ts_cols.len() == 1 {
            ts_cols[0].clone()
        } else {
            "NULL".to_string()
        };
        let cwd_expr = if has_s && sess.contains("cwd") {
            "s.cwd"
        } else {
            "NULL"
        };
        let sql = format!(
            "SELECT u.session_id, {m}, {bp}, {bu}, {bm}, {task}, {it}, {ot}, {cr}, {cw}, {rt}, {req}, {ts_expr}, {cwd_expr} \
             FROM session_model_usage u{join}",
            m = pick_col(&smu, &["model"], "u."),
            bp = pick_col(&smu, &["billing_provider"], "u."),
            bu = pick_col(&smu, &["billing_base_url"], "u."),
            bm = pick_col(&smu, &["billing_mode"], "u."),
            task = pick_col(&smu, &["task"], "u."),
            it = pick_col(&smu, &["input_tokens"], "u."),
            ot = pick_col(&smu, &["output_tokens"], "u."),
            cr = pick_col(&smu, &["cache_read_tokens", "cache_read_input_tokens"], "u."),
            cw = pick_col(&smu, &["cache_write_tokens", "cache_creation_input_tokens"], "u."),
            rt = pick_col(&smu, &["reasoning_tokens"], "u."),
            req = pick_col(&smu, &["requests", "api_calls", "call_count", "turns"], "u."),
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt
            .query_map([], map_hermes_row)?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        return Ok(Some(rows));
    }
    if sess.contains("id") {
        let sql = format!(
            "SELECT id, {m}, {bp}, {bu}, {bm}, NULL, {it}, {ot}, {cr}, {cw}, {rt}, {req}, {ts}, {cwd} FROM sessions",
            m = pick_col(&sess, &["model"], ""),
            bp = pick_col(&sess, &["billing_provider"], ""),
            bu = pick_col(&sess, &["billing_base_url"], ""),
            bm = pick_col(&sess, &["billing_mode"], ""),
            it = pick_col(&sess, &["input_tokens"], ""),
            ot = pick_col(&sess, &["output_tokens"], ""),
            cr = pick_col(&sess, &["cache_read_tokens", "cache_read_input_tokens"], ""),
            cw = pick_col(&sess, &["cache_write_tokens", "cache_creation_input_tokens"], ""),
            rt = pick_col(&sess, &["reasoning_tokens"], ""),
            req = pick_col(&sess, &["requests", "api_calls", "call_count"], ""),
            ts = pick_col(&sess, &["last_activity_at", "ended_at", "started_at"], ""),
            cwd = pick_col(&sess, &["cwd"], ""),
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt
            .query_map([], map_hermes_row)?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        return Ok(Some(rows));
    }
    Ok(None)
}

#[derive(Debug, Clone, Default)]
pub struct HermesSqliteTokenReader {
    cursors: BTreeMap<PathBuf, HermesDbCursor>,
}

impl HermesSqliteTokenReader {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn load_cursors(&mut self, raw: &Value) {
        let Some(obj) = raw.as_object() else {
            return;
        };
        for (raw_path, info) in obj {
            if let Some(parsed) = HermesDbCursor::from_json(info) {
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

    pub fn get_cursor(&self, path: &Path) -> Option<&HermesDbCursor> {
        self.cursors.get(path)
    }

    pub fn set_cursor(&mut self, path: PathBuf, cursor: HermesDbCursor) {
        self.cursors.insert(path, cursor);
    }

    /// Poll one Hermes `state.db` strictly read-only.
    #[allow(clippy::too_many_arguments)]
    pub fn poll_db(
        &mut self,
        db_path: &Path,
        overrides: &[PriceRule],
        orca_index: Option<&OrcaHintIndex>,
        root_is_orca: bool,
        local_proxy_ports: &[u16],
        now_utc: DateTime<Utc>,
    ) -> (Vec<MeteredLedgerEvent>, bool) {
        self.poll_db_with_cancel(
            db_path,
            overrides,
            orca_index,
            root_is_orca,
            local_proxy_ports,
            now_utc,
            &|| false,
        )
        .unwrap_or_default()
    }

    /// Poll one Hermes `state.db` strictly read-only with cooperative cancellation.
    /// Returns `None` without mutating any cursor if `is_cancelled()` fires.
    #[allow(clippy::too_many_arguments)]
    pub fn poll_db_with_cancel(
        &mut self,
        db_path: &Path,
        overrides: &[PriceRule],
        orca_index: Option<&OrcaHintIndex>,
        root_is_orca: bool,
        local_proxy_ports: &[u16],
        now_utc: DateTime<Utc>,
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
        let prev_cur = self.cursors.get(db_path).cloned();
        if let Some(ref cur) = prev_cur {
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
        let raw_rows = match query_hermes_rows(&conn) {
            Ok(Some(rows)) => rows,
            _ => return Some((Vec::new(), false)),
        };
        drop(conn);
        if is_cancelled() {
            return None;
        }

        let cutoff = now_utc - Duration::days(METERED_RETENTION_DAYS);
        let fallback_ts = if sig.0 > 0 {
            let secs = sig.0 / 1_000_000_000;
            let nanos = (sig.0 % 1_000_000_000) as u32;
            Utc.timestamp_opt(secs, nanos).single().unwrap_or(now_utc)
        } else {
            now_utc
        };
        let db_is_orca =
            root_is_orca || orca_index.is_some_and(|idx| idx.is_orca_managed_path(db_path));
        let mut next_cur = HermesDbCursor {
            mtime_ns: sig.0,
            size: sig.1,
            wal_mtime_ns: sig.2,
            wal_size: sig.3,
            watermarks: prev_cur.map(|c| c.watermarks).unwrap_or_default(),
        };
        let active_ports: Vec<u16> = local_proxy_ports
            .iter()
            .copied()
            .filter(|&p| p > 0)
            .collect();

        let mut events = Vec::new();
        for (idx, row) in raw_rows.into_iter().enumerate() {
            if (idx & 0xFF) == 0 && is_cancelled() {
                return None;
            }
            if row.session_id.is_empty() {
                continue;
            }
            let Ok(key) = serde_json::to_string(&[
                row.session_id.as_str(),
                row.model.as_str(),
                row.billing_provider.as_str(),
                row.billing_base_url.as_str(),
                row.billing_mode.as_str(),
                row.task.as_str(),
            ]) else {
                continue;
            };
            let cur_vals: HermesWatermark = [
                row.input_tokens,
                row.output_tokens,
                row.cache_read_tokens,
                row.cache_write_tokens,
                row.reasoning_tokens,
                row.requests,
            ];
            if is_local_proxy_base_url(&row.billing_base_url, &active_ports) {
                continue;
            }
            let ts = parse_log_timestamp(row.raw_ts.as_ref(), fallback_ts);
            if ts < cutoff {
                continue;
            }
            let deltas: HermesWatermark = match next_cur.get_watermark(&key) {
                None => cur_vals,
                Some(prev_vals) => {
                    if cur_vals[..5]
                        .iter()
                        .zip(prev_vals[..5].iter())
                        .any(|(c, p)| c < p)
                    {
                        next_cur.set_watermark(key, cur_vals);
                        continue;
                    }
                    [
                        cur_vals[0] - prev_vals[0],
                        cur_vals[1] - prev_vals[1],
                        cur_vals[2] - prev_vals[2],
                        cur_vals[3] - prev_vals[3],
                        cur_vals[4] - prev_vals[4],
                        (cur_vals[5] - prev_vals[5]).max(0),
                    ]
                }
            };
            next_cur.set_watermark(key.clone(), cur_vals);
            let [d_in, d_out, d_cr, d_cw, d_reas, d_req] = deltas;
            if d_in + d_out + d_cr + d_cw + d_reas == 0 {
                continue;
            }
            let usage = TokenUsageBreakdown {
                input_tokens: d_in,
                output_tokens: d_out,
                cache_read_tokens: d_cr,
                cache_write_tokens: d_cw,
                reasoning_tokens: d_reas,
                requests: if d_req > 0 { d_req } else { 1 },
                reasoning_included_in_output: Some(true),
                extra: BTreeMap::new(),
            };
            let clean_model = if row.model.is_empty() {
                "hermes"
            } else {
                row.model.as_str()
            };
            let est = estimate_cost(
                METERED_PROVIDER_OPENAI_COMPAT,
                clean_model,
                &usage,
                ts,
                overrides,
                "USD",
            );
            let mut host = if db_is_orca { Some("orca") } else { None };
            if host.is_none() {
                if let Some(idx) = orca_index {
                    let match_sid = idx.lookup_by_native_id("hermes", &row.session_id).is_some();
                    let match_cwd =
                        !row.cwd.is_empty() && idx.is_orca_managed_path(Path::new(&row.cwd));
                    if match_sid || match_cwd {
                        host = Some("orca");
                    }
                }
            }
            let eid_seed = format!(
                "{key}:{}:{}:{}:{}:{}",
                cur_vals[0], cur_vals[1], cur_vals[2], cur_vals[3], cur_vals[4]
            );
            let event_id = format!("hm-{}", sha256_hex_prefix(&eid_seed, 16));
            events.push(build_local_log_event(
                event_id,
                ts,
                HERMES_LOG_ACCOUNT_ID,
                METERED_PROVIDER_OPENAI_COMPAT,
                clean_model,
                usage,
                &est,
                None,
                host,
            ));
        }

        if is_cancelled() {
            return None;
        }
        self.cursors.insert(db_path.to_path_buf(), next_cur);
        Some((events, true))
    }
}
