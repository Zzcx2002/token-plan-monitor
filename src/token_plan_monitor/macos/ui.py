"""AppKit shell. All Cocoa objects are owned and mutated on the main thread."""
from __future__ import annotations

import queue
from datetime import UTC, datetime

import AppKit as A
import Foundation as F

from ..assets import make_tray_icon
from ..history_chart import RANGE_KEYS
from ..model_catalog import fetch_model_ids
from ..models import DEFAULT_PROVIDER
from ..presentation import hover_summary, menu_lines, quota_display
from ..providers import get_provider
from .card_window import CardWindowMixin
from .claude_settings import ClaudeSettingsMixin
from .details_window import DetailsWindowMixin
from .history_window import HistoryWindowMixin
from .notifications import MacNotifier
from .settings_window import SettingsWindowMixin
from .widgets import (
    DESKTOP_CARD_BEHAVIOR,
    DESKTOP_CARD_LEVEL,
    FLOATING_CARD_BEHAVIOR,
    HISTORY_HEIGHT,
    HISTORY_MIN_HEIGHT,
    HISTORY_WIDTH,
    SETTINGS_MAX_HEIGHT,
    SETTINGS_MIN_HEIGHT,
    SETTINGS_PAGES,
    SETTINGS_WIDTH,
    TITLE,
    alert,
    rect,
    show_already_running,
    status_presentation,
    status_tone_role,
)

__all__ = [
    "Actions",
    "DESKTOP_CARD_BEHAVIOR",
    "DESKTOP_CARD_LEVEL",
    "FLOATING_CARD_BEHAVIOR",
    "HISTORY_HEIGHT",
    "HISTORY_MIN_HEIGHT",
    "HISTORY_WIDTH",
    "MonitorUI",
    "SETTINGS_MAX_HEIGHT",
    "SETTINGS_MIN_HEIGHT",
    "SETTINGS_WIDTH",
    "TITLE",
    "alert",
    "show_already_running",
    "status_presentation",
]


class Actions(F.NSObject):
    def statusClick_(self, sender):
        event = A.NSApplication.sharedApplication().currentEvent()
        if event.type() == A.NSEventTypeRightMouseUp or event.modifierFlags() & A.NSEventModifierFlagControl:
            # popUpStatusItemMenu_ is deprecated since 10.10; the context-menu
            # popup (same pattern as the card's right-click) keeps the exact
            # UX: left click opens details, right/ctrl click opens the menu.
            # Assigning statusItem.menu instead would open the menu on LEFT
            # click too, which is not this app's interaction.
            A.NSMenu.popUpContextMenu_withEvent_forView_(
                self.owner.make_menu(), event, self.owner.status_item.button())
        else:
            self.owner.show_details()

    def menuAction_(self, sender):
        command = sender.representedObject() if isinstance(sender, A.NSMenuItem) else sender.identifier()
        self.owner.command(str(command))

    def windowWillStartLiveResize_(self, notification):
        # A drag posts windowDidResize_ on every tick; rebuilding the document
        # each time (all labels re-measured, up to 3 fresh ChartViews) is a
        # redraw storm. During the drag only geometry is laid out.
        self.owner._live_resizing = True

    def windowDidEndLiveResize_(self, notification):
        self.owner._live_resizing = False
        # One rebuild at the final width.
        self.windowDidResize_(notification)

    def windowDidResize_(self, notification):
        live = getattr(self.owner, "_live_resizing", False)
        if notification.object() == self.owner.details:
            self.owner.layout_details()
            if not live:
                self.owner.render_details_document()
        elif notification.object() == getattr(self.owner, "settings", None):
            # Never rebuild the settings form here: that would discard typing.
            self.owner.layout_settings()
        elif notification.object() == getattr(self.owner, "history", None):
            # Safe to rebuild wholesale: the history window holds no typed input.
            self.owner.layout_history()
            if not live:
                self.owner.render_history_document()

    def tick_(self, timer):
        self.owner.drain_events()
        self.owner.refresh_display_clock()
        self.owner.flush_settings_rebuild()
        self.owner.drain_model_catalog()

    def wake_(self, notification):
        self.owner.monitor.refresh_if_due()
        self.owner.position_card()

    def screenChanged_(self, notification):
        self.owner.position_card()

    def accessibilityChanged_(self, notification):
        self.owner.apply_materials()
        _, tone_role = status_tone_role(self.owner.state, self.owner.display)
        if self.owner.card is not None and self.owner.card.isVisible():
            if hasattr(self.owner, "card_refresh_button"):
                self.owner.card_refresh_button.set_refreshing(
                    self.owner.state.is_refreshing, visible=True)
            if hasattr(self.owner, "card_status_pill"):
                self.owner.card_status_pill.set_pulsing(tone_role == "info")
        if self.owner.details is not None and self.owner.details.isVisible():
            if hasattr(self.owner, "header_status_pill"):
                self.owner.header_status_pill.set_pulsing(tone_role == "info")

    def focusChanged_(self, notification):
        # This observer sees every window's updates (details, card, alerts); the
        # ring only exists in the settings form, so nothing else pays for it.
        if self.owner.settings is not None and self.owner.settings.isVisible():
            self.owner.refresh_field_focus()

    def themeChanged_(self, notification):
        # Surfaces and text re-resolve themselves; only the reduce-transparency
        # fallback holds a frozen CGColor, and this re-takes it.
        self.owner.apply_materials()

    def applicationShouldTerminateAfterLastWindowClosed_(self, application):
        return False

    def applicationShouldHandleReopen_hasVisibleWindows_(self, application, visible):
        self.owner.show_details()
        return True

    def applicationWillTerminate_(self, notification):
        self.owner.shutdown()

    def windowShouldClose_(self, window):
        if window == self.owner.settings:
            self.owner.close_settings()
        else:
            if window == self.owner.details and hasattr(self.owner, "header_status_pill"):
                self.owner.header_status_pill.set_pulsing(False)
            window.orderOut_(None)
        return False


