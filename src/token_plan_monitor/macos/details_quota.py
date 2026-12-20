"""Bento ring grid and 3-tier bar row renderers for macOS details window."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from ..core.appearance import (
    DETAIL_BAR_HEIGHT,
    POPUP_RING_COMPACT_SIZE,
    POPUP_RING_COMPACT_STROKE,
    POPUP_RING_SIZE,
    POPUP_RING_STROKE,
)
from ..core.presentation import detail_caption, display_remaining, window_label
from . import theme as T
from .quota_bar import QuotaBar
from .quota_ring import QuotaRing
from .widgets import SECONDARY, TEXT, center_view_at_y, label, rect, text_label


def ring_value_fonts(diameter: float, stroke: float) -> tuple[object, object]:
    """Return (number_font, percent_font) sized to fit '100.0%' inside ``diameter``."""
    num_pt = 16.0 if diameter >= POPUP_RING_SIZE - 4 else 13.5
    pct_pt = 11.0 if diameter >= POPUP_RING_SIZE - 4 else 9.5
    budget = max(20.0, diameter - 2.0 * stroke - 10.0)
    align = A.NSMutableParagraphStyle.alloc().init()
    align.setAlignment_(A.NSTextAlignmentCenter)
    while num_pt > 8.0:
        nf = T.metric_sized(num_pt)
        pf = T.metric_sized(pct_pt)
        sample = _ring_attributed_value("100.0%", TEXT, nf, pf, align)
        if sample.size().width <= budget:
            return nf, pf
        num_pt -= 0.5
        pct_pt = max(7.0, pct_pt - 0.5)
    return T.metric_sized(num_pt), T.metric_sized(pct_pt)


def _ring_attributed_value(value: str, color, number_font, percent_font, align, *, tone_role: str | None = None):
    text = F.NSMutableAttributedString.alloc().initWithString_attributes_(
        value,
        {
            A.NSFontAttributeName: number_font,
            A.NSForegroundColorAttributeName: color,
            A.NSParagraphStyleAttributeName: align,
        },
    )
    if value.endswith("%"):
        if color == TEXT:
            pct_color = SECONDARY
        elif tone_role is not None:
            pct_color = T.tone_subdued(tone_role)
        else:
            pct_color = color.colorWithAlphaComponent_(0.75)
        idx = len(value) - 1
        text.addAttribute_value_range_(A.NSFontAttributeName, percent_font, F.NSMakeRange(idx, 1))
        text.addAttribute_value_range_(A.NSForegroundColorAttributeName, pct_color, F.NSMakeRange(idx, 1))
    return text


def _measure_caption_height(text: str, max_width: float, font) -> float:
    if not text:
        return 0.0
    attr = F.NSAttributedString.alloc().initWithString_attributes_(
        text, {A.NSFontAttributeName: font},
    )
    bounds = attr.boundingRectWithSize_options_(
        F.NSMakeSize(max(20.0, max_width), 60.0),
        A.NSStringDrawingUsesLineFragmentOrigin | A.NSStringDrawingUsesFontLeading,
    )
    return min(30.0, max(14.0, float(bounds.size.height) + 2.0))


def render_ring_grid(
    content,
    x: float,
    y: float,
    width: float,
    readings,
    *,
    lowest: set[str],
    unit: str,
    threshold: float,
    animate_rings: bool,
    prev_rings: dict[str, float],
    new_rings: dict[str, float],
) -> float:
    """Render quota windows as a responsive Bento grid of large QuotaRings."""
    count = len(readings)
    gap = float(T.BENTO_GAP)
    if count == 1:
        cols = 1
        tile_w = min(220.0, width)
        start_x = x + (width - tile_w) / 2.0
        diameter, stroke = float(POPUP_RING_SIZE), float(POPUP_RING_STROKE)
    else:
        cols = min(count, 3)
        tile_w = (width - gap * (cols - 1)) / cols
        if tile_w < 122.0 and cols > 2:
            cols = 2
            tile_w = (width - gap * (cols - 1)) / cols
        start_x = x
        if tile_w >= 136.0:
            diameter, stroke = float(POPUP_RING_SIZE), float(POPUP_RING_STROKE)
        else:
            diameter, stroke = float(POPUP_RING_COMPACT_SIZE), float(POPUP_RING_COMPACT_STROKE)

    num_font, pct_font = ring_value_fonts(diameter, stroke)
    cap_font = T.label_font(10.5)
    align = A.NSMutableParagraphStyle.alloc().init()
    align.setAlignment_(A.NSTextAlignmentCenter)

    cur_y = y
    for row_start in range(0, count, cols):
        chunk = readings[row_start : row_start + cols]
        summaries = [detail_caption(r, unit) for r in chunk]
        max_cap_h = max(
            (_measure_caption_height(s, tile_w - 16.0, cap_font) for s in summaries),
            default=0.0,
        )
        has_forecast = any(r.forecast for r in chunk)
        tile_h = (
            10.0 + 16.0 + 6.0 + diameter + 8.0
            + max_cap_h
            + (16.0 if has_forecast else 0.0)
            + 10.0
        )

        # Center incomplete trailing row if multiple rows exist, or single row.
        row_cols = len(chunk)
        row_start_x = start_x
        if count > 1 and row_cols < cols:
            total_w = row_cols * tile_w + (row_cols - 1) * gap
            row_start_x = x + (width - total_w) / 2.0

        for idx, (row, summary) in enumerate(zip(chunk, summaries)):
            tx = row_start_x + idx * (tile_w + gap)
            ty = cur_y
            is_lowest = row.kind in lowest and count > 1
            if row.tone != "neutral":
                fill = f"{row.tone}-tint"
                border = row.tone
            elif is_lowest:
                fill = "card-slot-active"
                border = "accent"
            else:
                fill = "card-slot"
                border = "hairline"

            tile = T.surface(
                content, tx, ty, tile_w, tile_h, fill=fill, corner=T.RADIUS_BENTO,
                behind=False, border=border, border_width=1.0,
            )
            tile.setAccessibilityElement_(False)

            title_text = window_label(row)
            title_lbl = text_label(
                content, title_text, tx + 8.0, ty + 10.0, max(1.0, tile_w - 16.0),
                size=11.5, bold=True, color=SECONDARY,
            )
            title_lbl.setAlignment_(A.NSTextAlignmentCenter)
            title_lbl.setMaximumNumberOfLines_(1)
            title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            title_lbl.setToolTip_(title_text)

            ring_x = tx + (tile_w - diameter) / 2.0
            ring_y = ty + 10.0 + 16.0 + 6.0
            ring = QuotaRing.alloc().initWithFrame_(rect(ring_x, ring_y, diameter, diameter))
            ring.configure_style(stroke=stroke, show_ticks=False)
            content.addSubview_(ring)
            ring.set_reading(
                row,
                threshold_percent=threshold,
                animate=animate_rings and row.kind in prev_rings,
                from_percent=prev_rings.get(row.kind),
            )

            tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
            attr_val = _ring_attributed_value(row.value, tone, num_font, pct_font, align, tone_role=row.tone)
            val_size = attr_val.size()
            val_lbl = text_label(
                content, row.value, tx + 4.0, ring_y, max(1.0, tile_w - 8.0),
                size=num_font.pointSize(), bold=True, color=tone, numeric=True,
            )
            val_lbl.setAttributedStringValue_(attr_val)
            center_view_at_y(
                val_lbl, tx + 4.0, ring_y + diameter / 2.0 + 2.0,
                max(1.0, tile_w - 8.0), max(16.0, val_size.height + 2.0),
            )
            val_lbl.setAccessibilityLabel_(f"{title_text}剩余 {row.value}")

            info_y = ring_y + diameter + 8.0
            if summary:
                cap_color = SECONDARY if row.tone == "neutral" else tone
                cap_lbl = text_label(
                    content, summary, tx + 8.0, info_y, max(1.0, tile_w - 16.0),
                    size=10.5, color=cap_color, numeric=True,
                )
                cap_lbl.setAlignment_(A.NSTextAlignmentCenter)
                cap_lbl.setMaximumNumberOfLines_(2)
                cap_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                cap_lbl.setFrame_(rect(tx + 8.0, info_y, max(1.0, tile_w - 16.0), max_cap_h))
            if row.forecast:
                fc_y = info_y + max_cap_h + 2.0
                fc_lbl = text_label(
                    content, row.forecast, tx + 8.0, fc_y, max(1.0, tile_w - 16.0),
                    size=10.0, color=T.tone("warning"),
                )
                fc_lbl.setAlignment_(A.NSTextAlignmentCenter)
                fc_lbl.setMaximumNumberOfLines_(1)
                fc_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

            new_rings[row.kind] = display_remaining(row.window)

        cur_y += tile_h + (gap if row_start + cols < count else 0.0)
    return cur_y


def render_bar_row(
    content,
    x: float,
    y: float,
    width: float,
    row,
    *,
    is_lowest: bool,
    unit: str,
    threshold: float,
    animate_ring: bool,
    prev_ring_percent: float | None,
) -> float:
    """Render one quota window as a 3-tier bar row tolerant of long labels."""
    kind = window_label(row)
    tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
    summary = detail_caption(row, unit)

    val_w = 96.0
    title_w = max(80.0, width - val_w - 8.0)
    kind_lbl = text_label(content, kind, x, y + 3.0, title_w, role="kind", bold=True)
    kind_lbl.setMaximumNumberOfLines_(1)
    kind_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
    kind_lbl.setToolTip_(f"{kind}（当前剩余最低窗口）" if (is_lowest and row.tone == "neutral") else kind)

    value = text_label(
        content, row.value, x + width - val_w, y, val_w,
        role="metric", color=tone, numeric=True,
    )
    value.setAlignment_(A.NSTextAlignmentRight)
    value.setMaximumNumberOfLines_(1)
    value.setAccessibilityLabel_(f"{kind}剩余 {row.value}")

    cur_y = y + 21.0
    if summary:
        summary_h = label(
            content, summary, x, cur_y, width,
            role="caption", color=SECONDARY if row.tone == "neutral" else tone, numeric=True,
        )
        cur_y += max(15.0, summary_h - 2.0)
    if row.forecast:
        forecast_h = label(
            content, row.forecast, x, cur_y, width,
            role="caption", color=T.tone("warning"),
        )
        cur_y += max(15.0, forecast_h - 2.0)

    bar_y = cur_y + 2.0
    progress = QuotaBar.alloc().initWithFrame_(rect(x, bar_y, width, DETAIL_BAR_HEIGHT))
    progress.setAccessibilityLabel_(f"{kind}剩余容量")
    content.addSubview_(progress)
    progress.set_reading(
        row,
        threshold_percent=threshold,
        animate=animate_ring,
        from_percent=prev_ring_percent,
    )
    return bar_y + DETAIL_BAR_HEIGHT + 5.0
