"""Cross-platform unit tests for Windows UI hardening, caching, and WNDPROC safety."""
from __future__ import annotations

import ctypes
import logging
import queue
import sys
import threading
from ctypes import wintypes as wt
from types import SimpleNamespace

import pytest
from PIL import Image

import token_plan_monitor.ui_tk.window_chrome as wc_mod
from token_plan_monitor.core.alerts import AlertEvent
from token_plan_monitor.core.models import (
    MonitorViewState,
    QuotaWindow,
    UsageSnapshot,
    WidgetPreferences,
)
from token_plan_monitor.core.presentation import quota_display
from token_plan_monitor.ui_tk import (
    motion_core,
    tk_containers,
    tk_surfaces,
    tk_widgets,
    win32_display,
)

ug_mod = SimpleNamespace(
    RoundedPanel=tk_widgets.RoundedPanel,
    RoundedProgress=tk_widgets.RoundedProgress,
    QuotaRing=tk_widgets.QuotaRing,
    ScrollableBody=tk_containers.ScrollableBody,
    progress_bar_image=tk_surfaces.progress_bar_image,
    rounded_photo=tk_surfaces.rounded_photo,
    _MONITORINFO=win32_display._MONITORINFO,
    native_handle=win32_display.native_handle,
)


def _import_windows_modules():
    """Import Windows-only UI modules on non-Windows hosts without leaking stubs."""
    added_windll = not hasattr(ctypes, "windll")
    if added_windll:
        ctypes.windll = SimpleNamespace(
            user32=SimpleNamespace(
                MonitorFromPoint=SimpleNamespace(),
                GetMonitorInfoW=SimpleNamespace(),
                SystemParametersInfoW=SimpleNamespace(),
            )
        )
    try:
        import token_plan_monitor.ui_tk.desktop_widget as desktop_widget
        import token_plan_monitor.ui_tk.ui as ui
        return desktop_widget, ui
    finally:
        if added_windll and hasattr(ctypes, "windll"):
            delattr(ctypes, "windll")


dw_mod, ui_mod = _import_windows_modules()


class _FakeRoot:
    def __init__(self):
        self.after_calls: list[tuple[int, object, str]] = []
        self.cancelled: list[str] = []
        self._seq = 0

    def after(self, delay, callback):
        self._seq += 1
        token = f"after-{self._seq}"
        self.after_calls.append((delay, callback, token))
        return token

    def after_cancel(self, token):
        self.cancelled.append(token)


def _new_ui_stub() -> ui_mod.MonitorUI:
    from token_plan_monitor.ui_tk.ui_claude import ClaudeUiController
    from token_plan_monitor.ui_tk.ui_codex import CodexUiController
    from token_plan_monitor.ui_tk.ui_events import EventsController
    from token_plan_monitor.ui_tk.ui_lifecycle import LifecycleController
    from token_plan_monitor.ui_tk.ui_popup import PopupController
    from token_plan_monitor.ui_tk.ui_theme import ThemeController
    from token_plan_monitor.ui_tk.ui_tray import TrayController

    app = ui_mod.MonitorUI.__new__(ui_mod.MonitorUI)
    app.theme_ctrl = ThemeController(app)
    app.popup_ctrl = PopupController(app)
    app.claude_ctrl = ClaudeUiController(app)
    app.codex_ctrl = CodexUiController(app)
    app.tray_ctrl = TrayController(app)
    app.events_ctrl = EventsController(app)
    app.lifecycle_ctrl = LifecycleController(app)
    app.root = _FakeRoot()
    app._closing = False
    app._events = queue.Queue()
    app._theme_poll_after = None
    app._event_poll_after = None
    app._tray_icons = {}
    app._icon_tone = None
    app._alert_lock = threading.Lock()
    app._pending_alerts = []
    app._settings_dialog = None
    app._display_second = None
    app._state = MonitorViewState()
    app._display = quota_display(app._state)
    app.desktop_widget = None
    app.history = None
    app.icon = None
    app.theme_mode = "system"
    app.claude_ctrl._drain_model_catalog = lambda: None
    app.codex_ctrl._drain_codex_model_catalog = lambda: None
    app._render_popup = lambda: None
    app.tray_ctrl._update_tray_menu = lambda: None
    return app


def test_poll_theme_logs_and_reschedules_on_exception(caplog):
    app = _new_ui_stub()
    app.theme_ctrl._set_theme = lambda mode: (_ for _ in ()).throw(RuntimeError("theme boom"))

    with caplog.at_level(logging.ERROR):
        app.theme_ctrl._poll_theme()

    assert "Theme poll failed" in caplog.text
    assert len(app.root.after_calls) == 1
    # Perf Batch 2: WM_SETTINGCHANGE drives immediate switches; fallback poll relaxed to 30s.
    assert app.root.after_calls[0][0] == 30000
    assert app._theme_poll_after == app.root.after_calls[0][2]

    app._closing = True
    app.theme_ctrl._poll_theme()
    assert len(app.root.after_calls) == 1


def test_process_events_coalesces_states_keeps_commands_and_recovers(caplog, monkeypatch):
    import token_plan_monitor.ui_tk.ui_events as ui_events

    clock_ticks = [100.0]

    def _fake_perf_counter() -> float:
        val = clock_ticks[0]
        clock_ticks[0] += 0.0005
        return val

    monkeypatch.setattr(ui_events.time, "perf_counter", _fake_perf_counter)
    app = _new_ui_stub()
    rendered: list[MonitorViewState] = []
    dialog_updates: list[MonitorViewState] = []
    called: list[str] = []

    app._render_state = lambda state: rendered.append(state)
    app._settings_dialog = SimpleNamespace(update_account_query=dialog_updates.append)

    def failing_show():
        called.append("show")
        raise RuntimeError("show failed")

    app.show_popup = failing_show
    app.open_history = lambda: called.append("history")

    s1 = MonitorViewState(status="empty", revision=1)
    s2 = MonitorViewState(status="stale", revision=2)
    s3 = MonitorViewState(status="ok", revision=3)
    app._events.put(("state", s1))
    app._events.put(("show", None))
    app._events.put(("state", s2))
    app._events.put(("history", None))
    app._events.put(("state", s3))

    with caplog.at_level(logging.ERROR):
        app.events_ctrl._process_events()

    assert rendered == [s3]
    assert dialog_updates == [s3]
    assert called == ["show", "history"]
    assert "Failed to process tray command: show" in caplog.text
    assert len(app.root.after_calls) == 1
    assert app.root.after_calls[0][0] == 100
    assert app._event_poll_after == app.root.after_calls[0][2]


