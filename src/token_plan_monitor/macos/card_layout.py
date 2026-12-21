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
from .card_metered import layout_metered_card
from .card_plans import (
    is_any_stacked_card_active,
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
    status_as_dot: bool = False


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
    min_title_span: float = 0.0,
) -> CardHeaderGeometry:
    """Compute a single-pass right-to-left header budget with zero accessory overlap."""
    btn_x = width - margin - btn_size

    def _compute(eff_pill_w: float) -> tuple[float | None, float | None, float | None, float]:
        right_edge = (btn_x - 6.0) if not show_text else (width - margin)
        pill_x: float | None = None
        if show_pill:
            pill_x = right_edge - eff_pill_w
            right_edge = pill_x - title_gap
        mode_x: float | None = None
        if show_mode_pill:
            mode_x = right_edge - mode_w
            right_edge = mode_x - 6.0
        pager_x: float | None = None
        if show_pager:
            pager_x = right_edge - pager_w
            right_edge = pager_x - 6.0
        return pill_x, mode_x, pager_x, max(1.0, right_edge - margin)

    pill_x, mode_x, pager_x, title_w = _compute(pill_w)
    status_as_dot = False
    if min_title_span > 0.0 and show_pill and pill_w > 6.0 and title_w < min_title_span:
        pill_x, mode_x, pager_x, title_w = _compute(6.0)
        status_as_dot = True
    return CardHeaderGeometry(
        btn_x=btn_x,
        pill_x=pill_x,
        mode_x=mode_x,
        pager_x=pager_x,
        title_x=margin,
        title_w=title_w,
        status_as_dot=status_as_dot,
    )


