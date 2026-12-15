"""Pure stateless JSONL/transcript record classifiers and lineage parsers."""
from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, TypeVar

from ..core.models import datetime_from_iso
from .models import sanitize_detail, sanitize_id

_V = TypeVar("_V")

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
    has_turn_boundary: bool = False


def merge_incremental_tail_state(
    c_state: _LogTailState | None,
    new_state: _LogTailState | None,
) -> _LogTailState | None:
    """Preserve turn start timestamp across mid-turn incremental chunks without a boundary."""
    if new_state is None:
        return c_state
    if (
        c_state is not None
        and c_state.kind != "completed"
        and new_state.kind != "completed"
        and not new_state.has_turn_boundary
        and c_state.started_at is not None
    ):
        return replace(new_state, started_at=c_state.started_at)
    return new_state


def _extract_record_timestamp(obj: dict[str, Any]) -> datetime | None:
    """Parse an ISO-8601 timestamp from common JSONL record fields, returning UTC or None."""
    for key in ("timestamp", "created_at", "createdAt", "time"):
        raw = obj.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            return datetime_from_iso(raw)
        except ValueError:
            continue
    return None


def _find_turn_started_with_boundary(
    records: list[dict[str, Any]],
    *,
    is_boundary: Callable[[dict[str, Any]], bool],
    is_turn_start: Callable[[dict[str, Any]], bool] | None = None,
    is_ignored: Callable[[dict[str, Any]], bool] | None = None,
) -> tuple[datetime | None, bool]:
    """Walk backwards through recent records to locate turn start and whether a boundary was seen."""
    earliest: datetime | None = None
    has_boundary = False
    for obj in reversed(records):
        if is_ignored is not None and is_ignored(obj):
            continue
        if is_boundary(obj):
            has_boundary = True
            break
        ts = _extract_record_timestamp(obj)
        if ts is not None and (earliest is None or ts < earliest):
            earliest = ts
        if is_turn_start is not None and is_turn_start(obj):
            has_boundary = True
            break
    return earliest, has_boundary


def _find_turn_started_at(
    records: list[dict[str, Any]],
    *,
    is_boundary: Callable[[dict[str, Any]], bool],
    is_turn_start: Callable[[dict[str, Any]], bool] | None = None,
    is_ignored: Callable[[dict[str, Any]], bool] | None = None,
) -> datetime | None:
    """Walk backwards through recent records to locate the earliest timestamp of the current turn."""
    earliest, _ = _find_turn_started_with_boundary(
        records,
        is_boundary=is_boundary,
        is_turn_start=is_turn_start,
        is_ignored=is_ignored,
    )
    return earliest


@dataclass(frozen=True)
class _SessionLineage:
    is_subagent: bool = False
    parent_session_id: str | None = None
    subagent_id: str | None = None
    subagent_type: str = ""
    canonical_session_id: str | None = None
    has_explicit_user: bool = False
    explicit_parent: bool = False


