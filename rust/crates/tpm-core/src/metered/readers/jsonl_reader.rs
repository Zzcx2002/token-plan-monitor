#![forbid(unsafe_code)]

//! Incremental read-only JSONL log reader for Claude Code, Codex, Antigravity,
//! and OpenClaw with bounded per-file read limits, oversized line skipping,
//! bad-line tolerance, and `metered/log_cursors.json` compatible cursor state.

#[path = "jsonl_reader_cancel.rs"]
mod jsonl_reader_cancel;

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use chrono::{DateTime, TimeZone, Utc};

use crate::metered::pricing::PriceRule;
use crate::metered::readers::OrcaHintIndex;
use crate::schema::metered::JsonlCursorEntry;
use crate::schema::metered_ledger::MeteredLedgerEvent;

pub const MAX_FILES_PER_ROOT: usize = 200;
pub const MAX_READ_BYTES_PER_FILE: usize = 1024 * 1024;
pub const MAX_TRACKED_CURSORS: usize = 1000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum JsonlLogKind {
    Claude,
    Codex,
    Antigravity,
    OpenClaw,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct JsonlFileCursor {
    pub mtime_ns: i64,
    pub offset: u64,
    pub last_model: String,
    pub last_total_tokens: i64,
    pub inode: u64,
}

impl JsonlFileCursor {
    pub fn to_schema(&self) -> JsonlCursorEntry {
        JsonlCursorEntry {
            mtime_ns: self.mtime_ns,
            offset: self.offset,
            last_model: Some(self.last_model.clone()),
            last_total_tokens: Some(if self.last_total_tokens >= 0 {
                self.last_total_tokens
            } else {
                -1
            }),
            inode: Some(self.inode),
            extra: BTreeMap::new(),
        }
    }

    pub fn from_schema(entry: &JsonlCursorEntry) -> Option<Self> {
        if entry.mtime_ns < 0 {
            return None;
        }
        let last_total = entry.last_total_tokens.filter(|&v| v >= -1).unwrap_or(-1);
        Some(Self {
            mtime_ns: entry.mtime_ns,
            offset: entry.offset,
            last_model: entry.last_model.clone().unwrap_or_default(),
            last_total_tokens: last_total,
            inode: entry.inode.unwrap_or(0),
        })
    }
}

#[derive(Debug, Clone, Default)]
pub struct JsonlLogReader {
    cursors: BTreeMap<PathBuf, JsonlFileCursor>,
}

impl JsonlLogReader {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn load_cursors(&mut self, entries: &BTreeMap<String, JsonlCursorEntry>) {
        for (raw_path, entry) in entries {
            if let Some(cur) = JsonlFileCursor::from_schema(entry) {
                self.set_cursor(PathBuf::from(raw_path), cur);
            }
        }
    }

    pub fn dump_cursors(&self) -> BTreeMap<String, JsonlCursorEntry> {
        let mut pairs: Vec<(&PathBuf, &JsonlFileCursor)> = self.cursors.iter().collect();
        crate::small_sort::sort_by_key(&mut pairs, |a| std::cmp::Reverse(a.1.mtime_ns));
        pairs
            .into_iter()
            .take(MAX_TRACKED_CURSORS)
            .map(|(p, c)| (p.to_string_lossy().into_owned(), c.to_schema()))
            .collect()
    }

    pub fn get_cursor(&self, path: &Path) -> Option<&JsonlFileCursor> {
        self.cursors.get(path)
    }

    pub fn set_cursor(&mut self, path: PathBuf, cursor: JsonlFileCursor) {
        self.cursors.insert(path, cursor);
        if self.cursors.len() > MAX_TRACKED_CURSORS {
            if let Some(oldest_key) = self
                .cursors
                .iter()
                .min_by_key(|(_, c)| c.mtime_ns)
                .map(|(k, _)| k.clone())
            {
                self.cursors.remove(&oldest_key);
            }
        }
    }

    /// Scan one root directory for `kind` JSONL files and return `(events, dirty)`.
    pub fn scan_root(
        &mut self,
        root: &Path,
        kind: JsonlLogKind,
        overrides: &[PriceRule],
        orca_index: Option<&OrcaHintIndex>,
        root_is_orca: bool,
    ) -> (Vec<MeteredLedgerEvent>, bool) {
        self.scan_root_with_cancel(root, kind, overrides, orca_index, root_is_orca, &|| false)
            .unwrap_or_default()
    }

    /// Incrementally read newly appended complete lines from one JSONL file.
    #[allow(clippy::too_many_arguments)]
    pub fn poll_file(
        &mut self,
        path: &Path,
        mtime_ns: i64,
        file_size: u64,
        kind: JsonlLogKind,
        overrides: &[PriceRule],
        orca_index: Option<&OrcaHintIndex>,
        root_is_orca: bool,
    ) -> (Vec<MeteredLedgerEvent>, bool) {
        self.poll_file_with_cancel(
            path,
            mtime_ns,
            file_size,
            kind,
            overrides,
            orca_index,
            root_is_orca,
            &|| false,
        )
        .unwrap_or_default()
    }
}

/// Returns `(matched, needs_migration_update)` for a saved cursor inode against the live handle.
/// Accepts exact raw `st_ino`, legacy `0`, or transient `cfb7f03` XOR-hashed inode.
fn cursor_inode_matches(saved: u64, cur_raw: u64, cur_legacy_xor: u64) -> (bool, bool) {
    if cur_raw == 0 || saved == cur_raw {
        return (true, false);
    }
    if saved == 0 || (cur_legacy_xor != 0 && saved == cur_legacy_xor) {
        return (true, true);
    }
    (false, false)
}

fn mtime_ns_to_utc(mtime_ns: i64) -> DateTime<Utc> {
    if mtime_ns <= 0 {
        return Utc::now();
    }
    let secs = mtime_ns / 1_000_000_000;
    let nanos = (mtime_ns % 1_000_000_000) as u32;
    Utc.timestamp_opt(secs, nanos)
        .single()
        .unwrap_or_else(Utc::now)
}

fn antigravity_conv_id(path: &Path) -> String {
    path.parent()
        .and_then(Path::parent)
        .and_then(Path::parent)
        .and_then(Path::file_name)
        .and_then(|n| n.to_str())
        .unwrap_or_default()
        .to_string()
}

fn resolve_file_host(
    path: &Path,
    kind: JsonlLogKind,
    orca_index: Option<&OrcaHintIndex>,
    root_is_orca: bool,
) -> Option<&'static str> {
    if root_is_orca {
        return Some("orca");
    }
    let idx = orca_index?;
    if idx.is_orca_managed_path(path) {
        return Some("orca");
    }
    let stem = path.file_stem().and_then(|s| s.to_str()).unwrap_or("");
    match kind {
        JsonlLogKind::Claude => {
            let sid = if path
                .parent()
                .and_then(Path::file_name)
                .and_then(|s| s.to_str())
                == Some("subagents")
            {
                path.parent()
                    .and_then(Path::parent)
                    .and_then(Path::file_name)
                    .and_then(|s| s.to_str())
                    .unwrap_or(stem)
            } else {
                stem
            };
            if idx.lookup_by_native_id("claude_code", sid).is_some() {
                return Some("orca");
            }
        }
        JsonlLogKind::Codex => {
            if idx.lookup_by_native_id("codex", stem).is_some() {
                return Some("orca");
            }
            let char_len = stem.chars().count();
            if char_len >= 36 {
                let tail: String = stem.chars().skip(char_len - 36).collect();
                if idx.lookup_by_native_id("codex", &tail).is_some() {
                    return Some("orca");
                }
            }
        }
        JsonlLogKind::Antigravity => {
            let conv_id = antigravity_conv_id(path);
            if idx.lookup_by_native_id("antigravity", &conv_id).is_some() {
                return Some("orca");
            }
        }
        JsonlLogKind::OpenClaw => {
            if idx.lookup_by_native_id("openclaw", stem).is_some() {
                return Some("orca");
            }
        }
    }
    None
}

