from __future__ import annotations

from datetime import UTC, datetime, timedelta

from token_plan_monitor.agent.activity import (
    AgentActivitySnapshot,
    AgentNotificationEvent,
    AgentSession,
)
from token_plan_monitor.agent.presentation import (
    SOURCE_LABELS,
    agent_accessibility_summary,
    agent_chips,
    agent_hover_line,
    agent_menu_lines,
    agent_notification_copy,
    agent_summary_pill,
    format_elapsed,
    format_session_meta,
    group_agent_sessions,
    island_headline,
    island_headline_info,
)
from token_plan_monitor.core.assets import make_tray_icon
from token_plan_monitor.core.models import MonitorViewState
from token_plan_monitor.core.presentation import hover_summary, menu_lines


def _snap():
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    return AgentActivitySnapshot(
        sessions=(
            AgentSession("codex", "Codex", "waiting_approval", "hook", "k1", "等待确认 · Bash", now - timedelta(seconds=15), now),
            AgentSession("claude_code", "Claude Code", "running", "hook", "k2", "执行 Edit", now - timedelta(seconds=95), now),
            AgentSession("antigravity", "Antigravity", "running", "process_active", "k3", "进程活跃", now - timedelta(seconds=12), now),
            AgentSession("cursor", "Cursor", "idle", "process", "k4", "进程待机", None, now),
        ),
        observed_at=now,
    )


def test_agent_chips_and_overflow():
    snap = _snap()
    chips, overflow = agent_chips(snap, max_visible=2, include_idle=False, now=snap.observed_at)
    assert len(chips) == 2
    assert overflow == 1
    assert chips[0].agent_id == "codex"
    assert chips[0].tone_role == "warning"
    assert chips[1].elapsed_text == "01:35"


def test_island_headline_and_accessibility_summary():
    snap = _snap()
    headline, phase, elapsed, overflow = island_headline(snap, now=snap.observed_at)
    assert headline == "Codex · 等待审批"
    assert phase == "waiting_approval"
    assert elapsed == "00:15"
    assert overflow == 2
    ax = agent_accessibility_summary(snap)
    assert "Codex" in ax and "Claude Code" in ax


def test_summary_pill_hover_menu_and_notifications():
    snap = _snap()
    assert agent_summary_pill(snap) == ("1 个待审批", "warning")
    assert "Codex 等待审批" in agent_hover_line(snap)
    lines = agent_menu_lines(snap)
    assert len(lines) == 3

    state = MonitorViewState(status="empty")
    assert "Agent：" in hover_summary(state, agent_line=agent_hover_line(snap))
    assert any(line.startswith("Agent：") for line in menu_lines(state, extra_lines=agent_menu_lines(snap)))

    title, body = agent_notification_copy(
        AgentNotificationEvent("agent_completed", "claude_code", "Claude Code", "k2", "任务已完成")
    )
    assert title == "Claude Code 已完成任务"
    assert body == "任务已完成"
    assert format_elapsed(snap.observed_at - timedelta(hours=1, minutes=5), snap.observed_at) == "1h05"


def test_make_tray_icon_renders_top_left_agent_dot():
    base = make_tray_icon("ok", agent_activity="none")
    running = make_tray_icon("ok", agent_activity="running")
    waiting = make_tray_icon("ok", agent_activity="waiting_approval")
    assert base.size == (64, 64)
    # Center of top-left badge at (11, 11) differs clearly when active.
    assert running.getpixel((11, 11)) != base.getpixel((11, 11))
    assert waiting.getpixel((11, 11)) != running.getpixel((11, 11))


def test_idle_only_snapshot_is_hidden_across_presentation_helpers():
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    idle_snap = AgentActivitySnapshot(
        sessions=(AgentSession("claude_code", "Claude Code", "idle", "process", "k1", "进程待机", None, now),),
        observed_at=now,
    )
    assert agent_summary_pill(idle_snap) == ("空闲", "muted")
    assert agent_menu_lines(idle_snap) == ()
    assert agent_accessibility_summary(idle_snap) == "当前没有运行中的 AI Agent"
    assert SOURCE_LABELS["session_log"] == "会话日志"


