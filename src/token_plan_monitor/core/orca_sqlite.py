"""Pure read-only SQLite, path, profile, and metadata helpers for Orca discovery.

Strict invariants:
- Opens Orca SQLite databases strictly read-only (``?mode=ro`` + ``PRAGMA query_only = ON``)
  with short busy timeout and mtime/size signature caching.
- Never extracts or persists conversation prompts, replies, plan text, or tool arguments.
- Rejects symlinks and Windows junctions via ``is_unsafe_path``.
"""
from __future__ import annotations

import ctypes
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
    """Convert epoch seconds or milliseconds (or ISO string) into UTC ``datetime``."""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            raw = float(text)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
                return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
            except ValueError:
                return None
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


def timestamp_ms_from_raw(raw: Any) -> int:
    """Convert epoch seconds, epoch milliseconds, or ISO string into integer milliseconds."""
    dt = timestamp_from_raw(raw)
    return int(dt.timestamp() * 1000.0) if dt is not None else 0


def sqlite_cache_key(db_path: Path) -> tuple[str, int, int, int, int]:
    """Return dual-file cache key ``(db_path, db_mtime_ns, db_size, wal_mtime_ns, wal_size)``."""
    m_ns, size, wal_m_ns, wal_size = sqlite_mtime_signature(db_path)
    return (str(db_path), m_ns, size, wal_m_ns, wal_size)


def _table_column_meta(conn: sqlite3.Connection, table: str) -> dict[str, tuple[str, bool]]:
    """Return ``{col_name: (type_upper, is_notnull)}`` via ``PRAGMA table_xinfo``."""
    try:
        rows = conn.execute(f"PRAGMA table_xinfo({table})").fetchall()
    except sqlite3.Error:
        try:
            rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        except sqlite3.Error:
            return {}
    return {str(r[1]): (str(r[2] or "").upper(), bool(r[3])) for r in rows if len(r) > 3 and r[1]}


def table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    """Return column names for ``table`` via ``PRAGMA table_xinfo`` (includes generated cols)."""
    return set(_table_column_meta(conn, table))


def table_indexes(conn: sqlite3.Connection, table: str) -> set[str]:
    """Return index names registered on ``table`` in ``sqlite_master``."""
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = ?",
            (table,),
        ).fetchall()
    except sqlite3.Error:
        return set()
    return {str(row[0]) for row in rows if row and row[0]}


