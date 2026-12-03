import ctypes
import sys
import tkinter as tk
from ctypes import wintypes as wt

import pytest

from token_plan_monitor.core.appearance import LIGHT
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