def test_subagent_grouping_chips_headline_and_notifications():
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    snap = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1",
                         "执行 Task", now - timedelta(seconds=60), now, pid=100),
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a1",
                         "执行 Grep", now - timedelta(seconds=20), now, pid=100,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
            AgentSession("claude_code", "Claude Code", "waiting_approval", "hook", "hook:claude_code:s1:sub:a2",
                         "等待确认 · Bash", now - timedelta(seconds=5), now, pid=100,
                         is_subagent=True, parent_session_id="s1", subagent_id="a2", subagent_type="Plan"),
            AgentSession("codex", "Codex", "running", "session_log", "log:codex:t2",
                         "思考中", now - timedelta(seconds=10), now),
            AgentSession("antigravity", "Antigravity", "running", "session_log", "log:antigravity:orphan:sub:c9",
                         "执行工具", now - timedelta(seconds=8), now,
                         is_subagent=True, parent_session_id="missing", subagent_id="c9", subagent_type="Researcher"),
        ),
        observed_at=now,
    )
    groups = group_agent_sessions(snap)
    assert len(groups) == 3
    assert groups[0].parent is not None and groups[0].parent.agent_id == "claude_code"
    assert len(groups[0].subagents) == 2
    assert groups[0].effective_phase == "waiting_approval"
    assert groups[2].parent is None and groups[2].subagents[0].subagent_type == "Researcher"

    chips, overflow = agent_chips(snap, max_visible=2, now=now)
    assert len(chips) == 2
    assert overflow == 1
    assert chips[0].agent_id == "claude_code"
    assert chips[0].subagent_count == 2
    assert chips[0].subagent_waiting_count == 1
    assert chips[0].phase == "waiting_approval"

    info = island_headline_info(snap, now=now)
    assert info.headline == "Claude ↳ Plan · 等待审批"
    assert info.phase == "waiting_approval"
    assert info.subagent_count == 3
    assert info.overflow == 2
    assert info.lead_is_subagent is True

    assert agent_summary_pill(snap) == ("1 个子代理待审批", "warning")
    assert "↳2" in agent_hover_line(snap)
    assert "含 2 个子代理" in agent_accessibility_summary(snap)
    menu = agent_menu_lines(snap)
    assert any("└─ Plan · 等待审批 · Bash" in line for line in menu)

    sub_title, _ = agent_notification_copy(
        AgentNotificationEvent(
            "agent_waiting_approval", "claude_code", "Claude Code",
            "hook:claude_code:s1:sub:a2", "等待确认 · Bash",
            is_subagent=True, subagent_type="Plan",
        )
    )
    assert sub_title == "Claude Code · Plan 等待审批"


def test_format_session_meta_trims_phase_prefix_and_formats_source() -> None:
    now = datetime(2026, 4, 15, 10, 5, 0, tzinfo=UTC)
    running = AgentSession(
        agent_id="claude_code",
        label="Claude Code",
        phase="running",
        source="hook",
        session_key="hook:claude_code:s1",
        detail="执行中 · Edit",
        started_at=now - timedelta(seconds=65),
        updated_at=now,
    )
    assert format_session_meta(running, include_source=True, now=now) == "执行中 · Edit · 01:05 · Hook 精确"
    assert format_session_meta(running, include_source=False, now=now) == "执行中 · Edit · 01:05"

    completed = AgentSession(
        agent_id="codex",
        label="Codex",
        phase="completed",
        source="session_log",
        session_key="log:codex:c1",
        detail="已完成",
        started_at=now - timedelta(seconds=30),
        updated_at=now,
    )
    assert format_session_meta(completed, include_source=True, now=now) == "已完成 · 会话日志"


