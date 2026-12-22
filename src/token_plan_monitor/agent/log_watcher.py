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

from ..core.agent_log_common import MtimeDirCache, default_agent_log_roots, same_inode
from ..core.agent_log_common import is_unsafe_path as _is_unsafe_path
from ..core.orca_discovery import OrcaDiscoveryCache, OrcaSessionIndex
from ..core.orca_orchestration import OrcaOrchestrationSnapshot
from .antigravity_watcher import (
    _poll_antigravity as _poll_antigravity_impl,
)
from .antigravity_watcher import (
    _read_antigravity_tail_cached as _read_antigravity_tail_cached_impl,
)
from .extra_watchers import ExtraAgentWatchers, create_extra_watchers
from .log_parsers import (
    _LogTailState,
    _SessionLineage,
    merge_incremental_tail_state,
    parse_antigravity_head_meta,
    parse_codex_head_meta,
)
from .log_parsers import classify_claude_tail as _classify_claude_tail
from .log_parsers import classify_codex_tail as _classify_codex_tail
from .log_scanner import (  # noqa: F401
    AntigravityDirCache,
    LogScannerState,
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


class AgentLogWatcher:
    """Zero-config passive watcher for local Claude Code, Codex, and Antigravity logs."""

    MAX_LOOKBACK_SECONDS = 180.0
    PARENT_SUBAGENT_GRACE_SECONDS = 30.0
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
        scanner_state: LogScannerState | None = None,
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
        self._scanner_state: LogScannerState = (
            scanner_state if scanner_state is not None else LogScannerState(dir_cache=dir_cache)
        )
        self._extra_watchers: ExtraAgentWatchers = create_extra_watchers(
            all_default_roots=all_default_roots,
            dir_cache=dir_cache,
            scanner_state=self._scanner_state,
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
        self._parent_subagent_last_active: dict[tuple[str, str], datetime] = {}
        self._known_parent_paths: dict[tuple[str, str], tuple[Path, bool]] = {}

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
            if same_inode(st, c_dev, c_ino):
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
        records, _bytes_read, had_error = read_head_dicts_checked(
            path, head_bytes, state=self._scanner_state
        )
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
        return _read_antigravity_tail_cached_impl(
            self, path, st, read_raw_tail_bytes=_read_raw_tail_bytes
        )

    def _read_cached(
        self,
        path: Path,
        st: os.stat_result,
        classifier: Callable[[list[dict[str, Any]]], _LogTailState | None],
    ) -> _LogTailState | None:
        cached = self._cache.get(path)
        is_same_inode = cached is not None and same_inode(st, cached[0], cached[1])
        if is_same_inode:
            assert cached is not None
            _c_dev, _c_ino, c_mtime_ns, c_offset, c_state = cached
            keep_dev, keep_ino = (st.st_dev or _c_dev), (st.st_ino or _c_ino)
            if c_mtime_ns == st.st_mtime_ns and c_offset == st.st_size:
                return c_state
            if st.st_size > c_offset and st.st_mtime_ns >= c_mtime_ns and (st.st_size - c_offset) < self.TAIL_READ_BYTES:
                chunk, new_offset = read_tail_incremental_bytes(
                    path, c_offset, self.TAIL_READ_BYTES, state=self._scanner_state
                )
                if chunk:
                    records = _decode_jsonl_bytes(
                        chunk, skip_first_partial=False, state=self._scanner_state
                    )
                    new_state = classifier(records) if records else None
                    final_state = merge_incremental_tail_state(c_state, new_state)
                    self._cache[path] = (keep_dev, keep_ino, st.st_mtime_ns, new_offset, final_state)
                    return final_state
                self._cache[path] = (keep_dev, keep_ino, st.st_mtime_ns, c_offset, c_state)
                return c_state
        records = _read_tail_dicts(
            path, self.TAIL_READ_BYTES, fallback_header=False, state=self._scanner_state
        )
        state = classifier(records)
        read_limit = self.TAIL_READ_BYTES
        if state is None and st.st_size > self.TAIL_READ_BYTES:
            read_limit = self.TAIL_READ_BYTES * 8
            records = _read_tail_dicts(
                path, read_limit, fallback_header=True, state=self._scanner_state
            )
            state = classifier(records)
        if state is None and is_same_inode and cached is not None and cached[4] is not None:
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
            state=self._scanner_state,
        )

    def _iter_recent_antigravity(
        self,
        now_utc: datetime,
        agy_roots: tuple[Path, ...] | None = None,
    ) -> list[tuple[str, Path, os.stat_result, float, bool]]:
        roots = agy_roots or (self.antigravity_root,)
        entries: list[tuple[str, Path, os.stat_result, float, bool]] = []
        for idx, root in enumerate(roots):
            cache = self._agy_dir_caches.setdefault(
                root, AntigravityDirCache(state=self._scanner_state)
            )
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
    def _emit_waiting_parent(
        *,
        agent_id: str,
        session_id: str,
        st: os.stat_result | None = None,
        fallback_now: datetime | None = None,
    ) -> AgentSession:
        clean_sid = sanitize_id(session_id, max_length=64) or session_id
        mtime_utc = (
            datetime.fromtimestamp(st.st_mtime_ns / 1_000_000_000.0, tz=UTC)
            if st is not None
            else (fallback_now or datetime.now(UTC))
        )
        return AgentSession(
            agent_id=agent_id, label=agent_display_label(agent_id), phase="waiting",
            source="session_log", session_key=f"log:{agent_id}:{clean_sid}",
            detail="等待子任务", started_at=None, updated_at=mtime_utc, pid=None, is_subagent=False,
        )

    def _append_waiting_parents(
        self,
        sessions: list[AgentSession],
        expired_parents: list[tuple[str, os.stat_result, Path, bool]],
        agent_id: str,
        orca_index: OrcaSessionIndex | None,
        *,
        now_utc: datetime | None = None,
        agy_roots: tuple[Path, ...] = (),
        orchestration: OrcaOrchestrationSnapshot | None = None,
    ) -> None:
        now_ref = now_utc or datetime.now(UTC)
        active_parent_ids: set[str] = set()
        for s in sessions:
            if s.is_subagent and s.agent_id == agent_id and s.phase in ("running", "waiting_approval") and s.parent_session_id and not s.parent_orca_session_id:
                psid = s.parent_session_id.strip()
                if psid:
                    active_parent_ids.add(psid)
                    self._parent_subagent_last_active[(agent_id, psid)] = now_ref

        grace_parent_ids: set[str] = set()
        for (aid, psid), last_seen in list(self._parent_subagent_last_active.items()):
            if aid != agent_id:
                continue
            age_g = (now_ref - last_seen).total_seconds()
            if psid not in active_parent_ids and (age_g < 0.0 or age_g > self.PARENT_SUBAGENT_GRACE_SECONDS):
                del self._parent_subagent_last_active[(aid, psid)]
            else:
                grace_parent_ids.add(psid)

        needed_parents = active_parent_ids | grace_parent_ids
        if not needed_parents:
            return

        present_mains = {s.session_key.rsplit(":", 1)[-1] for s in sessions if not s.is_subagent and s.agent_id == agent_id}
        expired_by_sid = {sid: (st, p_path, force_orca) for sid, st, p_path, force_orca in expired_parents}

        for sid, (st, p_path, force_orca) in expired_by_sid.items():
            self._known_parent_paths[(agent_id, sid)] = (p_path, force_orca)
            if sid in present_mains or not any(id_matches(psid, sid) for psid in needed_parents):
                continue
            parent = self._emit_waiting_parent(agent_id=agent_id, session_id=sid, st=st, fallback_now=now_ref)
            sessions.append(self._orca_watcher.enrich_session(
                parent, orca_index, force_orca=force_orca, source_path=p_path, orchestration=orchestration,
            ))
            present_mains.add(sid)

        for psid in sorted(needed_parents):
            if any(id_matches(m, psid) for m in present_mains):
                continue
            known = self._known_parent_paths.get((agent_id, psid))
            parent_path: Path | None = known[0] if known is not None else None
            force_orca = known[1] if known is not None else False
            if parent_path is None and agent_id == "antigravity":
                for idx, root in enumerate(agy_roots):
                    cand = root / psid / ".system_generated" / "logs" / "transcript.jsonl"
                    if not _is_unsafe_path(cand) and cand.is_file():
                        parent_path, force_orca = cand, idx > 0
                        self._known_parent_paths[(agent_id, psid)] = (parent_path, force_orca)
                        break
            st_res: os.stat_result | None = None
            if parent_path is not None and not _is_unsafe_path(parent_path):
                try:
                    st_res = parent_path.stat()
                except OSError:
                    pass
            parent = self._emit_waiting_parent(agent_id=agent_id, session_id=psid, st=st_res, fallback_now=now_ref)
            sessions.append(self._orca_watcher.enrich_session(
                parent, orca_index, force_orca=force_orca, source_path=parent_path, orchestration=orchestration,
            ))
            present_mains.add(psid)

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
                    if lineage.parent_session_id and path.parent.name == "subagents":
                        parent_jsonl = path.parent.parent.with_suffix(".jsonl")
                        if not _is_unsafe_path(parent_jsonl) and parent_jsonl.is_file():
                            self._known_parent_paths[("claude_code", lineage.parent_session_id)] = (parent_jsonl, root_orca)
                else:
                    self._known_parent_paths[("claude_code", path.stem)] = (path, root_orca)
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
        self._append_waiting_parents(sessions, expired_parents, "claude_code", orca_index, now_utc=now_utc)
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
                if not lineage.is_subagent:
                    self._known_parent_paths[("codex", sid)] = (path, root_orca)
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
        self._append_waiting_parents(sessions, expired_parents, "codex", orca_index, now_utc=now_utc)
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
        orchestration: OrcaOrchestrationSnapshot | None = None,
    ) -> list[AgentSession]:
        return _poll_antigravity_impl(
            self, now_utc, active_keys, seen_paths, active_conv_ids, seen_agy_convs,
            agy_roots, orca_index, orchestration,
        )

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

    def poll(
        self,
        prefs: AgentPreferences,
        now: datetime,
        *,
        alive_pids: set[int] | None = None,
    ) -> list[AgentSession]:
        if not prefs.enabled:
            for d in (
                self._cache, self._head_cache, self._meta_cache, self._agy_dir_caches,
                self._agy_invoke_cache, self._agy_subagent_links, self._agy_link_seen_at,
                self._started_at, self._started_at_by_conv, self._parent_subagent_last_active,
                self._known_parent_paths,
            ):
                d.clear()
            self._orca_watcher.clear()
            self._extra_watchers.clear()
            self._scanner_state.clear()
            return []

        now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
        enabled = set(prefs.enabled_agents)
        orca_roots, orca_index = self._orca_watcher.get_index_and_roots(prefs)
        orchestration = self._orca_watcher.get_orchestration(prefs)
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
            sessions.extend(self._poll_antigravity(
                now_utc, active_keys, seen_paths, active_conv_ids, seen_agy_convs, agy_roots, orca_index, orchestration,
            ))

        sessions.extend(self._orca_watcher.poll_orca_sessions(prefs, now_utc, alive_pids=alive_pids))
        sessions.extend(self._orca_watcher.poll_sqlite_sessions(prefs, now_utc, orca_index))
        sessions.extend(
            self._extra_watchers.poll(
                prefs,
                now_utc,
                orca_roots=orca_roots,
                orca_index=orca_index,
                enrich=self._orca_watcher.enrich_session,
                orchestration=orchestration,
            )
        )
        self._prune_caches(now_utc, active_keys, seen_paths, seen_meta_paths, active_conv_ids, seen_agy_convs)
        return sessions
