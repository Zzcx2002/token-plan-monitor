from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tkinter import ttk
from typing import Any

import pystray

from ..agent.activity import AgentActivitySnapshot
from ..agent.monitor import AgentActivityMonitor
from ..core.appearance import (
    installed_fonts,
    installed_mono_font,
    installed_numeric_font,
    resolve_theme,
)
from ..core.model_catalog import fetch_model_ids
from ..core.models import APP_DISPLAY_TITLE, MonitorViewState
from ..core.monitor import UsageMonitor
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import quota_display
from ..core.storage import Storage
from ..metered.models import MeteredViewState
from ..metered.monitor import MeteredMonitor
from ..runtime import AppRuntime
from .agent_island import AgentIslandWindow
from .desktop_widget import DesktopWidget
from .history_view import HistoryWindow
from .popup_agents import tick_popup_agent_clocks
from .popup_plans import (
    multi_state_render_sig,
    next_plan_target_id,
    select_plan_target_action,
    set_card_metered_mode_action,
    set_card_plan_mode_action,
    set_overview_plan_mode_action,
    sync_multi_state_with_single,
    wrap_multi_state,
)
from .settings_view import SettingsDialog
from .tk_containers import ScrollableBody
from .tk_surfaces import cached_font_families
from .tk_widgets import RoundedPanel
from .ui_claude import ClaudeUiController
from .ui_codex import CodexUiController
from .ui_lifecycle import open_history_window, open_settings_dialog, shutdown_monitor_ui
from .ui_popup import PopupController
from .ui_theme import ThemeController
from .ui_tray import TrayController
from .win32_display import dpi_scale

logger = logging.getLogger(__name__)


