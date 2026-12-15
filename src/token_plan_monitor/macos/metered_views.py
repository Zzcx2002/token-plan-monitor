"""Native AppKit/CALayer views for pay-as-you-go API monitoring on macOS.

Strictly adheres to the repository's native-layers rule:
- No ``drawRect_``, no ``NSBezierPath``: all bars, stacks, curves, and pills
  use ``CALayer`` / ``CAShapeLayer`` + ``CGPath``.
- All colors are dynamic ``NSColor`` pairs resolved inside ``updateLayer``.
- Animations follow Model-Layer-First and respect ``prefers_reduced_motion()``.
"""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz
from objc import python_method, super

from ..core.history_chart import Y_AXIS_WIDTH
from ..metered.chart import MeteredChartGeometry
from ..metered.models import ModelCostSummary
from . import motion as M
from . import theme as T
from .chart import parse_sort_key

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

_STACK_PALETTE = ("cost_official", "token_cache", "points", "cost_estimate", "token_reasoning")


def _rect(x: float, y: float, w: float, h: float):
    return F.NSMakeRect(x, y, w, h)


def rounded_bar_corner_radius(width: float, height: float) -> float:
    """Clamp rounded-bar corner radius so CGPathCreateWithRoundedRect never exceeds half-size."""
    return max(0.0, min(3.0, float(width) * 0.35, float(height) * 0.5))


class SegmentedPillView(T.SurfaceView):
    """Compact two-option pill switcher (``套餐 | 按量``) with GPU sliding thumb."""

    is_interactive_control = True

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.fill = "well-inset"
        self.corner = "pill"
        self.border_role = "hairline"
        self.border_width = 0.75
        self.setWantsLayer_(True)
        self._labels = ("套餐", "按量")
        self._selected = 0
        self._on_select = None

        self._thumb = T.SurfaceView.alloc().initWithFrame_(_rect(2, 2, 44, max(16, frame.size.height - 4)))
        self._thumb.setWantsLayer_(True)
        self._thumb.fill = "card"
        self._thumb.corner = "pill"
        self._thumb.border_role = "hairline"
        self._thumb.border_width = 0.5
        self.addSubview_(self._thumb)

        self._buttons = []
        for idx, title in enumerate(self._labels):
            btn = A.NSButton.buttonWithTitle_target_action_(title, self, "segmentTapped:")
            btn.setBordered_(False)
            btn.setTag_(idx)
            btn.setFont_(T.label_font(role="caption", bold=(idx == 0)))
            btn.setAccessibilityLabel_(f"切换到{title}视图")
            self.addSubview_(btn)
            self._buttons.append(btn)

        self._layout_segments(animate=False)
        return self

    def segmentTapped_(self, sender):
        idx = int(sender.tag())
        if idx == self._selected:
            return
        self.set_selected(idx, animate=True)
        if self._on_select is not None:
            self._on_select(idx)

    @python_method
    def configure(self, labels: tuple[str, str], selected: int, on_select) -> None:
        self._labels = labels
        self._on_select = on_select
        for idx, btn in enumerate(self._buttons):
            btn.setTitle_(labels[idx])
            btn.setAccessibilityLabel_(f"切换到{labels[idx]}视图")
        self.set_selected(selected, animate=False)

    @python_method
    def set_selected(self, index: int, *, animate: bool = False) -> None:
        index = 0 if index <= 0 else 1
        old_x = self._thumb.frame().origin.x
        self._selected = index
        self._layout_segments(animate=animate, from_x=old_x)

    @python_method
    def _layout_segments(self, *, animate: bool = False, from_x: float | None = None) -> None:
        size = self.bounds().size
        pad = 2.0
        seg_w = max(24.0, (size.width - pad * 2) / 2.0)
        seg_h = max(14.0, size.height - pad * 2)
        target_x = pad + self._selected * seg_w
        self._thumb.setFrame_(_rect(target_x, pad, seg_w, seg_h))
        for idx, btn in enumerate(self._buttons):
            btn.setFrame_(_rect(pad + idx * seg_w, pad, seg_w, seg_h))
            font = T.label_font(role="caption", bold=(idx == self._selected))
            color = T.TEXT if idx == self._selected else T.SECONDARY
            title = self._labels[idx] if idx < len(self._labels) else ""
            attr = F.NSAttributedString.alloc().initWithString_attributes_(
                title,
                {
                    A.NSFontAttributeName: font,
                    A.NSForegroundColorAttributeName: color,
                },
            )
            btn.setAttributedTitle_(attr)
        if animate and from_x is not None:
            M.animate_segment_slide(self._thumb.layer(), from_x, target_x)

    def setFrameSize_(self, size):
        super().setFrameSize_(size)
        self._layout_segments(animate=False)


