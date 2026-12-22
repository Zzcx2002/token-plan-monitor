"""Pure presentation formatting for local AI agent activity across macOS & Windows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .activity import (
    ACTIVE_PHASES,
    AgentActivitySnapshot,
    AgentNotificationEvent,
    AgentSession,
    agent_display_label,
    agent_sf_symbol,
)
from .activity import PHASE_PRIORITY as PHASE_PRIORITY
from .grouping import (
    _GENERIC_APPROVAL_DETAILS,
    PHASE_TONE_ROLES,
    SOURCE_LABELS,
    AgentTreeGroup,
    format_elapsed,
    group_agent_sessions,
    session_status_text,
    subagent_display_role,
)
from .grouping import visible_hud_sessions as visible_hud_sessions
from .models import agent_brand_icon_id as agent_brand_icon_id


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
    lead_agent_id: str = ""
    host_app: str = ""
    workspace_label: str = ""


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
    brand_icon: str = ""
    host_app: str = ""
    workspace_label: str = ""


def chip_for_session(
    session: AgentSession,
    *,
    now: datetime | None = None,
) -> AgentChip:
    phase_label = session_status_text(session, compact=True)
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
        brand_icon=agent_brand_icon_id(session.agent_id),
        host_app=session.host_app,
        workspace_label=session.workspace_label,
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
            label=f"{group.parent_title()} · {role}",
            short_label=group.parent_title(short=True),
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
            subagent_summary=f"{role}：{session_status_text(sub)}",
            lead_is_subagent=True,
            brand_icon=chip.brand_icon,
            host_app=group.host_app or chip.host_app,
            workspace_label=group.workspace_label or chip.workspace_label,
        )

    parent = group.parent
    if not group.subagents:
        chip = chip_for_session(parent, now=now)
        if not group.conversation_tag and not group.workspace_label:
            return chip
        return AgentChip(
            agent_id=chip.agent_id,
            label=group.parent_title(),
            short_label=group.parent_title(short=True),
            phase=chip.phase,
            phase_label=chip.phase_label,
            tone_role=chip.tone_role,
            detail=chip.detail,
            source_label=chip.source_label,
            elapsed_text=chip.elapsed_text,
            sf_symbol=chip.sf_symbol,
            is_subagent=False,
            brand_icon=chip.brand_icon,
            host_app=group.host_app or chip.host_app,
            workspace_label=group.workspace_label or chip.workspace_label,
        )

    waiting_subs = [s for s in group.subagents if s.phase == "waiting_approval"]
    if waiting_subs and parent.phase != "waiting_approval":
        lead = waiting_subs[0]
    elif not waiting_subs and parent.phase not in ("running", "waiting_approval"):
        running_subs = [s for s in group.subagents if s.phase == "running"]
        lead = running_subs[0] if running_subs else parent
    else:
        lead = parent
    eff_phase = group.effective_phase
    phase_label = session_status_text(
        lead,
        compact=True,
        waiting_for_subagents=(lead is parent and group.parent_waiting_subagents),
    )
    sub_lines = [
        f"↳ {subagent_display_role(s)} · {session_status_text(s)}"
        for s in group.subagents[:4]
    ]
    if len(group.subagents) > 4:
        sub_lines.append(f"另有 {len(group.subagents) - 4} 个子代理")

    return AgentChip(
        agent_id=parent.agent_id,
        label=group.parent_title(),
        short_label=group.parent_title(short=True),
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
        brand_icon=agent_brand_icon_id(parent.agent_id),
        host_app=group.host_app or parent.host_app,
        workspace_label=group.workspace_label or parent.workspace_label,
    )


def format_agent_chip_meta(chip: AgentChip) -> tuple[str, str]:
    """Return ``(chip_text, tooltip_text)`` for a compact agent status chip."""
    tip_head = f"{chip.label} · {chip.phase_label}" + (f"（{chip.detail}）" if chip.detail else "")
    if chip.is_subagent:
        text = f"{chip.short_label} ↳ {chip.subagent_type} {chip.phase_label}"
        return text, tip_head
    if chip.subagent_count > 0:
        if chip.subagent_waiting_count > 0:
            suffix = (
                f"↳{chip.subagent_count} · 子待审批"
                if chip.lead_is_subagent
                else f"↳{chip.subagent_count}"
            )
            text = f"{chip.short_label} {chip.phase_label} · {suffix}"
        elif chip.lead_is_subagent and chip.subagent_type:
            extra = f" · ↳{chip.subagent_count}" if chip.subagent_count > 1 else ""
            text = f"{chip.short_label} ↳ {chip.subagent_type} {chip.phase_label}{extra}"
        else:
            text = f"{chip.short_label} {chip.phase_label} · ↳{chip.subagent_count}"
        tip = f"{tip_head}\n{chip.subagent_summary}" if chip.subagent_summary else tip_head
        return text, tip
    return f"{chip.short_label} {chip.phase_label}", tip_head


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
    short = lead_group.parent_title(short=True)
    overflow = max(0, len(groups) - 1)

    if lead_group.parent is None:
        sub = lead_group.subagents[0]
        role = subagent_display_role(sub)
        phase_text = session_status_text(sub, compact=True)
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
            lead_agent_id=sub.agent_id,
            host_app=lead_group.host_app or sub.host_app,
            workspace_label=lead_group.workspace_label or sub.workspace_label,
        )

    parent = lead_group.parent
    waiting_sub = next((s for s in lead_group.subagents if s.phase == "waiting_approval"), None)
    if waiting_sub is not None and parent.phase != "waiting_approval":
        role = subagent_display_role(waiting_sub)
        elapsed = format_elapsed(waiting_sub.started_at, now)
        headline = f"{short} · 子任务待审批" if parent.phase == "waiting" else f"{short} ↳ {role} · 等待审批"
        return IslandHeadlineInfo(
            headline=headline,
            phase="waiting_approval",
            elapsed=elapsed,
            overflow=overflow,
            subagent_count=total_subagents,
            lead_is_subagent=True,
            lead_subagent_type=role,
            lead_started_at=waiting_sub.started_at,
            lead_agent_id=parent.agent_id,
            host_app=lead_group.host_app or parent.host_app,
            workspace_label=lead_group.workspace_label or parent.workspace_label,
        )

    running_subs = [s for s in lead_group.subagents if s.phase == "running"]
    running_sub = running_subs[0] if running_subs else None
    if running_sub is not None and parent.phase not in ("running", "waiting_approval"):
        role = subagent_display_role(running_sub)
        elapsed = format_elapsed(running_sub.started_at, now)
        headline = (
            f"{short} · {len(running_subs)} 个子任务执行中"
            if parent.phase == "waiting"
            else f"{short} ↳ {role} · {session_status_text(running_sub, compact=True)}"
        )
        return IslandHeadlineInfo(
            headline=headline,
            phase="running",
            elapsed=elapsed,
            overflow=overflow,
            subagent_count=total_subagents,
            lead_is_subagent=True,
            lead_subagent_type=role,
            lead_started_at=running_sub.started_at,
            lead_agent_id=parent.agent_id,
            host_app=lead_group.host_app or parent.host_app,
            workspace_label=lead_group.workspace_label or parent.workspace_label,
        )

    if parent.phase == "waiting":
        return IslandHeadlineInfo(
            headline=f"{short} · 等待中",
            phase="waiting",
            elapsed="",
            overflow=overflow,
            subagent_count=total_subagents,
            lead_is_subagent=False,
            lead_subagent_type="",
            lead_started_at=None,
            lead_agent_id=parent.agent_id,
            host_app=lead_group.host_app or parent.host_app,
            workspace_label=lead_group.workspace_label or parent.workspace_label,
        )

    phase_text = session_status_text(
        parent,
        compact=True,
        waiting_for_subagents=lead_group.parent_waiting_subagents,
    )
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
        lead_agent_id=parent.agent_id,
        host_app=lead_group.host_app or parent.host_app,
        workspace_label=lead_group.workspace_label or parent.workspace_label,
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
            return f"{waiting_sub} 个子代理待审批", "warning"
        if waiting_main > 0 and waiting_sub > 0:
            return f"{waiting_main} 主 · {waiting_sub} 子待审批", "warning"
        return f"{waiting_main} 个待审批", "warning"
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
    standby_sessions = [s for s in snapshot.sessions if s.phase == "waiting"]
    if standby_sessions:
        return f"{len(standby_sessions)} 个等待中", "waiting"
    return "空闲", "muted"


def agent_accessibility_summary(snapshot: AgentActivitySnapshot | None) -> str:
    """Atomic contextual description for screen readers without bare numbers."""
    groups = group_agent_sessions(snapshot, include_idle=False)
    if not groups:
        return "当前没有运行中的 AI Agent"
    parts: list[str] = []
    for g in groups[:3]:
        if g.parent is not None:
            status_txt = session_status_text(
                g.parent,
                compact=True,
                waiting_for_subagents=g.parent_waiting_subagents,
            )
            part = f"{g.parent_title()}{status_txt}"
            if g.subagents:
                part += f"（含 {len(g.subagents)} 个子代理）"
            parts.append(part)
        else:
            sub = g.subagents[0]
            parts.append(f"{g.parent_title()}子代理{subagent_display_role(sub)}{session_status_text(sub, compact=True)}")
    suffix = f" 等共 {len(groups)} 组" if len(groups) > 3 else ""
    return f"AI Agent 状态：{'，'.join(parts)}{suffix}"


def agent_hover_line(snapshot: AgentActivitySnapshot | None) -> str:
    """Single concise line appended to tray/menu bar tooltip when active agents exist."""
    groups = group_agent_sessions(snapshot, include_idle=False)
    if not groups:
        return ""
    items: list[str] = []
    for g in groups[:3]:
        short = g.parent_title(short=True)
        if g.parent is not None:
            if g.parent_waiting_subagents and not g.has_waiting_subagent:
                eff_label = "等待中"
            else:
                lead = (
                    g.parent
                    if g.parent.phase == g.effective_phase
                    else next((s for s in g.subagents if s.phase == g.effective_phase), g.parent)
                )
                eff_label = session_status_text(lead, compact=True)
            text = f"{short} {eff_label}"
            if g.subagents:
                has_waiting_sub = any(s.phase == "waiting_approval" for s in g.subagents)
                if has_waiting_sub and g.parent.phase != "waiting_approval":
                    text += f" (↳{len(g.subagents)} · 子待审批)"
                else:
                    text += f" (↳{len(g.subagents)})"
        else:
            sub = g.subagents[0]
            text = f"{short} ↳ {subagent_display_role(sub)} {session_status_text(sub, compact=True)}"
        items.append(text)
    if len(groups) > 3:
        items.append(f"+{len(groups) - 3}")
    return "Agent：" + " · ".join(items)


def agent_menu_entries(snapshot: AgentActivitySnapshot | None) -> tuple[tuple[str, str | None], ...]:
    """Menu summary entries ``(line, brand_icon_id)`` describing active local agents."""
    if snapshot is None or not snapshot.sessions:
        return ()
    groups = group_agent_sessions(snapshot, include_idle=False)
    if not groups:
        return ()
    entries: list[tuple[str, str | None]] = []
    for g in groups[:3]:
        brand_id = agent_brand_icon_id(g.agent_id)
        if g.parent is not None:
            s = g.parent
            status_text = session_status_text(s, waiting_for_subagents=g.parent_waiting_subagents)
            entries.append((f"Agent：{g.parent_title()} · {status_text}", brand_id))
            for sub in g.subagents[:2]:
                entries.append((f"  └─ {subagent_display_role(sub)} · {session_status_text(sub)}", None))
            if len(g.subagents) > 2:
                entries.append((f"  └─ 另有 {len(g.subagents) - 2} 个子代理", None))
        else:
            sub = g.subagents[0]
            entries.append((f"Agent：{g.parent_title()} ↳ {subagent_display_role(sub)} · {session_status_text(sub)}", brand_id))
    if len(groups) > 3:
        entries.append((f"另有 {len(groups) - 3} 个活跃 Agent", None))
    return tuple(entries)


def agent_menu_lines(snapshot: AgentActivitySnapshot | None) -> tuple[str, ...]:
    """Menu summary lines describing active local agents."""
    return tuple(text for text, _ in agent_menu_entries(snapshot))


def format_session_meta(
    session: AgentSession,
    *,
    include_source: bool = True,
    now: datetime | None = None,
    waiting_for_subagents: bool = False,
) -> str:
    """Format concise metadata (status, elapsed, optional source) for a session."""
    parts = [session_status_text(session, waiting_for_subagents=waiting_for_subagents)]
    if session.phase in ("running", "waiting_approval"):
        elapsed = format_elapsed(session.started_at, now=now)
        if elapsed:
            parts.append(elapsed)
    if include_source:
        source_text = SOURCE_LABELS.get(session.source, session.source)
        if session.host_app == "orca" and session.source != "orca_session":
            source_text = f"{source_text} · Orca"
        parts.append(source_text)
    return " · ".join(parts)


def agent_notification_copy(event: AgentNotificationEvent) -> tuple[str, str]:
    """Return ``(title, body)`` for macOS/Windows system notifications."""
    ctx_tag = event.workspace_label or ("Orca" if event.host_app == "orca" else "")
    ctx_prefix = f" · {ctx_tag}" if ctx_tag else ""
    role_prefix = f" · {event.subagent_type or '子代理'}" if event.is_subagent else ""
    if event.category == "agent_waiting_approval":
        title = f"{event.label}{ctx_prefix}{role_prefix} 等待审批"
        raw_detail = (event.detail or "").strip()
        if not raw_detail or raw_detail in _GENERIC_APPROVAL_DETAILS:
            body = "请在终端或编辑器中审批权限请求。"
        else:
            body = raw_detail
        return title, body
    title = f"{event.label}{ctx_prefix}{role_prefix} 已完成任务"
    body = event.detail or "当前回合或运行任务已结束。"
    return title, body


def compute_island_max_rows(work_h_dp: float) -> int:
    """Compute adaptive expanded island row budget in ``[6, 14]`` from display work-area height."""
    h = max(0.0, float(work_h_dp))
    return max(6, min(14, int((h - 320.0) // 50.0)))


def adaptive_card_chip_limit(available_width_dp: float) -> int:
    """Compute adaptive desktop card agent chip limit in ``[2, 6]`` (~110dp per chip)."""
    w = max(0.0, float(available_width_dp))
    return max(2, min(6, int(w // 110.0)))


def plan_island_rows(groups, max_rows: int = 6):
    """Allocate expanded island row budget across parent groups, subagents, and all orphan subagents."""
    if not groups:
        return [], 0
    budget = max(1, int(max_rows))
    selected_groups = list(groups[:budget])
    remaining = budget - len(selected_groups)
    # Parent groups start with 1 row (parent) + 0 subs; orphan groups start with 1 row (first orphan).
    sub_alloc = [0 if grp.parent is not None else 1 for grp in selected_groups]
    while remaining > 0:
        progressed = False
        for idx, grp in enumerate(selected_groups):
            if sub_alloc[idx] < len(grp.subagents):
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
            for sub in grp.subagents[: sub_alloc[idx]]:
                rows.append(("orphan", grp, sub, False))

    total_sessions = sum((1 if g.parent is not None else 0) + len(g.subagents) for g in groups)
    return rows, max(0, total_sessions - len(rows))
