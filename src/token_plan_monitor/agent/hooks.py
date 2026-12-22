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
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import is_unsafe_path as _is_unsafe_path
from ..core.atomic_io import advisory_lock, atomic_write_bytes
from ..core.models import datetime_from_iso, datetime_to_iso
from ..core.paths import data_directory
from ..core.process_utils import windows_process_parent_map
from .models import (
    AGENT_PHASES,
    AgentSession,
    agent_display_label,
    sanitize_detail,
    sanitize_id,
)

logger = logging.getLogger(__name__)

HOOK_SCHEMA_VERSION = 1
MAX_STATE_FILE_BYTES = 4096
MAX_HOOK_STDIN_BYTES = 256 * 1024
HOOK_RUNNING_TTL_SECONDS = 120.0
HOOK_COMPLETED_TTL_SECONDS = 12.0
HOOK_WAITING_TTL_SECONDS = 600.0
HOOK_STANDBY_WAITING_TTL_SECONDS = 300.0
HOOK_ALIVE_PID_MAX_TTL_SECONDS = 7200.0
CORRUPT_FILE_UNLINK_AGE_SECONDS = 60.0
CLAUDE_HOOK_MARKER = "token-plan-monitor-agent-hook"
#: Installed hook wrappers kill the process after 5s, so the write lock must
#: give up well before that: contention fails fast and the CLI logs and exits 0.
HOOK_LOCK_TIMEOUT_SECONDS = 2.5

_SAFE_TOKEN = re.compile(r"[^A-Za-z0-9._-]+")
_SHELL_WRAPPERS = frozenset({
    "sh", "bash", "zsh", "fish", "dash", "ksh", "csh", "tcsh", "env",
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "conhost", "conhost.exe", "wt", "wt.exe",
})

# Cache parsed hook fields by path -> (mtime_ns, size, parsed_tuple)
_HOOK_PARSE_CACHE_LOCK = threading.Lock()
_HOOK_PARSE_CACHE: dict[
    Path,
    tuple[int, int, tuple[str, str, datetime, datetime | None, int | None, str, str, bool, str | None, str | None, str, str]],
] = {}


def clear_hook_parse_cache() -> None:
    """Clear the module-level hook file parse cache."""
    with _HOOK_PARSE_CACHE_LOCK:
        _HOOK_PARSE_CACHE.clear()


