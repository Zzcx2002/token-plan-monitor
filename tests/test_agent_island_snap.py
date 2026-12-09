"""Tests for Windows Dynamic Island magnetic top-center snap and UI smoothness."""
from __future__ import annotations

import ctypes
import tkinter as tk
from datetime import UTC, datetime, timedelta
from math import pi, sin
from types import SimpleNamespace

import pytest

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
from token_plan_monitor.core.appearance import LIGHT
from token_plan_monitor.ui_tk import agent_island as island_mod
from token_plan_monitor.ui_tk import agent_island_renderer as renderer_mod
from token_plan_monitor.ui_tk import motion as motion_tk
from token_plan_monitor.ui_tk import win32_display
from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow
from token_plan_monitor.ui_tk.agent_island_snap import (
    SNAP_PULL_FACTOR,
    TOP_MARGIN_DP,
    clamp_island_position,
    evaluate_top_center_snap,
    resolve_island_position,
)
from token_plan_monitor.ui_tk.popup_agents import tick_popup_agent_clocks
from token_plan_monitor.ui_tk.tk_surfaces import mix_color


class _FakeWidget:
    def __init__(self, *, exists: bool = True, viewable: bool = True) -> None:
        self._exists = exists
        self._viewable = viewable
        self._seq = 0
        self.pending: dict[str, object] = {}
        self.geometries: list[str] = []
        self._x = 0
        self._y = 0
        self._rounded_radius = 16
        self._rounded_region_key = None

    def bind(self, _seq, _func, add=None):
        return None

    def winfo_exists(self) -> bool:
        return self._exists

    def winfo_viewable(self) -> bool:
        return self._viewable

    def winfo_x(self) -> int:
        return self._x

    def winfo_y(self) -> int:
        return self._y

    def geometry(self, spec: str | None = None) -> str:
        if spec is not None:
            self.geometries.append(spec)
            if "+" in spec:
                parts = spec.split("+")
                if len(parts) >= 3:
                    self._x, self._y = int(parts[-2]), int(parts[-1])
        return f"+{self._x}+{self._y}"

    def after(self, _delay_ms, callback):
        self._seq += 1
        token = f"after-{self._seq}"
        self.pending[token] = callback
        return token

    def after_idle(self, callback):
        return self.after(0, callback)

    def after_cancel(self, token):
        self.pending.pop(token, None)

    def attributes(self, *_args):
        return None

    def deiconify(self):
        self._viewable = True

    def withdraw(self):
        self._viewable = False


def _make_stub_island(
    *,
    pos: tuple[int | None, int | None] = (None, None),
    size: tuple[int, int] = (200, 32),
    compact_size: tuple[int, int] = (200, 32),
    expanded: bool = False,
    scale: float = 1.0,
) -> tuple[AgentIslandWindow, list[tuple[int | None, int | None]], list[bool]]:
    saved: list[tuple[int | None, int | None]] = []
    redraws: list[bool] = []
    win = _FakeWidget()
    canvas = _FakeWidget()
    root = _FakeWidget()

    island = AgentIslandWindow.__new__(AgentIslandWindow)
    island.root = root
    island.window = win
    island.canvas = canvas
    island.colors = LIGHT.colors
    island.scale = scale
    island.on_open = lambda: None
    island.on_open_settings = None
    island.on_hide = None
    island.on_save_position = lambda x, y: saved.append((x, y))
    island._pos = pos
    island._drag_press = None
    island._dragged = False
    island._visible = True
    island._closed = False
    island._menu_open = False
    island._expanded = expanded
    island._pinned = False
    island._show_enabled = True
    island._show_idle = False
    island._hover_enter_after = None
    island._hover_leave_after = None
    island._region_after = None
    island._action_rects = {}
    island._footer_action_meta = {}
    island._hover_action = None
    island._last_snapshot = AgentActivitySnapshot()
    island._current_size = size
    island._last_compact_size = compact_size
    island._current_pos = (pos[0], pos[1]) if (pos[0] is not None and pos[1] is not None) else (860, 10)
    win._x, win._y = island._current_pos
    island._morph_progress = 0.0
    island._morph_from_val = 0.0
    island._morph_to_val = 0.0
    island._morph_from_radius = 16.0
    island._morph_from_size = None
    island._morph_target_size = None
    island._anchor_cx = None
    island._anchor_top = None
    island._pulse_phase = 0.0
    island._pulse_dots = []
    island._wave_bars = []
    island._elapsed_items = []
    island._snap_engaged = False
    island._snap_strength = 0.0
    island._snap_eval = None
    island._snap_from_pos = None
    island._snap_to_pos = None
    island._press_snap_target = None
    island._badge_flash = 0.0
    island._last_subagent_count = 0
    island._morph_anim = motion_tk.ValueAnimator(canvas, island._on_morph_frame, duration_ms=180, initial=0.0)
    island._snap_anim = motion_tk.ValueAnimator(
        canvas, island._on_snap_frame, duration_ms=160, easing=motion_tk.ease_snap, initial=1.0,
    )
    island._badge_flash_anim = motion_tk.ValueAnimator(
        canvas, island._on_badge_flash_frame, duration_ms=220, easing=motion_tk.ease_enter, initial=0.0,
    )
    island._pulse = motion_tk.PulseDriver(canvas, island._on_pulse_frame)
    island._redraw = lambda: redraws.append(True)
    return island, saved, redraws


