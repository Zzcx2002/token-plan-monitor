"""Orca-aware session discovery, workspace enrichment, and SQLite log watching."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import AgyRootTierTracker, dedup_paths, default_sqlite_agent_db_paths, is_unsafe_path
from ..core.orca_discovery import (
    OrcaDiscoveredRoots,
    OrcaDiscoveryCache,
    OrcaSessionIndex,
    open_sqlite_readonly,
    sqlite_mtime_signature,
)
from ..core.orca_orchestration import OrcaOrchestrationCache, OrcaOrchestrationSnapshot
from ..core.orca_sqlite import norm_path_key, table_columns, timestamp_from_raw
from .models import AGENT_PHASES, AgentPreferences, AgentSession, agent_display_label, sanitize_id
from .orca_fusion import resolve_authoritative_orca_parent

_LOOKBACK_MS = 180_000
_SQLITE_COMPLETED_TTL_SECONDS = 15.0
_SQLITE_PARENT_GRACE_SECONDS = 30.0
_HOT_AGY_GRACE_SECONDS = 120.0
_SQLITE_COMPLETED_FINISHES = frozenset(("stop", "end_turn", "length"))


def _effective_agy_root_mtime_ns(agy_root: Path) -> int:
    """Return max mtime_ns of ``agy_root``, its immediate conv dirs, and nested transcripts."""
    try:
        max_m = agy_root.stat(follow_symlinks=False).st_mtime_ns
    except OSError:
        return 0
    try:
        with os.scandir(agy_root) as it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                try:
                    if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                        continue
                    c_m = entry.stat(follow_symlinks=False).st_mtime_ns
                    if c_m > max_m:
                        max_m = c_m
                except OSError:
                    continue
                t_path = os.path.join(entry.path, ".system_generated", "logs", "transcript.jsonl")
                try:
                    t_m = os.stat(t_path, follow_symlinks=False).st_mtime_ns
                    if t_m > max_m:
                        max_m = t_m
                except OSError:
                    pass
    except OSError:
        pass
    return max_m

# (sess_id, sess_updated_ms, directory, msg_created_ms, msg_updated_ms, role, finish, created_raw, completed_raw)
_SqliteRawRow = tuple[str, int, str, int, int, str, str, Any, Any]

_norm_path_key = norm_path_key


def create_orca_watcher(
    *,
    all_default_roots: bool,
    orca_discovery: OrcaDiscoveryCache | None = None,
    mimocode_db_paths: tuple[Path, ...] | None = None,
    opencode_db_paths: tuple[Path, ...] | None = None,
) -> OrcaActivityWatcher:
    """Create ``OrcaActivityWatcher`` with strict test-isolation defaults."""
    if orca_discovery is None and all_default_roots:
        orca_discovery = OrcaDiscoveryCache()
    if mimocode_db_paths is None or opencode_db_paths is None:
        def_mimo, def_oc = default_sqlite_agent_db_paths()
        if mimocode_db_paths is None:
            mimocode_db_paths = (def_mimo,) if all_default_roots else ()
        if opencode_db_paths is None:
            opencode_db_paths = (def_oc,) if all_default_roots else ()
    return OrcaActivityWatcher(
        orca_discovery=orca_discovery,
        mimocode_db_paths=mimocode_db_paths,
        opencode_db_paths=opencode_db_paths,
    )


class OrcaActivityWatcher:
    """Bridges ``OrcaDiscoveryCache`` and SQLite-backed CLI agents into ``AgentLogWatcher``."""

    def __init__(
        self,
        orca_discovery: OrcaDiscoveryCache | None = None,
        mimocode_db_paths: tuple[Path, ...] | None = None,
        opencode_db_paths: tuple[Path, ...] | None = None,
    ) -> None:
        self._orca_discovery = orca_discovery
        self._orca_orchestration: OrcaOrchestrationCache | None = (
            OrcaOrchestrationCache(
                user_data_dir=orca_discovery.user_data_dir,
                min_refresh_cooldown_seconds=min(1.5, orca_discovery.min_refresh_cooldown_seconds),
            )
            if orca_discovery is not None
            else None
        )
        self._agy_tier_tracker = AgyRootTierTracker()
        self._hot_agy_grace_until: dict[str, float] = {}
        self._mimocode_db_paths: tuple[Path, ...] = tuple(mimocode_db_paths or ())
        self._opencode_db_paths: tuple[Path, ...] = tuple(opencode_db_paths or ())
        self._sqlite_cache: dict[
            tuple[str, Path], tuple[tuple[int, int, int, int], int, list[_SqliteRawRow], dict[str, str]]
        ] = {}
        self._sqlite_parent_last_active: dict[tuple[str, str], datetime] = {}

    def clear(self) -> None:
        self._sqlite_cache.clear()
        self._sqlite_parent_last_active.clear()
        self._agy_tier_tracker.clear()
        self._hot_agy_grace_until.clear()
        if self._orca_orchestration is not None:
            self._orca_orchestration.clear()

    def get_orchestration(
        self, prefs: AgentPreferences, *, now_utc: datetime | None = None
    ) -> OrcaOrchestrationSnapshot | None:
        if prefs.monitor_orca_sessions and self._orca_orchestration is not None:
            return self._orca_orchestration.snapshot(now_utc=now_utc)
        return None

    def get_index_and_roots(
        self, prefs: AgentPreferences
    ) -> tuple[OrcaDiscoveredRoots | None, OrcaSessionIndex | None]:
        if prefs.monitor_orca_sessions and self._orca_discovery is not None:
            return self._orca_discovery.refresh_index()
        return None, None

    def extra_roots(
        self, prefs: AgentPreferences, base_claude: Path, base_codex: Path, base_agy: Path
    ) -> tuple[tuple[Path, ...], tuple[Path, ...], tuple[Path, ...]]:
        roots, index = self.get_index_and_roots(prefs)
        if roots is None:
            return (base_claude,), (base_codex,), (base_agy,)
        agy_parent = (
            (index.orca_user_data_dir / "agy-sessions")
            if (index is not None and index.orca_user_data_dir is not None)
            else None
        )
        now_mono = time.monotonic()
        for p in roots.hot_antigravity_brain_roots:
            self._hot_agy_grace_until[_norm_path_key(str(p))] = now_mono + _HOT_AGY_GRACE_SECONDS
        if self._hot_agy_grace_until:
            self._hot_agy_grace_until = {
                k: exp for k, exp in self._hot_agy_grace_until.items() if exp > now_mono
            }
        effective_hot = [
            p for p in roots.antigravity_brain_roots
            if _norm_path_key(str(p)) in self._hot_agy_grace_until
        ]
        due_agy = self._agy_tier_tracker.select_due_roots(
            roots.antigravity_brain_roots,
            hot_roots=(*roots.hot_antigravity_brain_roots, *effective_hot),
            parent_dir=agy_parent,
        )
        for agy_root in due_agy:
            if not is_unsafe_path(agy_root):
                self._agy_tier_tracker.record_root_mtime(agy_root, _effective_agy_root_mtime_ns(agy_root))
        return (
            dedup_paths([base_claude, *roots.claude_project_roots]),
            dedup_paths([base_codex, *roots.codex_session_roots]),
            dedup_paths([base_agy, *due_agy]),
        )

    def enrich_session(
        self,
        session: AgentSession,
        index: OrcaSessionIndex | None,
        *,
        force_orca: bool = False,
        source_path: Path | None = None,
        orchestration: OrcaOrchestrationSnapshot | None = None,
    ) -> AgentSession:
        if index is None:
            return replace(session, host_app="orca") if force_orca and session.host_app != "orca" else session

        sid = session.session_key.rsplit(":", 1)[-1]
        own_info = index.lookup_by_native_id(session.agent_id, sid) if (sid and sid != "default") else None
        parent_info = (
            index.lookup_by_native_id(session.agent_id, session.parent_session_id)
            if session.is_subagent and session.parent_session_id
            else None
        )
        info = own_info or parent_info
        orca_sid = own_info.orca_session_id if own_info is not None else session.orca_session_id
        orch = orchestration if orchestration is not None else (
            self._orca_orchestration.snapshot() if self._orca_orchestration is not None else None
        )
        resolved_orca, parent_orca, parent_native, role_hint = resolve_authoritative_orca_parent(
            orca_session_id=orca_sid,
            agent_id=session.agent_id,
            native_session_id=sid if sid != "default" else "",
            orca_index=index,
            orchestration=orch,
        )
        if parent_orca is None and parent_info is not None and session.is_subagent:
            parent_orca = parent_info.orca_session_id

        is_orca = (
            force_orca
            or session.host_app == "orca"
            or info is not None
            or resolved_orca is not None
            or parent_orca is not None
            or (source_path is not None and index.is_orca_managed_path(source_path))
        )
        ws_label = session.workspace_label
        if not ws_label and info is not None:
            ws_label = info.workspace_label
        if not ws_label and source_path is not None:
            ws_label = index.workspace_label_for_path(source_path)

        host_app = "orca" if is_orca else session.host_app
        is_sub = session.is_subagent or bool(parent_orca)
        new_parent_sid = (
            parent_native or session.parent_session_id or parent_orca
            if parent_orca
            else session.parent_session_id
        )
        new_sub_id = session.subagent_id or (sid if is_sub and sid != "default" else None)
        new_sub_type = session.subagent_type or (role_hint if is_sub else "")
        if (
            host_app == session.host_app
            and ws_label == session.workspace_label
            and resolved_orca == session.orca_session_id
            and parent_orca == session.parent_orca_session_id
            and is_sub == session.is_subagent
            and new_parent_sid == session.parent_session_id
            and new_sub_id == session.subagent_id
            and new_sub_type == session.subagent_type
        ):
            return session
        return replace(
            session,
            host_app=host_app,
            workspace_label=ws_label,
            orca_session_id=resolved_orca,
            parent_orca_session_id=parent_orca,
            is_subagent=is_sub,
            parent_session_id=new_parent_sid,
            subagent_id=new_sub_id,
            subagent_type=new_sub_type,
        )

    def poll_orca_sessions(
        self,
        prefs: AgentPreferences,
        now_utc: datetime,
        *,
        alive_pids: set[int] | None = None,
    ) -> list[AgentSession]:
        if not prefs.enabled or not prefs.monitor_orca_sessions or self._orca_discovery is None:
            return []
        enabled = set(prefs.enabled_agents)
        _, index = self._orca_discovery.refresh_index()
        orch = self.get_orchestration(prefs, now_utc=now_utc)
        sessions: list[AgentSession] = []
        emitted_orca_ids: set[str] = set()
        active_child_creators: set[str] = set()

        for act in self._orca_discovery.poll_live_activities(now_utc, alive_pids=alive_pids):
            if act.agent_id not in enabled or act.phase not in AGENT_PHASES:
                continue
            raw_id = act.native_session_id or act.orca_session_id
            clean_id = sanitize_id(raw_id, max_length=64) or sanitize_id(act.orca_session_id, max_length=64) or raw_id
            _res_orca, parent_orca, parent_native, role_hint = resolve_authoritative_orca_parent(
                orca_session_id=act.orca_session_id,
                agent_id=act.agent_id,
                native_session_id=act.native_session_id,
                orca_index=index,
                orchestration=orch,
            )
            if parent_orca is None and act.parent_orca_session_id:
                parent_orca = act.parent_orca_session_id
                role_hint = role_hint or act.subagent_group_key or "Subagent"
            is_sub = bool(parent_orca)
            if is_sub and parent_orca and act.phase in ("running", "waiting_approval"):
                active_child_creators.add(parent_orca)
            detail = act.detail
            if act.phase == "waiting" and not is_sub and orch is not None and orch.has_active_or_grace_children(act.orca_session_id, now_utc):
                detail = "等待子任务"
            sessions.append(
                AgentSession(
                    agent_id=act.agent_id,
                    label=agent_display_label(act.agent_id),
                    phase=act.phase,
                    source="orca_session",
                    session_key=f"orca:{act.agent_id}:{clean_id}",
                    detail=detail,
                    started_at=act.started_at,
                    updated_at=act.updated_at,
                    pid=act.owner_pid,
                    is_subagent=is_sub,
                    parent_session_id=(parent_native or parent_orca) if is_sub else None,
                    subagent_id=clean_id if is_sub else None,
                    subagent_type=role_hint if is_sub else "",
                    host_app="orca",
                    workspace_label=act.workspace_label,
                    orca_session_id=act.orca_session_id,
                    parent_orca_session_id=parent_orca,
                )
            )
            emitted_orca_ids.add(act.orca_session_id)

        # Keep parent coordinators alive in `waiting` while active/grace children exist (no 180s cap).
        creator_candidates = (
            set(orch.children_by_creator_session or ()) if orch is not None else set()
        ) | active_child_creators
        for creator_sid in creator_candidates:
            if creator_sid in emitted_orca_ids:
                continue
            if creator_sid not in active_child_creators and (
                orch is None or not orch.has_active_or_grace_children(creator_sid, now_utc)
            ):
                continue
            c_info = index.lookup_by_orca_session_id(creator_sid)
            if c_info is None or c_info.agent_id not in enabled:
                continue
            raw_id = c_info.native_session_ids[0] if c_info.native_session_ids else c_info.orca_session_id
            clean_id = sanitize_id(raw_id, max_length=64) or sanitize_id(creator_sid, max_length=64) or raw_id
            sessions.append(
                AgentSession(
                    agent_id=c_info.agent_id,
                    label=agent_display_label(c_info.agent_id),
                    phase="waiting",
                    source="orca_session",
                    session_key=f"orca:{c_info.agent_id}:{clean_id}",
                    detail="等待子任务",
                    started_at=None,
                    updated_at=timestamp_from_raw(c_info.last_turn_at_ms or c_info.updated_at_ms) or now_utc,
                    pid=c_info.owner_pid,
                    host_app="orca",
                    workspace_label=c_info.workspace_label,
                    orca_session_id=c_info.orca_session_id,
                )
            )
            emitted_orca_ids.add(creator_sid)
        return sessions

    def _read_sqlite_rows(
        self, agent_id: str, db_path: Path, cutoff_ms: int, now_ms: int
    ) -> tuple[list[_SqliteRawRow], dict[str, str]]:
        if is_unsafe_path(db_path):
            return [], {}
        sig = sqlite_mtime_signature(db_path)
        if sig[0] == 0 and sig[1] == 0:
            return [], {}
        cache_key = (agent_id, db_path)
        cached = self._sqlite_cache.get(cache_key)
        if cached is not None and cached[0] == sig and now_ms >= cached[1]:
            return cached[2], cached[3]

        conn = open_sqlite_readonly(db_path)
        if conn is None:
            return [], {}
        rows: list[_SqliteRawRow] = []
        parent_map: dict[str, str] = {}
        try:
            sess_cols = table_columns(conn, "session")
            p_col = "parent_id" if "parent_id" in sess_cols else ("parentID" if "parentID" in sess_cols else None)
            sel_parent = f", {p_col}" if p_col else ", NULL"
            sess_rows = conn.execute(
                f"SELECT s.id, COALESCE(s.time_updated, 0), s.directory{sel_parent} FROM session s "
                "WHERE COALESCE(s.time_updated, 0) >= ? ORDER BY s.time_updated DESC LIMIT 32",
                (cutoff_ms,),
            ).fetchall()
            seen_sids: set[str] = set()
            needed_parents: set[str] = set()
            for s_id, _s_upd, _s_dir, s_parent in sess_rows:
                sid_s = str(s_id)
                seen_sids.add(sid_s)
                if isinstance(s_parent, str) and s_parent.strip():
                    parent_map[sid_s] = s_parent.strip()
                    needed_parents.add(s_parent.strip())
            # Also fetch parent sessions older than 180s if they have active child sessions.
            missing_parents = [p for p in needed_parents if p not in seen_sids]
            if missing_parents:
                ph = ",".join("?" for _ in missing_parents)
                sess_rows.extend(
                    conn.execute(
                        f"SELECT s.id, COALESCE(s.time_updated, 0), s.directory{sel_parent} FROM session s "
                        f"WHERE s.id IN ({ph})",
                        missing_parents,
                    ).fetchall()
                )
            for s_id, s_upd, s_dir, _s_parent in sess_rows:
                msg = conn.execute(
                    "SELECT COALESCE(m.time_created, 0), COALESCE(m.time_updated, 0), m.data "
                    "FROM message m WHERE m.session_id = ? "
                    "ORDER BY COALESCE(m.time_updated, 0) DESC, COALESCE(m.time_created, 0) DESC, m.id DESC LIMIT 1",
                    (s_id,),
                ).fetchone()
                if msg is not None:
                    try:
                        data = json.loads(str(msg[2] or ""))
                    except (TypeError, json.JSONDecodeError):
                        data = None
                    if not isinstance(data, dict):
                        continue
                    raw_time = data.get("time")
                    time_obj: dict[str, Any] = raw_time if isinstance(raw_time, dict) else {}
                    rows.append((
                        str(s_id), int(s_upd or 0), str(s_dir) if isinstance(s_dir, str) and s_dir else "",
                        int(msg[0] or 0), int(msg[1] or 0),
                        str(data.get("role") or "").strip().lower(),
                        str(data.get("finish") or "").strip().lower(),
                        time_obj.get("created"), time_obj.get("completed"),
                    ))
        except sqlite3.Error:
            return [], {}
        finally:
            conn.close()
        self._sqlite_cache[cache_key] = (sig, now_ms, rows, parent_map)
        return rows, parent_map

    def poll_sqlite_sessions(
        self, prefs: AgentPreferences, now_utc: datetime, index: OrcaSessionIndex | None
    ) -> list[AgentSession]:
        if not prefs.enabled:
            return []
        enabled = set(prefs.enabled_agents)
        roots, _ = self.get_index_and_roots(prefs)
        targets: list[tuple[str, Path]] = []
        if "mimo_code" in enabled:
            targets.extend(("mimo_code", p) for p in dedup_paths([
                *self._mimocode_db_paths, *(roots.mimocode_db_paths if roots is not None else ())
            ]))
        if "opencode" in enabled:
            targets.extend(("opencode", p) for p in dedup_paths([
                *self._opencode_db_paths, *(roots.opencode_db_paths if roots is not None else ())
            ]))
        active_keys = set(targets)
        for stale_key in list(self._sqlite_cache):
            if stale_key not in active_keys:
                del self._sqlite_cache[stale_key]
        if not targets:
            return []

        now_ts = now_utc.timestamp()
        now_ms = int(now_ts * 1000.0)
        cutoff_ms = now_ms - _LOOKBACK_MS
        by_key: dict[str, AgentSession] = {}
        active_parents_now: set[tuple[str, str]] = set()
        parent_row_meta: dict[tuple[str, str], tuple[int, str, Path]] = {}

        for agent_id, db_path in targets:
            raw_rows, parent_map = self._read_sqlite_rows(agent_id, db_path, cutoff_ms, now_ms)
            for sess_id, sess_upd_ms, directory, msg_created_ms, msg_updated_ms, role, finish, t_created, completed_raw in raw_rows:
                parent_row_meta[(agent_id, sess_id)] = (sess_upd_ms, directory, db_path)
                if sess_upd_ms < cutoff_ms:
                    continue
                created_raw = t_created or msg_created_ms
                is_comp = isinstance(completed_raw, (int, float)) and not isinstance(completed_raw, bool) and completed_raw > 0

                if role == "user" or (role == "assistant" and not finish and not is_comp):
                    phase, detail = "running", "思考中"
                    started_at = timestamp_from_raw(created_raw or msg_updated_ms or sess_upd_ms)
                    updated_at = timestamp_from_raw(msg_updated_ms or sess_upd_ms) or now_utc
                elif role == "assistant" and finish == "tool-calls":
                    phase, detail = "running", "执行工具"
                    started_at = timestamp_from_raw(created_raw or msg_updated_ms or sess_upd_ms)
                    updated_at = timestamp_from_raw(msg_updated_ms or sess_upd_ms) or now_utc
                elif role == "assistant" and finish in _SQLITE_COMPLETED_FINISHES:
                    comp_dt = timestamp_from_raw(completed_raw if is_comp else (msg_updated_ms or sess_upd_ms))
                    if comp_dt is None or not (0.0 <= (now_ts - comp_dt.timestamp()) <= _SQLITE_COMPLETED_TTL_SECONDS):
                        continue
                    phase, detail = "completed", "回合已完成"
                    started_at, updated_at = timestamp_from_raw(created_raw), comp_dt
                else:
                    continue

                clean_sid = sanitize_id(sess_id, max_length=64) or sess_id
                raw_parent = parent_map.get(sess_id, "")
                clean_parent = sanitize_id(raw_parent, max_length=64) if raw_parent else ""
                is_sub = bool(clean_parent)
                if is_sub and phase == "running":
                    active_parents_now.add((agent_id, raw_parent))
                    self._sqlite_parent_last_active[(agent_id, raw_parent)] = now_utc
                session_key = f"log:{agent_id}:{clean_parent}:sub:{clean_sid}" if is_sub else f"log:{agent_id}:{clean_sid}"
                dir_path = Path(directory) if directory else None
                force_orca = index is not None and (
                    index.is_orca_managed_path(db_path)
                    or (dir_path is not None and index.is_orca_managed_path(dir_path))
                )
                sess = self.enrich_session(
                    AgentSession(
                        agent_id=agent_id, label=agent_display_label(agent_id), phase=phase,
                        source="session_log", session_key=session_key, detail=detail,
                        started_at=started_at, updated_at=updated_at, pid=None,
                        is_subagent=is_sub, parent_session_id=clean_parent or None,
                        subagent_id=clean_sid if is_sub else None, subagent_type="Subagent" if is_sub else "",
                    ),
                    index, force_orca=force_orca, source_path=dir_path,
                )
                prev = by_key.get(session_key)
                if prev is None or sess.updated_at > prev.updated_at or (sess.host_app == "orca" and prev.host_app != "orca"):
                    by_key[session_key] = sess

        # Keep SQLite parent sessions alive beyond 180s while subagents run + 30s grace.
        for key_pair, last_seen in list(self._sqlite_parent_last_active.items()):
            aid, raw_pid = key_pair
            if aid not in enabled:
                del self._sqlite_parent_last_active[key_pair]
                continue
            age_grace = (now_utc - last_seen).total_seconds()
            if key_pair not in active_parents_now and (age_grace < 0 or age_grace > _SQLITE_PARENT_GRACE_SECONDS):
                del self._sqlite_parent_last_active[key_pair]
                continue
            clean_pid = sanitize_id(raw_pid, max_length=64) or raw_pid
            pkey = f"log:{aid}:{clean_pid}"
            if pkey in by_key:
                continue
            meta = parent_row_meta.get(key_pair)
            p_upd = timestamp_from_raw(meta[0]) if meta else None
            p_dir = Path(meta[1]) if (meta and meta[1]) else None
            p_db = meta[2] if meta else None
            force_orca = index is not None and (
                (p_db is not None and index.is_orca_managed_path(p_db))
                or (p_dir is not None and index.is_orca_managed_path(p_dir))
            )
            by_key[pkey] = self.enrich_session(
                AgentSession(
                    agent_id=aid, label=agent_display_label(aid), phase="waiting",
                    source="session_log", session_key=pkey, detail="等待子任务",
                    started_at=None, updated_at=p_upd or now_utc, pid=None,
                ),
                index, force_orca=force_orca, source_path=p_dir,
            )
        return list(by_key.values())
