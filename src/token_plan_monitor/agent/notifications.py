"""Notification transition and cooldown evaluation for local AI agents."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .models import (
    AgentActivitySnapshot,
    AgentNotificationEvent,
    AgentPreferences,
    AgentSession,
)


def _find_correlated_previous(
    session: AgentSession,
    prev_by_key: dict[str, AgentSession],
) -> AgentSession | None:
    """Find previous session state even if a session was promoted or demoted."""
    direct = prev_by_key.get(session.session_key)
    if direct is not None:
        return direct
    target_id = (
        session.subagent_id
        if session.is_subagent and session.subagent_id
        else session.session_key.rsplit(":", 1)[-1]
    )
    if not target_id or target_id == "default":
        return None
    for prev in prev_by_key.values():
        if prev.agent_id != session.agent_id:
            continue
        if prev.subagent_id == target_id or prev.session_key.rsplit(":", 1)[-1] == target_id:
            return prev
    return None


def evaluate_agent_notifications(
    previous: AgentActivitySnapshot | None,
    current: AgentActivitySnapshot,
    prefs: AgentPreferences,
    cooldowns: dict[tuple[str, str], datetime],
    now: datetime,
) -> tuple[list[AgentNotificationEvent], dict[tuple[str, str], datetime]]:
    """Return (events, updated cooldowns) without mutating ``cooldowns``."""
    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    cooldown_delta = timedelta(seconds=prefs.notify_cooldown_seconds)
    next_cooldowns = {
        key: ts
        for key, ts in cooldowns.items()
        if timedelta(0) <= (now_utc - ts) < cooldown_delta
    }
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
            and prefs.notify_on_complete
            and (not session.is_subagent or prefs.notify_on_subagent_complete)
        ):
            category = "agent_completed"

        if category is None:
            continue

        key = (session.session_key, category)
        last_sent = next_cooldowns.get(key)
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
            )
        )
        next_cooldowns[key] = now_utc

    return events, next_cooldowns