def test_snap_enter_exit_hysteresis_and_pull_damping():
    work = (0, 0, 1920, 1040)
    w, h, compact_w = 200, 32, 200
    dock_x = 860
    dock_y = TOP_MARGIN_DP

    # Outside horizontal enter band (dx=64 > 56): not engaged
    ev_out = evaluate_top_center_snap(dock_x + 64, dock_y, w, h, compact_w, work, 1.0, was_engaged=False)
    assert not ev_out.engaged
    assert ev_out.strength == 0.0
    assert (ev_out.display_x, ev_out.display_y) == (dock_x + 64, dock_y)

    # Inside enter band (dx=40 <= 56, dy=30 <= 44): engaged with 0.20 rubber-band pull
    ev_in = evaluate_top_center_snap(dock_x + 40, dock_y + 30, w, h, compact_w, work, 1.0, was_engaged=False)
    assert ev_in.engaged
    assert ev_in.dock_x == dock_x
    assert ev_in.dock_y == dock_y
    assert ev_in.dock_cx == pytest.approx(960.0)
    assert ev_in.display_x == round(dock_x + 40 * SNAP_PULL_FACTOR)
    assert ev_in.display_y == round(dock_y + 30 * SNAP_PULL_FACTOR)
    assert 0.35 <= ev_in.strength <= 1.0

    # Hysteresis band (dx=68: between 56 enter and 76 exit)
    assert not evaluate_top_center_snap(dock_x + 68, dock_y, w, h, compact_w, work, 1.0, was_engaged=False).engaged
    ev_hold = evaluate_top_center_snap(dock_x + 68, dock_y, w, h, compact_w, work, 1.0, was_engaged=True)
    assert ev_hold.engaged
    assert ev_hold.strength >= 0.35

    # Beyond exit band (dx=80 > 76): disengages
    ev_exit = evaluate_top_center_snap(dock_x + 80, dock_y, w, h, compact_w, work, 1.0, was_engaged=True)
    assert not ev_exit.engaged
    assert ev_exit.strength == 0.0

    # Vertical hysteresis (dy=54: between 44 enter and 62 exit)
    assert not evaluate_top_center_snap(dock_x, dock_y + 54, w, h, compact_w, work, 1.0, was_engaged=False).engaged
    assert evaluate_top_center_snap(dock_x, dock_y + 54, w, h, compact_w, work, 1.0, was_engaged=True).engaged
    assert not evaluate_top_center_snap(dock_x, dock_y + 66, w, h, compact_w, work, 1.0, was_engaged=True).engaged


def test_snap_catches_top_bezel_drag_and_scales_with_dpi():
    work = (0, 20, 1920, 1080)
    # Dragged hard up against screen top bezel (raw_y = top - 30)
    ev = evaluate_top_center_snap(860, -10, 200, 32, 200, work, 1.0, was_engaged=False)
    assert ev.engaged
    assert ev.display_y >= work[1]

    # At 2x DPI, horizontal enter threshold doubles (112px)
    ev_2x = evaluate_top_center_snap(860 + 100, 20 + 20, 200, 32, 200, work, 2.0, was_engaged=False)
    assert ev_2x.engaged
    ev_exact = evaluate_top_center_snap(860, 20 + 20, 200, 32, 200, work, 2.0, was_engaged=False)
    assert ev_exact.strength == pytest.approx(1.0)
    assert ev_exact.strength > ev_2x.strength >= 0.35


