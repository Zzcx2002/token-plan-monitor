"""Tests for Wave 4C: Cursor detection, hook state safety, id_matches/clock-skew, and provider edge fixes."""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from token_plan_monitor.agent.detector import ProcessActivityTracker, match_process
from token_plan_monitor.agent.grouping import group_agent_sessions, visible_hud_sessions
from token_plan_monitor.agent.hooks import (
    HOOK_SCHEMA_VERSION,
    MAX_STATE_FILE_BYTES,
    agent_state_dir,
    read_hook_sessions,
    write_hook_event,
)
from token_plan_monitor.agent.log_watcher import AgentLogWatcher
from token_plan_monitor.agent.models import (
    AGENT_CATALOG_BY_ID,
    AgentActivitySnapshot,
    AgentPreferences,
    AgentSession,
)
from token_plan_monitor.agent.notifications import evaluate_agent_notifications, id_matches
from token_plan_monitor.core.plan_account_sync import mark_due_slots_for_wake
from token_plan_monitor.core.plan_monitor_helper import AccountSlot
from token_plan_monitor.core.process_utils import ProcessSample
from token_plan_monitor.providers.antigravity_parser import _is_third_party_group


def _cursor_prefs() -> AgentPreferences:
    return AgentPreferences(enabled=True, enabled_agents=("cursor",))


# 1. Cursor IDE Detection ------------------------------------------------------


def test_cursor_extension_host_and_plugin_helper_detected_while_gpu_renderer_excluded():
    enabled = [AGENT_CATALOG_BY_ID["cursor"]]

    ext_host = ProcessSample(
        101, 100, 6.0, "Cursor.exe", r"C:\Users\dev\AppData\Local\Programs\cursor\Cursor.exe --type=extensionHost"
    )
    plugin_helper = ProcessSample(
        102, 100, 6.0, "Cursor Helper (Plugin)", "/Applications/Cursor.app/Contents/Frameworks/Cursor Helper (Plugin).app/Contents/MacOS/Cursor Helper (Plugin)"
    )
    node_worker = ProcessSample(
        103, 100, 5.5, "node.exe", r"C:\Program Files\nodejs\node.exe C:\Users\dev\Programs\cursor\resources\app\out\bootstrap-fork.js --type=extensionHost"
    )
    gpu = ProcessSample(104, 100, 25.0, "Cursor.exe", "Cursor.exe --type=gpu-process")
    renderer = ProcessSample(105, 100, 25.0, "Cursor.exe", "Cursor.exe --type=renderer")
    crashpad = ProcessSample(106, 100, 25.0, "Cursor.exe", "Cursor.exe --type=crashpad-handler")
    net_util = ProcessSample(
        107, 100, 25.0, "Cursor.exe", "Cursor.exe --type=utility --utility-sub-type=network.mojom.NetworkService"
    )
    renderer_helper = ProcessSample(108, 100, 25.0, "Cursor Helper (Renderer)", "Cursor Helper (Renderer)")

    for proc in (ext_host, plugin_helper, node_worker):
        matched = match_process(proc, enabled, ())
        assert matched is not None
        assert matched[0] == "cursor"
        assert matched[2] == 4.0

    for excluded in (gpu, renderer, crashpad, net_util, renderer_helper):
        assert match_process(excluded, enabled, ()) is None

    tracker = ProcessActivityTracker()
    prefs = _cursor_prefs()
    now = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    main_idle = ProcessSample(100, 1, 2.0, "Cursor.exe", "Cursor.exe")
    samples = [main_idle, ext_host, gpu, renderer]

    s1, _ = tracker.evaluate(samples, prefs, now)
    assert s1 == []
    s2, _ = tracker.evaluate(samples, prefs, now + timedelta(seconds=2))
    assert len(s2) == 1
    assert s2[0].agent_id == "cursor"
    assert s2[0].phase == "running"


# 2. Hook State Safety ---------------------------------------------------------


