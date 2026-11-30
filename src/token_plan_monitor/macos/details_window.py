"""Details window construction, layout, and quota row rendering for macOS."""
from __future__ import annotations

from math import ceil

import AppKit as A
import Foundation as F

from ..appearance import (
    DETAIL_RING_SIZE,
    RING_ACTION_HEIGHT,
    RING_DETAIL_FONTS,
    RING_DETAIL_INFO_GAP,
    RING_DETAIL_INFO_MIN_WIDTH,
    RING_DETAIL_MAX_HEIGHT,
    RING_DETAIL_PERIOD_WIDTH,
    RING_DETAIL_ROW_HEIGHT,
    RING_DETAIL_VALUE_WIDTH,
    RING_GAP,
)
from ..presentation import (
    WINDOW_LABELS,
    card_title,
    display_remaining,
    format_datetime,
    format_number,
    trend_line,
)
from . import theme as T
from .quota_ring import QuotaRing
from .widgets import (
    DetailsWindow,
    SECONDARY,
    TEXT,
    TITLE,
    button,
    card_surface,
    center_view_at_y,
    disclosure_image,
    document_begin,
    document_end,
    label,
    rect,
    status_presentation,
    text_label,
    window_scaffold,
)


class DetailsWindowMixin:
    def show_details(self):
        first_open = self.details is None
        use_ring = self.quota_style == "ring"
        if first_open:
            height = RING_DETAIL_MAX_HEIGHT if use_ring else 650
            self.details = self.window(TITLE, 480, height, window_type=DetailsWindow)
        self.render_details()
        if first_open and use_ring:
            root_size = self.details_root.bounds().size
            desired = (self.details_header.frame().size.height + self.details_footer.frame().size.height
                       + self.details_scroll.documentView().frame().size.height)
            height = min(RING_DETAIL_MAX_HEIGHT, max(360, ceil(desired)))
            screen = self.details.screen() or A.NSScreen.mainScreen()
            if screen is not None:
                chrome_height = self.details.frame().size.height - root_size.height
                height = min(height, screen.visibleFrame().size.height - chrome_height)
            self.details.setContentSize_(F.NSMakeSize(root_size.width, height))
            self.details.center()
        self.activate(self.details)

    def create_details_shell(self):
        self.details.setAutorecalculatesKeyViewLoop_(False)
        root, header, scroll, footer = window_scaffold(self.details, 480, 66, 52)
        self.details_root = root
        self.details_header = header
        self.details_scroll = scroll
        self.details_footer = footer
        self.header_title = text_label(self.details_header, "", T.PAGE_INSET, 8, 432,
                                       role="title")
        self.header_status = text_label(self.details_header, "", T.PAGE_INSET, 40, 115,
                                        role="caption", bold=True)
        self.header_updated = text_label(self.details_header, "", T.PAGE_INSET, 40, 432,
                                         role="caption", color=SECONDARY, numeric=True)
        self.header_reason = text_label(self.details_header, "", T.PAGE_INSET, 61, 432,
                                        role="detail")
        for view in (self.header_title, self.header_status, self.header_updated, self.header_reason):
            view.setMaximumNumberOfLines_(1)
            view.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.details_history_button = button(self.details_footer, "用量历史", T.PAGE_INSET, 10, 96,
                                             self.actions, "history")
        self.settings_button = button(self.details_footer, "设置…", T.PAGE_INSET + 104, 10, 82,
                                      self.actions, "settings")
        self.primary_button = button(self.details_footer, "立即刷新", 332, 10, 124,
                                     self.actions, "refresh", key="\r")
        self.details_labels = (self.header_title, self.header_status, self.header_updated)
        self.details_buttons = (self.details_history_button, self.settings_button, self.primary_button)
        self.details_default_fonts = tuple(view.font() for view in (*self.details_labels, *self.details_buttons))
        self.layout_details()

    def layout_details(self):
        if not hasattr(self, "details_root"):
            return
        size = self.details_root.bounds().size
        use_ring = self.quota_style == "ring"
        metadata_y = 32 if use_ring else 40
        header_height = (58 if use_ring else 65) + (22 if self.header_reason.stringValue() else 0)
        self.details_header.setFrame_(rect(0, 0, size.width, header_height))
        self.details_scroll.setFrame_(rect(0, header_height, size.width, max(0, size.height - header_height - 52)))
        self.details_footer.setFrame_(rect(0, size.height - 52, size.width, 52))
        self.primary_button.setFrameOrigin_(F.NSMakePoint(
            size.width - T.PAGE_INSET - self.primary_button.frame().size.width, 10))
        updated_x = T.PAGE_INSET
        if self.header_status.stringValue():
            frame = self.header_status.frame()
            status_width = ceil(self.header_status.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width)
            self.header_status.setFrame_(rect(T.PAGE_INSET, metadata_y, status_width, frame.size.height))
            updated_x += status_width + T.GUTTER
        self.header_updated.setFrame_(rect(updated_x, metadata_y, size.width - updated_x - T.PAGE_INSET,
                                           self.header_updated.frame().size.height))
        self.header_title.setFrameSize_(F.NSMakeSize(size.width - 2 * T.PAGE_INSET,
                                                    self.header_title.frame().size.height))
        self.header_reason.setFrame_(rect(T.PAGE_INSET, metadata_y + 21, size.width - 2 * T.PAGE_INSET,
                                          self.header_reason.frame().size.height))

    def render_details(self):
        if not hasattr(self, "details_root"):
            self.create_details_shell()
        fonts = self.details_default_fonts
        if self.quota_style == "ring":
            sizes = RING_DETAIL_FONTS
            action_font = T.sized_font(sizes.action, "medium")
            fonts = (T.sized_font(sizes.title, "semibold"), T.sized_font(sizes.caption, "medium"),
                     T.metric_sized(sizes.caption, "regular"), action_font, action_font, action_font)
        for view, font in zip((*self.details_labels, *self.details_buttons), fonts):
            view.setFont_(font)
        self.details.setTitle_(self.app_title())
        title = card_title(self.state)
        self.header_title.setStringValue_(title)
        self.header_title.setToolTip_(title)
        display = self.display
        text, color = status_presentation(self.state, display)
        self.header_status.setStringValue_(text if text != "数据正常" else "")
        self.header_status.setTextColor_(color)
        snapshot = self.state.snapshot
        self.header_updated.setStringValue_(display.updated)
        self.header_updated.setToolTip_(format_datetime(snapshot.queried_at) if snapshot else None)
        reason = self.state.error or ""
        self.header_reason.setStringValue_(reason)
        self.header_reason.setTextColor_(
            T.tone("error") if self.state.status == "error"
            else T.tone("warning") if reason else SECONDARY)
        self.header_reason.setToolTip_(reason or None)
        self.layout_details()
        self.primary_button.setTitle_(display.action)
        self.primary_button.setIdentifier_(display.command)
        self.primary_button.setEnabled_(display.action_enabled)
        self.render_details_document()

    def render_details_document(self, focus=None):
        if not hasattr(self, "details_scroll"):
            return
        content, origin, content_width, width = document_begin(self.details_scroll)
        responder = self.details.firstResponder()
        if focus is None and isinstance(responder, A.NSButton):
            focus = responder.identifier()
        y = 8
        reason = self.header_reason.stringValue()
        disclosures = []
        if self.display.readings:
            start_y = y
            y += 4
            for index, row in enumerate(self.display.readings):
                if index:
                    T.surface(content, T.PAGE_INSET + T.GUTTER, y, width, T.SEAM_HEIGHT, fill="seam")
                    y += T.SEAM_HEIGHT
                y, disclosure = self.quota_row(content, y, width, row)
                disclosures.append(disclosure)
            y += 4
            card_surface(content, start_y, content_width - T.PAGE_INSET, y - start_y, x=T.PAGE_INSET)
            y += T.GUTTER
        else:
            # The empty window used to be one line of text floating in space,
            # which read as a broken layout. Carded like the data states, it is
            # the same "connect to see numbers" affordance the cards carry.
            start_y = y
            y += T.GUTTER
            text = "连接服务商账号后即可查看套餐余量。" if self.state.status == "unconfigured" else "正在查询套餐余量…" if self.state.is_refreshing else "尚未获取套餐余量。"
            y += label(content, text, T.PAGE_INSET + T.GUTTER, y, width,
                       role="body") + T.GUTTER
            card_surface(content, start_y, max(1, content_width - 24), y - T.GUTTER - start_y,
                       x=T.PAGE_INSET)
            y += T.GROUP_GAP
        # Long errors remain fully readable without expanding the fixed header.
        if len(reason) > 60 or "\n" in reason:
            start_y = y
            y += T.GUTTER
            y += label(content, "完整错误说明", T.PAGE_INSET + T.GUTTER, y, width,
                       role="kind", bold=True) + T.LABEL_GAP
            y += label(content, reason, T.PAGE_INSET + T.GUTTER, y, width,
                       role="detail", color=SECONDARY) + T.GUTTER
            card_surface(content, start_y, max(1, content_width - 24),
                         y - T.GUTTER - start_y, x=T.PAGE_INSET)
            y += T.GROUP_GAP
        document_end(self.details_scroll, content, content_width, y, origin)
        key_order = [*disclosures, self.details_history_button, self.settings_button, self.primary_button]
        for current, following in zip(key_order, key_order[1:] + key_order[:1]):
            current.setNextKeyView_(following)
        for disclosure in disclosures:
            if disclosure.identifier() == focus:
                self.details.makeFirstResponder_(disclosure)
                break

    def quota_row(self, content, y, width, row):
        x = T.PAGE_INSET + T.GUTTER
        kind = WINDOW_LABELS[row.kind]
        tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
        use_ring = self.quota_style == "ring"
        if use_ring:
            end_y = self.ring_quota_row(content, x, y, width, row, kind, tone)
        else:
            label(content, kind, x, y + 12, 57, role="kind")
            value = text_label(content, row.value, x + 60, y + 7, 92, role="metric",
                               color=tone, numeric=True)
            value.setAccessibilityLabel_(f"{kind}剩余 {row.value}")
            summary = " · ".join(part for part in (row.risk, row.reset) if part)
            label(content, summary, x + 158, y + (6 if row.forecast else 12), width - 196,
                  role="caption", color=SECONDARY if row.tone == "neutral" else tone)
            if row.forecast:
                label(content, row.forecast, x + 158, y + 22, width - 196,
                      role="caption", color=T.tone("warning"))
            progress = A.NSProgressIndicator.alloc().initWithFrame_(rect(x, y + 41, width, 7))
            progress.setStyle_(A.NSProgressIndicatorStyleBar)
            progress.setControlSize_(A.NSControlSizeSmall)
            progress.setIndeterminate_(False)
            progress.setMaxValue_(100)
            progress.setDoubleValue_(display_remaining(row.window))
            progress.setAccessibilityLabel_(f"{kind}剩余容量")
            progress.setAccessibilityValueDescription_(f"剩余 {row.value}")
            content.addSubview_(progress)
            end_y = y + 56
        expanded = row.kind in self.details_expanded
        button_size = RING_ACTION_HEIGHT if use_ring else T.BUTTON_HEIGHT
        button_y = y + ((RING_DETAIL_ROW_HEIGHT - button_size) / 2 if use_ring else 4)
        disclosure = button(content, "", x + width - button_size, button_y, button_size,
                            self.actions, f"quota-detail:{row.kind}", bezel="recessed", height=button_size)
        disclosure.setImage_(disclosure_image(expanded, RING_DETAIL_FONTS.icon if use_ring else 11))
        disclosure.setImagePosition_(A.NSImageOnly)
        description = f"{'收起' if expanded else '展开'}{kind}详情"
        disclosure.setAccessibilityLabel_(description)
        disclosure.setAccessibilityExpanded_(expanded)
        disclosure.setToolTip_(description)
        if expanded:
            window = row.window
            unit = self.provider_spec.unit_label
            used = f"已用 {window.used_percent:.1f}%"
            if window.quota is not None and window.used is not None:
                used += f" · {format_number(window.used)} / {format_number(window.quota)} {unit}"
            end_y += label(content, used, x, end_y, width, role="detail", color=SECONDARY)
            reset = format_datetime(window.reset_at) if window.reset_at else "未知"
            end_y += label(content, f"记录中的重置时间 {reset}", x, end_y, width,
                           role="caption", color=SECONDARY)
            caption = trend_line(row.trend, window, unit)
            if caption:
                end_y += label(content, caption, x, end_y, width, role="caption", color=SECONDARY)
            end_y += 6
        return end_y, disclosure

    def ring_quota_row(self, content, x, y, width, row, kind, tone):
        fonts = RING_DETAIL_FONTS
        center_y = y + RING_DETAIL_ROW_HEIGHT / 2
        ring_x = x + RING_DETAIL_PERIOD_WIDTH + RING_GAP
        value_x = ring_x + DETAIL_RING_SIZE + RING_GAP
        period = text_label(content, kind, x, y, RING_DETAIL_PERIOD_WIDTH, size=fonts.period)
        period.setFont_(T.sized_font(fonts.period, "medium"))
        center_view_at_y(period, x, center_y + 2, RING_DETAIL_PERIOD_WIDTH, period.frame().size.height)
        ring = QuotaRing.alloc().initWithFrame_(rect(ring_x, center_y - DETAIL_RING_SIZE / 2,
                                                     DETAIL_RING_SIZE, DETAIL_RING_SIZE))
        ring.set_reading(row)
        content.addSubview_(ring)
        value = text_label(content, row.value, value_x, y, RING_DETAIL_VALUE_WIDTH,
                           size=fonts.value, bold=True, color=tone, numeric=True)
        center_view_at_y(value, value_x, center_y + 2.5, RING_DETAIL_VALUE_WIDTH, value.frame().size.height)
        value.setAccessibilityLabel_(f"{kind}剩余 {row.value}")

        info_x = value_x + RING_DETAIL_VALUE_WIDTH + RING_DETAIL_INFO_GAP
        info_width = x + width - RING_ACTION_HEIGHT - RING_DETAIL_INFO_GAP - info_x
        below = info_width < RING_DETAIL_INFO_MIN_WIDTH
        bottom = y + RING_DETAIL_ROW_HEIGHT
        summary = " · ".join(part for part in (row.risk, row.reset) if part)
        color = SECONDARY if row.tone == "neutral" else tone
        lines = [(text, fill) for text, fill in ((summary, color), (row.forecast, T.tone("warning"))) if text]
        if below:
            info_x, info_width = ring_x, width - (ring_x - x)
            for text, fill in lines:
                bottom += label(content, text, info_x, bottom, info_width, size=fonts.caption, color=fill)
        else:
            line_y = center_y - (len(lines) - 1) * 7
            for text, fill in lines:
                info = text_label(content, text, info_x, y, info_width, size=fonts.caption, color=fill)
                center_view_at_y(info, info_x, line_y + 2, info_width, info.frame().size.height)
                line_y += 14
        return bottom
