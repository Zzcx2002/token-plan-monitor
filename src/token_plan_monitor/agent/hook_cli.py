"""Fast CLI entrypoint and payload parsers for local agent hooks."""
from __future__ import annotations

import argparse
import codecs
import json
import logging
import os
import plistlib
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from ..core.paths import data_directory, is_frozen
from .hooks import (
    CLAUDE_HOOK_MARKER,
    MAX_HOOK_STDIN_BYTES,
    _safe_filename_part,
    write_hook_event,
)
from .models import AGENT_PHASES, sanitize_detail, sanitize_id

logger = logging.getLogger(__name__)

_ALLOWED_TOP_KEYS = frozenset({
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
    "isSubagent",
    "is_subagent",
})
_SENSITIVE_SKIP_KEYS = frozenset({
    "tool_input", "tool_response", "toolResponse", "tool_output",
    "response", "input", "content", "prompt",
    "messages", "arguments", "args", "output", "result",
})
MAX_HOOK_STREAM_BYTES = 16 * 1024 * 1024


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
    session_id_missing: bool = False


def _first_str(*values: Any) -> str:
    for value in values:
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned:
                return cleaned
    return ""


def _skip_ws(text: str, idx: int) -> int:
    n = len(text)
    while idx < n and text[idx] in " \t\r\n":
        idx += 1
    return idx


