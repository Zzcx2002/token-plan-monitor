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
def test_window_chrome_drag_bindings_and_button_hit_testing():
    root = tk.Tk()
    root.withdraw()
    try:
        window = tk.Toplevel(root)
        window.configure(background=LIGHT.colors["surface"])
        window.geometry("440x360+80+80")
        chrome = WindowChrome(window, "订阅用量", LIGHT.colors, "Segoe UI", window.withdraw)
        window.update()
        apply_window_effects(window, LIGHT.colors["surface"], glass=False)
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
        root.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native WM_ERASEBKGND and HRGN")
def test_window_chrome_surface_brush_erasebkgnd_and_sync_region():
    from token_plan_monitor.core.appearance import DARK

    root = tk.Tk()
    root.withdraw()
    try:
        window = tk.Toplevel(root)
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
        root.destroy()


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
def test_window_chrome_native_unmapped_then_mapped_subclass_cleanup():
    wc_mod._ACTIVE_SUBCLASSES.clear()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable in test environment: {exc}")
    root.withdraw()
    try:
        window = tk.Toplevel(root)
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
        root.destroy()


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
