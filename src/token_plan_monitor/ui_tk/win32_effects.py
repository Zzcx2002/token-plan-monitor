"""Windows DWM window effects, toolwindow preservation, and redraw-freeze helpers."""
from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from contextlib import contextmanager, suppress
from dataclasses import dataclass

try:
    import winreg
except ModuleNotFoundError:
    winreg = None
from collections.abc import Iterator
from typing import Any

from .win32_display import dpi_scale, load_win32_dll, native_handle
from .win32_display import hide_from_taskbar as hide_from_taskbar

DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2
DWMWCP_ROUNDSMALL = 3
DWMNCRP_ENABLED = 2
_DWMWA_NCRENDERING_POLICY = 2
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_BORDER_COLOR = 34
_LIGHT_DWM_BORDER = "#D8DCE3"
_DARK_DWM_BORDER = "#313540"
_WS_EX_LAYERED = 0x00080000


class _MARGINS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int) for name in ("left", "right", "top", "bottom")]


def _win_build_number() -> int:
    if sys.platform != "win32":
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except (AttributeError, OSError):
        return 0


def is_win11() -> bool:
    """Return True on Windows 11 (build >= 22000) where native DWM rounding is available."""
    return _win_build_number() >= 22000


def _colorref_from_hex(color: str) -> int | None:
    if not isinstance(color, str) or not color.startswith("#") or len(color) != 7:
        return None
    try:
        red, green, blue = bytes.fromhex(color[1:])
    except ValueError:
        return None
    return (blue << 16) | (green << 8) | red


def _is_dark_hex(color: str) -> bool:
    if not isinstance(color, str) or not color.startswith("#") or len(color) != 7:
        return False
    try:
        return sum(bytes.fromhex(color[1:])) < 384
    except ValueError:
        return False


def clear_layered_style(window: tk.Misc) -> bool:
    """Strip WS_EX_LAYERED after a fade-in finishes so DWM composites natively."""
    if sys.platform != "win32":
        return False
    try:
        hwnd = native_handle(window)
        if not hwnd:
            return False
        user32 = load_win32_dll("user32")
        if user32 is None:
            return False
        get_long = getattr(user32, "GetWindowLongPtrW", None)
        set_long = getattr(user32, "SetWindowLongPtrW", None)
        if get_long is None or set_long is None:
            return False
        exstyle = int(get_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE))
        if not (exstyle & _WS_EX_LAYERED):
            return False
        set_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE, exstyle & ~_WS_EX_LAYERED)
        with suppress(AttributeError, OSError):
            user32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, 0x0037)
        return True
    except (AttributeError, OSError, tk.TclError, TypeError, ValueError):
        return False


def set_rounded_region(
    window: tk.Toplevel,
    radius: int,
    *,
    width: int | None = None,
    height: int | None = None,
    redraw: bool = True,
) -> None:
    """No-op compatibility entry point: Win11 uses native DWM rounding; Win10 uses square 1px borders.

    Never mixes SetWindowRgn with DWMWCP_ROUND and never applies jagged 1-bit CreateRoundRectRgn.
    """
    _ = redraw
    try:
        w = int(window.winfo_width() if width is None else width)
        h = int(window.winfo_height() if height is None else height)
        if w <= 1 or h <= 1:
            return
        hwnd_val = native_handle(window)
        window._rounded_region_key = (hwnd_val, w, h, int(radius))
    except (AttributeError, OSError, tk.TclError):
        return


def enable_rounded_corners(
    window: tk.Toplevel | tk.Tk,
    *,
    corner_preference: int = DWMWCP_ROUND,
) -> bool:
    """Request native Windows 11 rounded corners; Windows 10 falls back cleanly."""
    if not is_win11():
        return False
    try:
        window.update_idletasks()
        dwmapi = load_win32_dll("dwmapi")
        if dwmapi is None:
            return False
        function: Any = dwmapi.DwmSetWindowAttribute
        preference = ctypes.c_uint32(int(corner_preference))
        hwnd = ctypes.c_void_p(native_handle(window))
        return function(
            hwnd,
            _DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(preference),
            ctypes.sizeof(preference),
        ) == 0
    except (AttributeError, OSError, tk.TclError):
        return False


@dataclass(frozen=True)
class WindowEffects:
    rounded: bool = False
    glass: bool = False
    shadow: bool = False


_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000


