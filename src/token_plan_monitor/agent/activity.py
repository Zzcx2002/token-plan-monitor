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
    AGENT_CATALOG_VERSION as AGENT_CATALOG_VERSION,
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
    V2_AUTO_ENABLED_AGENTS as V2_AUTO_ENABLED_AGENTS,
)
from .models import AgentActivitySnapshot as AgentActivitySnapshot
from .models import AgentCatalogEntry as AgentCatalogEntry
from .models import AgentNotificationEvent as AgentNotificationEvent
from .models import AgentPreferences as AgentPreferences
from .models import AgentSession as AgentSession
from .models import CustomAgentSpec as CustomAgentSpec
from .models import agent_display_label as agent_display_label
from .models import agent_sf_symbol as agent_sf_symbol
from .models import catalog_entry_for as catalog_entry_for
from .models import format_custom_patterns as format_custom_patterns
from .models import parse_custom_patterns as parse_custom_patterns
from .models import sanitize_detail as sanitize_detail
from .notifications import (
    evaluate_agent_notifications as evaluate_agent_notifications,
)
from .notifications import id_matches as id_matches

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
    host_app: str | None = None,
    workspace_label: str | None = None,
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
        host_app=host_app if host_app is not None else session.host_app,
        workspace_label=workspace_label if workspace_label is not None else session.workspace_label,
    )


def _match_subagent_candidate(
    candidates: list[AgentSession],
    exact: dict[tuple[str, str], AgentSession],
    agent_id: str,
    h_sid: str,
) -> AgentSession | None:
    hit = exact.get((agent_id, h_sid))
    if hit is not None or len(h_sid) < 8:
        return hit
    for cand in candidates:
        sub_id = cand.subagent_id or ""
        if cand.agent_id == agent_id and id_matches(sub_id, h_sid):
            return cand
    return None


def _matches_main_log(
    log_mains: list[tuple[str, str]],
    exact_mains: set[tuple[str, str]],
    agent_id: str,
    h_sid: str,
) -> bool:
    if (agent_id, h_sid) in exact_mains:
        return True
    if len(h_sid) < 8:
        return False
    return any(m_agent == agent_id and id_matches(m_sid, h_sid) for m_agent, m_sid in log_mains)


