"""Win32 DPI and monitor work-area helpers."""
from __future__ import annotations

import ctypes
import tkinter as tk
from contextlib import suppress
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
_DLL_CACHE: dict[str, Any] = {}
_POINT_WORK_AREA_USER: Any = None


def _set_sig(dll: Any, attr: str, argtypes: list[Any], restype: Any) -> None:
    fn = getattr(dll, attr, None)
    if fn is not None:
        with suppress(AttributeError, TypeError):
            fn.argtypes = argtypes
            fn.restype = restype


def _configure_win32_dll(name: str, dll: Any) -> Any:
    """Initialize Win32 DLL argtypes/restype once per DLL object."""
    if dll is None or getattr(dll, "_tpm_win32_configured", None) is True:
        return dll
    if name == "user32":
        _set_sig(dll, "GetAncestor", [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p)
        _set_sig(dll, "MonitorFromWindow", [ctypes.c_void_p, wt.DWORD], ctypes.c_void_p)
        _set_sig(dll, "MonitorFromPoint", [wt.POINT, wt.DWORD], ctypes.c_void_p)
        _set_sig(dll, "GetMonitorInfoW", [ctypes.c_void_p, ctypes.c_void_p], wt.BOOL)
        _set_sig(dll, "GetDpiForWindow", [wt.HWND], wt.UINT)
        _set_sig(dll, "SetWindowRgn", [wt.HWND, wt.HANDLE, wt.BOOL], ctypes.c_int)
        _set_sig(dll, "GetWindowLongPtrW", [wt.HWND, ctypes.c_int], ctypes.c_ssize_t)
        _set_sig(dll, "SetWindowLongPtrW", [wt.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t)
        _set_sig(dll, "GetClassLongPtrW", [ctypes.c_void_p, ctypes.c_int], ctypes.c_size_t)
        _set_sig(dll, "SetClassLongPtrW", [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t], ctypes.c_size_t)
        _set_sig(
            dll,
            "SetWindowPos",
            [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT],
            wt.BOOL,
        )
        _set_sig(dll, "SetWindowCompositionAttribute", [ctypes.c_void_p, ctypes.c_void_p], ctypes.c_int)
        _set_sig(dll, "SendMessageW", [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], ctypes.c_ssize_t)
        _set_sig(dll, "PostMessageW", [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], wt.BOOL)
        _set_sig(dll, "CallWindowProcW", [ctypes.c_void_p, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], ctypes.c_ssize_t)
        _set_sig(dll, "DefWindowProcW", [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], ctypes.c_ssize_t)
        _set_sig(dll, "ReleaseCapture", [], wt.BOOL)
        _set_sig(dll, "GetDC", [wt.HWND], wt.HDC)
        _set_sig(dll, "ReleaseDC", [wt.HWND, wt.HDC], ctypes.c_int)
        _set_sig(dll, "GetWindowRect", [wt.HWND, ctypes.POINTER(wt.RECT)], wt.BOOL)
        _set_sig(dll, "GetClientRect", [wt.HWND, ctypes.POINTER(wt.RECT)], wt.BOOL)
        _set_sig(dll, "FillRect", [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH], ctypes.c_int)
        _set_sig(dll, "IsZoomed", [wt.HWND], wt.BOOL)
        _set_sig(dll, "IsIconic", [wt.HWND], wt.BOOL)
        _set_sig(dll, "ShowWindow", [wt.HWND, ctypes.c_int], wt.BOOL)
        _set_sig(dll, "RedrawWindow", [wt.HWND, ctypes.c_void_p, wt.HANDLE, wt.UINT], wt.BOOL)
        _set_sig(dll, "GetForegroundWindow", [], ctypes.c_void_p)
        _set_sig(dll, "GetAsyncKeyState", [ctypes.c_int], ctypes.c_short)
        _set_sig(dll, "GetCursorPos", [ctypes.POINTER(wt.POINT)], wt.BOOL)
        _set_sig(dll, "SetForegroundWindow", [ctypes.c_void_p], wt.BOOL)
    elif name == "gdi32":
        _set_sig(dll, "CreateRoundRectRgn", [ctypes.c_int] * 6, wt.HANDLE)
        _set_sig(dll, "CreateSolidBrush", [wt.DWORD], wt.HBRUSH)
        _set_sig(dll, "DeleteObject", [wt.HANDLE], wt.BOOL)
    elif name == "dwmapi":
        _set_sig(
            dll,
            "DwmSetWindowAttribute",
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32],
            ctypes.c_long,
        )
        _set_sig(dll, "DwmExtendFrameIntoClientArea", [ctypes.c_void_p, ctypes.c_void_p], ctypes.c_long)
    elif name == "comctl32":
        _set_sig(dll, "SetWindowSubclass", [wt.HWND, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t], wt.BOOL)
        _set_sig(dll, "DefSubclassProc", [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], ctypes.c_ssize_t)
        _set_sig(dll, "RemoveWindowSubclass", [wt.HWND, ctypes.c_void_p, ctypes.c_size_t], wt.BOOL)
    with suppress(AttributeError, TypeError):
        dll._tpm_win32_configured = True
    return dll


def load_win32_dll(name: str) -> Any:
    """Return a cached WinDLL instance, or the test mock on ctypes.windll."""
    windll = getattr(ctypes, "windll", None)
    loader = getattr(ctypes, "LibraryLoader", None)
    if windll is not None and (loader is None or not isinstance(windll, loader)):
        return _configure_win32_dll(name, getattr(windll, name, None))
    if name in _DLL_CACHE:
        return _DLL_CACHE[name]
    windll_cls = getattr(ctypes, "WinDLL", None)
    if windll_cls is None:
        return None
    try:
        dll = windll_cls(name, use_last_error=True)
    except OSError:
        return None
    _configure_win32_dll(name, dll)
    _DLL_CACHE[name] = dll
    return dll


def native_handle(window: tk.Misc) -> int:
    """Tk exposes the client HWND; DWM needs its outer top-level wrapper."""
    try:
        wid = window.winfo_id()
    except (AttributeError, tk.TclError):
        return 0
    if not isinstance(wid, int) or wid <= 0:
        return 0
    user32 = load_win32_dll("user32")
    if user32 is None:
        return wid
    try:
        return int(user32.GetAncestor(wid, 2) or wid)
    except (AttributeError, OSError, ctypes.ArgumentError, TypeError, ValueError):
        return wid


def dpi_scale(widget: tk.Misc) -> float:
    """Return per-window DPI scale via GetDpiForWindow when available, else Tk scaling."""
    with suppress(AttributeError, OSError, tk.TclError, TypeError, ValueError):
        hwnd = native_handle(widget)
        if hwnd:
            user32 = load_win32_dll("user32")
            get_dpi = getattr(user32, "GetDpiForWindow", None) if user32 is not None else None
            if get_dpi is not None:
                dpi = int(get_dpi(hwnd) or 0)
                if dpi > 0:
                    return max(0.75, dpi / 96.0)
    return max(0.75, float(widget.tk.call("tk", "scaling")) / (96 / 72))


def hide_from_taskbar(window: tk.Toplevel) -> None:
    """Keep a withdrawn borderless overlay out of the Windows taskbar and Alt+Tab."""
    try:
        window.attributes("-toolwindow", True)
    except tk.TclError:
        pass


def work_area_for_hwnd(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return monitor work area for a native HWND without calling into Tcl."""
    if not hwnd:
        return None
    try:
        user = load_win32_dll("user32")
        if user is None:
            return None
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
    try:
        user = _POINT_WORK_AREA_USER if _POINT_WORK_AREA_USER is not None else load_win32_dll("user32")
        if user is None:
            return None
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
