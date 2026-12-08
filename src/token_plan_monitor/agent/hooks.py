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

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import is_unsafe_path as _is_unsafe_path
from ..core.atomic_io import atomic_write_bytes
from ..core.models import datetime_from_iso, datetime_to_iso
from ..core.paths import data_directory
from ..core.process_utils import windows_process_parent_map
from .activity import (
    AGENT_PHASES,
    AgentSession,
    agent_display_label,
    sanitize_detail,
)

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
        parent_map = windows_process_parent_map()
        if not parent_map:
            return None
    else:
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
        parent_map = {}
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
        if comm_base not in _SHELL_WRAPPERS and comm_base.removesuffix(".exe") not in _SHELL_WRAPPERS:
            return cur
        if ppid_val == cur:
            return None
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
    atomic_write_bytes(target, raw, mode=0o600, fsync=False)
    return target


def hook_ttl_for_phase(phase: str) -> float:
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
    try:
        if not state_dir.is_dir() or _is_unsafe_path(state_dir):
            return []
    except OSError:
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
        if age < -5.0:
            continue
        expired = age > hook_ttl_for_phase(phase)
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
