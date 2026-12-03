"""Desktop card window lifecycle, layout, materials, and preferences for macOS."""
from __future__ import annotations

from dataclasses import replace

import AppKit as A
import Foundation as F

from ..appearance import (
    CARD_BAR_HEIGHT,
    CARD_RING_SIZE,
    RING_ACTION_HEIGHT,
    RING_CARD_FONTS,
    RING_CARD_HEADER_CENTER,
    RING_CARD_MARGIN,
    RING_CARD_MIN_HEIGHT,
    RING_CARD_PERCENT_SIZE,
    RING_CARD_VALUE_WIDTH,
    RING_GAP,
    ring_card_layout,
)
from ..models import CARD_MIN_HEIGHT, CARD_MIN_WIDTH, QueryError, WINDOW_ORDER
from ..metered_presentation import metered_card_view_model
from ..presentation import WINDOW_LABELS, card_shows_updated, card_title, hover_summary, window_label
from ..agent_presentation import visible_hud_sessions
from . import motion as M
from . import theme as T
from .agent_widgets import AgentStripView
from .layout import clamp_card, fit_card_size, lowest_windows
from .metered_views import SegmentedPillView
from .quota_bar import QuotaBar
from .quota_ring import QuotaRing
from .widgets import (
    CardPanel,
    CardRefreshButton,
    CardView,
    DESKTOP_CARD_BEHAVIOR,
    DESKTOP_CARD_LEVEL,
    FLOATING_CARD_BEHAVIOR,
    SECONDARY,
    StatusPill,
    TEXT,
    alert,
    button,
    center_view_at_y,
    rect,
    status_tone_role,
    text_label,
)


