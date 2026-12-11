"""Settings window construction, account & preferences pages, and validation for macOS."""
from __future__ import annotations

from dataclasses import replace
from math import ceil

import AppKit as A
import Foundation as F

from ..core.appearance import CARD_PLAN_MODES, QUOTA_STYLES, THEME_MODES
from ..core.models import QueryError
from ..core.settings_rules import account_query_result, validate_preferences
from ..providers import CLAUDE_PROVIDERS, PROVIDERS, get_provider
from . import motion as M
from . import theme as T
from .controller_base import UiController
from .layout import FieldValidationError
from .settings_account_page import (
    build_account_page,
    delete_plan_account_action,
    drain_plan_test_events,
    invalidate_plan_test,
    refresh_plan_account_popup,
    save_plan_account_settings,
    test_plan_account_action,
)
from .settings_prefs_page import build_preferences_page
from .widgets import (
    SECONDARY,
    SETTINGS_FOOTER_HEIGHT,
    SETTINGS_HEADER_HEIGHT,
    SETTINGS_MAX_HEIGHT,
    SETTINGS_MIN_HEIGHT,
    SETTINGS_PAGES,
    SETTINGS_WIDTH,
    TITLE,
    FlippedView,
    KeyboardSegments,
    _stretch,
    button,
    disclosure_image,
    popup_kv_row,
    popup_row,
    rect,
    text_label,
    window_scaffold,
)


