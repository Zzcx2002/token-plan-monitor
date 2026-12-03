"""Local agent hook state protocol and fast CLI entrypoint.

Privacy & safety invariants:
- Hook payloads are sanitized to ``agent_id``, ``session_id``, ``phase``,
  short sanitized ``detail`` (tool/event name only), ``pid``, and timestamp.
- Conversation prompts, tool arguments, source code, and secrets are NEVER read
  or persisted.
- State files live under ``<data_dir>/agent-state/`` with owner-only (0600)
  permissions, atomic write-and-replace, and symlink checks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .agent_activity import (
    AGENT_PHASES,
    AgentSession,
    agent_display_label,
    sanitize_detail,
)
from .models import datetime_from_iso, datetime_to_iso
from .paths import data_directory, is_frozen

logger = logging.getLogger(__name__)

HOOK_SCHEMA_VERSION = 1
MAX_STATE_FILE_BYTES = 4096
MAX_HOOK_STDIN_BYTES = 256 * 1024
HOOK_RUNNING_TTL_SECONDS = 120.0
HOOK_COMPLETED_TTL_SECONDS = 12.0
HOOK_WAITING_TTL_SECONDS = 600.0
CLAUDE_HOOK_MARKER = "token-plan-monitor-agent-hook"

_SAFE_TOKEN = re.compile(r"[^A-Za-z0-9._-]+")
_SHELL_WRAPPERS = frozenset({
    "sh", "bash", "zsh", "fish", "dash", "ksh", "csh", "tcsh",
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
})


def _resolve_ancestor_pid() -> int | None:
    """Resolve the nearest non-shell ancestor PID so subshell wrappers don't orphan hook files."""
    if sys.platform == "win32":
        return None
    try:
        proc = subprocess.run(
            ["ps", "-eo", "pid=,ppid=,comm="],
            capture_output=True,
            text=True,
            timeout=0.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    parent_map: dict[int, tuple[int, str]] = {}
    for line in proc.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        try:
            pid_val = int(parts[0])
            ppid_val = int(parts[1])
        except ValueError:
            continue
        comm_base = Path(parts[2].strip()).name.lower()
        parent_map[pid_val] = (ppid_val, comm_base)

    cur = os.getppid()
    for _ in range(8):
        if cur <= 1:
            return None
        info = parent_map.get(cur)
        if info is None:
            return None
        ppid_val, comm_base = info
        if comm_base not in _SHELL_WRAPPERS:
            return cur
        cur = ppid_val
    return None


def agent_state_dir(data_dir: Path | None = None) -> Path:
    return (data_dir or data_directory()) / "agent-state"


def _safe_filename_part(value: str, fallback: str) -> str:
    cleaned = _SAFE_TOKEN.sub("-", (value or "").strip()).strip("-")
    return (cleaned[:48] if cleaned else fallback)


def _state_filename(agent_id: str, session_id: str) -> str:
    safe_agent = _safe_filename_part(agent_id, "agent")
    digest = hashlib.sha256((session_id or "default").encode("utf-8")).hexdigest()[:12]
    safe_sess = _safe_filename_part(session_id, "default")[:20]
    return f"{safe_agent}__{safe_sess}__{digest}.json"


def _is_unsafe_path(path: Path) -> bool:
    try:
        return path.is_symlink()
    except OSError:
        return True


def _cleanup_child_subagent_files(state_dir: Path, safe_agent: str, clean_sid: str) -> None:
    """Remove subagent state files linked to ``clean_sid`` when the parent exits."""
    try:
        for entry in state_dir.iterdir():
            if entry.suffix != ".json" or entry.name.startswith(".") or _is_unsafe_path(entry):
                continue
            try:
                if entry.stat().st_size > MAX_STATE_FILE_BYTES:
                    continue
                doc = json.loads(entry.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError):
                continue
            if (
                isinstance(doc, dict)
                and doc.get("agent_id") == safe_agent
                and doc.get("is_subagent") is True
                and doc.get("parent_session_id") == clean_sid
            ):
                try:
                    entry.unlink(missing_ok=True)
                except OSError:
                    pass
    except OSError:
        pass


def write_hook_event(
    data_dir: Path,
    *,
    agent_id: str,
    phase: str,
    session_id: str = "default",
    detail: str = "",
    pid: int | None = None,
    source: str = "hook",
    now: datetime | None = None,
    is_subagent: bool = False,
    parent_session_id: str | None = None,
    subagent_id: str | None = None,
    subagent_type: str = "",
) -> Path | None:
    """Atomically write or remove a local agent-state JSON document."""
    safe_agent = _safe_filename_part(agent_id, "")
    if not safe_agent:
        raise ValueError("agent_id must not be empty")
    if phase not in (*AGENT_PHASES, "remove"):
        raise ValueError(f"Unsupported hook phase: {phase}")
    if source not in ("hook", "state_file"):
        source = "hook"

    state_dir = agent_state_dir(data_dir)
    if _is_unsafe_path(state_dir):
        logger.warning("Refusing to write agent state into symlinked directory: %s", state_dir)
        return None
    state_dir.mkdir(parents=True, exist_ok=True)
    clean_parent_sid = sanitize_detail(parent_session_id or session_id or "default", max_length=64) or "default"
    clean_sub_id = sanitize_detail(subagent_id or "", max_length=64) or None
    clean_sub_type = sanitize_detail(subagent_type, max_length=28)
    is_sub = bool(is_subagent)
    file_session_key = (
        f"{clean_parent_sid}__sub__{clean_sub_id or 'subagent'}"
        if is_sub
        else (session_id or "default")
    )
    target = state_dir / _state_filename(safe_agent, file_session_key)
    if _is_unsafe_path(target):
        logger.warning("Refusing to overwrite symlinked state file: %s", target)
        return None

    if phase == "remove":
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        if not is_sub:
            clean_sid = sanitize_detail(session_id or "default", max_length=64) or "default"
            _cleanup_child_subagent_files(state_dir, safe_agent, clean_sid)
        return None

    now_utc = now.astimezone(UTC) if now and now.tzinfo else (now.replace(tzinfo=UTC) if now else datetime.now(UTC))
    started_at: datetime | None = None
    if target.exists():
        try:
            if target.stat().st_size <= MAX_STATE_FILE_BYTES:
                existing = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    if existing.get("phase") in ("running", "waiting_approval"):
                        started_at = datetime_from_iso(existing.get("started_at"))
                    if is_sub and not clean_sub_type and isinstance(existing.get("subagent_type"), str):
                        clean_sub_type = sanitize_detail(existing["subagent_type"], max_length=28)
        except Exception:
            started_at = None
    if started_at is None and phase in ("running", "waiting_approval"):
        started_at = now_utc

    resolved_pid = (
        pid
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
        else _resolve_ancestor_pid()
    )
    payload: dict[str, Any] = {
        "schema_version": HOOK_SCHEMA_VERSION,
        "agent_id": safe_agent,
        "session_id": sanitize_detail(session_id or "default", max_length=64) or "default",
        "phase": phase,
        "source": source,
        "detail": sanitize_detail(detail, max_length=60),
        "pid": resolved_pid,
        "started_at": datetime_to_iso(started_at),
        "updated_at": datetime_to_iso(now_utc),
    }
    if is_sub:
        payload["is_subagent"] = True
        payload["parent_session_id"] = clean_parent_sid
        if clean_sub_id:
            payload["subagent_id"] = clean_sub_id
        if clean_sub_type:
            payload["subagent_type"] = clean_sub_type
    raw = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    descriptor, temp_name = tempfile.mkstemp(dir=state_dir, prefix=f".{target.stem}.", suffix=".tmp")
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(raw)
            handle.flush()
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, target)
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def _ttl_for_phase(phase: str) -> float:
    if phase == "completed":
        return HOOK_COMPLETED_TTL_SECONDS
    if phase == "waiting_approval":
        return HOOK_WAITING_TTL_SECONDS
    return HOOK_RUNNING_TTL_SECONDS