def _promote_hook_subagents(
    hooks: list[AgentSession],
    logs: list[AgentSession],
    prev_by_key: dict[str, AgentSession],
) -> tuple[list[AgentSession], set[str]]:
    log_subs = [s for s in logs if s.is_subagent and s.subagent_id]
    log_mains = [s for s in logs if not s.is_subagent]
    prev_hook_subs = [
        p for p in prev_by_key.values()
        if p.source in ("hook", "state_file") and p.is_subagent and p.subagent_id
    ]
    if not log_subs and not prev_hook_subs:
        return hooks, set()
    exact_log = {(s.agent_id, s.subagent_id): s for s in log_subs if s.subagent_id}
    exact_prev = {(p.agent_id, p.subagent_id): p for p in prev_hook_subs if p.subagent_id}
    main_pairs = [
        (m.agent_id, m_sid)
        for m in log_mains
        if (m_sid := m.session_key.rsplit(":", 1)[-1]) and m_sid != "default"
    ]
    exact_mains = set(main_pairs)
    promoted_hooks: list[AgentSession] = []
    promoted_hook_keys: set[str] = set()
    for h in hooks:
        if h.is_subagent:
            promoted_hooks.append(h)
            continue
        h_sid = h.session_key.rsplit(":", 1)[-1]
        matched: AgentSession | None = None
        demoted_prev: AgentSession | None = None
        if h_sid and h_sid != "default":
            matched = _match_subagent_candidate(log_subs, exact_log, h.agent_id, h_sid)
            if matched is None:
                if _matches_main_log(main_pairs, exact_mains, h.agent_id, h_sid):
                    demoted_prev = _match_subagent_candidate(prev_hook_subs, exact_prev, h.agent_id, h_sid)
                    if demoted_prev is not None:
                        promoted_hook_keys.add(demoted_prev.session_key)
                else:
                    matched = _match_subagent_candidate(prev_hook_subs, exact_prev, h.agent_id, h_sid)
        if matched is None:
            if (
                demoted_prev is not None
                and h.started_at is None
                and demoted_prev.started_at is not None
                and demoted_prev.phase in ("running", "waiting_approval")
            ):
                promoted_hooks.append(_clone_session(h, started_at=demoted_prev.started_at))
            else:
                promoted_hooks.append(h)
            continue
        promoted_hook_keys.add(h.session_key)
        started_at = h.started_at
        if started_at is None:
            orig_prev = prev_by_key.get(h.session_key)
            if orig_prev is not None and orig_prev.started_at is not None and orig_prev.phase in ("running", "waiting_approval"):
                started_at = orig_prev.started_at
        promoted_hooks.append(
            AgentSession(
                agent_id=h.agent_id,
                label=h.label,
                phase=h.phase,
                source=h.source,
                session_key=f"hook:{h.agent_id}:{matched.parent_session_id or 'root'}:sub:{matched.subagent_id}",
                detail=h.detail,
                started_at=started_at,
                updated_at=h.updated_at,
                pid=h.pid,
                is_subagent=True,
                parent_session_id=matched.parent_session_id,
                subagent_id=matched.subagent_id,
                subagent_type=h.subagent_type or matched.subagent_type,
                host_app=h.host_app or matched.host_app,
                workspace_label=h.workspace_label or matched.workspace_label,
            )
        )
    return promoted_hooks, promoted_hook_keys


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
        candidate = _clone_session(session, started_at=started_at)
        existing = merged.get(session.session_key)
        if existing is not None:
            winner = candidate if candidate.updated_at >= existing.updated_at else existing
            start_candidates = [
                s.started_at
                for s in (existing, candidate)
                if s.started_at is not None and s.phase in ("running", "waiting_approval")
            ]
            if winner.started_at is not None:
                start_candidates.append(winner.started_at)
            merged[session.session_key] = _clone_session(
                winner, started_at=min(start_candidates) if start_candidates else None,
            )
        else:
            merged[session.session_key] = candidate
    return merged


def _should_suppress_hook(
    merged: dict[str, AgentSession], matched_hook: AgentSession, session: AgentSession, flush_skew: timedelta,
) -> bool:
    cur = merged[matched_hook.session_key]
    host, ws = (cur.host_app or session.host_app), (cur.workspace_label or session.workspace_label)
    if host != cur.host_app or ws != cur.workspace_label:
        merged[matched_hook.session_key] = _clone_session(cur, host_app=host, workspace_label=ws)
    return matched_hook.phase in ("running", "waiting_approval") or (
        session.phase == "completed" or session.updated_at <= matched_hook.updated_at + flush_skew
    )


