from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from token_plan_monitor.agent.activity import (
    DEFAULT_ENABLED_AGENTS,
    PIDLESS_COMPLETED_PROC_COOLDOWN_SECONDS,
    POST_HOOK_FLUSH_SKEW_SECONDS,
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
    assert prefs.to_dict()["catalog_version"] == 2
    assert storage.load_agent_preferences().catalog_version == 2


def test_agent_preferences_v2_catalog_auto_migration():
    # v1 legacy config (no catalog_version) with default trio auto-enables v2 agents
    migrated = AgentPreferences.from_dict({
        "monitor_orca_sessions": True,
        "enabled_agents": ["claude_code", "codex", "antigravity"],
    })
    assert migrated.catalog_version == 2
    for agent_id in ("hermes", "trae", "qoder", "openclaw"):
        assert agent_id in migrated.enabled_agents

    # v2 config with v2 agents manually unchecked stays unchecked
    v2_unchecked = AgentPreferences.from_dict({
        "catalog_version": 2,
        "monitor_orca_sessions": True,
        "enabled_agents": ["claude_code", "codex", "antigravity"],
    })
    assert v2_unchecked.catalog_version == 2
    assert v2_unchecked.enabled_agents == ("claude_code", "codex", "antigravity")

    # Partial legacy config is NOT altered by v2 migration
    partial = AgentPreferences.from_dict({
        "enabled_agents": ["claude_code"],
    })
    assert partial.catalog_version == 2
    assert partial.enabled_agents == ("claude_code",)

    # Round-trip preserves catalog_version == 2 and keeps manual unchecks
    round_tripped = AgentPreferences.from_dict(v2_unchecked.to_dict())
    assert round_tripped == v2_unchecked
    assert round_tripped.catalog_version == 2

    with pytest.raises(ValueError):
        AgentPreferences(catalog_version=0)
    with pytest.raises(ValueError):
        AgentPreferences(catalog_version=True)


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

    # Poll past PROCESS_MACOS_IDLE_SECONDS (4.5s) / PROCESS_IDLE_SECONDS (2.5s): fresh hot sample promotes to running
    now = _dt(5)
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


def test_merge_agent_signals_stable_ordering_for_running_and_completed():
    prefs = AgentPreferences()

    def _run(agent_id: str, label: str, key: str, started: int, updated: int) -> AgentSession:
        return AgentSession(agent_id, label, "running", "hook", key, "思考中", _dt(started), _dt(updated))

    # Concurrent running sessions retain started_at-ascending order as updated_at leapfrogs.
    snap1 = merge_agent_signals(
        [_run("claude_code", "Claude Code", "hook:claude_code:1", 0, 10),
         _run("codex", "Codex", "hook:codex:2", 5, 20)],
        [], prefs, None, _dt(20),
    )
    snap2 = merge_agent_signals(
        [_run("claude_code", "Claude Code", "hook:claude_code:1", 0, 30),
         _run("codex", "Codex", "hook:codex:2", 5, 20)],
        [], prefs, snap1, _dt(30),
    )
    snap3 = merge_agent_signals(
        [_run("claude_code", "Claude Code", "hook:claude_code:1", 0, 30),
         _run("codex", "Codex", "hook:codex:2", 5, 40)],
        [], prefs, snap2, _dt(40),
    )
    assert [s.agent_id for s in snap1.sessions] == ["claude_code", "codex"]
    assert [s.agent_id for s in snap2.sessions] == ["claude_code", "codex"]
    assert [s.agent_id for s in snap3.sessions] == ["claude_code", "codex"]

    # Completed sessions stay sorted by newest updated_at first.
    done_old = AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:1", "已完成", _dt(0), _dt(10))
    done_new = AgentSession("codex", "Codex", "completed", "hook", "hook:codex:2", "已完成", _dt(5), _dt(25))
    snap_done = merge_agent_signals([done_old, done_new], [], prefs, None, _dt(26))
    assert [s.agent_id for s in snap_done.sessions] == ["codex", "claude_code"]


def test_post_hook_flush_skew_suppresses_stale_log_and_promotes_fresh_turn():
    assert POST_HOOK_FLUSH_SKEW_SECONDS == 1.0
    prefs = AgentPreferences()
    t0 = _dt(0)
    t_skew = t0 + timedelta(seconds=0.5)
    t_fresh = _dt(4)

    done_hook = AgentSession(
        "codex", "Codex", "completed", "hook", "hook:codex:s1", "回合已完成", t0, t0, pid=100,
    )
    stale_log = AgentSession(
        "codex", "Codex", "running", "session_log", "log:codex:s1", "思考中", t0, t_skew,
    )
    snap_suppressed = merge_agent_signals([done_hook], [], prefs, None, t_skew, log_sessions=[stale_log])
    assert len(snap_suppressed.sessions) == 1
    assert snap_suppressed.sessions[0].source == "hook"
    assert snap_suppressed.sessions[0].phase == "completed"

    fresh_log = AgentSession(
        "codex", "Codex", "running", "session_log", "log:codex:s1", "思考中", t_fresh, t_fresh,
    )
    snap_promoted = merge_agent_signals([done_hook], [], prefs, None, t_fresh, log_sessions=[fresh_log])
    assert any(s.source == "session_log" and s.phase == "running" for s in snap_promoted.sessions)

    # Subagent flush skew within 1.0s is also suppressed; >1.0s promotes.
    sub_done_hook = AgentSession(
        "claude_code", "Claude Code", "completed", "hook", "hook:claude_code:s1:sub:a1", "已完成",
        t0, t0, pid=100, is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore",
    )
    sub_stale_log = AgentSession(
        "claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1:sub:a1", "执行 Grep",
        t0, t_skew, is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore",
    )
    snap_sub_sup = merge_agent_signals([sub_done_hook], [], prefs, None, t_skew, log_sessions=[sub_stale_log])
    assert len(snap_sub_sup.subagent_sessions) == 1
    assert snap_sub_sup.subagent_sessions[0].phase == "completed"

    sub_fresh_log = AgentSession(
        "claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1:sub:a1", "执行 Grep",
        t_fresh, t_fresh, is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore",
    )
    snap_sub_pro = merge_agent_signals([sub_done_hook], [], prefs, None, t_fresh, log_sessions=[sub_fresh_log])
    assert any(s.source == "session_log" and s.phase == "running" for s in snap_sub_pro.subagent_sessions)


def test_pidless_completed_cooldown_suppresses_lingering_process_active():
    assert PIDLESS_COMPLETED_PROC_COOLDOWN_SECONDS == 3.0
    prefs = AgentPreferences()
    t0 = _dt(0)
    t_within = t0 + timedelta(seconds=2.0)
    t_after = t0 + timedelta(seconds=3.5)

    log_done = AgentSession(
        "codex", "Codex", "completed", "session_log", "log:codex:r1", "回合已完成", t0, t0, pid=None,
    )
    proc_lingering = AgentSession(
        "codex", "Codex", "running", "process_active", "proc:codex:501", "进程活跃", t0, t_within, pid=501,
    )
    snap_within = merge_agent_signals([], [proc_lingering], prefs, None, t_within, log_sessions=[log_done])
    assert len(snap_within.sessions) == 1
    assert snap_within.sessions[0].source == "session_log"
    assert snap_within.sessions[0].phase == "completed"

    proc_later = AgentSession(
        "codex", "Codex", "running", "process_active", "proc:codex:501", "进程活跃", t0, t_after, pid=501,
    )
    snap_after = merge_agent_signals([], [proc_later], prefs, snap_within, t_after, log_sessions=[log_done])
    assert any(s.source == "process_active" and s.phase == "running" for s in snap_after.sessions)


def test_antigravity_promoted_subagent_retires_old_main_key_without_grace():
    prefs = AgentPreferences()
    t0 = _dt(0)
    t1 = _dt(1)  # well inside exit_grace_seconds=2.5

    prev_main = AgentSession(
        "antigravity", "Antigravity", "running", "session_log", "log:antigravity:conv-sub-1234",
        "执行工具", t0, t0,
    )
    prev_snap = AgentActivitySnapshot(sessions=(prev_main,), observed_at=t0)

    promoted_sub = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        "log:antigravity:conv-parent-1:sub:conv-sub-1234",
        "执行工具", t0, t1,
        is_subagent=True, parent_session_id="conv-parent-1",
        subagent_id="conv-sub-1234", subagent_type="Researcher",
    )
    snap = merge_agent_signals([], [], prefs, prev_snap, t1, log_sessions=[promoted_sub])
    assert len(snap.sessions) == 1
    assert snap.sessions[0].session_key == promoted_sub.session_key
    assert snap.sessions[0].is_subagent is True


