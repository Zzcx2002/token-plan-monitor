"""Unit and GUI tests for CardHoverPreview, FloatingMenu, and Win32 tray menu."""
from __future__ import annotations

import ctypes
import queue
import sys
import tkinter as tk
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
from token_plan_monitor.agent.models import AgentPreferences
from token_plan_monitor.core.appearance import DARK, LIGHT
from token_plan_monitor.core.models import (
    MonitorViewState,
    QuotaWindow,
    UsageSnapshot,
    WindowTrend,
)
from token_plan_monitor.core.presentation import quota_display
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredViewState,
)
from token_plan_monitor.ui_tk.card_hover import (
    HOVER_WINDOW_TITLE,
    CardHoverPreview,
    build_menu_summary_header,
    compute_hover_geometry,
)
from token_plan_monitor.ui_tk.popup_menu import (
    FloatingMenu,
    MenuAction,
    MenuSeparator,
    compute_menu_geometry,
)
from token_plan_monitor.ui_tk.tk_icons import (
    menu_icon_image,
    radio_indicator_image,
    toggle_switch_image,
)

try:
    from token_plan_monitor.ui_tk.ui_tray import TrayController, _CustomMenuTrayIcon
except ModuleNotFoundError:  # pragma: no cover - non-Windows / headless CI without pystray
    TrayController = None  # type: ignore[assignment]
    _CustomMenuTrayIcon = None  # type: ignore[assignment]
from token_plan_monitor.ui_tk.win32_display import native_handle

_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000


@pytest.fixture(autouse=True)
def _close_floating_menu():
    yield
    try:
        FloatingMenu.close_active()
    except Exception:
        pass


def _sample_state() -> MonitorViewState:
    now = datetime.now(UTC).replace(microsecond=0)
    snap = UsageSnapshot(
        plan_type="agent_plan",
        plan_name="Agent Plan Large",
        queried_at=now,
        windows=(
            QuotaWindow(kind="five_hour", used_percent=24.6, quota=1000.0, used=246.0, reset_at=now + timedelta(hours=2, minutes=40)),
            QuotaWindow(kind="weekly", used_percent=58.2, quota=1000.0, used=582.0, reset_at=now + timedelta(days=3, hours=5)),
            QuotaWindow(kind="monthly", used_percent=91.4, quota=1000.0, used=914.0, reset_at=now + timedelta(days=11)),
        ),
    )
    trend = WindowTrend(
        kind="monthly",
        sample_count=6,
        span_seconds=3600.0,
        percent_per_hour=2.5,
        exhausted_at=now + timedelta(hours=3, minutes=20),
        resets_before_exhaustion=False,
    )
    return MonitorViewState(status="ok", snapshot=snap, trends=(trend,))


def _sample_metered() -> MeteredViewState:
    cfg = MeteredAccountConfig(
        account_id="acct-1",
        provider="deepseek",
        label="DeepSeek 主账号",
    )
    bal = MeteredBalance(currency="CNY", total_available=Decimal("42.50"))
    acct = MeteredAccountState(
        config=cfg,
        status="ok",
        balance=bal,
        today_cost=Decimal("2.45"),
        month_cost=Decimal("38.20"),
    )
    return MeteredViewState(accounts=(acct,))


def _sample_agents() -> AgentActivitySnapshot:
    now = datetime.now(UTC)
    return AgentActivitySnapshot(
        sessions=(
            AgentSession(
                agent_id="codex",
                label="Codex",
                phase="waiting_approval",
                source="hook",
                session_key="s1",
                detail="等待确认执行命令",
                started_at=now - timedelta(seconds=90),
                updated_at=now,
            ),
            AgentSession(
                agent_id="claude_code",
                label="Claude Code",
                phase="running",
                source="hook",
                session_key="s2",
                detail="正在编辑文件",
                started_at=now - timedelta(seconds=30),
                updated_at=now,
            ),
        ),
        observed_at=now,
    )


def _assert_toolwindow(win: tk.Toplevel) -> None:
    win.update_idletasks()
    hwnd = native_handle(win)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    exstyle = user32.GetWindowLongW(ctypes.c_void_p(hwnd), _GWL_EXSTYLE)
    assert exstyle & _WS_EX_TOOLWINDOW
    assert not (exstyle & _WS_EX_APPWINDOW)


