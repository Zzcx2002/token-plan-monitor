"""Shared overlay dismiss-watcher and floating hover-tooltip helpers for Tk popups."""
from __future__ import annotations

import ctypes
import sys
import time
import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from ctypes import wintypes as wt
from typing import Any

from . import motion as motion_tk
from .win32_display import load_win32_dll, work_area_for_point
from .win32_effects import DWMWCP_ROUNDSMALL, apply_window_effects, hide_from_taskbar, is_win11, set_rounded_region

_VK_LBUTTON, _VK_RBUTTON, _VK_MBUTTON = 0x01, 0x02, 0x04
DISMISS_POLL_MS = 25
FOREGROUND_GRACE_SEC = 0.18
_DISMISS_USER: Any = None
_FOCUS_USER: Any = None


def win32_dismiss_api() -> Any:
    """Return cached user32 handle configured for dismiss polling, or None."""
    global _DISMISS_USER
    if sys.platform != "win32":
        return None
    u32 = load_win32_dll("user32")
    if u32 is None or not all(
        hasattr(u32, attr) for attr in ("GetForegroundWindow", "GetAsyncKeyState", "GetCursorPos")
    ):
        return None
    if u32 is not _DISMISS_USER:
        with suppress(AttributeError, TypeError):
            u32.GetForegroundWindow.argtypes, u32.GetForegroundWindow.restype = [], ctypes.c_void_p
            u32.GetAsyncKeyState.argtypes, u32.GetAsyncKeyState.restype = [ctypes.c_int], ctypes.c_short
            u32.GetCursorPos.argtypes, u32.GetCursorPos.restype = [ctypes.POINTER(wt.POINT)], wt.BOOL
        _DISMISS_USER = u32
    return u32


def focus_win32_window(hwnd: int) -> None:
    """Bring a native Win32 window to the foreground on best effort."""
    global _FOCUS_USER
    if sys.platform == "win32" and hwnd:
        with suppress(AttributeError, OSError, TypeError):
            u32 = load_win32_dll("user32")
            if u32 is not None and hasattr(u32, "SetForegroundWindow"):
                if u32 is not _FOCUS_USER:
                    u32.SetForegroundWindow.argtypes, u32.SetForegroundWindow.restype = (
                        [ctypes.c_void_p],
                        wt.BOOL,
                    )
                    _FOCUS_USER = u32
                u32.SetForegroundWindow(ctypes.c_void_p(hwnd))


def buttons_state(u32: Any) -> tuple[tuple[bool, bool], ...]:
    """Return ``(is_down, pressed_since_last_call)`` for left, right, middle mouse buttons."""
    states: list[tuple[bool, bool]] = []
    for vk in (_VK_LBUTTON, _VK_RBUTTON, _VK_MBUTTON):
        raw = int(u32.GetAsyncKeyState(vk))
        states.append((bool(raw & 0x8000), bool(raw & 0x0001)))
    return tuple(states)


