"""Pure presentation formatting for local AI agent activity across macOS & Windows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from .activity import (
    ACTIVE_PHASES,
    PHASE_PRIORITY,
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
    "session_log": "会话日志",
    "process_active": "进程活跃",
    "process": "进程待机",
}


@dataclass(frozen=True)
class AgentTreeGroup:
    """Hierarchical group pairing one main agent session with its subagents (or one orphan subagent)."""

    group_key: str
    agent_id: str
    parent: AgentSession | None
    subagents: tuple[AgentSession, ...]
    effective_phase: str

    @property
    def has_waiting_subagent(self) -> bool:
        return any(sub.phase == "waiting_approval" for sub in self.subagents)

    def display_phase(self, *, collapsed: bool = False) -> str:
        """Return effective display phase, promoting waiting subagents when collapsed."""
        if collapsed and self.has_waiting_subagent:
            return "waiting_approval"
        if collapsed and self.parent is not None:
            return self.effective_phase
        return self.parent.phase if self.parent is not None else self.effective_phase


@dataclass(frozen=True)
class IslandHeadlineInfo:
    """Rich headline summary for compact and expanded floating island states."""

    headline: str
    phase: str
    elapsed: str
    overflow: int
    subagent_count: int = 0
    lead_is_subagent: bool = False
    lead_subagent_type: str = ""
    lead_started_at: datetime | None = None


@dataclass(frozen=True)
class IslandRowViewModel:
    """Typed, pre-formatted row view model for expanded Agent Island rows."""

    kind: str  # "parent" | "sub" | "orphan"
    group: AgentTreeGroup
    session: AgentSession
    has_next_sibling: bool
    title: str
    phase: str
    phase_label: str
    tone_role: str
    detail: str
    elapsed: str
    started_at: datetime | None
    is_subagent: bool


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
    is_subagent: bool = False
    subagent_count: int = 0
    subagent_waiting_count: int = 0
    subagent_type: str = ""
    subagent_summary: str = ""
    lead_is_subagent: bool = False


def subagent_display_role(session: AgentSession) -> str:
    """Return human-readable role tag for a subagent session."""
    return session.subagent_type or "子代理"


def _main_session_root_id(session: AgentSession) -> str:
    return session.session_key.rsplit(":", 1)[-1]


def _subagent_sort_key(session: AgentSession) -> tuple[int, float, str]:
    if session.phase in ("running", "waiting_approval"):
        time_key = session.started_at.timestamp() if session.started_at is not None else float("inf")
    else:
        time_key = -session.updated_at.timestamp()
    return (
        PHASE_PRIORITY.get(session.phase, 99),
        time_key,
        session.session_key,
    )


def _best_phase(sessions: list[AgentSession]) -> str:
    return min(sessions, key=lambda s: PHASE_PRIORITY.get(s.phase, 99)).phase


def group_agent_sessions(
    snapshot: AgentActivitySnapshot | None,
    *,
    include_idle: bool = False,
) -> tuple[AgentTreeGroup, ...]:
    """Group flat sessions into parent -> subagent hierarchy plus orphan subagents."""
    sessions = visible_hud_sessions(snapshot, include_idle=include_idle)
    if not sessions:
        return ()

    mains = [s for s in sessions if not s.is_subagent]
    subs = [s for s in sessions if s.is_subagent]

    children_by_main_key: dict[str, list[AgentSession]] = {m.session_key: [] for m in mains}
    mains_by_agent: dict[str, list[AgentSession]] = {}
    exact_lookup: dict[tuple[str, str], AgentSession] = {}
    root_ids_by_main: dict[str, str] = {}

    for m in mains:
        mains_by_agent.setdefault(m.agent_id, []).append(m)
        root_id = _main_session_root_id(m)
        root_ids_by_main[m.session_key] = root_id
        exact_lookup[(m.agent_id, root_id)] = m
        if m.pid is not None:
            exact_lookup[(m.agent_id, f"pid:{m.pid}")] = m

    orphans: list[AgentSession] = []
    for sub in subs:
        matched: AgentSession | None = None
        parent_sid = (sub.parent_session_id or "").strip()
        if parent_sid:
            matched = exact_lookup.get((sub.agent_id, parent_sid))
            if matched is None and len(parent_sid) >= 8:
                for cand in mains_by_agent.get(sub.agent_id, ()):
                    cand_root = root_ids_by_main[cand.session_key]
                    if len(cand_root) >= 8 and (
                        cand_root.startswith(parent_sid) or parent_sid.startswith(cand_root)
                    ):
                        matched = cand
                        break
        if matched is None:
            same_agent_mains = mains_by_agent.get(sub.agent_id, ())
            if len(same_agent_mains) == 1 and (
                not parent_sid or same_agent_mains[0].source in ("process", "process_active")
            ):
                matched = same_agent_mains[0]
        if matched is not None:
            children_by_main_key[matched.session_key].append(sub)
        else:
            orphans.append(sub)

    groups: list[tuple[tuple[int, int, float, str], AgentTreeGroup]] = []
    for m in mains:
        child_list = sorted(children_by_main_key[m.session_key], key=_subagent_sort_key)
        all_in_group = [m, *child_list]
        eff_phase = _best_phase(all_in_group)
        if eff_phase in ("running", "waiting_approval"):
            active_starts = [
                s.started_at.timestamp()
                for s in all_in_group
                if s.phase in ("running", "waiting_approval") and s.started_at is not None
            ]
            time_key = min(active_starts) if active_starts else float("inf")
        else:
            time_key = -max(s.updated_at.timestamp() for s in all_in_group)
        grp = AgentTreeGroup(
            group_key=m.session_key,
            agent_id=m.agent_id,
            parent=m,
            subagents=tuple(child_list),
            effective_phase=eff_phase,
        )
        groups.append(((PHASE_PRIORITY.get(eff_phase, 99), 0, time_key, m.session_key), grp))

    for sub in orphans:
        if sub.phase in ("running", "waiting_approval"):
            sub_time_key = sub.started_at.timestamp() if sub.started_at is not None else float("inf")
        else:
            sub_time_key = -sub.updated_at.timestamp()
        grp = AgentTreeGroup(
            group_key=sub.session_key,
            agent_id=sub.agent_id,
            parent=None,
            subagents=(sub,),
            effective_phase=sub.phase,
        )
        groups.append((
            (PHASE_PRIORITY.get(sub.phase, 99), 1, sub_time_key, sub.session_key),
            grp,
        ))

    groups.sort(key=lambda item: item[0])
    return tuple(item[1] for item in groups)


def format_elapsed(started_at: datetime | None, now: datetime | None = None) -> str:
    """Return compact tabular elapsed text (e.g. ``01:24`` or ``12分``)."""
    if started_at is None:
        return ""
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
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
        is_subagent=session.is_subagent,
        subagent_type=session.subagent_type,
        lead_is_subagent=session.is_subagent,
    )


def _chip_for_group(
    group: AgentTreeGroup,
    *,
    now: datetime | None = None,
) -> AgentChip:
    if group.parent is None:
        sub = group.subagents[0]
        chip = chip_for_session(sub, now=now)
        role = subagent_display_role(sub)
        return AgentChip(
            agent_id=chip.agent_id,
            label=f"{chip.label} · {role}",
            short_label=chip.short_label,
            phase=chip.phase,
            phase_label=chip.phase_label,
            tone_role=chip.tone_role,
            detail=chip.detail,
            source_label=chip.source_label,
            elapsed_text=chip.elapsed_text,
            sf_symbol=chip.sf_symbol,
            is_subagent=True,
            subagent_count=1,
            subagent_waiting_count=1 if sub.phase == "waiting_approval" else 0,
            subagent_type=role,
            subagent_summary=f"{role}：{chip.detail or chip.phase_label}",
            lead_is_subagent=True,
        )

    parent = group.parent
    if not group.subagents:
        return chip_for_session(parent, now=now)

    waiting_subs = [s for s in group.subagents if s.phase == "waiting_approval"]
    if waiting_subs and parent.phase != "waiting_approval":
        lead = waiting_subs[0]
    elif not waiting_subs and parent.phase not in ("running", "waiting_approval"):
        running_subs = [s for s in group.subagents if s.phase == "running"]
        lead = running_subs[0] if running_subs else parent
    else:
        lead = parent
    eff_phase = group.effective_phase
    phase_label = PHASE_LABELS.get(eff_phase, eff_phase)
    sub_lines = [
        f"↳ {subagent_display_role(s)} · {PHASE_LABELS.get(s.phase, s.phase)}"
        + (f"（{s.detail}）" if s.detail else "")
        for s in group.subagents[:4]
    ]
    if len(group.subagents) > 4:
        sub_lines.append(f"另有 {len(group.subagents) - 4} 个子代理")

    return AgentChip(
        agent_id=parent.agent_id,
        label=parent.label,
        short_label=agent_display_label(parent.agent_id, short=True),
        phase=eff_phase,
        phase_label=phase_label,
        tone_role=PHASE_TONE_ROLES.get(eff_phase, "muted"),
        detail=lead.detail or parent.detail,
        source_label=SOURCE_LABELS.get(parent.source, parent.source),
        elapsed_text=format_elapsed(lead.started_at, now) if eff_phase in ("running", "waiting_approval") else "",
        sf_symbol=agent_sf_symbol(parent.agent_id),
        is_subagent=False,
        subagent_count=len(group.subagents),
        subagent_waiting_count=len(waiting_subs),
        subagent_type=subagent_display_role(lead) if lead is not parent else (
            subagent_display_role(waiting_subs[0]) if waiting_subs else ""
        ),
        subagent_summary="\n".join(sub_lines),
        lead_is_subagent=(lead is not parent),
    )


def agent_chips(
    snapshot: AgentActivitySnapshot | None,
    *,
    max_visible: int = 2,
    include_idle: bool = False,
    now: datetime | None = None,
) -> tuple[tuple[AgentChip, ...], int]:
    """Return ``(visible_chips, overflow_count)`` for compact single-row strips."""
    groups = group_agent_sessions(snapshot, include_idle=include_idle)
    if not groups:
        return (), 0
    cap = max(1, max_visible)
    visible = tuple(_chip_for_group(g, now=now) for g in groups[:cap])
    overflow = max(0, len(groups) - cap)
    return visible, overflow


def island_headline_info(
    snapshot: AgentActivitySnapshot | None,
    *,
    include_idle: bool = False,
    now: datetime | None = None,
) -> IslandHeadlineInfo:
    """Return structured headline summary for the compact floating island pill."""
    groups = group_agent_sessions(snapshot, include_idle=include_idle)
    if not groups:
        return IslandHeadlineInfo(headline="", phase="none", elapsed="", overflow=0)

    total_subagents = sum(len(g.subagents) for g in groups)
    lead_group = groups[0]
    short = agent_display_label(lead_group.agent_id, short=True)
    overflow = max(0, len(groups) - 1)

    if lead_group.parent is None:
        sub = lead_group.subagents[0]
        role = subagent_display_role(sub)
        phase_text = PHASE_LABELS.get(sub.phase, sub.phase)
        elapsed = format_elapsed(sub.started_at, now) if sub.phase in ("running", "waiting_approval") else ""
        return IslandHeadlineInfo(
            headline=f"{short} ↳ {role} · {phase_text}",
            phase=sub.phase,
            elapsed=elapsed,
            overflow=overflow,
            subagent_count=total_subagents,
            lead_is_subagent=True,
            lead_subagent_type=role,
            lead_started_at=sub.started_at,
        )

    parent = lead_group.parent
    waiting_sub = next((s for s in lead_group.subagents if s.phase == "waiting_approval"), None)
    if waiting_sub is not None and parent.phase != "waiting_approval":
        role = subagent_display_role(waiting_sub)
        elapsed = format_elapsed(waiting_sub.started_at, now)
        return IslandHeadlineInfo(
            headline=f"{short} ↳ {role} · {PHASE_LABELS['waiting_approval']}",
            phase="waiting_approval",
            elapsed=elapsed,
            overflow=overflow,
            subagent_count=total_subagents,
            lead_is_subagent=True,
            lead_subagent_type=role,
            lead_started_at=waiting_sub.started_at,
        )

    running_sub = next((s for s in lead_group.subagents if s.phase == "running"), None)
    if running_sub is not None and parent.phase not in ("running", "waiting_approval"):
        role = subagent_display_role(running_sub)
        elapsed = format_elapsed(running_sub.started_at, now)
        return IslandHeadlineInfo(
            headline=f"{short} ↳ {role} · {PHASE_LABELS['running']}",
            phase="running",
            elapsed=elapsed,
            overflow=overflow,
            subagent_count=total_subagents,
            lead_is_subagent=True,
            lead_subagent_type=role,
            lead_started_at=running_sub.started_at,
        )

    phase_text = PHASE_LABELS.get(parent.phase, parent.phase)
    elapsed = format_elapsed(parent.started_at, now) if parent.phase in ("running", "waiting_approval") else ""
    return IslandHeadlineInfo(
        headline=f"{short} · {phase_text}",
        phase=parent.phase,
        elapsed=elapsed,
        overflow=overflow,
        subagent_count=total_subagents,
        lead_is_subagent=False,
        lead_subagent_type="",
        lead_started_at=parent.started_at,
    )


def island_headline(
    snapshot: AgentActivitySnapshot | None,
    *,
    include_idle: bool = False,
    now: datetime | None = None,
) -> tuple[str, str, str, int]:
    """Return ``(headline, primary_phase, elapsed, overflow_count)`` for compact island pill."""
    info = island_headline_info(snapshot, include_idle=include_idle, now=now)
    return info.headline, info.phase, info.elapsed, info.overflow


def agent_summary_pill(snapshot: AgentActivitySnapshot | None) -> tuple[str, str]:
    """Return ``(pill_text, tone_role)`` for the details window section header."""
    if snapshot is None or not snapshot.sessions:
        return "空闲", "muted"
    waiting = snapshot.waiting_sessions
    running = snapshot.running_sessions
    has_sub = any(s.is_subagent and s.phase in ACTIVE_PHASES for s in snapshot.sessions)

    if waiting:
        waiting_main = sum(1 for s in waiting if not s.is_subagent)
        waiting_sub = len(waiting) - waiting_main
        if waiting_main == 0 and waiting_sub > 0:
            return f"{waiting_sub} 个子代理待确认", "warning"
        if waiting_main > 0 and waiting_sub > 0:
            return f"{waiting_main} 主 · {waiting_sub} 子待确认", "warning"
        return f"{waiting_main} 个待确认", "warning"
    if running:
        running_main = sum(1 for s in running if not s.is_subagent)
        running_sub = len(running) - running_main
        if not has_sub or running_sub == 0:
            return f"{len(running)} 个活跃", "info"
        if running_main > 0:
            return f"{running_main} 主 · {running_sub} 子活跃", "info"
        return f"{running_sub} 个子代理活跃", "subagent"
    completed_sessions = [s for s in snapshot.sessions if s.phase == "completed"]
    if completed_sessions:
        if all(s.is_subagent for s in completed_sessions):
            return "子代理已完成", "ok"
        return "刚刚完成", "ok"
    return "空闲", "muted"


def agent_accessibility_summary(snapshot: AgentActivitySnapshot | None) -> str:
    """Atomic contextual description for screen readers without bare numbers."""
    groups = group_agent_sessions(snapshot, include_idle=False)
    if not groups:
        return "当前没有运行中的 AI Agent"
    parts: list[str] = []
    for g in groups[:3]:
        if g.parent is not None:
            part = f"{g.parent.label}{PHASE_LABELS.get(g.parent.phase, '')}"
            if g.subagents:
                part += f"（含 {len(g.subagents)} 个子代理）"
            parts.append(part)
        else:
            sub = g.subagents[0]
            parts.append(f"{sub.label}子代理{subagent_display_role(sub)}{PHASE_LABELS.get(sub.phase, '')}")
    suffix = f" 等共 {len(groups)} 组" if len(groups) > 3 else ""
    return f"AI Agent 状态：{'，'.join(parts)}{suffix}"


def agent_hover_line(snapshot: AgentActivitySnapshot | None) -> str:
    """Single concise line appended to tray/menu bar tooltip when active agents exist."""
    groups = group_agent_sessions(snapshot, include_idle=False)
    if not groups:
        return ""
    items: list[str] = []
    for g in groups[:3]:
        short = agent_display_label(g.agent_id, short=True)
        if g.parent is not None:
            eff_label = PHASE_LABELS.get(g.effective_phase, g.effective_phase)
            text = f"{short} {eff_label}"
            if g.subagents:
                has_waiting_sub = any(s.phase == "waiting_approval" for s in g.subagents)
                if has_waiting_sub and g.parent.phase != "waiting_approval":
                    text += f" (↳{len(g.subagents)} · 子待确认)"
                else:
                    text += f" (↳{len(g.subagents)})"
        else:
            sub = g.subagents[0]
            text = f"{short} ↳ {subagent_display_role(sub)} {PHASE_LABELS.get(sub.phase, sub.phase)}"
        items.append(text)
    if len(groups) > 3:
        items.append(f"+{len(groups) - 3}")
    return "Agent：" + " · ".join(items)


def agent_menu_lines(snapshot: AgentActivitySnapshot | None) -> tuple[str, ...]:
    """Menu summary lines describing active local agents."""
    if snapshot is None or not snapshot.sessions:
        return ()
    groups = group_agent_sessions(snapshot, include_idle=False)
    if not groups:
        return ()
    lines: list[str] = []
    for g in groups[:3]:
        if g.parent is not None:
            s = g.parent
            phase_text = PHASE_LABELS.get(s.phase, s.phase)
            suffix = f"（{s.detail}）" if s.detail and s.detail != phase_text else ""
            lines.append(f"Agent：{s.label} · {phase_text}{suffix}")
            for sub in g.subagents[:2]:
                sub_phase = PHASE_LABELS.get(sub.phase, sub.phase)
                sub_suffix = f"（{sub.detail}）" if sub.detail and sub.detail != sub_phase else ""
                lines.append(f"  └─ {subagent_display_role(sub)} · {sub_phase}{sub_suffix}")
            if len(g.subagents) > 2:
                lines.append(f"  └─ 另有 {len(g.subagents) - 2} 个子代理")
        else:
            sub = g.subagents[0]
            phase_text = PHASE_LABELS.get(sub.phase, sub.phase)
            suffix = f"（{sub.detail}）" if sub.detail and sub.detail != phase_text else ""
            lines.append(f"Agent：{sub.label} ↳ {subagent_display_role(sub)} · {phase_text}{suffix}")
    if len(groups) > 3:
        lines.append(f"另有 {len(groups) - 3} 个活跃 Agent")
    return tuple(lines)


def format_session_meta(
    session: AgentSession,
    *,
    include_source: bool = True,
    now: datetime | None = None,
) -> str:
    """Format concise metadata (phase, trimmed detail, elapsed, optional source) for a session."""
    phase_text = PHASE_LABELS.get(session.phase, session.phase)
    detail_text = session.detail
    if detail_text.startswith(f"{phase_text} · "):
        detail_text = detail_text[len(phase_text) + 3 :]
    parts = [phase_text]
    if detail_text and detail_text != phase_text:
        parts.append(detail_text)
    if session.phase in ("running", "waiting_approval"):
        elapsed = format_elapsed(session.started_at, now=now)
        if elapsed:
            parts.append(elapsed)
    if include_source:
        parts.append(SOURCE_LABELS.get(session.source, session.source))
    return " · ".join(parts)


def agent_notification_copy(event: AgentNotificationEvent) -> tuple[str, str]:
    """Return ``(title, body)`` for macOS/Windows system notifications."""
    role_prefix = f" · {event.subagent_type or '子代理'}" if event.is_subagent else ""
    if event.category == "agent_waiting_approval":
        title = f"{event.label}{role_prefix} 等待确认"
        body = event.detail or "请在终端或编辑器中确认权限请求。"
        return title, body
    title = f"{event.label}{role_prefix} 已完成任务"
    body = event.detail or "当前回合或运行任务已结束。"
    return title, body


def plan_island_rows(groups, max_rows: int = 6):
    """Allocate expanded island row budget across parent groups and their subagents."""
    if not groups:
        return [], 0
    selected_groups = list(groups[:max_rows])
    remaining = max_rows - len(selected_groups)
    sub_alloc = [0] * len(selected_groups)
    while remaining > 0:
        progressed = False
        for idx, grp in enumerate(selected_groups):
            if grp.parent is not None and sub_alloc[idx] < len(grp.subagents):
                sub_alloc[idx] += 1
                remaining -= 1
                progressed = True
                if remaining == 0:
                    break
        if not progressed:
            break

    rows = []
    for idx, grp in enumerate(selected_groups):
        if grp.parent is not None:
            rows.append(("parent", grp, grp.parent, False))
            subs = grp.subagents[: sub_alloc[idx]]
            for s_idx, sub in enumerate(subs):
                rows.append(("sub", grp, sub, s_idx < len(subs) - 1))
        else:
            rows.append(("orphan", grp, grp.subagents[0], False))

    total_sessions = sum((1 if g.parent is not None else 0) + len(g.subagents) for g in groups)
    return rows, max(0, total_sessions - len(rows))


def plan_island_row_models(
    groups,
    max_rows: int = 6,
    *,
    now: datetime | None = None,
) -> tuple[list[IslandRowViewModel], int]:
    """Build typed ``IslandRowViewModel`` entries for expanded island rendering."""
    raw_rows, hidden = plan_island_rows(groups, max_rows=max_rows)
    models: list[IslandRowViewModel] = []
    for kind, grp, session, has_next in raw_rows:
        phase = session.phase
        phase_label = PHASE_LABELS.get(phase, phase)
        tone_role = PHASE_TONE_ROLES.get(phase, "muted")
        detail = session.detail or ""
        prefix = f"{phase_label} · "
        if detail.startswith(prefix):
            detail = detail[len(prefix):]
        is_sub = kind in ("sub", "orphan") or session.is_subagent
        if kind == "sub":
            title = subagent_display_role(session)
        elif kind == "orphan":
            title = f"{agent_display_label(session.agent_id, short=True)} · {subagent_display_role(session)}"
        else:
            title = agent_display_label(session.agent_id, short=True)
        elapsed = (
            format_elapsed(session.started_at, now)
            if phase in ("running", "waiting_approval")
            else ""
        )
        models.append(
            IslandRowViewModel(
                kind=kind,
                group=grp,
                session=session,
                has_next_sibling=has_next,
                title=title,
                phase=phase,
                phase_label=phase_label,
                tone_role=tone_role,
                detail=detail,
                elapsed=elapsed,
                started_at=session.started_at,
                is_subagent=is_sub,
            )
        )
    return models, hidden