def test_process_events_stops_pump_on_exit():
    app = _new_ui_stub()
    closed = []

    def fake_shutdown():
        closed.append(True)
        app._closing = True

    app.shutdown = fake_shutdown
    app._events.put(("state", MonitorViewState(status="ok")))
    app._events.put(("exit", None))

    app.events_ctrl._process_events()

    assert closed == [True]
    assert app.root.after_calls == []


def test_render_state_caches_tray_icon_by_tone(monkeypatch):
    app = _new_ui_stub()
    created: list[str] = []

    def fake_make_tray_icon(tone: str):
        created.append(tone)
        return f"icon-{tone}"

    import token_plan_monitor.ui_tk.ui_tray as ui_tray_mod
    monkeypatch.setattr(ui_tray_mod, "make_tray_icon", fake_make_tray_icon)

    class _Icon:
        def __init__(self):
            self.icon_sets = []
            self._icon = None
            self.title = ""

        @property
        def icon(self):
            return self._icon

        @icon.setter
        def icon(self, value):
            self._icon = value
            self.icon_sets.append(value)

    app.icon = _Icon()
    ok_state = MonitorViewState(
        status="ok",
        snapshot=UsageSnapshot("agent_plan", app._state.snapshot.queried_at if app._state.snapshot else __import__("datetime").datetime.now(__import__("datetime").UTC), (QuotaWindow("five_hour", 20.0),)),
    )
    err_state = MonitorViewState(status="error", error="network")

    app._render_state(ok_state)
    app._render_state(ok_state)
    app._render_state(err_state)
    app._render_state(ok_state)

    assert created == ["ok", "error"]
    assert app.icon.icon_sets == ["icon-ok", "icon-error", "icon-ok"]


def test_startup_alerts_buffered_deduped_bounded_and_flushed():
    app = _new_ui_stub()
    for index in range(10):
        app.tray_ctrl._notify_alert(AlertEvent("low_quota", f"k{index}", "volcengine", float(index), 10))
    # Duplicate key replaces prior entry without growing beyond 8.
    updated = AlertEvent("low_quota", "k9", "volcengine", 1.5, 10)
    app.tray_ctrl._notify_alert(updated)

    assert len(app._pending_alerts) == 8
    assert app._pending_alerts[-1] is updated
    assert [e.kind for e in app._pending_alerts] == ["k2", "k3", "k4", "k5", "k6", "k7", "k8", "k9"]

    delivered = []
    app.icon = SimpleNamespace(notify=lambda body, title: delivered.append((title, body)))
    app.tray_ctrl._flush_pending_alerts()
    assert len(delivered) == 8
    assert "1.5%" in delivered[-1][1]
    assert app._pending_alerts == []

    # Even when icon is already present, alerts buffer and deliver on the Tk main thread.
    app.tray_ctrl._notify_alert(AlertEvent("reset", "five_hour", "volcengine", 100.0, 10))
    assert len(delivered) == 8
    app.events_ctrl._process_events()
    assert len(delivered) == 9


def _new_widget_stub(*, visible: bool) -> dw_mod.DesktopWidget:
    widget = dw_mod.DesktopWidget.__new__(dw_mod.DesktopWidget)
    widget.root = _FakeRoot()
    widget._closed = False
    widget._spinner_after = None
    widget._state = MonitorViewState(status="unconfigured")
    widget._display = quota_display(widget._state)
    widget._dirty_render = False
    widget._preferences = WidgetPreferences(visible=visible, x=10, y=10)
    widget._hover = None
    widget._hover_after = None
    widget._hover_label = None
    widget.colors = {"surface": "#FFFFFF"}
    widget.MIN_WIDTH = 340
    widget._size = (340, 133)

    widget.storage = SimpleNamespace(save_widget_preferences=lambda prefs: None)
    widget.on_preferences_changed = lambda: None
    widget.card = SimpleNamespace(
        phase=0,
        quota_style="default",
        colors=widget.colors,
        _surface_key=None,
        scale=1.0,
        render_calls=[],
        draw_calls=0,
        winfo_reqwidth=lambda: 340,
        winfo_reqheight=lambda: 133,
    )

    def _card_render(state, display):
        widget.card.render_calls.append((state, display))

    def _card_draw():
        widget.card.draw_calls += 1

    widget.card.render = _card_render
    widget.card.draw = _card_draw
    widget.card.update_spinner_frame = _card_draw

    widget.action_button = SimpleNamespace(
        configure=lambda **kw: None,
        place=lambda **kw: None,
        place_forget=lambda: None,
    )
    widget.geometry = SimpleNamespace(initialized=True, pixel_size=(340, 133), fit=lambda s: None)

    window_state = {"viewable": visible, "withdrawn": not visible, "geometries": [], "topmost": []}
    widget.window = SimpleNamespace(
        _state=window_state,
        winfo_viewable=lambda: window_state["viewable"],
        update_idletasks=lambda: None,
        geometry=lambda g: window_state["geometries"].append(g),
        deiconify=lambda: window_state.update(viewable=True, withdrawn=False),
        withdraw=lambda: window_state.update(viewable=False, withdrawn=True),
        attributes=lambda k, v: window_state["topmost"].append((k, v)),
        configure=lambda **kw: None,
    )
    widget._clamp_position = lambda x, y, w, h: (x, y)
    return widget


