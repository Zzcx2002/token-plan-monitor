"""Shared frameless Windows shell, with native sizing and taskbar behaviour."""
from __future__ import annotations

import ctypes
import logging
import tkinter as tk
from collections.abc import Callable, Mapping
from ctypes import wintypes as wt

from .win32_display import (
    MONITORINFO as _MONITORINFO,
)
from PIL import ImageTk

from .tk_icons import chrome_glyph_image, theme_icon_image
from .tk_surfaces import pill_photo
from .win32_display import (
    dpi_scale,
    native_handle,
    work_area_for_hwnd,
)

logger = logging.getLogger(__name__)
LRESULT = ctypes.c_ssize_t
# Keep the pure geometry helpers importable on macOS; WindowChrome itself is Windows-only.
WNDPROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM
)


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


def resize_hit(x: int, y: int, width: int, height: int, edge: int) -> int:
    """Return native HT* codes; the interior is ordinary client content."""
    left, right, top, bottom = x < edge, x >= width-edge, y < edge, y >= height-edge
    if top:
        return 13 if left else 14 if right else 12
    if bottom:
        return 16 if left else 17 if right else 15
    return 10 if left else 11 if right else 1


class ChromeButton(tk.Canvas):
    def __init__(self, master: tk.Misc, icon: str, command: Callable[[], None],
                 colors: Mapping[str, str]):
        self.icon, self.command, self.colors = icon, command, colors
        self.hover = self.focused = self.pressed = False
        self.scale = dpi_scale(master)
        super().__init__(master, width=round(28*self.scale), height=round(28*self.scale),
                         highlightthickness=0, borderwidth=0, takefocus=True,
                         background=colors["surface"])
        self.bind("<Enter>", lambda e: self._state("hover", True))
        self.bind("<Leave>", lambda e: self._state("hover", False))
        self.bind("<FocusIn>", lambda e: self._state("focused", True))
        self.bind("<FocusOut>", lambda e: self._state("focused", False))
        self.bind("<ButtonPress-1>", lambda e: self._state("pressed", True))
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", lambda e: self.command())
        self.bind("<space>", lambda e: self.command())
        self.draw()

    def _state(self, name: str, value: bool) -> None:
        setattr(self, name, value)
        self.draw()

    def _release(self, event: tk.Event) -> None:
        self.pressed = False
        self.draw()
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.command()

    def draw(self) -> None:
        c, s = self.colors, self.scale
        self.configure(background=c["surface"])
        self.delete("all")
        active = self.hover or self.focused or self.pressed
        color = "#FFFFFF" if self.icon == "close" and active else c["text"]
        fill = (c["error"] if self.icon == "close" else c["pressed" if self.pressed else "hover"]) if active else None
        sz = max(16, round(28 * s))
        img = chrome_glyph_image(self.icon, sz, color, hover_fill=fill, background=c["surface"])
        self._photo = ImageTk.PhotoImage(img, master=self)
        self.create_image(0, 0, image=self._photo, anchor="nw")
        if self.focused:
            self.create_line(10 * s, 25 * s, 18 * s, 25 * s, fill=c["focus"], width=max(1, round(2 * s)))


