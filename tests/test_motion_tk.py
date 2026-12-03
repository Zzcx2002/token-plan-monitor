"""Tests for lightweight Windows Tk motion primitives (motion_tk.py)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from token_plan_monitor.ui_tk import motion as motion_tk


class _FakeWidget:
    def __init__(self, *, viewable: bool = True):
        self._exists = True
        self._viewable = viewable
        self._seq = 0
        self.pending: dict[str, object] = {}
        self.destroy_handlers: list = []

    def bind(self, sequence, func, add=None):
        if sequence == "<Destroy>":
            self.destroy_handlers.append(func)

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

    def destroy(self):
        self._exists = False
        event = SimpleNamespace(widget=self)
        for cb in list(self.destroy_handlers):
            cb(event)


def test_cubic_bezier_endpoints_and_monotonicity():
    for fn in (motion_tk.ease_enter, motion_tk.ease_move, motion_tk.ease_press, motion_tk.ease_in_out):
        assert fn(0.0) == pytest.approx(0.0, abs=1e-6)
        assert fn(1.0) == pytest.approx(1.0, abs=1e-6)
        samples = [fn(i / 20.0) for i in range(21)]
        for a, b in zip(samples, samples[1:]):
            assert b >= a - 1e-6


def test_reduced_motion_and_suppress_transitions_snap_synchronously():
    widget = _FakeWidget()
    frames: list[float] = []
    anim = motion_tk.ValueAnimator(widget, frames.append, duration_ms=180, initial=0.0)

    motion_tk.set_reduced_motion_override(True)
    try:
        anim.animate_to(100.0)
        assert frames == [100.0]
        assert widget.pending == {}

        pulse_phases: list[float] = []
        pulse = motion_tk.PulseDriver(widget, pulse_phases.append)
        pulse.set_active(True)
        assert pulse.active is False
        assert widget.pending == {}
    finally:
        motion_tk.set_reduced_motion_override(None)

    frames.clear()
    with motion_tk.suppress_transitions():
        anim.animate_to(25.0)
    assert frames == [25.0]
    assert widget.pending == {}


def test_value_animator_retargets_and_cleans_up_on_destroy():
    widget = _FakeWidget()
    frames: list[float] = []
    anim = motion_tk.ValueAnimator(widget, frames.append, duration_ms=200, initial=0.0)

    motion_tk.set_reduced_motion_override(False)
    try:
        anim.animate_to(100.0)
        assert len(widget.pending) == 1
        # Simulate mid-flight current value and interrupt with a new target
        anim.current = 42.0
        anim.animate_to(80.0)
        assert len(widget.pending) == 1
        assert anim._start == pytest.approx(42.0)
        assert anim.target == pytest.approx(80.0)

        # Destroy widget: pending timer must be cancelled
        widget.destroy()
        assert widget.pending == {}
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_pulse_driver_pauses_when_hidden_and_cleans_up_on_destroy():
    widget = _FakeWidget(viewable=False)
    phases: list[float] = []
    pulse = motion_tk.PulseDriver(widget, phases.append)

    motion_tk.set_reduced_motion_override(False)
    try:
        pulse.set_active(True)
        assert pulse.active is True
        # Initial tick ran with viewable=False -> phase 0.0, rescheduled
        assert phases[-1] == 0.0
        assert len(widget.pending) == 1

        widget.destroy()
        assert pulse.active is False
        assert widget.pending == {}
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_shake_widget_rapid_retrigger_preserves_original_padx():
    class _GridWidget(_FakeWidget):
        def __init__(self):
            super().__init__()
            self.padx = (6, 6)

        def winfo_manager(self):
            return "grid"

        def grid_info(self):
            return {"padx": self.padx}

        def grid_configure(self, **kwargs):
            if "padx" in kwargs:
                self.padx = kwargs["padx"]

    w = _GridWidget()
    motion_tk.set_reduced_motion_override(False)
    try:
        motion_tk.shake_widget(w, distance=4, duration_ms=120)
        # Trigger first step -> padx becomes (2, 10)
        cb = list(w.pending.values())[0]
        w.pending.clear()
        cb()
        assert w.padx == (2, 10)

        # Rapid second trigger mid-shake must reuse original (6, 6), not (2, 10)
        motion_tk.shake_widget(w, distance=4, duration_ms=120)
        assert w._motion_shake[0:2] == (6, 6)
        while w.pending:
            cb = list(w.pending.values())[0]
            w.pending.clear()
            cb()
        assert w.padx == (6, 6)
        assert w._motion_shake is None
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_agent_island_pulse_updates_dot_without_full_redraw():
    from token_plan_monitor.core.appearance import LIGHT
    from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow

    island = AgentIslandWindow.__new__(AgentIslandWindow)
    island._visible = True
    island._closed = False
    island.colors = LIGHT.colors
    island._pulse_dots = [(42, LIGHT.colors["accent"])]
    configured: list[tuple[int, str]] = []
    island.canvas = SimpleNamespace(
        itemconfigure=lambda item_id, **kw: configured.append((item_id, kw["fill"]))
    )
    island._redraw = lambda: (_ for _ in ()).throw(AssertionError("_redraw must not run on pulse"))

    island._on_pulse_frame(0.5)
    assert len(configured) == 1
    assert configured[0][0] == 42
    assert configured[0][1] != LIGHT.colors["accent"]


def test_agent_island_wave_bars_update_coords_without_full_redraw():
    from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow
    from token_plan_monitor.core.appearance import LIGHT

    island = AgentIslandWindow.__new__(AgentIslandWindow)
    island._visible = True
    island._closed = False
    island.colors = LIGHT.colors
    island._pulse_dots = []
    island._wave_bars = [(10, 14.0, 16.0, 5.0, 0), (11, 18.0, 16.0, 5.0, 1), (12, 22.0, 16.0, 5.0, 2)]
    coord_calls: list[tuple[int, float, float, float, float]] = []
    island.canvas = SimpleNamespace(
        coords=lambda item_id, x1, y1, x2, y2: coord_calls.append((item_id, x1, y1, x2, y2))
    )
    island._redraw = lambda: (_ for _ in ()).throw(AssertionError("_redraw must not run on wave pulse"))

    island._on_pulse_frame(0.25)
    assert len(coord_calls) == 3
    assert [c[0] for c in coord_calls] == [10, 11, 12]
    assert all(c[2] < 16.0 < c[4] for c in coord_calls)


def test_fade_in_window_interpolates_cancels_and_respects_reduced_motion():
    class _FakeWin(_FakeWidget):
        def __init__(self):
            super().__init__()
            self.alphas: list[float] = []

        def attributes(self, name, value=None):
            if name == "-alpha" and value is not None:
                self.alphas.append(float(value))

    win = _FakeWin()
    motion_tk.set_reduced_motion_override(False)
    try:
        motion_tk.fade_in_window(win, duration_ms=120, start_alpha=0.0)
        assert win.alphas[0] == pytest.approx(0.0)
        assert len(win.pending) == 1

        # Re-entry cancels prior timer and starts cleanly without leaking timers.
        motion_tk.fade_in_window(win, duration_ms=120, start_alpha=0.2)
        assert len(win.pending) == 1
        motion_tk.cancel_window_fade(win)
        assert win.pending == {}

        win.destroy()
        assert win.pending == {}
    finally:
        motion_tk.set_reduced_motion_override(None)

    # Reduced motion and suppress_transitions snap synchronously to 1.0.
    win2 = _FakeWin()
    motion_tk.set_reduced_motion_override(True)
    try:
        motion_tk.fade_in_window(win2, duration_ms=120, start_alpha=0.0)
        assert win2.alphas == [1.0]
        assert win2.pending == {}
    finally:
        motion_tk.set_reduced_motion_override(None)

    win3 = _FakeWin()
    with motion_tk.suppress_transitions():
        motion_tk.fade_in_window(win3, duration_ms=120, start_alpha=0.0)
    assert win3.alphas == [1.0]
    assert win3.pending == {}


def test_value_animator_is_running_false_only_after_completion():
    widget = _FakeWidget()
    states: list[tuple[float, bool]] = []
    anim = motion_tk.ValueAnimator(widget, lambda v: states.append((v, anim.is_running)), duration_ms=100, initial=0.0)
    motion_tk.set_reduced_motion_override(False)
    try:
        anim.animate_to(1.0)
        # Frame 0 must still have is_running == True so callers don't clear morph state prematurely
        assert states[0][1] is True
        assert anim.is_running is True
        anim.snap(1.0)
        assert states[-1] == (1.0, False)
        assert anim.is_running is False
    finally:
        motion_tk.set_reduced_motion_override(None)
