"""AppKit quota ring with an appearance-aware track and fill."""
from __future__ import annotations

from math import pi

import AppKit as A
import Quartz
from objc import python_method, super

from ..appearance import CARD_RING_STROKE, DETAIL_RING_SIZE, DETAIL_RING_STROKE
from ..presentation import QuotaReading, display_remaining
from . import motion as M
from . import theme as T


class QuotaRing(A.NSView):
    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self._color = T.ACCENT
        self._last_percent: float | None = None
        self._last_color = None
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
    def set_reading(self, row: QuotaReading, *, animate: bool = False,
                    from_percent: float | None = None) -> None:
        percent = display_remaining(row.window)
        target = percent / 100
        old_percent = self._last_percent if from_percent is None else from_percent
        prev_color = self._last_color
        new_color = T.ACCENT if row.tone == "neutral" else T.tone_dot(row.tone)
        self._color = new_color
        self._last_percent = percent
        self._last_color = new_color
        old_cg = self._fill.strokeColor()
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._fill.setStrokeEnd_(target)
            self._fill.setHidden_(percent == 0)
        finally:
            Quartz.CATransaction.commit()
        if animate and not M.prefers_reduced_motion():
            start_pct = 0.0 if old_percent is None else old_percent
            if percent > 0 and abs(percent - start_pct) > 1e-4:
                M.animate_stroke_draw(self._fill, start_pct / 100.0, target,
                                      duration=M.DUR_DATA, key="motion.ring-fill")
            if old_cg is not None and prev_color is not None and prev_color != new_color:
                captured = []
                self.effectiveAppearance().performAsCurrentDrawingAppearance_(
                    lambda: captured.append(new_color.CGColor()))
                if captured:
                    M.animate_color(self._fill, "strokeColor", old_cg, captured[0],
                                    M.DUR_COLOR, key="motion.ring-color")
        self.setNeedsDisplay_(True)

    def wantsUpdateLayer(self):
        return True

    def updateLayer(self):
        self._track.setStrokeColor_(T.SEPARATOR.CGColor())
        self._fill.setStrokeColor_(self._color.CGColor())

    def viewDidChangeEffectiveAppearance(self):
        super().viewDidChangeEffectiveAppearance()
        self.setNeedsDisplay_(True)
