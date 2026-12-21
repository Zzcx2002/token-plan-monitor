"""Declarative CALayer/CAShapeLayer metered chart view for macOS AppKit."""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz
from objc import python_method, super

from ..core.history_chart import Y_AXIS_WIDTH
from ..metered.chart import MeteredChartGeometry
from . import motion as M
from . import theme as T

_TOKEN_LAYER_ROLES = {
    "input": "cost_official",
    "cache_read": "token_cache",
    "output": "cost_estimate",
    "reasoning": "token_reasoning",
}

_METERED_ROLE_COLORS = {
    "cost_official": T.metered_tone("cost_official"),
    "cost_estimate": T.metered_tone("cost_estimate"),
    "cost_estimate_tint": T.metered_tint("cost_estimate"),
    "token_cache": T.metered_tone("token_cache"),
    "token_reasoning": T.metered_tone("token_reasoning"),
    "points": T.metered_tone("points"),
    "grid": T.CHART_GRID,
    "budget": T.tone("warning"),
    "crosshair": T.SECONDARY,
    "ring": T.CARD,
}


def _rect(x: float, y: float, w: float, h: float):
    return F.NSMakeRect(x, y, w, h)


def rounded_bar_corner_radius(width: float, height: float) -> float:
    """Clamp rounded-bar corner radius so CGPathCreateWithRoundedRect never exceeds half-size."""
    return max(0.0, min(3.0, float(width) * 0.35, float(height) * 0.5))


