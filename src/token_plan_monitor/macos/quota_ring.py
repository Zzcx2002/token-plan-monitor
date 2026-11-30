"""AppKit quota ring with an appearance-aware track and fill."""
from __future__ import annotations

from math import pi

import AppKit as A
import Quartz
from objc import python_method, super

from ..appearance import CARD_RING_STROKE, DETAIL_RING_SIZE, DETAIL_RING_STROKE
from ..presentation import QuotaReading, display_remaining
from . import theme as T


class QuotaRing(A.NSView):
    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self._color = T.ACCENT
        self._track = Quartz.CAShapeLayer.layer()
        self._fill = Quartz.CAShapeLayer.layer()
        bounds = self.bounds()
        x, y = bounds.size.width / 2, bounds.size.height / 2
        diameter = 2 * min(x, y)
        stroke = DETAIL_RING_STROKE if diameter <= DETAIL_RING_SIZE else CARD_RING_STROKE
        radius = (diameter - stroke) / 2 - 1
        path = Quartz.CGPathCreateMutable()
        Quartz.CGPathAddArc(path, None, x, y, radius, pi / 2, -pi / 2, True)
        Quartz.CGPathAddArc(path, None, x, y, radius, -pi / 2, -3 * pi / 2, True)
        Quartz.CGPathCloseSubpath(path)
        self.setWantsLayer_(True)
        for layer in (self._track, self._fill):
            layer.setFrame_(bounds)
            layer.setPath_(path)
            layer.setLineWidth_(stroke)
            layer.setFillColor_(None)
            self.layer().addSublayer_(layer)
        self._fill.setLineCap_(Quartz.kCALineCapRound)
        self._fill.setHidden_(True)
        self.setAccessibilityElement_(False)
        return self

    @python_method
    def set_reading(self, row: QuotaReading) -> None:
        percent = display_remaining(row.window)
        self._color = T.ACCENT if row.tone == "neutral" else T.tone_dot(row.tone)
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._fill.setStrokeEnd_(percent / 100)
            self._fill.setHidden_(percent == 0)
        finally:
            Quartz.CATransaction.commit()
        self.setNeedsDisplay_(True)

    def wantsUpdateLayer(self):
        return True

    def updateLayer(self):
        self._track.setStrokeColor_(T.SEPARATOR.CGColor())
        self._fill.setStrokeColor_(self._color.CGColor())

    def viewDidChangeEffectiveAppearance(self):
        super().viewDidChangeEffectiveAppearance()
        self.setNeedsDisplay_(True)
