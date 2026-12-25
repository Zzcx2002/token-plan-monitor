#![forbid(unsafe_code)]

//! Incremental read-only JSONL log reader for Claude Code, Codex, Antigravity,
//! and OpenClaw with bounded per-file read limits, oversized line skipping,
//! bad-line tolerance, and `metered/log_cursors.json` compatible cursor state.

use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use chrono::{DateTime, TimeZone, Utc};

use crate::atomic_io::is_unsafe_path;
use crate::metered::pricing::PriceRule;
use crate::metered::readers::jsonl_parsers::{
    parse_antigravity_line, parse_claude_line, parse_codex_line_with_state, parse_openclaw_line,
};
use crate::metered::readers::{file_mtime_ns_and_size, OrcaHintIndex};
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
        if is_unsafe_path(root) || !root.is_dir() {
            return (Vec::new(), false);
        }
        let mut candidates = match kind {
            JsonlLogKind::Antigravity => collect_antigravity_transcripts(root),
            JsonlLogKind::OpenClaw => collect_jsonl_recursive(root)
                .into_iter()
                .filter(|(p, _, _)| {
                    let parent_ok = p
                        .parent()
                        .and_then(Path::file_name)
                        .and_then(|n| n.to_str())
                        .is_some_and(|n| n.eq_ignore_ascii_case("sessions"));
                    let not_traj = p
                        .file_name()
                        .and_then(|n| n.to_str())
                        .is_some_and(|n| !n.to_ascii_lowercase().ends_with(".trajectory.jsonl"));
                    parent_ok && not_traj
                })
                .collect(),
            JsonlLogKind::Claude | JsonlLogKind::Codex => collect_jsonl_recursive(root),
        };
        crate::small_sort::sort_by_key(&mut candidates, |a| std::cmp::Reverse(a.1));
        candidates.truncate(MAX_FILES_PER_ROOT);

        let mut events = Vec::new();
        let mut dirty = false;
        for (path, mtime_ns, size) in candidates {
            let (file_evs, file_dirty) = self.poll_file(
                &path,
                mtime_ns,
                size,
                kind,
                overrides,
                orca_index,
                root_is_orca,
            );
            events.extend(file_evs);
            dirty = dirty || file_dirty;
        }
        (events, dirty)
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
        if is_unsafe_path(path) {
            return (Vec::new(), false);
        }
        let prev = self.cursors.get(path).cloned();
        let Ok(mut handle) = File::open(path) else {
            return (Vec::new(), false);
        };
        #[cfg(windows)]
        let (cur_inode, legacy_inode) =
            crate::sys_win::file_inodes_from_file(&handle).unwrap_or((0, 0));
        #[cfg(not(windows))]
        let (cur_inode, legacy_inode) = (0u64, 0u64);
        if let Some(ref cur) = prev {
            let (inode_same, needs_adopt) =
                cursor_inode_matches(cur.inode, cur_inode, legacy_inode);
            if cur.mtime_ns == mtime_ns && cur.offset == file_size && inode_same {
                if needs_adopt {
                    let mut adopted = cur.clone();
                    adopted.inode = cur_inode;
                    self.set_cursor(path.to_path_buf(), adopted);
                    return (Vec::new(), true);
                }
                return (Vec::new(), false);
            }
        }
        let (mut start_offset, mut last_model, mut last_total, prev_inode) = match prev {
            Some(ref cur)
                if cur.offset <= file_size
                    && cursor_inode_matches(cur.inode, cur_inode, legacy_inode).0 =>
            {
                (
                    cur.offset,
                    cur.last_model.clone(),
                    cur.last_total_tokens,
                    if cur_inode != 0 { cur_inode } else { cur.inode },
                )
            }
            _ => (0, String::new(), -1, cur_inode),
        };
        if handle.seek(SeekFrom::Start(start_offset)).is_err() {
            return (Vec::new(), false);
        }

        let mut chunk = vec![0u8; MAX_READ_BYTES_PER_FILE];
        let Ok(n_read) = read_up_to(&mut handle, &mut chunk) else {
            return (Vec::new(), false);
        };
        chunk.truncate(n_read);
        let new_offset = start_offset.saturating_add(n_read as u64);

        let Some(last_nl) = chunk.iter().rposition(|&b| b == b'\n') else {
            if chunk.is_empty() && start_offset == file_size {
                self.set_cursor(
                    path.to_path_buf(),
                    JsonlFileCursor {
                        mtime_ns,
                        offset: start_offset,
                        last_model,
                        last_total_tokens: last_total,
                        inode: prev_inode,
                    },
                );
                return (Vec::new(), true);
            }
            if chunk.len() < MAX_READ_BYTES_PER_FILE {
                return (Vec::new(), false);
            }
            // Skip oversized line (> MAX_READ_BYTES_PER_FILE bytes without '\n').
            let mut skipped_to = start_offset.saturating_add(chunk.len() as u64);
            let mut buf = vec![0u8; MAX_READ_BYTES_PER_FILE];
            while let Ok(m) = read_up_to(&mut handle, &mut buf) {
                if m == 0 {
                    break;
                }
                if let Some(nl_idx) = buf[..m].iter().position(|&b| b == b'\n') {
                    skipped_to = skipped_to.saturating_add((nl_idx + 1) as u64);
                    break;
                }
                skipped_to = skipped_to.saturating_add(m as u64);
            }
            self.set_cursor(
                path.to_path_buf(),
                JsonlFileCursor {
                    mtime_ns,
                    offset: skipped_to,
                    last_model,
                    last_total_tokens: last_total,
                    inode: prev_inode,
                },
            );
            return (Vec::new(), true);
        };

        let complete = &chunk[..=last_nl];
        let consumed_offset = start_offset.saturating_add(complete.len() as u64);
        let fallback_ts = mtime_ns_to_utc(mtime_ns);
        let file_host = resolve_file_host(path, kind, orca_index, root_is_orca);
        let file_name = path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or_default();
        let path_display = path.to_string_lossy();
        let conv_id = antigravity_conv_id(path);

        let mut events = Vec::new();
        let body_without_last_nl = &complete[..last_nl];
        for raw_bytes in body_without_last_nl.split(|&b| b == b'\n') {
            let decoded = String::from_utf8_lossy(raw_bytes);
            let raw_line = decoded.trim_end_matches('\r');
            if raw_line.trim().is_empty() {
                continue;
            }
            let ev = match kind {
                JsonlLogKind::Claude => {
                    parse_claude_line(raw_line, file_name, overrides, fallback_ts, file_host)
                }
                JsonlLogKind::Antigravity => parse_antigravity_line(
                    raw_line,
                    &path_display,
                    &conv_id,
                    overrides,
                    fallback_ts,
                    file_host,
                ),
                JsonlLogKind::OpenClaw => {
                    parse_openclaw_line(raw_line, file_name, overrides, fallback_ts, file_host)
                }
                JsonlLogKind::Codex => {
                    let (ev, next_model, next_total) = parse_codex_line_with_state(
                        raw_line,
                        file_name,
                        overrides,
                        &last_model,
                        last_total,
                        fallback_ts,
                        file_host,
                    );
                    last_model = next_model;
                    last_total = next_total;
                    ev
                }
            };
            if let Some(e) = ev {
                events.push(e);
            }
        }

        start_offset = consumed_offset.min(new_offset);
        self.set_cursor(
            path.to_path_buf(),
            JsonlFileCursor {
                mtime_ns,
                offset: start_offset,
                last_model,
                last_total_tokens: last_total,
                inode: prev_inode,
            },
        );
        (events, true)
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