def test_snap_multi_monitor_coords_clamp_and_resolve():
    left_sec = (-1920, 0, 0, 1040)
    ev_sec = evaluate_top_center_snap(-1140, 15, 360, 180, 200, left_sec, 1.0, was_engaged=False, is_primary=False)
    assert ev_sec.engaged
    assert not ev_sec.is_primary
    assert ev_sec.dock_cx == pytest.approx(-960.0)
    assert ev_sec.dock_x == -1140
    assert ev_sec.compact_dock_x == -1060
    assert ev_sec.dock_y == TOP_MARGIN_DP

    assert clamp_island_position(-2100, -50, 200, 32, left_sec) == (-1920, 0)
    assert clamp_island_position(50, 1200, 200, 32, left_sec) == (-200, 1008)

    # resolve_island_position: anchor > saved pos > top-center
    assert resolve_island_position(
        (100, 100), -960.0, 10, use_anchor=True, w=360, h=180, work_area=left_sec, scale=1.0,
    ) == (-1140, 10)
    assert resolve_island_position(
        (-1060, 10), None, None, use_anchor=False, w=200, h=32, work_area=left_sec, scale=1.0,
    ) == (-1060, 10)
    assert resolve_island_position(
        (None, None), None, None, use_anchor=False, w=200, h=32, work_area=(0, 0, 1920, 1080), scale=1.0,
    ) == (860, 10)


def test_monitor_info_for_point_and_work_area_fallback(monkeypatch):
    def fake_monitor_from_point(pt, _flags):
        if pt.x < -5000:
            return 0
        return 2 if pt.x < 0 else 1

    def fake_get_monitor_info(handle, info_ptr):
        info = ctypes.cast(info_ptr, ctypes.POINTER(win32_display.MONITORINFO)).contents
        if handle == 1:
            info.rcWork = win32_display.RECT(0, 0, 1920, 1040)
            info.dwFlags = win32_display.MONITORINFOF_PRIMARY
            return 1
        if handle == 2:
            info.rcWork = win32_display.RECT(-1920, 0, 0, 1040)
            info.dwFlags = 0
            return 1
        return 0

    monkeypatch.setattr(win32_display, "_POINT_WORK_AREA_USER", None)
    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(
            user32=SimpleNamespace(
                MonitorFromPoint=fake_monitor_from_point,
                GetMonitorInfoW=fake_get_monitor_info,
            )
        ),
        raising=False,
    )
    assert win32_display.monitor_info_for_point(500, 20) == ((0, 0, 1920, 1040), True)
    assert win32_display.monitor_info_for_point(-500, 20) == ((-1920, 0, 0, 1040), False)
    assert win32_display.monitor_info_for_point(-9999, 20) is None

    monkeypatch.setattr(win32_display, "window_work_area", lambda _w: (0, 0, 1280, 720))
    assert win32_display.work_area_for_point(SimpleNamespace(), -9999, 20) == ((0, 0, 1280, 720), True)


