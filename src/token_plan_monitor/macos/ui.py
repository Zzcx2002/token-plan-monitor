"""AppKit shell. All Cocoa objects are owned and mutated on the main thread."""
from __future__ import annotations

import queue
from datetime import UTC, datetime

import AppKit as A
import Foundation as F

from ..agent_activity import AgentActivitySnapshot
from ..agent_monitor import AgentActivityMonitor
from ..assets import make_tray_icon
from ..history_chart import RANGE_KEYS
from ..metered_models import MeteredViewState
from ..metered_monitor import MeteredMonitor
from ..metered_presentation import metered_hover_line, metered_menu_lines
from ..model_catalog import fetch_model_ids
from ..models import DEFAULT_PROVIDER
from ..presentation import hover_summary, menu_lines, quota_display
from ..providers import get_provider
from .agent_details import AgentDetailsMixin
from .agent_island import AgentIslandMixin
from .agent_settings import AgentSettingsMixin
from .card_window import CardWindowMixin
from .claude_settings import ClaudeSettingsMixin
from .details_window import DetailsWindowMixin
from .history_window import HistoryWindowMixin
from .metered_settings import MeteredSettingsMixin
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
        self.owner.drain_metered_test()

    def wake_(self, notification):
        self.owner.monitor.refresh_if_due()
        if hasattr(self.owner, "metered_monitor") and self.owner.metered_monitor is not None:
            self.owner.metered_monitor.refresh_if_due()
        self.owner.position_card()
        self.owner.render_agent_island(animate=False)

    def screenChanged_(self, notification):
        self.owner.position_card()
        self.owner.render_agent_island(animate=False)

    def accessibilityChanged_(self, notification):
        self.owner.apply_materials()
        self.owner.apply_island_materials()
        _, tone_role = status_tone_role(self.owner.state, self.owner.display)
        if self.owner.card is not None and self.owner.card.isVisible():
            if hasattr(self.owner, "card_refresh_button"):
                self.owner.card_refresh_button.set_refreshing(
                    self.owner.state.is_refreshing, visible=True)
            if hasattr(self.owner, "card_status_pill"):
                self.owner.card_status_pill.set_pulsing(tone_role == "info")
            if hasattr(self.owner, "card_agent_strip"):
                self.owner.card_agent_strip.update(
                    self.owner.agent_snapshot, visible=True, include_idle=False,
                    animate=False, on_click=self.owner.show_details,
                )
        if self.owner.details is not None and self.owner.details.isVisible():
            if hasattr(self.owner, "header_status_pill"):
                self.owner.header_status_pill.set_pulsing(tone_role == "info")
        self.owner.render_agent_island(animate=False)

    def focusChanged_(self, notification):
        # This observer sees every window's updates (details, card, alerts); the
        # ring only exists in the settings form, so nothing else pays for it.
        if self.owner.settings is not None and self.owner.settings.isVisible():
            self.owner.refresh_field_focus()

    def themeChanged_(self, notification):
        # Surfaces and text re-resolve themselves; only the reduce-transparency
        # fallback holds a frozen CGColor, and this re-takes it.
        self.owner.apply_materials()
        self.owner.apply_island_materials()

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
            if window == self.owner.details:
                if hasattr(self.owner, "header_status_pill"):
                    self.owner.header_status_pill.set_pulsing(False)
                if hasattr(self.owner, "stop_details_agent_animations"):
                    self.owner.stop_details_agent_animations()
            window.orderOut_(None)
        return False


