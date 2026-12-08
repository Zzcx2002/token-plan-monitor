"""Pure stateless JSONL/transcript record classifiers and lineage parsers."""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .activity import sanitize_detail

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
    is_subagent: bool = False
    parent_session_id: str | None = None
    subagent_id: str | None = None
    subagent_type: str = ""
    started_at: datetime | None = None


def _extract_record_timestamp(obj: dict[str, Any]) -> datetime | None:
    """Parse an ISO-8601 timestamp from common JSONL record fields, returning UTC or None."""
    for key in ("timestamp", "created_at", "createdAt", "time"):
        raw = obj.get(key)
        if not isinstance(raw, str):
            continue
        text = raw.strip()
        if not text:
            continue
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            continue
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    return None


def _find_turn_started_at(
    records: list[dict[str, Any]],
    *,
    is_boundary: Callable[[dict[str, Any]], bool],
    is_turn_start: Callable[[dict[str, Any]], bool] | None = None,
    is_ignored: Callable[[dict[str, Any]], bool] | None = None,
) -> datetime | None:
    """Walk backwards through recent records to locate the earliest timestamp of the current turn."""
    earliest: datetime | None = None
    for obj in reversed(records):
        if is_ignored is not None and is_ignored(obj):
            continue
        if is_boundary(obj):
            break
        ts = _extract_record_timestamp(obj)
        if ts is not None and (earliest is None or ts < earliest):
            earliest = ts
        if is_turn_start is not None and is_turn_start(obj):
            break
    return earliest


@dataclass(frozen=True)
class _SessionLineage:
    is_subagent: bool = False
    parent_session_id: str | None = None
    subagent_id: str | None = None
    subagent_type: str = ""
    canonical_session_id: str | None = None


def extract_claude_tail_lineage(records: list[dict[str, Any]]) -> tuple[bool, str | None, str | None]:
    is_sidechain = False
    parent_sid: str | None = None
    agent_id: str | None = None
    for obj in reversed(records):
        if not is_sidechain and obj.get("isSidechain") is True:
            is_sidechain = True
        if agent_id is None and isinstance(obj.get("agentId"), str) and obj.get("agentId", "").strip():
            agent_id = sanitize_detail(obj["agentId"], max_length=64) or None
            is_sidechain = True
        if parent_sid is None and isinstance(obj.get("sessionId"), str) and obj.get("sessionId", "").strip():
            parent_sid = sanitize_detail(obj["sessionId"], max_length=64) or None
        if is_sidechain and agent_id and parent_sid:
            break
    return is_sidechain, parent_sid, agent_id


def _is_claude_completed_record(obj: dict[str, Any]) -> bool:
    rec_type = str(obj.get("type") or "").strip()
    if rec_type == "system":
        return str(obj.get("subtype") or "").strip() in _CLAUDE_COMPLETED_SYSTEM_SUBTYPES
    if rec_type == "assistant":
        message = obj.get("message")
        if isinstance(message, dict):
            stop_reason = message.get("stop_reason")
            content = message.get("content")
            has_tool_use = stop_reason == "tool_use" or (
                isinstance(content, list)
                and any(isinstance(item, dict) and item.get("type") == "tool_use" for item in content)
            )
            if not has_tool_use and stop_reason in ("end_turn", "stop_sequence"):
                return True
    return False


def _is_claude_ignored_record(obj: dict[str, Any]) -> bool:
    return str(obj.get("type") or "").strip() in _CLAUDE_IGNORED_TYPES


def _is_claude_turn_start(obj: dict[str, Any]) -> bool:
    if str(obj.get("type") or "").strip() != "user":
        return False
    if obj.get("isMeta") is True or obj.get("toolUseResult") is not None:
        return False
    message = obj.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, list) and any(
            isinstance(item, dict) and item.get("type") == "tool_result" for item in content
        ):
            return False
    return True


