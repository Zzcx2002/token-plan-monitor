from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import isclose

import pytest

pytest.importorskip("AppKit")

import AppKit as A  # noqa: E402
import Foundation as F  # noqa: E402
import Quartz  # noqa: E402

from token_plan_monitor.core.appearance import CARD_RING_SIZE
from token_plan_monitor.core.history import HistoryEntry
from token_plan_monitor.core.history_chart import PLOT_HEIGHT, X_AXIS_HEIGHT, build_chart
from token_plan_monitor.core.models import QuotaWindow
from token_plan_monitor.core.presentation import QuotaReading
from token_plan_monitor.macos import motion as M
from token_plan_monitor.macos.agent_widgets import ActivityWaveView, PhaseIndicatorView
from token_plan_monitor.macos.chart import ChartView
from token_plan_monitor.macos.quota_bar import QuotaBar
from token_plan_monitor.macos.quota_ring import QuotaRing
from token_plan_monitor.macos.widgets import CardRefreshButton, FieldWell, StatusPill


def _reading(used_percent: float, tone: str = "neutral") -> QuotaReading:
    remaining = max(0.0, 100.0 - used_percent)
    return QuotaReading(
        QuotaWindow("five_hour", used_percent),
        f"{remaining:.1f}%",
        "",
        tone,
        "",
        "",
        None,
    )


def _sample_chart_geometry():
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    entries = tuple(
        HistoryEntry(
            queried_at=now - timedelta(hours=3 - idx),
            account="0123456789ab",
            plan_type="agent_plan",
            windows=(QuotaWindow("five_hour", 15.0 * idx, now + timedelta(hours=2)),),
        )
        for idx in range(4)
    )
    return build_chart(entries, "five_hour", now=now, range_key="24h", plot_width=320.0)


def test_motion_durations_stay_under_300ms():
    for dur in (M.DUR_FAST, M.DUR_PRESS, M.DUR_STANDARD, M.DUR_COLOR, M.DUR_MOVE, M.DUR_DATA):
        assert 0.0 < dur < 0.30


def test_set_anchor_preserving_frame_keeps_visual_box():
    layer = Quartz.CALayer.layer()
    original = F.NSMakeRect(16, 24, 120, 44)
    layer.setFrame_(original)
    for ax, ay in ((0.0, 0.5), (0.5, 0.5), (1.0, 0.25)):
        M.set_anchor_preserving_frame(layer, ax, ay)
        frame = layer.frame()
        assert isclose(frame.origin.x, original.origin.x, abs_tol=1e-6)
        assert isclose(frame.origin.y, original.origin.y, abs_tol=1e-6)
        assert isclose(frame.size.width, original.size.width, abs_tol=1e-6)
        assert isclose(frame.size.height, original.size.height, abs_tol=1e-6)


def test_reduced_motion_suppresses_layer_animations(monkeypatch):
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: True)
    layer = Quartz.CALayer.layer()
    layer.setFrame_(F.NSMakeRect(0, 0, 80, 32))

    M.animate_scalar(layer, "opacity", 0.0, 1.0, M.DUR_STANDARD)
    M.animate_scale_release(layer, 0.97)
    M.animate_entrance(layer, dx=8.0, dy=-6.0, from_scale=0.96, fade=True)
    M.animate_shake(layer)
    M.set_spin_animation(layer, True)
    M.set_pulse_animation(layer, True)
    assert not list(layer.animationKeys() or [])

    ring = QuotaRing.alloc().initWithFrame_(F.NSMakeRect(0, 0, CARD_RING_SIZE, CARD_RING_SIZE))
    ring.set_reading(_reading(25.0), animate=True)
    assert isclose(ring._fill.strokeEnd(), 0.75, abs_tol=1e-6)
    assert ring._fill.animationForKey_("motion.ring-fill") is None

    chart = ChartView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 380, PLOT_HEIGHT + X_AXIS_HEIGHT))
    chart.set_chart(_sample_chart_geometry(), "Credits", animate=True)
    series = next(layer for layer in chart.chart_layers() if layer.name() == "series-0")
    assert series.animationForKey_("motion.chart-draw") is None


