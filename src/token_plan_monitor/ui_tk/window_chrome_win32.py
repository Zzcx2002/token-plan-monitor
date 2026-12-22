"""Win32 structs, resize hit-testing, DWM rounding probe, and WNDPROC dispatch for WindowChrome."""
from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Callable
from ctypes import wintypes as wt
from typing import Any

from .win32_display import load_win32_dll, work_area_for_hwnd

logger = logging.getLogger(__name__)


class _WINDOWPOS(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("after", wt.HWND),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("cx", ctypes.c_int),
        ("cy", ctypes.c_int),
        ("flags", wt.UINT),
    ]


class _MINMAXINFO(ctypes.Structure):
    _fields_ = [
        (name, wt.POINT)
        for name in ("reserved", "max_size", "max_position", "min_track", "max_track")
    ]


def _colorref_from_hex(color: str) -> int | None:
    """Convert ``#RRGGBB`` to Win32 ``COLORREF`` (``0x00BBGGRR``)."""
    if not isinstance(color, str) or not color.startswith("#") or len(color) != 7:
        return None
    try:
        red, green, blue = bytes.fromhex(color[1:])
    except ValueError:
        return None
    return (blue << 16) | (green << 8) | red


_RESIZE_CURSORS: dict[int, str] = {
    10: "size_we",
    11: "size_we",
    12: "size_ns",
    15: "size_ns",
    13: "size_nw_se",
    17: "size_nw_se",
    14: "size_ne_sw",
    16: "size_ne_sw",
}


def resize_hit(
    x: int,
    y: int,
    width: int,
    height: int,
    edge: int,
    corner: int | None = None,
) -> int:
    """Return native HT* codes; the interior is ordinary client content."""
    on_left, on_right = x < edge, x >= width - edge
    on_top, on_bottom = y < edge, y >= height - edge
    if corner is None:
        if on_top:
            return 13 if on_left else 14 if on_right else 12
        if on_bottom:
            return 16 if on_left else 17 if on_right else 15
        return 10 if on_left else 11 if on_right else 1
    if not (on_left or on_right or on_top or on_bottom):
        return 1
    c = max(edge, corner)
    near_left, near_right = x < c, x >= width - c
    near_top, near_bottom = y < c, y >= height - c
    if on_top:
        return 13 if near_left else 14 if near_right else 12
    if on_bottom:
        return 16 if near_left else 17 if near_right else 15
    if on_left:
        return 13 if near_top else 16 if near_bottom else 10
    return 14 if near_top else 17 if near_bottom else 11


def _win_build_number() -> int:
    if sys.platform != "win32":
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except (AttributeError, OSError):
        return 0


def probe_dwm_round(
    hwnd: int,
    *,
    win_build_fn: Callable[[], int] = _win_build_number,
    load_dll_fn: Callable[[str], Any] = load_win32_dll,
) -> bool:
    if win_build_fn() < 22000:
        return False
    dwmapi = load_dll_fn("dwmapi")
    if dwmapi is None:
        return False
    try:
        pref = ctypes.c_uint32(2)  # DWMWCP_ROUND
        return bool(
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref)
            ) == 0
        )
    except (AttributeError, OSError):
        return False