class StackedBreakdownBar(A.NSView):
    """Horizontal stacked CALayer bar representing per-model cost proportions."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        root = self.layer()
        root.setMasksToBounds_(True)
        root.setCornerRadius_(frame.size.height / 2.0)
        root.setCornerCurve_(T.CORNER_CURVE)
        self._rows: tuple[ModelCostSummary, ...] = ()
        self._segments: list[tuple[object, str]] = []
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    @python_method
    def set_rows(self, rows: tuple[ModelCostSummary, ...]) -> None:
        self._rows = rows
        for layer, _ in self._segments:
            layer.removeFromSuperlayer()
        self._segments = []

        w = self.bounds().size.width
        h = self.bounds().size.height
        currencies = {r.currency for r in rows if r.cost > 0}
        use_tokens = len(currencies) > 1 or (
            not currencies and any(r.usage.total_tokens > 0 for r in rows)
        )
        non_zero = [
            r for r in rows
            if (r.usage.total_tokens if use_tokens else r.cost) > 0
        ]
        total = sum(
            (float(r.usage.total_tokens) if use_tokens else float(r.cost))
            for r in non_zero
        )
        if total <= 0 or w <= 0:
            self.setNeedsDisplay_(True)
            return

        x = 0.0
        gap = 1.5
        avail_w = max(1.0, w - gap * max(0, len(non_zero) - 1))
        for idx, row in enumerate(non_zero):
            val = float(row.usage.total_tokens) if use_tokens else float(row.cost)
            frac = val / total
            seg_w = max(3.0, avail_w * frac)
            if idx == len(non_zero) - 1:
                seg_w = max(2.0, w - x)
            seg = Quartz.CALayer.layer()
            seg.setFrame_(_rect(x, 0, seg_w, h))
            role = "grid" if row.is_other else _STACK_PALETTE[idx % len(_STACK_PALETTE)]
            self.layer().addSublayer_(seg)
            self._segments.append((seg, role))
            x += seg_w + gap
        self.setNeedsDisplay_(True)

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self.layer().setBackgroundColor_(T.RING_TRACK.CGColor())
            for seg, role in self._segments:
                color = _METERED_ROLE_COLORS.get(role, T.SECONDARY)
                seg.setBackgroundColor_(color.CGColor())
        finally:
            Quartz.CATransaction.commit()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()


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
        self._hover_targets: list[tuple[float, tuple[str, ...]]] = []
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

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._build_layers(animate=animate)
            self._build_labels()
        finally:
            Quartz.CATransaction.commit()

        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_(A.NSAccessibilityImageRole)
        self.setAccessibilityLabel_(f"按量监控{geometry.metric_key}图表")
        self.setNeedsDisplay_(True)

    def _plot_width(self) -> float:
        return max(0.0, self.frame().size.width - Y_AXIS_WIDTH)

    def _add_layer(self, layer, role: str, mode: str, name: str):
        layer.setName_(name)
        self.layer().addSublayer_(layer)
        self._color_layers.append((layer, role, mode))
        return layer

    def _build_layers(self, *, animate: bool = False) -> None:
        geom = self.geometry
        if geom is None:
            return
        pw = self._plot_width()
        ph = geom.plot_height

        for idx, (_lbl, y) in enumerate(geom.y_ticks):
            grid = Quartz.CALayer.layer()
            grid.setFrame_(_rect(Y_AXIS_WIDTH, y, pw, 1))
            self._add_layer(grid, "grid", "bg", f"grid-{idx}")

        if geom.budget_y is not None:
            bline = Quartz.CAShapeLayer.layer()
            bpath = Quartz.CGPathCreateMutable()
            Quartz.CGPathMoveToPoint(bpath, None, Y_AXIS_WIDTH, geom.budget_y)
            Quartz.CGPathAddLineToPoint(bpath, None, Y_AXIS_WIDTH + pw, geom.budget_y)
            bline.setPath_(bpath)
            bline.setLineWidth_(1.2)
            bline.setLineDashPattern_([5, 4])
            bline.setFillColor_(None)
            self._add_layer(bline, "budget", "stroke", "budget-line")

        if geom.metric_key == "cost":
            for idx, bar in enumerate(geom.cost_bars):
                if bar.height <= 0:
                    continue
                shape = Quartz.CAShapeLayer.layer()
                corner_r = rounded_bar_corner_radius(bar.width, bar.height)
                bpath = Quartz.CGPathCreateWithRoundedRect(
                    _rect(Y_AXIS_WIDTH + bar.x, bar.y, bar.width, bar.height),
                    corner_r,
                    corner_r,
                    None,
                )
                shape.setPath_(bpath)
                if bar.style == "estimated":
                    # Dual-encoding: dashed amber border + soft tint fill for estimated spend
                    shape.setLineWidth_(1.25)
                    shape.setLineDashPattern_([3, 2])
                    self._add_layer(shape, "cost_estimate_tint", "fill", f"cost-fill-{idx}")
                    self._color_layers.append((shape, "cost_estimate", "stroke"))
                else:
                    shape.setLineWidth_(0.0)
                    self._add_layer(shape, "cost_official", "fill", f"cost-bar-{idx}")
                self._hover_targets.append((bar.x + bar.width * 0.5, bar.tooltip_lines))

        elif geom.metric_key == "tokens":
            for idx, tbar in enumerate(geom.token_bars):
                for l_idx, (layer_key, sy, sh) in enumerate(tbar.segments):
                    seg = Quartz.CALayer.layer()
                    seg.setFrame_(_rect(Y_AXIS_WIDTH + tbar.x, sy, tbar.width, sh))
                    seg.setCornerRadius_(1.5)
                    role = _TOKEN_LAYER_ROLES.get(layer_key, "cost_official")
                    self._add_layer(seg, role, "bg", f"tok-{idx}-{l_idx}")
                if tbar.total_tokens > 0:
                    self._hover_targets.append((tbar.x + tbar.width * 0.5, tbar.tooltip_lines))

        elif geom.metric_key == "cache_rate" and len(geom.rate_points) >= 1:
            if len(geom.rate_points) >= 2:
                path = Quartz.CGPathCreateMutable()
                first = geom.rate_points[0]
                Quartz.CGPathMoveToPoint(path, None, Y_AXIS_WIDTH + first.x, first.y)
                for pt in geom.rate_points[1:]:
                    Quartz.CGPathAddLineToPoint(path, None, Y_AXIS_WIDTH + pt.x, pt.y)
                line = Quartz.CAShapeLayer.layer()
                line.setPath_(path)
                line.setLineWidth_(2.0)
                line.setLineJoin_(Quartz.kCALineJoinRound)
                line.setLineCap_(Quartz.kCALineCapRound)
                line.setFillColor_(None)
                self._add_layer(line, "token_cache", "stroke", "cache-series")
                if animate and not M.prefers_reduced_motion():
                    M.animate_stroke_draw(line, 0.0, 1.0, duration=M.DUR_DATA, key="motion.chart-draw")
            for idx, pt in enumerate(geom.rate_points):
                dot = Quartz.CALayer.layer()
                dot.setFrame_(_rect(Y_AXIS_WIDTH + pt.x - 3.5, pt.y - 3.5, 7.0, 7.0))
                dot.setCornerRadius_(3.5)
                self._add_layer(dot, "token_cache", "bg", f"cache-dot-{idx}")
                self._hover_targets.append((pt.x, pt.tooltip_lines))

        crosshair = Quartz.CALayer.layer()
        crosshair.setFrame_(_rect(Y_AXIS_WIDTH, 0, 1, ph))
        crosshair.setHidden_(True)
        self._crosshair = self._add_layer(crosshair, "crosshair", "bg", "crosshair")

    def _build_labels(self) -> None:
        geom = self.geometry
        if geom is None:
            return
        cap_h = T.role_size("caption") + 6
        font = T.label_font(role="caption", numeric=True)
        for text, y in geom.y_ticks:
            lbl = A.NSTextField.labelWithString_(text)
            lbl.setFont_(font)
            lbl.setTextColor_(T.SECONDARY)
            lbl.setAlignment_(A.NSTextAlignmentRight)
            lbl.setFrame_(_rect(0, max(0.0, min(geom.plot_height - cap_h, y - cap_h * 0.5)), Y_AXIS_WIDTH - 6, cap_h))
            self.addSubview_(lbl)

        for x, text in geom.x_ticks:
            lbl = A.NSTextField.labelWithString_(text)
            lbl.setFont_(font)
            lbl.setTextColor_(T.SECONDARY)
            lbl.setAlignment_(A.NSTextAlignmentCenter)
            lbl.setMaximumNumberOfLines_(1)
            lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            lbl_w = max(46.0, float(lbl.intrinsicContentSize().width) + 8.0)
            lx = max(Y_AXIS_WIDTH, min(self.frame().size.width - lbl_w, Y_AXIS_WIDTH + x - lbl_w * 0.5))
            lbl.setFrame_(_rect(lx, geom.plot_height + 2, lbl_w, cap_h))
            self.addSubview_(lbl)

        if geom.budget_y is not None and geom.budget_label:
            blbl = A.NSTextField.labelWithString_(geom.budget_label)
            blbl.setFont_(font)
            blbl.setTextColor_(T.tone("warning"))
            blbl.setAlignment_(A.NSTextAlignmentRight)
            blbl.setFrame_(_rect(Y_AXIS_WIDTH + 4, max(0.0, geom.budget_y - cap_h), self._plot_width() - 8, cap_h))
            self.addSubview_(blbl)

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            for layer, role, mode in self._color_layers:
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
        plot_x = view_x - Y_AXIS_WIDTH
        if plot_x < 0 or plot_x > self._plot_width():
            self.hide_tooltip()
            return
        idx = min(range(len(self._hover_targets)), key=lambda i: abs(self._hover_targets[i][0] - plot_x))
        target_x, lines = self._hover_targets[idx]
        cx = Y_AXIS_WIDTH + target_x

        if self._crosshair is not None:
            Quartz.CATransaction.begin()
            Quartz.CATransaction.setDisableActions_(True)
            try:
                self._crosshair.setHidden_(False)
                self._crosshair.setFrame_(_rect(cx, 0, 1, self.geometry.plot_height))
            finally:
                Quartz.CATransaction.commit()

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
            text = "\n".join(lines)
            self._tooltip._label.setStringValue_(text)
            bounds = self._tooltip._label.attributedStringValue().boundingRectWithSize_options_(
                F.NSMakeSize(220, 200),
                A.NSStringDrawingUsesLineFragmentOrigin | A.NSStringDrawingUsesFontLeading,
            )
            tw = min(230.0, max(110.0, bounds.size.width + 18.0))
            th = max(30.0, bounds.size.height + 12.0)
            tx = cx + 10.0
            if tx + tw > self.bounds().size.width - 4:
                tx = max(Y_AXIS_WIDTH + 4, cx - tw - 10.0)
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
        if self._tooltip is not None:
            self._tooltip.removeFromSuperview()
            self._tooltip = None
        self._tooltip_index = None


class MeteredTableDataSource(F.NSObject):
    """NSTableView data source for the accessible metered chart table."""

    def initWithRows_(self, rows):
        self = super().init()
        if self is None:
            return None
        self.rows = list(rows)
        return self

    def numberOfRowsInTableView_(self, table):
        return len(self.rows)

    def _cell_value(self, item, ident: str) -> str:
        if ident == "bucket":
            return item.bucket_label
        if ident == "source":
            return item.source_label
        if ident == "cost":
            return item.cost_text
        if ident == "tokens":
            return item.tokens_text
        return item.cache_text

    def tableView_objectValueForTableColumn_row_(self, table, column, row):
        if row < 0 or row >= len(self.rows):
            return ""
        item = self.rows[row]
        ident = str(column.identifier())
        return self._cell_value(item, ident)

    def tableView_sortDescriptorsDidChange_(self, table, old_descriptors):
        descs = list(table.sortDescriptors() or ())
        if not descs:
            return
        desc = descs[0]
        key = str(desc.key())
        ascending = bool(desc.ascending())
        self.rows.sort(
            key=lambda item: parse_sort_key(self._cell_value(item, key)),
            reverse=not ascending,
        )
        table.reloadData()


class CopyPillButton(A.NSButton):
    """Action button with in-place ``已复制 ✓`` confirmation (reverts after 1.4s)."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self._default_title = "复制"
        self._copy_text = ""
        self._timer = None
        return self

    def viewWillMoveToWindow_(self, new_window):
        if new_window is None and getattr(self, "_timer", None) is not None:
            self._timer.invalidate()
            self._timer = None
        super().viewWillMoveToWindow_(new_window)

    @python_method
    def configure(self, title: str, copy_text) -> None:
        self._default_title = title
        self._copy_text = copy_text
        self.setTitle_(title)
        self.setTarget_(self)
        self.setAction_("copyPressed:")

    def copyPressed_(self, sender):
        text = self._copy_text() if callable(self._copy_text) else self._copy_text
        if not text:
            return
        pb = A.NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(text, A.NSPasteboardTypeString)
        self.setTitle_("已复制 ✓")
        M.animate_scale_release(self.layer(), from_scale=0.97)
        if self._timer is not None:
            self._timer.invalidate()
        self._timer = F.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1.4, self, "revertTitle:", None, False
        )

    def revertTitle_(self, timer):
        self._timer = None
        self.setTitle_(self._default_title)
