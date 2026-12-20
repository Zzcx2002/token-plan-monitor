"""AppKit declarative CALayer quota bar with headroom gradient, ticks, and threshold marker."""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz
from objc import python_method, super

from ..core.presentation import QuotaReading, display_remaining, headroom_for_reading
from . import motion as M
from . import theme as T


class QuotaBar(A.NSView):
    """Horizontal remaining-quota bar built purely from CoreAnimation layers."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self._percent = 0.0
        self._headroom = "steady"
        self._threshold_percent = 10.0
        self._show_ticks = True
        self._show_tip = True
        self._last_percent: float | None = None
        self._last_headroom: str | None = None

        self.setWantsLayer_(True)
        root = self.layer()
        root.setCornerCurve_(T.CORNER_CURVE)

        self._ticks_layer = Quartz.CAShapeLayer.layer()
        self._ticks_layer.setFillColor_(None)
        self._ticks_layer.setLineWidth_(1.0)
        root.addSublayer_(self._ticks_layer)

        self._fill_holder = Quartz.CALayer.layer()
        self._fill_holder.setMasksToBounds_(True)
        self._fill_holder.setCornerCurve_(T.CORNER_CURVE)
        root.addSublayer_(self._fill_holder)

        self._fill_gradient = Quartz.CAGradientLayer.layer()
        self._fill_gradient.setStartPoint_(F.NSMakePoint(0.0, 0.5))
        self._fill_gradient.setEndPoint_(F.NSMakePoint(1.0, 0.5))
        self._fill_holder.addSublayer_(self._fill_gradient)

        self._tip_layer = Quartz.CALayer.layer()
        self._tip_layer.setCornerRadius_(1.0)
        self._tip_layer.setHidden_(True)
        root.addSublayer_(self._tip_layer)

        self._threshold_layer = Quartz.CAShapeLayer.layer()
        self._threshold_layer.setFillColor_(None)
        self._threshold_layer.setLineWidth_(1.5)
        self._threshold_layer.setLineCap_(Quartz.kCALineCapRound)
        root.addSublayer_(self._threshold_layer)

        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_(A.NSAccessibilityProgressIndicatorRole)
        self._sync_geometry()
        T.apply_layer_scale(root, T.backing_scale(self))
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    @property
    def value_percent(self) -> float:
        return self._percent

    @property
    def headroom(self) -> str:
        return self._headroom

    @property
    def threshold_percent(self) -> float:
        return self._threshold_percent

    @python_method
    def set_reading(self, row: QuotaReading, *, threshold_percent: float = 10.0,
                    animate: bool = False, from_percent: float | None = None,
                    show_ticks: bool = True, show_tip: bool = True) -> None:
        percent = display_remaining(row.window)
        headroom = headroom_for_reading(row, threshold_percent)
        old_percent = self._last_percent if from_percent is None else from_percent
        prev_headroom = self._last_headroom
        old_colors = self._fill_gradient.colors() if prev_headroom is not None else None

        self._percent = percent
        self._headroom = headroom
        self._threshold_percent = float(threshold_percent)
        self._show_ticks = show_ticks
        self._show_tip = show_tip
        self._last_percent = percent
        self._last_headroom = headroom

        self.setAccessibilityValue_(round(percent, 1))
        self.setAccessibilityValueDescription_(f"剩余 {row.value}")

        old_w = (self.bounds().size.width * (old_percent / 100.0)) if old_percent is not None else self._fill_holder.frame().size.width
        self._sync_geometry()
        new_w = self._fill_holder.frame().size.width

        if animate and not M.prefers_reduced_motion():
            start_pct = 0.0 if old_percent is None else old_percent
            if percent > 0 and new_w > 0 and abs(percent - start_pct) > 1e-4:
                M.set_anchor_preserving_frame(self._fill_holder, 0.0, 0.5)
                M.animate_scalar(
                    self._fill_holder, "transform.scale.x",
                    max(0.0, old_w / new_w) if old_percent is not None else 0.0, 1.0,
                    M.DUR_DATA, M.curve_enter(), key="motion.bar-fill",
                )
                if not self._tip_layer.isHidden():
                    tip_pos = self._tip_layer.position().x
                    tip_w = self._tip_layer.bounds().size.width
                    from_x = max(tip_w * 0.5, old_w - tip_w * 0.5 - 1.0)
                    M.animate_scalar(
                        self._tip_layer, "position.x",
                        from_x, tip_pos,
                        M.DUR_DATA, M.curve_enter(), key="motion.bar-tip",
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
                    self._fill_gradient.addAnimation_forKey_(anim, "motion.bar-color")
        self.setNeedsDisplay_(True)

    @python_method
    def _resolved_gradient_colors(self, headroom: str) -> list:
        start_c, end_c = T.headroom_colors(headroom)
        captured: list = []
        appearance = self.effectiveAppearance() or A.NSAppearance.currentAppearance()
        if appearance is not None:
            appearance.performAsCurrentDrawingAppearance_(
                lambda: captured.extend([start_c.CGColor(), end_c.CGColor()]))
        return captured

    @python_method
    def _sync_geometry(self) -> None:
        bounds = self.bounds()
        w = max(0.0, bounds.size.width)
        h = max(0.0, bounds.size.height)
        radius = h / 2.0
        fill_w = (w * self._percent / 100.0) if self._percent > 0 else 0.0

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            root = self.layer()
            root.setCornerRadius_(radius)

            # Quartile reference ticks at 25% / 50% / 75%.
            if self._show_ticks and w >= 48 and h >= 4:
                tick_path = Quartz.CGPathCreateMutable()
                pad = max(1.0, h * 0.18)
                for frac in (0.25, 0.50, 0.75):
                    tx = round(w * frac) + 0.5
                    Quartz.CGPathMoveToPoint(tick_path, None, tx, pad)
                    Quartz.CGPathAddLineToPoint(tick_path, None, tx, h - pad)
                self._ticks_layer.setFrame_(bounds)
                self._ticks_layer.setPath_(tick_path)
                self._ticks_layer.setHidden_(False)
            else:
                self._ticks_layer.setHidden_(True)

            # Fill container clipped to pill; gradient spans full track width.
            self._fill_holder.setHidden_(fill_w <= 0.0)
            self._fill_holder.setFrame_(F.NSMakeRect(0.0, 0.0, fill_w, h))
            self._fill_holder.setCornerRadius_(min(radius, fill_w / 2.0) if fill_w > 0 else 0.0)
            self._fill_gradient.setFrame_(F.NSMakeRect(0.0, 0.0, max(1.0, w), h))

            # Crisp highlight cap at the filled boundary.
            if self._show_tip and 0.0 < self._percent < 100.0 and fill_w >= 6.0 and h >= 4.0:
                tip_w = 2.0
                tip_h = max(2.0, h - 2.0)
                tip_x = max(1.0, fill_w - tip_w - 1.0)
                self._tip_layer.setFrame_(F.NSMakeRect(tip_x, (h - tip_h) / 2.0, tip_w, tip_h))
                self._tip_layer.setCornerRadius_(tip_w / 2.0)
                self._tip_layer.setHidden_(False)
            else:
                self._tip_layer.setHidden_(True)

            # Alert threshold tick marker.
            if 0.0 < self._threshold_percent < 100.0 and w >= 24:
                thresh_x = max(1.5, min(w - 1.5, w * (self._threshold_percent / 100.0)))
                thresh_path = Quartz.CGPathCreateMutable()
                Quartz.CGPathMoveToPoint(thresh_path, None, thresh_x, 0.5)
                Quartz.CGPathAddLineToPoint(thresh_path, None, thresh_x, max(1.0, h - 0.5))
                self._threshold_layer.setFrame_(bounds)
                self._threshold_layer.setPath_(thresh_path)
                self._threshold_layer.setHidden_(False)
            else:
                self._threshold_layer.setHidden_(True)
        finally:
            Quartz.CATransaction.commit()

    def setFrame_(self, frame):
        super().setFrame_(frame)
        self._sync_geometry()

    def setFrameSize_(self, size):
        super().setFrameSize_(size)
        self._sync_geometry()

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            root = self.layer()
            depleted = self._percent <= 0.0
            root.setBackgroundColor_((T.DEPLETED_TRACK if depleted else T.WELL_INSET).CGColor())
            root.setBorderWidth_(0.0)
            self._ticks_layer.setStrokeColor_(T.HEADROOM_TICK.CGColor())
            start_c, end_c = T.headroom_colors(self._headroom)
            self._fill_gradient.setColors_([start_c.CGColor(), end_c.CGColor()])
            self._tip_layer.setBackgroundColor_(T.HEADROOM_TIP.CGColor())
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
        self._sync_geometry()
        self.setNeedsDisplay_(True)
