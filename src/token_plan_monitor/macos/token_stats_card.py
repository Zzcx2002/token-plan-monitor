"""Native AppKit/CALayer card views and tooltips for live Token Usage Statistics.

Strictly adheres to the repository's native-layers rule:
- Zero ``drawRect_``, zero ``NSBezierPath``: all bars use ``CALayer`` + ``CGPath``.
- Dynamic ``NSColor`` pairs resolved inside ``updateLayer``.
- Animations via ``macos.motion`` respecting ``prefers_reduced_motion()``.
"""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz
from objc import python_method, super

from ..core.brand_icons import model_brand_icon
from ..metered.presentation import format_tokens
from ..metered.token_presentation import (
    TokenModelCardModel,
    TokenSegmentSpec,
    format_exact_tokens,
)
from . import motion as M
from . import theme as T
from .brand_icons import BrandIconView
from .controls import StatusPill
from .widgets import SECONDARY, rect, text_label

__all__ = [
    "FourSegmentTokenBarView",
    "TokenModelCardView",
    "TokenStatsViewHelper",
    "_hide_floating_tooltip",
    "_install_tracking_area",
    "_show_floating_tooltip",
    "format_token_card_summary",
]


def _install_tracking_area(view):
    area = getattr(view, "_tracking_area", None)
    if area is not None:
        view.removeTrackingArea_(area)
    opts = (
        A.NSTrackingMouseMoved
        | A.NSTrackingMouseEnteredAndExited
        | A.NSTrackingActiveInKeyWindow
        | A.NSTrackingInVisibleRect
    )
    new_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
        view.bounds(), opts, view, None,
    )
    view.addTrackingArea_(new_area)
    view._tracking_area = new_area


def _show_floating_tooltip(view, text: str, local_x: float, local_y: float = 0.0, *, min_x: float = 4.0) -> None:
    win = view.window() if hasattr(view, "window") else None
    win_content = win.contentView() if (win is not None and hasattr(win, "contentView")) else None
    if win_content is not None:
        host = win_content
    elif view.superview() is not None and view.bounds().size.height < 48.0:
        host = view.superview()
    else:
        host = view
    if host is None:
        return
    if host is not view and hasattr(view, "convertPoint_toView_"):
        pt = view.convertPoint_toView_(F.NSMakePoint(local_x, local_y), host)
        ax, ay = float(pt.x), float(pt.y)
    else:
        ax, ay = float(local_x), float(local_y)

    tip = getattr(view, "_hover_tooltip", None)
    first_open = tip is None or tip.superview() is not host
    if tip is not None and tip.superview() is not host and hasattr(tip, "removeFromSuperview"):
        tip.removeFromSuperview()
        tip = None
    if tip is None:
        tip = T.SurfaceView.alloc().initWithFrame_(rect(0.0, 0.0, 140.0, 26.0))
        tip.setWantsLayer_(True)
        tip.layer().setZPosition_(999.0)
        tip.fill = "card"
        tip.corner = T.RADIUS_FIELD
        tip.border_role = "hairline"
        tip.border_width = 1.0
        lbl = A.NSTextField.labelWithString_("")
        lbl.setFont_(T.label_font(role="caption", numeric=True))
        lbl.setTextColor_(T.TEXT)
        lbl.setMaximumNumberOfLines_(0)
        tip.addSubview_(lbl)
        tip._label = lbl
        host.addSubview_(tip)
        view._hover_tooltip = tip

    if getattr(view, "_hover_tooltip_text", None) != text:
        view._hover_tooltip_text = text
        tip._label.setStringValue_(text)
    lines = text.split("\n")
    font = T.label_font(role="caption", numeric=True)
    max_lw = max(
        F.NSString.stringWithString_(ln).sizeWithAttributes_({A.NSFontAttributeName: font}).width
        for ln in lines
    )
    tw = min(260.0, max(96.0, float(max_lw) + 18.0))
    th = max(24.0, len(lines) * (font.pointSize() + 4.0) + 10.0)
    host_w = max(tw + 8.0, float(host.bounds().size.width))
    host_h = max(th + 8.0, float(host.bounds().size.height))
    tx = max(min_x, min(host_w - tw - 4.0, ax - tw / 2.0 if host is not view else ax + 10.0))
    if host is view and tx + tw > host_w - 4.0:
        tx = max(min_x, ax - tw - 10.0)
    if host is view:
        ty = 4.0
    else:
        host_flipped = bool(host.isFlipped()) if hasattr(host, "isFlipped") else False
        if host_flipped:
            # Prefer above anchor; flip below if clipped near top edge
            ty = ay - th - 6.0
            if ty < 4.0:
                ty = ay + 14.0
        else:
            # Non-flipped window contentView: Y increases upward
            ty = ay + 6.0
            if ty + th > host_h - 4.0:
                ty = ay - th - 14.0
    ty = max(4.0, min(host_h - th - 4.0, ty))
    tip.setFrame_(rect(tx, ty, tw, th))
    tip._label.setFrame_(rect(9.0, 5.0, tw - 18.0, th - 10.0))
    tip.setHidden_(False)
    if first_open and not M.prefers_reduced_motion():
        M.animate_entrance(
            M.ensure_layer(tip), from_scale=0.96, fade=True,
            duration=M.DUR_PRESS, key="motion.tooltip",
        )


