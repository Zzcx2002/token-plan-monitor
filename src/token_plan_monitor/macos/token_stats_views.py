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
import Foundation as F
import Quartz
from objc import python_method, super

from ..metered.presentation import format_tokens
from ..metered.token_presentation import (
    ModelShareSegmentSpec,
    TokenModelCardModel,
    TokenSegmentSpec,
    build_token_sparkline_geometry,
    format_exact_tokens,
)
from ..metered.token_stats import TokenStatsSnapshot
from . import motion as M
from . import theme as T
from .controls import StatusPill
from .widgets import SECONDARY, rect, text_label


class FourSegmentTokenBarView(A.NSView):
    """Layer-backed rounded horizontal stacked bar for 4/5 token dimensions."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        root = self.layer()
        root.setMasksToBounds_(True)
        root.setCornerRadius_(max(2.0, frame.size.height / 2.0))
        root.setCornerCurve_(T.CORNER_CURVE)
        self._segments: tuple[TokenSegmentSpec, ...] = ()
        self._seg_layers: dict[str, tuple[object, str, float]] = {}
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    @python_method
    def set_segments(self, segments: tuple[TokenSegmentSpec, ...], *, animate: bool = False) -> None:
        self._segments = tuple(segments)
        w = max(1.0, float(self.bounds().size.width))
        h = max(2.0, float(self.bounds().size.height))
        non_zero = [s for s in self._segments if s.count > 0]
        active_keys = {s.key for s in non_zero}

        for key in list(self._seg_layers.keys()):
            if key not in active_keys:
                layer, _, _ = self._seg_layers.pop(key)
                layer.removeFromSuperlayer()

        gap = 1.5 if len(non_zero) > 1 else 0.0
        avail_w = max(1.0, w - gap * max(0, len(non_zero) - 1))
        x = 0.0
        do_anim = bool(animate and self.window() is not None and not M.prefers_reduced_motion())

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            for idx, spec in enumerate(non_zero):
                seg_w = max(2.5, avail_w * spec.ratio)
                if idx == len(non_zero) - 1:
                    seg_w = max(2.0, w - x)
                entry = self._seg_layers.get(spec.key)
                if entry is None:
                    layer = Quartz.CALayer.layer()
                    self.layer().addSublayer_(layer)
                    old_w = 0.0
                else:
                    layer, _, old_w = entry
                layer.setAnchorPoint_(F.NSMakePoint(0.0, 0.5))
                layer.setFrame_(rect(x, 0.0, seg_w, h))
                self._seg_layers[spec.key] = (layer, spec.mac_color_key, seg_w)
                if do_anim and abs(seg_w - old_w) > 0.5:
                    M.animate_scalar(
                        layer, "bounds.size.width", old_w, seg_w,
                        M.DUR_DATA, key=f"motion.seg-w.{spec.key}",
                    )
                x += seg_w + gap
        finally:
            Quartz.CATransaction.commit()

        if non_zero:
            tip = " · ".join(f"{s.label} {format_exact_tokens(s.count)}" for s in non_zero)
        else:
            tip = "暂无 Token 明细"
        self.setToolTip_(tip)
        self.setNeedsDisplay_(True)

    def setFrameSize_(self, size):
        super().setFrameSize_(size)
        if hasattr(self, "_segments") and self._segments:
            self.set_segments(self._segments, animate=False)

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self.layer().setBackgroundColor_(T.RING_TRACK.CGColor())
            for layer, color_key, _ in self._seg_layers.values():
                layer.setBackgroundColor_(T.metered_tone(color_key).CGColor())
        finally:
            Quartz.CATransaction.commit()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()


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
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    @python_method
    def set_segments(self, segments: tuple[ModelShareSegmentSpec, ...], *, on_select=None) -> None:
        self._segments = tuple(segments)
        self._on_select = on_select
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

        # Inline legend (up to 4 items on one horizontal row)
        lx = 0.0
        ly = bar_h + 7.0
        for seg in non_zero[:4]:
            pct = f"{seg.ratio * 100:.0f}%"
            txt = f"{seg.short_label} {pct}"
            lbl = text_label(self, txt, lx + 11.0, ly, 120.0, size=10.5,
                             bold=seg.is_focused, color=T.TEXT if seg.is_focused else SECONDARY, numeric=True)
            cell_w = lbl.cell().cellSizeForBounds_(rect(0, 0, 400, 20)).width
            lbl_w = min(130.0, max(36.0, cell_w + 2.0))
            if lx + 12.0 + lbl_w > w and lx > 0:
                if hasattr(lbl, "removeFromSuperview"):
                    lbl.removeFromSuperview()
                else:
                    lbl.setHidden_(True)
                break
            lbl.setFrame_(rect(lx + 11.0, ly, lbl_w, 15.0))
            dot = Quartz.CALayer.layer()
            dot.setFrame_(rect(lx, ly + 4.0, 7.0, 7.0))
            dot.setCornerRadius_(3.5)
            dot.setOpacity_(1.0 if (not has_focus or seg.is_focused) else 0.45)
            self.layer().addSublayer_(dot)
            self._legend_dots.append((dot, seg.mac_color_key))
            self._legend_views.append(lbl)
            self._legend_rects.append((seg.model_key, lx, ly - 2.0, lx + 11.0 + lbl_w, ly + 17.0))
            lx += 11.0 + lbl_w + 10.0

        self.setToolTip_(
            " · ".join(f"{s.short_label} {s.ratio * 100:.1f}%" for s in non_zero)
            if non_zero else "暂无模型占比"
        )
        self.setNeedsDisplay_(True)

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
        self._tracking_area = None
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
    def set_snapshot(self, snap: TokenStatsSnapshot, *, mode: str = "dimension") -> None:
        self._snapshot = snap
        self._mode = "model" if mode == "model" else "dimension"
        for layer, _ in self._slice_layers:
            layer.removeFromSuperlayer()
        self._slice_layers = []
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

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._baseline.setFrame_(rect(geom.plot_left, geom.plot_bottom, geom.plot_right - geom.plot_left, 1.0))
            for bar in geom.bars:
                bw = max(2.0, bar.x1 - bar.x0)
                for sl in bar.slices:
                    sh = max(1.5, sl.y1 - sl.y0)
                    layer = Quartz.CALayer.layer()
                    layer.setFrame_(rect(bar.x0, sl.y0, bw, sh))
                    layer.setCornerRadius_(1.0)
                    layer.setOpacity_(1.0 if bar.is_current else 0.85)
                    self.layer().addSublayer_(layer)
                    self._slice_layers.append((layer, sl.mac_color_key))
        finally:
            Quartz.CATransaction.commit()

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
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._crosshair.setFrame_(rect(cx, geom.plot_top, 1.0, max(1.0, geom.plot_bottom - geom.plot_top)))
            self._crosshair.setHidden_(False)
        finally:
            Quartz.CATransaction.commit()
        self.setToolTip_(bar.tooltip_text)

    def mouseExited_(self, event):
        self._hide_hover()

    @python_method
    def _hide_hover(self) -> None:
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._crosshair.setHidden_(True)
        finally:
            Quartz.CATransaction.commit()

    def updateLayer(self):
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._baseline.setBackgroundColor_(T.CHART_GRID.CGColor())
            self._crosshair.setBackgroundColor_(T.SECONDARY.CGColor())
            for layer, color_key in self._slice_layers:
                layer.setBackgroundColor_(T.metered_tone(color_key).CGColor())
        finally:
            Quartz.CATransaction.commit()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()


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


class TokenModelCardView(T.SurfaceView):
    """Per-model Bento card with active dot, total, +Δ pill, 4-segment bar, and 4 columns."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self.fill = "slot"
        self.corner = T.RADIUS_BENTO
        self._model_key = ""
        self._on_select = None
        self._prev_total = 0
        self._is_active = False
        self._has_delta = False
        self._last_width = float(frame.size.width)
        self._segments: tuple[TokenSegmentSpec, ...] = ()

        self._active_dot = T.surface(self, 12.0, 15.0, 7.0, 7.0, fill="ok-dot", corner="pill", behind=False)
        self._active_dot.setHidden_(True)

        self._name_lbl = text_label(self, "", 12.0, 10.0, 220.0, size=13, bold=True)
        self._src_lbl = text_label(self, "", 12.0, 28.0, 240.0, size=10.5, color=SECONDARY)
        self._delta_pill = StatusPill.alloc().initWithFrame_(rect(260.0, 10.0, 56.0, 20.0))
        self._delta_pill.setHidden_(True)
        self.addSubview_(self._delta_pill)

        self._total_lbl = text_label(self, "", 320.0, 8.0, 120.0, size=15, bold=True, numeric=True)
        self._total_lbl.setFont_(T.metric_sized(15, "semibold"))
        self._total_lbl.setAlignment_(A.NSTextAlignmentRight)

        self._share_lbl = text_label(self, "", 320.0, 28.0, 120.0, size=10.5, color=SECONDARY, numeric=True)
        self._share_lbl.setAlignment_(A.NSTextAlignmentRight)
        for lbl in (self._name_lbl, self._src_lbl, self._total_lbl, self._share_lbl):
            lbl.setMaximumNumberOfLines_(1)
            lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        self._bar = FourSegmentTokenBarView.alloc().initWithFrame_(rect(12.0, 48.0, max(60.0, frame.size.width - 24.0), 7.0))
        self.addSubview_(self._bar)

        self._cols: list[tuple[object, object, object]] = []
        titles = ("输入", "输出", "缓存读", "缓存写")
        for title in titles:
            t_lbl = text_label(self, title, 12.0, 62.0, 90.0, size=10.0, color=SECONDARY)
            v_lbl = text_label(self, "0", 12.0, 76.0, 90.0, size=12.0, bold=True, numeric=True)
            v_lbl.setFont_(T.metric_sized(12, "medium"))
            n_lbl = text_label(self, "", 12.0, 93.0, 90.0, size=9.5, color=SECONDARY, numeric=True)
            for lbl in (t_lbl, v_lbl, n_lbl):
                lbl.setMaximumNumberOfLines_(1)
                lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            self._cols.append((t_lbl, v_lbl, n_lbl))
        return self

    @python_method
    def layout_for_width(self, width: float) -> None:
        w = max(200.0, float(width))
        self._last_width = w
        name_x = 24.0 if self._is_active else 12.0
        reserve = (float(self._delta_pill.frame().size.width) + 12.0) if self._has_delta else 6.0
        if self._has_delta:
            pw = float(self._delta_pill.frame().size.width)
            self._delta_pill.setFrame_(rect(max(name_x + 60.0, w - 132.0 - pw - 6.0), 10.0, pw, 20.0))
        self._name_lbl.setFrame_(rect(name_x, 10.0, max(56.0, w - name_x - 132.0 - reserve), 18.0))
        self._src_lbl.setFrame_(rect(name_x, 28.0, max(60.0, w - name_x - 138.0), 14.0))
        self._total_lbl.setFrame_(rect(w - 132.0, 8.0, 120.0, 20.0))
        self._share_lbl.setFrame_(rect(w - 132.0, 28.0, 120.0, 14.0))
        self._bar.setFrame_(rect(12.0, 48.0, max(60.0, w - 24.0), 7.0))
        col_w = max(50.0, (w - 24.0) / 4.0)
        for idx, (t_lbl, v_lbl, n_lbl) in enumerate(self._cols):
            cx = 12.0 + idx * col_w
            t_lbl.setFrame_(rect(cx, 62.0, col_w - 6.0, 13.0))
            v_lbl.setFrame_(rect(cx, 76.0, col_w - 6.0, 16.0))
            n_lbl.setFrame_(rect(cx, 93.0, col_w - 6.0, 13.0))

    def setFrameSize_(self, size):
        super().setFrameSize_(size)
        w = float(size.width)
        if hasattr(self, "_last_width") and abs(w - self._last_width) > 0.5:
            self.layout_for_width(w)
            if getattr(self, "_segments", None):
                self._bar.set_segments(self._segments, animate=False)

    @python_method
    def update_model(
        self,
        card: TokenModelCardModel,
        *,
        width: float,
        on_select=None,
        animate: bool = False,
    ) -> None:
        self._model_key = card.model_key
        self._on_select = on_select
        self._is_active = bool(card.is_active)
        self._segments = card.segments
        self.fill = "slot-active" if card.is_focused else "slot"

        self._active_dot.setHidden_(not card.is_active)
        M.set_pulse_animation(self._active_dot.layer(), bool(card.is_active))
        self._name_lbl.setStringValue_(card.model)
        self._src_lbl.setStringValue_(f"{card.sources_text} · {card.requests_text}" if card.sources_text else card.requests_text)

        self._total_lbl.setStringValue_(card.total_text)
        if animate and card.total_tokens > self._prev_total and self._prev_total > 0:
            M.animate_number_tick(M.ensure_layer(self._total_lbl), 1)
        self._prev_total = card.total_tokens

        self._share_lbl.setStringValue_(card.share_text)

        self._has_delta = bool(card.delta_text)
        if card.delta_text:
            self._delta_pill.set_status(card.delta_text, "ok")
            self._delta_pill.setHidden_(False)
        else:
            self._delta_pill.setHidden_(True)

        col_data = (
            (card.input_text, ""),
            (card.output_text, card.reasoning_note),
            (card.cache_read_text, card.cache_hit_text),
            (card.cache_write_text, ""),
        )
        for (_t_lbl, v_lbl, n_lbl), (val_txt, note_txt) in zip(self._cols, col_data):
            v_lbl.setStringValue_(val_txt)
            n_lbl.setStringValue_(note_txt)
            n_lbl.setHidden_(not bool(note_txt))

        self.layout_for_width(width)
        self._bar.set_segments(card.segments, animate=animate)

        self.setToolTip_("点击聚焦此模型" if not card.is_focused else "点击取消模型聚焦")
        self.setNeedsDisplay_(True)

    def mouseDown_(self, event):
        if self._on_select and self._model_key:
            self._on_select(self._model_key)


class TokenStatsViewHelper:
    """Namespace marker for view helper constants."""

    CARD_HEIGHT = 114.0


def format_token_card_summary(card: TokenModelCardModel) -> str:
    """Return single-line accessibility summary for a model card."""
    return f"{card.model}: {format_tokens(card.total_tokens)} ({card.share_text})"