class MonitorUI(
    DetailsWindowMixin,
    HistoryWindowMixin,
    CardWindowMixin,
    SettingsWindowMixin,
    ClaudeSettingsMixin,
):
    def __init__(self, monitor, storage):
        self.monitor = monitor
        self.storage = storage
        self.app = A.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
        self.actions = Actions.alloc().init()
        self.actions.owner = self
        self.app.setDelegate_(self.actions)
        self.events = queue.SimpleQueue()
        self.monitor.on_state = self.events.put
        self.state = self.monitor.get_state()
        self.display = quota_display(self.state)
        self._display_second = None
        self.preferences = storage.load_widget_preferences()
        appearance = storage.load_appearance()
        self.theme_mode = appearance.theme
        self.quota_style = appearance.quota_style
        self.status_item = None
        self.details = None
        self.details_expanded = set()
        self._details_ring_values = {}
        self._card_bar_ratios = {}
        self._live_ui = False
        self.settings = None
        self.card = None
        self.history = None
        self.history_range = "24h"
        self.history_plan = None
        self.history_kind = None
        # Which charts have their 数据列表 twin expanded; survives document
        # rebuilds because it lives on the shell, not the discarded views.
        self.history_table_expanded = set()
        self._history_charts = {}
        self._history_geometries = {}
        self._history_table_sources = []
        self.timer = None
        self.closed = False
        # Set between windowWillStartLiveResize_ and windowDidEndLiveResize_;
        # resize ticks during a drag lay out geometry only.
        self._live_resizing = False
        self.materials = []
        self.status_image = None
        # tone -> NSImage. state_tone has only four discrete values, so the
        # Pillow draw + PNG encode + NSImage decode runs at most four times
        # instead of on every render.
        self._icon_cache = {}
        self.provider_popup = None
        self.settings_provider = DEFAULT_PROVIDER
        self.claude_provider = DEFAULT_PROVIDER
        self._settings_dirty = None
        self._account_query = None
        # Claude Code hookup: the model popup is read on apply, never observed.
        self.model_popup = None
        self.auto_popup = None
        self.subagent_popup = None
        # field key -> ModelPopup wrapper; populated by build_settings.
        self._model_popups = {}
        self.inference_key = None
        self._applying_claude = False
        self._pending_claude_writes = {}
        # Live model catalogue: the effective options the popups were built from,
        # a background-fetch result queue drained on the main tick, and per-provider
        # status copy. The fetch never blocks the dialog; failure keeps the static
        # catalogue. _claude_options is the single source for index<->id mapping so
        # build and read can never disagree after an in-place refresh.
        self._claude_options = ()
        self._catalog_events = queue.SimpleQueue()
        self._catalog_inflight = set()
        self._catalog_status = {}
        self.model_refresh_button = None
        self.model_status_label = None
        # Injectable transport so the offline smoke can stub the network call.
        self._fetch_model_ids = fetch_model_ids
        # Offline smoke hook; production leaves this None and shows a real alert.
        self._confirm_override = None
        # Offline smoke hook for the write target: (settings.json, .claude.json).
        self.claude_paths_override = None
        # Per-provider Claude form memory so switching providers never discards
        # what was typed. Non-secret fields also persist to claude.json; the
        # key drafts stay in memory only and are cleared on shutdown.
        self._claude_drafts = {}
        self._claude_key_drafts = {}
        # Quota alert delivery. The bundle guard inside MacNotifier makes this
        # safe in source runs and preview (it reports "unavailable" there);
        # clicks route back to the details window on the main thread.
        self.notifier = MacNotifier(
            on_click=self.show_details,
            on_status_change=self.refresh_alert_status,
        )
        if getattr(self.monitor, "notifier", None) is None:
            self.monitor.notifier = self.notifier.notify

    def run(self):
        self.setup()
        self._live_ui = True
        try:
            self.app.run()
        finally:
            self._live_ui = False
            self.shutdown()

    def setup(self):
        # An accessory app still needs a main menu for native text editing shortcuts.
        main = A.NSMenu.alloc().init()
        edit_item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("编辑", None, "")
        edit = A.NSMenu.alloc().initWithTitle_("编辑")
        for title, selector, key in (("撤销", "undo:", "z"), ("剪切", "cut:", "x"),
                                      ("复制", "copy:", "c"), ("粘贴", "paste:", "v"),
                                      ("全选", "selectAll:", "a")):
            edit.addItemWithTitle_action_keyEquivalent_(title, selector, key)
        edit_item.setSubmenu_(edit)
        main.addItem_(edit_item)
        self.app.setMainMenu_(main)
        self.status_item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
        status_button = self.status_item.button()
        status_button.setTarget_(self.actions)
        status_button.setAction_("statusClick:")
        status_button.sendActionOn_(A.NSEventMaskLeftMouseUp | A.NSEventMaskRightMouseUp)
        center = F.NSNotificationCenter.defaultCenter()
        center.addObserver_selector_name_object_(self.actions, "screenChanged:", A.NSApplicationDidChangeScreenParametersNotification, None)
        # Focus can arrive by click, Tab or a programmatic makeFirstResponder_;
        # the window posts an update after all of them, so it is the one signal
        # that keeps exactly one input ring lit.
        center.addObserver_selector_name_object_(self.actions, "focusChanged:", A.NSWindowDidUpdateNotification, None)
        A.NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self.actions, "themeChanged:", "AppleInterfaceThemeChangedNotification", None)
        workspace = A.NSWorkspace.sharedWorkspace()
        workspace.notificationCenter().addObserver_selector_name_object_(
            self.actions, "wake:", A.NSWorkspaceDidWakeNotification, None)
        workspace.notificationCenter().addObserver_selector_name_object_(
            self.actions, "accessibilityChanged:", A.NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification, None)
        if self.theme_mode != "system":
            self.apply_appearance_theme(self.theme_mode)
        self.create_card()
        self.monitor.start()
        self.render(self.monitor.get_state())
        self.timer = F.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            0.1, self.actions, "tick:", None, True)
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, F.NSRunLoopCommonModes)
        if self.state.status == "unconfigured":
            self.open_settings()

    def window(self, title, width, height, *, window_type=A.NSWindow):
        style = A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable | A.NSWindowStyleMaskResizable
        window = window_type.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, width, height), style, A.NSBackingStoreBuffered, False)
        window.setTitle_(title)
        window.setReleasedWhenClosed_(False)
        window.setDelegate_(self.actions)
        # No setAppearance_ here on purpose: the shell's colors are dynamic
        # catalog or provider-backed pairs, so following the system is what
        # makes them resolve right. Pinning Aqua was the old forced-light rule.
        window.setMinSize_(F.NSMakeSize(width, min(height, 360)))
        window.center()
        # Escape is a standard Cancel action; closing hides the reusable window.
        return window

    def activate(self, window):
        self.app.activateIgnoringOtherApps_(True)
        window.makeKeyAndOrderFront_(None)

    @property
    def provider_spec(self):
        """Spec of the provider the current state was fetched from."""
        return get_provider(self.state.provider)

    def app_title(self):
        return f"{self.state.provider_label}用量监控"

    def make_menu(self, include_details=True):
        menu = A.NSMenu.alloc().initWithTitle_(TITLE)
        menu.setAutoenablesItems_(False)
        for line in menu_lines(self.state):
            item = menu.addItemWithTitle_action_keyEquivalent_(line, None, "")
            item.setEnabled_(False)
        menu.addItem_(A.NSMenuItem.separatorItem())
        entries = ((self.display.action, self.display.command), ("桌面卡片", "card"), ("显示模式", "display-mode"),
                   ("卡片置顶", "topmost"), ("设置…", "settings"), ("退出", "exit"))
        if include_details:
            entries = (("打开用量详情", "details"), ("用量历史", "history")) + entries
        for title, command in entries:
            item = menu.addItemWithTitle_action_keyEquivalent_(title, "menuAction:", "q" if command == "exit" else "")
            item.setTarget_(self.actions)
            item.setRepresentedObject_(command)
            if command == "display-mode":
                modes = A.NSMenu.alloc().initWithTitle_(title)
                modes.setAutoenablesItems_(False)
                for mode_title, mode_command, desktop in (
                    ("悬浮卡片", "floating-mode", False), ("桌面组件", "desktop-mode", True),
                ):
                    mode_item = modes.addItemWithTitle_action_keyEquivalent_(mode_title, "menuAction:", "")
                    mode_item.setTarget_(self.actions)
                    mode_item.setRepresentedObject_(mode_command)
                    mode_item.setState_(A.NSControlStateValueOn if self.preferences.desktop_mode == desktop else A.NSControlStateValueOff)
                item.setSubmenu_(modes)
            if command in ("card", "topmost"):
                checked = self.preferences.visible if command == "card" else self.preferences.topmost
                item.setState_(A.NSControlStateValueOn if checked else A.NSControlStateValueOff)
            if command == "topmost":
                item.setEnabled_(not self.preferences.desktop_mode)
            if command in ("refresh", "check-credentials"):
                item.setEnabled_(self.display.action_enabled)
        return menu

    def command(self, command):
        handlers = {"details": self.show_details, "refresh": self.monitor.request_refresh,
                    "card": self.toggle_card, "topmost": self.toggle_topmost,
                    "floating-mode": lambda: self.set_desktop_mode(False),
                    "desktop-mode": lambda: self.set_desktop_mode(True),
                    "settings": self.open_settings, "save": self.save_settings,
                    "quota-style-popup": self.sync_quota_style_cards,
                    "check-credentials": self.check_credentials,
                    "credential-help": self.toggle_credential_help,
                    "claude-advanced": self.toggle_claude_advanced,
                    "provider": self.provider_changed,
                    "claude-provider": lambda: self.provider_changed("claude"),
                    "settings-page": lambda: self.show_settings_page(
                        SETTINGS_PAGES[self.settings_tabs.selectedSegment()]),
                    "apply-claude": self.apply_claude_config,
                    "refresh-models": self.refresh_models,
                    "ark-plan": self.select_ark_plan,
                    "cancel": self.close_settings,
                    "history": self.show_history,
                    "assign-history": self.assign_history_region,
                    "history-range": lambda: self.set_history_range(
                        RANGE_KEYS[self.history_range_control.selectedSegment()]),
                    "history-plan": self.select_history_plan,
                    "history-kind": self.select_history_kind,
                    "close-history": lambda: self.history.orderOut_(None),
                    "exit": lambda: self.app.terminate_(None)}
        if command.startswith("history-table:"):
            self.toggle_history_table(command.split(":", 1)[1])
        elif command.startswith("quota-style-card:"):
            self.select_quota_style_card(command.split(":", 1)[1])
        elif command.startswith("quota-detail:"):
            kind = command.split(":", 1)[1]
            self.details_expanded.symmetric_difference_update({kind})
            self.render_details_document(
                focus=command,
                animate_disclosure=kind if kind in self.details_expanded else None,
            )
        elif command in handlers:
            handlers[command]()

    def apply_appearance_theme(self, mode):
        self.theme_mode = mode
        if mode == "light":
            appearance = A.NSAppearance.appearanceNamed_(A.NSAppearanceNameAqua)
        elif mode == "dark":
            appearance = A.NSAppearance.appearanceNamed_(A.NSAppearanceNameDarkAqua)
        else:
            appearance = None
        self.app.setAppearance_(appearance)
        self.apply_materials()

    def check_credentials(self):
        self.open_settings("account")
        if self._account_query is None:
            self.focus_settings_field("ak")

    def drain_events(self):
        latest = None
        while True:
            try:
                latest = self.events.get_nowait()
            except queue.Empty:
                break
        if latest is not None:
            self.render(latest)

    def render(self, state):
        if (state.provider, state.region, state.revision) != (self.state.provider, self.state.region, self.state.revision):
            self.details_expanded.clear()
            self.history_plan = self.history_kind = None
            self.history_table_expanded.clear()
        self.state = state
        self.render_quota(quota_display(state))
        if self.history is not None and self.history.isVisible():
            self.render_history()
        self.update_account_query(state)

    def refresh_display_clock(self):
        now = datetime.now(UTC)
        second = int(now.timestamp())
        if second == self._display_second:
            return
        self._display_second = second
        display = quota_display(self.state, now)
        if display != self.display:
            self.render_quota(display)

    def render_quota(self, display):
        self.display = display
        if self.status_item is not None:
            tone = display.tone
            image = self._icon_cache.get(tone)
            if image is None:
                data = F.NSData.dataWithBytes_length_(*self.icon_data())
                image = A.NSImage.alloc().initWithData_(data)
                image.setSize_(F.NSMakeSize(20, 20))
                self._icon_cache[tone] = image
            if image is not self.status_image:
                self.status_image = image
                self.status_item.button().setImage_(image)
            self.status_item.button().setToolTip_(hover_summary(self.state, display))
        # Hidden windows must not render: an orderOut_'d details window used
        # to rebuild every NSTextField + measurement on each refresh, and the
        # card repainted even while hidden. The show paths (show_details,
        # show_history, sync_card_visibility) render explicitly before
        # ordering front, so nothing stale is ever presented.
        if self.card is not None and self.card.isVisible():
            self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()

    def icon_data(self):
        import io
        output = io.BytesIO()
        make_tray_icon(self.display.tone).save(output, format="PNG")
        data = output.getvalue()
        return data, len(data)

    def shutdown(self):
        if self.closed:
            return
        self.closed = True
        # Never leave a drafted inference key reachable past this process.
        self._claude_key_drafts.clear()
        self._claude_drafts.clear()
        self._pending_claude_writes.clear()
        if self.timer:
            self.timer.invalidate()
        self.monitor.on_state = None
        self.monitor.stop()
        F.NSNotificationCenter.defaultCenter().removeObserver_(self.actions)
        A.NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(self.actions)
        A.NSDistributedNotificationCenter.defaultCenter().removeObserver_(self.actions)
        for window in (self.details, self.settings, self.card, self.history):
            if window:
                window.orderOut_(None)
        if self.status_item:
            A.NSStatusBar.systemStatusBar().removeStatusItem_(self.status_item)
            self.status_item = None
