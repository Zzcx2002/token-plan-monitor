from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from token_plan_monitor.agent.activity import (
    DEFAULT_ENABLED_AGENTS,
    AgentActivitySnapshot,
    AgentPreferences,
    AgentSession,
    evaluate_agent_notifications,
    merge_agent_signals,
    parse_custom_patterns,
)
from token_plan_monitor.core.storage import Storage


def _dt(seconds: int = 0) -> datetime:
    return datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC) + timedelta(seconds=seconds)


def test_agent_preferences_defensive_round_trip(tmp_path):
    prefs = AgentPreferences(
        enabled=True,
        show_on_card=False,
        show_floating_island=True,
        island_show_idle=True,
        island_x=420,
        island_y=12,
        notify_on_complete=False,
        notify_on_approval=True,
        notify_cooldown_seconds=45,
        enabled_agents=("claude_code", "antigravity"),
        custom_agents=parse_custom_patterns("aider, goose"),
    )
    storage = Storage(tmp_path)
    storage.save_agent_preferences(prefs)
    assert storage.load_agent_preferences() == prefs

    # Corrupt individual fields fall back cleanly without raising.
    corrupt = AgentPreferences.from_dict({
        "enabled": "yes",
        "notify_cooldown_seconds": 9999,
        "enabled_agents": ["claude_code", "unknown_agent", 123],
        "island_x": True,
    })
    assert corrupt.enabled is True
    assert corrupt.notify_cooldown_seconds == 600
    assert corrupt.enabled_agents == ("claude_code",)
    assert corrupt.island_x is None
    assert AgentPreferences.from_dict("not-a-dict").enabled_agents == DEFAULT_ENABLED_AGENTS


def test_parse_custom_patterns_validates_and_dedupes():
    specs = parse_custom_patterns("aider, goose, aider, my-agent")
    assert [s.label for s in specs] == ["aider", "goose", "my-agent"]
    assert specs[0].agent_id == "custom:aider"
    with pytest.raises(ValueError):
        parse_custom_patterns("bad;command!")


def test_merge_agent_signals_prioritizes_hook_and_synthesizes_completion():
    prefs = AgentPreferences()
    t0 = _dt(0)
    hook_running = AgentSession(
        "claude_code", "Claude Code", "running", "hook", "hook:claude_code:1",
        "执行 Bash", t0, t0, pid=1001,
    )
    proc_idle = AgentSession(
        "claude_code", "Claude Code", "idle", "process", "proc:claude_code:1001",
        "进程待机", None, t0, pid=1001,
    )
    antigravity_proc = AgentSession(
        "antigravity", "Antigravity", "idle", "process", "proc:antigravity",
        "进程待机", None, t0, pid=2002,
    )
    snap1 = merge_agent_signals([hook_running], [proc_idle, antigravity_proc], prefs, None, t0)
    # Hook overrides matching PID and suppresses redundant idle row for claude_code.
    assert [s.agent_id for s in snap1.sessions] == ["claude_code", "antigravity"]
    assert snap1.sessions[0].source == "hook"
    assert snap1.sessions[0].phase == "running"
    assert snap1.tray_activity == "running"

    # Long-running process (>8s) dropping to idle produces a 8s completed dwell state.
    proc_active = AgentSession(
        "codex", "Codex", "running", "process_active", "proc:codex:3003",
        "进程活跃", _dt(0), _dt(0), pid=3003,
    )
    snap_active = merge_agent_signals([], [proc_active], prefs, None, _dt(0))
    proc_back_idle = AgentSession(
        "codex", "Codex", "idle", "process", "proc:codex:3003",
        "进程待机", None, _dt(12), pid=3003,
    )
    snap_done = merge_agent_signals([], [proc_back_idle], prefs, snap_active, _dt(12))
    assert snap_done.sessions[0].phase == "completed"

    # After 8s dwell window expires, it settles back to idle.
    snap_idle = merge_agent_signals([], [proc_back_idle], prefs, snap_done, _dt(21))
    assert snap_idle.sessions[0].phase == "idle"


def test_merge_agent_signals_grace_period_prevents_flicker():
    prefs = AgentPreferences()
    running = AgentSession(
        "claude_code", "Claude Code", "running", "hook", "hook:claude_code:1",
        "思考中", _dt(0), _dt(0), pid=1001,
    )
    snap1 = merge_agent_signals([running], [], prefs, None, _dt(0))
    # Vanished within 2.5s grace window -> held briefly.
    snap2 = merge_agent_signals([], [], prefs, snap1, _dt(1))
    assert len(snap2.sessions) == 1
    # Gone past grace window -> cleared.
    snap3 = merge_agent_signals([], [], prefs, snap2, _dt(5))
    assert snap3.sessions == ()