def test_snapshot_structural_key_tracks_started_at_seconds_and_ignores_ticks():
    s_base = AgentSession("claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1", "思考中", _dt(10), _dt(20))
    snap_base = AgentActivitySnapshot(sessions=(s_base,), observed_at=_dt(20))

    s_tick = AgentSession("claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1", "思考中", _dt(10), _dt(25))
    snap_tick = AgentActivitySnapshot(sessions=(s_tick,), observed_at=_dt(25))
    assert snap_tick.structural_key() == snap_base.structural_key()

    s_repaired = AgentSession("claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1", "思考中", _dt(5), _dt(20))
    snap_repaired = AgentActivitySnapshot(sessions=(s_repaired,), observed_at=_dt(20))
    assert snap_repaired.structural_key() != snap_base.structural_key()


def test_agent_monitor_in_memory_hook_ttl_expiry_and_backward_clock_jump(tmp_path, monkeypatch):
    import token_plan_monitor.agent.hooks as hooks_mod
    import token_plan_monitor.agent.monitor as monitor_mod
    from token_plan_monitor.agent.hooks import (
        HOOK_COMPLETED_TTL_SECONDS,
        agent_state_dir,
        write_hook_event,
    )
    from token_plan_monitor.agent.monitor import AgentActivityMonitor

    assert AgentActivityMonitor.HOOK_TICK_SECONDS == 0.25
    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)

    t0 = _dt(20)
    hook_ts = t0 - timedelta(seconds=HOOK_COMPLETED_TTL_SECONDS - 0.5)
    write_hook_event(
        tmp_path,
        agent_id="claude_code",
        phase="completed",
        session_id="s-ttl",
        detail="回合已完成",
        pid=None,
        now=hook_ts,
    )

    now = t0
    mon = AgentActivityMonitor(
        Storage(tmp_path),
        clock=lambda: now,
        process_sampler=lambda: [],
        state_dir=agent_state_dir(tmp_path),
    )
    snap1 = mon.poll_once()
    assert len(snap1.sessions) == 1
    assert snap1.sessions[0].phase == "completed"

    # Without changing dir signature or hitting the 2s hook re-read window,
    # in-memory TTL filtering removes the expired completed hook.
    def fail_disk_read(*_a, **_kw):
        raise AssertionError("Should expire cached completed hook in-memory without re-reading disk")

    monkeypatch.setattr(monitor_mod, "read_hook_sessions", fail_disk_read)
    now = t0 + timedelta(seconds=1.0)
    snap2 = mon.poll_once()
    assert snap2.sessions == ()

    # Backward clock jump must not stall subsequent process polling.
    monkeypatch.undo()
    sample_calls = 0

    def counting_sampler():
        nonlocal sample_calls
        sample_calls += 1
        return []

    now_jump = _dt(100)
    mon_jump = AgentActivityMonitor(
        Storage(tmp_path / "jump"),
        clock=lambda: now_jump,
        process_sampler=counting_sampler,
        state_dir=tmp_path / "jump" / "agent-state",
    )
    mon_jump.poll_once()
    assert sample_calls == 1

    now_jump = _dt(50)
    mon_jump.poll_once()
    assert sample_calls == 2


