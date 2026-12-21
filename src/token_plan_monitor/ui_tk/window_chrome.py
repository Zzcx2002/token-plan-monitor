"""Shared frameless Windows shell, with native sizing and taskbar behaviour."""
from __future__ import annotations

import ctypes
import logging
import sys
import tkinter as tk
from collections.abc import Callable, Mapping
from contextlib import suppress
from ctypes import wintypes as wt
from typing import Any

from .chrome_buttons import ChromeButton, ThemeIconButton
from .tk_widgets import VerticalSeam
from .typography import font_tuple, make_font_bundle
from .win32_display import (
    MONITORINFO as _MONITORINFO,
)
from .win32_display import (
    dpi_scale,
    load_win32_dll,
    native_handle,
    work_area_for_hwnd,
)

logger = logging.getLogger(__name__)
LRESULT = ctypes.c_ssize_t
# Keep the pure geometry helpers importable on macOS; WindowChrome itself is Windows-only.
WNDPROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM
)
SUBCLASSPROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, ctypes.c_size_t, ctypes.c_size_t
)
_SUBCLASS_ID = 1
_ACTIVE_SUBCLASSES: dict[tuple[int, int], object] = {}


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


__all__ = ["ChromeButton", "ThemeIconButton", "WindowChrome", "resize_hit"]


