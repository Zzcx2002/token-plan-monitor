"""AppKit shell. All Cocoa objects are owned and mutated on the main thread."""
from __future__ import annotations

import inspect
import logging
import queue
from dataclasses import replace
from datetime import UTC, datetime

import AppKit as A
import Foundation as F

from ..agent.activity import AgentActivitySnapshot
from ..core.history_chart import RANGE_KEYS
from ..core.model_catalog import fetch_model_ids
from ..core.models import DEFAULT_PROVIDER, MonitorViewState
from ..core.plan_profiles import MultiPlanViewState, wrap_multi_state
from ..core.presentation import quota_display
from ..metered.models import MeteredViewState
from ..providers import get_provider
from ..runtime import AppRuntime
from .actions import Actions
from .agent_details import AgentDetailsController
from .agent_island import AgentIslandController
from .agent_settings import AgentSettingsController
from .card_metered import apply_card_metered_mode
from .card_plans import apply_card_plan_mode
from .card_window import CardWindowController
from .claude_settings import ClaudeSettingsController
from .codex_settings import CodexSettingsController
from .details_plans import build_status_menu, dispatch_macos_command
from .details_window import DetailsWindowController
from .history_window import HistoryWindowController
from .metered_settings import MeteredSettingsController
from .notifications import MacNotifier
from .settings_window import SettingsWindowController
from .token_stats_window import TokenStatsWindowController
from .ui_lifecycle import (
    cycle_plan_target,
    icon_data,
    maybe_open_first_run_settings,
    refresh_display_clock,
    render_agents,
    render_metered,
    render_plan_state,
    render_quota,
    select_plan_target,
    set_overview_plan_mode,
    shutdown_ui,
    update_status_item,
)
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
)
from .window_views import (
    build_macos_main_menu,
    handle_macos_extra_command,
    load_persisted_window_size,
    persist_window_geometry,
    register_raise_observer,
)

__all__ = [
    "Actions", "DESKTOP_CARD_BEHAVIOR", "DESKTOP_CARD_LEVEL", "FLOATING_CARD_BEHAVIOR",
    "HISTORY_HEIGHT", "HISTORY_MIN_HEIGHT", "HISTORY_WIDTH", "MonitorUI",
    "SETTINGS_MAX_HEIGHT", "SETTINGS_MIN_HEIGHT", "SETTINGS_WIDTH",
    "TITLE", "alert", "show_already_running", "status_presentation",
]


