"""Comprehensive unit tests for Track 1: Orca 1.4.315 discovery, orchestration tree,
5-phase waiting state machine, anti-zombie boundaries, and dual-platform adaptive display.

All SQLite fixtures are constructed in ``tmp_path`` with sanitized synthetic data;
no real user databases or free-text message/prompt/body columns are ever read.
"""
from __future__ import annotations

import ast
import json
import os
import sqlite3
import tkinter as tk
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from token_plan_monitor.agent.activity import merge_agent_signals
from token_plan_monitor.agent.detector import ProcessActivityTracker, match_process
from token_plan_monitor.agent.extra_watchers import ExtraAgentWatchers
from token_plan_monitor.agent.grouping import (
    PHASE_TONE_ROLES,
    AgentTreeGroup,
    group_agent_sessions,
    session_status_text,
    visible_hud_sessions,
)
from token_plan_monitor.agent.hooks import (
    HOOK_COMPLETED_TTL_SECONDS,
    HOOK_STANDBY_WAITING_TTL_SECONDS,
    agent_state_dir,
    read_hook_sessions,
    write_hook_event,
)
from token_plan_monitor.agent.log_watcher import AgentLogWatcher
from token_plan_monitor.agent.models import (
    ACTIVE_PHASES,
    AGENT_CATALOG,
    AGENT_PHASES,
    PHASE_PRIORITY,
    AgentActivitySnapshot,
    AgentPreferences,
    AgentSession,
)
from token_plan_monitor.agent.monitor import _filter_live_hook_sessions
from token_plan_monitor.agent.notifications import evaluate_agent_notifications
from token_plan_monitor.agent.orca_watcher import OrcaActivityWatcher
from token_plan_monitor.agent.presentation import (
    adaptive_card_chip_limit,
    agent_chips,
    agent_summary_pill,
    compute_island_max_rows,
    format_agent_chip_meta,
    island_headline_info,
    plan_island_rows,
)
from token_plan_monitor.core.appearance import DARK, LIGHT, dynamic_ring_detail_max_height
from token_plan_monitor.core.orca_discovery import OrcaDiscoveryCache
from token_plan_monitor.core.orca_orchestration import OrcaOrchestrationCache
from token_plan_monitor.core.orca_sqlite import extract_lease_meta, sqlite_cache_key, timestamp_from_raw
from token_plan_monitor.core.process_utils import ProcessSample
from token_plan_monitor.ui_tk.popup_agents import (
    POPUP_MAX_DEFAULT_GROUPS,
    POPUP_MAX_DEFAULT_SUBAGENTS,
    _group_shape,
)
from token_plan_monitor.ui_tk.popup_agents_rows import fit_label_text
from token_plan_monitor.ui_tk.tk_icons import phase_icon_image


def _write_jsonl(path: Path, records: list[dict], *, mtime: datetime) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    ts = mtime.timestamp()
    os.utime(path, (ts, ts))


