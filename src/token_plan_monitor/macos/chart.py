"""History chart rendering: CAShapeLayer + CGPath line/area geometry.

Declarative layer geometry only -- no ``drawRect_``, no ``NSBezierPath`` (the
theme rule, clarified for exactly this module). All Cocoa objects are owned
and mutated on the main thread. The details-style document is rebuilt from
scratch on every render/resize, so chart views are discarded wholesale:
tracking areas re-register through ``updateTrackingAreas`` and implicit path
animations are suppressed at construction, which is what keeps a refresh from
re-playing the curve.

Appearance follows the SurfaceView pattern: every colored layer is registered
with a role, and ``updateLayer`` re-resolves the dynamic NSColor to a CGColor
with the view's effective appearance current.
"""
from __future__ import annotations

import re

import AppKit as A
import Foundation as F
import Quartz
from objc import python_method, super

from ..core.history_chart import (
    Y_AXIS_WIDTH,
    ChartGeometry,
    nearest_sample,
    x_scale,
    y_scale,
)
from ..core.presentation import (
    HISTORY_RESET_LABEL,
    format_number,
    history_axis_time,
    history_chart_accessibility,
    history_table_time,
    history_threshold_label,
    history_tooltip_lines,
    remaining_percent,
)
from . import motion as M
from . import theme as T

# Role -> dynamic color. Resolved inside updateLayer, never at build time.
_ROLE_COLORS = {
    "series": T.tone("info"),
    "series-fill": T.tone("info"),
    "area": T.CHART_AREA,
    "grid": T.CHART_GRID,
    "reset": T.CHART_GRID,
    "threshold": T.tone("warning"),
    "crosshair": T.SECONDARY,
    "ring": T.CARD,
}
# Role -> the CGColor attribute it paints.
_ROLE_ATTRS = {
    "series": ("strokeColor",),
    "series-fill": ("backgroundColor",),
    "area": ("fillColor",),
    "grid": ("backgroundColor",),
    "reset": ("backgroundColor",),
    "threshold": ("strokeColor",),
    "crosshair": ("backgroundColor",),
    "ring": ("backgroundColor",),
}


def _rect(x, y, w, h):
    return F.NSMakeRect(x, y, w, h)


def _text_width(text, font):
    return F.NSString.stringWithString_(text).sizeWithAttributes_(
        {A.NSFontAttributeName: font}).width


def _axis_label(parent, text, x, y, width, *, align="left", color=None, name=None):
    """A single-line axis/annotation label. Non-wrapping: the chart measures
    its own geometry, and a wrapped tick would collide with the plot."""
    view = A.NSTextField.labelWithString_(text)
    font = T.label_font(role="caption", numeric=True)
    view.setFont_(font)
    view.setTextColor_(color or T.SECONDARY)
    if align == "right":
        view.setAlignment_(A.NSTextAlignmentRight)
    elif align == "center":
        view.setAlignment_(A.NSTextAlignmentCenter)
    view.setFrame_(_rect(x, y, width, T.role_size("caption") + 6))
    if name is not None:
        view.setIdentifier_(name)
    parent.addSubview_(view)
    return view