class MeteredChartView(A.NSView):
    """Declarative CAShapeLayer + CGPath chart for cost trends, token stacks, and cache rates."""

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self.geometry: MeteredChartGeometry | None = None
        self._color_layers: list[tuple[object, str, str]] = []
        self._crosshair = None
        self._last_crosshair_x: float | None = None
        self._tooltip = None
        self._tooltip_index: int | None = None
        self._tracking_area = None
        self._hover_targets: list[tuple[float, tuple[str, ...], float]] = []
        self._y_axis_width: float = float(Y_AXIS_WIDTH)
        return self

    @python_method
    def set_chart(self, geometry: MeteredChartGeometry, *, animate: bool = False) -> None:
        self.geometry = geometry
        for layer in list(self.layer().sublayers() or []):
            layer.removeFromSuperlayer()
        for view in list(self.subviews()):
            view.removeFromSuperview()
        self._color_layers = []
        self._crosshair = None
        self._last_crosshair_x = None
        self._tooltip = None
        self._tooltip_index = None
        self._hover_targets = []

        tick_font = T.label_font(role="caption", numeric=True)
        max_tick_w = max(
            (
                float(F.NSString.stringWithString_(str(text)).sizeWithAttributes_(
                    {A.NSFontAttributeName: tick_font}).width)
                for text, _ in (geometry.y_ticks or ())
            ),
            default=0.0,
        )
        self._y_axis_width = max(34.0, max_tick_w + 10.0)

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._build_layers(animate=animate)
            self._build_labels()
            T.apply_layer_scale(self.layer(), T.backing_scale(self))
        finally:
            Quartz.CATransaction.commit()

        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_(A.NSAccessibilityImageRole)
        self.setAccessibilityLabel_(f"按量监控{geometry.metric_key}图表")
        self.setNeedsDisplay_(True)

    @python_method
    def _plot_width(self) -> float:
        return max(0.0, self.frame().size.width - self._y_axis_width)

    @python_method
    def _x_ratio(self) -> float:
        geom = self.geometry
        if geom is None or not geom.plot_width or geom.plot_width <= 0:
            return 1.0
        return self._plot_width() / float(geom.plot_width)

    def _add_layer(self, layer, role: str, mode: str, name: str):
        layer.setName_(name)
        self.layer().addSublayer_(layer)
        self._color_layers.append((layer, role, mode))
        return layer

    def _build_layers(self, *, animate: bool = False) -> None:
        geom = self.geometry
        if geom is None:
            return
        ox = self._y_axis_width
        pw = self._plot_width()
        ph = geom.plot_height
        xr = self._x_ratio()
        do_anim = bool(animate and not M.prefers_reduced_motion())

        for idx, (_lbl, y) in enumerate(geom.y_ticks):
            grid = Quartz.CALayer.layer()
            grid.setFrame_(_rect(ox, y, pw, 1))
            self._add_layer(grid, "grid", "bg", f"grid-{idx}")

        if geom.budget_y is not None:
            bline = Quartz.CAShapeLayer.layer()
            bpath = Quartz.CGPathCreateMutable()
            Quartz.CGPathMoveToPoint(bpath, None, ox, geom.budget_y)
            Quartz.CGPathAddLineToPoint(bpath, None, ox + pw, geom.budget_y)
            bline.setPath_(bpath)
            bline.setLineWidth_(1.2)
            bline.setLineDashPattern_([5, 4])
            bline.setFillColor_(None)
            self._add_layer(bline, "budget", "stroke", "budget-line")

        if geom.metric_key == "cost":
            for idx, bar in enumerate(geom.cost_bars):
                if bar.height <= 0:
                    continue
                bx = bar.x * xr
                bw = max(1.0, bar.width * xr)
                shape = Quartz.CAShapeLayer.layer()
                shape.setFrame_(_rect(ox + bx, bar.y, bw, bar.height))
                corner_r = rounded_bar_corner_radius(bw, bar.height)
                bpath = Quartz.CGPathCreateWithRoundedRect(
                    _rect(0.0, 0.0, bw, bar.height),
                    corner_r,
                    corner_r,
                    None,
                )
                shape.setPath_(bpath)
                if bar.style == "estimated":
                    shape.setLineWidth_(1.25)
                    shape.setLineDashPattern_([3, 2])
                    self._add_layer(shape, "cost_estimate_tint", "fill", f"cost-fill-{idx}")
                    self._color_layers.append((shape, "cost_estimate", "stroke"))
                else:
                    shape.setLineWidth_(0.0)
                    self._add_layer(shape, "cost_official", "fill", f"cost-bar-{idx}")
                if do_anim:
                    M.set_anchor_preserving_frame(shape, 0.5, 1.0)
                    M.animate_scalar(
                        shape, "transform.scale.y", 0.0, 1.0,
                        duration=M.DUR_DATA, delay=min(idx * 0.015, 0.12),
                        key=f"motion.bar-rise.{idx}",
                    )
                self._hover_targets.append((bx + bw * 0.5, bar.tooltip_lines, max(18.0, bw)))

        elif geom.metric_key == "tokens":
            for idx, tbar in enumerate(geom.token_bars):
                bx = tbar.x * xr
                bw = max(1.0, tbar.width * xr)
                for l_idx, (layer_key, sy, sh) in enumerate(tbar.segments):
                    seg = Quartz.CALayer.layer()
                    seg.setFrame_(_rect(ox + bx, sy, bw, sh))
                    seg.setCornerRadius_(1.5)
                    role = _TOKEN_LAYER_ROLES.get(layer_key, "cost_official")
                    self._add_layer(seg, role, "bg", f"tok-{idx}-{l_idx}")
                    if do_anim:
                        M.set_anchor_preserving_frame(seg, 0.5, 1.0)
                        M.animate_scalar(
                            seg, "transform.scale.y", 0.0, 1.0,
                            duration=M.DUR_DATA, delay=min(idx * 0.015, 0.12),
                            key=f"motion.tok-rise.{idx}.{l_idx}",
                        )
                if tbar.total_tokens > 0:
                    self._hover_targets.append((bx + bw * 0.5, tbar.tooltip_lines, max(18.0, bw)))

        elif geom.metric_key == "cache_rate" and len(geom.rate_points) >= 1:
            if len(geom.rate_points) >= 2:
                path = Quartz.CGPathCreateMutable()
                first = geom.rate_points[0]
                last = geom.rate_points[-1]
                Quartz.CGPathMoveToPoint(path, None, ox + first.x * xr, first.y)
                for pt in geom.rate_points[1:]:
                    Quartz.CGPathAddLineToPoint(path, None, ox + pt.x * xr, pt.y)
                area_path = Quartz.CGPathCreateMutableCopy(path)
                Quartz.CGPathAddLineToPoint(area_path, None, ox + last.x * xr, ph)
                Quartz.CGPathAddLineToPoint(area_path, None, ox + first.x * xr, ph)
                Quartz.CGPathCloseSubpath(area_path)
                area = Quartz.CAShapeLayer.layer()
                area.setPath_(area_path)
                area.setStrokeColor_(None)
                self._add_layer(area, "token_cache_area", "fill", "cache-area")
                line = Quartz.CAShapeLayer.layer()
                line.setPath_(path)
                line.setLineWidth_(2.0)
                line.setLineJoin_(Quartz.kCALineJoinRound)
                line.setLineCap_(Quartz.kCALineCapRound)
                line.setFillColor_(None)
                self._add_layer(line, "token_cache", "stroke", "cache-series")
                if do_anim:
                    M.animate_stroke_draw(line, 0.0, 1.0, duration=M.DUR_DATA, key="motion.chart-draw")
                    M.animate_scalar(area, "opacity", 0.0, 1.0, M.DUR_MOVE,
                                     M.curve_enter(), delay=0.05, key="motion.chart-area")
            for idx, pt in enumerate(geom.rate_points):
                px = ox + pt.x * xr
                ring = Quartz.CALayer.layer()
                ring.setFrame_(_rect(px - 5.0, pt.y - 5.0, 10.0, 10.0))
                ring.setCornerRadius_(5.0)
                self._add_layer(ring, "ring", "bg", f"cache-ring-{idx}")
                dot = Quartz.CALayer.layer()
                dot.setFrame_(_rect(px - 3.25, pt.y - 3.25, 6.5, 6.5))
                dot.setCornerRadius_(3.25)
                self._add_layer(dot, "token_cache", "bg", f"cache-dot-{idx}")
                self._hover_targets.append((pt.x * xr, pt.tooltip_lines, 22.0))

        crosshair = Quartz.CALayer.layer()
        crosshair.setFrame_(_rect(ox, 0, 1, ph))
        crosshair.setHidden_(True)
        self._crosshair = self._add_layer(crosshair, "crosshair", "bg", "crosshair")

    def _build_labels(self) -> None:
        geom = self.geometry
        if geom is None:
            return
        ox = self._y_axis_width
        xr = self._x_ratio()
        cap_h = T.role_size("caption") + 6
        font = T.label_font(role="caption", numeric=True)
        for text, y in geom.y_ticks:
            lbl = A.NSTextField.labelWithString_(text)
            lbl.setFont_(font)
            lbl.setTextColor_(T.SECONDARY)
            lbl.setAlignment_(A.NSTextAlignmentRight)
            lbl.setFrame_(_rect(0, max(0.0, min(geom.plot_height - cap_h, y - cap_h * 0.5)), ox - 6, cap_h))
            self.addSubview_(lbl)

        for x, text in geom.x_ticks:
            lbl = A.NSTextField.labelWithString_(text)
            lbl.setFont_(font)
            lbl.setTextColor_(T.SECONDARY)
            lbl.setAlignment_(A.NSTextAlignmentCenter)
            lbl.setMaximumNumberOfLines_(1)
            lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            lbl_w = max(46.0, float(lbl.intrinsicContentSize().width) + 8.0)
            lx = max(ox, min(self.frame().size.width - lbl_w, ox + x * xr - lbl_w * 0.5))
            lbl.setFrame_(_rect(lx, geom.plot_height + 2, lbl_w, cap_h))
            self.addSubview_(lbl)

        if geom.budget_y is not None and geom.budget_label:
            blbl = A.NSTextField.labelWithString_(geom.budget_label)
            blbl.setFont_(font)
            blbl.setTextColor_(T.tone("warning"))
            blbl.setAlignment_(A.NSTextAlignmentRight)
            blbl.setFrame_(_rect(ox + 4, max(0.0, geom.budget_y - cap_h), self._plot_width() - 8, cap_h))
            self.addSubview_(blbl)

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            for layer, role, mode in self._color_layers:
                if role == "token_cache_area":
                    color = T.metered_tone("token_cache").colorWithAlphaComponent_(0.12).CGColor()
                else:
                    color = _METERED_ROLE_COLORS.get(role, T.SECONDARY).CGColor()
                if mode == "bg":
                    layer.setBackgroundColor_(color)
                elif mode == "fill":
                    layer.setFillColor_(color)
                elif mode == "stroke":
                    layer.setStrokeColor_(color)
        finally:
            Quartz.CATransaction.commit()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()

    def viewDidMoveToWindow(self):
        super().viewDidMoveToWindow()
        T.apply_layer_scale(self.layer(), T.backing_scale(self))

    def viewDidChangeBackingProperties(self):
        super().viewDidChangeBackingProperties()
        T.apply_layer_scale(self.layer(), T.backing_scale(self))
        self.setNeedsDisplay_(True)

    def updateTrackingAreas(self):
        super().updateTrackingAreas()
        if self._tracking_area is not None:
            self.removeTrackingArea_(self._tracking_area)
        opts = (
            A.NSTrackingMouseMoved
            | A.NSTrackingMouseEnteredAndExited
            | A.NSTrackingActiveInKeyWindow
            | A.NSTrackingInVisibleRect
        )
        self._tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None
        )
        self.addTrackingArea_(self._tracking_area)

    def mouseMoved_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        if self.geometry is None or pt.y < 0 or pt.y > self.geometry.plot_height:
            self.hide_tooltip()
            return
        self.show_tooltip_at(pt.x)

    def mouseExited_(self, event):
        self.hide_tooltip()

    @python_method
    def show_tooltip_at(self, view_x: float) -> None:
        if not self._hover_targets or self.geometry is None:
            return
        ox = self._y_axis_width
        plot_x = view_x - ox
        if plot_x < 0 or plot_x > self._plot_width():
            self.hide_tooltip()
            return
        idx = min(range(len(self._hover_targets)), key=lambda i: abs(self._hover_targets[i][0] - plot_x))
        target_x, lines, hit_cap = self._hover_targets[idx]
        if abs(target_x - plot_x) > hit_cap:
            self.hide_tooltip()
            return
        cx = ox + target_x

        was_open = self._tooltip is not None
        old_cx = self._last_crosshair_x
        if self._crosshair is not None:
            Quartz.CATransaction.begin()
            Quartz.CATransaction.setDisableActions_(True)
            try:
                self._crosshair.setHidden_(False)
                self._crosshair.setFrame_(_rect(cx, 0, 1, self.geometry.plot_height))
            finally:
                Quartz.CATransaction.commit()
            if (was_open and old_cx is not None
                    and abs(cx - old_cx) > 0.5
                    and not M.prefers_reduced_motion()):
                M.animate_scalar(
                    self._crosshair, "position.x",
                    old_cx + 0.5, cx + 0.5,
                    0.085, M.curve_enter(), key="motion.crosshair",
                )
        self._last_crosshair_x = cx

        first_open = self._tooltip is None
        if self._tooltip is None:
            tip = T.SurfaceView.alloc().initWithFrame_(_rect(0, 0, 160, 48))
            tip.setWantsLayer_(True)
            tip.fill = "island"
            tip.corner = 8
            tip.border_role = "island"
            tip.border_width = 1.0
            lbl = A.NSTextField.wrappingLabelWithString_("")
            lbl.setFont_(T.label_font(role="caption", numeric=True))
            lbl.setTextColor_(T.TEXT)
            tip.addSubview_(lbl)
            tip._label = lbl
            self.addSubview_(tip)
            self._tooltip = tip

        if self._tooltip_index != idx:
            self._tooltip_index = idx
            attr_str = A.NSMutableAttributedString.alloc().init()
            head_font = T.label_font(12, bold=True, numeric=True)
            body_font = T.label_font(role="caption", numeric=True)
            for l_idx, line in enumerate(lines):
                chunk = line if l_idx == len(lines) - 1 else f"{line}\n"
                attrs = {
                    A.NSFontAttributeName: head_font if l_idx == 0 else body_font,
                    A.NSForegroundColorAttributeName: T.TEXT if l_idx == 0 else T.SECONDARY,
                }
                attr_str.appendAttributedString_(
                    F.NSAttributedString.alloc().initWithString_attributes_(chunk, attrs)
                )
            self._tooltip._label.setAttributedStringValue_(attr_str)
            bounds = attr_str.boundingRectWithSize_options_(
                F.NSMakeSize(220, 200),
                A.NSStringDrawingUsesLineFragmentOrigin | A.NSStringDrawingUsesFontLeading,
            )
            tw = min(230.0, max(110.0, bounds.size.width + 18.0))
            th = max(30.0, bounds.size.height + 12.0)
            tx = cx + 10.0
            if tx + tw > self.bounds().size.width - 4:
                tx = max(ox + 4, cx - tw - 10.0)
            self._tooltip.setFrame_(_rect(tx, 6.0, tw, th))
            self._tooltip._label.setFrame_(_rect(9.0, 6.0, tw - 18.0, th - 12.0))
            if first_open and not M.prefers_reduced_motion():
                M.animate_scalar(
                    self._tooltip.layer(), "opacity", 0.0, 1.0,
                    duration=0.125, timing_fn=M.curve_enter(), key="motion.tooltip",
                )

    @python_method
    def hide_tooltip(self) -> None:
        if self._crosshair is not None:
            self._crosshair.setHidden_(True)
        self._last_crosshair_x = None
        if self._tooltip is not None:
            self._tooltip.removeFromSuperview()
            self._tooltip = None
        self._tooltip_index = None