fn read_up_to(file: &mut File, buf: &mut [u8]) -> std::io::Result<usize> {
    let mut total = 0;
    while total < buf.len() {
        match file.read(&mut buf[total..]) {
            Ok(0) => break,
            Ok(n) => total += n,
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(e),
        }
    }
    Ok(total)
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

fn collect_antigravity_transcripts(root: &Path) -> Vec<(PathBuf, i64, u64)> {
    let mut out = Vec::new();
    let Ok(entries) = fs::read_dir(root) else {
        return out;
    };
    for entry in entries.flatten() {
        let entry_path = entry.path();
        if is_unsafe_path(&entry_path) || !entry_path.is_dir() {
            continue;
        }
        let sys_gen = entry_path.join(".system_generated");
        let logs_dir = sys_gen.join("logs");
        let transcript = logs_dir.join("transcript.jsonl");
        if is_unsafe_path(&sys_gen) || is_unsafe_path(&logs_dir) {
            continue;
        }
        if let Some((mtime_ns, size)) = file_mtime_ns_and_size(&transcript) {
            out.push((transcript, mtime_ns, size));
        }
    }
    out
}

fn collect_jsonl_recursive(root: &Path) -> Vec<(PathBuf, i64, u64)> {
    let mut out = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        if is_unsafe_path(&dir) {
            continue;
        }
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if is_unsafe_path(&path) {
                continue;
            }
            let Ok(meta) = fs::symlink_metadata(&path) else {
                continue;
            };
            if meta.is_dir() {
                stack.push(path);
            } else if meta.is_file()
                && path
                    .extension()
                    .and_then(|e| e.to_str())
                    .is_some_and(|e| e.eq_ignore_ascii_case("jsonl"))
            {
                if let Some((mtime_ns, size)) = file_mtime_ns_and_size(&path) {
                    out.push((path, mtime_ns, size));
                }
            }
        }
    }
    out
}

#[cfg(all(test, windows))]
mod inode_tests {
    use super::*;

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