def test_group_agent_sessions_keeps_stable_order_when_updated_at_alternates() -> None:
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)

    def _build(claude_upd: int, codex_upd: int, sub1_upd: int, sub2_upd: int) -> AgentActivitySnapshot:
        return AgentActivitySnapshot(
            sessions=(
                AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1",
                             "执行 Task", t0, t0 + timedelta(seconds=claude_upd), pid=100),
                AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a1",
                             "执行 Grep", t0 + timedelta(seconds=10), t0 + timedelta(seconds=sub1_upd), pid=100,
                             is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
                AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a2",
                             "执行 Read", t0 + timedelta(seconds=20), t0 + timedelta(seconds=sub2_upd), pid=100,
                             is_subagent=True, parent_session_id="s1", subagent_id="a2", subagent_type="Plan"),
                AgentSession("codex", "Codex", "running", "session_log", "log:codex:c1",
                             "思考中", t0 + timedelta(seconds=5), t0 + timedelta(seconds=codex_upd)),
            ),
            observed_at=t0 + timedelta(seconds=max(claude_upd, codex_upd, sub1_upd, sub2_upd)),
        )

    groups_a = group_agent_sessions(_build(claude_upd=30, codex_upd=50, sub1_upd=35, sub2_upd=55))
    groups_b = group_agent_sessions(_build(claude_upd=70, codex_upd=50, sub1_upd=75, sub2_upd=55))
    assert [g.agent_id for g in groups_a] == ["claude_code", "codex"]
    assert [g.agent_id for g in groups_b] == ["claude_code", "codex"]
    assert [s.subagent_id for s in groups_a[0].subagents] == ["a1", "a2"]
    assert [s.subagent_id for s in groups_b[0].subagents] == ["a1", "a2"]


def test_island_headline_promotes_running_subagent_over_completed_or_idle_parent() -> None:
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)

    snap_completed_parent = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:s1",
                         "回合已完成", now - timedelta(seconds=90), now - timedelta(seconds=2), pid=100),
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a1",
                         "执行 Grep", now - timedelta(seconds=25), now, pid=100,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
        ),
        observed_at=now,
    )
    info_done = island_headline_info(snap_completed_parent, now=now)
    assert info_done.headline == "Claude ↳ Explore · 执行中"
    assert info_done.phase == "running"
    assert info_done.elapsed == "00:25"
    assert info_done.lead_is_subagent is True
    assert info_done.lead_subagent_type == "Explore"

    snap_idle_parent = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "idle", "process", "proc:claude_code:100",
                         "进程待机", None, now, pid=100),
            AgentSession("claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1:sub:a1",
                         "执行 Read", now - timedelta(seconds=40), now,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
        ),
        observed_at=now,
    )
    for include_idle in (True, False):
        info_idle = island_headline_info(snap_idle_parent, include_idle=include_idle, now=now)
        assert info_idle.headline == "Claude ↳ Explore · 执行中"
        assert info_idle.phase == "running"
        assert info_idle.elapsed == "00:40"
        assert info_idle.lead_is_subagent is True


def test_agent_chips_promotes_running_subagent_over_completed_or_idle_parent() -> None:
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)

    snap_completed_parent = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:s1",
                         "回合已完成", now - timedelta(seconds=90), now - timedelta(seconds=2), pid=100),
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a1",
                         "执行 Grep", now - timedelta(seconds=25), now, pid=100,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
        ),
        observed_at=now,
    )
    chips_done, overflow_done = agent_chips(snap_completed_parent, now=now)
    assert overflow_done == 0
    assert len(chips_done) == 1
    assert chips_done[0].phase == "running"
    assert chips_done[0].detail == "执行 Grep"
    assert chips_done[0].elapsed_text == "00:25"
    assert chips_done[0].subagent_type == "Explore"

    snap_idle_parent = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "idle", "process", "proc:claude_code:100",
                         "进程待机", None, now, pid=100),
            AgentSession("claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1:sub:a1",
                         "执行 Read", now - timedelta(seconds=40), now,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
        ),
        observed_at=now,
    )
    for include_idle in (True, False):
        chips_idle, _ = agent_chips(snap_idle_parent, include_idle=include_idle, now=now)
        assert len(chips_idle) == 1
        assert chips_idle[0].phase == "running"
        assert chips_idle[0].detail == "执行 Read"
        assert chips_idle[0].elapsed_text == "00:40"
        assert chips_idle[0].subagent_type == "Explore"

    # Defensive naive started_at normalization in format_elapsed.
    naive_start = datetime(2026, 12, 1, 11, 59, 15)
    assert format_elapsed(naive_start, now) == "00:45"


