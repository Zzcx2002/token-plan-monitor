"""Native AppKit/CALayer views for live per-model Token Usage Statistics.

Strictly adheres to the repository's native-layers rule:
- Zero ``drawRect_``, zero ``NSBezierPath``: all bars, rings, crosshairs, and
  sparklines use ``CALayer`` / ``CAShapeLayer`` + ``CGPath``.
- Dynamic ``NSColor`` pairs resolved inside ``updateLayer``.
- Animations via ``macos.motion`` respecting ``prefers_reduced_motion()``.
"""
from __future__ import annotations

import math

import AppKit as A
import Quartz
from objc import python_method, super

from ..core.brand_icons import model_brand_icon
from ..metered.presentation import format_tokens
from ..metered.token_presentation import (
    ModelShareSegmentSpec,
    build_token_sparkline_geometry,
    format_pct,
)
from ..metered.token_stats import TokenStatsSnapshot
from . import motion as M
from . import theme as T
from .brand_icons import add_brand_icon
from .token_stats_card import (
    FourSegmentTokenBarView as FourSegmentTokenBarView,
)
from .token_stats_card import (
    TokenModelCardView as TokenModelCardView,
)
from .token_stats_card import (
    TokenStatsViewHelper as TokenStatsViewHelper,
)
from .token_stats_card import (
    _hide_floating_tooltip,
    _install_tracking_area,
    _show_floating_tooltip,
)
from .token_stats_card import (
    format_token_card_summary as format_token_card_summary,
)
from .widgets import SECONDARY, rect, text_label

__all__ = [
    "CacheHitRingView",
    "FourSegmentTokenBarView",
    "ModelShareBarView",
    "TokenModelCardView",
    "TokenSparklineView",
    "TokenStatsViewHelper",
    "format_token_card_summary",
]