def test_agent_island_drag_snap_primary_glides_without_redraw_and_saves_none(monkeypatch):
    monkeypatch.setattr(island_mod, "work_area_for_point", lambda _w, _x, _y: ((0, 0, 1920, 1040), True))
    island, saved, redraws = _make_stub_island(pos=(400, 200))

    motion_tk.set_reduced_motion_override(False)
    try:
        island._on_press(SimpleNamespace(x_root=500, y_root=216))
        # Drag near primary top-center (dock_x=860, dock_y=10) -> raw=(880, 20)
        island._on_drag(SimpleNamespace(x_root=980, y_root=36))
        assert island._snap_engaged is True
        assert len(redraws) == 1
        assert island._current_pos == (864, 12)

        # Dragging further inside snap zone must not redraw again
        island._on_drag(SimpleNamespace(x_root=970, y_root=30))
        assert island._snap_engaged is True
        assert len(redraws) == 1

        # Release: clears cue (1 redraw), starts glide, saves (None, None)
        island._on_release(SimpleNamespace(x=10, y=10))
        assert island._snap_engaged is False
        assert island._pos == (None, None)
        assert saved == [(None, None)]
        assert island._anchor_cx == pytest.approx(960.0)
        assert island._anchor_top == 10
        assert len(redraws) == 2
        assert island._snap_anim.is_running is True

        # Glide frames must ONLY update window geometry, zero redraws
        redraws_before_glide = len(redraws)
        island._on_snap_frame(0.5)
        island._snap_anim.stop()
        island._on_snap_frame(1.0)
        assert len(redraws) == redraws_before_glide
        assert island._current_pos == (860, 10)
        assert island.window.geometries[-1] == "+860+10"
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_agent_island_drag_snap_secondary_and_unsnapped_clamp(monkeypatch):
    def fake_work_area(_w, x, _y):
        return ((-1920, 0, 0, 1040), False) if x < 0 else ((0, 0, 1920, 1040), True)

    monkeypatch.setattr(island_mod, "work_area_for_point", fake_work_area)
    motion_tk.set_reduced_motion_override(True)
    try:
        # Expanded island dragged to secondary monitor top-center -> persists compact_dock_x
        island, saved, _ = _make_stub_island(
            pos=(-1500, 200), size=(360, 180), compact_size=(200, 32), expanded=True,
        )
        island._on_press(SimpleNamespace(x_root=-1320, y_root=250))
        island._on_drag(SimpleNamespace(x_root=-960, y_root=65))  # raw_x = -1140, raw_y = 15
        assert island._snap_engaged is True
        island._on_release(SimpleNamespace(x=10, y=10))
        assert saved == [(-1060, 10)]
        assert island._pos == (-1060, 10)
        assert island._current_pos == (-1140, 10)

        # Unsnapped drag outside top-left bounds clamps smoothly back inside work area
        island2, saved2, _ = _make_stub_island(pos=(300, 200))
        island2._on_press(SimpleNamespace(x_root=400, y_root=216))
        island2._on_drag(SimpleNamespace(x_root=200, y_root=-30))  # raw=(100, -46) -> outside primary top
        assert island2._snap_engaged is False
        island2._on_release(SimpleNamespace(x=10, y=10))
        assert saved2 == [(100, 0)]
        assert island2._current_pos == (100, 0)
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_agent_island_startup_point_work_area_snap_and_reclamp(monkeypatch):
    queries: list[tuple[int, int]] = []

    def fake_work_area(_w, x, y):
        queries.append((x, y))
        return ((-1920, 0, 0, 1040), False) if x < 0 else ((0, 0, 1920, 1040), True)

    monkeypatch.setattr(island_mod, "work_area_for_point", fake_work_area)
    monkeypatch.setattr(island_mod, "set_rounded_region", lambda *_a, **_kw: None)
    motion_tk.set_reduced_motion_override(True)
    try:
        island, saved, _ = _make_stub_island(pos=(-1060, 10))
        island._current_pos = None
        island._ensure_positioned(200, 32, 16)
        assert queries[-1] == (-960, 26)
        assert island._current_pos == (-1060, 10)

        # snap_to_top_center on secondary monitor keeps secondary compact_dock_x
        island._current_pos = (-1500, 300)
        island.snap_to_top_center()
        assert island._current_pos == (-1060, 10)
        assert saved[-1] == (-1060, 10)

        # reclamp on primary monitor with (None, None) re-centers to new resolution
        island._pos = (None, None)
        island._anchor_cx = 960.0
        island._anchor_top = 10
        island._current_pos = (860, 10)
        monkeypatch.setattr(island_mod, "window_work_area", lambda _w: (0, 0, 2560, 1400))
        monkeypatch.setattr(island_mod, "work_area_for_point", lambda _w, _x, _y: ((0, 0, 2560, 1400), True))
        island.reclamp()
        assert island._current_pos == (1180, 10)
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_agent_island_tick_clock_inplace_and_width_change_fallback():
    island, _, redraws = _make_stub_island()
    configured: list[tuple[int, str]] = []
    island.canvas = SimpleNamespace(
        itemconfigure=lambda item_id, **kw: configured.append((item_id, kw["text"])),
    )
    started = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)
    island._elapsed_items = [(77, started, "00:08")]

    # Same second -> 0 work
    island.tick_clock(started + timedelta(seconds=8))
    assert configured == []
    assert redraws == []

    # Normal +1s increment (same char length) -> O(1) in-place update, zero redraw
    island.tick_clock(started + timedelta(seconds=9))
    assert configured == [(77, "00:09")]
    assert redraws == []
    assert island._elapsed_items[0][2] == "00:09"

    # Width-class transition 59:59 (len 5) -> 1h00 (len 4) falls back to _redraw
    island._elapsed_items = [(77, started, "59:59")]
    island.tick_clock(started + timedelta(hours=1))
    assert len(redraws) == 1