def test_quota_ring_keeps_model_state_final_and_animates_only_on_change(monkeypatch):
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    ring = QuotaRing.alloc().initWithFrame_(F.NSMakeRect(0, 0, CARD_RING_SIZE, CARD_RING_SIZE))

    # Default animate=False never attaches a stroke animation.
    ring.set_reading(_reading(20.0), animate=False)
    assert isclose(ring._fill.strokeEnd(), 0.80, abs_tol=1e-6)
    assert ring._fill.animationForKey_("motion.ring-fill") is None

    # Changed value with animate=True attaches animation while model value is immediately final.
    ring.set_reading(_reading(45.0), animate=True)
    assert isclose(ring._fill.strokeEnd(), 0.55, abs_tol=1e-6)
    anim = ring._fill.animationForKey_("motion.ring-fill")
    assert anim is not None
    assert isclose(float(anim.fromValue()), 0.80, abs_tol=1e-6)
    assert isclose(float(anim.toValue()), 0.55, abs_tol=1e-6)

    # Identical value does not re-trigger an animation.
    ring._fill.removeAllAnimations()
    ring.set_reading(_reading(45.0), animate=True)
    assert ring._fill.animationForKey_("motion.ring-fill") is None


def test_quota_ring_defaults_minimalist_and_rebuilds_on_resize():
    ring = QuotaRing.alloc().initWithFrame_(F.NSMakeRect(0, 0, CARD_RING_SIZE, CARD_RING_SIZE))
    assert ring._ticks_layer.isHidden() is True
    initial_radius = ring._radius

    ring.setFrameSize_(F.NSMakeSize(82, 82))
    assert ring._radius > initial_radius
    assert isclose(ring._stroke, 6.0, abs_tol=0.1)

    ring.configure_style(stroke=5.0, show_ticks=True)
    assert ring._ticks_layer.isHidden() is False
    assert isclose(ring._stroke, 5.0, abs_tol=0.1)


def test_refresh_button_spin_and_status_pill_pulse(monkeypatch):
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    btn = CardRefreshButton.buttonWithTitle_target_action_("", None, None)
    btn.setFrame_(F.NSMakeRect(0, 0, 32, 32))
    img = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("arrow.clockwise", "刷新")
    btn.setImage_(img)
    btn.setImagePosition_(A.NSImageOnly)

    btn.set_refreshing(True, visible=True)
    assert btn._spin_view is not None
    assert not btn._spin_view.isHidden()
    assert btn._spin_view.layer().animationForKey_("motion.spin") is not None

    # Hidden window stops GPU spin immediately.
    btn.set_refreshing(True, visible=False)
    assert btn._spin_view.isHidden()
    assert btn._spin_view.layer().animationForKey_("motion.spin") is None

    pill = StatusPill.alloc().initWithFrame_(F.NSMakeRect(0, 0, 80, 20))
    pill.set_pulsing(True)
    assert pill._dot.layer().animationForKey_("motion.pulse") is not None
    pill.set_pulsing(False)
    assert pill._dot.layer().animationForKey_("motion.pulse") is None


def test_chart_tooltip_animates_only_on_first_open_and_glides_crosshair(monkeypatch):
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    chart = ChartView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 380, PLOT_HEIGHT + X_AXIS_HEIGHT))
    chart.set_chart(_sample_chart_geometry(), "Credits", animate=True)
    series = next(layer for layer in chart.chart_layers() if layer.name() == "series-0")
    assert series.animationForKey_("motion.chart-draw") is not None

    # First open animates tooltip emergence.
    chart.show_tooltip_at(280.0)
    assert chart._tooltip is not None
    assert chart._tooltip.layer().animationForKey_("motion.tooltip") is not None

    # Moving to another sample glides crosshair without re-popping the tooltip.
    chart.show_tooltip_at(319.0)
    assert chart._tooltip is not None
    assert chart._tooltip.layer().animationForKey_("motion.tooltip") is None
    assert chart._crosshair.animationForKey_("motion.crosshair") is not None


def test_field_well_shake_uses_gpu_translation(monkeypatch):
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    well = FieldWell.alloc().initWithFrame_(F.NSMakeRect(0, 0, 200, 32))
    well.setWantsLayer_(True)
    well.shake()
    anim = well.layer().animationForKey_("motion.shake")
    assert anim is not None
    assert anim.keyPath() == "transform.translation.x"


