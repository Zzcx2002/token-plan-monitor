"""Read-only reader for Orca ``orchestration.db`` subagent dispatch hierarchy.

Strict invariants:
- Opens ``orchestration.db`` strictly read-only (``?mode=ro`` + ``PRAGMA query_only = ON``).
- Never reads free-text or credential columns (``body``, ``progress_note``, ``spec``,
  ``prompt``, ``message``, ``record``, ``result``, ``subject``, ``objective``, ``content``).
- Uses dual-file ``(db_path, db_mtime_ns, db_size, wal_mtime_ns, wal_size)`` caching.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .orca_sqlite import (
    default_orca_user_data_dir,
    normalize_orca_provider,
    open_sqlite_readonly,
    sanitize_label,
    sqlite_cache_key,
    table_columns,
    timestamp_ms_from_raw,
)

_ACTIVE_DISPATCH = frozenset(("active", "running", "dispatched", "pending", "in_progress", "starting", "waiting", "open"))
_ACTIVE_WORKER = frozenset(("running", "active", "starting", "dispatched", "waiting", "working", "in_progress", "live"))
_ACTIVE_PRESENCE = frozenset(("working", "running", "active", "waiting", "live", "online", "busy", "starting"))
_TERMINAL_STATES = frozenset(("completed", "succeeded", "failed", "stopped", "cancelled", "canceled", "abandoned", "done", "closed", "terminated"))
_TERMINAL_PRESENCE = _TERMINAL_STATES | frozenset(("gone", "offline", "dead", "disconnected", "exited"))


def strip_orca_session_prefix(raw: Any) -> str:
    """Normalize an Orca session identifier by trimming optional ``orca_session_id:`` prefix."""
    if not isinstance(raw, str):
        return ""
    clean = raw.strip()
    return clean[len("orca_session_id:"):].strip() if clean.startswith("orca_session_id:") else clean


@dataclass(frozen=True)
class OrcaDispatchRecord:
    """Structural parent-child dispatch record from ``orchestration.db`` (zero text bodies)."""

    dispatch_id: str
    run_id: str
    task_id: str
    assignee_orca_session_id: str
    creator_orca_session_id: str
    creator_dispatch_id: str = ""
    status: str = ""
    depth: int = 0
    dispatched_at_ms: int = 0
    completed_at_ms: int = 0
    last_heartbeat_at_ms: int = 0
    worker_state: str = ""
    worker_stage: str = ""
    worktree_id: str = ""
    worker_agent: str = ""
    worker_name: str = ""
    worker_mode: str = ""
    presence: str = ""

    @property
    def is_active(self) -> bool:
        st, ws, pr = self.status.lower(), self.worker_state.lower(), self.presence.lower()
        if self.completed_at_ms > 0 or st in _TERMINAL_STATES or ws in _TERMINAL_STATES or pr in _TERMINAL_PRESENCE:
            return False
        return st in _ACTIVE_DISPATCH or ws in _ACTIVE_WORKER or pr in _ACTIVE_PRESENCE or (not st and not ws and not pr)

    @property
    def role_label(self) -> str:
        return self.worker_name or self.worker_mode or self.worker_stage or "Worker"


@dataclass(frozen=True)
class OrcaDelegationLink:
    """Structured delegation edge from ``worker_dock_delegations``."""

    source: str
    target: str
    last_at_ms: int = 0
    message_id: str = ""


@dataclass(frozen=True)
class OrcaBotRequestMeta:
    """Structured metadata from ``bot_requests`` (excludes ``record`` payload)."""

    message_id: str
    root_key: str = ""
    from_bot_id: str = ""
    to_bot_id: str = ""
    purpose: str = ""
    depth: int = 0
    created_at_ms: int = 0
    taken_by: str = ""
    awaiting: str = ""


@dataclass(frozen=True)
class OrcaOrchestrationSnapshot:
    """Immutable indexed view of ``orchestration.db`` dispatch hierarchy."""

    dispatches: tuple[OrcaDispatchRecord, ...] = ()
    delegations: tuple[OrcaDelegationLink, ...] = ()
    bot_requests: tuple[OrcaBotRequestMeta, ...] = ()
    by_assignee_session: dict[str, OrcaDispatchRecord] | None = None
    children_by_creator_session: dict[str, tuple[OrcaDispatchRecord, ...]] | None = None

    def parent_for_session(self, orca_session_id: str) -> OrcaDispatchRecord | None:
        key = strip_orca_session_prefix(orca_session_id)
        return self.by_assignee_session.get(key) if (key and self.by_assignee_session) else None

    def children_for_creator(self, creator_orca_session_id: str) -> tuple[OrcaDispatchRecord, ...]:
        key = strip_orca_session_prefix(creator_orca_session_id)
        return self.children_by_creator_session.get(key, ()) if (key and self.children_by_creator_session) else ()

    def has_active_or_grace_children(
        self, creator_orca_session_id: str, now_utc: datetime, *, grace_seconds: float = 30.0
    ) -> bool:
        children = self.children_for_creator(creator_orca_session_id)
        if not children:
            return False
        utc = now_utc.astimezone(UTC) if now_utc.tzinfo else now_utc.replace(tzinfo=UTC)
        now_ms, grace_ms = int(utc.timestamp() * 1000.0), int(grace_seconds * 1000.0)
        return any(
            r.is_active or (r.completed_at_ms > 0 and 0 <= (now_ms - r.completed_at_ms) <= grace_ms)
            for r in children
        )


_RECENT_WINDOW_SECONDS = 300.0


def _select(
    conn: sqlite3.Connection,
    table: str,
    required: set[str],
    names: tuple[str, ...],
    *,
    where_sql: str = "",
    params: tuple[Any, ...] | list[Any] = (),
) -> list[tuple[Any, ...]]:
    cols = table_columns(conn, table)
    if not required.issubset(cols):
        return []
    exprs = ", ".join(name if name in cols else "NULL" for name in names)
    try:
        return conn.execute(f"SELECT {exprs} FROM {table}{where_sql}", params).fetchall()
    except sqlite3.Error:
        return []


def _select_worker_dispatches(
    conn: sqlite3.Connection,
    dispatch_ids: list[str] | None = None,
) -> dict[str, tuple[str, str, str, str, str, str]]:
    if dispatch_ids is not None and not dispatch_ids:
        return {}
    cols = table_columns(conn, "worker_dispatches")
    if "dispatch_id" not in cols:
        return {}
    exprs = [c if c in cols else "NULL" for c in ("dispatch_id", "state", "stage", "worktree_id")]
    if "start_options" in cols:
        exprs.extend((
            "CASE WHEN json_valid(start_options) THEN json_extract(start_options, '$.agent') END",
            "CASE WHEN json_valid(start_options) THEN json_extract(start_options, '$.name') END",
            "CASE WHEN json_valid(start_options) THEN json_extract(start_options, '$.mode') END",
        ))
    else:
        exprs.extend(("NULL", "NULL", "NULL"))
    where_sql = ""
    params: list[Any] = []
    if dispatch_ids is not None:
        ph = ",".join("?" for _ in dispatch_ids)
        where_sql = f" WHERE dispatch_id IN ({ph})"
        params = dispatch_ids
    try:
        rows = conn.execute(f"SELECT {', '.join(exprs)} FROM worker_dispatches{where_sql}", params).fetchall()
    except sqlite3.Error:
        return {}
    out: dict[str, tuple[str, str, str, str, str, str]] = {}
    for r in rows:
        did = _s(r[0])
        if not did:
            continue
        agent = normalize_orca_provider(r[4]) if isinstance(r[4], str) else ""
        out[did] = (
            _s(r[1]), _s(r[2]), _s(r[3]), agent,
            sanitize_label(r[5], max_length=28), sanitize_label(r[6], max_length=20),
        )
    return out


def _s(val: Any) -> str:
    return str(val or "").strip()


def _load_orchestration_db(db_path: Path, *, now_utc: datetime | None = None) -> OrcaOrchestrationSnapshot:
    conn = open_sqlite_readonly(db_path)
    if conn is None:
        return OrcaOrchestrationSnapshot()
    ref_now = now_utc.astimezone(UTC) if (now_utc is not None and now_utc.tzinfo) else (
        now_utc.replace(tzinfo=UTC) if now_utc is not None else datetime.now(UTC)
    )
    cutoff_dt = ref_now - timedelta(seconds=_RECENT_WINDOW_SECONDS)
    cutoff_ms = int(cutoff_dt.timestamp() * 1000.0)
    cutoff_sec = int(cutoff_dt.timestamp())
    cutoff_iso = cutoff_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    cutoff_space = cutoff_dt.strftime("%Y-%m-%d %H:%M:%S")
    try:
        dc_cols = ("id", "run_id", "task_id", "assignee_orca_session_id", "creator_orca_session_id",
                   "creator_dispatch_id", "status", "depth", "dispatched_at", "completed_at", "last_heartbeat_at")
        dc_tbl_cols = table_columns(conn, "dispatch_contexts")
        if "completed_at" in dc_tbl_cols:
            dc_where = (
                " WHERE assignee_orca_session_id IS NOT NULL AND ("
                "completed_at IS NULL OR completed_at = '' "
                "OR (typeof(completed_at) = 'text' AND completed_at >= ?) "
                "OR (typeof(completed_at) IN ('integer', 'real') AND "
                "((completed_at > 1e12 AND completed_at >= ?) OR (completed_at <= 1e12 AND completed_at >= ?)))"
                ")"
            )
            dc_params: tuple[Any, ...] = (cutoff_iso, cutoff_ms, cutoff_sec)
        else:
            dc_where, dc_params = "", ()
        dc_rows = _select(
            conn, "dispatch_contexts", {"id", "assignee_orca_session_id"}, dc_cols,
            where_sql=dc_where, params=dc_params,
        )
        matched_dids = [did for r in dc_rows if (did := _s(r[0])) and strip_orca_session_prefix(r[3])]
        wd_by_id = _select_worker_dispatches(conn, matched_dids)
        if matched_dids:
            ph = ",".join("?" for _ in matched_dids)
            pr_rows = _select(
                conn, "worker_presence", {"dispatch_id", "presence"}, ("dispatch_id", "presence"),
                where_sql=f" WHERE dispatch_id IN ({ph})", params=matched_dids,
            )
        else:
            pr_rows = []
        presence_by_id = {_s(d): _s(p) for d, p in pr_rows if d}
        dispatches: list[OrcaDispatchRecord] = []
        for r in dc_rows:
            did, assignee = _s(r[0]), strip_orca_session_prefix(r[3])
            if not did or not assignee:
                continue
            wd = wd_by_id.get(did, ("", "", "", "", "", ""))
            dispatches.append(OrcaDispatchRecord(
                did, _s(r[1]), _s(r[2]), assignee, strip_orca_session_prefix(r[4]), _s(r[5]), _s(r[6]),
                int(r[7]) if isinstance(r[7], (int, float)) else 0,
                timestamp_ms_from_raw(r[8]), timestamp_ms_from_raw(r[9]), timestamp_ms_from_raw(r[10]),
                *wd, presence_by_id.get(did, ""),
            ))
        delegations = [
            OrcaDelegationLink(src, tgt, timestamp_ms_from_raw(r[2]), _s(r[3]))
            for r in _select(conn, "worker_dock_delegations", {"source", "target"}, ("source", "target", "last_at", "message_id"))
            if (src := strip_orca_session_prefix(r[0])) and (tgt := strip_orca_session_prefix(r[1]))
        ]
        br_cols = ("message_id", "root_key", "from_bot_id", "to_bot_id", "purpose", "depth", "created_at", "taken_by", "awaiting")
        br_tbl_cols = table_columns(conn, "bot_requests")
        if {"awaiting", "created_at"}.issubset(br_tbl_cols):
            br_where = (
                " WHERE (awaiting IS NOT NULL AND awaiting NOT IN (0, '', '0', 'false')) "
                "OR (typeof(created_at) = 'text' AND created_at >= ?) "
                "OR (typeof(created_at) IN ('integer', 'real') AND "
                "((created_at > 1e12 AND created_at >= ?) OR (created_at <= 1e12 AND created_at >= ?)))"
            )
            br_params: tuple[Any, ...] = (cutoff_space, cutoff_ms, cutoff_sec)
        else:
            br_where, br_params = "", ()
        bot_requests = [
            OrcaBotRequestMeta(
                mid, _s(r[1]), _s(r[2]), _s(r[3]), sanitize_label(r[4], max_length=28),
                int(r[5]) if isinstance(r[5], (int, float)) else 0, timestamp_ms_from_raw(r[6]), _s(r[7]), _s(r[8]),
            )
            for r in _select(conn, "bot_requests", {"message_id"}, br_cols, where_sql=br_where, params=br_params)
            if (mid := _s(r[0]))
        ]
    finally:
        conn.close()

    by_assignee: dict[str, OrcaDispatchRecord] = {}
    children_map: dict[str, list[OrcaDispatchRecord]] = {}
    for rec in sorted(dispatches, key=lambda r: (r.is_active, max(r.last_heartbeat_at_ms, r.dispatched_at_ms, r.completed_at_ms))):
        by_assignee[rec.assignee_orca_session_id] = rec
        if rec.creator_orca_session_id:
            children_map.setdefault(rec.creator_orca_session_id, []).append(rec)
    return OrcaOrchestrationSnapshot(
        tuple(dispatches), tuple(delegations), tuple(bot_requests),
        by_assignee, {k: tuple(v) for k, v in children_map.items()},
    )


class OrcaOrchestrationCache:
    """Thread-safe dual-file (db + wal) cached reader for Orca ``orchestration.db``."""

    def __init__(
        self,
        *,
        user_data_dir: Path | None = None,
        min_refresh_cooldown_seconds: float = 1.5,
    ) -> None:
        self._user_data_dir = user_data_dir
        self._min_refresh_cooldown_seconds = float(min_refresh_cooldown_seconds)
        self._lock = threading.RLock()
        self._cached_key: tuple[str, int, int, int, int] | None = None
        self._last_loaded_mono: float = -1e9
        self._cached_snapshot = OrcaOrchestrationSnapshot()

    def clear(self) -> None:
        with self._lock:
            self._cached_key = None
            self._last_loaded_mono = -1e9
            self._cached_snapshot = OrcaOrchestrationSnapshot()

    def snapshot(
        self,
        *,
        now_utc: datetime | None = None,
        now_mono: float | None = None,
    ) -> OrcaOrchestrationSnapshot:
        base = self._user_data_dir if self._user_data_dir is not None else default_orca_user_data_dir()
        if base is None:
            self.clear()
            return OrcaOrchestrationSnapshot()
        key = sqlite_cache_key(base / "orchestration.db")
        if key[1] == 0 and key[2] == 0:
            self.clear()
            return OrcaOrchestrationSnapshot()
        mono = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            if self._cached_key == key:
                return self._cached_snapshot
            if (
                self._cached_key is not None
                and self._min_refresh_cooldown_seconds > 0.0
                and 0.0 <= (mono - self._last_loaded_mono) < self._min_refresh_cooldown_seconds
            ):
                return self._cached_snapshot
        loaded = _load_orchestration_db(base / "orchestration.db", now_utc=now_utc)
        with self._lock:
            self._cached_key = key
            self._last_loaded_mono = mono
            self._cached_snapshot = loaded
        return loaded
