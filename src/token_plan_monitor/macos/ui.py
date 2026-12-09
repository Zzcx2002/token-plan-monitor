"""AppKit shell. All Cocoa objects are owned and mutated on the main thread."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
import queue

import AppKit as A
import Foundation as F

from ..agent.activity import AgentActivitySnapshot
from ..core.appearance import CARD_PLAN_MODES
from ..core.assets import make_tray_icon
from ..core.history_chart import RANGE_KEYS
from ..core.model_catalog import fetch_model_ids
from ..core.models import CARD_MIN_WIDTH, DEFAULT_PROVIDER, MonitorViewState, QueryError
from ..core.plan_presentation import aggregate_tray_tone, multi_plan_hover_summary
from ..core.plan_profiles import OVERVIEW_MODES, MultiPlanViewState
from ..core.presentation import hover_summary, quota_display
from ..metered.models import MeteredViewState
from ..metered.presentation import metered_hover_line
from ..providers import get_provider
from ..runtime import AppRuntime
from .actions import Actions
from .agent_details import AgentDetailsController
from .agent_island import AgentIslandController
from .agent_settings import AgentSettingsController
from .card_window import CardWindowController
from .claude_settings import ClaudeSettingsController
from .details_plans import build_status_menu, wrap_multi_state
from .details_window import DetailsWindowController
from .history_window import HistoryWindowController
from .metered_settings import MeteredSettingsController
from .notifications import MacNotifier
from .settings_window import SettingsWindowController
from .widgets import (
    DESKTOP_CARD_BEHAVIOR, DESKTOP_CARD_LEVEL, FLOATING_CARD_BEHAVIOR,
    HISTORY_HEIGHT, HISTORY_MIN_HEIGHT, HISTORY_WIDTH,
    SETTINGS_MAX_HEIGHT, SETTINGS_MIN_HEIGHT, SETTINGS_PAGES, SETTINGS_WIDTH,
    TITLE, alert, rect, show_already_running, status_presentation,
)

__all__ = [
    "Actions", "DESKTOP_CARD_BEHAVIOR", "DESKTOP_CARD_LEVEL", "FLOATING_CARD_BEHAVIOR",
    "HISTORY_HEIGHT", "HISTORY_MIN_HEIGHT", "HISTORY_WIDTH", "MonitorUI",
    "SETTINGS_MAX_HEIGHT", "SETTINGS_MIN_HEIGHT", "SETTINGS_WIDTH",
    "TITLE", "alert", "show_already_running", "status_presentation",
]


class MonitorUI:
    def __init__(self, monitor, storage, *, agent_monitor=None, metered_monitor=None, runtime=None):
        self.app = A.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
        self.actions = Actions.alloc().init()
        self.actions.owner = self
        self.app.setDelegate_(self.actions)
        self.events = queue.SimpleQueue()
        self.multi_events = queue.SimpleQueue()
        self.agent_events = queue.SimpleQueue()
        self.metered_events = queue.SimpleQueue()

        self.island_ctrl = AgentIslandController(self)
        self.agent_details_ctrl = AgentDetailsController(self)
        self.details_ctrl = DetailsWindowController(self)
        self.history_ctrl = HistoryWindowController(self)
        self.card_ctrl = CardWindowController(self)
        self.settings_ctrl = SettingsWindowController(self)
        self.agent_settings_ctrl = AgentSettingsController(self)
        self.metered_settings_ctrl = MeteredSettingsController(self)
        self.claude_ctrl = ClaudeSettingsController(self)
        self._controllers = (
            self.island_ctrl,
            self.agent_details_ctrl,
            self.details_ctrl,
            self.history_ctrl,
            self.card_ctrl,
            self.settings_ctrl,
            self.agent_settings_ctrl,
            self.metered_settings_ctrl,
            self.claude_ctrl,
        )

        self.notifier = MacNotifier(
            on_click=self.show_details,
            on_status_change=self.refresh_alert_status,
        )
        self.runtime = runtime if runtime is not None else AppRuntime(
            storage,
            monitor=monitor,
            agent_monitor=agent_monitor,
            metered_monitor=metered_monitor,
            on_state=self.events.put,
            on_multi_state=self.multi_events.put,
            on_quota_alert=self.notifier.notify,
            on_agent=self.agent_events.put,
            on_agent_notify=self.notifier.notify_agent,
            on_metered=self.metered_events.put,
            on_metered_alert=self.notifier.notify_metered,
            fetch_model_ids_fn=fetch_model_ids,
        )
        self.monitor = self.runtime.monitor
        self.storage = self.runtime.storage
        if runtime is not None:
            self.monitor.on_state = self.events.put
            if hasattr(self.monitor, "on_multi_state"):
                self.monitor.on_multi_state = self.multi_events.put
            if getattr(self.monitor, "notifier", None) is None:
                self.monitor.notifier = self.notifier.notify
            if self.runtime.agent_monitor is not None:
                self.runtime.agent_monitor.on_snapshot = self.agent_events.put
                self.runtime.agent_monitor.on_notify = self.notifier.notify_agent
            if self.runtime.metered_monitor is not None:
                self.runtime.metered_monitor.on_state = self.metered_events.put
                self.runtime.metered_monitor.on_alert = self.notifier.notify_metered
        self.agent_monitor = self.runtime.agent_monitor
        self.metered_monitor = self.runtime.metered_monitor

        get_multi = getattr(self.monitor, "get_multi_state", None)
        initial = get_multi() if callable(get_multi) else self.monitor.get_state()
        self.multi_state = self._wrap_multi_state(initial)
        self.state = self.multi_state.active_state or MonitorViewState()
        self.display = quota_display(self.state)
        self._display_second = None
        self.preferences = storage.load_widget_preferences()
        self.agent_preferences = storage.load_agent_preferences()
        self.agent_snapshot = AgentActivitySnapshot()
        self.agent_island = None
        self.metered_state = MeteredViewState()
        self._metered_test_events = queue.SimpleQueue()
        self._metered_test_seq = 0
        self._metered_test_inflight = False
        self.metered_test_btn = None
        self._plan_test_events = queue.SimpleQueue()
        self._plan_test_seq = 0
        self._plan_test_inflight = False
        self.plan_test_btn = None
        self._just_toggled_agent_group = None
        self.metered_history_account = None
        self.metered_history_metric = "cost"
        self.metered_history_currency = "CNY"
        self.history_target_id = None
        self._history_rendered_key = None
        appearance = storage.load_appearance()
        self.theme_mode = appearance.theme
        self.quota_style = appearance.quota_style
        self.card_plan_mode = appearance.card_plan_mode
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
        self.history_table_expanded = set()
        self._history_charts = {}
        self._history_geometries = {}
        self._history_table_sources = []
        self.timer = None
        self.closed = False
        self._live_resizing = False
        self.materials = []
        self.status_image = None
        self._icon_cache = {}
        self.provider_popup = None
        self.settings_provider = DEFAULT_PROVIDER
        self.claude_provider = DEFAULT_PROVIDER
        self._settings_dirty = None
        self._account_query = None
        self._account_query_id = None
        self.model_popup = None
        self.auto_popup = None
        self.subagent_popup = None
        self._model_popups = {}
        self.inference_key = None
        self._applying_claude = False
        self._claude_options = ()
        self._pending_claude_writes = self.runtime.claude_state.pending_writes
        self._catalog_events = self.runtime.claude_state.catalog_events
        self._catalog_inflight = self.runtime.claude_state.catalog_inflight
        self._catalog_status = self.runtime.claude_state.catalog_status
        self.model_refresh_button = None
        self.model_status_label = None
        self._fetch_model_ids = fetch_model_ids
        self._confirm_override = None
        self.claude_paths_override = None
        self._claude_drafts = self.runtime.claude_state.drafts
        self._claude_key_drafts = self.runtime.claude_state.key_drafts

    def __getattr__(self, name):
        try:
            controllers = object.__getattribute__(self, "_controllers")
        except AttributeError:
            controllers = (
                AgentIslandController(self),
                AgentDetailsController(self),
                DetailsWindowController(self),
                HistoryWindowController(self),
                CardWindowController(self),
                SettingsWindowController(self),
                AgentSettingsController(self),
                MeteredSettingsController(self),
                ClaudeSettingsController(self),
            )
            object.__setattr__(self, "_controllers", controllers)
        for ctrl in controllers:
            if hasattr(type(ctrl), name):
                return getattr(ctrl, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    @property
    def view_mode(self) -> str:
        return self.runtime.view_mode

    @view_mode.setter
    def view_mode(self, value: str) -> None:
        self.runtime.set_view_mode(value)

    @property
    def metered_expanded_accounts(self) -> set[str]:
        return self.runtime.metered_expanded_accounts

    @property
    def collapsed_agent_groups(self) -> set[str]:
        return self.runtime.collapsed_agent_groups

    def apply_claude_config(self):
        ctrl = getattr(self, "claude_ctrl", None)
        if isinstance(ctrl, ClaudeSettingsController):
            return ctrl.apply_claude_config()
        return ClaudeSettingsController.apply_claude_config(self)

    def _maybe_auto_fetch(self, provider):
        ctrl = getattr(self, "claude_ctrl", None)
        if isinstance(ctrl, ClaudeSettingsController):
            return ctrl._maybe_auto_fetch(provider)
        return ClaudeSettingsController._maybe_auto_fetch(self, provider)

    def refresh_models(self):
        ctrl = getattr(self, "claude_ctrl", None)
        if isinstance(ctrl, ClaudeSettingsController):
            return ctrl.refresh_models()
        return ClaudeSettingsController.refresh_models(self)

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
        get_multi = getattr(self.monitor, "get_multi_state", None)
        self.render(get_multi() if callable(get_multi) else self.monitor.get_state())
        self.render_agents(self.agent_monitor.get_snapshot())
        self.render_metered(self.metered_monitor.get_state())
        self.timer = F.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            0.1, self.actions, "tick:", None, True)
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, F.NSRunLoopCommonModes)
        any_plan_configured = any(item.status != "unconfigured" for item in self.multi_state.items)
        if not any_plan_configured and not any(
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
        return build_status_menu(self, include_details=include_details)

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
                    "history-plan-account": self.select_history_plan_account,
                    "history-kind": self.select_history_kind,
                    "plan-prev": lambda: self.cycle_plan_target(-1),
                    "plan-next": lambda: self.cycle_plan_target(1),
                    "toggle-card-plan-mode": self.toggle_card_plan_mode,
                    "plan-overview-all": lambda: self.set_overview_plan_mode("all"),
                    "plan-switcher": self.handle_details_plan_switcher,
                    "plan-account-popup": lambda: self.provider_changed("account-select"),
                    "plan-new-account": self.plan_new_account_action,
                    "plan-delete-account": self.plan_delete_account_action,
                    "plan-test-account": self.plan_test_account_action,
                    "close-history": lambda: self.history.orderOut_(None),
                    "exit": lambda: self.app.terminate_(None)}
        if command.startswith("history-table:"):
            self.toggle_history_table(command.split(":", 1)[1])
        elif command.startswith("metered-expand:"):
            self.toggle_metered_account_expand(command.split(":", 1)[1])
        elif command.startswith("quota-style-card:"):
            self.select_quota_style_card(command.split(":", 1)[1])
        elif command.startswith("select-plan:"):
            self.select_plan_target(command.split(":", 1)[1])
        elif command.startswith("focus-plan:"):
            self.select_plan_target(command.split(":", 1)[1], switch_overview_to_single=True)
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
        self.apply_island_materials()

    def check_credentials(self):
        self.open_settings("account")
        if self._account_query is None:
            self.focus_settings_field("ak")

    def _wrap_multi_state(self, state_or_multi) -> MultiPlanViewState:
        return wrap_multi_state(state_or_multi, getattr(self, "multi_state", None))

    def select_plan_target(self, target_id: str, *, switch_overview_to_single: bool = False):
        if switch_overview_to_single and self.multi_state.overview_mode != "single":
            set_overview = getattr(self.monitor, "set_overview_mode", None)
            if callable(set_overview):
                try:
                    set_overview("single", persist=True)
                except QueryError as exc:
                    alert(exc.message)
                    return
            self.multi_state = replace(self.multi_state, overview_mode="single")
        set_active = getattr(self.monitor, "set_active_target", None)
        if callable(set_active):
            try:
                updated = set_active(target_id, persist=True)
            except QueryError as exc:
                alert(exc.message)
                return
            if isinstance(updated, MultiPlanViewState):
                self.render(updated)
                return
        self.render(replace(self.multi_state, active_target_id=target_id))

    def cycle_plan_target(self, delta: int):
        items = self.multi_state.items
        if len(items) <= 1:
            return
        active_id = self.state.target_id or self.multi_state.active_target_id
        idx = next((i for i, item in enumerate(items) if item.target_id == active_id), 0)
        next_idx = (idx + (1 if delta >= 0 else -1)) % len(items)
        self.select_plan_target(items[next_idx].target_id)

    def set_overview_plan_mode(self, mode: str):
        if mode not in OVERVIEW_MODES:
            return
        set_overview = getattr(self.monitor, "set_overview_mode", None)
        if callable(set_overview):
            try:
                set_overview(mode, persist=True)
            except QueryError as exc:
                alert(exc.message)
                return
        self.multi_state = replace(self.multi_state, overview_mode=mode)
        if self.details is not None and self.details.isVisible():
            self.render_details()

    def set_card_plan_mode(self, mode: str, *, persist: bool = True):
        if mode not in CARD_PLAN_MODES or mode == self.card_plan_mode:
            return
        if persist:
            try:
                appearance = replace(self.storage.load_appearance(), card_plan_mode=mode)
                self.storage.save_appearance(appearance)
            except QueryError as exc:
                alert(exc.message)
                return
        self.card_plan_mode = mode
        if self.card is not None:
            self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height))
            if self.card.isVisible():
                self.render_card()
            else:
                self.position_card()

    def toggle_card_plan_mode(self):
        self.set_card_plan_mode("single" if self.card_plan_mode == "stacked" else "stacked")

    @staticmethod
    def _drain_latest(q):
        latest = None
        while True:
            try:
                latest = q.get_nowait()
            except queue.Empty:
                return latest

    def drain_events(self):
        latest_multi = self._drain_latest(self.multi_events)
        latest = self._drain_latest(self.events)
        if latest_multi is not None:
            self.render(latest_multi)
        elif latest is not None:
            self.render(latest)
        latest_agent = self._drain_latest(self.agent_events)
        if latest_agent is not None:
            self.render_agents(latest_agent)
        latest_metered = self._drain_latest(self.metered_events)
        if latest_metered is not None:
            self.render_metered(latest_metered)

    def refresh_active_mode(self):
        self.runtime.request_refresh()

    def set_view_mode(self, mode: str, *, animate: bool = True):
        prev = self.view_mode
        mode = self.runtime.set_view_mode(mode)
        if prev == mode:
            return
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
        self.runtime.toggle_metered_account_expand(account_id)
        if self.details is not None and self.details.isVisible():
            self.render_details_document(animate_rings=False)

    def toggle_agent_group_collapse(self, group_key: str):
        expanded = not self.runtime.toggle_agent_group_collapse(group_key)
        self._just_toggled_agent_group = (group_key, expanded)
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
        multi = self._wrap_multi_state(state)
        active = multi.active_state or MonitorViewState()
        self.multi_state = multi
        self.state = active
        self.render_quota(quota_display(active))
        if self.history is not None and self.history.isVisible():
            self.render_history()
        self.update_account_query(active)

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
        self.agent_details_ctrl.refresh_agent_details_clock(now)

    def _update_status_item(self):
        if self.status_item is None:
            return
        tone = aggregate_tray_tone(self.multi_state) if self.multi_state.has_multiple else self.display.tone
        activity = self.agent_snapshot.tray_activity if self.agent_preferences.enabled else "none"
        cache_key = (tone, activity)
        image = self._icon_cache.get(cache_key)
        if image is None:
            data = F.NSData.dataWithBytes_length_(*self.icon_data(activity, tone=tone))
            image = A.NSImage.alloc().initWithData_(data)
            image.setSize_(F.NSMakeSize(20, 20))
            self._icon_cache[cache_key] = image
        if image is not self.status_image:
            self.status_image = image
            self.status_item.button().setImage_(image)
        tip = (
            multi_plan_hover_summary(self.multi_state, agent_snapshot=self.agent_snapshot)
            if self.multi_state.has_multiple
            else hover_summary(self.state, self.display, agent_snapshot=self.agent_snapshot)
        )
        m_line = metered_hover_line(self.metered_state)
        self.status_item.button().setToolTip_(f"{tip}\n{m_line}" if m_line else tip)

    def render_quota(self, display):
        self.display = display
        self._update_status_item()
        if self.card is not None and self.card.isVisible():
            self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()

    def icon_data(self, agent_activity="none", *, tone=None):
        import io
        output = io.BytesIO()
        make_tray_icon(tone or self.display.tone, agent_activity=agent_activity).save(output, format="PNG")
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
        if hasattr(self, "runtime") and self.runtime is not None:
            self.runtime.stop_all()
        else:
            self.monitor.on_state = None
            if hasattr(self.monitor, "on_multi_state"):
                self.monitor.on_multi_state = None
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