class CardWindowMixin:
    @property
    def card_min_height(self):
        return RING_CARD_MIN_HEIGHT if self.quota_style == "ring" else CARD_MIN_HEIGHT

    def create_card(self):
        saved_height = self.preferences.height
        self.card = CardPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, self.preferences.width, self.preferences.height),
            A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel,
            A.NSBackingStoreBuffered, False)
        self.card.owner = self
        self.card.setReleasedWhenClosed_(False)
        self.card.setOpaque_(False)
        self.card.setBackgroundColor_(A.NSColor.clearColor())
        self.card.setHasShadow_(True)
        self.card.setHidesOnDeactivate_(False)
        self.card.setBecomesKeyOnlyIfNeeded_(False)
        self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height))
        self.card_view = CardView.alloc().initWithFrame_(rect(0, 0, self.preferences.width, self.preferences.height))
        self.card_view.owner = self
        self.card.setContentView_(self.card_view)
        self.position_card()
        if self.preferences.height > saved_height:
            self.save_preferences()
        self.sync_card_visibility()

    def _set_quota_style(self, style):
        if self.quota_style == style:
            return
        self.quota_style = style
        if self.card is not None:
            height = self.card.frame().size.height
            self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height))
            if height < self.card_min_height:
                self.position_card()
                self.save_preferences()
            if self.card.isVisible():
                self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()

    def _layout_card_header(self, width, margin, *, title_gap, header_center_y=None, title_height=18):
        show_pill = bool(getattr(self, "_card_show_pill", False))
        show_text = bool(getattr(self, "_card_show_text", False))
        btn_size = 26
        btn_x = width - margin - btn_size
        if not show_text:
            if header_center_y is None:
                self.card_refresh_button.setFrame_(rect(btn_x, 8, btn_size, btn_size))
            else:
                center_view_at_y(self.card_refresh_button, btn_x, header_center_y - 2, btn_size, btn_size)
        pill_w = self.card_status_pill.frame().size.width
        pill_h = self.card_status_pill.frame().size.height
        right_bound = (btn_x - 6) if not show_text else (width - margin)
        if show_pill:
            pill_x = max(margin + 1, right_bound - pill_w)
            if header_center_y is None:
                self.card_status_pill.setFrame_(rect(pill_x, 10, pill_w, pill_h))
            else:
                center_view_at_y(self.card_status_pill, pill_x, header_center_y - 3, pill_w, pill_h)
            title_right = pill_x - title_gap
        else:
            title_right = right_bound
        if hasattr(self, "card_mode_pill") and not self.card_mode_pill.isHidden():
            mode_w, mode_h = 84, 20
            mode_x = max(margin + 40, title_right - mode_w)
            if header_center_y is None:
                self.card_mode_pill.setFrame_(rect(mode_x, 10, mode_w, mode_h))
            else:
                center_view_at_y(self.card_mode_pill, mode_x, header_center_y - 3, mode_w, mode_h)
            title_right = mode_x - 6
        title_w = max(1, title_right - margin)
        if header_center_y is None:
            self.card_title.setFrame_(rect(margin, 11, title_w, title_height))
        else:
            center_view_at_y(self.card_title, margin, header_center_y, title_w, title_height)
        return show_text, bool(getattr(self, "_card_show_updated", False))

    def layout_card(self):
        if not hasattr(self, "card_refresh_button"):
            return
        size = self.card_view.bounds().size
        if getattr(self, "view_mode", "plan") == "metered":
            self.layout_metered_card(size)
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
        if show_agents and hasattr(self, "card_agent_strip"):
            strip_y = size.height - (64 if has_footer else 34)
            strip_w = max(1, size.width - 2 * margin)
            prev_w = self.card_agent_strip.frame().size.width
            self.card_agent_strip.setFrame_(rect(margin, strip_y, strip_w, 24))
            if abs(prev_w - strip_w) > 0.5 and getattr(self, "agent_snapshot", None) is not None:
                self.card_agent_strip.update(
                    self.agent_snapshot, visible=self.card.isVisible(),
                    include_idle=False, animate=False, on_click=self.show_details,
                )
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
        layout = ring_card_layout(size.width, size.height, len(readings))
        margin = RING_CARD_MARGIN
        # Wrapping AppKit labels put the visible text above their frame center.
        show_text, show_updated = self._layout_card_header(
            size.width, margin, title_gap=RING_GAP,
            header_center_y=RING_CARD_HEADER_CENTER + 1, title_height=18,
        )
        show_agents = bool(getattr(self, "_card_show_agents", False))
        has_footer = show_text or show_updated

        ring_top = layout.ring_top + (6 if not has_footer else 0) - (13 if show_agents else 0)
        ring_top = max(36, ring_top)
        slot_top = max(32, ring_top - 16)
        slot_bottom = ring_top + CARD_RING_SIZE + RING_GAP + 10
        slot_height = max(76, slot_bottom - slot_top)
        for reading, center in zip(readings, layout.centers):
            kind = reading.kind
            x = center - layout.column_width / 2
            self.card_slots[kind].setFrame_(rect(x, slot_top, layout.column_width, slot_height))
            self.card_rings[kind].setFrame_(rect(center - CARD_RING_SIZE / 2, ring_top,
                                                 CARD_RING_SIZE, CARD_RING_SIZE))
            center_view_at_y(self.card_titles[kind], x, ring_top - RING_GAP + 2, layout.column_width, 16)
            center_view_at_y(self.card_values[kind], x, ring_top + CARD_RING_SIZE / 2 + 2.5,
                             layout.column_width, 22)
            center_view_at_y(self.card_risks[kind], x, ring_top + CARD_RING_SIZE + RING_GAP,
                             layout.column_width, 14)
        empty_bottom = (48 if has_footer else 16) + (28 if show_agents else 0)
        self.card_empty_slot.setFrame_(rect(margin, 38, size.width - 2 * margin, max(64, size.height - 38 - empty_bottom)))
        center_view_at_y(self.card_empty, margin + 8, 38 + max(64, size.height - 38 - empty_bottom) / 2,
                         size.width - 2 * (margin + 8), 20)
        if show_agents and hasattr(self, "card_agent_strip"):
            strip_y = size.height - (62 if has_footer else 34)
            strip_w = max(1, size.width - 2 * margin)
            prev_w = self.card_agent_strip.frame().size.width
            self.card_agent_strip.setFrame_(rect(margin, strip_y, strip_w, 24))
            if abs(prev_w - strip_w) > 0.5 and getattr(self, "agent_snapshot", None) is not None:
                self.card_agent_strip.update(
                    self.agent_snapshot, visible=self.card.isVisible(),
                    include_idle=False, animate=False, on_click=self.show_details,
                )
        if show_text:
            button_width = 88
            button_x = size.width - margin - button_width
            center_view_at_y(self.card_refresh_button, button_x, layout.footer_center,
                             button_width, RING_ACTION_HEIGHT)
            footer_width = max(1, button_x - margin - RING_GAP)
        else:
            footer_width = max(1, size.width - 2 * margin)
        center_view_at_y(self.card_updated, margin, layout.footer_center + 2, footer_width, 16)

    def ring_card_value(self, value, color):
        text = F.NSMutableAttributedString.alloc().initWithString_attributes_(value, {
            A.NSFontAttributeName: self.card_ring_font,
            A.NSForegroundColorAttributeName: color,
            A.NSParagraphStyleAttributeName: self.card_ring_alignment,
        })
        if value.endswith("%"):
            text.addAttribute_value_range_(A.NSFontAttributeName, self.card_percent_font,
                                           F.NSMakeRange(len(value) - 1, 1))
        return text

    def render_card(self):
        if self.card is None:
            return
        had_values = hasattr(self, "card_values")
        if not had_values:
            self._ensure_card_subviews()
        if self._sync_card_mode(had_values):
            return
        display = self.display
        use_rings = self.quota_style == "ring"
        animate_data = had_values and self.card.isVisible() and not M.prefers_reduced_motion()
        tone_role = self._render_card_header(display, use_rings)
        self._render_card_slots(display, use_rings, animate_data)
        self._render_card_footer_and_agents(display, use_rings, had_values, tone_role)

    def _ensure_card_subviews(self):
        effect = A.NSVisualEffectView.alloc().initWithFrame_(self.card_view.bounds())
        effect.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        effect.setMaterial_(A.NSVisualEffectMaterialPopover)
        effect.setBlendingMode_(A.NSVisualEffectBlendingModeBehindWindow)
        effect.setWantsLayer_(True)
        effect.layer().setCornerRadius_(T.RADIUS_HUD)
        effect.layer().setCornerCurve_(T.CORNER_CURVE)
        effect.layer().setMasksToBounds_(True)
        effect.layer().setBorderWidth_(0.0)
        self.card_view.addSubview_(effect)
        self.materials = [effect]
        self.card_title = text_label(self.card_view, "", 16, 11, 160, role="kind", bold=True)
        self.card_title.setMaximumNumberOfLines_(1)
        self.card_title.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.card_status_pill = StatusPill.alloc().initWithFrame_(rect(200, 11, 80, 20))
        self.card_view.addSubview_(self.card_status_pill)
        self.card_status = self.card_status_pill._label
        self.card_empty_slot = T.surface(
            self.card_view, 16, 40, 288, 68, fill="slot", corner=T.RADIUS_BENTO, behind=False
        )
        self.card_empty_slot.setAccessibilityElement_(False)
        self.card_slots, self.card_bars = {}, {}
        self.card_titles, self.card_values, self.card_risks, self.card_rings = {}, {}, {}, {}
        for i, kind in enumerate(WINDOW_ORDER):
            x = 14 + i * 100
            slot = T.surface(
                self.card_view, x, 34, 94, 60, fill="slot", corner=T.RADIUS_BENTO, behind=False
            )
            slot.setAccessibilityElement_(False)
            self.card_slots[kind] = slot
            self.card_titles[kind] = text_label(
                self.card_view, "", x + 8, 38, 80, role="caption", color=SECONDARY
            )
            ring = QuotaRing.alloc().initWithFrame_(rect(x, 51, CARD_RING_SIZE, CARD_RING_SIZE))
            ring.setHidden_(True)
            self.card_rings[kind] = ring
            self.card_view.addSubview_(ring)
            self.card_values[kind] = text_label(
                self.card_view, "—", x + 8, 51, 80, role="metric", bold=True, numeric=True
            )
            self.card_values[kind].setAccessibilityLabel_(f"{WINDOW_LABELS[kind]}剩余容量")
            bar = QuotaBar.alloc().initWithFrame_(rect(x + 8, 75, 80, CARD_BAR_HEIGHT))
            bar.setAccessibilityElement_(False)
            self.card_bars[kind] = bar
            self.card_view.addSubview_(bar)
            self.card_risks[kind] = text_label(self.card_view, "", x + 8, 82, 80, role="caption")
        metric = self.card_values[WINDOW_ORDER[0]]
        self.card_metric_font = metric.font()
        self.card_metric_height = metric.frame().size.height
        self.card_ring_font = T.metric_sized(RING_CARD_FONTS.value)
        self.card_percent_font = T.metric_sized(RING_CARD_PERCENT_SIZE)
        self.card_ring_alignment = A.NSMutableParagraphStyle.alloc().init()
        self.card_ring_alignment.setAlignment_(A.NSTextAlignmentCenter)
        while (
            self.ring_card_value("100.0%", TEXT).size().width > RING_CARD_VALUE_WIDTH
            and self.card_ring_font.pointSize() > 1
        ):
            self.card_ring_font = T.metric_sized(self.card_ring_font.pointSize() - 0.5)
        self.card_empty = text_label(self.card_view, "", 24, 57, 272, role="body", color=SECONDARY)
        self.card_empty.setAlignment_(A.NSTextAlignmentCenter)
        self.card_updated = text_label(
            self.card_view, "", 16, 108, 220, role="caption", color=SECONDARY, numeric=True
        )
        self.card_refresh_button = button(
            self.card_view, "", 304, 116, 32, self.actions, "refresh",
            key="\r", view_type=CardRefreshButton,
        )
        self.card_refresh_image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            "arrow.clockwise", "立即刷新"
        )
        icon = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
            RING_CARD_FONTS.icon, A.NSFontWeightMedium
        )
        self.card_ring_refresh_image = self.card_refresh_image.imageWithSymbolConfiguration_(icon)
        self.card_default_fonts = tuple(
            view.font()
            for view in (self.card_title, self.card_status, self.card_updated, self.card_refresh_button)
        )
        self.card_default_heights = tuple(
            view.frame().size.height
            for view in (
                self.card_title, self.card_status, self.card_titles[WINDOW_ORDER[0]], self.card_updated
            )
        )
        self.card_refresh_button.setImagePosition_(A.NSImageOnly)
        self.card_refresh_button.setAccessibilityLabel_("立即刷新")
        self.card_refresh_button.setToolTip_("立即刷新")
        self.card.setInitialFirstResponder_(self.card_refresh_button)
        self.card_agent_strip = AgentStripView.alloc().initWithFrame_(rect(14, 100, 320, 24))
        self.card_agent_strip.setHidden_(True)
        self.card_view.addSubview_(self.card_agent_strip)
        self.card_mode_pill = SegmentedPillView.alloc().initWithFrame_(rect(160, 10, 84, 20))
        self.card_mode_pill.configure(
            ("套餐", "按量"), 0, lambda idx: self.set_view_mode("metered" if idx == 1 else "plan"),
        )
        self.card_mode_pill.setHidden_(True)
        self.card_view.addSubview_(self.card_mode_pill)
        self._ensure_metered_card_subviews()

    def _ensure_metered_card_subviews(self):
        self._card_metered_prev_values = {}
        self.card_metered_slots = []
        self.card_metered_titles = []
        self.card_metered_values = []
        self.card_metered_subs = []
        self.card_metered_bars = []
        for idx in range(3):
            slot = T.surface(
                self.card_view, 14 + idx * 100, 34, 94, 60,
                fill="slot", corner=T.RADIUS_BENTO, behind=False,
            )
            slot.setHidden_(True)
            self.card_metered_slots.append(slot)
            t_lbl = text_label(self.card_view, "", 22, 38, 80, role="caption", color=SECONDARY)
            v_lbl = text_label(self.card_view, "—", 22, 51, 80, role="metric", bold=True, numeric=True)
            s_lbl = text_label(self.card_view, "", 22, 82, 80, role="caption", color=SECONDARY)
            for lbl_v in (t_lbl, v_lbl, s_lbl):
                lbl_v.setMaximumNumberOfLines_(1)
                lbl_v.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                lbl_v.setHidden_(True)
            bar_track = T.surface(self.card_view, 22, 75, 80, 5, fill="well-inset", corner=2.5, behind=False)
            bar_fill = T.surface(bar_track, 0, 0, 0, 5, fill="metered-cost_official", corner=2.5, behind=False)
            bar_track._fill = bar_fill
            bar_track.setHidden_(True)
            self.card_metered_titles.append(t_lbl)
            self.card_metered_values.append(v_lbl)
            self.card_metered_subs.append(s_lbl)
            self.card_metered_bars.append(bar_track)

    def _sync_card_mode(self, had_values: bool) -> bool:
        has_metered = bool(getattr(self, "metered_state", None) and self.metered_state.accounts)
        if hasattr(self, "card_mode_pill"):
            self.card_mode_pill.setHidden_(not has_metered)
            if has_metered:
                self.card_mode_pill.set_selected(
                    1 if getattr(self, "view_mode", "plan") == "metered" else 0,
                    animate=False,
                )
        if getattr(self, "view_mode", "plan") == "metered":
            self._render_metered_card(had_values)
            return True
        for idx in range(len(getattr(self, "card_metered_slots", ()))):
            self.card_metered_slots[idx].setHidden_(True)
            self.card_metered_titles[idx].setHidden_(True)
            self.card_metered_values[idx].setHidden_(True)
            self.card_metered_subs[idx].setHidden_(True)
            self.card_metered_bars[idx].setHidden_(True)
        return False

    def _render_card_header(self, display, use_rings: bool) -> str:
        self.card_title.setStringValue_(card_title(self.state))
        text, tone_role = status_tone_role(self.state, display)
        if use_rings:
            sizes = RING_CARD_FONTS
            fonts = (
                T.sized_font(sizes.title, "semibold"),
                T.sized_font(11, "semibold"),
                T.metric_sized(sizes.caption, "regular"),
                T.sized_font(sizes.action, "medium"),
            )
        else:
            fonts = (
                self.card_default_fonts[0],
                T.sized_font(11, "semibold"),
                self.card_default_fonts[2],
                self.card_default_fonts[3],
            )
        for view, font in zip((self.card_title, self.card_status, self.card_updated, self.card_refresh_button), fonts):
            view.setFont_(font)
        self.card_status_pill.set_status(text, tone_role)
        show_pill = display.status != "数据正常" or self.state.is_refreshing
        self._card_show_pill = show_pill
        self.card_status_pill.setHidden_(not show_pill)
        return tone_role

    def _render_card_slots(self, display, use_rings: bool, animate_data: bool) -> None:
        readings = {row.kind: row for row in display.readings}
        lowest = lowest_windows(self.state)
        period_font = T.sized_font(RING_CARD_FONTS.period, "medium") if use_rings else T.label_font(role="caption")
        caption_font = T.sized_font(RING_CARD_FONTS.caption) if use_rings else T.label_font(role="caption")
        alignment = A.NSTextAlignmentCenter if use_rings else A.NSTextAlignmentLeft
        threshold = float(self.state.alert_threshold_percent)

        for kind in WINDOW_ORDER:
            row = readings.get(kind)
            ring = self.card_rings[kind]
            slot = self.card_slots[kind]
            bar = self.card_bars[kind]
            ring.setHidden_(not use_rings or row is None)
            slot.setHidden_(row is None)
            bar.setHidden_(use_rings or row is None)
            for view in (self.card_titles[kind], self.card_values[kind], self.card_risks[kind]):
                view.setHidden_(row is None)
                view.setAlignment_(alignment)
            if row is None:
                continue
            is_lowest = kind in lowest and len(readings) > 1
            if row.tone != "neutral":
                slot.fill = f"{row.tone}-tint"
            elif is_lowest:
                slot.fill = "slot-active"
            else:
                slot.fill = "slot"
            slot.border_role = None
            slot.border_width = 0.0
            slot.setNeedsDisplay_(True)
            if use_rings:
                ring.set_reading(row, threshold_percent=threshold, animate=animate_data)
            else:
                bar.set_reading(row, threshold_percent=threshold, animate=animate_data)
            tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
            self.card_titles[kind].setStringValue_(window_label(row))
            self.card_titles[kind].setFont_(period_font)
            value = self.card_values[kind]
            if use_rings:
                value.setAttributedStringValue_(self.ring_card_value(row.value, tone))
            else:
                value.setFont_(self.card_metric_font)
                value.setStringValue_(row.value)
                value.setTextColor_(tone)
            value.setAccessibilityValue_("，".join(filter(None, (row.value, row.risk))))
            self.card_risks[kind].setStringValue_(row.risk)
            self.card_risks[kind].setFont_(caption_font)
            self.card_risks[kind].setTextColor_(tone)
        self.card_empty.setHidden_(bool(readings))
        self.card_empty_slot.setHidden_(bool(readings))
        self.card_empty.setStringValue_(
            "连接账号后查看套餐余量" if self.state.status == "unconfigured" else "尚无套餐余量记录"
        )

    def _render_card_footer_and_agents(self, display, use_rings: bool, had_values: bool, tone_role: str) -> None:
        show_updated = card_shows_updated(self.state, display)
        self._card_show_updated = show_updated
        self.card_updated.setStringValue_(display.updated if show_updated else "")
        self.card_updated.setHidden_(not show_updated)
        show_text = display.action in ("连接账号", "检查凭据", "重试")
        self._card_show_text = show_text
        self.card_refresh_button.setTitle_(display.action if show_text else "")
        self.card_refresh_button.setImage_(self.card_ring_refresh_image if use_rings else self.card_refresh_image)
        self.card_refresh_button.setImagePosition_(A.NSNoImage if show_text else A.NSImageOnly)
        self.card_refresh_button.setIdentifier_(display.command)
        self.card_refresh_button.setEnabled_(display.action_enabled)
        self.card_refresh_button.setAccessibilityLabel_(display.action)
        self.card_refresh_button.setToolTip_(display.action)
        self.card_view.setToolTip_(
            hover_summary(self.state, display, agent_snapshot=getattr(self, "agent_snapshot", None))
            + "\n拖动移动，边缘或角落调整大小"
        )
        agent_prefs = getattr(self, "agent_preferences", None)
        agent_snap = getattr(self, "agent_snapshot", None)
        show_agents = bool(
            agent_prefs is not None
            and agent_prefs.enabled
            and agent_prefs.show_on_card
            and visible_hud_sessions(agent_snap, include_idle=False)
        )
        self._card_show_agents = show_agents
        extra_h = 26 if show_agents else 0
        self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height + extra_h))
        self.position_card(animate=had_values and self.card.isVisible())
        self.layout_card()
        if hasattr(self, "card_agent_strip"):
            self.card_agent_strip.update(
                agent_snap if show_agents else None,
                visible=self.card.isVisible(),
                include_idle=False,
                animate=had_values and self.card.isVisible(),
                on_click=self.show_details,
            )
        self.card_refresh_button.set_refreshing(self.state.is_refreshing, visible=self.card.isVisible())
        self.card_refresh_button.setNeedsDisplay_(True)
        self.update_refresh_visibility(animate=False)
        self.card_status_pill.set_pulsing(self._card_show_pill and tone_role == "info" and self.card.isVisible())
        self.apply_materials()

    def layout_metered_card(self, size):
        margin, gutter = 14, 8
        count = 3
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
        inner_top = slot_top + max(2, (slot_height - 58) / 2)
        for idx in range(3):
            x = margin + idx * (column_width + gutter)
            self.card_metered_slots[idx].setFrame_(rect(x, slot_top, column_width, slot_height))
            inner_x = x + 8
            inner_w = max(1, column_width - 16)
            self.card_metered_titles[idx].setFrame_(rect(inner_x, inner_top, inner_w, caption_height))
            self.card_metered_values[idx].setFrame_(rect(inner_x, inner_top + 12, inner_w, self.card_metric_height))
            bar = self.card_metered_bars[idx]
            bar.setFrame_(rect(inner_x, inner_top + 36, inner_w, 5))
            ratio = getattr(bar, "_ratio", None)
            if ratio is not None:
                bar._fill.setFrame_(rect(0, 0, max(0.0, inner_w * min(1.0, max(0.0, ratio))), 5))
            self.card_metered_subs[idx].setFrame_(rect(inner_x, inner_top + 43, inner_w, caption_height))
        if show_agents and hasattr(self, "card_agent_strip"):
            strip_y = size.height - (64 if has_footer else 34)
            self.card_agent_strip.setFrame_(rect(margin, strip_y, max(1, size.width - 2 * margin), 24))
        self.card_updated.setFrame_(rect(margin, size.height - 29, max(1, size.width - 2 * margin), updated_height))

    def _render_metered_card(self, had_values: bool):
        for kind in WINDOW_ORDER:
            self.card_slots[kind].setHidden_(True)
            self.card_rings[kind].setHidden_(True)
            self.card_bars[kind].setHidden_(True)
            self.card_titles[kind].setHidden_(True)
            self.card_values[kind].setHidden_(True)
            self.card_risks[kind].setHidden_(True)
        self.card_empty.setHidden_(True)
        self.card_empty_slot.setHidden_(True)

        vm = metered_card_view_model(self.metered_state)
        self.card_title.setFont_(self.card_default_fonts[0])
        self.card_title.setStringValue_(vm.title)
        self.card_status_pill.set_status(vm.status_badge, vm.status_tone)
        show_pill = vm.status_badge != "按量正常"
        self._card_show_pill = show_pill
        self.card_status_pill.setHidden_(not show_pill)

        animate_tick = had_values and self.card.isVisible() and not M.prefers_reduced_motion()
        for idx, col in enumerate(vm.columns):
            slot = self.card_metered_slots[idx]
            t_lbl = self.card_metered_titles[idx]
            v_lbl = self.card_metered_values[idx]
            s_lbl = self.card_metered_subs[idx]
            bar = self.card_metered_bars[idx]
            for v in (slot, t_lbl, v_lbl, s_lbl):
                v.setHidden_(False)
            slot.fill = f"{col.tone}-tint" if col.tone in ("warning", "error") else ("slot-active" if idx == 0 else "slot")
            slot.setNeedsDisplay_(True)
            t_lbl.setStringValue_(col.title)
            prev_val = self._card_metered_prev_values.get(idx)
            val_font = self.card_metric_font if len(col.value) <= 6 else T.metric_sized(16, "semibold")
            v_lbl.setFont_(val_font)
            v_lbl.setStringValue_(col.value)
            v_lbl.setTextColor_(TEXT if col.tone == "neutral" else T.tone(col.tone))
            if animate_tick and prev_val is not None and prev_val != col.value:
                M.animate_number_tick(M.ensure_layer(v_lbl), direction=1)
            self._card_metered_prev_values[idx] = col.value

            s_lbl.setStringValue_(col.subtitle)
            s_lbl.setTextColor_(SECONDARY if col.tone == "neutral" else T.tone(col.tone))
            bar._ratio = col.progress_ratio
            bar.setHidden_(col.progress_ratio is None)
            if col.progress_ratio is not None:
                bar._fill.fill = "warning-dot" if col.progress_ratio >= 0.8 else "metered-cost_official"
                bar._fill.setNeedsDisplay_(True)

        self._card_show_text = False
        self._card_show_updated = bool(vm.updated_text)
        self.card_updated.setStringValue_(vm.updated_text)
        self.card_updated.setHidden_(not vm.updated_text)
        self.card_refresh_button.setTitle_("")
        self.card_refresh_button.setImage_(self.card_refresh_image)
        self.card_refresh_button.setImagePosition_(A.NSImageOnly)
        self.card_refresh_button.setIdentifier_("metered-refresh")
        self.card_refresh_button.setEnabled_(True)
        self.card_refresh_button.setToolTip_("立即刷新按量数据")

        agent_prefs = getattr(self, "agent_preferences", None)
        agent_snap = getattr(self, "agent_snapshot", None)
        show_agents = bool(
            agent_prefs is not None
            and agent_prefs.enabled
            and agent_prefs.show_on_card
            and visible_hud_sessions(agent_snap, include_idle=False)
        )
        self._card_show_agents = show_agents
        extra_h = 26 if show_agents else 0
        self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height + extra_h))
        self.position_card(animate=False)
        self.layout_card()
        if hasattr(self, "card_agent_strip"):
            self.card_agent_strip.update(
                agent_snap if show_agents else None,
                visible=self.card.isVisible(),
                include_idle=False,
                animate=False,
                on_click=self.show_details,
            )
        self.update_refresh_visibility(animate=False)
        self.apply_materials()

    def set_card_hovered(self, hovered: bool) -> None:
        self._card_hovered = bool(hovered)
        self.update_refresh_visibility(animate=True)

    def update_refresh_visibility(self, *, animate: bool = True) -> None:
        if not hasattr(self, "card_refresh_button") or self.card is None:
            return
        focused = self.card.isKeyWindow() and self.card.firstResponder() is self.card_refresh_button
        revealed = bool(
            getattr(self, "_card_show_text", False)
            or self.state.is_refreshing
            or getattr(self, "_card_hovered", False)
            or focused
        )
        self.card_refresh_button.set_revealed(revealed, animate=animate)

    def apply_materials(self):
        reduced = A.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency()
        for effect in self.materials:
            effect.setState_(A.NSVisualEffectStateInactive if reduced else A.NSVisualEffectStateActive)
            color = A.NSColor.windowBackgroundColor() if reduced else A.NSColor.clearColor()
            # A CGColor is a frozen snapshot, and this one sits under a material
            # that AppKit no longer tints: capture it inside the view's own
            # appearance or a light-mode white box survives the switch to dark.
            captured_bg = []

            def _capture():
                captured_bg.append(color.CGColor())

            effect.effectiveAppearance().performAsCurrentDrawingAppearance_(_capture)
            effect.layer().setBackgroundColor_(captured_bg[0])
            effect.layer().setBorderWidth_(0.0)

    def position_card(self, *, animate=False):
        if not self.card:
            return
        screens = [(s.visibleFrame().origin.x, s.visibleFrame().origin.y,
                    s.visibleFrame().size.width, s.visibleFrame().size.height) for s in A.NSScreen.screens()]
        size = self.card.frame().size
        prev_extra = getattr(self, "_card_agent_extra_height", 0)
        new_extra = 26 if getattr(self, "_card_show_agents", False) else 0
        min_h = self.card_min_height + new_extra
        desired_h = max(min_h, size.height - prev_extra + new_extra)
        width, height = fit_card_size(
            self.preferences.x, self.preferences.y, size.width, desired_h, screens,
            min_height=min_h,
        )
        current = self.card.frame()
        raw_y = self.preferences.y
        if prev_extra != new_extra and current.size.height > 0:
            raw_y = round(F.NSMaxY(current) - height)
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
        if new_extra == 0:
            self.preferences = replace(self.preferences, x=x, y=y, width=width, height=height)
        else:
            self.preferences = replace(self.preferences, x=x, y=y, width=width)

    def clamp_and_save_card(self):
        frame = self.card.frame()
        extra_h = getattr(self, "_card_agent_extra_height", 0)
        self.preferences = replace(
            self.preferences,
            x=round(frame.origin.x),
            y=round(frame.origin.y),
            width=round(frame.size.width),
            height=max(self.card_min_height, round(frame.size.height) - extra_h),
        )
        self.position_card(animate=True)
        self.save_preferences()

    def save_preferences(self):
        try:
            self.storage.save_widget_preferences(self.preferences)
        except QueryError as exc:
            alert(exc.message)

    def sync_card_visibility(self, *, animate=False):
        if self.preferences.desktop_mode:
            level = DESKTOP_CARD_LEVEL
            behavior = DESKTOP_CARD_BEHAVIOR
        else:
            level = A.NSFloatingWindowLevel if self.preferences.topmost else A.NSNormalWindowLevel
            behavior = FLOATING_CARD_BEHAVIOR
        self.card.setLevel_(level)
        self.card.setCollectionBehavior_(behavior)
        if self.preferences.visible:
            was_visible = self.card.isVisible()
            M.cancel_window_fade(self.card)
            self.card.orderFrontRegardless()
            # Catch up on any state published while the card was hidden.
            self.render_card()
            if animate and not was_visible and not M.prefers_reduced_motion():
                M.animate_entrance(
                    M.ensure_layer(self.card_view),
                    from_scale=0.97, fade=True, duration=M.DUR_STANDARD,
                    key="motion.card-show",
                )
        else:
            if hasattr(self, "card_refresh_button"):
                self.card_refresh_button.set_refreshing(False, visible=False)
                self.card_status_pill.set_pulsing(False)
            if hasattr(self, "card_agent_strip"):
                self.card_agent_strip.set_animations_active(False)
            if (animate and self.card.isVisible()
                    and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion()):
                M.fade_out_window(self.card, duration=M.DUR_FAST)
            else:
                M.cancel_window_fade(self.card)
                self.card.orderOut_(None)

    def hide_card(self):
        self.preferences = replace(self.preferences, visible=False)
        self.sync_card_visibility(animate=True)
        self.save_preferences()

    def toggle_card(self):
        self.preferences = replace(self.preferences, visible=not self.preferences.visible)
        self.sync_card_visibility(animate=True)
        self.save_preferences()

    def toggle_topmost(self):
        if self.preferences.desktop_mode:
            return
        self.preferences = replace(self.preferences, topmost=not self.preferences.topmost)
        self.sync_card_visibility()
        self.save_preferences()

    def set_desktop_mode(self, desktop_mode):
        self.preferences = replace(self.preferences, desktop_mode=desktop_mode)
        self.sync_card_visibility()
        self.save_preferences()
