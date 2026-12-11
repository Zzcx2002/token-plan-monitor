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

from ..agent.activity import AgentActivitySnapshot
from ..agent.presentation import PHASE_TONE_ROLES, agent_accessibility_summary, agent_chips
from . import motion as M
from . import theme as T
from .widgets import SECONDARY, rect


def measure_label_size(label: A.NSTextField, *, pad_x: float = 4.0) -> tuple[float, float]:
    """Return ``(width, height)`` for an AppKit label with padding to prevent ellipsis clipping."""
    measured = label.intrinsicContentSize()
    cell = label.cell()
    cell_size = cell.cellSizeForBounds_(rect(0, 0, 10000, 10000)) if cell is not None else measured
    return max(measured.width, cell_size.width) + pad_x, max(measured.height, cell_size.height)


def _symbol_image(name: str, accessibility: str | None = None, *, point_size: float = 11.0):
    image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, accessibility)
    if image is None:
        return None
    cfg = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(point_size, A.NSFontWeightSemibold)
    return image.imageWithSymbolConfiguration_(cfg)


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
        scale = min(1.0, max(0.75, min(frame.size.width, frame.size.height) / 14.0))
        bar_w = round(2.2 * scale, 2)
        gap = round(1.6 * scale, 2)
        heights = tuple(round(h * scale, 2) for h in (6.0, 10.0, 7.0))
        total_w = len(heights) * bar_w + (len(heights) - 1) * gap
        start_x = (frame.size.width - total_w) / 2.0
        for idx, bar_h in enumerate(heights):
            layer = Quartz.CAShapeLayer.layer()
            bx = start_x + idx * (bar_w + gap)
            by = (frame.size.height - bar_h) / 2.0
            layer.setFrame_(F.NSMakeRect(bx, by, bar_w, bar_h))
            path = Quartz.CGPathCreateWithRoundedRect(
                F.NSMakeRect(0.0, 0.0, bar_w, bar_h), bar_w / 2.0, bar_w / 2.0, None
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
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            color = T.tone(self._tone_role).CGColor()
            for layer in self._bars:
                layer.setFillColor_(color)
        finally:
            Quartz.CATransaction.commit()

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
        self._is_subagent = False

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
        ring_size = 6.0 if min(bounds.size.width, bounds.size.height) <= 12.5 else 7.0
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
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._idle_ring.setFillColor_(T.CLEAR.CGColor())
            self._idle_ring.setStrokeColor_(SECONDARY.CGColor())
        finally:
            Quartz.CATransaction.commit()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()

    @python_method
    def set_phase(
        self,
        phase: str,
        *,
        visible: bool = True,
        animate: bool = False,
        is_subagent: bool = False,
    ) -> None:
        prev_phase = self._phase
        self._phase = phase
        self._visible_host = bool(visible)
        self._is_subagent = bool(is_subagent)

        is_running = phase == "running"
        is_waiting = phase == "waiting_approval"
        is_completed = phase == "completed"
        is_idle = phase == "idle"
        sym_pt = 9.5 if min(self.bounds().size.width, self.bounds().size.height) <= 12.5 else 11.0

        self._wave.setHidden_(not is_running)
        self._wave.set_active(
            is_running and self._visible_host, tone_role="subagent" if is_subagent else "info"
        )

        self._icon.setHidden_(not (is_waiting or is_completed))
        if is_waiting:
            img = _symbol_image("exclamationmark.bubble.fill", point_size=sym_pt)
            if img is not None:
                self._icon.setImage_(img)
            self._icon.setContentTintColor_(T.tone("warning"))
            M.set_pulse_animation(self._icon.layer(), self._visible_host, min_opacity=0.45, period=1.2)
        elif is_completed:
            M.set_pulse_animation(self._icon.layer(), False)
            img = _symbol_image("checkmark.circle.fill", point_size=sym_pt)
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


class SubagentBranchRailView(A.NSView):
    """Pure CAShapeLayer rounded L-connector for indented subagent tree rows."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self.setAccessibilityElement_(False)
        self._has_more = False
        self._elbow_y = frame.size.height * 0.5
        self._rail_layer = Quartz.CAShapeLayer.layer()
        self._rail_layer.setFillColor_(T.CLEAR.CGColor())
        self._rail_layer.setLineWidth_(1.25)
        self._rail_layer.setLineCap_(Quartz.kCALineCapRound)
        self._rail_layer.setLineJoin_(Quartz.kCALineJoinRound)
        self.layer().addSublayer_(self._rail_layer)
        self._rebuild_path()
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._rail_layer.setStrokeColor_(T.SUBAGENT_RAIL.CGColor())
        finally:
            Quartz.CATransaction.commit()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()

    @python_method
    def configure(self, *, has_more_siblings: bool = False, elbow_y: float | None = None) -> None:
        self._has_more = bool(has_more_siblings)
        self._elbow_y = elbow_y if elbow_y is not None else self.bounds().size.height * 0.5
        self._rebuild_path()
        self.setNeedsDisplay_(True)

    @python_method
    def _rebuild_path(self) -> None:
        b = self.bounds()
        w = max(12.0, b.size.width)
        h = max(12.0, b.size.height)
        trunk_x = 6.0
        end_x = min(w - 1.5, 15.0)
        mid_y = max(6.0, min(h - 4.0, self._elbow_y))
        r = min(4.0, mid_y * 0.5, max(1.0, end_x - trunk_x))

        path = Quartz.CGPathCreateMutable()
        Quartz.CGPathMoveToPoint(path, None, trunk_x, 0.0)
        Quartz.CGPathAddLineToPoint(path, None, trunk_x, mid_y - r)
        Quartz.CGPathAddQuadCurveToPoint(path, None, trunk_x, mid_y, trunk_x + r, mid_y)
        Quartz.CGPathAddLineToPoint(path, None, end_x, mid_y)
        if self._has_more:
            Quartz.CGPathMoveToPoint(path, None, trunk_x, max(0.0, mid_y - r))
            Quartz.CGPathAddLineToPoint(path, None, trunk_x, h)
        self._rail_layer.setFrame_(b)
        self._rail_layer.setPath_(path)


class SubagentBadgeView(T.SurfaceView):
    """Compact semantic subagent count (↳N) or role pill (Explore/Plan)."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.fill = "subagent-tint"
        self.corner = "pill"
        self.border_width = 0.0
        self.setWantsLayer_(True)
        self._last_count = 0
        self._on_click = None
        self._tracking_area = None

        self._icon = A.NSImageView.alloc().initWithFrame_(rect(5, 3, 10, 10))
        self._icon.setImageScaling_(A.NSImageScaleProportionallyDown)
        self._icon.setAccessibilityElement_(False)
        self.addSubview_(self._icon)

        self._label = A.NSTextField.labelWithString_("")
        self._label.setFont_(T.metric_sized(10.5, "semibold"))
        self._label.setMaximumNumberOfLines_(1)
        self._label.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.addSubview_(self._label)

        self._chevron = A.NSImageView.alloc().initWithFrame_(rect(0, 4, 9, 9))
        self._chevron.setImageScaling_(A.NSImageScaleProportionallyDown)
        self._chevron.setWantsLayer_(True)
        self._chevron.setHidden_(True)
        self._chevron.setAccessibilityElement_(False)
        self.addSubview_(self._chevron)
        return self

    def acceptsFirstResponder(self):
        return self._on_click is not None

    def keyDown_(self, event):
        if self._on_click is not None and event.characters() in (" ", "\r", "\x03"):
            self._on_click()
            return
        super().keyDown_(event)

    def updateTrackingAreas(self):
        if getattr(self, "_tracking_area", None) is not None:
            self.removeTrackingArea_(self._tracking_area)
        if self._on_click is not None:
            self._tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                self.bounds(),
                A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveAlways | A.NSTrackingInVisibleRect,
                self, None,
            )
            self.addTrackingArea_(self._tracking_area)
        super().updateTrackingAreas()

    def mouseEntered_(self, event):
        if self._on_click is not None and not M.prefers_reduced_motion():
            self.layer().setOpacity_(0.84)

    def mouseExited_(self, event):
        self.layer().setOpacity_(1.0)

    def mouseUp_(self, event):
        if self._on_click is None:
            return
        point = self.convertPoint_fromView_(event.locationInWindow(), None)
        if F.NSPointInRect(point, self.bounds()):
            self._on_click()

    @python_method
    def _measure_label(self) -> tuple[float, float]:
        return measure_label_size(self._label, pad_x=4.0)

    @python_method
    def set_count(self, count: int, *, animate: bool = False, on_click=None,
                  collapsible: bool = False, expanded: bool = True,
                  warning: bool = False) -> float:
        prev_count = self._last_count
        self._last_count = max(0, int(count))
        self._on_click = on_click
        if on_click is not None:
            self.setAccessibilityElement_(True)
            self.setAccessibilityRole_(A.NSAccessibilityButtonRole)
        else:
            self.setAccessibilityElement_(False)
        role_tone = "warning" if warning else "subagent"
        self.fill = "warning-tint" if warning else "subagent-tint"
        fg = T.tone(role_tone)
        img = _symbol_image("arrow.triangle.branch", point_size=9.5)
        if img is not None:
            self._icon.setImage_(img)
            self._icon.setContentTintColor_(fg)
        self._label.setFont_(T.metric_sized(10.5, "semibold"))
        self._label.setTextColor_(fg)
        self._label.setStringValue_(str(self._last_count))
        meas_w, meas_h = self._measure_label()
        text_w = max(10.0, meas_w)
        h = max(18.0, self.frame().size.height)
        chevron_extra = 0.0
        if collapsible:
            chev_name = "chevron.down" if expanded else "chevron.right"
            chev_img = _symbol_image(chev_name, point_size=8.0)
            if chev_img is not None:
                self._chevron.setImage_(chev_img)
                self._chevron.setContentTintColor_(fg)
            self._chevron.setFrame_(rect(18.0 + text_w + 1.0, (h - 9.0) / 2.0, 9.0, 9.0))
            self._chevron.setHidden_(False)
            chevron_extra = 10.0
        else:
            self._chevron.setHidden_(True)
        total_w = 5.0 + 10.0 + 3.0 + text_w + chevron_extra + 6.0
        self.setFrameSize_(F.NSMakeSize(total_w, h))
        self._icon.setFrame_(rect(5.0, (h - 10.0) / 2.0, 10.0, 10.0))
        self._label.setFrame_(rect(18.0, (h - meas_h) / 2.0 - 0.5, text_w, meas_h))
        self.setNeedsDisplay_(True)
        if animate and prev_count > 0 and self._last_count != prev_count and self.window() is not None:
            M.animate_badge_bump(self.layer())
        return total_w

    @python_method
    def set_role(self, role: str, *, max_width: float = 108.0,
                 warning: bool = False) -> float:
        self._on_click = None
        self.setAccessibilityElement_(False)
        self._chevron.setHidden_(True)
        role_tone = "warning" if warning else "subagent"
        self.fill = "warning-tint" if warning else "subagent-tint"
        fg = T.tone(role_tone)
        img = _symbol_image("arrow.turn.down.right", point_size=8.8)
        if img is not None:
            self._icon.setImage_(img)
            self._icon.setContentTintColor_(fg)
        self._label.setFont_(T.sized_font(10.0, "medium"))
        self._label.setTextColor_(fg)
        self._label.setStringValue_(role or "子代理")
        meas_w, meas_h = self._measure_label()
        max_text_w = max(24.0, max_width - 23.0)
        text_w = min(max_text_w, max(16.0, meas_w))
        h = 17.0
        total_w = 5.0 + 9.0 + 3.0 + text_w + 6.0
        self.setFrameSize_(F.NSMakeSize(total_w, h))
        self._icon.setFrame_(rect(5.0, (h - 9.0) / 2.0, 9.0, 9.0))
        self._label.setFrame_(rect(17.0, (h - meas_h) / 2.0 - 0.5, text_w, meas_h))
        self.setNeedsDisplay_(True)
        return total_w