def test_compute_hover_geometry_centers_flips_and_clamps():
    work = (0, 0, 1920, 1040)
    # Normal: centered above card
    x, y = compute_hover_geometry((800, 600, 320, 140), (304, 200), work, gap=10, margin=8)
    assert x == 808
    assert y == 390

    # Near top edge: flips below card
    x, y = compute_hover_geometry((800, 50, 320, 140), (304, 200), work, gap=10, margin=8)
    assert y == 50 + 140 + 10

    # Near right edge on secondary monitor: clamped inside work area
    sec_work = (1920, 0, 3840, 1040)
    x, y = compute_hover_geometry((3700, 700, 300, 140), (304, 200), sec_work, gap=10, margin=8)
    assert x == 3840 - 304 - 8
    assert y == 490


    # Negative coordinates on a monitor to the left of primary
    neg_work = (-1920, 0, 0, 1040)
    x, y = compute_hover_geometry((-1910, 600, 300, 140), (304, 200), neg_work, gap=10, margin=8)
    assert x == -1920 + 8
    assert y == 390


def test_compute_menu_geometry_tray_bottom_right_and_flips():
    work = (0, 0, 1920, 1040)
    # Tray bottom-right: right-aligned above taskbar cursor
    x, y = compute_menu_geometry(1850, 1060, 260, 420, work, align_x="right", align_y="above")
    assert x == 1850 - 260
    assert y == 1040 - 420 - 8

    # Cursor near right/bottom edge with left/below alignment flips cleanly
    x, y = compute_menu_geometry(1880, 980, 260, 300, work, align_x="left", align_y="below")
    assert x == 1880 - 260
    assert y == 980 - 300 - 6

    # Top-left corner flips right and stays within margin
    x, y = compute_menu_geometry(10, 10, 260, 300, work, align_x="right", align_y="above")
    assert x == 10
    assert y == 16

    # Negative monitor coordinates stay inside left monitor work area
    neg_work = (-1920, 0, 0, 1040)
    x, y = compute_menu_geometry(-50, 1020, 260, 320, neg_work, align_x="right", align_y="above")
    assert x == -310
    assert y == 1020 - 320 - 6