#[cfg(all(test, windows))]
mod inode_tests {
    use super::*;
    use crate::metered::readers::file_mtime_ns_and_size;
    use std::fs::{self, File};

    fn sample_line(uuid: &str) -> String {
        format!(
            r#"{{"type":"assistant","uuid":"{uuid}","timestamp":"2026-12-20T01:00:00Z","message":{{"model":"claude-sonnet-4","usage":{{"input_tokens":10,"output_tokens":5}}}}}}"#
        ) + "\n"
    }

    #[test]
    fn adopts_zero_and_legacy_xor_inodes_without_reset_and_resets_on_replacement() {
        let dir =
            std::env::temp_dir().join(format!("tpm-jsonl-inode-{}", uuid::Uuid::new_v4().simple()));
        let _ = fs::create_dir_all(&dir);
        let path = dir.join("sess.jsonl");
        let _ = fs::write(&path, sample_line("u1").as_bytes());
        let (mtime1, size1) = file_mtime_ns_and_size(&path).unwrap_or((0, 0));
        let (raw, legacy) = File::open(&path)
            .ok()
            .and_then(|f| crate::sys_win::file_inodes_from_file(&f))
            .unwrap_or((0, 0));
        assert!(raw != 0 && legacy != 0 && raw != legacy);

        let cur = |offset, inode| JsonlFileCursor {
            mtime_ns: mtime1,
            offset,
            last_model: String::new(),
            last_total_tokens: -1,
            inode,
        };
        let mut r = JsonlLogReader::new();

        // (a) Legacy inode == 0 migrates to raw st_ino without re-reading.
        r.set_cursor(path.clone(), cur(size1, 0));
        let (evs, dirty) =
            r.poll_file(&path, mtime1, size1, JsonlLogKind::Claude, &[], None, false);
        assert!(evs.is_empty() && dirty);
        assert_eq!(
            r.get_cursor(&path).map(|c| (c.inode, c.offset)),
            Some((raw, size1))
        );

        // (b) Transient cfb7f03 XOR inode preserves offset and migrates to raw st_ino.
        r.set_cursor(path.clone(), cur(size1, legacy));
        let (evs, dirty) =
            r.poll_file(&path, mtime1, size1, JsonlLogKind::Claude, &[], None, false);
        assert!(evs.is_empty() && dirty);
        assert_eq!(
            r.get_cursor(&path).map(|c| (c.inode, c.offset)),
            Some((raw, size1))
        );

        // (c) Genuine file replacement resets offset = 0 and re-reads.
        r.set_cursor(path.clone(), cur(size1, raw ^ 0xDEAD_BEEF));
        let (evs, dirty) =
            r.poll_file(&path, mtime1, size1, JsonlLogKind::Claude, &[], None, false);
        assert_eq!(evs.len(), 1);
        assert!(dirty);
        assert_eq!(r.get_cursor(&path).map(|c| c.inode), Some(raw));

        // (d) Legacy XOR inode with offset > file_size resets offset = 0.
        r.set_cursor(path.clone(), cur(size1 + 100, legacy));
        let (evs, dirty) =
            r.poll_file(&path, mtime1, size1, JsonlLogKind::Claude, &[], None, false);
        assert_eq!(evs.len(), 1);
        assert!(dirty);
        assert_eq!(
            r.get_cursor(&path).map(|c| (c.inode, c.offset)),
            Some((raw, size1))
        );

        let _ = fs::remove_dir_all(&dir);
    }
}