def is_pid_alive(pid: int) -> bool:
    """Fast stdlib OS check whether ``pid`` currently exists and is running."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if handle:
                try:
                    code = ctypes.c_ulong(0)
                    if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                        return int(code.value) == 259  # STILL_ACTIVE
                    return True
                finally:
                    kernel32.CloseHandle(handle)
            return int(kernel32.GetLastError()) == 5  # ERROR_ACCESS_DENIED => exists
        except OSError:
            return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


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


def extract_lease_meta(rec: dict[str, Any]) -> tuple[str, bool, int | None, int]:
    """Return ``(claim_status, lease_live, owner_pid, slept_at_ms)`` from session record."""
    raw_lease = rec.get("lease")
    lease: dict[str, Any] = raw_lease if isinstance(raw_lease, dict) else {}
    claim_status = str(lease.get("claimStatus") or "").strip()
    raw_owner = lease.get("ownerProcess")
    owner: dict[str, Any] = raw_owner if isinstance(raw_owner, dict) else {}
    raw_pid = owner.get("pid")
    owner_pid = int(raw_pid) if isinstance(raw_pid, int) and not isinstance(raw_pid, bool) and raw_pid > 0 else None
    raw_slept = rec.get("sleptAt")
    if raw_slept in (None, False, 0, ""):
        raw_slept = lease.get("sleptAt")
    slept_ms = timestamp_ms_from_raw(raw_slept)
    if slept_ms == 0 and raw_slept not in (None, False, 0, ""):
        slept_ms = 1
    reopened_ms = timestamp_ms_from_raw(rec.get("reopenedAt"))
    is_slept = slept_ms > 0 and slept_ms > reopened_ms
    lease_live = claim_status == "live" and not is_slept
    return claim_status, lease_live, owner_pid, slept_ms


def agy_subdir_mtime_sig(agy_dir: Path, live_hints: tuple[str, ...]) -> tuple[tuple[str, int], ...]:
    """Fast stat signature of live-lease ``agy-sessions/*`` subdirs so new ``brain/`` creation is never missed."""
    if is_unsafe_path(agy_dir) or not live_hints:
        return ()
    out: list[tuple[str, int]] = []
    for name in live_hints[:16]:
        sub = agy_dir / name
        if is_unsafe_path(sub):
            continue
        try:
            out.append((name, sub.stat(follow_symlinks=False).st_mtime_ns))
        except OSError:
            continue
    return tuple(out)


def live_agy_dir_hints(agy_dir: Path, sessions: Any) -> tuple[str, ...]:
    """Extract top-level ``agy-sessions/<name>`` directory names for live-lease sessions."""
    agy_norm = norm_path_key(agy_dir)
    prefix = agy_norm + "/" if agy_norm else ""
    hints: list[str] = []
    for s in sessions:
        if not s.lease_live or s.account_home_path is None:
            continue
        ah_norm = norm_path_key(s.account_home_path)
        if prefix and ah_norm.startswith(prefix):
            seg = ah_norm[len(prefix):].split("/", 1)[0]
            if seg and seg not in hints:
                hints.append(seg)
    return tuple(hints)


def scan_agy_brain_roots(agy_dir: Path, priority_dir_names: tuple[str, ...] = ()) -> tuple[Path, ...]:
    """Discover ``agy-sessions/*/brain`` dirs, prioritizing live-lease dirs first."""
    if safe_dir(agy_dir) is None:
        return ()
    ordered: list[Path] = []
    seen: set[str] = set()
    for name in priority_dir_names:
        if not name or "/" in name or "\\" in name or name in (".", ".."):
            continue
        brain = safe_dir(agy_dir / name / "brain")
        if brain is not None:
            key = norm_path_key(brain)
            if key not in seen:
                seen.add(key)
                ordered.append(brain)
    rest: list[Path] = []
    try:
        with os.scandir(agy_dir) as it:
            for entry in it:
                try:
                    if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                        continue
                    brain = safe_dir(Path(entry.path) / "brain")
                    if brain is not None:
                        key = norm_path_key(brain)
                        if key not in seen:
                            seen.add(key)
                            rest.append(brain)
                except OSError:
                    continue
    except OSError:
        pass
    rest.sort(key=lambda p: str(p))
    return tuple(ordered + rest)


def read_journal_subagent_links(
    conn: sqlite3.Connection,
    session_ids: list[str],
) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, ...]]]:
    """Read structural embedded subagent IDs from ``journal_item_subagent_names`` and ``journal_items``.

    Returns ``(subagent_id -> (parent_orca_session_id, group_key), parent_sid -> (subagent_ids...))``.
    Strictly excludes all message/prompt/body columns.
    """
    parent_by_sub: dict[str, tuple[str, str]] = {}
    subs_by_parent: dict[str, list[str]] = {}
    if not session_ids:
        return parent_by_sub, {}

    def _record(parent_sid: str, sub_id: str, group_key: str = "") -> None:
        ps = parent_sid.strip()
        ss = sub_id.strip()
        if not ps or not ss or ps == ss:
            return
        if ss not in parent_by_sub or (group_key and not parent_by_sub[ss][1]):
            parent_by_sub[ss] = (ps, group_key)
        lst = subs_by_parent.setdefault(ps, [])
        if ss not in lst:
            lst.append(ss)

    placeholders = ",".join("?" for _ in session_ids)
    sn_meta = _table_column_meta(conn, "journal_item_subagent_names")
    sn_cols = set(sn_meta)
    if {"session_id", "subagent_id"}.issubset(sn_cols):
        sn_hid_nn = sn_meta.get("hidden", ("", False))[1]
        hid_filter = (" AND hidden = 0" if sn_hid_nn else " AND COALESCE(hidden, 0) = 0") if "hidden" in sn_cols else ""
        try:
            for row in conn.execute(
                f"SELECT session_id, subagent_id FROM journal_item_subagent_names WHERE session_id IN ({placeholders}){hid_filter}",
                session_ids,
            ):
                _record(str(row[0] or ""), str(row[1] or ""))
        except sqlite3.Error:
            pass

    ji_meta = _table_column_meta(conn, "journal_items")
    ji_cols = set(ji_meta)
    if "session_id" in ji_cols and any(c in ji_cols for c in ("subagent_row", "subagent_group_key", "producer_parent_ref")):
        sr_col = "subagent_row" if "subagent_row" in ji_cols else "NULL"
        gk_col = "subagent_group_key" if "subagent_group_key" in ji_cols else "NULL"
        pr_col = "producer_parent_ref" if "producer_parent_ref" in ji_cols else "NULL"
        pa_col = "producer_agent_id" if "producer_agent_id" in ji_cols else "NULL"
        has_hidden = "hidden" in ji_cols
        hid_nn = ji_meta.get("hidden", ("", False))[1]
        sr_is_int = "INT" in ji_meta.get("subagent_row", ("", False))[0]
        hid_filter = (" AND hidden = 0" if hid_nn else " AND COALESCE(hidden, 0) = 0") if has_hidden else ""
        ji_idxs = table_indexes(conn, "journal_items")

        def _consume_subagent_rows(rows_iter: Any) -> None:
            for row in rows_iter:
                sid = str(row[0] or "").strip()
                sub_row = str(row[1] or "").strip()
                grp_key = sanitize_label(row[2], max_length=32) if isinstance(row[2], str) else ""
                parent_ref = str(row[3] or "").strip()
                prod_agent = str(row[4] or "").strip()
                has_sub_marker = bool(sub_row) and sub_row.lower() not in ("0", "false")
                if prod_agent and sid and (has_sub_marker or grp_key):
                    _record(sid, prod_agent, grp_key)
                if has_sub_marker and sub_row.lower() not in ("1", "true") and sid:
                    _record(sid, sub_row, grp_key)
                if parent_ref and sid and parent_ref != sid:
                    _record(parent_ref, sid, grp_key)

        used_partial = False
        # Orca schema enforces hidden NOT NULL DEFAULT 0 & integer subagent_row (0/1 only).
        if (
            has_hidden and hid_nn and sr_is_int and "producer_parent_ref" in ji_cols and "producer_agent_id" in ji_cols
            and {"journal_items_producer_parent", "journal_items_producer_ordinal"}.issubset(ji_idxs)
        ):
            try:
                base_sel = f"SELECT session_id, {sr_col}, {gk_col}, {pr_col}, {pa_col} FROM journal_items WHERE session_id IN ({placeholders}) AND hidden = 0"
                _consume_subagent_rows(conn.execute(f"{base_sel} AND producer_parent_ref IS NOT NULL", session_ids))
                pa_extra = " AND (subagent_row != 0 OR subagent_group_key IS NOT NULL)" if {"subagent_row", "subagent_group_key"}.issubset(ji_cols) else ""
                _consume_subagent_rows(conn.execute(f"{base_sel} AND producer_agent_id IS NOT NULL{pa_extra}", session_ids))
                used_partial = True
            except sqlite3.Error:
                used_partial = False

        if not used_partial:
            try:
                _consume_subagent_rows(
                    conn.execute(
                        f"SELECT session_id, {sr_col}, {gk_col}, {pr_col}, {pa_col} FROM journal_items "
                        f"WHERE session_id IN ({placeholders}){hid_filter} "
                        f"AND (({sr_col} IS NOT NULL AND {sr_col} NOT IN ('', '0', 0, 'false', 'FALSE')) "
                        f"OR ({gk_col} IS NOT NULL AND {gk_col} != '') OR ({pr_col} IS NOT NULL AND {pr_col} != ''))",
                        session_ids,
                    )
                )
            except sqlite3.Error:
                pass

    return parent_by_sub, {k: tuple(v) for k, v in subs_by_parent.items()}


def query_journal_activity_rows(
    conn: sqlite3.Connection, session_ids: list[str]
) -> dict[str, list[tuple[str, str, int, Any, str, str, Any, Any]]]:
    """Query recent active/completed structural rows from ``journal_items`` (zero text bodies)."""
    items_by_sid: dict[str, list[tuple[str, str, int, Any, str, str, Any, Any]]] = {}
    if not session_ids:
        return items_by_sid
    placeholders = ",".join("?" for _ in session_ids)
    ji_meta = _table_column_meta(conn, "journal_items")
    ji_cols = set(ji_meta)
    has_hidden = "hidden" in ji_cols
    hid_nn = ji_meta.get("hidden", ("", False))[1]
    hid_filter = (" AND hidden = 0" if hid_nn else " AND COALESCE(hidden, 0) = 0") if has_hidden else ""
    ji_idxs = table_indexes(conn, "journal_items")
    outer_select = (
        "SELECT session_id, kind, ls, ordinal, turn_completed_at, "
        "COALESCE(json_extract(payload_json, '$.body.name'), '') AS body_name, "
        "COALESCE(json_extract(payload_json, '$.body.displayName'), '') AS body_display, "
        "json_extract(payload_json, '$.body.startedAt') AS started_at, "
        "json_extract(payload_json, '$.body.completedAt') AS completed_at "
    )

    if has_hidden and hid_nn and {"journal_items_unsettled", "journal_items_status_pending"}.issubset(ji_idxs):
        try:
            raw_by_sid: dict[str, dict[tuple[str, str, int], tuple[str, str, int, Any, str, str, Any, Any]]] = {}

            def _ingest(sql_q: str) -> None:
                for r in conn.execute(sql_q, session_ids):
                    sid = str(r[0])
                    tup = (str(r[1]), str(r[2]), int(r[3] or 0), r[4], str(r[5] or ""), str(r[6] or ""), r[7], r[8])
                    raw_by_sid.setdefault(sid, {})[(tup[0], tup[1], tup[2])] = tup

            _ingest(
                outer_select
                + "FROM (SELECT session_id, kind, lifecycle_state AS ls, ordinal, turn_completed_at, payload_json, "
                "ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY ordinal DESC) AS rn "
                "FROM journal_items INDEXED BY journal_items_status_pending "
                f"WHERE session_id IN ({placeholders}) AND hidden = 0 "
                "AND kind IN ('approval', 'question') AND lifecycle_state = 'pending') "
                "WHERE rn <= 16 ORDER BY ordinal DESC"
            )
            unsettled_pred = (
                "(lifecycle_state IN ('running', 'pending') OR live_work = 1) AND ("
                "(kind IN ('approval', 'question') AND lifecycle_state IN ('pending', 'open', 'requested', 'waiting', 'in_progress')) "
                "OR (kind IN ('tool-call', 'turn') AND lifecycle_state IN ('running', 'in_progress', 'pending', 'streaming', 'open')))"
                if "live_work" in ji_cols
                else "lifecycle_state IN ('running', 'pending') AND kind IN ('tool-call', 'turn')"
            )
            _ingest(
                outer_select
                + "FROM (SELECT session_id, kind, COALESCE(lifecycle_state, '') AS ls, ordinal, turn_completed_at, payload_json, "
                "ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY ordinal DESC) AS rn "
                "FROM journal_items INDEXED BY journal_items_unsettled "
                f"WHERE session_id IN ({placeholders}) AND hidden = 0 AND {unsettled_pred}) "
                "WHERE rn <= 16 ORDER BY ordinal DESC"
            )
            if "turn_id" in ji_cols and "journal_items_status_turn" in ji_idxs:
                turn_from, turn_pred = "FROM journal_items INDEXED BY journal_items_status_turn ", "AND turn_id IS NOT NULL AND kind = 'turn' AND lifecycle_state = 'completed'"
            elif "turn_marker" in ji_cols and "journal_items_turn_marker" in ji_idxs:
                turn_from, turn_pred = "FROM journal_items INDEXED BY journal_items_turn_marker ", "AND turn_marker = 1 AND kind = 'turn' AND lifecycle_state = 'completed'"
            else:
                turn_from, turn_pred = "FROM journal_items ", "AND kind = 'turn' AND lifecycle_state = 'completed'"
            _ingest(
                outer_select
                + "FROM (SELECT session_id, kind, lifecycle_state AS ls, ordinal, turn_completed_at, payload_json, "
                "ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY ordinal DESC) AS rn "
                f"{turn_from}WHERE session_id IN ({placeholders}) AND hidden = 0 {turn_pred}) "
                "WHERE rn <= 16 ORDER BY ordinal DESC"
            )
            for sid, dedup_map in raw_by_sid.items():
                items_by_sid[sid] = sorted(dedup_map.values(), key=lambda x: x[2], reverse=True)[:16]
            return items_by_sid
        except sqlite3.OperationalError:
            items_by_sid.clear()

    sql = (
        outer_select
        + "FROM ("
        "  SELECT session_id, kind, COALESCE(lifecycle_state, '') AS ls, ordinal, turn_completed_at, payload_json, "
        "  ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY ordinal DESC) AS rn "
        f"  FROM journal_items WHERE session_id IN ({placeholders}){hid_filter} "
        "  AND ("
        "    (kind IN ('approval', 'question') AND lifecycle_state IN ('pending', 'open', 'requested', 'waiting', 'in_progress'))"
        "    OR (kind IN ('tool-call', 'turn') AND lifecycle_state IN ('running', 'in_progress', 'pending', 'streaming', 'open'))"
        "    OR (kind = 'turn' AND lifecycle_state = 'completed')"
        "  )"
        ") WHERE rn <= 16 ORDER BY ordinal DESC"
    )
    for row in conn.execute(sql, session_ids):
        items_by_sid.setdefault(str(row[0]), []).append(
            (str(row[1]), str(row[2]), int(row[3] or 0), row[4], str(row[5] or ""), str(row[6] or ""), row[7], row[8])
        )
    return items_by_sid
