"""Lightweight Windows Tk motion primitives aligned with macOS/motion.py.

Model-state-first contract: callers commit or can always read the true target
value immediately. When ``prefers_reduced_motion()`` is True or transitions are
suppressed (e.g., during theme switching), animations complete in one frame.
"""
from __future__ import annotations

import time
import tkinter as tk
from collections.abc import Callable
from math import cos, pi

from .motion_core import _FRAME_MS as _FRAME_MS
from .motion_core import DUR_DATA as DUR_DATA
from .motion_core import DUR_EXIT as DUR_EXIT
from .motion_core import DUR_FAST as DUR_FAST
from .motion_core import DUR_HOVER as DUR_HOVER
from .motion_core import DUR_HOVER_EXIT as DUR_HOVER_EXIT
from .motion_core import DUR_MOVE as DUR_MOVE
from .motion_core import DUR_PRESS as DUR_PRESS
from .motion_core import DUR_PULSE as DUR_PULSE
from .motion_core import DUR_STANDARD as DUR_STANDARD
from .motion_core import DUR_TOOLTIP as DUR_TOOLTIP
from .motion_core import ValueAnimator as ValueAnimator
from .motion_core import _os_or_override_reduced_motion as _os_or_override_reduced_motion
from .motion_core import _user32_dll as _user32_dll
from .motion_core import cubic_bezier as cubic_bezier
from .motion_core import ease_enter as ease_enter
from .motion_core import ease_exit as ease_exit
from .motion_core import ease_in_out as ease_in_out
from .motion_core import ease_move as ease_move
from .motion_core import ease_press as ease_press
from .motion_core import ease_snap as ease_snap
from .motion_core import invalidate_reduced_motion_cache as invalidate_reduced_motion_cache
from .motion_core import is_transitions_suppressed as is_transitions_suppressed
from .motion_core import prefers_reduced_motion as prefers_reduced_motion
from .motion_core import set_reduced_motion_override as set_reduced_motion_override
from .motion_core import suppress_transitions as suppress_transitions
from .resize_coordinator import shared_pulse_clock

_PULSE_FRAME_MS = 66
_PULSE_HIDDEN_POLL_MS = 500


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
        self._run_token = 0
        self._started_at = 0.0
        self._destroyed = False
        self._unmapped = False
        self._last_emitted_phase: float | None = None
        self._use_shared_clock = isinstance(widget, tk.Misc)
        try:
            widget.bind("<Destroy>", self._on_destroy, add=True)
            widget.bind("<Unmap>", self._on_unmap, add=True)
            widget.bind("<Map>", self._on_map, add=True)
        except tk.TclError:
            pass

    def _on_unmap(self, event: tk.Event) -> None:
        if event.widget is not self.widget:
            return
        self._unmapped = True
        self._run_token += 1
        if self._use_shared_clock:
            shared_pulse_clock().unsubscribe(id(self))
        if self._after_id is not None and self.widget is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        if not self._destroyed and self.on_phase is not None and self._last_emitted_phase != 0.0:
            self._last_emitted_phase = 0.0
            self.on_phase(0.0)

    def _on_map(self, event: tk.Event) -> None:
        if event.widget is not self.widget:
            return
        self._unmapped = False
        if self.active and not self._destroyed and self.widget is not None:
            if self._use_shared_clock and self.on_phase is not None:
                shared_pulse_clock().subscribe(id(self), self.widget, self._emit_shared_phase, self.period_ms)
            elif self._after_id is None:
                self._run_token += 1
                self._started_at = time.perf_counter()
                self._tick()

    def _emit_shared_phase(self, phase: float) -> None:
        if not self.active or self._destroyed or self.on_phase is None:
            shared_pulse_clock().unsubscribe(id(self))
            return
        self._last_emitted_phase = phase
        self.on_phase(phase)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self.widget:
            self._destroyed = True
            self._run_token += 1
            self.set_active(False)
            self.widget = None
            self.on_phase = None

    def set_active(self, active: bool) -> None:
        want = bool(active) and not self._destroyed and self.widget is not None and not _os_or_override_reduced_motion()
        if want == self.active:
            return
        self.active = want
        self._run_token += 1
        if self._use_shared_clock:
            shared_pulse_clock().unsubscribe(id(self))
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
        if self._unmapped:
            if not self._destroyed and self.on_phase is not None and self._last_emitted_phase != 0.0:
                self._last_emitted_phase = 0.0
                self.on_phase(0.0)
            return
        if self._use_shared_clock and self.widget is not None and self.on_phase is not None:
            shared_pulse_clock().subscribe(id(self), self.widget, self._emit_shared_phase, self.period_ms)
            return
        self._started_at = time.perf_counter()
        self._tick()

    def _tick(self) -> None:
        token = self._run_token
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
            delay_ms = _PULSE_FRAME_MS if (is_transitions_suppressed() and viewable) else _PULSE_HIDDEN_POLL_MS
        if self._run_token != token:
            return
        if not self.active or self._destroyed or self._unmapped or self.widget is None:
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
                clamped = max(0.0, min(1.0, float(val)))
                window.attributes("-alpha", clamped)
                if clamped >= 1.0:
                    from .win32_effects import clear_layered_style
                    clear_layered_style(window)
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
                    from .win32_effects import _preserve_toolwindow_style, clear_layered_style
                    if t >= 1.0:
                        clear_layered_style(window)
                    override = getattr(window, "overrideredirect", None)
                    if callable(override) and override():
                        _preserve_toolwindow_style(window, 0)  # type: ignore[arg-type]
                except Exception:
                    # Animation teardown best-effort on destroyed/non-Win32 toplevel.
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
