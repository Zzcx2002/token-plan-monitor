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

from ..core.model_display import format_model_display_name
from ..metered.models import ModelCostSummary
from ..metered.presentation import format_money, format_tokens
from . import motion as M
from . import theme as T
from .chart import parse_sort_key
from .controls import FocusButton
from .metered_chart_view import (  # noqa: F401
    _METERED_ROLE_COLORS,
    _TOKEN_LAYER_ROLES,
    MeteredChartView,
    _rect,
    rounded_bar_corner_radius,
)

_STACK_PALETTE = ("cost_official", "token_cache", "points", "cost_estimate", "token_reasoning")


class _SegmentButton(FocusButton):
    """Segment button forwarding Left/Right arrow keys to its SegmentedPillView."""

    def keyDown_(self, event):
        key_code = int(event.keyCode()) if hasattr(event, "keyCode") else -1
        parent = self.superview()
        if key_code in (123, 124) and parent is not None and hasattr(parent, "keyDown_"):
            parent.keyDown_(event)
            return
        super().keyDown_(event)


class SegmentedPillView(T.SurfaceView):
    """Compact two-option pill switcher (``套餐 | 按量``) with GPU sliding thumb."""

    is_interactive_control = True

    def acceptsFirstResponder(self):
        return True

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
            btn = _SegmentButton.alloc().initWithFrame_(_rect(2, 2, 44, max(14, frame.size.height - 4)))
            btn.setTitle_(title)
            btn.setTarget_(self)
            btn.setAction_("segmentTapped:")
            btn.setBordered_(False)
            btn.setTag_(idx)
            btn.setFont_(T.label_font(role="caption", bold=(idx == 0)))
            btn.setAccessibilityLabel_(f"切换到{title}视图")
            self.addSubview_(btn)
            self._buttons.append(btn)

        self._layout_segments(animate=False)
        return self

    def keyDown_(self, event):
        key_code = int(event.keyCode()) if hasattr(event, "keyCode") else -1
        if key_code == 123:  # Left arrow
            nxt = 0
        elif key_code == 124:  # Right arrow
            nxt = 1
        else:
            super().keyDown_(event)
            return
        if nxt != self._selected:
            self.set_selected(nxt, animate=True)
            if self._on_select is not None:
                self._on_select(nxt)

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
        para = A.NSMutableParagraphStyle.alloc().init()
        para.setAlignment_(A.NSTextAlignmentCenter)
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
                    A.NSParagraphStyleAttributeName: para,
                },
            )
            btn.setAttributedTitle_(attr)
        if animate and from_x is not None:
            M.animate_segment_slide(self._thumb.layer(), from_x, target_x)

    def setFrameSize_(self, size):
        super().setFrameSize_(size)
        self._layout_segments(animate=False)


