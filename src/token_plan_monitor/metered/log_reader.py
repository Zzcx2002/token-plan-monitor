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
import stat
import time
from collections import OrderedDict
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import (
    AgyRootTierTracker,
    MtimeDirCache,
    codex_date_prefixes,
    default_agent_log_roots,
    default_hermes_db_paths,
    default_openclaw_roots,
    default_sqlite_agent_db_paths,
    is_unsafe_path,
)
from ..core.atomic_io import atomic_write_json
from ..core.orca_discovery import OrcaDiscoveredRoots, OrcaDiscoveryCache, OrcaSessionIndex
from .hermes_sqlite_reader import HermesDbCursor, HermesSqliteTokenReader
from .log_line_parsers import (
    parse_antigravity_line,
    parse_claude_line,
    parse_codex_line,
    parse_codex_line_with_state,
    parse_openclaw_line,
)
from .log_scan_state import CursorLRU, merge_cursor_entries
from .log_sources import (
    ANTIGRAVITY_LOG_ACCOUNT_ID as ANTIGRAVITY_LOG_ACCOUNT_ID,
)
from .log_sources import (
    CLAUDE_LOG_ACCOUNT_ID as CLAUDE_LOG_ACCOUNT_ID,
)
from .log_sources import (
    CODEX_LOG_ACCOUNT_ID as CODEX_LOG_ACCOUNT_ID,
)
from .log_sources import (
    HERMES_LOG_ACCOUNT_ID as HERMES_LOG_ACCOUNT_ID,
)
from .log_sources import (
    LOCAL_LOG_ACCOUNT_IDS as LOCAL_LOG_ACCOUNT_IDS,
)
from .log_sources import (
    MIMOCODE_LOG_ACCOUNT_ID as MIMOCODE_LOG_ACCOUNT_ID,
)
from .log_sources import (
    OPENCLAW_LOG_ACCOUNT_ID as OPENCLAW_LOG_ACCOUNT_ID,
)
from .log_sources import (
    OPENCODE_LOG_ACCOUNT_ID as OPENCODE_LOG_ACCOUNT_ID,
)
from .models import (
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
)
from .pricing import ModelPriceRule
from .sqlite_log_reader import SqliteDbCursor, SqliteSessionTokenReader

