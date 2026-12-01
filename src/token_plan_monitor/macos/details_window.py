"""Details window construction, layout, and quota row rendering for macOS."""
from __future__ import annotations

from math import ceil

import AppKit as A
import Foundation as F

from ..appearance import (
    DETAIL_BAR_HEIGHT,
    DETAIL_RING_SIZE,
    RING_DETAIL_FONTS,
    RING_DETAIL_INFO_GAP,
    RING_DETAIL_INFO_MIN_WIDTH,
    RING_DETAIL_MAX_HEIGHT,
    RING_DETAIL_PERIOD_WIDTH,
    RING_DETAIL_ROW_HEIGHT,
    RING_DETAIL_VALUE_WIDTH,
    RING_GAP,
)
from ..agent_presentation import (
    PHASE_LABELS,
    PHASE_TONE_ROLES,
    SOURCE_LABELS,
    agent_accessibility_summary,
    agent_summary_pill,
    format_elapsed,
)
from ..presentation import (
    WINDOW_LABELS,
    card_title,
    detail_caption,
    display_remaining,
    format_datetime,
)
from . import theme as T
from .agent_widgets import PhaseIndicatorView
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
            fill="warning-tint", corner=6, behind=False)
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

    def render_details_document(self, focus=None, *, animate_rings=False):
        if not hasattr(self, "details_scroll"):
            return
        self.stop_details_agent_animations()
        content, origin, content_width, width = document_begin(self.details_scroll)
        prev_rings = dict(getattr(self, "_details_ring_values", {}))
        new_rings = {}
        y = 10
        reason = self.header_reason.stringValue()
        lowest = lowest_windows(self.state)
        if self.display.readings:
            start_y = y
            y += 6
            for index, row in enumerate(self.display.readings):
                if index:
                    T.surface(content, T.PAGE_INSET + T.GUTTER, y, width, T.SEAM_HEIGHT, fill="seam")
                    y += T.SEAM_HEIGHT + 4
                y = self.quota_row(
                    content, y, width, row,
                    is_lowest=(row.kind in lowest and len(self.display.readings) > 1),
                    animate_ring=animate_rings and row.kind in prev_rings,
                    prev_ring_percent=prev_rings.get(row.kind),
                )
                new_rings[row.kind] = display_remaining(row.window)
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
        agent_prefs = getattr(self, "agent_preferences", None)
        if agent_prefs is not None and agent_prefs.enabled:
            y = self._render_details_agents_section(content, y, content_width, width)
        self._details_ring_values = new_rings
        document_end(self.details_scroll, content, content_width, y, origin)
        key_order = [self.details_history_button, self.settings_button, self.primary_button]
        for current, following in zip(key_order, key_order[1:] + key_order[:1]):
            current.setNextKeyView_(following)

    def quota_row(self, content, y, width, row, *, is_lowest=False,
                  animate_ring=False, prev_ring_percent=None):
        x = T.PAGE_INSET + T.GUTTER
        kind = WINDOW_LABELS[row.kind]
        tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
        unit = self.provider_spec.unit_label
        summary = detail_caption(row, unit)
        use_ring = self.quota_style == "ring"
        if use_ring:
            return self.ring_quota_row(
                content, x, y, width, row, kind, tone, summary,
                is_lowest=is_lowest, animate_ring=animate_ring,
                prev_ring_percent=prev_ring_percent,
            )
        kind_lbl = text_label(content, kind, x, y + 12, 57, role="kind")
        if is_lowest and row.tone == "neutral" and width >= 360:
            kind_lbl.setToolTip_("当前剩余最低窗口")
        value = text_label(content, row.value, x + 60, y + 7, 92, role="metric",
                           color=tone, numeric=True)
        value.setAccessibilityLabel_(f"{kind}剩余 {row.value}")
        info_w = max(1, width - 158)
        if summary:
            label(content, summary, x + 158, y + (6 if row.forecast else 12), info_w,
                  role="caption", color=SECONDARY if row.tone == "neutral" else tone)
        if row.forecast:
            label(content, row.forecast, x + 158, y + (22 if summary else 12), info_w,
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
        return y + 58

    def ring_quota_row(self, content, x, y, width, row, kind, tone, summary, *,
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
        info_width = x + width - info_x
        below = info_width < RING_DETAIL_INFO_MIN_WIDTH
        bottom = y + RING_DETAIL_ROW_HEIGHT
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

    def stop_details_agent_animations(self):
        for ind in getattr(self, "_details_agent_indicators", ()):
            ind.set_phase("none", visible=False)
        if hasattr(self, "_details_agent_indicators"):
            self._details_agent_indicators.clear()

    def _render_details_agents_section(self, content, y, content_width, width):
        snapshot = getattr(self, "agent_snapshot", None)
        if not hasattr(self, "_details_agent_indicators"):
            self._details_agent_indicators = []
        x = T.PAGE_INSET + T.GUTTER
        start_y = y
        y += T.GUTTER

        header_lbl = text_label(content, "本机 Agent 状态", x, y + 1, 140, role="kind", bold=True)
        pill_text, pill_role = agent_summary_pill(snapshot)
        pill = StatusPill.alloc().initWithFrame_(rect(x + 120, y, 80, 20))
        pill.set_status(pill_text, pill_role)
        pill_x = x + header_lbl.intrinsicContentSize().width + 10
        pill.setFrameOrigin_(F.NSMakePoint(pill_x, y))
        content.addSubview_(pill)
        pill.set_pulsing(pill_role == "warning" and self.details.isVisible())

        config_btn = button(
            content, "配置…", x + width - 64, y - 2, 64,
            self.actions, "open-agents-settings", bezel="recessed", height=24,
        )
        config_btn.setFont_(T.sized_font(11.5, "medium"))
        config_btn.setAccessibilityLabel_("配置 Agent 运行提示")
        y += max(24, header_lbl.frame().size.height) + 6

        sessions = snapshot.sessions if snapshot is not None else ()
        if not sessions:
            y += label(
                content,
                "未检测到活跃 Agent · 可在设置中配置 Claude Code Hook 获取精确进度与审批提醒",
                x, y, width, role="detail", color=SECONDARY,
            ) + T.GUTTER
        else:
            for index, session in enumerate(sessions[:6]):
                if index:
                    T.surface(content, x, y, width, T.SEAM_HEIGHT, fill="seam")
                    y += T.SEAM_HEIGHT + 6
                ind = PhaseIndicatorView.alloc().initWithFrame_(rect(x, y + 3, 14, 14))
                ind.set_phase(session.phase, visible=self.details.isVisible(), animate=False)
                content.addSubview_(ind)
                self._details_agent_indicators.append(ind)

                phase_text = PHASE_LABELS.get(session.phase, session.phase)
                tone_role = PHASE_TONE_ROLES.get(session.phase, "muted")
                fg = SECONDARY if tone_role == "muted" else T.tone(tone_role)
                name_lbl = text_label(content, session.label, x + 20, y + 1, 112, role="body", bold=True)
                name_lbl.setMaximumNumberOfLines_(1)
                name_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

                elapsed = format_elapsed(session.started_at) if session.phase in ("running", "waiting_approval") else ""
                source_text = SOURCE_LABELS.get(session.source, session.source)
                detail_text = session.detail
                if detail_text.startswith(f"{phase_text} · "):
                    detail_text = detail_text[len(phase_text) + 3:]
                meta_parts = [phase_text]
                if detail_text and detail_text != phase_text:
                    meta_parts.append(detail_text)
                if elapsed:
                    meta_parts.append(elapsed)
                meta_parts.append(source_text)
                meta_lbl = text_label(
                    content, " · ".join(meta_parts),
                    x + 134, y + 2, max(1, width - 134),
                    role="caption", color=fg, numeric=True,
                )
                meta_lbl.setMaximumNumberOfLines_(1)
                meta_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                y += max(22, meta_lbl.frame().size.height) + 6
            if len(sessions) > 6:
                y += label(content, f"另有 {len(sessions) - 6} 个会话未展开", x, y, width,
                           role="caption", color=SECONDARY) + 4
            y += 4

        card = card_surface(content, start_y, max(1, content_width - T.PAGE_INSET), y - start_y, x=T.PAGE_INSET)
        card.setAccessibilityLabel_(agent_accessibility_summary(snapshot))
        return y + T.GROUP_GAP