def test_agent_chip_lead_is_subagent_hover_effective_phase_and_summary_pill_variants() -> None:
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)

    # 1. Parent running + subagent waiting_approval -> chip lead_is_subagent=True, is_subagent=False;
    #    hover uses effective_phase ("等待确认") with subagent cue.
    snap_sub_wait = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1",
                         "执行 Task", now - timedelta(seconds=30), now, pid=100),
            AgentSession("claude_code", "Claude Code", "waiting_approval", "hook", "hook:claude_code:s1:sub:a1",
                         "等待确认 · Bash", now - timedelta(seconds=5), now, pid=100,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Plan"),
            AgentSession("antigravity", "Antigravity", "running", "session_log", "log:antigravity:orphan:sub:c1",
                         "执行工具", now - timedelta(seconds=8), now,
                         is_subagent=True, parent_session_id="missing", subagent_id="c1", subagent_type="Researcher"),
        ),
        observed_at=now,
    )
    chips, overflow = agent_chips(snap_sub_wait, max_visible=3, now=now)
    assert overflow == 0
    assert chips[0].is_subagent is False
    assert chips[0].lead_is_subagent is True
    assert chips[0].subagent_type == "Plan"
    assert chips[1].is_subagent is True
    assert chips[1].lead_is_subagent is True
    hover = agent_hover_line(snap_sub_wait)
    assert "Claude 等待审批" in hover
    assert "↳1" in hover
    assert "子待审批" in hover

    # 2. Parent running + subagent running -> lead is parent (lead_is_subagent=False).
    snap_both_run = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1",
                         "执行 Task", now - timedelta(seconds=30), now, pid=100),
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a1",
                         "执行 Grep", now - timedelta(seconds=10), now, pid=100,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
        ),
        observed_at=now,
    )
    chips_run, _ = agent_chips(snap_both_run, now=now)
    assert chips_run[0].is_subagent is False
    assert chips_run[0].lead_is_subagent is False

    # 3. Parent completed + subagent running -> chip lead_is_subagent=True; hover reflects running.
    snap_parent_done = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:s1",
                         "回合已完成", now - timedelta(seconds=60), now - timedelta(seconds=2), pid=100),
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a1",
                         "执行 Grep", now - timedelta(seconds=15), now, pid=100,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
        ),
        observed_at=now,
    )
    chips_done, _ = agent_chips(snap_parent_done, now=now)
    assert chips_done[0].is_subagent is False
    assert chips_done[0].lead_is_subagent is True
    assert "Claude 等待中 (↳1)" in agent_hover_line(snap_parent_done)

    # 4. agent_summary_pill waiting mixed (main + sub) and completed sub-only vs main.
    snap_mixed_wait = AgentActivitySnapshot(
        sessions=(
            AgentSession("codex", "Codex", "waiting_approval", "hook", "hook:codex:m1",
                         "等待确认", now - timedelta(seconds=10), now),
            AgentSession("claude_code", "Claude Code", "waiting_approval", "hook", "hook:claude_code:s1:sub:a1",
                         "等待确认 · Bash", now - timedelta(seconds=5), now,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Plan"),
            AgentSession("claude_code", "Claude Code", "waiting_approval", "hook", "hook:claude_code:s1:sub:a2",
                         "等待确认 · Edit", now - timedelta(seconds=4), now,
                         is_subagent=True, parent_session_id="s1", subagent_id="a2", subagent_type="Coder"),
        ),
        observed_at=now,
    )
    assert agent_summary_pill(snap_mixed_wait) == ("1 主 · 2 子待审批", "warning")

    snap_sub_completed_only = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:s1:sub:a1",
                         "子代理已完成", now - timedelta(seconds=20), now,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
        ),
        observed_at=now,
    )
    assert agent_summary_pill(snap_sub_completed_only) == ("子代理已完成", "ok")

    snap_main_completed = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:s1",
                         "任务已完成", now - timedelta(seconds=20), now),
            AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:s1:sub:a1",
                         "子代理已完成", now - timedelta(seconds=20), now,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
        ),
        observed_at=now,
    )
    assert agent_summary_pill(snap_main_completed) == ("刚刚完成", "ok")


