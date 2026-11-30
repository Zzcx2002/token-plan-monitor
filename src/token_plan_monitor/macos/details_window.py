"""Details window construction, layout, and quota row rendering for macOS."""
from __future__ import annotations

from math import ceil

import AppKit as A
import Foundation as F

from ..appearance import (
    DETAIL_BAR_HEIGHT,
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
from . import motion as M
from . import theme as T
from .layout import lowest_windows
from .quota_bar import QuotaBar
from .quota_ring import QuotaRing
from .widgets import (
    DetailsWindow,
    SECONDARY,
    StatusPill,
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
    status_tone_role,
    text_label,
    window_scaffold,
)


class DetailsWindowMixin:
    def show_details(self):
        first_open = self.details is None
        use_ring = self.quota_style == "ring"
        if first_open:
            height = RING_DETAIL_MAX_HEIGHT if use_ring else 520
            self.details = self.window(TITLE, 480, height, window_type=DetailsWindow)
        self.render_details()
        if first_open:
            root_size = self.details_root.bounds().size
            desired = (self.details_header.frame().size.height + self.details_footer.frame().size.height
                       + self.details_scroll.documentView().frame().size.height)
            cap = RING_DETAIL_MAX_HEIGHT if use_ring else 560
            floor = 360 if use_ring else 300
            height = min(cap, max(floor, ceil(desired)))
            screen = self.details.screen() or A.NSScreen.mainScreen()
            if screen is not None:
                chrome_height = self.details.frame().size.height - root_size.height
                height = min(height, screen.visibleFrame().size.height - chrome_height)
            self.details.setContentSize_(F.NSMakeSize(root_size.width, height))
            self.details.center()
        self.activate(self.details)

    def create_details_shell(self):
        self.details.setAutorecalculatesKeyViewLoop_(False)
        root, header, scroll, footer = window_scaffold(self.details, 480, 62, 54)
        self.details_root = root
        self.details_header = header
        self.details_scroll = scroll
        self.details_footer = footer
        self.header_seam = T.surface(self.details_header, 0, 61, 480, T.SEAM_HEIGHT, fill="seam")
        self.header_seam.setAutoresizingMask_(A.NSViewWidthSizable)
        self.header_title = text_label(self.details_header, "", T.PAGE_INSET, 11, 300,
                                       role="title")
        self.header_status_pill = StatusPill.alloc().initWithFrame_(rect(360, 13, 96, 20))
        self.details_header.addSubview_(self.header_status_pill)
        self.header_status = self.header_status_pill._label
        self.header_updated = text_label(self.details_header, "", T.PAGE_INSET, 38, 432,
                                         role="caption", color=SECONDARY, numeric=True)
        self.header_reason_banner = T.surface(
            self.details_header, T.PAGE_INSET, 58, 432, 26,
            fill="warning-tint", corner=6, behind=False, border="warning", border_width=0.75)
        self.header_reason_banner.setHidden_(True)
        self.header_reason = text_label(self.header_reason_banner, "", 10, 4, 412,
                                        role="detail")
        for view in (self.header_title, self.header_status, self.header_updated, self.header_reason):
            view.setMaximumNumberOfLines_(1)
            view.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.details_history_button = button(self.details_footer, "用量历史", T.PAGE_INSET, 11, 96,
                                             self.actions, "history")
        self.settings_button = button(self.details_footer, "设置…", T.PAGE_INSET + 104, 11, 82,
                                      self.actions, "settings")
        self.primary_button = button(self.details_footer, "立即刷新", 332, 11, 124,
                                     self.actions, "refresh", key="\r", accent=True)
        self.details_labels = (self.header_title, self.header_status, self.header_updated)
        self.details_buttons = (self.details_history_button, self.settings_button, self.primary_button)
        self.details_default_fonts = tuple(view.font() for view in (*self.details_labels, *self.details_buttons))
        self.layout_details()

    def layout_details(self):
        if not hasattr(self, "details_root"):
            return
        size = self.details_root.bounds().size
        has_reason = bool(self.header_reason.stringValue())
        header_height = 62 + (32 if has_reason else 0)
        footer_height = 54
        self.details_header.setFrame_(rect(0, 0, size.width, header_height))
        self.header_seam.setFrame_(rect(0, header_height - T.SEAM_HEIGHT, size.width, T.SEAM_HEIGHT))
        self.details_scroll.setFrame_(rect(0, header_height, size.width,
                                           max(0, size.height - header_height - footer_height)))
        self.details_footer.setFrame_(rect(0, size.height - footer_height, size.width, footer_height))
        self.primary_button.setFrameOrigin_(F.NSMakePoint(
            size.width - T.PAGE_INSET - self.primary_button.frame().size.width, 11))
        pill_w = self.header_status_pill.frame().size.width
        pill_h = self.header_status_pill.frame().size.height
        pill_x = max(T.PAGE_INSET + 80, size.width - T.PAGE_INSET - pill_w)
        self.header_status_pill.setFrame_(rect(pill_x, 13, pill_w, pill_h))
        self.header_title.setFrame_(rect(T.PAGE_INSET, 10, max(1, pill_x - T.GUTTER - T.PAGE_INSET),
                                         self.header_title.frame().size.height))
        self.header_updated.setFrame_(rect(T.PAGE_INSET, 37, max(1, size.width - 2 * T.PAGE_INSET),
                                           self.header_updated.frame().size.height))
        self.header_reason_banner.setHidden_(not has_reason)
        if has_reason:
            banner_w = max(1, size.width - 2 * T.PAGE_INSET)
            self.header_reason_banner.setFrame_(rect(T.PAGE_INSET, 57, banner_w, 26))
            self.header_reason.setFrame_(rect(10, 4, max(1, banner_w - 20),
                                              self.header_reason.frame().size.height))

    def render_details(self):
        if not hasattr(self, "details_root"):
            self.create_details_shell()
        fonts = self.details_default_fonts
        if self.quota_style == "ring":
            sizes = RING_DETAIL_FONTS
            action_font = T.sized_font(sizes.action, "medium")
            fonts = (T.sized_font(sizes.title, "semibold"), T.sized_font(11, "semibold"),
                     T.metric_sized(sizes.caption, "regular"), action_font, action_font, action_font)
        else:
            fonts = (self.details_default_fonts[0], T.sized_font(11, "semibold"),
                     self.details_default_fonts[2], *self.details_default_fonts[3:])
        for view, font in zip((*self.details_labels, *self.details_buttons), fonts):
            view.setFont_(font)
        self.details.setTitle_(self.app_title())
        title = card_title(self.state)
        self.header_title.setStringValue_(title)
        self.header_title.setToolTip_(title)
        display = self.display
        text, tone_role = status_tone_role(self.state, display)
        self.header_status_pill.set_status(text, tone_role)
        snapshot = self.state.snapshot
        self.header_updated.setStringValue_(display.updated)
        self.header_updated.setToolTip_(format_datetime(snapshot.queried_at) if snapshot else None)
        reason = self.state.error or ""
        self.header_reason.setStringValue_(reason)
        banner_role = "error" if self.state.status == "error" else "warning"
        self.header_reason_banner.fill = f"{banner_role}-tint"
        self.header_reason_banner.border_role = banner_role
        self.header_reason_banner.setNeedsDisplay_(True)
        self.header_reason.setTextColor_(
            T.tone("error") if self.state.status == "error"
            else T.tone("warning") if reason else SECONDARY)
        self.header_reason.setToolTip_(reason or None)
        self.layout_details()
        self.header_status_pill.set_pulsing(tone_role == "info" and self.details.isVisible())
        self.primary_button.setTitle_(display.action)
        self.primary_button.setIdentifier_(display.command)
        self.primary_button.setEnabled_(display.action_enabled)
        self.render_details_document(animate_rings=self.details.isVisible())

    def render_details_document(self, focus=None, *, animate_rings=False,
                                animate_disclosure=None):
        if not hasattr(self, "details_scroll"):
            return
        content, origin, content_width, width = document_begin(self.details_scroll)
        responder = self.details.firstResponder()
        if focus is None and isinstance(responder, A.NSButton):
            focus = responder.identifier()
        prev_rings = dict(getattr(self, "_details_ring_values", {}))
        new_rings = {}
        y = 10
        reason = self.header_reason.stringValue()
        disclosures = []
        lowest = lowest_windows(self.state)
        if self.display.readings:
            start_y = y
            y += 6
            for index, row in enumerate(self.display.readings):
                if index:
                    T.surface(content, T.PAGE_INSET + T.GUTTER, y, width, T.SEAM_HEIGHT, fill="seam")
                    y += T.SEAM_HEIGHT + 4
                y, disclosure = self.quota_row(
                    content, y, width, row,
                    is_lowest=(row.kind in lowest and len(self.display.readings) > 1),
                    animate_ring=animate_rings and row.kind in prev_rings,
                    prev_ring_percent=prev_rings.get(row.kind),
                    animate_expand=(animate_disclosure == row.kind),
                )
                new_rings[row.kind] = display_remaining(row.window)
                disclosures.append(disclosure)
            y += 6
            card_surface(content, start_y, content_width - T.PAGE_INSET, y - start_y, x=T.PAGE_INSET)
            y += T.GUTTER
        else:
            start_y = y
            y += T.CARD_PAD
            text = ("连接服务商账号后即可查看套餐余量。" if self.state.status == "unconfigured"
                    else "正在查询套餐余量…" if self.state.is_refreshing else "尚未获取套餐余量。")
            y += label(content, text, T.PAGE_INSET + T.GUTTER, y, width,
                       role="body") + T.CARD_PAD
            card_surface(content, start_y, max(1, content_width - 24), y - start_y,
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
                         y - start_y, x=T.PAGE_INSET)
            y += T.GROUP_GAP
        self._details_ring_values = new_rings
        document_end(self.details_scroll, content, content_width, y, origin)
        key_order = [*disclosures, self.details_history_button, self.settings_button, self.primary_button]
        for current, following in zip(key_order, key_order[1:] + key_order[:1]):
            current.setNextKeyView_(following)
        for disclosure in disclosures:
            if disclosure.identifier() == focus:
                self.details.makeFirstResponder_(disclosure)
                break

    def quota_row(self, content, y, width, row, *, is_lowest=False,
                  animate_ring=False, prev_ring_percent=None, animate_expand=False):
        x = T.PAGE_INSET + T.GUTTER
        kind = WINDOW_LABELS[row.kind]
        tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
        use_ring = self.quota_style == "ring"
        if use_ring:
            end_y = self.ring_quota_row(
                content, x, y, width, row, kind, tone,
                is_lowest=is_lowest, animate_ring=animate_ring,
                prev_ring_percent=prev_ring_percent,
            )
        else:
            kind_lbl = text_label(content, kind, x, y + 12, 57, role="kind")
            if is_lowest and row.tone == "neutral" and width >= 360:
                kind_lbl.setToolTip_("当前剩余最低窗口")
            value = text_label(content, row.value, x + 60, y + 7, 92, role="metric",
                               color=tone, numeric=True)
            value.setAccessibilityLabel_(f"{kind}剩余 {row.value}")
            summary = " · ".join(part for part in (row.risk, row.reset) if part)
            label(content, summary, x + 158, y + (6 if row.forecast else 12), width - 196,
                  role="caption", color=SECONDARY if row.tone == "neutral" else tone)
            if row.forecast:
                label(content, row.forecast, x + 158, y + 22, width - 196,
                      role="caption", color=T.tone("warning"))
            progress = QuotaBar.alloc().initWithFrame_(rect(x, y + 41, width, DETAIL_BAR_HEIGHT))
            progress.set_reading(
                row,
                threshold_percent=float(self.state.alert_threshold_percent),
                animate=animate_ring,
                from_percent=prev_ring_percent,
            )
            progress.setAccessibilityLabel_(f"{kind}剩余容量")
            content.addSubview_(progress)
            end_y = y + 58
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
            box_y = end_y + 2
            pad = 10
            col_gap = 12
            col_w = max(1, (width - 2 * pad - col_gap) / 2)
            left_x = pad
            right_x = left_x + col_w + col_gap
            detail_box = T.surface(
                content, x, box_y, width, 1,
                fill="well-inset", corner=8, behind=False, border="hairline", border_width=0.75,
            )
            cur_y = 8
            # Row 1: Used % | Absolute quota
            h1 = label(detail_box, "已用比例", left_x, cur_y, col_w, role="caption", color=SECONDARY)
            h2 = label(detail_box, f"绝对用量 ({unit})" if window.quota is not None else "计量口径",
                       right_x, cur_y, col_w, role="caption", color=SECONDARY)
            cur_y += max(h1, h2) - 2
            used_text = f"{window.used_percent:.1f}%"
            if window.quota is not None and window.used is not None:
                rem_abs = max(0.0, window.quota - window.used)
                abs_text = f"{format_number(window.used)} / {format_number(window.quota)} · 剩 {format_number(rem_abs)}"
            else:
                abs_text = "仅提供百分比"
            v1 = label(detail_box, used_text, left_x, cur_y, col_w, role="detail", bold=True, numeric=True)
            v2 = label(detail_box, abs_text, right_x, cur_y, col_w, role="detail", bold=True, numeric=True)
            cur_y += max(v1, v2) + 4
            # Row 2: Reset time | Pace / Trend
            h3 = label(detail_box, "记录中的重置时间", left_x, cur_y, col_w, role="caption", color=SECONDARY)
            h4 = label(detail_box, "消耗节奏", right_x, cur_y, col_w, role="caption", color=SECONDARY)
            cur_y += max(h3, h4) - 2
            reset = format_datetime(window.reset_at) if window.reset_at else "未知"
            caption = trend_line(row.trend, window, unit) or "暂无速率记录"
            v3 = label(detail_box, reset, left_x, cur_y, col_w, role="caption", numeric=True)
            v4 = label(detail_box, caption, right_x, cur_y, col_w, role="caption",
                       color=T.tone("warning") if row.forecast else TEXT, numeric=True)
            cur_y += max(v3, v4) + 6
            detail_box.setFrameSize_(F.NSMakeSize(width, cur_y))
            if animate_expand:
                M.animate_entrance(detail_box.layer(), dy=-6.0, fade=True,
                                   duration=M.DUR_STANDARD, key="motion.detail-expand")
            end_y = box_y + cur_y + 8
        return end_y, disclosure

    def ring_quota_row(self, content, x, y, width, row, kind, tone, *,
                       is_lowest=False, animate_ring=False, prev_ring_percent=None):
        fonts = RING_DETAIL_FONTS
        center_y = y + RING_DETAIL_ROW_HEIGHT / 2
        ring_x = x + RING_DETAIL_PERIOD_WIDTH + RING_GAP
        value_x = ring_x + DETAIL_RING_SIZE + RING_GAP
        period = text_label(content, kind, x, y, RING_DETAIL_PERIOD_WIDTH, size=fonts.period)
        period.setFont_(T.sized_font(fonts.period, "semibold"))
        if is_lowest and row.tone == "neutral":
            period.setToolTip_("当前剩余最低窗口")
        center_view_at_y(period, x, center_y + 2, RING_DETAIL_PERIOD_WIDTH, period.frame().size.height)
        ring = QuotaRing.alloc().initWithFrame_(rect(ring_x, center_y - DETAIL_RING_SIZE / 2,
                                                     DETAIL_RING_SIZE, DETAIL_RING_SIZE))
        ring.set_reading(
            row,
            threshold_percent=float(self.state.alert_threshold_percent),
            animate=animate_ring,
            from_percent=prev_ring_percent,
        )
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