def test_wave_phase_continuous_and_waiting_approval_pulse_dot(monkeypatch):
    lines: list[tuple[float, float, float, float]] = []
    ovals: list[tuple[float, float, float, float, str]] = []
    images: list[tuple[float, float]] = []
    masters: list[object] = []

    fake_canvas = SimpleNamespace(
        create_line=lambda x1, y1, x2, y2, **_kw: (lines.append((x1, y1, x2, y2)), len(lines))[1],
        create_oval=lambda x1, y1, x2, y2, **kw: (ovals.append((x1, y1, x2, y2, kw["fill"])), 100 + len(ovals))[1],
        create_image=lambda x, y, **_kw: (images.append((x, y)), 200 + len(images))[1],
    )
    monkeypatch.setattr(
        renderer_mod.ImageTk,
        "PhotoImage",
        lambda img, master=None: (masters.append(master), SimpleNamespace(img=img, master=master))[1],
    )

    win = SimpleNamespace(
        scale=1.0,
        colors=LIGHT.colors,
        canvas=fake_canvas,
        _pulse_phase=0.37,
        _wave_bars=[],
        _pulse_dots=[],
        _icon_images=[],
    )
    renderer_mod.draw_phase_indicator(win, 15.0, 16.0, "running", size=12.0, surface=LIGHT.colors["card_top"])
    assert len(win._wave_bars) == 3
    max_half_h = 10.5 / 2.0
    for idx, (_x1, y1, _x2, y2) in enumerate(lines):
        expected_hh = max(1.5, max_half_h * (0.36 + 0.64 * (0.5 + 0.5 * sin(2.0 * pi * 0.37 + idx * 2.094))))
        assert (y2 - y1) / 2.0 == pytest.approx(expected_hh, abs=1e-6)

    row_bg = "#FFF4E5"
    renderer_mod.draw_phase_indicator(win, 15.0, 16.0, "waiting_approval", size=12.0, surface=row_bg)
    assert len(win._pulse_dots) == 1
    assert len(ovals) == 2
    assert ovals[1][4] == row_bg
    inner_r = 12 * 0.34
    assert ovals[1][:4] == pytest.approx((15.0 - inner_r, 16.0 - inner_r, 15.0 + inner_r, 16.0 + inner_r))
    halo_id, halo_base, stored_bg = win._pulse_dots[0]
    assert halo_id == 101
    assert stored_bg == row_bg
    assert len(win._icon_images) == 1
    assert masters == [fake_canvas]

    configured: list[tuple[int, str]] = []
    pulse_win = SimpleNamespace(
        _visible=True,
        _closed=False,
        colors=LIGHT.colors,
        _pulse_dots=[(halo_id, halo_base, row_bg), (999, LIGHT.colors["accent"])],
        _wave_bars=[],
        canvas=SimpleNamespace(itemconfigure=lambda item_id, **kw: configured.append((item_id, kw["fill"]))),
    )
    renderer_mod.apply_pulse_frame(pulse_win, 0.5)
    default_surface = LIGHT.colors.get("island_surface", LIGHT.colors["card_top"])
    assert configured == [
        (halo_id, mix_color(halo_base, row_bg, 0.45 * 0.5)),
        (999, mix_color(LIGHT.colors["accent"], default_surface, 0.45 * 0.5)),
    ]


