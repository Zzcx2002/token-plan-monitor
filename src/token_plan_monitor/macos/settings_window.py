"""Settings window construction, account & preferences pages, and validation for macOS."""
from __future__ import annotations

from dataclasses import replace
from math import ceil

import AppKit as A
import Foundation as F

from ..appearance import QUOTA_STYLES, QUOTA_STYLE_LABEL, QUOTA_STYLE_LABELS
from ..models import QueryError
from ..providers import PROVIDERS, get_provider
from ..settings_rules import account_query_result, validate_preferences
from . import theme as T
from .layout import FieldValidationError, validate_configuration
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
    _stretch,
    button,
    card_surface,
    checkbox,
    disclosure_image,
    end_group,
    form_row,
    group_title,
    popup_row,
    rect,
    stretch_label,
    text_label,
    window_scaffold,
)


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
        for key in ("sk", "api_key"):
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
        y += T.GUTTER
        self.alert_enabled_button = checkbox(body, "启用系统通知", enabled, y, field_width)
        y += 22 + T.ROW_GAP
        y, self.fields["alert_threshold"], self.field_wells["alert_threshold"] = form_row(
            body, "低额度阈值（1–99）", threshold, False, y, field_width, unit="%")
        y += T.ROW_GAP
        self.alert_reset_button = checkbox(body, "窗口重置时提醒", reset, y, field_width)
        y += 22 + T.ROW_GAP
        y += stretch_label(body, "任一周期低于阈值时提醒一次，额度恢复或周期重置后可再次提醒。",
                           y, field_width, role="detail", color=SECONDARY) + T.LABEL_GAP
        text, color = self._alert_status_copy()
        self.alert_status_label = _stretch(text_label(
            body, text, T.PAGE_INSET, y, field_width, 12, color=color))
        self.alert_status_label.setAccessibilityLabel_("系统通知状态")
        y += self.alert_status_label.frame().size.height + T.ROW_GAP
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
        self.settings.setTitle_("设置 · " + TITLE)
        self.settings_pages = {}
        self.settings_key_order = {}
        self.settings_messages = {}
        self.account_drafts = {}
        self.claude_regions = {}
        self.claude_advanced_expanded = False
        self.fields, self.field_wells = {}, {}

        tabs = KeyboardSegments.alloc().initWithFrame_(rect(T.PAGE_INSET, 12, 306, 32))
        tabs.setSegmentCount_(len(SETTINGS_PAGES))
        for index, title in enumerate(("账号", "偏好", "Claude Code")):
            tabs.setLabel_forSegment_(title, index)
            tabs.setWidth_forSegment_(96, index)
        tabs.setAccessibilityLabel_("设置页面")
        tabs.setTarget_(self.actions)
        tabs.setAction_("menuAction:")
        tabs.setIdentifier_("settings-page")
        header.addSubview_(tabs)
        self.settings_tabs = tabs
        self.setting_error = _stretch(text_label(
            header, "", T.PAGE_INSET, 51, width - 2 * T.PAGE_INSET, role="detail"))
        self.cancel_button = button(footer, "取消", 0, 0, 86, self.actions, "cancel", key="\x1b")
        self.save_button = button(footer, "保存并查询", 0, 0, 112, self.actions, "save")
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
        self._build_preferences_page(current)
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

    def settings_provider_popup(self, body, width, provider, title, command, y):
        index = [spec.id for spec in PROVIDERS].index(provider)
        y, popup = popup_row(body, title, y, width, [spec.label for spec in PROVIDERS], index)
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
            body, field_width, provider, "监控服务商", "provider", card_start + T.GUTTER)
        y += T.ROW_GAP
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
                           y, field_width, role="detail", color=SECONDARY)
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
            body, card_start, width - 2 * T.CARD_INSET, y - card_start + T.GUTTER))
        body.setFrameSize_(F.NSMakeSize(width, y + T.GUTTER + T.GROUP_GAP))
        self.settings_key_order["account"] = [
            self.provider_popup, *(self.fields[key] for key in ("ak", "sk", "region")), self.help_button]

    def _build_preferences_page(self, current):
        body, width, field_width = self.settings_document("preferences")
        y = group_title(body, "外观", T.GUTTER, field_width)
        start = y
        y, self.quota_style_popup = popup_row(
            body, QUOTA_STYLE_LABEL, y + T.GUTTER, field_width, list(QUOTA_STYLE_LABELS.values()),
            QUOTA_STYLES.index(self.quota_style))
        y = end_group(body, start, y + T.ROW_GAP, width)
        y = group_title(body, "自动刷新", y, field_width)
        start = y
        y, self.fields["interval"], self.field_wells["interval"] = form_row(
            body, "刷新间隔（5–1440）", str(current.refresh_minutes),
            False, y + T.GUTTER, field_width, unit="分钟")
        y = end_group(body, start, y + T.ROW_GAP, width)
        alerts = current.alert
        y = self._build_alert_group(body, y, field_width, width,
                                    alerts.enabled, str(alerts.threshold_percent), alerts.notify_on_reset)
        body.setFrameSize_(F.NSMakeSize(width, y))
        self.settings_key_order["preferences"] = [
            self.quota_style_popup, self.fields["interval"], self.alert_enabled_button,
            self.fields["alert_threshold"], self.alert_reset_button]

    def show_settings_page(self, page):
        self.settings.makeFirstResponder_(self.settings_tabs)
        self.settings_page = page
        self.settings_tabs.setSelectedSegment_(SETTINGS_PAGES.index(page))
        self.settings_body = self.settings_pages[page]
        self.settings_scroll.setDocumentView_(self.settings_body)
        self.cancel_button.setTitle_("关闭" if page == "claude" else "取消")
        self.update_settings_save_button()
        self.render_settings_message()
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
        self.save_button.setBezelColor_(T.ACCENT if claude else None)
        self.save_button.setEnabled_(not pending)

    def reveal_setting(self, view):
        frame = view.convertRect_toView_(view.bounds(), self.settings_body)
        self.settings_body.scrollRectToVisible_(F.NSInsetRect(frame, 0, -T.ROW_GAP))

    def focus_settings_field(self, key):
        if (self.settings_page == "claude" and not self.claude_advanced_expanded
                and key in ("auto_model", "subagent_model")):
            self.claude_advanced_expanded = True
            self._layout_claude_advanced()
            self.update_settings_key_order()
        self.reveal_setting(self.field_wells[key])
        self.settings.makeFirstResponder_(self.fields[key])
        self.refresh_field_focus()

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

    def save_settings(self):
        if self.settings_page == "preferences":
            self.save_monitor_preferences()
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
            self.focus_settings_field(exc.field)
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
            if quota_style != self.quota_style:
                appearance = replace(self.storage.load_appearance(), quota_style=quota_style)
                self.storage.save_appearance(appearance)
                self._set_quota_style(quota_style)
        except FieldValidationError as exc:
            self.show_form_message(exc.message)
            self.focus_settings_field(exc.field)
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.show_form_message("偏好已保存", "ok")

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