def test_desktop_widget_skips_hidden_render_and_flushes_on_show(monkeypatch):
    monkeypatch.setattr(motion_core, "_REDUCED_MOTION_OVERRIDE", False)
    monkeypatch.setattr(dw_mod, "apply_window_effects", lambda *args, **kwargs: None)
    monkeypatch.setattr(dw_mod, "set_rounded_region", lambda *args, **kwargs: None)
    monkeypatch.setattr(dw_mod, "dpi_scale", lambda _: 1.0)

    widget = _new_widget_stub(visible=False)
    refreshing = MonitorViewState(status="ok", is_refreshing=True)

    widget.render(refreshing)
    assert widget._dirty_render is True
    assert widget.card.render_calls == []
    assert widget.root.after_calls == []

    # Calling _spin while hidden must do nothing and must not reschedule.
    widget._spin()
    assert widget.card.draw_calls == 0
    assert widget.root.after_calls == []

    # Showing flushes pending render and starts the spinner.
    widget._preferences = WidgetPreferences(visible=True, x=10, y=10)
    widget.show()
    assert widget._dirty_render is False
    assert len(widget.card.render_calls) == 1
    assert len(widget.root.after_calls) == 1
    assert widget.root.after_calls[0][0] == 50

    # Hiding cancels the pending spinner.
    token = widget._spinner_after
    widget.set_visible(False)
    assert token in widget.root.cancelled
    assert widget._spinner_after is None
    assert widget.window._state["withdrawn"] is True


def test_desktop_widget_spin_recovers_from_draw_exception_and_skips_unviewable(caplog, monkeypatch):
    monkeypatch.setattr(motion_core, "_REDUCED_MOTION_OVERRIDE", False)
    widget = _new_widget_stub(visible=True)
    widget._state = MonitorViewState(status="ok", is_refreshing=True)

    # Unviewable: skips draw, still reschedules while visible & refreshing.
    widget.window._state["viewable"] = False
    widget._spin()
    assert widget.card.draw_calls == 0
    assert len(widget.root.after_calls) == 1

    # Viewable + draw failure: logs and reschedules.
    widget.window._state["viewable"] = True

    def broken_draw():
        raise RuntimeError("canvas failure")

    widget.card.draw = widget.card.update_spinner_frame = broken_draw
    with caplog.at_level(logging.ERROR):
        widget._spin()
    assert "Desktop widget spinner tick failed" in caplog.text
    assert len(widget.root.after_calls) == 2


def test_rounded_panel_debounces_configure_and_progress_bar_image(monkeypatch):
    panel = ug_mod.RoundedPanel.__new__(ug_mod.RoundedPanel)
    panel.radius = 14
    panel.fill = "#FFFFFF"
    panel.outline = None
    panel._image = None
    panel._image_size = (0, 0)
    panel._redraw_after = None

    state = {"width": 200, "height": 100, "exists": True, "after": [], "cancelled": [], "seq": 0, "photos": 0}
    panel.winfo_width = lambda: state["width"]
    panel.winfo_height = lambda: state["height"]
    panel.winfo_exists = lambda: state["exists"]
    panel.cget = lambda key: "#F2F3F6"
    panel.configure = lambda **kw: None
    panel._background = SimpleNamespace(configure=lambda **kw: None)
    panel.content = SimpleNamespace(configure=lambda **kw: None)

    def fake_after(delay, fn):
        state["seq"] += 1
        token = f"p-{state['seq']}"
        state["after"].append((delay, fn, token))
        return token

    panel.after = fake_after
    panel.after_cancel = lambda token: state["cancelled"].append(token)
    import token_plan_monitor.ui_tk.tk_widgets as tk_widgets_mod
    monkeypatch.setattr(tk_widgets_mod, "rounded_photo", lambda *a, **kw: state.__setitem__("photos", state["photos"] + 1) or object())

    # First paint is synchronous so initial render never flickers.
    panel._schedule_redraw()
    assert state["photos"] == 1
    assert state["after"] == []

    # Subsequent Configure events use a fixed 16ms throttle without cancelling/starving the pending handle.
    state["width"] = 220
    panel._schedule_redraw()
    state["width"] = 240
    panel._schedule_redraw()
    assert state["photos"] == 1
    assert len(state["after"]) == 1
    assert state["after"][0][0] == 16
    assert state["cancelled"] == []

    # Firing the throttled callback redraws once at the latest size.
    state["after"][-1][1]()
    assert state["photos"] == 2
    assert panel._image_size == (240, 100)

    # Progress bar image clamps cleanly across edge values.
    zero_img = ug_mod.progress_bar_image(120, 6, 0.0, "#E0E0E0", "#55B2FF", "#007AFF")
    neg_img = ug_mod.progress_bar_image(120, 6, -15.0, "#E0E0E0", "#55B2FF", "#007AFF")
    tiny_img = ug_mod.progress_bar_image(120, 6, 0.8, "#E0E0E0", "#55B2FF", "#007AFF")
    full_img = ug_mod.progress_bar_image(120, 6, 100.0, "#E0E0E0", "#55B2FF", "#007AFF")
    for img in (zero_img, neg_img, tiny_img, full_img):
        assert isinstance(img, Image.Image)
        assert img.size == (120, 6)
    assert zero_img.tobytes() == neg_img.tobytes()
    assert tiny_img.tobytes() != zero_img.tobytes()

    marked_img = ug_mod.progress_bar_image(
        120, 6, 72.0, "#E5E8EE", "#16A34A", "#34C759",
        threshold=15.0, show_ticks=True, show_tip=True, depleted_trough="#FDE8E8",
    )
    plain_img = ug_mod.progress_bar_image(
        120, 6, 72.0, "#E5E8EE", "#16A34A", "#34C759",
        threshold=None, show_ticks=False, show_tip=False,
    )
    assert marked_img.tobytes() != plain_img.tobytes()
    depleted_img = ug_mod.progress_bar_image(
        120, 6, 0.0, "#E5E8EE", "#DC2626", "#F97316",
        depleted_trough="#FDE8E8",
    )
    assert depleted_img.tobytes() != zero_img.tobytes()


