"""Settings window construction, account & preferences pages, and validation for macOS."""
from __future__ import annotations

from dataclasses import replace
import logging
from math import ceil
import queue
import threading

import AppKit as A
import Foundation as F

from ..agent_activity import (
    AGENT_CATALOG,
    AgentPreferences,
    format_custom_patterns,
    parse_custom_patterns,
)
from ..agent_hooks import (
    apply_claude_hook_install,
    codex_hook_snippet,
    default_hook_command,
    generic_hook_guide,
    inspect_claude_hooks,
    plan_claude_hook_install,
    remove_claude_hook_install,
)
from ..appearance import (
    QUOTA_STYLES,
    QUOTA_STYLE_LABEL,
    QUOTA_STYLE_LABELS,
    THEME_LABELS,
    THEME_MODES,
)
from ..metered_models import (
    DEFAULT_PROXY_PORT,
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredLogReaderConfig,
    MeteredPreferences,
    MeteredProxyConfig,
    decimal_to_str,
    optional_decimal,
    parse_decimal,
)
from ..metered_pricing import ModelPriceRule
from ..metered_providers import METERED_PROVIDERS, get_metered_provider, validate_upstream_url
from ..models import Credentials, QueryError
from ..providers import PROVIDERS, get_provider
from ..settings_rules import account_query_result, validate_preferences
from . import motion as M
from . import theme as T
from .layout import FieldValidationError, validate_configuration
from .metered_views import CopyPillButton
from .quota_bar import QuotaBar
from .quota_ring import QuotaRing
from .widgets import (
    FlippedView,
    KeyboardSegments,
    SECONDARY,
    SETTINGS_FOOTER_HEIGHT,
    SETTINGS_HEADER_HEIGHT,
    SETTINGS_MAX_HEIGHT,
    SETTINGS_MIN_HEIGHT,
    SETTINGS_PAGES,
    SETTINGS_WIDTH,
    TITLE,
    _pin_right,
    _stretch,
    button,
    card_surface,
    checkbox,
    disclosure_image,
    end_group,
    form_row,
    group_title,
    kv_numeric_row,
    popup_kv_row,
    popup_row,
    rect,
    stretch_label,
    text_label,
    window_scaffold,
)
from ..models import QuotaWindow
from ..presentation import QuotaReading