def test_antigravity_promoted_subagent_retires_long_conv_id_without_grace():
    prefs = AgentPreferences()
    t0 = _dt(0)
    t1 = _dt(1)  # well inside exit_grace_seconds=2.5

    long_conv = "conv-sub-1234567890-abcdefghijklmnopqrstuv"
    assert len(long_conv) > 36
    prev_main = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        f"log:antigravity:{long_conv[:36]}",
        "执行工具", t0, t0,
    )
    prev_colon = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        "log:antigravity:ns:sub-99",
        "执行工具", t0, t0,
    )
    prev_snap = AgentActivitySnapshot(sessions=(prev_main, prev_colon), observed_at=t0)

    promoted_long = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        f"log:antigravity:conv-parent-1:sub:{long_conv[:24]}",
        "执行工具", t0, t1,
        is_subagent=True, parent_session_id="conv-parent-1",
        subagent_id=long_conv, subagent_type="Researcher",
    )
    promoted_colon = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        "log:antigravity:conv-parent-1:sub:ns:sub-99",
        "执行工具", t0, t1,
        is_subagent=True, parent_session_id="conv-parent-1",
        subagent_id="ns:sub-99", subagent_type="Researcher",
    )
    snap = merge_agent_signals([], [], prefs, prev_snap, t1, log_sessions=[promoted_long, promoted_colon])
    assert {s.session_key for s in snap.sessions} == {promoted_long.session_key, promoted_colon.session_key}
    assert all(s.is_subagent for s in snap.sessions)


