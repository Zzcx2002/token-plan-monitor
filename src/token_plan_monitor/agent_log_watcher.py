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
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from .agent_activity import (
    AgentPreferences,
    AgentSession,
    agent_display_label,
    sanitize_detail,
)

_CLAUDE_IGNORED_TYPES = frozenset((
    "ai-title",
    "mode",
    "atis-latch",
    "last-prompt",
    "file-history-delta",
    "attachment",
    "tools-used",
    "cost-state",
    "progress",
    "summary",
    "queue-operation",
))
_CLAUDE_COMPLETED_SYSTEM_SUBTYPES = frozenset(("turn_duration", "stop_hook_summary"))
_CLAUDE_ACTIVE_TYPES = frozenset(("api-request", "api-request-blob", "user"))

_CODEX_COMPLETED_PAYLOADS = frozenset(("task_complete", "turn_aborted", "turn_complete"))
_CODEX_TOOL_PAYLOADS = frozenset(("function_call", "custom_tool_call"))
_CODEX_THINKING_RESPONSE_PAYLOADS = frozenset((
    "reasoning",
    "function_call_output",
    "custom_tool_call_output",
))
_CODEX_THINKING_EVENT_PAYLOADS = frozenset((
    "task_started",
    "user_message",
    "agent_reasoning",
    "exec_command_begin",
    "item_completed",
))


@dataclass(frozen=True)
class _LogTailState:
    kind: str  # "thinking" | "tool" | "message" | "completed"
    detail: str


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


def _classify_claude_tail(records: list[dict[str, Any]]) -> _LogTailState | None:
    for obj in reversed(records):
        rec_type = str(obj.get("type") or "").strip()
        if not rec_type or rec_type in _CLAUDE_IGNORED_TYPES:
            continue
        if rec_type == "system":
            subtype = str(obj.get("subtype") or "").strip()
            if subtype in _CLAUDE_COMPLETED_SYSTEM_SUBTYPES:
                return _LogTailState(kind="completed", detail="回合已完成")
            continue
        if rec_type == "assistant":
            message = obj.get("message")
            if not isinstance(message, dict):
                return _LogTailState(kind="thinking", detail="思考中")
            stop_reason = message.get("stop_reason")
            content = message.get("content")
            tool_name = ""
            has_tool_use = stop_reason == "tool_use"
            if isinstance(content, list):
                for item in reversed(content):
                    if isinstance(item, dict) and item.get("type") == "tool_use":
                        has_tool_use = True
                        tool_name = sanitize_detail(item.get("name", ""), max_length=28)
                        break
            if has_tool_use:
                detail = f"执行 {tool_name}" if tool_name else "执行工具"
                return _LogTailState(kind="tool", detail=detail)
            if stop_reason in ("end_turn", "stop_sequence"):
                return _LogTailState(kind="completed", detail="回合已完成")
            return _LogTailState(kind="thinking", detail="思考中")
        if rec_type in _CLAUDE_ACTIVE_TYPES:
            return _LogTailState(kind="thinking", detail="思考中")
    return None


def _classify_codex_tail(records: list[dict[str, Any]]) -> _LogTailState | None:
    for obj in reversed(records):
        rec_type = str(obj.get("type") or "").strip()
        if not rec_type or rec_type == "token_usage_record":
            continue
        payload = obj.get("payload")
        ptype = str(payload.get("type") or "").strip() if isinstance(payload, dict) else ""
        if rec_type == "event_msg":
            if ptype in _CODEX_COMPLETED_PAYLOADS:
                return _LogTailState(kind="completed", detail="回合已完成")
            if ptype in _CODEX_THINKING_EVENT_PAYLOADS:
                return _LogTailState(kind="thinking", detail="思考中")
        elif rec_type == "response_item":
            if ptype in _CODEX_TOOL_PAYLOADS:
                raw_name = payload.get("name", "") if isinstance(payload, dict) else ""
                tool_name = sanitize_detail(raw_name, max_length=28)
                detail = f"执行 {tool_name}" if tool_name else "执行工具"
                return _LogTailState(kind="tool", detail=detail)
            if ptype in _CODEX_THINKING_RESPONSE_PAYLOADS:
                return _LogTailState(kind="thinking", detail="思考中")
            if ptype == "message":
                if isinstance(payload, dict) and payload.get("role") == "assistant":
                    return _LogTailState(kind="message", detail="回复中")
                continue
    return None


def _classify_antigravity_tail(records: list[dict[str, Any]]) -> _LogTailState | None:
    for obj in reversed(records):
        rec_type = str(obj.get("type") or "").strip()
        if not rec_type:
            continue
        if rec_type == "PLANNER_RESPONSE":
            has_tools = bool(obj.get("tool_calls") or obj.get("toolCalls"))
            status = str(obj.get("status") or "").strip().upper()
            if not has_tools and status == "DONE":
                return _LogTailState(kind="completed", detail="回合已完成")
            if has_tools:
                return _LogTailState(kind="tool", detail="执行工具")
            return _LogTailState(kind="thinking", detail="思考中")
        if rec_type in ("GENERIC", "USER_INPUT"):
            return _LogTailState(kind="thinking", detail="思考中")
    return None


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
        self._started_at: dict[str, datetime] = {}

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
        )

    def poll(self, prefs: AgentPreferences, now: datetime) -> list[AgentSession]:
        if not prefs.enabled:
            self._started_at.clear()
            return []

        now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
        enabled = set(prefs.enabled_agents)
        sessions: list[AgentSession] = []
        active_keys: set[str] = set()
        seen_paths: set[Path] = set()

        if "claude_code" in enabled:
            for path, st, age in self._iter_recent_jsonl(self.claude_root, now_utc):
                seen_paths.add(path)
                state = self._read_cached(path, st, _classify_claude_tail)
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
                )
                if sess is not None:
                    sessions.append(sess)

        if "codex" in enabled:
            for path, st, age in self._iter_recent_jsonl(self.codex_root, now_utc):
                seen_paths.add(path)
                state = self._read_cached(path, st, _classify_codex_tail)
                sess = self._emit_from_state(
                    agent_id="codex",
                    session_id=path.stem,
                    state=state,
                    st=st,
                    age=age,
                    running_ttl=self.CODEX_RUNNING_TTL,
                    tool_ttl=self.CODEX_TOOL_TTL,
                    completed_ttl=self.CODEX_COMPLETED_TTL,
                    message_ttl=self.CODEX_MESSAGE_TTL,
                    active_keys=active_keys,
                )
                if sess is not None:
                    sessions.append(sess)

        if "antigravity" in enabled:
            for conv_id, path, st, age in self._iter_recent_antigravity(now_utc):
                seen_paths.add(path)
                state = self._read_cached(path, st, _classify_antigravity_tail)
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
                )
                if sess is not None:
                    sessions.append(sess)

        for stale_key in list(self._started_at):
            if stale_key not in active_keys:
                del self._started_at[stale_key]
        for cached_path in list(self._cache):
            if cached_path not in seen_paths:
                del self._cache[cached_path]

        return sessions