def extract_claude_tail_lineage(records: list[dict[str, Any]]) -> tuple[bool, str | None, str | None]:
    is_sidechain = False
    parent_sid: str | None = None
    agent_id: str | None = None
    for obj in reversed(records):
        if not is_sidechain and obj.get("isSidechain") is True:
            is_sidechain = True
        if agent_id is None and isinstance(obj.get("agentId"), str) and obj.get("agentId", "").strip():
            agent_id = sanitize_id(obj["agentId"], max_length=64) or None
            is_sidechain = True
        if parent_sid is None and isinstance(obj.get("sessionId"), str) and obj.get("sessionId", "").strip():
            parent_sid = sanitize_id(obj["sessionId"], max_length=64) or None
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

    def _turn_start_info() -> tuple[datetime | None, bool]:
        return _find_turn_started_with_boundary(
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
                    has_turn_boundary=True,
                )
            continue
        if rec_type == "assistant":
            message = obj.get("message")
            if not isinstance(message, dict):
                started_at, has_boundary = _turn_start_info()
                return _LogTailState(
                    kind="thinking", detail="思考中",
                    is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                    started_at=started_at, has_turn_boundary=has_boundary,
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
                started_at, has_boundary = _turn_start_info()
                return _LogTailState(
                    kind="tool", detail=detail,
                    is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                    started_at=started_at, has_turn_boundary=has_boundary,
                )
            if stop_reason in ("end_turn", "stop_sequence"):
                return _LogTailState(
                    kind="completed", detail="回合已完成",
                    is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                    has_turn_boundary=True,
                )
            started_at, has_boundary = _turn_start_info()
            return _LogTailState(
                kind="thinking", detail="思考中",
                is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                started_at=started_at, has_turn_boundary=has_boundary,
            )
        if rec_type in _CLAUDE_ACTIVE_TYPES:
            started_at, has_boundary = _turn_start_info()
            return _LogTailState(
                kind="thinking", detail="思考中",
                is_subagent=is_sidechain, parent_session_id=parent_sid, subagent_id=sub_id,
                started_at=started_at, has_turn_boundary=has_boundary,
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
    def _turn_start_info() -> tuple[datetime | None, bool]:
        return _find_turn_started_with_boundary(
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
                return _LogTailState(kind="completed", detail="回合已完成", has_turn_boundary=True)
            if ptype in _CODEX_THINKING_EVENT_PAYLOADS:
                started_at, has_boundary = _turn_start_info()
                return _LogTailState(
                    kind="thinking", detail="思考中", started_at=started_at, has_turn_boundary=has_boundary,
                )
        elif rec_type == "response_item":
            if ptype in _CODEX_TOOL_PAYLOADS:
                raw_name = payload.get("name", "") if isinstance(payload, dict) else ""
                tool_name = sanitize_detail(raw_name, max_length=28)
                detail = f"执行 {tool_name}" if tool_name else "执行工具"
                started_at, has_boundary = _turn_start_info()
                return _LogTailState(
                    kind="tool", detail=detail, started_at=started_at, has_turn_boundary=has_boundary,
                )
            if ptype in _CODEX_THINKING_RESPONSE_PAYLOADS:
                started_at, has_boundary = _turn_start_info()
                return _LogTailState(
                    kind="thinking", detail="思考中", started_at=started_at, has_turn_boundary=has_boundary,
                )
            if ptype == "message":
                if isinstance(payload, dict) and payload.get("role") == "assistant":
                    started_at, has_boundary = _turn_start_info()
                    return _LogTailState(
                        kind="message", detail="回复中", started_at=started_at, has_turn_boundary=has_boundary,
                    )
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
                return _LogTailState(kind="completed", detail="回合已完成", has_turn_boundary=True)
            started_at, has_boundary = _find_turn_started_with_boundary(
                records,
                is_boundary=_is_antigravity_completed_record,
                is_turn_start=_is_antigravity_turn_start,
            )
            if has_tools:
                return _LogTailState(
                    kind="tool", detail="执行工具", started_at=started_at, has_turn_boundary=has_boundary,
                )
            return _LogTailState(
                kind="thinking", detail="思考中", started_at=started_at, has_turn_boundary=has_boundary,
            )
        if rec_type in ("GENERIC", "USER_INPUT"):
            started_at, has_boundary = _find_turn_started_with_boundary(
                records,
                is_boundary=_is_antigravity_completed_record,
                is_turn_start=_is_antigravity_turn_start,
            )
            return _LogTailState(
                kind="thinking", detail="思考中", started_at=started_at, has_turn_boundary=has_boundary,
            )
    return None


def parse_codex_head_meta(records: list[dict[str, Any]], fallback_stem: str) -> _SessionLineage:
    for obj in records:
        if str(obj.get("type") or "").strip() != "session_meta":
            continue
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            break
        canonical_sid = sanitize_id(payload.get("id", ""), max_length=64) or None
        source = payload.get("source")
        forked_from = sanitize_id(payload.get("forked_from_id", ""), max_length=64) or None
        if isinstance(source, dict) and "subagent" in source:
            sub_val = source.get("subagent")
            spawn = sub_val.get("thread_spawn") if isinstance(sub_val, dict) else None
            parent_sid = None
            sub_type = ""
            if isinstance(spawn, dict):
                parent_sid = sanitize_id(spawn.get("parent_thread_id", ""), max_length=64) or None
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


_GENERIC_CHAT_ROLES = frozenset(("user", "assistant", "system", "tool", "model", "developer"))
_AGY_SYSTEM_SENDER_RE = re.compile(
    r"(?m)^\s*\[Message\]\s+timestamp=[^\n]*\bsender=([A-Za-z0-9_-]{8,64})\b"
)
_AGY_CREATED_SUBAGENT_HEADER_RE = re.compile(
    r"^(?:\s*(?:Created|Completed)\s+At:[^\n]*\n)*\s*Created the following subagent:"
)
_AGY_CREATED_SUBAGENT_RE = re.compile(
    r'Created the following subagent:[\s\S]{0,1024}?"conversation(?:Id|_id)"\s*:\s*"([A-Za-z0-9._-]{4,64})"'
)
_AGY_CONV_ID_RE = re.compile(r"[A-Za-z0-9._-]{4,64}")


def parse_antigravity_head_meta(records: list[dict[str, Any]], conv_id: str) -> _SessionLineage:
    is_sub = False
    parent_sid: str | None = None
    explicit_parent = False
    sub_type = ""
    has_explicit_user = any(
        str(obj.get("type") or "").strip() == "USER_INPUT"
        and str(obj.get("source") or "").strip().upper() == "USER_EXPLICIT"
        for obj in records
    )
    msg_sender: str | None = None
    for obj in records[:8]:
        for pkey in ("parent_conversation_id", "parent_session_id", "parentConversationId"):
            val = obj.get(pkey)
            if isinstance(val, str) and val.strip():
                parent_sid = sanitize_id(val, max_length=64) or None
                is_sub = True
                explicit_parent = True
        for tkey in ("subagent_type", "subagentType", "role"):
            val = obj.get(tkey)
            if isinstance(val, str) and val.strip():
                if tkey == "role" and (val.strip().lower() in _GENERIC_CHAT_ROLES or sub_type):
                    continue
                sub_type = sanitize_detail(val, max_length=28)
        rec_type = str(obj.get("type") or "").strip()
        src = str(obj.get("source") or "").strip().upper()
        if rec_type == "USER_INPUT":
            if src != "USER_EXPLICIT" and src and any(k in src for k in ("SUBAGENT", "AGENT", "DELEGAT")):
                is_sub = True
        if msg_sender is None and (rec_type == "SYSTEM_MESSAGE" or src in ("SYSTEM", "SYSTEM_SDK")):
            content = obj.get("content")
            if isinstance(content, str):
                match = _AGY_SYSTEM_SENDER_RE.search(content)
                if match:
                    cand_sender = sanitize_id(match.group(1), max_length=64) or None
                    if cand_sender and cand_sender != conv_id:
                        msg_sender = cand_sender
    if not has_explicit_user and msg_sender:
        is_sub = True
        if not parent_sid:
            parent_sid = msg_sender
    return _SessionLineage(
        is_subagent=is_sub,
        parent_session_id=parent_sid,
        subagent_id=conv_id if is_sub else None,
        subagent_type=sub_type,
        has_explicit_user=has_explicit_user,
        explicit_parent=explicit_parent,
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


def _extract_created_subagent(raw_text: str) -> tuple[str, str]:
    header_match = _AGY_CREATED_SUBAGENT_HEADER_RE.match(raw_text)
    if header_match is None:
        return "", ""
    after = raw_text[header_match.end():]
    sub_conv = ""
    json_role = ""
    brace = after.find("{")
    if 0 <= brace <= 64:
        try:
            payload, _ = json.JSONDecoder().raw_decode(after, brace)
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            raw_cid = payload.get("conversationId") or payload.get("conversation_id")
            if isinstance(raw_cid, str) and _AGY_CONV_ID_RE.fullmatch(raw_cid.strip()):
                sub_conv = sanitize_id(raw_cid, max_length=64)
            raw_role = payload.get("role") or payload.get("Role")
            if isinstance(raw_role, str) and raw_role.strip().lower() not in _GENERIC_CHAT_ROLES:
                json_role = sanitize_detail(raw_role, max_length=28)
    if not sub_conv:
        match = _AGY_CREATED_SUBAGENT_RE.search(raw_text, max(0, header_match.end() - 32))
        if match:
            sub_conv = sanitize_id(match.group(1), max_length=64)
    return sub_conv, json_role


_AGY_MENTION_ID_RE = re.compile(
    r"\b(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|conv-[A-Za-z0-9._-]+)\b"
)


def cap_recent_dict(mapping: dict[str, _V], limit: int = 256) -> dict[str, _V]:
    """Retain at most the ``limit`` most recently inserted entries."""
    if len(mapping) <= limit:
        return mapping
    return dict(list(mapping.items())[-limit:])


def merge_recent_dict(
    existing: dict[str, _V],
    updates: dict[str, _V],
    limit: int = 256,
) -> dict[str, _V]:
    """Merge ``updates`` into ``existing`` and retain at most ``limit`` most recent entries."""
    if not updates:
        return cap_recent_dict(existing, limit)
    merged = dict(existing)
    for key, val in updates.items():
        merged.pop(key, None)
        merged[key] = val
    return cap_recent_dict(merged, limit)


def parse_antigravity_tail(
    raw_tail: bytes,
    *,
    skip_first_partial: bool,
    base_offset: int = 0,
) -> tuple[
    list[dict[str, Any]],
    tuple[tuple[int, str], ...],
    dict[str, str],
    dict[str, int],
]:
    """Single-pass decode of Antigravity tail JSONL returning records, invocations, links, and conv mentions."""
    records: list[dict[str, Any]] = []
    invocations: list[tuple[int, str]] = []
    explicit_links: dict[str, str] = {}
    mentioned_convs: dict[str, int] = {}
    if not raw_tail:
        return records, (), explicit_links, mentioned_convs

    offset = max(0, base_offset)
    lines = raw_tail.splitlines(keepends=True)
    if skip_first_partial and len(lines) > 1:
        offset += len(lines[0])
        lines = lines[1:]
    pending_roles: deque[tuple[str | None, str]] = deque()
    pending_by_id: dict[str, str] = {}
    for raw_line in lines:
        line_end = offset + len(raw_line)
        stripped = raw_line.strip()
        offset = line_end
        if not stripped:
            continue
        decoded_line = stripped.decode("utf-8", errors="replace")
        for m in _AGY_MENTION_ID_RE.finditer(decoded_line):
            mentioned_convs.setdefault(m.group(0), line_end)
        try:
            obj = json.loads(decoded_line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        records.append(obj)
        rec_type = str(obj.get("type") or "").strip()
        if rec_type == "PLANNER_RESPONSE":
            turn_invocations: list[tuple[str | None, str]] = []
            for tc in (obj.get("tool_calls") or obj.get("toolCalls") or ()):
                if isinstance(tc, dict) and tc.get("name") == "invoke_subagent":
                    args = tc.get("args")
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except ValueError:
                            args = None
                    role_hint = ""
                    if isinstance(args, dict):
                        role_hint = _unquote_json_str(args.get("Role")) or _unquote_json_str(args.get("TypeName"))
                    raw_tc_id = tc.get("id") or tc.get("tool_call_id") or tc.get("toolCallId")
                    tc_id = raw_tc_id.strip() if isinstance(raw_tc_id, str) and raw_tc_id.strip() else None
                    invocations.append((line_end, role_hint))
                    turn_invocations.append((tc_id, role_hint))
            if turn_invocations:
                pending_roles.extend(turn_invocations)
                for tc_id, role_hint in turn_invocations:
                    if tc_id:
                        pending_by_id[tc_id] = role_hint
        elif rec_type == "USER_INPUT":
            pending_roles.clear()
            pending_by_id.clear()
        elif rec_type == "GENERIC":
            raw_text = obj.get("content") if isinstance(obj.get("content"), str) else obj.get("text")
            if isinstance(raw_text, str):
                sub_conv, json_role = _extract_created_subagent(raw_text)
                if sub_conv:
                    raw_res_id = obj.get("tool_call_id") or obj.get("toolCallId") or obj.get("call_id") or obj.get("id")
                    res_id = raw_res_id.strip() if isinstance(raw_res_id, str) and raw_res_id.strip() else None
                    role_hint = ""
                    if res_id and res_id in pending_by_id:
                        role_hint = pending_by_id.pop(res_id) or json_role
                        for idx, (cid, _) in enumerate(pending_roles):
                            if cid == res_id:
                                del pending_roles[idx]
                                break
                    elif json_role:
                        role_hint = json_role
                        for idx, (cid, pr) in enumerate(pending_roles):
                            if pr == json_role:
                                del pending_roles[idx]
                                if cid:
                                    pending_by_id.pop(cid, None)
                                break
                    elif pending_roles:
                        cid, role_hint = pending_roles.popleft()
                        if cid:
                            pending_by_id.pop(cid, None)
                    explicit_links[sub_conv] = role_hint or explicit_links.get(sub_conv, "")
    return records, tuple(invocations), explicit_links, mentioned_convs


def parse_antigravity_subagent_links(
    raw_tail: bytes,
    *,
    skip_first_partial: bool,
) -> tuple[tuple[tuple[int, str], ...], dict[str, str]]:
    _, invocations, explicit_links, _ = parse_antigravity_tail(
        raw_tail, skip_first_partial=skip_first_partial
    )
    return invocations, explicit_links


def parse_antigravity_invocations(
    raw_tail: bytes,
    *,
    skip_first_partial: bool,
) -> tuple[tuple[int, str], ...]:
    return parse_antigravity_subagent_links(raw_tail, skip_first_partial=skip_first_partial)[0]
