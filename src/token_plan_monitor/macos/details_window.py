"""Details window construction, layout, and quota row rendering for macOS."""
from __future__ import annotations

from dataclasses import replace
from math import ceil

import AppKit as A
import Foundation as F

from ..core.appearance import (
    RING_DETAIL_FONTS,
    RING_DETAIL_MAX_HEIGHT,
    THEME_MODES,
    dynamic_ring_detail_max_height,
)
from ..core.brand_icons import provider_brand_icon
from ..core.models import QueryError
from ..core.plan_presentation import plan_display_title, resolved_plan_status
from ..core.presentation import display_remaining, format_datetime, quota_display
from ..core.provider_constants import is_keyless_auth_mode
from ..metered.presentation import metered_details_view_model
from ..providers import get_provider
from . import theme as T
from .brand_icons import BrandIconView
from .controller_base import UiController
from .details_metered import render_metered_details_document
from .details_plans import (
    plan_overview_header_meta,
    read_plan_switcher_selection,
    render_all_plans_document,
    render_plan_switcher,
)
from .details_quota import render_bar_row, render_ring_grid
from .layout import lowest_windows
from .metered_views import SegmentedPillView
from .widgets import (
    SECONDARY,
    TITLE,
    DetailsWindow,
    FocusButton,
    StatusPill,
    alert,
    button,
    card_surface,
    document_begin,
    document_end,
    label,
    rect,
    text_label,
    window_scaffold,
)

_THEME_SYMBOLS = {
    "light": ("sun.max", "浅", "浅色"),
    "dark": ("moon", "深", "深色"),
    "system": ("circle.lefthalf.filled", "自", "跟随系统"),
}


class _DetailsThemeTarget(F.NSObject):
    """Objective-C action target for the Details header theme popup menu."""

    def initWithController_(self, ctrl):
        self = self.init()
        if self is None:
            return None
        self._ctrl = ctrl
        return self

    def toggleTheme_(self, sender):
        if self._ctrl is not None:
            self._ctrl.show_theme_menu(sender)

    def selectTheme_(self, sender):
        if self._ctrl is not None and hasattr(sender, "representedObject"):
            mode = str(sender.representedObject())
            self._ctrl.set_appearance_theme(mode)