def test_update_state_morphs_on_size_change_and_triggers_badge_flash(monkeypatch):
    monkeypatch.setattr(island_mod, "work_area_for_point", lambda _w, _x, _y: ((0, 0, 1920, 1040), True))
    monkeypatch.setattr(renderer_mod, "compute_target_geometry", lambda _win: (260, 32, 16))
    island, _, _ = _make_stub_island(pos=(700, 40), size=(200, 32), compact_size=(200, 32))
    island._last_subagent_count = 0

    now = datetime.now(UTC)
    parent = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="hook",
        session_key="p1", started_at=now, updated_at=now,
    )
    sub = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="hook",
        session_key="s1", started_at=now, updated_at=now,
        is_subagent=True, parent_session_id="p1", subagent_type="Explore",
    )
    snap = AgentActivitySnapshot(sessions=(parent, sub))

    motion_tk.set_reduced_motion_override(False)
    try:
        island.update_state(snap, enabled=True, show_idle=False)
        assert island._morph_anim.is_running is True
        assert island._morph_from_size == (200, 32)
        assert island._morph_target_size == (260, 32)
        assert island._anchor_cx == pytest.approx(800.0)
        assert island._anchor_top == 40
        assert island._badge_flash_anim.is_running is True
        assert island._badge_flash > 0.0
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_tick_popup_agent_clocks_inplace_visibility_and_tclerror():
    started = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)
    s1 = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="hook",
        session_key="p1", detail="Editing", started_at=started, updated_at=started,
    )
    s2 = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="hook",
        session_key="s1", detail="Searching", started_at=started, updated_at=started, is_subagent=True,
    )

    class _FakeLabel:
        def __init__(self, text: str, *, fail: bool = False) -> None:
            self.text = text
            self.fail = fail
            self.calls: list[str] = []

        def winfo_exists(self) -> bool:
            return True

        def configure(self, **kw) -> None:
            if self.fail:
                raise tk.TclError("destroyed")
            self.text = kw["text"]
            self.calls.append(self.text)

    lbl1 = _FakeLabel("  执行中 · Editing · 00:05 · Hook 精确")
    lbl2 = _FakeLabel("执行中 · Searching · 00:05 · Hook 精确")
    broken = _FakeLabel("执行中 · Searching · 00:05 · Hook 精确", fail=True)
    popup = _FakeWidget(viewable=False)
    app = SimpleNamespace(
        popup=popup,
        _agent_elapsed_bindings=[
            (lbl1, s1, "  ", lbl1.text),
            (lbl2, s2, "", lbl2.text),
            (broken, s2, "", broken.text),
        ],
    )

    # Hidden popup -> skips all label updates
    tick_popup_agent_clocks(app, started + timedelta(seconds=6))
    assert lbl1.calls == []
    assert lbl2.calls == []

    # Visible popup -> updates in-place, tolerates TclError on destroyed label
    popup._viewable = True
    tick_popup_agent_clocks(app, started + timedelta(seconds=6))
    assert lbl1.text == "  执行中 · Editing · 00:06 · Hook 精确"
    assert lbl2.text == "执行中 · Searching · 00:06 · Hook 精确"
    assert len(lbl1.calls) == 1

    # Same second -> no redundant configure
    tick_popup_agent_clocks(app, started + timedelta(seconds=6))
    assert len(lbl1.calls) == 1


def _running_snapshot() -> AgentActivitySnapshot:
    now = datetime.now(UTC)
    return AgentActivitySnapshot(
        sessions=(
            AgentSession(
                agent_id="claude_code", label="Claude Code", phase="running", source="hook",
                session_key="p1", started_at=now, updated_at=now,
            ),
        )
    )


