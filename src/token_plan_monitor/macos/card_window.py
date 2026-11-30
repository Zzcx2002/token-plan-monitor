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
from ..presentation import WINDOW_LABELS, card_title, hover_summary
from . import theme as T
from .layout import clamp_card, fit_card_size
from .quota_ring import QuotaRing
from .widgets import (
    CardPanel,
    CardRefreshButton,
    CardView,
    DESKTOP_CARD_BEHAVIOR,
    DESKTOP_CARD_LEVEL,
    FLOATING_CARD_BEHAVIOR,
    SECONDARY,
    TEXT,
    alert,
    button,
    center_view_at_y,
    rect,
    status_presentation,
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
        margin, gutter = 18, 8
        count = max(1, len(self.display.readings))
        column_width = max(1, (size.width - margin * 2 - gutter * (count - 1)) / count)
        status_width = max(1, self.card_status.cell().cellSizeForBounds_(
            F.NSMakeRect(0, 0, 10000, 10000)).width + 2)
        status_x = max(margin + 1, size.width - margin - status_width)
        title_height, status_height, caption_height, updated_height = self.card_default_heights
        self.card_status.setFrame_(rect(status_x, 14, status_width, status_height))
        self.card_title.setFrame_(rect(margin, 12, max(1, status_x - 10 - margin), title_height))
        for index, reading in enumerate(self.display.readings):
            kind = reading.kind
            x = margin + index * (column_width + gutter)
            self.card_titles[kind].setFrame_(rect(x, 38, column_width, caption_height))
            self.card_values[kind].setFrame_(rect(x, 54, column_width, self.card_metric_height))
            self.card_risks[kind].setFrame_(rect(x, 82, column_width, caption_height))
        self.card_empty.setFrame_(rect(margin, 57, size.width - 2 * margin, 20))
        button_width = 88 if self.card_refresh_button.title() else 32
        footer_width = max(1, size.width - margin * 2 - button_width - 8)
        self.card_updated.setFrame_(rect(margin, size.height - 25, footer_width, updated_height))
        self.card_refresh_button.setFrame_(rect(size.width - 12 - button_width, size.height - 44, button_width, 32))

    def layout_ring_card(self, size):
        readings = self.display.readings
        layout = ring_card_layout(size.width, size.height, len(readings))
        margin = RING_CARD_MARGIN
        status_width = ceil(self.card_status.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width)
        status_x = size.width - margin - status_width
        # Wrapping AppKit labels put the visible text above their frame center.
        header_y = RING_CARD_HEADER_CENTER + 2
        center_view_at_y(self.card_title, margin, header_y, max(1, status_x - margin - RING_GAP), 18)
        center_view_at_y(self.card_status, status_x, header_y, status_width, 16)
        for reading, center in zip(readings, layout.centers):
            kind = reading.kind
            x = center - layout.column_width / 2
            self.card_rings[kind].setFrame_(rect(center - CARD_RING_SIZE / 2, layout.ring_top,
                                                 CARD_RING_SIZE, CARD_RING_SIZE))
            center_view_at_y(self.card_titles[kind], x, layout.ring_top - RING_GAP + 2, layout.column_width, 16)
            center_view_at_y(self.card_values[kind], x, layout.ring_top + CARD_RING_SIZE / 2 + 2.5,
                             layout.column_width, 22)
            center_view_at_y(self.card_risks[kind], x, layout.ring_top + CARD_RING_SIZE + RING_GAP,
                             layout.column_width, 14)
        center_view_at_y(self.card_empty, margin, size.height / 2, size.width - 2 * margin, 20)
        button_width = 88 if self.card_refresh_button.title() else RING_ACTION_HEIGHT
        button_x = size.width - margin - button_width
        center_view_at_y(self.card_updated, margin, layout.footer_center + 2,
                         max(1, button_x - margin - RING_GAP), 16)
        center_view_at_y(self.card_refresh_button, button_x, layout.footer_center, button_width, RING_ACTION_HEIGHT)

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
        if not hasattr(self, "card_values"):
            effect = A.NSVisualEffectView.alloc().initWithFrame_(self.card_view.bounds())
            effect.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
            effect.setMaterial_(A.NSVisualEffectMaterialPopover)
            effect.setBlendingMode_(A.NSVisualEffectBlendingModeBehindWindow)
            effect.setWantsLayer_(True)
            effect.layer().setCornerRadius_(16)
            effect.layer().setCornerCurve_(T.CORNER_CURVE)
            effect.layer().setMasksToBounds_(True)
            self.card_view.addSubview_(effect)
            self.materials = [effect]
            self.card_title = text_label(self.card_view, "", 18, 12, 92,
                                          role="kind", bold=True)
            self.card_title.setMaximumNumberOfLines_(1)
            self.card_title.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            self.card_status = text_label(self.card_view, "", 118, 14, 248, role="caption")
            self.card_titles, self.card_values, self.card_risks, self.card_rings = {}, {}, {}, {}
            for i, kind in enumerate(WINDOW_ORDER):
                x = 18 + i * 120
                self.card_titles[kind] = text_label(self.card_view, "", x, 46, 112,
                                                    role="caption", color=SECONDARY)
                ring = QuotaRing.alloc().initWithFrame_(rect(x, 51, CARD_RING_SIZE, CARD_RING_SIZE))
                ring.setHidden_(True)
                self.card_rings[kind] = ring
                self.card_view.addSubview_(ring)
                self.card_values[kind] = text_label(self.card_view, "—", x, 67, 112,
                                                    role="metric_large", bold=True,
                                                    numeric=True)
                self.card_values[kind].setAccessibilityLabel_(f"{WINDOW_LABELS[kind]}剩余容量")
                self.card_risks[kind] = text_label(self.card_view, "", x, 82, 112, role="caption")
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
            self.card_empty = text_label(self.card_view, "", 18, 57, 304, role="body", color=SECONDARY)
            self.card_updated = text_label(self.card_view, "", 18, 108, 304,
                                           role="caption", color=SECONDARY, numeric=True)
            self.card_refresh_button = button(
                self.card_view, "", 340, 116, 32, self.actions, "refresh",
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
        text, color = status_presentation(self.state, display)
        self.card_status.setStringValue_(text if text != "数据正常" else "")
        self.card_status.setTextColor_(color)
        readings = {row.kind: row for row in display.readings}
        use_rings = self.quota_style == "ring"
        fonts = self.card_default_fonts
        period_font = caption_font = T.label_font(role="caption")
        if use_rings:
            sizes = RING_CARD_FONTS
            period_font = T.sized_font(sizes.period, "medium")
            caption_font = T.sized_font(sizes.caption)
            fonts = (T.sized_font(sizes.title, "medium"), caption_font,
                     T.metric_sized(sizes.caption, "regular"), T.sized_font(sizes.action, "medium"))
        for view, font in zip((self.card_title, self.card_status, self.card_updated, self.card_refresh_button), fonts):
            view.setFont_(font)
        alignment = A.NSTextAlignmentCenter if use_rings else A.NSTextAlignmentLeft
        for kind in WINDOW_ORDER:
            row = readings.get(kind)
            ring = self.card_rings[kind]
            ring.setHidden_(not use_rings or row is None)
            for view in (self.card_titles[kind], self.card_values[kind], self.card_risks[kind]):
                view.setHidden_(row is None)
                view.setAlignment_(alignment)
            if row is None:
                continue
            if use_rings:
                ring.set_reading(row)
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
        self.apply_materials()

    def apply_materials(self):
        reduced = A.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency()
        for effect in self.materials:
            effect.setState_(A.NSVisualEffectStateInactive if reduced else A.NSVisualEffectStateActive)
            color = A.NSColor.windowBackgroundColor() if reduced else A.NSColor.clearColor()
            # A CGColor is a frozen snapshot, and this one sits under a material
            # that AppKit no longer tints: capture it inside the view's own
            # appearance or a light-mode white box survives the switch to dark.
            captured = []
            effect.effectiveAppearance().performAsCurrentDrawingAppearance_(
                lambda: captured.append(color.CGColor()))
            effect.layer().setBackgroundColor_(captured[0])

    def position_card(self):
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
        self.card.setFrame_display_(rect(x, y, width, height), True)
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
        self.position_card()
        self.save_preferences()

    def save_preferences(self):
        try:
            self.storage.save_widget_preferences(self.preferences)
        except QueryError as exc:
            alert(exc.message)

    def sync_card_visibility(self):
        if self.preferences.desktop_mode:
            level = DESKTOP_CARD_LEVEL
            behavior = DESKTOP_CARD_BEHAVIOR
        else:
            level = A.NSFloatingWindowLevel if self.preferences.topmost else A.NSNormalWindowLevel
            behavior = FLOATING_CARD_BEHAVIOR
        self.card.setLevel_(level)
        self.card.setCollectionBehavior_(behavior)
        if self.preferences.visible:
            self.card.orderFrontRegardless()
            # Catch up on any state published while the card was hidden.
            self.render_card()
        else:
            self.card.orderOut_(None)

    def hide_card(self):
        self.preferences = replace(self.preferences, visible=False)
        self.sync_card_visibility()
        self.save_preferences()

    def toggle_card(self):
        self.preferences = replace(self.preferences, visible=not self.preferences.visible)
        self.sync_card_visibility()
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
