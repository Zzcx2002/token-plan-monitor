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
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import (
    MtimeDirCache,
    default_hermes_db_paths,
    default_openclaw_roots,
    default_qoder_log_roots,
    default_trae_db_paths,
    is_unsafe_path,
)
from ..core.orca_discovery import (
    OrcaDiscoveredRoots,
    OrcaSessionIndex,
    open_sqlite_readonly,
    sqlite_mtime_signature,
)
from ..core.orca_sqlite import timestamp_from_raw
from .log_scanner import _read_tail_dicts, iter_recent_jsonl
from .models import (
    AgentPreferences,
    AgentSession,
    agent_display_label,
    sanitize_detail,
    sanitize_id,
)

EnrichFn = Callable[..., AgentSession]

_LOOKBACK_SECONDS = 180.0
_RUNNING_TTL_SECONDS = 90.0
_TOOL_TTL_SECONDS = 120.0
_TRAE_THREAD_TTL_SECONDS = 60.0
_COMPLETED_TTL_SECONDS = 15.0
_DELEGATION_ACTIVE_TTL_SECONDS = 3600.0
_TAIL_READ_BYTES = 65536

_HERMES_ACTIVE_DELEGATION_STATES = frozenset(("running", "pending", "dispatched", "in_progress"))
_TRAE_ACTIVE_WORKFLOW_STATES = frozenset(("running", "in_progress", "pending"))
_TRAE_COMPLETED_WORKFLOW_STATES = frozenset(("completed", "succeeded"))

_QODER_ACTIVE_TYPES = frozenset(("hook.started", "tool.started", "turn.started", "model.started"))
_QODER_FINISHED_TYPES = frozenset(("session.phase.finished", "turn.finished", "hook.finished"))

_OPENCLAW_TRAJ_ACTIVE = frozenset(("prompt.submitted", "context.compiled"))
_OPENCLAW_TRAJ_FINISHED = frozenset(("model.completed", "session.ended"))
_OPENCLAW_TOOL_REASONS = frozenset(("tooluse", "tool_use", "tool_calls"))
_OPENCLAW_STOP_REASONS = frozenset(("stop", "end_turn", "length"))


def _norm_path_key(path: Path) -> str:
    return os.path.normcase(str(path)).replace("\\", "/").rstrip("/")


def _dedup_paths(paths: list[Path]) -> tuple[Path, ...]:
    out: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        if is_unsafe_path(p):
            continue
        key = _norm_path_key(p)
        if key and key not in seen:
            seen.add(key)
            out.append(p)
    return tuple(out)


def _parse_ts(raw: Any) -> datetime | None:
    dt = timestamp_from_raw(raw)
    if dt is not None:
        return dt
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            num = float(text)
            return timestamp_from_raw(num)
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    except sqlite3.Error:
        return set()
    return {str(row[1]).lower() for row in rows if len(row) > 1}


@dataclass(frozen=True)
class _HermesSessionRow:
    session_id: str
    source: str
    parent_session_id: str
    started_at: datetime | None
    ended_at: datetime | None
    end_reason: str
    cwd: str
    last_activity_at: datetime | None
    msg_role: str
    msg_tool_name: str
    msg_finish_reason: str
    msg_ts: datetime | None


@dataclass(frozen=True)
class _HermesDelegationRow:
    delegation_id: str
    origin_session_id: str
    parent_session_id: str
    state: str
    dispatched_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class _HermesDbSnapshot:
    leases: dict[str, float]
    sessions: tuple[_HermesSessionRow, ...]
    delegations: tuple[_HermesDelegationRow, ...]


@dataclass(frozen=True)
class _TraeThreadRow:
    thread_id: str
    updated_at: datetime | None
    cwd: str
    parent_thread_id: str


@dataclass(frozen=True)
class _TraeWorkflowRow:
    run_id: str
    owner_thread_id: str
    status: str
    current_phase: str
    updated_at: datetime | None


@dataclass(frozen=True)
class _TraeDbSnapshot:
    threads: tuple[_TraeThreadRow, ...]
    workflows: tuple[_TraeWorkflowRow, ...]


@dataclass(frozen=True)
class _ExtraTailState:
    kind: str  # "running" | "tool" | "completed"
    detail: str
    event_ts: datetime | None = None


