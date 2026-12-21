"""Tests for Wave 5C mixed-DPI WM_DPICHANGED and overlay DPI adaptation."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from types import SimpleNamespace
from unittest.mock import MagicMock

from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow
from token_plan_monitor.ui_tk.card_hover import HOVER_CARD_RADIUS, CardHoverPreview
from token_plan_monitor.ui_tk.desktop_widget import DesktopWidget
from token_plan_monitor.ui_tk.popup_dpi import apply_popup_dpi_change
from token_plan_monitor.ui_tk.window_chrome import WindowChrome


def _make_chrome_stub(on_dpi_change=None, on_display_change=None) -> WindowChrome:
    chrome = object.__new__(WindowChrome)
    chrome.hwnd = 1001
    chrome.old_proc = 0
    chrome._subclassed_hwnd = 0
    chrome._dpi = 96
    chrome._resize_edge = 6
    chrome._corner_radius = 20
    chrome._bg_brush = 0
    chrome.last_region = None
    chrome.pending = None
    chrome._dpi_pending = None
    chrome._on_dpi_change = on_dpi_change
    chrome._on_display_change = on_display_change
    chrome.user = MagicMock()
    chrome.user.IsIconic.return_value = False
    chrome.user.IsZoomed.return_value = False
    chrome.user.GetWindowRect.return_value = False
    chrome.gdi = MagicMock()
    chrome._comctl32 = None
    chrome.window = MagicMock()
    chrome._idle_callbacks = []

    def _after_idle(cb):
        chrome._idle_callbacks.append(cb)
        return f"idle-{len(chrome._idle_callbacks)}"

    chrome.window.after_idle.side_effect = _after_idle
    return chrome


def test_window_chrome_wm_dpichanged_parses_rect_sets_pos_and_invokes_callback() -> None:
    seen_dpi: list[int] = []
    seen_disp: list[bool] = []
    chrome = _make_chrome_stub(
        on_dpi_change=seen_dpi.append,
        on_display_change=lambda: seen_disp.append(True),
    )
    suggested = wt.RECT(120, 80, 720, 580)
    wparam = (144 << 16) | 144  # 150% DPI
    lparam = ctypes.addressof(suggested)

    res = chrome._wndproc(1001, 0x02E0, wparam, lparam)

    assert res == 0
    assert chrome._dpi == 144
    assert chrome._resize_edge == max(6, round(7 * 144 / 96))
    assert chrome._corner_hit == max(16, round(18 * 144 / 96))
    assert chrome._corner_radius == round(20 * 144 / 96)
    chrome.user.SetWindowPos.assert_called_once_with(
        1001, None, 120, 80, 600, 500, 0x0014
    )
    assert seen_dpi == [144]
    assert seen_disp == [True]
    chrome.window.after_idle.assert_not_called()


def test_window_chrome_wm_dpichanged_uses_loword_dpi_when_hiword_differs() -> None:
    seen_dpi: list[int] = []
    chrome = _make_chrome_stub(on_dpi_change=seen_dpi.append)
    suggested = wt.RECT(0, 0, 800, 600)

    res = chrome._wndproc(1001, 0x02E0, 192, ctypes.addressof(suggested))

    assert res == 0
    assert chrome._dpi == 192
    assert chrome._resize_edge == max(6, round(7 * 192 / 96))
    assert chrome._corner_hit == max(16, round(18 * 192 / 96))
    assert chrome._corner_radius == round(20 * 192 / 96)
    assert seen_dpi == [192]
    chrome.window.after_idle.assert_not_called()


def test_window_chrome_wm_dpichanged_cancels_prior_pending_callback() -> None:
    seen_dpi: list[int] = []
    chrome = _make_chrome_stub(on_dpi_change=seen_dpi.append)
    suggested = wt.RECT(0, 0, 800, 600)

    chrome._wndproc(1001, 0x02E0, 144, ctypes.addressof(suggested))
    chrome._wndproc(1001, 0x02E0, 192, ctypes.addressof(suggested))

    # WNDPROC never re-enters Tcl (no after_idle / after_cancel); events coalesce on main pump.
    chrome.window.after_idle.assert_not_called()
    chrome.window.after_cancel.assert_not_called()
    assert seen_dpi == [144, 192]


def test_apply_popup_dpi_change_refreshes_scale_fonts_and_renders() -> None:
    chrome = MagicMock()
    popup = MagicMock()
    popup.winfo_exists.return_value = True
    popup._chrome = chrome
    ring_grid = MagicMock()
    ring_grid.winfo_exists.return_value = True
    ring_grid.winfo_width.return_value = 0

    ctrl = SimpleNamespace(
        popup=popup,
        root=MagicMock(),
        _configure_style=MagicMock(),
        popup_geometry=MagicMock(),
        plan_label=MagicMock(),
        nav_bar=MagicMock(),
        ring_grid_frame=ring_grid,
        _render_popup=MagicMock(),
        _render_popup_agents=MagicMock(),
        _render_popup_metered=MagicMock(),
    )

    apply_popup_dpi_change(ctrl, 144)

    assert ctrl._popup_dpi == 144
    assert ctrl._popup_scale == 1.5
    ctrl.root.tk.call.assert_not_called()
    ctrl._configure_style.assert_called_once()
    ctrl.popup_geometry.set_minimum.assert_called_once_with((360, 340))
    ctrl.plan_label.configure.assert_called_once_with(wraplength=round(230 * 1.5))
    ctrl._render_popup.assert_called_once()
    ctrl._render_popup_agents.assert_called_once()
    ctrl._render_popup_metered.assert_not_called()
    chrome.sync_region.assert_called_once_with(redraw=False)


def test_apply_popup_dpi_change_preserves_active_view_minimum() -> None:
    popup = MagicMock()
    popup.winfo_exists.return_value = True
    ctrl = SimpleNamespace(
        popup=popup,
        _active_view="settings",
        popup_geometry=MagicMock(),
    )
    apply_popup_dpi_change(ctrl, 144)
    ctrl.popup_geometry.set_minimum.assert_called_once_with((600, 340))

    ctrl._active_view = "history"
    ctrl.popup_geometry.reset_mock()
    apply_popup_dpi_change(ctrl, 192)
    ctrl.popup_geometry.set_minimum.assert_called_once_with((480, 420))


def test_desktop_widget_sync_dpi_scale_updates_and_redraws(monkeypatch) -> None:
    widget = object.__new__(DesktopWidget)
    widget._closed = False
    widget._scale = 1.0
    widget.MIN_WIDTH = 304
    widget._state = MagicMock()
    widget._display = MagicMock()
    widget.window = MagicMock()
    widget.window.winfo_exists.return_value = True
    def _rescale(s: float) -> None:
        widget.card.scale = s
        widget.card._surface_key = None

    widget.card = SimpleNamespace(scale=1.0, _surface_key="cached", rescale=MagicMock(side_effect=_rescale))
    widget.geometry = MagicMock()
    widget.min_size = lambda: (304, 150)
    widget._sync_min_height = MagicMock()
    widget.render = MagicMock()

    monkeypatch.setattr("token_plan_monitor.ui_tk.desktop_widget.dpi_scale", lambda _w: 1.5)
    rounded = MagicMock()
    monkeypatch.setattr("token_plan_monitor.ui_tk.desktop_widget.set_rounded_region", rounded)

    assert widget._sync_dpi_scale() is True
    assert widget._scale == 1.5
    widget.card.rescale.assert_called_once_with(1.5)
    assert widget.card.scale == 1.5
    assert widget.card._surface_key is None
    widget.geometry.set_minimum.assert_called_once_with((304, 150))
    widget._sync_min_height.assert_called_once()
    rounded.assert_called_once_with(widget.window, round(16 * 1.5))
    widget.render.assert_called_once_with(widget._state, widget._display)
    assert widget._sync_dpi_scale() is False


def test_agent_island_sync_dpi_scale_updates_and_redraws(monkeypatch) -> None:
    island = object.__new__(AgentIslandWindow)
    island._closed = False
    island.scale = 1.0
    island._expanded = False
    island._current_size = (210, 36)
    island._last_state_sig = ("sig",)
    island.window = MagicMock()
    island.window.winfo_exists.return_value = True
    island._redraw = MagicMock()

    monkeypatch.setattr("token_plan_monitor.ui_tk.agent_island.dpi_scale", lambda _w: 2.0)
    rounded = MagicMock()
    monkeypatch.setattr("token_plan_monitor.ui_tk.agent_island.set_rounded_region", rounded)

    assert island._sync_dpi_scale() is True
    assert island.scale == 2.0
    assert island._last_state_sig is None
    assert island.window._rounded_region_key is None
    island._redraw.assert_called_once()
    rounded.assert_called_once()
    assert island._sync_dpi_scale() is False


def test_card_hover_sync_dpi_scale_updates_and_rerenders(monkeypatch) -> None:
    hover = object.__new__(CardHoverPreview)
    hover._closed = False
    hover._visible = True
    hover.scale = 1.0
    hover._surface = "surf"
    hover._surface_key = ("k",)
    hover._rendered_sig = ("sig",)
    hover._last_payload = SimpleNamespace(
        anchor_rect=(10, 20, 300, 120),
        work_area=(0, 0, 1920, 1080),
    )
    hover.root = MagicMock()
    win = MagicMock()
    win.winfo_exists.return_value = True
    win.state.return_value = "normal"
    hover._win = win
    hover._canvas = MagicMock()
    hover._render = MagicMock(return_value=(320, 200))

    monkeypatch.setattr("token_plan_monitor.ui_tk.card_hover.dpi_scale", lambda _w: 1.5)
    rounded = MagicMock()
    monkeypatch.setattr("token_plan_monitor.ui_tk.card_hover.set_rounded_region", rounded)

    assert hover._sync_dpi_scale() is True
    assert hover.scale == 1.5
    assert hover._surface is None
    assert hover._surface_key is None
    assert hover._rendered_sig is None
    hover._render.assert_called_once_with(hover._canvas, hover._last_payload)
    win.geometry.assert_called_once()
    win.update_idletasks.assert_called_once()
    rounded.assert_called_once_with(win, round(HOVER_CARD_RADIUS * 1.5), width=320, height=200)
    assert hover._sync_dpi_scale() is False
