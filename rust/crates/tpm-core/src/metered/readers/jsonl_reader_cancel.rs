#![forbid(unsafe_code)]

//! Cancel-aware JSONL root scanning and incremental line parsing for `JsonlLogReader`.
//! Preserves exact public signatures in `jsonl_reader.rs` while guaranteeing zero cursor
//! mutation on cancellation.

use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use crate::atomic_io::is_unsafe_path;
use crate::metered::pricing::PriceRule;
use crate::metered::readers::jsonl_parsers::{
    parse_antigravity_line, parse_claude_line, parse_codex_line_with_state, parse_openclaw_line,
};
use crate::metered::readers::{file_mtime_ns_and_size, OrcaHintIndex};
use crate::schema::metered_ledger::MeteredLedgerEvent;

use super::{
    antigravity_conv_id, cursor_inode_matches, mtime_ns_to_utc, resolve_file_host, JsonlFileCursor,
    JsonlLogKind, JsonlLogReader, MAX_FILES_PER_ROOT, MAX_READ_BYTES_PER_FILE,
};

const READ_CANCEL_STEP_BYTES: usize = 64 * 1024;
const LINE_CANCEL_CHECK_MASK: usize = 0xFF;
const DIR_CANCEL_CHECK_MASK: usize = 0x3F;

impl JsonlLogReader {
    /// Scan one root directory for `kind` JSONL files with cooperative cancellation.
    /// Returns `None` without mutating any cursor if `is_cancelled()` fires.
    pub fn scan_root_with_cancel(
        &mut self,
        root: &Path,
        kind: JsonlLogKind,
        overrides: &[PriceRule],
        orca_index: Option<&OrcaHintIndex>,
        root_is_orca: bool,
        is_cancelled: &dyn Fn() -> bool,
    ) -> Option<(Vec<MeteredLedgerEvent>, bool)> {
        if is_cancelled() {
            return None;
        }
        if is_unsafe_path(root) || !root.is_dir() {
            return Some((Vec::new(), false));
        }
        let mut candidates = match kind {
            JsonlLogKind::Antigravity => {
                collect_antigravity_transcripts_with_cancel(root, is_cancelled)?
            }
            JsonlLogKind::OpenClaw => {
                let raw = collect_jsonl_recursive_with_cancel(root, is_cancelled)?;
                raw.into_iter()
                    .filter(|(p, _, _)| {
                        let parent_ok = p
                            .parent()
                            .and_then(Path::file_name)
                            .and_then(|n| n.to_str())
                            .is_some_and(|n| n.eq_ignore_ascii_case("sessions"));
                        let not_traj = p.file_name().and_then(|n| n.to_str()).is_some_and(|n| {
                            !n.to_ascii_lowercase().ends_with(".trajectory.jsonl")
                        });
                        parent_ok && not_traj
                    })
                    .collect()
            }
            JsonlLogKind::Claude | JsonlLogKind::Codex => {
                collect_jsonl_recursive_with_cancel(root, is_cancelled)?
            }
        };
        if is_cancelled() {
            return None;
        }
        crate::small_sort::sort_by_key(&mut candidates, |a| std::cmp::Reverse(a.1));
        candidates.truncate(MAX_FILES_PER_ROOT);

        let mut events = Vec::new();
        let mut pending_cursors: Vec<(PathBuf, JsonlFileCursor)> = Vec::new();
        let mut dirty = false;
        for (path, mtime_ns, size) in candidates {
            if is_cancelled() {
                return None;
            }
            let (file_evs, cursor_opt, file_dirty) = self.poll_file_inner(
                &path,
                mtime_ns,
                size,
                kind,
                overrides,
                orca_index,
                root_is_orca,
                is_cancelled,
            )?;
            events.extend(file_evs);
            if let Some(cur) = cursor_opt {
                pending_cursors.push((path, cur));
            }
            dirty = dirty || file_dirty;
        }
        if is_cancelled() {
            return None;
        }
        for (path, cur) in pending_cursors {
            self.set_cursor(path, cur);
        }
        Some((events, dirty))
    }

    /// Incrementally read newly appended complete lines from one JSONL file with cancellation.
    /// Returns `None` without mutating any cursor if `is_cancelled()` fires.
    #[allow(clippy::too_many_arguments)]
    pub fn poll_file_with_cancel(
        &mut self,
        path: &Path,
        mtime_ns: i64,
        file_size: u64,
        kind: JsonlLogKind,
        overrides: &[PriceRule],
        orca_index: Option<&OrcaHintIndex>,
        root_is_orca: bool,
        is_cancelled: &dyn Fn() -> bool,
    ) -> Option<(Vec<MeteredLedgerEvent>, bool)> {
        let (events, cursor_opt, dirty) = self.poll_file_inner(
            path,
            mtime_ns,
            file_size,
            kind,
            overrides,
            orca_index,
            root_is_orca,
            is_cancelled,
        )?;
        if is_cancelled() {
            return None;
        }
        if let Some(cur) = cursor_opt {
            self.set_cursor(path.to_path_buf(), cur);
        }
        Some((events, dirty))
    }