class MonitorUI(
    AgentIslandMixin,
    AgentDetailsMixin,
    DetailsWindowMixin,
    HistoryWindowMixin,
    CardWindowMixin,
    SettingsWindowMixin,
    AgentSettingsMixin,
    MeteredSettingsMixin,
    ClaudeSettingsMixin,
):
    def __init__(self, monitor, storage, *, agent_monitor=None, metered_monitor=None):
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
        self.agent_preferences = storage.load_agent_preferences()
        self.agent_snapshot = AgentActivitySnapshot()
        self.agent_events = queue.SimpleQueue()
        self.agent_island = None
        self.metered_events = queue.SimpleQueue()
        self.metered_state = MeteredViewState()
        self._metered_test_events = queue.SimpleQueue()
        self._metered_test_seq = 0
        self._metered_test_inflight = False
        self.metered_test_btn = None
        self.view_mode = "plan"
        self.metered_expanded_accounts = set()
        self.collapsed_agent_groups = set()
        self._just_toggled_agent_group = None
        self.metered_history_account = None
        self.metered_history_metric = "cost"
        self.metered_history_currency = "CNY"
        appearance = storage.load_appearance()
        self.theme_mode = appearance.theme
        self.quota_style = appearance.quota_style
        self.status_item = None
        self.details = None
        self._details_ring_values = {}
        self._card_bar_ratios = {}
        self._live_ui = False
        self.settings = None
        self.card = None
        self.history = None
        self.history_end = datetime.now(UTC)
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
        self.agent_monitor = agent_monitor if agent_monitor is not None else AgentActivityMonitor(
            storage,
            on_snapshot=self.agent_events.put,
            on_notify=self.notifier.notify_agent,
        )
        self.metered_monitor = metered_monitor if metered_monitor is not None else MeteredMonitor(
            storage,
            on_state=self.metered_events.put,
            on_alert=self.notifier.notify_metered,
        )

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
        self.create_agent_island()
        self.monitor.start()
        self.agent_monitor.start()
        self.metered_monitor.start()
        self.render(self.monitor.get_state())
        self.render_agents(self.agent_monitor.get_snapshot())
        self.render_metered(self.metered_monitor.get_state())
        self.timer = F.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            0.1, self.actions, "tick:", None, True)
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, F.NSRunLoopCommonModes)
        if self.state.status == "unconfigured" and not any(
            a.config.enabled for a in self.metered_state.accounts
        ):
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
        for line in menu_lines(self.state, agent_snapshot=self.agent_snapshot):
            item = menu.addItemWithTitle_action_keyEquivalent_(line, None, "")
            item.setEnabled_(False)
        for line in metered_menu_lines(self.metered_state):
            item = menu.addItemWithTitle_action_keyEquivalent_(line, None, "")
            item.setEnabled_(False)
        menu.addItem_(A.NSMenuItem.separatorItem())
        entries = ((self.display.action, self.display.command), ("按量监控", "open-metered-details"),
                   ("按量设置…", "open-metered-settings"),
                   ("桌面卡片", "card"), ("Agent 悬浮胶囊", "agent-island"),
                   ("显示模式", "display-mode"), ("卡片置顶", "topmost"),
                   ("设置…", "settings"), ("退出", "exit"))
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
            if command in ("card", "topmost", "agent-island"):
                checked = (
                    self.preferences.visible if command == "card"
                    else self.preferences.topmost if command == "topmost"
                    else self.agent_preferences.show_floating_island
                )
                item.setState_(A.NSControlStateValueOn if checked else A.NSControlStateValueOff)
            if command == "topmost":
                item.setEnabled_(not self.preferences.desktop_mode)
            if command in ("refresh", "check-credentials"):
                item.setEnabled_(self.display.action_enabled)
        return menu

    def command(self, command):
        handlers = {"details": self.show_details, "refresh": self.refresh_active_mode,
                    "open-metered-details": self.open_metered_details,
                    "open-metered-settings": lambda: self.open_settings("metered"),
                    "mode-plan": lambda: self.set_view_mode("plan"),
                    "mode-metered": lambda: self.set_view_mode("metered"),
                    "metered-refresh": self.metered_monitor.request_refresh,
                    "metered-new-account": self.metered_new_account_action,
                    "metered-delete-account": self.metered_delete_account_action,
                    "metered-test-account": self.metered_test_account_action,
                    "metered-add-price": self.metered_add_price_action,
                    "metered-account-popup": lambda: self.provider_changed("metered-select"),
                    "metered-provider-popup": lambda: self.provider_changed("metered-provider"),
                    "metered-reuse-toggle": self.metered_reuse_toggled,
                    "metered-history-account": self.select_metered_history_account,
                    "metered-history-metric": self.select_metered_history_metric,
                    "use-metered-proxy-claude": self.fill_claude_metered_proxy,
                    "card": self.toggle_card, "topmost": self.toggle_topmost,
                    "agent-island": self.toggle_agent_island_pref,
                    "hide-agent-island": self.hide_agent_island_pref,
                    "open-agents-settings": lambda: self.open_settings("agents"),
                    "install-claude-hook": self.install_claude_hook_action,
                    "remove-claude-hook": self.remove_claude_hook_action,
                    "install-antigravity-hook": self.install_antigravity_hook_action,
                    "remove-antigravity-hook": self.remove_antigravity_hook_action,
                    "copy-agent-hook": self.copy_agent_hook_action,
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
        elif command.startswith("metered-expand:"):
            self.toggle_metered_account_expand(command.split(":", 1)[1])
        elif command.startswith("quota-style-card:"):
            self.select_quota_style_card(command.split(":", 1)[1])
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

        latest_agent = None
        while True:
            try:
                latest_agent = self.agent_events.get_nowait()
            except queue.Empty:
                break
        if latest_agent is not None:
            self.render_agents(latest_agent)

        latest_metered = None
        while True:
            try:
                latest_metered = self.metered_events.get_nowait()
            except queue.Empty:
                break
        if latest_metered is not None:
            self.render_metered(latest_metered)

    def refresh_active_mode(self):
        if self.view_mode == "metered":
            self.metered_monitor.request_refresh()
        else:
            self.monitor.request_refresh()

    def set_view_mode(self, mode: str, *, animate: bool = True):
        mode = "metered" if mode == "metered" else "plan"
        if self.view_mode == mode:
            return
        self.view_mode = mode
        if self.card is not None and self.card.isVisible():
            self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()
        if self.history is not None and self.history.isVisible():
            self.render_history(animate_chart=animate)

    def open_metered_details(self):
        self.set_view_mode("metered", animate=False)
        self.show_details()

    def toggle_metered_account_expand(self, account_id: str):
        if account_id in self.metered_expanded_accounts:
            self.metered_expanded_accounts.discard(account_id)
        else:
            self.metered_expanded_accounts.add(account_id)
        if self.details is not None and self.details.isVisible():
            self.render_details_document(animate_rings=False)

    def toggle_agent_group_collapse(self, group_key: str):
        if group_key in self.collapsed_agent_groups:
            self.collapsed_agent_groups.discard(group_key)
            self._just_toggled_agent_group = (group_key, True)
        else:
            self.collapsed_agent_groups.add(group_key)
            self._just_toggled_agent_group = (group_key, False)
        if self.details is not None and self.details.isVisible():
            self.render_details_document(animate_rings=False)

    def render_metered(self, state):
        prev_has_metered = bool(getattr(self, "metered_state", None) and self.metered_state.accounts)
        self.metered_state = state
        self._update_status_item()
        has_metered = bool(state and state.accounts)
        if self.view_mode != "metered":
            if has_metered != prev_has_metered:
                if self.card is not None and self.card.isVisible():
                    self.render_card()
                if self.details is not None and self.details.isVisible():
                    self.render_details()
                if self.history is not None and self.history.isVisible():
                    self.render_history(animate_chart=False)
            return
        if self.card is not None and self.card.isVisible():
            self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()
        if self.history is not None and self.history.isVisible():
            self.render_history(animate_chart=False)

    def render(self, state):
        if (state.provider, state.region, state.revision) != (self.state.provider, self.state.region, self.state.revision):
            self.history_plan = self.history_kind = None
            self.history_table_expanded.clear()
        self.state = state
        self.render_quota(quota_display(state))
        if self.history is not None and self.history.isVisible():
            self.render_history()
        self.update_account_query(state)

    def render_agents(self, snapshot):
        self.agent_snapshot = snapshot
        self._update_status_item()
        if self.card is not None and self.card.isVisible():
            self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()
        self.render_agent_island(animate=True)

    def refresh_display_clock(self):
        now = datetime.now(UTC)
        second = int(now.timestamp())
        if second == self._display_second:
            return
        self._display_second = second
        display = quota_display(self.state, now)
        if display != self.display:
            self.render_quota(display)
        self.refresh_agent_island_clock()

    def _update_status_item(self):
        if self.status_item is None:
            return
        tone = self.display.tone
        activity = self.agent_snapshot.tray_activity if self.agent_preferences.enabled else "none"
        cache_key = (tone, activity)
        image = self._icon_cache.get(cache_key)
        if image is None:
            data = F.NSData.dataWithBytes_length_(*self.icon_data(activity))
            image = A.NSImage.alloc().initWithData_(data)
            image.setSize_(F.NSMakeSize(20, 20))
            self._icon_cache[cache_key] = image
        if image is not self.status_image:
            self.status_image = image
            self.status_item.button().setImage_(image)
        tip = hover_summary(self.state, self.display, agent_snapshot=self.agent_snapshot)
        m_line = metered_hover_line(self.metered_state)
        self.status_item.button().setToolTip_(f"{tip}\n{m_line}" if m_line else tip)

    def render_quota(self, display):
        self.display = display
        self._update_status_item()
        # Hidden windows must not render: an orderOut_'d details window used
        # to rebuild every NSTextField + measurement on each refresh, and the
        # card repainted even while hidden. The show paths (show_details,
        # show_history, sync_card_visibility) render explicitly before
        # ordering front, so nothing stale is ever presented.
        if self.card is not None and self.card.isVisible():
            self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()

    def icon_data(self, agent_activity="none"):
        import io
        output = io.BytesIO()
        make_tray_icon(self.display.tone, agent_activity=agent_activity).save(output, format="PNG")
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
        self._cancel_island_hover_timer()
        if hasattr(self, "_clear_island_rows"):
            self._clear_island_rows()
        if hasattr(self, "stop_details_agent_animations"):
            self.stop_details_agent_animations()
        self.monitor.on_state = None
        self.monitor.notifier = None
        self.monitor.stop()
        if hasattr(self, "agent_monitor") and self.agent_monitor is not None:
            self.agent_monitor.on_snapshot = None
            self.agent_monitor.on_notify = None
            self.agent_monitor.stop()
        if hasattr(self, "metered_monitor") and self.metered_monitor is not None:
            self.metered_monitor.on_state = None
            self.metered_monitor.on_alert = None
            self.metered_monitor.stop()
        F.NSNotificationCenter.defaultCenter().removeObserver_(self.actions)
        A.NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(self.actions)
        A.NSDistributedNotificationCenter.defaultCenter().removeObserver_(self.actions)
        for window in (self.details, self.settings, self.card, self.history, self.agent_island):
            if window:
                window.orderOut_(None)
        if self.status_item:
            A.NSStatusBar.systemStatusBar().removeStatusItem_(self.status_item)
            self.status_item = None
