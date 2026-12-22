"""Per-Toplevel two-stage live-resize coordinator and global shared 15Hz pulse clock."""
from __future__ import annotations

import time
import tkinter as tk
import weakref
from collections.abc import Callable
from contextlib import suppress
from math import cos, pi
from typing import Any

from .motion_core import is_transitions_suppressed, prefers_reduced_motion
from .win32_effects import freeze_widget_redraw

WM_APP_WAKE, STAGE_B_FALLBACK_MS, PULSE_INTERVAL_MS = 0x8001, 90, 66
_COORDINATORS: weakref.WeakKeyDictionary[tk.Misc, LiveResizeCoordinator] = weakref.WeakKeyDictionary()
_PENDING_STAGE_B: set[LiveResizeCoordinator] = set()


class LiveResizeCoordinator:
    """Tracks Stage-A live resize state per Toplevel and runs one atomic Stage-B settle."""

    def __init__(self, window: tk.Misc) -> None:
        self.window, self.freeze_target = window, None
        self._in_live_resize = self._win32_active = self._destroyed = False
        self._fallback_after: str | None = None
        self._stage_b: dict[Any, tuple[Callable[[], None], bool]] = {}
        self._exit_hooks: list[Callable[[], None]] = []
        self._last_cfg_ts, self._last_cfg_size = 0.0, (0, 0)
        with suppress(AttributeError, tk.TclError):
            window._resize_coordinator = self  # type: ignore[attr-defined]
            window.bind("<Destroy>", self._on_destroy, add=True)
            window.bind("<ButtonRelease-1>", self._on_release, add=True)
            window.bind("<Unmap>", self._on_unmap, add=True)

    @property
    def in_live_resize(self) -> bool:
        return self._in_live_resize and not self._destroyed
    def add_exit_hook(self, cb: Callable[[], None]) -> None:
        if cb not in self._exit_hooks:
            self._exit_hooks.append(cb)
    def register_stage_b(self, key: Any, callback: Callable[[], None], *, persistent: bool = True) -> None:
        if not self._destroyed:
            self._stage_b[key] = (callback, persistent)
    def schedule_stage_b(self, key: Any, callback: Callable[[], None]) -> None:
        self.register_stage_b(key, callback, persistent=False)

    def _set_fallback(self, delay_ms: int | None) -> None:
        if self._fallback_after is not None:
            with suppress(tk.TclError, AttributeError):
                self.window.after_cancel(self._fallback_after)
        self._fallback_after = None
        if delay_ms is not None and not self._destroyed:
            with suppress(tk.TclError, AttributeError):
                self._fallback_after = self.window.after(max(16, int(delay_ms)), self._on_release)

    def _on_release(self, _event: Any = None) -> None:
        self._fallback_after = None
        if self in _PENDING_STAGE_B or (self._in_live_resize and not self._win32_active):
            self.end_resize()
    def _on_unmap(self, event: Any = None) -> None:
        if event is None or getattr(event, "widget", None) in (None, self.window):
            self.end_resize()

    def set_win32_resize(self, active: bool) -> None:
        """Pure-Python WM_ENTERSIZEMOVE/WM_EXITSIZEMOVE transition (zero _tkinter calls)."""
        if not self._destroyed:
            self._in_live_resize = self._win32_active = active
            (_PENDING_STAGE_B.discard if active else _PENDING_STAGE_B.add)(self)

    def begin_resize(self, *, from_win32: bool = False, fallback_ms: int | None = None) -> None:
        if self._destroyed:
            return
        was_active, self._in_live_resize = self._in_live_resize, True
        self._win32_active = self._win32_active or from_win32
        _PENDING_STAGE_B.discard(self)
        self._set_fallback(None if self._win32_active else (STAGE_B_FALLBACK_MS if fallback_ms is None else fallback_ms))
        if not was_active:
            _SHARED_PULSE_CLOCK.pause_if_needed()

    def note_configure(self, width: int, height: int) -> bool:
        if self._destroyed or min(width, height) <= 1:
            return self.in_live_resize
        if self in _PENDING_STAGE_B:
            self.end_resize()
        now, size = time.monotonic(), (int(width), int(height))
        if self._in_live_resize and not self._win32_active:
            self._set_fallback(STAGE_B_FALLBACK_MS)
        elif not self._in_live_resize and self._last_cfg_size not in ((0, 0), size) and (now - self._last_cfg_ts) <= 0.08:
            self.begin_resize(from_win32=False, fallback_ms=STAGE_B_FALLBACK_MS)
        self._last_cfg_ts, self._last_cfg_size = now, size
        return self._in_live_resize

    def end_resize(self) -> None:
        self._set_fallback(None)
        was_pending = self in _PENDING_STAGE_B
        _PENDING_STAGE_B.discard(self)
        was_active, self._in_live_resize, self._win32_active = self._in_live_resize, False, False
        if self._destroyed or (not was_active and not was_pending and not any(not p for _, p in self._stage_b.values())):
            return
        callbacks = [cb for cb, _ in self._stage_b.values()]
        self._stage_b = {k: v for k, v in self._stage_b.items() if v[1]}
        cand = getattr(self.window, "_view_stack", None)
        with freeze_widget_redraw(self.freeze_target or (cand if isinstance(cand, tk.Misc) else None)):
            for cb in callbacks:
                with suppress(tk.TclError):
                    cb()
        for hook in list(self._exit_hooks):
            with suppress(Exception):
                hook()
        _SHARED_PULSE_CLOCK.wake()

    def _on_destroy(self, event: Any = None) -> None:
        if event is not None and getattr(event, "widget", None) not in (None, self.window):
            return
        self._destroyed, self._in_live_resize, self._win32_active, self.freeze_target = True, False, False, None
        _PENDING_STAGE_B.discard(self)
        self._set_fallback(None)
        self._stage_b, self._exit_hooks = {}, []
        _COORDINATORS.pop(self.window, None)
        with suppress(AttributeError):
            delattr(self.window, "_resize_coordinator")


