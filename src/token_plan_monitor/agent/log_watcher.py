"""Passive read-only local session log watcher for zero-config AI agent activity.

Privacy & safety invariants:
- Reads only the tail (up to 64 KB) of recently modified JSONL session files.
- Extracts only structural event types, tool names, and file mtime.
- Conversation prompts, message text, tool arguments, and source code are NEVER
  parsed into strings or persisted.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from ..core.agent_log_common import MtimeDirCache, default_agent_log_roots
from ..core.agent_log_common import is_unsafe_path as _is_unsafe_path
from ..core.orca_discovery import OrcaDiscoveryCache, OrcaSessionIndex
from .extra_watchers import ExtraAgentWatchers, create_extra_watchers
from .log_parsers import (
    _LogTailState,
    _SessionLineage,
    cap_recent_dict,
    merge_incremental_tail_state,
    merge_recent_dict,
    parse_antigravity_head_meta,
    parse_antigravity_tail,
    parse_codex_head_meta,
)
from .log_parsers import classify_antigravity_tail as _classify_antigravity_tail
from .log_parsers import classify_claude_tail as _classify_claude_tail
from .log_parsers import classify_codex_tail as _classify_codex_tail
from .log_scanner import (  # noqa: F401
    AntigravityDirCache,
    _aligned_tail_offset,
    _decode_jsonl_bytes,
    _read_head_dicts,
    _read_raw_tail_bytes,
    _read_tail_dicts,
    _tail_newline_offset,
    clear_log_scanner_caches,
    codex_date_prefixes,
    iter_recent_jsonl,
    read_head_dicts_checked,
    read_tail_incremental_bytes,
)
from .models import AgentPreferences, AgentSession, agent_display_label, sanitize_detail, sanitize_id
from .notifications import id_matches
from .orca_watcher import OrcaActivityWatcher, create_orca_watcher


def _same_inode(st: os.stat_result, c_dev: int, c_ino: int) -> bool:
    return (st.st_dev, st.st_ino) == (c_dev, c_ino) or (st.st_dev == 0 and st.st_ino == 0) or (c_dev == 0 and c_ino == 0)


class AgentLogWatcher:
    """Zero-config passive watcher for local Claude Code, Codex, and Antigravity logs."""

    MAX_LOOKBACK_SECONDS = 180.0
    TAIL_READ_BYTES = 65536

    CLAUDE_RUNNING_TTL = 90.0
    CLAUDE_TOOL_TTL = 120.0
    CLAUDE_COMPLETED_TTL = 12.0

    CODEX_RUNNING_TTL = 90.0
    CODEX_TOOL_TTL = 120.0
    CODEX_MESSAGE_TTL = 15.0
    CODEX_COMPLETED_TTL = 12.0

    ANTIGRAVITY_RUNNING_TTL = 90.0
    ANTIGRAVITY_TOOL_TTL = 120.0
    ANTIGRAVITY_COMPLETED_TTL = 15.0

    def __init__(
        self,
        *,
        claude_root: Path | None = None,
        codex_root: Path | None = None,
        antigravity_root: Path | None = None,
        dir_cache: MtimeDirCache | None = None,
        orca_discovery: OrcaDiscoveryCache | None = None,
        mimocode_db_paths: tuple[Path, ...] | None = None,
        opencode_db_paths: tuple[Path, ...] | None = None,
        hermes_db_paths: tuple[Path, ...] | None = None,
        trae_db_paths: tuple[Path, ...] | None = None,
        qoder_log_roots: tuple[Path, ...] | None = None,
        openclaw_roots: tuple[Path, ...] | None = None,
    ) -> None:
        default_claude, default_codex, default_antigravity = default_agent_log_roots()
        self.claude_root = claude_root if claude_root is not None else default_claude
        self.codex_root = codex_root if codex_root is not None else default_codex
        self.antigravity_root = antigravity_root if antigravity_root is not None else default_antigravity
        all_default_roots = (
            claude_root is None
            and codex_root is None
            and antigravity_root is None
            and mimocode_db_paths is None
            and opencode_db_paths is None
            and hermes_db_paths is None
            and trae_db_paths is None
            and qoder_log_roots is None
            and openclaw_roots is None
        )
        self._orca_watcher: OrcaActivityWatcher = create_orca_watcher(
            all_default_roots=all_default_roots,
            orca_discovery=orca_discovery,
            mimocode_db_paths=mimocode_db_paths,
            opencode_db_paths=opencode_db_paths,
        )
        self._extra_watchers: ExtraAgentWatchers = create_extra_watchers(
            all_default_roots=all_default_roots,
            dir_cache=dir_cache,
            hermes_db_paths=hermes_db_paths,
            trae_db_paths=trae_db_paths,
            qoder_log_roots=qoder_log_roots,
            openclaw_roots=openclaw_roots,
        )
        self._dir_cache = dir_cache
        self._cache: dict[Path, tuple[int, int, int, int, _LogTailState | None]] = {}
        self._head_cache: dict[Path, tuple[int, int, int, int, _SessionLineage]] = {}
        self._meta_cache: dict[Path, tuple[int, int, str]] = {}
        self._agy_dir_caches: dict[Path, AntigravityDirCache] = {}
        self._agy_invoke_cache: dict[
            Path,
            tuple[int, int, int, int, _LogTailState | None, tuple[tuple[int, str], ...], dict[str, str], dict[str, int]],
        ] = {}
        self._agy_subagent_links: dict[str, tuple[str, str]] = {}
        self._agy_link_seen_at: dict[str, datetime] = {}
        self._started_at: dict[str, datetime] = {}
        self._started_at_by_conv: dict[str, datetime] = {}

    def _read_claude_subagent_type(self, jsonl_path: Path) -> str:
        meta_path = jsonl_path.with_name(f"{jsonl_path.stem}.meta.json")
        if _is_unsafe_path(meta_path):
            return ""
        try:
            st = meta_path.stat()
        except OSError:
            return ""
        if st.st_size <= 0 or st.st_size > 4096:
            return ""
        cached = self._meta_cache.get(meta_path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
        sub_type = ""
        try:
            doc = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                raw_type = doc.get("agentType") or doc.get("agent_type") or ""
                sub_type = sanitize_detail(raw_type, max_length=28)
        except (OSError, UnicodeError, ValueError):
            sub_type = ""
        self._meta_cache[meta_path] = (st.st_mtime_ns, st.st_size, sub_type)
        return sub_type

    def _resolve_claude_lineage(self, path: Path, state: _LogTailState | None) -> _SessionLineage:
        in_subagents_dir = path.parent.name == "subagents"
        is_sub = in_subagents_dir or bool(state and state.is_subagent)
        if not is_sub:
            return _SessionLineage(is_subagent=False)
        parent_sid = (
            path.parent.parent.name
            if in_subagents_dir and path.parent.parent.name
            else (state.parent_session_id if state else None)
        )
        sub_id = (
            (state.subagent_id if state and state.subagent_id else None)
            or (path.stem.removeprefix("agent-") or path.stem)
        )
        sub_type = self._read_claude_subagent_type(path)
        return _SessionLineage(
            is_subagent=True,
            parent_session_id=sanitize_id(parent_sid or "", max_length=64) or None,
            subagent_id=sanitize_id(sub_id, max_length=64) or None,
            subagent_type=sub_type,
        )

    def _get_cached_head_lineage(
        self,
        path: Path,
        st: os.stat_result,
        parser: Callable[[list[dict[str, Any]]], _SessionLineage],
        *,
        head_bytes: int = 8192,
    ) -> _SessionLineage:
        cached = self._head_cache.get(path)
        if cached is not None:
            c_dev, c_ino, c_mtime_ns, c_size, c_lineage = cached
            if _same_inode(st, c_dev, c_ino):
                if st.st_size == c_size and st.st_mtime_ns == c_mtime_ns:
                    return c_lineage
                has_meta = (
                    c_lineage.canonical_session_id is not None
                    or c_lineage.has_explicit_user
                    or c_lineage.explicit_parent
                )
                if st.st_size > c_size and not (st.st_ino == 0 and c_ino == 0 and st.st_mtime_ns < c_mtime_ns):
                    if has_meta or c_size >= 262144:
                        self._head_cache[path] = (st.st_dev or c_dev, st.st_ino or c_ino, st.st_mtime_ns, st.st_size, c_lineage)
                        return c_lineage
        records, _bytes_read, had_error = read_head_dicts_checked(path, head_bytes)
        lineage = parser(records)
        has_meta = (
            lineage.canonical_session_id is not None
            or lineage.has_explicit_user
            or lineage.explicit_parent
        )
        if not had_error or has_meta:
            self._head_cache[path] = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, lineage)
        return lineage

    def _read_codex_head_meta(self, path: Path, st: os.stat_result) -> _SessionLineage:
        return self._get_cached_head_lineage(
            path, st, lambda records: parse_codex_head_meta(records, path.stem), head_bytes=8192
        )

    def _read_antigravity_head_meta(self, path: Path, st: os.stat_result, conv_id: str) -> _SessionLineage:
        return self._get_cached_head_lineage(
            path, st, lambda records: parse_antigravity_head_meta(records, conv_id), head_bytes=32768
        )

    def _read_antigravity_tail_cached(
        self, path: Path, st: os.stat_result
    ) -> tuple[_LogTailState | None, tuple[tuple[int, str], ...], dict[str, str], dict[str, int]]:
        cached = self._agy_invoke_cache.get(path)
        same_inode = cached is not None and _same_inode(st, cached[0], cached[1])
        if same_inode:
            assert cached is not None
            _c_dev, _c_ino, c_mtime_ns, c_offset, c_state, c_inv, c_links, c_mentioned = cached
            keep_dev, keep_ino = (st.st_dev or _c_dev), (st.st_ino or _c_ino)
            if c_mtime_ns == st.st_mtime_ns and c_offset == st.st_size:
                return c_state, c_inv, c_links, c_mentioned
            if st.st_size > c_offset and st.st_mtime_ns >= c_mtime_ns and (st.st_size - c_offset) < self.TAIL_READ_BYTES:
                chunk, new_offset = read_tail_incremental_bytes(path, c_offset, self.TAIL_READ_BYTES)
                if chunk:
                    records, new_inv, new_links, new_mentioned = parse_antigravity_tail(
                        chunk, skip_first_partial=False, base_offset=c_offset
                    )
                    final_state = merge_incremental_tail_state(c_state, _classify_antigravity_tail(records))
                    merged_inv = (c_inv + new_inv)[-64:]
                    merged_links = merge_recent_dict(c_links, new_links, 256)
                    merged_mentioned = merge_recent_dict(c_mentioned, new_mentioned, 256)
                    self._agy_invoke_cache[path] = (
                        keep_dev, keep_ino, st.st_mtime_ns, new_offset,
                        final_state, merged_inv, merged_links, merged_mentioned,
                    )
                    return final_state, merged_inv, merged_links, merged_mentioned
                self._agy_invoke_cache[path] = (
                    keep_dev, keep_ino, st.st_mtime_ns, c_offset, c_state, c_inv, c_links, c_mentioned
                )
                return c_state, c_inv, c_links, c_mentioned
        raw_tail, actual_size = _read_raw_tail_bytes(path, self.TAIL_READ_BYTES)
        records, inv_tuple, explicit_links, mentioned_convs = parse_antigravity_tail(
            raw_tail, skip_first_partial=actual_size > self.TAIL_READ_BYTES, base_offset=max(0, actual_size - len(raw_tail)),
        )
        state = _classify_antigravity_tail(records)
        if state is None and actual_size > self.TAIL_READ_BYTES:
            raw_tail, actual_size = _read_raw_tail_bytes(path, self.TAIL_READ_BYTES * 8)
            records, inv_tuple, explicit_links, mentioned_convs = parse_antigravity_tail(
                raw_tail, skip_first_partial=actual_size > self.TAIL_READ_BYTES * 8, base_offset=max(0, actual_size - len(raw_tail)),
            )
            state = _classify_antigravity_tail(records)
        if state is None and same_inode and cached is not None and cached[4] is not None:
            state = cached[4]
        explicit_links = cap_recent_dict(explicit_links, 256)
        mentioned_convs = cap_recent_dict(mentioned_convs, 256)
        self._agy_invoke_cache[path] = (
            st.st_dev, st.st_ino, st.st_mtime_ns, _aligned_tail_offset(actual_size, raw_tail),
            state, inv_tuple, explicit_links, mentioned_convs,
        )
        return state, inv_tuple, explicit_links, mentioned_convs

    def _read_cached(
        self,
        path: Path,
        st: os.stat_result,
        classifier: Callable[[list[dict[str, Any]]], _LogTailState | None],
    ) -> _LogTailState | None:
        cached = self._cache.get(path)
        same_inode = cached is not None and _same_inode(st, cached[0], cached[1])
        if same_inode:
            assert cached is not None
            _c_dev, _c_ino, c_mtime_ns, c_offset, c_state = cached
            keep_dev, keep_ino = (st.st_dev or _c_dev), (st.st_ino or _c_ino)
            if c_mtime_ns == st.st_mtime_ns and c_offset == st.st_size:
                return c_state
            if st.st_size > c_offset and st.st_mtime_ns >= c_mtime_ns and (st.st_size - c_offset) < self.TAIL_READ_BYTES:
                chunk, new_offset = read_tail_incremental_bytes(path, c_offset, self.TAIL_READ_BYTES)
                if chunk:
                    records = _decode_jsonl_bytes(chunk, skip_first_partial=False)
                    new_state = classifier(records) if records else None
                    final_state = merge_incremental_tail_state(c_state, new_state)
                    self._cache[path] = (keep_dev, keep_ino, st.st_mtime_ns, new_offset, final_state)
                    return final_state
                self._cache[path] = (keep_dev, keep_ino, st.st_mtime_ns, c_offset, c_state)
                return c_state
        records = _read_tail_dicts(path, self.TAIL_READ_BYTES, fallback_header=False)
        state = classifier(records)
        read_limit = self.TAIL_READ_BYTES
        if state is None and st.st_size > self.TAIL_READ_BYTES:
            read_limit = self.TAIL_READ_BYTES * 8
            records = _read_tail_dicts(path, read_limit, fallback_header=True)
            state = classifier(records)
        if state is None and same_inode and cached is not None and cached[4] is not None:
            state = cached[4]
        self._cache[path] = (
            st.st_dev, st.st_ino, st.st_mtime_ns, _tail_newline_offset(path, st.st_size, read_limit), state
        )
        return state

    def _iter_recent_jsonl(self, root: Path, now_utc: datetime, *, allowed_date_prefixes: tuple[str, ...] | None = None) -> list[tuple[Path, os.stat_result, float]]:
        return iter_recent_jsonl(
            root,
            now_utc,
            self.MAX_LOOKBACK_SECONDS,
            allowed_date_prefixes=allowed_date_prefixes,
            dir_cache=self._dir_cache,
        )

    def _iter_recent_antigravity(
        self,
        now_utc: datetime,
        agy_roots: tuple[Path, ...] | None = None,
    ) -> list[tuple[str, Path, os.stat_result, float, bool]]:
        roots = agy_roots or (self.antigravity_root,)
        entries: list[tuple[str, Path, os.stat_result, float, bool]] = []
        for idx, root in enumerate(roots):
            cache = self._agy_dir_caches.setdefault(root, AntigravityDirCache())
            for conv_id, path, st, age in cache.iter_recent(root, now_utc, self.MAX_LOOKBACK_SECONDS):
                entries.append((conv_id, path, st, age, idx > 0))
        return entries

    def _emit_from_state(
        self,
        *,
        agent_id: str,
        session_id: str,
        state: _LogTailState | None,
        st: os.stat_result,
        age: float,
        running_ttl: float,
        tool_ttl: float,
        completed_ttl: float,
        message_ttl: float = 0.0,
        active_keys: set[str],
        lineage: _SessionLineage | None = None,
    ) -> AgentSession | None:
        if state is None:
            return None
        if state.kind == "completed":
            if age > completed_ttl:
                return None
            phase = "completed"
        elif state.kind == "tool":
            if age > tool_ttl:
                return None
            phase = "running"
        elif state.kind == "message":
            if age > message_ttl:
                return None
            phase = "running"
        else:
            if age > running_ttl:
                return None
            phase = "running"

        mtime_utc = datetime.fromtimestamp(st.st_mtime_ns / 1_000_000_000.0, tz=UTC)
        is_sub = bool(lineage and lineage.is_subagent)
        parent_sid = lineage.parent_session_id if lineage else None
        sub_id = (lineage.subagent_id or session_id) if is_sub and lineage else None
        sub_type = lineage.subagent_type if is_sub and lineage else ""
        clean_sid = sanitize_id(session_id, max_length=64) or session_id
        if is_sub:
            p_part = sanitize_id(parent_sid or "orphan", max_length=64) or "orphan"
            s_part = sanitize_id(sub_id or clean_sid, max_length=64) or clean_sid
            session_key = f"log:{agent_id}:{p_part}:sub:{s_part}"
        else:
            session_key = f"log:{agent_id}:{clean_sid}"

        if phase == "running":
            active_keys.add(session_key)
            state_started = state.started_at
            has_valid_start = state_started is not None and (
                (mtime_utc - timedelta(hours=2)) <= state_started <= (mtime_utc + timedelta(seconds=5))
            )
            candidate_start = state_started if state_started is not None and has_valid_start else mtime_utc
            if agent_id == "antigravity" and session_id in self._started_at_by_conv:
                conv_start = self._started_at_by_conv[session_id]
                if not has_valid_start or conv_start > candidate_start:
                    candidate_start = conv_start
            existing_start = self._started_at.get(session_key)
            if existing_start is None or (
                state.has_turn_boundary and has_valid_start and candidate_start > existing_start
            ):
                self._started_at[session_key] = candidate_start
            started_at: datetime | None = self._started_at[session_key]
            if agent_id == "antigravity":
                self._started_at_by_conv[session_id] = cast(datetime, started_at)
        else:
            started_at = self._started_at.pop(session_key) if session_key in self._started_at else None
            if agent_id == "antigravity":
                conv_start_removed = self._started_at_by_conv.pop(session_id) if session_id in self._started_at_by_conv else None
                if started_at is None:
                    started_at = conv_start_removed

        return AgentSession(
            agent_id=agent_id,
            label=agent_display_label(agent_id),
            phase=phase,
            source="session_log",
            session_key=session_key,
            detail=state.detail,
            started_at=started_at,
            updated_at=mtime_utc,
            pid=None,
            is_subagent=is_sub,
            parent_session_id=parent_sid,
            subagent_id=sub_id,
            subagent_type=sub_type,
        )

    @staticmethod
    def _has_active_subagent_for(
        sessions: list[AgentSession],
        agent_id: str,
        conv_id: str,
    ) -> bool:
        if not conv_id:
            return False
        for s in sessions:
            if not s.is_subagent or s.agent_id != agent_id or s.phase not in ("running", "waiting_approval"):
                continue
            psid = (s.parent_session_id or "").strip()
            if not psid:
                continue
            if id_matches(psid, conv_id):
                return True
        return False

    @staticmethod
    def _emit_waiting_parent(*, agent_id: str, session_id: str, st: os.stat_result) -> AgentSession:
        clean_sid = sanitize_id(session_id, max_length=64) or session_id
        mtime_utc = datetime.fromtimestamp(st.st_mtime_ns / 1_000_000_000.0, tz=UTC)
        return AgentSession(
            agent_id=agent_id, label=agent_display_label(agent_id), phase="idle",
            source="session_log", session_key=f"log:{agent_id}:{clean_sid}",
            detail="等待中", started_at=None, updated_at=mtime_utc, pid=None, is_subagent=False,
        )

    def _append_waiting_parents(
        self,
        sessions: list[AgentSession],
        expired_parents: list[tuple[str, os.stat_result, Path, bool]],
        agent_id: str,
        orca_index: OrcaSessionIndex | None,
    ) -> None:
        for sid, st, p_path, force_orca in expired_parents:
            if self._has_active_subagent_for(sessions, agent_id, sid):
                parent = self._emit_waiting_parent(agent_id=agent_id, session_id=sid, st=st)
                sessions.append(
                    self._orca_watcher.enrich_session(parent, orca_index, force_orca=force_orca, source_path=p_path)
                )

    def _poll_claude(
        self,
        now_utc: datetime,
        active_keys: set[str],
        seen_paths: set[Path],
        seen_meta_paths: set[Path],
        claude_roots: tuple[Path, ...] | None = None,
        orca_index: OrcaSessionIndex | None = None,
    ) -> list[AgentSession]:
        sessions: list[AgentSession] = []
        expired_parents: list[tuple[str, os.stat_result, Path, bool]] = []
        for idx, root in enumerate(claude_roots or (self.claude_root,)):
            root_orca = idx > 0
            for path, st, age in self._iter_recent_jsonl(root, now_utc):
                seen_paths.add(path)
                state = self._read_cached(path, st, _classify_claude_tail)
                lineage = self._resolve_claude_lineage(path, state)
                if lineage.is_subagent:
                    seen_meta_paths.add(path.with_name(f"{path.stem}.meta.json"))
                sess = self._emit_from_state(
                    agent_id="claude_code", session_id=path.stem, state=state, st=st, age=age,
                    running_ttl=self.CLAUDE_RUNNING_TTL, tool_ttl=self.CLAUDE_TOOL_TTL,
                    completed_ttl=self.CLAUDE_COMPLETED_TTL, active_keys=active_keys, lineage=lineage,
                )
                if sess is not None:
                    sessions.append(
                        self._orca_watcher.enrich_session(sess, orca_index, force_orca=root_orca, source_path=path)
                    )
                elif not lineage.is_subagent and state is not None:
                    expired_parents.append((path.stem, st, path, root_orca))
        self._append_waiting_parents(sessions, expired_parents, "claude_code", orca_index)
        return sessions

    def _poll_codex(
        self,
        now_utc: datetime,
        active_keys: set[str],
        seen_paths: set[Path],
        codex_roots: tuple[Path, ...] | None = None,
        orca_index: OrcaSessionIndex | None = None,
    ) -> list[AgentSession]:
        sessions: list[AgentSession] = []
        expired_parents: list[tuple[str, os.stat_result, Path, bool]] = []
        prefixes = codex_date_prefixes(now_utc)
        for idx, root in enumerate(codex_roots or (self.codex_root,)):
            root_orca = idx > 0
            for path, st, age in self._iter_recent_jsonl(root, now_utc, allowed_date_prefixes=prefixes):
                seen_paths.add(path)
                state = self._read_cached(path, st, _classify_codex_tail)
                lineage = self._read_codex_head_meta(path, st)
                sid = lineage.canonical_session_id or path.stem
                sess = self._emit_from_state(
                    agent_id="codex", session_id=sid, state=state, st=st, age=age,
                    running_ttl=self.CODEX_RUNNING_TTL, tool_ttl=self.CODEX_TOOL_TTL,
                    completed_ttl=self.CODEX_COMPLETED_TTL, message_ttl=self.CODEX_MESSAGE_TTL,
                    active_keys=active_keys, lineage=lineage,
                )
                if sess is not None:
                    sessions.append(
                        self._orca_watcher.enrich_session(sess, orca_index, force_orca=root_orca, source_path=path)
                    )
                elif not lineage.is_subagent and state is not None:
                    expired_parents.append((sid, st, path, root_orca))
        self._append_waiting_parents(sessions, expired_parents, "codex", orca_index)
        return sessions

    def _poll_antigravity(
        self,
        now_utc: datetime,
        active_keys: set[str],
        seen_paths: set[Path],
        active_conv_ids: set[str],
        seen_agy_convs: set[str],
        agy_roots: tuple[Path, ...] | None = None,
        orca_index: OrcaSessionIndex | None = None,
    ) -> list[AgentSession]:
        agy_entries = self._iter_recent_antigravity(now_utc, agy_roots)
        agy_items: list[tuple[Any, ...]] = []
        for conv_id, path, st, age, root_orca in agy_entries:
            seen_paths.add(path)
            seen_agy_convs.add(conv_id)
            state, invocations, explicit_links, mentioned_convs = self._read_antigravity_tail_cached(path, st)
            lineage = self._read_antigravity_head_meta(path, st, conv_id)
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
                prev_link = self._agy_subagent_links.get(sub_conv)
                merged_role = role_hint or (prev_link[1] if prev_link and prev_link[0] == p_conv else "")
                sub_links[sub_conv] = (p_conv, merged_role)
                self._agy_subagent_links[sub_conv] = (p_conv, merged_role)
                self._agy_link_seen_at[sub_conv] = now_utc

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
                    prev_link = self._agy_subagent_links.get(cand_conv)
                    merged_role = role_hint or (prev_link[1] if prev_link and prev_link[0] == p_conv else "")
                    sub_links[cand_conv] = (p_conv, merged_role)
                    self._agy_subagent_links[cand_conv] = (p_conv, merged_role)
                    self._agy_link_seen_at[cand_conv] = now_utc

        sessions: list[AgentSession] = []
        expired_parents: list[tuple[str, os.stat_result, Path, bool]] = []
        for conv_id, _path, st, age, state, lineage, _inv, _exp, _mentions, root_orca in agy_items:
            if lineage.has_explicit_user:
                self._agy_subagent_links.pop(conv_id, None)
                self._agy_link_seen_at.pop(conv_id, None)
                link = None
            else:
                link = sub_links.get(conv_id) or self._agy_subagent_links.get(conv_id)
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
                        self._agy_subagent_links[conv_id] = (lineage.parent_session_id, role_hint)
                        self._agy_link_seen_at[conv_id] = now_utc
                        lineage = _SessionLineage(
                            is_subagent=True,
                            parent_session_id=lineage.parent_session_id,
                            subagent_id=lineage.subagent_id or conv_id,
                            subagent_type=role_hint,
                        )
            sess = self._emit_from_state(
                agent_id="antigravity", session_id=conv_id, state=state, st=st, age=age,
                running_ttl=self.ANTIGRAVITY_RUNNING_TTL, tool_ttl=self.ANTIGRAVITY_TOOL_TTL,
                completed_ttl=self.ANTIGRAVITY_COMPLETED_TTL, active_keys=active_keys, lineage=lineage,
            )
            if sess is not None:
                if sess.phase == "running":
                    active_conv_ids.add(conv_id)
                sessions.append(
                    self._orca_watcher.enrich_session(sess, orca_index, force_orca=root_orca, source_path=_path)
                )
            elif not lineage.is_subagent and state is not None:
                expired_parents.append((conv_id, st, _path, root_orca))
        self._append_waiting_parents(sessions, expired_parents, "antigravity", orca_index)
        return sessions

    def _prune_caches(
        self,
        now_utc: datetime,
        active_keys: set[str],
        seen_paths: set[Path],
        seen_meta_paths: set[Path],
        active_conv_ids: set[str],
        seen_agy_convs: set[str],
    ) -> None:
        for stale_key in list(self._started_at):
            if stale_key not in active_keys:
                del self._started_at[stale_key]
        for stale_conv in list(self._started_at_by_conv):
            if stale_conv not in active_conv_ids:
                del self._started_at_by_conv[stale_conv]
        for stale_sub, (parent_conv, _role) in list(self._agy_subagent_links.items()):
            seen_at = self._agy_link_seen_at.get(stale_sub)
            expired_link = (
                seen_at is not None
                and (now_utc - seen_at).total_seconds() > self.MAX_LOOKBACK_SECONDS
            )
            if stale_sub not in seen_agy_convs and (parent_conv not in seen_agy_convs or expired_link):
                del self._agy_subagent_links[stale_sub]
                self._agy_link_seen_at.pop(stale_sub, None)
        for cache in (self._cache, self._head_cache, self._agy_invoke_cache):
            for cached_path in list(cache):
                if cached_path not in seen_paths:
                    del cache[cached_path]
        for cached_meta in list(self._meta_cache):
            if cached_meta not in seen_meta_paths:
                del self._meta_cache[cached_meta]

    def poll(self, prefs: AgentPreferences, now: datetime) -> list[AgentSession]:
        if not prefs.enabled:
            self._cache.clear()
            self._head_cache.clear()
            self._meta_cache.clear()
            self._agy_dir_caches.clear()
            self._agy_invoke_cache.clear()
            self._agy_subagent_links.clear()
            self._agy_link_seen_at.clear()
            self._started_at.clear()
            self._started_at_by_conv.clear()
            self._orca_watcher.clear()
            self._extra_watchers.clear()
            clear_log_scanner_caches()
            return []

        now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
        enabled = set(prefs.enabled_agents)
        orca_roots, orca_index = self._orca_watcher.get_index_and_roots(prefs)
        claude_roots, codex_roots, agy_roots = self._orca_watcher.extra_roots(
            prefs, self.claude_root, self.codex_root, self.antigravity_root
        )
        for stale_root in list(self._agy_dir_caches):
            if stale_root not in agy_roots:
                del self._agy_dir_caches[stale_root]

        sessions: list[AgentSession] = []
        active_keys: set[str] = set()
        seen_paths: set[Path] = set()
        seen_meta_paths: set[Path] = set()
        active_conv_ids: set[str] = set()
        seen_agy_convs: set[str] = set()

        if "claude_code" in enabled:
            sessions.extend(self._poll_claude(now_utc, active_keys, seen_paths, seen_meta_paths, claude_roots, orca_index))
        if "codex" in enabled:
            sessions.extend(self._poll_codex(now_utc, active_keys, seen_paths, codex_roots, orca_index))
        if "antigravity" in enabled:
            sessions.extend(self._poll_antigravity(now_utc, active_keys, seen_paths, active_conv_ids, seen_agy_convs, agy_roots, orca_index))

        sessions.extend(self._orca_watcher.poll_orca_sessions(prefs, now_utc))
        sessions.extend(self._orca_watcher.poll_sqlite_sessions(prefs, now_utc, orca_index))
        sessions.extend(
            self._extra_watchers.poll(
                prefs,
                now_utc,
                orca_roots=orca_roots,
                orca_index=orca_index,
                enrich=self._orca_watcher.enrich_session,
            )
        )
        self._prune_caches(now_utc, active_keys, seen_paths, seen_meta_paths, active_conv_ids, seen_agy_convs)
        return sessions
