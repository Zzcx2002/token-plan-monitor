"""Wave 2C performance tests for Windows Tk UI, motion drivers, and charts."""
from __future__ import annotations

import queue
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

if sys.platform != "win32":
    pytest.skip("Windows Tk GUI", allow_module_level=True)
pytest.importorskip("pystray")

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession  # noqa: E402
from token_plan_monitor.core.appearance import DARK, LIGHT  # noqa: E402
from token_plan_monitor.core.models import MonitorViewState  # noqa: E402
from token_plan_monitor.core.plan_profiles import MultiPlanViewState  # noqa: E402
from token_plan_monitor.ui_tk import motion as motion_tk  # noqa: E402
from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow  # noqa: E402
from token_plan_monitor.ui_tk.history_chart_view import HistoryChart  # noqa: E402
from token_plan_monitor.ui_tk.metered_chart_view import MeteredChartCanvas  # noqa: E402
from token_plan_monitor.ui_tk.metered_views import StackedBreakdownBar  # noqa: E402
from token_plan_monitor.ui_tk.quota_card import QuotaCard  # noqa: E402
from token_plan_monitor.ui_tk.ui import MonitorUI  # noqa: E402
from token_plan_monitor.ui_tk.ui_theme import ThemeController  # noqa: E402


class _FakeWidget:
    def __init__(self, *, viewable: bool = True):
        self._exists = True
        self._viewable = viewable
        self._seq = 0
        self.pending: dict[str, object] = {}
        self.bindings: dict[str, list] = {}

    def bind(self, sequence, func, add=None):
        self.bindings.setdefault(sequence, []).append(func)

    def fire(self, sequence: str) -> None:
        ev = SimpleNamespace(widget=self)
        for cb in list(self.bindings.get(sequence, ())):
            cb(ev)

    def winfo_exists(self) -> bool:
        return self._exists

    def winfo_viewable(self) -> bool:
        return self._viewable

    def after(self, delay_ms, callback):
        self._seq += 1
        token = f"after-{self._seq}"
        self.pending[token] = callback
        return token

    def after_cancel(self, token):
        self.pending.pop(token, None)


def test_poll_theme_skips_when_system_theme_unchanged() -> None:
    app = SimpleNamespace(
        _closing=False,
        _theme_poll_after=None,
        theme_mode="system",
        theme=LIGHT,
        root=SimpleNamespace(after=lambda ms, fn: "after-1"),
    )
    ctrl = ThemeController(app)
    ctrl._set_theme = MagicMock()

    with patch("token_plan_monitor.ui_tk.ui_theme.resolve_theme", return_value=LIGHT):
        ctrl._poll_theme()
    ctrl._set_theme.assert_not_called()
    assert app._theme_poll_after == "after-1"

    with patch("token_plan_monitor.ui_tk.ui_theme.resolve_theme", return_value=DARK):
        ctrl._poll_theme()
    ctrl._set_theme.assert_called_once_with("system")


def test_set_theme_passes_multi_state_to_render_state() -> None:
    multi = MultiPlanViewState(items=(MonitorViewState(),), active_target_id="t1")
    state = MonitorViewState()
    app = SimpleNamespace(
        quota_style="ring",
        card_plan_mode="single",
        storage=MagicMock(),
        _settings_dialog=None,
        theme_mode="light",
        theme=LIGHT,
        colors=dict(LIGHT.colors),
        _view_stack=None,
        popup=None,
        settings_window=None,
        history=None,
        desktop_widget=None,
        agent_island=None,
        _tooltips=[],
        root=SimpleNamespace(winfo_children=lambda: []),
        _state=state,
        _multi_state=multi,
        view_mode="plan",
        _configure_style=MagicMock(),
        _render_state=MagicMock(),
        _render_popup=MagicMock(),
        _render_popup_agents=MagicMock(),
        _agents_render_sig=None,
    )
    ctrl = ThemeController(app)
    ctrl._configure_style = MagicMock()
    with (
        patch("token_plan_monitor.ui_tk.ui_theme.resolve_theme", return_value=DARK),
        patch("token_plan_monitor.ui_tk.ui_theme.FloatingMenu.close_active"),
        patch("token_plan_monitor.ui_tk.ui_theme.FluentSelect.close_active"),
    ):
        ctrl._set_theme("dark", persist=False)

    app._render_state.assert_called_once_with(state, multi_state=multi)