def test_fade_out_window_respects_reduced_motion_and_cancel_token(monkeypatch):
    win = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        F.NSMakeRect(0, 0, 100, 100), 0, A.NSBackingStoreBuffered, False
    )
    completed = []
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: True)
    M.fade_out_window(win, on_complete=lambda: completed.append(True))
    assert completed == [True]
    assert not win.isVisible()

    token_before = M._FADE_TOKENS.get(id(win), 0)
    M.cancel_window_fade(win)
    assert M._FADE_TOKENS[id(win)] == token_before + 1
    assert isclose(win.alphaValue(), 1.0, abs_tol=1e-6)


def test_quota_bar_keeps_model_state_final_and_respects_reduced_motion(monkeypatch):
    bar = QuotaBar.alloc().initWithFrame_(F.NSMakeRect(0, 0, 200, 7))
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: True)
    bar.set_reading(_reading(20.0), threshold_percent=10.0, animate=True)
    assert isclose(bar.value_percent, 80.0, abs_tol=1e-6)
    assert bar.headroom == "abundant"
    assert bar._fill_holder.animationForKey_("motion.bar-fill") is None

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    bar.set_reading(_reading(78.0), threshold_percent=10.0, animate=True)
    assert isclose(bar.value_percent, 22.0, abs_tol=1e-6)
    assert bar.headroom == "tight"
    assert isclose(bar._fill_holder.frame().size.width, 44.0, abs_tol=0.5)
    assert bar._fill_holder.animationForKey_("motion.bar-fill") is not None
    assert not bar._tip_layer.isHidden()

    bar.set_reading(_reading(100.0, tone="error"), threshold_percent=10.0, animate=False)
    assert bar.headroom == "critical"
    assert bar._fill_holder.isHidden()
    assert bar._tip_layer.isHidden()


def test_agent_wave_and_phase_indicator_respect_reduced_motion_and_visibility(monkeypatch):
    wave = ActivityWaveView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 14, 14))
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: True)
    wave.set_active(True)
    assert all(bar.animationForKey_("motion.wave") is None for bar in wave._bars)

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    wave.set_active(True)
    assert all(bar.animationForKey_("motion.wave") is not None for bar in wave._bars)
    wave.set_active(False)
    assert all(bar.animationForKey_("motion.wave") is None for bar in wave._bars)

    ind = PhaseIndicatorView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 14, 14))
    ind.set_phase("waiting_approval", visible=True, animate=True)
    assert ind._icon.layer().animationForKey_("motion.pulse") is not None
    ind.set_phase("completed", visible=True, animate=True)
    assert ind._icon.layer().animationForKey_("motion.pulse") is None
    assert ind._icon.layer().animationForKey_("motion.complete-pop") is not None
    ind.set_phase("running", visible=False, animate=False)
    assert all(bar.animationForKey_("motion.wave") is None for bar in ind._wave._bars)


def test_exit_curve_and_spring_scale_respect_reduced_motion(monkeypatch):
    assert M.DUR_EXIT < M.DUR_STANDARD
    assert M.curve_exit() is not None
    layer = Quartz.CALayer.layer()
    layer.setFrame_(F.NSMakeRect(0, 0, 200, 32))

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: True)
    M.animate_spring_scale(layer)
    assert layer.animationForKey_("motion.spring-scale") is None

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    M.animate_spring_scale(layer)
    assert layer.animationForKey_("motion.spring-scale") is not None


