"""Core timing, reduced-motion detection, easing curves, and ValueAnimator."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import time
import tkinter as tk
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from math import cos, pi

# Routine UI durations in milliseconds (aligned with macos/motion.py).
DUR_TOOLTIP = 95
DUR_HOVER = 100
DUR_FAST = 120
DUR_HOVER_EXIT = 140
DUR_EXIT = 140
DUR_PRESS = 140
DUR_STANDARD = 180
DUR_MOVE = 220
DUR_DATA = 260
DUR_PULSE = 1100

_FRAME_MS = 16
_SPI_GETCLIENTAREAANIMATION = 0x1042

_REDUCED_MOTION_OVERRIDE: bool | None = None
_REDUCED_MOTION_CACHE: tuple[float, bool] | None = None
_REDUCED_MOTION_TTL_SEC = 3.0
_SUPPRESS_DEPTH = 0
_USER32: ctypes.WinDLL | None = None


def _user32_dll() -> ctypes.WinDLL:
    global _USER32
    if _USER32 is None:
        dll = ctypes.WinDLL("user32", use_last_error=True)
        dll.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.DWORD]
        dll.SystemParametersInfoW.restype = wt.BOOL
        _USER32 = dll
    return _USER32


def set_reduced_motion_override(value: bool | None) -> None:
    """Test hook to force reduced motion on/off without mutating OS settings."""
    global _REDUCED_MOTION_OVERRIDE
    _REDUCED_MOTION_OVERRIDE = value


@contextmanager
def suppress_transitions() -> Iterator[None]:
    """Suppress animations temporarily (e.g., during a theme switch)."""
    global _SUPPRESS_DEPTH
    _SUPPRESS_DEPTH += 1
    try:
        yield
    finally:
        _SUPPRESS_DEPTH = max(0, _SUPPRESS_DEPTH - 1)


def invalidate_reduced_motion_cache() -> None:
    """Clear the cached OS reduced-motion query so the next check re-reads Windows settings."""
    global _REDUCED_MOTION_CACHE
    _REDUCED_MOTION_CACHE = None


def _os_or_override_reduced_motion() -> bool:
    """Check OS reduced-motion setting or test override (excluding transient suppress_transitions)."""
    global _REDUCED_MOTION_CACHE
    if _REDUCED_MOTION_OVERRIDE is not None:
        return _REDUCED_MOTION_OVERRIDE
    if sys.platform != "win32":
        return False
    now = time.monotonic()
    cached = _REDUCED_MOTION_CACHE
    if cached is not None and (now - cached[0]) < _REDUCED_MOTION_TTL_SEC:
        return cached[1]
    result = False
    try:
        enabled = ctypes.c_int(1)
        ok = _user32_dll().SystemParametersInfoW(
            _SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0
        )
        if ok:
            result = not bool(enabled.value)
    except (AttributeError, OSError, ctypes.ArgumentError):
        result = False
    _REDUCED_MOTION_CACHE = (now, result)
    return result


def prefers_reduced_motion() -> bool:
    """Return True when animations should degrade to immediate state changes."""
    if _SUPPRESS_DEPTH > 0:
        return True
    return _os_or_override_reduced_motion()


def is_transitions_suppressed() -> bool:
    """Return True only when inside a ``suppress_transitions()`` block."""
    return _SUPPRESS_DEPTH > 0


def cubic_bezier(x1: float, y1: float, x2: float, y2: float) -> Callable[[float], float]:
    """Return an easing function ``f(t) -> y`` for normalized ``t`` in ``[0, 1]``."""
    cx = 3.0 * x1
    bx = 3.0 * (x2 - x1) - cx
    ax = 1.0 - cx - bx

    cy = 3.0 * y1
    by = 3.0 * (y2 - y1) - cy
    ay = 1.0 - cy - by

    def sample_x(u: float) -> float:
        return ((ax * u + bx) * u + cx) * u

    def sample_dx(u: float) -> float:
        return (3.0 * ax * u + 2.0 * bx) * u + cx

    def sample_y(u: float) -> float:
        return ((ay * u + by) * u + cy) * u

    def ease(t: float) -> float:
        if t <= 0.0:
            return 0.0
        if t >= 1.0:
            return 1.0
        u = t
        for _ in range(5):
            err = sample_x(u) - t
            if abs(err) < 1e-6:
                return sample_y(u)
            dx = sample_dx(u)
            if abs(dx) < 1e-6:
                break
            u -= err / dx
        lo, hi = 0.0, 1.0
        u = t
        for _ in range(12):
            x = sample_x(u)
            if abs(x - t) < 1e-6:
                break
            if x < t:
                lo = u
            else:
                hi = u
            u = 0.5 * (lo + hi)
        return sample_y(u)

    return ease


ease_enter = cubic_bezier(0.22, 1.0, 0.36, 1.0)
ease_exit = cubic_bezier(0.32, 0.72, 0.0, 1.0)
ease_move = cubic_bezier(0.25, 1.0, 0.5, 1.0)
ease_press = cubic_bezier(0.25, 0.46, 0.45, 0.94)
ease_snap = cubic_bezier(0.18, 1.04, 0.32, 1.0)


def ease_in_out(t: float) -> float:
    """Smooth sinusoidal ease-in-out in ``[0, 1]``."""
    clamped = max(0.0, min(1.0, t))
    return 0.5 * (1.0 - cos(pi * clamped))


class ValueAnimator:
    """Interruptible scalar animator bound to a Tk widget's lifecycle."""

    def __init__(
        self,
        widget: tk.Misc,
        on_frame: Callable[[float], None],
        *,
        duration_ms: int = DUR_STANDARD,
        easing: Callable[[float], float] = ease_enter,
        initial: float = 0.0,
    ) -> None:
        self.widget: tk.Misc | None = widget
        self.on_frame: Callable[[float], None] | None = on_frame
        self.duration_ms = max(0, int(duration_ms))
        self.easing = easing
        self.current = float(initial)
        self.target = float(initial)
        self._start = self.current
        self._started_at = 0.0
        self._after_id: str | None = None
        self._in_frame = False
        self._run_token = 0
        self._destroyed = False
        self._bound = False
        try:
            widget.bind("<Destroy>", self._on_destroy, add=True)
            self._bound = True
        except tk.TclError:
            pass

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self.widget:
            self._destroyed = True
            self.stop()
            self.widget = None
            self.on_frame = None

    @property
    def is_running(self) -> bool:
        return self._after_id is not None or self._in_frame

    def stop(self) -> None:
        self._run_token += 1
        self._in_frame = False
        if self._after_id is not None:
            if self.widget is not None:
                try:
                    self.widget.after_cancel(self._after_id)
                except tk.TclError:
                    pass
            self._after_id = None

    def snap(self, value: float) -> None:
        """Immediately set current and target to ``value`` without animating."""
        self.stop()
        val = float(value)
        self.current = val
        self.target = val
        self._start = val
        if not self._destroyed and self.on_frame is not None:
            self.on_frame(val)

    def animate_to(self, target: float, *, duration_ms: int | None = None) -> None:
        """Animate from the current rendered value to ``target``."""
        val = float(target)
        dur = self.duration_ms if duration_ms is None else max(0, int(duration_ms))
        if (
            self._destroyed
            or self.widget is None
            or self.on_frame is None
            or dur <= 0
            or prefers_reduced_motion()
            or abs(val - self.current) < 1e-6
        ):
            self.snap(val)
            return
        try:
            if not self.widget.winfo_exists():
                return
        except tk.TclError:
            return
        if self.is_running and abs(val - self.target) < 1e-6:
            return
        self.stop()
        self._start = self.current
        self.target = val
        self._started_at = time.perf_counter()
        self._tick(dur, _first=True)

    def _tick(self, dur_ms: int, *, _first: bool = False) -> None:
        if self._destroyed or self.widget is None or self.on_frame is None:
            self._after_id = None
            return
        try:
            if not self.widget.winfo_exists():
                self._after_id = None
                return
            if not _first and not self.widget.winfo_viewable():
                self.snap(self.target)
                return
        except tk.TclError:
            self._after_id = None
            return
        elapsed_ms = (time.perf_counter() - self._started_at) * 1000.0
        progress = min(1.0, max(0.0, elapsed_ms / max(1, dur_ms)))
        eased = self.easing(progress)
        if progress >= 1.0:
            self.current = self.target
            self._after_id = None
            self.on_frame(self.current)
            return
        self.current = self._start + (self.target - self._start) * eased
        self._after_id = None
        token = self._run_token
        self._in_frame = True
        try:
            self.on_frame(self.current)
        finally:
            self._in_frame = False
        if self._destroyed or self.widget is None or self.on_frame is None or self._run_token != token:
            return
        try:
            if not self.widget.winfo_exists():
                return
            self._after_id = self.widget.after(_FRAME_MS, lambda: self._tick(dur_ms))
        except tk.TclError:
            self._after_id = None