def test_evaluate_agent_notifications_respects_transitions_and_cooldown():
    prefs = AgentPreferences(notify_cooldown_seconds=30)
    prev = AgentActivitySnapshot(
        sessions=(AgentSession("codex", "Codex", "running", "hook", "k1", "", _dt(0), _dt(0)),),
        observed_at=_dt(0),
    )
    wait_snap = AgentActivitySnapshot(
        sessions=(AgentSession("codex", "Codex", "waiting_approval", "hook", "k1", "等待确认 · Bash", _dt(0), _dt(5)),),
        observed_at=_dt(5),
    )
    events, cooldowns = evaluate_agent_notifications(prev, wait_snap, prefs, {}, _dt(5))
    assert len(events) == 1
    assert events[0].category == "agent_waiting_approval"

    # Staying in waiting_approval does not re-notify.
    events2, cooldowns = evaluate_agent_notifications(wait_snap, wait_snap, prefs, cooldowns, _dt(10))
    assert events2 == []

    # Re-entering waiting_approval within 30s cooldown is suppressed.
    events3, cooldowns = evaluate_agent_notifications(prev, wait_snap, prefs, cooldowns, _dt(20))
    assert events3 == []

    # Past 30s cooldown notifies again.
    events4, _ = evaluate_agent_notifications(prev, wait_snap, prefs, cooldowns, _dt(40))
    assert len(events4) == 1


def test_agent_monitor_does_not_re_evaluate_cached_samples_between_process_polls(tmp_path):
    from token_plan_monitor.agent.detector import ProcessSample
    from token_plan_monitor.agent.monitor import AgentActivityMonitor

    storage = Storage(tmp_path)
    now = _dt(0)
    sample_calls = 0

    def sampler():
        nonlocal sample_calls
        sample_calls += 1
        return [ProcessSample(123, 1, 20.0, "claude", "claude")]

    mon = AgentActivityMonitor(
        storage,
        clock=lambda: now,
        process_sampler=sampler,
        state_dir=tmp_path / "agent-state",
    )
    # First poll: 1 hot sample -> not yet promoted, idle is hidden
    snap1 = mon.poll_once()
    assert sample_calls == 1
    assert snap1.sessions == ()

    # Poll 1s later (below PROCESS_IDLE_SECONDS=2.5s): must NOT re-evaluate cached sample to promote to running
    now = _dt(1)
    snap2 = mon.poll_once()
    assert sample_calls == 1
    assert snap2.sessions == ()

    # Poll 4s later: fresh hot sample promotes to running
    now = _dt(4)
    snap3 = mon.poll_once()
    assert sample_calls == 2
    assert len(snap3.sessions) == 1
    assert snap3.sessions[0].phase == "running"


def test_merge_agent_signals_prioritizes_hook_over_session_log_over_process(tmp_path):
    from token_plan_monitor.agent.log_watcher import AgentLogWatcher
    from token_plan_monitor.agent.monitor import AgentActivityMonitor

    prefs = AgentPreferences()
    t0 = _dt(0)
    hook_claude = AgentSession(
        "claude_code", "Claude Code", "waiting_approval", "hook", "hook:claude_code:s1",
        "等待确认 · Bash", t0, t0, pid=101,
    )
    log_claude = AgentSession(
        "claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1",
        "思考中", t0, t0,
    )
    log_codex = AgentSession(
        "codex", "Codex", "running", "session_log", "log:codex:r1",
        "执行 shell_command", t0, t0,
    )
    proc_codex = AgentSession(
        "codex", "Codex", "running", "process_active", "proc:codex:202",
        "进程活跃", t0, t0, pid=202,
    )
    proc_agy = AgentSession(
        "antigravity", "Antigravity", "running", "process_active", "proc:antigravity",
        "进程活跃", t0, t0, pid=303,
    )
    snap = merge_agent_signals(
        [hook_claude],
        [proc_codex, proc_agy],
        prefs,
        None,
        t0,
        log_sessions=[log_claude, log_codex],
    )
    by_id = {s.agent_id: s for s in snap.sessions}
    assert set(by_id) == {"claude_code", "codex", "antigravity"}
    assert by_id["claude_code"].source == "hook"
    assert by_id["claude_code"].phase == "waiting_approval"
    assert by_id["codex"].source == "session_log"
    assert by_id["antigravity"].source == "process_active"

    # Integration with AgentActivityMonitor + injected AgentLogWatcher
    import json
    import os

    claude_file = tmp_path / "claude" / "p" / "sess.jsonl"
    claude_file.parent.mkdir(parents=True, exist_ok=True)
    claude_file.write_text(json.dumps({"type": "api-request"}) + "\n", encoding="utf-8")
    now = _dt(10)
    os.utime(claude_file, (now.timestamp(), now.timestamp()))

    mon = AgentActivityMonitor(
        Storage(tmp_path),
        clock=lambda: now,
        process_sampler=lambda: [],
        state_dir=tmp_path / "agent-state",
        log_watcher=AgentLogWatcher(
            claude_root=tmp_path / "claude",
            codex_root=tmp_path / "codex",
            antigravity_root=tmp_path / "antigravity",
        ),
    )
    live_snap = mon.poll_once()
    assert len(live_snap.sessions) == 1
    assert live_snap.sessions[0].agent_id == "claude_code"
    assert live_snap.sessions[0].source == "session_log"


