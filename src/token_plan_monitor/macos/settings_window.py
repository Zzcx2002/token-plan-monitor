"""Settings window construction, account & preferences pages, and validation for macOS."""
from __future__ import annotations

from dataclasses import replace
from math import ceil

import AppKit as A
import Foundation as F
import Quartz

from ..core.appearance import QUOTA_STYLES, THEME_MODES
from ..core.models import QueryError, is_keyless_auth_mode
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
from .settings_cache import clear_settings_cred_cache, init_settings_cred_cache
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
        if self._ui.settings is not None and self._ui.settings.isVisible():
            if page:
                self.show_settings_page(page)
            self._ui.activate(self._ui.settings)
            self.update_settings_key_order()
            return
        init_settings_cred_cache(self._ui)
        current = self._ui.storage.load_settings()
        if self._ui.settings is None:
            self._ui.settings = self._ui.window("设置 · " + TITLE, 500, 490, persist_key="settings")
            F.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
                self._ui.actions, "focusChanged:", A.NSWindowDidUpdateNotification, self._ui.settings,
            )
        self._ui._settings_dirty = None
        self._ui._account_query = None
        self._ui._account_query_id = None
        self._ui._plan_selected_id = None
        self._ui._plan_creating_new = False
        self._ui._saved_theme_mode = self._ui.theme_mode
        self._ui._last_focus_state = None
        self.build_settings(current, page or "account")
        self._ui.activate(self._ui.settings)
        # AppKit installs its default key loop when a rebuilt window is shown.
        self.update_settings_key_order()
        if self._ui.settings_page == "account":
            target_f = "sk" if ("sk" in self._ui.fields and self._ui.existing) else ("ak" if "ak" in self._ui.fields else ("sk" if "sk" in self._ui.fields else None))
            if target_f is not None:
                getattr(self._ui, "focus_settings_field", self.focus_settings_field)(target_f)

    def close_settings(self):
        self._ui.dismiss_onboarding()
        invalidate_plan_test(self._ui)
        if hasattr(self._ui, "invalidate_metered_test"):
            self._ui.invalidate_metered_test()
        saved_theme = getattr(self._ui, "_saved_theme_mode", None)
        if saved_theme is not None and saved_theme != self._ui.theme_mode:
            self._ui.apply_appearance_theme(saved_theme)
        self._ui._account_query = self._ui._account_query_id = None
        self._ui.account_drafts.clear()
        if hasattr(self._ui, "claude_ctrl"):
            self._ui.claude_ctrl.clear_settings_key_drafts()
        for key in ("sk", "api_key", "codex_api_key", "m_sk", "m_api_key"):
            if key in self._ui.fields:
                self._ui.fields[key].setStringValue_("")
        clear_settings_cred_cache(self._ui)
        self._ui.settings.orderOut_(None)

    def provider_changed(self, page="account"):
        """Record the popup selection; the rebuild happens on the next tick.

        Never tear down the view hierarchy from inside the popup's own action
        dispatch: the control is still tracking the mouse when it fires.
        """
        if page in ("account", "account-select"):
            invalidate_plan_test(self._ui)
        elif page in ("metered-select", "metered-provider") and hasattr(self._ui, "invalidate_metered_test"):
            self._ui.invalidate_metered_test()
        self._ui._settings_dirty = page

    def flush_settings_rebuild(self):
        if not self._ui._settings_dirty:
            return
        # The confirm alert spins a nested modal loop, so the 0.1s tick keeps
        # firing while apply_claude_config still holds references to self.fields.
        # Rebuilding now would detach those views mid-write; keep the flag raised.
        if self._ui._applying_claude or getattr(self._ui, "_applying_codex", False):
            return
        page = self._ui._settings_dirty
        self._ui._settings_dirty = None
        if self._ui.settings is None or not self._ui.settings.isVisible():
            return
        if page in ("metered-select", "metered-provider"):
            self._ui._handle_metered_popup_rebuild(page)
            return
        if page == "account-select" and getattr(self._ui, "plan_account_popup", None) is not None:
            current = self._ui.storage.load_settings()
            acct_ids = getattr(self._ui, "_plan_account_ids", None)
            if acct_ids is None:
                acct_ids = [a.account_id for a in current.effective_accounts()]
            idx = self._ui.plan_account_popup.indexOfSelectedItem()
            if 0 <= idx < len(acct_ids):
                picked_id = acct_ids[idx]
                if picked_id is None:
                    return
                if (
                    picked_id == getattr(self._ui, "_plan_selected_id", None)
                    and not getattr(self._ui, "_plan_creating_new", False)
                ):
                    return
                invalidate_plan_test(self._ui)
                self._ui.account_drafts.clear()
                self._ui.settings_messages.pop("account", None)
                self._build_account_page(None, current, selected_id=picked_id)
                if self._ui.settings_page == "account":
                    self.show_settings_page("account")
            return
        if page in ("codex", "hookup-target"):
            fn = self._ui.codex_ctrl.handle_codex_provider_change if page == "codex" else self._ui.codex_ctrl.handle_hookup_target_change
            fn()
            return
        providers = PROVIDERS if page == "account" else CLAUDE_PROVIDERS
        popup = self._ui.provider_popup if page == "account" else self._ui.claude_provider_popup
        index = popup.indexOfSelectedItem()
        if not 0 <= index < len(providers):
            return
        provider = providers[index].id
        if page == "account" and provider != self._ui.settings_provider and self._ui._account_query is None:
            invalidate_plan_test(self._ui)
            label_draft = str(self._ui.fields["plan_label"].stringValue()) if "plan_label" in self._ui.fields else None
            enabled_btn = getattr(self._ui, "plan_enabled_btn", None)
            enabled_draft = (enabled_btn.state() == A.NSControlStateValueOn) if enabled_btn is not None else None
            prev_mode = get_provider(self._ui.settings_provider).auth_mode
            if (
                not is_keyless_auth_mode(prev_mode)
                and "sk" in self._ui.fields
                and "region" in self._ui.fields
                and (prev_mode == "api_key" or "ak" in self._ui.fields)
            ):
                self._ui.account_drafts[self._ui.settings_provider] = (
                    *(
                        str(self._ui.fields[key].stringValue()) if key in self._ui.fields else ""
                        for key in ("ak", "sk", "region")
                    ),
                    label_draft or "",
                )
            self._ui.settings_messages.pop(page, None)
            self._build_account_page(
                provider,
                self._ui.storage.load_settings(),
                selected_id=getattr(self._ui, "_plan_selected_id", None),
                override_provider=provider,
                creating_new=bool(getattr(self._ui, "_plan_creating_new", False)),
                label_override=label_draft,
                enabled_override=enabled_draft,
            )
        elif page == "claude" and provider != self._ui.claude_provider:
            self._ui.stash_claude_draft(self._ui.claude_provider)
            self._ui.claude_regions[self._ui.claude_provider] = str(self._ui.fields["claude_region"].stringValue())
            self._ui.settings_messages.pop(page, None)
            self._ui._build_claude_page(provider, self._ui.storage.load_settings())
        else:
            return
        if page == self._ui.settings_page:
            self.show_settings_page(page)

    def _alert_status_copy(self):
        status = self._ui.notifier.authorization_status()
        if status == "authorized":
            return "系统通知已授权。", SECONDARY
        if getattr(self._ui.notifier, "legacy_dead", False):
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
        if (self._ui.settings is None or not self._ui.settings.isVisible()
                or not hasattr(self._ui, "alert_status_label")):
            return
        text, color = self._alert_status_copy()
        self._ui.alert_status_label.setStringValue_(text)
        self._ui.alert_status_label.setTextColor_(color)
        lbl_w = max(1.0, self._ui.alert_status_label.frame().size.width)
        bounds = self._ui.alert_status_label.attributedStringValue().boundingRectWithSize_options_(
            F.NSMakeSize(lbl_w, 100000),
            A.NSStringDrawingUsesLineFragmentOrigin | A.NSStringDrawingUsesFontLeading,
        )
        lbl_h = max(18.0, bounds.size.height + 6.0)
        self._ui.alert_status_label.setFrameSize_(F.NSMakeSize(lbl_w, lbl_h))
        if hasattr(self._ui, "alert_status_box"):
            box_w = self._ui.alert_status_box.frame().size.width
            self._ui.alert_status_box.setFrameSize_(F.NSMakeSize(box_w, max(28.0, lbl_h + 10.0)))

    def build_settings(self, current, page):
        # The explicit order spans the scrolling form and the pinned footer.
        self._ui.settings.setAutorecalculatesKeyViewLoop_(False)
        width = max(SETTINGS_WIDTH, round(self._ui.settings.contentView().bounds().size.width))
        root, header, scroll, footer = window_scaffold(
            self._ui.settings, width, SETTINGS_HEADER_HEIGHT, SETTINGS_FOOTER_HEIGHT)
        self._ui.settings_root, self._ui.settings_header = root, header
        self._ui.settings_scroll, self._ui.settings_footer = scroll, footer
        self._ui.settings_header_height = SETTINGS_HEADER_HEIGHT
        self._ui.settings_header_seam = _stretch(T.surface(
            header, 0, SETTINGS_HEADER_HEIGHT - T.SEAM_HEIGHT, width, T.SEAM_HEIGHT, fill="seam"))
        self._ui.settings.setTitle_("设置 · " + TITLE)
        self._ui.settings_pages = {}
        self._ui.theme_segments = self._ui.alert_status_label = None
        self._ui.settings_key_order = {}
        self._ui.settings_messages = {}
        self._ui.account_drafts = {}
        self._ui.claude_regions = {}
        self._ui.codex_regions = {}
        self._ui.hookup_target = "claude"
        self._ui.codex_provider = ""
        self._ui.claude_advanced_expanded = False
        self._ui.fields, self._ui.field_wells = {}, {}

        tabs = KeyboardSegments.alloc().initWithFrame_(rect(round((width - 414) / 2), 10, 414, 32))
        tabs.setAutoresizingMask_(A.NSViewMinXMargin | A.NSViewMaxXMargin)
        tabs.setSegmentCount_(len(SETTINGS_PAGES))
        for index, (title, seg_w) in enumerate((("套餐", 68), ("按量", 68), ("偏好", 68), ("Agent", 86), ("Agent接入", 112))):
            tabs.setLabel_forSegment_(title, index)
            tabs.setWidth_forSegment_(seg_w, index)
        tabs.setAccessibilityLabel_("设置页面")
        tabs.setTarget_(self._ui.actions)
        tabs.setAction_("menuAction:")
        tabs.setIdentifier_("settings-page")
        header.addSubview_(tabs)
        self._ui.settings_tabs = tabs
        self._ui.setting_error = _stretch(text_label(
            header, "", T.PAGE_INSET, 50, width - 2 * T.PAGE_INSET, role="detail"))
        self._ui.cancel_button = button(footer, "取消", 0, 0, 86, self._ui.actions, "cancel", key="\x1b")
        self._ui.save_button = button(footer, "保存并查询", 0, 0, 112, self._ui.actions, "save", accent=True)
        feedback_width = width - 2 * T.PAGE_INSET
        self._ui.claude_feedback_scroll = A.NSScrollView.alloc().initWithFrame_(
            rect(T.PAGE_INSET, 0, feedback_width, 0))
        self._ui.claude_feedback_scroll.setDrawsBackground_(False)
        self._ui.claude_feedback_scroll.setHasVerticalScroller_(True)
        self._ui.claude_feedback_scroll.setAutohidesScrollers_(True)
        self._ui.claude_feedback_scroll.setHidden_(True)
        footer.addSubview_(self._ui.claude_feedback_scroll)
        feedback_body = FlippedView.alloc().initWithFrame_(rect(0, 0, feedback_width, 0))
        self._ui.claude_feedback_scroll.setDocumentView_(feedback_body)
        self._ui.claude_feedback = text_label(feedback_body, "", 0, 0, feedback_width, role="detail")
        self._ui.claude_feedback.setSelectable_(True)
        self._ui._settings_current = current
        self._ui.settings.setContentMinSize_(F.NSMakeSize(SETTINGS_WIDTH, SETTINGS_MIN_HEIGHT))
        self.show_settings_page(page)
        desired = self._ui.settings_body.frame().size.height + self._ui.settings_header_height + SETTINGS_FOOTER_HEIGHT
        self._ui.settings.setContentSize_(F.NSMakeSize(
            width, min(SETTINGS_MAX_HEIGHT, max(SETTINGS_MIN_HEIGHT, desired))))
        self.layout_settings()

    def settings_document(self, page):
        self.clear_field_errors(page=page)
        width = self._ui.settings_root.bounds().size.width
        body = FlippedView.alloc().initWithFrame_(rect(0, 0, width, 1))
        body.setAutoresizingMask_(A.NSViewWidthSizable)
        self._ui.settings_pages[page] = body
        return body, width, width - 2 * T.PAGE_INSET

    def settings_provider_popup(self, body, width, provider, title, command, y, *, inline=False, providers=PROVIDERS):
        index = [spec.id for spec in providers].index(provider)
        builder = popup_kv_row if inline else popup_row
        y, popup = builder(body, title, y, width, [spec.label for spec in providers], index, icon_ids=[spec.brand_icon for spec in providers])
        popup.setTarget_(self._ui.actions)
        popup.setAction_("menuAction:")
        popup.setIdentifier_(command)
        return y, popup

    def _build_account_page(self, *args, **kwargs):
        build_account_page(self._ui, *args, **kwargs)

    def plan_new_account_action(self):
        invalidate_plan_test(self._ui)
        self._ui.account_drafts.clear()
        self._ui.settings_messages.pop("account", None)
        self._build_account_page(None, self._ui.storage.load_settings(), creating_new=True)
        self.show_settings_page("account")
        if "plan_label" in self._ui.fields:
            getattr(self._ui, "focus_settings_field", self.focus_settings_field)("plan_label")

    def _confirm_delete_plan_account(self, title: str) -> bool:
        override = getattr(self._ui, "_confirm_override", None)
        if override is not None:
            return bool(override([title])) if callable(override) else bool(override)
        box = A.NSAlert.alloc().init()
        box.setMessageText_(f"删除套餐账号「{title}」？")
        box.setInformativeText_("将移除该账号的套餐监控配置与保存的凭据。")
        box.addButtonWithTitle_("删除")
        box.addButtonWithTitle_("取消")
        box.setAlertStyle_(A.NSAlertStyleWarning)
        return box.runModal() == A.NSAlertFirstButtonReturn

    def plan_delete_account_action(self):
        delete_plan_account_action(self._ui)

    def plan_test_account_action(self):
        test_plan_account_action(self._ui)

    def drain_plan_test(self):
        drain_plan_test_events(self._ui)

    def _build_preferences_page(self, current):
        build_preferences_page(self._ui, current)

    def sync_quota_style_cards(self):
        idx = self._ui.quota_style_popup.indexOfSelectedItem()
        selected_key = QUOTA_STYLES[idx] if 0 <= idx < len(QUOTA_STYLES) else self._ui.quota_style
        for key, card in getattr(self._ui, "quota_style_cards", {}).items():
            selected = key == selected_key
            card.fill = "info-tint" if selected else "well-inset"
            card.border_role = "accent" if selected else "hairline"
            card.border_width = 1.5 if selected else 1.0
            card.setNeedsDisplay_(True)

    def select_quota_style_card(self, key):
        if key not in QUOTA_STYLES:
            return
        self._ui.quota_style_popup.selectItemAtIndex_(QUOTA_STYLES.index(key))
        self.sync_quota_style_cards()
        card = getattr(self._ui, "quota_style_cards", {}).get(key)
        if card is not None and card.window() is not None:
            M.animate_scale_release(M.ensure_layer(card), from_scale=0.985,
                                    duration=M.DUR_PRESS, key="motion.style-card")

    def preview_appearance_theme(self):
        segs = getattr(self._ui, "theme_segments", None)
        if segs is None:
            return
        idx = segs.selectedSegment()
        if 0 <= idx < len(THEME_MODES):
            self._ui.apply_appearance_theme(THEME_MODES[idx])

    def _ensure_settings_page(self, page):
        if page in self._ui.settings_pages:
            return
        current = getattr(self._ui, "_settings_current", None) or self._ui.storage.load_settings()
        if page == "account":
            self._build_account_page(None, current)
        elif page == "metered":
            self._ui._build_metered_page()
        elif page == "preferences":
            self._build_preferences_page(current)
        elif page == "agents":
            self._ui._build_agents_page()
        elif page == "claude":
            cp = current.provider
            cp = cp if get_provider(cp).supports_claude_hookup else CLAUDE_PROVIDERS[0].id
            self._ui._build_claude_page(cp, current)

    def show_settings_page(self, page):
        old_page = getattr(self._ui, "settings_page", None)
        was_visible = self._ui.settings is not None and self._ui.settings.isVisible()
        self._ui.settings.makeFirstResponder_(self._ui.settings_tabs)
        self._ui.settings_page = page
        self._ui.settings_tabs.setSelectedSegment_(SETTINGS_PAGES.index(page))
        self._ensure_settings_page(page)
        self._ui.settings_body = self._ui.settings_pages[page]
        self._ui.settings_scroll.setDocumentView_(self._ui.settings_body)
        if (was_visible and old_page in SETTINGS_PAGES and page in SETTINGS_PAGES
                and old_page != page):
            direction = 1 if SETTINGS_PAGES.index(page) > SETTINGS_PAGES.index(old_page) else -1
            M.animate_entrance(M.ensure_layer(self._ui.settings_body), dx=direction * 8.0,
                               fade=True, duration=M.DUR_STANDARD, key="motion.settings-page")
        self._ui.cancel_button.setTitle_("关闭" if page == "claude" else "取消")
        self.update_settings_save_button()
        self.render_settings_message()
        if hasattr(self._ui, "settings_root") and self._ui.settings is not None:
            size = self._ui.settings_root.bounds().size
            desired = (self._ui.settings_body.frame().size.height
                       + self._ui.settings_header_height + SETTINGS_FOOTER_HEIGHT)
            target_h = min(SETTINGS_MAX_HEIGHT, max(SETTINGS_MIN_HEIGHT, desired))
            screen = self._ui.settings.screen() or A.NSScreen.mainScreen()
            vis = screen.visibleFrame() if screen is not None else None
            if vis is not None:
                chrome_h = max(0.0, float(self._ui.settings.frame().size.height - size.height))
                target_h = min(target_h, max(SETTINGS_MIN_HEIGHT, float(vis.size.height) - chrome_h))
            if (was_visible or self._ui.storage.load_window_size("settings") is None) and size.height < target_h:
                if was_visible and getattr(self._ui, "_live_ui", False) and not M.prefers_reduced_motion():
                    cur = self._ui.settings.frame()
                    nr = self._ui.settings.frameRectForContentRect_(rect(0, 0, size.width, target_h))
                    nr.origin.x = cur.origin.x
                    nr.origin.y = F.NSMaxY(cur) - nr.size.height
                    if vis is not None:
                        nr.origin.x = max(vis.origin.x, min(vis.origin.x + vis.size.width - nr.size.width, nr.origin.x))
                        nr.origin.y = max(vis.origin.y, min(vis.origin.y + vis.size.height - nr.size.height, nr.origin.y))
                    self._ui.settings.setFrame_display_animate_(nr, True, True)
                else:
                    self._ui.settings.setContentSize_(F.NSMakeSize(size.width, target_h))
                self.layout_settings()
        self.update_settings_key_order()
        self._ui._last_focus_state = None
        self.refresh_field_focus()
        if page == "claude":
            if getattr(self._ui, "hookup_target", "claude") == "claude":
                if hasattr(self._ui, "_refresh_claude_proxy_button"):
                    self._ui._refresh_claude_proxy_button()
                self._ui._maybe_auto_fetch(self._ui.claude_provider)
            elif getattr(self._ui, "hookup_target", "claude") == "codex":
                self._ui.codex_ctrl.maybe_auto_fetch_codex(getattr(self._ui, "codex_provider", ""))

    def update_settings_key_order(self):
        order = [self._ui.settings_tabs, *self._ui.settings_key_order[self._ui.settings_page]]
        if self._ui.settings_page == "claude" and getattr(self._ui, "hookup_target", "claude") == "claude":
            if self._ui.claude_advanced_expanded:
                order.extend((self._ui.auto_popup, self._ui.fields["auto_model"],
                              self._ui.subagent_popup, self._ui.fields["subagent_model"]))
            if self._ui.claude_feedback.stringValue():
                order.append(self._ui.claude_feedback)
        order.extend((self._ui.cancel_button, self._ui.save_button))
        for current, following in zip(order, order[1:] + order[:1]):
            current.setNextKeyView_(following)

    def update_settings_save_button(self):
        claude = self._ui.settings_page == "claude"
        codex_target = claude and getattr(self._ui, "hookup_target", "claude") == "codex"
        account = self._ui.settings_page == "account"
        pending = account and self._ui._account_query is not None
        title = {
            "claude": "写入 Codex 配置" if codex_target else "写入 Claude 配置",
            "account": "正在查询…" if pending else "保存并查询",
            "metered": "保存按量设置",
        }.get(self._ui.settings_page, "保存 Agent 配置" if self._ui.settings_page == "agents" else "保存偏好")
        self._ui.save_button.setTitle_(title)
        self._ui.save_button.setIdentifier_("apply-codex" if codex_target else ("apply-claude" if claude else "save"))
        self._ui.save_button.setAccessibilityLabel_(title)
        self._ui.save_button.setKeyEquivalent_("" if claude else "\r")
        self._ui.save_button.setEnabled_(not pending)

    def reveal_setting(self, view):
        frame = view.convertRect_toView_(view.bounds(), self._ui.settings_body)
        self._ui.settings_body.scrollRectToVisible_(F.NSInsetRect(frame, 0, -T.ROW_GAP))

    def clear_field_errors(self, key: str | None = None, *, page: str | None = None) -> None:
        """Clear inline validation border & caption for one field, one page, or all fields."""
        states = getattr(self._ui, "_field_error_states", None)
        if not states:
            return
        targets = (
            [key] if key is not None
            else [k for k, st in states.items() if page is None or st.get("page") == page]
        )
        for target_key in targets:
            st = states.pop(target_key, None)
            if not st:
                continue
            err_layer = st.get("layer")
            if err_layer is not None:
                try:
                    err_layer.removeFromSuperlayer()
                except Exception:
                    pass
            lbl = st.get("label")
            if lbl is not None:
                try:
                    lbl.removeFromSuperview()
                except Exception:
                    pass
            delta = st.get("delta", 0.0)
            if delta:
                for v in st.get("shifted", ()):
                    try:
                        f = v.frame()
                        v.setFrameOrigin_(F.NSMakePoint(f.origin.x, f.origin.y - delta))
                    except Exception:
                        pass
                for v in st.get("expanded", ()):
                    try:
                        f = v.frame()
                        v.setFrameSize_(F.NSMakeSize(f.size.width, max(1.0, f.size.height - delta)))
                    except Exception:
                        pass

    def show_field_error(self, key: str, message: str) -> None:
        """Highlight an invalid field well and render a persistent caption below it."""
        self.clear_field_errors()
        if not message or not key:
            return
        wells = getattr(self._ui, "field_wells", None) or {}
        well = wells.get(key)
        if well is None:
            return
        states = getattr(self._ui, "_field_error_states", None)
        if states is None:
            states = {}
            self._ui._field_error_states = states
        err_layer = None
        try:
            host_layer = M.ensure_layer(well)
            if host_layer is not None:
                err_layer = Quartz.CALayer.layer()
                radius = host_layer.cornerRadius() or T.RADIUS_FIELD
                err_layer.setCornerRadius_(radius)
                if hasattr(err_layer, "setCornerCurve_"):
                    err_layer.setCornerCurve_(T.CORNER_CURVE)
                err_layer.setBorderWidth_(1.5)
                err_c = T.tone("error")
                captured: list = []
                app = well.effectiveAppearance() if hasattr(well, "effectiveAppearance") else None
                if app is not None and hasattr(app, "performAsCurrentDrawingAppearance_"):
                    app.performAsCurrentDrawingAppearance_(lambda: captured.append(err_c.CGColor()))
                err_layer.setBorderColor_(captured[0] if captured else err_c.CGColor())
                err_layer.setFrame_(well.bounds())
                err_layer.setAutoresizingMask_(
                    Quartz.kCALayerWidthSizable | Quartz.kCALayerHeightSizable
                )
                host_layer.addSublayer_(err_layer)
        except Exception:
            err_layer = None
        parent = well.superview() if hasattr(well, "superview") else None
        lbl = None
        shifted: list = []
        expanded: list = []
        delta = 0.0
        if parent is not None and hasattr(well, "frame") and hasattr(parent, "subviews"):
            wf = well.frame()
            well_bottom = float(F.NSMaxY(wf))
            lbl = _stretch(text_label(
                parent, message, wf.origin.x, well_bottom + 2.0,
                max(60.0, wf.size.width), role="caption", color=T.tone("error"),
            ))
            lbl.setMaximumNumberOfLines_(2)
            lbl_h = max(14.0, float(self.settings_message_height(lbl)))
            lbl.setFrameSize_(F.NSMakeSize(max(60.0, wf.size.width), lbl_h))
            delta = lbl_h + 2.0
            for sib in list(parent.subviews()):
                if sib is lbl or sib is well:
                    continue
                sf = sib.frame()
                if float(sf.origin.y) >= well_bottom - 0.5:
                    sib.setFrameOrigin_(F.NSMakePoint(sf.origin.x, sf.origin.y + delta))
                    shifted.append(sib)
                elif float(sf.origin.y) <= float(wf.origin.y) + 0.5 and float(F.NSMaxY(sf)) >= well_bottom - 0.5:
                    sib.setFrameSize_(F.NSMakeSize(sf.size.width, sf.size.height + delta))
                    expanded.append(sib)
            pf = parent.frame()
            parent.setFrameSize_(F.NSMakeSize(pf.size.width, pf.size.height + delta))
            expanded.append(parent)
            body = getattr(self._ui, "settings_body", None)
            if body is not None and body is not parent:
                bf = body.frame()
                body.setFrameSize_(F.NSMakeSize(bf.size.width, bf.size.height + delta))
                expanded.append(body)
        states[key] = {
            "page": getattr(self._ui, "settings_page", None),
            "layer": err_layer,
            "label": lbl,
            "shifted": shifted,
            "expanded": expanded,
            "delta": delta,
        }

    def focus_settings_field(self, key, *, shake=False, error_message: str | None = None):
        if (self._ui.settings_page == "claude" and not self._ui.claude_advanced_expanded
                and key in ("auto_model", "subagent_model")):
            self._ui.claude_advanced_expanded = True
            self._ui._layout_claude_advanced()
            self.update_settings_key_order()
        if error_message:
            self.show_field_error(key, error_message)
        if key not in self._ui.field_wells or key not in self._ui.fields:
            return
        self.reveal_setting(self._ui.field_wells[key])
        self._ui.settings.makeFirstResponder_(self._ui.fields[key])
        self.refresh_field_focus()
        if shake and self._ui.settings is not None and self._ui.settings.isVisible():
            self._ui.field_wells[key].shake()

    def refresh_field_focus(self):
        """Light the focus ring on the active field editor when window is key."""
        wells = getattr(self._ui, "field_wells", None)
        if not wells or self._ui.settings is None:
            return
        is_key = bool(self._ui.settings.isKeyWindow())
        responder = self._ui.settings.firstResponder() if is_key else None
        focus_state = (id(responder) if responder is not None else None, is_key)
        if getattr(self._ui, "_last_focus_state", None) == focus_state:
            return
        self._ui._last_focus_state = focus_state
        lit = responder is not None
        for key, field in self._ui.fields.items():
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
        if not all(hasattr(self._ui, name) for name in (
                "settings_root", "settings_scroll", "settings_footer", "settings_body",
                "settings_header_height", "claude_feedback_scroll")):
            return
        size = self._ui.settings_root.bounds().size
        feedback_height = self._ui._layout_claude_feedback(size.width)
        footer_height = SETTINGS_FOOTER_HEIGHT + feedback_height
        footer_top = size.height - footer_height
        self._ui.settings_header.setFrame_(rect(0, 0, size.width, self._ui.settings_header_height))
        if hasattr(self._ui, "settings_header_seam"):
            self._ui.settings_header_seam.setFrame_(rect(
                0, self._ui.settings_header_height - T.SEAM_HEIGHT, size.width, T.SEAM_HEIGHT))
        self._ui.settings_footer.setFrame_(rect(0, footer_top, size.width, footer_height))
        action_width = 146 if self._ui.settings_page == "claude" else 112
        action_x = size.width - T.PAGE_INSET - action_width
        button_y = feedback_height + 12
        self._ui.save_button.setFrame_(rect(action_x, button_y, action_width, T.BUTTON_HEIGHT))
        self._ui.cancel_button.setFrame_(rect(action_x - T.GUTTER - 86, button_y, 86, T.BUTTON_HEIGHT))
        self._ui.settings_scroll.setFrame_(rect(
            0, self._ui.settings_header_height, size.width,
            max(0, footer_top - self._ui.settings_header_height)))
        clip_width = self._ui.settings_scroll.contentView().bounds().size.width
        self._ui.settings_body.setFrameSize_(F.NSMakeSize(
            max(1, clip_width), self._ui.settings_body.frame().size.height))
        if self._ui.settings_page == "account":
            self._layout_credential_help()
        elif self._ui.settings_page == "preferences" and getattr(self._ui, "quota_style_cards", None):
            field_width = max(1, clip_width - 2 * T.PAGE_INSET)
            card_gap = 10
            card_w = max(120, (field_width - card_gap) / 2)
            card_y = getattr(self._ui, "_quota_style_cards_y", 0)
            for idx, style_key in enumerate(("ring", "default")):
                card = self._ui.quota_style_cards.get(style_key)
                if card is not None:
                    card.setFrame_(rect(T.PAGE_INSET + idx * (card_w + card_gap), card_y, card_w, 56))

    def _layout_credential_help(self):
        bottom = F.NSMaxY(self._ui.help_button.frame())
        if self._ui.help_expanded:
            self._ui.help_text.setFrameSize_(F.NSMakeSize(
                self._ui.help_text.frame().size.width, self.settings_message_height(self._ui.help_text)))
            bottom = F.NSMaxY(self._ui.help_text.frame())
        bottom += T.GUTTER
        card = self._ui.credential_card.frame()
        self._ui.credential_card.setFrameSize_(F.NSMakeSize(card.size.width, bottom - card.origin.y))
        self._ui.settings_body.setFrameSize_(F.NSMakeSize(self._ui.settings_body.frame().size.width,
                                                     bottom + T.GROUP_GAP))

    def toggle_credential_help(self):
        self._ui.help_expanded = not self._ui.help_expanded
        self._ui.help_text.setHidden_(not self._ui.help_expanded)
        self._ui.help_button.setState_(A.NSControlStateValueOn if self._ui.help_expanded else A.NSControlStateValueOff)
        self._ui.help_button.setImage_(disclosure_image(self._ui.help_expanded))
        self._ui.help_button.setAccessibilityLabel_("收起凭据说明" if self._ui.help_expanded else "展开凭据说明")
        self._ui.help_button.setAccessibilityExpanded_(self._ui.help_expanded)
        self.layout_settings()
        if self._ui.help_expanded:
            self.reveal_setting(self._ui.help_text)
            if self._ui.settings is not None and self._ui.settings.isVisible():
                M.animate_entrance(M.ensure_layer(self._ui.help_text), dy=-6.0, fade=True,
                                   duration=M.DUR_STANDARD, key="motion.help-reveal")

    def save_settings(self):
        if self._ui.settings_page == "metered":
            self._ui.save_metered_settings()
            return
        if self._ui.settings_page == "preferences":
            self.save_monitor_preferences()
            return
        if self._ui.settings_page == "agents":
            self._ui.save_agent_preferences()
            return
        if self._ui.settings_page != "account" or self._ui._account_query is not None:
            return
        invalidate_plan_test(self._ui)
        self.clear_field_errors()
        try:
            save_plan_account_settings(self._ui)
        except FieldValidationError as exc:
            self.show_form_message(exc.message)
            self.show_field_error(exc.field, exc.message)
            getattr(self._ui, "focus_settings_field", self.focus_settings_field)(exc.field, shake=True)
        except QueryError as exc:
            self.show_form_message(exc.message)

    def save_monitor_preferences(self):
        self.clear_field_errors()
        try:
            interval, alerts = validate_preferences(
                str(self._ui.fields["interval"].stringValue()),
                self._ui.alert_enabled_button.state() == A.NSControlStateValueOn,
                str(self._ui.fields["alert_threshold"].stringValue()),
                self._ui.alert_reset_button.state() == A.NSControlStateValueOn)
            current = getattr(self._ui, "_settings_current", None) or self._ui.storage.load_settings()
            settings = replace(current, refresh_minutes=interval, alert=alerts)
            if settings != current:
                self._ui.monitor.update_preferences(settings)
                self._ui._settings_current = settings
                if settings.alert.enabled:
                    self._ui.notifier.request_authorization()
            from .settings_prefs_page import save_preferences_appearance
            save_preferences_appearance(self._ui)
        except FieldValidationError as exc:
            self.show_form_message(exc.message)
            self.show_field_error(exc.field, exc.message)
            getattr(self._ui, "focus_settings_field", self.focus_settings_field)(exc.field, shake=True)
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.show_form_message("偏好已保存", "ok")

    def set_account_editable(self, editable):
        self._ui.provider_popup.setEnabled_(editable)
        for attr in ("plan_account_popup", "plan_scope_popup", "plan_enabled_btn", "plan_new_btn"):
            ctrl = getattr(self._ui, attr, None)
            if ctrl is not None:
                ctrl.setEnabled_(editable)
        if getattr(self._ui, "plan_test_btn", None) is not None:
            self._ui.plan_test_btn.setEnabled_(editable and not getattr(self._ui, "_plan_test_inflight", False))
        if getattr(self._ui, "plan_delete_btn", None) is not None:
            self._ui.plan_delete_btn.setEnabled_(
                editable and not getattr(self._ui, "_plan_creating_new", False)
                and getattr(self._ui, "_plan_selected_id", None) is not None
            )
        for key in ("plan_label", "ak", "sk", "region"):
            if key in self._ui.fields:
                self._ui.fields[key].setEnabled_(editable)
                self._ui.settings.invalidateCursorRectsForView_(self._ui.field_wells[key])
        self.update_settings_save_button()

    def update_account_query(self, state):
        if self._ui._account_query is None:
            return
        query_acct_id = getattr(self._ui, "_account_query_id", None)
        target_state = state
        if query_acct_id and getattr(self._ui, "multi_state", None) is not None:
            matched = next(
                (item for item in self._ui.multi_state.items if item.account_id == query_acct_id),
                None,
            )
            if matched is not None:
                target_state = matched
        result = account_query_result(target_state, self._ui._account_query)
        if result is None:
            return
        self._ui._account_query = None
        self._ui._account_query_id = None
        if not self._ui.settings.isVisible():
            return
        self.set_account_editable(True)
        if result == "success":
            if "sk" in self._ui.fields:
                self._ui.fields["sk"].setStringValue_("")
            self._ui.settings_messages["account"] = ("连接成功", "ok")
            if self._ui.storage.load_settings().alert.enabled:
                self._ui.notifier.request_authorization()
            if self._ui.settings_page == "account":
                self.close_settings()
                self._ui.show_details()
            else:
                refresh_plan_account_popup(self._ui)
            return
        refresh_plan_account_popup(self._ui)
        message = "查询来源已切换，请再次查询。" if result == "superseded" else (
            f"已保存，查询失败。{target_state.error or '请稍后重试。'}")
        self._ui.settings_messages["account"] = (message, "error")
        if self._ui.settings_page == "account":
            self.render_settings_message()
            if target_state.error_category in ("authentication", "configuration"):
                target_field = "ak" if "ak" in self._ui.fields else ("sk" if "sk" in self._ui.fields else None)
                if target_field is not None:
                    getattr(self._ui, "focus_settings_field", self.focus_settings_field)(target_field)
            elif target_state.error_category == "no_active_plan" and "region" in self._ui.fields:
                getattr(self._ui, "focus_settings_field", self.focus_settings_field)("region")
            else:
                self._ui.settings.makeFirstResponder_(self._ui.save_button)

    def show_form_message(self, text, tone="error"):
        self._ui.settings_messages[self._ui.settings_page] = (text, tone)
        self.render_settings_message()

    def render_settings_message(self):
        text, tone = self._ui.settings_messages.get(self._ui.settings_page, ("", "neutral"))
        self._ui.setting_error.setTextColor_(SECONDARY if tone == "neutral" else T.tone(tone))
        self._ui.setting_error.setStringValue_(text)
        self._ui.setting_error.setHidden_(not text)
        height = self.settings_message_height(self._ui.setting_error) if text else 0
        self._ui.setting_error.setFrameSize_(
            F.NSMakeSize(self._ui.setting_error.frame().size.width, height))
        self._ui.settings_header_height = (
            self._ui.setting_error.frame().origin.y + height + 6 if text else SETTINGS_HEADER_HEIGHT)
        self.layout_settings()

    @staticmethod
    def settings_message_height(view):
        bounds = view.attributedStringValue().boundingRectWithSize_options_(
            F.NSMakeSize(view.frame().size.width, 100000),
            A.NSStringDrawingUsesLineFragmentOrigin | A.NSStringDrawingUsesFontLeading)
        return ceil(bounds.size.height) + 6
