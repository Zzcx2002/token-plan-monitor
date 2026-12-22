"""Notification transition and cooldown evaluation for local AI agents."""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from .models import (
    AgentActivitySnapshot,
    AgentNotificationEvent,
    AgentPreferences,
    AgentSession,
)

_UUID_PREFIX_RE = re.compile(r"^[0-9a-fA-F-]{8,}$")
_MAX_BACKWARD_CLOCK_SKEW = timedelta(seconds=5)


def id_matches(a: str, b: str) -> bool:
    """Return True if ``a`` and ``b`` are equal or share a matching >=8-char prefix."""
    if a == b:
        return True
    if len(a) < 8 or len(b) < 8:
        return False
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if not long.startswith(short):
        return False
    if len(short) >= 12 or not long[len(short)].isalnum():
        return True
    return bool(_UUID_PREFIX_RE.fullmatch(short) and _UUID_PREFIX_RE.fullmatch(long))


def _canonical_session_id(session: AgentSession) -> str:
    if session.is_subagent and session.subagent_id:
        return session.subagent_id
    return session.session_key.rsplit(":", 1)[-1]


def _find_correlated_previous(
    session: AgentSession,
    prev_by_key: dict[str, AgentSession],
) -> AgentSession | None:
    """Find previous session state even if a session was promoted or demoted."""
    direct = prev_by_key.get(session.session_key)
    if direct is not None:
        return direct
    target_id = _canonical_session_id(session)
    if not target_id or target_id == "default":
        return None
    for prev in prev_by_key.values():
        if prev.agent_id != session.agent_id:
            continue
        prev_suffix = prev.session_key.rsplit(":", 1)[-1]
        if (prev.subagent_id and id_matches(prev.subagent_id, target_id)) or id_matches(
            prev_suffix, target_id
        ):
            return prev
    return None


def evaluate_agent_notifications(
    previous: AgentActivitySnapshot | None,
    current: AgentActivitySnapshot,
    prefs: AgentPreferences,
    cooldowns: dict[tuple[str, ...], datetime],
    now: datetime,
) -> tuple[list[AgentNotificationEvent], dict[tuple[str, ...], datetime]]:
    """Return (events, updated cooldowns) without mutating ``cooldowns``."""
    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    cooldown_delta = timedelta(seconds=prefs.notify_cooldown_seconds)
    next_cooldowns: dict[tuple[str, ...], datetime] = {}
    for key, ts in cooldowns.items():
        clamped = now_utc if timedelta(0) < (ts - now_utc) <= _MAX_BACKWARD_CLOCK_SKEW else ts
        if timedelta(0) <= (now_utc - clamped) < cooldown_delta:
            next_cooldowns[key] = clamped
    if not prefs.enabled:
        return [], next_cooldowns

    prev_by_key = {s.session_key: s for s in (previous.sessions if previous else ())}
    events: list[AgentNotificationEvent] = []

    for session in current.sessions:
        prev = _find_correlated_previous(session, prev_by_key)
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
            and not (prev_phase == "waiting" and prev is not None and session.updated_at <= prev.updated_at)
            and prefs.notify_on_complete
            and (not session.is_subagent or prefs.notify_on_subagent_complete)
        ):
            category = "agent_completed"

        if category is None:
            continue

        canonical_id = _canonical_session_id(session)
        key = (session.agent_id, canonical_id, category)
        last_sent = next_cooldowns.get(key)
        if last_sent is None and len(canonical_id) >= 8:
            for c_key, c_ts in next_cooldowns.items():
                if (
                    len(c_key) == 3
                    and c_key[0] == session.agent_id
                    and c_key[2] == category
                    and id_matches(canonical_id, c_key[1])
                ):
                    if last_sent is None or c_ts > last_sent:
                        last_sent = c_ts
        if last_sent is not None and timedelta(0) <= (now_utc - last_sent) < cooldown_delta:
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
                host_app=session.host_app,
                workspace_label=session.workspace_label,
            )
        )
        next_cooldowns[key] = now_utc

    return events, next_cooldowns
