#![forbid(unsafe_code)]

//! Reusable bounded JSONL tail cursor and dual-file WAL read-only SQLite poll cursor.
//!
//! Safety invariants:
//! - Rejects symlinks, NTFS junctions, and non-regular files via `atomic_io::is_unsafe_path`.
//! - `TailCursor` bounds reads to `<= 256 KiB` per file per poll and `<= 128 KiB` per line.
//! - `SqliteRoPollCursor` checks `(db, db-wal)` signatures before opening, opens strictly
//!   with `SQLITE_OPEN_READ_ONLY | SQLITE_OPEN_URI | SQLITE_OPEN_NO_MUTEX`,
//!   `PRAGMA query_only = ON`, and `PRAGMA busy_timeout = 250`, soft-skips `SQLITE_BUSY`,
//!   and drops the connection immediately (zero persistent connections, threads, or timers).

use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use chrono::{DateTime, Utc};
use rusqlite::{Connection, OpenFlags};

use crate::atomic_io::{guard_safe_config_path, is_unsafe_path};

pub(crate) fn is_unsafe_path_tree(path: &Path) -> bool {
    is_unsafe_path(path) || guard_safe_config_path(path).is_err()
}
use crate::metered::pricing::estimate_cost;
use crate::metered::pricing_catalog::METERED_PROVIDER_OPENAI_COMPAT;
use crate::metered::readers::{
    build_local_log_event, companion_sqlite_path, sqlite_mtime_signature, sqlite_readonly_uri,
};
use crate::schema::metered_ledger::{MeteredLedgerEvent, TokenUsageBreakdown};

pub const MAX_TAIL_READ_BYTES: u64 = 256 * 1024;
pub const MAX_TAIL_LINE_BYTES: usize = 128 * 1024;
pub const SQLITE_RO_BUSY_TIMEOUT_MS: u32 = 250;
pub const WATCHER_ACTIVE_LOOKBACK_SECS: i64 = 180;
pub const WATCHER_COMPLETED_TTL_SECS: i64 = 15;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct FileIdentity {
    pub dev: u64,
    pub ino: u64,
}

#[cfg(unix)]
fn file_identity(meta: &fs::Metadata) -> FileIdentity {
    use std::os::unix::fs::MetadataExt;
    FileIdentity {
        dev: meta.dev(),
        ino: meta.ino(),
    }
}

#[cfg(windows)]
fn file_identity(meta: &fs::Metadata) -> FileIdentity {
    use std::os::windows::fs::MetadataExt;
    FileIdentity {
        dev: u64::from(meta.file_attributes()),
        ino: meta.creation_time(),
    }
}

#[cfg(not(any(unix, windows)))]
fn file_identity(_meta: &fs::Metadata) -> FileIdentity {
    FileIdentity::default()
}

fn meta_mtime_ns(meta: &fs::Metadata) -> i64 {
    meta.modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .and_then(|d| i64::try_from(d.as_nanos()).ok())
        .unwrap_or(0)
}

#[derive(Debug, Clone, Default)]
struct TailState {
    id: FileIdentity,
    offset: u64,
    mtime_ns: i64,
    size: u64,
    skipping_long_line: bool,
}

/// Incremental bounded JSONL tail cursor with rotation/truncation reset.
#[derive(Debug, Clone, Default)]
pub struct TailCursor {
    entries: BTreeMap<PathBuf, TailState>,
    #[cfg(test)]
    pub open_count: usize,
}

impl TailCursor {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn offset_for(&self, path: &Path) -> Option<u64> {
        self.entries.get(path).map(|s| s.offset)
    }

    /// Retain only tracked paths matching `keep`.
    pub fn retain_paths(&mut self, mut keep: impl FnMut(&Path) -> bool) {
        self.entries.retain(|p, _| keep(p.as_path()));
    }