def test_window_chrome_wndproc_never_reenters_tcl(monkeypatch):
    chrome = wc_mod.WindowChrome.__new__(wc_mod.WindowChrome)
    chrome.hwnd = 100
    chrome.old_proc = 200
    chrome._resize_edge = 6

    class _ForbiddenTkWindow:
        def __getattr__(self, name):
            raise AssertionError(f"WNDPROC touched Tk window attribute: {name}")

    chrome.window = _ForbiddenTkWindow()

    def fake_get_window_rect(hwnd, rect_ptr):
        rect = ctypes.cast(rect_ptr, ctypes.POINTER(wt.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = 100, 50, 500, 350
        return 1

    fake_user = SimpleNamespace(
        GetWindowRect=fake_get_window_rect,
        IsZoomed=lambda hwnd: 0,
        CallWindowProcW=lambda old, hwnd, msg, wp, lp: 0,
    )
    chrome.user = fake_user

    # WM_NCHITTEST at top-left corner (102, 52) -> local (2, 2) -> HTTOPLEFT (13)
    lparam = (52 << 16) | 102
    assert chrome._wndproc(100, 0x84, 0, lparam) == 13

    # WM_DPICHANGED to 192 DPI (200%) updates cached _resize_edge to 14 without Tcl.
    chrome._wndproc(100, 0x02E0, (192 << 16) | 192, 0)
    assert chrome._resize_edge == max(6, round(7 * 192 / 96))
    # Local (10, 10) is now inside the 14px border -> HTTOPLEFT (13).
    assert chrome._wndproc(100, 0x84, 0, (60 << 16) | 110) == 13

    # WM_WINDOWPOSCHANGING while zoomed uses work_area_for_hwnd without touching window.
    fake_user.IsZoomed = lambda hwnd: 1

    def fake_get_monitor_info(monitor, info_ptr):
        info = ctypes.cast(info_ptr, ctypes.POINTER(ug_mod._MONITORINFO)).contents
        info.work = wt.RECT(0, 24, 1920, 1040)
        return 1

    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(
            user32=SimpleNamespace(
                MonitorFromWindow=lambda hwnd, flags: 999,
                GetMonitorInfoW=fake_get_monitor_info,
            )
        ),
        raising=False,
    )
    pos = wc_mod._WINDOWPOS(hwnd=100, after=0, x=0, y=0, cx=800, cy=600, flags=0x1)
    chrome._wndproc(100, 0x46, 0, ctypes.addressof(pos))
    assert (pos.x, pos.y, pos.cx, pos.cy) == (0, 24, 1920, 1016)
    assert (pos.flags & 0x3) == 0

    # WM_SYSCOMMAND (minimize/maximize) must not re-enter Tcl or flush geometry.
    assert chrome._wndproc(100, 0x112, 0xF020, 0) == 0
    assert chrome._wndproc(100, 0x112, 0xF030, 0) == 0

    # WM_DISPLAYCHANGE fires on_display_change without touching Tcl.
    display_events = []
    chrome._on_display_change = lambda: display_events.append("changed")
    assert chrome._wndproc(100, 0x007E, 0, 0) == 0
    assert display_events == ["changed"]


def test_process_events_coalesces_display_change_and_reclamps():
    app = _new_ui_stub()
    reclamped = []
    app.desktop_widget = SimpleNamespace(reclamp=lambda: reclamped.append(True))
    app.popup = None
    app._events.put(("display_change", None))
    app._events.put(("display_change", None))

    app.events_ctrl._process_events()

    assert reclamped == [True]


def test_hidden_desktop_widget_set_quota_style_preserves_latest_display():
    from datetime import UTC, datetime

    widget = dw_mod.DesktopWidget.__new__(dw_mod.DesktopWidget)
    widget._closed = False
    widget._preferences = WidgetPreferences(visible=False)
    widget._size = (320, 180)
    widget.geometry = SimpleNamespace(set_minimum=lambda *_: None)
    old_state = MonitorViewState(status="unconfigured")
    old_display = quota_display(old_state)
    new_snapshot = UsageSnapshot(
        "agent_plan", datetime(2026, 11, 17, 10, 0, tzinfo=UTC), (QuotaWindow("five_hour", 30.0),)
    )
    new_state = MonitorViewState(status="ok", snapshot=new_snapshot)
    new_display = quota_display(new_state)

    widget._state = old_state
    widget._display = old_display
    widget._dirty_render = False
    widget._spinner_after = None
    widget.card = SimpleNamespace(quota_style="default", display=old_display)
    widget.window = SimpleNamespace(
        winfo_viewable=lambda: False,
        tk=SimpleNamespace(call=lambda *_: 96 / 72),
    )

    widget.render(new_state, new_display)
    assert widget._display == new_display
    assert widget.card.display == old_display

    widget.set_quota_style("ring")
    assert widget._display == new_display


def test_history_window_resize_debounce_and_legacy_assign_button():
    import token_plan_monitor.ui_tk.history_view as hv_mod

    history = hv_mod.HistoryWindow.__new__(hv_mod.HistoryWindow)
    history._laid_out = True
    history._last_plot_width = 300.0
    history._resize_after = None
    history._plot_width = lambda: 420.0
    history._rebuild_document = lambda: None
    fake_window = _FakeRoot()
    history.window = fake_window

    history._on_canvas_resize(SimpleNamespace())
    history._on_canvas_resize(SimpleNamespace())
    assert [delay for delay, _, _ in fake_window.after_calls] == [80, 80]
    assert fake_window.cancelled == [fake_window.after_calls[0][2]]

    packed = {"state": False, "text": ""}

    class _FakeAssignButton:
        def configure(self, **kwargs):
            if "text" in kwargs:
                packed["text"] = kwargs["text"]

        def winfo_manager(self):
            return "pack" if packed["state"] else ""

        def pack(self, **_kwargs):
            packed["state"] = True

        def pack_forget(self):
            packed["state"] = False

    history.assign_button = _FakeAssignButton()
    history.state = MonitorViewState()
    history.plan = None
    history.kind = None
    history.plan_selector = SimpleNamespace(configure=lambda **_: None, pack=lambda **_: None, pack_forget=lambda: None, current=lambda *_: None)
    history.kind_selector = SimpleNamespace(configure=lambda **_: None, pack=lambda **_: None, pack_forget=lambda: None, current=lambda *_: None)
    history.filters = SimpleNamespace(pack=lambda **_: None, pack_forget=lambda: None)
    history.context_label = None
    history.refresh_button = None
    history.window = SimpleNamespace(title=lambda *_: None)

    history.render(MonitorViewState(unassigned_history=12))
    assert packed == {"state": True, "text": "为 12 条旧记录指定地域…"}
    history.render(MonitorViewState(unassigned_history=0))
    assert packed["state"] is False


def test_set_theme_updates_custom_widgets_via_set_theme_without_hex_remap(monkeypatch):
    from token_plan_monitor.core.appearance import LIGHT

    app = _new_ui_stub()
    app.theme = LIGHT
    app.colors = dict(LIGHT.colors)
    app.theme_mode = "light"
    app.quota_style = "default"
    app.settings_window = None
    app.popup = None
    app._tooltips = []
    app.theme_ctrl._configure_style = lambda: None
    app._render_state = lambda _state: None

    class _FakeTypedWidget:
        def __init__(self):
            self.themed = []

        def winfo_children(self):
            return []

        def set_theme(self, colors):
            self.themed.append(colors)

    panel = ug_mod.RoundedPanel.__new__(ug_mod.RoundedPanel)
    panel._themed = []
    panel.winfo_children = lambda: []
    panel.set_theme = lambda colors: panel._themed.append(colors)

    progress = ug_mod.RoundedProgress.__new__(ug_mod.RoundedProgress)
    progress._themed = []
    progress.winfo_children = lambda: []
    progress.set_theme = lambda colors: progress._themed.append(colors)

    ring = ug_mod.QuotaRing.__new__(ug_mod.QuotaRing)
    ring._themed = []
    ring.winfo_children = lambda: []
    ring.set_theme = lambda colors: ring._themed.append(colors)

    body = ug_mod.ScrollableBody.__new__(ug_mod.ScrollableBody)
    body._themed = []
    body.winfo_children = lambda: []
    body.set_theme = lambda colors: body._themed.append(colors)

    app.root = SimpleNamespace(winfo_children=lambda: [panel, progress, ring, body])
    app.theme_ctrl._set_theme("dark")

    for widget in (panel, progress, ring, body):
        assert len(widget._themed) == 1
        assert widget._themed[0]["surface"] == app.colors["surface"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_desktop_widget_right_click_opens_menu_once_and_defers_settings(tmp_path, monkeypatch, tk_root):
    from token_plan_monitor.core.appearance import LIGHT
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.ui_tk.popup_menu import FloatingMenu

    root = tk_root
    settings_calls = []
    widget = None
    try:
        storage = Storage(tmp_path)
        widget = dw_mod.DesktopWidget(
            root,
            storage,
            on_open=lambda: None,
            on_refresh=lambda: None,
            on_settings=lambda: settings_calls.append(True),
            on_exit=lambda: None,
            on_preferences_changed=lambda: None,
            colors=LIGHT.colors,
            font_family="Segoe UI",
        )
        root.update()
        popup_calls = []
        orig_popup = FloatingMenu.popup

        def spy_popup(menu_self, x, y, **kwargs):
            popup_calls.append(menu_self)
            orig_popup(menu_self, x, y, **kwargs)
            assert menu_self.winfo_exists()

        monkeypatch.setattr(FloatingMenu, "popup", spy_popup)
        widget.card.event_generate("<Button-3>", x=20, y=20, rootx=100, rooty=100)
        assert len(popup_calls) == 1
        first_menu = popup_calls[0]
        assert first_menu.winfo_exists()
        assert first_menu.invoke("设置")
        # Deferred: must not run synchronously inside invoke.
        assert settings_calls == []
        root.update()
        assert len(settings_calls) == 1
        assert not first_menu.winfo_exists()

        widget.card.event_generate("<Button-3>", x=20, y=20, rootx=100, rooty=100)
        assert len(popup_calls) == 2
        second_menu = popup_calls[1]
        assert second_menu.winfo_exists()
        widget.card.event_generate("<Button-3>", x=20, y=20, rootx=120, rooty=120)
        assert len(popup_calls) == 3
        assert not second_menu.winfo_exists()
        assert popup_calls[2].invoke("设置")
        root.update()
        assert len(settings_calls) == 2
    finally:
        FloatingMenu.close_active()
        if widget is not None:
            widget.close()
        import gc
        gc.collect()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_desktop_widget_action_button_click_does_not_leak_to_card_release(tmp_path, tk_root):
    from token_plan_monitor.core.appearance import LIGHT
    from token_plan_monitor.core.storage import Storage

    root = tk_root
    settings_calls = []
    widget = None
    try:
        storage = Storage(tmp_path)
        widget = dw_mod.DesktopWidget(
            root,
            storage,
            on_open=lambda: None,
            on_refresh=lambda: None,
            on_settings=lambda: settings_calls.append(True),
            on_exit=lambda: None,
            on_preferences_changed=lambda: None,
            colors=LIGHT.colors,
            font_family="Segoe UI",
        )
        root.update()
        btn = widget.action_button
        btn.event_generate("<ButtonPress-1>", x=10, y=10, rootx=100, rooty=100)
        btn.event_generate("<ButtonRelease-1>", x=10, y=10, rootx=100, rooty=100)
        root.update()
        assert len(settings_calls) == 1
    finally:
        if widget is not None:
            widget.close()
        import gc
        gc.collect()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_agent_island_menu_guards_reentry_and_defers_settings(monkeypatch, tk_root):
    from token_plan_monitor.core.appearance import LIGHT
    from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow
    from token_plan_monitor.ui_tk.popup_menu import FloatingMenu

    root = tk_root
    settings_calls = []
    island = None
    try:
        island = AgentIslandWindow(
            root,
            colors=LIGHT.colors,
            font_family="Segoe UI",
            on_open=lambda: None,
            on_save_position=lambda _x, _y: None,
            on_open_settings=lambda: settings_calls.append(True),
        )
        popup_calls = []
        orig_popup = FloatingMenu.popup

        def spy_popup(menu_self, x, y, **kwargs):
            popup_calls.append(menu_self)
            # Re-entry during popup open must be rejected cleanly.
            assert island._show_menu(SimpleNamespace(x_root=100, y_root=100)) == "break"
            orig_popup(menu_self, x, y, **kwargs)

        monkeypatch.setattr(FloatingMenu, "popup", spy_popup)
        result = island._show_menu(SimpleNamespace(x_root=100, y_root=100))
        assert result == "break"
        assert len(popup_calls) == 1
        first_menu = popup_calls[0]
        assert first_menu.winfo_exists()
        # Second right-click destroys the previous menu before opening a new one.
        island._show_menu(SimpleNamespace(x_root=110, y_root=110))
        assert len(popup_calls) == 2
        assert not first_menu.winfo_exists()

        before = len(settings_calls)
        assert popup_calls[1].invoke("Agent 监控设置…")
        assert len(settings_calls) == before
        root.update()
        assert len(settings_calls) == before + 1
    finally:
        FloatingMenu.close_active()
        if island is not None:
            island.close()
        import gc
        gc.collect()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_open_settings_skips_sync_focus_recreates_destroyed_and_guards_focus_account(monkeypatch, tk_root):
    import tkinter as tk

    root = tk_root
    events = []

    class _FakeDialog:
        def __init__(self, _app):
            self.window = tk.Toplevel(root)
            self.window.withdraw()
            self.body = object()
            self.shown = []
            self.focused = 0

        def open(self, page="account"):
            events.append(("open", page))
            return self.window

        def show_page(self, page):
            self.shown.append(page)

        def focus(self):
            events.append(("focus",))

        def focus_account(self):
            events.append(("focus_account",))
            self.focused += 1

        def close(self):
            if self.window.winfo_exists():
                self.window.destroy()

    monkeypatch.setattr(ui_mod, "SettingsDialog", _FakeDialog)
    try:
        app = _new_ui_stub()
        app._settings_dialog = None
        app.settings_window = None
        app.settings_body = None

        app.open_settings("account")
        assert events == [("open", "account")]
        first = app._settings_dialog

        # External destruction should cleanly recreate on next open_settings.
        first.window.destroy()
        app.open_settings("account")
        assert app._settings_dialog is not first
        assert events == [("open", "account"), ("open", "account")]

        # SettingsDialog.focus_account() must be a safe no-op after destruction.
        from token_plan_monitor.ui_tk.settings_view import SettingsDialog

        real_dialog = SettingsDialog(app)
        real_dialog.page = "account"
        real_dialog.window = app._settings_dialog.window
        real_dialog.entries["access_key"] = tk.Entry(real_dialog.window)
        real_dialog.window.destroy()
        real_dialog.focus_account()
    finally:
        import gc
        gc.collect()


def test_report_callback_exception_logs_when_stderr_is_none(monkeypatch, caplog):
    app = _new_ui_stub()
    monkeypatch.setattr(sys, "stderr", None)
    try:
        raise RuntimeError("boom in callback")
    except RuntimeError as exc:
        with caplog.at_level(logging.ERROR):
            app.lifecycle_ctrl._report_callback_exception(RuntimeError, exc, exc.__traceback__)
    assert "Tkinter callback failed" in caplog.text
    assert "RuntimeError: boom in callback" in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_single_window_navigation_reuses_popup_and_rolls_back_theme(tmp_path):
    import tkinter as tk

    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.ui_tk.win32_display import dpi_scale

    refreshes = []
    fake_monitor = SimpleNamespace(
        on_state=None,
        notifier=None,
        get_state=lambda: MonitorViewState(status="unconfigured"),
        request_refresh=lambda: refreshes.append(True),
        start=lambda: None,
        stop=lambda: None,
    )
    app = ui_mod.MonitorUI(fake_monitor, Storage(tmp_path))
    try:
        app._create_popup()
        app._render_state(MonitorViewState(status="unconfigured"))

        # First-open directly into settings must preserve the 600px width instead of
        # being clobbered back to the overview width during centering.
        app.open_settings("account")
        app.root.update()
        assert app.settings_window is app.popup
        assert app.popup.winfo_width() >= round(600 * dpi_scale(app.popup))

        app.show_popup()
        app.root.update()
        toplevels = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert toplevels == [app.popup]

        app.open_history()
        app.root.update()
        assert app.history is not None
        assert app.history.window is app.popup
        assert [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)] == [app.popup]

        # Re-entering history updates the title and keeps <Return> shortcut working.
        app._render_state(MonitorViewState(status="ok"))
        app.show_popup()
        app.root.update()
        app.open_history()
        app.root.update()
        assert "用量历史" in app.popup.title()
        app.popup_ctrl._on_popup_return(SimpleNamespace(widget=app.popup))
        assert len(refreshes) == 1

        app.theme_ctrl._set_theme("light", persist=True)
        app.open_settings("preferences")
        app.root.update()
        assert app.settings_window is app.popup
        assert [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)] == [app.popup]

        # Unsaved theme preview rolls back when switching back to overview.
        app.theme_ctrl._set_theme("dark")
        assert app.theme.name == "dark"
        app.show_popup()
        app.root.update()
        assert app.theme.name == "light"
        assert app._settings_dialog is None
        assert app.popup.winfo_viewable()
    finally:
        app.shutdown()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_unified_width_in_window_nav_hide_order_and_history_cache(tmp_path, monkeypatch):
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.ui_tk.win32_display import dpi_scale

    fake_monitor = SimpleNamespace(
        on_state=None,
        notifier=None,
        get_state=lambda: MonitorViewState(status="ok"),
        request_refresh=lambda: None,
        start=lambda: None,
        stop=lambda: None,
    )
    app = ui_mod.MonitorUI(fake_monitor, Storage(tmp_path))
    try:
        app._create_popup()
        app._render_state(MonitorViewState(status="ok"))
        app.show_popup()
        app.root.update()

        expected_min_w = round(600 * dpi_scale(app.popup))
        initial_w = app.popup.winfo_width()
        assert initial_w >= expected_min_w

        # In-window navigation must keep width constant and avoid redundant deiconify/focus_force.
        redundant_calls: list[str] = []
        orig_deiconify = app.popup.deiconify
        orig_focus_force = app.popup.focus_force
        monkeypatch.setattr(app.popup, "deiconify", lambda: (redundant_calls.append("deiconify"), orig_deiconify()))
        monkeypatch.setattr(app.popup, "focus_force", lambda: (redundant_calls.append("focus_force"), orig_focus_force()))

        app.popup_ctrl._navigate_main_view("tokens")
        app.root.update()
        assert app.popup.winfo_width() == initial_w
        assert app.token_stats_view is not None
        assert app._tokens_frame.winfo_ismapped()
        assert app._tokens_frame.winfo_height() > 1

        app.popup_ctrl._navigate_main_view("history")
        app.root.update()
        assert app.popup.winfo_width() == initial_w
        assert app.history is not None

        rebuild_calls = 0
        orig_inner = app.history._rebuild_document_inner

        def counted_inner(*args, **kwargs):
            nonlocal rebuild_calls
            rebuild_calls += 1
            return orig_inner(*args, **kwargs)

        monkeypatch.setattr(app.history, "_rebuild_document_inner", counted_inner)

        app.popup_ctrl._navigate_main_view("settings")
        app.root.update()
        assert app.popup.winfo_width() == initial_w

        app.popup_ctrl._navigate_main_view("overview")
        app.root.update()
        assert app.popup.winfo_width() == initial_w

        # Re-entering history with unchanged state & width skips redundant rebuild.
        app.popup_ctrl._navigate_main_view("history")
        app.root.update()
        assert rebuild_calls == 0
        assert redundant_calls == []

        # Closing while on settings/history withdraws BEFORE resetting view to overview.
        app.popup_ctrl._navigate_main_view("settings")
        app.root.update()
        order: list[str] = []
        orig_withdraw = app.popup.withdraw
        orig_show = app.popup_ctrl._show_main_view

        def traced_withdraw():
            order.append("withdraw")
            return orig_withdraw()

        def traced_show(view, **kwargs):
            order.append(f"show:{view}")
            return orig_show(view, **kwargs)

        monkeypatch.setattr(app.popup, "withdraw", traced_withdraw)
        monkeypatch.setattr(app.popup_ctrl, "_show_main_view", traced_show)
        app.popup_ctrl._hide_main_window()
        assert order[:2] == ["withdraw", "show:overview"]
        assert not app.popup.winfo_viewable()
        assert app._settings_dialog is None
    finally:
        app.shutdown()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_settings_pages_build_lazily_and_history_renders_once(tmp_path, monkeypatch):
    from token_plan_monitor.core.storage import Storage

    fake_monitor = SimpleNamespace(
        on_state=None,
        notifier=None,
        get_state=lambda: MonitorViewState(status="ok"),
        request_refresh=lambda: None,
        start=lambda: None,
        stop=lambda: None,
    )
    app = ui_mod.MonitorUI(fake_monitor, Storage(tmp_path))
    try:
        app._create_popup()
        app._render_state(MonitorViewState(status="ok"))
        app.show_popup()
        app.root.update()

        # Opening settings builds only the initial page
        app.open_settings("account")
        app.root.update()
        dlg = app._settings_dialog
        assert dlg is not None
        assert dlg._built_pages == {"account"}

        # Switching to preferences builds preferences on demand
        dlg.show_page("preferences")
        app.root.update()
        assert dlg._built_pages == {"account", "preferences"}

        # Accessing an attribute on an unbuilt page triggers lazy build via __getattr__
        btn = dlg.agent_install_hook_btn
        assert btn is not None
        assert "agents" in dlg._built_pages

        # First-time embedded history open renders once (no 80ms resize double rebuild)
        from token_plan_monitor.ui_tk.history_view import HistoryWindow

        rebuild_calls = 0
        orig_inner = HistoryWindow._rebuild_document_inner

        def counted_inner(self, *args, **kwargs):
            nonlocal rebuild_calls
            rebuild_calls += 1
            return orig_inner(self, *args, **kwargs)

        monkeypatch.setattr(HistoryWindow, "_rebuild_document_inner", counted_inner)
        app.popup_ctrl._navigate_main_view("history")
        app.root.update()
        app.root.after(120, app.root.quit)
        app.root.mainloop()
        assert rebuild_calls == 1
    finally:
        app.shutdown()