def test_metered_motion_helpers_and_views_respect_reduced_motion(monkeypatch):
    from decimal import Decimal

    from token_plan_monitor.macos.metered_views import MeteredChartView, SegmentedPillView
    from token_plan_monitor.metered.chart import build_metered_chart
    from token_plan_monitor.metered.models import DailyCostBucket, TokenUsageBreakdown

    layer = Quartz.CALayer.layer()
    layer.setFrame_(F.NSMakeRect(0, 0, 80, 20))

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: True)
    M.animate_segment_slide(layer, 0.0, 44.0)
    M.animate_number_tick(layer, direction=1)
    M.animate_disclosure_reveal(layer, opening=True)
    M.animate_error_shake(layer)
    assert not list(layer.animationKeys() or [])

    pill = SegmentedPillView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 120, 24))
    pill.set_selected(1, animate=True)
    assert pill._thumb.layer().animationForKey_("motion.segment-slide") is None

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    M.animate_number_tick(layer, direction=1)
    assert layer.animationForKey_("motion.number-tick") is not None
    M.animate_disclosure_reveal(layer, opening=False)
    assert layer.animationForKey_("motion.disclosure") is not None
    M.animate_error_shake(layer)
    assert layer.animationForKey_("motion.shake") is not None

    pill.set_selected(0, animate=True)
    assert pill._thumb.layer().animationForKey_("motion.segment-slide") is not None

    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    buckets = (
        DailyCostBucket(
            date=now.astimezone().strftime("%Y-%m-%d"),
            account_id="ds",
            currency="CNY",
            estimated_cost=Decimal("2.0"),
            primary_cost=Decimal("2.0"),
            status="estimated",
            usage=TokenUsageBreakdown(100, 50, 100, 0, 0, 1),
        ),
    )
    geom = build_metered_chart(buckets, (), "7d", "cache_rate", 320.0, now=now)
    chart = MeteredChartView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 360, PLOT_HEIGHT + X_AXIS_HEIGHT))
    chart.set_chart(geom, animate=True)
    assert chart.geometry is geom


def test_subagent_motion_primitives_and_widgets(monkeypatch, tmp_path):
    from token_plan_monitor.macos.agent_widgets import SubagentBadgeView, SubagentBranchRailView

    row_layer = Quartz.CALayer.layer()
    row_layer.setFrame_(F.NSMakeRect(0, 0, 240, 24))
    rail = SubagentBranchRailView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 16, 24))
    rail.configure(has_more_siblings=True, elbow_y=12.0)
    assert rail._rail_layer.path() is not None

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: True)
    M.animate_badge_bump(row_layer)
    M.animate_branch_row_enter(row_layer, rail._rail_layer, delay=0.05)
    M.animate_chevron_rotate(row_layer, expanded=True)
    assert not list(row_layer.animationKeys() or [])
    assert not list(rail._rail_layer.animationKeys() or [])

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    M.animate_badge_bump(row_layer)
    assert row_layer.animationForKey_("motion.badge-bump") is not None
    M.animate_branch_row_enter(row_layer, rail._rail_layer, delay=0.05)
    assert row_layer.animationForKey_("motion.branch-enter") is not None
    assert rail._rail_layer.animationForKey_("motion.branch-enter.rail") is not None
    M.animate_chevron_rotate(row_layer, expanded=False)
    assert row_layer.animationForKey_("motion.chevron") is not None

    badge = SubagentBadgeView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 44, 18))
    w1 = badge.set_count(2)
    w2 = badge.set_role("Explore")
    assert w1 > 20 and w2 > 36
    assert badge.acceptsFirstResponder() is False
    w3 = badge.set_count(2, on_click=lambda: None, collapsible=True, expanded=True)
    assert w3 > w1
    assert badge.acceptsFirstResponder() is True
    assert not badge._chevron.isHidden()

    # Live island subagent count transitions (1 -> 2) trigger badge bump animation
    from tests.macos_preview.fixtures import FakeAgentMonitor, FakeMonitor, states

    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.macos.ui import MonitorUI

    ui = MonitorUI(FakeMonitor(next(iter(states().values()))), Storage(tmp_path), agent_monitor=FakeAgentMonitor())
    ui.create_agent_island()
    try:
        ui._live_ui = True
        now = datetime.now(UTC)
        snap1 = AgentActivitySnapshot(
            sessions=(
                AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1",
                             "执行 Task", now, now, 101),
                AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a1",
                             "执行 Grep", now, now, 101,
                             is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore"),
            ),
            observed_at=now,
        )
        snap2 = AgentActivitySnapshot(
            sessions=(
                *snap1.sessions,
                AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a2",
                             "执行 Read", now, now, 101,
                             is_subagent=True, parent_session_id="s1", subagent_id="a2", subagent_type="Plan"),
            ),
            observed_at=now,
        )
        ui.render_agents(snap1)
        assert ui.island_subagent_badge.layer().animationForKey_("motion.badge-bump") is None
        ui.render_agents(snap2)
        assert ui.island_subagent_badge.layer().animationForKey_("motion.badge-bump") is not None
    finally:
        ui.shutdown()