class WindowChrome:
    def __init__(self, window: tk.Toplevel, title: str, colors: Mapping[str, str],
                 font_family: str, on_close: Callable[[], None],
                 *, on_display_change: Callable[[], None] | None = None,
                 on_dpi_change: Callable[[int], None] | None = None):
        self.window, self.colors, self.on_close = window, colors, on_close
        self._on_display_change = on_display_change
        self._on_dpi_change = on_dpi_change
        self.hwnd = 0
        self.old_proc = 0
        self._subclassed_hwnd = 0
        self.pending: str | None = None
        self._dpi_pending: str | None = None
        self.last_region: tuple[int, int, bool, int] | None = None
        self._use_dwm_round = False
        self._cached_rect: tuple[int, int, int, int] | None = None
        self._cached_zoomed: bool | None = None
        self._bg_brush: int = 0
        self._subclass_cb = SUBCLASSPROC(self._subclass_proc)  # Retain until HWND is destroyed.
        self._dpi = 0
        scale = dpi_scale(window)
        self.font_family = font_family
        self._font_bundle = make_font_bundle(font_family, window)
        self._corner_radius = round(20 * scale)
        pad_x = round(12 * scale)
        pad_top = round(8 * scale)
        pad_bottom = round(4 * scale)
        self.header = tk.Frame(window, bg=colors["surface"], borderwidth=0)
        self.header.pack(side="top", fill="x")
        self.title = tk.Label(self.header, text=title, bg=colors["surface"],
                              fg=colors.get("text_secondary", colors["muted"]),
                              font=font_tuple(self._font_bundle, "subhead", scale), borderwidth=0)
        self.title.pack(side="left", padx=(pad_x + round(4 * scale), 0), pady=(pad_top, pad_bottom))
        self.controls = tk.Frame(self.header, bg=colors["surface"], borderwidth=0)
        self.controls.pack(side="right", padx=(0, pad_x), pady=(pad_top, pad_bottom))
        self.buttons = {}
        for name, command in (("minimize", self.minimize), ("maximize", self.toggle_maximize),
                              ("close", on_close)):
            button = ChromeButton(self.controls, name, command, colors)
            button.pack(side="left", padx=round(2*scale))
            self.buttons[name] = button
        self._actions_seam_pad = (round(6 * scale), round(6 * scale))
        self._actions_seam_pady = (pad_top + round(5 * scale), pad_bottom + round(5 * scale))
        self.actions_seam = VerticalSeam(self.header, colors, height=14)
        self.actions = tk.Frame(self.header, bg=colors["surface"], borderwidth=0)
        self.actions.pack(side="right", padx=(0, round(2 * scale)), pady=(pad_top, pad_bottom))
        self.actions.bind("<Configure>", lambda _e: self._sync_actions_seam(), add=True)
        for widget in (self.header, self.title, self.actions, self.controls):
            widget.bind("<ButtonPress-1>", self._drag)
            widget.bind("<Double-Button-1>", lambda e: self.toggle_maximize())
        prev_chrome = getattr(window, "_chrome", None)
        if isinstance(prev_chrome, WindowChrome) and prev_chrome is not self:
            prev_hwnd = prev_chrome._subclassed_hwnd or prev_chrome.hwnd
            if prev_hwnd:
                prev_chrome._uninstall_subclass(prev_hwnd, force=True)
            prev_chrome.hwnd = 0
        window._chrome = self
        window.bind("<Map>", self._mapped, add=True)
        window.bind("<Configure>", self._configure, add=True)
        window.bind("<Destroy>", self._destroy, add=True)
        window.bind("<Alt-F4>", lambda e: self.close())
        self.user = load_win32_dll("user32")
        self.gdi = load_win32_dll("gdi32")
        self._comctl32 = load_win32_dll("comctl32")
        if self._comctl32 is not None and not all(
            hasattr(self._comctl32, a)
            for a in ("SetWindowSubclass", "DefSubclassProc", "RemoveWindowSubclass")
        ):
            self._comctl32 = None
        self._resize_edge = max(6, round(7 * scale))
        self._corner_hit = max(16, round(18 * scale))
        self._resize_tag = f"tpm_chrome_resize_{id(self)}"
        self._tagged_widgets: set[tk.Misc] = set()
        self._saved_cursors: dict[tk.Misc, str] = {}
        window.bind_class(self._resize_tag, "<Motion>", self._on_resize_motion, add=True)
        window.bind_class(self._resize_tag, "<Leave>", self._on_resize_leave, add=True)
        window.bind_class(self._resize_tag, "<ButtonPress-1>", self._on_resize_press, add=True)
        self._attach_resize_subtree(self.window)
        self._update_bg_brush(colors["surface"])
        try:
            root_hwnd = int(native_handle(self.window))
            child_hwnd = int(self.window.winfo_id())
        except (AttributeError, OSError, ValueError, tk.TclError):
            root_hwnd = child_hwnd = 0
        if root_hwnd and root_hwnd != child_hwnd:
            self._install()

    def _update_bg_brush(self, color: str) -> None:
        old_brush = self._bg_brush
        self._bg_brush = 0
        colorref = _colorref_from_hex(color)
        if colorref is not None:
            try:
                self._bg_brush = self.gdi.CreateSolidBrush(colorref) or 0
            except (AttributeError, OSError):
                self._bg_brush = 0
        if old_brush:
            try:
                self.gdi.DeleteObject(old_brush)
            except (AttributeError, OSError):
                pass

    @property
    def normal(self) -> bool:
        if not self.hwnd or self.user is None:
            return True
        return not (self.user.IsZoomed(self.hwnd) or self.user.IsIconic(self.hwnd))

    def _uninstall_subclass(self, hwnd: int, *, force: bool = False) -> None:
        if not hwnd:
            return
        removed = False
        if getattr(self, "_subclassed_hwnd", 0) == hwnd and getattr(self, "_comctl32", None) is not None:
            try:
                removed = bool(
                    self._comctl32.RemoveWindowSubclass(hwnd, self._subclass_cb, _SUBCLASS_ID)
                )
            except (AttributeError, OSError):
                removed = False
            if removed or force:
                self._subclassed_hwnd = 0
        elif force and getattr(self, "_subclassed_hwnd", 0) == hwnd:
            self._subclassed_hwnd = 0
        if (removed or force) and _ACTIVE_SUBCLASSES.get((hwnd, _SUBCLASS_ID)) is self._subclass_cb:
            _ACTIVE_SUBCLASSES.pop((hwnd, _SUBCLASS_ID), None)
        if getattr(self, "old_proc", 0) and self.user is not None:
            try:
                self.user.SetWindowLongPtrW(hwnd, -4, self.old_proc)
            except (AttributeError, OSError):
                pass
            self.old_proc = 0

    def _install(self) -> None:
        if not self.window.winfo_exists() or self.user is None:
            return
        child_hwnd = int(self.window.winfo_id())
        hwnd = int(native_handle(self.window))
        if not hwnd or hwnd == child_hwnd:
            return
        if hwnd == self._subclassed_hwnd or (self.old_proc and hwnd == self.hwnd):
            self.hwnd = hwnd
            return
        if self._subclassed_hwnd or self.old_proc:
            self._uninstall_subclass(self._subclassed_hwnd or self.hwnd)
        if self._comctl32 is not None:
            if not self._comctl32.SetWindowSubclass(hwnd, self._subclass_cb, _SUBCLASS_ID, 0):
                if hasattr(ctypes, "WinError"):
                    raise ctypes.WinError(ctypes.get_last_error())
                raise OSError("SetWindowSubclass failed")
            self._subclassed_hwnd = hwnd
            _ACTIVE_SUBCLASSES[(hwnd, _SUBCLASS_ID)] = self._subclass_cb
        else:
            if not getattr(self, "_wndproc_cb", None):
                self._wndproc_cb = WNDPROC(self._wndproc)
            cb_ptr = ctypes.cast(self._wndproc_cb, ctypes.c_void_p).value or 0
            old = self.user.SetWindowLongPtrW(hwnd, -4, cb_ptr)
            if not old:
                if hasattr(ctypes, "WinError"):
                    raise ctypes.WinError(ctypes.get_last_error())
                raise OSError("SetWindowLongPtrW failed")
            self.old_proc = old
        self.hwnd = hwnd
        self.last_region = None
        self._cached_rect = None
        self._cached_zoomed = None
        self._use_dwm_round = self._probe_dwm_round(hwnd)
        style = self.user.GetWindowLongPtrW(hwnd, -16)
        self.user.SetWindowLongPtrW(hwnd, -16, style & ~0x00C00000)  # WS_CAPTION
        # FRAMECHANGED causes NCCALCSIZE to replace the non-client area now.
        self.user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)
        self._attach_resize_subtree(self.window)

    def _probe_dwm_round(self, hwnd: int) -> bool:
        if _win_build_number() < 22000:
            return False
        dwmapi = load_win32_dll("dwmapi")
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

    def _subclass_proc(
        self,
        hwnd: int,
        message: int,
        wparam: int,
        lparam: int,
        _subclass_id: int,
        _ref_data: int,
    ) -> int:
        return self._wndproc(hwnd, message, wparam, lparam)

    def _wndproc(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        forwarded = False
        result = 0
        try:
            if message == 0x0014 and self._bg_brush:  # WM_ERASEBKGND: paint surface directly to avoid white flash
                rect = wt.RECT()
                if self.user.GetClientRect(hwnd, ctypes.byref(rect)):
                    self.user.FillRect(wparam, ctypes.byref(rect), self._bg_brush)
                    return 1
            if message in (0x83, 0x85):  # WM_NCCALCSIZE, WM_NCPAINT
                return 0
            if message == 0x86:  # WM_NCACTIVATE: no classic frame painting
                return 1
            if message == 0x84:  # WM_NCHITTEST
                rect = wt.RECT()
                self.user.GetWindowRect(hwnd, ctypes.byref(rect))
                x, y = ctypes.c_short(lparam & 0xffff).value, ctypes.c_short((lparam >> 16) & 0xffff).value
                if self.user.IsZoomed(hwnd):
                    return 1
                return resize_hit(
                    x - rect.left,
                    y - rect.top,
                    rect.right - rect.left,
                    rect.bottom - rect.top,
                    self._resize_edge,
                    corner=getattr(self, "_corner_hit", None),
                )
            if message == 0x02E0:  # WM_DPICHANGED
                new_dpi = (wparam & 0xFFFF) or ((wparam >> 16) & 0xFFFF)
                if new_dpi > 0:
                    self._dpi = new_dpi
                    self._resize_edge = max(6, round(7 * new_dpi / 96))
                    self._corner_hit = max(16, round(18 * new_dpi / 96))
                    self._corner_radius = round(20 * new_dpi / 96)
                    if lparam and self.user is not None:
                        suggested = ctypes.cast(lparam, ctypes.POINTER(wt.RECT)).contents
                        w = suggested.right - suggested.left
                        h = suggested.bottom - suggested.top
                        if w > 0 and h > 0:
                            self.user.SetWindowPos(
                                hwnd, None, suggested.left, suggested.top, w, h, 0x0014
                            )  # SWP_NOZORDER | SWP_NOACTIVATE
                            self._cached_rect = (suggested.left, suggested.top, suggested.right, suggested.bottom)
                    self.sync_region(redraw=False)
                    dpi_cb = getattr(self, "_on_dpi_change", None)
                    if dpi_cb is not None:
                        dpi_cb(new_dpi)
                    disp_cb = getattr(self, "_on_display_change", None)
                    if disp_cb is not None:
                        disp_cb()
                return 0
            if message == 0x0047:  # WM_WINDOWPOSCHANGED: cache window rect and zoomed state for hit-testing
                result = self._previous(hwnd, message, wparam, lparam)
                forwarded = True
                if lparam:
                    pos = ctypes.cast(lparam, ctypes.POINTER(_WINDOWPOS)).contents
                    if not (pos.flags & 0x0080) and pos.cx > 0 and pos.cy > 0:
                        self._cached_rect = (pos.x, pos.y, pos.x + pos.cx, pos.y + pos.cy)
                    else:
                        self._cached_rect = None
                if self.user is not None:
                    self._cached_zoomed = bool(self.user.IsZoomed(hwnd) or self.user.IsIconic(hwnd))
                return result
            if message == 0x0005:  # WM_SIZE: keep rounded region in sync without waiting for idle
                result = self._previous(hwnd, message, wparam, lparam)
                forwarded = True
                self._cached_zoomed = wparam in (1, 2)  # SIZE_MINIMIZED or SIZE_MAXIMIZED
                if wparam == 1:
                    self._cached_rect = None
                elif getattr(self, "_cached_rect", None) is not None:
                    cw, ch = lparam & 0xFFFF, (lparam >> 16) & 0xFFFF
                    if cw > 0 and ch > 0:
                        cl, ct, _cr, _cb = self._cached_rect
                        self._cached_rect = (cl, ct, cl + cw, ct + ch)
                if wparam != 1 and self.hwnd and not getattr(self, "_use_dwm_round", False):
                    self.sync_region(redraw=False)
                return result
            if message == 0x24:  # WM_GETMINMAXINFO; native maximization uses the work area
                result = self._previous(hwnd, message, wparam, lparam)
                forwarded = True
                self._max_bounds(hwnd, lparam)
                return result
            if message == 0x46 and self.user.IsZoomed(hwnd):  # WM_WINDOWPOSCHANGING
                result = self._previous(hwnd, message, wparam, lparam)
                forwarded = True
                # Tk adds its cached native frame margins after GETMINMAXINFO.
                # The frameless client must stop at the work area, not beyond it.
                pos = ctypes.cast(lparam, ctypes.POINTER(_WINDOWPOS)).contents
                if (pos.flags & 0x0080) or (pos.flags & 0x3) == 0x3:
                    return result
                area = work_area_for_hwnd(hwnd)
                if area is not None:
                    left, top, right, bottom = area
                    pos.x, pos.y, pos.cx, pos.cy = left, top, right - left, bottom - top
                    pos.flags &= ~0x3  # Apply both size and position.
                return result
            if message == 0x007E:  # WM_DISPLAYCHANGE
                callback = getattr(self, "_on_display_change", None)
                if callback is not None:
                    callback()
            if message == 0x82:  # WM_NCDESTROY
                was_subclassed = getattr(self, "_subclassed_hwnd", 0) == hwnd
                old = getattr(self, "old_proc", 0)
                self._uninstall_subclass(hwnd, force=True)
                self.hwnd = 0
                self._cached_rect = None
                self._cached_zoomed = None
                forwarded = True
                if was_subclassed and getattr(self, "_comctl32", None) is not None:
                    return self._comctl32.DefSubclassProc(hwnd, message, wparam, lparam)
                if old:
                    return self.user.CallWindowProcW(old, hwnd, message, wparam, lparam)
                return self.user.DefWindowProcW(hwnd, message, wparam, lparam)
            forwarded = True
            return self._previous(hwnd, message, wparam, lparam)
        except Exception:
            # Never let a Python exception cross a native WNDPROC boundary.
            logger.exception("Window chrome message failed: %#x", message)
            if not forwarded:
                try:
                    return self._previous(hwnd, message, wparam, lparam)
                except Exception:
                    return 0
            return result

    def _previous(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        if getattr(self, "_subclassed_hwnd", 0) == hwnd and getattr(self, "_comctl32", None) is not None:
            return self._comctl32.DefSubclassProc(hwnd, message, wparam, lparam)
        old = getattr(self, "old_proc", 0)
        if old:
            return self.user.CallWindowProcW(old, hwnd, message, wparam, lparam)
        return self.user.DefWindowProcW(hwnd, message, wparam, lparam)

    def _max_bounds(self, hwnd: int, address: int) -> None:
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if self.user.GetMonitorInfoW(self.user.MonitorFromWindow(hwnd, 2), ctypes.byref(info)):
            value = ctypes.cast(address, ctypes.POINTER(_MINMAXINFO)).contents
            value.max_position = wt.POINT(info.rcWork.left - info.rcMonitor.left, info.rcWork.top - info.rcMonitor.top)
            value.max_size = wt.POINT(info.rcWork.right - info.rcWork.left, info.rcWork.bottom - info.rcWork.top)

    def _flush_size(self) -> None:
        controller = getattr(self.window, "_geometry", None)
        if controller:
            controller.flush()

    def close(self) -> str:
        self.on_close()
        return "break"

    def minimize(self) -> None:
        self._flush_size()
        self.window.iconify()

    def toggle_maximize(self) -> None:
        self._flush_size()
        if self.user is None or not self.hwnd:
            zoomed = self.window.state() == "zoomed"
        else:
            zoomed = bool(self.user.IsZoomed(self.hwnd))
        self.window.state("normal" if zoomed else "zoomed")
        self._schedule()

    def _attach_resize_tag(self, widget: tk.Misc) -> None:
        tag = getattr(self, "_resize_tag", None)
        if not tag:
            return
        tagged = getattr(self, "_tagged_widgets", None)
        if tagged is not None:
            try:
                if widget in tagged:
                    return
            except TypeError:
                return
        try:
            tags = widget.bindtags()
            if tag not in tags:
                widget.bindtags((tag, *tags))
        except (AttributeError, TypeError, tk.TclError):
            return
        if tagged is not None:
            with suppress(TypeError):
                tagged.add(widget)

    def _attach_resize_subtree(self, root: tk.Misc) -> None:
        tag = getattr(self, "_resize_tag", None)
        if not tag:
            return
        stack: list[tk.Misc] = [root]
        while stack:
            widget = stack.pop()
            self._attach_resize_tag(widget)
            try:
                children = widget.winfo_children()
                if isinstance(children, (list, tuple)):
                    stack.extend(children)
            except (AttributeError, TypeError, tk.TclError):
                continue

    def _hit_from_root_xy(self, x_root: int, y_root: int) -> int:
        user = getattr(self, "user", None)
        hwnd = getattr(self, "hwnd", 0)
        if not hwnd or user is None:
            return 1
        cached_zoomed = getattr(self, "_cached_zoomed", None)
        cached_rect = getattr(self, "_cached_rect", None)
        if cached_zoomed is not None and cached_rect is not None:
            if cached_zoomed:
                return 1
            left, top, right, bottom = cached_rect
        else:
            try:
                if not self.normal:
                    return 1
                rect = wt.RECT()
                if not user.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return 1
                left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
            except (AttributeError, OSError):
                return 1
        width = right - left
        height = bottom - top
        if width <= 0 or height <= 0:
            return 1
        edge = getattr(self, "_resize_edge", 7)
        corner = getattr(self, "_corner_hit", None)
        return resize_hit(x_root - left, y_root - top, width, height, edge, corner=corner)

    def _restore_widget_cursor(self, widget: Any) -> None:
        if widget is None:
            return
        saved = getattr(self, "_saved_cursors", None)
        if not saved:
            return
        try:
            if widget not in saved:
                return
            prev_cursor = saved.pop(widget)
        except TypeError:
            return
        try:
            if widget.winfo_exists():
                widget.configure(cursor=prev_cursor)
        except (AttributeError, tk.TclError):
            pass

    def _on_resize_motion(self, event: tk.Event) -> str | None:
        widget = getattr(event, "widget", None)
        if int(getattr(event, "state", 0) or 0) & 0x0700:
            self._restore_widget_cursor(widget)
            return None
        ht = self._hit_from_root_xy(event.x_root, event.y_root)
        if ht != 1:
            cursor = _RESIZE_CURSORS.get(ht)
            if cursor and widget is not None:
                saved = getattr(self, "_saved_cursors", None)
                try:
                    current_cursor = str(widget.cget("cursor"))
                    if saved is not None and widget not in saved:
                        saved[widget] = current_cursor
                    if current_cursor != cursor:
                        widget.configure(cursor=cursor)
                except (AttributeError, TypeError, tk.TclError):
                    pass
            return "break"
        self._restore_widget_cursor(widget)
        return None

    def _on_resize_leave(self, event: tk.Event) -> None:
        self._restore_widget_cursor(getattr(event, "widget", None))

    def _on_resize_press(self, event: tk.Event) -> str | None:
        ht = self._hit_from_root_xy(event.x_root, event.y_root)
        if ht == 1:
            return None
        self._restore_widget_cursor(getattr(event, "widget", None))
        user = getattr(self, "user", None)
        hwnd = getattr(self, "hwnd", 0)
        if user is not None and hwnd:
            try:
                user.ReleaseCapture()
                pos = ((event.y_root & 0xFFFF) << 16) | (event.x_root & 0xFFFF)
                user.PostMessageW(hwnd, 0x00A1, ht, pos)
            except (AttributeError, OSError):
                pass
        return "break"

    def _drag(self, event: tk.Event) -> None:
        if not self.window.winfo_exists():
            return
        try:
            if not self.hwnd:
                self._install()
                if not self.hwnd:
                    return
            if self._hit_from_root_xy(event.x_root, event.y_root) != 1:
                return
            self.user.ReleaseCapture()
            position = ((event.y_root & 0xffff) << 16) | (event.x_root & 0xffff)
            self.user.PostMessageW(self.hwnd, 0x00A1, 2, position)  # Native caption move loop
        except (AttributeError, OSError):
            return

    def _mapped(self, event: tk.Event) -> None:
        if event.widget == self.window:
            self._install()
            self._attach_resize_subtree(self.window)
            self.sync_region(redraw=False)
            self._schedule()
        elif event.widget is not None:
            self._attach_resize_tag(event.widget)

    def _configure(self, event: tk.Event) -> None:
        if event.widget == self.window:
            self._schedule()

    def _schedule(self) -> None:
        if self.pending is None:
            with suppress(tk.TclError):
                self.pending = self.window.after_idle(self._region)

    def _schedule_dpi_change(self, dpi_cb: Callable[[int], None], new_dpi: int) -> None:
        pending = getattr(self, "_dpi_pending", None)
        if pending is not None:
            with suppress(tk.TclError):
                self.window.after_cancel(pending)
            self._dpi_pending = None

        def _run() -> None:
            self._dpi_pending = None
            dpi_cb(new_dpi)

        with suppress(tk.TclError):
            self._dpi_pending = self.window.after_idle(_run)

    def sync_region(self, *, redraw: bool = False) -> None:
        user = getattr(self, "user", None)
        gdi = getattr(self, "gdi", None)
        if not self.hwnd or user is None or gdi is None or user.IsIconic(self.hwnd):
            return
        rect = wt.RECT()
        if not user.GetWindowRect(self.hwnd, ctypes.byref(rect)):
            return
        width, height = rect.right - rect.left, rect.bottom - rect.top
        zoomed = bool(user.IsZoomed(self.hwnd))
        radius = self._corner_radius
        key = (width, height, zoomed, radius)
        if key == self.last_region or min(width, height) <= 1:
            return
        if getattr(self, "_use_dwm_round", False):
            self.last_region = key
            return
        region = None if zoomed else gdi.CreateRoundRectRgn(0, 0, width + 1, height + 1, radius * 2, radius * 2)
        if not zoomed and not region:
            return
        if user.SetWindowRgn(self.hwnd, region, bool(redraw)) or zoomed:
            self.last_region = key
        elif region:
            gdi.DeleteObject(region)

    def _region(self) -> None:
        self.pending = None
        if not self.window.winfo_exists():
            return
        if not self.hwnd:
            self._install()
            if not self.hwnd:
                return
        scale = (self._dpi / 96.0) if self._dpi > 0 else dpi_scale(self.window)
        self._corner_radius = round(20 * scale)
        rect = wt.RECT()
        self.user.GetWindowRect(self.hwnd, ctypes.byref(rect))
        zoomed = bool(self.user.IsZoomed(self.hwnd))
        if zoomed:
            from .win32_display import window_work_area
            left, top, right, bottom = window_work_area(self.window)
            if (rect.left, rect.top, rect.right, rect.bottom) != (left, top, right, bottom):
                self.user.SetWindowPos(self.hwnd, None, left, top, right - left, bottom - top, 0x14)
        max_btn = self.buttons["maximize"]
        target_icon = "restore" if zoomed else "maximize"
        if max_btn.icon != target_icon:
            max_btn.icon = target_icon
            max_btn.draw()
        self.sync_region(redraw=False)

    def set_title(self, title: str) -> None:
        self.title.configure(text=title)
        self.window.title(title)

    def rescale(self, scale: float) -> None:
        """Update title font size for a new DPI scale."""
        self.title.configure(font=font_tuple(self._font_bundle, "subhead", scale))

    def _sync_actions_seam(self) -> None:
        if not self.actions.winfo_exists():
            return
        has_actions = bool(self.actions.winfo_children())
        if has_actions and not self.actions_seam.winfo_manager():
            self.actions_seam.pack(
                side="right",
                after=self.controls,
                padx=self._actions_seam_pad,
                pady=self._actions_seam_pady,
            )
        elif not has_actions and self.actions_seam.winfo_manager():
            self.actions_seam.pack_forget()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self._update_bg_brush(colors["surface"])
        for widget in (self.header, self.title, self.actions, self.controls):
            widget.configure(background=colors["surface"])
        self.title.configure(foreground=colors.get("text_secondary", colors["muted"]))
        self.actions_seam.set_theme(colors)
        for button in self.buttons.values():
            button.set_theme(colors)

    def _destroy(self, event: tk.Event) -> None:
        if event.widget != self.window:
            tagged = getattr(self, "_tagged_widgets", None)
            if tagged is not None:
                with suppress(TypeError):
                    tagged.discard(event.widget)
            saved = getattr(self, "_saved_cursors", None)
            if saved is not None:
                with suppress(TypeError):
                    saved.pop(event.widget, None)
            return
        resize_tag = getattr(self, "_resize_tag", None)
        if resize_tag:
            for seq in ("<Motion>", "<Leave>", "<ButtonPress-1>"):
                with suppress(AttributeError, tk.TclError):
                    self.window.unbind_class(resize_tag, seq)
        tagged = getattr(self, "_tagged_widgets", None)
        if tagged is not None:
            tagged.clear()
        saved = getattr(self, "_saved_cursors", None)
        if saved is not None:
            saved.clear()
        for attr in ("pending", "_dpi_pending"):
            token = getattr(self, attr, None)
            if token:
                try:
                    self.window.after_cancel(token)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        self._uninstall_subclass(self.hwnd)
        self.hwnd = 0
        if self._bg_brush:
            try:
                self.gdi.DeleteObject(self._bg_brush)
            except (AttributeError, OSError):
                pass
            self._bg_brush = 0
