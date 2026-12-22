"""Antigravity transcript tail-caching and subagent cross-linking watcher helpers."""
from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import same_inode
from ..core.orca_discovery import OrcaSessionIndex
from ..core.orca_orchestration import OrcaOrchestrationSnapshot
from .log_parsers import (
    _LogTailState,
    _SessionLineage,
    cap_recent_dict,
    merge_incremental_tail_state,
    merge_recent_dict,
    parse_antigravity_tail,
)
from .log_parsers import classify_antigravity_tail as _classify_antigravity_tail
from .log_scanner import (
    _aligned_tail_offset,
    _read_raw_tail_bytes,
    read_tail_incremental_bytes,
)
from .models import AgentSession
from .orca_fusion import resolve_authoritative_orca_parent


def _read_antigravity_tail_cached(
    watcher: Any,
    path: Path,
    st: os.stat_result,
    *,
    read_raw_tail_bytes: Callable[[Path, int], tuple[bytes, int]] = _read_raw_tail_bytes,
) -> tuple[_LogTailState | None, tuple[tuple[int, str], ...], dict[str, str], dict[str, int]]:
    scanner_state = getattr(watcher, "_scanner_state", None)
    cached = watcher._agy_invoke_cache.get(path)
    is_same_inode = cached is not None and same_inode(st, cached[0], cached[1])
    if is_same_inode:
        assert cached is not None
        _c_dev, _c_ino, c_mtime_ns, c_offset, c_state, c_inv, c_links, c_mentioned = cached
        keep_dev, keep_ino = (st.st_dev or _c_dev), (st.st_ino or _c_ino)
        if c_mtime_ns == st.st_mtime_ns and c_offset == st.st_size:
            return c_state, c_inv, c_links, c_mentioned
        if st.st_size > c_offset and st.st_mtime_ns >= c_mtime_ns and (st.st_size - c_offset) < watcher.TAIL_READ_BYTES:
            chunk, new_offset = read_tail_incremental_bytes(
                path, c_offset, watcher.TAIL_READ_BYTES, state=scanner_state
            )
            if chunk:
                records, new_inv, new_links, new_mentioned = parse_antigravity_tail(
                    chunk, skip_first_partial=False, base_offset=c_offset
                )
                final_state = merge_incremental_tail_state(c_state, _classify_antigravity_tail(records))
                merged_inv = (c_inv + new_inv)[-64:]
                merged_links = merge_recent_dict(c_links, new_links, 256)
                merged_mentioned = merge_recent_dict(c_mentioned, new_mentioned, 256)
                watcher._agy_invoke_cache[path] = (
                    keep_dev, keep_ino, st.st_mtime_ns, new_offset,
                    final_state, merged_inv, merged_links, merged_mentioned,
                )
                return final_state, merged_inv, merged_links, merged_mentioned
            watcher._agy_invoke_cache[path] = (
                keep_dev, keep_ino, st.st_mtime_ns, c_offset, c_state, c_inv, c_links, c_mentioned
            )
            return c_state, c_inv, c_links, c_mentioned
    raw_tail, actual_size = (
        _read_raw_tail_bytes(path, watcher.TAIL_READ_BYTES, state=scanner_state)
        if read_raw_tail_bytes is _read_raw_tail_bytes
        else read_raw_tail_bytes(path, watcher.TAIL_READ_BYTES)
    )
    records, inv_tuple, explicit_links, mentioned_convs = parse_antigravity_tail(
        raw_tail, skip_first_partial=actual_size > watcher.TAIL_READ_BYTES, base_offset=max(0, actual_size - len(raw_tail)),
    )
    state = _classify_antigravity_tail(records)
    if state is None and actual_size > watcher.TAIL_READ_BYTES:
        raw_tail, actual_size = (
            _read_raw_tail_bytes(path, watcher.TAIL_READ_BYTES * 8, state=scanner_state)
            if read_raw_tail_bytes is _read_raw_tail_bytes
            else read_raw_tail_bytes(path, watcher.TAIL_READ_BYTES * 8)
        )
        records, inv_tuple, explicit_links, mentioned_convs = parse_antigravity_tail(
            raw_tail, skip_first_partial=actual_size > watcher.TAIL_READ_BYTES * 8, base_offset=max(0, actual_size - len(raw_tail)),
        )
        state = _classify_antigravity_tail(records)
    if state is None and is_same_inode and cached is not None and cached[4] is not None:
        state = cached[4]
    explicit_links = cap_recent_dict(explicit_links, 256)
    mentioned_convs = cap_recent_dict(mentioned_convs, 256)
    watcher._agy_invoke_cache[path] = (
        st.st_dev, st.st_ino, st.st_mtime_ns, _aligned_tail_offset(actual_size, raw_tail),
        state, inv_tuple, explicit_links, mentioned_convs,
    )
    return state, inv_tuple, explicit_links, mentioned_convs


