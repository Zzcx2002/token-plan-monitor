"""Win32 DPI and monitor work-area helpers."""
from __future__ import annotations

import ctypes
import tkinter as tk
from ctypes import wintypes as wt
from typing import Any


class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG), ("right", wt.LONG), ("bottom", wt.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wt.DWORD),
    ]

    @property
    def size(self):
        return self.cbSize

    @size.setter
    def size(self, value) -> None:
        self.cbSize = value

    @property
    def monitor(self):
        return self.rcMonitor

    @monitor.setter
    def monitor(self, value) -> None:
        self.rcMonitor = RECT(value.left, value.top, value.right, value.bottom)

    @property
    def work(self):
        return self.rcWork

    @work.setter
    def work(self, value) -> None:
        self.rcWork = RECT(value.left, value.top, value.right, value.bottom)


MONITORINFOF_PRIMARY = 1
_MONITORINFO = MONITORINFO
_WORK_AREA_USER: Any = None
_POINT_WORK_AREA_USER: Any = None
_DLL_CACHE: dict[str, Any] = {}


def load_win32_dll(name: str) -> Any:
    """Return a cached WinDLL instance, or the test mock on ctypes.windll."""
    windll = getattr(ctypes, "windll", None)
    loader = getattr(ctypes, "LibraryLoader", None)
    if windll is not None and (loader is None or not isinstance(windll, loader)):
        return getattr(windll, name, None)
    if name in _DLL_CACHE:
        return _DLL_CACHE[name]
    windll_cls = getattr(ctypes, "WinDLL", None)
    if windll_cls is None:
        return None
    try:
        dll = windll_cls(name, use_last_error=True)
    except OSError:
        return None
    _DLL_CACHE[name] = dll
    return dll


def native_handle(window: tk.Misc) -> int:
    """Tk exposes the client HWND; DWM needs its outer top-level wrapper."""
    user32 = load_win32_dll("user32")
    if user32 is None:
        return int(window.winfo_id())
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetAncestor.restype = ctypes.c_void_p
    return user32.GetAncestor(window.winfo_id(), 2) or window.winfo_id()


def dpi_scale(widget: tk.Misc) -> float:
    return max(0.75, float(widget.tk.call("tk", "scaling")) / (96 / 72))


def hide_from_taskbar(window: tk.Toplevel) -> None:
    """Keep a withdrawn borderless overlay out of the Windows taskbar and Alt+Tab."""
    try:
        window.attributes("-toolwindow", True)
    except tk.TclError:
        pass


def work_area_for_hwnd(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return monitor work area for a native HWND without calling into Tcl."""
    global _WORK_AREA_USER
    if not hwnd:
        return None
    try:
        user = load_win32_dll("user32")
        if user is None:
            return None
        if user is not _WORK_AREA_USER:
            user.MonitorFromWindow.argtypes = [ctypes.c_void_p, wt.DWORD]
            user.MonitorFromWindow.restype = ctypes.c_void_p
            user.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            user.GetMonitorInfoW.restype = wt.BOOL
            _WORK_AREA_USER = user
        monitor = user.MonitorFromWindow(hwnd, 2)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if monitor and user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            rect = info.rcWork
            if rect.right > rect.left and rect.bottom > rect.top:
                return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError):
        return None
    return None


def monitor_info_for_point(x: int, y: int) -> tuple[tuple[int, int, int, int], bool] | None:
    """Return ``((left, top, right, bottom), is_primary)`` via MonitorFromPoint."""
    global _POINT_WORK_AREA_USER
    try:
        user = load_win32_dll("user32")
        if user is None:
            return None
        if user is not _POINT_WORK_AREA_USER:
            user.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
            user.MonitorFromPoint.restype = ctypes.c_void_p
            user.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            user.GetMonitorInfoW.restype = wt.BOOL
            _POINT_WORK_AREA_USER = user
        monitor = user.MonitorFromPoint(wt.POINT(int(x), int(y)), 2)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if monitor and user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            rect = info.rcWork
            if rect.right > rect.left and rect.bottom > rect.top:
                is_primary = bool(info.dwFlags & MONITORINFOF_PRIMARY)
                return (rect.left, rect.top, rect.right, rect.bottom), is_primary
    except (AttributeError, OSError):
        return None
    return None


def window_work_area(window: tk.Misc) -> tuple[int, int, int, int]:
    try:
        area = work_area_for_hwnd(native_handle(window))
        if area is not None:
            return area
    except (AttributeError, OSError, tk.TclError):
        pass
    return 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()


def work_area_for_point(
    window: tk.Misc, x: int, y: int
) -> tuple[tuple[int, int, int, int], bool]:
    """Resolve monitor work area nearest ``(x, y)`` with safe fallback to window_work_area."""
    result = monitor_info_for_point(x, y)
    if result is not None:
        return result
    return window_work_area(window), True