def test_morph_settles_mid_entrance_and_post_snap_glide(monkeypatch):
    monkeypatch.setattr(island_mod, "work_area_for_point", lambda _w, _x, _y: ((0, 0, 1920, 1040), True))
    monkeypatch.setattr(renderer_mod, "compute_target_geometry", lambda _win: (360, 180, 14))
    snap = _running_snapshot()
    motion_tk.set_reduced_motion_override(False)
    try:
        # 1. _set_expanded(True) mid-entrance-slide-in settles to target y instead of latching ty-8
        island, _, _ = _make_stub_island(pos=(700, 40), size=(200, 32), compact_size=(200, 32))
        island._visible = False
        island.update_state(snap, enabled=True, show_idle=False)
        assert island._snap_anim.is_running is True
        assert island._current_pos == (700, 32)
        assert island._snap_to_pos == (700, 40)

        island._set_expanded(True)
        assert island._snap_anim.is_running is False
        assert island._snap_from_pos is None and island._snap_to_pos is None
        assert island._current_pos == (700, 40)
        assert island._anchor_top == 40
        assert island._anchor_cx == pytest.approx(800.0)

        # 2. Size-changing update_state() mid-entrance-slide-in settles before latching anchor
        island2, _, _ = _make_stub_island(pos=(700, 40), size=(200, 32), compact_size=(200, 32))
        island2._visible = False
        island2.update_state(snap, enabled=True, show_idle=False)
        assert island2._current_pos == (700, 32)
        monkeypatch.setattr(renderer_mod, "compute_target_geometry", lambda _win: (260, 32, 16))
        island2.update_state(snap, enabled=True, show_idle=False)
        assert island2._snap_anim.is_running is False
        assert island2._snap_from_pos is None and island2._snap_to_pos is None
        assert island2._current_pos == (700, 40)
        assert island2._anchor_top == 40
        assert island2._morph_anim.is_running is True

        # 3. Mid-post-snap-glide: size-changing update_state() and _set_expanded(True) both settle to dock pos
        island3, _, _ = _make_stub_island(pos=(400, 200), size=(200, 32), compact_size=(200, 32))
        island3._on_press(SimpleNamespace(x_root=500, y_root=216))
        island3._on_drag(SimpleNamespace(x_root=980, y_root=36))
        island3._on_release(SimpleNamespace(x=10, y=10))
        assert island3._snap_anim.is_running is True
        assert island3._snap_to_pos == (860, 10)
        island3._on_snap_frame(0.5)
        assert island3._current_pos != (860, 10)

        island3.update_state(snap, enabled=True, show_idle=False)
        assert island3._snap_anim.is_running is False
        assert island3._snap_from_pos is None and island3._snap_to_pos is None
        assert island3._current_pos == (860, 10)
        assert island3._anchor_cx == pytest.approx(960.0)
        assert island3._anchor_top == 10

        # 3b. _set_expanded(True) mid-post-snap-glide settles to dock pos before latching anchor
        island3b, _, _ = _make_stub_island(pos=(400, 200), size=(200, 32), compact_size=(200, 32))
        island3b._on_press(SimpleNamespace(x_root=500, y_root=216))
        island3b._on_drag(SimpleNamespace(x_root=980, y_root=36))
        island3b._on_release(SimpleNamespace(x=10, y=10))
        assert island3b._snap_anim.is_running is True
        island3b._on_snap_frame(0.5)
        assert island3b._current_pos != (860, 10)
        monkeypatch.setattr(renderer_mod, "compute_target_geometry", lambda _win: (360, 180, 14))
        island3b._set_expanded(True)
        assert island3b._snap_anim.is_running is False
        assert island3b._snap_from_pos is None and island3b._snap_to_pos is None
        assert island3b._current_pos == (860, 10)
        assert island3b._anchor_cx == pytest.approx(960.0)
        assert island3b._anchor_top == 10

        # 4. snap_to_top_center() mid-morph snaps morph to final size before docking
        island4, _, _ = _make_stub_island(pos=(400, 200), size=(200, 32), compact_size=(200, 32))
        island4._redraw = lambda: setattr(
            island4, "_current_size", (360, 180) if island4._morph_from_size is None else (240, 80),
        )
        monkeypatch.setattr(renderer_mod, "compute_target_geometry", lambda _win: (360, 180, 14))
        island4._set_expanded(True)
        assert island4._morph_anim.is_running is True
        island4.snap_to_top_center()
        assert island4._morph_anim.is_running is False
        assert island4._current_size == (360, 180)
        assert island4._snap_to_pos == (780, 10)
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_non_drag_click_mid_entrance_slide_settles_before_expanding(monkeypatch):
    monkeypatch.setattr(island_mod, "work_area_for_point", lambda _w, _x, _y: ((0, 0, 1920, 1040), True))
    monkeypatch.setattr(renderer_mod, "compute_target_geometry", lambda _win: (360, 180, 14))
    snap = _running_snapshot()
    motion_tk.set_reduced_motion_override(False)
    try:
        island, _, _ = _make_stub_island(pos=(700, 40), size=(200, 32), compact_size=(200, 32))
        island._visible = False
        island.update_state(snap, enabled=True, show_idle=False)
        assert island._current_pos == (700, 32)
        assert island._snap_to_pos == (700, 40)

        island._on_press(SimpleNamespace(x_root=750, y_root=48))
        assert island._press_snap_target == (700, 40)
        assert island._snap_anim.is_running is False
        assert island._snap_to_pos is None

        island._on_release(SimpleNamespace(x=50, y=16))
        assert island._press_snap_target is None
        assert island._expanded is True
        assert island._pinned is True
        assert island._current_pos == (700, 40)
        assert island._anchor_top == 40
        assert island._anchor_cx == pytest.approx(800.0)

        # Crossing drag threshold clears _press_snap_target
        island2, _, _ = _make_stub_island(pos=(700, 40), size=(200, 32), compact_size=(200, 32))
        island2._visible = False
        island2.update_state(snap, enabled=True, show_idle=False)
        island2._on_press(SimpleNamespace(x_root=750, y_root=48))
        assert island2._press_snap_target == (700, 40)
        island2._on_drag(SimpleNamespace(x_root=770, y_root=60))
        assert island2._dragged is True
        assert island2._press_snap_target is None
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_reclamp_primary_none_pos_ignores_stale_secondary_current_pos(monkeypatch):
    def fake_work_area(_w, x, _y):
        return ((-1920, 0, 0, 1040), False) if x < 0 else ((0, 0, 1920, 1040), True)

    monkeypatch.setattr(island_mod, "work_area_for_point", fake_work_area)
    monkeypatch.setattr(island_mod, "set_rounded_region", lambda *_a, **_kw: None)

    # Collapsed docked to primary (None, None) but stale _current_pos on secondary monitor
    island, _, _ = _make_stub_island(pos=(None, None), size=(200, 32), compact_size=(200, 32))
    island._anchor_cx = island._anchor_top = None
    island._current_pos = (-1060, 10)
    island.reclamp()
    assert island._current_pos == (860, 10)

    # Expanded docked to primary (None, None) also re-centers on primary (0, 0)
    island_exp, _, _ = _make_stub_island(pos=(None, None), size=(360, 180), compact_size=(200, 32), expanded=True)
    island_exp._anchor_cx = -960.0
    island_exp._anchor_top = 10
    island_exp._current_pos = (-1140, 10)
    island_exp.reclamp()
    assert island_exp._anchor_cx == pytest.approx(960.0)
    assert island_exp._anchor_top == 10
    assert island_exp._current_pos == (780, 10)


