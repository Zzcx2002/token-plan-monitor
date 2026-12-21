"""Pure read-only SQLite, path, profile, and metadata helpers for Orca discovery.

Strict invariants:
- Opens Orca SQLite databases strictly read-only (``?mode=ro`` + ``PRAGMA query_only = ON``)
  with short busy timeout and mtime/size signature caching.
- Never extracts or persists conversation prompts, replies, plan text, or tool arguments.
- Rejects symlinks and Windows junctions via ``is_unsafe_path``.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .agent_log_common import is_unsafe_path

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE = re.compile(r"\s+")
_SAFE_PROFILE_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

_PROVIDER_TO_AGENT_ID: dict[str, str] = {
    "claude": "claude_code",
    "claude_code": "claude_code",
    "claude-code": "claude_code",
    "codex": "codex",
    "antigravity": "antigravity",
    "agy": "antigravity",
    "mimo-code": "mimo_code",
    "mimocode": "mimo_code",
    "mimo_code": "mimo_code",
    "opencode": "opencode",
    "gemini": "gemini_cli",
    "gemini-cli": "gemini_cli",
    "gemini_cli": "gemini_cli",
    "hermes": "hermes",
    "hermes-agent": "hermes",
    "hermes-acp": "hermes",
    "trae": "trae",
    "trae-cli": "trae",
    "traex": "trae",
    "qoder": "qoder",
    "qodercli": "qoder",
    "qoderclicn": "qoder",
    "openclaw": "openclaw",
    "windsurf": "windsurf",
    "kiro": "kiro",
    "qwen": "qwen_code",
    "qwen-code": "qwen_code",
    "qwen_code": "qwen_code",
}


def sanitize_label(text: Any, *, max_length: int = 32) -> str:
    """Normalize a human-readable workspace or tool label without leaking control chars."""
    if not isinstance(text, str):
        return ""
    cleaned = _CONTROL_CHARS.sub(" ", text)
    cleaned = _WHITESPACE.sub(" ", cleaned).strip()
    if len(cleaned) > max_length:
        return cleaned[: max(1, max_length - 1)].rstrip() + "…"
    return cleaned


def norm_path_key(raw: str | Path) -> str:
    """Return a canonical lowercase forward-slash path key for cross-platform lookup."""
    return str(raw).replace("\\", "/").rstrip("/").lower()


def timestamp_from_raw(raw: Any) -> datetime | None:
    """Convert epoch seconds or milliseconds into UTC ``datetime``."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    if val <= 0:
        return None
    if val > 1e12:
        val /= 1000.0
    try:
        return datetime.fromtimestamp(val, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def default_orca_user_data_dir() -> Path | None:
    """Return the platform Orca userData directory (or ``None`` if unsafe/unset)."""
    env_dir = (os.environ.get("ORCA_USER_DATA_DIR") or "").strip()
    if env_dir:
        candidate = Path(env_dir).expanduser()
    elif sys.platform == "win32":
        appdata = (os.environ.get("APPDATA") or "").strip()
        base = Path(appdata).expanduser() if appdata else Path.home() / "AppData" / "Roaming"
        candidate = base / "orca"
    elif sys.platform == "darwin":
        candidate = Path.home() / "Library" / "Application Support" / "orca"
    else:
        xdg_cfg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
        base = Path(xdg_cfg).expanduser() if xdg_cfg else Path.home() / ".config"
        candidate = base / "orca"
    if is_unsafe_path(candidate):
        return None
    return candidate


def normalize_orca_provider(raw: Any) -> str:
    """Map an Orca provider string to canonical ``agent_id``."""
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip().lower()
    return _PROVIDER_TO_AGENT_ID.get(cleaned, cleaned)


def sqlite_mtime_signature(db_path: Path) -> tuple[int, int, int, int]:
    """Return ``(db_mtime_ns, db_size, wal_mtime_ns, wal_size)`` without opening SQLite."""
    if is_unsafe_path(db_path):
        return 0, 0, 0, 0
    try:
        st = db_path.stat(follow_symlinks=False)
        db_sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return 0, 0, 0, 0
    wal_path = db_path.with_name(f"{db_path.name}-wal")
    if is_unsafe_path(wal_path):
        return db_sig[0], db_sig[1], 0, 0
    try:
        wal_st = wal_path.stat(follow_symlinks=False)
        return db_sig[0], db_sig[1], wal_st.st_mtime_ns, wal_st.st_size
    except OSError:
        return db_sig[0], db_sig[1], 0, 0


def open_sqlite_readonly(db_path: Path, *, timeout: float = 0.25) -> sqlite3.Connection | None:
    """Open ``db_path`` strictly read-only with ``query_only=ON`` and short busy timeout."""
    if (
        is_unsafe_path(db_path)
        or is_unsafe_path(db_path.with_name(f"{db_path.name}-wal"))
        or is_unsafe_path(db_path.with_name(f"{db_path.name}-shm"))
    ):
        return None
    conn: sqlite3.Connection | None = None
    try:
        if not db_path.is_file():
            return None
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=timeout, check_same_thread=False)
        conn.execute("PRAGMA query_only = ON;")
        conn.execute(f"PRAGMA busy_timeout = {max(50, int(timeout * 1000))};")
        return conn
    except (sqlite3.Error, OSError, ValueError):
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        return None