class SettingsWindowMixin:
    def open_settings(self, page=None):
        if self.settings is not None and self.settings.isVisible():
            if page:
                self.show_settings_page(page)
            self.activate(self.settings)
            self.update_settings_key_order()
            return
        current = self.storage.load_settings()
        if self.settings is None:
            self.settings = self.window("设置 · " + TITLE, 500, 490)
        self._settings_dirty = None
        self._account_query = None
        self.build_settings(current, page or "account")
        self.activate(self.settings)
        # AppKit installs its default key loop when a rebuilt window is shown.
        self.update_settings_key_order()
        if self.settings_page == "account":
            self.focus_settings_field("sk" if self.existing else "ak")

    def close_settings(self):
        self._account_query = None
        self.account_drafts.clear()
        for key in ("sk", "api_key", "m_sk", "m_api_key"):
            if key in self.fields:
                self.fields[key].setStringValue_("")
        self.settings.orderOut_(None)

    def provider_changed(self, page="account"):
        """Record the popup selection; the rebuild happens on the next tick.

        Never tear down the view hierarchy from inside the popup's own action
        dispatch: the control is still tracking the mouse when it fires.
        """
        self._settings_dirty = page

    def flush_settings_rebuild(self):
        if not self._settings_dirty:
            return
        # The confirm alert spins a nested modal loop, so the 0.1s tick keeps
        # firing while apply_claude_config still holds references to self.fields.
        # Rebuilding now would detach those views mid-write; keep the flag raised.
        if self._applying_claude:
            return
        page = self._settings_dirty
        self._settings_dirty = None
        if self.settings is None or not self.settings.isVisible():
            return
        if page in ("metered-select", "metered-provider"):
            self._handle_metered_popup_rebuild(page)
            return
        popup = self.provider_popup if page == "account" else self.claude_provider_popup
        index = popup.indexOfSelectedItem()
        if not 0 <= index < len(PROVIDERS):
            return
        provider = PROVIDERS[index].id
        if page == "account" and provider != self.settings_provider and self._account_query is None:
            self.account_drafts[self.settings_provider] = tuple(
                str(self.fields[key].stringValue()) for key in ("ak", "sk", "region"))
            self.settings_messages.pop(page, None)
            self._build_account_page(provider, self.storage.load_settings())
        elif page == "claude" and provider != self.claude_provider:
            self.stash_claude_draft(self.claude_provider)
            self.claude_regions[self.claude_provider] = str(self.fields["claude_region"].stringValue())
            self.settings_messages.pop(page, None)
            self._build_claude_page(provider, self.storage.load_settings())
        else:
            return
        if page == self.settings_page:
            self.show_settings_page(page)

    def _alert_status_copy(self):
        status = self.notifier.authorization_status()
        if status == "authorized":
            return "系统通知已授权。", SECONDARY
        if getattr(self.notifier, "legacy_dead", False):
            # The compatibility fallback was removed by the system; without it
            # a denied/unavailable UN path cannot deliver at all. Do not fall
            # through to the "not packaged as .app" copy, which would mislead.
            return "系统通知组件不可用：告警可能无法送达。", T.tone("warning")
        if status == "legacy":
            return "系统通知可用（兼容模式）。", SECONDARY
        if status == "denied":
            return "系统通知被拒绝：请在 系统设置 → 通知 中允许本应用。", T.tone("warning")
        if status == "not_determined":
            return "首次告警时会请求系统通知权限。", SECONDARY
        return "当前运行方式不支持系统通知（打包为 .app 后可用）。", SECONDARY

    def _build_alert_group(self, body, y, field_width, width, enabled, threshold, reset):
        y = group_title(body, "通知", y, field_width)
        card_start = y
        y += T.CARD_PAD
        self.alert_enabled_button, y = checkbox(
            body, "启用系统通知", enabled, y, field_width,
            subtitle="任一周期低于阈值时提醒一次，额度恢复或重置后可再次提醒")
        y += T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        y, self.fields["alert_threshold"], self.field_wells["alert_threshold"] = kv_numeric_row(
            body, "低额度提醒阈值（1–99）", threshold, y, field_width, unit="%")
        y += T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        self.alert_reset_button, y = checkbox(body, "窗口重置时提醒", reset, y, field_width)
        y += T.ROW_GAP
        text, color = self._alert_status_copy()
        self.alert_status_box = _stretch(T.surface(
            body, T.PAGE_INSET, y, field_width, 28,
            fill="well-inset", corner=6, behind=False))
        self.alert_status_label = _stretch(text_label(
            body, text, T.PAGE_INSET + 10, y + 6, max(1, field_width - 20), 12, color=color))
        self.alert_status_label.setAccessibilityLabel_("系统通知状态")
        box_h = max(28, self.alert_status_label.frame().size.height + 10)
        self.alert_status_box.setFrameSize_(F.NSMakeSize(field_width, box_h))
        y += box_h + T.ROW_GAP
        return end_group(body, card_start, y, width)

    def refresh_alert_status(self, _status=None):
        if (self.settings is None or not self.settings.isVisible()
                or not hasattr(self, "alert_status_label")):
            return
        text, color = self._alert_status_copy()
        self.alert_status_label.setStringValue_(text)
        self.alert_status_label.setTextColor_(color)

    def build_settings(self, current, page):
        # The explicit order spans the scrolling form and the pinned footer.
        self.settings.setAutorecalculatesKeyViewLoop_(False)
        width = max(SETTINGS_WIDTH, round(self.settings.contentView().bounds().size.width))
        root, header, scroll, footer = window_scaffold(
            self.settings, width, SETTINGS_HEADER_HEIGHT, SETTINGS_FOOTER_HEIGHT)
        self.settings_root, self.settings_header = root, header
        self.settings_scroll, self.settings_footer = scroll, footer
        self.settings_header_height = SETTINGS_HEADER_HEIGHT
        self.settings_header_seam = _stretch(T.surface(
            header, 0, SETTINGS_HEADER_HEIGHT - T.SEAM_HEIGHT, width, T.SEAM_HEIGHT, fill="seam"))
        self.settings.setTitle_("设置 · " + TITLE)
        self.settings_pages = {}
        self.settings_key_order = {}
        self.settings_messages = {}
        self.account_drafts = {}
        self.claude_regions = {}
        self.claude_advanced_expanded = False
        self.fields, self.field_wells = {}, {}

        tabs = KeyboardSegments.alloc().initWithFrame_(rect(round((width - 414) / 2), 10, 414, 32))
        tabs.setAutoresizingMask_(A.NSViewMinXMargin | A.NSViewMaxXMargin)
        tabs.setSegmentCount_(len(SETTINGS_PAGES))
        for index, (title, seg_w) in enumerate((
            ("套餐", 68),
            ("按量", 68),
            ("偏好", 68),
            ("Agent", 86),
            ("Claude Code", 112),
        )):
            tabs.setLabel_forSegment_(title, index)
            tabs.setWidth_forSegment_(seg_w, index)
        tabs.setAccessibilityLabel_("设置页面")
        tabs.setTarget_(self.actions)
        tabs.setAction_("menuAction:")
        tabs.setIdentifier_("settings-page")
        header.addSubview_(tabs)
        self.settings_tabs = tabs
        self.setting_error = _stretch(text_label(
            header, "", T.PAGE_INSET, 50, width - 2 * T.PAGE_INSET, role="detail"))
        self.cancel_button = button(footer, "取消", 0, 0, 86, self.actions, "cancel", key="\x1b")
        self.save_button = button(footer, "保存并查询", 0, 0, 112, self.actions, "save", accent=True)
        feedback_width = width - 2 * T.PAGE_INSET
        self.claude_feedback_scroll = A.NSScrollView.alloc().initWithFrame_(
            rect(T.PAGE_INSET, 0, feedback_width, 0))
        self.claude_feedback_scroll.setDrawsBackground_(False)
        self.claude_feedback_scroll.setHasVerticalScroller_(True)
        self.claude_feedback_scroll.setAutohidesScrollers_(True)
        self.claude_feedback_scroll.setHidden_(True)
        footer.addSubview_(self.claude_feedback_scroll)
        feedback_body = FlippedView.alloc().initWithFrame_(rect(0, 0, feedback_width, 0))
        self.claude_feedback_scroll.setDocumentView_(feedback_body)
        self.claude_feedback = text_label(feedback_body, "", 0, 0, feedback_width, role="detail")
        self.claude_feedback.setSelectable_(True)
        self._build_account_page(current.provider, current)
        self._build_metered_page()
        self._build_preferences_page(current)
        self._build_agents_page()
        self._build_claude_page(current.provider, current)
        self.settings.setContentMinSize_(F.NSMakeSize(SETTINGS_WIDTH, SETTINGS_MIN_HEIGHT))
        self.show_settings_page(page)
        desired = self.settings_body.frame().size.height + self.settings_header_height + SETTINGS_FOOTER_HEIGHT
        self.settings.setContentSize_(F.NSMakeSize(
            width, min(SETTINGS_MAX_HEIGHT, max(SETTINGS_MIN_HEIGHT, desired))))
        self.layout_settings()

    def settings_document(self, page):
        width = self.settings_root.bounds().size.width
        body = FlippedView.alloc().initWithFrame_(rect(0, 0, width, 1))
        body.setAutoresizingMask_(A.NSViewWidthSizable)
        self.settings_pages[page] = body
        return body, width, width - 2 * T.PAGE_INSET

    def settings_provider_popup(self, body, width, provider, title, command, y, *, inline=False):
        index = [spec.id for spec in PROVIDERS].index(provider)
        builder = popup_kv_row if inline else popup_row
        y, popup = builder(body, title, y, width, [spec.label for spec in PROVIDERS], index)
        popup.setTarget_(self.actions)
        popup.setAction_("menuAction:")
        popup.setIdentifier_(command)
        return y, popup

    def _build_account_page(self, provider, current):
        self.settings_provider = provider
        spec = get_provider(provider)
        try:
            self.existing = self.storage.load_credentials(provider)
        except QueryError as exc:
            self.existing = None
            self.settings_messages["account"] = (exc.message, "error")
        body, width, field_width = self.settings_document("account")
        card_start = group_title(body, "账号连接", T.GUTTER, field_width)
        y, self.provider_popup = self.settings_provider_popup(
            body, field_width, provider, "监控服务商", "provider", card_start + T.CARD_PAD, inline=True)
        y += T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        ak = self.existing.access_key_id if self.existing else ""
        region = current.region if provider == current.provider else spec.default_region
        ak, secret, region = self.account_drafts.get(provider, (ak, "", region))
        sk_hint = "沿用原 AK 时可留空" if self.existing else "必填"
        for key, title, value, secure in (
            ("ak", spec.access_key_label, ak, False),
            ("sk", f"{spec.secret_key_label}（{sk_hint}）", secret, True),
            ("region", "地域（Region）", region, False),
        ):
            y, self.fields[key], self.field_wells[key] = form_row(body, title, value, secure, y, field_width)
            y += T.ROW_GAP
        y += stretch_label(body, spec.credential_note.format(store=self.storage.credential_store_name),
                           y, field_width, role="detail", color=SECONDARY) + 2
        self.help_expanded = False
        self.help_button = button(body, "如何获取 AK/SK", T.PAGE_INSET, y, 144,
                                  self.actions, "credential-help", bezel="recessed")
        self.help_button.setImage_(disclosure_image(False))
        self.help_button.setImagePosition_(A.NSImageLeft)
        self.help_button.setButtonType_(A.NSButtonTypeOnOff)
        self.help_button.setAccessibilityLabel_("展开凭据说明")
        self.help_button.setAccessibilityExpanded_(False)
        y += T.BUTTON_HEIGHT
        self.help_text = _stretch(text_label(body, spec.help_text, T.PAGE_INSET, y + T.LABEL_GAP,
                                             field_width, role="detail", color=SECONDARY))
        self.help_text.setHidden_(True)
        self.credential_card = _stretch(card_surface(
            body, card_start, width - 2 * T.CARD_INSET, y - card_start + T.CARD_PAD))
        body.setFrameSize_(F.NSMakeSize(width, y + T.CARD_PAD + T.GROUP_GAP))
        self.settings_key_order["account"] = [
            self.provider_popup, *(self.fields[key] for key in ("ak", "sk", "region")), self.help_button]

    def _build_preferences_page(self, current):
        body, width, field_width = self.settings_document("preferences")
        y = group_title(body, "外观与图形", T.GUTTER, field_width)
        start = y
        y, self.quota_style_popup = popup_kv_row(
            body, QUOTA_STYLE_LABEL, y + T.CARD_PAD, field_width, list(QUOTA_STYLE_LABELS.values()),
            QUOTA_STYLES.index(self.quota_style), accessibility=QUOTA_STYLE_LABEL, popup_width=148)
        self.quota_style_popup.setTarget_(self.actions)
        self.quota_style_popup.setAction_("menuAction:")
        self.quota_style_popup.setIdentifier_("quota-style-popup")
        y += T.ROW_GAP + 2
        # Visual style preview cards synced with quota_style_popup
        self.quota_style_cards = {}
        card_gap = 10
        card_w = max(120, (field_width - card_gap) / 2)
        card_h = 56
        sample_reading = QuotaReading(
            QuotaWindow("five_hour", 28.0), "72.0%", "", "neutral", "", "", None)
        sample_low = QuotaReading(
            QuotaWindow("weekly", 78.0), "22.0%", "", "neutral", "", "", None)
        for idx, (style_key, title, desc) in enumerate((
            ("ring", "圆环仪表", "视觉直观聚焦余量"),
            ("default", "极简条形", "紧凑条形进度"),
        )):
            cx = T.PAGE_INSET + idx * (card_w + card_gap)
            selected = self.quota_style == style_key
            card_bg = T.surface(
                body, cx, y, card_w, card_h,
                fill="info-tint" if selected else "well-inset",
                corner=10, behind=False)
            self.quota_style_cards[style_key] = card_bg
            if style_key == "ring":
                mini_ring = QuotaRing.alloc().initWithFrame_(rect(10, 13, 30, 30))
                mini_ring.set_reading(sample_reading)
                card_bg.addSubview_(mini_ring)
            else:
                mini_top = QuotaBar.alloc().initWithFrame_(rect(10, 20, 30, 6))
                mini_top.set_reading(sample_reading, show_ticks=False, show_tip=False)
                mini_top.setAccessibilityElement_(False)
                mini_bottom = QuotaBar.alloc().initWithFrame_(rect(10, 30, 30, 6))
                mini_bottom.set_reading(sample_low, show_ticks=False, show_tip=False)
                mini_bottom.setAccessibilityElement_(False)
                card_bg.addSubview_(mini_top)
                card_bg.addSubview_(mini_bottom)
            _stretch(text_label(card_bg, title, 48, 10, max(1, card_w - 56), role="status"))
            _stretch(text_label(card_bg, desc, 48, 28, max(1, card_w - 56), role="caption", color=SECONDARY))
            hit = button(card_bg, "", 0, 0, card_w, self.actions, f"quota-style-card:{style_key}", bezel="recessed", height=card_h)
            hit.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
            hit.setBordered_(False)
            hit.setTransparent_(True)
            hit.setAccessibilityLabel_(f"选择{title}")
        self._quota_style_cards_y = y
        y += card_h + T.ROW_GAP + 2
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        theme_label = text_label(body, "界面外观主题", T.PAGE_INSET, y + 6, max(1, field_width - 220), role="body")
        theme_label.setAutoresizingMask_(A.NSViewWidthSizable)
        self.theme_segments = _pin_right(KeyboardSegments.alloc().initWithFrame_(
            rect(T.PAGE_INSET + field_width - 210, y, 210, 28)))
        self.theme_segments.setSegmentCount_(len(THEME_MODES))
        for idx, mode in enumerate(THEME_MODES):
            self.theme_segments.setLabel_forSegment_(THEME_LABELS[mode], idx)
            self.theme_segments.setWidth_forSegment_(68, idx)
        self.theme_segments.setSelectedSegment_(THEME_MODES.index(self.theme_mode))
        self.theme_segments.setAccessibilityLabel_("界面外观主题")
        body.addSubview_(self.theme_segments)
        y = end_group(body, start, y + 32 + T.ROW_GAP, width)

        y = group_title(body, "自动刷新", y, field_width)
        start = y
        y, self.fields["interval"], self.field_wells["interval"] = kv_numeric_row(
            body, "刷新间隔（5–1440）", str(current.refresh_minutes),
            y + T.CARD_PAD, field_width, unit="分钟")
        y = end_group(body, start, y + T.ROW_GAP, width)
        alerts = current.alert
        y = self._build_alert_group(body, y, field_width, width,
                                    alerts.enabled, str(alerts.threshold_percent), alerts.notify_on_reset)
        body.setFrameSize_(F.NSMakeSize(width, y))
        self.settings_key_order["preferences"] = [
            self.quota_style_popup, self.theme_segments, self.fields["interval"],
            self.alert_enabled_button, self.fields["alert_threshold"], self.alert_reset_button]

    def _build_agents_page(self):
        body, width, field_width = self.settings_document("agents")
        prefs = getattr(self, "agent_preferences", None) or self.storage.load_agent_preferences()

        y = group_title(body, "运行提示载体", T.GUTTER, field_width)
        start = y
        self.agent_enabled_btn, y = checkbox(
            body, "启用本机 AI Agent 运行状态提示", prefs.enabled, y + T.CARD_PAD, field_width)
        self.agent_card_btn, y = checkbox(
            body, "在桌面额度卡片内显示紧凑 Agent 状态条", prefs.show_on_card, y, field_width)
        self.agent_island_btn, y = checkbox(
            body, "显示独立悬浮胶囊（灵动岛样式，有活跃 Agent 时浮现）",
            prefs.show_floating_island, y, field_width)
        self.agent_island_idle_btn, y = checkbox(
            body, "待机时也保持显示悬浮胶囊", prefs.island_show_idle, y, field_width)
        y = end_group(body, start, y, width)

        y = group_title(body, "任务状态通知", y, field_width)
        start = y
        self.agent_notify_complete_btn, y = checkbox(
            body, "Agent 完成任务或结束长运行后发送通知",
            prefs.notify_on_complete, y + T.CARD_PAD, field_width)
        self.agent_notify_approval_btn, y = checkbox(
            body, "Agent 等待权限确认/审批时提醒",
            prefs.notify_on_approval, y, field_width)
        y = end_group(body, start, y, width)

        y = group_title(body, "监控的 Agent", y, field_width)
        start = y
        y += T.CARD_PAD
        self.agent_catalog_buttons = {}
        order = []
        for entry in AGENT_CATALOG:
            btn, y = checkbox(
                body, entry.label, entry.agent_id in prefs.enabled_agents, y, field_width,
            )
            self.agent_catalog_buttons[entry.agent_id] = btn
            order.append(btn)
        y += 4
        y, self.fields["agent_custom"], self.field_wells["agent_custom"] = form_row(
            body, "自定义进程关键字（逗号分隔，例如 aider, goose）",
            format_custom_patterns(prefs.custom_agents), False, y, field_width)
        y = end_group(body, start, y + T.ROW_GAP, width)

        y = group_title(body, "Hook 精确状态接入（可选）", y, field_width)
        start = y
        y += T.CARD_PAD
        settings_path, _ = self.resolve_claude_paths()
        installed = inspect_claude_hooks(settings_path)
        status_text = (
            "Claude Code Hook：已接入（可实时识别思考 / 工具执行 / 等待确认 / 完成）"
            if installed
            else "Claude Code Hook：未接入（当前通过本机进程活跃度兜底检测）"
        )
        self.agent_hook_status_label = _stretch(text_label(
            body, status_text, T.PAGE_INSET, y, field_width,
            role="detail", color=T.tone("ok") if installed else SECONDARY,
        ))
        y += self.agent_hook_status_label.frame().size.height + T.ROW_GAP

        self.agent_install_hook_btn = button(
            body, "重新写入 Hook…" if installed else "配置 Claude Code Hook…",
            T.PAGE_INSET, y, 168, self.actions, "install-claude-hook",
        )
        self.agent_remove_hook_btn = button(
            body, "移除 Hook", T.PAGE_INSET + 178, y, 92,
            self.actions, "remove-claude-hook",
        )
        self.agent_remove_hook_btn.setEnabled_(installed)
        self.agent_copy_hook_btn = button(
            body, "复制 Codex / 通用接入命令", T.PAGE_INSET + 278, y,
            max(130, field_width - 278), self.actions, "copy-agent-hook",
        )
        y += T.BUTTON_HEIGHT + T.ROW_GAP
        agent_mon = getattr(self, "agent_monitor", None)
        y += stretch_label(
            body,
            generic_hook_guide(getattr(agent_mon, "state_dir", None)),
            y, field_width, role="caption", color=SECONDARY,
        )
        y = end_group(body, start, y + T.ROW_GAP, width)

        body.setFrameSize_(F.NSMakeSize(width, y))
        self.settings_key_order["agents"] = [
            self.agent_enabled_btn, self.agent_card_btn,
            self.agent_island_btn, self.agent_island_idle_btn,
            self.agent_notify_complete_btn, self.agent_notify_approval_btn,
            *order, self.fields["agent_custom"],
            self.agent_install_hook_btn, self.agent_remove_hook_btn, self.agent_copy_hook_btn,
        ]

    def sync_quota_style_cards(self):
        idx = self.quota_style_popup.indexOfSelectedItem()
        selected_key = QUOTA_STYLES[idx] if 0 <= idx < len(QUOTA_STYLES) else self.quota_style
        for key, card in getattr(self, "quota_style_cards", {}).items():
            selected = key == selected_key
            card.fill = "info-tint" if selected else "well-inset"
            card.setNeedsDisplay_(True)

    def select_quota_style_card(self, key):
        if key not in QUOTA_STYLES:
            return
        self.quota_style_popup.selectItemAtIndex_(QUOTA_STYLES.index(key))
        self.sync_quota_style_cards()
        card = getattr(self, "quota_style_cards", {}).get(key)
        if card is not None and card.window() is not None:
            M.animate_scale_release(M.ensure_layer(card), from_scale=0.985,
                                    duration=M.DUR_PRESS, key="motion.style-card")

    def show_settings_page(self, page):
        old_page = getattr(self, "settings_page", None)
        was_visible = self.settings is not None and self.settings.isVisible()
        self.settings.makeFirstResponder_(self.settings_tabs)
        self.settings_page = page
        self.settings_tabs.setSelectedSegment_(SETTINGS_PAGES.index(page))
        self.settings_body = self.settings_pages[page]
        self.settings_scroll.setDocumentView_(self.settings_body)
        if (was_visible and old_page in SETTINGS_PAGES and page in SETTINGS_PAGES
                and old_page != page):
            direction = 1 if SETTINGS_PAGES.index(page) > SETTINGS_PAGES.index(old_page) else -1
            M.animate_entrance(M.ensure_layer(self.settings_body), dx=direction * 8.0,
                               fade=True, duration=M.DUR_STANDARD, key="motion.settings-page")
        self.cancel_button.setTitle_("关闭" if page == "claude" else "取消")
        self.update_settings_save_button()
        self.render_settings_message()
        if hasattr(self, "settings_root") and self.settings is not None:
            size = self.settings_root.bounds().size
            desired = (self.settings_body.frame().size.height
                       + self.settings_header_height + SETTINGS_FOOTER_HEIGHT)
            target_h = min(SETTINGS_MAX_HEIGHT, max(SETTINGS_MIN_HEIGHT, desired))
            if size.height < target_h:
                if (was_visible and getattr(self, "_live_ui", False)
                        and not M.prefers_reduced_motion()):
                    current_frame = self.settings.frame()
                    new_rect = self.settings.frameRectForContentRect_(rect(0, 0, size.width, target_h))
                    new_rect.origin.x = current_frame.origin.x
                    new_rect.origin.y = F.NSMaxY(current_frame) - new_rect.size.height
                    self.settings.setFrame_display_animate_(new_rect, True, True)
                else:
                    self.settings.setContentSize_(F.NSMakeSize(size.width, target_h))
                self.layout_settings()
        self.update_settings_key_order()
        self.refresh_field_focus()
        if page == "claude":
            self._maybe_auto_fetch(self.claude_provider)

    def update_settings_key_order(self):
        order = [self.settings_tabs, *self.settings_key_order[self.settings_page]]
        if self.settings_page == "claude":
            if self.claude_advanced_expanded:
                order.extend((self.auto_popup, self.fields["auto_model"],
                              self.subagent_popup, self.fields["subagent_model"]))
            if self.claude_feedback.stringValue():
                order.append(self.claude_feedback)
        order.extend((self.cancel_button, self.save_button))
        for current, following in zip(order, order[1:] + order[:1]):
            current.setNextKeyView_(following)

    def update_settings_save_button(self):
        claude = self.settings_page == "claude"
        account = self.settings_page == "account"
        pending = account and self._account_query is not None
        if claude:
            title = "写入 Claude 配置"
        elif account:
            title = "正在查询…" if pending else "保存并查询"
        else:
            title = "保存偏好"
        self.save_button.setTitle_(title)
        self.save_button.setIdentifier_("apply-claude" if claude else "save")
        self.save_button.setAccessibilityLabel_("写入 Claude Code 配置" if claude else title)
        self.save_button.setKeyEquivalent_("" if claude else "\r")
        self.save_button.setEnabled_(not pending)

    def reveal_setting(self, view):
        frame = view.convertRect_toView_(view.bounds(), self.settings_body)
        self.settings_body.scrollRectToVisible_(F.NSInsetRect(frame, 0, -T.ROW_GAP))

    def focus_settings_field(self, key, *, shake=False):
        if (self.settings_page == "claude" and not self.claude_advanced_expanded
                and key in ("auto_model", "subagent_model")):
            self.claude_advanced_expanded = True
            self._layout_claude_advanced()
            self.update_settings_key_order()
        self.reveal_setting(self.field_wells[key])
        self.settings.makeFirstResponder_(self.fields[key])
        self.refresh_field_focus()
        if shake and self.settings is not None and self.settings.isVisible():
            self.field_wells[key].shake()

    def refresh_field_focus(self):
        """Light the ring on the row actually being edited, and only that one.

        Two conditions, matching how macOS draws focus: the field must own the
        shared field editor (``currentEditor`` is non-nil only then, so this is
        an identity test against the window's first responder rather than a guess
        about how focus moved), and the window must be key. Without the second,
        the ring stayed lit on a bright blue outline after the user clicked into
        another application, because AppKit keeps the first responder in place.
        """
        wells = getattr(self, "field_wells", None)
        if not wells or self.settings is None:
            return
        responder = self.settings.firstResponder() if self.settings.isKeyWindow() else None
        # The nil check matters: before the form has installed its field editor
        # (and while it is being torn down) firstResponder is nil, and every
        # field's currentEditor is nil too -- nil is nil, so all rows would light.
        lit = responder is not None
        for key, field in self.fields.items():
            wells[key].set_focused(lit and responder is field.currentEditor())

    def layout_settings(self):
        """Follow the window's size without rebuilding, which would lose input.

        Width is carried by autoresizing masks; this only resizes the scroll
        document and re-pins the footer. The window may grow wider but never
        narrower than SETTINGS_WIDTH: label heights were all measured at that
        width, so shrinking would clip wrapped text.
        """
        # The views are built early in build_settings but the two height fields
        # only near its end, so guard on all of them: a resize arriving before the
        # first build completes must be a no-op, not an AttributeError.
        if not all(hasattr(self, name) for name in (
                "settings_root", "settings_scroll", "settings_footer", "settings_body",
                "settings_header_height", "claude_feedback_scroll")):
            return
        size = self.settings_root.bounds().size
        feedback_height = self._layout_claude_feedback(size.width)
        footer_height = SETTINGS_FOOTER_HEIGHT + feedback_height
        footer_top = size.height - footer_height
        self.settings_header.setFrame_(rect(0, 0, size.width, self.settings_header_height))
        if hasattr(self, "settings_header_seam"):
            self.settings_header_seam.setFrame_(rect(
                0, self.settings_header_height - T.SEAM_HEIGHT, size.width, T.SEAM_HEIGHT))
        self.settings_footer.setFrame_(rect(0, footer_top, size.width, footer_height))
        action_width = 146 if self.settings_page == "claude" else 112
        action_x = size.width - T.PAGE_INSET - action_width
        button_y = feedback_height + 12
        self.save_button.setFrame_(rect(action_x, button_y, action_width, T.BUTTON_HEIGHT))
        self.cancel_button.setFrame_(rect(action_x - T.GUTTER - 86, button_y, 86, T.BUTTON_HEIGHT))
        self.settings_scroll.setFrame_(rect(
            0, self.settings_header_height, size.width,
            max(0, footer_top - self.settings_header_height)))
        clip_width = self.settings_scroll.contentView().bounds().size.width
        self.settings_body.setFrameSize_(F.NSMakeSize(
            max(1, clip_width), self.settings_body.frame().size.height))
        if self.settings_page == "account":
            self._layout_credential_help()
        elif self.settings_page == "preferences" and getattr(self, "quota_style_cards", None):
            field_width = max(1, clip_width - 2 * T.PAGE_INSET)
            card_gap = 10
            card_w = max(120, (field_width - card_gap) / 2)
            card_y = getattr(self, "_quota_style_cards_y", 0)
            for idx, style_key in enumerate(("ring", "default")):
                card = self.quota_style_cards.get(style_key)
                if card is not None:
                    card.setFrame_(rect(T.PAGE_INSET + idx * (card_w + card_gap), card_y, card_w, 56))

    def _layout_credential_help(self):
        bottom = F.NSMaxY(self.help_button.frame())
        if self.help_expanded:
            self.help_text.setFrameSize_(F.NSMakeSize(
                self.help_text.frame().size.width, self.settings_message_height(self.help_text)))
            bottom = F.NSMaxY(self.help_text.frame())
        bottom += T.GUTTER
        card = self.credential_card.frame()
        self.credential_card.setFrameSize_(F.NSMakeSize(card.size.width, bottom - card.origin.y))
        self.settings_body.setFrameSize_(F.NSMakeSize(self.settings_body.frame().size.width,
                                                     bottom + T.GROUP_GAP))

    def toggle_credential_help(self):
        self.help_expanded = not self.help_expanded
        self.help_text.setHidden_(not self.help_expanded)
        self.help_button.setState_(A.NSControlStateValueOn if self.help_expanded else A.NSControlStateValueOff)
        self.help_button.setImage_(disclosure_image(self.help_expanded))
        self.help_button.setAccessibilityLabel_("收起凭据说明" if self.help_expanded else "展开凭据说明")
        self.help_button.setAccessibilityExpanded_(self.help_expanded)
        self.layout_settings()
        if self.help_expanded:
            self.reveal_setting(self.help_text)
            if self.settings is not None and self.settings.isVisible():
                M.animate_entrance(M.ensure_layer(self.help_text), dy=-6.0, fade=True,
                                   duration=M.DUR_STANDARD, key="motion.help-reveal")

    def save_settings(self):
        if self.settings_page == "metered":
            self.save_metered_settings()
            return
        if self.settings_page == "preferences":
            self.save_monitor_preferences()
            return
        if self.settings_page == "agents":
            self.save_agent_preferences()
            return
        if self.settings_page != "account" or self._account_query is not None:
            return
        current = self.storage.load_settings()
        alerts = current.alert
        try:
            settings, credentials = validate_configuration(
                self.settings_provider,
                *(str(self.fields[key].stringValue()) for key in ("ak", "sk", "region")),
                str(current.refresh_minutes), self.existing, alerts.enabled,
                str(alerts.threshold_percent), alerts.notify_on_reset)
            if credentials != self.existing:
                self.storage.save_credentials(credentials, settings.provider)
                self.existing = credentials
            if settings != current:
                self.storage.save_settings(settings)
        except FieldValidationError as exc:
            self.show_form_message(exc.message)
            self.focus_settings_field(exc.field, shake=True)
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self._account_query = self.monitor.update_configuration(settings, credentials, query=True)
        self.set_account_editable(False)
        self.show_form_message("已保存，正在查询套餐余量…", "neutral")

    def save_monitor_preferences(self):
        try:
            interval, alerts = validate_preferences(
                str(self.fields["interval"].stringValue()),
                self.alert_enabled_button.state() == A.NSControlStateValueOn,
                str(self.fields["alert_threshold"].stringValue()),
                self.alert_reset_button.state() == A.NSControlStateValueOn)
            current = self.storage.load_settings()
            settings = replace(current, refresh_minutes=interval, alert=alerts)
            if settings != current:
                self.storage.save_settings(settings)
                self.monitor.update_preferences(settings)
                if settings.alert.enabled:
                    self.notifier.request_authorization()
            idx = self.quota_style_popup.indexOfSelectedItem()
            quota_style = QUOTA_STYLES[idx] if 0 <= idx < len(QUOTA_STYLES) else self.quota_style
            theme_idx = self.theme_segments.selectedSegment()
            theme_mode = THEME_MODES[theme_idx] if 0 <= theme_idx < len(THEME_MODES) else self.theme_mode
            if quota_style != self.quota_style or theme_mode != self.theme_mode:
                appearance = replace(
                    self.storage.load_appearance(),
                    theme=theme_mode,
                    quota_style=quota_style,
                )
                self.storage.save_appearance(appearance)
                if theme_mode != self.theme_mode:
                    self.apply_appearance_theme(theme_mode)
                if quota_style != self.quota_style:
                    self._set_quota_style(quota_style)
        except FieldValidationError as exc:
            self.show_form_message(exc.message)
            self.focus_settings_field(exc.field, shake=True)
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.show_form_message("偏好已保存", "ok")

    def save_agent_preferences(self):
        try:
            custom_specs = parse_custom_patterns(str(self.fields["agent_custom"].stringValue()))
            enabled_agents = tuple(
                entry.agent_id
                for entry in AGENT_CATALOG
                if self.agent_catalog_buttons[entry.agent_id].state() == A.NSControlStateValueOn
            )
            current = getattr(self, "agent_preferences", None) or self.storage.load_agent_preferences()
            next_prefs = AgentPreferences(
                enabled=self.agent_enabled_btn.state() == A.NSControlStateValueOn,
                show_on_card=self.agent_card_btn.state() == A.NSControlStateValueOn,
                show_floating_island=self.agent_island_btn.state() == A.NSControlStateValueOn,
                island_show_idle=self.agent_island_idle_btn.state() == A.NSControlStateValueOn,
                island_x=current.island_x,
                island_y=current.island_y,
                notify_on_complete=self.agent_notify_complete_btn.state() == A.NSControlStateValueOn,
                notify_on_approval=self.agent_notify_approval_btn.state() == A.NSControlStateValueOn,
                notify_cooldown_seconds=current.notify_cooldown_seconds,
                enabled_agents=enabled_agents,
                custom_agents=custom_specs,
            )
            self.storage.save_agent_preferences(next_prefs)
            self.agent_preferences = next_prefs
            if hasattr(self, "agent_monitor") and self.agent_monitor is not None:
                self.agent_monitor.update_preferences(next_prefs)
            if (next_prefs.notify_on_complete or next_prefs.notify_on_approval) and next_prefs.enabled:
                self.notifier.request_authorization()
            self.render_agents(self.agent_snapshot)
        except ValueError as exc:
            self.show_form_message(str(exc))
            self.focus_settings_field("agent_custom", shake=True)
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.show_form_message("Agent 监控配置已保存", "ok")

    def install_claude_hook_action(self):
        settings_path, _ = self.resolve_claude_paths()
        command = default_hook_command("claude_code")
        preview = plan_claude_hook_install(settings_path, command)
        if not self.confirm_claude_write(preview):
            return
        try:
            backup = apply_claude_hook_install(settings_path, command)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        msg = "Claude Code Hook 已写入" + (f"（原文件已备份至 {backup.name}）" if backup else "")
        self.show_form_message(msg, "ok")

    def remove_claude_hook_action(self):
        settings_path, _ = self.resolve_claude_paths()
        try:
            backup = remove_claude_hook_install(settings_path)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        if backup is None:
            self.show_form_message("未发现本工具写入的 Claude Code Hook", "neutral")
        else:
            self.show_form_message(f"已移除 Claude Code Hook（备份：{backup.name}）", "ok")

    def copy_agent_hook_action(self):
        agent_mon = getattr(self, "agent_monitor", None)
        text = codex_hook_snippet() + "\n\n" + generic_hook_guide(getattr(agent_mon, "state_dir", None))
        pb = A.NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(text, A.NSPasteboardTypeString)
        self.show_form_message("已复制 Codex / 通用 Hook 接入命令到剪贴板", "ok")

    def _refresh_agent_hook_status(self):
        if not hasattr(self, "agent_hook_status_label"):
            return
        settings_path, _ = self.resolve_claude_paths()
        installed = inspect_claude_hooks(settings_path)
        self.agent_hook_status_label.setStringValue_(
            "Claude Code Hook：已接入（可实时识别思考 / 工具执行 / 等待确认 / 完成）"
            if installed else "Claude Code Hook：未接入（当前通过本机进程活跃度兜底检测）"
        )
        self.agent_hook_status_label.setTextColor_(T.tone("ok") if installed else SECONDARY)
        self.agent_install_hook_btn.setTitle_("重新写入 Hook…" if installed else "配置 Claude Code Hook…")
        self.agent_remove_hook_btn.setEnabled_(installed)

    def set_account_editable(self, editable):
        self.provider_popup.setEnabled_(editable)
        for key in ("ak", "sk", "region"):
            self.fields[key].setEnabled_(editable)
            self.settings.invalidateCursorRectsForView_(self.field_wells[key])
        self.update_settings_save_button()

    def update_account_query(self, state):
        if self._account_query is None:
            return
        result = account_query_result(state, self._account_query)
        if result is None:
            return
        self._account_query = None
        if not self.settings.isVisible():
            return
        self.set_account_editable(True)
        if result == "success":
            self.fields["sk"].setStringValue_("")
            self.settings_messages["account"] = ("连接成功", "ok")
            if self.storage.load_settings().alert.enabled:
                self.notifier.request_authorization()
            if self.settings_page == "account":
                self.close_settings()
                self.show_details()
            return
        message = "查询来源已切换，请再次查询。" if result == "superseded" else (
            f"已保存，查询失败。{state.error or '请稍后重试。'}")
        self.settings_messages["account"] = (message, "error")
        if self.settings_page == "account":
            self.render_settings_message()
            if state.error_category in ("authentication", "configuration"):
                self.focus_settings_field("ak")
            elif state.error_category == "no_active_plan":
                self.focus_settings_field("region")
            else:
                self.settings.makeFirstResponder_(self.save_button)

    def show_form_message(self, text, tone="error"):
        self.settings_messages[self.settings_page] = (text, tone)
        self.render_settings_message()

    def render_settings_message(self):
        text, tone = self.settings_messages.get(self.settings_page, ("", "neutral"))
        self.setting_error.setTextColor_(SECONDARY if tone == "neutral" else T.tone(tone))
        self.setting_error.setStringValue_(text)
        self.setting_error.setHidden_(not text)
        height = self.settings_message_height(self.setting_error) if text else 0
        self.setting_error.setFrameSize_(
            F.NSMakeSize(self.setting_error.frame().size.width, height))
        self.settings_header_height = (
            self.setting_error.frame().origin.y + height + 6 if text else SETTINGS_HEADER_HEIGHT)
        self.layout_settings()

    @staticmethod
    def settings_message_height(view):
        bounds = view.attributedStringValue().boundingRectWithSize_options_(
            F.NSMakeSize(view.frame().size.width, 100000),
            A.NSStringDrawingUsesLineFragmentOrigin | A.NSStringDrawingUsesFontLeading)
        return ceil(bounds.size.height) + 6

    # ------------------------------------------------------------------
    # Pay-as-you-go (metered) settings page
    # ------------------------------------------------------------------

    def _build_metered_page(
        self,
        selected_id: str | None = None,
        *,
        override_provider: str | None = None,
        creating_new: bool = False,
    ):
        for stale_key in [k for k in self.fields if k.startswith("m_")]:
            self.fields.pop(stale_key, None)
            self.field_wells.pop(stale_key, None)
        prefs = self.storage.load_metered_preferences()
        self._metered_prefs_draft = prefs
        accounts = list(prefs.accounts)

        if creating_new:
            current_acct = None
            self._metered_selected_id = None
            self._metered_creating_new = True
        else:
            self._metered_creating_new = False
            if selected_id and any(a.account_id == selected_id for a in accounts):
                self._metered_selected_id = selected_id
            elif getattr(self, "_metered_selected_id", None) and any(
                a.account_id == self._metered_selected_id for a in accounts
            ):
                pass
            else:
                self._metered_selected_id = accounts[0].account_id if accounts else None
            current_acct = next(
                (a for a in accounts if a.account_id == self._metered_selected_id),
                None,
            )

        provider = override_provider or (
            current_acct.provider if current_acct is not None else METERED_PROVIDERS[0].id
        )
        self._metered_form_provider = provider
        spec = get_metered_provider(provider)

        body, width, field_width = self.settings_document("metered")
        key_views = []

        # --- Card 1: 按量账号管理 ---
        card_start = group_title(body, "按量 API 账号", T.GUTTER, field_width)
        y = card_start + T.CARD_PAD
        if accounts:
            titles = [f"{a.label}（{get_metered_provider(a.provider).short_label}）" for a in accounts]
            sel_idx = (
                [a.account_id for a in accounts].index(current_acct.account_id)
                if current_acct is not None
                else 0
            )
            y, self.metered_account_popup = popup_kv_row(
                body, "已配置账号", y, field_width, titles, sel_idx, popup_width=190,
            )
            self.metered_account_popup.setTarget_(self.actions)
            self.metered_account_popup.setAction_("menuAction:")
            self.metered_account_popup.setIdentifier_("metered-account-popup")
            key_views.append(self.metered_account_popup)
            y += T.ROW_GAP
        else:
            self.metered_account_popup = None

        btn_new = button(body, "新增账号", T.PAGE_INSET, y, 88, self.actions, "metered-new-account", bezel="recessed", height=26)
        btn_test = button(body, "测试连接", T.PAGE_INSET + 96, y, 88, self.actions, "metered-test-account", bezel="recessed", height=26)
        btn_test.setEnabled_(not getattr(self, "_metered_test_inflight", False))
        self.metered_test_btn = btn_test
        btn_del = button(body, "删除账号", T.PAGE_INSET + 192, y, 88, self.actions, "metered-delete-account", bezel="recessed", height=26)
        btn_del.setEnabled_(current_acct is not None)
        y += 32

        prov_ids = [s.id for s in METERED_PROVIDERS]
        prov_idx = prov_ids.index(provider)
        y, self.metered_provider_popup = popup_kv_row(
            body, "服务商", y, field_width, [s.label for s in METERED_PROVIDERS], prov_idx, popup_width=210,
        )
        self.metered_provider_popup.setTarget_(self.actions)
        self.metered_provider_popup.setAction_("menuAction:")
        self.metered_provider_popup.setIdentifier_("metered-provider-popup")
        key_views.append(self.metered_provider_popup)
        y += T.ROW_GAP

        acct_id_val = current_acct.account_id if current_acct else f"{provider.split('_')[0]}-main"
        acct_label_val = current_acct.label if current_acct else spec.short_label
        acct_curr_val = current_acct.currency if current_acct else spec.default_currency
        acct_base_val = current_acct.base_url if current_acct else spec.default_upstream_url
        acct_enabled_val = current_acct.enabled if current_acct else True
        acct_reuse_val = current_acct.reuse_plan_credentials if current_acct else spec.supports_reuse_plan_credentials
        acct_inject_val = current_acct.proxy_inject_key if current_acct else False

        self.metered_enabled_btn, y = checkbox(body, "启用此按量账号监控", acct_enabled_val, y, field_width)
        y += 4

        y, self.fields["m_id"], self.field_wells["m_id"] = form_row(
            body, "账号标识（仅小写字母/数字/-/_）", acct_id_val, False, y, field_width)
        if current_acct is not None:
            self.fields["m_id"].setEnabled_(False)
        key_views.append(self.fields["m_id"])
        y += T.ROW_GAP

        y, self.fields["m_label"], self.field_wells["m_label"] = form_row(
            body, "显示名称", acct_label_val, False, y, field_width)
        key_views.append(self.fields["m_label"])
        y += T.ROW_GAP

        self.metered_reuse_btn = None
        if spec.supports_reuse_plan_credentials:
            self.metered_reuse_btn, y = checkbox(
                body, "复用同服务商套餐监控的 AK/SK（免重复输入）", acct_reuse_val, y, field_width)
            self.metered_reuse_btn.setTarget_(self.actions)
            self.metered_reuse_btn.setAction_("menuAction:")
            self.metered_reuse_btn.setIdentifier_("metered-reuse-toggle")
            y += 4

        if spec.auth_kind == "ak_sk":
            existing_ak = ""
            if current_acct is not None:
                try:
                    existing_ak = self.storage.load_metered_secret(current_acct.account_id, "access_key_id") or ""
                except QueryError:
                    existing_ak = ""
            y, self.fields["m_ak"], self.field_wells["m_ak"] = form_row(
                body, "AccessKey ID", existing_ak, False, y, field_width)
            key_views.append(self.fields["m_ak"])
            y += T.ROW_GAP
            y, self.fields["m_sk"], self.field_wells["m_sk"] = form_row(
                body, "Secret AccessKey（留空保持已有值）", "", True, y, field_width)
            key_views.append(self.fields["m_sk"])
            y += T.ROW_GAP
            self.metered_reuse_toggled()
        else:
            has_key = False
            if current_acct is not None:
                try:
                    has_key = bool(self.storage.load_metered_secret(current_acct.account_id, "api_key"))
                except QueryError:
                    has_key = False
            key_title = "API Key（已保存，留空保持不变）" if has_key else f"API Key（{spec.key_hint}）"
            y, self.fields["m_api_key"], self.field_wells["m_api_key"] = form_row(
                body, key_title, "", True, y, field_width)
            key_views.append(self.fields["m_api_key"])
            y += T.ROW_GAP

        y, self.fields["m_base_url"], self.field_wells["m_base_url"] = form_row(
            body, "上游 HTTPS Base URL", acct_base_val, False, y, field_width)
        key_views.append(self.fields["m_base_url"])
        y += T.ROW_GAP

        y, self.fields["m_currency"], self.field_wells["m_currency"] = form_row(
            body, "结算币种（如 CNY / USD）", acct_curr_val, False, y, field_width)
        key_views.append(self.fields["m_currency"])
        y += T.ROW_GAP

        # Budget & Spike thresholds
        y, self.fields["m_daily_budget"], self.field_wells["m_daily_budget"] = kv_numeric_row(
            body, "日预算上限（留空不限制）",
            decimal_to_str(current_acct.daily_budget) or "" if current_acct else "",
            y, field_width, unit=acct_curr_val)
        y += T.ROW_GAP
        y, self.fields["m_monthly_budget"], self.field_wells["m_monthly_budget"] = kv_numeric_row(
            body, "月预算上限（留空不限制）",
            decimal_to_str(current_acct.monthly_budget) or "" if current_acct else "",
            y, field_width, unit=acct_curr_val)
        y += T.ROW_GAP
        y, self.fields["m_balance_thresh"], self.field_wells["m_balance_thresh"] = kv_numeric_row(
            body, "低余额预警阈值",
            decimal_to_str(current_acct.balance_alert_threshold) or "" if current_acct else "",
            y, field_width, unit=acct_curr_val)
        y += T.ROW_GAP
        y, self.fields["m_spike_thresh"], self.field_wells["m_spike_thresh"] = kv_numeric_row(
            body, "10 分钟消费突增阈值",
            decimal_to_str(current_acct.spike_10m_threshold) or "" if current_acct else "",
            y, field_width, unit=acct_curr_val)
        y += T.ROW_GAP

        self.metered_inject_key_btn, y = checkbox(
            body, "通过本地代理自动注入该账号 API Key", acct_inject_val, y, field_width)
        y += 4

        proxy_url = f"http://127.0.0.1:{prefs.proxy.port}/p/{acct_id_val}/v1"
        copy_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET, y, 168, 26))
        copy_btn.setBezelStyle_(A.NSBezelStyleRounded)
        copy_btn.setFont_(T.sized_font(12, "medium"))
        copy_btn.configure("复制本地代理地址", proxy_url)
        body.addSubview_(copy_btn)
        self.metered_copy_proxy_btn = copy_btn
        y += 30

        y = end_group(body, card_start, y, width)

        # --- Card 2: 本地计量代理 & 被动日志采集 ---
        p_start = group_title(body, "实时计量通道（默认全关，仅本机）", y, field_width)
        y = p_start + T.CARD_PAD
        self.metered_proxy_enabled_btn, y = checkbox(
            body, "开启本地回环计量代理（127.0.0.1，零正文落盘）",
            prefs.proxy.enabled, y, field_width)
        y += 4
        y, self.fields["m_proxy_port"], self.field_wells["m_proxy_port"] = kv_numeric_row(
            body, "代理监听端口（1024–65535）", str(prefs.proxy.port), y, field_width)
        y += T.ROW_GAP
        self.metered_stream_usage_btn, y = checkbox(
            body, "流式请求自动附带 include_usage", prefs.proxy.inject_stream_usage, y, field_width)
        y += 4
        proxy_token = None
        if hasattr(self, "metered_monitor") and self.metered_monitor is not None:
            try:
                proxy_token = self.metered_monitor.get_proxy_token()
            except Exception:
                proxy_token = None
        tok_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET, y, 168, 26))
        tok_btn.setBezelStyle_(A.NSBezelStyleRounded)
        tok_btn.setFont_(T.sized_font(12, "medium"))
        tok_btn.configure("复制本地代理令牌", proxy_token or "")
        tok_btn.setEnabled_(bool(proxy_token))
        body.addSubview_(tok_btn)
        self.metered_copy_token_btn = tok_btn
        tok_hint = "启用 Key 注入时，客户端需携带此本地令牌" if proxy_token else "本地代理令牌暂不可用"
        stretch_label(body, tok_hint, y + 4, field_width - 180, role="caption", color=SECONDARY)
        body.subviews()[-1].setFrameOrigin_(F.NSMakePoint(T.PAGE_INSET + 178, y + 4))
        y += 30
        y += T.ROW_GAP
        self.metered_log_enabled_btn, y = checkbox(
            body, "开启免代理本机 Agent 日志被动计量", prefs.log_reader.enabled, y, field_width,
            subtitle="只读增量解析本机 Claude Code / Codex 会话 JSONL Token 用量")
        y += 4
        self.metered_log_claude_btn, y = checkbox(body, "解析 Claude Code 日志", prefs.log_reader.claude_enabled, y, field_width)
        self.metered_log_codex_btn, y = checkbox(body, "解析 Codex 日志", prefs.log_reader.codex_enabled, y, field_width)
        y = end_group(body, p_start, y + 4, width)

        # --- Card 3: 告警、参考汇率与自定义单价 ---
        f_start = group_title(body, "多币种参考汇率与自定义单价", y, field_width)
        y = f_start + T.CARD_PAD
        self.metered_alert_enabled_btn, y = checkbox(body, "启用按量余额 / 预算 / 突增系统通知", prefs.alert_enabled, y, field_width)
        y += 4
        self.metered_fx_enabled_btn, y = checkbox(
            body, "开启参考汇率汇总折算（结果带 ≈ 前缀）", prefs.fx.enabled, y, field_width)
        y += 4
        usd_rate = prefs.fx.rate_map().get("USD", parse_decimal("7.25"))
        y, self.fields["m_fx_usd"], self.field_wells["m_fx_usd"] = kv_numeric_row(
            body, "1 USD 折算 CNY 参考汇率", decimal_to_str(usd_rate) or "7.25", y, field_width, unit="CNY")
        y += T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP

        y, self.fields["m_price_prefix"], self.field_wells["m_price_prefix"] = form_row(
            body, "补充/覆盖模型单价 · 模型前缀（如 deepseek-chat）", "", False, y, field_width)
        y += T.ROW_GAP
        y, self.fields["m_price_in"], self.field_wells["m_price_in"] = kv_numeric_row(
            body, "输入单价（每百万 Token）", "", y, field_width, unit=acct_curr_val)
        y += T.ROW_GAP
        y, self.fields["m_price_out"], self.field_wells["m_price_out"] = kv_numeric_row(
            body, "输出单价（每百万 Token）", "", y, field_width, unit=acct_curr_val)
        y += T.ROW_GAP
        add_price_btn = button(
            body, "保存单价覆盖", T.PAGE_INSET, y, 118, self.actions, "metered-add-price", bezel="recessed", height=26)
        overrides = self.storage.load_pricing_overrides()
        stretch_label(body, f"已保存自定义单价：{len(overrides)} 条", y + 4, field_width - 130,
                      role="caption", color=SECONDARY)
        # align status label to the right of add_price_btn
        body.subviews()[-1].setFrameOrigin_(F.NSMakePoint(T.PAGE_INSET + 128, y + 4))
        y += 32
        y = end_group(body, f_start, y, width)

        body.setFrameSize_(F.NSMakeSize(width, y))
        self.settings_key_order["metered"] = [v for v in key_views if v is not None]

    def _handle_metered_popup_rebuild(self, reason: str):
        if reason == "metered-select" and getattr(self, "metered_account_popup", None) is not None:
            prefs = self.storage.load_metered_preferences()
            idx = self.metered_account_popup.indexOfSelectedItem()
            if 0 <= idx < len(prefs.accounts):
                self._build_metered_page(selected_id=prefs.accounts[idx].account_id)
                self.show_settings_page("metered")
        elif reason == "metered-provider" and getattr(self, "metered_provider_popup", None) is not None:
            idx = self.metered_provider_popup.indexOfSelectedItem()
            if 0 <= idx < len(METERED_PROVIDERS):
                provider = METERED_PROVIDERS[idx].id
                self._build_metered_page(
                    selected_id=getattr(self, "_metered_selected_id", None),
                    override_provider=provider,
                    creating_new=bool(getattr(self, "_metered_creating_new", False)),
                )
                self.show_settings_page("metered")

    def metered_reuse_toggled(self):
        if getattr(self, "metered_reuse_btn", None) is None:
            return
        reuse = self.metered_reuse_btn.state() == A.NSControlStateValueOn
        for key in ("m_ak", "m_sk"):
            if key in self.fields:
                self.fields[key].setEnabled_(not reuse)

    def metered_new_account_action(self):
        self._build_metered_page(creating_new=True)
        self.show_settings_page("metered")
        self.focus_settings_field("m_id")

    def _confirm_delete_metered_account(self, account_id: str) -> bool:
        if getattr(self, "_confirm_override", None) is not None:
            return bool(self._confirm_override)
        box = A.NSAlert.alloc().init()
        box.setMessageText_(f"删除按量账号「{account_id}」？")
        box.setInformativeText_("将删除该账号保存的凭据、官方账单缓存和本地事件记录。")
        box.addButtonWithTitle_("删除")
        box.addButtonWithTitle_("取消")
        box.setAlertStyle_(A.NSAlertStyleWarning)
        return box.runModal() == A.NSAlertFirstButtonReturn

    def metered_delete_account_action(self):
        sel_id = getattr(self, "_metered_selected_id", None)
        if not sel_id:
            return
        if not self._confirm_delete_metered_account(sel_id):
            return
        prefs = self.storage.load_metered_preferences()
        remaining = tuple(a for a in prefs.accounts if a.account_id != sel_id)
        if len(remaining) == len(prefs.accounts):
            return
        next_prefs = MeteredPreferences(
            accounts=remaining,
            proxy=prefs.proxy,
            log_reader=prefs.log_reader,
            fx=prefs.fx,
            alert_enabled=prefs.alert_enabled,
        )
        self.storage.save_metered_preferences(next_prefs)
        self.storage.delete_metered_secrets(sel_id)
        self.storage.delete_metered_account_data(sel_id)
        if hasattr(self, "metered_monitor"):
            self.metered_monitor.update_preferences(next_prefs)
        self._build_metered_page()
        self.show_settings_page("metered")
        self.show_form_message("已删除按量账号", "ok")

    def _collect_metered_account_from_form(self) -> tuple[MeteredAccountConfig, str | None, Credentials | None]:
        provider = getattr(self, "_metered_form_provider", METERED_PROVIDERS[0].id)
        spec = get_metered_provider(provider)
        acct_id = str(self.fields["m_id"].stringValue()).strip()
        label_txt = str(self.fields["m_label"].stringValue()).strip()
        base_url = str(self.fields["m_base_url"].stringValue()).strip()
        if base_url:
            try:
                base_url = validate_upstream_url(base_url)
            except QueryError as exc:
                raise FieldValidationError("m_base_url", exc.message) from exc
        elif provider == "openai_compatible":
            raise FieldValidationError("m_base_url", "通用兼容模式必须填写 https:// 上游 Base URL")

        currency = str(self.fields["m_currency"].stringValue()).strip().upper() or spec.default_currency

        def _opt_money(key: str):
            raw = str(self.fields[key].stringValue()).strip()
            if not raw:
                return None
            try:
                return optional_decimal(raw, field_name=key)
            except ValueError as exc:
                raise FieldValidationError(key, "请输入合法的非负金额数字") from exc

        daily_b = _opt_money("m_daily_budget")
        monthly_b = _opt_money("m_monthly_budget")
        bal_t = _opt_money("m_balance_thresh")
        spike_t = _opt_money("m_spike_thresh")

        reuse = (
            self.metered_reuse_btn.state() == A.NSControlStateValueOn
            if getattr(self, "metered_reuse_btn", None) is not None
            else False
        )
        try:
            acct = MeteredAccountConfig(
                account_id=acct_id,
                provider=provider,
                label=label_txt,
                enabled=self.metered_enabled_btn.state() == A.NSControlStateValueOn,
                base_url=base_url,
                reuse_plan_credentials=reuse,
                currency=currency,
                daily_budget=daily_b,
                monthly_budget=monthly_b,
                balance_alert_threshold=bal_t,
                spike_10m_threshold=spike_t,
                proxy_inject_key=self.metered_inject_key_btn.state() == A.NSControlStateValueOn,
            )
        except QueryError as exc:
            target = "m_id" if "ID" in exc.message else "m_label"
            raise FieldValidationError(target, exc.message) from exc

        api_key: str | None = None
        creds: Credentials | None = None
        if spec.auth_kind == "ak_sk" and not reuse:
            ak = str(self.fields["m_ak"].stringValue()).strip()
            sk = str(self.fields["m_sk"].stringValue()).strip()
            if not sk and not getattr(self, "_metered_creating_new", False):
                sk = self.storage.load_metered_secret(acct.account_id, "secret_access_key") or ""
            if ak or sk:
                try:
                    creds = Credentials(ak, sk)
                except QueryError as exc:
                    raise FieldValidationError("m_ak" if not ak else "m_sk", exc.message) from exc
        elif spec.auth_kind != "ak_sk":
            raw_key = str(self.fields["m_api_key"].stringValue()).strip()
            if raw_key:
                api_key = raw_key
            elif not getattr(self, "_metered_creating_new", False):
                api_key = self.storage.load_metered_secret(acct.account_id, "api_key")
        return acct, api_key, creds

    def metered_test_account_action(self):
        try:
            acct, api_key, creds = self._collect_metered_account_from_form()
        except FieldValidationError as exc:
            self.show_form_message(exc.message, "error")
            self.focus_settings_field(exc.field, shake=True)
            return
        except QueryError as exc:
            self.show_form_message(exc.message, "error")
            return

        self._metered_test_seq = getattr(self, "_metered_test_seq", 0) + 1
        seq = self._metered_test_seq
        self._metered_test_inflight = True
        if getattr(self, "metered_test_btn", None) is not None:
            self.metered_test_btn.setEnabled_(False)
        self.show_form_message("正在测试连接…", "neutral")

        def worker():
            try:
                msg = self.metered_monitor.test_account(acct, api_key=api_key, credentials=creds)
                self._metered_test_events.put((seq, True, msg))
            except QueryError as exc:
                self._metered_test_events.put((seq, False, exc.message))
            except Exception as exc:
                logging.getLogger(__name__).exception("Unexpected error testing metered account")
                self._metered_test_events.put((seq, False, str(exc) or "连接测试失败"))

        threading.Thread(target=worker, name="metered-test-account", daemon=True).start()

    def drain_metered_test(self):
        events = getattr(self, "_metered_test_events", None)
        if events is None:
            return
        latest = None
        while True:
            try:
                latest = events.get_nowait()
            except queue.Empty:
                break
        if latest is None:
            return
        seq, ok, message = latest
        if seq != getattr(self, "_metered_test_seq", 0):
            return
        self._metered_test_inflight = False
        if getattr(self, "metered_test_btn", None) is not None:
            self.metered_test_btn.setEnabled_(True)
        if (
            self.settings is not None
            and self.settings.isVisible()
            and getattr(self, "settings_page", None) == "metered"
        ):
            self.show_form_message(message, "ok" if ok else "error")

    def metered_add_price_action(self):
        prefix = str(self.fields["m_price_prefix"].stringValue()).strip().lower()
        in_raw = str(self.fields["m_price_in"].stringValue()).strip()
        out_raw = str(self.fields["m_price_out"].stringValue()).strip()
        if not prefix:
            self.show_form_message("请填写模型前缀", "error")
            self.focus_settings_field("m_price_prefix", shake=True)
            return
        try:
            in_p = parse_decimal(in_raw, field_name="input")
            out_p = parse_decimal(out_raw, field_name="output")
            if in_p < 0 or out_p < 0:
                raise ValueError("negative price")
        except ValueError:
            self.show_form_message("请输入非负的输入/输出单价", "error")
            self.focus_settings_field("m_price_in", shake=True)
            return
        provider = getattr(self, "_metered_form_provider", "*")
        curr = str(self.fields["m_currency"].stringValue()).strip().upper() or "CNY"
        rule = ModelPriceRule(
            rule_id=f"custom.{provider}.{prefix}",
            provider=provider,
            model_prefix=prefix,
            currency=curr,
            input_per_m=in_p,
            output_per_m=out_p,
        )
        existing = [r for r in self.storage.load_pricing_overrides() if r.rule_id != rule.rule_id]
        existing.append(rule)
        self.storage.save_pricing_overrides(tuple(existing))
        self.metered_monitor.update_preferences(
            self.storage.load_metered_preferences(),
            pricing_overrides=tuple(existing),
        )
        self._build_metered_page(selected_id=getattr(self, "_metered_selected_id", None))
        self.show_settings_page("metered")
        self.show_form_message(f"已保存 {prefix} 单价覆盖", "ok")

    def save_metered_settings(self):
        try:
            port_raw = str(self.fields["m_proxy_port"].stringValue()).strip()
            if not port_raw.isdigit():
                raise FieldValidationError("m_proxy_port", "代理端口必须是 1024–65535 整数")
            try:
                proxy_cfg = MeteredProxyConfig(
                    enabled=self.metered_proxy_enabled_btn.state() == A.NSControlStateValueOn,
                    port=int(port_raw),
                    inject_stream_usage=self.metered_stream_usage_btn.state() == A.NSControlStateValueOn,
                )
            except QueryError as exc:
                raise FieldValidationError("m_proxy_port", exc.message) from exc
            log_cfg = MeteredLogReaderConfig(
                enabled=self.metered_log_enabled_btn.state() == A.NSControlStateValueOn,
                claude_enabled=self.metered_log_claude_btn.state() == A.NSControlStateValueOn,
                codex_enabled=self.metered_log_codex_btn.state() == A.NSControlStateValueOn,
            )
            prefs = self.storage.load_metered_preferences()
            usd_raw = str(self.fields["m_fx_usd"].stringValue()).strip() or "7.25"
            try:
                usd_rate = parse_decimal(usd_raw, field_name="fx_usd")
                preserved_rates = [(c, r) for c, r in prefs.fx.rates if c != "USD"]
                fx_cfg = FxConversionConfig(
                    enabled=self.metered_fx_enabled_btn.state() == A.NSControlStateValueOn,
                    target_currency=prefs.fx.target_currency,
                    rates=tuple([("USD", usd_rate), *preserved_rates]),
                )
            except (ValueError, QueryError) as exc:
                raise FieldValidationError("m_fx_usd", "参考汇率必须是大于 0 的数字") from exc

            accounts = list(prefs.accounts)

            # Save account edits when an account exists, user is creating one, or entered credentials
            has_entered_secret = any(
                k in self.fields and bool(str(self.fields[k].stringValue()).strip())
                for k in ("m_api_key", "m_ak", "m_sk")
            )
            reuse_checked = (
                self.metered_reuse_btn is not None
                and self.metered_reuse_btn.state() == A.NSControlStateValueOn
            )
            should_save_acct = (
                bool(accounts)
                or bool(getattr(self, "_metered_creating_new", False))
                or has_entered_secret
                or reuse_checked
            )
            saved_id = getattr(self, "_metered_selected_id", None)
            if should_save_acct:
                acct, api_key, creds = self._collect_metered_account_from_form()
                if getattr(self, "_metered_creating_new", False):
                    if any(a.account_id == acct.account_id for a in accounts):
                        raise FieldValidationError("m_id", f"账号标识 {acct.account_id} 已存在")
                    accounts.append(acct)
                else:
                    accounts = [acct if a.account_id == acct.account_id else a for a in accounts]
                    if not any(a.account_id == acct.account_id for a in accounts):
                        accounts.append(acct)
                if api_key:
                    self.storage.save_metered_secret(acct.account_id, "api_key", api_key)
                if creds is not None:
                    self.storage.save_metered_secret(acct.account_id, "access_key_id", creds.access_key_id)
                    self.storage.save_metered_secret(acct.account_id, "secret_access_key", creds.secret_access_key)
                saved_id = acct.account_id

            next_prefs = MeteredPreferences(
                accounts=tuple(accounts),
                proxy=proxy_cfg,
                log_reader=log_cfg,
                fx=fx_cfg,
                alert_enabled=self.metered_alert_enabled_btn.state() == A.NSControlStateValueOn,
            )
            self.storage.save_metered_preferences(next_prefs)
            self.metered_monitor.update_preferences(next_prefs)
            if next_prefs.alert_enabled:
                self.notifier.request_authorization()
            self._build_metered_page(selected_id=saved_id)
            self.show_settings_page("metered")
            self.show_form_message("按量配置已保存", "ok")
        except FieldValidationError as exc:
            self.show_form_message(exc.message, "error")
            self.focus_settings_field(exc.field, shake=True)
        except QueryError as exc:
            self.show_form_message(exc.message, "error")