def test_write_hook_event_rejects_whitespace_agent_id_and_uses_advisory_lock(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="agent_id"):
        write_hook_event(tmp_path, agent_id="   ", phase="running")

    lock_calls: list[str] = []
    from token_plan_monitor.agent import hooks as hooks_mod

    orig_lock = hooks_mod.advisory_lock

    def _spy_lock(path, **kwargs):
        lock_calls.append(path.name)
        return orig_lock(path, **kwargs)

    monkeypatch.setattr(hooks_mod, "advisory_lock", _spy_lock)
    t0 = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    target = write_hook_event(tmp_path, agent_id="claude_code", phase="running", session_id="s1", now=t0)
    assert target is not None
    assert lock_calls == ["hook-claude_code.lock"]


def test_read_hook_sessions_unlinks_oversized_and_whitespace_agent_id_files(tmp_path):
    state_dir = agent_state_dir(tmp_path)
    state_dir.mkdir(parents=True, exist_ok=True)

    oversized = state_dir / "oversized.json"
    oversized.write_text("x" * (MAX_STATE_FILE_BYTES + 64), encoding="utf-8")

    ws_agent = state_dir / "ws_agent.json"
    now = datetime(2026, 12, 14, 10, 5, 0, tzinfo=UTC)
    ws_agent.write_text(
        json.dumps({
            "schema_version": HOOK_SCHEMA_VERSION,
            "agent_id": "   ",
            "session_id": "s1",
            "phase": "running",
            "updated_at": now.isoformat(),
        }),
        encoding="utf-8",
    )

    old_ts = (now - timedelta(seconds=120)).timestamp()
    os.utime(oversized, (old_ts, old_ts))
    os.utime(ws_agent, (old_ts, old_ts))

    assert read_hook_sessions(state_dir, None, now) == []
    assert not oversized.exists()
    assert not ws_agent.exists()


# 3. Unified id_matches & Clock-Skew Resilience --------------------------------


def test_id_matches_delimiter_and_uuid_boundaries():
    assert id_matches("session-1", "session-1")
    assert id_matches("session-1", "session-1-sub")
    assert not id_matches("session-1", "session-12")
    assert id_matches("abcdef12", "abcdef12-3456-7890-abcd")
    assert not id_matches("abcdef12", "abcdef12xyz")


def test_grouping_and_log_watcher_do_not_cross_match_non_uuid_prefixes():
    now = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    main = AgentSession("codex", "Codex", "idle", "session_log", "log:codex:session-1", "等待中", None, now)
    sub = AgentSession(
        "codex",
        "Codex",
        "running",
        "session_log",
        "log:codex:sub:x",
        "执行中",
        None,
        now,
        is_subagent=True,
        parent_session_id="session-12",
        subagent_id="sub-x",
    )
    snap = AgentActivitySnapshot(sessions=(main, sub), observed_at=now)
    groups = group_agent_sessions(snap, include_idle=True)
    assert len(groups) == 2
    assert any(g.parent is main and g.subagents == () for g in groups)
    assert any(g.parent is None and g.subagents == (sub,) for g in groups)

    visible = visible_hud_sessions(snap)
    assert main not in visible
    assert AgentLogWatcher._has_active_subagent_for([sub], "codex", "session-1") is False


def test_notifications_clamp_small_backward_clock_skew():
    t0 = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences(enabled=True, notify_cooldown_seconds=60, notify_on_complete=True)
    prev = AgentActivitySnapshot(
        sessions=(AgentSession("codex", "Codex", "running", "session_log", "log:codex:s1", "执行中", None, t0),),
        observed_at=t0,
    )
    curr = AgentActivitySnapshot(
        sessions=(AgentSession("codex", "Codex", "completed", "session_log", "log:codex:s1", "已完成", None, t0),),
        observed_at=t0,
    )

    # Small backward skew (3s NTP jitter behind cooldown timestamp) must clamp and suppress duplicate
    events, next_cd = evaluate_agent_notifications(
        prev,
        curr,
        prefs,
        cooldowns={("codex", "s1", "agent_completed"): t0 + timedelta(seconds=3)},
        now=t0,
    )
    assert events == []
    assert next_cd[("codex", "s1", "agent_completed")] == t0

    # Large future corruption (>5 min ahead) is dropped
    events2, next_cd2 = evaluate_agent_notifications(
        prev,
        curr,
        prefs,
        cooldowns={("codex", "s1", "agent_completed"): t0 + timedelta(minutes=15)},
        now=t0,
    )
    assert len(events2) == 1
    assert next_cd2[("codex", "s1", "agent_completed")] == t0


