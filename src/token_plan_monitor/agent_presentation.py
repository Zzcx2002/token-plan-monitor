"""Pure presentation formatting for local AI agent activity across macOS & Windows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from .agent_activity import (
    ACTIVE_PHASES,
    AgentActivitySnapshot,
    AgentNotificationEvent,
    AgentSession,
    agent_display_label,
    agent_sf_symbol,
)

PHASE_LABELS: dict[str, str] = {
    "waiting_approval": "等待确认",
    "running": "执行中",
    "completed": "已完成",
    "idle": "待机中",
}

PHASE_TONE_ROLES: dict[str, str] = {
    "waiting_approval": "warning",
    "running": "info",
    "completed": "ok",
    "idle": "muted",
}

SOURCE_LABELS: dict[str, str] = {
    "hook": "Hook 精确",
    "state_file": "状态上报",
    "process_active": "进程活跃",
    "process": "进程待机",
}


@dataclass(frozen=True)
class AgentChip:
    """View model for one compact agent chip or list row."""

    agent_id: str
    label: str
    short_label: str
    phase: str
    phase_label: str
    tone_role: str
    detail: str
    source_label: str
    elapsed_text: str
    sf_symbol: str


def format_elapsed(started_at: datetime | None, now: datetime | None = None) -> str:
    """Return compact tabular elapsed text (e.g. ``01:24`` or ``12分``)."""
    if started_at is None:
        return ""
    now_utc = (now or datetime.now(UTC))
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=UTC)
    seconds = max(0, int((now_utc - started_at).total_seconds()))
    if seconds < 3600:
        minutes, secs = divmod(seconds, 60)
        return f"{minutes:02d}:{secs:02d}"
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    return f"{hours}h{minutes:02d}"


def visible_hud_sessions(
    snapshot: AgentActivitySnapshot | None,
    *,
    include_idle: bool = False,
) -> tuple[AgentSession, ...]:
    """Return sessions eligible for compact HUD / floating island display."""
    if snapshot is None or not snapshot.sessions:
        return ()
    if include_idle:
        return snapshot.sessions
    return tuple(s for s in snapshot.sessions if s.phase in ACTIVE_PHASES)


def chip_for_session(
    session: AgentSession,
    *,
    now: datetime | None = None,
) -> AgentChip:
    phase_label = PHASE_LABELS.get(session.phase, session.phase)
    return AgentChip(
        agent_id=session.agent_id,
        label=session.label,
        short_label=agent_display_label(session.agent_id, short=True),
        phase=session.phase,
        phase_label=phase_label,
        tone_role=PHASE_TONE_ROLES.get(session.phase, "muted"),
        detail=session.detail,
        source_label=SOURCE_LABELS.get(session.source, session.source),
        elapsed_text=format_elapsed(session.started_at, now) if session.phase in ("running", "waiting_approval") else "",
        sf_symbol=agent_sf_symbol(session.agent_id),
    )


def agent_chips(
    snapshot: AgentActivitySnapshot | None,
    *,
    max_visible: int = 2,
    include_idle: bool = False,
    now: datetime | None = None,
) -> tuple[tuple[AgentChip, ...], int]:
    """Return ``(visible_chips, overflow_count)`` for compact single-row strips."""
    sessions = visible_hud_sessions(snapshot, include_idle=include_idle)
    if not sessions:
        return (), 0
    cap = max(1, max_visible)
    visible = tuple(chip_for_session(s, now=now) for s in sessions[:cap])
    overflow = max(0, len(sessions) - cap)
    return visible, overflow


def island_headline(
    snapshot: AgentActivitySnapshot | None,
    *,
    include_idle: bool = False,
    now: datetime | None = None,
) -> tuple[str, str, str, int]:
    """Return ``(headline, primary_phase, elapsed, overflow_count)`` for compact island pill."""
    sessions = visible_hud_sessions(snapshot, include_idle=include_idle)
    if not sessions:
        return "", "none", "", 0
    lead = sessions[0]
    short = agent_display_label(lead.agent_id, short=True)
    phase_text = PHASE_LABELS.get(lead.phase, lead.phase)
    headline = f"{short} · {phase_text}"
    elapsed = format_elapsed(lead.started_at, now) if lead.phase in ("running", "waiting_approval") else ""
    overflow = max(0, len(sessions) - 1)
    return headline, lead.phase, elapsed, overflow


def agent_summary_pill(snapshot: AgentActivitySnapshot | None) -> tuple[str, str]:
    """Return ``(pill_text, tone_role)`` for the details window section header."""
    if snapshot is None or not snapshot.sessions:
        return "空闲", "muted"
    waiting = len(snapshot.waiting_sessions)
    running = len(snapshot.running_sessions)
    completed = len(snapshot.sessions) - len(snapshot.idle_sessions) - waiting - running
    if waiting:
        return f"{waiting} 个待确认", "warning"
    if running:
        return f"{running} 个活跃", "info"
    if completed > 0:
        return "刚刚完成", "ok"
    return f"{len(snapshot.idle_sessions)} 个待机", "muted"


def agent_accessibility_summary(snapshot: AgentActivitySnapshot | None) -> str:
    """Atomic contextual description for screen readers without bare numbers."""
    sessions = visible_hud_sessions(snapshot, include_idle=False)
    if not sessions:
        idle = snapshot.idle_sessions if snapshot is not None else ()
        if not idle:
            return "当前没有运行中的 AI Agent"
        names = "，".join(s.label for s in idle[:3])
        return f"{len(idle)} 个 Agent 待机中：{names}"
    parts = [f"{s.label}{PHASE_LABELS.get(s.phase, '')}" for s in sessions[:3]]
    suffix = f" 等共 {len(sessions)} 个" if len(sessions) > 3 else ""
    return f"AI Agent 状态：{'，'.join(parts)}{suffix}"


def agent_hover_line(snapshot: AgentActivitySnapshot | None) -> str:
    """Single concise line appended to tray/menu bar tooltip when active agents exist."""
    sessions = visible_hud_sessions(snapshot, include_idle=False)
    if not sessions:
        return ""
    items = [
        f"{agent_display_label(s.agent_id, short=True)} {PHASE_LABELS.get(s.phase, s.phase)}"
        for s in sessions[:3]
    ]
    if len(sessions) > 3:
        items.append(f"+{len(sessions) - 3}")
    return "Agent：" + " · ".join(items)


def agent_menu_lines(snapshot: AgentActivitySnapshot | None) -> tuple[str, ...]:
    """Menu summary lines describing active (or idle) local agents."""
    if snapshot is None or not snapshot.sessions:
        return ()
    active = visible_hud_sessions(snapshot, include_idle=False)
    if active:
        lines = []
        for s in active[:3]:
            phase_text = PHASE_LABELS.get(s.phase, s.phase)
            suffix = f"（{s.detail}）" if s.detail and s.detail != phase_text else ""
            lines.append(f"Agent：{s.label} · {phase_text}{suffix}")
        if len(active) > 3:
            lines.append(f"另有 {len(active) - 3} 个活跃 Agent")
        return tuple(lines)
    idle_names = " / ".join(agent_display_label(s.agent_id, short=True) for s in snapshot.idle_sessions[:3])
    return (f"Agent 待机：{idle_names}",)


def agent_notification_copy(event: AgentNotificationEvent) -> tuple[str, str]:
    """Return ``(title, body)`` for macOS/Windows system notifications."""
    if event.category == "agent_waiting_approval":
        title = f"{event.label} 等待确认"
        body = event.detail or "请在终端或编辑器中确认权限请求。"
        return title, body
    title = f"{event.label} 已完成任务"
    body = event.detail or "当前回合或运行任务已结束。"
    return title, body