    /// Read up to `MAX_TAIL_READ_BYTES` of newly appended complete lines from `path`.
    /// Lines longer than `MAX_TAIL_LINE_BYTES` are safely discarded without stalling offset progress.
    pub fn read_new_lines(&mut self, path: &Path) -> Vec<String> {
        if is_unsafe_path_tree(path) {
            return Vec::new();
        }
        let Ok(meta) = fs::symlink_metadata(path) else {
            self.entries.remove(path);
            return Vec::new();
        };
        if !meta.is_file() {
            return Vec::new();
        }
        let id = file_identity(&meta);
        let size = meta.len();
        let mtime_ns = meta_mtime_ns(&meta);

        let mut state = self.entries.get(path).cloned().unwrap_or_default();
        let is_new = !self.entries.contains_key(path);
        if !is_new && state.id == id && state.size == size && state.mtime_ns == mtime_ns {
            return Vec::new();
        }

        let mut skip_first_partial = false;
        if is_new {
            state.id = id;
            state.skipping_long_line = false;
            if size > MAX_TAIL_READ_BYTES {
                state.offset = size - MAX_TAIL_READ_BYTES;
                skip_first_partial = true;
            } else {
                state.offset = 0;
            }
        } else if state.id != id || size < state.offset {
            state.id = id;
            state.offset = 0;
            state.skipping_long_line = false;
        }

        if size <= state.offset {
            state.size = size;
            state.mtime_ns = mtime_ns;
            self.entries.insert(path.to_path_buf(), state);
            return Vec::new();
        }

        let Ok(mut file) = File::open(path) else {
            return Vec::new();
        };
        #[cfg(test)]
        {
            self.open_count += 1;
        }
        if file.seek(SeekFrom::Start(state.offset)).is_err() {
            return Vec::new();
        }
        let to_read = (size - state.offset).min(MAX_TAIL_READ_BYTES) as usize;
        let mut buf = vec![0u8; to_read];
        let Ok(n) = file.read(&mut buf) else {
            return Vec::new();
        };
        if n == 0 {
            return Vec::new();
        }
        buf.truncate(n);

        let mut lines = Vec::new();
        let mut cursor = 0usize;
        if skip_first_partial {
            if let Some(pos) = buf.iter().position(|&b| b == b'\n') {
                cursor = pos + 1;
            } else {
                state.offset += n as u64;
                state.size = size;
                state.mtime_ns = mtime_ns;
                state.skipping_long_line = true;
                self.entries.insert(path.to_path_buf(), state);
                return Vec::new();
            }
        }

        while cursor < buf.len() {
            let rem = &buf[cursor..];
            if let Some(rel_nl) = rem.iter().position(|&b| b == b'\n') {
                let raw = &rem[..rel_nl];
                cursor += rel_nl + 1;
                if state.skipping_long_line {
                    state.skipping_long_line = false;
                    continue;
                }
                let trimmed = raw.strip_suffix(b"\r").unwrap_or(raw);
                if trimmed.len() <= MAX_TAIL_LINE_BYTES && !trimmed.is_empty() {
                    if let Ok(text) = std::str::from_utf8(trimmed) {
                        lines.push(text.to_string());
                    }
                }
            } else {
                if rem.len() > MAX_TAIL_LINE_BYTES {
                    state.skipping_long_line = true;
                    cursor = buf.len();
                }
                break;
            }
        }

        state.offset += cursor as u64;
        state.size = size;
        state.mtime_ns = mtime_ns;
        self.entries.insert(path.to_path_buf(), state);
        lines
    }
}

pub enum SqlitePollOpen {
    Unchanged,
    MissingOrUnsafe,
    Busy,
    Opened {
        conn: Connection,
        sig: (i64, u64, i64, u64),
    },
}

pub fn is_sqlite_busy(err: &rusqlite::Error) -> bool {
    matches!(
        err.sqlite_error_code(),
        Some(rusqlite::ErrorCode::DatabaseBusy | rusqlite::ErrorCode::DatabaseLocked)
    )
}

/// Dual-file `(db, db-wal)` mtime-gated read-only SQLite poll cursor.
#[derive(Debug, Clone, Default)]
pub struct SqliteRoPollCursor {
    sigs: BTreeMap<PathBuf, (i64, u64, i64, u64)>,
    #[cfg(test)]
    pub open_count: usize,
}

impl SqliteRoPollCursor {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn last_sig(&self, db_path: &Path) -> Option<(i64, u64, i64, u64)> {
        self.sigs.get(db_path).copied()
    }

    pub fn commit_sig(&mut self, db_path: &Path, sig: (i64, u64, i64, u64)) {
        self.sigs.insert(db_path.to_path_buf(), sig);
    }