def _init_drag_state(view) -> None:
    view._pressed = view._dragging = False
    view._press_point = view._press_event = None


def _drag_mouse_down(view, event) -> bool:
    mods = event.modifierFlags() if hasattr(event, "modifierFlags") else 0
    if mods & A.NSEventModifierFlagControl:
        _init_drag_state(view)
        return True
    view._pressed, view._dragging = True, False
    view._press_event = event
    view._press_point = view.convertPoint_fromView_(event.locationInWindow(), None)
    return False


def _drag_mouse_dragged(view, event) -> bool:
    if not getattr(view, "_pressed", False):
        return False
    parent = view.superview()
    if not getattr(view, "_dragging", False):
        pt = view.convertPoint_fromView_(event.locationInWindow(), None)
        ppt = getattr(view, "_press_point", None)
        if ppt is not None and (pt.x - ppt.x) ** 2 + (pt.y - ppt.y) ** 2 <= 25.0:
            return True
        view._dragging = True
        if parent is not None:
            parent.mouseDown_(getattr(view, "_press_event", None) or event)
    if parent is not None:
        parent.mouseDragged_(event)
    return True


def _drag_mouse_up(view, event, on_click) -> bool:
    pressed, dragging, ppt = getattr(view, "_pressed", False), getattr(view, "_dragging", False), getattr(view, "_press_point", None)
    _init_drag_state(view)
    if not pressed:
        return False
    parent = view.superview()
    if dragging:
        if parent is not None:
            parent.mouseUp_(event)
        return True
    pt = view.convertPoint_fromView_(event.locationInWindow(), None)
    if (ppt is None or (pt.x - ppt.x) ** 2 + (pt.y - ppt.y) ** 2 <= 25.0) and F.NSPointInRect(pt, view.bounds()) and callable(on_click):
        on_click()
    return True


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
        _init_drag_state(self)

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
            self, None,
        )
        self.addTrackingArea_(self._tracking_area)
        super().updateTrackingAreas()

    def mouseDown_(self, event):
        if _drag_mouse_down(self, event):
            super().mouseDown_(event)

    def mouseDragged_(self, event):
        if not _drag_mouse_dragged(self, event):
            super().mouseDragged_(event)

    def mouseUp_(self, event):
        if not _drag_mouse_up(self, event, self._on_click):
            super().mouseUp_(event)

    def mouseEntered_(self, event):
        self._hovered = True
        if not M.prefers_reduced_motion():
            self.layer().setOpacity_(0.88)

    def mouseExited_(self, event):
        self._hovered = False
        self.layer().setOpacity_(1.0)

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
    def set_chip(self, text: str, phase: str, *, visible: bool = True, animate: bool = False, on_click=None,
                 tool_tip: str | None = None, is_subagent: bool = False, lead_is_subagent: bool = False,
                 subagent_waiting_count: int = 0) -> float:
        self._on_click = on_click
        promoted_sub = bool(is_subagent or lead_is_subagent)
        tone_role = PHASE_TONE_ROLES.get(phase, "muted")
        if phase == "waiting_approval" or subagent_waiting_count > 0:
            tone_role = "warning"
        elif promoted_sub:
            tone_role = "subagent"
        if (animate and self._tone != tone_role
                and self.window() is not None and not M.prefers_reduced_motion()):
            self._pending_bg = self.layer().backgroundColor()
        self._tone = tone_role
        self.fill = f"{tone_role}-tint" if tone_role in ("ok", "warning", "info", "subagent") else "well-inset"
        fg = SECONDARY if tone_role == "muted" else T.tone(tone_role)
        self._label.setTextColor_(fg)
        self._label.setStringValue_(text)
        label_w, label_h = measure_label_size(self._label, pad_x=2.0)
        text_w = min(156.0, max(12.0, label_w))
        total_w = 6.0 + 14.0 + 4.0 + text_w + 8.0
        height = 22.0
        self.setFrameSize_(F.NSMakeSize(total_w, height))
        self._indicator.setFrame_(rect(6, (height - 14.0) / 2.0, 14.0, 14.0))
        self._label.setFrame_(rect(23, (height - label_h) / 2.0 - 0.5, text_w, label_h))
        self._indicator.set_phase(phase, visible=visible, animate=animate, is_subagent=promoted_sub)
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
        _init_drag_state(self)
        self._chips = [AgentChipView.alloc().initWithFrame_(rect(0, 0, 90, 22)) for _ in range(2)]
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

    def mouseDown_(self, event):
        if _drag_mouse_down(self, event):
            super().mouseDown_(event)

    def mouseDragged_(self, event):
        if not _drag_mouse_dragged(self, event):
            super().mouseDragged_(event)

    def mouseUp_(self, event):
        if not _drag_mouse_up(self, event, self._on_click):
            super().mouseUp_(event)

    def hitTest_(self, point):
        if self.isHidden() or not F.NSPointInRect(point, self.frame()):
            return None
        local = self.convertPoint_fromView_(point, self.superview())
        for chip_view in reversed(self._chips):
            if not chip_view.isHidden() and F.NSPointInRect(local, chip_view.frame()):
                return chip_view
        return self

    @python_method
    def set_animations_active(self, active: bool) -> None:
        for chip in self._chips:
            if not chip.isHidden():
                chip._indicator.set_phase(
                    chip._indicator._phase, visible=active, animate=False,
                    is_subagent=getattr(chip._indicator, "_is_subagent", False),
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
            if chip.is_subagent:
                text = f"{chip.short_label} ↳ {chip.subagent_type} {chip.phase_label}"
                tip = f"{chip.label} · {chip.phase_label}" + (f"（{chip.detail}）" if chip.detail else "")
            elif chip.subagent_count > 0:
                if chip.subagent_waiting_count > 0:
                    suffix = f"↳{chip.subagent_count} · 子待审批" if chip.lead_is_subagent else f"↳{chip.subagent_count}"
                    text = f"{chip.short_label} {chip.phase_label} · {suffix}"
                elif chip.lead_is_subagent and chip.subagent_type:
                    extra = f" · ↳{chip.subagent_count}" if chip.subagent_count > 1 else ""
                    text = f"{chip.short_label} ↳ {chip.subagent_type} {chip.phase_label}{extra}"
                else:
                    text = f"{chip.short_label} {chip.phase_label} · ↳{chip.subagent_count}"
                tip_head = f"{chip.label} · {chip.phase_label}" + (f"（{chip.detail}）" if chip.detail else "")
                tip = f"{tip_head}\n{chip.subagent_summary}" if chip.subagent_summary else tip_head
            else:
                text = f"{chip.short_label} {chip.phase_label}"
                tip = f"{chip.label} · {chip.phase_label}" + (f"（{chip.detail}）" if chip.detail else "")
            width = chip_view.set_chip(
                text, chip.phase, visible=visible, animate=animate, on_click=on_click, tool_tip=tip,
                is_subagent=chip.is_subagent, lead_is_subagent=chip.lead_is_subagent,
                subagent_waiting_count=chip.subagent_waiting_count,
            )
            reserve = 36.0 if (overflow > 0 or idx < len(chips) - 1) else 0.0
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