def safe_dir(path: Path) -> Path | None:
    """Return ``path`` when it is a safe non-symlink directory."""
    if is_unsafe_path(path):
        return None
    try:
        return path if path.is_dir() else None
    except OSError:
        return None


def safe_file(path: Path) -> Path | None:
    """Return ``path`` when it is a safe non-symlink regular file."""
    if is_unsafe_path(path):
        return None
    try:
        return path if path.is_file() else None
    except OSError:
        return None


def read_active_profile_id(base_dir: Path) -> str:
    """Read active Orca profile ID from ``orca-profile-index.json``."""
    idx_path = base_dir / "orca-profile-index.json"
    if is_unsafe_path(idx_path):
        return "local-default"
    try:
        raw = json.loads(idx_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return "local-default"
    if isinstance(raw, dict):
        pid = raw.get("activeProfileId")
        if isinstance(pid, str):
            clean = pid.strip()
            if clean not in (".", "..") and _SAFE_PROFILE_ID.fullmatch(clean):
                return clean
    return "local-default"


def load_profile_workspace_maps(
    profile_db: Path,
) -> tuple[dict[str, str], dict[str, str], tuple[Path, ...]]:
    """Return ``(folder_ws_id->label, worktree_id->label, workspace_paths)``."""
    folder_labels: dict[str, str] = {}
    worktree_labels: dict[str, str] = {}
    ws_paths: list[Path] = []

    conn = open_sqlite_readonly(profile_db)
    if conn is None:
        return folder_labels, worktree_labels, ()
    try:
        docs: dict[str, Any] = {}
        try:
            for dom, payload in conn.execute(
                "SELECT domain, payload FROM profile_state_documents "
                "WHERE domain IN ('bots', 'folderWorkspaces', 'worktreeMeta', 'repos')"
            ):
                try:
                    docs[str(dom)] = json.loads(payload)
                except (TypeError, json.JSONDecodeError):
                    continue
        except sqlite3.Error:
            pass

        raw_folders = docs.get("folderWorkspaces")
        if isinstance(raw_folders, list):
            for fw in raw_folders:
                if not isinstance(fw, dict):
                    continue
                fid = fw.get("id")
                name = sanitize_label(fw.get("name"))
                fpath = fw.get("folderPath")
                if isinstance(fid, str) and fid:
                    if name:
                        folder_labels[f"folder:{fid}"] = name
                    if isinstance(fpath, str) and fpath.strip():
                        fnorm = norm_path_key(fpath)
                        if "/.orca/" in fnorm or fnorm.endswith("/.orca") or "/orca/workspaces/" in fnorm:
                            ws_paths.append(Path(fpath.strip()))

        raw_bots = docs.get("bots")
        if isinstance(raw_bots, list):
            for bot in raw_bots:
                if not isinstance(bot, dict):
                    continue
                fw_id = bot.get("folderWorkspaceId")
                bname = sanitize_label(bot.get("name"))
                if isinstance(fw_id, str) and fw_id and bname:
                    folder_labels[f"folder:{fw_id}"] = bname

        raw_wt_meta = docs.get("worktreeMeta")
        if isinstance(raw_wt_meta, dict):
            for wt_id, meta in raw_wt_meta.items():
                if isinstance(wt_id, str) and isinstance(meta, dict):
                    dname = sanitize_label(meta.get("displayName"))
                    if dname:
                        worktree_labels[wt_id] = dname

        try:
            for part_key, payload in conn.execute(
                "SELECT part_key, payload FROM profile_state_document_parts WHERE domain = 'worktreeMeta'"
            ):
                try:
                    parsed_key = json.loads(part_key)
                    wt_id = parsed_key[0] if isinstance(parsed_key, list) and parsed_key else str(part_key)
                    meta = json.loads(payload)
                except (TypeError, json.JSONDecodeError):
                    wt_id = str(part_key)
                    meta = None
                if isinstance(wt_id, str) and isinstance(meta, dict):
                    dname = sanitize_label(meta.get("displayName"))
                    if dname:
                        worktree_labels[wt_id] = dname
        except sqlite3.Error:
            pass
    finally:
        conn.close()

    return folder_labels, worktree_labels, tuple(ws_paths)


def extract_workspace_info(
    workspace_id: str,
    folder_labels: dict[str, str],
    worktree_labels: dict[str, str],
) -> tuple[str, str]:
    """Return ``(workspace_label, workspace_path)`` from an Orca ``workspaceId``."""
    ws_id = (workspace_id or "").strip()
    if not ws_id:
        return "", ""
    if ws_id.startswith("folder:"):
        return folder_labels.get(ws_id, ""), ""
    ws_path = ws_id.split("::", 1)[1].strip() if "::" in ws_id else ""
    label = worktree_labels.get(ws_id, "")
    if not label and ws_path:
        leaf = Path(ws_path.replace("\\", "/")).name
        label = sanitize_label(leaf)
    return label, ws_path


def extract_native_ids(adopted: Any, rec: dict[str, Any]) -> tuple[str, ...]:
    """Extract candidate native CLI/IDE session IDs from an Orca session record."""
    ids: list[str] = []
    if isinstance(adopted, str) and adopted.strip():
        ids.append(adopted.strip())
    chain = rec.get("providerHandleChain")
    if isinstance(chain, list):
        for item in reversed(chain):
            if not isinstance(item, dict):
                continue
            handle = item.get("handle")
            if not isinstance(handle, dict):
                continue
            for key in ("nativeId", "sessionId", "threadId"):
                val = handle.get(key)
                if isinstance(val, str) and val.strip() and val.strip() not in ids:
                    ids.append(val.strip())
    return tuple(ids)


def extract_account_home(rec: dict[str, Any]) -> tuple[str, Path | None]:
    """Extract managed ``accountHome`` environment variable and directory path."""
    for source_obj in (rec.get("launchedAccount"), rec):
        if not isinstance(source_obj, dict):
            continue
        ah = source_obj.get("accountHome")
        if not isinstance(ah, dict):
            continue
        var = ah.get("variable")
        path_raw = ah.get("path")
        if isinstance(path_raw, str) and path_raw.strip():
            return (var.strip() if isinstance(var, str) else ""), Path(path_raw.strip()).expanduser()
    return "", None