def test_negative_clock_skew_bounds_pidless_cooldown_and_in_memory_hook_ttl():
    from token_plan_monitor.agent.monitor import _filter_live_hook_sessions

    prefs = AgentPreferences()
    t0 = _dt(0)

    # Future-skewed (>5s ahead) completed log must not suppress process_active via cooldown.
    future_log_done = AgentSession(
        "codex", "Codex", "completed", "session_log", "log:codex:r-skew",
        "回合已完成", t0, t0 + timedelta(seconds=30), pid=None,
    )
    proc_running = AgentSession(
        "codex", "Codex", "running", "process_active", "proc:codex:501",
        "进程活跃", t0, t0, pid=501,
    )
    snap = merge_agent_signals([], [proc_running], prefs, None, t0, log_sessions=[future_log_done])
    assert any(s.source == "process_active" and s.phase == "running" for s in snap.sessions)

    # _filter_live_hook_sessions enforces -5.0 <= age <= ttl.
    s_future = AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:c:future", "已完成", t0, t0 + timedelta(seconds=20))
    s_jitter = AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:c:jitter", "已完成", t0, t0 + timedelta(seconds=3))
    s_valid = AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:c:valid", "已完成", t0, t0 - timedelta(seconds=5))
    s_expired = AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:c:old", "已完成", t0, t0 - timedelta(seconds=20))
    live = _filter_live_hook_sessions([s_future, s_jitter, s_valid, s_expired], t0)
    assert [s.session_key for s in live] == ["hook:c:jitter", "hook:c:valid"]


def test_hook_log_subagent_promotion_dedups_and_retires_old_main_key():
    prefs = AgentPreferences()
    t0 = _dt(0)
    t1 = _dt(1)

    # Poll 1: Antigravity hook arrives before log watcher links the subagent.
    raw_hook = AgentSession(
        "antigravity", "Antigravity", "running", "hook", "hook:antigravity:conv-sub-12345678",
        "执行 edit_file", t0, t0,
    )
    snap1 = merge_agent_signals([raw_hook], [], prefs, None, t0)
    assert len(snap1.sessions) == 1
    assert snap1.sessions[0].is_subagent is False

    # Poll 2: Log watcher identifies conv-sub-12345678 as a subagent of conv-main-1.
    hook_t1 = AgentSession(
        "antigravity", "Antigravity", "running", "hook", "hook:antigravity:conv-sub-12345678",
        "执行 edit_file", t0, t1,
    )
    log_sub = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        "log:antigravity:conv-main-1:sub:conv-sub-12345678",
        "执行工具", t0, t1,
        is_subagent=True, parent_session_id="conv-main-1",
        subagent_id="conv-sub-12345678", subagent_type="Researcher",
    )
    snap2 = merge_agent_signals([hook_t1], [], prefs, snap1, t1, log_sessions=[log_sub])
    assert len(snap2.sessions) == 1
    promoted = snap2.sessions[0]
    assert promoted.source == "hook"
    assert promoted.is_subagent is True
    assert promoted.parent_session_id == "conv-main-1"
    assert promoted.subagent_id == "conv-sub-12345678"
    assert promoted.subagent_type == "Researcher"
    assert promoted.detail == "执行 edit_file"
    assert promoted.session_key == "hook:antigravity:conv-main-1:sub:conv-sub-12345678"

    # Prefix match (len >= 8) also promotes; "default" session_id must NOT be promoted.
    long_sub_id = "conv-sub-abcdef1234567890-full"
    trunc_hook = AgentSession(
        "antigravity", "Antigravity", "running", "hook", f"hook:antigravity:{long_sub_id[:16]}",
        "思考中", t0, t1,
    )
    default_hook = AgentSession(
        "antigravity", "Antigravity", "running", "hook", "hook:antigravity:default",
        "思考中", t0, t1,
    )
    long_log_sub = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        f"log:antigravity:conv-main-1:sub:{long_sub_id[:24]}",
        "执行工具", t0, t1,
        is_subagent=True, parent_session_id="conv-main-1",
        subagent_id=long_sub_id, subagent_type="Coder",
    )
    snap3 = merge_agent_signals([trunc_hook, default_hook], [], prefs, None, t1, log_sessions=[long_log_sub])
    assert len(snap3.main_sessions) == 1
    assert snap3.main_sessions[0].session_key == "hook:antigravity:default"
    assert len(snap3.subagent_sessions) == 1
    assert snap3.subagent_sessions[0].source == "hook"
    assert snap3.subagent_sessions[0].subagent_id == long_sub_id


