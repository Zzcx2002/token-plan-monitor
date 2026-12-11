"""Safe hook installation and configuration guides for Claude Code, Codex, and generic agents."""
from __future__ import annotations

import inspect
import json
import os
import shlex
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..core.agent_log_common import is_unsafe_path
from ..core.atomic_io import advisory_lock
from ..core.claude_code import (
    ClaudeConfigError,
    backup_file,
    read_document_version,
    write_document_atomic,
)
from ..core.models import CacheError
from .hook_cli import (
    default_hook_argv,
    default_hook_command,
)
from .hooks import (
    CLAUDE_HOOK_MARKER,
    agent_state_dir,
)

CLAUDE_HOOK_EVENTS: tuple[tuple[str, bool], ...] = (
    ("UserPromptSubmit", False),
    ("PreToolUse", True),
    ("PostToolUse", True),
    ("PostToolUseFailure", True),
    ("PermissionRequest", True),
    ("Notification", True),
    ("SubagentStart", True),
    ("SubagentStop", True),
    ("Stop", False),
    ("SessionEnd", False),
)

ANTIGRAVITY_HOOK_EVENTS: tuple[tuple[str, bool], ...] = (
    ("PreInvocation", False),
    ("PreToolUse", True),
    ("PostToolUse", True),
    ("Stop", False),
)
ANTIGRAVITY_HOOK_GROUP = CLAUDE_HOOK_MARKER


def antigravity_hooks_path() -> Path:
    return Path.home() / ".gemini" / "config" / "hooks.json"


def inspect_antigravity_hooks(hooks_path: Path) -> bool:
    """Return True if our hook group exists in ``hooks_path``."""
    try:
        document, _, _ = read_document_version(hooks_path)
    except ClaudeConfigError:
        return False
    if not document:
        return False
    group = document.get(ANTIGRAVITY_HOOK_GROUP)
    return isinstance(group, dict) and bool(group)


_DARWIN_OS_ROOT_SYMLINKS = frozenset({"/var", "/tmp", "/etc"})


def _guard_safe_config_path(path: Path) -> None:
    abs_path = Path(os.path.abspath(path))
    for candidate in (abs_path, *abs_path.parents):
        if sys.platform == "darwin" and candidate.as_posix() in _DARWIN_OS_ROOT_SYMLINKS:
            continue
        if is_unsafe_path(candidate):
            raise ClaudeConfigError(f"拒绝修改符号链接或不可信路径：{path}")


@contextmanager
def _config_lock(path: Path) -> Iterator[None]:
    """Acquire advisory lock in ``data_directory() / 'locks'`` with fail-closed when supported."""
    from ..core.paths import data_directory

    params = inspect.signature(advisory_lock).parameters
    kwargs: dict[str, Any] = {}
    if "lock_dir" in params:
        kwargs["lock_dir"] = data_directory() / "locks"
    if "fail_closed" in params:
        kwargs["fail_closed"] = True
    cm = advisory_lock(path, **kwargs)
    try:
        cm.__enter__()
    except OSError as exc:
        raise ClaudeConfigError(f"无法获取配置文件锁：{path}") from exc
    exc_info: tuple[Any, Any, Any] = (None, None, None)
    try:
        yield
    except BaseException:
        exc_info = sys.exc_info()
        raise
    finally:
        try:
            cm.__exit__(*exc_info)
        except OSError as exc:
            if exc_info[0] is None:
                raise ClaudeConfigError(f"无法释放配置文件锁：{path}") from exc


def _read_checked_document(
    path: Path,
    expected_version: str | None = None,
) -> tuple[dict[str, Any] | None, bool, str]:
    _guard_safe_config_path(path)
    document, had_comments, digest = read_document_version(path)
    if expected_version is not None and expected_version != digest:
        raise ClaudeConfigError("配置已被其他程序修改，请重新查看并确认")
    return document, had_comments, digest


def _write_config_atomic(path: Path, document: dict[str, Any]) -> None:
    _guard_safe_config_path(path)
    try:
        write_document_atomic(path, document)
    except CacheError as exc:
        raise ClaudeConfigError(str(exc)) from exc


def _had_comments_flag(path: Path) -> bool:
    if is_unsafe_path(path):
        return False
    try:
        _, had_comments, _ = read_document_version(path)
        return had_comments
    except ClaudeConfigError:
        return False


def plan_antigravity_hook_install(hooks_path: Path, command: str) -> list[str]:
    events = "、".join(name for name, _ in ANTIGRAVITY_HOOK_EVENTS)
    lines = [
        f"写入目标：{hooks_path}",
        f"将注册以下 Antigravity Hook 事件：{events}",
        f"执行命令：{command}",
        "仅记录会话阶段与工具名，始终返回 {} 放行工具调用；写入前自动备份",
    ]
    if _had_comments_flag(hooks_path):
        lines.append("⚠ 原文件含 JSON 注释，重写后注释与键顺序将丢失（写入前会自动备份）")
    return lines


def apply_antigravity_hook_install(
    hooks_path: Path,
    command: str,
    *,
    clock: Callable[[], float] = time.time,
    expected_version: str | None = None,
) -> Path | None:
    """Safely merge ``ANTIGRAVITY_HOOK_GROUP`` into ``~/.gemini/config/hooks.json``."""
    _guard_safe_config_path(hooks_path)
    with _config_lock(hooks_path):
        document, _, _ = _read_checked_document(hooks_path, expected_version)
        merged = dict(document or {})
        group: dict[str, Any] = {}
        for event_name, use_matcher in ANTIGRAVITY_HOOK_EVENTS:
            handler = {
                "type": "command",
                "command": f"{command} --event {event_name}",
                "timeout": 5,
            }
            if use_matcher:
                group[event_name] = [{"matcher": ".*", "hooks": [handler]}]
            else:
                group[event_name] = [handler]
        merged[ANTIGRAVITY_HOOK_GROUP] = group
        backup = backup_file(hooks_path, clock())
        hooks_path.parent.mkdir(parents=True, exist_ok=True)
        _write_config_atomic(hooks_path, merged)
        return backup