def _create_14315_domain_db(
    db_path: Path,
    *,
    sessions: list[tuple[str, dict]],
    journal_rows: list[tuple] = (),
    subagent_name_rows: list[tuple] = (),
) -> None:
    """Create Orca 1.4.315 schema WITHOUT adopted_native_id column."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, record_json TEXT NOT NULL)")
    conn.execute(
        "CREATE TABLE journal_items ("
        "session_id TEXT NOT NULL, kind TEXT, lifecycle_state TEXT, ordinal INTEGER NOT NULL, "
        "turn_completed_at REAL, payload_json TEXT NOT NULL, hidden INTEGER DEFAULT 0, "
        "subagent_row TEXT, subagent_group_key TEXT, producer_parent_ref TEXT, producer_agent_id TEXT, "
        "prompt TEXT)"
    )
    conn.execute(
        "CREATE TABLE journal_item_subagent_names ("
        "session_id TEXT NOT NULL, epoch INTEGER DEFAULT 1, subagent_id TEXT NOT NULL, "
        "item_id TEXT DEFAULT 'i1', sequence INTEGER DEFAULT 1, sequence_index INTEGER DEFAULT 0, "
        "ordinal INTEGER DEFAULT 1, hidden INTEGER DEFAULT 0)"
    )
    for sid, rec in sessions:
        conn.execute("INSERT INTO agent_session_records VALUES (?, ?)", (sid, json.dumps(rec)))
    for row in journal_rows:
        conn.execute("INSERT INTO journal_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
    for srow in subagent_name_rows:
        conn.execute("INSERT INTO journal_item_subagent_names VALUES (?, ?, ?, ?, ?, ?, ?, ?)", srow)
    conn.commit()
    conn.close()


def _create_orchestration_db(
    db_path: Path,
    *,
    dispatches: list[tuple] = (),
    worker_dispatches: list[tuple] = (),
    presences: list[tuple] = (),
    delegations: list[tuple] = (),
    bot_requests: list[tuple] = (),
) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        "CREATE TABLE dispatch_contexts ("
        "id TEXT PRIMARY KEY, run_id TEXT, task_id TEXT, assignee_orca_session_id TEXT, "
        "creator_orca_session_id TEXT, creator_dispatch_id TEXT, status TEXT, depth INTEGER, "
        "dispatched_at INTEGER, completed_at INTEGER, last_heartbeat_at INTEGER, "
        "progress_note TEXT, brief_context TEXT)"
    )
    conn.execute(
        "CREATE TABLE worker_dispatches ("
        "dispatch_id TEXT PRIMARY KEY, state TEXT, stage TEXT, worktree_id TEXT, start_options TEXT)"
    )
    conn.execute("CREATE TABLE worker_presence (dispatch_id TEXT PRIMARY KEY, presence TEXT)")
    conn.execute(
        "CREATE TABLE worker_dock_delegations (source TEXT, target TEXT, last_at INTEGER, message_id TEXT)"
    )
    conn.execute(
        "CREATE TABLE bot_requests ("
        "message_id TEXT PRIMARY KEY, root_key TEXT, from_bot_id TEXT, to_bot_id TEXT, "
        "purpose TEXT, depth INTEGER, record TEXT, created_at INTEGER, taken_by TEXT, awaiting TEXT)"
    )
    conn.execute("CREATE TABLE messages (id TEXT PRIMARY KEY, body TEXT, subject TEXT)")
    conn.execute("INSERT INTO messages VALUES ('m1', 'CANARY_MSG_BODY', 'CANARY_SUBJ')")
    for row in dispatches:
        conn.execute("INSERT INTO dispatch_contexts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
    for row in worker_dispatches:
        conn.execute("INSERT INTO worker_dispatches VALUES (?, ?, ?, ?, ?)", row)
    for row in presences:
        conn.execute("INSERT INTO worker_presence VALUES (?, ?)", row)
    for row in delegations:
        conn.execute("INSERT INTO worker_dock_delegations VALUES (?, ?, ?, ?)", row)
    for row in bot_requests:
        conn.execute("INSERT INTO bot_requests VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# 1. orca_discovery.py: missing adopted_native_id, GEMINI_HOME, WAL cache, journal subagents
# ---------------------------------------------------------------------------


def test_orca_discovery_missing_adopted_col_gemini_home_wal_and_subagents(tmp_path: Path) -> None:
    orca_dir = tmp_path / "orca"
    gemini_home = tmp_path / "gemini-home"
    (gemini_home / "antigravity" / "brain").mkdir(parents=True)
    agy_dir = orca_dir / "agy-sessions" / "sess-live-dir"
    agy_dir.mkdir(parents=True)

    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)

    sessions = [
        (
            "orca-coord-1",
            {
                "provider": "antigravity",
                "providerHandleChain": [{"handle": {"nativeId": "conv-coord-1111"}}],
                "accountHome": {"variable": "GEMINI_HOME", "path": str(gemini_home)},
                "lease": {"claimStatus": "live", "ownerProcess": {"pid": 4242}},
                "lastTurn": {"state": "settled", "at": now_ms - 60_000},
                "updatedAt": now_ms - 60_000,
            },
        ),
        (
            "orca-sub-1",
            {
                "provider": "antigravity",
                "providerHandleChain": [{"handle": {"sessionId": "conv-sub-2222"}}],
                "lease": {"claimStatus": "live", "ownerProcess": {"pid": 4243}},
                "lastTurn": {"state": "open", "at": now_ms - 3_000},
                "updatedAt": now_ms - 3_000,
            },
        ),
    ]
    journal_rows = [
        (
            "orca-coord-1", "turn", "completed", 5, float(now_ms - 60_000),
            json.dumps({"body": {"startedAt": now_ms - 70_000, "completedAt": now_ms - 60_000}}),
            0, None, "ResearchGrp", None, "orca-sub-1", "SECRET_PROMPT_CANARY",
        ),
        (
            "orca-sub-1", "tool-call", "running", 7, None,
            json.dumps({"body": {"name": "Read", "startedAt": now_ms - 2_000}}),
            0, None, "ResearchGrp", "orca-coord-1", None, "SECRET_SUB_PROMPT",
        ),
    ]
    subagent_name_rows = [
        ("orca-coord-1", 1, "orca-sub-1", "item-1", 1, 0, 7, 0),
        ("orca-coord-1", 1, "orca-hidden-sub", "item-2", 2, 0, 8, 1),
    ]
    dom_db = orca_dir / "agent-session-domain.db"
    _create_14315_domain_db(dom_db, sessions=sessions, journal_rows=journal_rows, subagent_name_rows=subagent_name_rows)

    cache = OrcaDiscoveryCache(user_data_dir=orca_dir, index_ttl_seconds=60.0, min_refresh_cooldown_seconds=0.0)
    roots, index = cache.refresh_index(now_mono=10.0)
    assert (gemini_home / "antigravity" / "brain") in roots.antigravity_brain_roots
    assert index.lookup_by_native_id("antigravity", "conv-coord-1111") is not None
    assert index.lookup_by_native_id("antigravity", "conv-sub-2222") is not None

    # Create brain dir inside existing agy-sessions subdir (top-level agy-sessions mtime unchanged!)
    new_brain = agy_dir / "brain"
    new_brain.mkdir()
    roots2, _ = cache.refresh_index(now_mono=80.0)  # TTL expired -> rediscovers without top-level mtime change
    assert new_brain in roots2.antigravity_brain_roots

    acts = {a.orca_session_id: a for a in cache.poll_live_activities(now, alive_pids={4242, 4243})}
    assert "orca-coord-1" not in acts
    assert acts["orca-sub-1"].phase == "running"
    assert acts["orca-sub-1"].parent_orca_session_id == "orca-coord-1"
    assert "orca-hidden-sub" not in cache.embedded_subagent_parents()
    assert "SECRET_PROMPT_CANARY" not in repr(acts) + repr(index.sessions_by_id)

    # Dual-file WAL cache key changes when -wal is modified without touching main DB
    k1 = sqlite_cache_key(dom_db)
    assert len(k1) == 5 and k1[0] == str(dom_db)
    conn = sqlite3.connect(dom_db)
    conn.execute("PRAGMA wal_autocheckpoint = 0;")
    conn.execute(
        "INSERT INTO agent_session_records VALUES (?, ?)",
        (
            "orca-wal-new",
            json.dumps({
                "provider": "codex",
                "providerHandleChain": [{"handle": {"nativeId": "codex-wal-9999"}}],
                "lease": {"claimStatus": "live"},
                "lastTurn": {"state": "open", "at": now_ms - 1000},
                "updatedAt": now_ms - 1000,
            }),
        ),
    )
    conn.commit()
    k2 = sqlite_cache_key(dom_db)
    assert k2 != k1
    _, idx_after_wal = cache.refresh_index(now_mono=81.0)
    assert idx_after_wal.lookup_by_native_id("codex", "codex-wal-9999") is not None
    conn.close()


def test_orca_discovery_no_64_truncation_for_live_sessions(tmp_path: Path) -> None:
    orca_dir = tmp_path / "orca"
    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)
    sessions = []
    for i in range(75):
        sessions.append((
            f"orca-live-{i:03d}",
            {
                "provider": "codex",
                "providerHandleChain": [{"handle": {"nativeId": f"native-{i:03d}"}}],
                "lease": {"claimStatus": "live"},
                "lastTurn": {"state": "open", "at": now_ms - 30_000},
                "updatedAt": now_ms - 30_000,
            },
        ))
    _create_14315_domain_db(orca_dir / "agent-session-domain.db", sessions=sessions)
    cache = OrcaDiscoveryCache(user_data_dir=orca_dir)
    acts = cache.poll_live_activities(now)
    assert len(acts) == 75
    assert all(a.phase == "running" for a in acts)


# ---------------------------------------------------------------------------
# 2. orca_orchestration.py: ?mode=ro, zero text columns, dispatch tree, WAL cache
# ---------------------------------------------------------------------------


def test_orca_orchestration_readonly_sanitized_and_wal_cache(tmp_path: Path) -> None:
    orca_dir = tmp_path / "orca"
    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)
    orch_db = orca_dir / "orchestration.db"
    _create_orchestration_db(
        orch_db,
        dispatches=[(
            "ctx-1", "run-1", "task-1", "orca_session_id:worker-sess-1", "orca_session_id:coord-sess-1",
            "", "running", 1, now_ms - 20_000, None, now_ms - 1_000,
            "CANARY_PROGRESS_NOTE", "CANARY_BRIEF_CONTEXT",
        )],
        worker_dispatches=[(
            "ctx-1", "running", "coding", "wt-track1",
            json.dumps({"agent": "codex", "name": "Track1Worker", "mode": "auto", "spec": "CANARY_SPEC"}),
        )],
        presences=[("ctx-1", "working")],
        delegations=[("orca_session_id:coord-sess-1", "orca_session_id:worker-sess-1", now_ms - 5_000, "msg-1")],
        bot_requests=[(
            "msg-b1", "rk-1", "bot-a", "bot-b", "review", 1, "CANARY_BOT_RECORD", now_ms - 5_000, "bot-b", "reply",
        )],
    )

    cache = OrcaOrchestrationCache(user_data_dir=orca_dir, min_refresh_cooldown_seconds=0.0)
    snap = cache.snapshot()
    rec = snap.parent_for_session("worker-sess-1")
    assert rec is not None
    assert rec.creator_orca_session_id == "coord-sess-1"
    assert rec.worker_agent == "codex"
    assert rec.worker_name == "Track1Worker"
    assert rec.presence == "working"
    assert rec.is_active is True
    assert snap.has_active_or_grace_children("coord-sess-1", now) is True
    assert len(snap.delegations) == 1
    assert len(snap.bot_requests) == 1 and snap.bot_requests[0].purpose == "review"

    # Privacy redline: zero free-text canary strings anywhere in loaded snapshot
    dumped = repr(snap)
    for canary in ("CANARY_PROGRESS_NOTE", "CANARY_BRIEF_CONTEXT", "CANARY_SPEC", "CANARY_BOT_RECORD", "CANARY_MSG_BODY"):
        assert canary not in dumped

    # WAL-only update invalidates cache
    conn = sqlite3.connect(orch_db)
    conn.execute("PRAGMA wal_autocheckpoint = 0;")
    conn.execute(
        "INSERT INTO dispatch_contexts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("ctx-2", "run-1", "task-2", "worker-sess-2", "coord-sess-1", "", "running", 1, now_ms, None, now_ms, "NOPE", "NOPE"),
    )
    conn.commit()
    snap2 = cache.snapshot()
    assert snap2.parent_for_session("worker-sess-2") is not None
    conn.close()


# ---------------------------------------------------------------------------
# 3. orca_fusion.py & detector.py: override has_explicit_user, in-place promotion, Hermes ACP/daemons
# ---------------------------------------------------------------------------


def test_orca_fusion_overrides_explicit_user_and_deduplicates_in_place(tmp_path: Path) -> None:
    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)
    orca_dir = tmp_path / "orca"
    agy_brain = orca_dir / "agy-sessions" / "s1" / "brain"

    # Parent transcript (>250s old! past MAX_LOOKBACK_SECONDS=180)
    _write_jsonl(
        agy_brain / "conv-parent-001" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {"type": "PLANNER_RESPONSE", "status": "DONE"},
        ],
        mtime=now - timedelta(seconds=250),
    )
    # Child transcript WITH USER_EXPLICIT (normally cut off by antigravity_watcher:170!)
    _write_jsonl(
        agy_brain / "conv-child-002" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "edit_file"}]},
        ],
        mtime=now - timedelta(seconds=3),
    )
    _create_14315_domain_db(
        orca_dir / "agent-session-domain.db",
        sessions=[
            (
                "orca-parent-1",
                {
                    "provider": "antigravity",
                    "providerHandleChain": [{"handle": {"nativeId": "conv-parent-001"}}],
                    "lease": {"claimStatus": "live"},
                    "lastTurn": {"state": "settled", "at": now_ms - 250_000},
                    "updatedAt": now_ms - 250_000,
                },
            ),
            (
                "orca-child-2",
                {
                    "provider": "antigravity",
                    "providerHandleChain": [{"handle": {"nativeId": "conv-child-002"}}],
                    "lease": {"claimStatus": "live"},
                    "lastTurn": {"state": "open", "at": now_ms - 3_000},
                    "updatedAt": now_ms - 3_000,
                },
            ),
        ],
        journal_rows=[
            (
                "orca-child-2", "tool-call", "running", 1, None,
                json.dumps({"body": {"name": "edit_file", "startedAt": now_ms - 3_000}}),
                0, None, None, None, None, None,
            ),
        ],
    )
    _create_orchestration_db(
        orca_dir / "orchestration.db",
        dispatches=[(
            "ctx-child-2", "run-1", "task-2", "orca-child-2", "orca-parent-1",
            "", "running", 1, now_ms - 10_000, None, now_ms - 1_000, "", "",
        )],
        worker_dispatches=[(
            "ctx-child-2", "running", "implement", "wt-1",
            json.dumps({"agent": "antigravity", "name": "CodeWorker", "mode": "worker"}),
        )],
    )

    cache = OrcaDiscoveryCache(user_data_dir=orca_dir)
    prefs = AgentPreferences(enabled=True, enabled_agents=("antigravity", "codex", "claude_code"))
    watcher = AgentLogWatcher(
        claude_root=tmp_path / "empty_cl",
        codex_root=tmp_path / "empty_cx",
        antigravity_root=tmp_path / "empty_agy",
        orca_discovery=cache,
        mimocode_db_paths=(),
        opencode_db_paths=(),
        hermes_db_paths=(),
        trae_db_paths=(),
        qoder_log_roots=(),
        openclaw_roots=(),
    )
    raw_logs = watcher.poll(prefs, now)
    snap = merge_agent_signals((), (), prefs, None, now, log_sessions=raw_logs)

    # Exactly 1 parent (waiting >180s) + 1 promoted child (zero duplicate main+orca entries!)
    assert len(snap.sessions) == 2
    child_sessions = [s for s in snap.sessions if s.is_subagent]
    main_sessions = [s for s in snap.sessions if not s.is_subagent]
    assert len(child_sessions) == 1
    assert len(main_sessions) == 1
    assert child_sessions[0].parent_orca_session_id == "orca-parent-1"
    assert child_sessions[0].subagent_type == "CodeWorker"
    assert main_sessions[0].phase == "waiting"
    assert main_sessions[0].detail == "等待子任务"

    # Direct in-place promotion of a hook-captured main worker when orca_session marks it as child
    hook_worker = AgentSession(
        "codex", "Codex", "running", "hook", "hook:codex:cx-worker-9999",
        "执行 pytest", now - timedelta(seconds=10), now, pid=7777,
    )
    orca_worker = AgentSession(
        "codex", "Codex", "running", "orca_session", "orca:codex:cx-worker-9999",
        "执行 pytest", now - timedelta(seconds=10), now, is_subagent=True,
        parent_session_id="orca-coord-9", subagent_id="cx-worker-9999", subagent_type="Verifier",
        host_app="orca", orca_session_id="orca-cx-9", parent_orca_session_id="orca-coord-9",
    )
    fused = merge_agent_signals([hook_worker], [], prefs, None, now, log_sessions=[orca_worker])
    assert len(fused.sessions) == 1
    assert fused.sessions[0].is_subagent is True
    assert fused.sessions[0].parent_orca_session_id == "orca-coord-9"
    assert fused.sessions[0].subagent_type == "Verifier"


def test_detector_hermes_acp_wrapper_and_daemon_exclusions() -> None:
    # Excluded daemons: hermes gateway, openclaw gateway, codex app-server
    assert match_process(ProcessSample(10, 1, 5.0, "hermes.exe", "hermes.exe gateway"), AGENT_CATALOG, ()) is None
    assert match_process(ProcessSample(11, 1, 5.0, "python.exe", "python.exe -m hermes_cli gateway"), AGENT_CATALOG, ()) is None
    assert match_process(ProcessSample(12, 1, 5.0, "openclaw.exe", "openclaw.exe gateway"), AGENT_CATALOG, ()) is None
    assert match_process(ProcessSample(13, 1, 5.0, "codex.exe", "codex.exe app-server"), AGENT_CATALOG, ()) is None

    # Compatible with cmd.exe /c hermes.cmd acp -> python.exe -I -c ... acp
    cmd_sample = ProcessSample(200, 100, 0.0, "cmd.exe", r"C:\Windows\System32\cmd.exe /c hermes.cmd acp")
    py_sample = ProcessSample(201, 200, 8.0, "python.exe", r'python.exe -I -c "import sys; run()" acp')
    assert match_process(cmd_sample, AGENT_CATALOG, ()) == ("hermes", "Hermes", 3.5, False)

    prefs = AgentPreferences(enabled=True, enabled_agents=("hermes",))
    tracker = ProcessActivityTracker()
    t0 = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    tracker.evaluate([cmd_sample, py_sample], prefs, t0)
    sessions, _ = tracker.evaluate([cmd_sample, py_sample], prefs, t0 + timedelta(seconds=2))
    assert len(sessions) == 1
    assert sessions[0].agent_id == "hermes"
    assert sessions[0].pid == 201  # cmd wrapper suppressed in favor of actual python ACP child


# ---------------------------------------------------------------------------
# 4. 5-phase waiting state machine, priority, exclusions, anti-zombie boundaries, copy/tokens
# ---------------------------------------------------------------------------


def test_waiting_phase_priority_aggregation_exclusions_and_frozen_copy() -> None:
    assert AGENT_PHASES == ("waiting_approval", "running", "completed", "waiting", "idle")
    assert PHASE_PRIORITY == {"waiting_approval": 0, "running": 1, "completed": 2, "waiting": 3, "idle": 4}
    assert "waiting" in ACTIVE_PHASES

    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    coord = AgentSession(
        "antigravity", "Antigravity", "waiting", "orca_session", "orca:antigravity:coord-1",
        "等待子任务", None, now, host_app="orca", orca_session_id="orca-coord-1",
    )
    codex_run = AgentSession(
        "codex", "Codex", "running", "orca_session", "orca:codex:sub-1",
        "执行 pytest", now - timedelta(seconds=15), now, is_subagent=True,
        parent_session_id="orca-coord-1", subagent_id="sub-1", subagent_type="Tester",
        host_app="orca", parent_orca_session_id="orca-coord-1",
    )
    claude_wait_app = AgentSession(
        "claude_code", "Claude Code", "waiting_approval", "orca_session", "orca:claude_code:sub-2",
        "等待审批 · Bash", now - timedelta(seconds=5), now, is_subagent=True,
        parent_session_id="orca-coord-1", subagent_id="sub-2", subagent_type="Reviewer",
        host_app="orca", parent_orca_session_id="orca-coord-1",
    )

    # Cross-agent_id parent-child tree: waiting parent + running child -> effective running
    snap_run = AgentActivitySnapshot(sessions=(coord, codex_run), observed_at=now)
    groups_run = group_agent_sessions(snap_run, include_idle=False)
    assert len(groups_run) == 1
    assert groups_run[0].effective_phase == "running"
    assert len(groups_run[0].subagents) == 1 and groups_run[0].subagents[0].agent_id == "codex"
    assert session_status_text(coord, waiting_for_subagents=True) == "等待子任务"
    info_run = island_headline_info(snap_run, now=now)
    assert info_run.headline == "Antigravity · 1 个子任务执行中"
    assert info_run.phase == "running"

    # Parent waiting + child waiting_approval -> effective waiting_approval
    snap_app = AgentActivitySnapshot(sessions=(coord, codex_run, claude_wait_app), observed_at=now)
    groups_app = group_agent_sessions(snap_app, include_idle=False)
    assert len(groups_app) == 1 and groups_app[0].effective_phase == "waiting_approval"
    info_app = island_headline_info(snap_app, now=now)
    assert info_app.headline == "Antigravity · 子任务待审批"
    assert info_app.phase == "waiting_approval"

    # Standalone waiting: visible in HUD (does NOT hide), strictly excluded from live activity/tray/notifications
    solo_wait = AgentSession(
        "claude_code", "Claude Code", "waiting", "hook", "hook:claude_code:s1",
        "等待输入", None, now, pid=1234,
    )
    snap_wait = AgentActivitySnapshot(sessions=(solo_wait,), observed_at=now)
    assert visible_hud_sessions(snap_wait, include_idle=False) == (solo_wait,)
    assert snap_wait.has_live_activity is False
    assert snap_wait.tray_activity == "none"
    assert session_status_text(solo_wait) == "等待输入"
    assert session_status_text(solo_wait, compact=True) == "等待"
    assert island_headline_info(snap_wait, now=now).headline == "Claude · 等待中"
    assert agent_summary_pill(snap_wait) == ("1 个等待中", "waiting")
    chips, _ = agent_chips(snap_wait, max_visible=4, include_idle=False)
    assert format_agent_chip_meta(chips[0])[0] == "Claude 等待"

    # Transient completed(2) > waiting(3)
    done_sess = AgentSession("codex", "Codex", "completed", "hook", "hook:codex:c1", "回合已完成", None, now)
    snap_mix = AgentActivitySnapshot(sessions=(solo_wait, done_sess), observed_at=now)
    assert snap_mix.primary_phase == "completed"
    assert agent_summary_pill(snap_mix) == ("刚刚完成", "ok")

    # Notifications: waiting emits zero events; monotonic completed -> waiting never re-notifies on stale completed
    prefs = AgentPreferences(enabled=True, notify_on_complete=True, notify_on_approval=True)
    ev_wait, cd = evaluate_agent_notifications(None, snap_wait, prefs, {}, now)
    assert ev_wait == []
    stale_comp = AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:s1", "回合已完成", None, now)
    ev_bounce, _ = evaluate_agent_notifications(snap_wait, AgentActivitySnapshot(sessions=(stale_comp,), observed_at=now), prefs, cd, now)
    assert ev_bounce == []

    # Frozen semantic tokens & 4x static hollow ring
    assert LIGHT.colors["status_waiting_tint"] == "#ECF2F8"
    assert LIGHT.colors["status_waiting_dot"] == "#5B7FA6"
    assert LIGHT.colors["status_waiting_text"] == "#3E5C7A"
    assert DARK.colors["status_waiting_tint"] == "#222C38"
    assert DARK.colors["status_waiting_dot"] == "#7BA3CC"
    assert DARK.colors["status_waiting_text"] == "#9EC0E2"
    assert PHASE_TONE_ROLES["waiting"] == "waiting"
    ring_img = phase_icon_image("waiting", 12, LIGHT.colors["status_waiting_dot"])
    assert ring_img.size == (12, 12)
    # Center of hollow ring is transparent while ring rim is opaque
    assert ring_img.getpixel((6, 6))[3] < 16
    assert max(ring_img.getpixel((x, 6))[3] for x in range(12)) > 180


def test_anti_zombie_boundaries_all_four_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences(enabled=True, enabled_agents=("claude_code", "codex", "hermes", "mimo_code", "openclaw"))

    # --- Boundary 1: Active subagent >180s + 30s grace (Claude log_watcher, SQLite, Hermes DB, OpenClaw JSONL) ---
    cl_root = tmp_path / "claude_projects"
    parent_cl = cl_root / "proj" / "parent-180.jsonl"
    sub_cl = cl_root / "proj" / "parent-180" / "subagents" / "agent-sub-1.jsonl"
    _write_jsonl(parent_cl, [{"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn"}}], mtime=t0 - timedelta(seconds=240))
    _write_jsonl(sub_cl, [{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Read"}]}}], mtime=t0 - timedelta(seconds=2))

    # MiMo SQLite parent >180s + active child
    mimo_db = tmp_path / "mimo.db"
    mc = sqlite3.connect(mimo_db)
    mc.execute("CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, time_updated INTEGER, parent_id TEXT)")
    mc.execute("CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)")
    t0_ms = int(t0.timestamp() * 1000)
    mc.execute("INSERT INTO session VALUES ('m-parent', '', ?, NULL)", (t0_ms - 250_000,))
    mc.execute("INSERT INTO session VALUES ('m-child', '', ?, 'm-parent')", (t0_ms - 2_000,))
    mc.execute("INSERT INTO message VALUES ('mm1', 'm-parent', ?, ?, ?)", (t0_ms - 250_000, t0_ms - 250_000, json.dumps({"role": "assistant", "finish": "stop"})))
    mc.execute("INSERT INTO message VALUES ('mm2', 'm-child', ?, ?, ?)", (t0_ms - 2_000, t0_ms - 2_000, json.dumps({"role": "user"})))
    mc.commit()
    mc.close()

    # Hermes SQLite parent >180s + active async delegation
    hermes_db = tmp_path / "hermes_state.db"
    hc = sqlite3.connect(hermes_db)
    hc.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, parent_session_id TEXT, started_at REAL, ended_at REAL, end_reason TEXT, cwd TEXT, last_activity_at REAL)")
    hc.execute("CREATE TABLE async_delegations (delegation_id TEXT PRIMARY KEY, origin_session_id TEXT, parent_session_id TEXT, state TEXT, dispatched_at REAL, completed_at REAL, updated_at REAL)")
    hc.execute("INSERT INTO sessions VALUES ('h-parent', 'cli', '', ?, ?, 'stop', '', ?)", (t0.timestamp() - 260, t0.timestamp() - 250, t0.timestamp() - 250))
    hc.execute("INSERT INTO async_delegations VALUES ('del-1', 'h-parent', 'h-parent', 'running', ?, NULL, ?)", (t0.timestamp() - 10, t0.timestamp() - 2))
    hc.commit()
    hc.close()

    watcher = AgentLogWatcher(
        claude_root=cl_root,
        codex_root=tmp_path / "empty_cx",
        antigravity_root=tmp_path / "empty_agy",
        mimocode_db_paths=(mimo_db,),
        opencode_db_paths=(),
        hermes_db_paths=(hermes_db,),
        trae_db_paths=(),
        qoder_log_roots=(),
        openclaw_roots=(),
    )
    res_active = {s.session_key: s for s in watcher.poll(prefs, t0)}
    assert res_active["log:claude_code:parent-180"].phase == "waiting"
    assert res_active["log:mimo_code:m-parent"].phase == "waiting"
    assert res_active["log:hermes:h-parent"].phase == "waiting"

    # End Claude subagent -> parent survives within 30s grace, exits after >30s grace
    _write_jsonl(sub_cl, [{"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn"}}], mtime=t0 + timedelta(seconds=1))
    res_grace = {s.session_key: s for s in watcher.poll(prefs, t0 + timedelta(seconds=20))}
    assert "log:claude_code:parent-180" in res_grace
    res_after_grace = {s.session_key: s for s in watcher.poll(prefs, t0 + timedelta(seconds=35))}
    assert "log:claude_code:parent-180" not in res_after_grace

    # --- Boundary 2: Orca live+settled warm leases emit zero waiting; sleptAt marks lease_live=False ---
    orca_dir = tmp_path / "orca_b2"
    _create_14315_domain_db(
        orca_dir / "agent-session-domain.db",
        sessions=[
            ("o-ok", {"provider": "codex", "lease": {"claimStatus": "live", "ownerProcess": {"pid": 5001}}, "lastTurn": {"state": "settled", "at": t0_ms - 500_000}, "updatedAt": t0_ms - 500_000}),
            ("o-old", {"provider": "codex", "lease": {"claimStatus": "live", "ownerProcess": {"pid": 5001}}, "lastTurn": {"state": "settled", "at": t0_ms - 650_000}, "updatedAt": t0_ms - 650_000}),
            ("o-slept", {"provider": "codex", "sleptAt": t0_ms - 1_000, "lease": {"claimStatus": "live", "ownerProcess": {"pid": 5001}}, "lastTurn": {"state": "settled", "at": t0_ms - 5_000}, "updatedAt": t0_ms - 5_000}),
            ("o-rel", {"provider": "codex", "lease": {"claimStatus": "released", "ownerProcess": {"pid": 5001}}, "lastTurn": {"state": "settled", "at": t0_ms - 5_000}, "updatedAt": t0_ms - 5_000}),
            ("o-dead", {"provider": "codex", "lease": {"claimStatus": "live", "ownerProcess": {"pid": 9999}}, "lastTurn": {"state": "settled", "at": t0_ms - 5_000}, "updatedAt": t0_ms - 5_000}),
        ],
    )
    od_cache = OrcaDiscoveryCache(user_data_dir=orca_dir)
    _, od_idx = od_cache.refresh_index()
    assert od_idx.sessions_by_id["o-slept"].lease_live is False
    assert od_idx.sessions_by_id["o-ok"].lease_live is True
    acts_b2 = {a.orca_session_id: a for a in od_cache.poll_live_activities(t0, alive_pids={5001})}
    assert acts_b2 == {}

    # --- Boundary 3: Hook alive PID: completed expires after 12s (no waiting downgrade); explicit waiting keeps 300s TTL ---
    import token_plan_monitor.agent.hooks as hooks_mod
    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)
    data_dir = tmp_path / "hook_data"
    state_file = write_hook_event(data_dir, agent_id="claude_code", phase="completed", session_id="h-comp-1", detail="回合已完成", pid=8080, now=t0)
    assert state_file is not None and state_file.exists()
    sdir = agent_state_dir(data_dir)
    # At +20s (>12s) with PID 8080 alive: expires and unlinks without downgrading to waiting
    at_20 = read_hook_sessions(sdir, alive_pids={8080}, now=t0 + timedelta(seconds=20))
    assert at_20 == [] and not state_file.exists()
    # Monitor in-memory cache filter also drops completed after 12s even when PID is alive
    in_mem = _filter_live_hook_sessions(
        [AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:h-comp-1", "回合已完成", None, t0, pid=8080)],
        t0 + timedelta(seconds=20),
        alive_pids={8080},
    )
    assert in_mem == []
    # Explicit phase="waiting" stays alive up to 300s while PID lives, and unlinks immediately on dead PID or >300s
    wait_file = write_hook_event(data_dir, agent_id="claude_code", phase="waiting", session_id="h-wait-1", detail="等待子任务", pid=8080, now=t0)
    assert wait_file is not None and wait_file.exists()
    w_at_20 = read_hook_sessions(sdir, alive_pids={8080}, now=t0 + timedelta(seconds=20))
    assert len(w_at_20) == 1 and w_at_20[0].phase == "waiting" and w_at_20[0].detail == "等待子任务"
    w_dead = read_hook_sessions(sdir, alive_pids=set(), now=t0 + timedelta(seconds=25), alive_pids_sampled_at=t0 + timedelta(seconds=25))
    assert w_dead == [] and not wait_file.exists()
    wait_file2 = write_hook_event(data_dir, agent_id="claude_code", phase="waiting", session_id="h-wait-2", detail="等待中", pid=8080, now=t0)
    assert wait_file2 is not None
    at_301 = read_hook_sessions(sdir, alive_pids={8080}, now=t0 + timedelta(seconds=HOOK_STANDBY_WAITING_TTL_SECONDS + 1))
    assert at_301 == [] and not wait_file2.exists()
    assert HOOK_COMPLETED_TTL_SECONDS == 12.0 and HOOK_STANDBY_WAITING_TTL_SECONDS == 300.0

    # --- Boundary 4: detector.py quiet process drops cleanly (no 300s waiting fallback) ---
    tracker = ProcessActivityTracker()
    codex_busy = ProcessSample(301, 1, 10.0, "codex.exe", "codex.exe")
    codex_idle = ProcessSample(301, 1, 0.0, "codex.exe", "codex.exe")
    tracker.evaluate([codex_busy], prefs, t0)
    s_run, _ = tracker.evaluate([codex_busy], prefs, t0 + timedelta(seconds=2))
    assert len(s_run) == 1 and s_run[0].phase == "running"
    # Drop CPU below threshold across EMA smoothing -> emits zero waiting sessions
    tracker.evaluate([codex_idle], prefs, t0 + timedelta(seconds=6))
    tracker.evaluate([codex_idle], prefs, t0 + timedelta(seconds=10))
    s_quiet, _ = tracker.evaluate([codex_idle], prefs, t0 + timedelta(seconds=15))
    assert s_quiet == []
    # Explicit waiting hook remains unaffected when quiet process produces nothing
    auth_hook = AgentSession("codex", "Codex", "waiting", "hook", "hook:codex:auth1", "等待输入", None, t0 + timedelta(seconds=15), pid=301)
    deduped = merge_agent_signals([auth_hook], s_quiet, prefs, None, t0 + timedelta(seconds=15))
    assert len(deduped.sessions) == 1 and deduped.sessions[0].source == "hook"

    # OpenClaw JSONL extra watcher 30s grace via orchestration
    ew = ExtraAgentWatchers(openclaw_roots=(tmp_path / "empty_oc",))
    oc_dir = tmp_path / "orca_oc"
    _create_14315_domain_db(
        oc_dir / "agent-session-domain.db",
        sessions=[("oc-coord", {"provider": "openclaw", "providerHandleChain": [{"handle": {"nativeId": "oc-native-1"}}]})],
    )
    _create_orchestration_db(
        oc_dir / "orchestration.db",
        dispatches=[("d-oc", "r1", "t1", "oc-child", "oc-coord", "", "running", 1, t0_ms - 5_000, None, t0_ms - 1_000, "", "")],
    )
    _, oc_idx = OrcaDiscoveryCache(user_data_dir=oc_dir).refresh_index()
    oc_orch = OrcaOrchestrationCache(user_data_dir=oc_dir).snapshot()
    oc_res = ew.poll(prefs, t0, orca_index=oc_idx, orchestration=oc_orch)
    assert any(s.agent_id == "openclaw" and s.phase == "waiting" for s in oc_res)


# ---------------------------------------------------------------------------
# 5. Dual-platform adaptive display (main popup, floating island, desktop card)
# ---------------------------------------------------------------------------


def test_adaptive_display_popup_island_card_and_macos_contracts() -> None:
    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)

    # 1. Popup defaults: <=24 groups, <=12 subagents, _group_shape reflects subs_expanded
    assert POPUP_MAX_DEFAULT_GROUPS == 24
    assert POPUP_MAX_DEFAULT_SUBAGENTS == 12
    parent = AgentSession("claude_code", "Claude Code", "waiting", "hook", "hook:claude_code:p1", "等待子任务", None, now)
    subs = tuple(
        AgentSession("codex", "Codex", "running", "orca_session", f"orca:codex:s{i}", "执行中", now, now, is_subagent=True, parent_session_id="p1", subagent_id=f"s{i}", subagent_type=f"W{i}")
        for i in range(15)
    )
    grp = AgentTreeGroup("hook:claude_code:p1", "claude_code", parent, subs, "running")
    fake_app = SimpleNamespace(colors=LIGHT.colors, _popup_scale=1.0)
    sh_default = _group_shape(fake_app, grp, False, scale=1.0, subs_expanded=False)
    sh_expanded = _group_shape(fake_app, grp, False, scale=1.0, subs_expanded=True)
    assert sh_default != sh_expanded
    assert len(sh_default[6]) == 12
    assert len(sh_expanded[6]) == 15

    # Pixel-width dynamic ellipsis (no hardcoded 20/28 char cap)
    class _FakeFont:
        def measure(self, text: str) -> int:
            return len(text) * 8

    long_title = "Antigravity · SuperLongWorkspaceBranchNameForTestingDynamicPixelEllipsis"
    assert fit_label_text(long_title, 1000, _FakeFont()) == long_title
    fitted = fit_label_text(long_title, 120, _FakeFont())
    assert fitted.endswith("…") and len(fitted) * 8 <= 120

    # Dynamic ring detail max height: min(780, work_h - 120)
    assert dynamic_ring_detail_max_height(1080, 1.0) == 780
    assert dynamic_ring_detail_max_height(720, 1.0) == 600
    assert dynamic_ring_detail_max_height(500, 1.0) == 420
    assert dynamic_ring_detail_max_height(1440, 1.5) == 1170  # 780 * 1.5

    # 2. Floating island: dynamic 6-14 rows, preserves ALL orphans in a group, decoupled 360-480dp
    assert compute_island_max_rows(600) == 6
    assert compute_island_max_rows(820) == 10
    assert compute_island_max_rows(1200) == 14

    orphan_grp = AgentTreeGroup(
        "orphan:g1", "codex", None,
        tuple(
            AgentSession("codex", "Codex", "running", "session_log", f"log:codex:o{i}", "执行中", now, now, is_subagent=True, subagent_id=f"o{i}", subagent_type=f"Orphan{i}")
            for i in range(4)
        ),
        "running",
    )
    rows, omitted = plan_island_rows([orphan_grp], max_rows=10)
    assert len(rows) == 4 and omitted == 0
    assert [r[2].subagent_id for r in rows] == ["o0", "o1", "o2", "o3"]

    # 3. Desktop card: dynamic 2-6 chips (~110dp per chip) + overflow +N
    assert adaptive_card_chip_limit(200) == 2
    assert adaptive_card_chip_limit(340) == 3
    assert adaptive_card_chip_limit(460) == 4
    assert adaptive_card_chip_limit(600) == 5
    assert adaptive_card_chip_limit(800) == 6

    # 4. macOS static AST/source contract verification (runs cleanly on Windows without AppKit)
    root = Path(__file__).resolve().parents[1] / "src" / "token_plan_monitor" / "macos"
    theme_src = (root / "theme.py").read_text(encoding="utf-8")
    assert '"waiting": ((0.24, 0.36, 0.48), (0.62, 0.75, 0.89))' in theme_src
    details_src = (root / "agent_details.py").read_text(encoding="utf-8")
    assert "DETAILS_MAX_DEFAULT_GROUPS = 24" in details_src
    assert "DETAILS_MAX_DEFAULT_SUBAGENTS = 12" in details_src
    assert "row_h = max(24.0, float(meta_lbl.frame().size.height) + 8.0)" in details_src
    island_hdr_src = (root / "agent_island_header.py").read_text(encoding="utf-8")
    assert "查看全部 →" in island_hdr_src
    widgets_src = (root / "agent_widgets.py").read_text(encoding="utf-8")
    assert "adaptive_card_chip_limit" in widgets_src
    assert "range(6)" in widgets_src
    for pyf in ("theme.py", "controls.py", "details_window.py", "agent_details.py", "agent_widgets.py", "agent_island_notch.py", "agent_island_geometry.py", "agent_island_header.py", "agent_island_rows.py"):
        ast.parse((root / pyf).read_text(encoding="utf-8"), filename=pyf)
    assert tk is not None


# ---------------------------------------------------------------------------
# 6. Blind-review regression tests (HIGH #1/#2, MEDIUM #2/#3/#4, LOW #1/#2/#3)
# ---------------------------------------------------------------------------


def test_cross_agent_orca_dispatch_emits_zero_ghost_parents(tmp_path: Path) -> None:
    """(a) Cross-agent_id Orca dispatch must not synthesize a wrong-brand ghost parent."""
    from token_plan_monitor.agent.extra_jsonl_watchers import _append_extra_waiting_parents

    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)
    orca_dir = tmp_path / "orca_cross"
    codex_root = tmp_path / "codex_sessions"
    claude_root = tmp_path / "claude_projects"
    codex_root.mkdir()
    claude_root.mkdir()

    _create_14315_domain_db(
        orca_dir / "agent-session-domain.db",
        sessions=[
            (
                "coord-orca-1",
                {
                    "provider": "claude-code",
                    "providerHandleChain": [{"handle": {"nativeId": "claude-coord-native"}}],
                    "lease": {"claimStatus": "live", "ownerProcess": {"pid": 7001}},
                    "lastTurn": {"state": "settled", "at": now_ms - 10_000},
                    "updatedAt": now_ms - 10_000,
                },
            ),
            (
                "worker-orca-2",
                {
                    "provider": "codex",
                    "providerHandleChain": [{"handle": {"nativeId": "codex-worker-native"}}],
                    "lease": {"claimStatus": "live", "ownerProcess": {"pid": 7002}},
                    "lastTurn": {"state": "running", "at": now_ms - 2_000},
                    "updatedAt": now_ms - 2_000,
                },
            ),
        ],
    )
    _create_orchestration_db(
        orca_dir / "orchestration.db",
        dispatches=[
            (
                "ctx-cross", "run-1", "task-1", "worker-orca-2", "coord-orca-1", "",
                "running", 1, now_ms - 5_000, None, now_ms - 1_000, "", "",
            ),
        ],
        worker_dispatches=[("ctx-cross", "running", "working", "", json.dumps({"agent": "codex", "name": "Coder", "mode": "worker"}))],
    )

    # Codex worker JSONL active; no Claude JSONL at all.
    worker_jsonl = codex_root / "2026" / "12" / "22" / "rollout-codex-worker-native.jsonl"
    _write_jsonl(
        worker_jsonl,
        [
            {"type": "session_meta", "payload": {"id": "codex-worker-native", "cwd": str(tmp_path)}},
            {"type": "response_item", "payload": {"type": "function_call", "name": "shell_command"}},
        ],
        mtime=now - timedelta(seconds=2),
    )

    prefs = AgentPreferences(enabled=True, enabled_agents=("claude_code", "codex"), monitor_orca_sessions=True)
    watcher = AgentLogWatcher(
        claude_root=claude_root,
        codex_root=codex_root,
        antigravity_root=tmp_path / "empty_agy",
        orca_discovery=OrcaDiscoveryCache(user_data_dir=orca_dir),
        mimocode_db_paths=(),
        opencode_db_paths=(),
        hermes_db_paths=(),
        trae_db_paths=(),
        qoder_log_roots=(),
        openclaw_roots=(),
    )
    polled = watcher.poll(prefs, now, alive_pids={7001, 7002})
    # Zero wrong-brand Codex parent synthesized for Claude coordinator
    assert not any(s.agent_id == "codex" and not s.is_subagent for s in polled)
    fused = merge_agent_signals([], [], prefs, None, now, log_sessions=polled)
    assert not any(s.agent_id == "codex" and not s.is_subagent for s in fused.sessions)
    groups = group_agent_sessions(fused, include_idle=False)
    assert len(groups) == 1
    assert groups[0].parent is not None
    assert groups[0].parent.agent_id == "claude_code"
    assert groups[0].parent.phase == "waiting"
    assert len(groups[0].subagents) == 1
    assert groups[0].subagents[0].agent_id == "codex"

    # Extra JSONL helper also skips parent_orca_session_id subagents
    by_key = {
        "log:qoder:sub1": AgentSession(
            "qoder", "Qoder", "running", "session_log", "log:qoder:sub1", "执行中",
            now, now, is_subagent=True, parent_session_id="claude-coord-native",
            subagent_id="sub1", host_app="orca", parent_orca_session_id="coord-orca-1",
        )
    }
    _append_extra_waiting_parents(SimpleNamespace(), by_key, "qoder", now, None, None)
    assert "log:qoder:claude-coord-native" not in by_key


def test_macos_island_more_btn_hittest_and_notch_expanded_width(monkeypatch: pytest.MonkeyPatch) -> None:
    """(b) AgentIslandView.hitTest_ hits more_btn directly under cv; (f) notch expanded_w >= compact_w + 16."""
    import importlib
    import sys
    import types

    # Prepare minimal AppKit/Foundation/Quartz/objc stubs without leaking into sys.modules
    class _FakeNSButton:
        def __init__(self, frame: tuple[float, float, float, float], *, hidden: bool = False) -> None:
            self._frame = frame
            self._hidden = hidden

        def frame(self):
            return self._frame

        def isHidden(self) -> bool:
            return self._hidden

    def _point_in_rect(pt, r) -> bool:
        x, y = pt
        rx, ry, rw, rh = r
        return rx <= x <= rx + rw and ry <= y <= ry + rh

    fake_quartz = types.ModuleType("Quartz")
    fake_foundation = types.ModuleType("Foundation")
    fake_foundation.NSPointInRect = _point_in_rect  # type: ignore[attr-defined]
    fake_appkit = types.ModuleType("AppKit")
    fake_appkit.NSButton = _FakeNSButton  # type: ignore[attr-defined]

    before_macos = {k for k in sys.modules if k.startswith("token_plan_monitor.macos")}
    monkeypatch.setitem(sys.modules, "Quartz", fake_quartz)
    try:
        notch_mod = importlib.import_module("token_plan_monitor.macos.agent_island_notch")
        metrics_notch = notch_mod.NotchScreenMetrics(
            screen_name="Built-in", screen_id=1, frame=(0.0, 0.0, 1512.0, 982.0),
            visible_frame=(0.0, 0.0, 1512.0, 944.0), has_notch=True,
            notch_width=184.0, notch_height=38.0, notch_center_x=756.0, menu_bar_height=38.0,
            aux_left_width=664.0, aux_right_width=664.0,
        )
        compact_plan = notch_mod.compute_notch_layout(
            metrics_notch, "compact",
            left_wing_need=130.0, right_wing_need=130.0,
            compact_single_need=240.0, expanded_content_h=120.0, expanded_w_need=360.0,
        )
        expanded_plan = notch_mod.compute_notch_layout(
            metrics_notch, "expanded",
            left_wing_need=130.0, right_wing_need=130.0,
            compact_single_need=240.0, expanded_content_h=120.0, expanded_w_need=360.0,
        )
        assert compact_plan.body_width > 360.0
        assert expanded_plan.body_width >= compact_plan.body_width + 16.0

        metrics_plain = notch_mod.NotchScreenMetrics(
            screen_name="External", screen_id=2, frame=(0.0, 0.0, 1920.0, 1080.0),
            visible_frame=(0.0, 0.0, 1920.0, 1055.0), has_notch=False,
            notch_width=0.0, notch_height=0.0, notch_center_x=960.0, menu_bar_height=25.0,
            aux_left_width=0.0, aux_right_width=0.0,
        )
        plain_compact = notch_mod.compute_notch_layout(
            metrics_plain, "compact",
            left_wing_need=80.0, right_wing_need=80.0,
            compact_single_need=344.0, expanded_content_h=120.0, expanded_w_need=360.0,
        )
        plain_expanded = notch_mod.compute_notch_layout(
            metrics_plain, "expanded",
            left_wing_need=80.0, right_wing_need=80.0,
            compact_single_need=344.0, expanded_content_h=120.0, expanded_w_need=360.0,
        )
        assert plain_expanded.body_width >= plain_compact.body_width + 24.0
    finally:
        for k in list(sys.modules):
            if k.startswith("token_plan_monitor.macos") and k not in before_macos:
                sys.modules.pop(k, None)

    # (b) Verify agent_island_header attaches more_btn directly to cv (island_content_view), not island_rows_container
    macos_root = Path(__file__).resolve().parents[1] / "src" / "token_plan_monitor" / "macos"
    hdr_src = (macos_root / "agent_island_header.py").read_text(encoding="utf-8")
    assert 'cv = getattr(ui, "island_content_view", None)' in hdr_src
    assert "bx + 12.0, rows_y + ry + 1.0, row_w," in hdr_src
    assert 'ui.actions, "island-open-details"' in hdr_src

    # Execute actual AgentIslandView.hitTest_ AST method body against stubbed AppKit/Foundation
    view_src = (macos_root / "agent_island_view.py").read_text(encoding="utf-8")
    view_ast = ast.parse(view_src)
    hittest_fn = next(
        n for cls in view_ast.body if isinstance(cls, ast.ClassDef) and cls.name == "AgentIslandView"
        for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "hitTest_"
    )
    ns: dict[str, object] = {"A": fake_appkit, "F": fake_foundation}
    exec(compile(ast.Module(body=[hittest_fn], type_ignores=[]), "agent_island_view.py", "exec"), ns)
    hit_test = ns["hitTest_"]

    more_btn = _FakeNSButton((48.0, 160.0, 320.0, 20.0))
    hidden_btn = _FakeNSButton((48.0, 160.0, 320.0, 20.0), hidden=True)
    cv = SimpleNamespace(subviews=lambda: [more_btn, hidden_btn])
    active_rect = SimpleNamespace(size=SimpleNamespace(width=360.0, height=220.0))
    # Patch NSPointInRect to handle active_rect SimpleNamespace too
    fake_foundation.NSPointInRect = lambda pt, r: (  # type: ignore[attr-defined]
        (0.0 <= pt[0] <= r.size.width and 0.0 <= pt[1] <= r.size.height)
        if hasattr(r, "size") else _point_in_rect(pt, r)
    )
    fake_view = SimpleNamespace(
        frame=lambda: (0.0, 0.0, 420.0, 260.0),
        superview=lambda: None,
        convertPoint_fromView_=lambda pt, _sv: pt,
        _active_island_rect=active_rect,
        _has_notch_shape=True,
        content_view=cv,
        subviews=lambda: [],
    )
    assert hit_test(fake_view, (120.0, 170.0)) is more_btn  # type: ignore[operator]
    assert hit_test(fake_view, (120.0, 80.0)) is fake_view  # type: ignore[operator]


def test_read_journal_subagent_links_ignores_zero_default_and_normal_producer(tmp_path: Path) -> None:
    """(e) read_journal_subagent_links ignores INTEGER DEFAULT 0 normal rows and does not attach producer_agent_id."""
    from token_plan_monitor.core.orca_sqlite import read_journal_subagent_links

    db_path = tmp_path / "domain_sub0.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE journal_items ("
        "session_id TEXT, subagent_row INTEGER DEFAULT 0, subagent_group_key TEXT, "
        "producer_parent_ref TEXT, producer_agent_id TEXT, hidden INTEGER DEFAULT 0)"
    )
    conn.executemany(
        "INSERT INTO journal_items VALUES (?, ?, ?, ?, ?, ?)",
        [
            # Normal rows with subagent_row=0 / 'false' and producer_agent_id set -> must NOT match
            ("s1", 0, None, None, "main-agent-1", 0),
            ("s1", "false", "", "", "main-agent-2", 0),
            # Row with producer_parent_ref only and subagent_row=0 -> links parent_ref->s2 only, NOT main-agent-3
            ("s2", 0, None, "parent-0", "main-agent-3", 0),
            # Legit subagent rows
            ("s1", 1, "research", None, "sub-a", 0),
            ("s1", "sub-b", None, None, None, 0),
        ],
    )
    conn.commit()

    parent_by_sub, subs_by_parent = read_journal_subagent_links(conn, ["s1", "s2"])
    conn.close()

    assert "main-agent-1" not in parent_by_sub
    assert "main-agent-2" not in parent_by_sub
    assert "main-agent-3" not in parent_by_sub
    assert parent_by_sub["sub-a"] == ("s1", "research")
    assert parent_by_sub["sub-b"] == ("s1", "")
    assert parent_by_sub["s2"] == ("parent-0", "")
    assert set(subs_by_parent["s1"]) == {"sub-a", "sub-b"}
    assert subs_by_parent["parent-0"] == ("s2",)


def test_reload_domain_sessions_seconds_watermark_and_delete_insert_full_reload(tmp_path: Path) -> None:
    """(g) _reload_domain_sessions handles second-precision updated_at and purges stale rows on delete-1+insert-1."""
    orca_dir = tmp_path / "orca_sec_wm"
    orca_dir.mkdir()
    db_path = orca_dir / "agent-session-domain.db"

    def _bump_mtime(p: Path, sec: float) -> None:
        os.utime(p, (sec, sec))

    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE agent_session_records ("
        "session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT, updated_at INTEGER)"
    )
    t_sec = 1766397000
    conn.execute(
        "INSERT INTO agent_session_records VALUES (?, ?, ?, ?)",
        ("s1", "n1", json.dumps({"provider": "codex", "updatedAt": t_sec * 1000, "lastTurn": {"state": "running"}}), t_sec),
    )
    conn.commit()
    conn.close()
    _bump_mtime(db_path, float(t_sec))

    cache = OrcaDiscoveryCache(user_data_dir=orca_dir)
    _, idx1 = cache.refresh_index(now_mono=10.0)
    assert "s1" in idx1.sessions_by_id
    assert idx1.sessions_by_id["s1"].last_turn_state == "running"
    # Watermark must stay in seconds (row[3]), never mixed with ms updated_at_ms
    assert cache._session_max_updated_at == t_sec

    # Same row_count update with seconds-level updated_at -> must refresh incrementally
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE agent_session_records SET record_json = ?, updated_at = ? WHERE session_id = 's1'",
        (json.dumps({"provider": "codex", "updatedAt": (t_sec + 10) * 1000, "lastTurn": {"state": "settled"}}), t_sec + 10),
    )
    conn.commit()
    conn.close()
    _bump_mtime(db_path, float(t_sec + 10))

    _, idx2 = cache.refresh_index(now_mono=20.0)
    assert idx2.sessions_by_id["s1"].last_turn_state == "settled"
    assert cache._session_max_updated_at == t_sec + 10

    # Delete 1 + Insert 1 (row_count unchanged) -> must fall back to full reload and drop s1
    conn = sqlite3.connect(db_path)
    conn.execute("DELETE FROM agent_session_records WHERE session_id = 's1'")
    conn.execute(
        "INSERT INTO agent_session_records VALUES (?, ?, ?, ?)",
        ("s2", "n2", json.dumps({"provider": "codex", "updatedAt": (t_sec + 20) * 1000, "lastTurn": {"state": "running"}}), t_sec + 20),
    )
    conn.commit()
    conn.close()
    _bump_mtime(db_path, float(t_sec + 20))

    _, idx3 = cache.refresh_index(now_mono=30.0)
    assert "s1" not in idx3.sessions_by_id
    assert "s2" in idx3.sessions_by_id


def test_orca_orchestration_json_extract_and_terminal_presence(tmp_path: Path) -> None:
    """(h) orca_orchestration uses SQL json_extract subfields only and rejects terminal presence as inactive."""
    from token_plan_monitor.core import orca_orchestration as oo_mod
    from token_plan_monitor.core.orca_orchestration import OrcaDispatchRecord

    for terminal_p in ("gone", "terminated", "offline", "dead", "completed", "stopped", "exited"):
        rec = OrcaDispatchRecord("d1", "r1", "t1", "a1", "c1", status="", worker_state="", presence=terminal_p)
        assert rec.is_active is False
    assert OrcaDispatchRecord("d1", "r1", "t1", "a1", "c1", status="", worker_state="", presence="working").is_active is True
    assert OrcaDispatchRecord("d1", "r1", "t1", "a1", "c1", status="", worker_state="", presence="").is_active is True

    orca_dir = tmp_path / "orca_json_ext"
    _create_orchestration_db(
        orca_dir / "orchestration.db",
        dispatches=[
            ("d-ok", "r1", "t1", "w-ok", "c1", "", "", 1, 1000, None, 1000, "", ""),
            ("d-bad", "r1", "t2", "w-bad", "c1", "", "", 1, 1000, None, 1000, "", ""),
        ],
        worker_dispatches=[
            ("d-ok", "running", "working", "", json.dumps({"agent": "codex", "name": "Verifier", "mode": "worker", "spec": "TOP_SECRET_PROMPT"})),
            ("d-bad", "", "", "", "{malformed-json"),
        ],
        presences=[("d-ok", "working"), ("d-bad", "gone")],
    )
    snap = OrcaOrchestrationCache(user_data_dir=orca_dir).snapshot()
    r_ok = snap.parent_for_session("w-ok")
    r_bad = snap.parent_for_session("w-bad")
    assert r_ok is not None and (r_ok.worker_agent, r_ok.worker_name, r_ok.worker_mode) == ("codex", "Verifier", "worker")
    assert r_ok.is_active is True
    assert r_bad is not None and r_bad.is_active is False and r_bad.worker_agent == ""

    src = Path(oo_mod.__file__).read_text(encoding="utf-8")
    assert "json_extract(start_options, '$.agent')" in src
    assert "json_extract(start_options, '$.name')" in src
    assert "json_extract(start_options, '$.mode')" in src
    assert "import json" not in src


def test_sqlite_grace_checks_enabled_and_orphan_waiting_tint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk) -> None:
    """(i) poll_sqlite_sessions grace enforces enabled agents; orphan subagent waiting rows use waiting tint."""
    from token_plan_monitor.agent.orca_watcher import OrcaActivityWatcher
    from token_plan_monitor.ui_tk import agent_island_rows as tk_rows

    t0 = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    t0_ms = int(t0.timestamp() * 1000)

    mimo_db = tmp_path / "mimo_grace.db"
    mc = sqlite3.connect(mimo_db)
    mc.execute("CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, time_updated INTEGER, parent_id TEXT)")
    mc.execute("CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)")
    mc.execute("INSERT INTO session VALUES ('mp1', '', ?, NULL)", (t0_ms - 250_000,))
    mc.execute("INSERT INTO session VALUES ('mc1', '', ?, 'mp1')", (t0_ms - 2_000,))
    mc.execute("INSERT INTO message VALUES ('m1', 'mp1', ?, ?, ?)", (t0_ms - 250_000, t0_ms - 250_000, json.dumps({"role": "assistant", "finish": "stop"})))
    mc.execute("INSERT INTO message VALUES ('m2', 'mc1', ?, ?, ?)", (t0_ms - 2_000, t0_ms - 2_000, json.dumps({"role": "user"})))
    mc.commit()
    mc.close()

    oc_db = tmp_path / "opencode_grace.db"
    occ = sqlite3.connect(oc_db)
    occ.execute("CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, time_updated INTEGER, parent_id TEXT)")
    occ.execute("CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)")
    occ.commit()
    occ.close()

    ow = OrcaActivityWatcher(mimocode_db_paths=(mimo_db,), opencode_db_paths=(oc_db,))
    res1 = ow.poll_sqlite_sessions(AgentPreferences(enabled=True, enabled_agents=("mimo_code", "opencode")), t0, None)
    assert any(s.session_key == "log:mimo_code:mp1" for s in res1)

    # Disable mimo_code while keeping opencode enabled within 30s grace -> cached mimo_code parent must be dropped
    res2 = ow.poll_sqlite_sessions(AgentPreferences(enabled=True, enabled_agents=("opencode",)), t0 + timedelta(seconds=5), None)
    assert not any(s.agent_id == "mimo_code" for s in res2)
    assert ("mimo_code", "mp1") not in ow._sqlite_parent_last_active

    # Orphan subagent row in waiting phase uses status_waiting_tint (Windows) and waiting-tint (macOS)
    captured_fills: list[str] = []
    orig_rounded = tk_rows.rounded_photo

    def _spy_rounded(*args, **kwargs):
        if "fill" in kwargs:
            captured_fills.append(str(kwargs["fill"]))
        return orig_rounded(*args, **kwargs)

    monkeypatch.setattr(tk_rows, "rounded_photo", _spy_rounded)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    try:
        from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow

        island = AgentIslandWindow(
            tk_root, colors=DARK.colors, font_family="Microsoft YaHei UI",
            on_open=lambda: None, on_save_position=lambda _x, _y: None,
        )
        try:
            orphan_wait = AgentSession(
                "codex", "Codex", "waiting", "session_log", "log:codex:o-wait", "等待输入",
                None, t0, is_subagent=True, subagent_id="o-wait", subagent_type="Orphan",
            )
            grp = AgentTreeGroup("orphan:o-wait", "codex", None, (orphan_wait,), "waiting")
            tk_rows._draw_orphan_row(island, grp, orphan_wait, 30.0, 28, 0.0, 10.0, 320, DARK.colors["island_surface"], "", 0.0)
            assert captured_fills and captured_fills[0] == DARK.colors["status_waiting_tint"]
        finally:
            island.close()
    finally:
        host.destroy()

    macos_rows_src = (
        Path(__file__).resolve().parents[1] / "src" / "token_plan_monitor" / "macos" / "agent_island_rows.py"
    ).read_text(encoding="utf-8")
    orphan_section = macos_rows_src.split("def _render_island_orphan_row", 1)[1]
    assert '"waiting-tint" if session.phase == "waiting"' in orphan_section


# ---------------------------------------------------------------------------
# 7. False waiting-for-input regression tests (Contract §4)
# ---------------------------------------------------------------------------


def test_orca_settled_live_lease_with_heartbeat_updatedAt_emits_zero_waiting(tmp_path: Path) -> None:
    orca_dir = tmp_path / "orca_warm_pool"
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)
    heartbeat_ms = now_ms - 400  # updatedAt == lastRenewedAt ~ now
    old_turn_ms = now_ms - 3_600_000  # lastTurn.at far in the past

    sessions = [
        (
            "bot-group-member-1",
            {
                "provider": "antigravity",
                "providerHandleChain": [{"handle": {"nativeId": "conv-bot-group-1"}}],
                "lease": {"claimStatus": "live", "lastRenewedAt": heartbeat_ms, "ownerProcess": {"pid": 6101}},
                "lastTurn": {"state": "settled", "at": old_turn_ms},
                "updatedAt": heartbeat_ms,
            },
        ),
        (
            "bot-home-1",
            {
                "provider": "claude",
                "providerHandleChain": [{"handle": {"sessionId": "cl-bot-home-1"}}],
                "lease": {"claimStatus": "live", "lastRenewedAt": heartbeat_ms, "ownerProcess": {"pid": 6102}},
                "lastTurn": {"state": "settled", "at": old_turn_ms},
                "updatedAt": heartbeat_ms,
            },
        ),
        (
            "worktree-idle-tab-1",
            {
                "provider": "codex",
                "providerHandleChain": [{"handle": {"threadId": "cx-idle-tab-1"}}],
                "lease": {"claimStatus": "live", "lastRenewedAt": heartbeat_ms, "ownerProcess": {"pid": 6103}},
                "lastTurn": {"state": "settled", "at": old_turn_ms},
                "updatedAt": heartbeat_ms,
            },
        ),
        (
            "worker-completed-1",
            {
                "provider": "codex",
                "providerHandleChain": [{"handle": {"threadId": "cx-worker-done-1"}}],
                "lease": {"claimStatus": "live", "lastRenewedAt": heartbeat_ms, "ownerProcess": {"pid": 6104}},
                "lastTurn": {"state": "settled", "at": now_ms - 120_000},
                "updatedAt": heartbeat_ms,
            },
        ),
    ]
    journal_rows = [
        (
            "worker-completed-1", "turn", "completed", 3, float(now_ms - 120_000),
            json.dumps({"body": {"startedAt": now_ms - 150_000, "completedAt": now_ms - 120_000}}),
            0, None, None, None, None, None,
        ),
    ]
    _create_14315_domain_db(orca_dir / "agent-session-domain.db", sessions=sessions, journal_rows=journal_rows)
    _create_orchestration_db(
        orca_dir / "orchestration.db",
        dispatches=[(
            "ctx-done-1", "run-1", "task-done", "orca_session_id:worker-completed-1",
            "orca_session_id:bot-group-member-1", "", "completed", 1,
            now_ms - 180_000, now_ms - 120_000, now_ms - 120_000, "", "",
        )],
        worker_dispatches=[("ctx-done-1", "completed", "done", "wt-1", json.dumps({"agent": "codex"}))],
        presences=[("ctx-done-1", "working")],  # stale presence must not revive completed worker
    )

    prefs = AgentPreferences(enabled=True, enabled_agents=("antigravity", "claude_code", "codex"))
    disc = OrcaDiscoveryCache(user_data_dir=orca_dir, min_refresh_cooldown_seconds=0.0)
    watcher = OrcaActivityWatcher(orca_discovery=disc)

    assert disc.poll_live_activities(now, alive_pids={6101, 6102, 6103, 6104}) == []
    polled = watcher.poll_orca_sessions(prefs, now, alive_pids={6101, 6102, 6103, 6104})
    assert [s for s in polled if s.phase == "waiting"] == []
    snap = merge_agent_signals([], polled, prefs, None, now)
    assert [s for s in visible_hud_sessions(snap, include_idle=False) if s.phase == "waiting"] == []


def test_orca_top_level_sleptAt_marks_lease_not_live(tmp_path: Path) -> None:
    now_ms = int(datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC).timestamp() * 1000)

    # Top-level sleptAt without reopenedAt -> not live
    _, live_slept, pid_slept, slept_ms = extract_lease_meta({
        "sleptAt": now_ms - 10_000,
        "lease": {"claimStatus": "live", "ownerProcess": {"pid": 7001}},
    })
    assert live_slept is False and pid_slept == 7001 and slept_ms == now_ms - 10_000

    # Top-level sleptAt > reopenedAt -> not live
    _, live_reslept, _, _ = extract_lease_meta({
        "reopenedAt": now_ms - 20_000,
        "sleptAt": now_ms - 5_000,
        "lease": {"claimStatus": "live"},
    })
    assert live_reslept is False

    # Top-level reopenedAt >= sleptAt (both equal and strictly newer) -> remains live
    _, live_reopened_eq, _, _ = extract_lease_meta({
        "sleptAt": now_ms - 10_000,
        "reopenedAt": now_ms - 10_000,
        "lease": {"claimStatus": "live"},
    })
    _, live_reopened_gt, _, _ = extract_lease_meta({
        "sleptAt": now_ms - 20_000,
        "reopenedAt": now_ms - 5_000,
        "lease": {"claimStatus": "live"},
    })
    assert live_reopened_eq is True and live_reopened_gt is True

    # Legacy fixture fallback: lease.sleptAt when top-level sleptAt is absent
    _, live_legacy_slept, _, legacy_slept_ms = extract_lease_meta({
        "lease": {"claimStatus": "live", "sleptAt": now_ms - 8_000},
    })
    assert live_legacy_slept is False and legacy_slept_ms == now_ms - 8_000

    # Verify end-to-end via OrcaDiscoveryCache.refresh_index()
    orca_dir = tmp_path / "orca_slept"
    _create_14315_domain_db(
        orca_dir / "agent-session-domain.db",
        sessions=[
            ("s-slept", {"provider": "codex", "sleptAt": now_ms - 5_000, "reopenedAt": now_ms - 20_000, "lease": {"claimStatus": "live"}}),
            ("s-reopened", {"provider": "codex", "sleptAt": now_ms - 20_000, "reopenedAt": now_ms - 5_000, "lease": {"claimStatus": "live"}}),
            ("s-legacy", {"provider": "codex", "lease": {"claimStatus": "live", "sleptAt": now_ms - 5_000}}),
        ],
    )
    _, idx = OrcaDiscoveryCache(user_data_dir=orca_dir).refresh_index()
    assert idx.sessions_by_id["s-slept"].lease_live is False
    assert idx.sessions_by_id["s-reopened"].lease_live is True
    assert idx.sessions_by_id["s-legacy"].lease_live is False


def test_orca_coordinator_waiting_subagents_preserved_and_exits_after_grace(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    t0_ms = int(t0.timestamp() * 1000)
    coord_last_turn_ms = t0_ms - 120_000
    heartbeat_ms = t0_ms - 300
    prefs = AgentPreferences(enabled=True, enabled_agents=("antigravity", "codex"))

    # Path A: orchestration.db active worker + 30s grace after completion
    orca_a = tmp_path / "orca_coord_a"
    _create_14315_domain_db(
        orca_a / "agent-session-domain.db",
        sessions=[
            (
                "coord-a",
                {
                    "provider": "antigravity",
                    "providerHandleChain": [{"handle": {"nativeId": "conv-coord-a"}}],
                    "lease": {"claimStatus": "live", "lastRenewedAt": heartbeat_ms, "ownerProcess": {"pid": 7101}},
                    "lastTurn": {"state": "settled", "at": coord_last_turn_ms},
                    "updatedAt": heartbeat_ms,
                },
            ),
            (
                "worker-a",
                {
                    "provider": "codex",
                    "providerHandleChain": [{"handle": {"nativeId": "conv-worker-a"}}],
                    "lease": {"claimStatus": "live", "ownerProcess": {"pid": 7102}},
                    "lastTurn": {"state": "open", "at": t0_ms - 4_000},
                    "updatedAt": t0_ms - 1_000,
                },
            ),
        ],
    )
    orch_db = orca_a / "orchestration.db"
    _create_orchestration_db(
        orch_db,
        dispatches=[(
            "ctx-a", "run-a", "task-a", "orca_session_id:worker-a", "orca_session_id:coord-a",
            "", "running", 1, t0_ms - 10_000, None, t0_ms - 1_000, "", "",
        )],
        worker_dispatches=[("ctx-a", "running", "coding", "wt-a", json.dumps({"agent": "codex", "name": "W-A"}))],
        presences=[("ctx-a", "working")],
    )
    disc_a = OrcaDiscoveryCache(user_data_dir=orca_a, min_refresh_cooldown_seconds=0.0)
    watcher_a = OrcaActivityWatcher(orca_discovery=disc_a)

    res_active = {s.orca_session_id: s for s in watcher_a.poll_orca_sessions(prefs, t0, alive_pids={7101, 7102})}
    assert res_active["coord-a"].phase == "waiting"
    assert res_active["coord-a"].detail == "等待子任务"
    assert res_active["coord-a"].updated_at == timestamp_from_raw(coord_last_turn_ms)
    assert res_active["worker-a"].phase == "running" and res_active["worker-a"].is_subagent is True

    # Complete worker-a; coordinator stays within 30s grace, exits cleanly after >30s without degrading to "等待输入"
    comp_ms = t0_ms + 1_000
    conn = sqlite3.connect(orch_db)
    conn.execute("UPDATE dispatch_contexts SET status='completed', completed_at=? WHERE id='ctx-a'", (comp_ms,))
    conn.execute("UPDATE worker_dispatches SET state='completed' WHERE dispatch_id='ctx-a'")
    conn.commit()
    conn.close()
    conn_d = sqlite3.connect(orca_a / "agent-session-domain.db")
    conn_d.execute(
        "UPDATE agent_session_records SET record_json=? WHERE session_id='worker-a'",
        (json.dumps({
            "provider": "codex",
            "providerHandleChain": [{"handle": {"nativeId": "conv-worker-a"}}],
            "lease": {"claimStatus": "live", "lastRenewedAt": comp_ms + 500, "ownerProcess": {"pid": 7102}},
            "lastTurn": {"state": "settled", "at": comp_ms},
            "updatedAt": comp_ms + 500,
        }),),
    )
    conn_d.commit()
    conn_d.close()

    res_grace = {s.orca_session_id: s for s in watcher_a.poll_orca_sessions(prefs, t0 + timedelta(seconds=20), alive_pids={7101, 7102})}
    assert "coord-a" in res_grace and res_grace["coord-a"].phase == "waiting" and res_grace["coord-a"].detail == "等待子任务"

    res_after = watcher_a.poll_orca_sessions(prefs, t0 + timedelta(seconds=35), alive_pids={7101, 7102})
    assert all(s.orca_session_id != "coord-a" for s in res_after)
    assert all(s.detail != "等待输入" for s in res_after)

    # Path B: embedded subagent WITHOUT orchestration.db
    orca_b = tmp_path / "orca_coord_b"
    _create_14315_domain_db(
        orca_b / "agent-session-domain.db",
        sessions=[
            (
                "coord-b",
                {
                    "provider": "antigravity",
                    "providerHandleChain": [{"handle": {"nativeId": "conv-coord-b"}}],
                    "lease": {"claimStatus": "live", "lastRenewedAt": heartbeat_ms, "ownerProcess": {"pid": 7201}},
                    "lastTurn": {"state": "settled", "at": coord_last_turn_ms},
                    "updatedAt": heartbeat_ms,
                },
            ),
            (
                "emb-sub-b",
                {
                    "provider": "antigravity",
                    "providerHandleChain": [{"handle": {"nativeId": "conv-emb-sub-b"}}],
                    "lease": {"claimStatus": "live", "ownerProcess": {"pid": 7202}},
                    "lastTurn": {"state": "open", "at": t0_ms - 3_000},
                    "updatedAt": t0_ms - 1_000,
                },
            ),
        ],
        journal_rows=[(
            "emb-sub-b", "tool-call", "running", 2, None,
            json.dumps({"body": {"name": "Read", "startedAt": t0_ms - 2_000}}),
            0, None, "ResearchSub", "coord-b", None, None,
        )],
    )
    disc_b = OrcaDiscoveryCache(user_data_dir=orca_b, min_refresh_cooldown_seconds=0.0)
    watcher_b = OrcaActivityWatcher(orca_discovery=disc_b)

    res_b = {s.orca_session_id: s for s in watcher_b.poll_orca_sessions(prefs, t0, alive_pids={7201, 7202})}
    assert res_b["coord-b"].phase == "waiting"
    assert res_b["coord-b"].detail == "等待子任务"
    assert res_b["coord-b"].updated_at == timestamp_from_raw(coord_last_turn_ms)
    assert res_b["emb-sub-b"].phase == "running" and res_b["emb-sub-b"].parent_orca_session_id == "coord-b"

    # Once embedded subagent finishes (>15s ago), coordinator exits cleanly with zero "等待输入"
    conn_b = sqlite3.connect(orca_b / "agent-session-domain.db")
    conn_b.execute(
        "UPDATE agent_session_records SET record_json=? WHERE session_id='emb-sub-b'",
        (json.dumps({
            "provider": "antigravity",
            "providerHandleChain": [{"handle": {"nativeId": "conv-emb-sub-b"}}],
            "lease": {"claimStatus": "live", "lastRenewedAt": t0_ms + 25_000, "ownerProcess": {"pid": 7202}},
            "lastTurn": {"state": "settled", "at": t0_ms + 2_000},
            "updatedAt": t0_ms + 25_000,
        }),),
    )
    conn_b.execute("UPDATE journal_items SET lifecycle_state='completed' WHERE session_id='emb-sub-b'")
    conn_b.commit()
    conn_b.close()
    res_b_done = watcher_b.poll_orca_sessions(prefs, t0 + timedelta(seconds=25), alive_pids={7201, 7202})
    assert res_b_done == []


def test_orca_real_approval_and_question_still_emit_waiting_approval(tmp_path: Path) -> None:
    orca_dir = tmp_path / "orca_approvals"
    t0 = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    t0_ms = int(t0.timestamp() * 1000)
    db_path = orca_dir / "agent-session-domain.db"

    _create_14315_domain_db(
        db_path,
        sessions=[
            (
                "s-approve",
                {
                    "provider": "claude",
                    "lease": {"claimStatus": "live", "ownerProcess": {"pid": 7301}},
                    "lastTurn": {"state": "settled", "at": t0_ms - 10_000},
                    "updatedAt": t0_ms - 1_000,
                },
            ),
            (
                "s-question",
                {
                    "provider": "antigravity",
                    "lease": {"claimStatus": "live", "ownerProcess": {"pid": 7302}},
                    "lastTurn": {"state": "settled", "at": t0_ms - 10_000},
                    "updatedAt": t0_ms - 1_000,
                },
            ),
        ],
        journal_rows=[
            (
                "s-approve", "approval", "pending", 4, None,
                json.dumps({"body": {"name": "Bash", "startedAt": t0_ms - 3_000}}),
                0, None, None, None, None, None,
            ),
            (
                "s-question", "question", "open", 5, None,
                json.dumps({"body": {"startedAt": t0_ms - 2_000}}),
                0, None, None, None, None, None,
            ),
        ],
    )
    cache = OrcaDiscoveryCache(user_data_dir=orca_dir, min_refresh_cooldown_seconds=0.0)
    acts = {a.orca_session_id: a for a in cache.poll_live_activities(t0, alive_pids={7301, 7302})}
    assert acts["s-approve"].phase == "waiting_approval" and "Bash" in acts["s-approve"].detail
    assert acts["s-question"].phase == "waiting_approval" and acts["s-question"].detail == "等待回答问题"

    # Once both items are resolved, both sessions exit immediately (neither waiting_approval nor waiting)
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE journal_items SET lifecycle_state='resolved'")
    conn.commit()
    conn.close()
    acts_resolved = cache.poll_live_activities(t0 + timedelta(seconds=2), alive_pids={7301, 7302})
    assert acts_resolved == []


def test_detector_quiet_orca_agy_acp_emits_zero_waiting_after_cpu_spike() -> None:
    t0 = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences(enabled=True, enabled_agents=("antigravity",))
    tracker = ProcessActivityTracker()

    orca_host = ProcessSample(400, 1, 0.2, "orca.exe", "orca.exe")
    agy_busy = ProcessSample(401, 400, 14.0, "agy.exe", "agy.exe acp --stdio")
    agy_quiet = ProcessSample(401, 400, 0.0, "agy.exe", "agy.exe acp --stdio")

    tracker.evaluate([orca_host, agy_busy], prefs, t0)
    run_sessions, _ = tracker.evaluate([orca_host, agy_busy], prefs, t0 + timedelta(seconds=2))
    assert len(run_sessions) == 1 and run_sessions[0].phase == "running" and run_sessions[0].host_app == "orca"
    snap_run = merge_agent_signals([], run_sessions, prefs, None, t0 + timedelta(seconds=2))
    assert len(snap_run.sessions) == 1 and snap_run.sessions[0].phase == "running"

    # Drop CPU back to 0% across EMA smoothing after >=8s active run
    tracker.evaluate([orca_host, agy_busy], prefs, t0 + timedelta(seconds=9))
    tracker.evaluate([orca_host, agy_quiet], prefs, t0 + timedelta(seconds=10))
    tracker.evaluate([orca_host, agy_quiet], prefs, t0 + timedelta(seconds=11))
    quiet_sessions, _ = tracker.evaluate([orca_host, agy_quiet], prefs, t0 + timedelta(seconds=12))
    assert quiet_sessions == []

    # Fusion layer produces transient 8s completed (never waiting), then exits cleanly after >8s
    snap_comp = merge_agent_signals([], quiet_sessions, prefs, snap_run, t0 + timedelta(seconds=12))
    assert len(snap_comp.sessions) == 1 and snap_comp.sessions[0].phase == "completed"
    assert all(s.phase != "waiting" for s in snap_comp.sessions)

    snap_gone = merge_agent_signals([], quiet_sessions, prefs, snap_comp, t0 + timedelta(seconds=21))
    assert snap_gone.sessions == ()


def test_hook_completed_alive_pid_expires_after_12s_without_downgrading_to_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import token_plan_monitor.agent.hooks as hooks_mod

    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)
    t0 = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    data_dir = tmp_path / "hook_expiry"
    sdir = agent_state_dir(data_dir)

    # 1. Alive PID + completed: visible within 12s, expires & unlinks at >12s without downgrading to waiting
    comp_file = write_hook_event(
        data_dir, agent_id="claude_code", phase="completed", session_id="hk-done-1",
        detail="回合已完成", pid=9100, now=t0,
    )
    assert comp_file is not None and comp_file.exists()
    at_10 = read_hook_sessions(sdir, alive_pids={9100}, now=t0 + timedelta(seconds=10))
    assert len(at_10) == 1 and at_10[0].phase == "completed"
    at_13 = read_hook_sessions(sdir, alive_pids={9100}, now=t0 + timedelta(seconds=13))
    assert at_13 == [] and not comp_file.exists()

    in_mem_10 = _filter_live_hook_sessions(at_10, t0 + timedelta(seconds=10), alive_pids={9100})
    assert len(in_mem_10) == 1 and in_mem_10[0].phase == "completed"
    in_mem_13 = _filter_live_hook_sessions(at_10, t0 + timedelta(seconds=13), alive_pids={9100})
    assert in_mem_13 == []

    # 2. Explicit phase="waiting": preserved for 300s while PID alive, immediately unlinked on dead PID or >300s
    wait_file = write_hook_event(
        data_dir, agent_id="claude_code", phase="waiting", session_id="hk-wait-1",
        detail="等待输入", pid=9100, now=t0,
    )
    assert wait_file is not None and wait_file.exists()
    at_120 = read_hook_sessions(sdir, alive_pids={9100}, now=t0 + timedelta(seconds=120))
    assert len(at_120) == 1 and at_120[0].phase == "waiting" and at_120[0].detail == "等待输入"
    in_mem_wait = _filter_live_hook_sessions(at_120, t0 + timedelta(seconds=290), alive_pids={9100})
    assert len(in_mem_wait) == 1 and in_mem_wait[0].phase == "waiting"
    in_mem_wait_dead = _filter_live_hook_sessions(at_120, t0 + timedelta(seconds=130), alive_pids=set())
    assert in_mem_wait_dead == []
    at_dead = read_hook_sessions(
        sdir, alive_pids=set(), now=t0 + timedelta(seconds=130), alive_pids_sampled_at=t0 + timedelta(seconds=130),
    )
    assert at_dead == [] and not wait_file.exists()

    wait_file2 = write_hook_event(
        data_dir, agent_id="claude_code", phase="waiting", session_id="hk-wait-2",
        detail="", pid=9100, now=t0,
    )
    assert wait_file2 is not None
    at_301 = read_hook_sessions(sdir, alive_pids={9100}, now=t0 + timedelta(seconds=301))
    assert at_301 == [] and not wait_file2.exists()


def test_grouping_generic_waiting_fallback_label_is_neutral() -> None:
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    for generic_detail in ("", "等待中", "待机中", "进程待机", "等待中 · 待机中"):
        sess = AgentSession("codex", "Codex", "waiting", "hook", "k-gen", generic_detail, None, now)
        assert session_status_text(sess) == "等待中"

    explicit_input = AgentSession("codex", "Codex", "waiting", "hook", "k-in", "等待输入", None, now)
    assert session_status_text(explicit_input) == "等待输入"

    sub_wait = AgentSession("codex", "Codex", "waiting", "orca_session", "k-sub", "", None, now)
    assert session_status_text(sub_wait, waiting_for_subagents=True) == "等待子任务"

    explicit_sub = AgentSession("codex", "Codex", "waiting", "orca_session", "k-sub2", "等待子任务", None, now)
    assert session_status_text(explicit_sub) == "等待子任务"

    custom_wait = AgentSession("codex", "Codex", "waiting", "hook", "k-cust", "排队中", None, now)
    assert session_status_text(custom_wait) == "等待中 · 排队中"