def test_process_subagent_suppressed_when_pidless_log_or_hook_subagent_active():
    prefs = AgentPreferences()
    t0 = _dt(0)
    t1 = _dt(1)

    proc_sub = AgentSession(
        "codex", "Codex", "running", "process_active", "proc:codex:sub:9001",
        "CLI 子进程", t0, t0, pid=9001,
        is_subagent=True, parent_session_id="pid:8000", subagent_id="pid:9001", subagent_type="CLI",
    )
    snap_proc_only = merge_agent_signals([], [proc_sub], prefs, None, t0)
    assert len(snap_proc_only.subagent_sessions) == 1

    # Once active pidless log subagent appears, duplicate process subagent is suppressed immediately (no carry-forward).
    log_sub = AgentSession(
        "codex", "Codex", "running", "session_log", "log:codex:thr-main:sub:thr-sub-1",
        "执行 apply_patch", t0, t1, pid=None,
        is_subagent=True, parent_session_id="thr-main", subagent_id="thr-sub-1", subagent_type="worker",
    )
    proc_sub_t1 = AgentSession(
        "codex", "Codex", "running", "process_active", "proc:codex:sub:9001",
        "CLI 子进程", t0, t1, pid=9001,
        is_subagent=True, parent_session_id="pid:8000", subagent_id="pid:9001", subagent_type="CLI",
    )
    snap_dedup = merge_agent_signals([], [proc_sub_t1], prefs, snap_proc_only, t1, log_sessions=[log_sub])
    assert len(snap_dedup.subagent_sessions) == 1
    assert snap_dedup.subagent_sessions[0].source == "session_log"

    # Completed pidless log subagent does NOT suppress a new running process subagent.
    log_sub_done = AgentSession(
        "codex", "Codex", "completed", "session_log", "log:codex:thr-main:sub:thr-sub-1",
        "回合已完成", t0, t1, pid=None,
        is_subagent=True, parent_session_id="thr-main", subagent_id="thr-sub-1", subagent_type="worker",
    )
    snap_new_proc = merge_agent_signals([], [proc_sub_t1], prefs, None, t1, log_sessions=[log_sub_done])
    assert any(s.source == "process_active" and s.is_subagent for s in snap_new_proc.sessions)