class MonitorUI:
    def __init__(
        self,
        monitor: UsageMonitor,
        storage: Storage,
        *,
        agent_monitor: AgentActivityMonitor | None = None,
        metered_monitor: MeteredMonitor | None = None,
        runtime: AppRuntime | None = None,
        instance: Any = None,
    ):
        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._instance = instance
        self._closing = False
        self.theme_ctrl, self.popup_ctrl = ThemeController(self), PopupController(self)
        self.claude_ctrl, self.tray_ctrl = ClaudeUiController(self), TrayController(self)
        self.codex_ctrl = CodexUiController(self)
        self._controllers = (self.theme_ctrl, self.popup_ctrl, self.claude_ctrl, self.codex_ctrl, self.tray_ctrl)
        self.runtime = runtime if runtime is not None else AppRuntime(
            storage,
            monitor=monitor,
            agent_monitor=agent_monitor,
            metered_monitor=metered_monitor,
            on_state=lambda state: self._events.put(("state", state)),
            on_multi_state=lambda multi: self._events.put(("multi_state", multi)),
            on_quota_alert=self._notify_alert,
            on_agent=lambda snap: self._events.put(("agent", snap)),
            on_agent_notify=self._notify_agent,
            on_metered=lambda state: self._events.put(("metered", state)),
            on_metered_alert=self._notify_metered,
            fetch_model_ids_fn=fetch_model_ids,
        )
        self.monitor = self.runtime.monitor
        self.storage = self.runtime.storage
        if runtime is not None:
            self.monitor.on_state = lambda state: self._events.put(("state", state))
            if hasattr(self.monitor, "on_multi_state"):
                self.monitor.on_multi_state = lambda multi: self._events.put(("multi_state", multi))
            if getattr(self.monitor, "notifier", None) is None:
                self.monitor.notifier = self._notify_alert
            if self.runtime.agent_monitor is not None:
                self.runtime.agent_monitor.on_snapshot = lambda snap: self._events.put(("agent", snap))
                self.runtime.agent_monitor.on_notify = self._notify_agent
            if self.runtime.metered_monitor is not None:
                self.runtime.metered_monitor.on_state = lambda state: self._events.put(("metered", state))
                self.runtime.metered_monitor.on_alert = self._notify_metered
        self.agent_monitor = self.runtime.agent_monitor
        self.metered_monitor = self.runtime.metered_monitor
        self._state = MonitorViewState()
        self._multi_state: MultiPlanViewState = wrap_multi_state(self.monitor, self._state)
        self._overview_mode: str = self._multi_state.overview_mode
        self._display = quota_display(self._state)
        self._display_second = None
        self.agent_preferences = storage.load_agent_preferences()
        self._agent_snapshot = AgentActivitySnapshot()
        self._metered_state = MeteredViewState()
        self._metered_test_events: queue.SimpleQueue = queue.SimpleQueue()
        self._metered_test_seq = 0
        self._metered_test_inflight = False
        self._menu_key: tuple[Any, ...] | None = None
        self._last_rendered_multi_sig: tuple[Any, ...] | None = None
        self._popup_positioned = False
        self._popup_dirty = False
        self._defer_hidden_popup = False
        appearance = storage.load_appearance()
        self.theme_mode = appearance.theme
        self.quota_style = appearance.quota_style
        self.card_plan_mode = appearance.card_plan_mode
        self.card_metered_mode = appearance.card_metered_mode
        self.theme = resolve_theme(self.theme_mode)
        self.colors = dict(self.theme.colors)
        self._settings_dialog: SettingsDialog | None = None
        self._theme_poll_after: str | None = None
        self._event_poll_after: str | None = None
        self._startup_settings_after: str | None = None
        self._tray_icons: dict[tuple[str, str], Any] = {}
        self._icon_key: tuple[str, str] | None = None
        self._alert_lock = threading.Lock()
        self._pending_alerts: list[Any] = []
        self._tooltips = []
        # Alias AppRuntime's Claude state dicts so tests/callers reading them stay compatible.
        self._claude_drafts = self.runtime.claude_state.drafts
        self._claude_key_drafts = self.runtime.claude_state.key_drafts
        self._pending_claude_writes = self.runtime.claude_state.pending_writes
        self._codex_drafts = self.runtime.codex_state.drafts
        self._codex_key_drafts = self.runtime.codex_state.key_drafts
        self._pending_codex_writes = self.runtime.codex_state.pending_writes
        self.codex_path_override: Path | None = None
        self.codex_inference_key: str | None = None
        self._applying_codex = False
        self._catalog_events = self.runtime.claude_state.catalog_events
        self._catalog_inflight = self.runtime.claude_state.catalog_inflight
        self._catalog_status = self.runtime.claude_state.catalog_status
        self._fetch_model_ids = fetch_model_ids
        self._confirm_override: Any = None
        self.claude_paths_override: tuple[Path, Path] | None = None
        self.inference_key: str | None = None
        self._applying_claude = False
        self._first_run_checked = False

        self.root = tk.Tk()
        self.root.report_callback_exception = self._report_callback_exception
        families = cached_font_families(self.root)
        self.font_family, self.latin_font = installed_fonts(families)
        self.numeric_font = installed_numeric_font(families)
        self.mono_font = installed_mono_font(families)
        self.root.option_add("*Font", (self.font_family, 10))
        self.root.withdraw()
        self.root.title(APP_DISPLAY_TITLE)
        self._apply_icon(self.root, default=True)
        self._configure_style()

        self.popup: tk.Toplevel | None = None
        self.plan_label = self.header_status_label = self.status_label = self.updated_label = None
        self.content_frame = self.quota_frame = self.empty_frame = None
        self.empty_title_label = self.empty_text_label = self.refresh_button = None
        self.rows: dict[str, dict[str, Any]] = {}
        self.settings_window: tk.Toplevel | None = None
        self.settings_body: ScrollableBody | None = None
        self.history: HistoryWindow | None = None
        self.desktop_widget: DesktopWidget | None = None
        self.agent_island: AgentIslandWindow | None = None
        self.agent_panel: RoundedPanel | None = None
        self.icon: pystray.Icon | None = None
        self._theme_poll_after = self.root.after(2000, self._poll_theme)

    def __getattr__(self, name: str) -> Any:
        try:
            controllers = object.__getattribute__(self, "_controllers")
        except AttributeError:
            controllers = (
                ThemeController(self),
                PopupController(self),
                ClaudeUiController(self),
                CodexUiController(self),
                TrayController(self),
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

    def px(self, value: int) -> int:
        scale = getattr(self, "_popup_scale", None)
        if not isinstance(scale, (int, float)) or scale <= 0:
            scale = dpi_scale(self.root)
        return round(value * scale)

    def run(self) -> None:
        try:
            self.runtime.start_all()
            self._state = self.monitor.get_state()
            self._multi_state = wrap_multi_state(self.monitor, self._state)
            self._overview_mode = self._multi_state.overview_mode
            self._state = self._multi_state.active_state or self._state
            self._agent_snapshot = self.agent_monitor.get_snapshot()
            self._metered_state = self.metered_monitor.get_state()
            self._create_popup()
            self._create_desktop_widget()
            self._create_agent_island()
            self._render_multi_state(self._multi_state)
            self._render_agents(self._agent_snapshot)
            self._render_metered(self._metered_state)
            self._tray_ready = False
            icon = self.tray_ctrl._build_tray_icon()
            with self._alert_lock:
                self.icon = icon
            self._icon_key = ("unconfigured", "none")
            self._start_tray_icon(icon)
            self._event_poll_after = self.root.after(100, self._process_events)
            self._maybe_open_first_run_settings(delay_ms=200)
            self.root.mainloop()
        finally:
            self.shutdown()

    def _maybe_open_first_run_settings(self, *, delay_ms: int = 0) -> None:
        """Open Settings once after initial hydration if no plans or metered accounts are configured."""
        if getattr(self, "_first_run_checked", False):
            return
        items = self._multi_state.items if self._multi_state is not None else ()
        if not items or not any(item.status != "empty" for item in items):
            return
        self._first_run_checked = True
        if self._should_auto_open_settings_on_startup():
            if delay_ms > 0 and getattr(self, "root", None) is not None:
                self._startup_settings_after = self.root.after(delay_ms, self.open_settings)
            else:
                self.open_settings()

    def _should_auto_open_settings_on_startup(self) -> bool:
        storage = getattr(self, "storage", None)
        widget = getattr(self, "desktop_widget", None)
        widget_prefs = getattr(widget, "preferences", None) or getattr(widget, "_preferences", None)
        if widget_prefs is None and storage is not None:
            widget_prefs = storage.load_widget_preferences()
        if widget_prefs is not None and widget_prefs.onboarding_dismissed:
            return False
        agent_prefs = getattr(self, "agent_preferences", None)
        agents_path = getattr(storage, "agents_path", None) if storage is not None else None
        if agents_path is not None and agents_path.exists() and agent_prefs is not None and agent_prefs.enabled:
            return False
        items = self._multi_state.items if self._multi_state is not None else ()
        all_plans_unconfigured = (
            all(item.status == "unconfigured" for item in items)
            if items
            else self._state.status == "unconfigured"
        )
        return all_plans_unconfigured and not self._metered_state.accounts

    def dismiss_onboarding(self) -> None:
        widget = getattr(self, "desktop_widget", None)
        prefs = (
            getattr(widget, "preferences", None)
            or getattr(widget, "_preferences", None)
            or self.storage.load_widget_preferences()
        )
        if not prefs.onboarding_dismissed:
            updated = replace(prefs, onboarding_dismissed=True)
            mark = getattr(widget, "mark_onboarding_dismissed", None)
            if callable(mark):
                mark()
            self.storage.save_widget_preferences(updated)

    def _create_agent_island(self) -> None:
        self.agent_island = AgentIslandWindow(
            self.root, colors=self.colors, font_family=self.font_family,
            on_open=self.show_popup, on_save_position=self._save_agent_island_position,
            initial_pos=(self.agent_preferences.island_x, self.agent_preferences.island_y),
            on_open_settings=lambda: self.open_settings("agents"), on_hide=self._toggle_agent_island,
        )

    def _save_agent_island_position(self, x: int | None, y: int | None) -> None:
        self.agent_preferences = replace(self.agent_preferences, island_x=x, island_y=y)
        try:
            self.storage.save_agent_preferences(self.agent_preferences)
        except Exception:
            pass

    def _toggle_agent_island(self) -> None:
        want_show = not self.agent_preferences.show_floating_island
        want_enabled = True if (want_show and not self.agent_preferences.enabled) else self.agent_preferences.enabled
        self.agent_preferences = replace(
            self.agent_preferences,
            enabled=want_enabled,
            show_floating_island=want_show,
        )
        try:
            self.storage.save_agent_preferences(self.agent_preferences)
        except Exception:
            pass
        self.agent_monitor.update_preferences(self.agent_preferences)
        self._render_agents(self._agent_snapshot)

    def _create_desktop_widget(self) -> None:
        self.desktop_widget = DesktopWidget(
            self.root, self.storage,
            on_open=self.show_popup, on_refresh=self._request_refresh,
            on_settings=lambda: self.open_settings("account"), on_exit=self.shutdown,
            on_metered_refresh=lambda: self.metered_monitor.request_refresh() if self.metered_monitor is not None else None,
            on_metered_settings=lambda: self.open_settings("metered"),
            on_preferences_changed=self._on_widget_preferences_changed,
            on_mode_change=self.set_view_mode, on_select_plan=self.select_plan_target,
            on_cycle_plan=self.cycle_plan_target,
            on_toggle_card_plan_mode=lambda: self.set_card_plan_mode("single" if self.card_plan_mode == "stacked" else "stacked"),
            on_toggle_card_metered_mode=lambda: self.set_card_metered_mode("summary" if self.card_metered_mode == "stacked" else "stacked"),
            colors=self.colors, font_family=self.font_family,
            shadow_opacity=self.theme.shadow_opacity, quota_style=self.quota_style,
            card_plan_mode=self.card_plan_mode, card_metered_mode=self.card_metered_mode,
        )

    def _on_widget_preferences_changed(self) -> None:
        self.tray_ctrl._on_widget_preferences_changed()

    def _process_events(self) -> None:
        self._event_poll_after = None
        if self._closing:
            return
        try:
            latest_state = latest_multi = latest_agent = latest_metered = None
            commands: list[tuple[str, Any]] = []
            while True:
                try:
                    command, payload = self._events.get_nowait()
                except queue.Empty:
                    break
                if command == "exit":
                    self.shutdown()
                    return
                if command == "multi_state":
                    latest_multi = payload
                elif command == "state":
                    latest_state = payload
                elif command == "agent":
                    latest_agent = payload
                elif command == "metered":
                    latest_metered = payload
                elif command in {"display_change", "notify", "tray_ready"}:
                    if not any(item[0] == command for item in commands):
                        commands.append((command, payload))
                elif command == "tray_menu":
                    commands = [item for item in commands if item[0] != "tray_menu"]
                    commands.append((command, payload))
                else:
                    commands.append((command, payload))
            self._defer_hidden_popup = True
            try:
                if latest_multi is not None:
                    try:
                        if self._multi_state_render_sig(latest_multi) != self._last_rendered_multi_sig:
                            self._render_multi_state(latest_multi)
                        if self._settings_dialog is not None:
                            self._settings_dialog.update_account_query(latest_multi)
                    except Exception:
                        logger.exception("Failed to render latest multi-plan state")
                elif latest_state is not None:
                    try:
                        self._render_state(latest_state)
                        if self._settings_dialog is not None:
                            self._settings_dialog.update_account_query(latest_state)
                    except Exception:
                        logger.exception("Failed to render latest monitor state")
                if latest_agent is not None:
                    try:
                        self._render_agents(latest_agent)
                    except Exception:
                        logger.exception("Failed to render latest agent activity")
                if latest_metered is not None:
                    try:
                        self._render_metered(latest_metered)
                    except Exception:
                        logger.exception("Failed to render latest metered state")
            finally:
                self._defer_hidden_popup = False
            for command, payload in commands:
                try:
                    if command == "show":
                        self.show_popup()
                    elif command == "tray_menu":
                        self.tray_ctrl._show_tray_menu(payload)
                    elif command == "metered_details":
                        self.open_metered_details()
                    elif command == "history":
                        self.open_history()
                    elif command == "refresh":
                        self._request_refresh()
                    elif command == "quota-action":
                        self._quota_action()
                    elif command == "metered_settings":
                        self.open_settings("metered")
                    elif command == "settings":
                        self.open_settings()
                    elif command == "toggle_widget" and self.desktop_widget is not None:
                        self.desktop_widget.set_visible(not self.desktop_widget.visible)
                    elif command == "toggle_topmost" and self.desktop_widget is not None:
                        self.desktop_widget.toggle_topmost()
                    elif command == "toggle_agent_island":
                        self._toggle_agent_island()
                    elif command == "display_change":
                        self._reclamp_visible_windows()
                    elif command == "notify":
                        if self.icon is not None and getattr(self, "_tray_ready", True):
                            self._flush_pending_alerts()
                    elif command == "tray_ready":
                        if self.icon is not None and not self._closing:
                            self._tray_ready = True
                            self._update_tray_icon()
                            self._flush_pending_alerts()
                except Exception:
                    logger.exception("Failed to process tray command: %s", command)
            try:
                now = datetime.now(UTC)
                second = int(now.timestamp())
                if second != self._display_second:
                    self._display_second = second
                    display = quota_display(self._state, now)
                    multi = getattr(self, "_multi_state", None)
                    multi_changed = False
                    if (
                        multi is not None
                        and multi.has_multiple
                        and (getattr(self, "_overview_mode", "single") == "all" or getattr(self, "card_plan_mode", "single") == "stacked")
                    ):
                        multi_displays = tuple(quota_display(it, now) for it in multi.items)
                        if multi_displays != getattr(self, "_multi_displays", None):
                            self._multi_displays = multi_displays
                            multi_changed = True
                    if display != self._display or multi_changed:
                        self._defer_hidden_popup = True
                        try:
                            self._render_state(self._state, multi_state=multi)
                        finally:
                            self._defer_hidden_popup = False
                    if getattr(self, "agent_island", None) is not None:
                        self.agent_island.tick_clock(now)
                    if self._popup_overview_visible():
                        tick_popup_agent_clocks(self, now)
                    elif getattr(self, "_agent_snapshot", None) and getattr(self._agent_snapshot, "sessions", ()):
                        self._popup_dirty = True
            except Exception:
                logger.exception("Failed to refresh display clock")
            try:
                self._drain_model_catalog()
                self.codex_ctrl._drain_codex_model_catalog()
            except Exception:
                logger.exception("Failed to drain model catalog updates")
            if self._settings_dialog is not None and getattr(self._settings_dialog, "metered_panel", None) is not None:
                try:
                    self._settings_dialog.metered_panel.drain_test_events()
                except Exception:
                    logger.exception("Failed to drain metered test updates")
        finally:
            if getattr(self, "_instance", None) is not None and self._instance.poll_raise_signal():
                self.show_popup()
            if not self._closing:
                self._event_poll_after = self.root.after(100, self._process_events)

    def _popup_overview_visible(self) -> bool:
        popup = getattr(self, "popup", None)
        if popup is None:
            return False
        try:
            return bool(popup.winfo_exists() and popup.winfo_viewable()) and getattr(self, "_active_view", "overview") == "overview"
        except tk.TclError:
            return False

    def _create_popup(self) -> None:
        self.popup_ctrl._create_popup()
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.bind("<Map>", self._on_popup_map, add=True)
        overview = getattr(self, "_overview_frame", None)
        if overview is not None and overview.winfo_exists():
            overview.bind("<Map>", self._on_popup_map, add=True)

    def _on_popup_map(self, _event: tk.Event | None = None) -> None:
        self._flush_popup_dirty()

    def _flush_popup_dirty(self, *, force: bool = False) -> None:
        if not getattr(self, "_popup_dirty", False):
            return
        if not force and not self._popup_overview_visible():
            return
        self._popup_dirty = False
        self.popup_ctrl._render_popup()
        self.popup_ctrl._render_popup_agents(force=force)

    def show_popup(self) -> None:
        self._flush_popup_dirty(force=True)
        self.popup_ctrl.show_popup()
        self._flush_popup_dirty(force=True)

    def _render_popup(self) -> None:
        if getattr(self, "_defer_hidden_popup", False) and not self._popup_overview_visible():
            self._popup_dirty = True
            return
        self._popup_dirty = False
        self.popup_ctrl._render_popup()

    def _render_popup_agents(self) -> None:
        if getattr(self, "_defer_hidden_popup", False) and not self._popup_overview_visible():
            self._popup_dirty = True
            return
        self.popup_ctrl._render_popup_agents()

    def _request_refresh(self) -> None:
        if callable(getattr(self.monitor, "get_multi_state", None)):
            self.runtime.request_refresh()
        else:
            self.runtime.request_refresh(state=self._state)

    def set_view_mode(self, mode: str) -> None:
        prev = self.view_mode
        mode = self.runtime.set_view_mode(mode)
        if prev == mode:
            return
        if self.desktop_widget is not None:
            self.desktop_widget.set_metered_state(self._metered_state, self.view_mode)
        self._render_popup()
        if self.history is not None and self.history.window is not None:
            self.history.set_view_mode(self.view_mode)

    def open_metered_details(self) -> None:
        self.set_view_mode("metered")
        self.show_popup()

    def toggle_metered_account_expand(self, account_id: str) -> None:
        self.runtime.toggle_metered_account_expand(account_id)
        self._render_popup()

    def toggle_agent_group_collapse(self, group_key: str) -> None:
        self.runtime.toggle_agent_group_collapse(group_key)
        self._render_popup_agents()

    def _render_metered(self, state: MeteredViewState) -> None:
        self._metered_state = state
        if self.desktop_widget is not None:
            self.desktop_widget.set_metered_state(state, self.view_mode)
        self._update_tray_menu()
        if (
            self.history is not None
            and self.history.window is not None
            and (not getattr(self.history, "_embedded", False) or getattr(self, "_active_view", None) == "history")
        ):
            self.history.render_metered(state)
        if getattr(self, "view_mode", "plan") == "metered":
            self._render_popup()
        elif (mode_pill := getattr(self, "popup_mode_pill", None)) is not None:
            has_metered = bool(state and state.accounts)
            if has_metered:
                mode_pill.set_selected(0)
                if not mode_pill.winfo_manager():
                    mode_pill.pack(side="right", anchor="e", padx=(0, self.px(8)))
            elif mode_pill.winfo_manager():
                mode_pill.pack_forget()

    def select_plan_target(self, target_id: str, *, switch_overview_to_single: bool = False) -> None:
        select_plan_target_action(self, target_id, switch_overview_to_single=switch_overview_to_single)

    def cycle_plan_target(self, delta: int) -> None:
        if (target := next_plan_target_id(self._multi_state, delta)) is not None:
            self.select_plan_target(target)

    def set_overview_plan_mode(self, mode: str) -> None:
        set_overview_plan_mode_action(self, mode)

    def set_card_plan_mode(self, mode: str, *, persist: bool = True) -> None:
        set_card_plan_mode_action(self, mode, persist=persist)

    def set_card_metered_mode(self, mode: str, *, persist: bool = True) -> None:
        set_card_metered_mode_action(self, mode, persist=persist)

    _multi_state_render_sig = staticmethod(multi_state_render_sig)

    def _record_multi_state_sig(self, multi: MultiPlanViewState) -> None:
        self._last_rendered_multi_sig = multi_state_render_sig(multi)

    def _render_multi_state(self, multi: MultiPlanViewState) -> None:
        self._multi_state = multi
        self._overview_mode = multi.overview_mode
        self._last_rendered_multi_sig = multi_state_render_sig(multi)
        self._render_state(multi.active_state or self._state, multi_state=multi)

    def _render_state(self, state: MonitorViewState, *, multi_state: MultiPlanViewState | None = None) -> None:
        self._multi_state = (
            multi_state if multi_state is not None
            else sync_multi_state_with_single(getattr(self, "_multi_state", None), state)
        )
        self._state = state
        display = self._display = quota_display(state)
        if self.desktop_widget is not None:
            if hasattr(self.desktop_widget, "set_multi_plan_state"):
                self.desktop_widget.set_multi_plan_state(self._multi_state, getattr(self, "card_plan_mode", "single"))
            self.desktop_widget.render(state, display)
        self._update_tray_icon()
        if (
            self.history is not None
            and self.history.window is not None
            and (not getattr(self.history, "_embedded", False) or getattr(self, "_active_view", None) == "history")
        ):
            if hasattr(self.history, "set_multi_state"):
                self.history.set_multi_state(self._multi_state)
            self.history.render(state)
        if getattr(self, "view_mode", "plan") == "plan":
            self._render_popup()
        self._maybe_open_first_run_settings()

    def _render_agents(self, snapshot: AgentActivitySnapshot) -> None:
        self._agent_snapshot = snapshot
        if self.desktop_widget is not None:
            self.desktop_widget.set_agent_activity(
                snapshot,
                show_on_card=self.agent_preferences.enabled and self.agent_preferences.show_on_card,
            )
        if getattr(self, "agent_island", None) is not None:
            self.agent_island.update_state(
                snapshot,
                enabled=self.agent_preferences.enabled and self.agent_preferences.show_floating_island,
                show_idle=self.agent_preferences.island_show_idle,
            )
        self._update_tray_icon()
        self._render_popup_agents()

    def _report_callback_exception(
        self, exc: type[BaseException], val: BaseException, tb: Any
    ) -> None:
        logger.error("Tkinter callback failed", exc_info=(exc, val, tb))

    def open_settings(self, page: str | None = None, *, activate: bool = True) -> None:
        open_settings_dialog(self, SettingsDialog, page, activate=activate)

    def open_history(self, *, activate: bool = True) -> None:
        open_history_window(self, HistoryWindow, activate=activate)

    def _close_settings(self,window:tk.Toplevel|None=None,*,commit:bool=False) -> None:
        # App-level entry point kept for existing callers; SettingsDialog owns
        # the teardown, so the window argument is intentionally unused.
        if self._settings_dialog is not None:
            self._settings_dialog.close(commit=commit)

    # Read-only shims for smoke scripts written before the dialog extraction.
    @property
    def _settings_entries(self) -> dict[str, ttk.Entry]:
        return self._settings_dialog.entries if self._settings_dialog is not None else {}

    @property
    def _settings_errors(self) -> dict[str, ttk.Label]:
        return self._settings_dialog.errors if self._settings_dialog is not None else {}

    @property
    def _settings_alert_reset(self) -> tk.BooleanVar | None:
        return self._settings_dialog.alert_reset if self._settings_dialog is not None else None

    @property
    def _settings_alert_enabled(self) -> tk.BooleanVar | None:
        return self._settings_dialog.alert_enabled if self._settings_dialog is not None else None

    @property
    def _settings_theme_var(self) -> tk.StringVar | None:
        return self._settings_dialog.theme_var if self._settings_dialog is not None else None

    def shutdown(self) -> None:
        shutdown_monitor_ui(self)
