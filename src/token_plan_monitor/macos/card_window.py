"""Desktop card window lifecycle, layout, materials, and preferences for macOS."""
from __future__ import annotations

from dataclasses import replace
from math import ceil

import AppKit as A
import Foundation as F

from ..appearance import (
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
from ..presentation import WINDOW_LABELS, card_title, display_remaining, hover_summary
from . import motion as M
from . import theme as T
from .layout import clamp_card, fit_card_size, lowest_windows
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

    def layout_card(self):
        if not hasattr(self, "card_refresh_button"):
            return
        size = self.card_view.bounds().size
        if self.quota_style == "ring":
            self.layout_ring_card(size)
            return
        margin, gutter = 14, 8
        count = max(1, len(self.display.readings))
        column_width = max(1, (size.width - margin * 2 - gutter * (count - 1)) / count)
        pill_w = self.card_status_pill.frame().size.width
        pill_h = self.card_status_pill.frame().size.height
        pill_x = max(margin + 1, size.width - margin - pill_w)
        title_height, _, caption_height, updated_height = self.card_default_heights
        self.card_status_pill.setFrame_(rect(pill_x, 11, pill_w, pill_h))
        self.card_title.setFrame_(rect(margin, 11, max(1, pill_x - 8 - margin), title_height))
        slot_top = 36
        slot_height = max(56, size.height - 80)
        bar_y = slot_top + 43
        for index, reading in enumerate(self.display.readings):
            kind = reading.kind
            x = margin + index * (column_width + gutter)
            self.card_slots[kind].setFrame_(rect(x, slot_top, column_width, slot_height))
            inner_x = x + 8
            inner_w = max(1, column_width - 16)
            self.card_titles[kind].setFrame_(rect(inner_x, slot_top + 5, inner_w, caption_height))
            self.card_values[kind].setFrame_(rect(inner_x, slot_top + 19, inner_w, self.card_metric_height))
            self.card_bars[kind].setFrame_(rect(inner_x, bar_y, inner_w, 4))
            fill_w = (display_remaining(reading.window) / 100.0) * inner_w
            self.card_bar_fills[kind].setFrame_(rect(0, 0, fill_w, 4))
            self.card_bar_fills[kind].setHidden_(fill_w <= 0)
            self.card_risks[kind].setFrame_(rect(inner_x, bar_y + 6, inner_w, caption_height))
        self.card_empty_slot.setFrame_(rect(margin, slot_top, size.width - 2 * margin, slot_height))
        center_view_at_y(self.card_empty, margin + 8, slot_top + slot_height / 2,
                         max(1, size.width - 2 * (margin + 8)), 20)
        button_width = 88 if self.card_refresh_button.title() else 32
        button_x = size.width - 12 - button_width
        self.card_refresh_button.setFrame_(rect(button_x, size.height - 44, button_width, 32))
        footer_width = max(1, button_x - margin - 8)
        self.card_updated.setFrame_(rect(margin, size.height - 32, footer_width, updated_height))

    def layout_ring_card(self, size):
        readings = self.display.readings
        layout = ring_card_layout(size.width, size.height, len(readings))
        margin = RING_CARD_MARGIN
        pill_w = self.card_status_pill.frame().size.width
        pill_h = self.card_status_pill.frame().size.height
        pill_x = max(margin + 1, size.width - margin - pill_w)
        # Wrapping AppKit labels put the visible text above their frame center.
        header_y = RING_CARD_HEADER_CENTER + 1
        center_view_at_y(self.card_title, margin, header_y, max(1, pill_x - margin - RING_GAP), 18)
        center_view_at_y(self.card_status_pill, pill_x, header_y - 3, pill_w, pill_h)
        slot_top = max(32, layout.ring_top - 15)
        slot_bottom = layout.ring_top + CARD_RING_SIZE + RING_GAP + 8
        slot_height = max(76, slot_bottom - slot_top)
        for reading, center in zip(readings, layout.centers):
            kind = reading.kind
            x = center - layout.column_width / 2
            self.card_slots[kind].setFrame_(rect(x, slot_top, layout.column_width, slot_height))
            self.card_rings[kind].setFrame_(rect(center - CARD_RING_SIZE / 2, layout.ring_top,
                                                 CARD_RING_SIZE, CARD_RING_SIZE))
            center_view_at_y(self.card_titles[kind], x, layout.ring_top - RING_GAP + 2, layout.column_width, 16)
            center_view_at_y(self.card_values[kind], x, layout.ring_top + CARD_RING_SIZE / 2 + 2.5,
                             layout.column_width, 22)
            center_view_at_y(self.card_risks[kind], x, layout.ring_top + CARD_RING_SIZE + RING_GAP,
                             layout.column_width, 14)
        self.card_empty_slot.setFrame_(rect(margin, 40, size.width - 2 * margin, max(64, size.height - 88)))
        center_view_at_y(self.card_empty, margin + 8, size.height / 2, size.width - 2 * (margin + 8), 20)
        button_width = 88 if self.card_refresh_button.title() else RING_ACTION_HEIGHT
        button_x = size.width - margin - button_width
        center_view_at_y(self.card_refresh_button, button_x, layout.footer_center,
                         button_width, RING_ACTION_HEIGHT)
        center_view_at_y(self.card_updated, margin, layout.footer_center + 2,
                         max(1, button_x - margin - RING_GAP), 16)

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
            effect = A.NSVisualEffectView.alloc().initWithFrame_(self.card_view.bounds())
            effect.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
            effect.setMaterial_(A.NSVisualEffectMaterialPopover)
            effect.setBlendingMode_(A.NSVisualEffectBlendingModeBehindWindow)
            effect.setWantsLayer_(True)
            effect.layer().setCornerRadius_(T.RADIUS_HUD)
            effect.layer().setCornerCurve_(T.CORNER_CURVE)
            effect.layer().setMasksToBounds_(True)
            effect.layer().setBorderWidth_(1.0)
            self.card_view.addSubview_(effect)
            self.materials = [effect]
            self.card_title = text_label(self.card_view, "", 16, 11, 160,
                                          role="kind", bold=True)
            self.card_title.setMaximumNumberOfLines_(1)
            self.card_title.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            self.card_status_pill = StatusPill.alloc().initWithFrame_(rect(200, 11, 80, 20))
            self.card_view.addSubview_(self.card_status_pill)
            self.card_status = self.card_status_pill._label
            self.card_empty_slot = T.surface(
                self.card_view, 16, 40, 288, 68, fill="slot", corner=T.RADIUS_BENTO,
                behind=False, border="hairline", border_width=0.75)
            self.card_empty_slot.setAccessibilityElement_(False)
            self.card_slots = {}
            self.card_bars, self.card_bar_fills = {}, {}
            self.card_titles, self.card_values, self.card_risks, self.card_rings = {}, {}, {}, {}
            for i, kind in enumerate(WINDOW_ORDER):
                x = 14 + i * 100
                slot = T.surface(self.card_view, x, 36, 94, 58, fill="slot",
                                 corner=T.RADIUS_BENTO, behind=False, border="hairline", border_width=0.75)
                slot.setAccessibilityElement_(False)
                self.card_slots[kind] = slot
                self.card_titles[kind] = text_label(self.card_view, "", x + 8, 42, 80,
                                                    role="caption", color=SECONDARY)
                ring = QuotaRing.alloc().initWithFrame_(rect(x, 51, CARD_RING_SIZE, CARD_RING_SIZE))
                ring.setHidden_(True)
                self.card_rings[kind] = ring
                self.card_view.addSubview_(ring)
                self.card_values[kind] = text_label(self.card_view, "—", x + 8, 56, 80,
                                                    role="metric", bold=True,
                                                    numeric=True)
                self.card_values[kind].setAccessibilityLabel_(f"{WINDOW_LABELS[kind]}剩余容量")
                track = T.surface(self.card_view, x + 8, 79, 80, 4, fill="well-inset",
                                  corner="pill", behind=False)
                track.setAccessibilityElement_(False)
                bar_fill = T.surface(track, 0, 0, 40, 4, fill="info-dot",
                                     corner="pill", behind=False)
                bar_fill.setAccessibilityElement_(False)
                self.card_bars[kind] = track
                self.card_bar_fills[kind] = bar_fill
                self.card_risks[kind] = text_label(self.card_view, "", x + 8, 84, 80, role="caption")
            metric = self.card_values[WINDOW_ORDER[0]]
            self.card_metric_font = metric.font()
            self.card_metric_height = metric.frame().size.height
            self.card_ring_font = T.metric_sized(RING_CARD_FONTS.value)
            self.card_percent_font = T.metric_sized(RING_CARD_PERCENT_SIZE)
            self.card_ring_alignment = A.NSMutableParagraphStyle.alloc().init()
            self.card_ring_alignment.setAlignment_(A.NSTextAlignmentCenter)
            while (self.ring_card_value("100.0%", TEXT).size().width > RING_CARD_VALUE_WIDTH
                   and self.card_ring_font.pointSize() > 1):
                self.card_ring_font = T.metric_sized(self.card_ring_font.pointSize() - 0.5)
            self.card_empty = text_label(self.card_view, "", 24, 57, 272, role="body", color=SECONDARY)
            self.card_empty.setAlignment_(A.NSTextAlignmentCenter)
            self.card_updated = text_label(self.card_view, "", 16, 108, 220,
                                           role="caption", color=SECONDARY, numeric=True)
            self.card_refresh_button = button(
                self.card_view, "", 304, 116, 32, self.actions, "refresh",
                key="\r", view_type=CardRefreshButton,
            )
            self.card_refresh_image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
                "arrow.clockwise", "立即刷新")
            icon = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
                RING_CARD_FONTS.icon, A.NSFontWeightMedium)
            self.card_ring_refresh_image = self.card_refresh_image.imageWithSymbolConfiguration_(icon)
            self.card_default_fonts = tuple(view.font() for view in (
                self.card_title, self.card_status, self.card_updated, self.card_refresh_button))
            self.card_default_heights = tuple(view.frame().size.height for view in (
                self.card_title, self.card_status, self.card_titles[WINDOW_ORDER[0]], self.card_updated))
            self.card_refresh_button.setImagePosition_(A.NSImageOnly)
            self.card_refresh_button.setAccessibilityLabel_("立即刷新")
            self.card_refresh_button.setToolTip_("立即刷新")
            self.card.setInitialFirstResponder_(self.card_refresh_button)
        display = self.display
        self.card_title.setStringValue_(card_title(self.state))
        text, tone_role = status_tone_role(self.state, display)
        readings = {row.kind: row for row in display.readings}
        lowest = lowest_windows(self.state)
        use_rings = self.quota_style == "ring"
        fonts = self.card_default_fonts
        period_font = caption_font = T.label_font(role="caption")
        if use_rings:
            sizes = RING_CARD_FONTS
            period_font = T.sized_font(sizes.period, "medium")
            caption_font = T.sized_font(sizes.caption)
            fonts = (T.sized_font(sizes.title, "semibold"), T.sized_font(11, "semibold"),
                     T.metric_sized(sizes.caption, "regular"), T.sized_font(sizes.action, "medium"))
        else:
            fonts = (self.card_default_fonts[0], T.sized_font(11, "semibold"),
                     self.card_default_fonts[2], self.card_default_fonts[3])
        for view, font in zip((self.card_title, self.card_status, self.card_updated, self.card_refresh_button), fonts):
            view.setFont_(font)
        self.card_status_pill.set_status(text, tone_role)
        alignment = A.NSTextAlignmentCenter if use_rings else A.NSTextAlignmentLeft
        animate_data = had_values and self.card.isVisible() and not M.prefers_reduced_motion()
        prev_bar_ratios = dict(getattr(self, "_card_bar_ratios", {}))
        new_bar_ratios = {
            reading.kind: display_remaining(reading.window) / 100.0
            for reading in display.readings
        }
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
            slot.fill = "slot-active" if (is_lowest or row.tone != "neutral") else "slot"
            slot.border_role = row.tone if row.tone != "neutral" else ("accent" if is_lowest else "hairline")
            slot.border_width = 1.0 if (is_lowest or row.tone != "neutral") else 0.75
            slot.setNeedsDisplay_(True)
            if use_rings:
                ring.set_reading(row, animate=animate_data)
            else:
                bar_fill = self.card_bar_fills[kind]
                bar_fill.fill = f"{row.tone}-dot" if row.tone != "neutral" else "info-dot"
                bar_fill.setNeedsDisplay_(True)
            tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
            self.card_titles[kind].setStringValue_(WINDOW_LABELS[kind] + "剩余")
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
        self.card_empty.setStringValue_("连接账号后查看套餐余量" if self.state.status == "unconfigured" else "尚无套餐余量记录")
        self.card_updated.setStringValue_(display.updated)
        show_text = display.action in ("连接账号", "检查凭据", "重试")
        self.card_refresh_button.setTitle_(display.action if show_text else "")
        self.card_refresh_button.setImage_(self.card_ring_refresh_image if use_rings else self.card_refresh_image)
        self.card_refresh_button.setImagePosition_(A.NSNoImage if show_text else A.NSImageOnly)
        self.card_refresh_button.setIdentifier_(display.command)
        self.card_refresh_button.setEnabled_(display.action_enabled)
        self.card_refresh_button.setAccessibilityLabel_(display.action)
        self.card_refresh_button.setToolTip_(display.action)
        self.card_view.setToolTip_(hover_summary(self.state, display) + "\n拖动移动，边缘或角落调整大小")
        self.layout_card()
        self._card_bar_ratios = new_bar_ratios
        if animate_data and not use_rings:
            for reading in display.readings:
                kind = reading.kind
                new_ratio = new_bar_ratios[kind]
                prev_ratio = prev_bar_ratios.get(kind)
                if prev_ratio is not None and new_ratio > 0 and abs(new_ratio - prev_ratio) > 1e-4:
                    bar_layer = self.card_bar_fills[kind].layer()
                    M.set_anchor_preserving_frame(bar_layer, 0.0, 0.5)
                    M.animate_scalar(bar_layer, "transform.scale.x",
                                     max(0.0, prev_ratio / new_ratio), 1.0,
                                     M.DUR_MOVE, M.curve_enter(), key="motion.bar-fill")
        self.card_refresh_button.set_refreshing(self.state.is_refreshing, visible=self.card.isVisible())
        self.card_status_pill.set_pulsing(tone_role == "info" and self.card.isVisible())
        self.apply_materials()

    def apply_materials(self):
        reduced = A.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency()
        for effect in self.materials:
            effect.setState_(A.NSVisualEffectStateInactive if reduced else A.NSVisualEffectStateActive)
            color = A.NSColor.windowBackgroundColor() if reduced else A.NSColor.clearColor()
            # A CGColor is a frozen snapshot, and this one sits under a material
            # that AppKit no longer tints: capture it inside the view's own
            # appearance or a light-mode white box survives the switch to dark.
            captured_bg = []
            captured_border = []

            def _capture():
                captured_bg.append(color.CGColor())
                captured_border.append(T.HUD_BORDER.CGColor())

            effect.effectiveAppearance().performAsCurrentDrawingAppearance_(_capture)
            effect.layer().setBackgroundColor_(captured_bg[0])
            effect.layer().setBorderColor_(captured_border[0])

    def position_card(self, *, animate=False):
        if not self.card:
            return
        screens = [(s.visibleFrame().origin.x, s.visibleFrame().origin.y,
                    s.visibleFrame().size.width, s.visibleFrame().size.height) for s in A.NSScreen.screens()]
        size = self.card.frame().size
        width, height = fit_card_size(
            self.preferences.x, self.preferences.y, size.width, size.height, screens,
            min_height=self.card_min_height,
        )
        x, y = clamp_card(self.preferences.x, self.preferences.y, width, height, screens)
        target = rect(x, y, width, height)
        current = self.card.frame()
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
        self.preferences = replace(self.preferences, x=x, y=y, width=width, height=height)

    def clamp_and_save_card(self):
        frame = self.card.frame()
        self.preferences = replace(
            self.preferences,
            x=round(frame.origin.x),
            y=round(frame.origin.y),
            width=round(frame.size.width),
            height=round(frame.size.height),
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