def test_sticky_hook_subagent_promotion_and_vanished_hook_suppression():
    prefs = AgentPreferences()
    t0, t1, t2 = _dt(0), _dt(1), _dt(2)

    # Poll 1: Hook promoted via log subagent (exact + >=8-char prefix).
    raw_hook = AgentSession(
        "antigravity", "Antigravity", "running", "hook", "hook:antigravity:conv-sub-12345678",
        "执行 edit_file", t0, t0,
    )
    log_sub = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        "log:antigravity:conv-main-1:sub:conv-sub-12345678-full",
        "执行工具", t0, t0,
        is_subagent=True, parent_session_id="conv-main-1",
        subagent_id="conv-sub-12345678-full", subagent_type="Researcher",
    )
    snap1 = merge_agent_signals([raw_hook], [], prefs, None, t0, log_sessions=[log_sub])
    assert len(snap1.sessions) == 1
    assert snap1.sessions[0].is_subagent is True
    assert snap1.sessions[0].subagent_type == "Researcher"

    # Poll 2: Log subagent expires/vanishes while hook is still active/completed -> stays promoted!
    hook_t1 = AgentSession(
        "antigravity", "Antigravity", "completed", "hook", "hook:antigravity:conv-sub-12345678",
        "已完成", t0, t1,
    )
    snap2 = merge_agent_signals([hook_t1], [], prefs, snap1, t1, log_sessions=[])
    assert len(snap2.sessions) == 1
    sticky = snap2.sessions[0]
    assert sticky.source == "hook"
    assert sticky.is_subagent is True
    assert sticky.parent_session_id == "conv-main-1"
    assert sticky.subagent_id == "conv-sub-12345678-full"
    assert sticky.subagent_type == "Researcher"
    assert sticky.session_key == "hook:antigravity:conv-main-1:sub:conv-sub-12345678-full"

    # Vanished non-subagent hook is NOT carried forward when merged already has that subagent_id.
    unpromoted_hook = AgentSession(
        "codex", "Codex", "running", "hook", "hook:codex:sub-uuid-98765432",
        "思考中", t0, t0,
    )
    snap_h1 = merge_agent_signals([unpromoted_hook], [], prefs, None, t0)
    assert len(snap_h1.main_sessions) == 1

    codex_log_sub = AgentSession(
        "codex", "Codex", "running", "session_log", "log:codex:parent-9:sub:sub-uuid-98765432-extra",
        "执行工具", t0, t2,
        is_subagent=True, parent_session_id="parent-9",
        subagent_id="sub-uuid-98765432-extra", subagent_type="Worker",
    )
    snap_h2 = merge_agent_signals([], [], prefs, snap_h1, t2, log_sessions=[codex_log_sub])
    assert len(snap_h2.main_sessions) == 0
    assert len(snap_h2.subagent_sessions) == 1
    assert snap_h2.subagent_sessions[0].subagent_id == "sub-uuid-98765432-extra"


def test_provisionally_promoted_subagent_hook_flips_back_to_main_on_log_main():
    prefs = AgentPreferences()
    t0, t1 = _dt(0), _dt(1)

    # Poll 1: Hook is provisionally promoted to subagent via a prefix-matched log_sub.
    raw_hook = AgentSession(
        "antigravity", "Antigravity", "running", "hook", "hook:antigravity:conv-flip-12345678",
        "执行 edit_file", t0, t0,
    )
    log_sub = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        "log:antigravity:conv-parent-1:sub:conv-flip-12345678-full",
        "执行工具", t0, t0,
        is_subagent=True, parent_session_id="conv-parent-1",
        subagent_id="conv-flip-12345678-full", subagent_type="Researcher",
    )
    snap1 = merge_agent_signals([raw_hook], [], prefs, None, t0, log_sessions=[log_sub])
    assert len(snap1.sessions) == 1
    assert snap1.sessions[0].is_subagent is True

    # Poll 2 (within exit_grace_seconds): logs now report it as a main session (is_subagent=False).
    hook_t1 = AgentSession(
        "antigravity", "Antigravity", "running", "hook", "hook:antigravity:conv-flip-12345678",
        "思考中", None, t1,
    )
    log_main = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        "log:antigravity:conv-flip-12345678-full",
        "思考中", t0, t1,
        is_subagent=False,
    )
    snap2 = merge_agent_signals([hook_t1], [], prefs, snap1, t1, log_sessions=[log_main])
    assert len(snap2.sessions) == 1
    assert len(snap2.main_sessions) == 1
    assert len(snap2.subagent_sessions) == 0
    restored = snap2.main_sessions[0]
    assert restored.source == "hook"
    assert restored.session_key == "hook:antigravity:conv-flip-12345678"
    assert restored.is_subagent is False
    assert restored.started_at == t0