def test_desktop_widget_and_agent_island_stay_out_of_taskbar(tmp_path, tk_root):
    if sys.platform != "win32":
        pytest.skip("Windows native taskbar styles")

    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
    from token_plan_monitor.core.appearance import DARK, LIGHT
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow
    from token_plan_monitor.ui_tk.desktop_widget import DesktopWidget

    user32 = ctypes.windll.user32

    def assert_toolwindow(win) -> None:
        hwnd = ug_mod.native_handle(win)
        exstyle = user32.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF
        assert exstyle & 0x00000080, f"missing WS_EX_TOOLWINDOW: {hex(exstyle)}"
        assert not (exstyle & 0x00040000), f"unexpected WS_EX_APPWINDOW: {hex(exstyle)}"

    root = tk_root
    dw = None
    ai = None
    try:
        dw = DesktopWidget(
            root,
            Storage(tmp_path),
            on_open=lambda: None,
            on_refresh=lambda: None,
            on_settings=lambda: None,
            on_exit=lambda: None,
            on_preferences_changed=lambda: None,
            colors=LIGHT.colors,
            font_family="Segoe UI",
        )
        root.update()
        assert_toolwindow(dw.window)

        dw.toggle_topmost()
        root.update()
        assert_toolwindow(dw.window)
        dw.toggle_topmost()
        root.update()
        assert_toolwindow(dw.window)

        dw.set_visible(False)
        root.update()
        dw.set_visible(True)
        root.update()
        dw.window.focus_force()
        root.update()
        assert_toolwindow(dw.window)

        dw._show_hover()
        root.update()
        assert dw._hover is not None
        assert_toolwindow(dw._hover)

        ai = AgentIslandWindow(
            root,
            colors=LIGHT.colors,
            font_family="Segoe UI",
            on_open=lambda: None,
            on_save_position=lambda _x, _y: None,
        )
        snap = AgentActivitySnapshot(
            sessions=(
                AgentSession(
                    session_key="s1",
                    agent_id="claude_code",
                    label="Claude",
                    phase="running",
                    source="hook",
                ),
            )
        )
        ai.update_state(snap, enabled=True, show_idle=True)
        root.update()
        assert_toolwindow(ai.window)

        ai._set_expanded(True)
        root.update()
        assert_toolwindow(ai.window)
        ai._set_expanded(False)
        root.update()
        assert_toolwindow(ai.window)

        ai.hide()
        root.update()
        ai.update_state(snap, enabled=True, show_idle=True)
        root.update()
        ai.window.focus_force()
        root.update()
        assert_toolwindow(ai.window)

        map_bind_before = ai.window.bind("<Map>")
        ai.set_theme(DARK.colors)
        root.update()
        ai.set_theme(LIGHT.colors)
        root.update()
        assert ai.window._material_surface == LIGHT.colors["surface"]
        assert ai.window.bind("<Map>") == map_bind_before
        assert_toolwindow(ai.window)
    finally:
        if ai is not None:
            ai.close()
        if dw is not None:
            dw.close()
        import gc
        gc.collect()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_windows_shutdown_detaches_monitor_callbacks(tmp_path):
    from token_plan_monitor.core.monitor import UsageMonitor
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.ui_tk.ui import MonitorUI

    storage = Storage(tmp_path)
    monitor = UsageMonitor(storage)
    app = MonitorUI(monitor, storage)
    try:
        assert app.monitor.on_state is not None
        assert app.monitor.notifier is not None
        assert app.agent_monitor.on_snapshot is not None
        assert app.agent_monitor.on_notify is not None
    finally:
        app.shutdown()

    assert monitor.on_state is None
    assert monitor.notifier is None
    assert app.agent_monitor.on_snapshot is None
    assert app.agent_monitor.on_notify is None


