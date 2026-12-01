"""Native CALayer / SF Symbol agent activity widgets for macOS AppKit.

Strictly obeys the macOS shell's zero-``drawRect_`` / zero-``NSBezierPath`` rule:
every indicator uses ``CAShapeLayer`` geometry, ``T.SurfaceView``, and SF
Symbols with GPU-composited CoreAnimation primitives from ``macos/motion.py``.
"""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz
from objc import python_method, super

from ..agent_activity import AgentActivitySnapshot
from ..agent_presentation import (
    PHASE_TONE_ROLES,
    agent_accessibility_summary,
    agent_chips,
)
from . import motion as M
from . import theme as T
from .widgets import SECONDARY, rect


def _symbol_image(name: str, accessibility: str | None = None, *, point_size: float = 11.0):
    image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, accessibility)
    if image is None:
        return None
    config = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
        point_size, A.NSFontWeightSemibold,
    )
    return image.imageWithSymbolConfiguration_(config)


class ActivityWaveView(A.NSView):
    """Three-bar equalizer indicator driven by staggered GPU ``scale.y`` motion."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self.setAccessibilityElement_(False)
        self._active = False
        self._tone_role = "info"
        self._bars = []
        bar_w = 2.2
        gap = 1.6
        heights = (6.0, 10.0, 7.0)
        total_w = len(heights) * bar_w + (len(heights) - 1) * gap
        start_x = (frame.size.width - total_w) / 2.0
        for idx, bar_h in enumerate(heights):
            layer = Quartz.CAShapeLayer.layer()
            bx = start_x + idx * (bar_w + gap)
            by = (frame.size.height - bar_h) / 2.0
            layer.setFrame_(F.NSMakeRect(bx, by, bar_w, bar_h))
            path = Quartz.CGPathCreateWithRoundedRect(
                F.NSMakeRect(0.0, 0.0, bar_w, bar_h),
                bar_w / 2.0,
                bar_w / 2.0,
                None,
            )
            layer.setPath_(path)
            self.layer().addSublayer_(layer)
            self._bars.append(layer)
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    def updateLayer(self):
        color = T.tone(self._tone_role).CGColor()
        for layer in self._bars:
            layer.setFillColor_(color)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()

    @python_method
    def set_active(self, active: bool, *, tone_role: str = "info") -> None:
        self._active = bool(active)
        if self._tone_role != tone_role:
            self._tone_role = tone_role
            self.setNeedsDisplay_(True)
        M.set_wave_animation(self._bars, self._active)


class PhaseIndicatorView(A.NSView):
    """Multi-cue phase indicator: 3-bar wave, SF Symbol alert/check, or hollow idle ring."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self.setAccessibilityElement_(False)
        self._phase = "none"
        self._visible_host = False

        bounds = self.bounds()
        self._wave = ActivityWaveView.alloc().initWithFrame_(bounds)
        self._wave.setHidden_(True)
        self.addSubview_(self._wave)

        self._icon = A.NSImageView.alloc().initWithFrame_(bounds)
        self._icon.setImageScaling_(A.NSImageScaleProportionallyDown)
        self._icon.setWantsLayer_(True)
        self._icon.setHidden_(True)
        self._icon.setAccessibilityElement_(False)
        self.addSubview_(self._icon)

        self._idle_ring = Quartz.CAShapeLayer.layer()
        ring_size = 7.0
        rx = (bounds.size.width - ring_size) / 2.0
        ry = (bounds.size.height - ring_size) / 2.0
        self._idle_ring.setFrame_(F.NSMakeRect(rx, ry, ring_size, ring_size))
        self._idle_ring.setPath_(
            Quartz.CGPathCreateWithEllipseInRect(F.NSMakeRect(0.0, 0.0, ring_size, ring_size), None)
        )
        self._idle_ring.setLineWidth_(1.25)
        self._idle_ring.setHidden_(True)
        self.layer().addSublayer_(self._idle_ring)
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    def updateLayer(self):
        self._idle_ring.setFillColor_(T.CLEAR.CGColor())
        self._idle_ring.setStrokeColor_(SECONDARY.CGColor())

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()

    @python_method
    def set_phase(self, phase: str, *, visible: bool = True, animate: bool = False) -> None:
        prev_phase = self._phase
        self._phase = phase
        self._visible_host = bool(visible)

        is_running = phase == "running"
        is_waiting = phase == "waiting_approval"
        is_completed = phase == "completed"
        is_idle = phase == "idle"

        self._wave.setHidden_(not is_running)
        self._wave.set_active(is_running and self._visible_host)

        self._icon.setHidden_(not (is_waiting or is_completed))
        if is_waiting:
            img = _symbol_image("exclamationmark.bubble.fill", point_size=11.0)
            if img is not None:
                self._icon.setImage_(img)
            self._icon.setContentTintColor_(T.tone("warning"))
            M.set_pulse_animation(self._icon.layer(), self._visible_host, min_opacity=0.45, period=1.2)
        elif is_completed:
            M.set_pulse_animation(self._icon.layer(), False)
            img = _symbol_image("checkmark.circle.fill", point_size=11.0)
            if img is not None:
                self._icon.setImage_(img)
            self._icon.setContentTintColor_(T.tone("ok"))
            if animate and self._visible_host and prev_phase != "completed":
                M.animate_completion_pop(self._icon.layer())
        else:
            M.set_pulse_animation(self._icon.layer(), False)

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._idle_ring.setHidden_(not is_idle)
        finally:
            Quartz.CATransaction.commit()
        if is_idle:
            self.setNeedsDisplay_(True)


