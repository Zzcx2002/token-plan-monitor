"""Shared local AI agent log-directory resolution and symlink-safety helpers."""
from __future__ import annotations

import os
from pathlib import Path


def is_unsafe_path(path: Path) -> bool:
    """Return True if ``path`` is a symlink or cannot be inspected safely."""
    try:
        return path.is_symlink()
    except OSError:
        return True


def default_agent_log_roots() -> tuple[Path, Path, Path]:
    """Return ``(claude_root, codex_root, antigravity_root)`` honoring env overrides."""
    home = Path.home()
    claude_env = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
    codex_env = (os.environ.get("CODEX_HOME") or "").strip()
    claude_root = (Path(claude_env).expanduser() if claude_env else home / ".claude") / "projects"
    codex_root = (Path(codex_env).expanduser() if codex_env else home / ".codex") / "sessions"
    antigravity_root = home / ".gemini" / "antigravity" / "brain"
    return claude_root, codex_root, antigravity_root
