"""Shared local AI agent log-directory resolution and symlink-safety helpers."""
from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path


def is_unsafe_path(path: Path) -> bool:
    """Return True if ``path`` is a symlink, Windows junction, or cannot be inspected safely."""
    try:
        if path.is_symlink():
            return True
        isjunction = getattr(os.path, "isjunction", None)
        if callable(isjunction) and isjunction(path):
            return True
        return False
    except OSError:
        return True


def default_agent_log_roots() -> tuple[Path, Path, Path]:
    """Return ``(claude_root, codex_root, antigravity_root)`` honoring env overrides."""
    home = Path.home()
    claude_env = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
    codex_env = (os.environ.get("CODEX_HOME") or "").strip()
    agy_env = (os.environ.get("ANTIGRAVITY_BRAIN_DIR") or "").strip()
    claude_root = (Path(claude_env).expanduser() if claude_env else home / ".claude") / "projects"
    codex_root = (Path(codex_env).expanduser() if codex_env else home / ".codex") / "sessions"
    antigravity_root = (
        Path(agy_env).expanduser()
        if agy_env
        else home / ".gemini" / "antigravity" / "brain"
    )
    return claude_root, codex_root, antigravity_root


def safe_walk_jsonl(
    root: Path,
    *,
    allowed_date_prefixes: tuple[str, ...] | None = None,
) -> Iterator[tuple[Path, os.stat_result]]:
    """Yield ``(path, stat_result)`` for ``*.jsonl`` files without traversing symlinks/junctions.

    When ``allowed_date_prefixes`` is provided (e.g. for date-partitioned
    ``YYYY/MM/DD`` roots), top-level year/month/day subtrees outside those
    prefixes are pruned without descending.
    """
    if not root.exists() or is_unsafe_path(root):
        return
    try:
        root_depth = len(root.parts)
    except OSError:
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        if is_unsafe_path(dp):
            dirnames[:] = []
            continue
        depth = len(dp.parts) - root_depth
        kept_dirs: list[str] = []
        for name in dirnames:
            sub = dp / name
            if is_unsafe_path(sub):
                continue
            if allowed_date_prefixes is not None:
                if depth == 0 and not any(p.startswith(f"{name}/") or p == name for p in allowed_date_prefixes):
                    continue
                if depth == 1:
                    rel_ym = f"{dp.name}/{name}"
                    if not any(p.startswith(f"{rel_ym}/") or p == rel_ym for p in allowed_date_prefixes):
                        continue
                if depth == 2:
                    rel_ymd = f"{dp.parent.name}/{dp.name}/{name}"
                    if rel_ymd not in allowed_date_prefixes:
                        continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for fname in filenames:
            if not fname.endswith(".jsonl"):
                continue
            fp = dp / fname
            if is_unsafe_path(fp):
                continue
            try:
                st = fp.stat()
            except OSError:
                continue
            yield fp, st