def test_monitor_ui_popup_dirty_defers_hidden_poll_and_flushes_on_show() -> None:
    app = MonitorUI.__new__(MonitorUI)
    app._closing = False
    app._events = queue.Queue()
    app._event_poll_after = None
    app._popup_dirty = False
    app._defer_hidden_popup = False
    app._active_view = "overview"
    app.popup = SimpleNamespace(winfo_exists=lambda: True, winfo_viewable=lambda: False)
    app.popup_ctrl = SimpleNamespace(
        _render_popup=MagicMock(),
        _render_popup_agents=MagicMock(),
        show_popup=MagicMock(),
    )
    app.desktop_widget = None
    app.history = None
    app.agent_island = None
    app.icon = None
    app._settings_dialog = None
    app._state = MonitorViewState()
    app._multi_state = MultiPlanViewState(items=(app._state,))
    app._display = ("", "", "")
    app._display_second = int(datetime.now(UTC).timestamp())
    app._agent_snapshot = AgentActivitySnapshot()
    app._metered_state = SimpleNamespace(accounts=())
    app.agent_preferences = SimpleNamespace(enabled=False, show_on_card=False, show_floating_island=False, island_show_idle=False)
    app.root = SimpleNamespace(after=lambda _ms, _fn: "after-ev")
    app.tray_ctrl = SimpleNamespace(_update_tray_icon=MagicMock())
    app._maybe_open_first_run_settings = MagicMock()
    app.claude_ctrl = SimpleNamespace(_drain_model_catalog=MagicMock())
    app.codex_ctrl = SimpleNamespace(_drain_codex_model_catalog=MagicMock())
    from token_plan_monitor.ui_tk.ui_events import EventsController
    app.events_ctrl = EventsController(app)

    app._events.put(("state", MonitorViewState(provider="volcengine", status="ok")))
    app._events.put(("agent", AgentActivitySnapshot()))
    app.events_ctrl._process_events()

    assert app._popup_dirty is True
    app.popup_ctrl._render_popup.assert_not_called()
    app.popup_ctrl._render_popup_agents.assert_not_called()

    app.show_popup()
    assert app._popup_dirty is False
    app.popup_ctrl._render_popup.assert_called_once()
    app.popup_ctrl._render_popup_agents.assert_called_once()
    app.popup_ctrl.show_popup.assert_called_once()


def test_value_animator_snaps_when_not_viewable() -> None:
    widget = _FakeWidget(viewable=False)
    frames: list[float] = []
    anim = motion_tk.ValueAnimator(widget, frames.append, duration_ms=200, initial=0.0)
    motion_tk.set_reduced_motion_override(False)
    try:
        anim.animate_to(50.0)
        assert len(widget.pending) == 1
        cb = list(widget.pending.values())[0]
        widget.pending.clear()
        cb()
        assert frames[-1] == 50.0
        assert widget.pending == {}

        widget._viewable = True
        anim.animate_to(100.0)
        assert len(widget.pending) == 1
        widget._viewable = False
        cb = list(widget.pending.values())[0]
        widget.pending.clear()
        cb()
        assert frames[-1] == 100.0
        assert widget.pending == {}
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_pulse_driver_cancels_on_unmap_and_resumes_on_map() -> None:
    widget = _FakeWidget(viewable=True)
    phases: list[float] = []
    pulse = motion_tk.PulseDriver(widget, phases.append)
    motion_tk.set_reduced_motion_override(False)
    try:
        pulse.set_active(True)
        assert len(widget.pending) == 1
        widget.fire("<Unmap>")
        assert widget.pending == {}
        assert phases[-1] == 0.0
        assert pulse.active is True

        widget.fire("<Map>")
        assert len(widget.pending) == 1
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_agent_island_update_state_dedups_unchanged_snapshot() -> None:
    island = AgentIslandWindow.__new__(AgentIslandWindow)
    island._closed = False
    island._visible = True
    island._expanded = False
    island._pinned = False
    island._dragged = False
    island._last_subagent_count = 0
    island._last_state_sig = None
    island._current_size = (200, 32)
    island._morph_anim = SimpleNamespace(is_running=False, stop=MagicMock())
    island._pulse = SimpleNamespace(set_active=MagicMock())
    island._redraw = MagicMock()
    island.hide = MagicMock()

    now = datetime.now(UTC)
    snap = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                agent_id="codex",
                label="Codex",
                phase="running",
                source="process_active",
                session_key="s1",
                started_at=now,
                updated_at=now,
            ),
        ),
    )
    with patch("token_plan_monitor.ui_tk.agent_island._r.compute_target_geometry", return_value=(200, 32, 0, 0)):
        island.update_state(snap, enabled=True, show_idle=True)
        assert island._redraw.call_count == 1
        island.update_state(snap, enabled=True, show_idle=True)
        assert island._redraw.call_count == 1