def test_merge_hook_sessions_collision_prefers_fresher_and_updates_hook_indexes():
    prefs = AgentPreferences()
    t0, t1, t2, t5 = _dt(0), _dt(1), _dt(2), _dt(5)
    t_fresh_log = _dt(int(POST_HOOK_FLUSH_SKEW_SECONDS) + 10)

    # Promoted hook collides with explicit subagent hook file on the same session_key.
    explicit_newer = AgentSession(
        "antigravity", "Antigravity", "running", "hook",
        "hook:antigravity:conv-parent-1:sub:conv-col-12345678",
        "最新步骤", t2, t5,
        is_subagent=True, parent_session_id="conv-parent-1",
        subagent_id="conv-col-12345678", subagent_type="Coder",
    )
    raw_older = AgentSession(
        "antigravity", "Antigravity", "running", "hook",
        "hook:antigravity:conv-col-12345678",
        "旧步骤", t0, t1,
    )
    log_sub = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        "log:antigravity:conv-parent-1:sub:conv-col-12345678",
        "执行工具", t1, t2,
        is_subagent=True, parent_session_id="conv-parent-1",
        subagent_id="conv-col-12345678", subagent_type="Coder",
    )

    for hook_order in ([explicit_newer, raw_older], [raw_older, explicit_newer]):
        snap = merge_agent_signals(hook_order, [], prefs, None, t5, log_sessions=[log_sub])
        assert len(snap.subagent_sessions) == 1
        winner = snap.subagent_sessions[0]
        assert winner.detail == "最新步骤"
        assert winner.updated_at == t5
        assert winner.started_at == t0

    # Stale completed hook's started_at must NOT pollute a fresher running hook.
    explicit_done_old = AgentSession(
        "antigravity", "Antigravity", "completed", "hook",
        "hook:antigravity:conv-parent-1:sub:conv-col-12345678",
        "已完成", t0, t1,
        is_subagent=True, parent_session_id="conv-parent-1",
        subagent_id="conv-col-12345678", subagent_type="Coder",
    )
    raw_running_new = AgentSession(
        "antigravity", "Antigravity", "running", "hook",
        "hook:antigravity:conv-col-12345678",
        "新一轮", t5, t5,
    )
    snap_new_turn = merge_agent_signals(
        [explicit_done_old, raw_running_new], [], prefs, None, t5, log_sessions=[log_sub]
    )
    assert len(snap_new_turn.subagent_sessions) == 1
    assert snap_new_turn.subagent_sessions[0].phase == "running"
    assert snap_new_turn.subagent_sessions[0].started_at == t5

    # hook_by_sub_id must reflect merged winner (completed at t2), not trailing stale running hook (t1).
    explicit_done_newer = AgentSession(
        "antigravity", "Antigravity", "completed", "hook",
        "hook:antigravity:conv-parent-1:sub:conv-col-12345678",
        "已完成", None, t2,
        is_subagent=True, parent_session_id="conv-parent-1",
        subagent_id="conv-col-12345678", subagent_type="Coder",
    )
    fresh_log_sub = AgentSession(
        "antigravity", "Antigravity", "running", "session_log",
        "log:antigravity:conv-parent-1:sub:conv-col-12345678",
        "新回合执行工具", t_fresh_log, t_fresh_log,
        is_subagent=True, parent_session_id="conv-parent-1",
        subagent_id="conv-col-12345678", subagent_type="Coder",
    )
    snap_idx = merge_agent_signals(
        [explicit_done_newer, raw_older], [], prefs, None, t_fresh_log, log_sessions=[fresh_log_sub]
    )
    by_source = {s.source: s for s in snap_idx.subagent_sessions}
    assert by_source["hook"].phase == "completed"
    assert by_source["hook"].started_at == t0
    assert "session_log" in by_source
    assert by_source["session_log"].phase == "running"


def test_concurrent_sessions_not_suppressed_by_other_pid_hook():
    prefs = AgentPreferences()
    t0 = _dt(0)
    hook_a = AgentSession(
        "claude_code", "Claude Code", "running", "hook", "hook:claude_code:sess-A",
        "执行 Bash", t0, t0, pid=1001,
    )
    proc_b = AgentSession(
        "claude_code", "Claude Code", "running", "process_active", "proc:claude_code:2002",
        "进程活跃", t0, t0, pid=2002,
    )
    snap = merge_agent_signals([hook_a], [proc_b], prefs, None, t0)
    keys = {s.session_key for s in snap.sessions}
    assert keys == {"hook:claude_code:sess-A", "proc:claude_code:2002"}


