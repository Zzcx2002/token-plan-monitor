"""Orca-aware session discovery, workspace enrichment, and SQLite log watching."""
from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import default_sqlite_agent_db_paths, is_unsafe_path
from ..core.orca_discovery import (
    OrcaDiscoveredRoots,
    OrcaDiscoveryCache,
    OrcaSessionIndex,
    open_sqlite_readonly,
    sqlite_mtime_signature,
)
from .models import AGENT_PHASES, AgentPreferences, AgentSession, agent_display_label, sanitize_id

_LOOKBACK_MS = 180_000
_SQLITE_COMPLETED_TTL_SECONDS = 15.0
_SQLITE_COMPLETED_FINISHES = frozenset(("stop", "end_turn", "length"))

# (sess_id, sess_updated_ms, directory, msg_created_ms, msg_updated_ms, role, finish, created_raw, completed_raw)
_SqliteRawRow = tuple[str, int, str, int, int, str, str, Any, Any]


def _norm_path_key(path: Path) -> str:
    return os.path.normcase(str(path)).replace("\\", "/").rstrip("/")


def _dedup_paths(paths: list[Path]) -> tuple[Path, ...]:
    result: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        key = _norm_path_key(p)
        if key and key not in seen:
            seen.add(key)
            result.append(p)
    return tuple(result)