class ModelShareBarView(A.NSView):
    """Clickable per-model proportion bar with inline legend."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self._segments: tuple[ModelShareSegmentSpec, ...] = ()
        self._on_select = None
        self._bar_track = Quartz.CALayer.layer()
        self._bar_track.setMasksToBounds_(True)
        self._bar_track.setCornerRadius_(5.0)
        self._bar_track.setCornerCurve_(T.CORNER_CURVE)
        self.layer().addSublayer_(self._bar_track)
        self._seg_layers: list[tuple[object, ModelShareSegmentSpec, float, float]] = []
        self._legend_views: list[object] = []
        self._legend_dots: list[tuple[object, str]] = []
        self._legend_rects: list[tuple[str, float, float, float, float]] = []
        self._last_render_key = None
        self._tracking_area = None
        self._hover_tooltip = None
        self._hover_tooltip_text = None
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    @python_method
    def preferred_height(self, width: float) -> float:
        non_zero = [s for s in self._segments if s.total_tokens > 0]
        shown = min(6, len(non_zero))
        if shown == 0:
            return 28.0
        cols = 3 if float(width) >= 380.0 else 2
        rows = (shown + cols - 1) // cols
        return 10.0 + 7.0 + rows * 17.0

    @python_method
    def set_segments(self, segments: tuple[ModelShareSegmentSpec, ...], *, on_select=None) -> None:
        self._on_select = on_select
        w = max(40.0, float(self.bounds().size.width))
        render_key = (tuple(segments), round(w))
        if getattr(self, "_last_render_key", None) == render_key:
            return
        self._last_render_key = render_key
        self._segments = tuple(segments)
        for layer, _, _, _ in self._seg_layers:
            layer.removeFromSuperlayer()
        self._seg_layers = []
        for view in self._legend_views:
            if hasattr(view, "removeFromSuperview"):
                view.removeFromSuperview()
            else:
                view.setHidden_(True)
        self._legend_views = []
        for dot, _ in self._legend_dots:
            dot.removeFromSuperlayer()
        self._legend_dots = []
        self._legend_rects = []

        w = max(40.0, float(self.bounds().size.width))
        bar_h = 10.0
        self._bar_track.setFrame_(rect(0.0, 0.0, w, bar_h))

        non_zero = [s for s in self._segments if s.total_tokens > 0]
        has_focus = any(s.is_focused for s in non_zero)
        gap = 1.5 if len(non_zero) > 1 else 0.0
        avail_w = max(1.0, w - gap * max(0, len(non_zero) - 1))

        x = 0.0
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            for idx, seg in enumerate(non_zero):
                seg_w = max(3.0, avail_w * seg.ratio)
                if idx == len(non_zero) - 1:
                    seg_w = max(2.0, w - x)
                layer = Quartz.CALayer.layer()
                layer.setFrame_(rect(x, 0.0, seg_w, bar_h))
                layer.setOpacity_(1.0 if (not has_focus or seg.is_focused) else 0.42)
                self._bar_track.addSublayer_(layer)
                self._seg_layers.append((layer, seg, x, x + seg_w))
                x += seg_w + gap
        finally:
            Quartz.CATransaction.commit()

        # Responsive 2-3 column wrapped legend showing up to 6 non-zero models
        shown = non_zero[:6]
        cols = 3 if w >= 380.0 else 2
        col_gap = 10.0
        col_w = max(80.0, (w - col_gap * (cols - 1)) / float(cols))
        row_h = 17.0
        for idx, seg in enumerate(shown):
            col = idx % cols
            row = idx // cols
            lx = col * (col_w + col_gap)
            ly = bar_h + 7.0 + row * row_h
            pct = format_pct(seg.ratio)
            txt = f"{seg.short_label} {pct}"
            icon_id = model_brand_icon(seg.model)
            prefix_w = 25.0 if icon_id else 11.0
            b_icon = add_brand_icon(self, icon_id, lx + 11.0, ly + 2.0, 11.0) if icon_id else None
            if icon_id and b_icon is None:
                prefix_w = 11.0
            elif b_icon is not None:
                if hasattr(b_icon, "setAlphaValue_"):
                    b_icon.setAlphaValue_(1.0 if (not has_focus or seg.is_focused) else 0.45)
                self._legend_views.append(b_icon)
            lbl_w = max(24.0, col_w - prefix_w)
            lbl = text_label(self, txt, lx + prefix_w, ly, lbl_w, size=10.5,
                             bold=seg.is_focused, color=T.TEXT if seg.is_focused else SECONDARY, numeric=True)
            lbl.setMaximumNumberOfLines_(1)
            lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            lbl.setFrame_(rect(lx + prefix_w, ly, lbl_w, 15.0))
            dot = Quartz.CALayer.layer()
            dot.setFrame_(rect(lx, ly + 4.0, 7.0, 7.0))
            dot.setCornerRadius_(3.5)
            dot.setOpacity_(1.0 if (not has_focus or seg.is_focused) else 0.45)
            self.layer().addSublayer_(dot)
            self._legend_dots.append((dot, seg.mac_color_key))
            self._legend_views.append(lbl)
            self._legend_rects.append((seg.model_key, lx, ly - 2.0, lx + col_w, ly + 15.0))

        pref_h = self.preferred_height(w)
        if abs(float(self.frame().size.height) - pref_h) > 0.5:
            self.setFrameSize_((self.frame().size.width, pref_h))

        self.setToolTip_(
            " · ".join(f"{s.short_label} {format_pct(s.ratio)}" for s in non_zero)
            if non_zero else "暂无模型占比"
        )
        T.apply_layer_scale(self.layer(), T.backing_scale(self))
        self.setNeedsDisplay_(True)

    def updateTrackingAreas(self):
        super().updateTrackingAreas()
        _install_tracking_area(self)

    def mouseMoved_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        seg_hit = None
        anchor_x = float(pt.x)
        if pt.y <= 14.0:
            for _, seg, x0, x1 in self._seg_layers:
                if x0 <= pt.x <= x1:
                    seg_hit = seg
                    anchor_x = (x0 + x1) / 2.0
                    break
        else:
            by_key = {s.model_key: s for s in self._segments}
            for model_key, x0, y0, x1, y1 in self._legend_rects:
                if x0 <= pt.x <= x1 and y0 <= pt.y <= y1:
                    seg_hit = by_key.get(model_key)
                    anchor_x = (x0 + x1) / 2.0
                    break
        if seg_hit is None:
            _hide_floating_tooltip(self)
            return
        text = f"{seg_hit.display_name}  {format_tokens(seg_hit.total_tokens)} ({seg_hit.ratio * 100:.1f}%)"
        _show_floating_tooltip(self, text, anchor_x, 0.0)

    def mouseExited_(self, event):
        _hide_floating_tooltip(self)

    def viewWillMoveToWindow_(self, new_window):
        if new_window is None:
            _hide_floating_tooltip(self)
        super().viewWillMoveToWindow_(new_window)

    def mouseDown_(self, event):
        if not self._on_select:
            return
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        if pt.y <= 13.0:
            for _, seg, x0, x1 in self._seg_layers:
                if x0 <= pt.x <= x1:
                    self._on_select(seg.model_key)
                    return
        else:
            for model_key, x0, y0, x1, y1 in self._legend_rects:
                if x0 <= pt.x <= x1 and y0 <= pt.y <= y1:
                    self._on_select(model_key)
                    return

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._bar_track.setBackgroundColor_(T.RING_TRACK.CGColor())
            for layer, seg, _, _ in self._seg_layers:
                layer.setBackgroundColor_(T.metered_tone(seg.mac_color_key).CGColor())
            for dot, color_key in self._legend_dots:
                dot.setBackgroundColor_(T.metered_tone(color_key).CGColor())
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
        if hasattr(self, "_rebuild_paths"):
            self._rebuild_paths()
        self.setNeedsDisplay_(True)


class TokenSparklineView(A.NSView):
    """Dual-mode (dimension/model) stacked CALayer sparkline with hover crosshair."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self._mode = "dimension"
        self._snapshot: TokenStatsSnapshot | None = None
        self._geometry = None
        self._slice_layers: list[tuple[object, str]] = []
        self._axis_labels: list[object] = []
        self._trough_layers: list[object] = []
        self._tracking_area = None
        self._hover_tooltip = None
        self._hover_tooltip_text = None
        self._last_render_key = None
        self._last_crosshair_x: float | None = None
        self._midline = Quartz.CAShapeLayer.layer()
        self._midline.setFillColor_(None)
        self._midline.setLineWidth_(1.0)
        self._midline.setLineDashPattern_([3, 3])
        self.layer().addSublayer_(self._midline)
        self._baseline = Quartz.CALayer.layer()
        self.layer().addSublayer_(self._baseline)
        self._crosshair = Quartz.CALayer.layer()
        self._crosshair.setHidden_(True)
        self._crosshair.setZPosition_(10.0)
        self.layer().addSublayer_(self._crosshair)
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    @python_method
    def set_snapshot(self, snap: TokenStatsSnapshot, *, mode: str = "dimension", animate: bool = False) -> None:
        norm_mode = "model" if mode == "model" else "dimension"
        w = max(80.0, float(self.bounds().size.width))
        h = max(48.0, float(self.bounds().size.height))
        render_key = (
            snap.buckets, snap.range_key, snap.model_filter, snap.source_filter,
            norm_mode, round(w), round(h),
        )
        if getattr(self, "_last_render_key", None) == render_key:
            return
        self._last_render_key = render_key
        self._snapshot = snap
        self._mode = norm_mode
        for layer, _ in self._slice_layers:
            layer.removeFromSuperlayer()
        self._slice_layers = []
        for tlayer in self._trough_layers:
            tlayer.removeFromSuperlayer()
        self._trough_layers = []
        for lbl in self._axis_labels:
            if hasattr(lbl, "removeFromSuperview"):
                lbl.removeFromSuperview()
            else:
                lbl.setHidden_(True)
        self._axis_labels = []

        w = max(80.0, float(self.bounds().size.width))
        h = max(48.0, float(self.bounds().size.height))
        geom = build_token_sparkline_geometry(snap, w, h, mode=self._mode)
        self._geometry = geom
        do_anim = bool(animate and self.window() is not None and not M.prefers_reduced_motion())

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            plot_w = max(1.0, geom.plot_right - geom.plot_left)
            self._baseline.setFrame_(rect(geom.plot_left, geom.plot_bottom, plot_w, 1.0))
            mid_y = (geom.plot_top + geom.plot_bottom) * 0.5
            mid_path = Quartz.CGPathCreateMutable()
            Quartz.CGPathMoveToPoint(mid_path, None, geom.plot_left, mid_y)
            Quartz.CGPathAddLineToPoint(mid_path, None, geom.plot_right, mid_y)
            self._midline.setPath_(mid_path)
            for idx, bar in enumerate(geom.bars):
                bw = max(2.0, bar.x1 - bar.x0)
                if bar.total_tokens <= 0:
                    tick = Quartz.CALayer.layer()
                    tick.setFrame_(rect(bar.x0, geom.plot_bottom - 1.5, bw, 1.5))
                    tick.setCornerRadius_(0.75)
                    self.layer().addSublayer_(tick)
                    self._trough_layers.append(tick)
                    continue
                for s_idx, sl in enumerate(bar.slices):
                    sh = max(1.5, sl.y1 - sl.y0)
                    layer = Quartz.CALayer.layer()
                    layer.setFrame_(rect(bar.x0, sl.y0, bw, sh))
                    layer.setCornerRadius_(1.0)
                    layer.setOpacity_(1.0 if bar.is_current else 0.85)
                    self.layer().addSublayer_(layer)
                    self._slice_layers.append((layer, sl.mac_color_key))
                    if do_anim:
                        M.set_anchor_preserving_frame(layer, 0.5, 1.0)
                        M.animate_scalar(
                            layer, "transform.scale.y", 0.0, 1.0,
                            duration=M.DUR_DATA, delay=min(idx * 0.012, 0.12),
                            key=f"motion.spark-rise.{idx}.{s_idx}",
                        )
            T.apply_layer_scale(self.layer(), T.backing_scale(self))
        finally:
            Quartz.CATransaction.commit()

        # Top-left peak scale label
        if geom.max_value > 0:
            peak_txt = format_tokens(geom.max_value)
            peak_lbl = text_label(
                self, peak_txt, geom.plot_left + 2.0, max(0.0, geom.plot_top - 2.0),
                64.0, size=9.5, color=SECONDARY, numeric=True,
            )
            peak_lbl.setMaximumNumberOfLines_(1)
            self._axis_labels.append(peak_lbl)

        # Sparse x-axis labels (first, middle, last)
        bars = geom.bars
        if bars:
            indices = sorted({0, len(bars) // 2, len(bars) - 1})
            for idx in indices:
                bar = bars[idx]
                cx = (bar.x0 + bar.x1) / 2.0
                lw = 46.0
                lx = max(0.0, min(w - lw, cx - lw / 2.0))
                lbl = text_label(self, bar.label, lx, geom.plot_bottom + 2.0, lw,
                                 size=9.5, color=SECONDARY, numeric=True)
                lbl.setAlignment_(A.NSTextAlignmentCenter)
                self._axis_labels.append(lbl)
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
            self.bounds(), opts, self, None,
        )
        self.addTrackingArea_(self._tracking_area)

    def mouseMoved_(self, event):
        if self._geometry is None or not self._geometry.bars:
            return
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        geom = self._geometry
        if pt.x < geom.plot_left or pt.x > geom.plot_right or pt.y < geom.plot_top or pt.y > geom.plot_bottom:
            self._hide_hover()
            return
        bar = min(geom.bars, key=lambda b: abs(((b.x0 + b.x1) / 2.0) - pt.x))
        cx = (bar.x0 + bar.x1) / 2.0
        was_hidden = bool(self._crosshair.isHidden())
        old_cx = self._last_crosshair_x
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._crosshair.setFrame_(rect(cx, geom.plot_top, 1.0, max(1.0, geom.plot_bottom - geom.plot_top)))
            self._crosshair.setHidden_(False)
        finally:
            Quartz.CATransaction.commit()
        if not M.prefers_reduced_motion():
            if was_hidden:
                M.animate_scalar(self._crosshair, "opacity", 0.0, 1.0,
                                 duration=0.10, timing_fn=M.curve_enter(), key="motion.crosshair-fade")
            elif old_cx is not None and abs(cx - old_cx) > 0.5:
                M.animate_scalar(self._crosshair, "position.x", old_cx + 0.5, cx + 0.5,
                                 duration=0.075, timing_fn=M.curve_enter(), key="motion.crosshair-slide")
        self._last_crosshair_x = cx
        _show_floating_tooltip(self, bar.tooltip_text, cx, geom.plot_top, min_x=geom.plot_left + 4.0)

    def mouseExited_(self, event):
        self._hide_hover()

    def viewWillMoveToWindow_(self, new_window):
        if new_window is None:
            self._hide_hover()
        super().viewWillMoveToWindow_(new_window)

    @python_method
    def _hide_hover(self) -> None:
        self._last_crosshair_x = None
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._crosshair.setHidden_(True)
        finally:
            Quartz.CATransaction.commit()
        _hide_floating_tooltip(self)

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._baseline.setBackgroundColor_(T.CHART_GRID.CGColor())
            self._midline.setStrokeColor_(T.CHART_GRID.CGColor())
            self._crosshair.setBackgroundColor_(T.SECONDARY.CGColor())
            for tlayer in self._trough_layers:
                tlayer.setBackgroundColor_(T.RING_TRACK.CGColor())
            for layer, color_key in self._slice_layers:
                layer.setBackgroundColor_(T.metered_tone(color_key).CGColor())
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
        if hasattr(self, "_rebuild_paths"):
            self._rebuild_paths()
        self.setNeedsDisplay_(True)


class CacheHitRingView(A.NSView):
    """CAShapeLayer circular progress ring for cache hit rate."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self._ratio = 0.0
        self._track_layer = Quartz.CAShapeLayer.layer()
        self._arc_layer = Quartz.CAShapeLayer.layer()
        for layer in (self._track_layer, self._arc_layer):
            layer.setFillColor_(None)
            layer.setLineWidth_(4.0)
            layer.setLineCap_(Quartz.kCALineCapRound)
            self.layer().addSublayer_(layer)
        self._arc_layer.setStrokeStart_(0.0)
        self._arc_layer.setStrokeEnd_(0.0)
        self._rebuild_paths()
        T.apply_layer_scale(self.layer(), T.backing_scale(self))
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    @python_method
    def _rebuild_paths(self) -> None:
        w = max(16.0, float(self.bounds().size.width))
        h = max(16.0, float(self.bounds().size.height))
        cx, cy = w / 2.0, h / 2.0
        r = max(4.0, min(w, h) / 2.0 - 3.0)
        path = Quartz.CGPathCreateMutable()
        Quartz.CGPathAddArc(path, None, cx, cy, r, -math.pi / 2.0, 1.5 * math.pi, False)
        self._track_layer.setPath_(path)
        self._arc_layer.setPath_(path)

    def setFrameSize_(self, size):
        super().setFrameSize_(size)
        if hasattr(self, "_track_layer"):
            self._rebuild_paths()

    @python_method
    def set_ratio(self, ratio: float, *, animate: bool = False) -> None:
        clamped = max(0.0, min(1.0, float(ratio)))
        prev = self._ratio
        self._ratio = clamped
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._arc_layer.setHidden_(clamped <= 0.001)
            self._arc_layer.setStrokeEnd_(clamped)
        finally:
            Quartz.CATransaction.commit()
        if animate and self.window() is not None and abs(clamped - prev) > 0.005:
            M.animate_stroke_draw(self._arc_layer, prev, clamped, M.DUR_DATA, key="motion.cache-ring")
        self.setNeedsDisplay_(True)

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._track_layer.setStrokeColor_(T.RING_TRACK.CGColor())
            self._arc_layer.setStrokeColor_(T.metered_tone("token_cache").CGColor())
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
        if hasattr(self, "_rebuild_paths"):
            self._rebuild_paths()
        self.setNeedsDisplay_(True)