def _classify_qoder_records(records: list[dict[str, Any]]) -> _ExtraTailState | None:
    state: _ExtraTailState | None = None
    for rec in records:
        ev_type = rec.get("type")
        if not isinstance(ev_type, str):
            continue
        ev_clean = ev_type.strip().lower()
        ts = _parse_ts(rec.get("ts") or rec.get("timestamp"))
        if ev_clean in _QODER_ACTIVE_TYPES:
            if ev_clean == "tool.started":
                state = _ExtraTailState(kind="tool", detail="执行工具", event_ts=ts)
            else:
                state = _ExtraTailState(kind="running", detail="思考中", event_ts=ts)
        elif ev_clean in _QODER_FINISHED_TYPES:
            state = _ExtraTailState(kind="completed", detail="回合已完成", event_ts=ts)
    return state


def _classify_openclaw_records(
    records: list[dict[str, Any]], *, is_trajectory: bool
) -> _ExtraTailState | None:
    state: _ExtraTailState | None = None
    for rec in records:
        raw_type = rec.get("type")
        ev_type = raw_type.strip().lower() if isinstance(raw_type, str) else ""
        ts = _parse_ts(rec.get("ts") or rec.get("timestamp"))

        if ev_type in _OPENCLAW_TRAJ_ACTIVE:
            state = _ExtraTailState(kind="running", detail="思考中", event_ts=ts)
            continue
        if ev_type in _OPENCLAW_TRAJ_FINISHED:
            state = _ExtraTailState(kind="completed", detail="回合已完成", event_ts=ts)
            continue
        if is_trajectory:
            continue

        raw_msg = rec.get("message")
        msg = raw_msg if isinstance(raw_msg, dict) else None
        raw_role = (msg.get("role") if msg is not None else None) or rec.get("role") or ev_type
        role = raw_role.strip().lower() if isinstance(raw_role, str) else ""
        raw_stop = (
            (msg.get("stopReason") or msg.get("stop_reason")) if msg is not None else None
        ) or rec.get("stopReason") or rec.get("stop_reason")
        stop_reason = raw_stop.strip().lower() if isinstance(raw_stop, str) else ""

        if role in ("user", "toolresult", "tool_result"):
            state = _ExtraTailState(kind="running", detail="思考中", event_ts=ts)
        elif role == "assistant":
            if stop_reason in _OPENCLAW_TOOL_REASONS:
                state = _ExtraTailState(kind="tool", detail="执行工具", event_ts=ts)
            elif stop_reason in _OPENCLAW_STOP_REASONS:
                state = _ExtraTailState(kind="completed", detail="回合已完成", event_ts=ts)
            elif not stop_reason:
                state = _ExtraTailState(kind="running", detail="思考中", event_ts=ts)
    return state


def _classify_openclaw_trajectory(records: list[dict[str, Any]]) -> _ExtraTailState | None:
    return _classify_openclaw_records(records, is_trajectory=True)


def _classify_openclaw_session(records: list[dict[str, Any]]) -> _ExtraTailState | None:
    return _classify_openclaw_records(records, is_trajectory=False)