def _resolve_ancestor_pid() -> int | None:
    """Resolve the nearest non-shell ancestor PID so subshell wrappers don't orphan hook files."""
    if sys.platform == "win32":
        parent_map = windows_process_parent_map()
        if not parent_map:
            return None
        cur = os.getppid()
        for _ in range(8):
            if cur <= 1:
                return None
            info = parent_map.get(cur)
            if info is None:
                return None
            ppid_val, comm_base = info
            comm_clean = comm_base.lstrip("-").removesuffix(".exe")
            if comm_clean not in _SHELL_WRAPPERS:
                return cur
            if ppid_val == cur:
                return None
            cur = ppid_val
        return None

    try:
        proc = subprocess.run(
            ["ps", "-eo", "pid=,ppid=,comm="],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=0.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    parent_map_ps: dict[int, tuple[int, str]] = {}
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
        parent_map_ps[pid_val] = (ppid_val, comm_base)

    cur = os.getppid()
    for _ in range(8):
        if cur <= 1:
            return None
        info = parent_map_ps.get(cur)
        if info is None:
            return None
        ppid_val, comm_base = info
        comm_clean = comm_base.lstrip("-").removesuffix(".exe")
        if comm_clean not in _SHELL_WRAPPERS:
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


def _cleanup_child_subagent_files(
    state_dir: Path,
    agent_ids: set[str],
    clean_sid: str,
    *,
    safe_agent: str,
    now_ts: float,
) -> None:
    """Remove subagent state files linked to ``clean_sid`` and expired files for ``safe_agent``."""
    prefix = f"{safe_agent}__"
    try:
        for entry in state_dir.iterdir():
            if (
                not entry.name.startswith(prefix)
                or entry.suffix != ".json"
                or entry.name.startswith(".")
                or _is_unsafe_path(entry)
            ):
                continue
            try:
                st = entry.stat()
                if (now_ts - (st.st_mtime_ns / 1_000_000_000.0)) > HOOK_ALIVE_PID_MAX_TTL_SECONDS:
                    entry.unlink(missing_ok=True)
                    with _HOOK_PARSE_CACHE_LOCK:
                        _HOOK_PARSE_CACHE.pop(entry, None)
                    continue
                if st.st_size > MAX_STATE_FILE_BYTES:
                    continue
                doc = json.loads(entry.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError):
                continue
            if (
                isinstance(doc, dict)
                and doc.get("agent_id") in agent_ids
                and doc.get("is_subagent") is True
                and doc.get("parent_session_id") == clean_sid
            ):
                try:
                    entry.unlink(missing_ok=True)
                    with _HOOK_PARSE_CACHE_LOCK:
                        _HOOK_PARSE_CACHE.pop(entry, None)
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
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise ValueError("agent_id must not be empty")
    logical_agent = sanitize_id(agent_id, max_length=64)
    safe_agent = _safe_filename_part(logical_agent, "")
    if not logical_agent or not safe_agent:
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
    clean_sid = sanitize_id(session_id or "default", max_length=64) or "default"
    clean_parent_sid = sanitize_id(parent_session_id or "", max_length=64) or None
    clean_sub_id = sanitize_id(subagent_id or "", max_length=64) or None
    clean_sub_type = sanitize_detail(subagent_type, max_length=28)
    is_sub = bool(is_subagent)
    file_session_key = (
        f"{clean_parent_sid or 'orphan'}__sub__{clean_sub_id or 'subagent'}"
        if is_sub
        else clean_sid
    )
    target = state_dir / _state_filename(safe_agent, file_session_key)
    if _is_unsafe_path(target):
        logger.warning("Refusing to overwrite symlinked state file: %s", target)
        return None

    now_utc = now.astimezone(UTC) if now and now.tzinfo else (now.replace(tzinfo=UTC) if now else datetime.now(UTC))
    resolved_pid: int | None = None
    if phase != "remove":
        resolved_pid = (
            pid
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
            else _resolve_ancestor_pid()
        )

    locks_dir = (data_dir or data_directory()) / "locks"
    locks_dir.mkdir(parents=True, exist_ok=True)
    lock_target = locks_dir / f"hook-{safe_agent}.lock"
    with advisory_lock(
        lock_target,
        lock_dir=locks_dir,
        timeout=HOOK_LOCK_TIMEOUT_SECONDS,
    ):
        if phase == "remove":
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            if not is_sub:
                _cleanup_child_subagent_files(
                    state_dir,
                    {logical_agent, safe_agent},
                    clean_sid,
                    safe_agent=safe_agent,
                    now_ts=now_utc.timestamp(),
                )
            return None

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

        payload: dict[str, Any] = {
            "schema_version": HOOK_SCHEMA_VERSION,
            "agent_id": logical_agent,
            "session_id": clean_sid,
            "phase": phase,
            "source": source,
            "detail": sanitize_detail(detail, max_length=60),
            "pid": resolved_pid,
            "started_at": datetime_to_iso(started_at),
            "updated_at": datetime_to_iso(now_utc),
        }
        if is_sub:
            payload["is_subagent"] = True
            if clean_parent_sid is not None:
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
    if phase == "waiting":
        return HOOK_STANDBY_WAITING_TTL_SECONDS
    return HOOK_RUNNING_TTL_SECONDS


def _locked_unlink_if_unchanged(path: Path, expected_stat: os.stat_result, safe_agent: str) -> bool:
    locks_dir = path.parent.parent / "locks"
    lock_target = locks_dir / f"hook-{_safe_filename_part(safe_agent, 'agent')}.lock"
    try:
        with advisory_lock(lock_target, lock_dir=locks_dir, timeout=0.0):
            cur = path.stat()
            if (cur.st_dev, cur.st_ino, cur.st_mtime_ns, cur.st_size) != (
                expected_stat.st_dev,
                expected_stat.st_ino,
                expected_stat.st_mtime_ns,
                expected_stat.st_size,
            ):
                return False
            path.unlink(missing_ok=True)
            return True
    except OSError:
        return False


def _maybe_unlink_corrupt(path: Path, stat_res: os.stat_result, now_utc: datetime) -> None:
    age = now_utc.timestamp() - (stat_res.st_mtime_ns / 1_000_000_000.0)
    if age > CORRUPT_FILE_UNLINK_AGE_SECONDS:
        safe_agent = path.name.split("__", 1)[0] if "__" in path.name else "agent"
        if _locked_unlink_if_unchanged(path, stat_res, safe_agent):
            with _HOOK_PARSE_CACHE_LOCK:
                _HOOK_PARSE_CACHE.pop(path, None)


def read_hook_sessions(
    state_dir: Path,
    alive_pids: set[int] | None,
    now: datetime,
    *,
    alive_pids_sampled_at: datetime | None = None,
) -> list[AgentSession]:
    """Read valid non-stale hook/state-file sessions and prune expired files."""
    try:
        if not state_dir.is_dir() or _is_unsafe_path(state_dir):
            return []
    except OSError:
        return []
    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    if alive_pids_sampled_at is not None:
        sampled_utc = (
            alive_pids_sampled_at.astimezone(UTC)
            if alive_pids_sampled_at.tzinfo
            else alive_pids_sampled_at.replace(tzinfo=UTC)
        )
    else:
        sampled_utc = now_utc
    sessions: list[AgentSession] = []

    try:
        entries = sorted(state_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return []

    seen_paths: set[Path] = set()
    for path in entries:
        if path.suffix != ".json" or path.name.startswith(".") or _is_unsafe_path(path):
            continue
        seen_paths.add(path)
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_size == 0 or stat.st_size > MAX_STATE_FILE_BYTES:
            _maybe_unlink_corrupt(path, stat, now_utc)
            continue

        with _HOOK_PARSE_CACHE_LOCK:
            cached = _HOOK_PARSE_CACHE.get(path)
        if cached is not None and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
            parsed = cached[2]
        else:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError):
                _maybe_unlink_corrupt(path, stat, now_utc)
                continue
            if not isinstance(doc, dict) or doc.get("schema_version") != HOOK_SCHEMA_VERSION:
                _maybe_unlink_corrupt(path, stat, now_utc)
                continue
            agent_id = doc.get("agent_id")
            phase = doc.get("phase")
            if not isinstance(agent_id, str) or not agent_id.strip() or phase not in AGENT_PHASES:
                _maybe_unlink_corrupt(path, stat, now_utc)
                continue
            try:
                updated_at = datetime_from_iso(doc.get("updated_at"))
                started_at = datetime_from_iso(doc.get("started_at"))
            except ValueError:
                _maybe_unlink_corrupt(path, stat, now_utc)
                continue
            if updated_at is None:
                _maybe_unlink_corrupt(path, stat, now_utc)
                continue

            pid = doc.get("pid")
            valid_pid = pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None
            source = doc.get("source")
            if source not in ("hook", "state_file"):
                source = "hook"
            raw_sid = sanitize_id(str(doc.get("session_id") or "default"), max_length=64) or "default"
            is_sub = bool(doc.get("is_subagent", False))
            raw_parent_sid = doc.get("parent_session_id")
            parent_sid = (
                sanitize_id(raw_parent_sid, max_length=64) or None
                if isinstance(raw_parent_sid, str)
                else None
            )
            raw_sub_id = doc.get("subagent_id")
            sub_id = (
                sanitize_id(raw_sub_id, max_length=64) or None
                if isinstance(raw_sub_id, str)
                else None
            )
            sub_type = sanitize_detail(doc.get("subagent_type", ""), max_length=28)
            detail = sanitize_detail(doc.get("detail", ""))
            session_key = (
                f"hook:{agent_id}:{parent_sid or 'orphan'}:sub:{sub_id or 'subagent'}"
                if is_sub
                else f"hook:{agent_id}:{raw_sid}"
            )
            parsed = (
                agent_id,
                phase,
                updated_at,
                started_at,
                valid_pid,
                source,
                session_key,
                is_sub,
                parent_sid,
                sub_id,
                sub_type,
                detail,
            )
            with _HOOK_PARSE_CACHE_LOCK:
                _HOOK_PARSE_CACHE[path] = (stat.st_mtime_ns, stat.st_size, parsed)

        (
            agent_id,
            phase,
            updated_at,
            started_at,
            valid_pid,
            source,
            session_key,
            is_sub,
            parent_sid,
            sub_id,
            sub_type,
            detail,
        ) = parsed

        age = (now_utc - updated_at).total_seconds()
        if age < -5.0:
            continue
        is_pid_alive = (
            alive_pids is not None
            and valid_pid is not None
            and valid_pid in alive_pids
        )
        dead_pid = (
            alive_pids is not None
            and valid_pid is not None
            and valid_pid not in alive_pids
            and updated_at < sampled_utc
            and (phase != "completed" or age > HOOK_COMPLETED_TTL_SECONDS)
        )
        eff_phase = phase
        eff_detail = detail
        eff_started = started_at
        if phase == "completed" and is_pid_alive:
            if age > HOOK_STANDBY_WAITING_TTL_SECONDS:
                expired = True
            elif age > HOOK_COMPLETED_TTL_SECONDS:
                eff_phase = "waiting"
                eff_detail = "等待输入"
                eff_started = None
                expired = False
            else:
                expired = False
        elif phase == "waiting":
            expired = age > HOOK_STANDBY_WAITING_TTL_SECONDS
            if alive_pids is not None and valid_pid is not None and valid_pid not in alive_pids:
                dead_pid = True
        else:
            ttl = (
                HOOK_ALIVE_PID_MAX_TTL_SECONDS
                if is_pid_alive and phase in ("running", "waiting_approval")
                else hook_ttl_for_phase(phase)
            )
            expired = age > ttl
        if expired or dead_pid:
            if _locked_unlink_if_unchanged(path, stat, agent_id):
                with _HOOK_PARSE_CACHE_LOCK:
                    _HOOK_PARSE_CACHE.pop(path, None)
            continue

        sessions.append(
            AgentSession(
                agent_id=agent_id,
                label=agent_display_label(agent_id),
                phase=eff_phase,
                source=source,
                session_key=session_key,
                detail=eff_detail,
                started_at=eff_started,
                updated_at=updated_at,
                pid=valid_pid,
                is_subagent=is_sub,
                parent_session_id=parent_sid,
                subagent_id=sub_id,
                subagent_type=sub_type,
            )
        )

    with _HOOK_PARSE_CACHE_LOCK:
        for cached_path in list(_HOOK_PARSE_CACHE):
            if cached_path not in seen_paths and cached_path.parent == state_dir:
                _HOOK_PARSE_CACHE.pop(cached_path, None)

    return sessions