class SettingsWindowController(UiController):
    def open_settings(self, page=None):
        if self.settings is not None and self.settings.isVisible():
            if page:
                self.show_settings_page(page)
            self.activate(self.settings)
            self.update_settings_key_order()
            return
        current = self.storage.load_settings()
        if self.settings is None:
            self.settings = self.window("设置 · " + TITLE, 500, 490, persist_key="settings")
            F.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
                self.actions, "focusChanged:", A.NSWindowDidUpdateNotification, self.settings,
            )
        self._settings_dirty = None
        self._account_query = None
        self._account_query_id = None
        self._plan_selected_id = None
        self._plan_creating_new = False
        self._saved_theme_mode = self.theme_mode
        self._last_focus_state = None
        self.build_settings(current, page or "account")
        self.activate(self.settings)
        # AppKit installs its default key loop when a rebuilt window is shown.
        self.update_settings_key_order()
        if self.settings_page == "account":
            if "sk" in self.fields:
                self.focus_settings_field("sk" if self.existing else "ak")

    def close_settings(self):
        self.dismiss_onboarding()
        invalidate_plan_test(self)
        if hasattr(self, "invalidate_metered_test"):
            self.invalidate_metered_test()
        saved_theme = getattr(self, "_saved_theme_mode", None)
        if saved_theme is not None and saved_theme != self.theme_mode:
            self.apply_appearance_theme(saved_theme)
        self._account_query = None
        self._account_query_id = None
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
        if page in ("account", "account-select"):
            invalidate_plan_test(self)
        elif page in ("metered-select", "metered-provider") and hasattr(self, "invalidate_metered_test"):
            self.invalidate_metered_test()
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
        if page == "account-select" and getattr(self, "plan_account_popup", None) is not None:
            current = self.storage.load_settings()
            acct_ids = getattr(self, "_plan_account_ids", None)
            if acct_ids is None:
                acct_ids = [a.account_id for a in current.effective_accounts()]
            idx = self.plan_account_popup.indexOfSelectedItem()
            if 0 <= idx < len(acct_ids):
                picked_id = acct_ids[idx]
                if picked_id is None:
                    return
                invalidate_plan_test(self)
                self.account_drafts.clear()
                self.settings_messages.pop("account", None)
                self._build_account_page(None, current, selected_id=picked_id)
                if self.settings_page == "account":
                    self.show_settings_page("account")
            return
        providers = PROVIDERS if page == "account" else CLAUDE_PROVIDERS
        popup = self.provider_popup if page == "account" else self.claude_provider_popup
        index = popup.indexOfSelectedItem()
        if not 0 <= index < len(providers):
            return
        provider = providers[index].id
        if page == "account" and provider != self.settings_provider and self._account_query is None:
            invalidate_plan_test(self)
            label_draft = str(self.fields["plan_label"].stringValue()) if "plan_label" in self.fields else None
            enabled_btn = getattr(self, "plan_enabled_btn", None)
            enabled_draft = (enabled_btn.state() == A.NSControlStateValueOn) if enabled_btn is not None else None
            if get_provider(self.settings_provider).auth_mode != "local_ls" and all(
                k in self.fields for k in ("ak", "sk", "region")
            ):
                self.account_drafts[self.settings_provider] = (
                    *(str(self.fields[key].stringValue()) for key in ("ak", "sk", "region")),
                    label_draft or "",
                )
            self.settings_messages.pop(page, None)
            self._build_account_page(
                provider,
                self.storage.load_settings(),
                selected_id=getattr(self, "_plan_selected_id", None),
                override_provider=provider,
                creating_new=bool(getattr(self, "_plan_creating_new", False)),
                label_override=label_draft,
                enabled_override=enabled_draft,
            )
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
        self._build_account_page(None, current)
        self._build_metered_page()
        self._build_preferences_page(current)
        self._build_agents_page()
        claude_provider = current.provider
        if not get_provider(claude_provider).supports_claude_hookup:
            claude_provider = CLAUDE_PROVIDERS[0].id
        self._build_claude_page(claude_provider, current)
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

    def settings_provider_popup(self, body, width, provider, title, command, y, *, inline=False, providers=PROVIDERS):
        index = [spec.id for spec in providers].index(provider)
        builder = popup_kv_row if inline else popup_row
        y, popup = builder(body, title, y, width, [spec.label for spec in providers], index)
        popup.setTarget_(self.actions)
        popup.setAction_("menuAction:")
        popup.setIdentifier_(command)
        return y, popup

    def _build_account_page(
        self,
        provider=None,
        current=None,
        *,
        selected_id=None,
        override_provider=None,
        creating_new=False,
        label_override=None,
        enabled_override=None,
    ):
        build_account_page(
            self,
            provider,
            current,
            selected_id=selected_id,
            override_provider=override_provider,
            creating_new=creating_new,
            label_override=label_override,
            enabled_override=enabled_override,
        )

    def plan_new_account_action(self):
        invalidate_plan_test(self)
        self.account_drafts.clear()
        self.settings_messages.pop("account", None)
        self._build_account_page(None, self.storage.load_settings(), creating_new=True)
        self.show_settings_page("account")
        if "plan_label" in self.fields:
            self.focus_settings_field("plan_label")

    def _confirm_delete_plan_account(self, title: str) -> bool:
        if getattr(self, "_confirm_override", None) is not None:
            return bool(self._confirm_override)
        box = A.NSAlert.alloc().init()
        box.setMessageText_(f"删除套餐账号「{title}」？")
        box.setInformativeText_("将移除该账号的套餐监控配置与保存的凭据。")
        box.addButtonWithTitle_("删除")
        box.addButtonWithTitle_("取消")
        box.setAlertStyle_(A.NSAlertStyleWarning)
        return box.runModal() == A.NSAlertFirstButtonReturn

    def plan_delete_account_action(self):
        delete_plan_account_action(self)

    def plan_test_account_action(self):
        test_plan_account_action(self)

    def drain_plan_test(self):
        drain_plan_test_events(self)

    def _build_preferences_page(self, current):
        build_preferences_page(self, current)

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

    def preview_appearance_theme(self):
        segs = getattr(self, "theme_segments", None)
        if segs is None:
            return
        idx = segs.selectedSegment()
        if 0 <= idx < len(THEME_MODES):
            self.apply_appearance_theme(THEME_MODES[idx])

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
            screen = self.settings.screen() or A.NSScreen.mainScreen()
            vis = screen.visibleFrame() if screen is not None else None
            if vis is not None:
                chrome_h = max(0.0, float(self.settings.frame().size.height - size.height))
                target_h = min(target_h, max(SETTINGS_MIN_HEIGHT, float(vis.size.height) - chrome_h))
            if (was_visible or self.storage.load_window_size("settings") is None) and size.height < target_h:
                if was_visible and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion():
                    cur = self.settings.frame()
                    nr = self.settings.frameRectForContentRect_(rect(0, 0, size.width, target_h))
                    nr.origin.x = cur.origin.x
                    nr.origin.y = F.NSMaxY(cur) - nr.size.height
                    if vis is not None:
                        nr.origin.x = max(vis.origin.x, min(vis.origin.x + vis.size.width - nr.size.width, nr.origin.x))
                        nr.origin.y = max(vis.origin.y, min(vis.origin.y + vis.size.height - nr.size.height, nr.origin.y))
                    self.settings.setFrame_display_animate_(nr, True, True)
                else:
                    self.settings.setContentSize_(F.NSMakeSize(size.width, target_h))
                self.layout_settings()
        self.update_settings_key_order()
        self._last_focus_state = None
        self.refresh_field_focus()
        if page == "claude":
            if hasattr(self, "_refresh_claude_proxy_button"):
                self._refresh_claude_proxy_button()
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
        """Light the focus ring on the active field editor when window is key."""
        wells = getattr(self, "field_wells", None)
        if not wells or self.settings is None:
            return
        is_key = bool(self.settings.isKeyWindow())
        responder = self.settings.firstResponder() if is_key else None
        focus_state = (id(responder) if responder is not None else None, is_key)
        if getattr(self, "_last_focus_state", None) == focus_state:
            return
        self._last_focus_state = focus_state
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
        invalidate_plan_test(self)
        try:
            save_plan_account_settings(self)
        except FieldValidationError as exc:
            self.show_form_message(exc.message)
            self.focus_settings_field(exc.field, shake=True)
        except QueryError as exc:
            self.show_form_message(exc.message)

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
            cpm_seg = getattr(self, "card_plan_mode_segments", None)
            cpm_idx = cpm_seg.selectedSegment() if cpm_seg is not None else -1
            cur_cpm = getattr(self, "card_plan_mode", "single")
            card_plan_mode = CARD_PLAN_MODES[cpm_idx] if 0 <= cpm_idx < len(CARD_PLAN_MODES) else cur_cpm
            saved_theme = getattr(self, "_saved_theme_mode", self.theme_mode)
            if quota_style != self.quota_style or theme_mode != saved_theme or card_plan_mode != cur_cpm:
                appearance = replace(
                    self.storage.load_appearance(),
                    theme=theme_mode,
                    quota_style=quota_style,
                    card_plan_mode=card_plan_mode,
                )
                self.storage.save_appearance(appearance)
                self._saved_theme_mode = theme_mode
                if theme_mode != self.theme_mode:
                    self.apply_appearance_theme(theme_mode)
                if quota_style != self.quota_style:
                    self._set_quota_style(quota_style)
                if card_plan_mode != cur_cpm:
                    self.set_card_plan_mode(card_plan_mode, persist=False)
        except FieldValidationError as exc:
            self.show_form_message(exc.message)
            self.focus_settings_field(exc.field, shake=True)
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.show_form_message("偏好已保存", "ok")

    def set_account_editable(self, editable):
        self.provider_popup.setEnabled_(editable)
        for attr in ("plan_account_popup", "plan_scope_popup", "plan_enabled_btn", "plan_new_btn"):
            ctrl = getattr(self, attr, None)
            if ctrl is not None:
                ctrl.setEnabled_(editable)
        if getattr(self, "plan_test_btn", None) is not None:
            self.plan_test_btn.setEnabled_(editable and not getattr(self, "_plan_test_inflight", False))
        if getattr(self, "plan_delete_btn", None) is not None:
            self.plan_delete_btn.setEnabled_(
                editable and not getattr(self, "_plan_creating_new", False)
                and getattr(self, "_plan_selected_id", None) is not None
            )
        for key in ("plan_label", "ak", "sk", "region"):
            if key in self.fields:
                self.fields[key].setEnabled_(editable)
                self.settings.invalidateCursorRectsForView_(self.field_wells[key])
        self.update_settings_save_button()

    def update_account_query(self, state):
        if self._account_query is None:
            return
        query_acct_id = getattr(self, "_account_query_id", None)
        target_state = state
        if query_acct_id and getattr(self, "multi_state", None) is not None:
            matched = next(
                (item for item in self.multi_state.items if item.account_id == query_acct_id),
                None,
            )
            if matched is not None:
                target_state = matched
        result = account_query_result(target_state, self._account_query)
        if result is None:
            return
        self._account_query = None
        self._account_query_id = None
        if not self.settings.isVisible():
            return
        self.set_account_editable(True)
        if result == "success":
            if "sk" in self.fields:
                self.fields["sk"].setStringValue_("")
            self.settings_messages["account"] = ("连接成功", "ok")
            if self.storage.load_settings().alert.enabled:
                self.notifier.request_authorization()
            if self.settings_page == "account":
                self.close_settings()
                self.show_details()
            else:
                refresh_plan_account_popup(self)
            return
        refresh_plan_account_popup(self)
        message = "查询来源已切换，请再次查询。" if result == "superseded" else (
            f"已保存，查询失败。{target_state.error or '请稍后重试。'}")
        self.settings_messages["account"] = (message, "error")
        if self.settings_page == "account":
            self.render_settings_message()
            if target_state.error_category in ("authentication", "configuration") and "ak" in self.fields:
                self.focus_settings_field("ak")
            elif target_state.error_category == "no_active_plan" and "region" in self.fields:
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