def _hide_floating_tooltip(view) -> None:
    tip = getattr(view, "_hover_tooltip", None)
    if tip is not None:
        if hasattr(tip, "removeFromSuperview"):
            tip.removeFromSuperview()
        else:
            tip.setHidden_(True)
        view._hover_tooltip = None
    view._hover_tooltip_text = None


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
        self._seg_rects: list[tuple[TokenSegmentSpec, float, float]] = []
        self._tracking_area = None
        self._hover_tooltip = None
        self._hover_tooltip_text = None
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
        self._seg_rects = []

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
                self._seg_rects.append((spec, x, x + seg_w))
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

    def updateTrackingAreas(self):
        super().updateTrackingAreas()
        _install_tracking_area(self)

    def mouseMoved_(self, event):
        if not getattr(self, "_seg_rects", None):
            return
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        for spec, x0, x1 in self._seg_rects:
            if x0 <= pt.x <= x1:
                text = f"{spec.label}  {format_exact_tokens(spec.count)} ({spec.ratio * 100:.1f}%)"
                _show_floating_tooltip(self, text, (x0 + x1) / 2.0, 0.0)
                return
        _hide_floating_tooltip(self)

    def mouseExited_(self, event):
        _hide_floating_tooltip(self)

    def viewWillMoveToWindow_(self, new_window):
        if new_window is None:
            _hide_floating_tooltip(self)
        super().viewWillMoveToWindow_(new_window)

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