    #[allow(clippy::too_many_arguments)]
    fn poll_file_inner(
        &self,
        path: &Path,
        mtime_ns: i64,
        file_size: u64,
        kind: JsonlLogKind,
        overrides: &[PriceRule],
        orca_index: Option<&OrcaHintIndex>,
        root_is_orca: bool,
        is_cancelled: &dyn Fn() -> bool,
    ) -> Option<(Vec<MeteredLedgerEvent>, Option<JsonlFileCursor>, bool)> {
        if is_cancelled() {
            return None;
        }
        if is_unsafe_path(path) {
            return Some((Vec::new(), None, false));
        }
        let prev = self.cursors.get(path).cloned();
        let Ok(mut handle) = File::open(path) else {
            return Some((Vec::new(), None, false));
        };
        #[cfg(windows)]
        let (cur_inode, legacy_inode) =
            crate::sys_win::file_inodes_from_file(&handle).unwrap_or((0, 0));
        #[cfg(unix)]
        let (cur_inode, legacy_inode) = {
            use std::os::unix::fs::MetadataExt;
            match handle.metadata() {
                Ok(md) => {
                    let dev = md.dev();
                    let ino = md.ino();
                    let raw = if ino != 0 { ino } else { dev };
                    (raw, 0u64)
                }
                Err(_) => (0u64, 0u64),
            }
        };
        #[cfg(not(any(windows, unix)))]
        let (cur_inode, legacy_inode) = (0u64, 0u64);
        if let Some(ref cur) = prev {
            let (inode_same, needs_adopt) =
                cursor_inode_matches(cur.inode, cur_inode, legacy_inode);
            if cur.mtime_ns == mtime_ns && cur.offset == file_size && inode_same {
                if needs_adopt {
                    let mut adopted = cur.clone();
                    adopted.inode = cur_inode;
                    return Some((Vec::new(), Some(adopted), true));
                }
                return Some((Vec::new(), None, false));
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
            return Some((Vec::new(), None, false));
        }

        let mut chunk = vec![0u8; MAX_READ_BYTES_PER_FILE];
        let n_read = match read_up_to_with_cancel(&mut handle, &mut chunk, is_cancelled) {
            Some(Ok(n)) => n,
            Some(Err(_)) => return Some((Vec::new(), None, false)),
            None => return None,
        };
        chunk.truncate(n_read);
        let new_offset = start_offset.saturating_add(n_read as u64);

        let Some(last_nl) = chunk.iter().rposition(|&b| b == b'\n') else {
            if chunk.is_empty() && start_offset == file_size {
                return Some((
                    Vec::new(),
                    Some(JsonlFileCursor {
                        mtime_ns,
                        offset: start_offset,
                        last_model,
                        last_total_tokens: last_total,
                        inode: prev_inode,
                    }),
                    true,
                ));
            }
            if chunk.len() < MAX_READ_BYTES_PER_FILE {
                return Some((Vec::new(), None, false));
            }
            // Skip oversized line (> MAX_READ_BYTES_PER_FILE bytes without '\n').
            let mut skipped_to = start_offset.saturating_add(chunk.len() as u64);
            let mut buf = vec![0u8; MAX_READ_BYTES_PER_FILE];
            loop {
                if is_cancelled() {
                    return None;
                }
                let m = match read_up_to_with_cancel(&mut handle, &mut buf, is_cancelled) {
                    Some(Ok(m)) => m,
                    Some(Err(_)) => break,
                    None => return None,
                };
                if m == 0 {
                    break;
                }
                if let Some(nl_idx) = buf[..m].iter().position(|&b| b == b'\n') {
                    skipped_to = skipped_to.saturating_add((nl_idx + 1) as u64);
                    break;
                }
                skipped_to = skipped_to.saturating_add(m as u64);
            }
            return Some((
                Vec::new(),
                Some(JsonlFileCursor {
                    mtime_ns,
                    offset: skipped_to,
                    last_model,
                    last_total_tokens: last_total,
                    inode: prev_inode,
                }),
                true,
            ));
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
        for (line_idx, raw_bytes) in body_without_last_nl.split(|&b| b == b'\n').enumerate() {
            if (line_idx & LINE_CANCEL_CHECK_MASK) == 0 && is_cancelled() {
                return None;
            }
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
        if is_cancelled() {
            return None;
        }

        start_offset = consumed_offset.min(new_offset);
        Some((
            events,
            Some(JsonlFileCursor {
                mtime_ns,
                offset: start_offset,
                last_model,
                last_total_tokens: last_total,
                inode: prev_inode,
            }),
            true,
        ))
    }
}

fn read_up_to_with_cancel(
    file: &mut File,
    buf: &mut [u8],
    is_cancelled: &dyn Fn() -> bool,
) -> Option<std::io::Result<usize>> {
    let mut total = 0;
    while total < buf.len() {
        if is_cancelled() {
            return None;
        }
        let end = (total + READ_CANCEL_STEP_BYTES).min(buf.len());
        match file.read(&mut buf[total..end]) {
            Ok(0) => break,
            Ok(n) => total += n,
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(e) => return Some(Err(e)),
        }
    }
    Some(Ok(total))
}

fn collect_antigravity_transcripts_with_cancel(
    root: &Path,
    is_cancelled: &dyn Fn() -> bool,
) -> Option<Vec<(PathBuf, i64, u64)>> {
    let mut out = Vec::new();
    let Ok(entries) = fs::read_dir(root) else {
        return Some(out);
    };
    for (idx, entry) in entries.flatten().enumerate() {
        if (idx & DIR_CANCEL_CHECK_MASK) == 0 && is_cancelled() {
            return None;
        }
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
    Some(out)
}

fn collect_jsonl_recursive_with_cancel(
    root: &Path,
    is_cancelled: &dyn Fn() -> bool,
) -> Option<Vec<(PathBuf, i64, u64)>> {
    let mut out = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        if is_cancelled() {
            return None;
        }
        if is_unsafe_path(&dir) {
            continue;
        }
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for (idx, entry) in entries.flatten().enumerate() {
            if (idx & DIR_CANCEL_CHECK_MASK) == 0 && is_cancelled() {
                return None;
            }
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
    Some(out)
}
