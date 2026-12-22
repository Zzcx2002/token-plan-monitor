"""Pure status formatting, elapsed time helpers, and conversation-scoped subagent grouping."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime

from .activity import (
    ACTIVE_PHASES,
    PHASE_PRIORITY,
    AgentActivitySnapshot,
    AgentSession,
    agent_display_label,
)
from .notifications import id_matches

PHASE_LABELS: dict[str, str] = {
    "waiting_approval": "等待审批",
    "running": "执行中",
    "completed": "已完成",
    "waiting": "等待中",
    "idle": "等待中",
}

PHASE_TONE_ROLES: dict[str, str] = {
    "waiting_approval": "warning",
    "running": "info",
    "completed": "ok",
    "waiting": "waiting",
    "idle": "muted",
}

SOURCE_LABELS: dict[str, str] = {
    "hook": "Hook 精确",
    "state_file": "状态上报",
    "session_log": "会话日志",
    "orca_session": "Orca 会话",
    "process_active": "进程活跃",
    "process": "进程待机",
}

_GENERIC_RUNNING_DETAILS = frozenset((
    "执行中",
    "运行中",
    "执行工具",
    "进程活跃",
    "子进程活跃",
))
_DIRECT_RUNNING_DETAILS = frozenset(("思考中", "回复中", "等待中", "等待审批"))
_GENERIC_APPROVAL_DETAILS = frozenset(("等待审批", "等待确认", "等待权限确认"))
_GENERIC_COMPLETED_DETAILS = frozenset((
    "已完成",
    "回合已完成",
    "运行已结束",
    "任务已结束",
    "子代理已完成",
    "子代理已结束",
))
_GENERIC_IDLE_DETAILS = frozenset(("等待中", "待机中", "等待输入", "进程待机"))
_GENERIC_CONV_IDS = frozenset(("", "default", "orphan", "root"))


def session_status_text(
    session: AgentSession,
    *,
    compact: bool = False,
    waiting_for_subagents: bool = False,
) -> str:
    """Return concise status text without redundant phase prefixes."""
    if session.phase == "waiting":
        if compact:
            return "等待"
        if waiting_for_subagents:
            return "等待子任务"
        raw = (session.detail or "").strip()
        if raw == "等待子任务":
            return "等待子任务"
        for prefix in ("等待中 · ", "待机中 · "):
            if raw.startswith(prefix):
                raw = raw[len(prefix):].strip()
                break
        if raw == "等待输入":
            return "等待输入"
        if not raw or raw in _GENERIC_IDLE_DETAILS:
            return "等待中"
        return f"等待中 · {raw}"
    if waiting_for_subagents and session.phase in ("completed", "idle"):
        return "等待中"
    raw = (session.detail or "").strip()
    if session.phase == "running":
        clean = raw[len("执行中 · "):].strip() if raw.startswith("执行中 · ") else raw
        if compact:
            return clean if clean in ("思考中", "回复中", "等待中") else "执行中"
        if not clean or clean in _GENERIC_RUNNING_DETAILS:
            return "执行中"
        if clean in _DIRECT_RUNNING_DETAILS or clean.startswith(("执行 ", "启动 ")):
            return clean
        return f"执行中 · {clean}"
    if session.phase == "waiting_approval":
        clean = raw
        for prefix in ("等待审批 · ", "等待确认 · "):
            if clean.startswith(prefix):
                clean = clean[len(prefix):].strip()
                break
        if compact or not clean or clean in _GENERIC_APPROVAL_DETAILS:
            return "等待审批"
        return f"等待审批 · {clean}"
    if session.phase == "completed":
        clean = raw[len("已完成 · "):].strip() if raw.startswith("已完成 · ") else raw
        if compact or not clean or clean in _GENERIC_COMPLETED_DETAILS:
            return "已完成"
        return f"已完成 · {clean}"
    if session.phase == "idle":
        clean = raw
        for prefix in ("等待中 · ", "待机中 · "):
            if clean.startswith(prefix):
                clean = clean[len(prefix):].strip()
                break
        if compact or not clean or clean in _GENERIC_IDLE_DETAILS:
            return "等待中"
        return f"等待中 · {clean}"
    return PHASE_LABELS.get(session.phase, session.phase)


@dataclass(frozen=True)
class AgentTreeGroup:
    """Hierarchical group pairing one main agent session with its subagents (or one orphan subagent)."""

    group_key: str
    agent_id: str
    parent: AgentSession | None
    subagents: tuple[AgentSession, ...]
    effective_phase: str
    conversation_id: str = ""
    conversation_tag: str = ""
    parent_waiting_subagents: bool = False
    host_app: str = ""
    workspace_label: str = ""

    @property
    def has_waiting_subagent(self) -> bool:
        return any(sub.phase == "waiting_approval" for sub in self.subagents)

    def parent_title(self, *, short: bool = False) -> str:
        base = (
            agent_display_label(self.agent_id, short=True)
            if short
            else (self.parent.label if self.parent is not None else agent_display_label(self.agent_id, short=False))
        )
        if self.workspace_label:
            max_len = 14 if short else 22
            ws = self.workspace_label
            if len(ws) > max_len:
                ws = ws[: max_len - 1].rstrip() + "…"
            return f"{base} · {ws}"
        return f"{base} · {self.conversation_tag}" if self.conversation_tag else base

    def display_phase(self, *, collapsed: bool = False) -> str:
        """Return effective display phase, promoting waiting subagents when collapsed."""
        if collapsed and self.has_waiting_subagent:
            return "waiting_approval"
        if collapsed and self.parent is not None:
            return self.effective_phase
        return self.parent.phase if self.parent is not None else self.effective_phase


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


def _conversation_stem(conv_id: str) -> str:
    clean = (conv_id or "").strip()
    if clean.lower() in _GENERIC_CONV_IDS or clean.startswith("pid:"):
        return ""
    for prefix in ("conv-", "ses-", "session-"):
        if clean.startswith(prefix) and len(clean) > len(prefix):
            clean = clean[len(prefix):]
            break
    alnum = "".join(ch for ch in clean if ch.isalnum())
    return alnum or clean


def _short_conversation_tags(conv_ids: list[str]) -> dict[str, str]:
    stems = {cid: _conversation_stem(cid) for cid in conv_ids if cid}
    stems = {cid: st for cid, st in stems.items() if st}
    if len(stems) < 2:
        return {}
    lengths = {cid: 4 for cid in stems}
    while True:
        by_tag: dict[str, list[str]] = {}
        for cid, stem in stems.items():
            tag = stem[: min(len(stem), lengths[cid])]
            by_tag.setdefault(tag, []).append(cid)
        collided = False
        for cids in by_tag.values():
            if len(cids) > 1:
                for cid in cids:
                    if lengths[cid] < len(stems[cid]):
                        lengths[cid] += 2
                        collided = True
        if not collided:
            break
    return {cid: stems[cid][: min(len(stems[cid]), lengths[cid])] for cid in stems}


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
    mains_by_orca_id: dict[str, AgentSession] = {}
    exact_lookup: dict[tuple[str, str], AgentSession] = {}
    root_ids_by_main: dict[str, str] = {}

    for m in mains:
        mains_by_agent.setdefault(m.agent_id, []).append(m)
        root_id = _main_session_root_id(m)
        root_ids_by_main[m.session_key] = root_id
        exact_lookup[(m.agent_id, root_id)] = m
        if m.pid is not None:
            exact_lookup[(m.agent_id, f"pid:{m.pid}")] = m
        if m.orca_session_id:
            mains_by_orca_id[m.orca_session_id] = m
        elif m.source == "orca_session" and root_id:
            mains_by_orca_id.setdefault(root_id, m)

    unmatched_subs: list[AgentSession] = []
    unmatched_parent_ids_by_agent: dict[str, set[str]] = {}
    for sub in subs:
        matched: AgentSession | None = None
        # Priority 1: cross-agent_id mounting by authoritative parent_orca_session_id.
        parent_orca = (sub.parent_orca_session_id or "").strip()
        if parent_orca:
            matched = mains_by_orca_id.get(parent_orca)
        parent_sid = (sub.parent_session_id or "").strip()
        if matched is None and parent_sid:
            matched = mains_by_orca_id.get(parent_sid)
        if matched is None and parent_sid:
            matched = exact_lookup.get((sub.agent_id, parent_sid))
            if matched is None and len(parent_sid) >= 8:
                for cand in mains_by_agent.get(sub.agent_id, ()):
                    cand_root = root_ids_by_main[cand.session_key]
                    if id_matches(cand_root, parent_sid):
                        matched = cand
                        break
        if matched is not None:
            children_by_main_key[matched.session_key].append(sub)
        else:
            unmatched_subs.append(sub)
            if parent_sid and parent_sid.lower() not in _GENERIC_CONV_IDS:
                unmatched_parent_ids_by_agent.setdefault(sub.agent_id, set()).add(parent_sid)

    orphans: list[AgentSession] = []
    for sub in unmatched_subs:
        parent_sid = (sub.parent_session_id or "").strip()
        same_agent_mains = mains_by_agent.get(sub.agent_id, ())
        distinct_unmatched = len(unmatched_parent_ids_by_agent.get(sub.agent_id, ()))
        if (
            len(same_agent_mains) == 1
            and distinct_unmatched <= 1
            and (not parent_sid or same_agent_mains[0].source in ("process", "process_active"))
        ):
            children_by_main_key[same_agent_mains[0].session_key].append(sub)
        else:
            orphans.append(sub)

    orphan_buckets: dict[tuple[str, str], list[AgentSession]] = {}
    bare_orphans: list[AgentSession] = []
    for sub in orphans:
        parent_sid = (sub.parent_session_id or "").strip()
        if parent_sid and parent_sid.lower() not in _GENERIC_CONV_IDS:
            orphan_buckets.setdefault((sub.agent_id, parent_sid), []).append(sub)
        else:
            bare_orphans.append(sub)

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
        waiting_subs = (
            m.phase in ("completed", "waiting", "idle")
            and any(s.phase in ("running", "waiting_approval") for s in child_list)
        )
        root_id = root_ids_by_main[m.session_key]
        conv_id = "" if root_id.lower() in _GENERIC_CONV_IDS else root_id
        host_app = m.host_app or next((s.host_app for s in child_list if s.host_app), "")
        ws_label = m.workspace_label or next((s.workspace_label for s in child_list if s.workspace_label), "")
        grp = AgentTreeGroup(
            group_key=m.session_key,
            agent_id=m.agent_id,
            parent=m,
            subagents=tuple(child_list),
            effective_phase=eff_phase,
            conversation_id=conv_id,
            parent_waiting_subagents=waiting_subs,
            host_app=host_app,
            workspace_label=ws_label,
        )
        groups.append(((PHASE_PRIORITY.get(eff_phase, 99), 0, time_key, m.session_key), grp))

    for (agent_id, parent_sid), bucket in orphan_buckets.items():
        sorted_bucket = sorted(bucket, key=_subagent_sort_key)
        if len(sorted_bucket) >= 2:
            eff_phase = _best_phase(sorted_bucket)
            if eff_phase in ("running", "waiting_approval"):
                active_starts = [
                    s.started_at.timestamp()
                    for s in sorted_bucket
                    if s.phase in ("running", "waiting_approval") and s.started_at is not None
                ]
                time_key = min(active_starts) if active_starts else float("inf")
            else:
                time_key = -max(s.updated_at.timestamp() for s in sorted_bucket)
            latest_upd = max(s.updated_at for s in sorted_bucket)
            waiting_subs = any(s.phase in ("running", "waiting_approval") for s in sorted_bucket)
            host_app = next((s.host_app for s in sorted_bucket if s.host_app), "")
            ws_label = next((s.workspace_label for s in sorted_bucket if s.workspace_label), "")
            virt_parent = AgentSession(
                agent_id=agent_id,
                label=sorted_bucket[0].label,
                phase="idle",
                source=sorted_bucket[0].source,
                session_key=f"conv:{agent_id}:{parent_sid}",
                detail="等待中",
                started_at=None,
                updated_at=latest_upd,
                host_app=host_app,
                workspace_label=ws_label,
            )
            grp = AgentTreeGroup(
                group_key=virt_parent.session_key,
                agent_id=agent_id,
                parent=virt_parent,
                subagents=tuple(sorted_bucket),
                effective_phase=eff_phase,
                conversation_id=parent_sid,
                parent_waiting_subagents=waiting_subs,
                host_app=host_app,
                workspace_label=ws_label,
            )
            groups.append(((PHASE_PRIORITY.get(eff_phase, 99), 0, time_key, virt_parent.session_key), grp))
        else:
            bare_orphans.extend(sorted_bucket)

    for sub in bare_orphans:
        if sub.phase in ("running", "waiting_approval"):
            sub_time_key = sub.started_at.timestamp() if sub.started_at is not None else float("inf")
        else:
            sub_time_key = -sub.updated_at.timestamp()
        conv_id = (sub.parent_session_id or "").strip()
        if conv_id.lower() in _GENERIC_CONV_IDS:
            conv_id = ""
        grp = AgentTreeGroup(
            group_key=sub.session_key,
            agent_id=sub.agent_id,
            parent=None,
            subagents=(sub,),
            effective_phase=sub.phase,
            conversation_id=conv_id,
            host_app=sub.host_app,
            workspace_label=sub.workspace_label,
        )
        groups.append((
            (PHASE_PRIORITY.get(sub.phase, 99), 1, sub_time_key, sub.session_key),
            grp,
        ))

    groups.sort(key=lambda item: item[0])
    ordered_groups = [item[1] for item in groups]

    conv_ids_by_agent: dict[str, list[str]] = {}
    for g in ordered_groups:
        if g.conversation_id:
            conv_ids_by_agent.setdefault(g.agent_id, []).append(g.conversation_id)
    tags_by_agent: dict[str, dict[str, str]] = {
        aid: _short_conversation_tags(cids)
        for aid, cids in conv_ids_by_agent.items()
        if len(cids) >= 2
    }
    if not tags_by_agent:
        return tuple(ordered_groups)
    tagged: list[AgentTreeGroup] = []
    for g in ordered_groups:
        tag = tags_by_agent.get(g.agent_id, {}).get(g.conversation_id, "")
        if tag:
            tagged.append(replace(g, conversation_tag=tag))
        else:
            tagged.append(g)
    return tuple(tagged)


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
    active_sub_parents: dict[str, set[str]] = {}
    active_sub_parent_orca_ids: set[str] = set()
    for s in snapshot.sessions:
        if s.is_subagent and s.phase in ACTIVE_PHASES:
            if s.parent_session_id:
                active_sub_parents.setdefault(s.agent_id, set()).add(s.parent_session_id.strip())
            if s.parent_orca_session_id:
                active_sub_parent_orca_ids.add(s.parent_orca_session_id.strip())
    kept: list[AgentSession] = []
    for s in snapshot.sessions:
        if s.phase in ACTIVE_PHASES:
            kept.append(s)
            continue
        if not s.is_subagent and s.source not in ("process", "process_active"):
            if s.orca_session_id and s.orca_session_id in active_sub_parent_orca_ids:
                kept.append(s)
                continue
            sub_pids = active_sub_parents.get(s.agent_id)
            if sub_pids:
                root_id = _main_session_root_id(s)
                if root_id in sub_pids or any(id_matches(p, root_id) for p in sub_pids):
                    kept.append(s)
    return tuple(kept)