def test_menu_vector_icons_and_controls_render():
    kinds = (
        "details", "metered", "history", "refresh", "card", "island",
        "pin", "hide", "settings", "tune", "switch", "snap", "exit", "light", "dark", "system",
    )
    for kind in kinds:
        img = menu_icon_image(kind, 14, LIGHT.colors["text"])
        assert img.size == (14, 14)
        assert img.mode == "RGBA"
        assert img.getbbox() is not None

    for checked in (False, True):
        sw = toggle_switch_image(
            28, 16, checked,
            on_fill=DARK.colors["accent"],
            off_fill=DARK.colors["trough"],
            knob_fill=DARK.colors["button_text"],
        )
        assert sw.size == (28, 16)
        assert sw.getbbox() is not None

    for selected in (False, True):
        rad = radio_indicator_image(14, selected, accent=LIGHT.colors["accent"], border=LIGHT.colors["muted"])
        assert rad.size == (14, 14)
        assert rad.getbbox() is not None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_card_hover_preview_all_modes_themes_and_toolwindow(tk_root: tk.Tk):
    root = tk_root
    preview = None
    try:
        preview = CardHoverPreview(root, LIGHT.colors, "Microsoft YaHei UI")
        state = _sample_state()
        display = quota_display(state)
        metered = _sample_metered()
        agents = _sample_agents()
        work = (0, 0, 1920, 1040)

        # Plan mode with quota + metered + agents
        preview.show(
            anchor_rect=(1500, 820, 340, 150),
            work_area=work,
            state=state,
            display=display,
            metered_state=metered,
            agent_snapshot=agents,
            view_mode="plan",
        )
        root.update()
        assert preview.visible
        assert preview.window is not None
        assert preview.window.title() == HOVER_WINDOW_TITLE
        _assert_toolwindow(preview.window)

        # Theme switch while visible keeps valid geometry and dark palette
        preview.set_theme(DARK.colors)
        root.update()
        assert preview.visible

        # Metered mode
        preview.show(
            anchor_rect=(1500, 820, 340, 150),
            work_area=work,
            state=state,
            display=display,
            metered_state=metered,
            agent_snapshot=agents,
            view_mode="metered",
        )
        root.update()
        assert preview.visible

        # Unconfigured and error states
        for empty_state in (
            MonitorViewState(status="unconfigured"),
            MonitorViewState(status="error", error="连接超时"),
        ):
            preview.show(
                anchor_rect=(1500, 820, 340, 150),
                work_area=work,
                state=empty_state,
                display=quota_display(empty_state),
                view_mode="plan",
            )
            root.update()
            assert preview.visible

        preview.hide()
        root.update()
        assert not preview.visible
    finally:
        if preview is not None:
            preview.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_floating_menu_header_toggles_keyboard_deferred_and_singleton(tk_root: tk.Tk, monkeypatch):
    monkeypatch.setattr(FloatingMenu, "_start_dismiss_watcher", lambda self: None)
    root = tk_root
    called: list[str] = []
    try:
        state = _sample_state()
        display = quota_display(state)
        header = build_menu_summary_header(
            state,
            display,
            metered_state=_sample_metered(),
            agent_snapshot=_sample_agents(),
            on_click=lambda: called.append("header"),
        )
        items = [
            MenuAction("打开详细用量", lambda: called.append("details"), icon="details", primary=True),
            MenuAction("立即刷新", lambda: called.append("refresh"), icon="refresh", enabled=False),
            MenuSeparator(),
            MenuAction("桌面卡片", lambda: called.append("card"), icon="card", checked=True),
            MenuAction("退出", lambda: called.append("exit"), icon="exit", danger=True),
        ]
        m1 = FloatingMenu(root, colors=DARK.colors, font_family="Microsoft YaHei UI", items=items, header=header)
        m1.popup(1600, 980, align_x="right", align_y="above", work_area=(0, 0, 1920, 1040))
        root.update()
        assert m1.winfo_exists()
        assert FloatingMenu.active() is m1
        assert m1.window is not None
        _assert_toolwindow(m1.window)
        assert m1.labels() == ("打开详细用量", "立即刷新", "桌面卡片", "退出")

        # Disabled item cannot be invoked
        assert not m1.invoke("立即刷新")
        assert m1.winfo_exists()

        # Opening a second menu closes the first cleanly
        m2 = FloatingMenu(root, colors=LIGHT.colors, font_family="Microsoft YaHei UI", items=items, header=header)
        m2.popup(1500, 900, align_x="right", align_y="above", work_area=(0, 0, 1920, 1040))
        root.update()
        assert not m1.winfo_exists()
        assert FloatingMenu.active() is m2

        # Header invoke closes menu and defers callback
        assert m2.invoke("__header__")
        assert called == []
        assert not m2.winfo_exists()
        root.update()
        assert called == ["header"]

        # Keyboard navigation skips disabled item and activates via Return
        m3 = FloatingMenu(root, colors=LIGHT.colors, font_family="Microsoft YaHei UI", items=items)
        m3.popup(500, 500, work_area=(0, 0, 1920, 1040))
        root.update()
        m3._on_key_move(1)   # selects index 0 ("打开详细用量")
        m3._on_key_move(1)   # skips disabled index 1 -> selects index 3 ("桌面卡片")
        assert m3._hover_id is not None
        assert m3._activate_target(m3._hover_id)
        assert called == ["header"]
        root.update()
        assert called == ["header", "card"]
    finally:
        FloatingMenu.close_active()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_tray_custom_right_click_routes_to_floating_menu(tk_root: tk.Tk, monkeypatch):
    root = tk_root
    captured_clicks: list[tuple[int, int]] = []
    try:
        # 1. Verify _CustomMenuTrayIcon intercepts WM_RBUTTONUP with nonzero hwnd and handles GetCursorPos fallback
        if _CustomMenuTrayIcon is None or TrayController is None:
            pytest.skip("pystray is required for tray controller tests")
        native_calls: list[tuple[object, object]] = []
        monkeypatch.setattr(
            _CustomMenuTrayIcon.__mro__[1],
            "_on_notify",
            lambda self, wp, lp: native_calls.append((wp, lp)),
        )
        fg_calls: list[int] = []
        cursor_ok = {"val": True, "pos": (1820, 1050)}

        class _FakeTrayUser32:
            def SetForegroundWindow(self, hwnd):
                fg_calls.append(hwnd.value if hasattr(hwnd, "value") else int(hwnd))
                return 1

            def GetCursorPos(self, pt_ref):
                if not cursor_ok["val"]:
                    return 0
                pt_ref._obj.x, pt_ref._obj.y = cursor_ok["pos"]
                return 1

        monkeypatch.setattr("token_plan_monitor.ui_tk.ui_tray._tray_user32", lambda: _FakeTrayUser32())
        icon = _CustomMenuTrayIcon(
            "test-tray",
            on_right_click=lambda anchor: captured_clicks.append(anchor),
        )
        icon._hwnd = 0x1234
        icon._on_notify(0, 0x0205)  # WM_RBUTTONUP
        assert captured_clicks == [(1820, 1050)]
        assert fg_calls == [0x1234]
        assert native_calls == []

        # GetCursorPos failure passes None (triggers winfo_pointer fallback) rather than (0, 0)
        cursor_ok["val"] = False
        icon._on_notify(0, 0x0205)
        assert captured_clicks[-1] is None

        # Left click (WM_LBUTTONUP = 0x0202) delegates to parent
        icon._on_notify(0, 0x0202)
        assert native_calls == [(0, 0x0202)]

        # 2. Verify TrayController._show_tray_menu opens FloatingMenu and defers actions
        opened: list[str] = []
        host = SimpleNamespace(
            root=root,
            _closing=False,
            _events=queue.Queue(),
            colors=DARK.colors,
            font_family="Microsoft YaHei UI",
            _state=_sample_state(),
            _display=quota_display(_sample_state()),
            _metered_state=_sample_metered(),
            _agent_snapshot=_sample_agents(),
            agent_preferences=AgentPreferences(enabled=True, show_floating_island=True),
            desktop_widget=SimpleNamespace(visible=True, topmost=False),
            show_popup=lambda: opened.append("show"),
            open_metered_details=lambda: opened.append("metered"),
            open_history=lambda: opened.append("history"),
            popup_ctrl=SimpleNamespace(_quota_action=lambda: opened.append("quota")),
            open_settings=lambda tab=None: opened.append(f"settings:{tab}"),
            shutdown=lambda: opened.append("exit"),
        )
        ctrl = TrayController(host)
        ctrl._show_tray_menu((1840, 1020))
        root.update()
        menu = FloatingMenu.active()
        assert menu is not None
        assert "打开详细用量" in menu.labels()
        assert "桌面卡片" in menu.labels()
        assert "Agent 悬浮胶囊" in menu.labels()
        assert "退出" in menu.labels()
        assert menu.invoke("用量历史")
        assert opened == []
        root.update()
        assert opened == ["history"]
    finally:
        FloatingMenu.close_active()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_floating_menu_dismiss_guard_handles_denied_foreground_and_fast_outside_click(tk_root: tk.Tk, monkeypatch):
    import token_plan_monitor.ui_tk.popup_menu as pm

    root = tk_root
    fake_state = {"fg": 0xAAAA, "keys": {0x01: 0, 0x02: 0, 0x04: 0}, "cursor": (50, 50)}

    class _FakeDismissUser32:
        def GetForegroundWindow(self):
            return fake_state["fg"]

        def GetAsyncKeyState(self, vk):
            val = fake_state["keys"].get(vk, 0)
            fake_state["keys"][vk] = val & ~0x0001  # bit 0 clears on read
            return val

        def GetCursorPos(self, pt_ref):
            pt_ref._obj.x, pt_ref._obj.y = fake_state["cursor"]
            return 1

    monkeypatch.setattr(pm, "_win32_dismiss_api", lambda: _FakeDismissUser32())
    monkeypatch.setattr(pm, "_focus_win32_window", lambda _hwnd: None)
    try:
        items = [MenuAction("打开详细用量", lambda: None, icon="details")]
        m = FloatingMenu(root, colors=DARK.colors, font_family="Microsoft YaHei UI", items=items)
        m.popup(400, 400, work_area=(0, 0, 1920, 1040))
        root.update()
        # Simulate SetForegroundWindow denied: fg stayed at initial_fg (0xAAAA) past grace period
        m._opened_at -= 1.0
        m._poll_outside_dismiss()
        assert m.winfo_exists(), "Menu must NOT self-dismiss when SetForegroundWindow was denied"

        # Fast click inside menu bounds (bit 0 set) keeps menu open
        bx1, by1, bx2, by2 = m._bounds
        fake_state["cursor"] = ((bx1 + bx2) // 2, (by1 + by2) // 2)
        fake_state["keys"][0x01] = 0x0001
        m._poll_outside_dismiss()
        assert m.winfo_exists()

        # Fast click outside menu bounds (bit 0 only, <25ms tap) dismisses immediately
        fake_state["cursor"] = (10, 10)
        fake_state["keys"][0x01] = 0x0001
        m._poll_outside_dismiss()
        assert not m.winfo_exists()

        # Foreground switch to another window dismisses after grace period
        fake_state["fg"] = 0xAAAA
        m2 = FloatingMenu(root, colors=LIGHT.colors, font_family="Microsoft YaHei UI", items=items)
        m2.popup(400, 400, work_area=(0, 0, 1920, 1040))
        root.update()
        m2._opened_at -= 1.0
        fake_state["fg"] = 0xBBBB
        m2._poll_outside_dismiss()
        assert not m2.winfo_exists()
    finally:
        FloatingMenu.close_active()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_floating_menu_compacts_to_fit_short_work_area_and_empty_status_is_muted(tk_root: tk.Tk):
    root = tk_root
    try:
        # Empty state resolves to muted badge tone (not green ok)
        empty_state = MonitorViewState(status="empty")
        empty_hdr = build_menu_summary_header(empty_state, quota_display(empty_state))
        assert empty_hdr.status_tone == "muted"

        # Full tray menu inside constrained work_area height (simulating 200% DPI / small screen)
        state = _sample_state()
        header = build_menu_summary_header(
            state, quota_display(state), metered_state=_sample_metered(), agent_snapshot=_sample_agents(),
        )
        items = [
            MenuAction(f"菜单项 {i}", lambda: None, icon="details")
            for i in range(10)
        ] + [MenuSeparator(), MenuAction("退出", lambda: None, icon="exit", danger=True)]
        m = FloatingMenu(root, colors=DARK.colors, font_family="Microsoft YaHei UI", items=items, header=header)
        short_work = (0, 0, 1920, 460)
        m.popup(1800, 455, align_x="right", align_y="above", work_area=short_work)
        root.update()
        assert m.winfo_exists()
        assert m.window is not None
        assert m.window.winfo_height() <= short_work[3] - short_work[1]
        assert any(isinstance(e, MenuAction) and e.label == "退出" for e in m._visible_items)
        assert len(m._visible_metered_rows) <= len(header.metered_rows)
    finally:
        FloatingMenu.close_active()


def test_process_events_coalesces_rapid_tray_menu_clicks():
    from token_plan_monitor.ui_tk.ui import MonitorUI
    from token_plan_monitor.ui_tk.ui_events import EventsController

    app = MonitorUI.__new__(MonitorUI)
    app._closing = False
    app._events = queue.Queue()
    app._display_second = -1
    app._state = MonitorViewState(status="unconfigured")
    app._display = quota_display(app._state)
    app._settings_dialog = None
    app.claude_ctrl = SimpleNamespace(_drain_model_catalog=lambda: None)
    app.codex_ctrl = SimpleNamespace(_drain_codex_model_catalog=lambda: None)
    app._render_state = lambda _s: None
    shown: list[object] = []
    app.tray_ctrl = SimpleNamespace(_show_tray_menu=lambda anchor: shown.append(anchor))
    app.root = SimpleNamespace(after=lambda _ms, _cb: "tok")

    app._events.put(("tray_menu", (1800, 1040)))
    app._events.put(("tray_menu", (1810, 1045)))
    EventsController(app)._process_events()
    assert shown == [(1810, 1045)]
