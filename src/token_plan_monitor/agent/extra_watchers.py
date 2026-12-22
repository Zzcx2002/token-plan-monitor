"""Read-only passive watchers for Hermes, Trae CLI, Qoder, and OpenClaw.

Privacy & safety invariants:
- SQLite databases are opened strictly read-only (``?mode=ro`` + ``PRAGMA query_only = ON``)
  and cached by ``(db_mtime_ns, db_size, wal_mtime_ns, wal_size)``.
- JSONL logs are tail-read (up to 64 KB) and cached by ``(dev, ino, mtime_ns, size)``.
- Every file/directory is checked with ``is_unsafe_path`` (symlinks/junctions skipped).
- Conversation prompts, message bodies, and tool arguments are NEVER read or emitted.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import (
    MtimeDirCache,
    default_hermes_db_paths,
    default_openclaw_roots,
    default_qoder_log_roots,
    default_trae_db_paths,
    is_unsafe_path,
    same_inode,
)
from ..core.orca_discovery import (
    OrcaDiscoveredRoots,
    OrcaSessionIndex,
    open_sqlite_readonly,
    sqlite_mtime_signature,
)
from .extra_db_watchers import (  # noqa: F401
    EnrichFn,
    _HermesDbSnapshot,
    _HermesDelegationRow,
    _HermesSessionRow,
    _TraeDbSnapshot,
    _TraeThreadRow,
    _TraeWorkflowRow,
    poll_hermes,
    poll_trae,
)
from .extra_db_watchers import _read_hermes_db as _read_hermes_db_impl
from .extra_db_watchers import _read_trae_db as _read_trae_db_impl
from .extra_jsonl_watchers import (  # noqa: F401
    _classify_openclaw_records,
    _classify_openclaw_session,
    _classify_openclaw_trajectory,
    _classify_qoder_records,
    _ExtraTailState,
    poll_openclaw,
    poll_qoder,
)
from .log_scanner import LogScannerState, _read_tail_dicts
from .models import AgentPreferences, AgentSession

_TAIL_READ_BYTES = 65536


def _read_hermes_db(db_path: Path) -> _HermesDbSnapshot | None:
    return _read_hermes_db_impl(db_path, open_db=open_sqlite_readonly)


def _read_trae_db(db_path: Path) -> _TraeDbSnapshot | None:
    return _read_trae_db_impl(db_path, open_db=open_sqlite_readonly)


def create_extra_watchers(
    *,
    all_default_roots: bool,
    dir_cache: MtimeDirCache | None = None,
    scanner_state: LogScannerState | None = None,
    hermes_db_paths: tuple[Path, ...] | None = None,
    trae_db_paths: tuple[Path, ...] | None = None,
    qoder_log_roots: tuple[Path, ...] | None = None,
    openclaw_roots: tuple[Path, ...] | None = None,
) -> ExtraAgentWatchers:
    """Create ``ExtraAgentWatchers`` with strict test-isolation defaults."""
    return ExtraAgentWatchers(
        hermes_db_paths=(
            hermes_db_paths
            if hermes_db_paths is not None
            else (default_hermes_db_paths() if all_default_roots else ())
        ),
        trae_db_paths=(
            trae_db_paths
            if trae_db_paths is not None
            else (default_trae_db_paths() if all_default_roots else ())
        ),
        qoder_log_roots=(
            qoder_log_roots
            if qoder_log_roots is not None
            else (default_qoder_log_roots() if all_default_roots else ())
        ),
        openclaw_roots=(
            openclaw_roots
            if openclaw_roots is not None
            else (default_openclaw_roots() if all_default_roots else ())
        ),
        dir_cache=dir_cache,
        scanner_state=scanner_state,
    )


class ExtraAgentWatchers:
    """Passive read-only watchers for Hermes, Trae CLI, Qoder, and OpenClaw."""

    def __init__(
        self,
        *,
        hermes_db_paths: tuple[Path, ...] = (),
        trae_db_paths: tuple[Path, ...] = (),
        qoder_log_roots: tuple[Path, ...] = (),
        openclaw_roots: tuple[Path, ...] = (),
        dir_cache: MtimeDirCache | None = None,
        scanner_state: LogScannerState | None = None,
    ) -> None:
        self._hermes_db_paths: tuple[Path, ...] = tuple(hermes_db_paths)
        self._trae_db_paths: tuple[Path, ...] = tuple(trae_db_paths)
        self._qoder_log_roots: tuple[Path, ...] = tuple(qoder_log_roots)
        self._openclaw_roots: tuple[Path, ...] = tuple(openclaw_roots)
        self._dir_cache = dir_cache
        self._scanner_state: LogScannerState = (
            scanner_state if scanner_state is not None else LogScannerState(dir_cache=dir_cache)
        )
        self._hermes_cache: dict[Path, tuple[tuple[int, int, int, int], _HermesDbSnapshot]] = {}
        self._trae_cache: dict[Path, tuple[tuple[int, int, int, int], _TraeDbSnapshot]] = {}
        self._jsonl_cache: dict[Path, tuple[int, int, int, int, _ExtraTailState | None]] = {}
        self._extra_parent_grace: dict[tuple[str, str], datetime] = {}

    def clear(self) -> None:
        self._hermes_cache.clear()
        self._trae_cache.clear()
        self._jsonl_cache.clear()
        self._extra_parent_grace.clear()

    def _get_hermes_snapshot(self, db_path: Path) -> _HermesDbSnapshot | None:
        if is_unsafe_path(db_path):
            return None
        sig = sqlite_mtime_signature(db_path)
        if sig[0] == 0 and sig[1] == 0:
            return None
        cached = self._hermes_cache.get(db_path)
        if cached is not None and cached[0] == sig:
            return cached[1]
        snap = _read_hermes_db(db_path)
        if snap is not None:
            self._hermes_cache[db_path] = (sig, snap)
        return snap

    def _get_trae_snapshot(self, db_path: Path) -> _TraeDbSnapshot | None:
        if is_unsafe_path(db_path):
            return None
        sig = sqlite_mtime_signature(db_path)
        if sig[0] == 0 and sig[1] == 0:
            return None
        cached = self._trae_cache.get(db_path)
        if cached is not None and cached[0] == sig:
            return cached[1]
        snap = _read_trae_db(db_path)
        if snap is not None:
            self._trae_cache[db_path] = (sig, snap)
        return snap

    def _read_jsonl_cached(
        self,
        path: Path,
        st: os.stat_result,
        classifier: Callable[[list[dict[str, Any]]], _ExtraTailState | None],
    ) -> _ExtraTailState | None:
        cached = self._jsonl_cache.get(path)
        if cached is not None:
            c_dev, c_ino, c_mtime_ns, c_size, c_state = cached
            if same_inode(st, c_dev, c_ino) and c_mtime_ns == st.st_mtime_ns and c_size == st.st_size:
                return c_state
        records = _read_tail_dicts(
            path, _TAIL_READ_BYTES, fallback_header=False, state=self._scanner_state
        )
        state = classifier(records)
        self._jsonl_cache[path] = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, state)
        return state

    def _poll_hermes(
        self,
        now_utc: datetime,
        orca_roots: OrcaDiscoveredRoots | None,
        orca_index: OrcaSessionIndex | None,
        enrich: EnrichFn | None,
    ) -> list[AgentSession]:
        return poll_hermes(self, now_utc, orca_roots, orca_index, enrich, is_unsafe=is_unsafe_path)

    def _poll_trae(
        self,
        now_utc: datetime,
        orca_index: OrcaSessionIndex | None,
        enrich: EnrichFn | None,
    ) -> list[AgentSession]:
        return poll_trae(self, now_utc, orca_index, enrich, is_unsafe=is_unsafe_path)

    def _poll_qoder(
        self,
        now_utc: datetime,
        seen_paths: set[Path],
        orca_index: OrcaSessionIndex | None,
        enrich: EnrichFn | None,
        orchestration: Any = None,
    ) -> list[AgentSession]:
        return poll_qoder(
            self, now_utc, seen_paths, orca_index, enrich,
            is_unsafe=is_unsafe_path, orchestration=orchestration,
        )

    def _poll_openclaw(
        self,
        now_utc: datetime,
        seen_paths: set[Path],
        orca_index: OrcaSessionIndex | None,
        enrich: EnrichFn | None,
        orchestration: Any = None,
    ) -> list[AgentSession]:
        return poll_openclaw(
            self, now_utc, seen_paths, orca_index, enrich,
            is_unsafe=is_unsafe_path, orchestration=orchestration,
        )

    def poll(
        self,
        prefs: AgentPreferences,
        now_utc: datetime,
        *,
        orca_roots: OrcaDiscoveredRoots | None = None,
        orca_index: OrcaSessionIndex | None = None,
        enrich: EnrichFn | None = None,
        orchestration: Any = None,
    ) -> list[AgentSession]:
        if not prefs.enabled:
            self.clear()
            return []

        enabled = set(prefs.enabled_agents)
        sessions: list[AgentSession] = []
        seen_paths: set[Path] = set()

        if "hermes" in enabled:
            sessions.extend(self._poll_hermes(now_utc, orca_roots, orca_index, enrich))
        if "trae" in enabled:
            sessions.extend(self._poll_trae(now_utc, orca_index, enrich))
        if "qoder" in enabled:
            sessions.extend(self._poll_qoder(now_utc, seen_paths, orca_index, enrich, orchestration))
        if "openclaw" in enabled:
            sessions.extend(self._poll_openclaw(now_utc, seen_paths, orca_index, enrich, orchestration))

        for stale_path in list(self._jsonl_cache):
            if stale_path not in seen_paths:
                del self._jsonl_cache[stale_path]

        return sessions