def read_hook_sessions(
    state_dir: Path,
    alive_pids: set[int] | None,
    now: datetime,
) -> list[AgentSession]:
    """Read valid non-stale hook/state-file sessions and prune expired files."""
    if not state_dir.is_dir() or _is_unsafe_path(state_dir):
        return []
    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    sessions: list[AgentSession] = []

    try:
        entries = sorted(state_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return []

    for path in entries:
        if path.suffix != ".json" or path.name.startswith(".") or _is_unsafe_path(path):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_size > MAX_STATE_FILE_BYTES or stat.st_size == 0:
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            continue
        if not isinstance(doc, dict) or doc.get("schema_version") != HOOK_SCHEMA_VERSION:
            continue
        agent_id = doc.get("agent_id")
        phase = doc.get("phase")
        if not isinstance(agent_id, str) or phase not in AGENT_PHASES:
            continue
        try:
            updated_at = datetime_from_iso(doc.get("updated_at"))
            started_at = datetime_from_iso(doc.get("started_at"))
        except ValueError:
            continue
        if updated_at is None:
            continue

        pid = doc.get("pid")
        valid_pid = pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None
        age = (now_utc - updated_at).total_seconds()
        expired = age > _ttl_for_phase(phase)
        dead_pid = (
            alive_pids is not None
            and valid_pid is not None
            and valid_pid not in alive_pids
            and (phase != "completed" or age > HOOK_COMPLETED_TTL_SECONDS)
        )
        if expired or dead_pid:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            continue

        source = doc.get("source")
        if source not in ("hook", "state_file"):
            source = "hook"
        raw_sid = str(doc.get("session_id") or "default")
        is_sub = bool(doc.get("is_subagent", False))
        raw_parent_sid = doc.get("parent_session_id")
        parent_sid = (
            sanitize_detail(raw_parent_sid, max_length=64) or None
            if isinstance(raw_parent_sid, str)
            else (sanitize_detail(raw_sid, max_length=64) if is_sub else None)
        )
        raw_sub_id = doc.get("subagent_id")
        sub_id = (
            sanitize_detail(raw_sub_id, max_length=64) or None
            if isinstance(raw_sub_id, str)
            else None
        )
        sub_type = sanitize_detail(doc.get("subagent_type", ""), max_length=28)
        if is_sub:
            session_key = f"hook:{agent_id}:{parent_sid or raw_sid}:sub:{sub_id or 'subagent'}"
        else:
            session_key = f"hook:{agent_id}:{raw_sid}"
        sessions.append(
            AgentSession(
                agent_id=agent_id,
                label=agent_display_label(agent_id),
                phase=phase,
                source=source,
                session_key=session_key,
                detail=sanitize_detail(doc.get("detail", "")),
                started_at=started_at,
                updated_at=updated_at,
                pid=valid_pid,
                is_subagent=is_sub,
                parent_session_id=parent_sid,
                subagent_id=sub_id,
                subagent_type=sub_type,
            )
        )
    return sessions


_JSON_STRING_FIELD_RE = {
    key: re.compile(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"')
    for key in (
        "hook_event_name",
        "tool_name",
        "session_id",
        "notification_type",
        "agent_id",
        "agent_type",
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

    event = (event_override or payload.get("hook_event_name") or "").strip()
    tool_name = sanitize_detail(payload.get("tool_name", ""), max_length=28)
    session_id = sanitize_detail(payload.get("session_id", "default"), max_length=48) or "default"
    sub_id = sanitize_detail(payload.get("agent_id", ""), max_length=48)
    sub_type = sanitize_detail(payload.get("agent_type", ""), max_length=28)

    if event == "SubagentStart":
        detail = f"启动 {sub_type}" if sub_type else "子代理启动"
        return ParsedHookEvent(
            phase="running",
            detail=detail,
            session_id=session_id,
            is_subagent=True,
            parent_session_id=session_id,
            subagent_id=sub_id or "subagent",
            subagent_type=sub_type,
        )
    if event == "SubagentStop":
        return ParsedHookEvent(
            phase="completed",
            detail="子代理已完成",
            session_id=session_id,
            is_subagent=True,
            parent_session_id=session_id,
            subagent_id=sub_id or "subagent",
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
        notif_type = str(payload.get("notification_type") or "").strip()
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

    event = (
        event_override
        or payload.get("hookEventName")
        or payload.get("hook_event_name")
        or ""
    ).strip()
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

    return ParsedHookEvent(phase=phase, detail=detail, session_id=session_id)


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
    event = (event_override or payload.get("type") or "").strip()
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
            elif is_antigravity:
                parsed_ev = parse_antigravity_hook_event(
                    raw_stdin, event_override=ns.event or None
                )
                phase = parsed_ev.phase
                parsed_detail = parsed_ev.detail
                parsed_sid = parsed_ev.session_id
            else:
                parsed_ev = parse_claude_hook_event(
                    raw_stdin, event_override=ns.event or None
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


_LAZY_INSTALL_EXPORTS = frozenset({
    "CLAUDE_HOOK_EVENTS",
    "_is_our_hook_item",
    "inspect_claude_hooks",
    "claude_hooks_support_subagents",
    "plan_claude_hook_install",
    "apply_claude_hook_install",
    "remove_claude_hook_install",
    "ANTIGRAVITY_HOOK_EVENTS",
    "antigravity_hooks_path",
    "inspect_antigravity_hooks",
    "plan_antigravity_hook_install",
    "apply_antigravity_hook_install",
    "remove_antigravity_hook_install",
    "codex_hook_snippet",
    "generic_hook_guide",
})


def __getattr__(name: str) -> Any:
    if name in _LAZY_INSTALL_EXPORTS:
        from . import agent_hook_install
        return getattr(agent_hook_install, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