_parse_claude_line = parse_claude_line
_parse_codex_line = parse_codex_line
_parse_codex_line_with_state = parse_codex_line_with_state
_parse_antigravity_line = parse_antigravity_line
_parse_openclaw_line = parse_openclaw_line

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

    CURSOR_SAVE_MIN_INTERVAL_SECONDS = 12.0

    def __init__(
        self,
        *,
        claude_root: Path | None = None,
        codex_root: Path | None = None,
        antigravity_root: Path | None = None,
        pricing_overrides: Callable[[], tuple[ModelPriceRule, ...]] | None = None,
        cursor_path: Path | None = None,
        dir_cache: MtimeDirCache | None = None,
        orca_discovery: OrcaDiscoveryCache | None = None,
        mimocode_db_paths: tuple[Path, ...] | None = None,
        opencode_db_paths: tuple[Path, ...] | None = None,
        hermes_db_paths: tuple[Path, ...] | None = None,
        openclaw_roots: tuple[Path, ...] | None = None,
        local_proxy_ports: Callable[[], Collection[int]] | None = None,
    ) -> None:
        use_auto_discovery = (
            claude_root is None and codex_root is None and antigravity_root is None
            and openclaw_roots is None and hermes_db_paths is None
        )
        default_claude, default_codex, default_antigravity = default_agent_log_roots()
        self.claude_root = claude_root or default_claude
        self.codex_root = codex_root or default_codex
        self.antigravity_root = antigravity_root or default_antigravity
        self._pricing_overrides = pricing_overrides or (lambda: ())
        self._cursor_path = cursor_path
        self._orca_discovery = (
            orca_discovery
            if orca_discovery is not None
            else (OrcaDiscoveryCache() if use_auto_discovery else None)
        )
        self._use_default_sqlite = use_auto_discovery
        self._explicit_mimocode_dbs = mimocode_db_paths
        self._explicit_opencode_dbs = opencode_db_paths
        self._explicit_hermes_dbs = hermes_db_paths
        self._explicit_openclaw_roots = openclaw_roots
        self._local_proxy_ports = local_proxy_ports or (lambda: ())
        self._sqlite_reader = SqliteSessionTokenReader()
        self._hermes_reader = HermesSqliteTokenReader()
        self._cursors: CursorLRU[_FileCursor] = CursorLRU(MAX_TRACKED_CURSORS)
        self._dir_cache: dict[tuple[str, Path], tuple[int, float, list[Path]]] = {}
        self._cold_agy_stats: dict[Path, tuple[os.stat_result, float]] = {}
        self._agy_tier_tracker = AgyRootTierTracker()
        self._mtime_dir_cache = dir_cache if dir_cache is not None else MtimeDirCache()
        self._last_codex_full_scan: dict[Path, float] = {}
        self._codex_root_mtime_ns: dict[Path, int] = {}
        self._cursors_dirty: bool = False
        self._last_cursor_save_mono: float = -1e9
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
        self._sqlite_reader.load_cursors(raw.get("sqlite_cursors"))
        self._hermes_reader.load_cursors(raw.get("hermes_cursors"))
        entries = raw.get("cursors")
        if not isinstance(entries, dict):
            return
        for raw_path, info in reversed(list(entries.items())):
            if not isinstance(raw_path, str) or not isinstance(info, dict):
                continue
            mtime_ns, offset = info.get("mtime_ns"), info.get("offset")
            if (
                isinstance(mtime_ns, int) and not isinstance(mtime_ns, bool) and mtime_ns >= 0
                and isinstance(offset, int) and not isinstance(offset, bool) and offset >= 0
            ):
                last_model = info.get("last_model")
                last_total, inode = info.get("last_total_tokens"), info.get("inode")
                self._set_cursor(
                    Path(raw_path),
                    _FileCursor(
                        mtime_ns=mtime_ns,
                        offset=offset,
                        last_model=last_model if isinstance(last_model, str) else "",
                        last_total_tokens=last_total if isinstance(last_total, int) and not isinstance(last_total, bool) else -1,
                        inode=inode if isinstance(inode, int) and not isinstance(inode, bool) and inode >= 0 else 0,
                    ),
                )

    def _save_cursors(self) -> None:
        if self._cursor_path is None:
            return
        current = {
            str(p): {
                "mtime_ns": c.mtime_ns, "offset": c.offset, "last_model": c.last_model,
                "last_total_tokens": c.last_total_tokens, "inode": c.inode,
            }
            for p, c in self._cursors.items()
        }
        payload: dict[str, object] = {
            "v": 1,
            "cursors": merge_cursor_entries(self._cursor_path, current, MAX_PERSISTED_CURSORS),
        }
        if sqlite_cur := self._sqlite_reader.dump_cursors():
            payload["sqlite_cursors"] = sqlite_cur
        if hermes_cur := self._hermes_reader.dump_cursors():
            payload["hermes_cursors"] = hermes_cur
        try:
            atomic_write_json(self._cursor_path, payload, indent=None, separators=(",", ":"), fsync=False)
        except OSError:
            logger.warning("Could not persist log reader cursors")

    @staticmethod
    def _dedup_roots(roots: list[Path]) -> list[Path]:
        out: list[Path] = []
        seen: set[str] = set()
        for r in roots:
            raw = str(r)
            norm = os.path.normpath(raw if r.is_absolute() else os.path.abspath(raw))
            key = os.path.normcase(norm).replace("\\", "/").rstrip("/")
            if key not in seen:
                seen.add(key)
                out.append(r)
        return out

    @staticmethod
    def _resolve_file_host(
        path: Path,
        *,
        kind: str,
        orca_index: OrcaSessionIndex | None,
        root_is_orca: bool,
    ) -> str | None:
        if root_is_orca:
            return "orca"
        if orca_index is None:
            return None
        if orca_index.is_orca_managed_path(path):
            return "orca"
        if kind == "claude":
            sid = path.parent.parent.name if path.parent.name == "subagents" else path.stem
            if orca_index.lookup_by_native_id("claude_code", sid) is not None:
                return "orca"
        elif kind == "codex":
            stem = path.stem
            if orca_index.lookup_by_native_id("codex", stem) is not None:
                return "orca"
            if len(stem) >= 36 and orca_index.lookup_by_native_id("codex", stem[-36:]) is not None:
                return "orca"
        elif kind == "antigravity":
            conv_id = path.parent.parent.parent.name
            if orca_index.lookup_by_native_id("antigravity", conv_id) is not None:
                return "orca"
        elif kind == "openclaw":
            if orca_index.lookup_by_native_id("openclaw", path.stem) is not None:
                return "orca"
        return None

    def _collect_db_paths(
        self,
        explicit: tuple[Path, ...] | None,
        defaults: tuple[Path, ...],
        orca_paths: tuple[Path, ...],
    ) -> tuple[list[Path], set[str]]:
        if explicit is not None:
            return self._dedup_roots(list(explicit)), set()
        dbs: list[Path] = []
        default_keys: set[str] = set()
        if self._use_default_sqlite:
            for p in defaults:
                dbs.append(p)
                default_keys.add(str(p).replace("\\", "/").lower())
        dbs.extend(orca_paths)
        return self._dedup_roots(dbs), default_keys

    def poll(
        self,
        config: MeteredLogReaderConfig,
        *,
        commit: bool = True,
        proxy_ports: Collection[int] | None = None,
    ) -> list[MeteredLedgerEvent]:
        if not config.enabled:
            return []
        overrides = self._pricing_overrides()
        orca_roots: OrcaDiscoveredRoots | None = None
        orca_index: OrcaSessionIndex | None = None
        if config.orca_enabled and self._orca_discovery is not None:
            orca_roots, orca_index = self._orca_discovery.refresh_index()

        events: list[MeteredLedgerEvent] = []
        dirty = False
        if config.claude_enabled:
            c_roots = [self.claude_root, *(orca_roots.claude_project_roots if orca_roots else ())]
            for idx, r in enumerate(self._dedup_roots(c_roots)):
                evs, d1 = self._scan_root(r, kind="claude", overrides=overrides, orca_index=orca_index, root_is_orca=(idx > 0))
                events.extend(evs)
                dirty = dirty or d1
        if config.codex_enabled:
            x_roots = [self.codex_root, *(orca_roots.codex_session_roots if orca_roots else ())]
            for idx, r in enumerate(self._dedup_roots(x_roots)):
                evs, d2 = self._scan_root(r, kind="codex", overrides=overrides, orca_index=orca_index, root_is_orca=(idx > 0))
                events.extend(evs)
                dirty = dirty or d2
        if config.antigravity_enabled:
            base_agy = self._dedup_roots([self.antigravity_root])
            base_agy_keys = {
                os.path.normcase(os.path.normpath(str(p))).replace("\\", "/").rstrip("/")
                for p in base_agy
            }
            orca_agy_all = [
                p for p in self._dedup_roots(list(orca_roots.antigravity_brain_roots) if orca_roots else [])
                if os.path.normcase(os.path.normpath(str(p))).replace("\\", "/").rstrip("/") not in base_agy_keys
            ]
            agy_parent = (
                (orca_index.orca_user_data_dir / "agy-sessions")
                if (orca_index is not None and orca_index.orca_user_data_dir is not None)
                else None
            )
            due_orca_agy = self._agy_tier_tracker.select_due_roots(
                orca_agy_all,
                hot_roots=orca_roots.hot_antigravity_brain_roots if orca_roots else (),
                parent_dir=agy_parent,
            )
            for r in base_agy:
                evs, d3 = self._scan_antigravity_root(r, overrides=overrides, orca_index=orca_index, root_is_orca=False)
                events.extend(evs)
                dirty = dirty or d3
            for r in due_orca_agy:
                evs, d3 = self._scan_antigravity_root(r, overrides=overrides, orca_index=orca_index, root_is_orca=True)
                events.extend(evs)
                dirty = dirty or d3
        if config.openclaw_enabled:
            base_oc = list(self._explicit_openclaw_roots) if self._explicit_openclaw_roots is not None else (
                list(default_openclaw_roots()) if self._use_default_sqlite else []
            )
            oc_base_keys = {str(p).replace("\\", "/").lower() for p in base_oc}
            oc_roots = [*base_oc, *(orca_roots.openclaw_roots if (orca_roots and self._explicit_openclaw_roots is None) else ())]
            for r in self._dedup_roots(oc_roots):
                is_orca_oc = self._explicit_openclaw_roots is None and str(r).replace("\\", "/").lower() not in oc_base_keys
                evs, d4 = self._scan_root(r, kind="openclaw", overrides=overrides, orca_index=orca_index, root_is_orca=is_orca_oc)
                events.extend(evs)
                dirty = dirty or d4

        def_m, def_o = default_sqlite_agent_db_paths()
        for enabled, explicit, defaults, orca_dbs, kind in (
            (config.mimocode_enabled, self._explicit_mimocode_dbs, (def_m,), orca_roots.mimocode_db_paths if orca_roots else (), "mimo_code"),
            (config.opencode_enabled, self._explicit_opencode_dbs, (def_o,), orca_roots.opencode_db_paths if orca_roots else (), "opencode"),
        ):
            if not enabled:
                continue
            dbs, def_keys = self._collect_db_paths(explicit, defaults, orca_dbs)
            for db_p in dbs:
                is_orca_db = explicit is None and bool(def_keys) and str(db_p).replace("\\", "/").lower() not in def_keys
                evs, ds = self._sqlite_reader.poll_db(db_p, kind=kind, overrides=overrides, orca_index=orca_index, root_is_orca=is_orca_db)
                events.extend(evs)
                dirty = dirty or ds

        if config.hermes_enabled:
            h_dbs, h_def_keys = self._collect_db_paths(
                self._explicit_hermes_dbs, default_hermes_db_paths(), orca_roots.hermes_db_paths if orca_roots else (),
            )
            ports = proxy_ports if proxy_ports is not None else self._local_proxy_ports()
            for db_p in h_dbs:
                is_orca_db = self._explicit_hermes_dbs is None and bool(h_def_keys) and str(db_p).replace("\\", "/").lower() not in h_def_keys
                evs, dh = self._hermes_reader.poll_db(
                    db_p, overrides=overrides, orca_index=orca_index, root_is_orca=is_orca_db, local_proxy_ports=ports,
                )
                events.extend(evs)
                dirty = dirty or dh

        if dirty:
            self._cursors_dirty = True
            if commit:
                self.commit_cursors(force=True)
        return events

    def commit_cursors(self, *, force: bool = False) -> None:
        """Persist updated cursors to disk when dirty, throttled unless ``force=True``."""
        if not self._cursors_dirty:
            return
        now_mono = time.monotonic()
        if not force and (now_mono - self._last_cursor_save_mono) < self.CURSOR_SAVE_MIN_INTERVAL_SECONDS:
            return
        self._save_cursors()
        self._cursors_dirty = False
        self._last_cursor_save_mono = now_mono

    def close(self) -> None:
        """Flush any dirty cursors synchronously on monitor shutdown."""
        self.commit_cursors(force=True)

    def snapshot_cursors(
        self,
    ) -> tuple[OrderedDict[Path, _FileCursor], dict[Path, SqliteDbCursor], dict[Path, HermesDbCursor]]:
        """Return a shallow copy of in-memory cursors for rollback on persist failure."""
        return (
            self._cursors.snapshot(),
            self._sqlite_reader.snapshot_cursors(),
            self._hermes_reader.snapshot_cursors(),
        )

    def restore_cursors(self, snapshot: Any) -> None:
        """Restore in-memory cursors after a failed downstream event persist."""
        if isinstance(snapshot, tuple) and len(snapshot) == 3:
            self._cursors.restore(snapshot[0])
            self._sqlite_reader.restore_cursors(snapshot[1])
            self._hermes_reader.restore_cursors(snapshot[2])
        elif isinstance(snapshot, tuple) and len(snapshot) == 2:
            self._cursors.restore(snapshot[0])
            self._sqlite_reader.restore_cursors(snapshot[1])
        else:
            self._cursors.restore(snapshot)
        self._cursors_dirty = False

    def _scan_antigravity_root(
        self,
        root: Path,
        *,
        overrides: tuple[ModelPriceRule, ...],
        orca_index: OrcaSessionIndex | None = None,
        root_is_orca: bool = False,
    ) -> tuple[list[MeteredLedgerEvent], bool]:
        """Scan only ``<conv_id>/.system_generated/logs/transcript.jsonl`` (never transcript_full.jsonl)."""
        try:
            root_st = root.stat(follow_symlinks=False)
            if not stat.S_ISDIR(root_st.st_mode) or is_unsafe_path(root):
                return [], False
            now_mono = time.monotonic()
            now_wall = time.time()
            cached = self._dir_cache.get(("antigravity", root))
            stat_pairs: list[tuple[Path, os.stat_result]] = []
            if cached is not None and cached[0] == root_st.st_mtime_ns and (now_mono - cached[1]) < _DIR_CACHE_TTL_SECONDS:
                for transcript in cached[2]:
                    try:
                        cold_entry = self._cold_agy_stats.get(transcript)
                        if cold_entry is not None and (now_mono - cold_entry[1]) < _FULL_CODEX_SCAN_SECONDS:
                            stat_pairs.append((transcript, cold_entry[0]))
                            continue
                        tr_st = transcript.stat(follow_symlinks=False)
                        if not stat.S_ISREG(tr_st.st_mode) or is_unsafe_path(transcript):
                            self._cold_agy_stats.pop(transcript, None)
                            continue
                        if (now_wall - (tr_st.st_mtime_ns / 1_000_000_000.0)) > MtimeDirCache.COLD_AGE_SECONDS:
                            self._cold_agy_stats[transcript] = (tr_st, now_mono)
                        else:
                            self._cold_agy_stats.pop(transcript, None)
                        stat_pairs.append((transcript, tr_st))
                    except OSError:
                        self._cold_agy_stats.pop(transcript, None)
                        continue
            else:
                cached_paths: list[Path] = []
                for entry in root.iterdir():
                    try:
                        sys_gen = entry / ".system_generated"
                        logs_dir = sys_gen / "logs"
                        transcript = logs_dir / "transcript.jsonl"
                        cold_entry = self._cold_agy_stats.get(transcript)
                        if cold_entry is not None and (now_mono - cold_entry[1]) < _FULL_CODEX_SCAN_SECONDS:
                            cached_paths.append(transcript)
                            stat_pairs.append((transcript, cold_entry[0]))
                            continue
                        if is_unsafe_path(entry) or not entry.is_dir():
                            continue
                        if (
                            is_unsafe_path(sys_gen)
                            or is_unsafe_path(logs_dir)
                            or is_unsafe_path(transcript)
                        ):
                            continue
                        cached_paths.append(transcript)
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
                if self._cold_agy_stats:
                    root_prefix = os.path.normcase(os.path.normpath(str(root)))
                    if not root_prefix.endswith(os.sep):
                        root_prefix += os.sep
                    stale_paths = [
                        p
                        for p in self._cold_agy_stats
                        if p not in live_paths and os.path.normcase(str(p)).startswith(root_prefix)
                    ]
                    for stale_path in stale_paths:
                        self._cold_agy_stats.pop(stale_path, None)
                self._dir_cache[("antigravity", root)] = (root_st.st_mtime_ns, now_mono, cached_paths)
            stat_pairs.sort(key=lambda pair: pair[1].st_mtime_ns, reverse=True)
            if root_is_orca:
                max_m = max(root_st.st_mtime_ns, stat_pairs[0][1].st_mtime_ns) if stat_pairs else root_st.st_mtime_ns
                self._agy_tier_tracker.record_root_mtime(root, max_m)
            candidates = stat_pairs[:MAX_FILES_PER_ROOT]
        except OSError:
            return [], False
        return self._scan_candidates(
            candidates, kind="antigravity", overrides=overrides, orca_index=orca_index, root_is_orca=root_is_orca,
        )

    def _scan_root(
        self,
        root: Path,
        *,
        kind: str,
        overrides: tuple[ModelPriceRule, ...],
        orca_index: OrcaSessionIndex | None = None,
        root_is_orca: bool = False,
    ) -> tuple[list[MeteredLedgerEvent], bool]:
        try:
            if not root.is_dir() or is_unsafe_path(root):
                return [], False
            root_st = root.stat()
            now_mono = time.monotonic()
            prefixes: tuple[str, ...] | None = None
            if kind == "codex":
                last_full = self._last_codex_full_scan.get(root, -1.0)
                last_mtime = self._codex_root_mtime_ns.get(root, -1)
                if (
                    last_full >= 0.0
                    and last_mtime == root_st.st_mtime_ns
                    and (now_mono - last_full) < _FULL_CODEX_SCAN_SECONDS
                ):
                    prefixes = codex_date_prefixes(datetime.now(UTC))
                else:
                    self._last_codex_full_scan[root] = now_mono
                    self._codex_root_mtime_ns[root] = root_st.st_mtime_ns
            stat_pairs = self._mtime_dir_cache.walk_jsonl(root, allowed_date_prefixes=prefixes)
            if kind == "openclaw":
                stat_pairs = [
                    (p, s)
                    for p, s in stat_pairs
                    if p.parent.name.lower() == "sessions" and not p.name.lower().endswith(".trajectory.jsonl")
                ]
            stat_pairs.sort(key=lambda pair: pair[1].st_mtime_ns, reverse=True)
            candidates = stat_pairs[:MAX_FILES_PER_ROOT]
        except OSError:
            return [], False
        return self._scan_candidates(
            candidates, kind=kind, overrides=overrides, orca_index=orca_index, root_is_orca=root_is_orca,
        )

    def _scan_candidates(
        self,
        candidates: list[tuple[Path, os.stat_result]],
        *,
        kind: str,
        overrides: tuple[ModelPriceRule, ...],
        orca_index: OrcaSessionIndex | None = None,
        root_is_orca: bool = False,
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
            if is_unsafe_path(path):
                continue
            try:
                with path.open("rb") as handle:
                    file_ino = st.st_ino or os.fstat(handle.fileno()).st_ino
                    if cursor is not None and cursor.inode and file_ino and cursor.inode != file_ino:
                        start_offset = 0
                        last_model = ""
                        last_total = -1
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
                                    inode=file_ino,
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
                                inode=file_ino,
                            ),
                        )
                        dirty = True
                        continue
            except OSError:
                continue

            complete = chunk[: last_nl + 1]
            consumed_offset = start_offset + len(complete)

            fallback_ts = datetime.fromtimestamp(st.st_mtime, tz=UTC)
            file_host = self._resolve_file_host(
                path, kind=kind, orca_index=orca_index, root_is_orca=root_is_orca,
            )
            line_offset = start_offset
            for raw_bytes in complete[:-1].split(b"\n"):
                line_len = len(raw_bytes) + 1
                raw_line = raw_bytes.decode("utf-8", errors="replace").rstrip("\r")
                if raw_line.strip():
                    if kind == "claude":
                        ev = _parse_claude_line(raw_line, path=path, offset_hint=line_offset, overrides=overrides, fallback_ts=fallback_ts, host=file_host)
                    elif kind == "antigravity":
                        ev = _parse_antigravity_line(raw_line, path=path, conv_id=path.parent.parent.parent.name, offset_hint=line_offset, overrides=overrides, fallback_ts=fallback_ts, host=file_host)
                    elif kind == "openclaw":
                        ev = _parse_openclaw_line(raw_line, path=path, offset_hint=line_offset, overrides=overrides, fallback_ts=fallback_ts, host=file_host)
                    else:
                        ev, last_model, last_total = _parse_codex_line_with_state(
                            raw_line, path=path, offset_hint=line_offset, overrides=overrides,
                            fallback_model=last_model, last_total_tokens=last_total, fallback_ts=fallback_ts, host=file_host,
                        )
                    if ev is not None:
                        events.append(ev)
                line_offset += line_len
            self._set_cursor(path, _FileCursor(st.st_mtime_ns, min(consumed_offset, new_offset), last_model, last_total, file_ino))
            dirty = True
        return events, dirty
