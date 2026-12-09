"""Fast CLI entrypoint and payload parsers for local agent hooks."""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.paths import data_directory, is_frozen
from .activity import AGENT_PHASES, sanitize_detail
from .hooks import (
    CLAUDE_HOOK_MARKER,
    MAX_HOOK_STDIN_BYTES,
    _safe_filename_part,
    write_hook_event,
)

logger = logging.getLogger(__name__)


_JSON_STRING_FIELD_RE = {
    key: re.compile(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"')
    for key in (
        "hook_event_name",
        "hookEventName",
        "tool_name",
        "toolName",
        "tool_use_id",
        "session_id",
        "sessionId",
        "conversationId",
        "notification_type",
        "agent_id",
        "transcript_path",
        "cwd",
        "subagent_id",
        "subagentId",
        "agent_type",
        "subagent_type",
        "subagentType",
        "role",
        "parentConversationId",
        "parent_conversation_id",
        "parentSessionId",
        "parent_session_id",
    )
}


@dataclass(frozen=True)
class ParsedHookEvent:
    """Sanitized structural outcome parsed from a local agent hook payload."""

    phase: str
    detail: str
    session_id: str
    is_subagent: bool = False
    parent_session_id: str | None = None
    subagent_id: str | None = None
    subagent_type: str = ""


def _first_str(*values: Any) -> str:
    for value in values:
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned:
                return cleaned
    return ""


def _extract_partial_json_fields(raw_text: str) -> dict[str, str]:
    extracted: dict[str, str] = {}
    for key, pattern in _JSON_STRING_FIELD_RE.items():
        match = pattern.search(raw_text)
        if match:
            try:
                extracted[key] = json.loads(f'"{match.group(1)}"')
            except ValueError:
                extracted[key] = match.group(1)
    return extracted


def parse_claude_hook_event(
    raw_stdin: str, *, event_override: str | None = None
) -> ParsedHookEvent:
    """Extract sanitized phase, detail, session, and subagent lineage from Claude Code hook JSON."""
    payload: dict[str, Any] = {}
    if raw_stdin and raw_stdin.strip():
        try:
            parsed = json.loads(raw_stdin)
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            payload = _extract_partial_json_fields(raw_stdin)

    event = _first_str(event_override, payload.get("hook_event_name"))
    tool_name = sanitize_detail(payload.get("tool_name", ""), max_length=28)
    session_id = sanitize_detail(payload.get("session_id", "default"), max_length=48) or "default"
    sub_id = sanitize_detail(payload.get("agent_id", ""), max_length=48)
    sub_type = sanitize_detail(payload.get("agent_type", ""), max_length=28)

    if event in ("SubagentStart", "SubagentStop"):
        fallback_sub_id = (
            sub_id
            or sanitize_detail(
                payload.get("subagent_id") or payload.get("tool_use_id") or payload.get("agent_type") or "",
                max_length=48,
            )
            or "subagent"
        )
        if event == "SubagentStart":
            phase = "running"
            detail = f"启动 {sub_type}" if sub_type else "子代理启动"
        else:
            phase = "completed"
            detail = "子代理已完成"
        return ParsedHookEvent(
            phase=phase,
            detail=detail,
            session_id=session_id,
            is_subagent=True,
            parent_session_id=session_id,
            subagent_id=fallback_sub_id,
            subagent_type=sub_type,
        )

    is_sub = bool(sub_id)
    parent_sid = session_id if is_sub else None
    resolved_sub_id = sub_id or None

    if event == "UserPromptSubmit":
        phase, detail = "running", "思考中"
    elif event == "PreToolUse":
        phase, detail = "running", (f"执行 {tool_name}" if tool_name else "执行工具")
    elif event in ("PostToolUse", "PostToolUseFailure"):
        phase, detail = "running", (f"处理 {tool_name} 结果" if tool_name else "处理结果")
    elif event == "PermissionRequest":
        phase, detail = "waiting_approval", (f"等待确认 · {tool_name}" if tool_name else "等待权限确认")
    elif event == "Notification":
        notif_type = _first_str(payload.get("notification_type"))
        if notif_type == "permission_prompt":
            phase, detail = "waiting_approval", "等待权限确认"
        elif notif_type == "idle_prompt":
            phase, detail = "idle", "等待输入"
        else:
            phase, detail = "running", "运行中"
    elif event in ("Stop", "TaskCompleted"):
        phase, detail = "completed", "任务已完成"
    elif event == "SessionEnd":
        phase, detail = "remove", ""
    else:
        phase, detail = "running", (f"执行 {tool_name}" if tool_name else "运行中")

    return ParsedHookEvent(
        phase=phase,
        detail=detail,
        session_id=session_id,
        is_subagent=is_sub,
        parent_session_id=parent_sid,
        subagent_id=resolved_sub_id,
        subagent_type=sub_type,
    )


def parse_claude_hook_payload(
    raw_stdin: str, *, event_override: str | None = None
) -> tuple[str, str, str]:
    """Extract (phase, detail, session_id) from a Claude Code hook JSON stdin."""
    parsed = parse_claude_hook_event(raw_stdin, event_override=event_override)
    return parsed.phase, parsed.detail, parsed.session_id


def parse_antigravity_hook_event(
    raw_stdin: str, *, event_override: str | None = None
) -> ParsedHookEvent:
    """Extract sanitized phase, detail, and conversationId from Antigravity hook JSON."""
    payload: dict[str, Any] = {}
    if raw_stdin and raw_stdin.strip():
        try:
            parsed = json.loads(raw_stdin)
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            payload = _extract_partial_json_fields(raw_stdin)

    event = _first_str(
        event_override,
        payload.get("hookEventName"),
        payload.get("hook_event_name"),
    )
    session_id = (
        sanitize_detail(
            payload.get("conversationId")
            or payload.get("session_id")
            or payload.get("sessionId")
            or "default",
            max_length=48,
        )
        or "default"
    )
    tool_call = payload.get("toolCall")
    raw_tool = tool_call.get("name", "") if isinstance(tool_call, dict) else (
        payload.get("tool_name") or payload.get("toolName") or ""
    )
    tool_name = sanitize_detail(raw_tool, max_length=28)

    if event in ("PreInvocation", "PostInvocation", "PostToolUse"):
        phase, detail = "running", "思考中"
    elif event == "PreToolUse":
        phase, detail = "running", (f"执行 {tool_name}" if tool_name else "执行工具")
    elif event == "Stop":
        phase, detail = "completed", "回合已完成"
    else:
        phase, detail = "running", (f"执行 {tool_name}" if tool_name else "运行中")

    raw_parent = (
        payload.get("parentConversationId")
        or payload.get("parent_conversation_id")
        or payload.get("parentSessionId")
        or payload.get("parent_session_id")
        or ""
    )
    parent_sid = sanitize_detail(raw_parent, max_length=64) or None
    raw_sub_type = (
        payload.get("subagentType")
        or payload.get("subagent_type")
        or payload.get("role")
        or ""
    )
    sub_type = sanitize_detail(raw_sub_type, max_length=28)
    explicit_sub = payload.get("isSubagent") is True or payload.get("is_subagent") is True
    is_sub = bool(parent_sid) or explicit_sub
    sub_id = (
        sanitize_detail(payload.get("subagentId") or payload.get("subagent_id") or "", max_length=48)
        or session_id
        if is_sub
        else None
    )

    return ParsedHookEvent(
        phase=phase,
        detail=detail,
        session_id=session_id,
        is_subagent=is_sub,
        parent_session_id=parent_sid,
        subagent_id=sub_id,
        subagent_type=sub_type,
    )


def parse_codex_hook_payload(
    raw_arg: str, *, event_override: str | None = None
) -> tuple[str, str, str]:
    """Extract (phase, detail, session_id) from Codex notify JSON if provided."""
    payload: dict[str, Any] = {}
    if raw_arg and raw_arg.strip():
        try:
            parsed = json.loads(raw_arg)
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            payload = {}
    event = _first_str(event_override, payload.get("type"))
    session_id = sanitize_detail(payload.get("thread-id") or payload.get("session_id") or "codex", max_length=48) or "codex"
    if event == "agent-turn-complete":
        return "completed", "回合已完成", session_id
    return "running", "运行中", session_id


def handle_hook_cli(
    argv: list[str],
    *,
    stdin_text: str | None = None,
    data_dir: Path | None = None,
) -> int:
    """Fast-path CLI handler: ``token-plan-monitor agent-hook ...``."""
    parser = argparse.ArgumentParser(prog="token-plan-monitor agent-hook", add_help=False)
    parser.add_argument("--agent", default="claude_code")
    parser.add_argument("--event", default="")
    parser.add_argument("--phase", default="")
    parser.add_argument("--session", default="")
    parser.add_argument("--detail", default="")
    parser.add_argument("--pid", type=int, default=0)
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--source", default="hook")
    parser.add_argument("--marker", default="")
    parser.add_argument("--subagent", action="store_true", default=False)
    parser.add_argument("--parent-session", default="")
    parser.add_argument("--subagent-type", default="")
    parser.add_argument("extra", nargs="*")
    try:
        ns, _ = parser.parse_known_args(argv)
    except SystemExit:
        return 0

    raw_stdin = stdin_text
    if raw_stdin is None:
        try:
            if sys.stdin is not None and not sys.stdin.isatty():
                raw_stdin = sys.stdin.read(MAX_HOOK_STDIN_BYTES)
            else:
                raw_stdin = ""
        except (OSError, AttributeError, ValueError):
            raw_stdin = ""

    target_dir = Path(ns.data_dir) if ns.data_dir else (data_dir or data_directory())
    agent_id = _safe_filename_part(ns.agent, "claude_code")
    is_antigravity = agent_id == "antigravity"
    try:
        session_id = ns.session or "default"
        phase = ns.phase.strip()
        detail = ns.detail.strip()
        is_subagent = bool(ns.subagent)
        parent_session_id = ns.parent_session.strip() or None
        subagent_id: str | None = (ns.session.strip() or "subagent") if is_subagent else None
        subagent_type = ns.subagent_type.strip()

        if not phase:
            if agent_id == "codex":
                extra_json = ns.extra[-1] if ns.extra else raw_stdin
                phase, parsed_detail, parsed_sid = parse_codex_hook_payload(
                    extra_json, event_override=ns.event or None
                )
            else:
                parsed_ev = (
                    parse_antigravity_hook_event(raw_stdin, event_override=ns.event or None)
                    if is_antigravity
                    else parse_claude_hook_event(raw_stdin, event_override=ns.event or None)
                )
                phase = parsed_ev.phase
                parsed_detail = parsed_ev.detail
                parsed_sid = parsed_ev.session_id
                if parsed_ev.is_subagent:
                    is_subagent = True
                    if parent_session_id is None:
                        parent_session_id = parsed_ev.parent_session_id
                    if subagent_id is None or subagent_id == "subagent":
                        subagent_id = parsed_ev.subagent_id
                    if not subagent_type:
                        subagent_type = parsed_ev.subagent_type
            if not detail:
                detail = parsed_detail
            if not ns.session:
                session_id = parsed_sid
        elif phase not in (*AGENT_PHASES, "remove"):
            return 0

        try:
            write_hook_event(
                target_dir,
                agent_id=agent_id,
                phase=phase,
                session_id=session_id,
                detail=detail,
                pid=ns.pid if ns.pid > 0 else None,
                source=ns.source,
                is_subagent=is_subagent,
                parent_session_id=parent_session_id,
                subagent_id=subagent_id,
                subagent_type=subagent_type,
            )
        except Exception:
            logger.exception("Failed to write agent hook state")
    finally:
        # Antigravity hooks fail closed unless stdout emits valid JSON with exit 0.
        if is_antigravity and sys.stdout is not None:
            try:
                sys.stdout.write("{}\n")
                sys.stdout.flush()
            except (OSError, AttributeError):
                pass
    return 0


def default_hook_argv(agent_id: str = "claude_code") -> list[str]:
    """Return argv list invoking this tool's fast hook entrypoint."""
    if is_frozen():
        exe_path = Path(sys.executable).resolve()
        if sys.platform == "darwin" and exe_path.name == "python":
            sibling = exe_path.with_name("TokenPlanMonitor")
            if sibling.is_file():
                exe_path = sibling
        return [str(exe_path), "agent-hook", "--agent", agent_id, "--marker", CLAUDE_HOOK_MARKER]
    return [
        os.path.abspath(sys.executable),
        "-m",
        "token_plan_monitor",
        "agent-hook",
        "--agent",
        agent_id,
        "--marker",
        CLAUDE_HOOK_MARKER,
    ]


def default_hook_command(agent_id: str = "claude_code") -> str:
    """Return a shell-safe command invoking this tool's fast hook entrypoint."""
    argv = default_hook_argv(agent_id)
    if sys.platform == "win32":
        return subprocess.list2cmdline(argv)
    return shlex.join(argv)