def _read_hermes_db(db_path: Path) -> _HermesDbSnapshot | None:
    conn = open_sqlite_readonly(db_path)
    if conn is None:
        return None
    try:
        leases: dict[str, float] = {}
        lease_cols = _table_columns(conn, "session_turn_leases")
        if {"conversation_id", "expires_at"}.issubset(lease_cols):
            try:
                for conv_id, exp_raw in conn.execute(
                    "SELECT conversation_id, expires_at FROM session_turn_leases"
                ):
                    exp_dt = _parse_ts(exp_raw)
                    if isinstance(conv_id, str) and conv_id.strip() and exp_dt is not None:
                        key = conv_id.strip()
                        exp_ts = exp_dt.timestamp()
                        if exp_ts > leases.get(key, 0.0):
                            leases[key] = exp_ts
            except sqlite3.Error:
                pass

        sessions: list[_HermesSessionRow] = []
        sess_cols = _table_columns(conn, "sessions")
        msg_cols = _table_columns(conn, "messages")
        has_messages = "session_id" in msg_cols and "role" in msg_cols

        if "id" in sess_cols:
            def _col_expr(name: str) -> str:
                return name if name in sess_cols else "NULL"

            order_parts = [c for c in ("last_activity_at", "ended_at", "started_at") if c in sess_cols]
            order_expr = (
                f"MAX({', '.join(f'COALESCE({c}, 0)' for c in order_parts)}) DESC"
                if len(order_parts) > 1
                else (f"COALESCE({order_parts[0]}, 0) DESC" if order_parts else "rowid DESC")
            )
            sql = (
                "SELECT "
                f"{_col_expr('id')}, {_col_expr('source')}, {_col_expr('parent_session_id')}, "
                f"{_col_expr('started_at')}, {_col_expr('ended_at')}, {_col_expr('end_reason')}, "
                f"{_col_expr('cwd')}, {_col_expr('last_activity_at')} "
                f"FROM sessions ORDER BY {order_expr} LIMIT 64"
            )
            raw_rows: dict[str, tuple[Any, ...]] = {}
            try:
                for row in conn.execute(sql):
                    sid = str(row[0] or "").strip()
                    if sid:
                        raw_rows[sid] = row
            except sqlite3.Error:
                raw_rows = {}

            missing_lease_ids = [cid for cid in leases if cid not in raw_rows][:32]
            if missing_lease_ids:
                placeholders = ",".join("?" for _ in missing_lease_ids)
                lease_sql = (
                    "SELECT "
                    f"{_col_expr('id')}, {_col_expr('source')}, {_col_expr('parent_session_id')}, "
                    f"{_col_expr('started_at')}, {_col_expr('ended_at')}, {_col_expr('end_reason')}, "
                    f"{_col_expr('cwd')}, {_col_expr('last_activity_at')} "
                    f"FROM sessions WHERE id IN ({placeholders})"
                )
                try:
                    for row in conn.execute(lease_sql, missing_lease_ids):
                        sid = str(row[0] or "").strip()
                        if sid:
                            raw_rows[sid] = row
                except sqlite3.Error:
                    pass

            latest_msgs: dict[str, tuple[Any, ...]] = {}
            if has_messages and raw_rows:
                msg_order = []
                if "timestamp" in msg_cols:
                    msg_order.append("COALESCE(timestamp, 0) DESC")
                if "id" in msg_cols:
                    msg_order.append("id DESC")
                else:
                    msg_order.append("rowid DESC")
                role_col = "role" if "role" in msg_cols else "NULL"
                tool_col = "tool_name" if "tool_name" in msg_cols else "NULL"
                finish_col = "finish_reason" if "finish_reason" in msg_cols else "NULL"
                ts_col = "timestamp" if "timestamp" in msg_cols else "NULL"
                sids = list(raw_rows)
                placeholders = ",".join("?" for _ in sids)
                batch_sql = (
                    "SELECT session_id, role_v, tool_v, finish_v, ts_v FROM ("
                    f"SELECT session_id, {role_col} AS role_v, {tool_col} AS tool_v, "
                    f"{finish_col} AS finish_v, {ts_col} AS ts_v, "
                    f"ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY {', '.join(msg_order)}) AS rn "
                    f"FROM messages WHERE session_id IN ({placeholders})"
                    ") WHERE rn = 1"
                )
                try:
                    for m in conn.execute(batch_sql, sids):
                        msid = str(m[0] or "").strip()
                        if msid:
                            latest_msgs[msid] = (m[1], m[2], m[3], m[4])
                except sqlite3.OperationalError:
                    msg_sql = (
                        f"SELECT {role_col}, {tool_col}, {finish_col}, {ts_col} "
                        f"FROM messages WHERE session_id = ? ORDER BY {', '.join(msg_order)} LIMIT 1"
                    )
                    for sid in sids:
                        try:
                            m = conn.execute(msg_sql, (sid,)).fetchone()
                            if m is not None:
                                latest_msgs[sid] = m
                        except sqlite3.Error:
                            pass
                except sqlite3.Error:
                    pass

            for sid, row in raw_rows.items():
                msg_role = ""
                msg_tool = ""
                msg_finish = ""
                msg_ts: datetime | None = None
                m = latest_msgs.get(sid)
                if m is not None:
                    msg_role = str(m[0] or "").strip().lower()
                    msg_tool = sanitize_detail(m[1], max_length=24) if isinstance(m[1], str) else ""
                    msg_finish = str(m[2] or "").strip().lower()
                    msg_ts = _parse_ts(m[3])
                sessions.append(
                    _HermesSessionRow(
                        session_id=sid,
                        source=str(row[1] or "").strip(),
                        parent_session_id=str(row[2] or "").strip(),
                        started_at=_parse_ts(row[3]),
                        ended_at=_parse_ts(row[4]),
                        end_reason=str(row[5] or "").strip().lower(),
                        cwd=str(row[6] or "").strip(),
                        last_activity_at=_parse_ts(row[7]),
                        msg_role=msg_role,
                        msg_tool_name=msg_tool,
                        msg_finish_reason=msg_finish,
                        msg_ts=msg_ts,
                    )
                )

        delegations: list[_HermesDelegationRow] = []
        del_cols = _table_columns(conn, "async_delegations")
        if "delegation_id" in del_cols and "state" in del_cols:
            def _dcol(name: str) -> str:
                return name if name in del_cols else "NULL"

            d_order_parts = [c for c in ("updated_at", "completed_at", "dispatched_at") if c in del_cols]
            d_order = (
                f"MAX({', '.join(f'COALESCE({c}, 0)' for c in d_order_parts)}) DESC"
                if len(d_order_parts) > 1
                else (f"COALESCE({d_order_parts[0]}, 0) DESC" if d_order_parts else "rowid DESC")
            )
            del_sql = (
                "SELECT "
                f"{_dcol('delegation_id')}, {_dcol('origin_session_id')}, {_dcol('parent_session_id')}, "
                f"{_dcol('state')}, {_dcol('dispatched_at')}, {_dcol('completed_at')}, {_dcol('updated_at')} "
                f"FROM async_delegations ORDER BY {d_order} LIMIT 64"
            )
            try:
                for row in conn.execute(del_sql):
                    did = str(row[0] or "").strip()
                    if not did:
                        continue
                    delegations.append(
                        _HermesDelegationRow(
                            delegation_id=did,
                            origin_session_id=str(row[1] or "").strip(),
                            parent_session_id=str(row[2] or "").strip(),
                            state=str(row[3] or "").strip().lower(),
                            dispatched_at=_parse_ts(row[4]),
                            completed_at=_parse_ts(row[5]),
                            updated_at=_parse_ts(row[6]),
                        )
                    )
            except sqlite3.Error:
                pass

        return _HermesDbSnapshot(
            leases=leases,
            sessions=tuple(sessions),
            delegations=tuple(delegations),
        )
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _read_trae_db(db_path: Path) -> _TraeDbSnapshot | None:
    conn = open_sqlite_readonly(db_path)
    if conn is None:
        return None
    try:
        threads: list[_TraeThreadRow] = []
        t_cols = _table_columns(conn, "threads")
        if "id" in t_cols:
            t_upd = "updated_at_ms" if "updated_at_ms" in t_cols else ("updated_at" if "updated_at" in t_cols else "NULL")
            t_cwd = "cwd" if "cwd" in t_cols else "NULL"
            t_parent = "attached_thread_parent_id" if "attached_thread_parent_id" in t_cols else "NULL"
            order_col = f"COALESCE({t_upd}, 0) DESC" if t_upd != "NULL" else "rowid DESC"
            try:
                for row in conn.execute(
                    f"SELECT id, {t_upd}, {t_cwd}, {t_parent} FROM threads ORDER BY {order_col} LIMIT 64"
                ):
                    tid = str(row[0] or "").strip()
                    if not tid:
                        continue
                    threads.append(
                        _TraeThreadRow(
                            thread_id=tid,
                            updated_at=_parse_ts(row[1]),
                            cwd=str(row[2] or "").strip(),
                            parent_thread_id=str(row[3] or "").strip(),
                        )
                    )
            except sqlite3.Error:
                pass

        workflows: list[_TraeWorkflowRow] = []
        w_cols = _table_columns(conn, "workflow_runs")
        if "run_id" in w_cols and "status" in w_cols:
            w_owner = "owner_thread_id" if "owner_thread_id" in w_cols else "NULL"
            w_phase = "current_phase" if "current_phase" in w_cols else "NULL"
            w_upd = "updated_at" if "updated_at" in w_cols else ("updated_at_ms" if "updated_at_ms" in w_cols else "NULL")
            order_col = f"COALESCE({w_upd}, 0) DESC" if w_upd != "NULL" else "rowid DESC"
            try:
                for row in conn.execute(
                    f"SELECT run_id, {w_owner}, status, {w_phase}, {w_upd} "
                    f"FROM workflow_runs ORDER BY {order_col} LIMIT 64"
                ):
                    rid = str(row[0] or "").strip()
                    if not rid:
                        continue
                    workflows.append(
                        _TraeWorkflowRow(
                            run_id=rid,
                            owner_thread_id=str(row[1] or "").strip(),
                            status=str(row[2] or "").strip().lower(),
                            current_phase=sanitize_detail(row[3], max_length=24) if isinstance(row[3], str) else "",
                            updated_at=_parse_ts(row[4]),
                        )
                    )
            except sqlite3.Error:
                pass

        return _TraeDbSnapshot(threads=tuple(threads), workflows=tuple(workflows))
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def create_extra_watchers(
    *,
    all_default_roots: bool,
    dir_cache: MtimeDirCache | None = None,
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
    ) -> None:
        self._hermes_db_paths: tuple[Path, ...] = tuple(hermes_db_paths)
        self._trae_db_paths: tuple[Path, ...] = tuple(trae_db_paths)
        self._qoder_log_roots: tuple[Path, ...] = tuple(qoder_log_roots)
        self._openclaw_roots: tuple[Path, ...] = tuple(openclaw_roots)
        self._dir_cache = dir_cache
        self._hermes_cache: dict[Path, tuple[tuple[int, int, int, int], _HermesDbSnapshot]] = {}
        self._trae_cache: dict[Path, tuple[tuple[int, int, int, int], _TraeDbSnapshot]] = {}
        self._jsonl_cache: dict[Path, tuple[int, int, int, int, _ExtraTailState | None]] = {}

    def clear(self) -> None:
        self._hermes_cache.clear()
        self._trae_cache.clear()
        self._jsonl_cache.clear()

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
            same_inode = (
                (st.st_dev, st.st_ino) == (c_dev, c_ino)
                or (st.st_dev == 0 and st.st_ino == 0)
                or (c_dev == 0 and c_ino == 0)
            )
            if same_inode and c_mtime_ns == st.st_mtime_ns and c_size == st.st_size:
                return c_state
        records = _read_tail_dicts(path, _TAIL_READ_BYTES, fallback_header=False)
        state = classifier(records)
        self._jsonl_cache[path] = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, state)
        return state

    @staticmethod
    def _maybe_enrich(
        session: AgentSession,
        orca_index: OrcaSessionIndex | None,
        enrich: EnrichFn | None,
        *,
        force_orca: bool = False,
        source_path: Path | None = None,
    ) -> AgentSession:
        if enrich is None:
            return session
        return enrich(session, orca_index, force_orca=force_orca, source_path=source_path)

    def _poll_hermes(
        self,
        now_utc: datetime,
        orca_roots: OrcaDiscoveredRoots | None,
        orca_index: OrcaSessionIndex | None,
        enrich: EnrichFn | None,
    ) -> list[AgentSession]:
        db_paths = _dedup_paths(
            [*self._hermes_db_paths, *(orca_roots.hermes_db_paths if orca_roots is not None else ())]
        )
        active_paths = set(db_paths)
        for stale in list(self._hermes_cache):
            if stale not in active_paths:
                del self._hermes_cache[stale]
        if not db_paths:
            return []

        now_ts = now_utc.timestamp()
        cutoff_ts = now_ts - _LOOKBACK_SECONDS
        by_key: dict[str, AgentSession] = {}

        for db_path in db_paths:
            snap = self._get_hermes_snapshot(db_path)
            if snap is None:
                continue
            db_is_orca = orca_index is not None and orca_index.is_orca_managed_path(db_path)
            cwd_by_sid: dict[str, Path] = {}

            for row in snap.sessions:
                if row.cwd:
                    cwd_by_sid[row.session_id] = Path(row.cwd)
                lease_exp = snap.leases.get(row.session_id)
                has_active_lease = lease_exp is not None and lease_exp >= now_ts
                last_act_ts = row.last_activity_at.timestamp() if row.last_activity_at is not None else None
                ended_ts = row.ended_at.timestamp() if row.ended_at is not None else None
                msg_ts = row.msg_ts.timestamp() if row.msg_ts is not None else None

                recent_in_lookback = (
                    has_active_lease
                    or (last_act_ts is not None and last_act_ts >= cutoff_ts)
                    or (ended_ts is not None and ended_ts >= cutoff_ts)
                )
                if not recent_in_lookback:
                    continue

                activity_ts = last_act_ts if last_act_ts is not None else msg_ts
                is_recent_activity = (
                    activity_ts is not None and -5.0 <= (now_ts - activity_ts) <= _RUNNING_TTL_SECONDS
                )
                msg_indicates_running = (
                    row.msg_role in ("user", "tool")
                    or (row.msg_role == "assistant" and row.msg_finish_reason in ("", "tool_calls"))
                    or (not row.msg_role and last_act_ts is not None)
                )

                phase = ""
                detail = ""
                updated_at = row.last_activity_at or row.msg_ts or row.ended_at or row.started_at or now_utc
                if has_active_lease or (row.ended_at is None and is_recent_activity and msg_indicates_running):
                    phase = "running"
                    if row.msg_role == "tool":
                        detail = "思考中"
                    elif row.msg_role == "assistant" and row.msg_tool_name:
                        detail = f"执行 {row.msg_tool_name}"
                    elif row.msg_role == "assistant" and row.msg_finish_reason == "tool_calls":
                        detail = "执行工具"
                    else:
                        detail = "思考中"
                elif row.ended_at is not None or (
                    row.msg_role == "assistant" and row.msg_finish_reason in ("stop", "end_turn", "length")
                ):
                    comp_dt = row.ended_at or row.msg_ts or row.last_activity_at
                    if comp_dt is None or not (-5.0 <= (now_ts - comp_dt.timestamp()) <= _COMPLETED_TTL_SECONDS):
                        continue
                    phase = "completed"
                    detail = "回合已完成"
                    updated_at = comp_dt
                else:
                    continue

                turn_started_at: datetime | None
                if (
                    row.started_at is not None
                    and 0 <= (updated_at - row.started_at).total_seconds() <= _LOOKBACK_SECONDS
                ):
                    turn_started_at = row.started_at
                else:
                    turn_started_at = row.msg_ts or row.last_activity_at or row.started_at

                clean_sid = sanitize_id(row.session_id, max_length=64) or row.session_id
                clean_parent = sanitize_id(row.parent_session_id, max_length=64) if row.parent_session_id else ""
                is_sub = bool(clean_parent)
                if is_sub:
                    session_key = f"log:hermes:{clean_parent}:sub:{clean_sid}"
                else:
                    session_key = f"log:hermes:{clean_sid}"

                cwd_path = Path(row.cwd) if row.cwd else None
                force_orca = db_is_orca or (
                    orca_index is not None and cwd_path is not None and orca_index.is_orca_managed_path(cwd_path)
                )
                sess = self._maybe_enrich(
                    AgentSession(
                        agent_id="hermes",
                        label=agent_display_label("hermes"),
                        phase=phase,
                        source="session_log",
                        session_key=session_key,
                        detail=detail,
                        started_at=turn_started_at,
                        updated_at=updated_at,
                        pid=None,
                        is_subagent=is_sub,
                        parent_session_id=clean_parent or None,
                        subagent_id=clean_sid if is_sub else None,
                        subagent_type="Subagent" if is_sub else "",
                    ),
                    orca_index,
                    enrich,
                    force_orca=force_orca,
                    source_path=cwd_path,
                )
                prev = by_key.get(session_key)
                if prev is None or sess.updated_at > prev.updated_at or (sess.host_app == "orca" and prev.host_app != "orca"):
                    by_key[session_key] = sess

            for drow in snap.delegations:
                phase = ""
                detail = ""
                ref_dt = drow.updated_at or drow.completed_at or drow.dispatched_at
                if drow.state in _HERMES_ACTIVE_DELEGATION_STATES:
                    if ref_dt is not None and (now_ts - ref_dt.timestamp()) > _DELEGATION_ACTIVE_TTL_SECONDS:
                        continue
                    phase = "running"
                    detail = "子代理运行中"
                    updated_at = ref_dt or now_utc
                elif drow.completed_at is not None and -5.0 <= (now_ts - drow.completed_at.timestamp()) <= _COMPLETED_TTL_SECONDS:
                    phase = "completed"
                    detail = "子代理已完成"
                    updated_at = drow.completed_at
                else:
                    continue

                raw_parent = drow.parent_session_id or drow.origin_session_id
                clean_parent = sanitize_id(raw_parent, max_length=64) if raw_parent else ""
                clean_did = sanitize_id(drow.delegation_id, max_length=64) or drow.delegation_id
                parent_part = clean_parent or "orphan"
                session_key = f"log:hermes:{parent_part}:sub:{clean_did}"
                parent_cwd = cwd_by_sid.get(raw_parent) if raw_parent else None
                force_orca = db_is_orca or (
                    orca_index is not None and parent_cwd is not None and orca_index.is_orca_managed_path(parent_cwd)
                )
                sess = self._maybe_enrich(
                    AgentSession(
                        agent_id="hermes",
                        label=agent_display_label("hermes"),
                        phase=phase,
                        source="session_log",
                        session_key=session_key,
                        detail=detail,
                        started_at=drow.dispatched_at,
                        updated_at=updated_at,
                        pid=None,
                        is_subagent=True,
                        parent_session_id=clean_parent or None,
                        subagent_id=clean_did,
                        subagent_type="Subagent",
                    ),
                    orca_index,
                    enrich,
                    force_orca=force_orca,
                    source_path=parent_cwd,
                )
                prev = by_key.get(session_key)
                if prev is None or sess.updated_at > prev.updated_at or (sess.host_app == "orca" and prev.host_app != "orca"):
                    by_key[session_key] = sess

        return list(by_key.values())

    def _poll_trae(
        self,
        now_utc: datetime,
        orca_index: OrcaSessionIndex | None,
        enrich: EnrichFn | None,
    ) -> list[AgentSession]:
        db_paths = _dedup_paths(list(self._trae_db_paths))
        active_paths = set(db_paths)
        for stale in list(self._trae_cache):
            if stale not in active_paths:
                del self._trae_cache[stale]
        if not db_paths:
            return []

        now_ts = now_utc.timestamp()
        by_key: dict[str, AgentSession] = {}

        for db_path in db_paths:
            snap = self._get_trae_snapshot(db_path)
            if snap is None:
                continue
            db_is_orca = orca_index is not None and orca_index.is_orca_managed_path(db_path)
            threads_by_id = {t.thread_id: t for t in snap.threads}
            covered_threads: set[str] = set()

            for wf in snap.workflows:
                if wf.updated_at is None:
                    continue
                age = now_ts - wf.updated_at.timestamp()
                if age < -5.0 or age > _LOOKBACK_SECONDS:
                    continue
                if wf.status in _TRAE_ACTIVE_WORKFLOW_STATES:
                    phase = "running"
                    detail = f"执行 {wf.current_phase}" if wf.current_phase else "执行中"
                elif wf.status in _TRAE_COMPLETED_WORKFLOW_STATES and age <= _COMPLETED_TTL_SECONDS:
                    phase = "completed"
                    detail = "回合已完成"
                else:
                    continue

                thread_row = threads_by_id.get(wf.owner_thread_id) if wf.owner_thread_id else None
                if wf.owner_thread_id:
                    covered_threads.add(wf.owner_thread_id)
                raw_sid = wf.owner_thread_id or wf.run_id
                clean_sid = sanitize_id(raw_sid, max_length=64) or raw_sid
                raw_parent = thread_row.parent_thread_id if thread_row is not None else ""
                clean_parent = sanitize_id(raw_parent, max_length=64) if raw_parent else ""
                is_sub = bool(clean_parent)
                session_key = (
                    f"log:trae:{clean_parent}:sub:{clean_sid}" if is_sub else f"log:trae:{clean_sid}"
                )
                cwd_path = Path(thread_row.cwd) if (thread_row is not None and thread_row.cwd) else None
                force_orca = db_is_orca or (
                    orca_index is not None and cwd_path is not None and orca_index.is_orca_managed_path(cwd_path)
                )
                sess = self._maybe_enrich(
                    AgentSession(
                        agent_id="trae",
                        label=agent_display_label("trae"),
                        phase=phase,
                        source="session_log",
                        session_key=session_key,
                        detail=detail,
                        started_at=None,
                        updated_at=wf.updated_at,
                        pid=None,
                        is_subagent=is_sub,
                        parent_session_id=clean_parent or None,
                        subagent_id=clean_sid if is_sub else None,
                        subagent_type="Subagent" if is_sub else "",
                    ),
                    orca_index,
                    enrich,
                    force_orca=force_orca,
                    source_path=cwd_path,
                )
                prev = by_key.get(session_key)
                if prev is None or sess.updated_at > prev.updated_at:
                    by_key[session_key] = sess

            for tr in snap.threads:
                if tr.thread_id in covered_threads or tr.updated_at is None:
                    continue
                age = now_ts - tr.updated_at.timestamp()
                if age < -5.0 or age > _TRAE_THREAD_TTL_SECONDS:
                    continue
                clean_sid = sanitize_id(tr.thread_id, max_length=64) or tr.thread_id
                clean_parent = sanitize_id(tr.parent_thread_id, max_length=64) if tr.parent_thread_id else ""
                is_sub = bool(clean_parent)
                session_key = (
                    f"log:trae:{clean_parent}:sub:{clean_sid}" if is_sub else f"log:trae:{clean_sid}"
                )
                cwd_path = Path(tr.cwd) if tr.cwd else None
                force_orca = db_is_orca or (
                    orca_index is not None and cwd_path is not None and orca_index.is_orca_managed_path(cwd_path)
                )
                sess = self._maybe_enrich(
                    AgentSession(
                        agent_id="trae",
                        label=agent_display_label("trae"),
                        phase="running",
                        source="session_log",
                        session_key=session_key,
                        detail="思考中",
                        started_at=None,
                        updated_at=tr.updated_at,
                        pid=None,
                        is_subagent=is_sub,
                        parent_session_id=clean_parent or None,
                        subagent_id=clean_sid if is_sub else None,
                        subagent_type="Subagent" if is_sub else "",
                    ),
                    orca_index,
                    enrich,
                    force_orca=force_orca,
                    source_path=cwd_path,
                )
                prev = by_key.get(session_key)
                if prev is None or sess.updated_at > prev.updated_at:
                    by_key[session_key] = sess

        return list(by_key.values())

    def _poll_qoder(
        self,
        now_utc: datetime,
        seen_paths: set[Path],
        orca_index: OrcaSessionIndex | None,
        enrich: EnrichFn | None,
    ) -> list[AgentSession]:
        roots = _dedup_paths(list(self._qoder_log_roots))
        if not roots:
            return []
        by_key: dict[str, AgentSession] = {}
        for root in roots:
            for path, st, age in iter_recent_jsonl(root, now_utc, _LOOKBACK_SECONDS, dir_cache=self._dir_cache):
                try:
                    rel_parts = path.relative_to(root).parts
                except ValueError:
                    continue
                if "segments" not in rel_parts:
                    continue
                seen_paths.add(path)
                state = self._read_jsonl_cached(path, st, _classify_qoder_records)
                if state is None:
                    continue
                if state.kind == "completed":
                    if age > _COMPLETED_TTL_SECONDS:
                        continue
                    phase = "completed"
                elif state.kind == "tool":
                    if age > _TOOL_TTL_SECONDS:
                        continue
                    phase = "running"
                else:
                    if age > _RUNNING_TTL_SECONDS:
                        continue
                    phase = "running"

                raw_sid = (
                    path.parent.parent.name
                    if path.parent.name == "segments" and path.parent.parent != root
                    else path.stem
                )
                clean_sid = sanitize_id(raw_sid, max_length=64) or path.stem
                session_key = f"log:qoder:{clean_sid}"
                mtime_utc = datetime.fromtimestamp(st.st_mtime_ns / 1_000_000_000.0, tz=UTC)
                sess = self._maybe_enrich(
                    AgentSession(
                        agent_id="qoder",
                        label=agent_display_label("qoder"),
                        phase=phase,
                        source="session_log",
                        session_key=session_key,
                        detail=state.detail,
                        started_at=None,
                        updated_at=mtime_utc,
                        pid=None,
                    ),
                    orca_index,
                    enrich,
                    source_path=path,
                )
                prev = by_key.get(session_key)
                if prev is None or sess.updated_at > prev.updated_at:
                    by_key[session_key] = sess
        return list(by_key.values())

    def _poll_openclaw(
        self,
        now_utc: datetime,
        seen_paths: set[Path],
        orca_index: OrcaSessionIndex | None,
        enrich: EnrichFn | None,
    ) -> list[AgentSession]:
        roots = _dedup_paths(list(self._openclaw_roots))
        if not roots:
            return []
        by_key: dict[str, AgentSession] = {}
        for root in roots:
            for path, st, age in iter_recent_jsonl(root, now_utc, _LOOKBACK_SECONDS, dir_cache=self._dir_cache):
                try:
                    rel_parts = path.relative_to(root).parts
                except ValueError:
                    continue
                if "sessions" not in rel_parts:
                    continue
                seen_paths.add(path)
                is_traj = path.name.endswith(".trajectory.jsonl")
                state = self._read_jsonl_cached(
                    path,
                    st,
                    _classify_openclaw_trajectory if is_traj else _classify_openclaw_session,
                )
                if state is None:
                    continue
                if state.kind == "completed":
                    if age > _COMPLETED_TTL_SECONDS:
                        continue
                    phase = "completed"
                elif state.kind == "tool":
                    if age > _TOOL_TTL_SECONDS:
                        continue
                    phase = "running"
                else:
                    if age > _RUNNING_TTL_SECONDS:
                        continue
                    phase = "running"

                raw_sid = path.name.removesuffix(".trajectory.jsonl").removesuffix(".jsonl")
                clean_sid = sanitize_id(raw_sid, max_length=64) or path.stem
                session_key = f"log:openclaw:{clean_sid}"
                mtime_utc = datetime.fromtimestamp(st.st_mtime_ns / 1_000_000_000.0, tz=UTC)
                sess = self._maybe_enrich(
                    AgentSession(
                        agent_id="openclaw",
                        label=agent_display_label("openclaw"),
                        phase=phase,
                        source="session_log",
                        session_key=session_key,
                        detail=state.detail,
                        started_at=None,
                        updated_at=mtime_utc,
                        pid=None,
                    ),
                    orca_index,
                    enrich,
                    source_path=path,
                )
                prev = by_key.get(session_key)
                if prev is None or sess.updated_at > prev.updated_at:
                    by_key[session_key] = sess
        return list(by_key.values())

    def poll(
        self,
        prefs: AgentPreferences,
        now_utc: datetime,
        *,
        orca_roots: OrcaDiscoveredRoots | None = None,
        orca_index: OrcaSessionIndex | None = None,
        enrich: EnrichFn | None = None,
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
            sessions.extend(self._poll_qoder(now_utc, seen_paths, orca_index, enrich))
        if "openclaw" in enabled:
            sessions.extend(self._poll_openclaw(now_utc, seen_paths, orca_index, enrich))

        for stale_path in list(self._jsonl_cache):
            if stale_path not in seen_paths:
                del self._jsonl_cache[stale_path]

        return sessions
