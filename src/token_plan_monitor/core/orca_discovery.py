"""Read-only Orca local state discovery, workspace resolution, and live activity probing.

Strict invariants:
- Opens Orca SQLite databases strictly read-only (`?mode=ro` + `PRAGMA query_only = ON`)
  with short busy timeout and mtime/size signature caching.
- Never extracts or persists conversation prompts, replies, plan text, or tool arguments.
- Rejects symlinks and Windows junctions via ``is_unsafe_path``.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .agent_log_common import discover_openclaw_roots_from_homes, is_unsafe_path
from .orca_sqlite import (
    default_orca_user_data_dir as default_orca_user_data_dir,
)
from .orca_sqlite import (
    extract_account_home,
    extract_native_ids,
    extract_workspace_info,
    load_profile_workspace_maps,
    norm_path_key,
    read_active_profile_id,
    safe_dir,
    safe_file,
    sanitize_label,
    timestamp_from_raw,
)
from .orca_sqlite import (
    normalize_orca_provider as normalize_orca_provider,
)
from .orca_sqlite import (
    open_sqlite_readonly as open_sqlite_readonly,
)
from .orca_sqlite import (
    sqlite_mtime_signature as sqlite_mtime_signature,
)

_GENERIC_APPROVAL_DETAILS = frozenset(("等待审批", "等待确认", "等待权限确认"))
_HEX_UUID_ID = re.compile(r"^[0-9a-fA-F-]+$")
_ID_DELIM = frozenset("-_:")


@dataclass(frozen=True)
class OrcaSessionInfo:
    """Metadata for one Orca-managed agent session (zero prompt/message text)."""

    orca_session_id: str
    agent_id: str
    native_session_ids: tuple[str, ...]
    workspace_label: str = ""
    workspace_path: str = ""
    account_home_var: str = ""
    account_home_path: Path | None = None
    lease_live: bool = False
    last_turn_state: str = ""
    last_turn_at_ms: int = 0
    updated_at_ms: int = 0


@dataclass(frozen=True)
class OrcaDiscoveredRoots:
    """Additional local log/DB roots discovered from Orca."""

    antigravity_brain_roots: tuple[Path, ...] = ()
    claude_project_roots: tuple[Path, ...] = ()
    codex_session_roots: tuple[Path, ...] = ()
    mimocode_db_paths: tuple[Path, ...] = ()
    opencode_db_paths: tuple[Path, ...] = ()
    hermes_db_paths: tuple[Path, ...] = ()
    openclaw_roots: tuple[Path, ...] = ()
    orca_workspace_roots: tuple[Path, ...] = ()


@dataclass(frozen=True)
class OrcaLiveActivity:
    """Live turn/tool/approval status observed from Orca ``journal_items``."""

    orca_session_id: str
    agent_id: str
    native_session_id: str
    phase: str
    detail: str
    workspace_label: str = ""
    started_at: datetime | None = None
    updated_at: datetime = datetime.fromtimestamp(0, tz=UTC)


class OrcaSessionIndex:
    """Fast lookup index mapping native session IDs and local paths to Orca sessions."""

    def __init__(
        self,
        sessions: tuple[OrcaSessionInfo, ...] = (),
        *,
        orca_user_data_dir: Path | None = None,
        orca_workspace_roots: tuple[Path, ...] = (),
        workspace_labels_by_path: dict[str, str] | None = None,
    ) -> None:
        self.sessions_by_id: dict[str, OrcaSessionInfo] = {s.orca_session_id: s for s in sessions}
        self.by_native_id: dict[tuple[str, str], OrcaSessionInfo] = {}
        for s in sorted(sessions, key=lambda item: (item.lease_live, item.updated_at_ms)):
            for nid in s.native_session_ids:
                if nid:
                    self.by_native_id[(s.agent_id, nid)] = s
        self.orca_user_data_dir = orca_user_data_dir
        self._orca_data_norm = norm_path_key(orca_user_data_dir) if orca_user_data_dir is not None else ""
        self.orca_workspace_roots = orca_workspace_roots
        self._ws_norms = tuple(
            p for p in (norm_path_key(r) for r in orca_workspace_roots) if p
        )
        self._ws_labels = dict(workspace_labels_by_path or {})

    def lookup_by_native_id(self, agent_id: str, native_id: str) -> OrcaSessionInfo | None:
        clean = (native_id or "").strip()
        if not clean:
            return None
        exact = self.by_native_id.get((agent_id, clean))
        if exact is not None or len(clean) < 8:
            return exact
        clean_hex = bool(_HEX_UUID_ID.fullmatch(clean))
        for (s_agent, s_nid), info in self.by_native_id.items():
            if s_agent != agent_id or len(s_nid) < 8:
                continue
            shorter, longer = (clean, s_nid) if len(clean) <= len(s_nid) else (s_nid, clean)
            if not longer.startswith(shorter):
                continue
            if (clean_hex and _HEX_UUID_ID.fullmatch(s_nid)) or (
                len(longer) > len(shorter) and longer[len(shorter)] in _ID_DELIM
            ):
                return info
        return None

    def is_orca_managed_path(self, path: Path) -> bool:
        norm = norm_path_key(path)
        if not norm:
            return False
        if self._orca_data_norm and (norm == self._orca_data_norm or norm.startswith(self._orca_data_norm + "/")):
            return True
        if "/.orca/" in norm or norm.endswith("/.orca") or "/orca/workspaces/" in norm or "-orca-workspaces-" in norm:
            return True
        for ws in self._ws_norms:
            if norm == ws or norm.startswith(ws + "/"):
                return True
        return False

    def workspace_label_for_native(self, agent_id: str, native_id: str) -> str:
        info = self.lookup_by_native_id(agent_id, native_id)
        return info.workspace_label if info is not None else ""

    def workspace_label_for_path(self, path: Path) -> str:
        norm = norm_path_key(path)
        return self._ws_labels.get(norm, "")


class OrcaDiscoveryCache:
    """Thread-safe mtime-cached discovery and live-activity reader for Orca."""

    def __init__(
        self,
        *,
        user_data_dir: Path | None = None,
        index_ttl_seconds: float = 8.0,
        min_refresh_cooldown_seconds: float = 2.5,
    ) -> None:
        self._user_data_dir = user_data_dir
        self._index_ttl_seconds = index_ttl_seconds
        self._min_refresh_cooldown_seconds = float(min_refresh_cooldown_seconds)
        self._lock = threading.RLock()
        self._reset_locked(include_live=True)

    def _reset_locked(self, *, include_live: bool = False) -> None:
        self._cached_base: str | None = None
        self._cached_sig: tuple[Any, ...] | None = None
        self._cached_at_mono: float = -1.0
        self._cached_roots = OrcaDiscoveredRoots()
        self._cached_index = OrcaSessionIndex()
        self._profile_sig: tuple[Any, ...] | None = None
        self._profile_maps: tuple[dict[str, str], dict[str, str], tuple[Path, ...]] = ({}, {}, ())
        self._agy_sig: tuple[Any, ...] | None = None
        self._agy_roots: tuple[Path, ...] = ()
        self._domain_sig: tuple[Any, ...] | None = None
        self._domain_refreshed_at_mono: float = -1e9
        self._sessions_by_id: dict[str, OrcaSessionInfo] = {}
        self._seen_domain_sids: set[str] = set()
        self._session_row_count: int = 0
        self._session_max_updated_at: int = 0
        if include_live:
            self._cached_live_sig: tuple[Any, ...] | None = None
            self._cached_live_at_utc: float = -1.0
            self._cached_live: list[OrcaLiveActivity] = []

    def clear(self) -> None:
        with self._lock:
            self._reset_locked(include_live=True)

    @staticmethod
    def _parse_session_row(
        sid: Any,
        adopted: Any,
        rec_json: Any,
        folder_labels: dict[str, str],
        worktree_labels: dict[str, str],
    ) -> OrcaSessionInfo | None:
        try:
            rec = json.loads(rec_json)
        except (TypeError, json.JSONDecodeError):
            return None
        if not isinstance(rec, dict):
            return None
        agent_id = normalize_orca_provider(rec.get("provider"))
        if not agent_id:
            return None
        native_ids = extract_native_ids(adopted, rec)
        raw_loc = rec.get("location")
        loc: dict[str, Any] = raw_loc if isinstance(raw_loc, dict) else {}
        ws_id = str(loc.get("workspaceId") or "")
        ws_label, ws_path = extract_workspace_info(ws_id, folder_labels, worktree_labels)
        ah_var, ah_path = extract_account_home(rec)
        raw_lease = rec.get("lease")
        lease: dict[str, Any] = raw_lease if isinstance(raw_lease, dict) else {}
        lease_live = str(lease.get("claimStatus") or "") == "live"
        raw_last_turn = rec.get("lastTurn")
        last_turn: dict[str, Any] = raw_last_turn if isinstance(raw_last_turn, dict) else {}
        lt_state = str(last_turn.get("state") or "")
        lt_at = int(last_turn.get("at") or 0) if isinstance(last_turn.get("at"), (int, float)) else 0
        upd = int(rec.get("updatedAt") or 0) if isinstance(rec.get("updatedAt"), (int, float)) else 0
        return OrcaSessionInfo(
            orca_session_id=str(sid),
            agent_id=agent_id,
            native_session_ids=native_ids,
            workspace_label=ws_label,
            workspace_path=ws_path,
            account_home_var=ah_var,
            account_home_path=ah_path,
            lease_live=lease_live,
            last_turn_state=lt_state,
            last_turn_at_ms=lt_at,
            updated_at_ms=upd,
        )

    @staticmethod
    def _scan_agy_roots(agy_dir: Path) -> tuple[Path, ...]:
        agy_roots: list[Path] = []
        if safe_dir(agy_dir) is not None:
            try:
                with os.scandir(agy_dir) as it:
                    for entry in it:
                        try:
                            if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                                continue
                            brain = safe_dir(Path(entry.path) / "brain")
                            if brain is not None:
                                agy_roots.append(brain)
                        except OSError:
                            continue
            except OSError:
                pass
        return tuple(sorted(agy_roots, key=lambda p: str(p)))

    def _reload_domain_sessions(
        self,
        domain_db: Path,
        folder_labels: dict[str, str],
        worktree_labels: dict[str, str],
        *,
        force_full: bool,
    ) -> tuple[dict[str, OrcaSessionInfo], set[str], int, int]:
        with self._lock:
            prev_sessions = dict(self._sessions_by_id)
            prev_seen = set(self._seen_domain_sids)
            prev_count = self._session_row_count
            prev_max_upd = self._session_max_updated_at
            has_prev = self._domain_sig is not None

        conn = open_sqlite_readonly(domain_db)
        if conn is None:
            return {}, set(), 0, 0
        try:
            cols = {
                str(r[1])
                for r in conn.execute("PRAGMA table_info(agent_session_records)")
                if len(r) > 1 and r[1]
            }
            upd_col = "updatedAt" if "updatedAt" in cols else ("updated_at" if "updated_at" in cols else None)
            count_row = conn.execute("SELECT COUNT(*) FROM agent_session_records").fetchone()
            row_count = int(count_row[0]) if count_row else 0

            def _do_full() -> tuple[dict[str, OrcaSessionInfo], set[str], int, int]:
                new_sessions: dict[str, OrcaSessionInfo] = {}
                seen_sids: set[str] = set()
                max_upd = 0
                select_sql = (
                    f"SELECT session_id, adopted_native_id, record_json, {upd_col} FROM agent_session_records"
                    if upd_col is not None
                    else "SELECT session_id, adopted_native_id, record_json FROM agent_session_records"
                )
                for row in conn.execute(select_sql):
                    sid = str(row[0])
                    seen_sids.add(sid)
                    if upd_col is not None and isinstance(row[3], (int, float)):
                        max_upd = max(max_upd, int(row[3]))
                    info = self._parse_session_row(row[0], row[1], row[2], folder_labels, worktree_labels)
                    if info is not None:
                        new_sessions[info.orca_session_id] = info
                        max_upd = max(max_upd, info.updated_at_ms)
                return new_sessions, seen_sids, row_count, max_upd

            can_incremental = (
                not force_full
                and has_prev
                and upd_col is not None
                and row_count >= prev_count
                and prev_max_upd > 0
            )
            if not can_incremental:
                return _do_full()

            merged = prev_sessions
            seen_sids = prev_seen
            max_upd = prev_max_upd
            new_sids_found = 0
            inc_sql = (
                f"SELECT session_id, adopted_native_id, record_json, {upd_col} "
                f"FROM agent_session_records WHERE {upd_col} >= ?"
            )
            for row in conn.execute(inc_sql, (prev_max_upd,)):
                sid = str(row[0])
                if sid not in seen_sids:
                    seen_sids.add(sid)
                    new_sids_found += 1
                if isinstance(row[3], (int, float)):
                    max_upd = max(max_upd, int(row[3]))
                info = self._parse_session_row(row[0], row[1], row[2], folder_labels, worktree_labels)
                if info is not None:
                    merged[info.orca_session_id] = info
                    max_upd = max(max_upd, info.updated_at_ms)
                else:
                    merged.pop(sid, None)
            if row_count > prev_count and new_sids_found < (row_count - prev_count):
                return _do_full()
            return merged, seen_sids, row_count, max_upd
        except sqlite3.Error:
            return prev_sessions, prev_seen, prev_count, prev_max_upd
        finally:
            conn.close()

    def _resolve_base_dir(self) -> Path | None:
        base = self._user_data_dir if self._user_data_dir is not None else default_orca_user_data_dir()
        if base is None or is_unsafe_path(base):
            return None
        try:
            return base if base.is_dir() else None
        except OSError:
            return None

    def refresh_index(self, *, now_mono: float | None = None) -> tuple[OrcaDiscoveredRoots, OrcaSessionIndex]:
        mono = time.monotonic() if now_mono is None else now_mono
        base = self._resolve_base_dir()
        if base is None:
            self.clear()
            with self._lock:
                return self._cached_roots, self._cached_index

        base_str = str(base)
        domain_db = base / "agent-session-domain.db"
        profile_id = read_active_profile_id(base)
        profiles_dir = base / "profiles"
        profile_dir = profiles_dir / profile_id
        if is_unsafe_path(profiles_dir) or is_unsafe_path(profile_dir):
            profile_db = base / "__unsafe_profile_db__"
        else:
            profile_db = profile_dir / "profile-state.db"
        agy_dir = base / "agy-sessions"
        try:
            agy_mtime = agy_dir.stat(follow_symlinks=False).st_mtime_ns if not is_unsafe_path(agy_dir) and agy_dir.is_dir() else 0
        except OSError:
            agy_mtime = 0

        domain_db_sig = sqlite_mtime_signature(domain_db)
        profile_db_sig = sqlite_mtime_signature(profile_db)
        domain_sig = (str(domain_db), domain_db_sig)
        profile_sig = (str(profile_db), profile_db_sig)
        agy_sig = (str(agy_dir), agy_mtime)
        sig = (base_str, domain_db_sig, profile_db_sig, agy_mtime)

        with self._lock:
            if self._cached_base != base_str:
                self._reset_locked(include_live=False)
                self._cached_base = base_str
            if (
                self._cached_sig == sig
                and self._cached_at_mono >= 0.0
                and 0.0 <= (mono - self._cached_at_mono) < self._index_ttl_seconds
            ):
                return self._cached_roots, self._cached_index
            profile_changed = self._profile_sig != profile_sig
            agy_changed = self._agy_sig != agy_sig
            domain_changed = self._domain_sig != domain_sig
            domain_cooldown_ok = (
                self._domain_sig is None
                or (mono - self._domain_refreshed_at_mono) >= self._min_refresh_cooldown_seconds
            )
            if (
                not profile_changed
                and not agy_changed
                and domain_changed
                and not domain_cooldown_ok
                and self._cached_sig is not None
            ):
                return self._cached_roots, self._cached_index
            cached_profile_maps = self._profile_maps
            cached_agy_roots = self._agy_roots
            cached_sessions = dict(self._sessions_by_id)
            effective_domain_db_sig = self._domain_sig[1] if self._domain_sig is not None else domain_db_sig

        if profile_changed:
            folder_labels, worktree_labels, ws_paths_tuple = load_profile_workspace_maps(profile_db)
            with self._lock:
                self._profile_sig = profile_sig
                self._profile_maps = (folder_labels, worktree_labels, ws_paths_tuple)
        else:
            folder_labels, worktree_labels, ws_paths_tuple = cached_profile_maps

        if agy_changed:
            agy_roots = self._scan_agy_roots(agy_dir)
            with self._lock:
                self._agy_sig = agy_sig
                self._agy_roots = agy_roots
        else:
            agy_roots = cached_agy_roots

        need_domain_reload = (domain_changed and domain_cooldown_ok) or profile_changed
        if need_domain_reload:
            sessions_by_id, seen_sids, row_count, max_upd = self._reload_domain_sessions(
                domain_db,
                folder_labels,
                worktree_labels,
                force_full=profile_changed,
            )
            effective_domain_db_sig = domain_db_sig
            with self._lock:
                self._sessions_by_id = sessions_by_id
                self._seen_domain_sids = seen_sids
                self._session_row_count = row_count
                self._session_max_updated_at = max_upd
                self._domain_sig = domain_sig
                self._domain_refreshed_at_mono = mono
        else:
            sessions_by_id = cached_sessions

        ws_paths = list(ws_paths_tuple)
        claude_roots: list[Path] = []
        codex_roots: list[Path] = []
        mimo_dbs: list[Path] = []
        oc_dbs: list[Path] = []
        hermes_dbs: list[Path] = []
        openclaw_homes: list[Path] = []
        ws_labels_by_path: dict[str, str] = {}
        seen_paths: set[str] = set()

        def _add_unique(target: list[Path], cand: Path | None) -> None:
            if cand is None:
                return
            key = norm_path_key(cand)
            if key and key not in seen_paths:
                seen_paths.add(key)
                target.append(cand)

        sessions = list(sessions_by_id.values())
        for info in sessions:
            if info.workspace_path:
                wnorm = norm_path_key(info.workspace_path)
                if "/.orca/" in wnorm or wnorm.endswith("/.orca") or "/orca/workspaces/" in wnorm:
                    ws_paths.append(Path(info.workspace_path))
                if info.workspace_label:
                    ws_labels_by_path[wnorm] = info.workspace_label
            ah_path = info.account_home_path
            if ah_path is not None and not is_unsafe_path(ah_path):
                if info.account_home_var == "CLAUDE_CONFIG_DIR":
                    _add_unique(claude_roots, safe_dir(ah_path / "projects"))
                elif info.account_home_var == "CODEX_HOME":
                    _add_unique(codex_roots, safe_dir(ah_path / "sessions"))
                elif info.account_home_var == "XDG_DATA_HOME":
                    _add_unique(mimo_dbs, safe_file(ah_path / "mimocode" / "mimocode.db"))
                    _add_unique(oc_dbs, safe_file(ah_path / "opencode" / "opencode.db"))
                elif info.account_home_var == "HERMES_HOME":
                    _add_unique(hermes_dbs, safe_file(ah_path / "state.db"))
                elif info.account_home_var == "OPENCLAW_HOME":
                    openclaw_homes.append(ah_path)

        # Codex runtime home under Orca userData
        _add_unique(codex_roots, safe_dir(base / "codex-runtime-home" / "home" / "sessions"))

        default_ws_dir = Path.home() / "orca" / "workspaces"
        if safe_dir(default_ws_dir) is not None:
            ws_paths.append(default_ws_dir)

        home_norm = norm_path_key(Path.home())
        dedup_ws: list[Path] = []
        ws_seen: set[str] = set()
        for wp in ws_paths:
            key = norm_path_key(wp)
            if not key or key in ws_seen:
                continue
            # Never treat $HOME, its ancestors, or filesystem roots as exclusive Orca workspaces.
            if home_norm == key or home_norm.startswith(key + "/") or len(wp.parts) <= 1:
                continue
            ws_seen.add(key)
            dedup_ws.append(wp)

        roots = OrcaDiscoveredRoots(
            antigravity_brain_roots=agy_roots,
            claude_project_roots=tuple(claude_roots),
            codex_session_roots=tuple(codex_roots),
            mimocode_db_paths=tuple(mimo_dbs),
            opencode_db_paths=tuple(oc_dbs),
            hermes_db_paths=tuple(hermes_dbs),
            openclaw_roots=discover_openclaw_roots_from_homes(openclaw_homes),
            orca_workspace_roots=tuple(dedup_ws),
        )
        index = OrcaSessionIndex(
            tuple(sessions),
            orca_user_data_dir=base,
            orca_workspace_roots=roots.orca_workspace_roots,
            workspace_labels_by_path=ws_labels_by_path,
        )
        with self._lock:
            self._cached_sig = (base_str, effective_domain_db_sig, profile_db_sig, agy_mtime)
            self._cached_at_mono = mono
            self._cached_roots = roots
            self._cached_index = index
        return roots, index

    def poll_live_activities(
        self,
        now_utc: datetime,
        *,
        lookback_seconds: float = 180.0,
        completed_ttl_seconds: float = 15.0,
    ) -> list[OrcaLiveActivity]:
        """Return currently running, waiting-approval, or recently completed Orca sessions."""
        _, index = self.refresh_index()
        base = index.orca_user_data_dir
        if base is None:
            return []
        domain_db = base / "agent-session-domain.db"
        db_sig = sqlite_mtime_signature(domain_db)
        if db_sig[0] == 0 and db_sig[1] == 0:
            return []

        now_ts = now_utc.timestamp()
        now_ms = int(now_ts * 1000.0)
        cutoff_ms = now_ms - int(lookback_seconds * 1000.0)

        candidates = sorted(
            (
                s for s in index.sessions_by_id.values()
                if s.lease_live or s.last_turn_state == "open" or s.updated_at_ms >= cutoff_ms
            ),
            key=lambda s: (s.lease_live, s.last_turn_state == "open", s.updated_at_ms),
            reverse=True,
        )[:64]
        if not candidates:
            return []

        with self._lock:
            if (
                self._cached_live_sig == db_sig
                and self._cached_live_at_utc >= 0.0
                and 0.0 <= (now_ts - self._cached_live_at_utc) < 1.0
            ):
                return list(self._cached_live)

        by_sid: dict[str, OrcaSessionInfo] = {s.orca_session_id: s for s in candidates}
        items_by_sid: dict[str, list[tuple[str, str, int, Any, str, str, Any, Any]]] = {}

        conn = open_sqlite_readonly(domain_db)
        if conn is not None:
            try:
                placeholders = ",".join("?" for _ in by_sid)
                sql = (
                    "SELECT session_id, kind, ls, ordinal, turn_completed_at, body_name, body_display, started_at, completed_at "
                    "FROM ("
                    "  SELECT session_id, kind, COALESCE(lifecycle_state, '') AS ls, ordinal, turn_completed_at, "
                    "  COALESCE(json_extract(payload_json, '$.body.name'), '') AS body_name, "
                    "  COALESCE(json_extract(payload_json, '$.body.displayName'), '') AS body_display, "
                    "  json_extract(payload_json, '$.body.startedAt') AS started_at, "
                    "  json_extract(payload_json, '$.body.completedAt') AS completed_at, "
                    "  ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY ordinal DESC) AS rn "
                    f"  FROM journal_items WHERE session_id IN ({placeholders}) "
                    "  AND ("
                    "    (kind IN ('approval', 'question') AND COALESCE(lifecycle_state, '') IN ('pending', 'open', 'requested', 'waiting', 'in_progress'))"
                    "    OR (kind IN ('tool-call', 'turn') AND COALESCE(lifecycle_state, '') IN ('running', 'in_progress', 'pending', 'streaming', 'open'))"
                    "    OR (kind = 'turn' AND COALESCE(lifecycle_state, '') = 'completed')"
                    "  )"
                    ") WHERE rn <= 16 ORDER BY ordinal DESC"
                )
                for row in conn.execute(sql, list(by_sid.keys())):
                    sid = str(row[0])
                    items_by_sid.setdefault(sid, []).append(
                        (str(row[1]), str(row[2]), int(row[3] or 0), row[4], str(row[5] or ""), str(row[6] or ""), row[7], row[8])
                    )
            except sqlite3.Error:
                pass
            finally:
                conn.close()

        activities: list[OrcaLiveActivity] = []
        for sid, s in by_sid.items():
            rows = items_by_sid.get(sid, ())
            completed_turns = [r for r in rows if r[0] == "turn" and r[1] == "completed"]
            max_comp_ord = max((r[2] for r in completed_turns), default=-1)
            turn_active = s.lease_live or s.last_turn_state == "open"
            approvals = [r for r in rows if r[0] == "approval" and r[2] > max_comp_ord] if turn_active else []
            questions = [r for r in rows if r[0] == "question" and r[2] > max_comp_ord] if turn_active else []
            running_tools = [r for r in rows if r[0] == "tool-call" and r[2] > max_comp_ord] if turn_active else []
            running_turns = [r for r in rows if r[0] == "turn" and r[1] != "completed" and r[2] > max_comp_ord]

            phase = ""
            detail = ""
            started_at: datetime | None = None
            updated_at = timestamp_from_raw(s.updated_at_ms) or now_utc

            if approvals:
                top = approvals[0]
                phase = "waiting_approval"
                label_hint = sanitize_label(top[5] or top[4], max_length=28)
                detail = (
                    f"等待审批 · {label_hint}"
                    if label_hint and label_hint not in _GENERIC_APPROVAL_DETAILS
                    else "等待审批"
                )
                started_at = timestamp_from_raw(top[6]) or updated_at
            elif questions:
                phase = "waiting_approval"
                detail = "等待回答问题"
                started_at = timestamp_from_raw(questions[0][6]) or updated_at
            elif running_tools:
                top = running_tools[0]
                phase = "running"
                tname = sanitize_label(top[4] or top[5], max_length=24)
                detail = f"执行 {tname}" if tname else "执行工具"
                started_at = timestamp_from_raw(top[6]) or updated_at
            elif running_turns or (s.last_turn_state == "open" and (s.lease_live or s.updated_at_ms >= cutoff_ms)):
                phase = "running"
                detail = "思考中"
                if running_turns:
                    started_at = timestamp_from_raw(running_turns[0][6])
                if started_at is None:
                    started_at = timestamp_from_raw(s.last_turn_at_ms) or updated_at
            elif completed_turns:
                top = completed_turns[0]
                comp_dt = timestamp_from_raw(top[3] or top[7])
                if comp_dt is not None and 0.0 <= (now_ts - comp_dt.timestamp()) <= completed_ttl_seconds:
                    phase = "completed"
                    detail = "回合已完成"
                    started_at = timestamp_from_raw(top[6])
                    updated_at = comp_dt

            if not phase:
                continue

            native_id = s.native_session_ids[0] if s.native_session_ids else ""
            activities.append(
                OrcaLiveActivity(
                    orca_session_id=sid,
                    agent_id=s.agent_id,
                    native_session_id=native_id,
                    phase=phase,
                    detail=detail,
                    workspace_label=s.workspace_label,
                    started_at=started_at,
                    updated_at=updated_at,
                )
            )

        with self._lock:
            self._cached_live_sig = db_sig
            self._cached_live_at_utc = now_ts
            self._cached_live = list(activities)
        return activities
