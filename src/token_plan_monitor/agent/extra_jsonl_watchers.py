"""Read-only JSONL tail watchers for Qoder and OpenClaw."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import dedup_paths, is_unsafe_path
from ..core.orca_discovery import OrcaSessionIndex
from .extra_db_watchers import (
    _COMPLETED_TTL_SECONDS,
    _LOOKBACK_SECONDS,
    _PARENT_SUBAGENT_GRACE_SECONDS,
    _RUNNING_TTL_SECONDS,
    _TOOL_TTL_SECONDS,
    EnrichFn,
    IsUnsafeFn,
    _maybe_enrich,
    _parse_ts,
)
from .log_scanner import iter_recent_jsonl
from .models import AgentSession, agent_display_label, sanitize_id

_QODER_ACTIVE_TYPES = frozenset(("hook.started", "tool.started", "turn.started", "model.started"))
_QODER_FINISHED_TYPES = frozenset(("session.phase.finished", "turn.finished", "hook.finished"))

_OPENCLAW_TRAJ_ACTIVE = frozenset(("prompt.submitted", "context.compiled"))
_OPENCLAW_TRAJ_FINISHED = frozenset(("model.completed", "session.ended"))
_OPENCLAW_TOOL_REASONS = frozenset(("tooluse", "tool_use", "tool_calls"))
_OPENCLAW_STOP_REASONS = frozenset(("stop", "end_turn", "length"))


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


def _append_extra_waiting_parents(
    watcher: Any,
    by_key: dict[str, AgentSession],
    agent_id: str,
    now_utc: datetime,
    orca_index: OrcaSessionIndex | None,
    enrich: EnrichFn | None,
    orchestration: Any = None,
) -> None:
    """Keep parent sessions alive in ``waiting`` beyond 180s while child tasks run + 30s grace."""
    parent_grace: dict[tuple[str, str], datetime] = getattr(watcher, "_extra_parent_grace", {})
    if not hasattr(watcher, "_extra_parent_grace"):
        watcher._extra_parent_grace = parent_grace
    active_p: set[str] = set()
    for sess in list(by_key.values()):
        if sess.is_subagent and sess.parent_session_id and not sess.parent_orca_session_id and sess.phase in ("running", "waiting_approval"):
            active_p.add(sess.parent_session_id)
            parent_grace[(agent_id, sess.parent_session_id)] = now_utc
    if orchestration is not None and orca_index is not None:
        for creator_sid in (orchestration.children_by_creator_session or ()):
            c_info = orca_index.lookup_by_orca_session_id(creator_sid)
            if c_info is not None and c_info.agent_id == agent_id and orchestration.has_active_or_grace_children(
                creator_sid, now_utc, grace_seconds=_PARENT_SUBAGENT_GRACE_SECONDS
            ):
                nid = c_info.native_session_ids[0] if c_info.native_session_ids else c_info.orca_session_id
                clean = sanitize_id(nid, max_length=64) or nid
                active_p.add(clean)
                parent_grace[(agent_id, clean)] = now_utc
    for (aid, psid), last_seen in list(parent_grace.items()):
        if aid != agent_id:
            continue
        age_g = (now_utc - last_seen).total_seconds()
        if psid not in active_p and (age_g < 0.0 or age_g > _PARENT_SUBAGENT_GRACE_SECONDS):
            del parent_grace[(aid, psid)]
            continue
        pkey = f"log:{agent_id}:{psid}"
        if pkey in by_key:
            continue
        by_key[pkey] = _maybe_enrich(
            AgentSession(
                agent_id=agent_id, label=agent_display_label(agent_id), phase="waiting",
                source="session_log", session_key=pkey, detail="等待子任务",
                started_at=None, updated_at=now_utc, pid=None,
            ),
            orca_index, enrich,
        )


def poll_qoder(
    watcher: Any,
    now_utc: datetime,
    seen_paths: set[Path],
    orca_index: OrcaSessionIndex | None,
    enrich: EnrichFn | None,
    *,
    is_unsafe: IsUnsafeFn = is_unsafe_path,
    orchestration: Any = None,
) -> list[AgentSession]:
    roots = dedup_paths(list(watcher._qoder_log_roots), is_unsafe=is_unsafe)
    if not roots:
        return []
    by_key: dict[str, AgentSession] = {}
    for root in roots:
        for path, st, age in iter_recent_jsonl(
            root,
            now_utc,
            _LOOKBACK_SECONDS,
            dir_cache=watcher._dir_cache,
            state=getattr(watcher, "_scanner_state", None),
        ):
            try:
                rel_parts = path.relative_to(root).parts
            except ValueError:
                continue
            if "segments" not in rel_parts:
                continue
            seen_paths.add(path)
            state = watcher._read_jsonl_cached(path, st, _classify_qoder_records)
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
            sess = _maybe_enrich(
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
    _append_extra_waiting_parents(watcher, by_key, "qoder", now_utc, orca_index, enrich, orchestration)
    return list(by_key.values())


def poll_openclaw(
    watcher: Any,
    now_utc: datetime,
    seen_paths: set[Path],
    orca_index: OrcaSessionIndex | None,
    enrich: EnrichFn | None,
    *,
    is_unsafe: IsUnsafeFn = is_unsafe_path,
    orchestration: Any = None,
) -> list[AgentSession]:
    roots = dedup_paths(list(watcher._openclaw_roots), is_unsafe=is_unsafe)
    if not roots:
        return []
    by_key: dict[str, AgentSession] = {}
    for root in roots:
        for path, st, age in iter_recent_jsonl(
            root,
            now_utc,
            _LOOKBACK_SECONDS,
            dir_cache=watcher._dir_cache,
            state=getattr(watcher, "_scanner_state", None),
        ):
            try:
                rel_parts = path.relative_to(root).parts
            except ValueError:
                continue
            if "sessions" not in rel_parts:
                continue
            seen_paths.add(path)
            is_traj = path.name.endswith(".trajectory.jsonl")
            state = watcher._read_jsonl_cached(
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
            sess = _maybe_enrich(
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
    _append_extra_waiting_parents(watcher, by_key, "openclaw", now_utc, orca_index, enrich, orchestration)
    return list(by_key.values())