class ChartView(A.NSView):
    """One window's used-percent curve over the selected range.

    Frame height is PLOT_HEIGHT + X_AXIS_HEIGHT; the plot origin sits at
    (Y_AXIS_WIDTH, 0) so the y-axis gutter lives inside the same view.
    """

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    def initWithFrame_(self, frame):
        self = super(ChartView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self.geometry = None
        self.unit_label = ""
        self._color_layers = []   # (layer, role) pairs re-resolved on appearance
        self._series_layers = []
        self._area_layers = []
        self._endpoint_layers = []
        self._crosshair = None
        self._last_crosshair_x = None
        self._tooltip = None
        self._tooltip_sample = None
        self._tooltip_plot_width = None
        self._tracking_area = None
        return self

    # --- construction --------------------------------------------------------

    @python_method
    def set_chart(self, geometry: ChartGeometry, unit_label: str, *, animate: bool = False) -> None:
        self.geometry = geometry
        self.unit_label = unit_label
        for layer in list(self.layer().sublayers() or []):
            layer.removeFromSuperlayer()
        for view in list(self.subviews()):
            view.removeFromSuperview()
        self._color_layers = []
        self._series_layers = []
        self._area_layers = []
        self._endpoint_layers = []
        self._crosshair = None
        self._last_crosshair_x = None
        self._tooltip = None
        self._tooltip_sample = None
        self._tooltip_plot_width = None
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._build_layers()
            self._build_labels()
            T.apply_layer_scale(self.layer(), T.backing_scale(self))
        finally:
            Quartz.CATransaction.commit()
        if animate and not M.prefers_reduced_motion():
            for line in self._series_layers:
                M.animate_stroke_draw(line, 0.0, 1.0, duration=M.DUR_DATA, key="motion.chart-draw")
            for area in self._area_layers:
                M.animate_scalar(area, "opacity", 0.0, 1.0, M.DUR_MOVE,
                                 M.curve_enter(), delay=0.05, key="motion.chart-area")
            for endpoint in self._endpoint_layers:
                M.animate_entrance(endpoint, from_scale=0.6, fade=True,
                                   duration=M.DUR_STANDARD, key="motion.chart-endpoint")
        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_(A.NSAccessibilityImageRole)
        self.setAccessibilityLabel_(
            history_chart_accessibility(geometry.kind, geometry.latest, geometry.range_key))
        self.setNeedsDisplay_(True)

    @python_method
    def _add_layer(self, layer, role, name):
        layer.setName_(name)
        self.layer().addSublayer_(layer)
        self._color_layers.append((layer, role))
        return layer

    @python_method
    def _plot_width(self):
        return max(0.0, self.frame().size.width - Y_AXIS_WIDTH)

    @python_method
    def _build_layers(self):
        geometry = self.geometry
        plot_width = self._plot_width()
        plot_height = geometry.plot_height
        # Grid: solid hairlines at 0 / 50 / 100, recessive by design.
        for percent, y in geometry.y_ticks:
            grid = Quartz.CALayer.alloc().init()
            grid.setFrame_(_rect(Y_AXIS_WIDTH, y, plot_width, 1))
            self._add_layer(grid, "grid", f"grid-{percent:.0f}")
        # One line + area pair per cycle; the path NEVER crosses a reset.
        for index, cycle in enumerate(geometry.cycles):
            if len(cycle.points) < 2:
                continue
            path = Quartz.CGPathCreateMutable()
            first = cycle.points[0]
            Quartz.CGPathMoveToPoint(path, None, Y_AXIS_WIDTH + first[0], first[1])
            for x, y in cycle.points[1:]:
                Quartz.CGPathAddLineToPoint(path, None, Y_AXIS_WIDTH + x, y)
            area_path = Quartz.CGPathCreateMutableCopy(path)
            last = cycle.points[-1]
            Quartz.CGPathAddLineToPoint(area_path, None, Y_AXIS_WIDTH + last[0], plot_height)
            Quartz.CGPathAddLineToPoint(area_path, None, Y_AXIS_WIDTH + first[0], plot_height)
            Quartz.CGPathCloseSubpath(area_path)
            area = Quartz.CAShapeLayer.alloc().init()
            area.setPath_(area_path)
            area.setFillColor_(T.CHART_AREA.CGColor())
            area.setStrokeColor_(None)
            self._add_layer(area, "area", f"area-{index}")
            self._area_layers.append(area)
            line = Quartz.CAShapeLayer.alloc().init()
            line.setPath_(path)
            line.setLineWidth_(2)
            line.setLineJoin_(Quartz.kCALineJoinRound)
            line.setLineCap_(Quartz.kCALineCapRound)
            line.setStrokeColor_(T.tone("info").CGColor())
            line.setFillColor_(None)
            self._add_layer(line, "series", f"series-{index}")
            self._series_layers.append(line)
        # Alert threshold: a dashed reference line (dashes read "threshold",
        # which is exactly what it is -- the solid grid never dashes).
        threshold = Quartz.CAShapeLayer.alloc().init()
        threshold_path = Quartz.CGPathCreateMutable()
        Quartz.CGPathMoveToPoint(threshold_path, None, Y_AXIS_WIDTH, geometry.threshold_y)
        Quartz.CGPathAddLineToPoint(threshold_path, None, Y_AXIS_WIDTH + plot_width,
                                    geometry.threshold_y)
        threshold.setPath_(threshold_path)
        threshold.setLineWidth_(1)
        threshold.setLineDashPattern_([5, 4])
        threshold.setStrokeColor_(T.tone("warning").CGColor())
        threshold.setFillColor_(None)
        self._add_layer(threshold, "threshold", "threshold")
        # Reset hairlines, density-gated by the pure module.
        for index, (x, _show) in enumerate(geometry.reset_marks):
            mark = Quartz.CALayer.alloc().init()
            mark.setFrame_(_rect(Y_AXIS_WIDTH + x, 0, 1, plot_height))
            self._add_layer(mark, "reset", f"reset-{index}")
        # Endpoint: >=8px dot with a 2px surface ring, the one direct label.
        if geometry.latest is not None:
            x = Y_AXIS_WIDTH + x_scale(
                geometry.latest.queried_at, geometry.range_start, geometry.range_end, plot_width)
            y = y_scale(remaining_percent(geometry.latest.used_percent), plot_height)
            ring = Quartz.CALayer.alloc().init()
            ring.setFrame_(_rect(x - 6, y - 6, 12, 12))
            ring.setCornerRadius_(6)
            self._add_layer(ring, "ring", "endpoint-ring")
            self._endpoint_layers.append(ring)
            dot = Quartz.CALayer.alloc().init()
            dot.setFrame_(_rect(x - 4, y - 4, 8, 8))
            dot.setCornerRadius_(4)
            self._add_layer(dot, "series-fill", "endpoint")
            self._endpoint_layers.append(dot)
        # Crosshair: hidden until hover; the whole plot width is the hit target.
        crosshair = Quartz.CALayer.alloc().init()
        crosshair.setFrame_(_rect(Y_AXIS_WIDTH, 0, 1, plot_height))
        crosshair.setHidden_(True)
        self._crosshair = self._add_layer(crosshair, "crosshair", "crosshair")

    @python_method
    def _build_labels(self):
        geometry = self.geometry
        plot_width = self._plot_width()
        plot_height = geometry.plot_height
        view_width = self.frame().size.width
        caption_height = T.role_size("caption") + 6
        # Y ticks right-aligned in the gutter, clamped inside the view.
        for percent, y in geometry.y_ticks:
            label_y = max(0.0, min(y - caption_height / 2, self.frame().size.height - caption_height))
            _axis_label(self, f"{percent:.0f}", 0, label_y, Y_AXIS_WIDTH - 6,
                        align="right", name=f"ytick-{percent:.0f}")
        # X ticks centered on their time, clamped so edge labels never clip.
        for index, (x, moment) in enumerate(geometry.x_ticks):
            text = history_axis_time(moment, geometry.range_key)
            width = _text_width(text, T.label_font(role="caption", numeric=True)) + 4
            center = Y_AXIS_WIDTH + x
            left = max(Y_AXIS_WIDTH, min(center - width / 2, view_width - width))
            _axis_label(self, text, left, plot_height + 2, width,
                        align="center", name=f"xtick-{index}")
        # Reset captions live inside the plot's bottom edge so they never
        # collide with the x-axis band; only shown where spacing allows.
        # Right-aligned LEFT of the hairline: the new cycle's line starts at
        # the mark and rises right, while left of it only the previous
        # cycle's 10% wash reaches the bottom -- text stays off the line.
        for index, (x, show) in enumerate(geometry.reset_marks):
            if not show:
                continue
            width = _text_width(HISTORY_RESET_LABEL, T.label_font(role="caption")) + 4
            left = max(Y_AXIS_WIDTH, Y_AXIS_WIDTH + x - width - 3)
            _axis_label(self, HISTORY_RESET_LABEL, left, plot_height - caption_height - 2,
                        width, align="right", name=f"reset-caption-{index}")
        # The single direct value label: the latest sample, beside its dot.
        # Compute endpoint geometry first so threshold-label avoids overlap.
        endpoint_geom = None
        if geometry.latest is not None:
            remaining = remaining_percent(geometry.latest.used_percent)
            ep_text = f"{remaining:.1f}%"
            ep_font = T.label_font(role="caption", bold=True, numeric=True)
            ep_width = _text_width(ep_text, ep_font) + 4
            cx = Y_AXIS_WIDTH + x_scale(
                geometry.latest.queried_at, geometry.range_start, geometry.range_end, plot_width)
            cy = y_scale(remaining, plot_height)
            ep_left = cx + 8 if cx + 8 + ep_width <= view_width else max(Y_AXIS_WIDTH, cx - ep_width - 8)
            # Above the dot, never centered on the line it names; a dot at the
            # very top flips the label below instead of clipping it.
            ep_top = cy - caption_height - 4
            if ep_top < 0:
                ep_top = min(cy + 8, plot_height - caption_height)
            ep_right_edge = max(cx + 6.0, ep_left + ep_width)
            endpoint_geom = (cx, cy, ep_left, ep_top, ep_width, ep_text, ep_font, ep_right_edge)

        # Threshold label: text wears a text token, never the series color.
        text = history_threshold_label(geometry.threshold_percent)
        font = T.label_font(role="caption", numeric=True)
        width = _text_width(text, font) + 4
        left = max(Y_AXIS_WIDTH, view_width - width - 2)
        above_y = max(0.0, geometry.threshold_y - caption_height - 1)
        below_y = min(max(0.0, plot_height - caption_height), geometry.threshold_y + 3.0)
        top = above_y
        if endpoint_geom is not None:
            _cx, cy, _ep_left, ep_top, _ep_width, _ep_text, _ep_font, ep_right_edge = endpoint_geom
            near_right = ep_right_edge >= view_width - width - 6.0
            if near_right:
                min_gap = caption_height + 1.0
                above_center = above_y + caption_height * 0.5
                if abs(above_center - ep_top) < min_gap or abs(above_center - cy) < min_gap:
                    cand_below = min(max(0.0, plot_height - caption_height), max(below_y, cy + 8.0))
                    cand_high = max(0.0, min(ep_top, cy) - caption_height - 4.0)
                    candidates = (above_y, below_y, cand_below, cand_high)
                    top = max(
                        candidates,
                        key=lambda y_pos: min(
                            abs((y_pos + caption_height * 0.5) - ep_top),
                            abs((y_pos + caption_height * 0.5) - cy),
                        ),
                    )
        _axis_label(self, text, left, top, width, align="right", name="threshold-label")
        if endpoint_geom is not None:
            _cx, _cy, ep_left, ep_top, ep_width, ep_text, ep_font, _ep_right_edge = endpoint_geom
            view = _axis_label(self, ep_text, ep_left, ep_top, ep_width, color=T.TEXT, name="endpoint-label")
            view.setFont_(ep_font)

    # --- appearance ----------------------------------------------------------

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            for layer, role in self._color_layers:
                color = _ROLE_COLORS[role].CGColor()
                for attr in _ROLE_ATTRS[role]:
                    if attr == "backgroundColor":
                        layer.setBackgroundColor_(color)
                    elif attr == "strokeColor":
                        layer.setStrokeColor_(color)
                    else:
                        layer.setFillColor_(color)
        finally:
            Quartz.CATransaction.commit()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super(ChartView, self).viewDidChangeEffectiveAppearance()

    def viewDidMoveToWindow(self):
        super(ChartView, self).viewDidMoveToWindow()
        T.apply_layer_scale(self.layer(), T.backing_scale(self))

    def viewDidChangeBackingProperties(self):
        super(ChartView, self).viewDidChangeBackingProperties()
        T.apply_layer_scale(self.layer(), T.backing_scale(self))
        self.setNeedsDisplay_(True)

    # --- hover ---------------------------------------------------------------

    def updateTrackingAreas(self):
        if self._tracking_area is not None:
            self.removeTrackingArea_(self._tracking_area)
        self._tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(),
            A.NSTrackingMouseEnteredAndExited
            | A.NSTrackingMouseMoved
            | A.NSTrackingActiveInKeyWindow
            | A.NSTrackingInVisibleRect,
            self, None)
        self.addTrackingArea_(self._tracking_area)
        super(ChartView, self).updateTrackingAreas()

    def mouseMoved_(self, event):
        if self.geometry is None:
            return
        point = self.convertPoint_fromView_(event.locationInWindow(), None)
        x_plot = point.x - Y_AXIS_WIDTH
        if 0 <= x_plot <= self._plot_width() and 0 <= point.y <= self.geometry.plot_height:
            self.show_tooltip_at(x_plot)
        else:
            self.hide_tooltip()

    def mouseExited_(self, event):
        self.hide_tooltip()

    @python_method
    def tooltip_lines_at(self, x_plot: float) -> tuple[str, ...] | None:
        """Pure readout for the crosshair position (smoke calls this directly)."""
        if self.geometry is None:
            return None
        sample = nearest_sample(self.geometry, x_plot)
        if sample is None:
            return None
        return history_tooltip_lines(sample, self.unit_label)

    @python_method
    def show_tooltip_at(self, x_plot: float) -> None:
        if self.geometry is None:
            self.hide_tooltip()
            return
        # One snap lookup per move (tooltip_lines_at used to repeat it).
        sample = nearest_sample(self.geometry, x_plot)
        if sample is None:
            self.hide_tooltip()
            return
        lines = history_tooltip_lines(sample, self.unit_label)
        plot_width = self._plot_width()
        crosshair_x = Y_AXIS_WIDTH + x_scale(
            sample.queried_at, self.geometry.range_start, self.geometry.range_end, plot_width)
        was_open = self._tooltip is not None
        old_crosshair_x = self._last_crosshair_x
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._crosshair.setFrame_(_rect(crosshair_x, 0, 1, self.geometry.plot_height))
            self._crosshair.setHidden_(False)
        finally:
            Quartz.CATransaction.commit()
        if (was_open and old_crosshair_x is not None
                and abs(crosshair_x - old_crosshair_x) > 0.5
                and not M.prefers_reduced_motion()):
            M.animate_scalar(self._crosshair, "position.x",
                             old_crosshair_x + 0.5, crosshair_x + 0.5,
                             0.07, M.curve_enter(), key="motion.crosshair")
        self._last_crosshair_x = crosshair_x
        if (self._tooltip is not None and sample == self._tooltip_sample
                and plot_width == self._tooltip_plot_width):
            # Same snapped sample at the same width: the panel already shows
            # these lines here. Rebuilding the view tree on every mouse event
            # was the hover-path cost; the crosshair above still tracks live.
            return
        self._remove_tooltip()
        # Value leads (13 semibold), labels follow (caption) -- the legend's
        # hierarchy inverted, because here the reader wants the number.
        fonts = [T.label_font(13, bold=True, numeric=True)] + [
            T.label_font(role="caption", numeric=True)] * (len(lines) - 1)
        pad_x, pad_y, gap = 8, 6, 2
        width = max(_text_width(text, font) for text, font in zip(lines, fonts)) + 2 * pad_x
        heights = [font.pointSize() + 4 for font in fonts]
        height = sum(heights) + gap * (len(lines) - 1) + 2 * pad_y
        left = crosshair_x + 8
        if left + width > self.frame().size.width - 4:
            left = crosshair_x - width - 8
        left = max(Y_AXIS_WIDTH + 4, left)
        panel = T.surface(self, left, 4, width, height, fill="card",
                          corner=T.RADIUS_FIELD, behind=False,
                          border="hairline", border_width=1.0)
        panel.setIdentifier_("chart-tooltip")
        y = pad_y
        for index, (text, font) in enumerate(zip(lines, fonts)):
            view = A.NSTextField.labelWithString_(text)
            view.setFont_(font)
            view.setTextColor_(T.TEXT if index == 0 else T.SECONDARY)
            view.setFrame_(_rect(pad_x, y, width - 2 * pad_x, heights[index]))
            panel.addSubview_(view)
            y += heights[index] + gap
        if not was_open:
            anchor_x = 0.0 if left > crosshair_x else 1.0
            M.animate_entrance(M.ensure_layer(panel), from_scale=0.96, fade=True,
                               duration=M.DUR_PRESS, anchor=(anchor_x, 0.25),
                               key="motion.tooltip")
        self._tooltip = panel
        self._tooltip_sample = sample
        self._tooltip_plot_width = plot_width

    @python_method
    def hide_tooltip(self) -> None:
        if self._crosshair is not None:
            self._crosshair.setHidden_(True)
        self._last_crosshair_x = None
        self._remove_tooltip()

    @python_method
    def _remove_tooltip(self):
        if self._tooltip is not None:
            self._tooltip.removeFromSuperview()
            self._tooltip = None
        self._tooltip_sample = None
        self._tooltip_plot_width = None

    @python_method
    def chart_layers(self) -> list:
        """Direct sublayers for smoke assertions (by name, never color reads)."""
        return list(self.layer().sublayers() or [])


