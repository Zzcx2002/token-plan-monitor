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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from .agent_activity import (
    AgentPreferences,
    AgentSession,
    agent_display_label,
    sanitize_detail,
)
from .agent_log_parsers import (
    _LogTailState,
    _SessionLineage,
    classify_antigravity_tail as _classify_antigravity_tail,
    classify_claude_tail as _classify_claude_tail,
    classify_codex_tail as _classify_codex_tail,
    parse_antigravity_head_meta,
    parse_antigravity_invocations,
    parse_codex_head_meta,
)


def _is_unsafe_path(path: Path) -> bool:
    try:
        return path.is_symlink()
    except OSError:
        return True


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

    raw_lines = [ln for ln in chunk.splitlines() if ln.strip()]
    if size > max_bytes and len(raw_lines) > 1:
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
    ANTIGRAVITY_COMPLETED_TTL = 10.0

    def __init__(
        self,
        *,
        claude_root: Path | None = None,
        codex_root: Path | None = None,
        antigravity_root: Path | None = None,
    ) -> None:
        home = Path.home()
        claude_env = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
        codex_env = (os.environ.get("CODEX_HOME") or "").strip()
        default_claude = (Path(claude_env).expanduser() if claude_env else home / ".claude") / "projects"
        default_codex = (Path(codex_env).expanduser() if codex_env else home / ".codex") / "sessions"
        self.claude_root = claude_root if claude_root is not None else default_claude
        self.codex_root = codex_root if codex_root is not None else default_codex
        self.antigravity_root = (
            antigravity_root
            if antigravity_root is not None
            else (home / ".gemini" / "antigravity" / "brain")
        )
        self._cache: dict[Path, tuple[int, int, _LogTailState | None]] = {}
        self._head_cache: dict[Path, tuple[int, int, _SessionLineage]] = {}
        self._meta_cache: dict[Path, tuple[int, int, str]] = {}
        self._agy_invoke_cache: dict[Path, tuple[int, int, tuple[tuple[int, str], ...], bytes]] = {}
        self._started_at: dict[str, datetime] = {}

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
        sub_type = self._read_claude_subagent_type(path) if in_subagents_dir else ""
        return _SessionLineage(
            is_subagent=True,
            parent_session_id=sanitize_detail(parent_sid or "", max_length=64) or None,
            subagent_id=sanitize_detail(sub_id, max_length=64) or None,
            subagent_type=sub_type,
        )

    def _read_codex_head_meta(self, path: Path, st: os.stat_result) -> _SessionLineage:
        cached = self._head_cache.get(path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
        lineage = parse_codex_head_meta(_read_head_dicts(path, 8192), path.stem)
        self._head_cache[path] = (st.st_mtime_ns, st.st_size, lineage)
        return lineage

    def _read_antigravity_head_meta(self, path: Path, st: os.stat_result, conv_id: str) -> _SessionLineage:
        cached = self._head_cache.get(path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
        lineage = parse_antigravity_head_meta(_read_head_dicts(path, 8192), conv_id)
        self._head_cache[path] = (st.st_mtime_ns, st.st_size, lineage)
        return lineage

    def _read_antigravity_invocations_cached(
        self, path: Path, st: os.stat_result
    ) -> tuple[tuple[tuple[int, str], ...], bytes]:
        cached = self._agy_invoke_cache.get(path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2], cached[3]
        raw_tail = _read_raw_tail_bytes(path, self.TAIL_READ_BYTES)
        inv_tuple = parse_antigravity_invocations(
            raw_tail, skip_first_partial=st.st_size > self.TAIL_READ_BYTES,
        )
        self._agy_invoke_cache[path] = (st.st_mtime_ns, st.st_size, inv_tuple, raw_tail)
        return inv_tuple, raw_tail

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
        if not root.is_dir() or _is_unsafe_path(root):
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
        if not root.is_dir() or _is_unsafe_path(root):
            return []
        found: list[tuple[str, Path, os.stat_result, float]] = []
        now_ts = now_utc.timestamp()
        try:
            entries = list(root.iterdir())
        except OSError:
            return []
        for conv_dir in entries:
            if conv_dir.name.startswith(".") or _is_unsafe_path(conv_dir) or not conv_dir.is_dir():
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
            started_at = self._started_at.setdefault(session_key, mtime_utc)
        else:
            started_at = self._started_at.pop(session_key, None)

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
            if path.parent.name == "subagents":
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
    ) -> list[AgentSession]:
        agy_entries = self._iter_recent_antigravity(now_utc)
        agy_items: list[tuple[str, Path, os.stat_result, float, _LogTailState | None, _SessionLineage]] = []
        for conv_id, path, st, age in agy_entries:
            seen_paths.add(path)
            state = self._read_cached(path, st, _classify_antigravity_tail)
            lineage = self._read_antigravity_head_meta(path, st, conv_id)
            agy_items.append((conv_id, path, st, age, state, lineage))

        # Cross-link active sibling Antigravity transcripts when parent invokes invoke_subagent
        sub_links: dict[str, tuple[str, str]] = {}
        all_conv_ids = [item[0] for item in agy_items]
        if len(all_conv_ids) > 1:
            for p_conv, p_path, p_st, _age, _state, p_lineage in agy_items:
                if p_lineage.is_subagent:
                    continue
                invocations, raw_tail = self._read_antigravity_invocations_cached(p_path, p_st)
                if not invocations or not raw_tail:
                    continue
                for cand_conv in all_conv_ids:
                    if cand_conv == p_conv or len(cand_conv) < 8:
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
                    sub_links.setdefault(cand_conv, (p_conv, role_hint))

        sessions: list[AgentSession] = []
        for conv_id, path, st, age, state, lineage in agy_items:
            if conv_id in sub_links:
                p_conv, role_hint = sub_links[conv_id]
                lineage = _SessionLineage(
                    is_subagent=True,
                    parent_session_id=lineage.parent_session_id or p_conv,
                    subagent_id=lineage.subagent_id or conv_id,
                    subagent_type=lineage.subagent_type or role_hint,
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
                sessions.append(sess)
        return sessions

    def _prune_caches(
        self,
        active_keys: set[str],
        seen_paths: set[Path],
        seen_meta_paths: set[Path],
    ) -> None:
        for stale_key in list(self._started_at):
            if stale_key not in active_keys:
                del self._started_at[stale_key]
        for cache in (self._cache, self._head_cache, self._agy_invoke_cache):
            for cached_path in list(cache):
                if cached_path not in seen_paths:
                    del cache[cached_path]
        for cached_meta in list(self._meta_cache):
            if cached_meta not in seen_meta_paths:
                del self._meta_cache[cached_meta]

    def poll(self, prefs: AgentPreferences, now: datetime) -> list[AgentSession]:
        if not prefs.enabled:
            self._started_at.clear()
            return []

        now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
        enabled = set(prefs.enabled_agents)
        sessions: list[AgentSession] = []
        active_keys: set[str] = set()
        seen_paths: set[Path] = set()
        seen_meta_paths: set[Path] = set()

        if "claude_code" in enabled:
            sessions.extend(self._poll_claude(now_utc, active_keys, seen_paths, seen_meta_paths))
        if "codex" in enabled:
            sessions.extend(self._poll_codex(now_utc, active_keys, seen_paths))
        if "antigravity" in enabled:
            sessions.extend(self._poll_antigravity(now_utc, active_keys, seen_paths))

        self._prune_caches(active_keys, seen_paths, seen_meta_paths)
        return sessions