class CardLayoutMixin:
    """Mixin providing layout and positioning for CardWindowController."""

    def _layout_card_header(self, width, margin, *, title_gap, header_center_y=None, title_height=18):
        show_pill = bool(getattr(self._ui, "_card_show_pill", False))
        show_text = bool(getattr(self._ui, "_card_show_text", False))
        btn_size = 26.0
        pill_w = self._ui.card_status_pill.frame().size.width
        pill_h = self._ui.card_status_pill.frame().size.height
        show_mode = hasattr(self._ui, "card_mode_pill") and not self._ui.card_mode_pill.isHidden()
        pager = getattr(self._ui, "card_plan_pager", None)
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
            min_title_span=72.0,
        )
        if not show_text:
            if header_center_y is None:
                self._ui.card_refresh_button.setFrame_(rect(geom.btn_x, 8, btn_size, btn_size))
            else:
                center_view_at_y(self._ui.card_refresh_button, geom.btn_x, header_center_y - 2, btn_size, btn_size)
            health_dot = getattr(self._ui, "card_health_dot", None)
            if health_dot is not None:
                dot_x = geom.btn_x + (btn_size - 6.0) / 2.0
                dot_y = (8 + (btn_size - 6.0) / 2.0) if header_center_y is None else (header_center_y - 2 - 3.0)
                health_dot.setFrame_(rect(dot_x, dot_y, 6.0, 6.0))
        status_dot = getattr(self._ui, "card_status_dot", None)
        if show_pill and geom.pill_x is not None:
            if geom.status_as_dot:
                self._ui.card_status_pill.setHidden_(True)
                if status_dot is None and hasattr(self._ui, "card_view"):
                    status_dot = T.surface(self._ui.card_view, geom.pill_x, 17, 6.0, 6.0, fill="info-dot", corner="pill", behind=False)
                    status_dot.setAccessibilityElement_(False)
                    self._ui.card_status_dot = status_dot
                if status_dot is not None:
                    tone_role = getattr(self._ui, "_card_status_tone_role", "info")
                    dot_role = f"{tone_role}-dot" if tone_role in ("ok", "warning", "error", "info") else "muted-dot"
                    status_dot.fill = dot_role
                    status_dot.setToolTip_(str(self._ui.card_status.stringValue()) or None)
                    dot_y = 17.0 if header_center_y is None else (header_center_y - 6.0)
                    status_dot.setFrame_(rect(geom.pill_x, dot_y, 6.0, 6.0))
                    status_dot.setHidden_(False)
                    status_dot.setNeedsDisplay_(True)
            else:
                if status_dot is not None:
                    status_dot.setHidden_(True)
                self._ui.card_status_pill.setHidden_(False)
                if header_center_y is None:
                    self._ui.card_status_pill.setFrame_(rect(geom.pill_x, 10, pill_w, pill_h))
                else:
                    center_view_at_y(self._ui.card_status_pill, geom.pill_x, header_center_y - 3, pill_w, pill_h)
        elif status_dot is not None:
            status_dot.setHidden_(True)
        if show_mode and geom.mode_x is not None:
            if header_center_y is None:
                self._ui.card_mode_pill.setFrame_(rect(geom.mode_x, 10, mode_w, 20.0))
            else:
                center_view_at_y(self._ui.card_mode_pill, geom.mode_x, header_center_y - 3, mode_w, 20.0)
        if show_pager and geom.pager_x is not None:
            if header_center_y is None:
                pager.setFrame_(rect(geom.pager_x, 10, 66.0, 20.0))
            else:
                center_view_at_y(pager, geom.pager_x, header_center_y - 3, 66.0, 20.0)
        title_icon = getattr(self._ui, "card_title_icon", None)
        title_x = geom.title_x
        title_w = geom.title_w
        want_icon = getattr(self._ui, "_has_card_title_icon", None)
        if want_icon is None and title_icon is not None:
            want_icon = not title_icon.isHidden()
        if title_icon is not None:
            show_icon = bool(want_icon and geom.title_w >= 68.0)
            title_icon.setHidden_(not show_icon)
            if show_icon:
                if header_center_y is None:
                    title_icon.setFrame_(rect(geom.title_x, 11 + (title_height - 14.0) / 2.0, 14.0, 14.0))
                else:
                    center_view_at_y(title_icon, geom.title_x, header_center_y, 14.0, 14.0)
                title_x = geom.title_x + 18.0
                title_w = max(1.0, geom.title_w - 18.0)
        if header_center_y is None:
            self._ui.card_title.setFrame_(rect(title_x, 11, title_w, title_height))
        else:
            center_view_at_y(self._ui.card_title, title_x, header_center_y, title_w, title_height)
        return show_text, bool(getattr(self._ui, "_card_show_updated", False))

    def _layout_card_agent_strip(self, size, margin: float, strip_y: float) -> None:
        if not (getattr(self._ui, "_card_show_agents", False) and hasattr(self._ui, "card_agent_strip")):
            return
        strip_w = max(1, size.width - 2 * margin)
        prev_w = self._ui.card_agent_strip.frame().size.width
        self._ui.card_agent_strip.setFrame_(rect(margin, strip_y, strip_w, 24))
        if getattr(self._ui, "agent_snapshot", None) is None:
            return
        live = bool(getattr(self._ui, "_card_live_resizing", False))
        bucket = round(strip_w / 8.0) if live else round(strip_w, 1)
        prev_bucket = getattr(self._ui, "_card_strip_width_bucket", None)
        if abs(prev_w - strip_w) > 0.5 and (not live or bucket != prev_bucket):
            self._ui._card_strip_width_bucket = bucket
            self._ui.card_agent_strip.update(
                self._ui.agent_snapshot, visible=self._ui.card.isVisible(),
                include_idle=False, animate=False, on_click=self._ui.details_ctrl.show_details,
            )

    def layout_card(self):
        if not hasattr(self._ui, "card_refresh_button"):
            return
        size = self._ui.card_view.bounds().size
        if getattr(self._ui, "view_mode", "plan") == "metered":
            layout_metered_card(self._ui, size)
            return
        if is_stacked_plan_card_active(self._ui):
            layout_stacked_card(self._ui, size)
            return
        if self._ui.quota_style == "ring":
            self.layout_ring_card(size)
            return
        margin, gutter = 14, 8
        count = max(1, len(self._ui.display.readings))
        column_width = max(1, (size.width - margin * 2 - gutter * (count - 1)) / count)
        title_height, _, caption_height, updated_height = self._ui.card_default_heights
        show_text, show_updated = self._layout_card_header(
            size.width, margin, title_gap=8, title_height=title_height,
        )
        show_agents = bool(getattr(self._ui, "_card_show_agents", False))
        has_footer = show_text or show_updated

        slot_top = 32
        agent_reserve = 26 if show_agents else 0
        bottom_pad = (42 if has_footer else 14) + agent_reserve
        slot_height = max(59, size.height - slot_top - bottom_pad)
        bar_h = max(5, min(CARD_BAR_HEIGHT, 6))
        inner_top = slot_top + max(2, (slot_height - 58) / 2)
        bar_y = inner_top + 36
        for index, reading in enumerate(self._ui.display.readings):
            kind = reading.kind
            x = margin + index * (column_width + gutter)
            self._ui.card_slots[kind].setFrame_(rect(x, slot_top, column_width, slot_height))
            inner_x = x + 8
            inner_w = max(1, column_width - 16)
            risk_lbl = self._ui.card_risks[kind]
            risk_text = reading.risk or ""
            inline_risk = False
            if risk_text and inner_w >= 86.0:
                t_w = float(self._ui.card_titles[kind].intrinsicContentSize().width)
                r_w = float(risk_lbl.intrinsicContentSize().width)
                if t_w + r_w + 6.0 <= inner_w:
                    inline_risk = True
            if inline_risk:
                r_w = min(inner_w * 0.55, float(risk_lbl.intrinsicContentSize().width) + 2.0)
                t_w = max(1.0, inner_w - r_w - 4.0)
                self._ui.card_titles[kind].setFrame_(rect(inner_x, inner_top, t_w, caption_height))
                risk_lbl.setAlignment_(A.NSTextAlignmentRight)
                risk_lbl.setFrame_(rect(inner_x + inner_w - r_w, inner_top, r_w, caption_height))
            else:
                self._ui.card_titles[kind].setFrame_(rect(inner_x, inner_top, inner_w, caption_height))
                risk_lbl.setAlignment_(A.NSTextAlignmentLeft)
                risk_lbl.setFrame_(rect(inner_x, bar_y + bar_h + 1, inner_w, caption_height))
            self._ui.card_values[kind].setFrame_(rect(inner_x, inner_top + 12, inner_w, self._ui.card_metric_height))
            self._ui.card_bars[kind].setFrame_(rect(inner_x, bar_y, inner_w, bar_h))
        self._ui.card_empty_slot.setFrame_(rect(margin, slot_top, size.width - 2 * margin, slot_height))
        center_view_at_y(self._ui.card_empty, margin + 8, slot_top + slot_height / 2,
                         max(1, size.width - 2 * (margin + 8)), 20)
        self._layout_card_agent_strip(size, margin, size.height - (64 if has_footer else 34))
        if show_text:
            button_width = 88
            button_x = size.width - 12 - button_width
            self._ui.card_refresh_button.setFrame_(rect(button_x, size.height - 36, button_width, 28))
            footer_width = max(1, button_x - margin - 8)
        else:
            footer_width = max(1, size.width - 2 * margin)
        self._ui.card_updated.setFrame_(rect(margin, size.height - 29, footer_width, updated_height))

    def layout_ring_card(self, size):
        readings = self._ui.display.readings
        margin = RING_CARD_MARGIN
        # Wrapping AppKit labels put the visible text above their frame center.
        show_text, show_updated = self._layout_card_header(
            size.width, margin, title_gap=RING_GAP,
            header_center_y=RING_CARD_HEADER_CENTER + 1, title_height=18,
        )
        show_agents = bool(getattr(self._ui, "_card_show_agents", False))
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
            self._ui.card_slots[kind].setFrame_(rect(x, layout.slot_top, layout.column_width, layout.slot_height))
            ring = self._ui.card_rings[kind]
            ring.setFrame_(rect(center - layout.diameter / 2, ring_top, layout.diameter, layout.diameter))
            ring.configure_style(stroke=layout.stroke, show_ticks=False)
            center_view_at_y(self._ui.card_titles[kind], x + 4, block_top + layout.label_height / 2 + 1.5, max(1.0, layout.column_width - 8), 16)
            tone = TEXT if reading.tone == "neutral" else T.tone(reading.tone)
            self._ui.card_values[kind].setAttributedStringValue_(
                self.ring_card_value(reading.value, tone, font=num_font, percent_font=pct_font, tone_role=reading.tone)
            )
            center_view_at_y(self._ui.card_values[kind], x, ring_top + layout.diameter / 2 + 2.0, layout.column_width, 22)
            center_view_at_y(self._ui.card_risks[kind], x + 2, ring_top + layout.diameter + 4.0 + layout.risk_height / 2.0, max(1.0, layout.column_width - 4), 14)
        empty_bottom = (48 if has_footer else 16) + (28 if show_agents else 0)
        self._ui.card_empty_slot.setFrame_(rect(margin, 38, size.width - 2 * margin, max(64, size.height - 38 - empty_bottom)))
        center_view_at_y(self._ui.card_empty, margin + 8, 38 + max(64, size.height - 38 - empty_bottom) / 2,
                         size.width - 2 * (margin + 8), 20)
        self._layout_card_agent_strip(size, margin, size.height - (62 if has_footer else 34))
        if show_text:
            button_width = 88
            button_x = size.width - margin - button_width
            center_view_at_y(self._ui.card_refresh_button, button_x, layout.footer_center,
                             button_width, RING_ACTION_HEIGHT)
            footer_width = max(1, button_x - margin - RING_GAP)
        else:
            footer_width = max(1, size.width - 2 * margin)
        center_view_at_y(self._ui.card_updated, margin, layout.footer_center + 2, footer_width, 16)

    def _ring_fonts_for_diameter(self, diameter: float, stroke: float):
        key = (round(diameter), round(stroke))
        if getattr(self._ui, "_card_ring_font_key", None) == key:
            return self._ui.card_ring_font, self._ui.card_percent_font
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
        self._ui._card_ring_font_key = key
        self._ui.card_ring_font = num_font
        self._ui.card_percent_font = pct_font
        return num_font, pct_font

    def ring_card_value(self, value, color, *, font=None, percent_font=None, tone_role: str | None = None):
        num_font = font or self._ui.card_ring_font
        pct_font = percent_font or self._ui.card_percent_font
        text = F.NSMutableAttributedString.alloc().initWithString_attributes_(value, {
            A.NSFontAttributeName: num_font,
            A.NSForegroundColorAttributeName: color,
            A.NSParagraphStyleAttributeName: self._ui.card_ring_alignment,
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
        ui = getattr(self, "_ui", self)
        if not ui.card:
            return
        screens = [(s.visibleFrame().origin.x, s.visibleFrame().origin.y,
                    s.visibleFrame().size.width, s.visibleFrame().size.height) for s in A.NSScreen.screens()]
        size = ui.card.frame().size
        prev_extra = getattr(ui, "_card_agent_extra_height", 0)
        new_extra = 26 if getattr(ui, "_card_show_agents", False) else 0
        base_h, stacked, was_stacked = resolve_card_base_height(ui, size.height, prev_extra)
        min_h = self.card_min_height + new_extra
        desired_h = max(min_h, base_h + new_extra)
        width, height = fit_card_size(
            ui.preferences.x, ui.preferences.y, size.width, desired_h, screens,
            min_height=min_h,
        )
        current = ui.card.frame()
        if (prev_extra != new_extra or stacked != was_stacked) and current.size.height > 0:
            raw_y = round(F.NSMaxY(current) - height)
        elif (new_extra > 0 or stacked) and ui.preferences.y is not None:
            raw_y = round(ui.preferences.y + ui.preferences.height - height)
        else:
            raw_y = ui.preferences.y
        x, y = clamp_card(ui.preferences.x, raw_y, width, height, screens)
        target = rect(x, y, width, height)
        changed = (
            abs(current.origin.x - x) > 0.5
            or abs(current.origin.y - y) > 0.5
            or abs(current.size.width - width) > 0.5
            or abs(current.size.height - height) > 0.5
        )
        if changed:
            if (animate and ui.card.isVisible()
                    and getattr(ui, "_live_ui", False) and not M.prefers_reduced_motion()):
                ui.card.setFrame_display_animate_(target, True, True)
            else:
                ui.card.setFrame_display_(target, True)
        ui._card_agent_extra_height = new_extra
        ui._card_was_stacked = stacked
        if new_extra == 0 and not stacked:
            ui.preferences = replace(ui.preferences, x=x, y=y, width=width, height=height)
        else:
            unexpanded_y = round(y + height - ui.preferences.height)
            ui.preferences = replace(ui.preferences, x=x, y=unexpanded_y, width=width)

    def clamp_and_save_card(self):
        ui = getattr(self, "_ui", self)
        frame = ui.card.frame()
        extra_h = getattr(ui, "_card_agent_extra_height", 0)
        stacked = is_any_stacked_card_active(ui)
        new_height = (
            ui.preferences.height
            if stacked
            else max(self.card_min_height, round(frame.size.height) - extra_h)
        )
        unexpanded_y = (
            round(frame.origin.y + frame.size.height - new_height)
            if (extra_h > 0 or stacked)
            else round(frame.origin.y)
        )
        ui.preferences = replace(
            ui.preferences,
            x=round(frame.origin.x),
            y=unexpanded_y,
            width=round(frame.size.width),
            height=new_height,
        )
        self.position_card(animate=True)
        ui.card_ctrl.save_preferences()