class OutsideDismissWatcher:
    """Polls Win32 mouse/foreground state to dismiss borderless popups on outside clicks."""

    def __init__(
        self,
        scheduler: tk.Misc,
        *,
        on_dismiss: Callable[[], None],
        bounds_fn: Callable[[], tuple[int, int, int, int]],
        on_tick: Callable[[], bool] | None = None,
        api_provider: Callable[[], Any] = win32_dismiss_api,
        poll_ms: int = DISMISS_POLL_MS,
        grace_sec: float = FOREGROUND_GRACE_SEC,
    ) -> None:
        self._scheduler = scheduler
        self._on_dismiss = on_dismiss
        self._bounds_fn = bounds_fn
        self._on_tick = on_tick
        self._api_provider = api_provider
        self._poll_ms = poll_ms
        self._grace_sec = grace_sec
        self.opened_at = 0.0
        self._hwnd = 0
        self._enable_win32 = True
        self._prev_buttons: tuple[bool, ...] = (False, False, False)
        self._initial_fg = 0
        self._had_foreground = False
        self._after_id: str | None = None

    def start(self, *, hwnd: int = 0, enable_win32: bool = True) -> None:
        """Start polling for outside clicks and foreground loss."""
        self.stop()
        self.opened_at = time.monotonic()
        self._hwnd = hwnd
        self._enable_win32 = enable_win32
        self._prev_buttons = (False, False, False)
        self._initial_fg = 0
        self._had_foreground = False
        if enable_win32 and (u32 := self._api_provider()) is not None:
            with suppress(AttributeError, OSError, TypeError):
                self._prev_buttons = tuple(down for down, _ in buttons_state(u32))
                self._initial_fg = int(u32.GetForegroundWindow() or 0)
                self._had_foreground = bool(self._hwnd and self._initial_fg == self._hwnd)
        with suppress(tk.TclError):
            self._after_id = self._scheduler.after(self._poll_ms, self.poll)

    def stop(self) -> None:
        """Cancel any pending poll callback."""
        if self._after_id is not None:
            token, self._after_id = self._after_id, None
            with suppress(tk.TclError):
                self._scheduler.after_cancel(token)

    def poll(self) -> None:
        """Run one dismiss-check tick and reschedule if still active."""
        self._after_id = None
        if self._on_tick is not None and not self._on_tick():
            return
        if self._enable_win32:
            u32 = self._api_provider()
            if u32 is None:
                return
            try:
                states = buttons_state(u32)
                pressed_edge = any(
                    (down and not prev) or bit0
                    for (down, bit0), prev in zip(states, self._prev_buttons, strict=True)
                )
                self._prev_buttons = tuple(down for down, _ in states)
                if pressed_edge:
                    pt = wt.POINT()
                    if u32.GetCursorPos(ctypes.byref(pt)):
                        x1, y1, x2, y2 = self._bounds_fn()
                        if not (x1 <= pt.x < x2 and y1 <= pt.y < y2):
                            self._on_dismiss()
                            return
                fg = int(u32.GetForegroundWindow() or 0)
                if self._hwnd and fg == self._hwnd:
                    self._had_foreground = True
                if time.monotonic() - self.opened_at >= self._grace_sec:
                    if (self._had_foreground and fg != self._hwnd) or (
                        not self._had_foreground and fg and fg != self._initial_fg
                    ):
                        self._on_dismiss()
                        return
            except (AttributeError, OSError, TypeError):
                return
        with suppress(tk.TclError):
            self._after_id = self._scheduler.after(self._poll_ms, self.poll)


