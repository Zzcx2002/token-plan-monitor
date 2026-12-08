"""Pure state fusion, hysteresis, and notification rules for local AI agents."""
from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from .models import (
    ACTIVE_PHASES as ACTIVE_PHASES,
)
from .models import (
    AGENT_CATALOG as AGENT_CATALOG,
)
from .models import (
    AGENT_CATALOG_BY_ID as AGENT_CATALOG_BY_ID,
)
from .models import (
    AGENT_PHASES as AGENT_PHASES,
)
from .models import (
    DEFAULT_ENABLED_AGENTS as DEFAULT_ENABLED_AGENTS,
)
from .models import (
    PHASE_PRIORITY as PHASE_PRIORITY,
)
from .models import (
    AgentActivitySnapshot as AgentActivitySnapshot,
)
from .models import (
    AgentCatalogEntry as AgentCatalogEntry,
)
from .models import (
    AgentNotificationEvent as AgentNotificationEvent,
)
from .models import (
    AgentPreferences as AgentPreferences,
)
from .models import (
    AgentSession as AgentSession,
)
from .models import (
    CustomAgentSpec as CustomAgentSpec,
)
from .models import (
    agent_display_label as agent_display_label,
)
from .models import (
    agent_sf_symbol as agent_sf_symbol,
)
from .models import (
    catalog_entry_for as catalog_entry_for,
)
from .models import (
    format_custom_patterns as format_custom_patterns,
)
from .models import (
    parse_custom_patterns as parse_custom_patterns,
)
from .models import (
    sanitize_detail as sanitize_detail,
)

logger = logging.getLogger(__name__)

POST_HOOK_FLUSH_SKEW_SECONDS = 1.0
PIDLESS_COMPLETED_PROC_COOLDOWN_SECONDS = 3.0


def _is_enabled(agent_id: str, prefs: AgentPreferences) -> bool:
    if not prefs.enabled:
        return False
    if agent_id in prefs.enabled_agents:
        return True
    return any(spec.agent_id == agent_id for spec in prefs.custom_agents)


def _session_sort_key(session: AgentSession) -> tuple[int, int, float, str, str]:
    if session.phase in ("running", "waiting_approval"):
        time_key = session.started_at.timestamp() if session.started_at is not None else float("inf")
    else:
        time_key = -session.updated_at.timestamp()
    return (
        PHASE_PRIORITY.get(session.phase, 99),
        1 if session.is_subagent else 0,
        time_key,
        session.label.lower(),
        session.session_key,
    )