def dispatch_chrome_wndproc(
    chrome: Any,
    hwnd: int,
    message: int,
    wparam: int,
    lparam: int,
    *,
    work_area_fn: Callable[[int], tuple[int, int, int, int] | None] = work_area_for_hwnd,
) -> int:
    forwarded = False
    result = 0
    try:
        if message == 0x0014 and chrome._bg_brush:  # WM_ERASEBKGND: paint surface directly to avoid white flash
            rect = wt.RECT()
            if chrome.user.GetClientRect(hwnd, ctypes.byref(rect)):
                chrome.user.FillRect(wparam, ctypes.byref(rect), chrome._bg_brush)
                return 1
        if message in (0x83, 0x85):  # WM_NCCALCSIZE, WM_NCPAINT
            return 0
        if message == 0x86:  # WM_NCACTIVATE: no classic frame painting
            return 1
        if message == 0x84:  # WM_NCHITTEST
            cached_zoomed = getattr(chrome, "_cached_zoomed", None)
            if cached_zoomed is not None:
                if cached_zoomed:
                    return 1
            elif chrome.user.IsZoomed(hwnd):
                return 1
            cached_rect = getattr(chrome, "_cached_rect", None)
            if cached_rect is not None:
                left, top, right, bottom = cached_rect
            else:
                rect = wt.RECT()
                chrome.user.GetWindowRect(hwnd, ctypes.byref(rect))
                left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
            x, y = ctypes.c_short(lparam & 0xffff).value, ctypes.c_short((lparam >> 16) & 0xffff).value
            in_controls = getattr(chrome, "_in_controls_rect", None)
            if callable(in_controls) and in_controls(x, y, (left, top, right, bottom)):
                return 1
            return resize_hit(
                x - left,
                y - top,
                right - left,
                bottom - top,
                chrome._resize_edge,
                corner=getattr(chrome, "_corner_hit", None),
            )
        if message == 0x0231:  # WM_ENTERSIZEMOVE
            enter_cb = getattr(chrome, "_on_enter_sizemove", None)
            if callable(enter_cb):
                enter_cb()
            forwarded = True
            return chrome._previous(hwnd, message, wparam, lparam)
        if message == 0x0232:  # WM_EXITSIZEMOVE
            result = chrome._previous(hwnd, message, wparam, lparam)
            forwarded = True
            if chrome.user is not None:
                rect = wt.RECT()
                if chrome.user.GetWindowRect(hwnd, ctypes.byref(rect)):
                    chrome._cached_rect = (rect.left, rect.top, rect.right, rect.bottom)
                chrome._cached_zoomed = bool(chrome.user.IsZoomed(hwnd) or chrome.user.IsIconic(hwnd))
            exit_cb = getattr(chrome, "_on_exit_sizemove", None)
            if callable(exit_cb):
                exit_cb()
            return result
        if message == 0x001A:  # WM_SETTINGCHANGE
            if lparam:
                setting_name = ""
                try:
                    setting_name = ctypes.wstring_at(lparam)
                except (OSError, ValueError, TypeError):
                    setting_name = ""
                if setting_name == "ImmersiveColorSet":
                    sc_cb = getattr(chrome, "_on_setting_change", None)
                    if callable(sc_cb):
                        sc_cb()
            forwarded = True
            return chrome._previous(hwnd, message, wparam, lparam)
        if message == 0x8001:  # WM_APP + 1: cross-thread wake for Tk event pump
            wake_cb = getattr(chrome, "_on_app_wake", None)
            if callable(wake_cb):
                wake_cb()
            return 0
        if message == 0x02E0:  # WM_DPICHANGED
            new_dpi = (wparam & 0xFFFF) or ((wparam >> 16) & 0xFFFF)
            if new_dpi > 0:
                chrome._dpi = new_dpi
                chrome._resize_edge = max(6, round(7 * new_dpi / 96))
                chrome._corner_hit = max(16, round(18 * new_dpi / 96))
                chrome._corner_radius = round(20 * new_dpi / 96)
                if lparam and chrome.user is not None:
                    suggested = ctypes.cast(lparam, ctypes.POINTER(wt.RECT)).contents
                    w = suggested.right - suggested.left
                    h = suggested.bottom - suggested.top
                    if w > 0 and h > 0:
                        chrome.user.SetWindowPos(
                            hwnd, None, suggested.left, suggested.top, w, h, 0x0014
                        )  # SWP_NOZORDER | SWP_NOACTIVATE
                        chrome._cached_rect = (suggested.left, suggested.top, suggested.right, suggested.bottom)
                chrome.sync_region(redraw=False)
                dpi_cb = getattr(chrome, "_on_dpi_change", None)
                if dpi_cb is not None:
                    dpi_cb(new_dpi)
                disp_cb = getattr(chrome, "_on_display_change", None)
                if disp_cb is not None:
                    disp_cb()
            return 0
        if message == 0x0047:  # WM_WINDOWPOSCHANGED: cache window rect and zoomed state for hit-testing
            result = chrome._previous(hwnd, message, wparam, lparam)
            forwarded = True
            if lparam:
                pos = ctypes.cast(lparam, ctypes.POINTER(_WINDOWPOS)).contents
                if not (pos.flags & 0x0080) and pos.cx > 0 and pos.cy > 0:
                    chrome._cached_rect = (pos.x, pos.y, pos.x + pos.cx, pos.y + pos.cy)
                else:
                    chrome._cached_rect = None
            if chrome.user is not None:
                chrome._cached_zoomed = bool(chrome.user.IsZoomed(hwnd) or chrome.user.IsIconic(hwnd))
            return result
        if message == 0x0005:  # WM_SIZE: keep rounded region in sync without waiting for idle
            result = chrome._previous(hwnd, message, wparam, lparam)
            forwarded = True
            chrome._cached_zoomed = wparam in (1, 2)  # SIZE_MINIMIZED or SIZE_MAXIMIZED
            if wparam == 1:
                chrome._cached_rect = None
            elif getattr(chrome, "_cached_rect", None) is not None:
                cw, ch = lparam & 0xFFFF, (lparam >> 16) & 0xFFFF
                if cw > 0 and ch > 0:
                    cl, ct, _cr, _cb = chrome._cached_rect
                    chrome._cached_rect = (cl, ct, cl + cw, ct + ch)
            if wparam != 1 and chrome.hwnd and not getattr(chrome, "_use_dwm_round", False):
                chrome.sync_region(redraw=False)
            return result
        if message == 0x24:  # WM_GETMINMAXINFO; native maximization uses the work area
            result = chrome._previous(hwnd, message, wparam, lparam)
            forwarded = True
            chrome._max_bounds(hwnd, lparam)
            return result
        if message == 0x46 and chrome.user.IsZoomed(hwnd):  # WM_WINDOWPOSCHANGING
            result = chrome._previous(hwnd, message, wparam, lparam)
            forwarded = True
            pos = ctypes.cast(lparam, ctypes.POINTER(_WINDOWPOS)).contents
            if (pos.flags & 0x0080) or (pos.flags & 0x3) == 0x3:
                return result
            area = work_area_fn(hwnd)
            if area is not None:
                left, top, right, bottom = area
                pos.x, pos.y, pos.cx, pos.cy = left, top, right - left, bottom - top
                pos.flags &= ~0x3  # Apply both size and position.
            return result
        if message == 0x007E:  # WM_DISPLAYCHANGE
            callback = getattr(chrome, "_on_display_change", None)
            if callback is not None:
                callback()
        if message == 0x82:  # WM_NCDESTROY
            was_subclassed = getattr(chrome, "_subclassed_hwnd", 0) == hwnd
            old = getattr(chrome, "old_proc", 0)
            chrome._uninstall_subclass(hwnd, force=True)
            chrome.hwnd = 0
            chrome._cached_rect = None
            chrome._cached_zoomed = None
            forwarded = True
            if was_subclassed and getattr(chrome, "_comctl32", None) is not None:
                return chrome._comctl32.DefSubclassProc(hwnd, message, wparam, lparam)
            if old:
                return chrome.user.CallWindowProcW(old, hwnd, message, wparam, lparam)
            return chrome.user.DefWindowProcW(hwnd, message, wparam, lparam)
        forwarded = True
        return chrome._previous(hwnd, message, wparam, lparam)
    except Exception:
        # Never let a Python exception cross a native WNDPROC boundary.
        logger.exception("Window chrome message failed: %#x", message)
        if not forwarded:
            try:
                return chrome._previous(hwnd, message, wparam, lparam)
            except Exception:
                # Native WNDPROC fallback: must never propagate a Python exception to Win32.
                return 0
        return result
