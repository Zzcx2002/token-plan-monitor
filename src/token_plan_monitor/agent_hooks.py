"""Local agent hook state protocol, fast CLI entrypoint, and safe Claude hook patcher.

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
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from .agent_activity import (
    AGENT_PHASES,
    AgentSession,
    agent_display_label,
    sanitize_detail,
)
from .claude_code import (
    ClaudeConfigError,
    backup_file,
    read_document_version,
    write_document_atomic,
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

CLAUDE_HOOK_EVENTS: tuple[tuple[str, bool], ...] = (
    ("UserPromptSubmit", False),
    ("PreToolUse", True),
    ("PostToolUse", True),
    ("PostToolUseFailure", True),
    ("PermissionRequest", True),
    ("Stop", False),
    ("SessionEnd", False),
)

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
    target = state_dir / _state_filename(safe_agent, session_id)
    if _is_unsafe_path(target):
        logger.warning("Refusing to overwrite symlinked state file: %s", target)
        return None

    if phase == "remove":
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        return None

    now_utc = now.astimezone(UTC) if now and now.tzinfo else (now.replace(tzinfo=UTC) if now else datetime.now(UTC))
    started_at: datetime | None = None
    if target.exists():
        try:
            if target.stat().st_size <= MAX_STATE_FILE_BYTES:
                existing = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(existing, dict) and existing.get("phase") in ("running", "waiting_approval"):
                    started_at = datetime_from_iso(existing.get("started_at"))
        except Exception:
            started_at = None
    if started_at is None and phase in ("running", "waiting_approval"):
        started_at = now_utc

    resolved_pid = (
        pid
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
        else _resolve_ancestor_pid()
    )
    payload = {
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
        sessions.append(
            AgentSession(
                agent_id=agent_id,
                label=agent_display_label(agent_id),
                phase=phase,
                source=source,
                session_key=f"hook:{agent_id}:{raw_sid}",
                detail=sanitize_detail(doc.get("detail", "")),
                started_at=started_at,
                updated_at=updated_at,
                pid=valid_pid,
            )
        )
    return sessions


_JSON_STRING_FIELD_RE = {
    key: re.compile(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"')
    for key in ("hook_event_name", "tool_name", "session_id", "notification_type")
}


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


def parse_claude_hook_payload(
    raw_stdin: str, *, event_override: str | None = None
) -> tuple[str, str, str]:
    """Extract (phase, detail, session_id) from a Claude Code hook JSON stdin."""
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

    if event == "UserPromptSubmit":
        return "running", "思考中", session_id
    if event == "PreToolUse":
        return "running", (f"执行 {tool_name}" if tool_name else "执行工具"), session_id
    if event in ("PostToolUse", "PostToolUseFailure"):
        return "running", (f"处理 {tool_name} 结果" if tool_name else "处理结果"), session_id
    if event == "PermissionRequest":
        return "waiting_approval", (f"等待确认 · {tool_name}" if tool_name else "等待权限确认"), session_id
    if event == "Notification":
        notif_type = str(payload.get("notification_type") or "").strip()
        if notif_type == "permission_prompt":
            return "waiting_approval", "等待权限确认", session_id
        if notif_type == "idle_prompt":
            return "idle", "等待输入", session_id
        return "running", "运行中", session_id
    if event in ("Stop", "TaskCompleted", "SubagentStop"):
        return "completed", "任务已完成", session_id
    if event == "SessionEnd":
        return "remove", "", session_id
    return "running", (f"执行 {tool_name}" if tool_name else "运行中"), session_id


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
    session_id = ns.session or "default"
    phase = ns.phase.strip()
    detail = ns.detail.strip()

    if not phase:
        if agent_id == "codex":
            extra_json = ns.extra[-1] if ns.extra else raw_stdin
            phase, parsed_detail, parsed_sid = parse_codex_hook_payload(
                extra_json, event_override=ns.event or None
            )
        else:
            phase, parsed_detail, parsed_sid = parse_claude_hook_payload(
                raw_stdin, event_override=ns.event or None
            )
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
        )
    except Exception:
        logger.exception("Failed to write agent hook state")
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


def _is_our_hook_item(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    hooks = item.get("hooks")
    if not isinstance(hooks, list):
        return False
    for entry in hooks:
        if isinstance(entry, dict) and CLAUDE_HOOK_MARKER in str(entry.get("command", "")):
            return True
    return False


def inspect_claude_hooks(settings_path: Path) -> bool:
    """Return True if our marker hook command is installed in ``settings_path``."""
    try:
        document, _, _ = read_document_version(settings_path)
    except ClaudeConfigError:
        return False
    if not document:
        return False
    hooks = document.get("hooks")
    if not isinstance(hooks, dict):
        return False
    for entries in hooks.values():
        if isinstance(entries, list) and any(_is_our_hook_item(item) for item in entries):
            return True
    return False


def plan_claude_hook_install(settings_path: Path, command: str) -> list[str]:
    """Return human-readable preview lines before modifying ``settings_path``."""
    events = "、".join(name for name, _ in CLAUDE_HOOK_EVENTS)
    return [
        f"写入目标：{settings_path}",
        f"将注册以下 Claude Code Hook 事件：{events}",
        f"执行命令：{command}",
        "仅记录会话阶段与工具名，不读取提示词、源码或密钥",
        "保留现有模型、env、permissions 及你已有的其他 hooks；写入前自动创建时间戳备份",
    ]


def apply_claude_hook_install(
    settings_path: Path,
    command: str,
    *,
    clock: Callable[[], float] = time.time,
) -> Path | None:
    """Merge our Claude Code hooks into ``settings_path`` without dropping user config."""
    document, _, _ = read_document_version(settings_path)
    merged = dict(document or {})
    hooks_value = merged.get("hooks")
    if hooks_value is not None and not isinstance(hooks_value, dict):
        raise ClaudeConfigError("settings.json 的 hooks 不是 JSON 对象")
    hooks: dict[str, Any] = dict(hooks_value) if isinstance(hooks_value, dict) else {}

    for event_name, use_matcher in CLAUDE_HOOK_EVENTS:
        existing_list = hooks.get(event_name)
        if existing_list is not None and not isinstance(existing_list, list):
            raise ClaudeConfigError(f"settings.json 的 hooks.{event_name} 不是数组")
        filtered = [item for item in (existing_list or []) if not _is_our_hook_item(item)]
        hook_entry: dict[str, Any] = {
            "hooks": [
                {
                    "type": "command",
                    "command": f"{command} --event {event_name}",
                    "timeout": 5,
                }
            ]
        }
        if use_matcher:
            hook_entry["matcher"] = "*"
        filtered.append(hook_entry)
        hooks[event_name] = filtered

    merged["hooks"] = hooks
    backup = backup_file(settings_path, clock())
    write_document_atomic(settings_path, merged)
    return backup


def remove_claude_hook_install(
    settings_path: Path,
    *,
    clock: Callable[[], float] = time.time,
) -> Path | None:
    """Remove only our marker hooks from ``settings_path``, keeping everything else."""
    document, _, _ = read_document_version(settings_path)
    if not document:
        return None
    hooks_value = document.get("hooks")
    if not isinstance(hooks_value, dict):
        return None

    changed = False
    next_hooks: dict[str, Any] = {}
    for event_name, entries in hooks_value.items():
        if isinstance(entries, list):
            kept = [item for item in entries if not _is_our_hook_item(item)]
            if len(kept) != len(entries):
                changed = True
            if kept:
                next_hooks[event_name] = kept
        else:
            next_hooks[event_name] = entries

    if not changed:
        return None

    merged = dict(document)
    if next_hooks:
        merged["hooks"] = next_hooks
    else:
        merged.pop("hooks", None)
    backup = backup_file(settings_path, clock())
    write_document_atomic(settings_path, merged)
    return backup


def codex_hook_snippet(command: str | None = None) -> str:
    if command is None:
        parts = default_hook_argv("codex")
    else:
        is_posix = sys.platform != "win32"
        raw_parts = shlex.split(command, posix=is_posix)
        if is_posix:
            parts = raw_parts
        else:
            parts = [
                p[1:-1] if len(p) >= 2 and p.startswith('"') and p.endswith('"') else p
                for p in raw_parts
            ]
    quoted = ", ".join(json.dumps(part) for part in [*parts, "--event", "agent-turn-complete"])
    return f"# 添加到 ~/.codex/config.toml\nnotify = [{quoted}]"


def generic_hook_guide(state_dir: Path | None = None, command: str | None = None) -> str:
    cmd = command or default_hook_command("antigravity")
    folder = state_dir or agent_state_dir()
    return (
        f"命令行上报：{cmd} --phase running --detail \"执行中\"\n"
        f"或直接写入 JSON 到：{folder}/<name>.json"
    )
