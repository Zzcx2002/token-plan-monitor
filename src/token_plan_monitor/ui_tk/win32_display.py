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


_MONITORINFO = MONITORINFO
_WORK_AREA_USER: Any = None


def native_handle(window: tk.Misc) -> int:
    """Tk exposes the client HWND; DWM needs its outer top-level wrapper."""
    user32 = ctypes.windll.user32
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
        user = ctypes.windll.user32
        if user is not _WORK_AREA_USER:
            user.MonitorFromWindow.argtypes = [ctypes.c_void_p, wt.DWORD]
            user.MonitorFromWindow.restype = ctypes.c_void_p
            user.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            _WORK_AREA_USER = user
        monitor = user.MonitorFromWindow(hwnd, 2)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if monitor and user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            rect = info.rcWork
            return rect.left, rect.top, rect.right, rect.bottom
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