def test_group_agent_sessions_does_not_misattribute_orphan_with_explicit_parent():
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    snap = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                "claude_code", "Claude Code", "running", "hook",
                "hook:claude_code:sess-main", "思考中", now - timedelta(seconds=10), now,
            ),
            AgentSession(
                "claude_code", "Claude Code", "running", "hook",
                "hook:claude_code:sess-other:sub:sub-1", "运行中", now - timedelta(seconds=5), now,
                is_subagent=True, parent_session_id="sess-other", subagent_id="sub-1", subagent_type="Explore",
            ),
        ),
        observed_at=now,
    )
    groups = group_agent_sessions(snap)
    assert len(groups) == 2
    assert groups[0].parent is not None and groups[0].subagents == ()
    assert groups[1].parent is None and len(groups[1].subagents) == 1


def test_session_status_text_eliminates_redundant_prefixes():
    from token_plan_monitor.agent.presentation import session_status_text

    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    thinking = AgentSession("codex", "Codex", "running", "session_log", "k1", "思考中", now, now)
    tool = AgentSession("claude_code", "Claude Code", "running", "hook", "k2", "执行 Bash", now, now)
    replying = AgentSession("codex", "Codex", "running", "session_log", "k3", "回复中", now, now)
    wait_app = AgentSession("codex", "Codex", "waiting_approval", "hook", "k4", "等待权限确认", now, now)
    wait_tool = AgentSession("codex", "Codex", "waiting_approval", "hook", "k5", "等待确认 · Bash", now, now)
    done = AgentSession("claude_code", "Claude Code", "completed", "session_log", "k6", "回合已完成", None, now)
    idle = AgentSession("claude_code", "Claude Code", "idle", "hook", "k7", "等待输入", None, now)

    assert session_status_text(thinking) == "思考中"
    assert session_status_text(tool) == "执行 Bash"
    assert session_status_text(replying) == "回复中"
    assert session_status_text(wait_app) == "等待审批"
    assert session_status_text(wait_tool) == "等待审批 · Bash"
    assert session_status_text(done) == "已完成"
    assert session_status_text(idle) == "等待中"
    assert session_status_text(done, waiting_for_subagents=True) == "等待中"
    assert format_session_meta(thinking, include_source=False, now=now) == "思考中 · 00:00"
    assert format_session_meta(done, include_source=True, now=now) == "已完成 · 会话日志"


