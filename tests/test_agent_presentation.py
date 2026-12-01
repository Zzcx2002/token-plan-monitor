from __future__ import annotations

from datetime import UTC, datetime, timedelta

from token_plan_monitor.agent_activity import AgentActivitySnapshot, AgentNotificationEvent, AgentSession
from token_plan_monitor.agent_presentation import (
    SOURCE_LABELS,
    agent_accessibility_summary,
    agent_chips,
    agent_hover_line,
    agent_menu_lines,
    agent_notification_copy,
    agent_summary_pill,
    format_elapsed,
    island_headline,
)
from token_plan_monitor.assets import make_tray_icon
from token_plan_monitor.models import MonitorViewState
from token_plan_monitor.presentation import hover_summary, menu_lines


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
    assert headline == "Codex · 等待确认"
    assert phase == "waiting_approval"
    assert elapsed == "00:15"
    assert overflow == 2
    ax = agent_accessibility_summary(snap)
    assert "Codex" in ax and "Claude Code" in ax


def test_summary_pill_hover_menu_and_notifications():
    snap = _snap()
    assert agent_summary_pill(snap) == ("1 个待确认", "warning")
    assert "Codex 等待确认" in agent_hover_line(snap)
    lines = agent_menu_lines(snap)
    assert len(lines) == 3

    state = MonitorViewState(status="empty")
    assert "Agent：" in hover_summary(state, agent_snapshot=snap)
    assert any(line.startswith("Agent：") for line in menu_lines(state, agent_snapshot=snap))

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