class StackedBreakdownBar(A.NSView):
    """Horizontal stacked CALayer bar representing per-model cost or token proportions."""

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
        self._value_mode: str = "cost"
        self._segments: list[tuple[object, str]] = []
        self._segment_rects: list[tuple[object, str]] = []
        self._tracking_area = None
        self._tooltip = None
        self._tooltip_text: str | None = None
        return self

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    @python_method
    def set_rows(self, rows: tuple[ModelCostSummary, ...], value_mode: str = "cost") -> None:
        self._rows = tuple(rows)
        self._value_mode = value_mode
        self._hide_tooltip()
        for layer, _ in self._segments:
            layer.removeFromSuperlayer()
        self._segments = []
        self._segment_rects = []

        w = self.bounds().size.width
        h = self.bounds().size.height
        if value_mode == "tokens":
            use_tokens = True
        else:
            currencies = {r.currency for r in self._rows if r.cost > 0}
            use_tokens = len(currencies) > 1 or (
                not currencies and any(r.usage.total_tokens > 0 for r in self._rows)
            )
        non_zero = [
            r for r in self._rows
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
            seg_rect = _rect(x, 0, seg_w, h)
            seg = Quartz.CALayer.layer()
            seg.setFrame_(seg_rect)
            role = "grid" if row.is_other else _STACK_PALETTE[idx % len(_STACK_PALETTE)]
            self.layer().addSublayer_(seg)
            self._segments.append((seg, role))
            val_text = (
                format_tokens(row.usage.total_tokens)
                if use_tokens
                else format_money(row.cost, row.currency)
            )
            pct = frac * 100.0
            tip = f"{format_model_display_name(row.model)} · {val_text} ({pct:.0f}%)"
            self._segment_rects.append((seg_rect, tip))
            x += seg_w + gap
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
        if not self._segment_rects:
            return
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        for seg_rect, tip_text in self._segment_rects:
            x0 = float(seg_rect.origin.x)
            y0 = float(seg_rect.origin.y)
            x1 = x0 + float(seg_rect.size.width)
            y1 = y0 + float(seg_rect.size.height)
            if x0 <= pt.x <= x1 and y0 <= pt.y <= y1:
                self._show_tooltip(tip_text, (x0 + x1) * 0.5, y0)
                return
        self._hide_tooltip()

    def mouseExited_(self, event):
        self._hide_tooltip()

    def viewWillMoveToWindow_(self, new_window):
        if new_window is None:
            self._hide_tooltip()
        super().viewWillMoveToWindow_(new_window)

    @python_method
    def _show_tooltip(self, text: str, local_x: float, local_y: float) -> None:
        win = self.window()
        host = win.contentView() if (win is not None and win.contentView() is not None) else self.superview()
        if host is None:
            return
        pt = self.convertPoint_toView_(F.NSMakePoint(local_x, local_y), host)
        ax, ay = float(pt.x), float(pt.y)
        tip = self._tooltip
        first_open = tip is None or tip.superview() is not host
        if tip is not None and tip.superview() is not host:
            tip.removeFromSuperview()
            tip = None
        if tip is None:
            tip = T.SurfaceView.alloc().initWithFrame_(_rect(0, 0, 140, 26))
            tip.setWantsLayer_(True)
            tip.layer().setZPosition_(999.0)
            tip.fill = "card"
            tip.corner = T.RADIUS_FIELD
            tip.border_role = "hairline"
            tip.border_width = 1.0
            lbl = A.NSTextField.labelWithString_("")
            lbl.setFont_(T.label_font(role="caption", numeric=True))
            lbl.setTextColor_(T.TEXT)
            lbl.setMaximumNumberOfLines_(1)
            tip.addSubview_(lbl)
            tip._label = lbl
            host.addSubview_(tip)
            self._tooltip = tip
        if self._tooltip_text != text:
            self._tooltip_text = text
            tip._label.setStringValue_(text)
        font = T.label_font(role="caption", numeric=True)
        tw = min(280.0, max(90.0, float(F.NSString.stringWithString_(text).sizeWithAttributes_(
            {A.NSFontAttributeName: font}).width) + 18.0))
        th = max(24.0, float(font.pointSize()) + 12.0)
        hb = host.bounds().size
        host_w = max(tw + 8.0, float(hb.width))
        host_h = max(th + 8.0, float(hb.height))
        tx = max(4.0, min(host_w - tw - 4.0, ax - tw * 0.5))
        flipped = bool(host.isFlipped()) if hasattr(host, "isFlipped") else False
        if flipped:
            ty = ay - th - 6.0
            if ty < 4.0:
                ty = min(host_h - th - 4.0, ay + float(self.bounds().size.height) + 6.0)
        else:
            ty = ay + 6.0
            if ty + th > host_h - 4.0:
                ty = max(4.0, ay - float(self.bounds().size.height) - th - 6.0)
        tip.setFrame_(_rect(tx, ty, tw, th))
        tip._label.setFrame_(_rect(9.0, 5.0, tw - 18.0, th - 10.0))
        tip.setHidden_(False)
        if first_open and not M.prefers_reduced_motion():
            M.animate_entrance(
                M.ensure_layer(tip), from_scale=0.96, fade=True,
                duration=M.DUR_PRESS, key="motion.tooltip",
            )

    @python_method
    def _hide_tooltip(self) -> None:
        if self._tooltip is not None:
            self._tooltip.removeFromSuperview()
            self._tooltip = None
        self._tooltip_text = None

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


class MeteredTableDataSource(F.NSObject):
    """NSTableView data source for the accessible metered chart table."""

    def initWithRows_(self, rows):
        self = super().init()
        if self is None:
            return None
        self.rows = list(rows)
        self._bucket_order = {id(r): i for i, r in enumerate(self.rows)}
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
        if key == "bucket":
            self.rows.sort(
                key=lambda item: self._bucket_order.get(id(item), 0),
                reverse=not ascending,
            )
        else:
            keyed = [(parse_sort_key(self._cell_value(item, key)), item) for item in self.rows]
            present = [pair for pair in keyed if pair[0][0] != 2]
            missing = [pair[1] for pair in keyed if pair[0][0] == 2]
            present.sort(key=lambda pair: pair[0], reverse=not ascending)
            self.rows = [pair[1] for pair in present] + missing
        table.reloadData()


class CopyPillButton(FocusButton):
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