def _clone_session(
    session: AgentSession,
    *,
    phase: str | None = None,
    source: str | None = None,
    detail: str | None = None,
    started_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> AgentSession:
    return AgentSession(
        agent_id=session.agent_id,
        label=session.label,
        phase=phase if phase is not None else session.phase,
        source=source if source is not None else session.source,
        session_key=session.session_key,
        detail=detail if detail is not None else session.detail,
        started_at=started_at,
        updated_at=updated_at if updated_at is not None else session.updated_at,
        pid=session.pid,
        is_subagent=session.is_subagent,
        parent_session_id=session.parent_session_id,
        subagent_id=session.subagent_id,
        subagent_type=session.subagent_type,
    )


def _merge_hook_sessions(
    hooks: list[AgentSession],
    prev_by_key: dict[str, AgentSession],
) -> dict[str, AgentSession]:
    merged: dict[str, AgentSession] = {}
    for session in hooks:
        prev = prev_by_key.get(session.session_key)
        started_at = session.started_at
        if started_at is None:
            if prev is not None and prev.started_at is not None and prev.phase in ("running", "waiting_approval"):
                started_at = prev.started_at
            elif session.phase in ("running", "waiting_approval"):
                started_at = session.updated_at
        merged[session.session_key] = _clone_session(session, started_at=started_at)
    return merged


def _merge_log_sessions(
    logs: list[AgentSession],
    hook_by_sid: dict[tuple[str, str], AgentSession],
    hook_by_sub_id: dict[tuple[str, str], AgentSession],
    hook_main_working_agents: set[str],
    hook_main_completed_agents: set[str],
    hook_has_default_sid: set[str],
    prev_by_key: dict[str, AgentSession],
    merged: dict[str, AgentSession],
) -> None:
    flush_skew = timedelta(seconds=POST_HOOK_FLUSH_SKEW_SECONDS)
    for session in logs:
        if session.is_subagent:
            matched_sub_hook = (
                hook_by_sub_id.get((session.agent_id, session.subagent_id))
                if session.subagent_id
                else None
            )
            if matched_sub_hook is not None:
                if matched_sub_hook.phase in ("running", "waiting_approval"):
                    continue
                if session.phase == "completed" or session.updated_at <= matched_sub_hook.updated_at + flush_skew:
                    continue
        else:
            sid = session.session_key.rsplit(":", 1)[-1]
            matched_hook = hook_by_sid.get((session.agent_id, sid))
            if matched_hook is not None:
                if matched_hook.phase in ("running", "waiting_approval"):
                    continue
                if session.phase == "completed" or session.updated_at <= matched_hook.updated_at + flush_skew:
                    continue
            elif session.agent_id in hook_main_working_agents and (
                session.agent_id in hook_has_default_sid or session.phase == "completed"
            ):
                continue
            elif session.phase == "completed" and session.agent_id in hook_main_completed_agents:
                continue

        prev = prev_by_key.get(session.session_key)
        started_at = session.started_at
        updated_at = session.updated_at
        if session.phase in ("running", "waiting_approval"):
            if prev is not None and prev.started_at is not None and prev.phase in ("running", "waiting_approval"):
                started_at = prev.started_at
            elif started_at is None:
                started_at = session.updated_at
        elif session.phase == "completed" and prev is not None:
            if prev.started_at is not None:
                started_at = prev.started_at
            if prev.phase == "completed":
                updated_at = prev.updated_at
        merged[session.session_key] = _clone_session(
            session, started_at=started_at, updated_at=updated_at,
        )


def _merge_process_sessions(
    procs: list[AgentSession],
    hook_pids: set[int],
    authoritative_working_agents: set[str],
    authoritative_completed_agents: set[str],
    authoritative_pidless_completed_recent: set[str],
    merged_subagent_pids: set[tuple[str, int]],
    prev_by_key: dict[str, AgentSession],
    merged: dict[str, AgentSession],
    now_utc: datetime,
    completed_dwell_seconds: float,
) -> None:
    for session in procs:
        if session.pid is not None and session.pid in hook_pids:
            continue
        if session.is_subagent:
            if session.pid is not None and (session.agent_id, session.pid) in merged_subagent_pids:
                continue
        else:
            if session.agent_id in authoritative_working_agents and session.phase in ("idle", "running"):
                continue
            if session.agent_id in authoritative_completed_agents and session.phase == "idle":
                continue
            if session.agent_id in authoritative_pidless_completed_recent and session.phase == "running":
                continue

        prev = prev_by_key.get(session.session_key)
        phase = session.phase
        detail = session.detail
        started_at = session.started_at

        if phase in ("running", "waiting_approval"):
            if prev is not None and prev.started_at is not None and prev.phase in ("running", "waiting_approval"):
                started_at = prev.started_at
            elif started_at is None:
                started_at = now_utc
        elif phase == "idle" and prev is not None:
            if prev.phase == "completed":
                age = (now_utc - prev.updated_at).total_seconds()
                if age < completed_dwell_seconds:
                    merged[session.session_key] = _clone_session(
                        session,
                        phase="completed",
                        source=prev.source,
                        detail=prev.detail or "已完成",
                        started_at=prev.started_at,
                        updated_at=prev.updated_at,
                    )
                    continue
            elif prev.phase == "running" and prev.started_at is not None:
                active_duration = (now_utc - prev.started_at).total_seconds()
                if active_duration >= 8.0:
                    merged[session.session_key] = _clone_session(
                        session,
                        phase="completed",
                        source="process_active",
                        detail="运行已结束",
                        started_at=prev.started_at,
                        updated_at=now_utc,
                    )
                    continue

        merged[session.session_key] = _clone_session(
            session, phase=phase, detail=detail, started_at=started_at,
        )


def _carry_forward_vanished(
    prev_sessions: tuple[AgentSession, ...],
    prefs: AgentPreferences,
    merged: dict[str, AgentSession],
    hook_main_active_agents: set[str],
    hook_by_sub_id: dict[tuple[str, str], AgentSession],
    authoritative_active_agents: set[str],
    merged_subagent_pids: set[tuple[str, int]],
    now_utc: datetime,
    completed_dwell_seconds: float,
    exit_grace_seconds: float,
) -> None:
    """Carry forward brief exit grace or completed dwell for sessions that vanished."""
    merged_subagent_ids: set[tuple[str, str]] = set()
    for s in merged.values():
        if s.is_subagent and s.subagent_id:
            merged_subagent_ids.add((s.agent_id, s.subagent_id))
            merged_subagent_ids.add((s.agent_id, s.subagent_id[:36]))
    for prev in prev_sessions:
        if prev.session_key in merged or not _is_enabled(prev.agent_id, prefs):
            continue
        if prev.source == "session_log":
            if not prev.is_subagent and prev.agent_id in hook_main_active_agents:
                continue
            if not prev.is_subagent:
                prev_root = prev.session_key.split(":", 2)[-1]
                if (prev.agent_id, prev_root) in merged_subagent_ids:
                    continue
            if prev.is_subagent and prev.subagent_id and (prev.agent_id, prev.subagent_id) in hook_by_sub_id:
                continue
        if prev.source in ("process", "process_active"):
            if not prev.is_subagent and prev.agent_id in authoritative_active_agents:
                continue
            if prev.is_subagent and prev.pid is not None and (prev.agent_id, prev.pid) in merged_subagent_pids:
                continue
        age = (now_utc - prev.updated_at).total_seconds()
        if prev.phase == "completed" and age < completed_dwell_seconds:
            merged[prev.session_key] = prev
        elif prev.phase == "running":
            if prev.source == "process_active" and prev.started_at is not None:
                active_duration = (now_utc - prev.started_at).total_seconds()
                if active_duration >= 8.0:
                    merged[prev.session_key] = _clone_session(
                        prev,
                        phase="completed",
                        source="process_active",
                        detail="子代理已结束" if prev.is_subagent else "任务已结束",
                        started_at=prev.started_at,
                        updated_at=now_utc,
                    )
                    continue
            if age < exit_grace_seconds:
                merged[prev.session_key] = prev


def merge_agent_signals(
    hook_sessions: Iterable[AgentSession],
    process_sessions: Iterable[AgentSession],
    prefs: AgentPreferences,
    previous: AgentActivitySnapshot | None,
    now: datetime,
    *,
    log_sessions: Iterable[AgentSession] = (),
    completed_dwell_seconds: float = 8.0,
    exit_grace_seconds: float = 2.5,
) -> AgentActivitySnapshot:
    """Fuse hook/state-file, session-log, and process signals with hysteresis and dwell."""
    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    if not prefs.enabled:
        return AgentActivitySnapshot(sessions=(), observed_at=now_utc)

    prev_sessions = previous.sessions if previous is not None else ()
    prev_by_key: dict[str, AgentSession] = {s.session_key: s for s in prev_sessions}

    hooks = [s for s in hook_sessions if _is_enabled(s.agent_id, prefs)]
    logs = [s for s in log_sessions if _is_enabled(s.agent_id, prefs)]
    procs = [s for s in process_sessions if _is_enabled(s.agent_id, prefs)]

    hook_pids = {s.pid for s in hooks if s.pid is not None}
    hook_main_working_agents = {
        s.agent_id for s in hooks if not s.is_subagent and s.phase in ("running", "waiting_approval")
    }
    hook_main_completed_agents = {
        s.agent_id for s in hooks if not s.is_subagent and s.phase == "completed"
    }
    hook_main_active_agents = hook_main_working_agents | hook_main_completed_agents
    hook_by_sid = {
        (s.agent_id, s.session_key.rsplit(":", 1)[-1]): s
        for s in hooks
        if not s.is_subagent and s.phase in ACTIVE_PHASES
    }
    hook_has_default_sid = {s_agent for (s_agent, sid) in hook_by_sid if sid == "default"}
    hook_by_sub_id = {
        (s.agent_id, s.subagent_id): s
        for s in hooks
        if s.is_subagent and s.subagent_id and s.phase in ACTIVE_PHASES
    }

    merged = _merge_hook_sessions(hooks, prev_by_key)
    _merge_log_sessions(
        logs,
        hook_by_sid,
        hook_by_sub_id,
        hook_main_working_agents,
        hook_main_completed_agents,
        hook_has_default_sid,
        prev_by_key,
        merged,
    )

    authoritative_working_agents = hook_main_working_agents | {
        s.agent_id
        for s in merged.values()
        if not s.is_subagent and s.phase in ("running", "waiting_approval")
    }
    authoritative_completed_agents = hook_main_completed_agents | {
        s.agent_id
        for s in merged.values()
        if not s.is_subagent and s.phase == "completed"
    }
    authoritative_pidless_completed_recent = {
        s.agent_id
        for s in merged.values()
        if (
            not s.is_subagent
            and s.phase == "completed"
            and s.pid is None
            and -5.0 <= (now_utc - s.updated_at).total_seconds() <= PIDLESS_COMPLETED_PROC_COOLDOWN_SECONDS
        )
    }
    authoritative_active_agents = authoritative_working_agents | authoritative_completed_agents
    merged_subagent_pids = {
        (s.agent_id, s.pid) for s in merged.values() if s.is_subagent and s.pid is not None
    }

    _merge_process_sessions(
        procs,
        hook_pids,
        authoritative_working_agents,
        authoritative_completed_agents,
        authoritative_pidless_completed_recent,
        merged_subagent_pids,
        prev_by_key,
        merged,
        now_utc,
        completed_dwell_seconds,
    )
    _carry_forward_vanished(
        prev_sessions,
        prefs,
        merged,
        hook_main_active_agents,
        hook_by_sub_id,
        authoritative_active_agents,
        merged_subagent_pids,
        now_utc,
        completed_dwell_seconds,
        exit_grace_seconds,
    )

    ordered = tuple(sorted(merged.values(), key=_session_sort_key))
    return AgentActivitySnapshot(sessions=ordered, observed_at=now_utc)


def evaluate_agent_notifications(
    previous: AgentActivitySnapshot | None,
    current: AgentActivitySnapshot,
    prefs: AgentPreferences,
    cooldowns: dict[tuple[str, str], datetime],
    now: datetime,
) -> tuple[list[AgentNotificationEvent], dict[tuple[str, str], datetime]]:
    """Return (events, updated cooldowns) without mutating ``cooldowns``."""
    next_cooldowns = dict(cooldowns)
    if not prefs.enabled:
        return [], next_cooldowns

    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    cooldown_delta = timedelta(seconds=prefs.notify_cooldown_seconds)
    prev_by_key = {s.session_key: s for s in (previous.sessions if previous else ())}
    events: list[AgentNotificationEvent] = []

    for session in current.sessions:
        prev = prev_by_key.get(session.session_key)
        prev_phase = prev.phase if prev is not None else None

        category: str | None = None
        if (
            session.phase == "waiting_approval"
            and prev_phase != "waiting_approval"
            and prefs.notify_on_approval
        ):
            category = "agent_waiting_approval"
        elif (
            session.phase == "completed"
            and prev_phase != "completed"
            and prefs.notify_on_complete
            and (not session.is_subagent or prefs.notify_on_subagent_complete)
        ):
            category = "agent_completed"

        if category is None:
            continue

        cooldown_scope = (
            f"{session.agent_id}:sub:{session.subagent_id or session.session_key}"
            if session.is_subagent
            else session.agent_id
        )
        key = (cooldown_scope, category)
        last_sent = next_cooldowns.get(key)
        if last_sent is not None and (now_utc - last_sent) < cooldown_delta:
            continue

        events.append(
            AgentNotificationEvent(
                category=category,
                agent_id=session.agent_id,
                label=session.label,
                session_key=session.session_key,
                detail=session.detail,
                is_subagent=session.is_subagent,
                subagent_type=session.subagent_type,
            )
        )
        next_cooldowns[key] = now_utc

    return events, next_cooldowns