class AgentChipView(T.SurfaceView):
    """Single-line compact semantic chip: phase indicator + short label."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.fill = "info-tint"
        self.corner = "pill"
        self.border_width = 0.0
        self.setWantsLayer_(True)
        self._tone = "info"
        self._pending_bg = None
        self._on_click = None
        self._hovered = False
        self._tracking_area = None

        self._indicator = PhaseIndicatorView.alloc().initWithFrame_(rect(6, 4, 14, 14))
        self.addSubview_(self._indicator)

        self._label = A.NSTextField.labelWithString_("")
        self._label.setFont_(T.sized_font(11, "semibold"))
        self._label.setMaximumNumberOfLines_(1)
        self._label.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._label.setFrame_(rect(23, 3, 60, 16))
        self.addSubview_(self._label)
        return self

    def updateTrackingAreas(self):
        if getattr(self, "_tracking_area", None) is not None:
            self.removeTrackingArea_(self._tracking_area)
        self._tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(),
            A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveAlways | A.NSTrackingInVisibleRect,
            self,
            None,
        )
        self.addTrackingArea_(self._tracking_area)
        super().updateTrackingAreas()

    def mouseEntered_(self, event):
        self._hovered = True
        if not M.prefers_reduced_motion():
            self.layer().setOpacity_(0.88)

    def mouseExited_(self, event):
        self._hovered = False
        self.layer().setOpacity_(1.0)

    def mouseUp_(self, event):
        point = self.convertPoint_fromView_(event.locationInWindow(), None)
        if F.NSPointInRect(point, self.bounds()) and callable(self._on_click):
            self._on_click()

    def updateLayer(self):
        super().updateLayer()
        pending = getattr(self, "_pending_bg", None)
        if pending is not None:
            self._pending_bg = None
            M.animate_color(
                self.layer(), "backgroundColor", pending, self.layer().backgroundColor(),
                M.DUR_COLOR, key="motion.agent-chip-bg",
            )

    @python_method
    def set_chip(self, text: str, phase: str, *, visible: bool = True,
                 animate: bool = False, on_click=None, tool_tip: str | None = None) -> float:
        self._on_click = on_click
        tone_role = PHASE_TONE_ROLES.get(phase, "muted")
        if (animate and self._tone != tone_role
                and self.window() is not None and not M.prefers_reduced_motion()):
            self._pending_bg = self.layer().backgroundColor()
        self._tone = tone_role
        self.fill = f"{tone_role}-tint" if tone_role in ("ok", "warning", "info") else "well-inset"
        fg = SECONDARY if tone_role == "muted" else T.tone(tone_role)
        self._label.setTextColor_(fg)
        self._label.setStringValue_(text)
        measured = self._label.intrinsicContentSize()
        cell_w = self._label.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width
        text_w = min(136.0, max(12.0, measured.width + 2.0, cell_w + 1.0))
        total_w = 6.0 + 14.0 + 4.0 + text_w + 8.0
        height = 22.0
        self.setFrameSize_(F.NSMakeSize(total_w, height))
        self._indicator.setFrame_(rect(6, (height - 14.0) / 2.0, 14.0, 14.0))
        self._label.setFrame_(rect(23, (height - measured.height) / 2.0 - 0.5, text_w, measured.height))
        self._indicator.set_phase(phase, visible=visible, animate=animate)
        self.setToolTip_(tool_tip)
        self.setNeedsDisplay_(True)
        return total_w


class AgentStripView(A.NSView):
    """Single-row compact agent strip embedded in the desktop quota card."""

    is_agent_strip = True

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self._on_click = None
        self._chips = [
            AgentChipView.alloc().initWithFrame_(rect(0, 0, 90, 22)),
            AgentChipView.alloc().initWithFrame_(rect(0, 0, 90, 22)),
        ]
        for chip in self._chips:
            chip.setHidden_(True)
            self.addSubview_(chip)

        self._overflow = T.surface(self, 0, 0, 28, 22, fill="well-inset", corner="pill", behind=False)
        self._overflow.setHidden_(True)
        self._overflow_label = A.NSTextField.labelWithString_("")
        self._overflow_label.setFont_(T.metric_sized(10.5, "semibold"))
        self._overflow_label.setTextColor_(SECONDARY)
        self._overflow_label.setFrame_(rect(7, 3, 18, 16))
        self._overflow.addSubview_(self._overflow_label)
        return self

    def isFlipped(self):
        return True

    def mouseUp_(self, event):
        point = self.convertPoint_fromView_(event.locationInWindow(), None)
        if F.NSPointInRect(point, self.bounds()) and callable(self._on_click):
            self._on_click()

    @python_method
    def set_animations_active(self, active: bool) -> None:
        for chip in self._chips:
            if not chip.isHidden():
                chip._indicator.set_phase(
                    chip._indicator._phase, visible=active, animate=False,
                )

    @python_method
    def update(self, snapshot: AgentActivitySnapshot | None, *, visible: bool = True,
               include_idle: bool = False, animate: bool = False, on_click=None) -> bool:
        self._on_click = on_click
        chips, overflow = agent_chips(snapshot, max_visible=2, include_idle=include_idle)
        if not chips:
            self.set_animations_active(False)
            for view in (*self._chips, self._overflow):
                view.setHidden_(True)
            self.setHidden_(True)
            return False

        self.setHidden_(False)
        self.setAccessibilityLabel_(agent_accessibility_summary(snapshot))
        max_w = max(120.0, self.bounds().size.width)
        x = 0.0
        gap = 6.0
        hidden_count = overflow

        for idx, chip_view in enumerate(self._chips):
            if idx >= len(chips):
                chip_view._indicator.set_phase("none", visible=False)
                chip_view.setHidden_(True)
                continue
            chip = chips[idx]
            text = f"{chip.short_label} {chip.phase_label}"
            tip = f"{chip.label} · {chip.phase_label}" + (f"（{chip.detail}）" if chip.detail else "")
            width = chip_view.set_chip(
                text, chip.phase, visible=visible, animate=animate,
                on_click=on_click, tool_tip=tip,
            )
            reserve = 32.0 if (idx == 1 and overflow > 0) else 0.0
            if idx > 0 and x + width + reserve > max_w:
                chip_view._indicator.set_phase("none", visible=False)
                chip_view.setHidden_(True)
                hidden_count += 1
                continue
            chip_view.setFrameOrigin_(F.NSMakePoint(x, 1.0))
            chip_view.setHidden_(False)
            x += width + gap

        if hidden_count > 0:
            over_text = f"+{hidden_count}"
            self._overflow_label.setStringValue_(over_text)
            measured = self._overflow_label.intrinsicContentSize()
            ow = max(24.0, measured.width + 14.0)
            self._overflow.setFrame_(rect(x, 1.0, ow, 22.0))
            self._overflow_label.setFrame_(rect(7.0, (22.0 - measured.height) / 2.0 - 0.5, measured.width + 2.0, measured.height))
            self._overflow.setHidden_(False)
        else:
            self._overflow.setHidden_(True)
        return True
