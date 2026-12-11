"""Desktop card header budget, slot/ring layout, and window positioning for macOS."""
from __future__ import annotations

from dataclasses import dataclass, replace

import AppKit as A
import Foundation as F

from ..core.appearance import (
    CARD_BAR_HEIGHT,
    RING_ACTION_HEIGHT,
    RING_CARD_HEADER_CENTER,
    RING_CARD_MARGIN,
    RING_GAP,
)
from . import motion as M
from . import theme as T
from .card_plans import (
    is_stacked_plan_card_active,
    layout_stacked_card,
    resolve_card_base_height,
)
from .layout import adaptive_ring_card_layout, clamp_card, fit_card_size
from .widgets import SECONDARY, TEXT, center_view_at_y, rect


@dataclass(frozen=True)
class CardHeaderGeometry:
    """Non-overlapping horizontal layout positions for desktop card header items."""

    btn_x: float
    pill_x: float | None
    mode_x: float | None
    pager_x: float | None
    title_x: float
    title_w: float


def compute_card_header_layout(
    width: float,
    margin: float,
    *,
    title_gap: float = 8.0,
    btn_size: float = 26.0,
    show_text: bool = False,
    show_pill: bool = False,
    pill_w: float = 0.0,
    show_mode_pill: bool = False,
    mode_w: float = 84.0,
    show_pager: bool = False,
    pager_w: float = 66.0,
) -> CardHeaderGeometry:
    """Compute a single-pass right-to-left header budget with zero accessory overlap."""
    btn_x = width - margin - btn_size
    right_edge = (btn_x - 6.0) if not show_text else (width - margin)
    pill_x: float | None = None
    if show_pill:
        pill_x = right_edge - pill_w
        right_edge = pill_x - title_gap
    mode_x: float | None = None
    if show_mode_pill:
        mode_x = right_edge - mode_w
        right_edge = mode_x - 6.0
    pager_x: float | None = None
    if show_pager:
        pager_x = right_edge - pager_w
        right_edge = pager_x - 6.0
    title_x = margin
    title_w = max(1.0, right_edge - margin)
    return CardHeaderGeometry(
        btn_x=btn_x,
        pill_x=pill_x,
        mode_x=mode_x,
        pager_x=pager_x,
        title_x=title_x,
        title_w=title_w,
    )


