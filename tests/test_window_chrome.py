import ctypes
import sys
import tkinter as tk
from ctypes import wintypes as wt
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from token_plan_monitor.core.appearance import LIGHT
from token_plan_monitor.ui_tk import window_chrome as wc_mod
from token_plan_monitor.ui_tk.win32_effects import apply_window_effects
from token_plan_monitor.ui_tk.window_chrome import WindowChrome, resize_hit


@pytest.mark.parametrize("x,y,result", [(1, 1, 13), (150, 1, 12), (299, 1, 14),
    (1, 100, 10), (299, 100, 11), (1, 199, 16), (150, 199, 15), (299, 199, 17), (150, 100, 1)])
def test_all_native_resize_edges_and_client_content(x, y, result):
    assert resize_hit(x, y, 300, 200, 6) == result


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native HWND hit-testing")
def test_window_chrome_drag_bindings_and_button_hit_testing(tk_root):
    window = tk.Toplevel(tk_root)
    try:
        window.configure(background=LIGHT.colors["surface"])
        window.geometry("440x360+80+80")
        chrome = WindowChrome(window, "套餐用量", LIGHT.colors, "Segoe UI", window.withdraw)
        window.update()
        apply_window_effects(window, LIGHT.colors["surface"], glass=False)
        window.attributes("-topmost", True)
        window.lift()
        window.update()

        for widget in (chrome.header, chrome.title, chrome.actions, chrome.controls):
            assert widget.bind("<ButtonPress-1>")
            assert widget.bind("<Double-Button-1>")
        assert not chrome.buttons["close"].bind("<Double-Button-1>")

        user = ctypes.windll.user32
        user.WindowFromPoint.argtypes = [wt.POINT]
        user.WindowFromPoint.restype = wt.HWND

        def hit_self(px: int, py: int) -> bool:
            target = user.WindowFromPoint(wt.POINT(px, py))
            return user.GetAncestor(target, 2) == chrome.hwnd

        assert hit_self(
            chrome.header.winfo_rootx() + chrome.header.winfo_width() // 2,
            chrome.header.winfo_rooty() + chrome.header.winfo_height() // 2,
        )
        for btn in chrome.buttons.values():
            rx, ry, rw, rh = btn.winfo_rootx(), btn.winfo_rooty(), btn.winfo_width(), btn.winfo_height()
            for px, py in ((rx + 1, ry + 1), (rx + rw - 2, ry + rh - 2), (rx + rw // 2, ry + rh // 2)):
                assert hit_self(px, py)
    finally:
        if window.winfo_exists():
            window.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native WM_ERASEBKGND and HRGN")
def test_window_chrome_surface_brush_erasebkgnd_and_sync_region(tk_root):
    from token_plan_monitor.core.appearance import DARK

    window = tk.Toplevel(tk_root)
    try:
        window.geometry("440x360+80+80")
        chrome = WindowChrome(window, "订阅用量", LIGHT.colors, "Segoe UI", window.withdraw)
        window.update()

        first_brush = chrome._bg_brush
        assert first_brush != 0
        hdc = chrome.user.GetDC(chrome.hwnd)
        try:
            assert chrome._wndproc(chrome.hwnd, 0x0014, hdc, 0) == 1
        finally:
            chrome.user.ReleaseDC(chrome.hwnd, hdc)

        chrome.set_theme(DARK.colors)
        assert chrome._bg_brush != 0
        assert chrome._bg_brush != first_brush

        chrome.last_region = None
        chrome.sync_region(redraw=False)
        first_region = chrome.last_region
        assert first_region is not None
        chrome.sync_region(redraw=False)
        assert chrome.last_region == first_region

        window.destroy()
        assert chrome._bg_brush == 0
    finally:
        if window.winfo_exists():
            window.destroy()


def test_window_chrome_drag_uses_post_message_not_send_message():
    chrome = WindowChrome.__new__(WindowChrome)
    chrome.hwnd = 0x1234
    chrome.window = Mock()
    chrome.window.winfo_exists.return_value = True
    chrome.user = SimpleNamespace(
        ReleaseCapture=Mock(return_value=1),
        PostMessageW=Mock(return_value=1),
        SendMessageW=Mock(side_effect=AssertionError("SendMessageW must not be called in _drag")),
    )

    chrome._drag(SimpleNamespace(x_root=120, y_root=240))

    chrome.user.ReleaseCapture.assert_called_once_with()
    expected_pos = ((240 & 0xFFFF) << 16) | (120 & 0xFFFF)
    chrome.user.PostMessageW.assert_called_once_with(0x1234, 0x00A1, 2, expected_pos)
    chrome.user.SendMessageW.assert_not_called()


def test_window_chrome_skips_tkchild_subclasses_outer_and_cleans_up_without_callwindowproc0(monkeypatch):
    monkeypatch.setattr(wc_mod, "_ACTIVE_SUBCLASSES", {})
    child_hwnd = 1001
    outer_hwnd = 2002
    mapped = {"ready": False}
    call_window_proc_args: list[tuple[int, int, int, int, int]] = []
    removed_calls: list[tuple[int, int]] = []
    subclassed_calls: list[tuple[int, int]] = []

    fake_user = SimpleNamespace(
        GetWindowLongPtrW=lambda hwnd, idx: 0x00C00000,
        SetWindowLongPtrW=lambda hwnd, idx, val: 1,
        SetWindowPos=lambda *args: 1,
        CallWindowProcW=lambda old, hwnd, msg, wp, lp: call_window_proc_args.append((old, hwnd, msg, wp, lp)) or 0,
        DefWindowProcW=lambda hwnd, msg, wp, lp: 0,
    )
    fake_comctl32 = SimpleNamespace(
        SetWindowSubclass=lambda hwnd, cb, sid, ref: subclassed_calls.append((hwnd, sid)) or 1,
        DefSubclassProc=lambda hwnd, msg, wp, lp: 0,
        RemoveWindowSubclass=lambda hwnd, cb, sid: removed_calls.append((hwnd, sid)) or 1,
    )

    monkeypatch.setattr(wc_mod, "native_handle", lambda _win: outer_hwnd if mapped["ready"] else child_hwnd)

    chrome = WindowChrome.__new__(WindowChrome)
    chrome.window = Mock()
    chrome.window.winfo_exists.return_value = True
    chrome.window.winfo_id.return_value = child_hwnd
    chrome.hwnd = 0
    chrome.old_proc = 0
    chrome._subclassed_hwnd = 0
    chrome.pending = None
    chrome._bg_brush = 0
    chrome._subclass_cb = wc_mod.SUBCLASSPROC(chrome._subclass_proc)
    chrome.user = fake_user
    chrome.gdi = SimpleNamespace(DeleteObject=lambda obj: 1)
    chrome._comctl32 = fake_comctl32

    # Before mapping, native_handle == winfo_id() (TkChild): must not subclass.
    chrome._install()
    assert chrome.hwnd == 0
    assert chrome._subclassed_hwnd == 0
    assert subclassed_calls == []
    assert wc_mod._ACTIVE_SUBCLASSES == {}

    # After mapping, native_handle returns outer TkTopLevel != winfo_id().
    mapped["ready"] = True
    chrome._install()
    assert chrome.hwnd == outer_hwnd
    assert chrome._subclassed_hwnd == outer_hwnd
    assert chrome.hwnd != chrome.window.winfo_id()
    assert subclassed_calls == [(outer_hwnd, wc_mod._SUBCLASS_ID)]
    assert (outer_hwnd, wc_mod._SUBCLASS_ID) in wc_mod._ACTIVE_SUBCLASSES

    # WM_NCDESTROY uninstalls subclass and never calls CallWindowProcW(0, ...).
    chrome._wndproc(outer_hwnd, 0x82, 0, 0)
    assert chrome._subclassed_hwnd == 0
    assert wc_mod._ACTIVE_SUBCLASSES == {}
    assert removed_calls == [(outer_hwnd, wc_mod._SUBCLASS_ID)]
    assert all(args[0] != 0 for args in call_window_proc_args)

    # _destroy() is idempotent after WM_NCDESTROY.
    chrome._destroy(SimpleNamespace(widget=chrome.window))
    assert wc_mod._ACTIVE_SUBCLASSES == {}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native TkTopLevel subclassing")
def test_window_chrome_native_unmapped_then_mapped_subclass_cleanup(tk_root):
    wc_mod._ACTIVE_SUBCLASSES.clear()
    window = tk.Toplevel(tk_root)
    try:
        window.withdraw()
        window.geometry("440x360+80+80")
        chrome = WindowChrome(window, "订阅用量", LIGHT.colors, "Segoe UI", window.withdraw)
        assert chrome._subclassed_hwnd == 0
        assert (window.winfo_id(), wc_mod._SUBCLASS_ID) not in wc_mod._ACTIVE_SUBCLASSES

        window.deiconify()
        window.update()
        assert chrome.hwnd != window.winfo_id()
        assert chrome._subclassed_hwnd == chrome.hwnd
        assert (chrome.hwnd, wc_mod._SUBCLASS_ID) in wc_mod._ACTIVE_SUBCLASSES

        hwnd = chrome.hwnd
        window.destroy()
        assert (hwnd, wc_mod._SUBCLASS_ID) not in wc_mod._ACTIVE_SUBCLASSES
    finally:
        if window.winfo_exists():
            window.destroy()


def test_uninstall_subclass_stale_hwnd_does_not_evict_other_chrome(monkeypatch):
    monkeypatch.setattr(wc_mod, "_ACTIVE_SUBCLASSES", {})
    reused_hwnd = 0x5555

    chrome_old = WindowChrome.__new__(WindowChrome)
    chrome_old.hwnd = reused_hwnd
    chrome_old._subclassed_hwnd = 0
    chrome_old.old_proc = 0
    chrome_old.user = None
    chrome_old._comctl32 = None
    chrome_old._subclass_cb = object()

    chrome_new = WindowChrome.__new__(WindowChrome)
    chrome_new.hwnd = reused_hwnd
    chrome_new._subclassed_hwnd = reused_hwnd
    chrome_new.old_proc = 0
    chrome_new.user = None
    chrome_new._comctl32 = None
    chrome_new._subclass_cb = object()

    wc_mod._ACTIVE_SUBCLASSES[(reused_hwnd, wc_mod._SUBCLASS_ID)] = chrome_new._subclass_cb

    chrome_old._uninstall_subclass(reused_hwnd, force=True)

    assert wc_mod._ACTIVE_SUBCLASSES[(reused_hwnd, wc_mod._SUBCLASS_ID)] is chrome_new._subclass_cb


@pytest.mark.parametrize(
    "x,y,result",
    [
        # Rounded arc diagonal and L-shaped arms for all 4 corners (width=300, height=200, edge=7, corner=18)
        (6, 6, 13),
        (15, 3, 13),
        (3, 15, 13),
        (293, 6, 14),
        (285, 3, 14),
        (297, 15, 14),
        (6, 193, 16),
        (15, 197, 16),
        (3, 185, 16),
        (293, 193, 17),
        (285, 197, 17),
        (297, 185, 17),
        # Straight edges outside corner arm
        (150, 3, 12),
        (18, 3, 12),
        (150, 197, 15),
        (3, 100, 10),
        (3, 18, 10),
        (297, 100, 11),
        # Interior top-right close button area and client content must NEVER be intercepted
        (286, 10, 1),
        (12, 10, 1),
        (150, 100, 1),
        (286, 190, 1),
    ],
)
def test_resize_hit_with_l_shaped_corner_arms(x, y, result):
    assert resize_hit(x, y, 300, 200, 7, corner=18) == result


@pytest.mark.parametrize(
    "x,y,expected_ht,expected_cursor",
    [
        (2, 100, 10, "size_we"),
        (398, 100, 11, "size_we"),
        (200, 2, 12, "size_ns"),
        (6, 6, 13, "size_nw_se"),
        (388, 3, 14, "size_ne_sw"),
        (200, 298, 15, "size_ns"),
        (14, 297, 16, "size_ne_sw"),
        (394, 294, 17, "size_nw_se"),
    ],
)
def test_child_resize_motion_cursor_and_press_posts_nclbuttondown(x, y, expected_ht, expected_cursor):
    chrome = WindowChrome.__new__(WindowChrome)
    chrome.hwnd = 0x2222
    chrome._resize_edge = 7
    chrome._corner_hit = 18
    chrome._saved_cursors = {}
    chrome.window = Mock()
    chrome.window.winfo_exists.return_value = True

    def _get_rect(_hwnd, rect_ptr):
        rect = ctypes.cast(rect_ptr, ctypes.POINTER(wt.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = 100, 50, 500, 350
        return 1

    chrome.user = SimpleNamespace(
        IsZoomed=lambda _h: 0,
        IsIconic=lambda _h: 0,
        GetWindowRect=_get_rect,
        ReleaseCapture=Mock(return_value=1),
        PostMessageW=Mock(return_value=1),
        SendMessageW=Mock(side_effect=AssertionError("SendMessageW must not be called")),
    )

    state = {"cursor": "hand2"}

    class _FakeWidget:
        def cget(self, key: str) -> str:
            assert key == "cursor"
            return state["cursor"]

        def configure(self, **kwargs) -> None:
            if "cursor" in kwargs:
                state["cursor"] = kwargs["cursor"]

        def winfo_exists(self) -> bool:
            return True

    widget = _FakeWidget()
    x_root, y_root = 100 + x, 50 + y

    # Motion on edge/corner switches cursor and returns "break"
    assert chrome._on_resize_motion(SimpleNamespace(widget=widget, x_root=x_root, y_root=y_root)) == "break"
    assert state["cursor"] == expected_cursor
    assert chrome._saved_cursors[widget] == "hand2"

    # Motion back into interior restores saved cursor
    assert chrome._on_resize_motion(SimpleNamespace(widget=widget, x_root=250, y_root=150)) is None
    assert state["cursor"] == "hand2"
    assert widget not in chrome._saved_cursors

    # Motion onto edge again, then Leave restores cursor
    assert chrome._on_resize_motion(SimpleNamespace(widget=widget, x_root=x_root, y_root=y_root)) == "break"
    assert state["cursor"] == expected_cursor
    chrome._on_resize_leave(SimpleNamespace(widget=widget))
    assert state["cursor"] == "hand2"

    # Motion on edge while Button1 is held (e.g. scrollbar/text drag) restores cursor and returns None
    assert chrome._on_resize_motion(SimpleNamespace(widget=widget, x_root=x_root, y_root=y_root)) == "break"
    assert state["cursor"] == expected_cursor
    assert (
        chrome._on_resize_motion(SimpleNamespace(widget=widget, x_root=x_root, y_root=y_root, state=0x0100))
        is None
    )
    assert state["cursor"] == "hand2"
    assert widget not in chrome._saved_cursors

    # Press on edge restores cursor, posts WM_NCLBUTTONDOWN (0x00A1) with exact HT*, returns "break"
    assert chrome._on_resize_motion(SimpleNamespace(widget=widget, x_root=x_root, y_root=y_root)) == "break"
    assert chrome._on_resize_press(SimpleNamespace(widget=widget, x_root=x_root, y_root=y_root)) == "break"
    assert state["cursor"] == "hand2"
    expected_pos = ((y_root & 0xFFFF) << 16) | (x_root & 0xFFFF)
    chrome.user.ReleaseCapture.assert_called_once_with()
    chrome.user.PostMessageW.assert_called_once_with(0x2222, 0x00A1, expected_ht, expected_pos)
    chrome.user.SendMessageW.assert_not_called()

    # _drag on an edge/corner point must be ignored so caption move never hijacks resize
    chrome.user.ReleaseCapture.reset_mock()
    chrome.user.PostMessageW.reset_mock()
    chrome._drag(SimpleNamespace(x_root=x_root, y_root=y_root))
    chrome.user.PostMessageW.assert_not_called()


def test_dynamic_child_receives_resize_tag_and_destroy_unbinds(tk_root):
    window = tk.Toplevel(tk_root)
    try:
        window.geometry("440x360+80+80")
        chrome = WindowChrome(window, "订阅用量", LIGHT.colors, "Segoe UI", window.withdraw)
        window.update()

        tag = chrome._resize_tag
        assert window.bindtags()[0] == tag
        assert chrome.header.bindtags()[0] == tag
        assert chrome.buttons["close"].bindtags()[0] == tag
        for seq in ("<Motion>", "<Leave>", "<ButtonPress-1>"):
            assert window.bind_class(tag, seq)

        # Dynamically created child mapped later (e.g. tab switch to Settings/History/Tokens)
        tab_frame = tk.Frame(window)
        inner_canvas = tk.Canvas(tab_frame, width=120, height=80)
        inner_canvas.pack(fill="both", expand=True)
        tab_frame.pack(fill="both", expand=True)
        window.update()

        assert tab_frame.bindtags()[0] == tag
        assert inner_canvas.bindtags()[0] == tag
        assert inner_canvas in chrome._tagged_widgets

        # Destroying a child prunes it from _tagged_widgets
        inner_canvas.destroy()
        window.update()
        assert inner_canvas not in chrome._tagged_widgets

        # Destroying window unbinds all resize class bindings and clears tracking sets
        window.destroy()
        for seq in ("<Motion>", "<Leave>", "<ButtonPress-1>"):
            assert not tk_root.bind_class(tag, seq)
        assert chrome._tagged_widgets == set()
        assert chrome._saved_cursors == {}
    finally:
        if window.winfo_exists():
            window.destroy()


def test_popup_dynamic_wraplength_reflow_and_manual_resize_preservation(monkeypatch):
    from token_plan_monitor.ui_tk import ui_popup as popup_mod

    class _FakeLabel:
        def __init__(self) -> None:
            self.wraplength = 0

        def winfo_exists(self) -> bool:
            return True

        def configure(self, **kwargs) -> None:
            if "wraplength" in kwargs:
                self.wraplength = kwargs["wraplength"]

    class _FakePopup:
        def __init__(self, w: int, h: int) -> None:
            self.w = w
            self.h = h
            self.geometries: list[str] = []

        def winfo_width(self) -> int:
            return self.w

        def winfo_height(self) -> int:
            return self.h

        def winfo_x(self) -> int:
            return 100

        def winfo_y(self) -> int:
            return 100

        def update_idletasks(self) -> None:
            pass

        def geometry(self, spec: str) -> None:
            self.geometries.append(spec)
            size_part = spec.split("+")[0]
            w_str, h_str = size_part.split("x")
            self.w, self.h = int(w_str), int(h_str)

    popup = _FakePopup(400, 360)
    plan_lbl, status_lbl, err_lbl, empty_lbl = _FakeLabel(), _FakeLabel(), _FakeLabel(), _FakeLabel()
    geom = SimpleNamespace(
        initialized=True,
        suspend_save=False,
        pixel_size=(400, 360),
        set_minimum=Mock(),
    )
    ui = SimpleNamespace(
        popup=popup,
        popup_geometry=geom,
        _popup_positioned=True,
        _overview_saved_size=None,
        _auto_expanded_size=None,
        _popup_wrap_width=0,
        px=lambda n: n,
        plan_label=plan_lbl,
        status_label=status_lbl,
        error_details=err_lbl,
        empty_text_label=empty_lbl,
    )
    ctrl = popup_mod.PopupController(ui)

    monkeypatch.setattr(popup_mod, "dpi_scale", lambda _w: 1.0)
    monkeypatch.setattr(popup_mod, "window_work_area", lambda _w: (0, 0, 1920, 1080))

    # 1. Dynamic wraplength reflow on <Configure> (ignoring child events and <4px jitter)
    ctrl._on_popup_configure(SimpleNamespace(widget=object(), width=700, height=500))
    assert plan_lbl.wraplength == 0

    ctrl._on_popup_configure(SimpleNamespace(widget=popup, width=640, height=500))
    assert plan_lbl.wraplength == 460
    assert status_lbl.wraplength == 572
    assert err_lbl.wraplength == 572
    assert empty_lbl.wraplength == 568

    # Delta < 4px is skipped
    ctrl._on_popup_configure(SimpleNamespace(widget=popup, width=642, height=500))
    assert plan_lbl.wraplength == 460

    # Narrow width clamps to minimum wraplength
    ctrl._on_popup_configure(SimpleNamespace(widget=popup, width=260, height=340))
    assert plan_lbl.wraplength == 180
    assert status_lbl.wraplength == 220
    assert err_lbl.wraplength == 220
    assert empty_lbl.wraplength == 220

    # 2. Switching overview -> settings auto-expands and returns cleanly when NOT manually resized
    popup.w, popup.h = 400, 360
    ctrl._apply_view_size("settings", previous="overview")
    expanded = (popup.w, popup.h)
    assert ui._overview_saved_size == (400, 360)
    assert ui._auto_expanded_size == expanded
    # Programmatic <Configure> matching expanded size keeps auto_expanded_size intact
    ctrl._on_popup_configure(SimpleNamespace(widget=popup, width=expanded[0], height=expanded[1]))
    assert ui._auto_expanded_size == expanded

    ctrl._apply_view_size("overview", previous="settings")
    assert (popup.w, popup.h) == (400, 360)
    assert ui._auto_expanded_size is None
    assert ui._overview_saved_size is None

    # 3. Switching overview -> settings -> manual resize -> returning to overview preserves user size
    ctrl._apply_view_size("settings", previous="overview")
    assert ui._auto_expanded_size is not None
    # User stretches window larger
    popup.w, popup.h = expanded[0] + 140, expanded[1] + 80
    ctrl._on_popup_configure(SimpleNamespace(widget=popup, width=popup.w, height=popup.h))
    assert ui._auto_expanded_size is None
    ctrl._apply_view_size("overview", previous="settings")
    assert (popup.w, popup.h) == (expanded[0] + 140, expanded[1] + 80)

    # 4. Also preserves user size even if _apply_view_size sees changed size directly without <Configure>
    popup.w, popup.h = 400, 360
    ctrl._apply_view_size("settings", previous="overview")
    popup.w, popup.h = expanded[0] + 90, expanded[1] + 50
    ctrl._apply_view_size("overview", previous="settings")
    assert (popup.w, popup.h) == (expanded[0] + 90, expanded[1] + 50)
    assert ui._auto_expanded_size is None


@pytest.mark.parametrize(
    "x,y,expected",
    [
        # Rounded-corner arc (radius=16, diagonal 4.69px) and L-shaped corner arms on 320x124 card
        (5, 5, "nw"),
        (14, 3, "nw"),
        (3, 14, "nw"),
        (315, 5, "ne"),
        (306, 3, "ne"),
        (317, 14, "ne"),
        (5, 119, "sw"),
        (14, 121, "sw"),
        (3, 110, "sw"),
        (315, 119, "se"),
        (306, 121, "se"),
        (317, 110, "se"),
        # Straight edges
        (160, 2, "n"),
        (160, 122, "s"),
        (2, 62, "w"),
        (318, 62, "e"),
        # Interior card controls must NOT be stolen
        (14, 14, ""),
        (306, 14, ""),
        (160, 62, ""),
    ],
)
def test_desktop_widget_edge_l_shaped_rounded_corners(monkeypatch, x, y, expected):
    from token_plan_monitor.ui_tk import desktop_widget as dw_mod

    monkeypatch.setattr(dw_mod, "dpi_scale", lambda _w: 1.0)
    widget = dw_mod.DesktopWidget.__new__(dw_mod.DesktopWidget)
    widget.window = SimpleNamespace(
        winfo_rootx=lambda: 200,
        winfo_rooty=lambda: 100,
        winfo_width=lambda: 320,
        winfo_height=lambda: 124,
    )
    assert widget._edge(SimpleNamespace(x_root=200 + x, y_root=100 + y)) == expected
