"""Shared frameless Windows shell, with native sizing and taskbar behaviour."""
from __future__ import annotations

import ctypes
import logging
import tkinter as tk
from collections.abc import Callable, Mapping
from ctypes import wintypes as wt

from PIL import ImageTk

from . import motion as motion_tk
from .tk_icons import chrome_glyph_image, theme_icon_image
from .tk_surfaces import mix_color, pill_photo
from .win32_display import (
    MONITORINFO as _MONITORINFO,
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
        self._hover_t = 0.0
        self._press_t = 0.0
        self._photo: ImageTk.PhotoImage | None = None
        self._img_item: int | None = None
        self._focus_item: int | None = None
        super().__init__(master, width=round(28*self.scale), height=round(28*self.scale),
                         highlightthickness=0, borderwidth=0, takefocus=True,
                         background=colors["surface"])
        self._driver = motion_tk.HoverPressDriver(self, self._on_motion_frame)
        self.bind("<Enter>", lambda e: self._state("hover", True))
        self.bind("<Leave>", lambda e: self._state("hover", False))
        self.bind("<FocusIn>", lambda e: self._state("focused", True))
        self.bind("<FocusOut>", lambda e: self._state("focused", False))
        self.bind("<ButtonPress-1>", lambda e: self._state("pressed", True))
        self.bind("<B1-Motion>", self._drag_motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", lambda e: self.command())
        self.bind("<space>", lambda e: self.command())
        self.draw()

    def _on_motion_frame(self, hover_t: float, press_t: float) -> None:
        self._hover_t = hover_t
        self._press_t = press_t
        self.draw()

    def _state(self, name: str, value: bool) -> None:
        setattr(self, name, value)
        if name in ("hover", "focused"):
            self._driver.set_hover(self.hover or self.focused)
            if name == "focused":
                self.draw()
        elif name == "pressed":
            self._driver.set_pressed(bool(value))
        else:
            self.draw()

    def _drag_motion(self, event: tk.Event) -> None:
        if not self.pressed:
            return
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self.hover = inside
        want_press = 1.0 if inside else 0.0
        want_hover = 1.0 if (inside or self.focused) else 0.0
        press_anim = getattr(self._driver, "_press_anim", None)
        if press_anim is None or abs(press_anim.target - want_press) > 1e-6:
            self._driver.set_pressed(inside)
        hover_anim = getattr(self._driver, "_hover_anim", None)
        if hover_anim is None or abs(hover_anim.target - want_hover) > 1e-6:
            self._driver.set_hover(inside or self.focused)

    def _release(self, event: tk.Event) -> None:
        self.pressed = False
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self.hover = inside
        press_anim = getattr(self._driver, "_press_anim", None)
        if press_anim is None or abs(press_anim.target) > 1e-6 or (not press_anim.is_running and abs(press_anim.current) > 1e-6):
            self._driver.set_pressed(False)
        if not inside:
            want_hover = 1.0 if self.focused else 0.0
            hover_anim = getattr(self._driver, "_hover_anim", None)
            if hover_anim is None or abs(hover_anim.target - want_hover) > 1e-6:
                self._driver.set_hover(self.focused)
        if inside:
            self.command()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self._driver.snap(1.0 if (self.hover or self.focused) else 0.0, 1.0 if self.pressed else 0.0)

    def draw(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        c, s = self.colors, self.scale
        surface = c["surface"]
        self.configure(background=surface)
        active_t = max(self._hover_t, self._press_t)
        if self.icon == "close":
            if active_t <= 0.001:
                fill = None
                color = c["text"]
            else:
                base_fill = mix_color(surface, c["error"], active_t)
                if self._press_t > 0.001:
                    press_target = mix_color(c["error"], "#000000", 0.16)
                    fill = mix_color(base_fill, press_target, self._press_t)
                else:
                    fill = base_fill
                color = mix_color(c["text"], "#FFFFFF", active_t)
        else:
            if active_t <= 0.001:
                fill = None
            else:
                base_fill = mix_color(surface, c["hover"], active_t)
                fill = mix_color(base_fill, c["pressed"], self._press_t) if self._press_t > 0.001 else base_fill
            color = c["text"]
        sz = max(16, round(28 * s))
        y_off = round(self._press_t * 1.0 * 2.0) / 2.0
        img = chrome_glyph_image(self.icon, sz, color, hover_fill=fill, background=surface, y_offset=y_off)
        self._photo = ImageTk.PhotoImage(img, master=self)
        if self._img_item is None:
            self._img_item = self.create_image(0, 0, image=self._photo, anchor="nw")
        else:
            self.itemconfigure(self._img_item, image=self._photo)
        if self.focused:
            if self._focus_item is None:
                self._focus_item = self.create_line(
                    10 * s, 25 * s, 18 * s, 25 * s, fill=c["focus"], width=max(1, round(2 * s)),
                )
            else:
                self.itemconfigure(self._focus_item, fill=c["focus"], state="normal")
                self.tag_raise(self._focus_item)
        elif self._focus_item is not None:
            self.itemconfigure(self._focus_item, state="hidden")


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
        self._hover_t = 0.0
        self._press_t = 0.0
        self._bg_photo: ImageTk.PhotoImage | None = None
        self._icon_photo: ImageTk.PhotoImage | None = None
        self._icon_key: tuple[str, int, str] | None = None
        self._bg_item: int | None = None
        self._icon_item: int | None = None
        self._focus_item: int | None = None
        self._pulse_after: str | None = None
        sz = round(28 * self.scale)
        super().__init__(
            master, width=sz, height=sz,
            highlightthickness=0, borderwidth=0, takefocus=True,
            background=colors["surface"], cursor="hand2",
        )
        self._driver = motion_tk.HoverPressDriver(self, self._on_motion_frame)
        self.bind("<Enter>", lambda e: self._state("hover", True))
        self.bind("<Leave>", lambda e: self._state("hover", False))
        self.bind("<FocusIn>", lambda e: self._state("focused", True))
        self.bind("<FocusOut>", lambda e: self._state("focused", False))
        self.bind("<ButtonPress-1>", lambda e: self._state("pressed", True))
        self.bind("<B1-Motion>", self._drag_motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", lambda e: self.command())
        self.bind("<space>", lambda e: self.command())
        self.bind("<Destroy>", self._on_destroy, add=True)
        self.draw()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._pulse_after is not None:
            try:
                self.after_cancel(self._pulse_after)
            except tk.TclError:
                pass
            self._pulse_after = None

    def _on_motion_frame(self, hover_t: float, press_t: float) -> None:
        self._hover_t = hover_t
        self._press_t = press_t
        self.draw()

    def _state(self, name: str, value: bool) -> None:
        setattr(self, name, value)
        if name in ("hover", "focused"):
            self._driver.set_hover(self.hover or self.focused)
            if name == "focused":
                self.draw()
        elif name == "pressed":
            self._driver.set_pressed(bool(value))
        else:
            self.draw()

    def _drag_motion(self, event: tk.Event) -> None:
        if not self.pressed:
            return
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self.hover = inside
        want_press = 1.0 if inside else 0.0
        want_hover = 1.0 if (inside or self.focused) else 0.0
        press_anim = getattr(self._driver, "_press_anim", None)
        if press_anim is None or abs(press_anim.target - want_press) > 1e-6:
            self._driver.set_pressed(inside)
        hover_anim = getattr(self._driver, "_hover_anim", None)
        if hover_anim is None or abs(hover_anim.target - want_hover) > 1e-6:
            self._driver.set_hover(inside or self.focused)

    def _release(self, event: tk.Event) -> None:
        self.pressed = False
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self.hover = inside
        press_anim = getattr(self._driver, "_press_anim", None)
        if press_anim is None or abs(press_anim.target) > 1e-6 or (not press_anim.is_running and abs(press_anim.current) > 1e-6):
            self._driver.set_pressed(False)
        if not inside:
            want_hover = 1.0 if self.focused else 0.0
            hover_anim = getattr(self._driver, "_hover_anim", None)
            if hover_anim is None or abs(hover_anim.target - want_hover) > 1e-6:
                self._driver.set_hover(self.focused)
        if inside:
            self.command()

    def _run_confirm_pulse(self) -> None:
        self._pulse_after = None
        try:
            if not self.winfo_exists() or not self.winfo_viewable():
                return
        except tk.TclError:
            return
        if not motion_tk.prefers_reduced_motion():
            self._driver.set_pressed(True)
            self._driver.set_pressed(False)

    def set_mode(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self.draw()
            try:
                viewable = bool(self.winfo_viewable())
            except tk.TclError:
                viewable = False
            if viewable:
                if not motion_tk.prefers_reduced_motion():
                    self._driver.set_pressed(True)
                    self._driver.set_pressed(False)
                else:
                    if self._pulse_after is not None:
                        try:
                            self.after_cancel(self._pulse_after)
                        except tk.TclError:
                            pass
                    try:
                        self._pulse_after = self.after(1, self._run_confirm_pulse)
                    except tk.TclError:
                        self._pulse_after = None

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self._driver.snap(1.0 if (self.hover or self.focused) else 0.0, 1.0 if self.pressed else 0.0)

    def draw(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        c, s = self.colors, self.scale
        surface = c["surface"]
        self.configure(background=surface)
        sz = max(16, round(28 * s))
        active_t = max(self._hover_t, self._press_t)
        if active_t > 0.001:
            base_fill = mix_color(surface, c["hover"], active_t)
            fill = mix_color(base_fill, c["pressed"], self._press_t) if self._press_t > 0.001 else base_fill
            disc = max(14, round(24 * s))
            self._bg_photo = pill_photo(disc, disc, fill=fill, background=surface, master=self)
            if self._bg_item is None:
                self._bg_item = self.create_image(sz / 2, sz / 2, image=self._bg_photo, anchor="center")
            else:
                self.itemconfigure(self._bg_item, image=self._bg_photo, state="normal")
        elif self._bg_item is not None:
            self.itemconfigure(self._bg_item, state="hidden")
        icon_sz = max(12, round(15 * s))
        icon_key = (self.mode, icon_sz, c["text"])
        if icon_key != self._icon_key or self._icon_photo is None:
            self._icon_key = icon_key
            img = theme_icon_image(self.mode, icon_sz, c["text"])
            self._icon_photo = ImageTk.PhotoImage(img, master=self)
        cy = sz / 2 + round(self._press_t * 1.0 * s * 2.0) / 2.0
        if self._icon_item is None:
            self._icon_item = self.create_image(sz / 2, cy, image=self._icon_photo, anchor="center")
        else:
            self.itemconfigure(self._icon_item, image=self._icon_photo)
            self.coords(self._icon_item, sz / 2, cy)
            self.tag_raise(self._icon_item)
        if self.focused:
            if self._focus_item is None:
                self._focus_item = self.create_line(
                    10 * s, 25 * s, 18 * s, 25 * s, fill=c["focus"], width=max(1, round(2 * s)),
                )
            else:
                self.itemconfigure(self._focus_item, fill=c["focus"], state="normal")
                self.tag_raise(self._focus_item)
        elif self._focus_item is not None:
            self.itemconfigure(self._focus_item, state="hidden")


class WindowChrome:
    def __init__(self, window: tk.Toplevel, title: str, colors: Mapping[str, str],
                 font_family: str, on_close: Callable[[], None],
                 *, on_display_change: Callable[[], None] | None = None):
        self.window, self.colors, self.on_close = window, colors, on_close
        self._on_display_change = on_display_change
        self.hwnd = 0
        self.old_proc = 0
        self._subclassed_hwnd = 0
        self.pending: str | None = None
        self.last_region: tuple[int, int, bool, int] | None = None
        self._bg_brush: int = 0
        self._subclass_cb = SUBCLASSPROC(self._subclass_proc)  # Retain until HWND is destroyed.
        scale = dpi_scale(window)
        self._corner_radius = round(20 * scale)
        pad_x = round(12 * scale)
        pad_top = round(8 * scale)
        pad_bottom = round(4 * scale)
        self.header = tk.Frame(window, bg=colors["surface"], borderwidth=0)
        self.header.pack(side="top", fill="x")
        self.title = tk.Label(self.header, text=title, bg=colors["surface"], fg=colors["text"],
                              font=(font_family, 11, "bold"), borderwidth=0)
        self.title.pack(side="left", padx=(pad_x + round(4 * scale), 0), pady=(pad_top, pad_bottom))
        self.controls = tk.Frame(self.header, bg=colors["surface"], borderwidth=0)
        self.controls.pack(side="right", padx=(0, pad_x), pady=(pad_top, pad_bottom))
        self.buttons = {}
        for name, command in (("minimize", self.minimize), ("maximize", self.toggle_maximize),
                              ("close", on_close)):
            button = ChromeButton(self.controls, name, command, colors)
            button.pack(side="left", padx=round(2*scale))
            self.buttons[name] = button
        self.actions = tk.Frame(self.header, bg=colors["surface"], borderwidth=0)
        self.actions.pack(side="right", padx=(0, round(8 * scale)), pady=(pad_top, pad_bottom))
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
        if self.user is not None:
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
            self.user.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            self.user.PostMessageW.restype = wt.BOOL
            self.user.ReleaseCapture.argtypes = []
            self.user.ReleaseCapture.restype = wt.BOOL
            self.user.GetDC.argtypes = [wt.HWND]
            self.user.GetDC.restype = wt.HDC
            self.user.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
            self.user.ReleaseDC.restype = ctypes.c_int
            self.user.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                               ctypes.c_int, ctypes.c_int, wt.UINT]
            self.user.SetWindowPos.restype = wt.BOOL
            self.user.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
            self.user.GetWindowRect.restype = wt.BOOL
            self.user.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
            self.user.GetClientRect.restype = wt.BOOL
            self.user.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
            self.user.FillRect.restype = ctypes.c_int
            self.user.IsZoomed.argtypes = [wt.HWND]
            self.user.IsZoomed.restype = wt.BOOL
            self.user.IsIconic.argtypes = [wt.HWND]
            self.user.IsIconic.restype = wt.BOOL
            self.user.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
            self.user.ShowWindow.restype = wt.BOOL
            self.user.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
            self.user.MonitorFromWindow.restype = wt.HANDLE
            self.user.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.c_void_p]
            self.user.GetMonitorInfoW.restype = wt.BOOL
            self.user.SetWindowRgn.argtypes = [wt.HWND, wt.HANDLE, wt.BOOL]
            self.user.SetWindowRgn.restype = ctypes.c_int
        self.gdi = load_win32_dll("gdi32")
        if self.gdi is not None:
            self.gdi.CreateSolidBrush.argtypes = [wt.DWORD]
            self.gdi.CreateSolidBrush.restype = wt.HBRUSH
            self.gdi.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
            self.gdi.CreateRoundRectRgn.restype = wt.HANDLE
            self.gdi.DeleteObject.argtypes = [wt.HANDLE]
            self.gdi.DeleteObject.restype = wt.BOOL
        self._comctl32 = load_win32_dll("comctl32")
        if self._comctl32 is not None:
            try:
                self._comctl32.SetWindowSubclass.argtypes = [wt.HWND, SUBCLASSPROC, ctypes.c_size_t, ctypes.c_size_t]
                self._comctl32.SetWindowSubclass.restype = wt.BOOL
                self._comctl32.DefSubclassProc.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
                self._comctl32.DefSubclassProc.restype = LRESULT
                self._comctl32.RemoveWindowSubclass.argtypes = [wt.HWND, SUBCLASSPROC, ctypes.c_size_t]
                self._comctl32.RemoveWindowSubclass.restype = wt.BOOL
            except (AttributeError, OSError):
                self._comctl32 = None
        self._resize_edge = max(4, round(6 * scale))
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
        style = self.user.GetWindowLongPtrW(hwnd, -16)
        self.user.SetWindowLongPtrW(hwnd, -16, style & ~0x00C00000)  # WS_CAPTION
        # FRAMECHANGED causes NCCALCSIZE to replace the non-client area now.
        self.user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)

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
                return resize_hit(x - rect.left, y - rect.top, rect.right - rect.left,
                                  rect.bottom - rect.top, self._resize_edge)
            if message == 0x02E0:  # WM_DPICHANGED
                dpi = (wparam >> 16) & 0xFFFF
                if dpi > 0:
                    self._resize_edge = max(4, round(6 * dpi / 96))
                    self._corner_radius = round(20 * dpi / 96)
            if message == 0x0005:  # WM_SIZE: keep rounded region in sync without waiting for idle
                result = self._previous(hwnd, message, wparam, lparam)
                forwarded = True
                if wparam != 1 and self.hwnd:  # Ignore SIZE_MINIMIZED (1)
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
                was_subclassed = getattr(self, "_subclassed_hwnd", 0) == hwnd
                old = getattr(self, "old_proc", 0)
                self._uninstall_subclass(hwnd, force=True)
                self.hwnd = 0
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

    def _drag(self, event: tk.Event) -> None:
        if not self.window.winfo_exists():
            return
        try:
            if not self.hwnd:
                self._install()
                if not self.hwnd:
                    return
            self.user.ReleaseCapture()
            position = ((event.y_root & 0xffff) << 16) | (event.x_root & 0xffff)
            self.user.PostMessageW(self.hwnd, 0x00A1, 2, position)  # Native caption move loop
        except (AttributeError, OSError):
            return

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
        if not self.hwnd or self.user is None or self.gdi is None or self.user.IsIconic(self.hwnd):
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
            if not self.hwnd:
                return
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
            button.set_theme(colors)

    def _destroy(self, event: tk.Event) -> None:
        if event.widget != self.window:
            return
        if self.pending:
            try:
                self.window.after_cancel(self.pending)
            except tk.TclError:
                pass
            self.pending = None
        self._uninstall_subclass(self.hwnd)
        self.hwnd = 0
        if self._bg_brush:
            try:
                self.gdi.DeleteObject(self._bg_brush)
            except (AttributeError, OSError):
                pass
            self._bg_brush = 0