def drain_pending_stage_b() -> int:
    pending = list(_PENDING_STAGE_B)
    for coord in pending:
        coord.end_resize()
    return len(pending)
def get_resize_coordinator(widget: tk.Misc | None, *, create: bool = True) -> LiveResizeCoordinator | None:
    if isinstance(widget, tk.Misc):
        with suppress(tk.TclError, AttributeError):
            top = widget.winfo_toplevel()
            if (coord := _COORDINATORS.get(top)) is not None and not coord._destroyed:
                return coord
            if create and top.winfo_exists():
                _COORDINATORS[top] = coord = LiveResizeCoordinator(top)
                return coord
    return None
def is_live_resizing(widget: tk.Misc | None) -> bool:
    return bool((coord := get_resize_coordinator(widget, create=False)) is not None and coord.in_live_resize)
def any_live_resizing() -> bool:
    return any(coord.in_live_resize for coord in list(_COORDINATORS.values()))


class SharedPulseClock:
    """Single global 66ms/15Hz pulse clock; auto-stops when idle, hidden, or resizing."""

    def __init__(self) -> None:
        self._subs: dict[int, list[Any]] = {}
        self._after_id: str | None = None
        self._host: tk.Misc | None = None
        self._bound_tops: weakref.WeakSet[tk.Misc] = weakref.WeakSet()

    @property
    def is_running(self) -> bool:
        return self._after_id is not None
    @property
    def subscriber_count(self) -> int:
        return len(self._subs)
    def _cancel(self) -> None:
        if self._after_id is not None and self._host is not None:
            with suppress(tk.TclError, AttributeError):
                self._host.after_cancel(self._after_id)
        self._after_id = self._host = None
    def wake(self) -> None:
        if self._subs and not self.is_running:
            self._tick()
    def stop(self) -> None:
        self._subs.clear()
        self._cancel()
    def unsubscribe(self, key: int) -> None:
        self._subs.pop(key, None)
        if not self._subs:
            self._cancel()

    def subscribe(self, key: int, widget: tk.Misc, on_phase: Callable[[float], None], period_ms: int) -> None:
        self._subs[key] = [widget, on_phase, max(200, int(period_ms)), time.perf_counter(), None]
        with suppress(tk.TclError, AttributeError):
            if (top := widget.winfo_toplevel()) not in self._bound_tops:
                self._bound_tops.add(top)
                top.bind("<Map>", lambda _e: self.wake(), add=True)
        if not self.is_running:
            self._tick()
    def pause_if_needed(self) -> None:
        if self.is_running:
            for s in list(self._subs.values()):
                with suppress(tk.TclError):
                    if s[0].winfo_exists() and s[0].winfo_viewable() and not is_live_resizing(s[0]):
                        return
            self._cancel()
    def _tick(self) -> None:
        self._after_id = self._host = None
        reduced, suppressed, now, host = prefers_reduced_motion(), is_transitions_suppressed(), time.perf_counter(), None
        for key, sub in list(self._subs.items()):
            w, on_phase, period_ms, started_at, last_phase = sub
            try:
                viewable = bool(w.winfo_exists() and w.winfo_viewable())
            except tk.TclError:
                self._subs.pop(key, None)
                continue
            resizing = is_live_resizing(w)
            if viewable and not resizing and not reduced:
                sub[4] = 0.5 * (1.0 - cos(2.0 * pi * ((((now - started_at) * 1000.0) % period_ms) / period_ms)))
                on_phase(sub[4])
                host = host or w.winfo_toplevel()
            else:
                if not resizing and last_phase != 0.0:
                    sub[4] = 0.0
                    on_phase(0.0)
                if viewable and suppressed and not resizing and host is None:
                    host = w.winfo_toplevel()
        if host is not None and self._subs:
            with suppress(tk.TclError):
                if host.winfo_exists():
                    self._host, self._after_id = host, host.after(PULSE_INTERVAL_MS, self._tick)

_SHARED_PULSE_CLOCK = SharedPulseClock()
def shared_pulse_clock() -> SharedPulseClock:
    return _SHARED_PULSE_CLOCK
