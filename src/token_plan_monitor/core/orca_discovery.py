"""Read-only Orca local state discovery, workspace resolution, and live activity probing.

Strict invariants:
- Opens Orca SQLite databases strictly read-only (`?mode=ro` + `PRAGMA query_only = ON`)
  with short busy timeout and dual-file (db + wal) mtime/size signature caching.
- Never extracts or persists conversation prompts, replies, plan text, or tool arguments.
- Rejects symlinks and Windows junctions via ``is_unsafe_path``.
"""
from __future__ import annotations

import hashlib
import json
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
    agy_subdir_mtime_sig,
    extract_account_home,
    extract_lease_meta,
    extract_native_ids,
    extract_workspace_info,
    live_agy_dir_hints,
    load_profile_workspace_maps,
    norm_path_key,
    query_journal_activity_rows,
    read_active_profile_id,
    read_journal_subagent_links,
    safe_dir,
    safe_file,
    sanitize_label,
    scan_agy_brain_roots,
    sqlite_cache_key,
    table_columns,
    timestamp_from_raw,
    timestamp_ms_from_raw,
)
from .orca_sqlite import (
    default_orca_user_data_dir as default_orca_user_data_dir,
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
_ORCA_WAITING_WINDOW_SECONDS = 600.0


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
    lease_claim_status: str = ""
    owner_pid: int | None = None
    lease_slept_at_ms: int = 0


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
    hot_antigravity_brain_roots: tuple[Path, ...] = ()


@dataclass(frozen=True)
class OrcaLiveActivity:
    """Live turn/tool/approval/waiting status observed from Orca ``journal_items``."""

    orca_session_id: str
    agent_id: str
    native_session_id: str
    phase: str
    detail: str
    workspace_label: str = ""
    started_at: datetime | None = None
    updated_at: datetime = datetime.fromtimestamp(0, tz=UTC)
    owner_pid: int | None = None
    parent_orca_session_id: str | None = None
    subagent_group_key: str = ""


class OrcaSessionIndex:
    """Fast lookup index mapping native session IDs and local paths to Orca sessions."""

    def __init__(
        self,
        sessions: tuple[OrcaSessionInfo, ...] = (),
        *,
        orca_user_data_dir: Path | None = None,
        orca_workspace_roots: tuple[Path, ...] = (),
        workspace_labels_by_path: dict[str, str] | None = None,
        embedded_subagent_parents: dict[str, tuple[str, str]] | None = None,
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
        self._ws_norms = tuple(p for p in (norm_path_key(r) for r in orca_workspace_roots) if p)
        self._ws_labels = dict(workspace_labels_by_path or {})
        self.embedded_subagent_parents: dict[str, tuple[str, str]] = dict(embedded_subagent_parents or {})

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

    def lookup_by_orca_session_id(self, orca_session_id: str) -> OrcaSessionInfo | None:
        clean = (orca_session_id or "").strip()
        if clean.startswith("orca_session_id:"):
            clean = clean[len("orca_session_id:"):].strip()
        return self.sessions_by_id.get(clean) if clean else None

    def is_orca_managed_path(self, path: Path) -> bool:
        norm = norm_path_key(path)
        if not norm:
            return False
        if self._orca_data_norm and (norm == self._orca_data_norm or norm.startswith(self._orca_data_norm + "/")):
            return True
        if "/.orca/" in norm or norm.endswith("/.orca") or "/orca/workspaces/" in norm or "-orca-workspaces-" in norm:
            return True
        return any(norm == ws or norm.startswith(ws + "/") for ws in self._ws_norms)

    def workspace_label_for_native(self, agent_id: str, native_id: str) -> str:
        info = self.lookup_by_native_id(agent_id, native_id)
        return info.workspace_label if info is not None else ""

    def workspace_label_for_path(self, path: Path) -> str:
        return self._ws_labels.get(norm_path_key(path), "")


class OrcaDiscoveryCache:
    """Thread-safe dual-file mtime-cached discovery and live-activity reader for Orca."""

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

    @property
    def user_data_dir(self) -> Path | None:
        return self._user_data_dir

    @property
    def min_refresh_cooldown_seconds(self) -> float:
        return self._min_refresh_cooldown_seconds

    def _reset_locked(self, *, include_live: bool = False) -> None:
        self._cached_base: str | None = None
        self._cached_sig: tuple[Any, ...] | None = None
        self._cached_at_mono: float = -1.0
        self._cached_roots, self._cached_index = OrcaDiscoveredRoots(), OrcaSessionIndex()
        self._profile_sig: tuple[Any, ...] | None = None
        self._profile_maps: tuple[dict[str, str], dict[str, str], tuple[Path, ...]] = ({}, {}, ())
        self._agy_sig: tuple[Any, ...] | None = None
        self._agy_scanned_at_mono: float = -1e9
        self._agy_roots: tuple[Path, ...] = ()
        self._ah_sig: tuple[tuple[str, str], ...] | None = None
        self._ah_resolved: tuple[tuple[Path, ...], ...] = ((), (), (), (), (), (), ())
        self._domain_sig: tuple[Any, ...] | None = None
        self._domain_refreshed_at_mono: float = -1e9
        self._sessions_by_id: dict[str, OrcaSessionInfo] = {}
        self._session_fingerprints: dict[str, tuple[Any, int, bytes]] = {}
        self._seen_domain_sids: set[str] = set()
        self._session_row_count, self._session_max_updated_at = 0, 0
        self._embedded_subagent_parents: dict[str, tuple[str, str]] = {}
        if include_live:
            self._cached_live_sig: tuple[Any, ...] | None = None
            self._cached_live_at_utc: float = -1.0
            self._cached_live_expires_at_utc: float | None = None
            self._cached_live: list[OrcaLiveActivity] = []

    def clear(self) -> None:
        with self._lock:
            self._reset_locked(include_live=True)

    def embedded_subagent_parents(self) -> dict[str, tuple[str, str]]:
        with self._lock:
            return dict(self._embedded_subagent_parents)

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
        ws_label, ws_path = extract_workspace_info(str(loc.get("workspaceId") or ""), folder_labels, worktree_labels)
        ah_var, ah_path = extract_account_home(rec)
        claim_status, lease_live, owner_pid, slept_ms = extract_lease_meta(rec)
        raw_lt = rec.get("lastTurn")
        last_turn: dict[str, Any] = raw_lt if isinstance(raw_lt, dict) else {}
        lt_state = str(last_turn.get("state") or "")
        lt_at = timestamp_ms_from_raw(last_turn.get("at") or last_turn.get("settledAt"))
        upd = timestamp_ms_from_raw(rec.get("updatedAt"))
        return OrcaSessionInfo(
            orca_session_id=str(sid), agent_id=agent_id, native_session_ids=native_ids,
            workspace_label=ws_label, workspace_path=ws_path, account_home_var=ah_var,
            account_home_path=ah_path, lease_live=lease_live, last_turn_state=lt_state,
            last_turn_at_ms=lt_at, updated_at_ms=upd, lease_claim_status=claim_status,
            owner_pid=owner_pid, lease_slept_at_ms=slept_ms,
        )

    @staticmethod
    def _scan_agy_roots(agy_dir: Path) -> tuple[Path, ...]:
        return scan_agy_brain_roots(agy_dir)

    @staticmethod
    def _record_fingerprint(adopted: Any, rec_len: Any, rec_json: Any) -> tuple[Any, int, bytes]:
        raw = rec_json if isinstance(rec_json, str) else ""
        rlen = int(rec_len) if isinstance(rec_len, int) else len(raw)
        digest = hashlib.blake2b(raw.encode("utf-8", "surrogatepass"), digest_size=16).digest()
        return (adopted, rlen, digest)

    def _reload_domain_sessions(
        self, domain_db: Path, folder_labels: dict[str, str], worktree_labels: dict[str, str], *, force_full: bool,
    ) -> tuple[dict[str, OrcaSessionInfo], dict[str, tuple[Any, int, bytes]], set[str], int, int]:
        with self._lock:
            prev_sessions = dict(self._sessions_by_id)
            prev_fps = {} if force_full else dict(self._session_fingerprints)
            prev_seen = set(self._seen_domain_sids)
            prev_count = self._session_row_count
            prev_max_upd = self._session_max_updated_at
            has_prev = self._domain_sig is not None

        conn = open_sqlite_readonly(domain_db)
        if conn is None:
            return {}, {}, set(), 0, 0
        try:
            cols = table_columns(conn, "agent_session_records")
            if "session_id" not in cols or "record_json" not in cols:
                return {}, {}, set(), 0, 0
            has_adopted = "adopted_native_id" in cols
            upd_col = "updatedAt" if "updatedAt" in cols else ("updated_at" if "updated_at" in cols else None)
            sel_cols = ["session_id", "adopted_native_id" if has_adopted else "NULL", "LENGTH(record_json)", "record_json"]
            if upd_col is not None:
                sel_cols.append(upd_col)
            base_select = f"SELECT {', '.join(sel_cols)} FROM agent_session_records"

            def _do_full(count_hint: int | None = None) -> tuple[dict[str, OrcaSessionInfo], dict[str, tuple[Any, int, bytes]], set[str], int, int]:
                new_sessions: dict[str, OrcaSessionInfo] = {}
                new_fps: dict[str, tuple[Any, int, bytes]] = {}
                seen_sids: set[str] = set()
                max_upd = 0
                for row in conn.execute(base_select):
                    sid = str(row[0])
                    seen_sids.add(sid)
                    if upd_col is not None and isinstance(row[4], (int, float)):
                        max_upd = max(max_upd, int(row[4]))
                    fp = self._record_fingerprint(row[1], row[2], row[3])
                    new_fps[sid] = fp
                    if not force_full and prev_fps.get(sid) == fp and sid in prev_sessions:
                        new_sessions[sid] = prev_sessions[sid]
                        continue
                    info = self._parse_session_row(row[0], row[1], row[3], folder_labels, worktree_labels)
                    if info is not None:
                        new_sessions[info.orca_session_id] = info
                return new_sessions, new_fps, seen_sids, (count_hint if count_hint is not None else len(seen_sids)), max_upd

            if upd_col is None:
                return _do_full()

            count_row = conn.execute("SELECT COUNT(*) FROM agent_session_records").fetchone()
            row_count = int(count_row[0]) if count_row else 0
            if not (not force_full and has_prev and row_count >= prev_count and prev_max_upd > 0):
                return _do_full(row_count)

            merged, merged_fps, seen_sids, max_upd, new_sids = prev_sessions, dict(prev_fps), prev_seen, prev_max_upd, 0
            for row in conn.execute(f"{base_select} WHERE {upd_col} >= ?", (prev_max_upd,)):
                sid = str(row[0])
                if sid not in seen_sids:
                    seen_sids.add(sid)
                    new_sids += 1
                if isinstance(row[4], (int, float)):
                    max_upd = max(max_upd, int(row[4]))
                fp = self._record_fingerprint(row[1], row[2], row[3])
                if merged_fps.get(sid) == fp and sid in merged:
                    continue
                merged_fps[sid] = fp
                info = self._parse_session_row(row[0], row[1], row[3], folder_labels, worktree_labels)
                if info is not None:
                    merged[info.orca_session_id] = info
                else:
                    merged.pop(sid, None)
            if new_sids != (row_count - prev_count):
                return _do_full(row_count)
            return merged, merged_fps, seen_sids, row_count, max_upd
        except sqlite3.Error:
            return prev_sessions, prev_fps, prev_seen, prev_count, prev_max_upd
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
        profile_db = (
            base / "__unsafe_profile_db__"
            if is_unsafe_path(profiles_dir) or is_unsafe_path(profile_dir)
            else profile_dir / "profile-state.db"
        )
        agy_dir = base / "agy-sessions"
        try:
            agy_mtime = agy_dir.stat(follow_symlinks=False).st_mtime_ns if not is_unsafe_path(agy_dir) and agy_dir.is_dir() else 0
        except OSError:
            agy_mtime = 0

        domain_sig = sqlite_cache_key(domain_db)
        profile_sig = sqlite_cache_key(profile_db)
        with self._lock:
            prev_sessions_snapshot = tuple(self._sessions_by_id.values())
        agy_sub_sig = agy_subdir_mtime_sig(agy_dir, live_agy_dir_hints(agy_dir, prev_sessions_snapshot))
        agy_sig = (str(agy_dir), agy_mtime, agy_sub_sig)
        sig = (base_str, domain_sig, profile_sig, agy_mtime, agy_sub_sig)

        with self._lock:
            if self._cached_base != base_str:
                self._reset_locked(include_live=False)
                self._cached_base = base_str
            ttl_valid = self._cached_at_mono >= 0.0 and 0.0 <= (mono - self._cached_at_mono) < self._index_ttl_seconds
            if self._cached_sig == sig and ttl_valid:
                return self._cached_roots, self._cached_index
            profile_changed = self._profile_sig != profile_sig
            agy_cold_due = self._agy_sig is None or not (0.0 <= (mono - self._agy_scanned_at_mono) < 60.0)
            agy_changed = self._agy_sig != agy_sig or agy_cold_due
            domain_changed = self._domain_sig != domain_sig
            domain_cooldown_ok = (
                self._domain_sig is None
                or (mono - self._domain_refreshed_at_mono) >= self._min_refresh_cooldown_seconds
            )
            if (
                not profile_changed and not agy_changed and domain_changed
                and not domain_cooldown_ok and self._cached_sig is not None
            ):
                return self._cached_roots, self._cached_index
            cached_profile_maps, cached_agy_roots = self._profile_maps, self._agy_roots
            cached_sessions = dict(self._sessions_by_id)
            effective_domain_sig = self._domain_sig if self._domain_sig is not None else domain_sig

        if profile_changed:
            folder_labels, worktree_labels, ws_paths_tuple = load_profile_workspace_maps(profile_db)
            with self._lock:
                self._profile_sig = profile_sig
                self._profile_maps = (folder_labels, worktree_labels, ws_paths_tuple)
        else:
            folder_labels, worktree_labels, ws_paths_tuple = cached_profile_maps

        need_domain_reload = (domain_changed and domain_cooldown_ok) or profile_changed
        if need_domain_reload:
            sessions_by_id, session_fps, seen_sids, row_count, max_upd = self._reload_domain_sessions(
                domain_db, folder_labels, worktree_labels, force_full=profile_changed,
            )
            effective_domain_sig = domain_sig
            with self._lock:
                self._sessions_by_id = sessions_by_id
                self._session_fingerprints = session_fps
                self._seen_domain_sids = seen_sids
                self._session_row_count = row_count
                self._session_max_updated_at = max_upd
                self._domain_sig = domain_sig
                self._domain_refreshed_at_mono = mono
        else:
            sessions_by_id = cached_sessions

        live_hints = live_agy_dir_hints(agy_dir, sessions_by_id.values())
        if need_domain_reload and live_hints:
            agy_sub_sig = agy_subdir_mtime_sig(agy_dir, live_hints)
            agy_sig = (str(agy_dir), agy_mtime, agy_sub_sig)
        live_set = {norm_path_key(agy_dir / h / "brain") for h in live_hints} if live_hints else set()
        if agy_changed:
            raw_agy = self._scan_agy_roots(agy_dir)
            agy_roots = (
                tuple(sorted(raw_agy, key=lambda p: (0 if norm_path_key(p) in live_set else 1, str(p))))
                if (live_set and raw_agy)
                else raw_agy
            )
            with self._lock:
                self._agy_sig = agy_sig
                self._agy_scanned_at_mono = mono
                self._agy_roots = agy_roots
        else:
            agy_roots = cached_agy_roots

        ws_paths = list(ws_paths_tuple)
        ws_labels_by_path: dict[str, str] = {}
        sessions = list(sessions_by_id.values())
        ah_pairs: list[tuple[str, str]] = []
        for info in sessions:
            if info.workspace_path:
                wnorm = norm_path_key(info.workspace_path)
                if "/.orca/" in wnorm or wnorm.endswith("/.orca") or "/orca/workspaces/" in wnorm:
                    ws_paths.append(Path(info.workspace_path))
                if info.workspace_label:
                    ws_labels_by_path[wnorm] = info.workspace_label
            if info.account_home_path is not None:
                ah_pairs.append((info.account_home_var, str(info.account_home_path)))
        ah_sig = tuple(sorted(set(ah_pairs)))
        with self._lock:
            ah_hit = self._ah_sig == ah_sig
            cached_ah = self._ah_resolved
        if ah_hit:
            ah_agy, ah_claude, ah_codex, ah_mimo, ah_oc, ah_hermes, ah_openclaw = cached_ah
        else:
            seen_ah: set[str] = set()
            t_lists: list[list[Path]] = [[] for _ in range(7)]
            t_agy, t_claude, t_codex, t_mimo, t_oc, t_hermes, t_oc_homes = t_lists

            def _add_ah(target: list[Path], cand: Path | None) -> None:
                if cand is not None and (key := norm_path_key(cand)) and key not in seen_ah:
                    seen_ah.add(key)
                    target.append(cand)

            for ah_var, ah_str in ah_sig:
                ah_path = Path(ah_str)
                if is_unsafe_path(ah_path):
                    continue
                if ah_var == "CLAUDE_CONFIG_DIR":
                    _add_ah(t_claude, safe_dir(ah_path / "projects"))
                elif ah_var == "CODEX_HOME":
                    _add_ah(t_codex, safe_dir(ah_path / "sessions"))
                elif ah_var == "GEMINI_HOME":
                    _add_ah(t_agy, safe_dir(ah_path / "antigravity" / "brain"))
                    _add_ah(t_agy, safe_dir(ah_path / "brain"))
                elif ah_var == "XDG_DATA_HOME":
                    _add_ah(t_mimo, safe_file(ah_path / "mimocode" / "mimocode.db"))
                    _add_ah(t_oc, safe_file(ah_path / "opencode" / "opencode.db"))
                elif ah_var == "HERMES_HOME":
                    _add_ah(t_hermes, safe_file(ah_path / "state.db"))
                elif ah_var == "OPENCLAW_HOME":
                    t_oc_homes.append(ah_path)
            _add_ah(t_codex, safe_dir(base / "codex-runtime-home" / "home" / "sessions"))
            ah_agy, ah_claude, ah_codex, ah_mimo, ah_oc, ah_hermes, ah_openclaw = (
                tuple(t_agy), tuple(t_claude), tuple(t_codex), tuple(t_mimo),
                tuple(t_oc), tuple(t_hermes), discover_openclaw_roots_from_homes(t_oc_homes),
            )
            with self._lock:
                self._ah_sig = ah_sig
                self._ah_resolved = (ah_agy, ah_claude, ah_codex, ah_mimo, ah_oc, ah_hermes, ah_openclaw)

        seen_agy: set[str] = set()
        agy_all: list[Path] = []
        for r in (*agy_roots, *ah_agy):
            if (key := norm_path_key(r)) and key not in seen_agy:
                seen_agy.add(key)
                agy_all.append(r)

        default_ws_dir = Path.home() / "orca" / "workspaces"
        if safe_dir(default_ws_dir) is not None:
            ws_paths.append(default_ws_dir)

        home_norm = norm_path_key(Path.home())
        dedup_ws: list[Path] = []
        ws_seen: set[str] = set()
        for wp in ws_paths:
            key = norm_path_key(wp)
            if not key or key in ws_seen or home_norm == key or home_norm.startswith(key + "/") or len(wp.parts) <= 1:
                continue
            ws_seen.add(key)
            dedup_ws.append(wp)

        hot_agy = tuple(p for p in agy_all if norm_path_key(p) in live_set) if live_set else ()
        roots = OrcaDiscoveredRoots(
            antigravity_brain_roots=tuple(agy_all), claude_project_roots=ah_claude,
            codex_session_roots=ah_codex, mimocode_db_paths=ah_mimo,
            opencode_db_paths=ah_oc, hermes_db_paths=ah_hermes,
            openclaw_roots=ah_openclaw, orca_workspace_roots=tuple(dedup_ws),
            hot_antigravity_brain_roots=hot_agy,
        )
        with self._lock:
            embedded_parents = dict(self._embedded_subagent_parents)
        index = OrcaSessionIndex(
            tuple(sessions),
            orca_user_data_dir=base,
            orca_workspace_roots=roots.orca_workspace_roots,
            workspace_labels_by_path=ws_labels_by_path,
            embedded_subagent_parents=embedded_parents,
        )
        with self._lock:
            self._cached_sig = (base_str, effective_domain_sig, profile_sig, agy_mtime, agy_sub_sig)
            self._cached_at_mono, self._cached_roots, self._cached_index = mono, roots, index
        return roots, index

    def poll_live_activities(
        self, now_utc: datetime, *, lookback_seconds: float = 180.0,
        completed_ttl_seconds: float = 15.0,
        waiting_window_seconds: float = _ORCA_WAITING_WINDOW_SECONDS,
        alive_pids: set[int] | None = None,
    ) -> list[OrcaLiveActivity]:
        """Return currently running, waiting-approval, or completed Orca sessions."""
        _, index = self.refresh_index()
        base = index.orca_user_data_dir
        if base is None:
            return []
        domain_db = base / "agent-session-domain.db"
        db_cache_key = sqlite_cache_key(domain_db)
        if db_cache_key[1] == 0 and db_cache_key[2] == 0:
            return []

        now_ts = now_utc.timestamp()
        now_ms = int(now_ts * 1000.0)
        cutoff_ms = now_ms - int(lookback_seconds * 1000.0)

        live_or_open = [s for s in index.sessions_by_id.values() if s.lease_live or s.last_turn_state == "open"]
        live_ids = {s.orca_session_id for s in live_or_open}
        recent_other = sorted(
            (s for s in index.sessions_by_id.values() if s.orca_session_id not in live_ids and s.updated_at_ms >= cutoff_ms),
            key=lambda s: s.updated_at_ms, reverse=True,
        )[:128]
        candidates = sorted(
            live_or_open, key=lambda s: (s.lease_live, s.last_turn_state == "open", s.updated_at_ms), reverse=True,
        ) + recent_other
        if not candidates:
            return []

        cand_state_sig = tuple(
            (
                s.orca_session_id, s.updated_at_ms, s.lease_live, s.last_turn_state, s.owner_pid,
                (s.owner_pid in alive_pids) if (alive_pids is not None and s.owner_pid) else None,
            )
            for s in candidates
        )
        with self._lock:
            domain_in_sync = self._domain_sig == db_cache_key
            live_sig = (db_cache_key, self._domain_sig, self._profile_sig, cand_state_sig, lookback_seconds, completed_ttl_seconds)
            if (
                domain_in_sync
                and self._cached_live_sig == live_sig
                and self._cached_live_at_utc >= 0.0
                and now_ts >= self._cached_live_at_utc
                and (self._cached_live_expires_at_utc is None or now_ts <= self._cached_live_expires_at_utc)
            ):
                return list(self._cached_live)

        by_sid: dict[str, OrcaSessionInfo] = {s.orca_session_id: s for s in candidates}
        items_by_sid: dict[str, list[tuple[str, str, int, Any, str, str, Any, Any]]] = {}
        embedded_parents: dict[str, tuple[str, str]] = {}

        conn = open_sqlite_readonly(domain_db)
        if conn is not None:
            try:
                sids_list = list(by_sid.keys())
                items_by_sid = query_journal_activity_rows(conn, sids_list)
                embedded_parents, _ = read_journal_subagent_links(conn, sids_list)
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
            phase, detail, started_at, updated_at = "", "", None, timestamp_from_raw(s.updated_at_ms) or now_utc
            if approvals:
                top = approvals[0]
                label_hint = sanitize_label(top[5] or top[4], max_length=28)
                phase = "waiting_approval"
                detail = f"等待审批 · {label_hint}" if label_hint and label_hint not in _GENERIC_APPROVAL_DETAILS else "等待审批"
                started_at = timestamp_from_raw(top[6]) or updated_at
            elif questions:
                phase, detail, started_at = "waiting_approval", "等待回答问题", timestamp_from_raw(questions[0][6]) or updated_at
            elif running_tools:
                top = running_tools[0]
                tname = sanitize_label(top[4] or top[5], max_length=24)
                phase, detail, started_at = "running", (f"执行 {tname}" if tname else "执行工具"), timestamp_from_raw(top[6]) or updated_at
            elif running_turns or (s.last_turn_state == "open" and (s.lease_live or s.updated_at_ms >= cutoff_ms)):
                phase, detail = "running", "思考中"
                started_at = (timestamp_from_raw(running_turns[0][6]) if running_turns else None) or timestamp_from_raw(s.last_turn_at_ms) or updated_at
            elif completed_turns:
                top = completed_turns[0]
                comp_dt = timestamp_from_raw(top[3] or top[7])
                if comp_dt is not None and 0.0 <= (now_ts - comp_dt.timestamp()) <= completed_ttl_seconds:
                    phase, detail, started_at, updated_at = "completed", "回合已完成", timestamp_from_raw(top[6]), comp_dt
            if not phase:
                continue
            parent_ref = embedded_parents.get(sid)
            activities.append(OrcaLiveActivity(
                orca_session_id=sid, agent_id=s.agent_id,
                native_session_id=s.native_session_ids[0] if s.native_session_ids else "",
                phase=phase, detail=detail, workspace_label=s.workspace_label,
                started_at=started_at, updated_at=updated_at, owner_pid=s.owner_pid,
                parent_orca_session_id=parent_ref[0] if parent_ref else None,
                subagent_group_key=parent_ref[1] if parent_ref else "",
            ))

        expires_candidates: list[float] = [
            act.updated_at.timestamp() + completed_ttl_seconds for act in activities if act.phase == "completed"
        ]
        for s in candidates:
            if not s.lease_live and s.updated_at_ms > 0:
                expires_candidates.append((s.updated_at_ms / 1000.0) + lookback_seconds)
        next_expires_at = min(expires_candidates) if expires_candidates else None

        with self._lock:
            self._embedded_subagent_parents = embedded_parents
            self._cached_index.embedded_subagent_parents.clear()
            self._cached_index.embedded_subagent_parents.update(embedded_parents)
            if self._domain_sig == db_cache_key:
                self._cached_live_sig, self._cached_live_at_utc = live_sig, now_ts
                self._cached_live_expires_at_utc, self._cached_live = next_expires_at, list(activities)
        return activities