class MonitorUI:
    def __init__(self, monitor, storage, *, agent_monitor=None, metered_monitor=None, runtime=None, instance=None):
        self._instance = instance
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
        self.codex_ctrl = CodexSettingsController(self)
        self.token_stats_ctrl = TokenStatsWindowController(self)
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
            self.codex_ctrl,
            self.token_stats_ctrl,
        )

        self.notifier = MacNotifier(
            on_click=lambda: None if self.closed else self.show_details(),
            on_status_change=lambda status: None if self.closed else self.refresh_alert_status(status),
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
                self.runtime.bind_agent_callbacks(self.agent_events.put, self.notifier.notify_agent)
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
        self.card_metered_mode = appearance.card_metered_mode
        self.status_item = None
        self.details = None
        self._details_ring_values = {}
        self._card_bar_ratios = {}
        self._live_ui = False
        self.settings = None
        self._first_run_checked = False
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
        self._fetch_model_ids = self.runtime.claude_state.fetch_model_ids_fn
        self._confirm_override = None
        self.claude_paths_override = None
        self._claude_drafts = self.runtime.claude_state.drafts
        self._claude_key_drafts = self.runtime.claude_state.key_drafts
        self.codex_path_override = None
        self.codex_inference_key = None
        self._applying_codex = False
        self._codex_options = ()
        self._codex_model_popups = {}
        codex_state = getattr(self.runtime, "codex_state", None)
        self._codex_drafts = codex_state.drafts if codex_state is not None else {}
        self._codex_key_drafts = codex_state.key_drafts if codex_state is not None else {}
        self._pending_codex_writes = codex_state.pending_writes if codex_state is not None else {}
        self._codex_catalog_events = codex_state.catalog_events if codex_state is not None else queue.Queue()
        self._codex_catalog_inflight = codex_state.catalog_inflight if codex_state is not None else None
        self._codex_catalog_status = codex_state.catalog_status if codex_state is not None else {}
        self._fetch_codex_model_ids = codex_state.fetch_model_ids_fn if codex_state is not None else None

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
                CodexSettingsController(self),
                TokenStatsWindowController(self),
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
        return ClaudeSettingsController(self).apply_claude_config()

    def _maybe_auto_fetch(self, provider):
        ctrl = getattr(self, "claude_ctrl", None)
        if isinstance(ctrl, ClaudeSettingsController):
            return ctrl._maybe_auto_fetch(provider)
        return ClaudeSettingsController(self)._maybe_auto_fetch(provider)

    def refresh_models(self):
        ctrl = getattr(self, "claude_ctrl", None)
        if isinstance(ctrl, ClaudeSettingsController):
            return ctrl.refresh_models()
        return ClaudeSettingsController(self).refresh_models()

    def run(self):
        self.setup()
        self._live_ui = True
        if hasattr(self, "_install_island_mouse_monitors"):
            self._install_island_mouse_monitors()
        try:
            self.app.run()
        finally:
            self._live_ui = False
            self.shutdown()

    def setup(self):
        build_macos_main_menu(self)
        register_raise_observer(self)
        self.status_item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
        status_button = self.status_item.button()
        status_button.setTarget_(self.actions)
        status_button.setAction_("statusClick:")
        status_button.sendActionOn_(A.NSEventMaskLeftMouseUp | A.NSEventMaskRightMouseUp)
        center = F.NSNotificationCenter.defaultCenter()
        center.addObserver_selector_name_object_(self.actions, "screenChanged:", A.NSApplicationDidChangeScreenParametersNotification, None)
        A.NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self.actions, "themeChanged:", "AppleInterfaceThemeChangedNotification", None)
        workspace = A.NSWorkspace.sharedWorkspace()
        workspace.notificationCenter().addObserver_selector_name_object_(
            self.actions, "wake:", A.NSWorkspaceDidWakeNotification, None)
        workspace.notificationCenter().addObserver_selector_name_object_(
            self.actions, "accessibilityChanged:", A.NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification, None)
        if hasattr(A, "NSWorkspaceActiveSpaceDidChangeNotification"):
            workspace.notificationCenter().addObserver_selector_name_object_(
                self.actions, "activeSpaceChanged:", A.NSWorkspaceActiveSpaceDidChangeNotification, None)
        if hasattr(A, "NSWorkspaceDidActivateApplicationNotification"):
            workspace.notificationCenter().addObserver_selector_name_object_(
                self.actions, "activeSpaceChanged:", A.NSWorkspaceDidActivateApplicationNotification, None)
        if self.theme_mode != "system":
            self.apply_appearance_theme(self.theme_mode)
        self.create_card()
        self.create_agent_island()
        self.monitor.start()
        self.agent_monitor.start()
        start_fn = self.metered_monitor.start
        try:
            params = inspect.signature(start_fn).parameters
        except (TypeError, ValueError):
            params = {}
        if "async_hydrate" in params:
            start_fn(async_hydrate=True)
        else:
            start_fn()
        self.render_metered(self.metered_monitor.get_state())
        self.render_agents(self.agent_monitor.get_snapshot())
        get_multi = getattr(self.monitor, "get_multi_state", None)
        self.render(get_multi() if callable(get_multi) else self.monitor.get_state())
        self.timer = F.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            0.1, self.actions, "tick:", None, True)
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, F.NSRunLoopCommonModes)

    def _maybe_open_first_run_settings(self):
        return maybe_open_first_run_settings(self)

    def dismiss_onboarding(self):
        prefs = getattr(self, "preferences", None) or self.storage.load_widget_preferences()
        if not prefs.onboarding_dismissed:
            updated = replace(prefs, onboarding_dismissed=True)
            self.preferences = updated
            self.storage.save_widget_preferences(updated)

    def window(self, title, width, height, *, window_type=A.NSWindow, persist_key=None, min_w: float | None = None):
        eff_min_w = float(width if min_w is None else min_w)
        min_h = min(height, 360)
        if persist_key:
            clamp_min_w = min(eff_min_w, 480.0 if persist_key == "details" else eff_min_w)
            try:
                width, height = load_persisted_window_size(
                    self.storage, persist_key, width, height, min_h, min_w=clamp_min_w,
                )
            except TypeError:
                width, height = load_persisted_window_size(self.storage, persist_key, width, height, min_h)
        style = A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable | A.NSWindowStyleMaskResizable
        window = window_type.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, width, height), style, A.NSBackingStoreBuffered, False)
        window.setTitle_(title)
        window.setReleasedWhenClosed_(False)
        window.setDelegate_(self.actions)
        # No setAppearance_ here on purpose: the shell's colors are dynamic
        # catalog or provider-backed pairs, so following the system is what
        # makes them resolve right. Pinning Aqua was the old forced-light rule.
        window.setMinSize_(F.NSMakeSize(eff_min_w if not persist_key else min(eff_min_w, 480 if persist_key == "details" else eff_min_w), min_h))
        window.center()
        # Escape is a standard Cancel action; closing hides the reusable window.
        return window

    def save_window_geometry(self, window) -> None:
        persist_window_geometry(
            self.storage, window,
            (("details", self.details), ("history", self.history), ("settings", self.settings), ("token_stats", getattr(self, "token_stats_window", None))),
        )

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
        if command in ("save", "cancel"):
            self.dismiss_onboarding()
        if handle_macos_extra_command(self, command):
            return
        if command == "settings-page":
            self.show_settings_page(SETTINGS_PAGES[self.settings_tabs.selectedSegment()])
        elif command == "history-range":
            self.set_history_range(RANGE_KEYS[self.history_range_control.selectedSegment()])
        else:
            dispatch_macos_command(self, command)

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
        if hasattr(self, "_sync_details_theme_button"):
            self._sync_details_theme_button()

    def check_credentials(self):
        self.open_settings("account")
        if self._account_query is None:
            if "ak" in self.fields:
                self.focus_settings_field("ak")
            elif "sk" in self.fields:
                self.focus_settings_field("sk")

    def _wrap_multi_state(self, state_or_multi) -> MultiPlanViewState:
        prev_multi = getattr(self, "multi_state", None)
        if isinstance(state_or_multi, MultiPlanViewState):
            return state_or_multi if state_or_multi.items else replace(state_or_multi, items=(MonitorViewState(),))
        wrapped = wrap_multi_state(
            None, state_or_multi,
            default_overview_mode=prev_multi.overview_mode if prev_multi is not None else "all",
        )
        return replace(wrapped, accounts=prev_multi.accounts) if prev_multi is not None else wrapped

    def select_plan_target(self, target_id: str, *, switch_overview_to_single: bool = False):
        return select_plan_target(self, target_id, switch_overview_to_single=switch_overview_to_single)

    def cycle_plan_target(self, delta: int):
        return cycle_plan_target(self, delta)

    def set_overview_plan_mode(self, mode: str):
        return set_overview_plan_mode(self, mode)

    def set_card_plan_mode(self, mode: str, *, persist: bool = True):
        apply_card_plan_mode(self, mode, persist=persist, alert_fn=alert)

    def toggle_card_plan_mode(self):
        self.set_card_plan_mode("single" if self.card_plan_mode == "stacked" else "stacked")

    def set_card_metered_mode(self, mode: str, *, persist: bool = True):
        apply_card_metered_mode(self, mode, persist=persist, alert_fn=alert)

    def toggle_card_metered_mode(self):
        self.set_card_metered_mode("summary" if self.card_metered_mode == "stacked" else "stacked")

    @staticmethod
    def _drain_latest(q):
        latest = None
        while True:
            try:
                latest = q.get_nowait()
            except queue.Empty:
                return latest

    def drain_events(self):
        try:
            latest_multi = self._drain_latest(self.multi_events)
            latest = self._drain_latest(self.events)
            if latest_multi is not None:
                self.render(latest_multi)
            elif latest is not None:
                self.render(latest)
        except Exception:
            logging.getLogger(__name__).exception("drain_events plan render failed")
        try:
            latest_agent = self._drain_latest(self.agent_events)
            if latest_agent is not None:
                self.render_agents(latest_agent)
        except Exception:
            logging.getLogger(__name__).exception("drain_events agent render failed")
        try:
            latest_metered = self._drain_latest(self.metered_events)
            if latest_metered is not None:
                self.render_metered(latest_metered)
        except Exception:
            logging.getLogger(__name__).exception("drain_events metered render failed")

    def show_field_error(self, key: str, message: str) -> None:
        self.settings_ctrl.show_field_error(key, message)

    def clear_field_errors(self, key: str | None = None, *, page: str | None = None) -> None:
        self.settings_ctrl.clear_field_errors(key, page=page)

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

    def open_metered_details(self, account_id: str | None = None):
        if account_id:
            if account_id not in self.metered_expanded_accounts:
                self.metered_expanded_accounts.add(account_id)
                self._just_expanded_metered_account = account_id
            self._focus_metered_account_id = account_id
        prev_mode = self.view_mode
        self.set_view_mode("metered", animate=False)
        self.show_details()
        if account_id and prev_mode == "metered" and self.details is not None and self.details.isVisible():
            self.render_details_document(animate_rings=False)
        self._just_expanded_metered_account = None
        self._focus_metered_account_id = None

    def toggle_metered_account_expand(self, account_id: str):
        self.runtime.toggle_metered_account_expand(account_id)
        if account_id in self.metered_expanded_accounts:
            self._just_expanded_metered_account = account_id
        if self.details is not None and self.details.isVisible():
            self.render_details_document(animate_rings=False)
        self._just_expanded_metered_account = None

    def toggle_agent_group_collapse(self, group_key: str):
        expanded = not self.runtime.toggle_agent_group_collapse(group_key)
        self._just_toggled_agent_group = (group_key, expanded)
        if self.details is not None and self.details.isVisible():
            self.render_details_document(animate_rings=False)

    def render_metered(self, state):
        return render_metered(self, state)

    def render(self, state):
        return render_plan_state(self, state)

    def render_agents(self, snapshot):
        return render_agents(self, snapshot)

    def refresh_display_clock(self):
        return refresh_display_clock(self)

    def _update_status_item(self):
        return update_status_item(self)

    def render_quota(self, display):
        return render_quota(self, display)

    def icon_data(self, agent_activity="none", *, tone=None):
        return icon_data(self, agent_activity, tone=tone)

    def shutdown(self):
        return shutdown_ui(self)
