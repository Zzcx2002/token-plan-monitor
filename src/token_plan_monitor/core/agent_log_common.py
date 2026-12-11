"""Shared local AI agent log-directory resolution and symlink-safety helpers."""
from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

_REPARSE_UNSAFE_TAGS = (
    getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
    getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
)


def _is_unsafe_stat(st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_tag = getattr(st, "st_reparse_tag", 0)
    return bool(reparse_tag and reparse_tag in _REPARSE_UNSAFE_TAGS)


def codex_date_prefixes(now_utc: datetime) -> tuple[str, ...]:
    """Return ``YYYY/MM/DD`` prefixes for yesterday, today, and tomorrow (UTC + local)."""
    now_local = now_utc.astimezone()
    dates = {
        (now_utc + timedelta(days=1)).date(),
        now_utc.date(),
        (now_utc - timedelta(days=1)).date(),
        (now_local + timedelta(days=1)).date(),
        now_local.date(),
        (now_local - timedelta(days=1)).date(),
    }
    return tuple(sorted(d.strftime("%Y/%m/%d") for d in dates))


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
    if is_unsafe_path(root):
        return
    try:
        if not root.is_dir():
            return
    except OSError:
        return

    def _walk(directory: Path, depth: int, rel_parts: tuple[str, ...]) -> Iterator[tuple[Path, os.stat_result]]:
        try:
            with os.scandir(directory) as it:
                entries = list(it)
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if _is_unsafe_stat(st):
                continue
            if stat.S_ISDIR(st.st_mode):
                name = entry.name
                if allowed_date_prefixes is not None:
                    if depth == 0 and not any(
                        p.startswith(f"{name}/") or p == name for p in allowed_date_prefixes
                    ):
                        continue
                    if depth == 1:
                        rel_ym = f"{rel_parts[0]}/{name}"
                        if not any(
                            p.startswith(f"{rel_ym}/") or p == rel_ym for p in allowed_date_prefixes
                        ):
                            continue
                    if depth == 2:
                        rel_ymd = f"{rel_parts[0]}/{rel_parts[1]}/{name}"
                        if rel_ymd not in allowed_date_prefixes:
                            continue
                yield from _walk(Path(entry.path), depth + 1, (*rel_parts, name))
            elif stat.S_ISREG(st.st_mode) and entry.name.endswith(".jsonl"):
                yield Path(entry.path), st

    yield from _walk(root, 0, ())