class CardLayoutMixin:
    """Mixin providing layout and positioning for CardWindowController."""

    def _layout_card_header(self, width, margin, *, title_gap, header_center_y=None, title_height=18):
        show_pill = bool(getattr(self, "_card_show_pill", False))
        show_text = bool(getattr(self, "_card_show_text", False))
        btn_size = 26.0
        pill_w = self.card_status_pill.frame().size.width
        pill_h = self.card_status_pill.frame().size.height
        show_mode = hasattr(self, "card_mode_pill") and not self.card_mode_pill.isHidden()
        pager = getattr(self, "card_plan_pager", None)
        show_pager = pager is not None and not pager.isHidden()
        mode_w = 68.0 if (width <= 336 and (show_pager or show_pill)) else 84.0
        eff_gap = min(title_gap, 6.0) if (width <= 336 and show_mode and show_pager and show_pill) else title_gap
        geom = compute_card_header_layout(
            width,
            margin,
            title_gap=eff_gap,
            btn_size=btn_size,
            show_text=show_text,
            show_pill=show_pill,
            pill_w=pill_w,
            show_mode_pill=show_mode,
            mode_w=mode_w,
            show_pager=show_pager,
            pager_w=66.0,
        )
        if not show_text:
            if header_center_y is None:
                self.card_refresh_button.setFrame_(rect(geom.btn_x, 8, btn_size, btn_size))
            else:
                center_view_at_y(self.card_refresh_button, geom.btn_x, header_center_y - 2, btn_size, btn_size)
        if show_pill and geom.pill_x is not None:
            if header_center_y is None:
                self.card_status_pill.setFrame_(rect(geom.pill_x, 10, pill_w, pill_h))
            else:
                center_view_at_y(self.card_status_pill, geom.pill_x, header_center_y - 3, pill_w, pill_h)
        if show_mode and geom.mode_x is not None:
            if header_center_y is None:
                self.card_mode_pill.setFrame_(rect(geom.mode_x, 10, mode_w, 20.0))
            else:
                center_view_at_y(self.card_mode_pill, geom.mode_x, header_center_y - 3, mode_w, 20.0)
        if show_pager and geom.pager_x is not None:
            if header_center_y is None:
                pager.setFrame_(rect(geom.pager_x, 10, 66.0, 20.0))
            else:
                center_view_at_y(pager, geom.pager_x, header_center_y - 3, 66.0, 20.0)
        if header_center_y is None:
            self.card_title.setFrame_(rect(geom.title_x, 11, geom.title_w, title_height))
        else:
            center_view_at_y(self.card_title, geom.title_x, header_center_y, geom.title_w, title_height)
        return show_text, bool(getattr(self, "_card_show_updated", False))

    def _layout_card_agent_strip(self, size, margin: float, strip_y: float) -> None:
        if not (getattr(self, "_card_show_agents", False) and hasattr(self, "card_agent_strip")):
            return
        strip_w = max(1, size.width - 2 * margin)
        prev_w = self.card_agent_strip.frame().size.width
        self.card_agent_strip.setFrame_(rect(margin, strip_y, strip_w, 24))
        if abs(prev_w - strip_w) > 0.5 and getattr(self, "agent_snapshot", None) is not None:
            self.card_agent_strip.update(
                self.agent_snapshot, visible=self.card.isVisible(),
                include_idle=False, animate=False, on_click=self.show_details,
            )

    def layout_card(self):
        if not hasattr(self, "card_refresh_button"):
            return
        size = self.card_view.bounds().size
        if getattr(self, "view_mode", "plan") == "metered":
            self.layout_metered_card(size)
            return
        if is_stacked_plan_card_active(self):
            layout_stacked_card(self, size)
            return
        if self.quota_style == "ring":
            self.layout_ring_card(size)
            return
        margin, gutter = 14, 8
        count = max(1, len(self.display.readings))
        column_width = max(1, (size.width - margin * 2 - gutter * (count - 1)) / count)
        title_height, _, caption_height, updated_height = self.card_default_heights
        show_text, show_updated = self._layout_card_header(
            size.width, margin, title_gap=8, title_height=title_height,
        )
        show_agents = bool(getattr(self, "_card_show_agents", False))
        has_footer = show_text or show_updated

        slot_top = 32
        agent_reserve = 26 if show_agents else 0
        bottom_pad = (42 if has_footer else 14) + agent_reserve
        slot_height = max(59, size.height - slot_top - bottom_pad)
        bar_h = max(5, min(CARD_BAR_HEIGHT, 6))
        inner_top = slot_top + max(2, (slot_height - 58) / 2)
        bar_y = inner_top + 36
        for index, reading in enumerate(self.display.readings):
            kind = reading.kind
            x = margin + index * (column_width + gutter)
            self.card_slots[kind].setFrame_(rect(x, slot_top, column_width, slot_height))
            inner_x = x + 8
            inner_w = max(1, column_width - 16)
            self.card_titles[kind].setFrame_(rect(inner_x, inner_top, inner_w, caption_height))
            self.card_values[kind].setFrame_(rect(inner_x, inner_top + 12, inner_w, self.card_metric_height))
            self.card_bars[kind].setFrame_(rect(inner_x, bar_y, inner_w, bar_h))
            self.card_risks[kind].setFrame_(rect(inner_x, bar_y + bar_h + 1, inner_w, caption_height))
        self.card_empty_slot.setFrame_(rect(margin, slot_top, size.width - 2 * margin, slot_height))
        center_view_at_y(self.card_empty, margin + 8, slot_top + slot_height / 2,
                         max(1, size.width - 2 * (margin + 8)), 20)
        self._layout_card_agent_strip(size, margin, size.height - (64 if has_footer else 34))
        if show_text:
            button_width = 88
            button_x = size.width - 12 - button_width
            self.card_refresh_button.setFrame_(rect(button_x, size.height - 36, button_width, 28))
            footer_width = max(1, button_x - margin - 8)
        else:
            footer_width = max(1, size.width - 2 * margin)
        self.card_updated.setFrame_(rect(margin, size.height - 29, footer_width, updated_height))

    def layout_ring_card(self, size):
        readings = self.display.readings
        margin = RING_CARD_MARGIN
        # Wrapping AppKit labels put the visible text above their frame center.
        show_text, show_updated = self._layout_card_header(
            size.width, margin, title_gap=RING_GAP,
            header_center_y=RING_CARD_HEADER_CENTER + 1, title_height=18,
        )
        show_agents = bool(getattr(self, "_card_show_agents", False))
        has_footer = show_text or show_updated
        has_any_risk = any(r.risk for r in readings)
        layout = adaptive_ring_card_layout(
            size.width, size.height, len(readings),
            has_footer=has_footer, show_agents=show_agents, has_any_risk=has_any_risk,
        )
        num_font, pct_font = self._ring_fonts_for_diameter(layout.diameter, layout.stroke)
        block_h = layout.label_height + layout.gap_top_label + layout.diameter + (layout.risk_height if has_any_risk else 0.0)
        block_top = layout.slot_top + max(4.0, (layout.slot_height - block_h) / 2.0)
        ring_top = block_top + layout.label_height + layout.gap_top_label
        for reading, center in zip(readings, layout.centers):
            kind = reading.kind
            x = center - layout.column_width / 2
            self.card_slots[kind].setFrame_(rect(x, layout.slot_top, layout.column_width, layout.slot_height))
            ring = self.card_rings[kind]
            ring.setFrame_(rect(center - layout.diameter / 2, ring_top, layout.diameter, layout.diameter))
            ring.configure_style(stroke=layout.stroke, show_ticks=False)
            center_view_at_y(self.card_titles[kind], x + 4, block_top + layout.label_height / 2 + 1.5, max(1.0, layout.column_width - 8), 16)
            tone = TEXT if reading.tone == "neutral" else T.tone(reading.tone)
            self.card_values[kind].setAttributedStringValue_(
                self.ring_card_value(reading.value, tone, font=num_font, percent_font=pct_font, tone_role=reading.tone)
            )
            center_view_at_y(self.card_values[kind], x, ring_top + layout.diameter / 2 + 2.0, layout.column_width, 22)
            center_view_at_y(self.card_risks[kind], x + 2, ring_top + layout.diameter + 4.0 + layout.risk_height / 2.0, max(1.0, layout.column_width - 4), 14)
        empty_bottom = (48 if has_footer else 16) + (28 if show_agents else 0)
        self.card_empty_slot.setFrame_(rect(margin, 38, size.width - 2 * margin, max(64, size.height - 38 - empty_bottom)))
        center_view_at_y(self.card_empty, margin + 8, 38 + max(64, size.height - 38 - empty_bottom) / 2,
                         size.width - 2 * (margin + 8), 20)
        self._layout_card_agent_strip(size, margin, size.height - (62 if has_footer else 34))
        if show_text:
            button_width = 88
            button_x = size.width - margin - button_width
            center_view_at_y(self.card_refresh_button, button_x, layout.footer_center,
                             button_width, RING_ACTION_HEIGHT)
            footer_width = max(1, button_x - margin - RING_GAP)
        else:
            footer_width = max(1, size.width - 2 * margin)
        center_view_at_y(self.card_updated, margin, layout.footer_center + 2, footer_width, 16)

    def _ring_fonts_for_diameter(self, diameter: float, stroke: float):
        key = (round(diameter), round(stroke))
        if getattr(self, "_card_ring_font_key", None) == key:
            return self.card_ring_font, self.card_percent_font
        num_pt = max(10.0, float(round(diameter * 0.215)))
        pct_pt = max(8.0, float(round(diameter * 0.145)))
        budget = max(16.0, diameter - 2.0 * (stroke + 5.0))
        num_font = T.metric_sized(num_pt)
        pct_font = T.metric_sized(pct_pt)
        while (
            self.ring_card_value("100.0%", TEXT, font=num_font, percent_font=pct_font).size().width > budget
            and num_pt > 7.5
        ):
            num_pt -= 0.5
            pct_pt = max(6.5, pct_pt - 0.5)
            num_font = T.metric_sized(num_pt)
            pct_font = T.metric_sized(pct_pt)
        self._card_ring_font_key = key
        self.card_ring_font = num_font
        self.card_percent_font = pct_font
        return num_font, pct_font

    def ring_card_value(self, value, color, *, font=None, percent_font=None, tone_role: str | None = None):
        num_font = font or self.card_ring_font
        pct_font = percent_font or self.card_percent_font
        text = F.NSMutableAttributedString.alloc().initWithString_attributes_(value, {
            A.NSFontAttributeName: num_font,
            A.NSForegroundColorAttributeName: color,
            A.NSParagraphStyleAttributeName: self.card_ring_alignment,
        })
        if value.endswith("%"):
            if color == TEXT:
                pct_color = SECONDARY
            elif tone_role is not None:
                pct_color = T.tone_subdued(tone_role)
            else:
                pct_color = color.colorWithAlphaComponent_(0.75)
            idx = len(value) - 1
            text.addAttribute_value_range_(A.NSFontAttributeName, pct_font, F.NSMakeRange(idx, 1))
            text.addAttribute_value_range_(A.NSForegroundColorAttributeName, pct_color, F.NSMakeRange(idx, 1))
        return text

    def position_card(self, *, animate=False):
        if not self.card:
            return
        screens = [(s.visibleFrame().origin.x, s.visibleFrame().origin.y,
                    s.visibleFrame().size.width, s.visibleFrame().size.height) for s in A.NSScreen.screens()]
        size = self.card.frame().size
        prev_extra = getattr(self, "_card_agent_extra_height", 0)
        new_extra = 26 if getattr(self, "_card_show_agents", False) else 0
        base_h, stacked, was_stacked = resolve_card_base_height(self, size.height, prev_extra)
        min_h = self.card_min_height + new_extra
        desired_h = max(min_h, base_h + new_extra)
        width, height = fit_card_size(
            self.preferences.x, self.preferences.y, size.width, desired_h, screens,
            min_height=min_h,
        )
        current = self.card.frame()
        if (prev_extra != new_extra or stacked != was_stacked) and current.size.height > 0:
            raw_y = round(F.NSMaxY(current) - height)
        elif (new_extra > 0 or stacked) and self.preferences.y is not None:
            raw_y = round(self.preferences.y + self.preferences.height - height)
        else:
            raw_y = self.preferences.y
        x, y = clamp_card(self.preferences.x, raw_y, width, height, screens)
        target = rect(x, y, width, height)
        changed = (
            abs(current.origin.x - x) > 0.5
            or abs(current.origin.y - y) > 0.5
            or abs(current.size.width - width) > 0.5
            or abs(current.size.height - height) > 0.5
        )
        if (animate and changed and self.card.isVisible()
                and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion()):
            self.card.setFrame_display_animate_(target, True, True)
        else:
            self.card.setFrame_display_(target, True)
        self._card_agent_extra_height = new_extra
        self._card_was_stacked = stacked
        if new_extra == 0 and not stacked:
            self.preferences = replace(self.preferences, x=x, y=y, width=width, height=height)
        else:
            unexpanded_y = round(y + height - self.preferences.height)
            self.preferences = replace(self.preferences, x=x, y=unexpanded_y, width=width)

    def clamp_and_save_card(self):
        frame = self.card.frame()
        extra_h = getattr(self, "_card_agent_extra_height", 0)
        stacked = is_stacked_plan_card_active(self)
        new_height = (
            self.preferences.height
            if stacked
            else max(self.card_min_height, round(frame.size.height) - extra_h)
        )
        unexpanded_y = (
            round(frame.origin.y + frame.size.height - new_height)
            if (extra_h > 0 or stacked)
            else round(frame.origin.y)
        )
        self.preferences = replace(
            self.preferences,
            x=round(frame.origin.x),
            y=unexpanded_y,
            width=round(frame.size.width),
            height=new_height,
        )
        self.position_card(animate=True)
        self.save_preferences()