class ThemeIconButton(tk.Canvas):
    """Anti-aliased 28x28 vector theme switcher button matching WindowChrome."""

    def __init__(
        self,
        master: tk.Misc,
        command: Callable[[], None],
        colors: Mapping[str, str],
        mode: str = "system",
    ) -> None:
        self.command, self.colors, self.mode = command, colors, mode
        self.hover = self.focused = self.pressed = False
        self.scale = dpi_scale(master)
        self._bg_photo: ImageTk.PhotoImage | None = None
        self._icon_photo: ImageTk.PhotoImage | None = None
        sz = round(28 * self.scale)
        super().__init__(
            master, width=sz, height=sz,
            highlightthickness=0, borderwidth=0, takefocus=True,
            background=colors["surface"], cursor="hand2",
        )
        self.bind("<Enter>", lambda e: self._state("hover", True))
        self.bind("<Leave>", lambda e: self._state("hover", False))
        self.bind("<FocusIn>", lambda e: self._state("focused", True))
        self.bind("<FocusOut>", lambda e: self._state("focused", False))
        self.bind("<ButtonPress-1>", lambda e: self._state("pressed", True))
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", lambda e: self.command())
        self.bind("<space>", lambda e: self.command())
        self.draw()

    def _state(self, name: str, value: bool) -> None:
        setattr(self, name, value)
        self.draw()

    def _release(self, event: tk.Event) -> None:
        self.pressed = False
        self.draw()
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.command()

    def set_mode(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self.draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.draw()

    def draw(self) -> None:
        c, s = self.colors, self.scale
        self.configure(background=c["surface"])
        self.delete("all")
        sz = max(16, round(28 * s))
        active = self.hover or self.focused or self.pressed
        if active:
            fill = c["pressed"] if self.pressed else c["hover"]
            disc = max(14, round(24 * s))
            self._bg_photo = pill_photo(disc, disc, fill=fill, background=c["surface"])
            self.create_image(sz / 2, sz / 2, image=self._bg_photo, anchor="center")
        icon_sz = max(12, round(15 * s))
        img = theme_icon_image(self.mode, icon_sz, c["text"])
        self._icon_photo = ImageTk.PhotoImage(img, master=self)
        self.create_image(sz / 2, sz / 2, image=self._icon_photo, anchor="center")
        if self.focused:
            self.create_line(10 * s, 25 * s, 18 * s, 25 * s, fill=c["focus"], width=max(1, round(2 * s)))


class WindowChrome:
    def __init__(self, window: tk.Toplevel, title: str, colors: Mapping[str, str],
                 font_family: str, on_close: Callable[[], None],
                 *, on_display_change: Callable[[], None] | None = None):
        self.window, self.colors, self.on_close = window, colors, on_close
        self._on_display_change = on_display_change
        self.hwnd = 0
        self.old_proc = 0
        self.pending: str | None = None
        self.last_region: tuple[int, int, bool] | None = None
        self._bg_brush: int = 0
        self._callback = WNDPROC(self._wndproc)  # Retain until the HWND is destroyed.
        scale = dpi_scale(window)
        self._corner_radius = round(20 * scale)
        pad_x = round(12 * scale)
        pad_top = round(8 * scale)
        self.header = tk.Frame(window, bg=colors["surface"], borderwidth=0)
        self.header.pack(side="top", fill="x")
        self.title = tk.Label(self.header, text=title, bg=colors["surface"], fg=colors["text"],
                              font=(font_family, 11, "bold"), borderwidth=0)
        self.title.pack(side="left", padx=(pad_x + round(4 * scale), 0), pady=(pad_top, 0))
        self.controls = tk.Frame(self.header, bg=colors["surface"], borderwidth=0)
        self.controls.pack(side="right", padx=(0, pad_x), pady=(pad_top, 0))
        self.buttons = {}
        for name, command in (("minimize", self.minimize), ("maximize", self.toggle_maximize),
                              ("close", on_close)):
            button = ChromeButton(self.controls, name, command, colors)
            button.pack(side="left", padx=round(2*scale))
            self.buttons[name] = button
        self.actions = tk.Frame(self.header, bg=colors["surface"], borderwidth=0)
        self.actions.pack(side="right", padx=(0, round(8 * scale)), pady=(pad_top, 0))
        for widget in (self.header, self.title, self.actions, self.controls):
            widget.bind("<ButtonPress-1>", self._drag)
            widget.bind("<Double-Button-1>", lambda e: self.toggle_maximize())
        window._chrome = self
        window.bind("<Map>", self._mapped, add=True)
        window.bind("<Configure>", self._configure, add=True)
        window.bind("<Destroy>", self._destroy, add=True)
        window.bind("<Alt-F4>", lambda e: self.close())
        self.user = ctypes.windll.user32
        self.user.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
        self.user.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        self.user.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
        self.user.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        self.user.CallWindowProcW.argtypes = [ctypes.c_void_p, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        self.user.CallWindowProcW.restype = LRESULT
        self.user.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        self.user.DefWindowProcW.restype = LRESULT
        self.user.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        self.user.SendMessageW.restype = LRESULT
        self.user.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_int, wt.UINT]
        self.user.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        self.user.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        self.user.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
        self.user.FillRect.restype = ctypes.c_int
        self.user.IsZoomed.argtypes = [wt.HWND]
        self.user.IsIconic.argtypes = [wt.HWND]
        self.user.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        self.user.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
        self.user.MonitorFromWindow.restype = wt.HANDLE
        self.user.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.c_void_p]
        self.user.SetWindowRgn.argtypes = [wt.HWND, wt.HANDLE, wt.BOOL]
        self.gdi = ctypes.windll.gdi32
        self.gdi.CreateSolidBrush.argtypes = [wt.DWORD]
        self.gdi.CreateSolidBrush.restype = wt.HBRUSH
        self.gdi.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
        self.gdi.CreateRoundRectRgn.restype = wt.HANDLE
        self.gdi.DeleteObject.argtypes = [wt.HANDLE]
        self._resize_edge = max(4, round(6 * scale))
        self._update_bg_brush(colors["surface"])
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
        return not (self.user.IsZoomed(self.hwnd) or self.user.IsIconic(self.hwnd))

    def _install(self) -> None:
        if not self.window.winfo_exists():
            return
        hwnd = native_handle(self.window)
        if hwnd == self.hwnd and self.old_proc:
            return
        self.hwnd = hwnd
        style = self.user.GetWindowLongPtrW(hwnd, -16)
        self.user.SetWindowLongPtrW(hwnd, -16, style & ~0x00C00000)  # WS_CAPTION
        self.old_proc = self.user.SetWindowLongPtrW(hwnd, -4,
                            ctypes.cast(self._callback, ctypes.c_void_p).value)
        if not self.old_proc:
            raise ctypes.WinError()
        # FRAMECHANGED causes NCCALCSIZE to replace the non-client area now.
        self.user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)

    def _wndproc(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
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
                return resize_hit(x - rect.left, y - rect.top, rect.right - rect.left,
                                  rect.bottom - rect.top, self._resize_edge)
            if message == 0x02E0:  # WM_DPICHANGED
                dpi = (wparam >> 16) & 0xFFFF
                if dpi > 0:
                    self._resize_edge = max(4, round(6 * dpi / 96))
                    self._corner_radius = round(20 * dpi / 96)
            if message == 0x0005:  # WM_SIZE: keep rounded region in sync without waiting for idle
                result = self._previous(hwnd, message, wparam, lparam)
                if wparam != 1 and self.hwnd:  # Ignore SIZE_MINIMIZED (1)
                    self.sync_region(redraw=False)
                return result
            if message == 0x24:  # WM_GETMINMAXINFO; native maximization uses the work area
                result = self._previous(hwnd, message, wparam, lparam)
                self._max_bounds(hwnd, lparam)
                return result
            if message == 0x46 and self.user.IsZoomed(hwnd):  # WM_WINDOWPOSCHANGING
                result = self._previous(hwnd, message, wparam, lparam)
                # Tk adds its cached native frame margins after GETMINMAXINFO.
                # The frameless client must stop at the work area, not beyond it.
                area = work_area_for_hwnd(hwnd)
                if area is not None:
                    pos = ctypes.cast(lparam, ctypes.POINTER(_WINDOWPOS)).contents
                    left, top, right, bottom = area
                    pos.x, pos.y, pos.cx, pos.cy = left, top, right - left, bottom - top
                    pos.flags &= ~0x3  # Apply both size and position.
                return result
            if message == 0x007E:  # WM_DISPLAYCHANGE
                callback = getattr(self, "_on_display_change", None)
                if callback is not None:
                    callback()
            if message == 0x82:  # WM_NCDESTROY
                old = self.old_proc
                self.user.SetWindowLongPtrW(hwnd, -4, old)
                self.old_proc = 0
                return self.user.CallWindowProcW(old, hwnd, message, wparam, lparam)
        except Exception:
            # Never let a Python exception cross a native WNDPROC boundary.
            logger.exception("Window chrome message failed: %#x", message)
        return self._previous(hwnd, message, wparam, lparam)

    def _previous(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        if not self.old_proc:
            return self.user.DefWindowProcW(hwnd, message, wparam, lparam)
        return self.user.CallWindowProcW(self.old_proc, hwnd, message, wparam, lparam)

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
        self.window.state("normal" if self.user.IsZoomed(self.hwnd) else "zoomed")
        self._schedule()

    def _drag(self, event: tk.Event) -> None:
        if not self.window.winfo_exists():
            return
        if not self.hwnd:
            self._install()
        self.user.ReleaseCapture()
        position = ((event.y_root & 0xffff) << 16) | (event.x_root & 0xffff)
        self.user.SendMessageW(self.hwnd, 0xA1, 2, position)  # Native caption move loop

    def _mapped(self, event: tk.Event) -> None:
        if event.widget == self.window:
            self._install()
            self.sync_region(redraw=False)
            self._schedule()

    def _configure(self, event: tk.Event) -> None:
        if event.widget == self.window:
            self._schedule()

    def _schedule(self) -> None:
        if self.pending is None:
            self.pending = self.window.after_idle(self._region)

    def sync_region(self, *, redraw: bool = False) -> None:
        if not self.hwnd or self.user.IsIconic(self.hwnd):
            return
        rect = wt.RECT()
        if not self.user.GetWindowRect(self.hwnd, ctypes.byref(rect)):
            return
        width, height = rect.right - rect.left, rect.bottom - rect.top
        zoomed = bool(self.user.IsZoomed(self.hwnd))
        radius = self._corner_radius
        key = (width, height, zoomed, radius)
        if key == self.last_region or min(width, height) <= 1:
            return
        self.last_region = key
        region = None if zoomed else self.gdi.CreateRoundRectRgn(0, 0, width + 1, height + 1, radius * 2, radius * 2)
        if not self.user.SetWindowRgn(self.hwnd, region, bool(redraw)) and region:
            self.gdi.DeleteObject(region)

    def _region(self) -> None:
        self.pending = None
        if not self.window.winfo_exists():
            return
        if not self.hwnd:
            self._install()
        self._corner_radius = round(20 * dpi_scale(self.window))
        rect = wt.RECT()
        self.user.GetWindowRect(self.hwnd, ctypes.byref(rect))
        zoomed = bool(self.user.IsZoomed(self.hwnd))
        if zoomed:
            from .win32_display import window_work_area
            left, top, right, bottom = window_work_area(self.window)
            if (rect.left, rect.top, rect.right, rect.bottom) != (left, top, right, bottom):
                self.user.SetWindowPos(self.hwnd, None, left, top, right - left, bottom - top, 0x14)
        self.buttons["maximize"].icon = "restore" if zoomed else "maximize"
        self.buttons["maximize"].draw()
        self.sync_region(redraw=False)

    def set_title(self, title: str) -> None:
        self.title.configure(text=title)
        self.window.title(title)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self._update_bg_brush(colors["surface"])
        for widget in (self.header, self.title, self.actions, self.controls):
            widget.configure(background=colors["surface"])
        self.title.configure(foreground=colors["text"])
        for button in self.buttons.values():
            button.colors = colors
            button.draw()

    def _destroy(self, event: tk.Event) -> None:
        if event.widget != self.window:
            return
        if self.pending:
            self.window.after_cancel(self.pending)
            self.pending = None
        if self.old_proc:
            self.user.SetWindowLongPtrW(self.hwnd, -4, self.old_proc)
            self.old_proc = 0
        if self._bg_brush:
            try:
                self.gdi.DeleteObject(self._bg_brush)
            except (AttributeError, OSError):
                pass
            self._bg_brush = 0