def _poll_antigravity(
    watcher: Any,
    now_utc: datetime,
    active_keys: set[str],
    seen_paths: set[Path],
    active_conv_ids: set[str],
    seen_agy_convs: set[str],
    agy_roots: tuple[Path, ...] | None = None,
    orca_index: OrcaSessionIndex | None = None,
    orchestration: OrcaOrchestrationSnapshot | None = None,
) -> list[AgentSession]:
    agy_entries = watcher._iter_recent_antigravity(now_utc, agy_roots)
    agy_items: list[tuple[Any, ...]] = []
    for conv_id, path, st, age, root_orca in agy_entries:
        seen_paths.add(path)
        seen_agy_convs.add(conv_id)
        state, invocations, explicit_links, mentioned_convs = watcher._read_antigravity_tail_cached(path, st)
        lineage = watcher._read_antigravity_head_meta(path, st, conv_id)
        agy_items.append(
            (conv_id, path, st, age, state, lineage, invocations, explicit_links, mentioned_convs, root_orca)
        )

    # Cross-link active sibling Antigravity transcripts (explicit paired links first, then tail heuristic).
    sub_links: dict[str, tuple[str, str]] = {}
    invocations_by_conv: dict[str, tuple[tuple[int, str], ...]] = {}
    lineage_by_conv = {item[0]: item[5] for item in agy_items}
    all_conv_ids = [item[0] for item in agy_items]
    for p_conv, _p_path, _p_st, _age, _state, p_lineage, invocations, explicit_links, _mentions, _ro in agy_items:
        if p_lineage.is_subagent:
            continue
        if invocations:
            invocations_by_conv[p_conv] = invocations
        for sub_conv, role_hint in explicit_links.items():
            cand_lineage = lineage_by_conv.get(sub_conv)
            if sub_conv == p_conv or (cand_lineage is not None and cand_lineage.has_explicit_user):
                continue
            prev_link = watcher._agy_subagent_links.get(sub_conv)
            merged_role = role_hint or (prev_link[1] if prev_link and prev_link[0] == p_conv else "")
            sub_links[sub_conv] = (p_conv, merged_role)
            watcher._agy_subagent_links[sub_conv] = (p_conv, merged_role)
            watcher._agy_link_seen_at[sub_conv] = now_utc

    if len(all_conv_ids) > 1:
        for p_conv, _p_path, _p_st, _age, _state, p_lineage, invocations, _explicit, mentioned_convs, _ro in agy_items:
            if p_lineage.is_subagent or not invocations or not mentioned_convs:
                continue
            for cand_conv in all_conv_ids:
                cand_lineage = lineage_by_conv.get(cand_conv)
                if (
                    cand_conv == p_conv
                    or len(cand_conv) < 8
                    or cand_conv in sub_links
                    or (cand_lineage is not None and cand_lineage.has_explicit_user)
                ):
                    continue
                pos = mentioned_convs.get(cand_conv)
                if pos is None:
                    continue
                role_hint = ""
                for inv_offset, inv_role in invocations:
                    if inv_offset <= pos:
                        role_hint = inv_role
                    else:
                        break
                if not role_hint:
                    role_hint = invocations[0][1]
                prev_link = watcher._agy_subagent_links.get(cand_conv)
                merged_role = role_hint or (prev_link[1] if prev_link and prev_link[0] == p_conv else "")
                sub_links[cand_conv] = (p_conv, merged_role)
                watcher._agy_subagent_links[cand_conv] = (p_conv, merged_role)
                watcher._agy_link_seen_at[cand_conv] = now_utc

    sessions: list[AgentSession] = []
    expired_parents: list[tuple[str, os.stat_result, Path, bool]] = []
    for conv_id, _path, st, age, state, lineage, _inv, _exp, _mentions, root_orca in agy_items:
        _, auth_parent_orca, auth_parent_native, auth_role = resolve_authoritative_orca_parent(
            agent_id="antigravity",
            native_session_id=conv_id,
            orca_index=orca_index,
            orchestration=orchestration,
        )
        if auth_parent_orca is not None:
            link: tuple[str, str] | None = (auth_parent_native or auth_parent_orca, auth_role)
        elif lineage.has_explicit_user:
            watcher._agy_subagent_links.pop(conv_id, None)
            watcher._agy_link_seen_at.pop(conv_id, None)
            link = None
        else:
            link = sub_links.get(conv_id) or watcher._agy_subagent_links.get(conv_id)
        if link is not None:
            p_conv, role_hint = link
            lineage = _SessionLineage(
                is_subagent=True,
                parent_session_id=lineage.parent_session_id or p_conv,
                subagent_id=lineage.subagent_id or conv_id,
                subagent_type=lineage.subagent_type or role_hint,
            )
        if lineage.is_subagent and not lineage.subagent_type and lineage.parent_session_id:
            parent_invs = invocations_by_conv.get(lineage.parent_session_id)
            if parent_invs:
                role_hint = next((r for _, r in reversed(parent_invs) if r), "")
                if role_hint:
                    watcher._agy_subagent_links[conv_id] = (lineage.parent_session_id, role_hint)
                    watcher._agy_link_seen_at[conv_id] = now_utc
                    lineage = _SessionLineage(
                        is_subagent=True,
                        parent_session_id=lineage.parent_session_id,
                        subagent_id=lineage.subagent_id or conv_id,
                        subagent_type=role_hint,
                    )
        sess = watcher._emit_from_state(
            agent_id="antigravity", session_id=conv_id, state=state, st=st, age=age,
            running_ttl=watcher.ANTIGRAVITY_RUNNING_TTL, tool_ttl=watcher.ANTIGRAVITY_TOOL_TTL,
            completed_ttl=watcher.ANTIGRAVITY_COMPLETED_TTL, active_keys=active_keys, lineage=lineage,
        )
        if sess is not None:
            if sess.phase == "running":
                active_conv_ids.add(conv_id)
            sessions.append(
                watcher._orca_watcher.enrich_session(
                    sess, orca_index, force_orca=root_orca, source_path=_path, orchestration=orchestration,
                )
            )
        elif not lineage.is_subagent and state is not None:
            expired_parents.append((conv_id, st, _path, root_orca))
    watcher._append_waiting_parents(
        sessions, expired_parents, "antigravity", orca_index, now_utc=now_utc,
        agy_roots=agy_roots or (watcher.antigravity_root,), orchestration=orchestration,
    )
    return sessions
