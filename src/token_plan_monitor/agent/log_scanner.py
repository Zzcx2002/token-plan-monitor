"""Directory scanning, mtime caching, and bounded JSONL readers for agent logs."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import (
    MtimeDirCache,
    is_unsafe_path,
)
from ..core.agent_log_common import codex_date_prefixes as codex_date_prefixes

logger = logging.getLogger(__name__)

MAX_HEAD_CAP_BYTES = 262144  # 256 KiB
_DIR_RESCAN_TTL_SECONDS = 8.0
_FULL_SCAN_INTERVAL_SECONDS = 30.0
_MAX_TRACKED_ROOTS = 16
_MAX_TRACKED_DIRS = 256
_SCANNER_CACHE_LOCK = threading.Lock()
_KNOWN_RECENT_PATHS: dict[Path, set[Path]] = {}
_LAST_FULL_SCAN_TS: dict[Path, float] = {}
_CLAUDE_PROJ_DIR_CACHE: dict[Path, tuple[int, float, list[Path]]] = {}
_MTIME_DIR_CACHE = MtimeDirCache()
_SCANNER_ERROR_COUNTS: dict[str, int] = {"os_error": 0, "json_decode_error": 0}
_HEADER_SCALAR_RE = re.compile(
    r'"(type|timestamp|role|subtype|tool_name|name|status|sessionId|session_id|thread_id|id|agentId|cwd)"\s*:\s*"([^"\\]{0,256})"'
)


def _record_scanner_error(
    kind: str,
    msg: str,
    path: Path | None,
    exc: Exception,
    *,
    warn: bool = False,
) -> None:
    with _SCANNER_CACHE_LOCK:
        _SCANNER_ERROR_COUNTS[kind] = _SCANNER_ERROR_COUNTS.get(kind, 0) + 1
    if warn:
        logger.warning("%s (%s): %s", msg, path, exc)
    else:
        logger.debug("%s (%s): %s", msg, path, exc)


def get_log_scanner_error_counts() -> dict[str, int]:
    """Return a snapshot of log scanner error counters."""
    with _SCANNER_CACHE_LOCK:
        return dict(_SCANNER_ERROR_COUNTS)


def clear_log_scanner_caches() -> None:
    """Clear module-level log scanner directory/path caches."""
    with _SCANNER_CACHE_LOCK:
        _KNOWN_RECENT_PATHS.clear()
        _LAST_FULL_SCAN_TS.clear()
        _CLAUDE_PROJ_DIR_CACHE.clear()
        for k in _SCANNER_ERROR_COUNTS:
            _SCANNER_ERROR_COUNTS[k] = 0
    _MTIME_DIR_CACHE.clear()


def _decode_jsonl_bytes(chunk: bytes, *, skip_first_partial: bool) -> list[dict[str, Any]]:
    raw_lines = [ln for ln in chunk.splitlines() if ln.strip()]
    if skip_first_partial and len(raw_lines) > 1:
        raw_lines = raw_lines[1:]
    records: list[dict[str, Any]] = []
    for raw in raw_lines:
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeError) as exc:
            _record_scanner_error("json_decode_error", "Failed to decode JSONL line", None, exc)
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


def _extract_oversized_line_header(path: Path, file_size: int) -> dict[str, Any] | None:
    """Extract top-level scalar header fields from the start of an oversized last JSONL line."""
    try:
        with path.open("rb") as handle:
            pos = file_size
            line_start = 0
            found_start = False
            scanned = 0
            max_back = 4 * 1024 * 1024
            while pos > 0 and scanned < max_back:
                step = min(65536, pos)
                pos -= step
                scanned += step
                handle.seek(pos)
                buf = handle.read(step)
                search_end = len(buf)
                if pos + step == file_size:
                    stripped = buf.rstrip(b" \t\r\n")
                    if not stripped:
                        continue
                    search_end = len(stripped)
                nl = buf.rfind(b"\n", 0, search_end)
                if nl != -1:
                    line_start = pos + nl + 1
                    found_start = True
                    break
                if pos == 0:
                    line_start = 0
                    found_start = True
                    break
            if not found_start:
                return None
            handle.seek(line_start)
            head_text = handle.read(16384).decode("utf-8", errors="replace")
    except OSError as exc:
        _record_scanner_error("os_error", "Failed to read oversized JSONL line header", path, exc)
        return None
    fields: dict[str, Any] = {}
    for m in _HEADER_SCALAR_RE.finditer(head_text):
        fields.setdefault(m.group(1), m.group(2))
    return fields or None


def _read_tail_dicts(path: Path, max_bytes: int) -> list[dict[str, Any]]:
    """Read up to ``max_bytes`` from the end of a JSONL file and decode dicts."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            if size <= 0:
                return []
            if size > max_bytes:
                handle.seek(size - max_bytes)
            else:
                handle.seek(0)
            chunk = handle.read(max_bytes)
    except OSError as exc:
        _record_scanner_error("os_error", "Failed to read tail of JSONL file", path, exc)
        return []
    records = _decode_jsonl_bytes(chunk, skip_first_partial=size > max_bytes)
    if not records and size > max_bytes:
        header = _extract_oversized_line_header(path, size)
        if header is not None:
            return [header]
    return records