class HoverTooltip:
    """Reusable borderless hover tooltip clamped to the active monitor work area."""

    def __init__(self, master: tk.Misc) -> None:
        self._master = master
        self.window: tk.Toplevel | None = None
        self.holder: tk.Frame | None = None
        self.labels: list[tk.Label] = []

    def is_visible(self) -> bool:
        """Return True if the tooltip window currently exists."""
        if self.window is None:
            return False
        try:
            return bool(self.window.winfo_exists())
        except tk.TclError:
            return False

    def show(
        self,
        lines: Sequence[str],
        *,
        colors: Mapping[str, str],
        scale: float,
        header_font: Any,
        detail_font: Any | None = None,
        anchor_x: int,
        anchor_y: int,
        holder_padx: int = 0,
        holder_pady: int = 0,
        label_padx: int = 0,
        label_pady: int = 0,
        anchor_mode: str = "pointer",
        anchor_height: int = 0,
        margin: int | None = None,
        offset_x: int | None = None,
        offset_y: int | None = None,
        rounded_radius: int | None = 8,
        fade_ms: int = 90,
        slide_offset_y: int = 0,
        use_effects: bool = True,
    ) -> tk.Toplevel | None:
        """Create or update the tooltip window and clamp it inside the monitor work area."""
        if not lines:
            self.hide()
            return None
        border = colors.get("border_subtle", colors["border"])
        win10_border = 0 if is_win11() else 1
        created = not self.is_visible()
        if created:
            tip = tk.Toplevel(self._master)
            tip.withdraw()
            tip.overrideredirect(True)
            hide_from_taskbar(tip)
            tip.attributes("-topmost", True)
            tip.configure(background=colors["card"])
            holder = tk.Frame(
                tip,
                bg=colors["card"],
                padx=holder_padx,
                pady=holder_pady,
                highlightthickness=win10_border,
                highlightbackground=border,
                highlightcolor=border,
                borderwidth=0,
            )
            holder.pack(fill="both", expand=True)
            self.window = tip
            self.holder = holder
            self.labels = []

        tip = self.window
        holder = self.holder
        if tip is None or holder is None:
            return None
        tip.configure(background=colors["card"])
        holder.configure(bg=colors["card"], highlightthickness=win10_border, highlightbackground=border, highlightcolor=border)
        secondary_font = header_font if detail_font is None else detail_font
        while len(self.labels) < len(lines):
            idx = len(self.labels)
            lbl = tk.Label(
                holder,
                font=header_font if idx == 0 else secondary_font,
                bg=colors["card"],
                fg=colors["text"] if idx == 0 else colors["muted"],
                padx=label_padx,
                pady=label_pady,
                justify="left",
                anchor="w",
                borderwidth=0,
            )
            lbl.pack(anchor="w")
            self.labels.append(lbl)
        for idx, lbl in enumerate(self.labels):
            if idx < len(lines):
                lbl.configure(
                    text=lines[idx],
                    font=header_font if idx == 0 else secondary_font,
                    bg=colors["card"],
                    fg=colors["text"] if idx == 0 else colors["muted"],
                )
                if not lbl.winfo_manager():
                    lbl.pack(anchor="w")
            else:
                lbl.pack_forget()

        tip.update_idletasks()
        tw = max(1, tip.winfo_reqwidth())
        th = max(1, tip.winfo_reqheight())
        (left, top, right, bottom), _ = work_area_for_point(self._master, anchor_x, anchor_y)
        pad = round(8 * scale) if margin is None else margin
        ox = round(12 * scale) if offset_x is None else offset_x
        oy = round(10 * scale) if offset_y is None else offset_y
        if anchor_mode == "widget":
            x = max(left + pad, min(right - tw - pad, anchor_x))
            y = anchor_y + anchor_height + pad
            if y + th + pad > bottom:
                y = max(top + pad, anchor_y - th - pad)
        else:
            x = anchor_x + ox
            if x + tw > right - pad:
                x = max(left + pad, anchor_x - tw - ox)
            x = max(left + pad, min(right - tw - pad, x))
            y = max(top + pad, min(bottom - th - pad, anchor_y - th - oy))

        ix, iy = int(x), int(y)
        reduced = motion_tk.prefers_reduced_motion()
        if created and fade_ms > 0:
            if not reduced:
                with suppress(tk.TclError):
                    tip.attributes("-alpha", 0.0)
            tip.geometry(f"+{ix}+{iy if reduced else iy + slide_offset_y}")
            tip.deiconify()
            if use_effects:
                apply_window_effects(
                    tip,
                    colors["card"],
                    glass=False,
                    corner_preference=DWMWCP_ROUNDSMALL,
                    border_color=border,
                )
            if rounded_radius is not None:
                set_rounded_region(tip, round(rounded_radius * scale), width=tw, height=th)
            if slide_offset_y:
                motion_tk.fade_in_overlay(
                    tip,
                    duration_ms=fade_ms,
                    offset_y=slide_offset_y,
                    target_x=ix,
                    target_y=iy,
                )
            else:
                motion_tk.fade_in_overlay(tip, duration_ms=fade_ms)
        else:
            tip.geometry(f"+{ix}+{iy}")
            tip.deiconify()
            if use_effects:
                apply_window_effects(
                    tip,
                    colors["card"],
                    glass=False,
                    corner_preference=DWMWCP_ROUNDSMALL,
                    border_color=border,
                )
            if rounded_radius is not None:
                set_rounded_region(tip, round(rounded_radius * scale), width=tw, height=th)
        return tip

    def hide(self) -> None:
        """Destroy the tooltip window and clear cached label references."""
        if self.window is not None:
            motion_tk.cancel_window_fade(self.window)
            with suppress(tk.TclError):
                self.window.destroy()
            self.window = None
            self.holder = None
            self.labels.clear()
