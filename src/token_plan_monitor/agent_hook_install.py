"""Safe hook installation and configuration guides for Claude Code, Codex, and generic agents."""
from __future__ import annotations

import json
import shlex
import sys
import time
from pathlib import Path
from typing import Any, Callable

from .agent_hooks import (
    CLAUDE_HOOK_MARKER,
    agent_state_dir,
    default_hook_argv,
    default_hook_command,
)
from .claude_code import (
    ClaudeConfigError,
    backup_file,
    read_document_version,
    write_document_atomic,
)

CLAUDE_HOOK_EVENTS: tuple[tuple[str, bool], ...] = (
    ("UserPromptSubmit", False),
    ("PreToolUse", True),
    ("PostToolUse", True),
    ("PostToolUseFailure", True),
    ("PermissionRequest", True),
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


def plan_antigravity_hook_install(hooks_path: Path, command: str) -> list[str]:
    events = "、".join(name for name, _ in ANTIGRAVITY_HOOK_EVENTS)
    return [
        f"写入目标：{hooks_path}",
        f"将注册以下 Antigravity Hook 事件：{events}",
        f"执行命令：{command}",
        "仅记录会话阶段与工具名，始终返回 {} 放行工具调用；写入前自动备份",
    ]


def apply_antigravity_hook_install(
    hooks_path: Path,
    command: str,
    *,
    clock: Callable[[], float] = time.time,
) -> Path | None:
    """Safely merge ``ANTIGRAVITY_HOOK_GROUP`` into ``~/.gemini/config/hooks.json``."""
    document, _, _ = read_document_version(hooks_path)
    merged = dict(document or {})
    group: dict[str, Any] = {}
    for event_name, use_matcher in ANTIGRAVITY_HOOK_EVENTS:
        entry: dict[str, Any] = {
            "hooks": [
                {
                    "type": "command",
                    "command": f"{command} --event {event_name}",
                    "timeout": 5,
                }
            ]
        }
        if use_matcher:
            entry["matcher"] = ".*"
        group[event_name] = [entry]
    merged[ANTIGRAVITY_HOOK_GROUP] = group
    backup = backup_file(hooks_path, clock())
    hooks_path.parent.mkdir(parents=True, exist_ok=True)
    write_document_atomic(hooks_path, merged)
    return backup


def remove_antigravity_hook_install(
    hooks_path: Path,
    *,
    clock: Callable[[], float] = time.time,
) -> Path | None:
    """Remove only ``ANTIGRAVITY_HOOK_GROUP`` from ``hooks_path``, keeping user hooks."""
    document, _, _ = read_document_version(hooks_path)
    if not document or ANTIGRAVITY_HOOK_GROUP not in document:
        return None
    merged = dict(document)
    merged.pop(ANTIGRAVITY_HOOK_GROUP, None)
    backup = backup_file(hooks_path, clock())
    write_document_atomic(hooks_path, merged)
    return backup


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