def remove_antigravity_hook_install(
    hooks_path: Path,
    *,
    clock: Callable[[], float] = time.time,
    expected_version: str | None = None,
) -> Path | None:
    """Remove only ``ANTIGRAVITY_HOOK_GROUP`` from ``hooks_path``, keeping user hooks."""
    _guard_safe_config_path(hooks_path)
    with _config_lock(hooks_path):
        document, _, _ = _read_checked_document(hooks_path, expected_version)
        if not document or ANTIGRAVITY_HOOK_GROUP not in document:
            return None
        merged = dict(document)
        merged.pop(ANTIGRAVITY_HOOK_GROUP, None)
        backup = backup_file(hooks_path, clock())
        _write_config_atomic(hooks_path, merged)
        return backup


def _is_our_hook_entry(entry: Any) -> bool:
    return isinstance(entry, dict) and CLAUDE_HOOK_MARKER in str(entry.get("command", ""))


def _is_our_hook_item(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    hooks = item.get("hooks")
    if not isinstance(hooks, list):
        return False
    return any(_is_our_hook_entry(entry) for entry in hooks)


def _strip_our_hook_entries(item: Any) -> tuple[Any | None, bool]:
    """Strip only our marker entries from ``item['hooks']``, preserving co-located user hooks."""
    if not isinstance(item, dict):
        return item, False
    hooks = item.get("hooks")
    if not isinstance(hooks, list):
        return item, False
    kept = [entry for entry in hooks if not _is_our_hook_entry(entry)]
    if len(kept) == len(hooks):
        return item, False
    if not kept:
        return None, True
    updated = dict(item)
    updated["hooks"] = kept
    return updated, True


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


def claude_hooks_support_subagents(settings_path: Path) -> bool:
    """Return True if our marker hook is registered for both SubagentStart and SubagentStop."""
    try:
        document, _, _ = read_document_version(settings_path)
    except ClaudeConfigError:
        return False
    if not document:
        return False
    hooks = document.get("hooks")
    if not isinstance(hooks, dict):
        return False
    for event_name in ("SubagentStart", "SubagentStop"):
        entries = hooks.get(event_name)
        if not isinstance(entries, list) or not any(_is_our_hook_item(item) for item in entries):
            return False
    return True


def plan_claude_hook_install(settings_path: Path, command: str) -> list[str]:
    """Return human-readable preview lines before modifying ``settings_path``."""
    events = "、".join(name for name, _ in CLAUDE_HOOK_EVENTS)
    lines = [
        f"写入目标：{settings_path}",
        f"将注册以下 Claude Code Hook 事件：{events}",
        f"执行命令：{command}",
        "仅记录会话阶段与工具名，不读取提示词、源码或密钥",
        "保留现有模型、env、permissions 及你已有的其他 hooks；写入前自动创建时间戳备份",
    ]
    if _had_comments_flag(settings_path):
        lines.append("⚠ 原文件含 JSON 注释，重写后注释与键顺序将丢失（写入前会自动备份）")
    return lines


def apply_claude_hook_install(
    settings_path: Path,
    command: str,
    *,
    clock: Callable[[], float] = time.time,
    expected_version: str | None = None,
) -> Path | None:
    """Merge our Claude Code hooks into ``settings_path`` without dropping user config."""
    _guard_safe_config_path(settings_path)
    with _config_lock(settings_path):
        document, _, _ = _read_checked_document(settings_path, expected_version)
        merged = dict(document or {})
        hooks_value = merged.get("hooks")
        if hooks_value is not None and not isinstance(hooks_value, dict):
            raise ClaudeConfigError("settings.json 的 hooks 不是 JSON 对象")
        hooks: dict[str, Any] = dict(hooks_value) if isinstance(hooks_value, dict) else {}

        for event_name, use_matcher in CLAUDE_HOOK_EVENTS:
            existing_list = hooks.get(event_name)
            if existing_list is not None and not isinstance(existing_list, list):
                raise ClaudeConfigError(f"settings.json 的 hooks.{event_name} 不是数组")
            filtered: list[Any] = []
            for item in (existing_list or []):
                kept_item, _ = _strip_our_hook_entries(item)
                if kept_item is not None:
                    filtered.append(kept_item)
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
                hook_entry["matcher"] = ""
            filtered.append(hook_entry)
            hooks[event_name] = filtered

        merged["hooks"] = hooks
        backup = backup_file(settings_path, clock())
        _write_config_atomic(settings_path, merged)
        return backup


def remove_claude_hook_install(
    settings_path: Path,
    *,
    clock: Callable[[], float] = time.time,
    expected_version: str | None = None,
) -> Path | None:
    """Remove only our marker hooks from ``settings_path``, keeping everything else."""
    _guard_safe_config_path(settings_path)
    with _config_lock(settings_path):
        document, _, _ = _read_checked_document(settings_path, expected_version)
        if not document:
            return None
        hooks_value = document.get("hooks")
        if not isinstance(hooks_value, dict):
            return None

        changed = False
        next_hooks: dict[str, Any] = {}
        for event_name, entries in hooks_value.items():
            if isinstance(entries, list):
                kept: list[Any] = []
                for item in entries:
                    kept_item, item_changed = _strip_our_hook_entries(item)
                    if item_changed:
                        changed = True
                    if kept_item is not None:
                        kept.append(kept_item)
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
        _write_config_atomic(settings_path, merged)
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