def _preserve_toolwindow_style(window: tk.Toplevel, hwnd_val: int) -> None:
    """Restore WS_EX_TOOLWINDOW if Tk attribute changes stripped it from an overlay."""
    override = getattr(window, "overrideredirect", None)
    if not callable(override):
        return
    try:
        if not override():
            return
        hwnd = hwnd_val or native_handle(window)
        if not hwnd:
            return
        user32 = load_win32_dll("user32")
        if user32 is None:
            return
        get_long, set_long = user32.GetWindowLongPtrW, user32.SetWindowLongPtrW
        exstyle = get_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE)
        desired = (exstyle | _WS_EX_TOOLWINDOW) & ~_WS_EX_APPWINDOW
        if desired != exstyle:
            set_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE, desired)
            try:
                user32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, 0x0037)
            except (AttributeError, OSError):
                pass
    except (AttributeError, OSError, tk.TclError):
        return

_TRANSPARENCY_CACHE: tuple[float, bool] | None = None
_TRANSPARENCY_TTL_SEC = 3.0


def invalidate_transparency_cache() -> None:
    """Clear the cached Windows transparency registry state."""
    global _TRANSPARENCY_CACHE
    _TRANSPARENCY_CACHE = None


def transparency_enabled() -> bool:
    global _TRANSPARENCY_CACHE
    if winreg is None:
        return False
    import time
    now = time.monotonic()
    cached = _TRANSPARENCY_CACHE
    if cached is not None and (now - cached[0]) < _TRANSPARENCY_TTL_SEC:
        return cached[1]
    result = False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            result = bool(winreg.QueryValueEx(key, "EnableTransparency")[0])
    except OSError:
        result = False
    _TRANSPARENCY_CACHE = (now, result)
    return result


def apply_window_effects(
    window: tk.Toplevel,
    surface: str,
    *,
    glass: bool = False,
    corner_preference: int | None = None,
    border_color: str | None = None,
) -> WindowEffects:
    """Apply native Windows 11 DWM rounding, shadow, and theme-matched 1px border.

    Legacy acrylic composition is retired: ``glass`` is accepted for backward
    compatibility but always resolves to opaque native composition (``glass=False``).
    On Windows 10, DWM rounding/border attributes are skipped cleanly.
    """
    _ = glass
    pref = int(
        corner_preference
        if corner_preference is not None
        else getattr(window, "_dwm_corner_preference", DWMWCP_ROUND)
    )
    is_dark = _is_dark_hex(surface)
    resolved_border = (
        border_color
        or getattr(window, "_dwm_border_color", None)
        or (_DARK_DWM_BORDER if is_dark else _LIGHT_DWM_BORDER)
    )
    if border_color is None and getattr(window, "_dwm_border_color", None) is not None:
        resolved_border = _DARK_DWM_BORDER if is_dark else _LIGHT_DWM_BORDER
    window._material_surface = surface
    window._material_glass = False
    window._dwm_corner_preference = pref
    window._dwm_border_color = resolved_border
    win11 = is_win11()
    try:
        hwnd_val = native_handle(window)
    except (AttributeError, OSError, tk.TclError):
        hwnd_val = 0
    key = (hwnd_val, surface, pref, resolved_border, win11)
    if hwnd_val and getattr(window, "_applied_effects_key", None) == key and hasattr(window, "_window_effects"):
        _preserve_toolwindow_style(window, hwnd_val)
        return window._window_effects
    rounded = enable_rounded_corners(window, corner_preference=pref)
    try:
        hwnd_val = native_handle(window)
    except (AttributeError, OSError, tk.TclError):
        hwnd_val = 0
    key = (hwnd_val, surface, pref, resolved_border, win11)
    try:
        shadow = False
        try:
            window.attributes("-transparentcolor", "")
        except tk.TclError:
            result = WindowEffects(rounded, False, False)
            if hwnd_val:
                window._applied_effects_key = key
                window._window_effects = result
            return result
        try:
            hwnd = ctypes.c_void_p(hwnd_val)
            dwm = load_win32_dll("dwmapi")
            user32 = load_win32_dll("user32")
            if dwm is None or user32 is None:
                result = WindowEffects(rounded, False, shadow)
                if hwnd_val:
                    window._applied_effects_key = key
                    window._window_effects = result
                return result
            dark = ctypes.c_uint32(int(is_dark))
            dwm.DwmSetWindowAttribute(hwnd, _DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark), ctypes.sizeof(dark))
            with suppress(AttributeError, OSError):
                get_style, set_style = user32.GetClassLongPtrW, user32.SetClassLongPtrW
                set_style(hwnd, -26, get_style(hwnd, -26) & ~0x00020000)
            if win11:
                border_ref = _colorref_from_hex(resolved_border)
                if border_ref is not None:
                    border_val = ctypes.c_uint32(border_ref)
                    dwm.DwmSetWindowAttribute(
                        hwnd, _DWMWA_BORDER_COLOR, ctypes.byref(border_val), ctypes.sizeof(border_val)
                    )
                policy = ctypes.c_int(DWMNCRP_ENABLED)
                dwm.DwmSetWindowAttribute(
                    hwnd, _DWMWA_NCRENDERING_POLICY, ctypes.byref(policy), ctypes.sizeof(policy)
                )
                ext_rc = dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(_MARGINS(0, 0, 1, 0)))
                shadow = ext_rc == 0
        except (AttributeError, OSError, tk.TclError):
            pass
        result = WindowEffects(rounded, False, shadow)
        if hwnd_val:
            window._applied_effects_key = key
            window._window_effects = result
        return result
    finally:
        _preserve_toolwindow_style(window, hwnd_val)