# 4. Antigravity Parser & Wake Refresh -----------------------------------------


def test_antigravity_is_third_party_group_uses_word_bounded_o_series():
    assert _is_third_party_group({"displayName": "OpenAI o3"}, []) is True
    assert _is_third_party_group({"displayName": "o4-mini"}, []) is True
    assert _is_third_party_group({"displayName": "Gemini 2.5 Pro3"}, []) is False
    assert _is_third_party_group({"displayName": "quota_04"}, []) is False


def test_mark_due_slots_for_wake_respects_transient_backoff_and_blocks_auth():
    now = datetime(2026, 12, 14, 10, 5, 0, tzinfo=UTC)

    def _slot(*, transient: int = 0, auth: int = 0, last_at: datetime | None = None) -> AccountSlot:
        return AccountSlot(
            account=None,  # type: ignore[arg-type]
            credentials=None,
            configured=True,
            source=None,
            items=[],
            history=(),
            unassigned_history=0,
            slot_revision=1,
            last_attempt_at=last_at,
            consecutive_transient_failures=transient,
            consecutive_auth_failures=auth,
        )

    due_ok = _slot(last_at=now - timedelta(seconds=301))
    blocked_transient = _slot(transient=2, last_at=now - timedelta(hours=1))
    auth_failed = _slot(auth=1, last_at=now - timedelta(hours=5))

    woke = mark_due_slots_for_wake(
        {"due_ok": due_ok, "t_wait": blocked_transient, "auth": auth_failed},
        now=now,
        interval_seconds=300.0,
    )
    assert woke is True
    assert due_ok.pending is True
    assert blocked_transient.pending is False
    assert auth_failed.pending is False


def test_r1_process_completion_preserves_process_active_source_and_monitor_passes_markers(tmp_path):
    from token_plan_monitor.agent.activity import merge_agent_signals
    from token_plan_monitor.agent.models import AgentPreferences, AgentSession
    from token_plan_monitor.agent.monitor import AgentActivityMonitor

    t0 = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    running_proc = AgentSession(
        agent_id="claude_code",
        label="Claude Code",
        session_key="claude_code:pid:100",
        phase="running",
        detail="working",
        pid=100,
        source="process_active",
        started_at=t0,
        updated_at=t0,
    )
    prefs = AgentPreferences(enabled=True)
    snap1 = merge_agent_signals(
        [],
        [running_proc],
        prefs,
        None,
        t0,
    )
    assert snap1.sessions[0].source == "process_active"

    idle_proc = AgentSession(
        agent_id="claude_code",
        label="Claude Code",
        session_key="claude_code:pid:100",
        phase="idle",
        detail="idle",
        pid=100,
        source="process",
        updated_at=t0 + timedelta(seconds=10),
    )
    snap2 = merge_agent_signals(
        [],
        [idle_proc],
        prefs,
        snap1,
        t0 + timedelta(seconds=10),
    )
    assert snap2.sessions[0].phase == "completed"
    assert snap2.sessions[0].source == "process_active"

    # Dwell preserves prev.source
    snap3 = merge_agent_signals(
        [],
        [idle_proc],
        prefs,
        snap2,
        t0 + timedelta(seconds=15),
    )
    assert snap3.sessions[0].phase == "completed"
    assert snap3.sessions[0].source == "process_active"

    # AgentActivityMonitor forwards cmdline_markers to sample_processes
    from token_plan_monitor.agent import monitor as agent_monitor_mod

    seen_kwargs: list[dict] = []
    orig_sampler = agent_monitor_mod.sample_processes

    def _spy_sampler(**kw):
        seen_kwargs.append(kw)
        return []

    agent_monitor_mod.sample_processes = _spy_sampler
    try:
        mon = AgentActivityMonitor(
            storage=None,
            state_dir=tmp_path,
            clock=lambda: t0,
        )
        mon._prefs = prefs
        mon.poll_once()
        assert len(seen_kwargs) == 1
        assert "cmdline_markers" in seen_kwargs[0]
        assert seen_kwargs[0]["cmdline_markers"] is not None
    finally:
        agent_monitor_mod.sample_processes = orig_sampler