def test_notification_cooldown_scoped_by_session_key_and_correlates_promotion():
    prefs = AgentPreferences(notify_on_approval=True, notify_on_complete=True, notify_cooldown_seconds=30)
    t0 = _dt(0)
    s1 = AgentSession("claude_code", "Claude Code", "waiting_approval", "hook", "hook:claude_code:s1", "确认", t0, t0)
    s2 = AgentSession("claude_code", "Claude Code", "waiting_approval", "hook", "hook:claude_code:s2", "确认", t0, t0)

    events, cooldowns = evaluate_agent_notifications(
        None, AgentActivitySnapshot(sessions=(s1, s2), observed_at=t0), prefs, {}, t0
    )
    assert len(events) == 2

    # Promote s1 to subagent while still waiting_approval -> must NOT emit duplicate notification
    s1_promoted = AgentSession(
        "antigravity", "Antigravity", "waiting_approval", "hook",
        "hook:antigravity:parent:sub:conv-1", "确认", t0, t0,
        is_subagent=True, parent_session_id="parent", subagent_id="conv-1",
    )
    s1_prev = AgentSession(
        "antigravity", "Antigravity", "waiting_approval", "hook",
        "hook:antigravity:conv-1", "确认", t0, t0,
    )
    dup_events, cooldowns = evaluate_agent_notifications(
        AgentActivitySnapshot(sessions=(s1_prev,), observed_at=t0),
        AgentActivitySnapshot(sessions=(s1_promoted,), observed_at=_dt(2)),
        prefs,
        cooldowns,
        _dt(2),
    )
    assert dup_events == []

    # Expired and negative-delta cooldowns are pruned
    _, pruned = evaluate_agent_notifications(
        None,
        AgentActivitySnapshot(sessions=(), observed_at=_dt(60)),
        prefs,
        {("hook:claude_code:s1", "agent_waiting_approval"): t0, ("future", "agent_completed"): _dt(120)},
        _dt(60),
    )
    assert pruned == {}


def test_agent_monitor_captures_sampled_at_before_sampling_and_sanitizes_ids(tmp_path):
    from token_plan_monitor.agent.monitor import AgentActivityMonitor
    from token_plan_monitor.core import process_utils
    from token_plan_monitor.core.storage import Storage

    ticks = iter([_dt(10), _dt(15), _dt(20)])
    sample_times: list[datetime] = []

    def fake_sampler():
        sample_times.append(_dt(15))
        return []

    mon = AgentActivityMonitor(
        Storage(tmp_path),
        clock=lambda: next(ticks),
        process_sampler=fake_sampler,
        state_dir=tmp_path / "agent-state",
    )
    mon.poll_once()
    assert mon._last_alive_pids_sampled_at == _dt(15)
    assert sample_times == [_dt(15)]

    # AgentSession sanitizes parent_session_id and subagent_id with sanitize_id (no ellipsis on truncation)
    long_id = "x" * 80
    sess = AgentSession(
        "claude_code",
        "Claude Code",
        "running",
        "hook",
        "hook:claude_code:s1",
        "run",
        _dt(0),
        _dt(0),
        is_subagent=True,
        parent_session_id=f"parent\n{long_id}",
        subagent_id=f"sub\t{long_id}",
    )
    assert "\n" not in (sess.parent_session_id or "")
    assert "…" not in (sess.parent_session_id or "")
    assert len(sess.parent_session_id or "") == 64
    assert "\t" not in (sess.subagent_id or "")
    assert "…" not in (sess.subagent_id or "")
    assert len(sess.subagent_id or "") == 64

    # _WIN_CMDLINE_CACHE eviction cap
    with process_utils._WIN_CMDLINE_LOCK:
        process_utils._WIN_CMDLINE_CACHE.clear()
        for idx in range(process_utils._MAX_WIN_CMDLINE_CACHE + 25):
            if len(process_utils._WIN_CMDLINE_CACHE) >= process_utils._MAX_WIN_CMDLINE_CACHE:
                oldest = next(iter(process_utils._WIN_CMDLINE_CACHE))
                process_utils._WIN_CMDLINE_CACHE.pop(oldest, None)
            process_utils._WIN_CMDLINE_CACHE[idx] = (1, f"cmd-{idx}")
        assert len(process_utils._WIN_CMDLINE_CACHE) == process_utils._MAX_WIN_CMDLINE_CACHE
        assert 0 not in process_utils._WIN_CMDLINE_CACHE
        process_utils._WIN_CMDLINE_CACHE.clear()