_NUMERIC_SORT_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+))\s*([kmbKMB%])?\s*$"
)
_UNIT_MULTIPLIERS = {"k": 1_000.0, "m": 1_000_000.0, "b": 1_000_000_000.0}
_CURRENCY_PREFIX_RE = re.compile(r"^\s*(?:[≈~]\s*)?(?:(?:CNY|USD|EUR|GBP|[¥$€£])\s*)?", re.IGNORECASE)


def parse_sort_key(text: str) -> tuple[int, float, str]:
    """Parse table cell display text into a comparable (kind, numeric, text) key."""
    raw = str(text or "").strip()
    if not raw or raw in ("—", "-"):
        return (2, 0.0, "")
    candidate = raw.split(" / ", 1)[0]
    candidate = _CURRENCY_PREFIX_RE.sub("", candidate).strip()
    m = _NUMERIC_SORT_RE.match(candidate)
    if m:
        num = float(m.group(1).replace(",", ""))
        suffix = (m.group(2) or "").lower()
        if suffix in _UNIT_MULTIPLIERS:
            num *= _UNIT_MULTIPLIERS[suffix]
        return (0, num, "")
    return (1, 0.0, raw.casefold())


class HistoryTableDataSource(F.NSObject):
    """Cell-based NSTableView source for the 数据列表 disclosure: the chart's
    table twin, so no value is reachable only through a tooltip."""

    def initWithRows_columns_(self, rows, columns):
        self = super(HistoryTableDataSource, self).init()
        if self is None:
            return None
        self._rows = list(rows)
        self._columns = tuple(columns)
        return self

    def numberOfRowsInTableView_(self, table):
        return len(self._rows)

    def _cell_value(self, entry, key: str) -> str:
        if key == "time":
            return history_table_time(entry.queried_at)
        if key == "remaining":
            return f"{remaining_percent(entry.used_percent):.1f}%"
        if key == "percent":
            return f"{entry.used_percent:.1f}%"
        if key == "absolute":
            if entry.quota is None or entry.used is None:
                return "—"
            return f"{format_number(entry.used)} / {format_number(entry.quota)}"
        return ""

    def tableView_objectValueForTableColumn_row_(self, table, column, row):
        if row < 0 or row >= len(self._rows):
            return ""
        entry = self._rows[row]
        key = str(column.identifier())
        return self._cell_value(entry, key)

    def tableView_sortDescriptorsDidChange_(self, table, old_descriptors):
        descs = list(table.sortDescriptors() or ())
        if not descs:
            return
        desc = descs[0]
        key = str(desc.key())
        ascending = bool(desc.ascending())
        if key == "time":
            self._rows.sort(key=lambda e: e.queried_at, reverse=not ascending)
        else:
            keyed = [(parse_sort_key(self._cell_value(e, key)), e) for e in self._rows]
            present = [pair for pair in keyed if pair[0][0] != 2]
            missing = [pair[1] for pair in keyed if pair[0][0] == 2]
            present.sort(key=lambda pair: pair[0], reverse=not ascending)
            self._rows = [pair[1] for pair in present] + missing
        table.reloadData()
