"""Pure read-only single-shot discovery probe for local AI coding agents.

Architecture contract:
- Lives in ``core/`` and depends ONLY on stdlib + ``core/agent_prefs`` +
  ``core/agent_log_common`` (ZERO imports from ``agent/``).
- Guarded against symlinks and Windows junctions via ``is_unsafe_path``.
- Intended to run once when opening/building the Agent settings page (never on a
  background polling loop).
"""
from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .agent_log_common import (
    default_agent_log_roots,
    default_hermes_db_paths,
    default_openclaw_roots,
    default_qoder_log_roots,
    default_sqlite_agent_db_paths,
    default_trae_db_paths,
    is_unsafe_path,
)
from .agent_prefs import AGENT_CATALOG

AGENT_SOURCE_BADGES: dict[str, str] = {
    "claude_code": "Hook",
    "antigravity": "Hook",
    "mimo_code": "SQLite",
    "opencode": "SQLite",
    "hermes": "SQLite",
    "trae": "SQLite",
    "codex": "JSONL",
    "qoder": "JSONL",
    "openclaw": "JSONL",
    "cursor": "进程",
    "gemini_cli": "进程",
    "windsurf": "进程",
    "kiro": "进程",
    "qwen_code": "进程",
}

_AGENT_CLI_COMMANDS: dict[str, tuple[str, ...]] = {
    "claude_code": ("claude", "claude-code"),
    "codex": ("codex",),
    "antigravity": ("antigravity", "agy"),
    "mimo_code": ("mimocode", "mimo-code"),
    "cursor": ("cursor", "cursor-agent"),
    "opencode": ("opencode",),
    "gemini_cli": ("gemini",),
    "hermes": ("hermes", "hermes-acp", "hermes-agent"),
    "trae": ("trae", "trae-cli", "traecli"),
    "qoder": ("qoder", "qodercli", "qoderclicn"),
    "openclaw": ("openclaw",),
    "windsurf": ("windsurf",),
    "kiro": ("kiro", "kiro-cli"),
    "qwen_code": ("qwen", "qwen-code"),
}


@dataclass(frozen=True)
class AgentProbeStatus:
    """Single-shot local presence and ingestion-channel metadata for one agent."""

    detected: bool
    badge: str
    detail: str


def _safe_exists(path: Path) -> bool:
    """Return True if ``path`` exists and neither ``path`` nor its parent is unsafe."""
    if is_unsafe_path(path):
        return False
    parent = path.parent
    if parent != path and is_unsafe_path(parent):
        return False
    try:
        return path.exists()
    except OSError:
        return False


def _platform_app_data_dir(app_name: str) -> Path | None:
    if sys.platform == "win32":
        appdata = (os.environ.get("APPDATA") or "").strip()
        base = Path(appdata).expanduser() if appdata else Path.home() / "AppData" / "Roaming"
        return base / app_name
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / app_name
    xdg_cfg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    base = Path(xdg_cfg).expanduser() if xdg_cfg else Path.home() / ".config"
    return base / app_name


def _candidate_paths_by_agent() -> dict[str, tuple[Path, ...]]:
    home = Path.home()
    claude_root, codex_root, agy_root = default_agent_log_roots()
    mimo_db, opencode_db = default_sqlite_agent_db_paths()
    hermes_dbs = default_hermes_db_paths()
    trae_dbs = default_trae_db_paths()
    qoder_roots = default_qoder_log_roots()
    openclaw_roots = default_openclaw_roots()

    def _with_app(paths: list[Path], app_name: str) -> tuple[Path, ...]:
        app_dir = _platform_app_data_dir(app_name)
        if app_dir is not None:
            paths.append(app_dir)
        return tuple(paths)

    return {
        "claude_code": (claude_root, claude_root.parent),
        "codex": (codex_root, codex_root.parent),
        "antigravity": (agy_root, agy_root.parent),
        "mimo_code": (mimo_db, mimo_db.parent),
        "opencode": (opencode_db, opencode_db.parent),
        "hermes": (*hermes_dbs, *(p.parent for p in hermes_dbs)),
        "trae": (*trae_dbs, home / ".trae", home / ".trae-cn"),
        "qoder": (*qoder_roots, home / ".qoder", home / ".qoder-cn"),
        "openclaw": (*openclaw_roots, *(p.parent for p in openclaw_roots)),
        "cursor": _with_app([home / ".cursor"], "Cursor"),
        "gemini_cli": (home / ".gemini" / "settings.json", home / ".gemini" / "oauth_creds.json"),
        "windsurf": _with_app([home / ".codeium" / "windsurf"], "Windsurf"),
        "kiro": _with_app([home / ".kiro"], "Kiro"),
        "qwen_code": (home / ".qwen",),
    }


def _first_existing_path(paths: Iterable[Path]) -> Path | None:
    for p in paths:
        if _safe_exists(p):
            return p
    return None


def _first_cli_hit(commands: Iterable[str]) -> str | None:
    for cmd in commands:
        if shutil.which(cmd):
            return cmd
    return None


def probe_local_agents(
    active_agent_ids: set[str] | None = None,
    *,
    extra_detected_ids: set[str] | None = None,
) -> dict[str, AgentProbeStatus]:
    """Perform one read-only local presence check across all built-in agents."""
    active = set(active_agent_ids) if active_agent_ids else set()
    extra = set(extra_detected_ids) if extra_detected_ids else set()
    candidates = _candidate_paths_by_agent()
    results: dict[str, AgentProbeStatus] = {}

    for entry in AGENT_CATALOG:
        aid = entry.agent_id
        badge = AGENT_SOURCE_BADGES.get(aid, "进程")
        if aid in active:
            results[aid] = AgentProbeStatus(True, badge, "运行中")
            continue
        if aid in extra:
            results[aid] = AgentProbeStatus(True, badge, "已接入 Hook")
            continue
        hit_path = _first_existing_path(candidates.get(aid, ()))
        if hit_path is not None:
            results[aid] = AgentProbeStatus(True, badge, hit_path.name or str(hit_path))
            continue
        hit_cmd = _first_cli_hit(_AGENT_CLI_COMMANDS.get(aid, ()))
        if hit_cmd is not None:
            results[aid] = AgentProbeStatus(True, badge, f"CLI: {hit_cmd}")
            continue
        results[aid] = AgentProbeStatus(False, badge, "未发现")
    return results