def _merge_log_sessions(
    logs: list[AgentSession],
    hook_by_sid: dict[tuple[str, str], AgentSession],
    hook_by_sub_id: dict[tuple[str, str], AgentSession],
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
            if matched_sub_hook is not None and _should_suppress_hook(merged, matched_sub_hook, session, flush_skew):
                continue
        else:
            sid = session.session_key.rsplit(":", 1)[-1]
            matched_hook = hook_by_sid.get((session.agent_id, sid))
            if matched_hook is None and len(sid) >= 8:
                for (h_agent, h_sid), h_sess in hook_by_sid.items():
                    if h_agent == session.agent_id and id_matches(sid, h_sid):
                        matched_hook = h_sess
                        break
            if matched_hook is not None:
                if _should_suppress_hook(merged, matched_hook, session, flush_skew):
                    continue
            elif session.agent_id in hook_has_default_sid:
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


def _merge_orca_sessions(
    orca_sessions: list[AgentSession],
    prev_by_key: dict[str, AgentSession],
    merged: dict[str, AgentSession],
) -> None:
    if not orca_sessions:
        return
    mains_by_agent: dict[str, list[tuple[str, str, AgentSession]]] = {}
    for key, sess in merged.items():
        if not sess.is_subagent:
            sid = sess.session_key.rsplit(":", 1)[-1]
            mains_by_agent.setdefault(sess.agent_id, []).append((key, sid, sess))

    for orca_sess in orca_sessions:
        orca_sid = orca_sess.session_key.rsplit(":", 1)[-1]
        matched_key: str | None = None
        matched_target: AgentSession | None = None
        if orca_sid and orca_sid != "default":
            for key, s_sid, target in mains_by_agent.get(orca_sess.agent_id, ()):
                if s_sid and s_sid != "default" and id_matches(orca_sid, s_sid):
                    matched_key = key
                    matched_target = target
                    break
        if matched_key is not None and matched_target is not None:
            ws_label = matched_target.workspace_label or orca_sess.workspace_label
            if orca_sess.phase == "waiting_approval" and matched_target.phase != "waiting_approval":
                started_at = matched_target.started_at
                if started_at is None:
                    prev_target = prev_by_key.get(matched_key)
                    if (
                        prev_target is not None
                        and prev_target.started_at is not None
                        and prev_target.phase in ("running", "waiting_approval")
                    ):
                        started_at = prev_target.started_at
                    else:
                        started_at = orca_sess.started_at or matched_target.updated_at
                updated_sess = _clone_session(
                    matched_target,
                    phase="waiting_approval",
                    detail=orca_sess.detail or matched_target.detail,
                    started_at=started_at,
                    updated_at=max(matched_target.updated_at, orca_sess.updated_at),
                    host_app="orca",
                    workspace_label=ws_label,
                )
            elif orca_sess.phase == "running" and matched_target.phase in ("completed", "idle"):
                updated_sess = _clone_session(
                    matched_target, phase="running", detail=orca_sess.detail or matched_target.detail,
                    started_at=matched_target.started_at or orca_sess.started_at,
                    updated_at=max(matched_target.updated_at, orca_sess.updated_at),
                    host_app="orca", workspace_label=ws_label,
                )
            else:
                updated_sess = _clone_session(
                    matched_target, started_at=matched_target.started_at, host_app="orca", workspace_label=ws_label,
                )
            merged[matched_key] = updated_sess
            agent_list = mains_by_agent[orca_sess.agent_id]
            for idx, (k, s_sid, _) in enumerate(agent_list):
                if k == matched_key:
                    agent_list[idx] = (k, s_sid, updated_sess)
                    break
            continue

        prev = prev_by_key.get(orca_sess.session_key)
        started_at = orca_sess.started_at
        updated_at = orca_sess.updated_at
        if orca_sess.phase in ("running", "waiting_approval"):
            if prev is not None and prev.started_at is not None and prev.phase in ("running", "waiting_approval"):
                started_at = prev.started_at
            elif started_at is None:
                started_at = orca_sess.updated_at
        elif orca_sess.phase == "completed" and prev is not None:
            if prev.started_at is not None:
                started_at = prev.started_at
            if prev.phase == "completed":
                updated_at = prev.updated_at
        merged[orca_sess.session_key] = _clone_session(
            orca_sess, started_at=started_at, updated_at=updated_at,
        )


def _merge_process_sessions(
    procs: list[AgentSession],
    hook_pids: set[int],
    authoritative_pidless_working: set[str],
    authoritative_pidless_completed: set[str],
    authoritative_pidless_completed_recent: set[str],
    merged_subagent_pids: set[tuple[str, int]],
    merged_pidless_active_subagent_agents: set[str],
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
            if session.agent_id in merged_pidless_active_subagent_agents:
                continue
        else:
            if session.agent_id in authoritative_pidless_working and session.phase in ("idle", "running"):
                continue
            if session.agent_id in authoritative_pidless_completed and session.phase == "idle":
                continue
            if session.agent_id in authoritative_pidless_completed_recent and session.phase == "running":
                continue

        prev = prev_by_key.get(session.session_key)
        phase = session.phase
        detail = session.detail
        source = session.source
        started_at = session.started_at
        updated_at = session.updated_at

        if phase in ("running", "waiting_approval"):
            if prev is not None and prev.started_at is not None and prev.phase in ("running", "waiting_approval"):
                started_at = prev.started_at
            elif started_at is None:
                started_at = now_utc
        elif phase == "idle" and prev is not None:
            if prev.phase == "running" and prev.started_at is not None:
                if (now_utc - prev.started_at).total_seconds() >= 8.0:
                    phase = "completed"
                    detail = "子代理已结束" if session.is_subagent else "任务已结束"
                    source = "process_active"
                    started_at = prev.started_at
                    updated_at = now_utc
            elif prev.phase == "completed" and (now_utc - prev.updated_at).total_seconds() < completed_dwell_seconds:
                phase = "completed"
                detail = prev.detail
                source = prev.source
                started_at = prev.started_at
                updated_at = prev.updated_at

        merged[session.session_key] = _clone_session(
            session, phase=phase, detail=detail, source=source, started_at=started_at, updated_at=updated_at,
        )


def _carry_forward_vanished(
    prev_sessions: tuple[AgentSession, ...],
    prefs: AgentPreferences,
    merged: dict[str, AgentSession],
    hook_by_sid: dict[tuple[str, str], AgentSession],
    hook_has_default_sid: set[str],
    hook_by_sub_id: dict[tuple[str, str], AgentSession],
    merged_pids: set[int],
    pidless_authoritative_active_agents: set[str],
    merged_subagent_pids: set[tuple[str, int]],
    merged_pidless_active_subagent_agents: set[str],
    promoted_hook_keys: set[str],
    now_utc: datetime,
    completed_dwell_seconds: float,
    exit_grace_seconds: float,
) -> None:
    """Carry forward brief exit grace or completed dwell for sessions that vanished."""
    merged_subagent_ids: set[tuple[str, str]] = set()
    merged_main_sids: set[tuple[str, str]] = set()
    for s in merged.values():
        if s.is_subagent and s.subagent_id:
            merged_subagent_ids.add((s.agent_id, s.subagent_id))
        elif not s.is_subagent:
            sid = s.session_key.rsplit(":", 1)[-1]
            if sid and sid != "default":
                merged_main_sids.add((s.agent_id, sid))
    for prev in prev_sessions:
        if prev.session_key in merged or prev.session_key in promoted_hook_keys or not _is_enabled(prev.agent_id, prefs):
            continue
        if prev.source in ("hook", "state_file") and prev.is_subagent and prev.subagent_id:
            if (prev.agent_id, prev.subagent_id) in merged_main_sids or (
                len(prev.subagent_id) >= 8
                and any(aid == prev.agent_id and id_matches(sid, prev.subagent_id) for aid, sid in merged_main_sids)
            ):
                continue
        if prev.source in ("hook", "state_file") and not prev.is_subagent:
            prev_root = prev.session_key.rsplit(":", 1)[-1]
            prev_full = prev.session_key.split(":", 2)[-1]
            roots = (prev_root,) if prev_full == prev_root else (prev_root, prev_full)
            if any(
                r and r != "default" and (
                    (prev.agent_id, r) in merged_subagent_ids
                    or (
                        len(r) >= 8
                        and any(aid == prev.agent_id and id_matches(sid, r) for aid, sid in merged_subagent_ids)
                    )
                )
                for r in roots
            ):
                continue
        if prev.source == "session_log":
            if not prev.is_subagent:
                prev_root = prev.session_key.rsplit(":", 1)[-1]
                prev_full = prev.session_key.split(":", 2)[-1]
                roots = (prev_root,) if prev_full == prev_root else (prev_root, prev_full)
                if (
                    prev.agent_id in hook_has_default_sid
                    or (prev.agent_id, prev_root) in hook_by_sid
                    or (
                        len(prev_root) >= 8
                        and any(
                            h_agent == prev.agent_id and id_matches(prev_root, h_sid)
                            for h_agent, h_sid in hook_by_sid
                        )
                    )
                    or any(
                        r and (
                            (prev.agent_id, r) in merged_subagent_ids
                            or (
                                len(r) >= 8
                                and any(aid == prev.agent_id and id_matches(sid, r) for aid, sid in merged_subagent_ids)
                            )
                        )
                        for r in roots
                    )
                ):
                    continue
            if prev.is_subagent and prev.subagent_id and (prev.agent_id, prev.subagent_id) in hook_by_sub_id:
                continue
        if prev.source == "orca_session":
            prev_root = prev.session_key.rsplit(":", 1)[-1]
            if (
                prev.agent_id in hook_has_default_sid
                or (prev.agent_id, prev_root) in merged_main_sids
                or (
                    len(prev_root) >= 8
                    and any(aid == prev.agent_id and id_matches(sid, prev_root) for aid, sid in merged_main_sids)
                )
            ):
                continue
        if prev.source in ("process", "process_active"):
            if not prev.is_subagent and (
                (prev.pid is not None and prev.pid in merged_pids)
                or prev.agent_id in pidless_authoritative_active_agents
            ):
                continue
            if prev.is_subagent and (
                (prev.pid is not None and (prev.agent_id, prev.pid) in merged_subagent_pids)
                or prev.agent_id in merged_pidless_active_subagent_agents
            ):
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
    native_logs = [s for s in logs if s.source != "orca_session"]
    orca_sessions = [s for s in logs if s.source == "orca_session"]
    procs = [s for s in process_sessions if _is_enabled(s.agent_id, prefs)]
    hooks, promoted_hook_keys = _promote_hook_subagents(hooks, native_logs, prev_by_key)
    merged = _merge_hook_sessions(hooks, prev_by_key)
    merged_hooks = tuple(merged.values())

    hook_pids = {s.pid for s in hooks if s.pid is not None}
    hook_by_sid = {
        (s.agent_id, s.session_key.rsplit(":", 1)[-1]): s
        for s in merged_hooks
        if not s.is_subagent and s.phase in ACTIVE_PHASES
    }
    hook_has_default_sid = {s_agent for (s_agent, sid) in hook_by_sid if sid in ("default", s_agent)}
    hook_by_sub_id = {
        (s.agent_id, s.subagent_id): s
        for s in merged_hooks
        if s.is_subagent and s.subagent_id and s.phase in ACTIVE_PHASES
    }
    _merge_log_sessions(
        native_logs,
        hook_by_sid,
        hook_by_sub_id,
        hook_has_default_sid,
        prev_by_key,
        merged,
    )
    _merge_orca_sessions(orca_sessions, prev_by_key, merged)

    ide_host_agents = {e.agent_id for e in AGENT_CATALOG if e.is_ide_host}
    merged_pids = {s.pid for s in merged.values() if s.pid is not None}
    authoritative_pidless_working = {
        s.agent_id
        for s in merged.values()
        if not s.is_subagent
        and s.phase in ("running", "waiting_approval")
        and (s.pid is None or s.agent_id in ide_host_agents)
    }
    authoritative_pidless_completed = {
        s.agent_id
        for s in merged.values()
        if not s.is_subagent
        and s.phase == "completed"
        and (s.pid is None or s.agent_id in ide_host_agents)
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
    pidless_authoritative_active_agents = authoritative_pidless_working | authoritative_pidless_completed
    merged_subagent_pids = {
        (s.agent_id, s.pid) for s in merged.values() if s.is_subagent and s.pid is not None
    }
    merged_pidless_active_subagent_agents = {
        s.agent_id
        for s in merged.values()
        if (
            s.is_subagent
            and s.pid is None
            and s.source in ("session_log", "hook", "state_file")
            and s.phase in ("running", "waiting_approval")
        )
    }

    _merge_process_sessions(
        procs,
        hook_pids,
        authoritative_pidless_working,
        authoritative_pidless_completed,
        authoritative_pidless_completed_recent,
        merged_subagent_pids,
        merged_pidless_active_subagent_agents,
        prev_by_key,
        merged,
        now_utc,
        completed_dwell_seconds,
    )
    _carry_forward_vanished(
        prev_sessions,
        prefs,
        merged,
        hook_by_sid,
        hook_has_default_sid,
        hook_by_sub_id,
        merged_pids,
        pidless_authoritative_active_agents,
        merged_subagent_pids,
        merged_pidless_active_subagent_agents,
        promoted_hook_keys,
        now_utc,
        completed_dwell_seconds,
        exit_grace_seconds,
    )

    ordered = tuple(sorted(merged.values(), key=_session_sort_key))
    return AgentActivitySnapshot(sessions=ordered, observed_at=now_utc)