def _timestamp_from_ms(raw: Any) -> datetime | None:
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
        self._mimocode_db_paths: tuple[Path, ...] = tuple(mimocode_db_paths or ())
        self._opencode_db_paths: tuple[Path, ...] = tuple(opencode_db_paths or ())
        self._sqlite_cache: dict[
            tuple[str, Path], tuple[tuple[int, int, int, int], int, list[_SqliteRawRow]]
        ] = {}

    def clear(self) -> None:
        self._sqlite_cache.clear()

    def get_index_and_roots(
        self, prefs: AgentPreferences
    ) -> tuple[OrcaDiscoveredRoots | None, OrcaSessionIndex | None]:
        if prefs.monitor_orca_sessions and self._orca_discovery is not None:
            return self._orca_discovery.refresh_index()
        return None, None

    def extra_roots(
        self, prefs: AgentPreferences, base_claude: Path, base_codex: Path, base_agy: Path
    ) -> tuple[tuple[Path, ...], tuple[Path, ...], tuple[Path, ...]]:
        roots, _ = self.get_index_and_roots(prefs)
        if roots is None:
            return (base_claude,), (base_codex,), (base_agy,)
        return (
            _dedup_paths([base_claude, *roots.claude_project_roots]),
            _dedup_paths([base_codex, *roots.codex_session_roots]),
            _dedup_paths([base_agy, *roots.antigravity_brain_roots]),
        )

    def enrich_session(
        self,
        session: AgentSession,
        index: OrcaSessionIndex | None,
        *,
        force_orca: bool = False,
        source_path: Path | None = None,
    ) -> AgentSession:
        if index is None:
            return replace(session, host_app="orca") if force_orca and session.host_app != "orca" else session

        sid = session.session_key.rsplit(":", 1)[-1]
        info = (
            index.lookup_by_native_id(session.agent_id, session.parent_session_id)
            if session.is_subagent and session.parent_session_id
            else None
        )
        if info is None and sid and sid != "default":
            info = index.lookup_by_native_id(session.agent_id, sid)

        is_orca = (
            force_orca
            or session.host_app == "orca"
            or info is not None
            or (source_path is not None and index.is_orca_managed_path(source_path))
        )
        ws_label = session.workspace_label
        if not ws_label and info is not None:
            ws_label = info.workspace_label
        if not ws_label and source_path is not None:
            ws_label = index.workspace_label_for_path(source_path)

        host_app = "orca" if is_orca else session.host_app
        if host_app == session.host_app and ws_label == session.workspace_label:
            return session
        return replace(session, host_app=host_app, workspace_label=ws_label)

    def poll_orca_sessions(self, prefs: AgentPreferences, now_utc: datetime) -> list[AgentSession]:
        if not prefs.enabled or not prefs.monitor_orca_sessions or self._orca_discovery is None:
            return []
        enabled = set(prefs.enabled_agents)
        sessions: list[AgentSession] = []
        for act in self._orca_discovery.poll_live_activities(now_utc):
            if act.agent_id not in enabled or act.phase not in AGENT_PHASES:
                continue
            raw_id = act.native_session_id or act.orca_session_id
            clean_id = sanitize_id(raw_id, max_length=64) or sanitize_id(act.orca_session_id, max_length=64) or raw_id
            sessions.append(
                AgentSession(
                    agent_id=act.agent_id,
                    label=agent_display_label(act.agent_id),
                    phase=act.phase,
                    source="orca_session",
                    session_key=f"orca:{act.agent_id}:{clean_id}",
                    detail=act.detail,
                    started_at=act.started_at,
                    updated_at=act.updated_at,
                    pid=None,
                    host_app="orca",
                    workspace_label=act.workspace_label,
                )
            )
        return sessions

    def _read_sqlite_rows(
        self, agent_id: str, db_path: Path, cutoff_ms: int, now_ms: int
    ) -> list[_SqliteRawRow]:
        if is_unsafe_path(db_path):
            return []
        sig = sqlite_mtime_signature(db_path)
        if sig[0] == 0 and sig[1] == 0:
            return []
        cache_key = (agent_id, db_path)
        cached = self._sqlite_cache.get(cache_key)
        if cached is not None and cached[0] == sig and now_ms >= cached[1]:
            return cached[2]

        conn = open_sqlite_readonly(db_path)
        if conn is None:
            return []
        rows: list[_SqliteRawRow] = []
        try:
            sess_rows = conn.execute(
                "SELECT s.id, COALESCE(s.time_updated, 0), s.directory FROM session s "
                "WHERE COALESCE(s.time_updated, 0) >= ? ORDER BY s.time_updated DESC LIMIT 32",
                (cutoff_ms,),
            ).fetchall()
            for s_id, s_upd, s_dir in sess_rows:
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
                        str(s_id),
                        int(s_upd or 0),
                        str(s_dir) if isinstance(s_dir, str) and s_dir else "",
                        int(msg[0] or 0),
                        int(msg[1] or 0),
                        str(data.get("role") or "").strip().lower(),
                        str(data.get("finish") or "").strip().lower(),
                        time_obj.get("created"),
                        time_obj.get("completed"),
                    ))
        except sqlite3.Error:
            return []
        finally:
            conn.close()
        self._sqlite_cache[cache_key] = (sig, now_ms, rows)
        return rows

    def poll_sqlite_sessions(
        self, prefs: AgentPreferences, now_utc: datetime, index: OrcaSessionIndex | None
    ) -> list[AgentSession]:
        if not prefs.enabled:
            return []
        enabled = set(prefs.enabled_agents)
        roots, _ = self.get_index_and_roots(prefs)
        targets: list[tuple[str, Path]] = []
        if "mimo_code" in enabled:
            targets.extend(("mimo_code", p) for p in _dedup_paths([
                *self._mimocode_db_paths, *(roots.mimocode_db_paths if roots is not None else ())
            ]))
        if "opencode" in enabled:
            targets.extend(("opencode", p) for p in _dedup_paths([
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
        for agent_id, db_path in targets:
            for sess_id, sess_upd_ms, directory, msg_created_ms, msg_updated_ms, role, finish, t_created, completed_raw in self._read_sqlite_rows(
                agent_id, db_path, cutoff_ms, now_ms
            ):
                if sess_upd_ms < cutoff_ms:
                    continue
                created_raw = t_created or msg_created_ms
                is_comp = isinstance(completed_raw, (int, float)) and not isinstance(completed_raw, bool) and completed_raw > 0

                if role == "user" or (role == "assistant" and not finish and not is_comp):
                    phase, detail = "running", "思考中"
                    started_at = _timestamp_from_ms(created_raw or msg_updated_ms or sess_upd_ms)
                    updated_at = _timestamp_from_ms(msg_updated_ms or sess_upd_ms) or now_utc
                elif role == "assistant" and finish == "tool-calls":
                    phase, detail = "running", "执行工具"
                    started_at = _timestamp_from_ms(created_raw or msg_updated_ms or sess_upd_ms)
                    updated_at = _timestamp_from_ms(msg_updated_ms or sess_upd_ms) or now_utc
                elif role == "assistant" and finish in _SQLITE_COMPLETED_FINISHES:
                    comp_dt = _timestamp_from_ms(completed_raw if is_comp else (msg_updated_ms or sess_upd_ms))
                    if comp_dt is None or not (0.0 <= (now_ts - comp_dt.timestamp()) <= _SQLITE_COMPLETED_TTL_SECONDS):
                        continue
                    phase, detail = "completed", "回合已完成"
                    started_at, updated_at = _timestamp_from_ms(created_raw), comp_dt
                else:
                    continue

                clean_sid = sanitize_id(sess_id, max_length=64) or sess_id
                session_key = f"log:{agent_id}:{clean_sid}"
                dir_path = Path(directory) if directory else None
                force_orca = index is not None and (
                    index.is_orca_managed_path(db_path)
                    or (dir_path is not None and index.is_orca_managed_path(dir_path))
                )
                sess = self.enrich_session(
                    AgentSession(
                        agent_id=agent_id,
                        label=agent_display_label(agent_id),
                        phase=phase,
                        source="session_log",
                        session_key=session_key,
                        detail=detail,
                        started_at=started_at,
                        updated_at=updated_at,
                        pid=None,
                    ),
                    index,
                    force_orca=force_orca,
                    source_path=dir_path,
                )
                prev = by_key.get(session_key)
                if prev is None or sess.updated_at > prev.updated_at or (sess.host_app == "orca" and prev.host_app != "orca"):
                    by_key[session_key] = sess
        return list(by_key.values())