    /// Check `(db, db-wal)` signature before opening; open strictly read-only with no mutex
    /// and `busy_timeout = 250`. Returns `Busy` on `SQLITE_BUSY` without mutating stored sig.
    pub fn open_if_changed(&mut self, db_path: &Path) -> SqlitePollOpen {
        let wal_path = companion_sqlite_path(db_path, "-wal");
        let shm_path = companion_sqlite_path(db_path, "-shm");
        if is_unsafe_path_tree(db_path) || is_unsafe_path(&wal_path) || is_unsafe_path(&shm_path) {
            return SqlitePollOpen::MissingOrUnsafe;
        }
        let sig = sqlite_mtime_signature(db_path);
        if sig.1 == 0 {
            self.sigs.remove(db_path);
            return SqlitePollOpen::MissingOrUnsafe;
        }
        if self.sigs.get(db_path) == Some(&sig) {
            return SqlitePollOpen::Unchanged;
        }
        let Some(uri) = sqlite_readonly_uri(db_path) else {
            return SqlitePollOpen::MissingOrUnsafe;
        };
        let flags = OpenFlags::SQLITE_OPEN_READ_ONLY
            | OpenFlags::SQLITE_OPEN_URI
            | OpenFlags::SQLITE_OPEN_NO_MUTEX;
        #[cfg(test)]
        {
            self.open_count += 1;
        }
        let conn = match Connection::open_with_flags(uri, flags) {
            Ok(c) => c,
            Err(err) if is_sqlite_busy(&err) => return SqlitePollOpen::Busy,
            Err(_) => return SqlitePollOpen::MissingOrUnsafe,
        };
        let pragmas =
            format!("PRAGMA query_only = ON; PRAGMA busy_timeout = {SQLITE_RO_BUSY_TIMEOUT_MS};");
        if let Err(err) = conn.execute_batch(&pragmas) {
            if is_sqlite_busy(&err) {
                return SqlitePollOpen::Busy;
            }
            return SqlitePollOpen::MissingOrUnsafe;
        }
        SqlitePollOpen::Opened { conn, sig }
    }
}

/// Bounded regular-file UTF-8 read rejecting symlinks and oversized files.
pub fn read_file_text_bounded(path: &Path, max_bytes: u64) -> Option<String> {
    if is_unsafe_path_tree(path) {
        return None;
    }
    let meta = fs::symlink_metadata(path).ok()?;
    if !meta.is_file() || meta.len() == 0 || meta.len() > max_bytes {
        return None;
    }
    let mut file = File::open(path).ok()?;
    let mut buf = Vec::with_capacity(meta.len() as usize);
    (&mut file).take(max_bytes + 1).read_to_end(&mut buf).ok()?;
    if buf.len() as u64 > max_bytes {
        return None;
    }
    String::from_utf8(buf).ok()
}

pub fn file_sig_if_safe(path: &Path) -> Option<(i64, u64)> {
    if is_unsafe_path_tree(path) {
        return None;
    }
    let meta = fs::symlink_metadata(path).ok()?;
    meta.is_file().then(|| (meta_mtime_ns(&meta), meta.len()))
}

pub fn sql_epoch_to_utc(raw: i64) -> Option<DateTime<Utc>> {
    if raw <= 0 {
        return None;
    }
    if raw > 1_000_000_000_000 {
        DateTime::from_timestamp_millis(raw)
    } else {
        DateTime::from_timestamp(raw, 0)
    }
}

pub fn workspace_leaf(path: &str) -> String {
    let norm = path.trim().replace('\\', "/");
    norm.trim_end_matches('/')
        .rsplit('/')
        .next()
        .unwrap_or("")
        .to_string()
}

/// Construct a `D-28` 3-category `MeteredLedgerEvent` (`cache_write_tokens` always `0`).
#[allow(clippy::too_many_arguments)]
pub fn make_3cat_ledger_event(
    event_id: String,
    ts: DateTime<Utc>,
    account_id: &str,
    model: &str,
    input_tokens: i64,
    output_tokens: i64,
    cache_read_tokens: i64,
    reasoning_tokens: i64,
    request_id: Option<&str>,
) -> Option<MeteredLedgerEvent> {
    let inp = input_tokens.max(0);
    let out = output_tokens.max(0);
    let cr = cache_read_tokens.max(0);
    let reas = reasoning_tokens.max(0);
    if inp == 0 && out == 0 && cr == 0 && reas == 0 {
        return None;
    }
    let usage = TokenUsageBreakdown {
        input_tokens: inp,
        output_tokens: out,
        cache_read_tokens: cr,
        cache_write_tokens: 0,
        reasoning_tokens: reas,
        requests: 1,
        reasoning_included_in_output: None,
        extra: BTreeMap::new(),
    };
    let est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        &usage,
        ts,
        &[],
        "CNY",
    );
    Some(build_local_log_event(
        event_id,
        ts,
        account_id,
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        &est,
        request_id,
        None,
    ))
}

pub fn is_fresh_within(now: DateTime<Utc>, ts: DateTime<Utc>, max_secs: i64) -> bool {
    let age = (now - ts).num_seconds();
    (-5..=max_secs).contains(&age)
}