def _skip_json_string(text: str, idx: int) -> int:
    n = len(text)
    idx += 1  # opening quote
    while idx < n:
        ch = text[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == '"':
            return idx + 1
        idx += 1
    return n


def _skip_json_value(text: str, idx: int) -> int:
    n = len(text)
    idx = _skip_ws(text, idx)
    if idx >= n:
        return n
    ch = text[idx]
    if ch == '"':
        return _skip_json_string(text, idx)
    if ch in "{[":
        depth = 1
        idx += 1
        while idx < n and depth > 0:
            c = text[idx]
            if c == '"':
                idx = _skip_json_string(text, idx)
                continue
            if c in "{[":
                depth += 1
            elif c in "}]":
                depth -= 1
            idx += 1
        return idx
    while idx < n and text[idx] not in ",}] \t\r\n":
        idx += 1
    return idx


def _scan_object_fields(
    text: str,
    start_idx: int,
    allowed_keys: frozenset[str],
    *,
    allow_tool_call: bool = False,
) -> tuple[dict[str, Any], int]:
    """Scan a (possibly truncated) JSON object at top-level without retaining nested payloads."""
    extracted: dict[str, Any] = {}
    n = len(text)
    decoder = json.JSONDecoder()
    idx = _skip_ws(text, start_idx)
    if idx >= n or text[idx] != "{":
        return extracted, idx
    idx += 1
    while idx < n:
        idx = _skip_ws(text, idx)
        if idx >= n:
            break
        if text[idx] == ",":
            idx += 1
            continue
        if text[idx] == "}":
            return extracted, idx + 1
        if text[idx] != '"':
            break
        try:
            key, idx = decoder.raw_decode(text, idx)
        except ValueError:
            break
        if not isinstance(key, str):
            break
        idx = _skip_ws(text, idx)
        if idx >= n or text[idx] != ":":
            break
        idx = _skip_ws(text, idx + 1)
        if idx >= n:
            break

        if key in _SENSITIVE_SKIP_KEYS:
            idx = _skip_json_value(text, idx)
            continue

        if allow_tool_call and key == "toolCall" and text[idx] == "{":
            sub_fields, idx = _scan_object_fields(text, idx, frozenset({"name"}), allow_tool_call=False)
            if "name" in sub_fields:
                extracted["toolCall"] = {"name": sub_fields["name"]}
            continue

        if key in allowed_keys:
            ch = text[idx]
            if ch == '"':
                try:
                    val, idx = decoder.raw_decode(text, idx)
                except ValueError:
                    break
                if isinstance(val, str):
                    extracted[key] = val
                continue
            if text.startswith("true", idx) and (idx + 4 == n or text[idx + 4] in ",}] \t\r\n"):
                extracted[key] = True
                idx += 4
                continue
            if text.startswith("false", idx) and (idx + 5 == n or text[idx + 5] in ",}] \t\r\n"):
                extracted[key] = False
                idx += 5
                continue

        idx = _skip_json_value(text, idx)
    return extracted, idx


def _extract_partial_json_fields(raw_text: str) -> dict[str, Any]:
    brace = raw_text.find("{")
    if brace == -1:
        return {}
    extracted, _ = _scan_object_fields(raw_text, brace, _ALLOWED_TOP_KEYS, allow_tool_call=True)
    return extracted


def _stream_compact_json(first_text: str, read_chunk: Callable[[], str]) -> tuple[str, bool]:
    """Stream chunks, replacing >512-char JSON strings with ``""`` to preserve trailing keys."""
    out: list[str] = []
    out_len = 0
    total_read = len(first_text)
    in_str = False
    escaped = False
    str_buf: list[str] = []
    str_len = 0
    chunk = first_text
    while chunk:
        pos = 0
        n = len(chunk)
        while pos < n:
            if not in_str:
                q = chunk.find('"', pos)
                seg = chunk[pos : q + 1] if q != -1 else chunk[pos:]
                if out_len + len(seg) > MAX_HOOK_STDIN_BYTES:
                    return "".join(out), True
                out.append(seg)
                out_len += len(seg)
                if q == -1:
                    break
                in_str = True
                str_buf = []
                str_len = 0
                pos = q + 1
            else:
                if escaped:
                    escaped = False
                    if str_len <= 512:
                        str_buf.append(chunk[pos])
                        str_len += 1
                    pos += 1
                    continue
                q = chunk.find('"', pos)
                b = chunk.find("\\", pos)
                if b != -1 and (q == -1 or b < q):
                    if b == n - 1:
                        if str_len <= 512:
                            str_buf.append(chunk[pos:b] + "\\")
                            str_len += b - pos + 1
                        escaped = True
                        break
                    if str_len <= 512:
                        seg = chunk[pos : b + 2]
                        str_buf.append(seg)
                        str_len += len(seg)
                    pos = b + 2
                elif q != -1:
                    if str_len + (q - pos) <= 512:
                        s_part = "".join(str_buf) + chunk[pos:q] + '"'
                        if out_len + len(s_part) > MAX_HOOK_STDIN_BYTES:
                            return "".join(out), True
                        out.append(s_part)
                        out_len += len(s_part)
                    else:
                        if out_len + 1 > MAX_HOOK_STDIN_BYTES:
                            return "".join(out), True
                        out.append('"')
                        out_len += 1
                    in_str = False
                    str_buf = []
                    pos = q + 1
                else:
                    if str_len <= 512:
                        if str_len + (n - pos) <= 512:
                            str_buf.append(chunk[pos:])
                        else:
                            str_buf.clear()
                        str_len += n - pos
                    break
        if total_read >= MAX_HOOK_STREAM_BYTES:
            return "".join(out), True
        chunk = read_chunk()
        total_read += len(chunk)
    return "".join(out), False


def _read_hook_stdin() -> tuple[str, bool]:
    """Read hook stdin, compacting oversized JSON strings so trailing keys survive."""
    if sys.stdin is None or sys.stdin.isatty():
        return "", False
    buf = getattr(sys.stdin, "buffer", None)
    if buf is not None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        first_bytes = buf.read(MAX_HOOK_STDIN_BYTES + 1)
        if len(first_bytes) <= MAX_HOOK_STDIN_BYTES:
            return decoder.decode(first_bytes, final=True), False
        first_text = decoder.decode(first_bytes, final=False)

        def _read_decoded_chunk() -> str:
            while raw := buf.read(65536):
                if text := decoder.decode(raw, final=False):
                    return text
            return decoder.decode(b"", final=True)

        return _stream_compact_json(first_text, _read_decoded_chunk)
    first_text = sys.stdin.read(MAX_HOOK_STDIN_BYTES + 1)
    if len(first_text) <= MAX_HOOK_STDIN_BYTES:
        return first_text, False
    return _stream_compact_json(first_text, lambda: sys.stdin.read(65536))


def parse_claude_hook_event(
    raw_stdin: str, *, event_override: str | None = None
) -> ParsedHookEvent:
    """Extract sanitized phase, detail, session, and subagent lineage from Claude Code hook JSON."""
    payload: dict[str, Any] = {}
    had_parse_error = False
    if raw_stdin and raw_stdin.strip():
        try:
            parsed = json.loads(raw_stdin)
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            had_parse_error = True
            payload = _extract_partial_json_fields(raw_stdin)

    event = _first_str(event_override, payload.get("hook_event_name"))
    tool_name = sanitize_detail(payload.get("tool_name", ""), max_length=28)
    raw_sid = payload.get("session_id")
    clean_sid = sanitize_id(raw_sid, max_length=64) if isinstance(raw_sid, str) else ""
    sid_missing = had_parse_error and not clean_sid
    session_id = clean_sid or "default"
    sub_id = sanitize_id(payload.get("agent_id", ""), max_length=64)
    sub_type = sanitize_detail(payload.get("agent_type", ""), max_length=28)

    if event in ("SubagentStart", "SubagentStop"):
        fallback_sub_id = (
            sub_id
            or sanitize_id(
                payload.get("subagent_id") or payload.get("tool_use_id") or payload.get("agent_type") or "",
                max_length=64,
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
            session_id_missing=sid_missing,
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
        phase, detail = "waiting_approval", (f"等待审批 · {tool_name}" if tool_name else "等待审批")
    elif event == "Notification":
        notif_type = _first_str(payload.get("notification_type"))
        if notif_type == "permission_prompt":
            phase, detail = "waiting_approval", "等待审批"
        elif notif_type == "idle_prompt":
            phase, detail = "idle", "等待中"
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
        session_id_missing=sid_missing,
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
    had_parse_error = False
    if raw_stdin and raw_stdin.strip():
        try:
            parsed = json.loads(raw_stdin)
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            had_parse_error = True
            payload = _extract_partial_json_fields(raw_stdin)

    event = _first_str(
        event_override,
        payload.get("hookEventName"),
        payload.get("hook_event_name"),
    )
    raw_sid = (
        payload.get("conversationId")
        or payload.get("session_id")
        or payload.get("sessionId")
        or ""
    )
    clean_sid = sanitize_id(raw_sid, max_length=64) if isinstance(raw_sid, str) else ""
    sid_missing = had_parse_error and not clean_sid
    session_id = clean_sid or "default"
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
    parent_sid = sanitize_id(raw_parent, max_length=64) or None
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
        sanitize_id(payload.get("subagentId") or payload.get("subagent_id") or "", max_length=64)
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
        session_id_missing=sid_missing,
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
    session_id = sanitize_id(payload.get("thread-id") or payload.get("session_id") or "codex", max_length=64) or "codex"
    if event == "agent-turn-complete":
        return "completed", "回合已完成", session_id
    return "running", "运行中", session_id


def _argv_is_antigravity(argv: Sequence[str]) -> bool:
    for idx, arg in enumerate(argv):
        if arg == "--agent" and idx + 1 < len(argv):
            return argv[idx + 1].strip().lower() == "antigravity"
        if arg.startswith("--agent="):
            return arg.split("=", 1)[1].strip().lower() == "antigravity"
    return False


def _emit_antigravity_ok() -> None:
    if sys.stdout is not None:
        try:
            sys.stdout.write("{}\n")
            sys.stdout.flush()
        except (OSError, AttributeError):
            pass


class _QuietArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise SystemExit(2)

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        raise SystemExit(status)


def try_dispatch_cli_hook(argv: Sequence[str] | None = None) -> int | None:
    """Dispatch ``agent-hook`` CLI invocations fast, returning exit code or ``None``."""
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] != "agent-hook":
        return None
    for log_name in ("token_plan_monitor", ""):
        target_log = logging.getLogger(log_name)
        if not target_log.handlers:
            target_log.addHandler(logging.NullHandler())
    hook_argv = list(args[1:])
    try:
        return handle_hook_cli(hook_argv)
    except Exception:
        if _argv_is_antigravity(hook_argv):
            _emit_antigravity_ok()
        return 0


def handle_hook_cli(
    argv: list[str],
    *,
    stdin_text: str | None = None,
    data_dir: Path | None = None,
) -> int:
    """Fast-path CLI handler: ``token-plan-monitor agent-hook ...``."""
    parser = _QuietArgumentParser(prog="token-plan-monitor agent-hook", add_help=False)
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
    is_antigravity = _argv_is_antigravity(argv)
    try:
        try:
            ns, _ = parser.parse_known_args(argv)
        except SystemExit:
            return 0

        target_dir = Path(ns.data_dir) if ns.data_dir else (data_dir or data_directory())
        agent_id = sanitize_id(ns.agent, max_length=64) or "claude_code"
        if not _safe_filename_part(agent_id, ""):
            agent_id = "claude_code"
        is_antigravity = is_antigravity or agent_id.lower() == "antigravity"

        session_id = ns.session or "default"
        phase = ns.phase.strip()
        detail = ns.detail.strip()
        is_subagent = bool(ns.subagent)
        parent_session_id = ns.parent_session.strip() or None
        subagent_id: str | None = (ns.session.strip() or "subagent") if is_subagent else None
        subagent_type = ns.subagent_type.strip()

        raw_stdin = stdin_text or ""
        stream_truncated = False
        if not phase and stdin_text is None and not (agent_id == "codex" and ns.extra):
            try:
                raw_stdin, stream_truncated = _read_hook_stdin()
            except (OSError, AttributeError, ValueError):
                raw_stdin = ""

        sid_missing_from_truncation = stream_truncated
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
                phase, parsed_detail, parsed_sid = parsed_ev.phase, parsed_ev.detail, parsed_ev.session_id
                sid_missing_from_truncation = sid_missing_from_truncation or parsed_ev.session_id_missing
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

        if sid_missing_from_truncation and not ns.session and session_id == "default":
            logger.debug("Skipping default hook state write after truncated payload without session_id")
            return 0

        try:
            write_hook_event(
                target_dir, agent_id=agent_id, phase=phase, session_id=session_id, detail=detail,
                pid=ns.pid if ns.pid > 0 else None, source=ns.source, is_subagent=is_subagent,
                parent_session_id=parent_session_id, subagent_id=subagent_id, subagent_type=subagent_type,
            )
        except Exception:
            logger.exception("Failed to write agent hook state")
    except Exception:
        logger.exception("Unexpected error in agent-hook CLI")
    finally:
        # Antigravity hooks fail closed unless stdout emits valid JSON with exit 0.
        if is_antigravity:
            _emit_antigravity_ok()
    return 0


def default_hook_argv(agent_id: str = "claude_code") -> list[str]:
    """Return argv list invoking this tool's fast hook entrypoint."""
    if is_frozen():
        if sys.platform == "win32" and os.name != "nt":
            return [sys.executable, "agent-hook", "--agent", agent_id, "--marker", CLAUDE_HOOK_MARKER]
        exe_path = Path(sys.executable).resolve()
        if sys.platform == "darwin" and exe_path.name == "python":
            candidates: list[str] = []
            info_plist = exe_path.parent.parent / "Info.plist"
            if info_plist.is_file():
                try:
                    with info_plist.open("rb") as handle:
                        plist_data = plistlib.load(handle)
                    bundle_exec = plist_data.get("CFBundleExecutable")
                    if isinstance(bundle_exec, str) and bundle_exec.strip():
                        candidates.append(bundle_exec.strip())
                except (OSError, plistlib.InvalidFileException, ValueError):
                    pass
            for fallback_name in ("TokenPlanMonitor", "app_launcher", "macos_launcher"):
                if fallback_name not in candidates:
                    candidates.append(fallback_name)
            for name in candidates:
                if Path(name).name != name:
                    continue
                sibling = exe_path.with_name(name)
                if sibling.is_file():
                    exe_path = sibling
                    break
        return [str(exe_path), "agent-hook", "--agent", agent_id, "--marker", CLAUDE_HOOK_MARKER]
    return [
        os.path.abspath(sys.executable), "-m", "token_plan_monitor",
        "agent-hook", "--agent", agent_id, "--marker", CLAUDE_HOOK_MARKER,
    ]


def default_hook_command(agent_id: str = "claude_code") -> str:
    """Return a shell-safe command invoking this tool's fast hook entrypoint."""
    argv = default_hook_argv(agent_id)
    if sys.platform == "win32":
        exe = argv[0].replace('"', '\\"')
        rest = subprocess.list2cmdline(argv[1:])
        return f'"{exe}" {rest}' if rest else f'"{exe}"'
    return shlex.join(argv)