def test_completed_hook_does_not_suppress_newer_running_log_or_process():
    prefs = AgentPreferences()
    t0 = _dt(0)
    t1 = _dt(4)
    codex_completed_hook = AgentSession(
        "codex", "Codex", "completed", "hook", "hook:codex:t1",
        "回合已完成", t0, t0, pid=100,
    )
    codex_new_log = AgentSession(
        "codex", "Codex", "running", "session_log", "log:codex:t1",
        "思考中", t1, t1,
    )
    codex_proc_active = AgentSession(
        "codex", "Codex", "running", "process_active", "proc:codex:200",
        "进程活跃", t1, t1, pid=200,
    )
    snap = merge_agent_signals(
        [codex_completed_hook],
        [codex_proc_active],
        prefs,
        None,
        t1,
        log_sessions=[codex_new_log],
    )
    assert any(s.source == "session_log" and s.phase == "running" for s in snap.sessions)

    # Even without log_sessions, active process on another PID is not suppressed by completed hook
    snap2 = merge_agent_signals([codex_completed_hook], [codex_proc_active], prefs, None, t1)
    assert any(s.source == "process_active" and s.phase == "running" for s in snap2.sessions)


def test_subagent_fusion_carry_forward_and_notification_policy(tmp_path):
    t0 = _dt(0)
    t1 = _dt(1)
    t2 = _dt(4)
    prefs = AgentPreferences()
    assert prefs.notify_on_subagent_complete is False

    # Round-trip notify_on_subagent_complete
    prefs_on = AgentPreferences(notify_on_subagent_complete=True)
    storage = Storage(tmp_path)
    storage.save_agent_preferences(prefs_on)
    assert storage.load_agent_preferences().notify_on_subagent_complete is True

    # Main hook must NOT suppress subagent session_log for the same agent_id
    main_hook = AgentSession(
        "claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1",
        "执行 Task", t0, t0, pid=100,
    )
    sub_log = AgentSession(
        "claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1:sub:a1",
        "执行 Grep", t0, t0,
        is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore",
    )
    sub_hook_override = AgentSession(
        "claude_code", "Claude Code", "waiting_approval", "hook", "hook:claude_code:s1:sub:a1",
        "等待确认 · Bash", t1, t1, pid=100,
        is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore",
    )
    snap1 = merge_agent_signals([main_hook], [], prefs, None, t0, log_sessions=[sub_log])
    assert len(snap1.main_sessions) == 1
    assert len(snap1.subagent_sessions) == 1
    assert snap1.subagent_sessions[0].source == "session_log"

    # Subagent hook overrides matching subagent log by (agent_id, subagent_id)
    snap2 = merge_agent_signals(
        [main_hook, sub_hook_override], [], prefs, snap1, t1, log_sessions=[sub_log],
    )
    assert len(snap2.subagent_sessions) == 1
    assert snap2.subagent_sessions[0].source == "hook"
    assert snap2.subagent_sessions[0].phase == "waiting_approval"

    # Vanishing subagent log within grace window carries forward cleanly without NameError
    snap3 = merge_agent_signals([main_hook], [], prefs, snap1, t1, log_sessions=[])
    assert len(snap3.subagent_sessions) == 1
    snap4 = merge_agent_signals([main_hook], [], prefs, snap3, t2, log_sessions=[])
    assert snap4.subagent_sessions == ()

    # Notifications: subagent waiting_approval ALWAYS notifies; completed is silent unless opted in
    events_wait, cd = evaluate_agent_notifications(snap1, snap2, prefs, {}, t1)
    assert len(events_wait) == 1
    assert events_wait[0].category == "agent_waiting_approval"
    assert events_wait[0].is_subagent is True
    assert events_wait[0].subagent_type == "Explore"

    sub_done = AgentSession(
        "claude_code", "Claude Code", "completed", "hook", "hook:claude_code:s1:sub:a1",
        "子代理已完成", t0, t2, pid=100,
        is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore",
    )
    snap_done = AgentActivitySnapshot(sessions=(main_hook, sub_done), observed_at=t2)
    events_silent, _ = evaluate_agent_notifications(snap2, snap_done, prefs, cd, t2)
    assert events_silent == []

    events_opt_in, _ = evaluate_agent_notifications(snap2, snap_done, prefs_on, cd, t2)
    assert len(events_opt_in) == 1
    assert events_opt_in[0].category == "agent_completed"
    assert events_opt_in[0].is_subagent is True