def read_head_dicts_checked(
    path: Path,
    max_bytes: int = 8192,
    *,
    hard_cap: int = MAX_HEAD_CAP_BYTES,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Read complete JSONL lines from file head up to ``hard_cap`` bytes.

    Returns ``(records, bytes_consumed, had_parse_error)`` so callers avoid
    caching an empty lineage on a mid-line truncation or transient parse failure.
    """
    try:
        with path.open("rb") as handle:
            chunk = bytearray(handle.read(max_bytes))
            while chunk and not chunk.endswith(b"\n") and len(chunk) < hard_cap:
                more = handle.read(min(16384, hard_cap - len(chunk)))
                if not more:
                    break
                chunk.extend(more)
                nl = chunk.find(b"\n", len(chunk) - len(more))
                if nl != -1:
                    del chunk[nl + 1 :]
                    break
    except OSError as exc:
        _record_scanner_error("os_error", "Failed to read head of JSONL file", path, exc)
        return [], 0, True

    if not chunk:
        return [], 0, False

    raw_bytes = bytes(chunk)
    lines = raw_bytes.splitlines(keepends=True)
    if len(raw_bytes) >= hard_cap and lines and not lines[-1].endswith(b"\n"):
        lines = lines[:-1]

    records: list[dict[str, Any]] = []
    had_error = False
    for raw in lines:
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeError) as exc:
            _record_scanner_error("json_decode_error", "Failed to decode head JSONL line", path, exc)
            had_error = True
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records, len(raw_bytes), had_error


def _read_head_dicts(path: Path, max_bytes: int = 8192) -> list[dict[str, Any]]:
    """Read up to ``max_bytes`` (extending to line boundary up to 256 KB) from file head."""
    records, _, _ = read_head_dicts_checked(path, max_bytes)
    return records


def read_tail_incremental_bytes(
    path: Path, start_offset: int, max_bytes: int
) -> tuple[bytes, int]:
    """Read up to ``max_bytes`` from ``start_offset`` up to the last newline boundary."""
    try:
        with path.open("rb") as handle:
            handle.seek(start_offset)
            chunk = handle.read(max_bytes)
    except OSError as exc:
        _record_scanner_error("os_error", "Failed incremental JSONL tail read", path, exc)
        return b"", start_offset
    last_nl = chunk.rfind(b"\n")
    if last_nl < 0:
        return b"", start_offset
    complete = chunk[: last_nl + 1]
    return complete, start_offset + len(complete)


def _aligned_tail_offset(file_size: int, raw_tail: bytes) -> int:
    """Return the byte offset of the last newline in ``raw_tail`` (never mid-line)."""
    if file_size <= 0 or not raw_tail:
        return 0
    last_nl = raw_tail.rfind(b"\n")
    if last_nl < 0:
        return max(0, file_size - len(raw_tail))
    trailing = len(raw_tail) - (last_nl + 1)
    return max(0, file_size - trailing)


def _tail_newline_offset(path: Path, file_size: int, max_bytes: int) -> int:
    """Return the byte offset of the last newline near EOF without re-reading on ``\\n``."""
    if file_size <= 0:
        return 0
    try:
        with path.open("rb") as handle:
            handle.seek(file_size - 1)
            if handle.read(1) == b"\n":
                return file_size
            read_len = min(file_size, max_bytes)
            handle.seek(file_size - read_len)
            tail = handle.read(read_len)
    except OSError:
        return 0
    return _aligned_tail_offset(file_size, tail)


def _read_raw_tail_bytes(path: Path, max_bytes: int = 65536) -> bytes:
    """Read up to ``max_bytes`` from the end of a file for structural ID matching."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            if size <= 0:
                return b""
            if size > max_bytes:
                handle.seek(size - max_bytes)
            else:
                handle.seek(0)
            return handle.read(max_bytes)
    except OSError as exc:
        _record_scanner_error("os_error", "Failed raw JSONL tail read", path, exc)
        return b""


def iter_recent_jsonl(
    root: Path,
    now_utc: datetime,
    max_lookback_seconds: float,
    *,
    allowed_date_prefixes: tuple[str, ...] | None = None,
    dir_cache: MtimeDirCache | None = None,
) -> list[tuple[Path, os.stat_result, float]]:
    """Walk ``root`` safely via ``MtimeDirCache`` and return recent ``*.jsonl`` files."""
    active_cache = dir_cache if dir_cache is not None else _MTIME_DIR_CACHE
    found: list[tuple[Path, os.stat_result, float]] = []
    seen_in_walk: set[Path] = set()
    now_ts = now_utc.timestamp()

    effective_prefixes = allowed_date_prefixes
    if allowed_date_prefixes is not None:
        with _SCANNER_CACHE_LOCK:
            last_full = _LAST_FULL_SCAN_TS.get(root)
            if last_full is None:
                if len(_LAST_FULL_SCAN_TS) >= _MAX_TRACKED_ROOTS and root not in _LAST_FULL_SCAN_TS:
                    _LAST_FULL_SCAN_TS.clear()
                    _KNOWN_RECENT_PATHS.clear()
                _LAST_FULL_SCAN_TS[root] = now_ts
            elif (now_ts - last_full) >= _FULL_SCAN_INTERVAL_SECONDS:
                effective_prefixes = None
                _LAST_FULL_SCAN_TS[root] = now_ts

    if allowed_date_prefixes is None and root.is_dir() and not is_unsafe_path(root):
        try:
            with os.scandir(root) as it:
                top_entries = list(it)
        except OSError as exc:
            _record_scanner_error("os_error", "Failed to scandir log root", root, exc, warn=True)
            top_entries = []
        for entry in top_entries:
            if entry.name.startswith("."):
                continue
            ep = Path(entry.path)
            if entry.is_symlink() or is_unsafe_path(ep):
                continue
            try:
                if entry.is_file(follow_symlinks=False) and entry.name.endswith(".jsonl"):
                    st = entry.stat(follow_symlinks=False)
                    age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
                    if -5.0 <= age <= max_lookback_seconds:
                        found.append((ep, st, max(0.0, age)))
                        seen_in_walk.add(ep)
                    continue
                if not entry.is_dir(follow_symlinks=False):
                    continue
                proj_st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                _record_scanner_error("os_error", "Failed to stat log entry", ep, exc)
                continue
            with _SCANNER_CACHE_LOCK:
                cached_proj = _CLAUDE_PROJ_DIR_CACHE.get(ep)
            if (
                cached_proj is not None
                and cached_proj[0] == proj_st.st_mtime_ns
                and (now_ts - cached_proj[1]) < _DIR_RESCAN_TTL_SECONDS
            ):
                for recent_p in cached_proj[2]:
                    if is_unsafe_path(recent_p):
                        continue
                    try:
                        st = recent_p.stat()
                    except OSError as exc:
                        _record_scanner_error("os_error", "Failed to stat cached log path", recent_p, exc)
                        continue
                    age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
                    if -5.0 <= age <= max_lookback_seconds:
                        found.append((recent_p, st, max(0.0, age)))
                        seen_in_walk.add(recent_p)
                continue
            proj_recent: list[Path] = []
            for path, st in active_cache.walk_jsonl(ep, now_ts=now_ts):
                if path.name.startswith("."):
                    continue
                age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
                if -5.0 <= age <= max_lookback_seconds:
                    found.append((path, st, max(0.0, age)))
                    seen_in_walk.add(path)
                    proj_recent.append(path)
            with _SCANNER_CACHE_LOCK:
                if len(_CLAUDE_PROJ_DIR_CACHE) >= _MAX_TRACKED_DIRS and ep not in _CLAUDE_PROJ_DIR_CACHE:
                    _CLAUDE_PROJ_DIR_CACHE.clear()
                _CLAUDE_PROJ_DIR_CACHE[ep] = (proj_st.st_mtime_ns, now_ts, proj_recent)
    else:
        for path, st in active_cache.walk_jsonl(root, allowed_date_prefixes=effective_prefixes, now_ts=now_ts):
            if path.name.startswith("."):
                continue
            age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
            if -5.0 <= age <= max_lookback_seconds:
                found.append((path, st, max(0.0, age)))
                seen_in_walk.add(path)

    with _SCANNER_CACHE_LOCK:
        known = list(_KNOWN_RECENT_PATHS.get(root, ())) if allowed_date_prefixes is not None else []
    stale_known: list[Path] = []
    if allowed_date_prefixes is not None and known:
        for prev_path in known:
            if prev_path in seen_in_walk:
                continue
            if is_unsafe_path(prev_path):
                stale_known.append(prev_path)
                continue
            try:
                st = prev_path.stat()
            except OSError as exc:
                _record_scanner_error("os_error", "Failed to stat known log path", prev_path, exc)
                stale_known.append(prev_path)
                continue
            age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
            if -5.0 <= age <= max_lookback_seconds:
                found.append((prev_path, st, max(0.0, age)))
                seen_in_walk.add(prev_path)
            else:
                stale_known.append(prev_path)

    if allowed_date_prefixes is not None:
        with _SCANNER_CACHE_LOCK:
            if len(_KNOWN_RECENT_PATHS) >= _MAX_TRACKED_ROOTS and root not in _KNOWN_RECENT_PATHS:
                _KNOWN_RECENT_PATHS.clear()
            bucket = _KNOWN_RECENT_PATHS.setdefault(root, set())
            for stale in stale_known:
                bucket.discard(stale)
            bucket.update(seen_in_walk)

    found.sort(key=lambda item: item[2])
    return found


class AntigravityDirCache:
    """Caches Antigravity conversation subdirectories by root ``mtime_ns`` with periodic TTL."""

    _COLD_AGE_SECONDS = 3600.0
    _COLD_SWEEP_SECONDS = 60.0

    def __init__(self, rescan_ttl: float = _DIR_RESCAN_TTL_SECONDS) -> None:
        self._root: Path | None = None
        self._mtime_ns: int = -1
        self._last_scan_ts: float = -1.0
        self._rescan_ttl = rescan_ttl
        self._conv_dirs: list[tuple[str, Path]] = []
        self._cold_convs: set[str] = set()
        self._very_cold_checked: dict[str, float] = {}

    def clear(self) -> None:
        self._root = None
        self._mtime_ns = -1
        self._last_scan_ts = -1.0
        self._conv_dirs = []
        self._cold_convs.clear()
        self._very_cold_checked.clear()

    def iter_recent(
        self,
        root: Path,
        now_utc: datetime,
        max_lookback_seconds: float,
    ) -> list[tuple[str, Path, os.stat_result, float]]:
        try:
            if not root.is_dir() or is_unsafe_path(root):
                return []
            root_st = root.stat()
        except OSError as exc:
            _record_scanner_error("os_error", "Failed to stat Antigravity root", root, exc, warn=True)
            return []

        now_ts = now_utc.timestamp()
        root_changed = self._root != root or self._mtime_ns != root_st.st_mtime_ns
        need_rescan = (
            root_changed
            or self._last_scan_ts < 0.0
            or (now_ts - self._last_scan_ts) >= self._rescan_ttl
        )
        if need_rescan:
            conv_dirs: list[tuple[str, Path]] = []
            try:
                with os.scandir(root) as it:
                    for entry in it:
                        if entry.name.startswith("."):
                            continue
                        conv_path = Path(entry.path)
                        try:
                            if entry.is_symlink() or is_unsafe_path(conv_path) or not entry.is_dir(follow_symlinks=False):
                                continue
                        except OSError:
                            continue
                        conv_dirs.append((entry.name, conv_path))
            except OSError as exc:
                _record_scanner_error("os_error", "Failed to scandir Antigravity root", root, exc, warn=True)
                return []
            self._root = root
            self._mtime_ns = root_st.st_mtime_ns
            self._last_scan_ts = now_ts
            self._conv_dirs = conv_dirs
            self._cold_convs.clear()
            if root_changed:
                self._very_cold_checked.clear()
            else:
                active_names = {name for name, _ in conv_dirs}
                for stale_name in [k for k in self._very_cold_checked if k not in active_names]:
                    self._very_cold_checked.pop(stale_name, None)

        found: list[tuple[str, Path, os.stat_result, float]] = []
        for conv_name, conv_dir in self._conv_dirs:
            if not need_rescan and conv_name in self._cold_convs:
                continue
            cold_checked = self._very_cold_checked.get(conv_name)
            if cold_checked is not None and (now_ts - cold_checked) < self._COLD_SWEEP_SECONDS:
                self._cold_convs.add(conv_name)
                continue
            sys_gen = conv_dir / ".system_generated"
            logs_dir = sys_gen / "logs"
            transcript = logs_dir / "transcript.jsonl"
            if is_unsafe_path(sys_gen) or is_unsafe_path(logs_dir) or is_unsafe_path(transcript):
                self._cold_convs.add(conv_name)
                continue
            try:
                st = transcript.stat()
            except OSError:
                self._cold_convs.add(conv_name)
                continue
            age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
            if -5.0 <= age <= max_lookback_seconds:
                self._very_cold_checked.pop(conv_name, None)
                found.append((conv_name, transcript, st, max(0.0, age)))
            else:
                self._cold_convs.add(conv_name)
                if age > self._COLD_AGE_SECONDS:
                    self._very_cold_checked[conv_name] = now_ts
                else:
                    self._very_cold_checked.pop(conv_name, None)
        found.sort(key=lambda item: item[3])
        return found