#[cfg(all(test, unix))]
mod unix_inode_tests {
    use super::*;
    use crate::metered::readers::file_mtime_ns_and_size;
    use std::fs::{self, File};
    use std::os::unix::fs::MetadataExt;

    fn sample_line() -> String {
        r#"{"type":"assistant","uuid":"unix-u1","timestamp":"2026-12-20T01:00:00Z","message":{"model":"claude-sonnet-4","usage":{"input_tokens":10,"output_tokens":5}}}"#
            .to_string()
            + "\n"
    }

    #[test]
    fn adopts_unix_inode_from_dev_and_ino_without_reread() {
        let base =
            std::fs::canonicalize(std::env::temp_dir()).unwrap_or_else(|_| std::env::temp_dir());
        let dir = base.join(format!(
            "tpm-jsonl-unix-inode-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let _ = fs::create_dir_all(&dir);
        let path = dir.join("sess.jsonl");
        let _ = fs::write(&path, sample_line().as_bytes());
        let (mtime, size) = file_mtime_ns_and_size(&path).unwrap_or((0, 0));
        let raw = File::open(&path)
            .ok()
            .and_then(|f| f.metadata().ok())
            .map(|md| if md.ino() != 0 { md.ino() } else { md.dev() })
            .unwrap_or(0);
        assert_ne!(raw, 0);

        let cursor = |offset, inode| JsonlFileCursor {
            mtime_ns: mtime,
            offset,
            last_model: String::new(),
            last_total_tokens: -1,
            inode,
        };
        let mut reader = JsonlLogReader::new();

        // Legacy zero inode migrates to the live st_ino without re-reading.
        reader.set_cursor(path.clone(), cursor(size, 0));
        let (events, dirty) =
            reader.poll_file(&path, mtime, size, JsonlLogKind::Claude, &[], None, false);
        assert!(events.is_empty() && dirty);
        assert_eq!(
            reader.get_cursor(&path).map(|c| (c.inode, c.offset)),
            Some((raw, size))
        );

        // Matching inode with unchanged size skips the file entirely.
        reader.set_cursor(path.clone(), cursor(size, raw));
        let (events, dirty) =
            reader.poll_file(&path, mtime, size, JsonlLogKind::Claude, &[], None, false);
        assert!(events.is_empty() && !dirty);

        // Replacement inode resets the cursor and re-reads the file.
        reader.set_cursor(path.clone(), cursor(size, raw ^ 0xDEAD_BEEF));
        let (events, dirty) =
            reader.poll_file(&path, mtime, size, JsonlLogKind::Claude, &[], None, false);
        assert_eq!(events.len(), 1);
        assert!(dirty);
        assert_eq!(reader.get_cursor(&path).map(|c| c.inode), Some(raw));

        let _ = fs::remove_dir_all(&dir);
    }
}