class TokenModelCardView(T.SurfaceView):
    """Per-model Bento card with active dot, total, +Δ pill, 4-segment bar, and 4 columns."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self.fill = "card"
        self.corner = T.RADIUS_BENTO
        self.border_role = "hairline"
        self.border_width = 1.0
        self._model_key = ""
        self._on_select = None
        self._prev_total = 0
        self._is_active = False
        self._has_delta = False
        self._has_brand_icon = False
        self._last_width = float(frame.size.width)
        self._segments: tuple[TokenSegmentSpec, ...] = ()

        self._active_dot = T.surface(self, 12.0, 15.0, 7.0, 7.0, fill="ok-dot", corner="pill", behind=False)
        self._active_dot.setHidden_(True)

        self._brand_icon = BrandIconView.alloc().initWithFrame_(rect(12.0, 11.0, 16.0, 16.0))
        self._brand_icon.setHidden_(True)
        self.addSubview_(self._brand_icon)

        self._name_lbl = text_label(self, "", 24.0, 10.0, 220.0, size=13, bold=True)
        self._src_pill = T.SurfaceView.alloc().initWithFrame_(rect(24.0, 29.0, 60.0, 16.0))
        self._src_pill.setWantsLayer_(True)
        self._src_pill.fill = "well-inset"
        self._src_pill.corner = "pill"
        self._src_pill.border_role = "hairline"
        self._src_pill.border_width = 0.75
        self._src_pill.setHidden_(True)
        self.addSubview_(self._src_pill)
        self._src_lbl = text_label(self._src_pill, "", 6.0, 1.0, 48.0, size=9.5, color=SECONDARY)
        self._req_lbl = text_label(self, "", 90.0, 29.0, 120.0, size=10.5, color=SECONDARY, numeric=True)
        self._delta_pill = StatusPill.alloc().initWithFrame_(rect(260.0, 10.0, 56.0, 20.0))
        self._delta_pill.setHidden_(True)
        self.addSubview_(self._delta_pill)

        self._total_lbl = text_label(self, "", 320.0, 8.0, 120.0, size=15, bold=True, numeric=True)
        self._total_lbl.setFont_(T.metric_sized(15, "semibold"))
        self._total_lbl.setAlignment_(A.NSTextAlignmentRight)

        self._share_lbl = text_label(self, "", 320.0, 28.0, 120.0, size=10.5, color=SECONDARY, numeric=True)
        self._share_lbl.setAlignment_(A.NSTextAlignmentRight)
        for lbl in (self._name_lbl, self._src_lbl, self._req_lbl, self._total_lbl, self._share_lbl):
            lbl.setMaximumNumberOfLines_(1)
            lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        self._bar = FourSegmentTokenBarView.alloc().initWithFrame_(rect(12.0, 50.0, max(60.0, frame.size.width - 24.0), 7.0))
        self.addSubview_(self._bar)

        self._cols_well = T.surface(
            self, 12.0, 63.0, max(60.0, frame.size.width - 24.0), 49.0,
            fill="well-inset", corner=8, behind=False, border="hairline", border_width=0.5,
        )
        self._col_dividers = [
            T.surface(self._cols_well, 0.0, 8.0, 1.0, 33.0, fill="seam", behind=False)
            for _ in range(3)
        ]

        self._cols: list[tuple[object, object, object]] = []
        titles = ("输入", "输出", "缓存读", "缓存写")
        for title in titles:
            t_lbl = text_label(self._cols_well, title, 8.0, 5.0, 90.0, size=10.0, color=SECONDARY)
            v_lbl = text_label(self._cols_well, "0", 8.0, 18.0, 90.0, size=12.0, bold=True, numeric=True)
            v_lbl.setFont_(T.metric_sized(12, "medium"))
            n_lbl = text_label(self._cols_well, "", 8.0, 34.0, 90.0, size=9.5, color=SECONDARY, numeric=True)
            for lbl in (t_lbl, v_lbl, n_lbl):
                lbl.setMaximumNumberOfLines_(1)
                lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            self._cols.append((t_lbl, v_lbl, n_lbl))
        return self

    @python_method
    def set_display_total_text(self, text: str) -> None:
        self._total_lbl.setStringValue_(text)

    @python_method
    def layout_for_width(self, width: float) -> None:
        w = max(200.0, float(width))
        self._last_width = w
        # Fixed active-dot column prevents 12pt horizontal jump when active state toggles
        name_x = 24.0
        if getattr(self, "_has_brand_icon", False):
            self._brand_icon.setFrame_(rect(name_x, 11.0, 16.0, 16.0))
            label_x = name_x + 21.0
        else:
            label_x = name_x
        reserve = (float(self._delta_pill.frame().size.width) + 12.0) if self._has_delta else 6.0
        if self._has_delta:
            pw = float(self._delta_pill.frame().size.width)
            self._delta_pill.setFrame_(rect(max(label_x + 60.0, w - 132.0 - pw - 6.0), 10.0, pw, 20.0))
        self._name_lbl.setFrame_(rect(label_x, 10.0, max(56.0, w - label_x - 132.0 - reserve), 18.0))
        row2_max_w = max(60.0, w - label_x - 138.0)
        if not self._src_pill.isHidden():
            src_font = T.label_font(9.5)
            src_txt = str(self._src_lbl.stringValue() or "")
            raw_sw = float(F.NSString.stringWithString_(src_txt).sizeWithAttributes_(
                {A.NSFontAttributeName: src_font}).width) if src_txt else 0.0
            pill_w = min(max(36.0, row2_max_w * 0.65), max(28.0, raw_sw + 14.0))
            self._src_pill.setFrame_(rect(label_x, 28.0, pill_w, 16.0))
            self._src_lbl.setFrame_(rect(6.0, 1.0, max(12.0, pill_w - 12.0), 14.0))
            req_x = label_x + pill_w + 6.0
            req_w = max(0.0, w - req_x - 138.0)
            self._req_lbl.setFrame_(rect(req_x, 29.0, req_w, 14.0))
        else:
            self._req_lbl.setFrame_(rect(label_x, 29.0, row2_max_w, 14.0))
        self._total_lbl.setFrame_(rect(w - 132.0, 8.0, 120.0, 20.0))
        self._share_lbl.setFrame_(rect(w - 132.0, 28.0, 120.0, 14.0))
        inner_w = max(60.0, w - 24.0)
        self._bar.setFrame_(rect(12.0, 50.0, inner_w, 7.0))
        self._cols_well.setFrame_(rect(12.0, 63.0, inner_w, 49.0))
        col_w = max(44.0, inner_w / 4.0)
        for div_idx, divider in enumerate(self._col_dividers):
            divider.setFrame_(rect((div_idx + 1) * col_w, 8.0, 1.0, 33.0))
        for idx, (t_lbl, v_lbl, n_lbl) in enumerate(self._cols):
            cx = idx * col_w + 8.0
            cw = max(24.0, col_w - 14.0)
            t_lbl.setFrame_(rect(cx, 5.0, cw, 13.0))
            v_lbl.setFrame_(rect(cx, 18.0, cw, 16.0))
            n_lbl.setFrame_(rect(cx, 34.0, cw, 12.0))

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
        self.fill = "card"
        self.border_role = "accent" if card.is_focused else "hairline"
        self.border_width = 1.5 if card.is_focused else 1.0

        self._active_dot.setHidden_(not card.is_active)
        M.set_pulse_animation(self._active_dot.layer(), bool(card.is_active))
        self._has_brand_icon = self._brand_icon.set_brand(model_brand_icon(card.model), size=16.0)
        self._name_lbl.setStringValue_(card.display_name)
        if card.sources_text:
            self._src_lbl.setStringValue_(card.sources_text)
            self._src_pill.setHidden_(False)
        else:
            self._src_lbl.setStringValue_("")
            self._src_pill.setHidden_(True)
        self._req_lbl.setStringValue_(card.requests_text)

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

    CARD_HEIGHT = 122.0


def format_token_card_summary(card: TokenModelCardModel) -> str:
    """Return single-line accessibility summary for a model card."""
    return f"{card.display_name}: {format_tokens(card.total_tokens)} ({card.share_text})"
