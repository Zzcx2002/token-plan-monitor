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
from token_plan_monitor.core.orca_sqlite import sqlite_cache_key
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
    assert acts["orca-coord-1"].phase == "waiting"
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
                "lastTurn": {"state": "settled", "at": now_ms - 30_000},
                "updatedAt": now_ms - 30_000,
            },
        ))
    _create_14315_domain_db(orca_dir / "agent-session-domain.db", sessions=sessions)
    cache = OrcaDiscoveryCache(user_data_dir=orca_dir)
    acts = cache.poll_live_activities(now)
    assert len(acts) == 75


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

    cache = OrcaOrchestrationCache(user_data_dir=orca_dir)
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

    # --- Boundary 2: Orca live+settled 600s window; released / sleptAt / dead PID exit immediately ---
    orca_dir = tmp_path / "orca_b2"
    _create_14315_domain_db(
        orca_dir / "agent-session-domain.db",
        sessions=[
            ("o-ok", {"provider": "codex", "lease": {"claimStatus": "live", "ownerProcess": {"pid": 5001}}, "lastTurn": {"state": "settled", "at": t0_ms - 500_000}, "updatedAt": t0_ms - 500_000}),
            ("o-old", {"provider": "codex", "lease": {"claimStatus": "live", "ownerProcess": {"pid": 5001}}, "lastTurn": {"state": "settled", "at": t0_ms - 650_000}, "updatedAt": t0_ms - 650_000}),
            ("o-slept", {"provider": "codex", "lease": {"claimStatus": "live", "ownerProcess": {"pid": 5001}, "sleptAt": t0_ms - 1_000}, "lastTurn": {"state": "settled", "at": t0_ms - 5_000}, "updatedAt": t0_ms - 5_000}),
            ("o-rel", {"provider": "codex", "lease": {"claimStatus": "released", "ownerProcess": {"pid": 5001}}, "lastTurn": {"state": "settled", "at": t0_ms - 5_000}, "updatedAt": t0_ms - 5_000}),
            ("o-dead", {"provider": "codex", "lease": {"claimStatus": "live", "ownerProcess": {"pid": 9999}}, "lastTurn": {"state": "settled", "at": t0_ms - 5_000}, "updatedAt": t0_ms - 5_000}),
        ],
    )
    od_cache = OrcaDiscoveryCache(user_data_dir=orca_dir)
    acts_b2 = {a.orca_session_id: a for a in od_cache.poll_live_activities(t0, alive_pids={5001})}
    assert set(acts_b2.keys()) == {"o-ok"}
    assert acts_b2["o-ok"].phase == "waiting"

    # --- Boundary 3: Hook alive PID: completed >12s stays on disk -> waiting up to 300s; dead PID / >300s unlinks ---
    import token_plan_monitor.agent.hooks as hooks_mod
    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)
    data_dir = tmp_path / "hook_data"
    state_file = write_hook_event(data_dir, agent_id="claude_code", phase="completed", session_id="h-wait-1", detail="回合已完成", pid=8080, now=t0)
    assert state_file is not None and state_file.exists()
    sdir = agent_state_dir(data_dir)
    # At +20s (>12s, <=300s) with PID 8080 alive: NOT unlinked, downgraded to waiting
    at_20 = read_hook_sessions(sdir, alive_pids={8080}, now=t0 + timedelta(seconds=20))
    assert len(at_20) == 1 and at_20[0].phase == "waiting" and at_20[0].detail == "等待输入"
    assert state_file.exists()
    # Monitor in-memory cache filter also downgrades completed -> waiting when PID alive
    in_mem = _filter_live_hook_sessions(
        [AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:h-wait-1", "回合已完成", None, t0, pid=8080)],
        t0 + timedelta(seconds=20),
        alive_pids={8080},
    )
    assert len(in_mem) == 1 and in_mem[0].phase == "waiting"
    # At +25s when PID 8080 dies -> immediately unlinked
    at_dead = read_hook_sessions(sdir, alive_pids=set(), now=t0 + timedelta(seconds=25), alive_pids_sampled_at=t0 + timedelta(seconds=25))
    assert at_dead == [] and not state_file.exists()
    # Re-create and verify expiry past 300s
    state_file2 = write_hook_event(data_dir, agent_id="claude_code", phase="completed", session_id="h-wait-2", detail="回合已完成", pid=8080, now=t0)
    assert state_file2 is not None
    at_301 = read_hook_sessions(sdir, alive_pids={8080}, now=t0 + timedelta(seconds=HOOK_STANDBY_WAITING_TTL_SECONDS + 1))
    assert at_301 == [] and not state_file2.exists()
    assert HOOK_COMPLETED_TTL_SECONDS == 12.0 and HOOK_STANDBY_WAITING_TTL_SECONDS == 300.0

    # --- Boundary 4: detector.py 300s process waiting fallback + deduplication by hook/log ---
    tracker = ProcessActivityTracker()
    codex_busy = ProcessSample(301, 1, 10.0, "codex.exe", "codex.exe")
    codex_idle = ProcessSample(301, 1, 0.0, "codex.exe", "codex.exe")
    tracker.evaluate([codex_busy], prefs, t0)
    s_run, _ = tracker.evaluate([codex_busy], prefs, t0 + timedelta(seconds=2))
    assert len(s_run) == 1 and s_run[0].phase == "running"
    # Drop CPU below threshold across EMA smoothing -> becomes waiting within 300s
    tracker.evaluate([codex_idle], prefs, t0 + timedelta(seconds=6))
    tracker.evaluate([codex_idle], prefs, t0 + timedelta(seconds=10))
    s_wait, _ = tracker.evaluate([codex_idle], prefs, t0 + timedelta(seconds=15))
    assert len(s_wait) == 1 and s_wait[0].phase == "waiting"
    # Deduplicated when authoritative hook exists for same agent/pid
    auth_hook = AgentSession("codex", "Codex", "waiting", "hook", "hook:codex:auth1", "等待输入", None, t0 + timedelta(seconds=15), pid=301)
    deduped = merge_agent_signals([auth_hook], s_wait, prefs, None, t0 + timedelta(seconds=15))
    assert len(deduped.sessions) == 1 and deduped.sessions[0].source == "hook"
    # Exits past 300s
    s_gone, _ = tracker.evaluate([codex_idle], prefs, t0 + timedelta(seconds=310))
    assert s_gone == []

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
