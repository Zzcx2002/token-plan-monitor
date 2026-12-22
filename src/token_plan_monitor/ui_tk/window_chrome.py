"""Shared frameless Windows shell, with native sizing and taskbar behaviour."""
from __future__ import annotations

import ctypes
import logging
import tkinter as tk
from collections.abc import Callable, Mapping
from contextlib import suppress
from ctypes import wintypes as wt
from typing import Any

from .chrome_buttons import ChromeButton, ThemeIconButton
from .resize_coordinator import get_resize_coordinator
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
from .window_chrome_win32 import (  # noqa: F401
    _MINMAXINFO,
    _RESIZE_CURSORS,
    _WINDOWPOS,
    _colorref_from_hex,
    _win_build_number,
    dispatch_chrome_wndproc,
    probe_dwm_round,
    resize_hit,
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


__all__ = ["ChromeButton", "ThemeIconButton", "WindowChrome", "resize_hit"]


class WindowChrome:
    def __init__(self, window: tk.Toplevel, title: str, colors: Mapping[str, str],
                 font_family: str, on_close: Callable[[], None],
                 *, on_display_change: Callable[[], None] | None = None,
                 on_dpi_change: Callable[[int], None] | None = None,
                 on_setting_change: Callable[[], None] | None = None,
                 on_app_wake: Callable[[], None] | None = None):
        self.window, self.colors, self.on_close = window, colors, on_close
        self._on_display_change = on_display_change
        self._on_dpi_change = on_dpi_change
        self._on_setting_change = on_setting_change
        self._on_app_wake = on_app_wake
        self._resize_coord = get_resize_coordinator(window)
        self.hwnd = 0
        self.old_proc = 0
        self._subclassed_hwnd = 0
        self.pending: str | None = None
        self._dpi_pending: str | None = None
        self.last_region: tuple[int, int, bool, int] | None = None
        self._use_dwm_round = False
        self._cached_rect: tuple[int, int, int, int] | None = None
        self._cached_zoomed: bool | None = None
        self._controls_size: tuple[int, int] | None = None
        self._bg_brush: int = 0
        self._subclass_cb = SUBCLASSPROC(self._subclass_proc)  # Retain until HWND is destroyed.
        self._dpi = 0
        self._compact_controls = False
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
        self.controls.pack(side="right", padx=0, pady=0, anchor="ne")
        self.controls.bind("<Configure>", self._sync_controls_size, add=True)
        self.buttons = {}
        for name, command in (("minimize", self.minimize), ("maximize", self.toggle_maximize),
                              ("close", on_close)):
            button = ChromeButton(self.controls, name, command, colors)
            button.pack(side="left", padx=0, pady=0)
            self.buttons[name] = button
        self._actions_seam_pad = (round(6 * scale), round(6 * scale))
        self._actions_seam_pady = (pad_top + round(2 * scale), pad_bottom + round(2 * scale))
        self.actions_seam = VerticalSeam(self.header, colors, height=14)
        self.actions = tk.Frame(self.header, bg=colors["surface"], borderwidth=0)
        self.actions.pack(side="right", padx=(0, round(4 * scale)), pady=(round(3 * scale), round(3 * scale)))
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
        self.user.SetWindowLongPtrW(hwnd, -16, (style & ~0x00C00000) | 0x02000000)  # strip WS_CAPTION, add WS_CLIPCHILDREN
        # FRAMECHANGED causes NCCALCSIZE to replace the non-client area now.
        self.user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)
        self._attach_resize_subtree(self.window)

    def _probe_dwm_round(self, hwnd: int) -> bool:
        return probe_dwm_round(
            hwnd, win_build_fn=_win_build_number, load_dll_fn=load_win32_dll
        )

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
        return dispatch_chrome_wndproc(
            self, hwnd, message, wparam, lparam, work_area_fn=work_area_for_hwnd
        )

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

    def _on_enter_sizemove(self) -> None:
        coord = getattr(self, "_resize_coord", None)
        if coord is not None:
            coord.set_win32_resize(True)

    def _on_exit_sizemove(self) -> None:
        coord = getattr(self, "_resize_coord", None)
        if coord is not None:
            coord.set_win32_resize(False)
        controller = getattr(self.window, "_geometry", None)
        if controller is not None and hasattr(controller, "flush_from_win32"):
            controller.flush_from_win32()
        wake_cb = getattr(self, "_on_app_wake", None)
        if callable(wake_cb):
            wake_cb()

    def _flush_size(self, *, async_write: bool = False) -> None:
        controller = getattr(self.window, "_geometry", None)
        if controller:
            try:
                controller.flush(async_write=async_write)
            except TypeError:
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

    def _sync_controls_size(self, event: tk.Event | None = None) -> None:
        w = int(getattr(event, "width", 0) or 0)
        h = int(getattr(event, "height", 0) or 0)
        if w <= 1 or h <= 1:
            try:
                w, h = int(self.controls.winfo_width()), int(self.controls.winfo_height())
            except (AttributeError, TypeError, ValueError, tk.TclError):
                return
        if w > 1 and h > 1:
            self._controls_size = (w, h)

    def _in_controls_rect(self, x_root: int, y_root: int, win_rect: tuple[int, int, int, int]) -> bool:
        lip = 2  # Preserve a 2px outer window-border grip so top-right corner resize stays reachable.
        _left, top, right, _bottom = win_rect
        size = getattr(self, "_controls_size", None)
        if size is not None:
            cw, ch = size
            return cw > lip and ch > lip and (right - cw) <= x_root < (right - lip) and (top + lip) <= y_root < (top + ch)
        controls = getattr(self, "controls", None)
        if controls is None:
            return False
        try:
            cw, ch = int(controls.winfo_width()), int(controls.winfo_height())
            if cw <= lip or ch <= lip:
                return False
            cx, cy = int(controls.winfo_rootx()), int(controls.winfo_rooty())
            return cx <= x_root < (cx + cw - lip) and (cy + lip) <= y_root < (cy + ch)
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return False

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
        if self._in_controls_rect(x_root, y_root, (left, top, right, bottom)):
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

    def _sync_maximize_icon(self) -> None:
        max_btn = self.buttons.get("maximize")
        if max_btn is None:
            return
        zoomed = bool(self._cached_zoomed) if self._cached_zoomed is not None else (
            bool(self.user.IsZoomed(self.hwnd)) if (self.user is not None and self.hwnd) else False
        )
        target_icon = "restore" if zoomed else "maximize"
        if max_btn.icon != target_icon:
            max_btn.icon = target_icon
            max_btn.draw()

    def _configure(self, event: tk.Event) -> None:
        if event.widget == self.window:
            w = int(getattr(event, "width", 0) or 0)
            h = int(getattr(event, "height", 0) or 0)
            coord = getattr(self, "_resize_coord", None)
            if coord is not None:
                coord.note_configure(w, h)
            self._sync_compact_controls(w)
            if getattr(self, "_use_dwm_round", False):
                self._sync_maximize_icon()
                return
            self._schedule()

    def _sync_compact_controls(self, width_px: int) -> None:
        if width_px <= 1:
            return
        scale = (self._dpi / 96.0) if self._dpi > 0 else dpi_scale(self.window)
        compact = (width_px / max(0.5, scale)) < 420.0
        if compact == getattr(self, "_compact_controls", False):
            return
        self._compact_controls = compact
        for button in self.buttons.values():
            if hasattr(button, "set_compact"):
                button.set_compact(compact)

    def _schedule(self) -> None:
        if getattr(self, "_use_dwm_round", False):
            self._sync_maximize_icon()
            return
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
        """Update title font, caption buttons, and action icons for a new DPI scale."""
        self.title.configure(font=font_tuple(self._font_bundle, "subhead", scale))
        for button in self.buttons.values():
            if hasattr(button, "rescale"):
                button.rescale(scale)
        for child in self.actions.winfo_children():
            if hasattr(child, "rescale"):
                child.rescale(scale)
        with suppress(tk.TclError):
            self._sync_compact_controls(self.window.winfo_width())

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
        if self.hwnd and getattr(self, "_use_dwm_round", False):
            dwm = load_win32_dll("dwmapi")
            border_ref = _colorref_from_hex(colors.get("border", ""))
            if dwm is not None and border_ref is not None:
                with suppress(AttributeError, OSError):
                    bval = ctypes.c_uint32(border_ref)
                    dwm.DwmSetWindowAttribute(ctypes.c_void_p(self.hwnd), 34, ctypes.byref(bval), ctypes.sizeof(bval))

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
