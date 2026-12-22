"""Orca session fusion, authoritative parent-child promotion, and deduplication.

Keeps ``agent/activity.py`` below the 700 LOC architectural cap while enforcing:
- ``orchestration.db`` and ``journal_item_subagent_names`` attribution has higher
  priority than log heuristics (overriding ``has_explicit_user=True`` cutoffs).
- Child workers captured by ``session_log`` or ``hook`` as main sessions are
  promoted in-place to ``is_subagent=True`` with ``parent_orca_session_id`` and
  deduplicated against ``orca_session`` entries.
- Monotonic ``completed -> waiting`` transition avoids flicker and duplicate notices.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from ..core.orca_discovery import OrcaSessionIndex
from ..core.orca_orchestration import OrcaOrchestrationSnapshot
from .models import PHASE_PRIORITY, AgentSession
from .notifications import id_matches


def resolve_authoritative_orca_parent(
    *,
    orca_session_id: str | None = None,
    agent_id: str = "",
    native_session_id: str = "",
    orca_index: OrcaSessionIndex | None = None,
    orchestration: OrcaOrchestrationSnapshot | None = None,
) -> tuple[str | None, str | None, str | None, str]:
    """Return ``(orca_sid, parent_orca_sid, parent_native_sid, role_hint)`` from Orca DBs.

    Priority: ``orchestration.db`` dispatch_contexts > ``journal_item_subagent_names`` /
    ``journal_items`` embedded metadata.
    """
    resolved_orca = (orca_session_id or "").strip()
    if not resolved_orca and orca_index is not None and agent_id and native_session_id:
        info = orca_index.lookup_by_native_id(agent_id, native_session_id)
        if info is not None:
            resolved_orca = info.orca_session_id

    parent_orca: str | None = None
    role_hint = ""
    if orchestration is not None and resolved_orca:
        rec = orchestration.parent_for_session(resolved_orca)
        if rec is not None and rec.creator_orca_session_id and rec.creator_orca_session_id != resolved_orca:
            parent_orca = rec.creator_orca_session_id
            role_hint = rec.role_label

    if parent_orca is None and orca_index is not None and orca_index.embedded_subagent_parents:
        for cand in (resolved_orca, native_session_id):
            if cand and cand in orca_index.embedded_subagent_parents:
                p_sid, grp_key = orca_index.embedded_subagent_parents[cand]
                if p_sid and p_sid != cand and p_sid != resolved_orca:
                    parent_orca = p_sid
                    role_hint = role_hint or grp_key or "Subagent"
                    break

    parent_native: str | None = None
    if parent_orca and orca_index is not None:
        p_info = orca_index.lookup_by_orca_session_id(parent_orca)
        if p_info is not None and p_info.native_session_ids:
            parent_native = p_info.native_session_ids[0]

    return (resolved_orca or None), parent_orca, parent_native, role_hint


def _match_merged_for_orca(
    orca_sess: AgentSession,
    merged: dict[str, AgentSession],
) -> tuple[str | None, AgentSession | None]:
    """Find an existing merged session (main or subagent) representing the same Orca session."""
    orca_sid_attr = (orca_sess.orca_session_id or "").strip()
    orca_root = orca_sess.session_key.rsplit(":", 1)[-1]
    orca_sub = (orca_sess.subagent_id or "").strip()
    for key, target in merged.items():
        if orca_sid_attr and target.orca_session_id and target.orca_session_id == orca_sid_attr:
            return key, target
        if target.agent_id != orca_sess.agent_id:
            continue
        t_root = target.session_key.rsplit(":", 1)[-1]
        t_sub = (target.subagent_id or "").strip()
        for a in (orca_root, orca_sub):
            if not a or a == "default":
                continue
            for b in (t_root, t_sub):
                if b and b != "default" and id_matches(a, b):
                    return key, target
    return None, None


def _fuse_phase(
    target: AgentSession,
    orca_sess: AgentSession,
    prev_target: AgentSession | None,
) -> tuple[str, str, datetime | None]:
    """Combine phases with priority ``waiting_approval > running > completed > waiting > idle``."""
    t_prio = PHASE_PRIORITY.get(target.phase, 99)
    o_prio = PHASE_PRIORITY.get(orca_sess.phase, 99)

    # Monotonic completed -> waiting guard: never bounce waiting back to stale completed.
    if (
        prev_target is not None
        and prev_target.phase == "waiting"
        and target.phase == "completed"
        and orca_sess.phase == "waiting"
        and target.updated_at <= prev_target.updated_at
    ):
        return "waiting", orca_sess.detail or "等待输入", None

    if orca_sess.phase == "waiting_approval" and target.phase != "waiting_approval":
        started_at = target.started_at
        if started_at is None:
            if prev_target is not None and prev_target.started_at is not None and prev_target.phase in ("running", "waiting_approval"):
                started_at = prev_target.started_at
            else:
                started_at = orca_sess.started_at or target.updated_at
        return "waiting_approval", orca_sess.detail or target.detail, started_at

    if o_prio < t_prio:
        started_at = target.started_at or orca_sess.started_at
        if orca_sess.phase in ("waiting", "idle"):
            started_at = None
        return orca_sess.phase, orca_sess.detail or target.detail, started_at

    return target.phase, target.detail or orca_sess.detail, target.started_at


def merge_orca_sessions(
    orca_sessions: list[AgentSession],
    prev_by_key: dict[str, AgentSession],
    merged: dict[str, AgentSession],
) -> None:
    """Merge Orca live/orchestration sessions into ``merged`` with in-place child promotion."""
    if not orca_sessions:
        return

    for orca_sess in orca_sessions:
        matched_key, matched_target = _match_merged_for_orca(orca_sess, merged)
        if matched_key is not None and matched_target is not None:
            prev_target = prev_by_key.get(matched_key)
            phase, detail, started_at = _fuse_phase(matched_target, orca_sess, prev_target)
            ws_label = matched_target.workspace_label or orca_sess.workspace_label
            orca_sid = matched_target.orca_session_id or orca_sess.orca_session_id
            parent_orca = orca_sess.parent_orca_session_id or matched_target.parent_orca_session_id

            # Authoritative Orca parent-child attribution promotes a captured main session in-place.
            is_sub = matched_target.is_subagent or orca_sess.is_subagent or bool(parent_orca)
            parent_sid = (
                orca_sess.parent_session_id
                or matched_target.parent_session_id
                or parent_orca
            ) if is_sub else matched_target.parent_session_id
            sub_id = (
                matched_target.subagent_id
                or orca_sess.subagent_id
                or (matched_target.session_key.rsplit(":", 1)[-1] if is_sub else None)
            )
            sub_type = (
                orca_sess.subagent_type
                or matched_target.subagent_type
                or ("Worker" if is_sub else "")
            ) if is_sub else matched_target.subagent_type

            merged[matched_key] = replace(
                matched_target,
                phase=phase,
                detail=detail,
                started_at=started_at,
                updated_at=max(matched_target.updated_at, orca_sess.updated_at),
                pid=matched_target.pid or orca_sess.pid,
                is_subagent=is_sub,
                parent_session_id=parent_sid,
                subagent_id=sub_id,
                subagent_type=sub_type,
                host_app="orca",
                workspace_label=ws_label,
                orca_session_id=orca_sid,
                parent_orca_session_id=parent_orca,
            )
            continue

        prev = prev_by_key.get(orca_sess.session_key)
        started_at = orca_sess.started_at
        updated_at = orca_sess.updated_at
        phase = orca_sess.phase
        detail = orca_sess.detail
        if phase in ("running", "waiting_approval"):
            if prev is not None and prev.started_at is not None and prev.phase in ("running", "waiting_approval"):
                started_at = prev.started_at
            elif started_at is None:
                started_at = orca_sess.updated_at
        elif phase == "completed" and prev is not None:
            if prev.phase == "waiting" and orca_sess.updated_at <= prev.updated_at:
                phase, detail, started_at, updated_at = "waiting", prev.detail, None, prev.updated_at
            else:
                if prev.started_at is not None:
                    started_at = prev.started_at
                if prev.phase == "completed":
                    updated_at = prev.updated_at
        elif phase == "waiting":
            started_at = None

        merged[orca_sess.session_key] = replace(
            orca_sess,
            phase=phase,
            detail=detail,
            started_at=started_at,
            updated_at=updated_at,
        )