def classify_claude_tail(records: list[dict[str, Any]]) -> _LogTailState | None:
    is_sidechain, parent_sid, sub_id = extract_claude_tail_lineage(records)

    def _turn_started_at() -> datetime | None:
        return _find_turn_started_at(
            records,
            is_boundary=_is_claude_completed_record,
            is_turn_start=_is_claude_turn_start,
            is_ignored=_is_claude_ignored_record,
        )

    for obj in reversed(records):
        rec_type = str(obj.get("type") or "").strip()
        if not rec_type or rec_type in _CLAUDE_IGNORED_TYPES:
            continue
        if rec_type == "system":
            subtype = str(obj.get("subtype") or "").strip()
            if subtype in _CLAUDE_COMPLETED_SYSTEM_SUBTYPES:
                return _LogTailState(
                    kind="completed", detail="回合已完成",
                    is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                )
            continue
        if rec_type == "assistant":
            message = obj.get("message")
            if not isinstance(message, dict):
                return _LogTailState(
                    kind="thinking", detail="思考中",
                    is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                    started_at=_turn_started_at(),
                )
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
                return _LogTailState(
                    kind="tool", detail=detail,
                    is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                    started_at=_turn_started_at(),
                )
            if stop_reason in ("end_turn", "stop_sequence"):
                return _LogTailState(
                    kind="completed", detail="回合已完成",
                    is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                )
            return _LogTailState(
                kind="thinking", detail="思考中",
                is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                started_at=_turn_started_at(),
            )
        if rec_type in _CLAUDE_ACTIVE_TYPES:
            return _LogTailState(
                kind="thinking", detail="思考中",
                is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                started_at=_turn_started_at(),
            )
    return None


def _is_codex_completed_record(obj: dict[str, Any]) -> bool:
    if str(obj.get("type") or "").strip() != "event_msg":
        return False
    payload = obj.get("payload")
    return isinstance(payload, dict) and str(payload.get("type") or "").strip() in _CODEX_COMPLETED_PAYLOADS


def _is_codex_turn_start(obj: dict[str, Any]) -> bool:
    if str(obj.get("type") or "").strip() != "event_msg":
        return False
    payload = obj.get("payload")
    return isinstance(payload, dict) and str(payload.get("type") or "").strip() in ("task_started", "user_message")


def _is_codex_ignored_record(obj: dict[str, Any]) -> bool:
    return str(obj.get("type") or "").strip() == "token_usage_record"


def classify_codex_tail(records: list[dict[str, Any]]) -> _LogTailState | None:
    def _turn_started_at() -> datetime | None:
        return _find_turn_started_at(
            records,
            is_boundary=_is_codex_completed_record,
            is_turn_start=_is_codex_turn_start,
            is_ignored=_is_codex_ignored_record,
        )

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
                return _LogTailState(kind="thinking", detail="思考中", started_at=_turn_started_at())
        elif rec_type == "response_item":
            if ptype in _CODEX_TOOL_PAYLOADS:
                raw_name = payload.get("name", "") if isinstance(payload, dict) else ""
                tool_name = sanitize_detail(raw_name, max_length=28)
                detail = f"执行 {tool_name}" if tool_name else "执行工具"
                return _LogTailState(kind="tool", detail=detail, started_at=_turn_started_at())
            if ptype in _CODEX_THINKING_RESPONSE_PAYLOADS:
                return _LogTailState(kind="thinking", detail="思考中", started_at=_turn_started_at())
            if ptype == "message":
                if isinstance(payload, dict) and payload.get("role") == "assistant":
                    return _LogTailState(kind="message", detail="回复中", started_at=_turn_started_at())
                continue
    return None


def _is_antigravity_completed_record(obj: dict[str, Any]) -> bool:
    if str(obj.get("type") or "").strip() != "PLANNER_RESPONSE":
        return False
    has_tools = bool(obj.get("tool_calls") or obj.get("toolCalls"))
    return not has_tools and str(obj.get("status") or "").strip().upper() == "DONE"


def _is_antigravity_turn_start(obj: dict[str, Any]) -> bool:
    return str(obj.get("type") or "").strip() == "USER_INPUT"


def classify_antigravity_tail(records: list[dict[str, Any]]) -> _LogTailState | None:
    for obj in reversed(records):
        rec_type = str(obj.get("type") or "").strip()
        if not rec_type:
            continue
        if rec_type == "PLANNER_RESPONSE":
            has_tools = bool(obj.get("tool_calls") or obj.get("toolCalls"))
            status = str(obj.get("status") or "").strip().upper()
            if not has_tools and status == "DONE":
                return _LogTailState(kind="completed", detail="回合已完成")
            started_at = _find_turn_started_at(
                records,
                is_boundary=_is_antigravity_completed_record,
                is_turn_start=_is_antigravity_turn_start,
            )
            if has_tools:
                return _LogTailState(kind="tool", detail="执行工具", started_at=started_at)
            return _LogTailState(kind="thinking", detail="思考中", started_at=started_at)
        if rec_type in ("GENERIC", "USER_INPUT"):
            started_at = _find_turn_started_at(
                records,
                is_boundary=_is_antigravity_completed_record,
                is_turn_start=_is_antigravity_turn_start,
            )
            return _LogTailState(kind="thinking", detail="思考中", started_at=started_at)
    return None