class DetailsWindowController(UiController):
    def show_details(self):
        first_open = self._ui.details is None
        use_ring = self._ui.quota_style == "ring"
        if first_open:
            screen_init = A.NSScreen.mainScreen()
            init_work_h = float(screen_init.visibleFrame().size.height) if screen_init is not None else 900.0
            height = dynamic_ring_detail_max_height(init_work_h) if use_ring else 520
            self._ui.details = self._ui.window(TITLE, 480, height, window_type=DetailsWindow, persist_key="details")
            self._ui.details.owner = getattr(self, "_ui", self)
        self.render_details(visible=True)
        if first_open and self._ui.storage.load_window_size("details") is None:
            root_size = self._ui.details_root.bounds().size
            desired = (self._ui.details_header.frame().size.height + self._ui.details_footer.frame().size.height
                       + self._ui.details_scroll.documentView().frame().size.height)
            screen = self._ui.details.screen() or A.NSScreen.mainScreen()
            work_h = float(screen.visibleFrame().size.height) if screen is not None else 900.0
            cap = max(RING_DETAIL_MAX_HEIGHT, dynamic_ring_detail_max_height(work_h)) if use_ring else 560
            floor = 360 if use_ring else 300
            height = min(cap, max(floor, ceil(desired)))
            if screen is not None:
                chrome_height = self._ui.details.frame().size.height - root_size.height
                height = min(height, screen.visibleFrame().size.height - chrome_height)
            self._ui.details.setContentSize_(F.NSMakeSize(root_size.width, height))
            self._ui.details.center()
        self._ui.activate(self._ui.details)

    def create_details_shell(self):
        self._ui.details.setAutorecalculatesKeyViewLoop_(False)
        root, header, scroll, footer = window_scaffold(self._ui.details, 480, 62, 54)
        self._ui.details_root = root
        self._ui.details_header = header
        self._ui.details_scroll = scroll
        self._ui.details_footer = footer
        self._ui.header_seam = T.surface(self._ui.details_header, 0, 61, 480, T.SEAM_HEIGHT, fill="seam")
        self._ui.header_seam.setAutoresizingMask_(A.NSViewWidthSizable)
        self._ui.header_title_icon = BrandIconView.alloc().initWithFrame_(rect(T.PAGE_INSET, 12, 18, 18))
        self._ui.header_title_icon.setHidden_(True)
        self._ui.details_header.addSubview_(self._ui.header_title_icon)
        self._ui.header_title = text_label(self._ui.details_header, "", T.PAGE_INSET, 11, 300,
                                       role="title")
        self._ui.header_status_pill = StatusPill.alloc().initWithFrame_(rect(360, 13, 96, 20))
        self._ui.details_header.addSubview_(self._ui.header_status_pill)
        self._ui.header_status = self._ui.header_status_pill._label
        self._ui.details_mode_pill = SegmentedPillView.alloc().initWithFrame_(rect(210, 12, 136, 22))
        self._ui.details_mode_pill.configure(
            ("订阅套餐", "按量 API"), 0,
            lambda idx: self._ui.set_view_mode("metered" if idx == 1 else "plan"),
        )
        self._ui.details_mode_pill.setHidden_(True)
        self._ui.details_header.addSubview_(self._ui.details_mode_pill)
        self._ui._details_theme_target = _DetailsThemeTarget.alloc().initWithController_(self)
        self._ui.details_theme_button = FocusButton.alloc().initWithFrame_(rect(176, 12, 26, 22))
        self._ui.details_theme_button.setBezelStyle_(A.NSBezelStyleRecessed)
        self._ui.details_theme_button.setTarget_(self._ui._details_theme_target)
        self._ui.details_theme_button.setAction_("toggleTheme:")
        self._ui.details_header.addSubview_(self._ui.details_theme_button)
        self._sync_details_theme_button()
        self._ui.header_updated = text_label(self._ui.details_header, "", T.PAGE_INSET, 38, 432,
                                         role="caption", color=SECONDARY, numeric=True)
        self._ui.header_reason_banner = T.surface(
            self._ui.details_header, T.PAGE_INSET, 58, 432, 26,
            fill="warning-tint", corner=6, behind=False)
        self._ui.header_reason_banner.setHidden_(True)
        self._ui.header_reason = text_label(self._ui.header_reason_banner, "", 10, 4, 412,
                                        role="detail")
        for view in (self._ui.header_title, self._ui.header_status, self._ui.header_updated, self._ui.header_reason):
            view.setMaximumNumberOfLines_(1)
            view.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._ui.details_history_button = button(self._ui.details_footer, "用量历史", T.PAGE_INSET, 11, 86,
                                             self._ui.actions, "history")
        self._ui.details_tokens_button = button(self._ui.details_footer, "Token 统计", T.PAGE_INSET + 92, 11, 96,
                                            self._ui.actions, "token-stats")
        self._ui.settings_button = button(self._ui.details_footer, "设置…", T.PAGE_INSET + 194, 11, 74,
                                      self._ui.actions, "settings")
        self._ui.primary_button = button(self._ui.details_footer, "立即刷新", 332, 11, 124,
                                     self._ui.actions, "refresh", key="\r", accent=True)
        self._ui.details_labels = (self._ui.header_title, self._ui.header_status, self._ui.header_updated)
        self._ui.details_buttons = (
            self._ui.details_history_button,
            self._ui.details_tokens_button,
            self._ui.settings_button,
            self._ui.primary_button,
        )
        self._ui.details_default_fonts = tuple(view.font() for view in (*self._ui.details_labels, *self._ui.details_buttons))
        self.layout_details()

    def layout_details(self):
        if not hasattr(self._ui, "details_root"):
            return
        size = self._ui.details_root.bounds().size
        has_reason = bool(self._ui.header_reason.stringValue())
        header_height = 62 + (32 if has_reason else 0)
        footer_height = 54
        self._ui.details_header.setFrame_(rect(0, 0, size.width, header_height))
        self._ui.header_seam.setFrame_(rect(0, header_height - T.SEAM_HEIGHT, size.width, T.SEAM_HEIGHT))
        self._ui.details_scroll.setFrame_(rect(0, header_height, size.width,
                                           max(0, size.height - header_height - footer_height)))
        self._ui.details_footer.setFrame_(rect(0, size.height - footer_height, size.width, footer_height))
        self._ui.primary_button.setFrameOrigin_(F.NSMakePoint(
            size.width - T.PAGE_INSET - self._ui.primary_button.frame().size.width, 11))
        pill_w = self._ui.header_status_pill.frame().size.width
        pill_h = self._ui.header_status_pill.frame().size.height
        pill_x = max(T.PAGE_INSET + 80, size.width - T.PAGE_INSET - pill_w)
        self._ui.header_status_pill.setFrame_(rect(pill_x, 13, pill_w, pill_h))
        right_edge = pill_x
        if hasattr(self._ui, "details_mode_pill") and not self._ui.details_mode_pill.isHidden():
            mode_w, mode_h = 136, 22
            mode_x = max(T.PAGE_INSET + 90, pill_x - T.GUTTER - mode_w)
            self._ui.details_mode_pill.setFrame_(rect(mode_x, 12, mode_w, mode_h))
            right_edge = mode_x
        if hasattr(self._ui, "details_theme_button"):
            btn_w, btn_h = 26, 22
            btn_x = max(T.PAGE_INSET + 64, right_edge - T.GUTTER - btn_w)
            self._ui.details_theme_button.setFrame_(rect(btn_x, 12, btn_w, btn_h))
            right_edge = btn_x
        title_icon = getattr(self._ui, "header_title_icon", None)
        title_x = T.PAGE_INSET
        if title_icon is not None and not title_icon.isHidden():
            title_icon.setFrame_(rect(T.PAGE_INSET, 12, 18, 18))
            title_x = T.PAGE_INSET + 24
        self._ui.header_title.setFrame_(rect(title_x, 10, max(1, right_edge - T.GUTTER - title_x),
                                         self._ui.header_title.frame().size.height))
        self._ui.header_updated.setFrame_(rect(T.PAGE_INSET, 37, max(1, size.width - 2 * T.PAGE_INSET),
                                           self._ui.header_updated.frame().size.height))
        self._ui.header_reason_banner.setHidden_(not has_reason)
        if has_reason:
            banner_w = max(1, size.width - 2 * T.PAGE_INSET)
            self._ui.header_reason_banner.setFrame_(rect(T.PAGE_INSET, 57, banner_w, 26))
            self._ui.header_reason.setFrame_(rect(10, 4, max(1, banner_w - 20),
                                              self._ui.header_reason.frame().size.height))

    def _sync_details_theme_button(self):
        ui = getattr(self, "_ui", self)
        btn = getattr(ui, "details_theme_button", None)
        if btn is None:
            return
        mode = getattr(ui, "theme_mode", "system")
        sym_name, fallback_title, label_text = _THEME_SYMBOLS.get(mode, _THEME_SYMBOLS["system"])
        img = None
        if hasattr(A.NSImage, "imageWithSystemSymbolName_accessibilityDescription_"):
            img = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(sym_name, label_text)
        if img is not None:
            btn.setImage_(img)
            btn.setTitle_("")
            btn.setImagePosition_(A.NSImageOnly)
        else:
            btn.setImage_(None)
            btn.setTitle_(fallback_title)
            btn.setFont_(T.sized_font(11, "medium"))
        btn.setToolTip_(f"切换外观：浅色、深色或跟随系统（当前：{label_text}）")

    def show_theme_menu(self, sender=None):
        ui = getattr(self, "_ui", self)
        current = getattr(ui, "theme_mode", "system")
        menu = A.NSMenu.alloc().initWithTitle_("外观")
        menu.setAutoenablesItems_(False)
        for mode, title in (("system", "跟随系统"), ("light", "浅色"), ("dark", "深色")):
            item = menu.addItemWithTitle_action_keyEquivalent_(title, "selectTheme:", "")
            item.setTarget_(getattr(ui, "_details_theme_target", None))
            item.setRepresentedObject_(mode)
            item.setState_(A.NSControlStateValueOn if current == mode else A.NSControlStateValueOff)
        anchor = sender or getattr(ui, "details_theme_button", None)
        if anchor is not None and hasattr(menu, "popUpMenuPositioningItem_atLocation_inView_"):
            menu.popUpMenuPositioningItem_atLocation_inView_(
                None, F.NSMakePoint(0.0, anchor.bounds().size.height + 4.0), anchor,
            )
        elif anchor is not None:
            event = A.NSApplication.sharedApplication().currentEvent()
            A.NSMenu.popUpContextMenu_withEvent_forView_(menu, event, anchor)

    def set_appearance_theme(self, mode: str):
        ui = getattr(self, "_ui", self)
        if mode not in THEME_MODES:
            return
        try:
            appearance = replace(ui.storage.load_appearance(), theme=mode)
            ui.storage.save_appearance(appearance)
        except QueryError as exc:
            alert(exc.message)
            return
        ui._saved_theme_mode = mode
        ui.apply_appearance_theme(mode)
        self._sync_details_theme_button()
        segs = getattr(ui, "theme_segments", None)
        if segs is not None and mode in THEME_MODES:
            segs.setSelectedSegment_(THEME_MODES.index(mode))

    def cycle_appearance_theme(self):
        ui = getattr(self, "_ui", self)
        current = getattr(ui, "theme_mode", "system")
        next_mode = THEME_MODES[(THEME_MODES.index(current) + 1) % len(THEME_MODES)] if current in THEME_MODES else "light"
        self.set_appearance_theme(next_mode)

    def render_details(self, *, visible=None):
        if not hasattr(self._ui, "details_root"):
            self.create_details_shell()
        self._sync_details_theme_button()
        is_visible = self._ui.details.isVisible() if visible is None else bool(visible)
        fonts = self._ui.details_default_fonts
        if self._ui.quota_style == "ring":
            sizes = RING_DETAIL_FONTS
            action_font = T.sized_font(sizes.action, "medium")
            fonts = (T.sized_font(sizes.title, "semibold"), T.sized_font(11, "semibold"),
                     T.metric_sized(sizes.caption, "regular"), action_font, action_font, action_font, action_font)
        else:
            fonts = (self._ui.details_default_fonts[0], T.sized_font(11, "semibold"),
                     self._ui.details_default_fonts[2], *self._ui.details_default_fonts[3:])
        for view, font in zip((*self._ui.details_labels, *self._ui.details_buttons), fonts):
            view.setFont_(font)
        has_metered = bool(getattr(self._ui, "metered_state", None) and self._ui.metered_state.accounts)
        is_metered = getattr(self._ui, "view_mode", "plan") == "metered"
        if hasattr(self._ui, "details_mode_pill"):
            self._ui.details_mode_pill.setHidden_(not (has_metered or is_metered))
            if has_metered or is_metered:
                self._ui.details_mode_pill.set_selected(1 if is_metered else 0, animate=False)

        if is_metered:
            if hasattr(self._ui, "header_title_icon"):
                self._ui.header_title_icon.set_brand(None, size=18.0)
            self._ui.details.setTitle_("API 按量监控")
            self._ui.header_title.setStringValue_("API 按量监控")
            self._ui.header_title.setToolTip_("API 按量监控")
            m_state = self._ui.metered_state
            if m_state.proxy_error:
                self._ui.header_status_pill.set_status("代理异常", "error")
            elif m_state.proxy_running:
                self._ui.header_status_pill.set_status("实时计量", "info")
            elif m_state.accounts:
                self._ui.header_status_pill.set_status("按量正常", "ok")
            else:
                self._ui.header_status_pill.set_status("未配置", "muted")
            updated_txt = f"更新于 {m_state.updated_at.astimezone().strftime('%m-%d %H:%M')}" if m_state.updated_at else "等待首次同步"
            self._ui.header_updated.setStringValue_(updated_txt)
            self._ui.header_updated.setToolTip_(None)
            self._ui.header_reason.setStringValue_(m_state.proxy_error or "")
            self._ui.header_reason_banner.fill = "error-tint"
            self._ui.header_reason_banner.setNeedsDisplay_(True)
            self._ui.header_reason.setTextColor_(T.tone("error") if m_state.proxy_error else SECONDARY)
            self.layout_details()
            self._ui.header_status_pill.set_pulsing(
                bool(m_state.proxy_running and not m_state.proxy_error and is_visible)
            )
            m_refreshing = bool(getattr(m_state, "is_refreshing", False))
            if not m_state.accounts:
                self._ui.primary_button.setTitle_("配置按量 API")
                self._ui.primary_button.setIdentifier_("open-metered-settings")
                self._ui.primary_button.setEnabled_(True)
            else:
                self._ui.primary_button.setTitle_("正在刷新…" if m_refreshing else "立即刷新")
                self._ui.primary_button.setIdentifier_("metered-refresh")
                self._ui.primary_button.setEnabled_(not m_refreshing)
            self.render_details_document(animate_rings=False, visible=is_visible)
            return

        self._ui.details.setTitle_(self._ui.app_title())
        multi = getattr(self._ui, "multi_state", None)
        if multi is not None and multi.has_multiple and multi.overview_mode == "all":
            if hasattr(self._ui, "header_title_icon"):
                self._ui.header_title_icon.set_brand(None, size=18.0)
            title, pill_text, pill_tone, updated_txt, refresh_ok = plan_overview_header_meta(
                multi, self._ui.state,
            )
            self._ui.header_title.setStringValue_(title)
            self._ui.header_title.setToolTip_(title)
            self._ui.header_status_pill.set_status(pill_text, pill_tone)
            self._ui.header_updated.setStringValue_(updated_txt)
            self._ui.header_updated.setToolTip_(None)
            self._ui.header_reason.setStringValue_("")
            self._ui.header_reason_banner.fill = "warning-tint"
            self._ui.header_reason_banner.setNeedsDisplay_(True)
            self._ui.header_reason.setTextColor_(SECONDARY)
            self._ui.header_reason.setToolTip_(None)
            self.layout_details()
            self._ui.header_status_pill.set_pulsing(pill_tone == "info" and is_visible)
            any_configured = any(item.status != "unconfigured" for item in multi.items)
            self._ui.primary_button.setTitle_(
                "正在刷新…" if multi.is_refreshing else ("立即刷新" if any_configured else "连接账号")
            )
            self._ui.primary_button.setIdentifier_(
                "refresh" if (multi.is_refreshing or any_configured) else "check-credentials"
            )
            self._ui.primary_button.setEnabled_(refresh_ok if (multi.is_refreshing or any_configured) else True)
            self.render_details_document(animate_rings=is_visible, visible=is_visible)
            return

        if hasattr(self._ui, "header_title_icon"):
            self._ui.header_title_icon.set_brand(provider_brand_icon(self._ui.state.provider), size=18.0)
        title = plan_display_title(self._ui.state)
        self._ui.header_title.setStringValue_(title)
        self._ui.header_title.setToolTip_(title)
        display = self._ui.display
        text, tone_role = resolved_plan_status(self._ui.state, display)
        self._ui.header_status_pill.set_status(text, tone_role)
        snapshot = self._ui.state.snapshot
        self._ui.header_updated.setStringValue_(display.updated)
        self._ui.header_updated.setToolTip_(format_datetime(snapshot.queried_at) if snapshot else None)
        reason = self._ui.state.error or ""
        self._ui.header_reason.setStringValue_(reason)
        banner_role = "error" if self._ui.state.status == "error" else "warning"
        self._ui.header_reason_banner.fill = f"{banner_role}-tint"
        self._ui.header_reason_banner.setNeedsDisplay_(True)
        self._ui.header_reason.setTextColor_(
            T.tone("error") if self._ui.state.status == "error"
            else T.tone("warning") if reason else SECONDARY)
        self._ui.header_reason.setToolTip_(reason or None)
        self.layout_details()
        self._ui.header_status_pill.set_pulsing(tone_role == "info" and is_visible)
        self._ui.primary_button.setTitle_(display.action)
        self._ui.primary_button.setIdentifier_(display.command)
        self._ui.primary_button.setEnabled_(display.action_enabled)
        self.render_details_document(animate_rings=is_visible, visible=is_visible)

    def stop_details_pills(self):
        for pill in getattr(self._ui, "_details_document_pills", ()):
            pill.set_pulsing(False)
        self._ui._details_document_pills = []
        self._ui._details_doc_sig = None

    def render_details_document(self, focus=None, *, animate_rings=False, visible=None):
        if not hasattr(self._ui, "details_scroll"):
            return
        is_visible = self._ui.details.isVisible() if visible is None else bool(visible)
        view_mode = getattr(self._ui, "view_mode", "plan")
        multi = getattr(self._ui, "multi_state", None)
        agent_prefs = getattr(self._ui, "agent_preferences", None)
        agent_enabled = bool(agent_prefs is not None and agent_prefs.enabled)
        snap = getattr(self._ui, "agent_snapshot", None) if agent_enabled else None
        reason = self._ui.header_reason.stringValue()
        clip_w = round(float(self._ui.details_scroll.contentView().bounds().size.width), 1)
        collapsed = getattr(self._ui, "collapsed_agent_groups", ())
        agent_ctrl = getattr(self._ui, "agent_details_ctrl", None)
        expanded_all = bool(getattr(self._ui, "_agent_groups_expanded_all", False))
        expanded_subs = getattr(self._ui, "_expanded_subagent_groups", ())
        if snap is not None and agent_ctrl is not None and hasattr(agent_ctrl, "_agent_details_signature"):
            try:
                agent_sig = agent_ctrl._agent_details_signature(
                    snap, collapsed, enabled=agent_enabled, expanded_all=expanded_all,
                    expanded_subagent_groups=expanded_subs,
                )
            except TypeError:
                agent_sig = agent_ctrl._agent_details_signature(snap, collapsed, enabled=agent_enabled)
        elif snap is not None:
            agent_sig = (
                agent_enabled,
                expanded_all,
                tuple(
                    (
                        s.session_key, s.agent_id, s.label, s.phase, s.is_subagent,
                        s.parent_session_id, s.subagent_id, s.subagent_type,
                        s.source, getattr(s, "host_app", ""), getattr(s, "workspace_label", ""), s.started_at,
                    )
                    for s in snap.sessions
                ),
                tuple(sorted(collapsed)),
            )
        else:
            agent_sig = None
        m_vm = metered_details_view_model(self._ui.metered_state) if view_mode == "metered" else None
        m_sig = (
            (
                m_vm,
                bool(getattr(self._ui.metered_state, "proxy_running", False)),
                getattr(self._ui.metered_state, "proxy_port", None),
                bool(getattr(self._ui.metered_state, "proxy_token", None)),
            )
            if view_mode == "metered"
            else None
        )
        sig = (
            is_visible,
            view_mode,
            self._ui.quota_style,
            getattr(self._ui, "theme_mode", None),
            clip_w,
            self._ui.provider_spec.id,
            reason if (len(reason) > 60 or "\n" in reason) else "",
            m_sig,
            tuple(sorted(getattr(self._ui, "metered_expanded_accounts", ()))),
            tuple(sorted(collapsed)),
            (
                multi.active_target_id,
                multi.overview_mode,
                multi.is_refreshing,
                tuple(
                    (
                        it.target_id, getattr(it, "display_name", it.account_label), it.provider, it.region,
                        it.status, it.error, it.snapshot_from_cache,
                        it.snapshot.queried_at if it.snapshot else None,
                        it.snapshot.windows if it.snapshot else (),
                        it.trends,
                        (
                            (
                                it.is_refreshing,
                                it.alert_threshold_percent,
                                d.updated,
                                tuple((r.kind, r.value, r.reset, r.risk) for r in d.readings),
                            )
                            if d is not None
                            else None
                        ),
                    )
                    for it in multi.items
                    for d in (quota_display(it) if multi.overview_mode == "all" else None,)
                ),
            ) if (multi is not None and multi.has_multiple) else None,
            (
                self._ui.state.status,
                self._ui.state.is_refreshing,
                self._ui.state.error,
                self._ui.state.snapshot_from_cache,
                self._ui.state.snapshot.queried_at if self._ui.state.snapshot else None,
                self._ui.state.alert_threshold_percent,
                self._ui.display.updated,
                tuple(
                    (r.kind, r.value, r.tone, r.risk, r.window, r.reset, r.forecast, r.trend, r.headroom)
                    for r in self._ui.display.readings
                ),
            ),
            agent_sig,
        )
        if (focus is None
                and self._ui.details_scroll.documentView() is not None
                and getattr(self._ui, "_details_doc_sig", None) == sig):
            return
        self._ui.agent_details_ctrl.stop_details_agent_animations()
        self.stop_details_pills()
        self._ui._details_doc_sig = sig
        self._ui.details_plan_switcher = None
        content, origin, content_width, width = document_begin(self._ui.details_scroll)
        prev_rings = dict(getattr(self._ui, "_details_ring_values", {}))
        new_rings = {}
        y = 10
        if getattr(self._ui, "view_mode", "plan") == "metered":
            y = render_metered_details_document(
                self._ui, content, y, content_width, width,
                visible=is_visible, vm=m_vm,
            )
            agent_prefs = getattr(self._ui, "agent_preferences", None)
            if agent_prefs is not None and agent_prefs.enabled:
                y = self._ui.agent_details_ctrl._render_details_agents_section(content, y, content_width, width, visible=is_visible)
            document_end(self._ui.details_scroll, content, content_width, y, origin)
            key_order = [v for v in (self._ui.details_history_button, getattr(self._ui, "details_tokens_button", None),
                         self._ui.settings_button, self._ui.primary_button) if v is not None]
            for current, following in zip(key_order, key_order[1:] + key_order[:1]):
                current.setNextKeyView_(following)
            return
        multi = getattr(self._ui, "multi_state", None)
        if multi is not None and multi.has_multiple:
            y = render_plan_switcher(self._ui, content, y, max(1, content_width - T.PAGE_INSET), multi)
            if multi.overview_mode == "all":
                y = render_all_plans_document(
                    self._ui, content, content_width, width, y, multi,
                    prev_rings=prev_rings, new_rings=new_rings, animate_rings=animate_rings,
                    visible=is_visible,
                )
                agent_prefs = getattr(self._ui, "agent_preferences", None)
                if agent_prefs is not None and agent_prefs.enabled:
                    y = self._ui.agent_details_ctrl._render_details_agents_section(content, y, content_width, width, visible=is_visible)
                self._ui._details_ring_values = new_rings
                document_end(self._ui.details_scroll, content, content_width, y, origin)
                key_order = [
                    v for v in (
                        self._ui.details_plan_switcher,
                        self._ui.details_history_button,
                        getattr(self._ui, "details_tokens_button", None),
                        self._ui.settings_button,
                        self._ui.primary_button,
                    )
                    if v is not None
                ]
                for current, following in zip(key_order, key_order[1:] + key_order[:1]):
                    current.setNextKeyView_(following)
                return
        reason = self._ui.header_reason.stringValue()
        lowest = lowest_windows(self._ui.state)
        if get_provider(self._ui.state.provider).supports_claude_hookup and getattr(self._ui, "actions", None) is not None:
            pt = getattr(self._ui.state.snapshot, "plan_type", "") if self._ui.state.snapshot is not None else ""
            aid = getattr(self._ui.state, "account_id", "") or ""
            hk_btn = button(
                content, "接入 Agent ▾", T.PAGE_INSET + T.GUTTER + width - 86.0, y, 86.0,
                self._ui.actions, f"hookup-menu:{self._ui.state.provider}:{aid}:{pt}",
                view_type=FocusButton, bezel="recessed", height=22,
            )
            hk_btn.setFont_(T.sized_font(11.0, "medium"))
            self._ui.details_hookup_button = hk_btn
            y += 28.0
        else:
            self._ui.details_hookup_button = None
        if self._ui.display.readings:
            start_y = y
            if self._ui.quota_style == "ring":
                y += 10
                y = render_ring_grid(
                    content,
                    T.PAGE_INSET + T.GUTTER,
                    y,
                    width,
                    self._ui.display.readings,
                    lowest=lowest,
                    unit=self._ui.provider_spec.unit_label,
                    threshold=float(self._ui.state.alert_threshold_percent),
                    animate_rings=animate_rings,
                    prev_rings=prev_rings,
                    new_rings=new_rings,
                )
                y += 10
            else:
                y += 6
                for index, row in enumerate(self._ui.display.readings):
                    if index:
                        T.surface(content, T.PAGE_INSET + T.GUTTER, y, width, T.SEAM_HEIGHT, fill="seam")
                        y += T.SEAM_HEIGHT + 4
                    y = self.quota_row(
                        content, y, width, row,
                        is_lowest=(row.kind in lowest and len(self._ui.display.readings) > 1),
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
            state = self._ui.state
            if state.status == "unconfigured":
                spec = get_provider(state.provider)
                if is_keyless_auth_mode(spec.auth_mode):
                    text = (
                        "确保 Codex CLI 已登录，或点击下方「立即刷新」重新探测。"
                        if spec.auth_mode == "local_cli"
                        else f"确保 {state.provider_label} 本地客户端已运行并登录，或点击下方「立即刷新」重新探测。"
                    )
                elif spec.auth_mode == "api_key":
                    text = f"添加{state.provider_label}的 Token Plan API Key 后即可查看套餐余量。"
                else:
                    text = f"添加{state.provider_label}账号的 AK/SK 后即可查看套餐余量。"
            elif state.status == "error":
                text = "暂时无法获取用量，可使用下方操作恢复查询。"
            elif state.is_refreshing:
                text = "正在查询套餐余量，查询成功后会在这里显示服务商提供的周期。"
            else:
                text = "尚无套餐余量记录，可立即刷新查询。"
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
        agent_prefs = getattr(self._ui, "agent_preferences", None)
        if agent_prefs is not None and agent_prefs.enabled:
            y = self._ui.agent_details_ctrl._render_details_agents_section(content, y, content_width, width, visible=is_visible)
        self._ui._details_ring_values = new_rings
        document_end(self._ui.details_scroll, content, content_width, y, origin)
        key_order = [
            v for v in (
                getattr(self._ui, "details_plan_switcher", None),
                self._ui.details_history_button,
                getattr(self._ui, "details_tokens_button", None),
                self._ui.settings_button,
                self._ui.primary_button,
            )
            if v is not None
        ]
        for current, following in zip(key_order, key_order[1:] + key_order[:1]):
            current.setNextKeyView_(following)

    def handle_details_plan_switcher(self, sender=None):
        ok, target_id = read_plan_switcher_selection(self._ui, sender)
        if not ok:
            return
        if target_id is None:
            self._ui.set_overview_plan_mode("all")
        else:
            self._ui.select_plan_target(target_id, switch_overview_to_single=True)

    def quota_row(self, content, y, width, row, *, is_lowest=False,
                  animate_ring=False, prev_ring_percent=None):
        return render_bar_row(
            content,
            T.PAGE_INSET + T.GUTTER,
            y,
            width,
            row,
            is_lowest=is_lowest,
            unit=self._ui.provider_spec.unit_label,
            threshold=float(self._ui.state.alert_threshold_percent),
            animate_ring=animate_ring,
            prev_ring_percent=prev_ring_percent,
        )