def install_window_effects(
    window: tk.Toplevel,
    surface: str,
    radius: int | None = None,
    *,
    glass: bool = False,
    corner_preference: int | None = None,
    border_color: str | None = None,
) -> None:
    """Reapply native DWM effects after Tk maps or rebuilds the outer HWND."""
    _ = glass
    pending: str | None = None
    window._material_surface = surface
    window._material_glass = False
    if corner_preference is not None:
        window._dwm_corner_preference = int(corner_preference)
    if border_color is not None:
        window._dwm_border_color = border_color

    def apply() -> None:
        nonlocal pending
        pending = None
        try:
            if not window.winfo_exists() or not window.winfo_viewable():
                return
        except tk.TclError:
            return
        cur_surface = getattr(window, "_material_surface", surface)
        cur_pref = getattr(window, "_dwm_corner_preference", corner_preference)
        cur_border = getattr(window, "_dwm_border_color", border_color)
        window._window_effects = apply_window_effects(
            window,
            cur_surface,
            glass=False,
            corner_preference=cur_pref,
            border_color=cur_border,
        )
        if not is_win11():
            target_radius = getattr(window, "_rounded_radius", radius)
            if target_radius is not None:
                window._rounded_region_key = None
                set_rounded_region(window, target_radius)

    def mapped(event: tk.Event) -> None:
        nonlocal pending
        if event.widget != window or pending is not None:
            return
        try:
            hwnd_val = native_handle(window)
        except (AttributeError, OSError, tk.TclError):
            hwnd_val = 0
        cur_surface = getattr(window, "_material_surface", surface)
        cur_pref = int(getattr(window, "_dwm_corner_preference", corner_preference or DWMWCP_ROUND))
        cur_border = getattr(window, "_dwm_border_color", border_color) or (_DARK_DWM_BORDER if _is_dark_hex(cur_surface) else _LIGHT_DWM_BORDER)
        expected_key = (hwnd_val, cur_surface, cur_pref, cur_border, is_win11())
        if hwnd_val and getattr(window, "_applied_effects_key", None) == expected_key:
            return
        pending = window.after_idle(apply)

    def destroyed(event: tk.Event) -> None:
        nonlocal pending
        if event.widget == window and pending is not None:
            try:
                window.after_cancel(pending)
            except tk.TclError:
                pass
            pending = None

    window.bind("<Map>", mapped, add=True)
    window.bind("<Destroy>", destroyed, add=True)