def test_hide_while_visible_and_mid_drag_skips_redraw_and_clears_state(monkeypatch):
    monkeypatch.setattr(island_mod, "work_area_for_point", lambda _w, _x, _y: ((0, 0, 1920, 1040), True))
    monkeypatch.setattr(renderer_mod, "compute_target_geometry", lambda _win: (360, 180, 14))
    motion_tk.set_reduced_motion_override(False)
    try:
        island, _, redraws = _make_stub_island(pos=(700, 40), size=(200, 32), compact_size=(200, 32))
        island._last_snapshot = _running_snapshot()
        island._set_expanded(True)
        island._dragged = True
        island._drag_press = (750, 56, 700, 40)
        island._press_snap_target = (860, 10)
        island._region_after = island.window.after_idle(lambda: None)
        redraws.clear()

        island.hide()
        assert redraws == []
        assert island._visible is False
        assert island._dragged is False
        assert island._drag_press is None
        assert island._press_snap_target is None
        assert island._morph_anim.is_running is False
        assert island._morph_anim.current == 0.0
        assert island._morph_anim.target == 0.0
        assert island._morph_from_size is None
        assert island._morph_target_size is None
        assert island._region_after is None
        assert island.window._viewable is False
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_update_state_stops_morph_when_target_returns_to_current_size_and_skips_overlap_flash(monkeypatch):
    monkeypatch.setattr(island_mod, "work_area_for_point", lambda _w, _x, _y: ((0, 0, 1920, 1040), True))
    snap = _running_snapshot()
    motion_tk.set_reduced_motion_override(False)
    try:
        island, _, redraws = _make_stub_island(pos=(700, 40), size=(200, 32), compact_size=(200, 32))
        monkeypatch.setattr(renderer_mod, "compute_target_geometry", lambda _win: (260, 32, 16))
        island.update_state(snap, enabled=True, show_idle=False)
        assert island._morph_anim.is_running is True
        assert island._morph_target_size == (260, 32)

        # While morph is running, badge flash updates value without triggering duplicate _redraw()
        redraws.clear()
        island._trigger_badge_flash()
        assert island._badge_flash_anim.is_running is True
        island._on_badge_flash_frame(0.5)
        assert island._badge_flash == pytest.approx(0.5)
        assert redraws == []

        # Target returns to _current_size (200, 32) mid-morph -> morph stops cleanly and redraws once
        monkeypatch.setattr(renderer_mod, "compute_target_geometry", lambda _win: (200, 32, 16))
        island.update_state(snap, enabled=True, show_idle=False)
        assert island._morph_anim.is_running is False
        assert island._morph_from_size is None
        assert island._morph_target_size is None
        assert len(redraws) == 1

        # Once morph stopped, badge flash frame redraws normally
        redraws.clear()
        island._badge_flash = 1.0
        island._on_badge_flash_frame(0.0)
        assert len(redraws) == 1
    finally:
        motion_tk.set_reduced_motion_override(None)
