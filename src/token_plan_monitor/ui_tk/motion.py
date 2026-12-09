"""Lightweight Windows Tk motion primitives aligned with macOS/motion.py.

Model-state-first contract: callers commit or can always read the true target
value immediately. When ``prefers_reduced_motion()`` is True or transitions are
suppressed (e.g., during theme switching), animations complete in one frame.
"""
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
_PULSE_FRAME_MS = 33
_PULSE_HIDDEN_POLL_MS = 500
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
        return self._after_id is not None

    def stop(self) -> None:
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
        self.stop()
        self._start = self.current
        self.target = val
        self._started_at = time.perf_counter()
        self._tick(dur)

    def _tick(self, dur_ms: int) -> None:
        if self._destroyed or self.widget is None or self.on_frame is None:
            self._after_id = None
            return
        try:
            if not self.widget.winfo_exists():
                self._after_id = None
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
        try:
            self._after_id = self.widget.after(_FRAME_MS, lambda: self._tick(dur_ms))
        except tk.TclError:
            self._after_id = None
        self.on_frame(self.current)


class PulseDriver:
    """Gentle periodic phase driver ``[0, 1]`` that pauses when hidden."""

    def __init__(
        self,
        widget: tk.Misc,
        on_phase: Callable[[float], None],
        *,
        period_ms: int = DUR_PULSE,
    ) -> None:
        self.widget: tk.Misc | None = widget
        self.on_phase: Callable[[float], None] | None = on_phase
        self.period_ms = max(200, int(period_ms))
        self.active = False
        self._after_id: str | None = None
        self._started_at = 0.0
        self._destroyed = False
        self._last_emitted_phase: float | None = None
        try:
            widget.bind("<Destroy>", self._on_destroy, add=True)
        except tk.TclError:
            pass

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self.widget:
            self._destroyed = True
            self.set_active(False)
            self.widget = None
            self.on_phase = None

    def set_active(self, active: bool) -> None:
        want = bool(active) and not self._destroyed and self.widget is not None and not _os_or_override_reduced_motion()
        if want == self.active:
            return
        self.active = want
        if self._after_id is not None:
            if self.widget is not None:
                try:
                    self.widget.after_cancel(self._after_id)
                except tk.TclError:
                    pass
            self._after_id = None
        if not want:
            if not self._destroyed and self.on_phase is not None and self._last_emitted_phase != 0.0:
                self._last_emitted_phase = 0.0
                self.on_phase(0.0)
            return
        self._last_emitted_phase = None
        self._started_at = time.perf_counter()
        self._tick()

    def _tick(self) -> None:
        if not self.active or self._destroyed or self.widget is None or self.on_phase is None:
            self._after_id = None
            return
        try:
            if not self.widget.winfo_exists():
                self.active = False
                self._after_id = None
                return
            viewable = bool(self.widget.winfo_viewable())
        except tk.TclError:
            self.active = False
            self._after_id = None
            return
        if viewable and not prefers_reduced_motion():
            elapsed_ms = (time.perf_counter() - self._started_at) * 1000.0
            cycle = (elapsed_ms % self.period_ms) / self.period_ms
            # Smooth 0 -> 1 -> 0 breathing curve
            phase = 0.5 * (1.0 - cos(2.0 * pi * cycle))
            self._last_emitted_phase = phase
            self.on_phase(phase)
            delay_ms = _PULSE_FRAME_MS
        else:
            if self._last_emitted_phase != 0.0:
                self._last_emitted_phase = 0.0
                self.on_phase(0.0)
            delay_ms = _PULSE_FRAME_MS if (_SUPPRESS_DEPTH > 0 and viewable) else _PULSE_HIDDEN_POLL_MS
        if not self.active or self._destroyed or self.widget is None:
            self._after_id = None
            return
        try:
            self._after_id = self.widget.after(delay_ms, self._tick)
        except tk.TclError:
            self._after_id = None