def test_multi_conversation_subagents_disambiguated_with_short_id_and_never_merged_to_process():
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    snap = AgentActivitySnapshot(
        sessions=(
            AgentSession("antigravity", "Antigravity", "idle", "process", "proc:antigravity:100", "进程待机", None, now, pid=100),
            AgentSession("antigravity", "Antigravity", "idle", "session_log", "log:antigravity:df734c26-aaaa",
                         "等待中", None, now - timedelta(seconds=20)),
            AgentSession("antigravity", "Antigravity", "running", "session_log", "log:antigravity:df734c26-aaaa:sub:sub-1",
                         "思考中", now - timedelta(seconds=10), now,
                         is_subagent=True, parent_session_id="df734c26-aaaa", subagent_id="sub-1", subagent_type="Researcher"),
            AgentSession("antigravity", "Antigravity", "idle", "session_log", "log:antigravity:9a1cb200-bbbb",
                         "等待中", None, now - timedelta(seconds=18)),
            AgentSession("antigravity", "Antigravity", "running", "session_log", "log:antigravity:9a1cb200-bbbb:sub:sub-2",
                         "执行工具", now - timedelta(seconds=5), now,
                         is_subagent=True, parent_session_id="9a1cb200-bbbb", subagent_id="sub-2", subagent_type="Reviewer"),
        ),
        observed_at=now,
    )
    groups = group_agent_sessions(snap, include_idle=False)
    assert len(groups) == 2
    assert {g.conversation_tag for g in groups} == {"df73", "9a1c"}
    assert all(g.parent is not None and g.parent_waiting_subagents for g in groups)
    assert {g.parent_title() for g in groups} == {"Antigravity · df73", "Antigravity · 9a1c"}
    assert all(len(g.subagents) == 1 for g in groups)

    # Even without log parent sessions, two conversations' subagents never merge onto 1 process row
    snap_proc_only = AgentActivitySnapshot(
        sessions=(
            AgentSession("antigravity", "Antigravity", "idle", "process", "proc:antigravity:100", "进程待机", None, now, pid=100),
            AgentSession("antigravity", "Antigravity", "running", "session_log", "log:antigravity:df734c26:sub:s1",
                         "思考中", now - timedelta(seconds=10), now,
                         is_subagent=True, parent_session_id="df734c26", subagent_id="s1", subagent_type="Researcher"),
            AgentSession("antigravity", "Antigravity", "running", "session_log", "log:antigravity:df734c26:sub:s2",
                         "思考中", now - timedelta(seconds=9), now,
                         is_subagent=True, parent_session_id="df734c26", subagent_id="s2", subagent_type="Coder"),
            AgentSession("antigravity", "Antigravity", "running", "session_log", "log:antigravity:9a1cb200:sub:s3",
                         "思考中", now - timedelta(seconds=5), now,
                         is_subagent=True, parent_session_id="9a1cb200", subagent_id="s3", subagent_type="Reviewer"),
        ),
        observed_at=now,
    )
    groups_proc = group_agent_sessions(snap_proc_only, include_idle=False)
    assert len(groups_proc) == 2
    assert {g.conversation_tag for g in groups_proc} == {"df73", "9a1c"}

    # Single conversation omits short ID suffix
    snap_single = AgentActivitySnapshot(
        sessions=(
            AgentSession("antigravity", "Antigravity", "idle", "session_log", "log:antigravity:df734c26-aaaa",
                         "等待中", None, now - timedelta(seconds=20)),
            AgentSession("antigravity", "Antigravity", "running", "session_log", "log:antigravity:df734c26-aaaa:sub:sub-1",
                         "思考中", now - timedelta(seconds=10), now,
                         is_subagent=True, parent_session_id="df734c26-aaaa", subagent_id="sub-1", subagent_type="Researcher"),
        ),
        observed_at=now,
    )
    groups_single = group_agent_sessions(snap_single, include_idle=False)
    assert len(groups_single) == 1
    assert groups_single[0].conversation_tag == ""
    assert groups_single[0].parent_title() == "Antigravity"

    # Active parent keeps its own status in agent_hover_line even when a subagent is also running
    snap_parent_thinking = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1",
                         "思考中", now - timedelta(seconds=20), now),
            AgentSession("claude_code", "Claude Code", "running", "session_log", "log:claude_code:s1:sub:a1",
                         "执行工具", now - timedelta(seconds=5), now,
                         is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
        ),
        observed_at=now,
    )
    assert "Claude 思考中 (↳1)" in agent_hover_line(snap_parent_thinking)