@contextmanager
def freeze_widget_redraw(widget: tk.Misc | None) -> Iterator[None]:
    """Suppress Win32 repaints on a mapped child container during atomic layout swaps."""
    if sys.platform != "win32" or widget is None:
        yield
        return
    try:
        if widget.winfo_toplevel() is widget:
            yield
            return
        if not widget.winfo_exists() or not widget.winfo_viewable():
            yield
            return
        hwnd = int(widget.winfo_id())
    except (AttributeError, OSError, ValueError, tk.TclError):
        yield
        return
    if not hwnd:
        yield
        return
    user = load_win32_dll("user32")
    if user is None:
        yield
        return
    depth = getattr(widget, "_redraw_freeze_depth", 0)
    widget._redraw_freeze_depth = depth + 1
    if depth == 0:
        try:
            user.SendMessageW(hwnd, 0x000B, 0, 0)  # WM_SETREDRAW(FALSE)
        except (AttributeError, OSError):
            pass
    try:
        yield
    finally:
        remaining = max(0, getattr(widget, "_redraw_freeze_depth", 1) - 1)
        widget._redraw_freeze_depth = remaining
        if remaining == 0:
            try:
                exists = widget.winfo_exists()
            except tk.TclError:
                exists = False
            if exists:
                try:
                    user.SendMessageW(hwnd, 0x000B, 1, 0)  # WM_SETREDRAW(TRUE)
                    # RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN (avoid synchronous RDW_UPDATENOW)
                    user.RedrawWindow(hwnd, None, None, 0x0001 | 0x0004 | 0x0080)
                except (AttributeError, OSError):
                    pass


def flush_view_layout(root_widget: tk.Misc | None) -> None:
    """Synchronously flush pending label wraps and RoundedPanel images before thaw."""
    if root_widget is None:
        return
    try:
        if not root_widget.winfo_exists():
            return
    except tk.TclError:
        return

    def visit_wrap(node: tk.Misc) -> None:
        flush_wrap = getattr(node, "flush_wrap", None)
        if callable(flush_wrap):
            flush_wrap()
        for child in node.winfo_children():
            if child.winfo_manager():
                visit_wrap(child)

    def visit_panels(node: tk.Misc) -> None:
        flush_redraw = getattr(node, "flush_redraw", None)
        if callable(flush_redraw):
            flush_redraw()
        for child in node.winfo_children():
            if child.winfo_manager():
                visit_panels(child)

    visit_wrap(root_widget)
    try:
        root_widget.update_idletasks()
    except tk.TclError:
        return
    visit_panels(root_widget)


def sync_rounded_region_deferred(
    owner: Any,
    width: int,
    height: int,
    *,
    radius: int | None = None,
    redraw: bool = True,
    defer: bool = True,
    set_region_fn: Any = None,
) -> None:
    """Apply rounded region now and re-apply once idle if the window remains visible."""
    if getattr(owner, "_closed", False) or min(width, height) <= 1:
        return
    apply_fn = set_region_fn or set_rounded_region
    if not getattr(owner, "visible", True):
        owner._cancel_after("_region_after")
        owner.window._rounded_region_key = None
        return
    win = owner.window
    scale = dpi_scale(win) if hasattr(win, "tk") else float(getattr(owner, "_scale", 1.0))
    rad = round(16 * scale) if radius is None else radius
    win._rounded_radius = rad
    apply_fn(win, rad, width=width, height=height, redraw=redraw)
    owner._cancel_after("_region_after")
    settled = False
    try:
        viewable = getattr(win, "winfo_viewable", None)
        ww, wh = getattr(win, "winfo_width", None), getattr(win, "winfo_height", None)
        if callable(viewable) and viewable() and callable(ww) and callable(wh):
            settled = (ww(), wh()) == (width, height)
    except tk.TclError:
        settled = False
    root = getattr(owner, "root", None)
    if defer and not settled and callable(getattr(root, "after_idle", None)):
        def _reapply() -> None:
            owner._region_after = None
            if getattr(owner, "_closed", False) or not getattr(owner, "visible", True):
                return
            try:
                exists = getattr(win, "winfo_exists", None)
                if callable(exists) and not exists():
                    return
                viewable = getattr(win, "winfo_viewable", None)
                if callable(viewable) and not viewable():
                    return
                winfo_w = getattr(win, "winfo_width", None)
                winfo_h = getattr(win, "winfo_height", None)
                cur_w = winfo_w() if callable(winfo_w) else 0
                cur_h = winfo_h() if callable(winfo_h) else 0
                w = cur_w if cur_w > 1 else width
                h = cur_h if cur_h > 1 else height
                cur_scale = dpi_scale(win) if hasattr(win, "tk") else float(getattr(owner, "_scale", 1.0))
                cur_rad = round(16 * cur_scale) if radius is None else radius
                win._rounded_region_key = None
                apply_fn(win, cur_rad, width=w, height=h, redraw=True)
            except tk.TclError:
                return

        owner._region_after = root.after_idle(_reapply)
