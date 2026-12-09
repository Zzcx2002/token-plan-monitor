"""Directory scanning, mtime caching, and bounded JSONL readers for agent logs."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..core.agent_log_common import is_unsafe_path, safe_walk_jsonl

MAX_HEAD_CAP_BYTES = 262144  # 256 KiB
_DIR_RESCAN_TTL_SECONDS = 8.0
_FULL_SCAN_INTERVAL_SECONDS = 30.0
_MAX_TRACKED_ROOTS = 16
_KNOWN_RECENT_PATHS: dict[Path, set[Path]] = {}
_LAST_FULL_SCAN_TS: dict[Path, float] = {}


def _decode_jsonl_bytes(chunk: bytes, *, skip_first_partial: bool) -> list[dict[str, Any]]:
    raw_lines = [ln for ln in chunk.splitlines() if ln.strip()]
    if skip_first_partial and len(raw_lines) > 1:
        raw_lines = raw_lines[1:]
    records: list[dict[str, Any]] = []
    for raw in raw_lines:
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeError):
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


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
    except OSError:
        return []
    return _decode_jsonl_bytes(chunk, skip_first_partial=size > max_bytes)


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
    except OSError:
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
        except (ValueError, UnicodeError):
            had_error = True
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records, len(raw_bytes), had_error


def _read_head_dicts(path: Path, max_bytes: int = 8192) -> list[dict[str, Any]]:
    """Read up to ``max_bytes`` (extending to line boundary up to 256 KB) from file head."""
    records, _, _ = read_head_dicts_checked(path, max_bytes)
    return records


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
    except OSError:
        return b""


def codex_date_prefixes(now_utc: datetime) -> tuple[str, ...]:
    """Return ``YYYY/MM/DD`` prefixes for yesterday, today, and tomorrow (UTC + local)."""
    now_local = now_utc.astimezone()
    dates = {
        (now_utc + timedelta(days=1)).date(),
        now_utc.date(),
        (now_utc - timedelta(days=1)).date(),
        (now_local + timedelta(days=1)).date(),
        now_local.date(),
        (now_local - timedelta(days=1)).date(),
    }
    return tuple(sorted(d.strftime("%Y/%m/%d") for d in dates))


def iter_recent_jsonl(
    root: Path,
    now_utc: datetime,
    max_lookback_seconds: float,
    *,
    allowed_date_prefixes: tuple[str, ...] | None = None,
) -> list[tuple[Path, os.stat_result, float]]:
    """Walk ``root`` safely via ``safe_walk_jsonl`` and return recent ``*.jsonl`` files."""
    found: list[tuple[Path, os.stat_result, float]] = []
    seen_in_walk: set[Path] = set()
    now_ts = now_utc.timestamp()

    effective_prefixes = allowed_date_prefixes
    if allowed_date_prefixes is not None:
        last_full = _LAST_FULL_SCAN_TS.get(root)
        if last_full is None:
            if len(_LAST_FULL_SCAN_TS) >= _MAX_TRACKED_ROOTS and root not in _LAST_FULL_SCAN_TS:
                _LAST_FULL_SCAN_TS.clear()
                _KNOWN_RECENT_PATHS.clear()
            _LAST_FULL_SCAN_TS[root] = now_ts
        elif (now_ts - last_full) >= _FULL_SCAN_INTERVAL_SECONDS:
            effective_prefixes = None
            _LAST_FULL_SCAN_TS[root] = now_ts

    for path, st in safe_walk_jsonl(root, allowed_date_prefixes=effective_prefixes):
        if path.name.startswith("."):
            continue
        age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
        if -5.0 <= age <= max_lookback_seconds:
            found.append((path, st, max(0.0, age)))
            seen_in_walk.add(path)

    known = _KNOWN_RECENT_PATHS.get(root)
    if allowed_date_prefixes is not None and known:
        for prev_path in list(known):
            if prev_path in seen_in_walk:
                continue
            if is_unsafe_path(prev_path):
                known.discard(prev_path)
                continue
            try:
                st = prev_path.stat()
            except OSError:
                known.discard(prev_path)
                continue
            age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
            if -5.0 <= age <= max_lookback_seconds:
                found.append((prev_path, st, max(0.0, age)))
                seen_in_walk.add(prev_path)
            else:
                known.discard(prev_path)

    if allowed_date_prefixes is not None:
        if len(_KNOWN_RECENT_PATHS) >= _MAX_TRACKED_ROOTS and root not in _KNOWN_RECENT_PATHS:
            _KNOWN_RECENT_PATHS.clear()
        bucket = _KNOWN_RECENT_PATHS.setdefault(root, set())
        bucket.update(seen_in_walk)

    found.sort(key=lambda item: item[2])
    return found


class AntigravityDirCache:
    """Caches Antigravity conversation subdirectories by root ``mtime_ns`` with periodic TTL."""

    def __init__(self, rescan_ttl: float = _DIR_RESCAN_TTL_SECONDS) -> None:
        self._root: Path | None = None
        self._mtime_ns: int = -1
        self._last_scan_ts: float = -1.0
        self._rescan_ttl = rescan_ttl
        self._conv_dirs: list[tuple[str, Path]] = []

    def clear(self) -> None:
        self._root = None
        self._mtime_ns = -1
        self._last_scan_ts = -1.0
        self._conv_dirs = []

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
        except OSError:
            return []

        now_ts = now_utc.timestamp()
        need_rescan = (
            self._root != root
            or self._mtime_ns != root_st.st_mtime_ns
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
            except OSError:
                return []
            self._root = root
            self._mtime_ns = root_st.st_mtime_ns
            self._last_scan_ts = now_ts
            self._conv_dirs = conv_dirs

        found: list[tuple[str, Path, os.stat_result, float]] = []
        for conv_name, conv_dir in self._conv_dirs:
            transcript = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
            if is_unsafe_path(transcript):
                continue
            try:
                st = transcript.stat()
            except OSError:
                continue
            age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
            if -5.0 <= age <= max_lookback_seconds:
                found.append((conv_name, transcript, st, max(0.0, age)))
        found.sort(key=lambda item: item[3])
        return found
