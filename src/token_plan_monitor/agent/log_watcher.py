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
from typing import Any

from ..core.agent_log_common import default_agent_log_roots
from ..core.agent_log_common import is_unsafe_path as _is_unsafe_path
from .activity import (
    AgentPreferences,
    AgentSession,
    agent_display_label,
    sanitize_detail,
)
from .log_parsers import (
    _LogTailState,
    _SessionLineage,
    parse_antigravity_head_meta,
    parse_antigravity_subagent_links,
    parse_codex_head_meta,
)
from .log_parsers import (
    classify_antigravity_tail as _classify_antigravity_tail,
)
from .log_parsers import (
    classify_claude_tail as _classify_claude_tail,
)
from .log_parsers import (
    classify_codex_tail as _classify_codex_tail,
)


def _decode_jsonl_bytes(chunk: bytes, *, skip_first_partial: bool) -> list[dict[str, Any]]:
    raw_lines = [ln for ln in chunk.splitlines() if ln.strip()]
    if skip_first_partial and len(raw_lines) > 1:
        raw_lines = raw_lines[1:]
    records: list[dict[str, Any]] = []
    for raw in raw_lines:
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeError):
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


def _read_tail_dicts(path: Path, max_bytes: int) -> list[dict[str, Any]]:
    """Read up to ``max_bytes`` from the end of a JSONL file and decode dicts."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            if size <= 0:
                return []
            if size > max_bytes:
                handle.seek(size - max_bytes)
            else:
                handle.seek(0)
            chunk = handle.read(max_bytes)
    except OSError:
        return []
    return _decode_jsonl_bytes(chunk, skip_first_partial=size > max_bytes)


def _read_head_dicts(path: Path, max_bytes: int = 8192) -> list[dict[str, Any]]:
    """Read up to ``max_bytes`` from the beginning of a JSONL file and decode dicts."""
    try:
        with path.open("rb") as handle:
            chunk = handle.read(max_bytes)
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    for raw in chunk.splitlines():
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeError):
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


def _read_raw_tail_bytes(path: Path, max_bytes: int = 65536) -> bytes:
    """Read up to ``max_bytes`` from the end of a file for structural ID matching."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            if size <= 0:
                return b""
            if size > max_bytes:
                handle.seek(size - max_bytes)
            else:
                handle.seek(0)
            return handle.read(max_bytes)
    except OSError:
        return b""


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
    ) -> None:
        default_claude, default_codex, default_antigravity = default_agent_log_roots()
        self.claude_root = claude_root if claude_root is not None else default_claude
        self.codex_root = codex_root if codex_root is not None else default_codex
        self.antigravity_root = (
            antigravity_root
            if antigravity_root is not None
            else default_antigravity
        )
        self._cache: dict[Path, tuple[int, int, _LogTailState | None]] = {}
        self._head_cache: dict[Path, tuple[int, int, int, int, _SessionLineage]] = {}
        self._meta_cache: dict[Path, tuple[int, int, str]] = {}
        self._agy_invoke_cache: dict[
            Path,
            tuple[int, int, _LogTailState | None, tuple[tuple[int, str], ...], dict[str, str], bytes],
        ] = {}
        self._agy_subagent_links: dict[str, tuple[str, str]] = {}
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
            parent_session_id=sanitize_detail(parent_sid or "", max_length=64) or None,
            subagent_id=sanitize_detail(sub_id, max_length=64) or None,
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
            if (st.st_dev, st.st_ino) == (c_dev, c_ino):
                if st.st_size == c_size and st.st_mtime_ns == c_mtime_ns:
                    return c_lineage
                if st.st_size > c_size and not (st.st_ino == 0 and c_ino == 0 and st.st_mtime_ns < c_mtime_ns):
                    if (
                        c_size >= head_bytes
                        or c_lineage.canonical_session_id is not None
                        or c_lineage.has_explicit_user
                        or c_lineage.explicit_parent
                    ):
                        self._head_cache[path] = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, c_lineage)
                        return c_lineage
        lineage = parser(_read_head_dicts(path, head_bytes))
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
    ) -> tuple[_LogTailState | None, tuple[tuple[int, str], ...], dict[str, str], bytes]:
        cached = self._agy_invoke_cache.get(path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2], cached[3], cached[4], cached[5]
        raw_tail = _read_raw_tail_bytes(path, self.TAIL_READ_BYTES)
        skip_first = st.st_size > self.TAIL_READ_BYTES
        records = _decode_jsonl_bytes(raw_tail, skip_first_partial=skip_first)
        state = _classify_antigravity_tail(records)
        if state is None and st.st_size > self.TAIL_READ_BYTES:
            raw_tail = _read_raw_tail_bytes(path, self.TAIL_READ_BYTES * 8)
            skip_first = st.st_size > self.TAIL_READ_BYTES * 8
            large_records = _decode_jsonl_bytes(raw_tail, skip_first_partial=skip_first)
            state = _classify_antigravity_tail(large_records)
        inv_tuple, explicit_links = parse_antigravity_subagent_links(raw_tail, skip_first_partial=skip_first)
        self._agy_invoke_cache[path] = (st.st_mtime_ns, st.st_size, state, inv_tuple, explicit_links, raw_tail)
        return state, inv_tuple, explicit_links, raw_tail

    def _read_cached(
        self,
        path: Path,
        st: os.stat_result,
        classifier: Callable[[list[dict[str, Any]]], _LogTailState | None],
    ) -> _LogTailState | None:
        cached = self._cache.get(path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
        records = _read_tail_dicts(path, self.TAIL_READ_BYTES)
        state = classifier(records)
        if state is None and st.st_size > self.TAIL_READ_BYTES:
            records = _read_tail_dicts(path, self.TAIL_READ_BYTES * 8)
            state = classifier(records)
        self._cache[path] = (st.st_mtime_ns, st.st_size, state)
        return state

    def _iter_recent_jsonl(
        self,
        root: Path,
        now_utc: datetime,
    ) -> list[tuple[Path, os.stat_result, float]]:
        try:
            if not root.is_dir() or _is_unsafe_path(root):
                return []
        except OSError:
            return []
        found: list[tuple[Path, os.stat_result, float]] = []
        now_ts = now_utc.timestamp()
        try:
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                # Skip hidden dot-dirs and symlinked subdirs
                dirnames[:] = [
                    d for d in dirnames
                    if not d.startswith(".") and not _is_unsafe_path(Path(dirpath) / d)
                ]
                for fname in filenames:
                    if not fname.endswith(".jsonl") or fname.startswith("."):
                        continue
                    path = Path(dirpath) / fname
                    if _is_unsafe_path(path):
                        continue
                    try:
                        st = path.stat()
                    except OSError:
                        continue
                    age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
                    if -5.0 <= age <= self.MAX_LOOKBACK_SECONDS:
                        found.append((path, st, max(0.0, age)))
        except OSError:
            return []
        found.sort(key=lambda item: item[2])
        return found

    def _iter_recent_antigravity(
        self,
        now_utc: datetime,
    ) -> list[tuple[str, Path, os.stat_result, float]]:
        root = self.antigravity_root
        try:
            if not root.is_dir() or _is_unsafe_path(root):
                return []
            entries = list(root.iterdir())
        except OSError:
            return []
        found: list[tuple[str, Path, os.stat_result, float]] = []
        now_ts = now_utc.timestamp()
        for conv_dir in entries:
            try:
                if conv_dir.name.startswith(".") or _is_unsafe_path(conv_dir) or not conv_dir.is_dir():
                    continue
            except OSError:
                continue
            transcript = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
            if _is_unsafe_path(transcript):
                continue
            try:
                st = transcript.stat()
            except OSError:
                continue
            age = now_ts - (st.st_mtime_ns / 1_000_000_000.0)
            if -5.0 <= age <= self.MAX_LOOKBACK_SECONDS:
                found.append((conv_dir.name, transcript, st, max(0.0, age)))
        found.sort(key=lambda item: item[3])
        return found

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
        if is_sub:
            p_part = (parent_sid or "orphan")[:24]
            s_part = (sub_id or session_id)[:24]
            session_key = f"log:{agent_id}:{p_part}:sub:{s_part}"
        else:
            session_key = f"log:{agent_id}:{session_id[:36]}"

        if phase == "running":
            active_keys.add(session_key)
            candidate_start = mtime_utc
            if state.started_at is not None:
                if (mtime_utc - timedelta(hours=2)) <= state.started_at <= (mtime_utc + timedelta(seconds=5)):
                    candidate_start = state.started_at
            if agent_id == "antigravity" and session_id in self._started_at_by_conv:
                candidate_start = self._started_at_by_conv[session_id]
            started_at = self._started_at.setdefault(session_key, candidate_start)
            if agent_id == "antigravity":
                self._started_at_by_conv[session_id] = started_at
        else:
            started_at = self._started_at.pop(session_key, None)
            if agent_id == "antigravity":
                conv_start = self._started_at_by_conv.pop(session_id, None)
                if started_at is None:
                    started_at = conv_start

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

    def _poll_claude(
        self,
        now_utc: datetime,
        active_keys: set[str],
        seen_paths: set[Path],
        seen_meta_paths: set[Path],
    ) -> list[AgentSession]:
        sessions: list[AgentSession] = []
        for path, st, age in self._iter_recent_jsonl(self.claude_root, now_utc):
            seen_paths.add(path)
            state = self._read_cached(path, st, _classify_claude_tail)
            lineage = self._resolve_claude_lineage(path, state)
            if lineage.is_subagent:
                seen_meta_paths.add(path.with_name(f"{path.stem}.meta.json"))
            sess = self._emit_from_state(
                agent_id="claude_code",
                session_id=path.stem,
                state=state,
                st=st,
                age=age,
                running_ttl=self.CLAUDE_RUNNING_TTL,
                tool_ttl=self.CLAUDE_TOOL_TTL,
                completed_ttl=self.CLAUDE_COMPLETED_TTL,
                active_keys=active_keys,
                lineage=lineage,
            )
            if sess is not None:
                sessions.append(sess)
        return sessions

    def _poll_codex(
        self,
        now_utc: datetime,
        active_keys: set[str],
        seen_paths: set[Path],
    ) -> list[AgentSession]:
        sessions: list[AgentSession] = []
        for path, st, age in self._iter_recent_jsonl(self.codex_root, now_utc):
            seen_paths.add(path)
            state = self._read_cached(path, st, _classify_codex_tail)
            lineage = self._read_codex_head_meta(path, st)
            sess = self._emit_from_state(
                agent_id="codex",
                session_id=lineage.canonical_session_id or path.stem,
                state=state,
                st=st,
                age=age,
                running_ttl=self.CODEX_RUNNING_TTL,
                tool_ttl=self.CODEX_TOOL_TTL,
                completed_ttl=self.CODEX_COMPLETED_TTL,
                message_ttl=self.CODEX_MESSAGE_TTL,
                active_keys=active_keys,
                lineage=lineage,
            )
            if sess is not None:
                sessions.append(sess)
        return sessions

    def _poll_antigravity(
        self,
        now_utc: datetime,
        active_keys: set[str],
        seen_paths: set[Path],
        active_conv_ids: set[str],
        seen_agy_convs: set[str],
    ) -> list[AgentSession]:
        agy_entries = self._iter_recent_antigravity(now_utc)
        agy_items: list[
            tuple[
                str,
                Path,
                os.stat_result,
                float,
                _LogTailState | None,
                _SessionLineage,
                tuple[tuple[int, str], ...],
                dict[str, str],
                bytes,
            ]
        ] = []
        for conv_id, path, st, age in agy_entries:
            seen_paths.add(path)
            seen_agy_convs.add(conv_id)
            state, invocations, explicit_links, raw_tail = self._read_antigravity_tail_cached(path, st)
            lineage = self._read_antigravity_head_meta(path, st, conv_id)
            agy_items.append((conv_id, path, st, age, state, lineage, invocations, explicit_links, raw_tail))

        # Cross-link active sibling Antigravity transcripts (explicit paired links first, then tail heuristic).
        sub_links: dict[str, tuple[str, str]] = {}
        invocations_by_conv: dict[str, tuple[tuple[int, str], ...]] = {}
        lineage_by_conv = {item[0]: item[5] for item in agy_items}
        all_conv_ids = [item[0] for item in agy_items]
        for p_conv, _p_path, _p_st, _age, _state, p_lineage, invocations, explicit_links, _raw_tail in agy_items:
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

        if len(all_conv_ids) > 1:
            for p_conv, _p_path, _p_st, _age, _state, p_lineage, invocations, _explicit, raw_tail in agy_items:
                if p_lineage.is_subagent or not invocations or not raw_tail:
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
                    pos = raw_tail.find(cand_conv.encode("utf-8"))
                    if pos == -1:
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

        sessions: list[AgentSession] = []
        for conv_id, _path, st, age, state, lineage, _inv, _exp, _raw in agy_items:
            if lineage.has_explicit_user:
                self._agy_subagent_links.pop(conv_id, None)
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
            elif lineage.is_subagent and not lineage.subagent_type and lineage.parent_session_id:
                parent_invs = invocations_by_conv.get(lineage.parent_session_id)
                if parent_invs:
                    role_hint = next((r for _, r in reversed(parent_invs) if r), "")
                    if role_hint:
                        self._agy_subagent_links[conv_id] = (lineage.parent_session_id, role_hint)
                        lineage = _SessionLineage(
                            is_subagent=True,
                            parent_session_id=lineage.parent_session_id,
                            subagent_id=lineage.subagent_id or conv_id,
                            subagent_type=role_hint,
                        )
            sess = self._emit_from_state(
                agent_id="antigravity",
                session_id=conv_id,
                state=state,
                st=st,
                age=age,
                running_ttl=self.ANTIGRAVITY_RUNNING_TTL,
                tool_ttl=self.ANTIGRAVITY_TOOL_TTL,
                completed_ttl=self.ANTIGRAVITY_COMPLETED_TTL,
                active_keys=active_keys,
                lineage=lineage,
            )
            if sess is not None:
                if sess.phase == "running":
                    active_conv_ids.add(conv_id)
                sessions.append(sess)
        return sessions

    def _prune_caches(
        self,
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
            if stale_sub not in seen_agy_convs and parent_conv not in seen_agy_convs:
                del self._agy_subagent_links[stale_sub]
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
            self._agy_invoke_cache.clear()
            self._agy_subagent_links.clear()
            self._started_at.clear()
            self._started_at_by_conv.clear()
            return []

        now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
        enabled = set(prefs.enabled_agents)
        sessions: list[AgentSession] = []
        active_keys: set[str] = set()
        seen_paths: set[Path] = set()
        seen_meta_paths: set[Path] = set()
        active_conv_ids: set[str] = set()
        seen_agy_convs: set[str] = set()

        if "claude_code" in enabled:
            sessions.extend(self._poll_claude(now_utc, active_keys, seen_paths, seen_meta_paths))
        if "codex" in enabled:
            sessions.extend(self._poll_codex(now_utc, active_keys, seen_paths))
        if "antigravity" in enabled:
            sessions.extend(
                self._poll_antigravity(now_utc, active_keys, seen_paths, active_conv_ids, seen_agy_convs)
            )

        self._prune_caches(active_keys, seen_paths, seen_meta_paths, active_conv_ids, seen_agy_convs)
        return sessions
