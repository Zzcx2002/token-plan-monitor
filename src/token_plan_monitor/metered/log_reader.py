"""Passive read-only incremental reader for local Coding Agent session JSONL logs.

Reads token usage records without requiring proxy configuration:
- Claude Code: ``~/.claude/projects/**/*.jsonl``
- Codex: ``~/.codex/sessions/**/*.jsonl``

Maintains in-memory ``(mtime_ns, byte_offset)`` cursors, never writes or locks
agent files, and strips all message/prompt text immediately during parsing.
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..core.agent_log_common import (
    MtimeDirCache,
    codex_date_prefixes,
    default_agent_log_roots,
    is_unsafe_path,
)
from ..core.atomic_io import atomic_write_json
from .log_line_parsers import (
    ANTIGRAVITY_LOG_ACCOUNT_ID as ANTIGRAVITY_LOG_ACCOUNT_ID,
)
from .log_line_parsers import (
    CLAUDE_LOG_ACCOUNT_ID as CLAUDE_LOG_ACCOUNT_ID,
)
from .log_line_parsers import (
    CODEX_LOG_ACCOUNT_ID as CODEX_LOG_ACCOUNT_ID,
)
from .log_line_parsers import (
    LOCAL_LOG_ACCOUNT_IDS as LOCAL_LOG_ACCOUNT_IDS,
)
from .log_line_parsers import (
    parse_antigravity_line,
    parse_claude_line,
    parse_codex_line,
    parse_codex_line_with_state,
)
from .log_scan_state import CursorLRU, merge_cursor_entries
from .models import (
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
)
from .pricing import ModelPriceRule

_parse_claude_line = parse_claude_line
_parse_codex_line = parse_codex_line
_parse_codex_line_with_state = parse_codex_line_with_state
_parse_antigravity_line = parse_antigravity_line

logger = logging.getLogger(__name__)
MAX_FILES_PER_ROOT = 200
MAX_READ_BYTES_PER_FILE = 1024 * 1024
MAX_PERSISTED_CURSORS = 1000
MAX_TRACKED_CURSORS = MAX_PERSISTED_CURSORS
_DIR_CACHE_TTL_SECONDS = 15.0
_FULL_CODEX_SCAN_SECONDS = 60.0


@dataclass
class _FileCursor:
    mtime_ns: int
    offset: int
    last_model: str = ""
    last_total_tokens: int = -1
    inode: int = 0


class MeteredLogReader:
    """Incrementally tails Claude Code and Codex JSONL session logs for token usage."""

    def __init__(
        self,
        *,
        claude_root: Path | None = None,
        codex_root: Path | None = None,
        antigravity_root: Path | None = None,
        pricing_overrides: Callable[[], tuple[ModelPriceRule, ...]] | None = None,
        cursor_path: Path | None = None,
        dir_cache: MtimeDirCache | None = None,
    ) -> None:
        default_claude, default_codex, default_antigravity = default_agent_log_roots()
        self.claude_root = claude_root or default_claude
        self.codex_root = codex_root or default_codex
        self.antigravity_root = antigravity_root or default_antigravity
        self._pricing_overrides = pricing_overrides or (lambda: ())
        self._cursor_path = cursor_path
        self._cursors: CursorLRU[_FileCursor] = CursorLRU(MAX_TRACKED_CURSORS)
        self._dir_cache: dict[tuple[str, Path], tuple[int, float, list[Path]]] = {}
        self._cold_agy_stats: dict[Path, tuple[os.stat_result, float]] = {}
        self._mtime_dir_cache = dir_cache if dir_cache is not None else MtimeDirCache()
        self._last_codex_full_scan: float = -1.0
        self._codex_root_mtime_ns: int = -1
        self._cursors_dirty: bool = False
        self._load_cursors()

    def _set_cursor(self, path: Path, cursor: _FileCursor) -> None:
        self._cursors.touch(path, cursor)

    def _load_cursors(self) -> None:
        if self._cursor_path is None:
            return
        try:
            raw = json.loads(self._cursor_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        entries = raw.get("cursors")
        if not isinstance(entries, dict):
            return
        # Persisted payload is newest-mtime first; insert oldest first so LRU
        # eviction (if the disk cap exceeds MAX_TRACKED_CURSORS) drops oldest.
        for raw_path, info in reversed(list(entries.items())):
            if not isinstance(raw_path, str) or not isinstance(info, dict):
                continue
            mtime_ns = info.get("mtime_ns")
            offset = info.get("offset")
            if (
                isinstance(mtime_ns, int) and not isinstance(mtime_ns, bool) and mtime_ns >= 0
                and isinstance(offset, int) and not isinstance(offset, bool) and offset >= 0
            ):
                last_model = info.get("last_model")
                last_total = info.get("last_total_tokens")
                inode = info.get("inode")
                self._set_cursor(
                    Path(raw_path),
                    _FileCursor(
                        mtime_ns=mtime_ns,
                        offset=offset,
                        last_model=last_model if isinstance(last_model, str) else "",
                        last_total_tokens=(
                            last_total
                            if isinstance(last_total, int) and not isinstance(last_total, bool)
                            else -1
                        ),
                        inode=(
                            inode
                            if isinstance(inode, int) and not isinstance(inode, bool) and inode >= 0
                            else 0
                        ),
                    ),
                )

    def _save_cursors(self) -> None:
        if self._cursor_path is None:
            return
        current = {
            str(p): {
                "mtime_ns": cur.mtime_ns,
                "offset": cur.offset,
                "last_model": cur.last_model,
                "last_total_tokens": cur.last_total_tokens,
                "inode": cur.inode,
            }
            for p, cur in self._cursors.items()
        }
        payload = {
            "v": 1,
            "cursors": merge_cursor_entries(self._cursor_path, current, MAX_PERSISTED_CURSORS),
        }
        try:
            atomic_write_json(
                self._cursor_path,
                payload,
                indent=None,
                separators=(",", ":"),
                fsync=False,
            )
        except OSError:
            logger.warning("Could not persist log reader cursors")

    def poll(
        self,
        config: MeteredLogReaderConfig,
        *,
        commit: bool = True,
    ) -> list[MeteredLedgerEvent]:
        if not config.enabled:
            return []
        overrides = self._pricing_overrides()
        events: list[MeteredLedgerEvent] = []
        dirty = False
        if config.claude_enabled:
            evs, d1 = self._scan_root(self.claude_root, kind="claude", overrides=overrides)
            events.extend(evs)
            dirty = dirty or d1
        if config.codex_enabled:
            evs, d2 = self._scan_root(self.codex_root, kind="codex", overrides=overrides)
            events.extend(evs)
            dirty = dirty or d2
        if config.antigravity_enabled:
            evs, d3 = self._scan_antigravity_root(self.antigravity_root, overrides=overrides)
            events.extend(evs)
            dirty = dirty or d3
        if dirty:
            self._cursors_dirty = True
            if commit:
                self.commit_cursors()
        return events

    def commit_cursors(self) -> None:
        """Persist updated cursors to disk when dirty."""
        if self._cursors_dirty:
            self._save_cursors()
            self._cursors_dirty = False

    def snapshot_cursors(self) -> OrderedDict[Path, _FileCursor]:
        """Return a shallow copy of in-memory cursors for rollback on persist failure."""
        return self._cursors.snapshot()

    def restore_cursors(self, snapshot: OrderedDict[Path, _FileCursor]) -> None:
        """Restore in-memory cursors after a failed downstream event persist."""
        self._cursors.restore(snapshot)
        self._cursors_dirty = False

    def _scan_antigravity_root(
        self,
        root: Path,
        *,
        overrides: tuple[ModelPriceRule, ...],
    ) -> tuple[list[MeteredLedgerEvent], bool]:
        """Scan only ``<conv_id>/.system_generated/logs/transcript.jsonl`` (never transcript_full.jsonl)."""
        try:
            if not root.is_dir() or is_unsafe_path(root):
                return [], False
            root_st = root.stat()
            now_mono = time.monotonic()
            now_wall = time.time()
            cached = self._dir_cache.get(("antigravity", root))
            stat_pairs: list[tuple[Path, os.stat_result]] = []
            if cached is not None and cached[0] == root_st.st_mtime_ns and (now_mono - cached[1]) < _DIR_CACHE_TTL_SECONDS:
                for transcript in cached[2]:
                    try:
                        if (
                            is_unsafe_path(transcript.parent.parent.parent)
                            or is_unsafe_path(transcript.parent.parent)
                            or is_unsafe_path(transcript.parent)
                            or is_unsafe_path(transcript)
                        ):
                            continue
                        cold_entry = self._cold_agy_stats.get(transcript)
                        if cold_entry is not None and (now_mono - cold_entry[1]) < _FULL_CODEX_SCAN_SECONDS:
                            stat_pairs.append((transcript, cold_entry[0]))
                            continue
                        if not transcript.is_file():
                            self._cold_agy_stats.pop(transcript, None)
                            continue
                        tr_st = transcript.stat()
                        if (now_wall - (tr_st.st_mtime_ns / 1_000_000_000.0)) > MtimeDirCache.COLD_AGE_SECONDS:
                            self._cold_agy_stats[transcript] = (tr_st, now_mono)
                        else:
                            self._cold_agy_stats.pop(transcript, None)
                        stat_pairs.append((transcript, tr_st))
                    except OSError:
                        continue
            else:
                cached_paths: list[Path] = []
                for entry in root.iterdir():
                    try:
                        if is_unsafe_path(entry) or not entry.is_dir():
                            continue
                        sys_gen = entry / ".system_generated"
                        logs_dir = sys_gen / "logs"
                        transcript = logs_dir / "transcript.jsonl"
                        if (
                            is_unsafe_path(sys_gen)
                            or is_unsafe_path(logs_dir)
                            or is_unsafe_path(transcript)
                        ):
                            continue
                        cached_paths.append(transcript)
                        cold_entry = self._cold_agy_stats.get(transcript)
                        if cold_entry is not None and (now_mono - cold_entry[1]) < _FULL_CODEX_SCAN_SECONDS:
                            stat_pairs.append((transcript, cold_entry[0]))
                            continue
                        if not transcript.is_file():
                            self._cold_agy_stats.pop(transcript, None)
                            continue
                        tr_st = transcript.stat()
                        if (now_wall - (tr_st.st_mtime_ns / 1_000_000_000.0)) > MtimeDirCache.COLD_AGE_SECONDS:
                            self._cold_agy_stats[transcript] = (tr_st, now_mono)
                        else:
                            self._cold_agy_stats.pop(transcript, None)
                        stat_pairs.append((transcript, tr_st))
                    except OSError:
                        continue
                live_paths = set(cached_paths)
                for stale_path in [p for p in self._cold_agy_stats if p not in live_paths]:
                    self._cold_agy_stats.pop(stale_path, None)
                self._dir_cache[("antigravity", root)] = (root_st.st_mtime_ns, now_mono, cached_paths)
            stat_pairs.sort(key=lambda pair: pair[1].st_mtime_ns, reverse=True)
            candidates = stat_pairs[:MAX_FILES_PER_ROOT]
        except OSError:
            return [], False
        return self._scan_candidates(candidates, kind="antigravity", overrides=overrides)

    def _scan_root(
        self,
        root: Path,
        *,
        kind: str,
        overrides: tuple[ModelPriceRule, ...],
    ) -> tuple[list[MeteredLedgerEvent], bool]:
        try:
            if not root.is_dir() or is_unsafe_path(root):
                return [], False
            root_st = root.stat()
            now_mono = time.monotonic()
            prefixes: tuple[str, ...] | None = None
            if kind == "codex":
                if (
                    self._last_codex_full_scan >= 0.0
                    and (
                        self._codex_root_mtime_ns == root_st.st_mtime_ns
                        and (now_mono - self._last_codex_full_scan) < _FULL_CODEX_SCAN_SECONDS
                    )
                ):
                    prefixes = codex_date_prefixes(datetime.now(UTC))
                else:
                    self._last_codex_full_scan = now_mono
                    self._codex_root_mtime_ns = root_st.st_mtime_ns
            stat_pairs = self._mtime_dir_cache.walk_jsonl(root, allowed_date_prefixes=prefixes)
            stat_pairs.sort(key=lambda pair: pair[1].st_mtime_ns, reverse=True)
            candidates = stat_pairs[:MAX_FILES_PER_ROOT]
        except OSError:
            return [], False
        return self._scan_candidates(candidates, kind=kind, overrides=overrides)

    def _scan_candidates(
        self,
        candidates: list[tuple[Path, os.stat_result]],
        *,
        kind: str,
        overrides: tuple[ModelPriceRule, ...],
    ) -> tuple[list[MeteredLedgerEvent], bool]:

        events: list[MeteredLedgerEvent] = []
        dirty = False
        for path, st in candidates:
            cursor = self._cursors.get(path)
            inode_unchanged = not (
                cursor is not None and cursor.inode and st.st_ino and cursor.inode != st.st_ino
            )
            if (
                cursor is not None
                and inode_unchanged
                and cursor.mtime_ns == st.st_mtime_ns
                and cursor.offset >= st.st_size
            ):
                continue
            start_offset = 0
            last_model = ""
            last_total = -1
            if cursor is not None and inode_unchanged and cursor.offset <= st.st_size:
                start_offset = cursor.offset
                last_model = cursor.last_model
                last_total = cursor.last_total_tokens
            try:
                with path.open("rb") as handle:
                    handle.seek(start_offset)
                    chunk = handle.read(MAX_READ_BYTES_PER_FILE)
                    new_offset = handle.tell()
                    last_nl = chunk.rfind(b"\n")
                    if last_nl < 0:
                        if len(chunk) == 0 and start_offset == st.st_size:
                            self._set_cursor(
                                path,
                                _FileCursor(
                                    mtime_ns=st.st_mtime_ns,
                                    offset=start_offset,
                                    last_model=last_model,
                                    last_total_tokens=last_total,
                                    inode=st.st_ino,
                                ),
                            )
                            dirty = True
                            continue
                        if len(chunk) < MAX_READ_BYTES_PER_FILE:
                            continue
                        skipped_to = start_offset + len(chunk)
                        while True:
                            more = handle.read(MAX_READ_BYTES_PER_FILE)
                            if not more:
                                break
                            nl_idx = more.find(b"\n")
                            if nl_idx >= 0:
                                skipped_to += nl_idx + 1
                                break
                            skipped_to += len(more)
                        logger.warning(
                            "Skipped oversized log line (>%d bytes) in %s",
                            MAX_READ_BYTES_PER_FILE,
                            path.name,
                        )
                        self._set_cursor(
                            path,
                            _FileCursor(
                                mtime_ns=st.st_mtime_ns,
                                offset=skipped_to,
                                last_model=last_model,
                                last_total_tokens=last_total,
                                inode=st.st_ino,
                            ),
                        )
                        dirty = True
                        continue
            except OSError:
                continue

            complete = chunk[: last_nl + 1]
            consumed_offset = start_offset + len(complete)

            fallback_ts = datetime.fromtimestamp(st.st_mtime, tz=UTC)
            line_offset = start_offset
            for raw_bytes in complete[:-1].split(b"\n"):
                line_len = len(raw_bytes) + 1
                raw_line = raw_bytes.decode("utf-8", errors="replace").rstrip("\r")
                if raw_line.strip():
                    if kind == "claude":
                        ev = _parse_claude_line(
                            raw_line,
                            path=path,
                            offset_hint=line_offset,
                            overrides=overrides,
                            fallback_ts=fallback_ts,
                        )
                    elif kind == "antigravity":
                        conv_id = path.parent.parent.parent.name
                        ev = _parse_antigravity_line(
                            raw_line,
                            path=path,
                            conv_id=conv_id,
                            offset_hint=line_offset,
                            overrides=overrides,
                            fallback_ts=fallback_ts,
                        )
                    else:
                        ev, last_model, last_total = _parse_codex_line_with_state(
                            raw_line,
                            path=path,
                            offset_hint=line_offset,
                            overrides=overrides,
                            fallback_model=last_model,
                            last_total_tokens=last_total,
                            fallback_ts=fallback_ts,
                        )
                    if ev is not None:
                        events.append(ev)
                line_offset += line_len
            self._set_cursor(
                path,
                _FileCursor(
                    mtime_ns=st.st_mtime_ns,
                    offset=min(consumed_offset, new_offset),
                    last_model=last_model,
                    last_total_tokens=last_total,
                    inode=st.st_ino,
                ),
            )
            dirty = True
        return events, dirty