def test_background_notify_alert_defers_to_main_thread_and_clamps_utf16(monkeypatch):
    import token_plan_monitor.ui_tk.ui_tray as ui_tray_mod

    app = _new_ui_stub()
    delivered: list[tuple[str, str]] = []
    app.icon = SimpleNamespace(notify=lambda body, title: delivered.append((title, body)))
    app._tray_ready = True

    long_title = "🔔" * 40  # 80 UTF-16 code units -> clamped to 63 (31 emoji = 62 units)
    long_body = "x" * 300
    monkeypatch.setattr(ui_tray_mod, "alert_notification", lambda event, label: (long_title, long_body))

    thread = threading.Thread(
        target=lambda: app.tray_ctrl._notify_alert(AlertEvent("low_quota", "five_hour", "volcengine", 5.0, 10)),
    )
    thread.start()
    thread.join(timeout=2.0)

    # Background thread must never invoke icon.notify directly.
    assert delivered == []
    app.events_ctrl._process_events()
    assert len(delivered) == 1
    title, body = delivered[0]
    assert len(title.encode("utf-16-le")) // 2 <= 63
    assert len(body.encode("utf-16-le")) // 2 <= 255


def test_shutdown_clears_menu_stops_and_joins_tray_thread_before_destroy():
    app = _new_ui_stub()
    calls: list[str] = []

    class _FakeThread:
        def is_alive(self):
            return False

        def join(self, timeout=None):
            calls.append(f"join:{timeout}")

    class _FakeIcon:
        def __init__(self):
            self._menu = "menu"
            self._running = True

        @property
        def menu(self):
            return self._menu

        @menu.setter
        def menu(self, value):
            self._menu = value
            calls.append(f"menu_setter:{value}")

        def stop(self):
            calls.append("stop")

    class _FakeMonitor:
        on_state = object()
        notifier = object()

        def stop(self):
            calls.append("monitor_stop")

    fake_icon = _FakeIcon()
    app.icon = fake_icon
    app._tray_thread = _FakeThread()
    app.monitor = _FakeMonitor()
    app.popup = None
    app.settings_window = None
    app._claude_key_drafts = {}
    app._claude_drafts = {}
    app._pending_claude_writes = {}
    app.agent_island = None
    app.root.destroy = lambda: calls.append("destroy")

    app.shutdown()

    assert app.icon is None
    assert app._tray_thread is None
    assert fake_icon._menu is None
    assert not any(c.startswith("menu_setter:") for c in calls)
    assert calls.index("stop") < calls.index("join:2.0") < calls.index("destroy")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_shutdown_skips_theme_rollback_with_uncommitted_preview(tmp_path, monkeypatch, tk_root):
    from token_plan_monitor.core.storage import Storage

    monkeypatch.setattr(ui_mod.tk, "Tk", lambda: tk_root)
    monkeypatch.setattr(tk_root, "destroy", lambda: None)
    fake_monitor = SimpleNamespace(
        on_state=None,
        notifier=None,
        get_state=lambda: MonitorViewState(status="unconfigured"),
        request_refresh=lambda: None,
        start=lambda: None,
        stop=lambda: None,
    )
    app = ui_mod.MonitorUI(fake_monitor, Storage(tmp_path))
    app._create_popup()
    app.lifecycle_ctrl._create_desktop_widget()
    app.theme_ctrl._set_theme("light", persist=True)
    app.open_settings("preferences")
    app.root.update()
    app.theme_ctrl._set_theme("dark")
    assert app.theme.name == "dark"
    # Even if desktop_widget is closed first, shutdown() must not raise TclError.
    app.desktop_widget.close()
    app.shutdown()
    assert app._settings_dialog is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native stderr")
def test_redirect_native_stderr_captures_py_fatal_error_in_fatal_log(tmp_path):
    import subprocess

    fatal_log = tmp_path / "fatal.log"
    script = (
        "import ctypes\n"
        "from pathlib import Path\n"
        "from token_plan_monitor.__main__ import _redirect_native_stderr\n"
        "ctypes.CDLL('ucrtbase')._set_abort_behavior(0, 3)\n"
        f"handle = Path({str(fatal_log)!r}).open('a', encoding='utf-8', buffering=1)\n"
        "_redirect_native_stderr(handle)\n"
        "ctypes.pythonapi.Py_FatalError(b'probe')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode != 0
    assert fatal_log.is_file()
    content = fatal_log.read_text(encoding="utf-8", errors="replace")
    assert "Fatal Python error: probe" in content