def test_quota_card_quantizes_refresh_button_hover_colors() -> None:
    seen_fills: list[str] = []
    card = QuotaCard.__new__(QuotaCard)
    card.colors = dict(LIGHT.colors)
    card.scale = 1.0
    card.phase = 0.0
    card._refresh_rect = None
    card._refresh_center = None
    card._card_hovered = True
    card._refresh_hovered = False
    card._refresh_pressed = False
    card._refresh_reveal_anim = SimpleNamespace(is_running=False)
    card._refresh_reveal_t = 1.0
    card._refresh_hover_driver = SimpleNamespace(
        _hover_anim=SimpleNamespace(is_running=True),
        _press_anim=SimpleNamespace(is_running=False),
    )
    card._refresh_press_t = 0.0
    card._pill_images = []
    card.create_image = lambda *_a, **_kw: 1

    def fake_pill(w, h, *, fill, **_kw):
        seen_fills.append(fill)
        return object()

    with (
        patch("token_plan_monitor.ui_tk.quota_card.card_is_refreshing", return_value=False),
        patch("token_plan_monitor.ui_tk.quota_card.pill_photo", side_effect=fake_pill),
        patch("token_plan_monitor.ui_tk.quota_card.refresh_icon_image", return_value=object()),
        patch("token_plan_monitor.ui_tk.quota_card.ImageTk.PhotoImage", return_value=object()),
    ):
        for step in range(21):
            card._refresh_hover_t = step / 20.0
            card._draw_refresh_button(100.0, 20.0)

    assert len(set(seen_fills)) <= 6


def test_chart_and_segment_motion_dedups_repeated_hover() -> None:
    t0 = datetime.now(UTC)
    s1 = SimpleNamespace(queried_at=t0, used_percent=10.0, display_text="10%")
    s2 = SimpleNamespace(queried_at=t0 + timedelta(minutes=5), used_percent=20.0, display_text="20%")

    hc = HistoryChart.__new__(HistoryChart)
    hc.scale = 1.0
    hc._gutter = 40
    hc.unit_label = "%"
    hc._hovered_sample_key = None
    hc._crosshair_visible = False
    hc._crosshair_anim = SimpleNamespace(snap=MagicMock(), animate_to=MagicMock(), stop=MagicMock())
    hc.itemconfigure = MagicMock()
    hc.winfo_rootx = lambda: 0
    hc._tooltip = SimpleNamespace(winfo_exists=lambda: True)
    hc._show_tooltip = MagicMock()
    hc.geometry = SimpleNamespace(
        samples=(s1, s2),
        sample_xs=(0.0, 200.0),
        range_start=t0,
        range_end=t0 + timedelta(minutes=5),
        plot_width=200.0,
        plot_height=100.0,
    )

    with patch("token_plan_monitor.ui_tk.history_chart_view.history_tooltip_lines", side_effect=lambda s, _u: (s.display_text,)):
        hc._on_motion(SimpleNamespace(x=42, y=50, y_root=100))
        hc._on_motion(SimpleNamespace(x=43, y=51, y_root=101))
        assert hc._show_tooltip.call_count == 1
        hc._on_motion(SimpleNamespace(x=238, y=50, y_root=100))
        assert hc._show_tooltip.call_count == 2

    mc = MeteredChartCanvas.__new__(MeteredChartCanvas)
    mc.scale = 1.0
    mc._gutter = 40
    mc._x_scale = 1.0
    mc._hovered_item_key = None
    mc._crosshair_item = None
    mc._crosshair_visible = False
    mc._crosshair_anim = SimpleNamespace(snap=MagicMock(), animate_to=MagicMock(), stop=MagicMock())
    mc._tooltip = SimpleNamespace(winfo_exists=lambda: True)
    mc._show_tooltip = MagicMock()
    mc.geometry = SimpleNamespace(
        metric_key="cost",
        cost_bars=(
            SimpleNamespace(x=10.0, y=20.0, width=16.0, height=40.0, tooltip_lines=("a",)),
            SimpleNamespace(x=100.0, y=10.0, width=16.0, height=50.0, tooltip_lines=("b",)),
        ),
        token_bars=(),
        rate_points=(SimpleNamespace(x=10.0, y=20.0, rate=0.5, tooltip_lines=("r",)),),
    )

    mc._on_motion(SimpleNamespace(x=58, y=50, x_root=100, y_root=100))
    mc._on_motion(SimpleNamespace(x=59, y=51, x_root=101, y_root=101))
    assert mc._show_tooltip.call_count == 1
    mc._on_motion(SimpleNamespace(x=148, y=50, x_root=200, y_root=100))
    assert mc._show_tooltip.call_count == 2

    seg = StackedBreakdownBar.__new__(StackedBreakdownBar)
    seg._segments = [(0.0, 50.0, "A"), (50.0, 100.0, "B")]
    seg._hovered_segment_idx = None
    seg._tooltip = SimpleNamespace(winfo_exists=lambda: True)
    seg._show_tooltip = MagicMock()

    seg._on_motion(SimpleNamespace(x=10, x_root=100, y_root=100))
    seg._on_motion(SimpleNamespace(x=20, x_root=110, y_root=100))
    assert seg._show_tooltip.call_count == 1
    seg._on_motion(SimpleNamespace(x=60, x_root=150, y_root=100))
    assert seg._show_tooltip.call_count == 2
