"""AppKit quota ring with headroom gradient, scale ticks, threshold marker, and tip bead."""
from __future__ import annotations

from math import cos, pi, sin

import AppKit as A
import Foundation as F
import Quartz
from objc import python_method, super

from ..core.appearance import (
    CARD_RING_STROKE,
    DETAIL_RING_SIZE,
    DETAIL_RING_STROKE,
    POPUP_RING_SIZE,
    POPUP_RING_STROKE,
)
from ..core.presentation import QuotaReading, display_remaining, headroom_for_reading
from . import motion as M
from . import theme as T


def _default_stroke(diameter: float) -> float:
    if diameter >= POPUP_RING_SIZE - 4:
        return float(POPUP_RING_STROKE)
    if diameter >= 52:
        return float(max(4, round(diameter * 0.088)))
    if diameter > DETAIL_RING_SIZE:
        return float(CARD_RING_STROKE)
    return float(DETAIL_RING_STROKE)


class QuotaRing(A.NSView):
    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self._percent = 0.0
        self._headroom = "steady"
        self._threshold_percent = 10.0
        self._last_percent: float | None = None
        self._last_headroom: str | None = None
        self._custom_stroke: float | None = None
        self._show_ticks: bool = False
        self._geom_size: tuple[float, float] = (0.0, 0.0)
        self._cx = 0.0
        self._cy = 0.0
        self._radius = 0.0
        self._stroke = float(DETAIL_RING_STROKE)
        self._is_large = False

        self.setWantsLayer_(True)
        root = self.layer()

        self._track = Quartz.CAShapeLayer.layer()
        self._track.setFillColor_(None)
        root.addSublayer_(self._track)

        # Optional quartile ticks (12/3/6/9 o'clock) on large rings when enabled.
        self._ticks_layer = Quartz.CAShapeLayer.layer()
        self._ticks_layer.setFillColor_(None)
        self._ticks_layer.setLineWidth_(1.0)
        root.addSublayer_(self._ticks_layer)

        # Keep _fill as the CAShapeLayer driving strokeEnd & motion.ring-fill,
        # masking a smooth gradient layer so headroom transitions read vividly.
        self._fill = Quartz.CAShapeLayer.layer()
        self._fill.setFillColor_(None)
        self._fill.setStrokeColor_(A.NSColor.whiteColor().CGColor())
        self._fill.setLineCap_(Quartz.kCALineCapRound)
        self._fill.setHidden_(True)

        self._fill_gradient = Quartz.CAGradientLayer.layer()
        self._fill_gradient.setType_(Quartz.kCAGradientLayerConic)
        self._fill_gradient.setStartPoint_(F.NSMakePoint(0.5, 0.5))
        self._fill_gradient.setEndPoint_(F.NSMakePoint(0.5, 1.0))
        self._fill_gradient.setMask_(self._fill)
        root.addSublayer_(self._fill_gradient)

        # Threshold marker tick on large card/popup rings.
        self._threshold_layer = Quartz.CAShapeLayer.layer()
        self._threshold_layer.setFillColor_(None)
        self._threshold_layer.setLineWidth_(1.5)
        self._threshold_layer.setLineCap_(Quartz.kCALineCapRound)
        root.addSublayer_(self._threshold_layer)

        # Tip bead rotating in lockstep with strokeEnd on large rings.
        self._tip_rotor = Quartz.CALayer.layer()
        self._tip_rotor.setAnchorPoint_(F.NSMakePoint(0.5, 0.5))
        self._tip_bead = Quartz.CAShapeLayer.layer()
        self._tip_bead.setHidden_(True)
        self._tip_rotor.addSublayer_(self._tip_bead)
        root.addSublayer_(self._tip_rotor)

        self.setAccessibilityElement_(False)
        self._rebuild_geometry()
        T.apply_layer_scale(root, T.backing_scale(self))
        return self

    @python_method
    def configure_style(self, *, stroke: float | None = None, show_ticks: bool = False) -> None:
        new_stroke = float(stroke) if stroke is not None else None
        new_ticks = bool(show_ticks)
        if self._custom_stroke == new_stroke and self._show_ticks == new_ticks:
            return
        self._custom_stroke = new_stroke
        self._show_ticks = new_ticks
        self._rebuild_geometry(force=True)
        self.setNeedsDisplay_(True)

    @python_method
    def _rebuild_geometry(self, *, force: bool = False) -> None:
        bounds = self.bounds()
        w, h = float(bounds.size.width), float(bounds.size.height)
        if not force and abs(w - self._geom_size[0]) <= 0.25 and abs(h - self._geom_size[1]) <= 0.25:
            return
        self._geom_size = (w, h)
        x, y = w / 2.0, h / 2.0
        diameter = max(2.0, 2.0 * min(x, y))
        self._is_large = diameter > DETAIL_RING_SIZE
        stroke = self._custom_stroke if self._custom_stroke is not None else _default_stroke(diameter)
        radius = max(1.0, (diameter - stroke) / 2.0 - 1.0)
        self._cx, self._cy, self._radius, self._stroke = x, y, radius, stroke

        path = Quartz.CGPathCreateMutable()
        Quartz.CGPathAddArc(path, None, x, y, radius, pi / 2, -pi / 2, True)
        Quartz.CGPathAddArc(path, None, x, y, radius, -pi / 2, -3 * pi / 2, True)
        Quartz.CGPathCloseSubpath(path)

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._track.setFrame_(bounds)
            self._track.setPath_(path)
            self._track.setLineWidth_(stroke)

            self._ticks_layer.setFrame_(bounds)
            if self._is_large and self._show_ticks:
                tick_path = Quartz.CGPathCreateMutable()
                inner_r = radius - stroke / 2.0 + 0.25
                outer_r = radius + stroke / 2.0 - 0.25
                for frac in (0.0, 0.25, 0.50, 0.75):
                    theta = pi / 2 - 2 * pi * frac
                    Quartz.CGPathMoveToPoint(tick_path, None, x + inner_r * cos(theta), y + inner_r * sin(theta))
                    Quartz.CGPathAddLineToPoint(tick_path, None, x + outer_r * cos(theta), y + outer_r * sin(theta))
                self._ticks_layer.setPath_(tick_path)
                self._ticks_layer.setHidden_(False)
            else:
                self._ticks_layer.setHidden_(True)

            self._fill.setFrame_(bounds)
            self._fill.setPath_(path)
            self._fill.setLineWidth_(stroke)
            self._fill_gradient.setFrame_(bounds)

            self._threshold_layer.setFrame_(bounds)
            self._threshold_layer.setHidden_(not self._is_large)

            self._tip_rotor.setTransform_(Quartz.CATransform3DIdentity)
            self._tip_rotor.setBounds_(bounds)
            self._tip_rotor.setPosition_(F.NSMakePoint(x, y))
            bead_r = max(1.6, stroke * 0.42)
            bead_rect = F.NSMakeRect(x - bead_r, y + radius - bead_r, bead_r * 2.0, bead_r * 2.0)
            self._tip_bead.setPath_(Quartz.CGPathCreateWithEllipseInRect(bead_rect, None))
        finally:
            Quartz.CATransaction.commit()
        self._sync_markers()

    def setFrameSize_(self, new_size):
        super().setFrameSize_(new_size)
        self._rebuild_geometry()

    @python_method
    def _sync_markers(self) -> None:
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            if self._is_large and 0.0 < self._threshold_percent < 100.0:
                theta = pi / 2 - 2 * pi * (self._threshold_percent / 100.0)
                inner_r = self._radius - self._stroke / 2.0 - 1.2
                outer_r = self._radius + self._stroke / 2.0 + 1.2
                t_path = Quartz.CGPathCreateMutable()
                Quartz.CGPathMoveToPoint(
                    t_path, None,
                    self._cx + inner_r * cos(theta), self._cy + inner_r * sin(theta),
                )
                Quartz.CGPathAddLineToPoint(
                    t_path, None,
                    self._cx + outer_r * cos(theta), self._cy + outer_r * sin(theta),
                )
                self._threshold_layer.setPath_(t_path)
                self._threshold_layer.setHidden_(False)
            else:
                self._threshold_layer.setHidden_(True)

            show_bead = self._is_large and 0.0 < self._percent < 100.0
            self._tip_bead.setHidden_(not show_bead)
            angle = -2.0 * pi * (self._percent / 100.0)
            self._tip_rotor.setTransform_(Quartz.CATransform3DMakeRotation(angle, 0.0, 0.0, 1.0))
        finally:
            Quartz.CATransaction.commit()

    @python_method
    def _resolved_gradient_colors(self, headroom: str) -> list:
        start_c, end_c = T.headroom_colors(headroom)
        captured: list = []
        appearance = self.effectiveAppearance() or A.NSAppearance.currentAppearance()
        if appearance is not None:
            appearance.performAsCurrentDrawingAppearance_(
                lambda: captured.extend([end_c.CGColor(), start_c.CGColor(), end_c.CGColor()]))
        return captured

    @python_method
    def set_reading(self, row: QuotaReading, *, threshold_percent: float = 10.0,
                    animate: bool = False, from_percent: float | None = None) -> None:
        percent = display_remaining(row.window)
        target = percent / 100.0
        headroom = headroom_for_reading(row, threshold_percent)
        old_percent = self._last_percent if from_percent is None else from_percent
        prev_headroom = self._last_headroom
        old_colors = self._fill_gradient.colors() if prev_headroom is not None else None

        self._percent = percent
        self._headroom = headroom
        self._threshold_percent = float(threshold_percent)
        self._last_percent = percent
        self._last_headroom = headroom

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._fill.setStrokeEnd_(target)
            self._fill.setHidden_(percent == 0)
        finally:
            Quartz.CATransaction.commit()
        self._sync_markers()

        if animate and not M.prefers_reduced_motion():
            start_pct = 0.0 if old_percent is None else old_percent
            if percent > 0 and abs(percent - start_pct) > 1e-4:
                M.animate_stroke_draw(self._fill, start_pct / 100.0, target,
                                      duration=M.DUR_DATA, key="motion.ring-fill")
                if self._is_large and 0.0 < percent < 100.0:
                    M.animate_scalar(
                        self._tip_rotor, "transform.rotation.z",
                        -2.0 * pi * (start_pct / 100.0),
                        -2.0 * pi * target,
                        duration=M.DUR_DATA, timing_fn=M.curve_enter(),
                        key="motion.ring-tip",
                    )
            if old_colors is not None and prev_headroom is not None and prev_headroom != headroom:
                new_colors = self._resolved_gradient_colors(headroom)
                if new_colors:
                    anim = Quartz.CABasicAnimation.animationWithKeyPath_("colors")
                    anim.setFromValue_(list(old_colors))
                    anim.setToValue_(new_colors)
                    anim.setDuration_(M.DUR_COLOR)
                    anim.setTimingFunction_(M.curve_enter())
                    anim.setRemovedOnCompletion_(True)
                    self._fill_gradient.addAnimation_forKey_(anim, "motion.ring-color")
        self.setNeedsDisplay_(True)

    def wantsUpdateLayer(self):
        return True

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            track_color = T.DEPLETED_TRACK if self._percent <= 0.0 else T.RING_TRACK
            self._track.setStrokeColor_(track_color.CGColor())
            self._ticks_layer.setStrokeColor_(T.HEADROOM_TICK.CGColor())
            start_c, end_c = T.headroom_colors(self._headroom)
            # Conic gradient wraps 0->1 around 12 o'clock; repeat end_c at 0/1 to avoid seam.
            self._fill_gradient.setColors_([end_c.CGColor(), start_c.CGColor(), end_c.CGColor()])
            self._fill_gradient.setLocations_([0.0, 0.55, 1.0])
            self._tip_bead.setFillColor_(T.HEADROOM_TIP.CGColor())
            thresh_color = (
                T.HEADROOM_THRESHOLD_ACTIVE
                if self._percent < self._threshold_percent
                else T.HEADROOM_THRESHOLD
            )
            self._threshold_layer.setStrokeColor_(thresh_color.CGColor())
        finally:
            Quartz.CATransaction.commit()

    def viewDidChangeEffectiveAppearance(self):
        super().viewDidChangeEffectiveAppearance()
        self.setNeedsDisplay_(True)

    def viewDidMoveToWindow(self):
        super().viewDidMoveToWindow()
        T.apply_layer_scale(self.layer(), T.backing_scale(self))

    def viewDidChangeBackingProperties(self):
        super().viewDidChangeBackingProperties()
        T.apply_layer_scale(self.layer(), T.backing_scale(self))
        self._rebuild_geometry(force=True)
        self.setNeedsDisplay_(True)