def shake_widget(widget: tk.Misc, *, distance: int = 4, duration_ms: int = 220) -> None:
    """Gentle horizontal validation shake that restores exact geometry on finish."""
    if prefers_reduced_motion():
        return
    try:
        if not widget.winfo_exists() or widget.winfo_manager() != "grid":
            return
        info = widget.grid_info()
    except tk.TclError:
        return
    prev = getattr(widget, "_motion_shake", None)
    if prev is not None:
        base_left, base_right, prev_after = prev
        if prev_after is not None:
            try:
                widget.after_cancel(prev_after)
            except tk.TclError:
                pass
    else:
        raw_padx = info.get("padx", 0)
        if isinstance(raw_padx, (tuple, list)):
            base_left, base_right = int(raw_padx[0]), int(raw_padx[1])
        else:
            base_left = base_right = int(raw_padx or 0)
    offsets = (0, -distance, distance, -max(1, distance // 2), max(1, distance // 2), 0)
    step_ms = max(20, duration_ms // len(offsets))

    def run_step(idx: int) -> None:
        try:
            if not widget.winfo_exists():
                return
            if idx >= len(offsets):
                widget.grid_configure(padx=(base_left, base_right))
                widget._motion_shake = None
                return
            dx = offsets[idx]
            widget.grid_configure(padx=(max(0, base_left + dx), max(0, base_right - dx)))
            after_id = widget.after(step_ms, lambda: run_step(idx + 1))
            widget._motion_shake = (base_left, base_right, after_id)
        except tk.TclError:
            widget._motion_shake = None
            return

    run_step(0)


def cancel_window_fade(window: tk.Misc | None) -> None:
    """Cancel any in-flight window alpha fade without altering current alpha."""
    if window is None:
        return
    anim = getattr(window, "_motion_fade_anim", None)
    if anim is not None:
        anim.stop()


def fade_in_window(
    window: tk.Misc | None,
    *,
    duration_ms: int = DUR_FAST,
    start_alpha: float = 0.0,
) -> None:
    """Smoothly fade an opaque top-level window from ``start_alpha`` to 1.0."""
    if window is None:
        return
    try:
        if not window.winfo_exists():
            return
    except tk.TclError:
        return

    def _set_alpha(val: float) -> None:
        try:
            if window.winfo_exists():
                window.attributes("-alpha", max(0.0, min(1.0, float(val))))
        except tk.TclError:
            pass

    anim = getattr(window, "_motion_fade_anim", None)
    if anim is None:
        anim = ValueAnimator(
            window,
            _set_alpha,
            duration_ms=duration_ms,
            easing=ease_enter,
            initial=start_alpha,
        )
        window._motion_fade_anim = anim
    else:
        anim.stop()
        anim.duration_ms = max(0, int(duration_ms))

    if prefers_reduced_motion() or duration_ms <= 0:
        anim.snap(1.0)
        return

    start = max(0.0, min(1.0, float(start_alpha)))
    anim.snap(start)
    anim.animate_to(1.0, duration_ms=duration_ms)


class HoverPressDriver:
    """Interruptible quantized hover/press driver for custom Canvas controls.

    Press feedback applies immediately at 0ms on pointer down and eases back on
    release; hover enters crisp (100ms) and exits softly (140ms). Intermediate
    frames are quantized to keep PIL sprite caches hot.
    """

    def __init__(
        self,
        widget: tk.Misc,
        on_change: Callable[[float, float], None],
        *,
        enter_ms: int = DUR_HOVER,
        exit_ms: int = DUR_HOVER_EXIT,
        release_ms: int = DUR_FAST,
        steps: int = 8,
    ) -> None:
        self._widget: tk.Misc | None = widget
        self._on_change: Callable[[float, float], None] | None = on_change
        self._enter_ms = max(0, int(enter_ms))
        self._exit_ms = max(0, int(exit_ms))
        self._release_ms = max(0, int(release_ms))
        self._steps = max(2, int(steps))
        self.hover = 0.0
        self.press = 0.0
        self._last_emitted: tuple[float, float] = (0.0, 0.0)
        self._hover_anim = ValueAnimator(
            widget, self._on_hover_frame, duration_ms=self._enter_ms, easing=ease_enter, initial=0.0,
        )
        self._press_anim = ValueAnimator(
            widget, self._on_press_frame, duration_ms=self._release_ms, easing=ease_press, initial=0.0,
        )
        try:
            widget.bind("<Destroy>", self._on_destroy, add=True)
        except tk.TclError:
            pass

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self._widget:
            self.stop()
            self._widget = None
            self._on_change = None

    def _quantize(self, value: float) -> float:
        clamped = max(0.0, min(1.0, float(value)))
        return round(clamped * self._steps) / float(self._steps)

    def _emit(self, *, force: bool = False) -> None:
        if self._on_change is None:
            return
        pair = (self._quantize(self.hover), self._quantize(self.press))
        if force or pair != self._last_emitted:
            self._last_emitted = pair
            self._on_change(pair[0], pair[1])

    def _on_hover_frame(self, val: float) -> None:
        self.hover = max(0.0, min(1.0, float(val)))
        self._emit()

    def _on_press_frame(self, val: float) -> None:
        self.press = max(0.0, min(1.0, float(val)))
        self._emit()

    def set_hover(self, active: bool) -> None:
        target = 1.0 if active else 0.0
        self._hover_anim.easing = ease_enter if active else ease_exit
        self._hover_anim.animate_to(target, duration_ms=self._enter_ms if active else self._exit_ms)

    def set_pressed(self, active: bool) -> None:
        if active:
            # Tappable controls press at 0ms for immediate tactile confirmation.
            self._press_anim.snap(1.0)
        else:
            self._press_anim.animate_to(0.0, duration_ms=self._release_ms)

    def reset(self, hover: float = 0.0, press: float = 0.0) -> None:
        """Stop timers and silently sync internal state without firing on_change."""
        self._hover_anim.stop()
        self._press_anim.stop()
        self.hover = max(0.0, min(1.0, float(hover)))
        self.press = max(0.0, min(1.0, float(press)))
        self._hover_anim.current = self._hover_anim.target = self.hover
        self._press_anim.current = self._press_anim.target = self.press
        self._last_emitted = (self._quantize(self.hover), self._quantize(self.press))

    def snap(self, hover: float = 0.0, press: float = 0.0) -> None:
        self.reset(hover, press)
        self._emit(force=True)

    def stop(self) -> None:
        self._hover_anim.stop()
        self._press_anim.stop()


def fade_in_overlay(
    window: tk.Misc | None,
    *,
    duration_ms: int = DUR_HOVER,
    start_alpha: float = 0.0,
    offset_y: int = 0,
    target_x: int | None = None,
    target_y: int | None = None,
) -> None:
    """Fade (and optionally settle vertically) a non-glass overlay window.

    Never call on ``glass=True`` acrylic windows because ``-alpha`` conflicts
    with Win32 ``-transparentcolor`` layering. Preserves ``WS_EX_TOOLWINDOW``
    when animating ``overrideredirect`` overlays.
    """
    if window is None:
        return
    try:
        if not window.winfo_exists():
            return
    except tk.TclError:
        return

    use_slide = (
        offset_y != 0
        and target_x is not None
        and target_y is not None
    )
    start = max(0.0, min(1.0, float(start_alpha)))
    last_y: list[int | None] = [None]

    def _apply_frame(progress: float) -> None:
        try:
            if not window.winfo_exists():
                return
            t = max(0.0, min(1.0, float(progress)))
            alpha = start + (1.0 - start) * t
            window.attributes("-alpha", max(0.0, min(1.0, alpha)))
            if use_slide and target_x is not None and target_y is not None:
                cur_y = target_y + round(offset_y * (1.0 - t))
                if cur_y != last_y[0]:
                    last_y[0] = cur_y
                    window.geometry(f"+{target_x}+{cur_y}")
            if t <= 0.0 or t >= 1.0:
                try:
                    override = getattr(window, "overrideredirect", None)
                    if callable(override) and override():
                        from .win32_effects import _preserve_toolwindow_style
                        _preserve_toolwindow_style(window, 0)  # type: ignore[arg-type]
                except Exception:
                    pass
        except tk.TclError:
            pass

    anim = getattr(window, "_motion_fade_anim", None)
    if anim is None or anim._destroyed:
        anim = ValueAnimator(
            window,
            _apply_frame,
            duration_ms=duration_ms,
            easing=ease_enter,
            initial=0.0,
        )
        window._motion_fade_anim = anim
    else:
        anim.stop()
        anim.on_frame = _apply_frame
        anim.duration_ms = max(0, int(duration_ms))
        anim.easing = ease_enter
        anim.current = anim.target = 0.0

    if prefers_reduced_motion() or duration_ms <= 0:
        anim.snap(1.0)
        return

    anim.snap(0.0)
    anim.animate_to(1.0, duration_ms=duration_ms)


def fade_out_overlay(
    window: tk.Misc | None,
    *,
    on_done: Callable[[], None],
    duration_ms: int = 90,
    offset_y: int = 0,
    start_x: int | None = None,
    start_y: int | None = None,
) -> None:
    """Quickly fade out (and optionally retract) a non-glass overlay, then call ``on_done``."""
    finished = False

    def _finish() -> None:
        nonlocal finished
        if not finished:
            finished = True
            on_done()

    if window is None:
        _finish()
        return
    try:
        if not window.winfo_exists():
            _finish()
            return
    except tk.TclError:
        _finish()
        return

    if prefers_reduced_motion() or duration_ms <= 0:
        cancel_window_fade(window)
        _finish()
        return

    try:
        start_alpha = float(window.attributes("-alpha"))
    except (tk.TclError, TypeError, ValueError):
        start_alpha = 1.0
    start_alpha = max(0.0, min(1.0, start_alpha))
    use_slide = offset_y != 0 and start_x is not None and start_y is not None
    last_y: list[int | None] = [None]

    def _apply_frame(progress: float) -> None:
        try:
            if not window.winfo_exists():
                _finish()
                return
            t = max(0.0, min(1.0, float(progress)))
            alpha = start_alpha * (1.0 - t)
            window.attributes("-alpha", max(0.0, min(1.0, alpha)))
            if use_slide and start_x is not None and start_y is not None:
                cur_y = start_y + round(offset_y * t)
                if cur_y != last_y[0]:
                    last_y[0] = cur_y
                    window.geometry(f"+{start_x}+{cur_y}")
            if t >= 1.0:
                _finish()
        except tk.TclError:
            _finish()

    anim = getattr(window, "_motion_fade_anim", None)
    if anim is None or anim._destroyed:
        anim = ValueAnimator(
            window,
            _apply_frame,
            duration_ms=duration_ms,
            easing=ease_exit,
            initial=0.0,
        )
        window._motion_fade_anim = anim
    else:
        anim.stop()
        anim.on_frame = _apply_frame
        anim.duration_ms = max(0, int(duration_ms))
        anim.easing = ease_exit
        anim.current = anim.target = 0.0

    anim.snap(0.0)
    anim.animate_to(1.0, duration_ms=duration_ms)