def parse_codex_head_meta(records: list[dict[str, Any]], fallback_stem: str) -> _SessionLineage:
    for obj in records:
        if str(obj.get("type") or "").strip() != "session_meta":
            continue
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            break
        canonical_sid = sanitize_detail(payload.get("id", ""), max_length=48) or None
        source = payload.get("source")
        forked_from = sanitize_detail(payload.get("forked_from_id", ""), max_length=64) or None
        if isinstance(source, dict) and "subagent" in source:
            sub_val = source.get("subagent")
            spawn = sub_val.get("thread_spawn") if isinstance(sub_val, dict) else None
            parent_sid = None
            sub_type = ""
            if isinstance(spawn, dict):
                parent_sid = sanitize_detail(spawn.get("parent_thread_id", ""), max_length=64) or None
                sub_type = sanitize_detail(
                    spawn.get("agent_role") or spawn.get("agent_nickname") or "",
                    max_length=28,
                )
            return _SessionLineage(
                is_subagent=True,
                parent_session_id=parent_sid or forked_from,
                subagent_id=canonical_sid or fallback_stem,
                subagent_type=sub_type,
                canonical_session_id=canonical_sid,
            )
        if isinstance(source, str) and "subagent" in source.lower():
            return _SessionLineage(
                is_subagent=True,
                parent_session_id=forked_from,
                subagent_id=canonical_sid or fallback_stem,
                canonical_session_id=canonical_sid,
            )
        return _SessionLineage(
            is_subagent=False,
            canonical_session_id=canonical_sid,
        )
    return _SessionLineage()


def parse_antigravity_head_meta(records: list[dict[str, Any]], conv_id: str) -> _SessionLineage:
    is_sub = False
    parent_sid: str | None = None
    sub_type = ""
    for obj in records[:8]:
        for pkey in ("parent_conversation_id", "parent_session_id", "parentConversationId"):
            val = obj.get(pkey)
            if isinstance(val, str) and val.strip():
                parent_sid = sanitize_detail(val, max_length=64) or None
                is_sub = True
        for tkey in ("subagent_type", "subagentType", "role"):
            val = obj.get(tkey)
            if isinstance(val, str) and val.strip():
                sub_type = sanitize_detail(val, max_length=28)
        if str(obj.get("type") or "").strip() == "USER_INPUT":
            src = str(obj.get("source") or "").strip().upper()
            if src and src != "USER_EXPLICIT" and any(k in src for k in ("SUBAGENT", "AGENT", "DELEGAT")):
                is_sub = True
    return _SessionLineage(
        is_subagent=is_sub,
        parent_session_id=parent_sid,
        subagent_id=conv_id if is_sub else None,
        subagent_type=sub_type,
    )


def _unquote_json_str(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        try:
            decoded = json.loads(text)
            if isinstance(decoded, str):
                text = decoded
        except ValueError:
            text = text[1:-1]
    return sanitize_detail(text, max_length=28)


def parse_antigravity_invocations(
    raw_tail: bytes,
    *,
    skip_first_partial: bool,
) -> tuple[tuple[int, str], ...]:
    invocations: list[tuple[int, str]] = []
    if not raw_tail:
        return ()
    offset = 0
    lines = raw_tail.splitlines(keepends=True)
    if skip_first_partial and len(lines) > 1:
        offset += len(lines[0])
        lines = lines[1:]
    for raw_line in lines:
        line_end = offset + len(raw_line)
        stripped = raw_line.strip()
        offset = line_end
        if not stripped:
            continue
        try:
            obj = json.loads(stripped.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeError):
            continue
        if not isinstance(obj, dict) or str(obj.get("type") or "").strip() != "PLANNER_RESPONSE":
            continue
        for tc in (obj.get("tool_calls") or obj.get("toolCalls") or ()):
            if isinstance(tc, dict) and tc.get("name") == "invoke_subagent":
                args = tc.get("args")
                role_hint = ""
                if isinstance(args, dict):
                    role_hint = _unquote_json_str(args.get("Role")) or _unquote_json_str(args.get("TypeName"))
                invocations.append((line_end, role_hint))
    return tuple(invocations)
