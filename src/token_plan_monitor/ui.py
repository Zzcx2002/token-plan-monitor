from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tkinter import ttk
from typing import Any

import pystray

from .agent_activity import AgentActivitySnapshot, AgentNotificationEvent
from .agent_island_tk import AgentIslandWindow
from .agent_monitor import AgentActivityMonitor
from .agent_presentation import agent_menu_lines, agent_notification_copy
from .appearance import installed_fonts, resolve_theme
from .assets import make_tray_icon
from .desktop_widget import DesktopWidget
from .history_view import HistoryWindow
from .metered_alerts import MeteredAlertEvent
from .metered_models import MeteredViewState
from .metered_monitor import MeteredMonitor
from .metered_presentation import metered_alert_notification, metered_menu_lines
from .model_catalog import fetch_model_ids
from .models import ClaudeProviderPrefs, MonitorViewState, provider_label
from .monitor import UsageMonitor
from .paths import resource_path
from .presentation import (
    WINDOW_LABELS,
    alert_notification,
    menu_context_line,
    menu_window_line,
    quota_display,
    tray_tooltip,
)
from .settings_view import SettingsDialog
from .storage import Storage
from .ui_claude import ClaudeHookupMixin
from .ui_graphics import ScrollableBody, dpi_scale, window_work_area
from .ui_popup import POPUP_WIDTH, PopupMixin
from .ui_theme import ThemeMixin

APP_ICON_PATH = resource_path("assets", "app.ico")

logger = logging.getLogger(__name__)


class MonitorUI(ThemeMixin, PopupMixin, ClaudeHookupMixin):
    def __init__(
        self,
        monitor: UsageMonitor,
        storage: Storage,
        *,
        agent_monitor: AgentActivityMonitor | None = None,
        metered_monitor: MeteredMonitor | None = None,
    ):
        self.monitor = monitor
        self.storage = storage
        self.monitor.on_state = lambda state: self._events.put(("state", state))
        # Tray toast delivery for quota alerts; the shared monitor already
        # carries the trigger rules, Windows only supplies the channel.
        if getattr(self.monitor, "notifier", None) is None:
            self.monitor.notifier = self._notify_alert
        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._closing = False
        self._state = MonitorViewState()
        self._display = quota_display(self._state)
        self._display_second = None
        self.agent_preferences = storage.load_agent_preferences()
        self._agent_snapshot = AgentActivitySnapshot()
        self.agent_monitor = agent_monitor if agent_monitor is not None else AgentActivityMonitor(
            storage,
            on_snapshot=lambda snap: self._events.put(("agent", snap)),
            on_notify=self._notify_agent,
        )
        self._metered_state = MeteredViewState()
        self.view_mode = "plan"
        self.metered_expanded_accounts: set[str] = set()
        self.collapsed_agent_groups: set[str] = set()
        self._metered_test_events: queue.SimpleQueue = queue.SimpleQueue()
        self._metered_test_seq = 0
        self._metered_test_inflight = False
        self.metered_monitor = metered_monitor if metered_monitor is not None else MeteredMonitor(
            storage,
            on_state=lambda state: self._events.put(("metered", state)),
            on_alert=self._notify_metered,
        )
        self._menu_key: tuple[Any, ...] | None = None
        self._popup_positioned = False
        appearance = storage.load_appearance()
        self.theme_mode = appearance.theme
        self.quota_style = appearance.quota_style
        self.theme = resolve_theme(self.theme_mode)
        self.colors = dict(self.theme.colors)
        self._settings_dialog: SettingsDialog | None = None
        self._theme_poll_after: str | None = None
        self._event_poll_after: str | None = None
        self._tray_icons: dict[tuple[str, str], Any] = {}
        self._icon_key: tuple[str, str] | None = None
        self._alert_lock = threading.Lock()
        self._pending_alerts: list[Any] = []
        self._tooltips = []
        # Claude Code hookup: per-provider form memory so a provider switch
        # never discards typed choices. Non-secret drafts also persist to
        # claude.json; the inference-key draft is memory only and is cleared
        # on shutdown. Mirrors the macOS shell's app-level ownership.
        self._claude_drafts: dict[str, ClaudeProviderPrefs] = {}
        self._claude_key_drafts: dict[str, str] = {}
        self._pending_claude_writes: dict[str, tuple[Any, Any]] = {}
        # Live model catalogue: background threads only hand results back
        # through this queue; every Tk mutation happens in the 100ms drain.
        self._catalog_events: queue.SimpleQueue = queue.SimpleQueue()
        self._catalog_inflight: set[str] = set()
        self._catalog_status: dict[str, tuple[str, str]] = {}
        # Injectable seams so the offline smoke stubs the network call and
        # the confirmation dialog without touching a real ~/.claude.
        self._fetch_model_ids = fetch_model_ids
        self._confirm_override: Any = None
        self.claude_paths_override: tuple[Path, Path] | None = None
        self.inference_key: str | None = None
        # Raised while the Claude write confirmation runs its nested event
        # loop, so a queued provider rebuild cannot detach the form mid-write.
        self._applying_claude = False

        self.root = tk.Tk()
        self.root.report_callback_exception = self._report_callback_exception
        self.font_family, self.latin_font = installed_fonts(tkfont.families(self.root))
        self.root.option_add("*Font", (self.font_family, 10))
        self.root.withdraw()
        self.root.title("火山方舟用量监控")
        self._apply_icon(self.root, default=True)
        self._configure_style()

        self.popup: tk.Toplevel | None = None
        self.plan_label: ttk.Label | None = None
        self.header_status_label: ttk.Label | None = None
        self.status_label: ttk.Label | None = None
        self.updated_label: ttk.Label | None = None
        self.content_frame: ttk.Frame | None = None
        self.quota_frame: ttk.Frame | None = None
        self.empty_frame: tk.Frame | None = None
        self.empty_title_label: ttk.Label | None = None
        self.empty_text_label: ttk.Label | None = None
        self.refresh_button: ttk.Button | None = None
        self.rows: dict[str, dict[str, Any]] = {}
        self.settings_window: tk.Toplevel | None = None
        self.settings_body: ScrollableBody | None = None
        self.history: HistoryWindow | None = None
        self.desktop_widget: DesktopWidget | None = None
        self.agent_island: AgentIslandWindow | None = None
        self.agent_panel: RoundedPanel | None = None
        self.agent_status_label: ttk.Label | None = None
        self.agent_rows_label: ttk.Label | None = None
        self.icon: pystray.Icon | None = None
        self._theme_poll_after = self.root.after(2000, self._poll_theme)

    @staticmethod
    def _apply_icon(window: tk.Tk | tk.Toplevel, default: bool = False) -> None:
        if not APP_ICON_PATH.exists():
            return
        try:
            if default:
                window.iconbitmap(default=str(APP_ICON_PATH))
            else:
                window.iconbitmap(str(APP_ICON_PATH))
        except tk.TclError:
            pass

    def px(self,value:int) -> int:
        return round(value*dpi_scale(self.root))

    def _tray_icon_for(self, tone: str, agent_activity: str = "none") -> Any:
        key = (tone, agent_activity) if agent_activity != "none" else tone
        icon = self._tray_icons.get(key)
        if icon is None:
            icon = (
                make_tray_icon(tone)
                if agent_activity == "none"
                else make_tray_icon(tone, agent_activity=agent_activity)
            )
            self._tray_icons[key] = icon
        return icon

    def run(self) -> None:
        self.monitor.start()
        self.agent_monitor.start()
        self.metered_monitor.start()
        self._state = self.monitor.get_state()
        self._agent_snapshot = self.agent_monitor.get_snapshot()
        self._metered_state = self.metered_monitor.get_state()
        self._create_popup()
        self._create_desktop_widget()
        self._create_agent_island()
        self._render_state(self._state)
        self._render_agents(self._agent_snapshot)
        self._render_metered(self._metered_state)
        icon = pystray.Icon(
            "token-plan-monitor",
            self._tray_icon_for("unconfigured", "none"),
            "火山方舟用量监控",
            menu=self._create_tray_menu(),
        )
        icon.run_detached()
        with self._alert_lock:
            self.icon = icon
        self._icon_key = ("unconfigured", "none")
        self._flush_pending_alerts()
        self._render_state(self._state)
        self._render_agents(self._agent_snapshot)
        self._event_poll_after = self.root.after(100, self._process_events)
        if self._state.status == "unconfigured":
            self.root.after(200, self.open_settings)
        try:
            self.root.mainloop()
        finally:
            self.shutdown()

    def _create_agent_island(self) -> None:
        self.agent_island = AgentIslandWindow(
            self.root,
            colors=self.colors,
            font_family=self.font_family,
            on_open=self.show_popup,
            on_save_position=self._save_agent_island_position,
            initial_pos=(self.agent_preferences.island_x, self.agent_preferences.island_y),
            on_open_settings=lambda: self.open_settings("agents"),
            on_hide=self._toggle_agent_island,
        )

    def _save_agent_island_position(self, x: int, y: int) -> None:
        self.agent_preferences = replace(self.agent_preferences, island_x=x, island_y=y)
        try:
            self.storage.save_agent_preferences(self.agent_preferences)
        except Exception:
            pass

    def _toggle_agent_island(self) -> None:
        self.agent_preferences = replace(
            self.agent_preferences,
            show_floating_island=not self.agent_preferences.show_floating_island,
        )
        try:
            self.storage.save_agent_preferences(self.agent_preferences)
        except Exception:
            pass
        self.agent_monitor.update_preferences(self.agent_preferences)
        self._render_agents(self._agent_snapshot)

    def _create_desktop_widget(self) -> None:
        self.desktop_widget = DesktopWidget(
            self.root,
            self.storage,
            on_open=self.show_popup,
            on_refresh=self._request_refresh,
            on_settings=lambda: self.open_settings("account"),
            on_exit=self.shutdown,
            on_preferences_changed=self._on_widget_preferences_changed,
            on_mode_change=self.set_view_mode,
            colors=self.colors,
            font_family=self.font_family,
            shadow_opacity=self.theme.shadow_opacity,
            quota_style=self.quota_style,
        )

    def _create_tray_menu(self) -> pystray.Menu:
        def window_text(kind: str) -> str:
            return next((menu_window_line(row) for row in self._display.readings if row.kind == kind), "")

        def widget_checked(item: Any) -> bool:
            return self.desktop_widget.visible if self.desktop_widget else True

        def topmost_checked(item: Any) -> bool:
            return self.desktop_widget.topmost if self.desktop_widget else True

        def island_checked(item: Any) -> bool:
            return self.agent_preferences.show_floating_island

        def agent_line_text() -> str:
            lines = agent_menu_lines(self._agent_snapshot)
            return lines[0] if lines else ""

        def metered_line_text() -> str:
            lines = metered_menu_lines(self._metered_state)
            return lines[0] if lines else ""

        return pystray.Menu(
            pystray.MenuItem(
                lambda item: menu_context_line(self._state, self._display), None, enabled=False
            ),
            *(
                pystray.MenuItem(
                    lambda item, chosen=kind: window_text(chosen),
                    None,
                    enabled=False,
                    visible=lambda item, chosen=kind: bool(window_text(chosen)),
                )
                for kind in WINDOW_LABELS
            ),
            pystray.MenuItem(
                lambda item: metered_line_text(),
                None,
                enabled=False,
                visible=lambda item: bool(metered_line_text()),
            ),
            pystray.MenuItem(
                lambda item: agent_line_text(),
                None,
                enabled=False,
                visible=lambda item: bool(agent_line_text()),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "打开详细用量",
                self._tray_command("show"),
                default=True,
            ),
            pystray.MenuItem(
                "按量监控",
                self._tray_command("metered_details"),
            ),
            pystray.MenuItem(
                "用量历史",
                self._tray_command("history"),
            ),
            pystray.MenuItem(
                lambda item: self._display.action,
                self._tray_command("quota-action"),
                enabled=lambda item: self._display.action_enabled,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "桌面卡片",
                self._tray_command("toggle_widget"),
                checked=widget_checked,
            ),
            pystray.MenuItem(
                "Agent 悬浮胶囊",
                self._tray_command("toggle_agent_island"),
                checked=island_checked,
            ),
            pystray.MenuItem(
                "卡片置顶",
                self._tray_command("toggle_topmost"),
                checked=topmost_checked,
            ),
            pystray.MenuItem("按量设置…", self._tray_command("metered_settings")),
            pystray.MenuItem("设置", self._tray_command("settings")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self._tray_command("exit")),
        )

    def _on_widget_preferences_changed(self) -> None:
        self._update_tray_menu()

    def _update_tray_menu(self) -> None:
        if self.icon is None:
            return
        agent_snap = getattr(self, "_agent_snapshot", None)
        agent_prefs = getattr(self, "agent_preferences", None)
        key = (
            tray_tooltip(self._state, self._display, agent_snapshot=agent_snap),
            menu_context_line(self._state, self._display),
            agent_menu_lines(agent_snap),
            metered_menu_lines(getattr(self, "_metered_state", None)),
            self._display.action,
            self._display.action_enabled,
            self.desktop_widget.visible if self.desktop_widget else True,
            self.desktop_widget.topmost if self.desktop_widget else True,
            agent_prefs.show_floating_island if agent_prefs is not None else True,
        )
        if key != self._menu_key:
            self._menu_key = key
            self.icon.update_menu()

    def _tray_command(self, command: str) -> Any:
        def callback(icon: Any = None, item: Any = None) -> None:
            self._events.put((command, None))

        return callback

    def _process_events(self) -> None:
        self._event_poll_after = None
        if self._closing:
            return
        try:
            latest_state = None
            latest_agent = None
            latest_metered = None
            commands: list[str] = []
            while True:
                try:
                    command, payload = self._events.get_nowait()
                except queue.Empty:
                    break
                if command == "exit":
                    self.shutdown()
                    return
                if command == "state":
                    latest_state = payload
                elif command == "agent":
                    latest_agent = payload
                elif command == "metered":
                    latest_metered = payload
                elif command == "display_change":
                    if "display_change" not in commands:
                        commands.append(command)
                else:
                    commands.append(command)
            if latest_state is not None:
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
            for command in commands:
                try:
                    if command == "show":
                        self.show_popup()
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
                except Exception:
                    logger.exception("Failed to process tray command: %s", command)
            try:
                now = datetime.now(UTC)
                second = int(now.timestamp())
                if second != self._display_second:
                    self._display_second = second
                    display = quota_display(self._state, now)
                    if display != self._display:
                        self._render_state(self._state)
                    if getattr(self, "agent_island", None) is not None:
                        self.agent_island.tick_clock()
            except Exception:
                logger.exception("Failed to refresh display clock")
            try:
                self._drain_model_catalog()
            except Exception:
                logger.exception("Failed to drain model catalog updates")
            if self._settings_dialog is not None and getattr(self._settings_dialog, "metered_panel", None) is not None:
                try:
                    self._settings_dialog.metered_panel.drain_test_events()
                except Exception:
                    logger.exception("Failed to drain metered test updates")
        finally:
            if not self._closing:
                self._event_poll_after = self.root.after(100, self._process_events)

    def _request_refresh(self) -> None:
        if self._state.status != "unconfigured" and not self._state.is_refreshing:
            self.monitor.request_refresh()
        if getattr(self, "view_mode", "plan") == "metered" and hasattr(self, "metered_monitor"):
            self.metered_monitor.request_refresh()

    def set_view_mode(self, mode: str) -> None:
        mode = "metered" if mode == "metered" else "plan"
        if self.view_mode == mode:
            return
        self.view_mode = mode
        if self.desktop_widget is not None:
            self.desktop_widget.set_metered_state(self._metered_state, self.view_mode)
        self._render_popup()
        if self.history is not None and self.history.window is not None:
            self.history.set_view_mode(self.view_mode)

    def open_metered_details(self) -> None:
        self.set_view_mode("metered")
        self.show_popup()

    def toggle_metered_account_expand(self, account_id: str) -> None:
        if account_id in self.metered_expanded_accounts:
            self.metered_expanded_accounts.discard(account_id)
        else:
            self.metered_expanded_accounts.add(account_id)
        self._render_popup()

    def toggle_agent_group_collapse(self, group_key: str) -> None:
        if group_key in self.collapsed_agent_groups:
            self.collapsed_agent_groups.discard(group_key)
        else:
            self.collapsed_agent_groups.add(group_key)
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
        self._render_popup()

    def _reclamp_visible_windows(self) -> None:
        if self.desktop_widget is not None:
            self.desktop_widget.reclamp()
        if (self.popup is not None and self.popup.winfo_exists()
                and self.popup.winfo_viewable()):
            self._clamp_toplevel_to_work_area(self.popup)

    @staticmethod
    def _clamp_toplevel_to_work_area(window: tk.Toplevel) -> None:
        left, top, right, bottom = window_work_area(window)
        width, height = window.winfo_width(), window.winfo_height()
        if min(width, height) <= 1:
            return
        x, y = window.winfo_x(), window.winfo_y()
        new_x = min(max(x, left), max(left, right - width))
        new_y = min(max(y, top), max(top, bottom - height))
        if (new_x, new_y) != (x, y):
            window.geometry(f"+{new_x}+{new_y}")

    def _update_tray_icon(self) -> None:
        if self.icon is None:
            return
        agent_prefs = getattr(self, "agent_preferences", None)
        agent_snap = getattr(self, "_agent_snapshot", None)
        activity = (
            agent_snap.tray_activity
            if (agent_snap is not None and (agent_prefs is None or agent_prefs.enabled))
            else "none"
        )
        key = (self._display.tone, activity)
        if key != getattr(self, "_icon_key", None):
            self.icon.icon = self._tray_icon_for(self._display.tone, activity)
            self._icon_key = key
        self.icon.title = tray_tooltip(
            self._state, self._display, agent_snapshot=agent_snap,
        )
        self._update_tray_menu()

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

    def _render_state(self, state: MonitorViewState) -> None:
        self._state = state
        display = self._display = quota_display(state)
        if self.desktop_widget is not None:
            self.desktop_widget.render(state, display)
        self._update_tray_icon()
        if (
            self.history is not None
            and self.history.window is not None
            and (not getattr(self.history, "_embedded", False) or getattr(self, "_active_view", None) == "history")
        ):
            self.history.render(state)
        self._render_popup()

    def _notify_agent(self, event: AgentNotificationEvent) -> None:
        self._notify_alert(event)

    def _notify_metered(self, event: MeteredAlertEvent) -> None:
        self._notify_alert(event)

    def _notify_alert(self, event) -> None:
        """Quota alert channel: a pystray tray balloon.

        pystray 0.19.5's Windows backend only implements ``notify(message,
        title)`` with no click callback, so the balloon cannot be wired to
        open the details window -- a documented platform limitation. Users
        open the usage popup by clicking the tray icon itself instead.
        """
        with self._alert_lock:
            icon = self.icon
            if icon is None:
                if isinstance(event, AgentNotificationEvent):
                    key = ("agent", event.category, event.agent_id)
                elif isinstance(event, MeteredAlertEvent):
                    key = ("metered", event.category, event.account_id)
                else:
                    key = ("quota", event.category, event.kind)
                def _event_key(queued: Any) -> tuple[str, ...]:
                    if isinstance(queued, AgentNotificationEvent):
                        return ("agent", queued.category, queued.agent_id)
                    if isinstance(queued, MeteredAlertEvent):
                        return ("metered", queued.category, queued.account_id)
                    return ("quota", queued.category, queued.kind)
                self._pending_alerts = [
                    queued for queued in self._pending_alerts
                    if _event_key(queued) != key
                ]
                self._pending_alerts.append(event)
                if len(self._pending_alerts) > 8:
                    self._pending_alerts = self._pending_alerts[-8:]
                return
        self._deliver_alert(icon, event)

    def _deliver_alert(self, icon: Any, event: Any) -> None:
        if isinstance(event, AgentNotificationEvent):
            title, body = agent_notification_copy(event)
        elif isinstance(event, MeteredAlertEvent):
            title, body = metered_alert_notification(event)
        else:
            title, body = alert_notification(event, provider_label(event.provider))
        try:
            icon.notify(body, title)
        except Exception:
            logger.exception("Tray notification failed")

    def _flush_pending_alerts(self) -> None:
        with self._alert_lock:
            icon = self.icon
            if icon is None or not self._pending_alerts:
                return
            pending = self._pending_alerts
            self._pending_alerts = []
        for event in pending:
            self._deliver_alert(icon, event)

    def _report_callback_exception(
        self, exc: type[BaseException], val: BaseException, tb: Any
    ) -> None:
        logger.error("Tkinter callback failed", exc_info=(exc, val, tb))

    def open_settings(self, page: str | None = None, *, activate: bool = True) -> None:
        popup = getattr(self, "popup", None)
        embedded_host = (
            popup is not None
            and getattr(self, "_settings_frame", None) is not None
            and popup.winfo_exists()
        )
        dialog = self._settings_dialog
        if dialog is not None and dialog.window is not None and dialog.window.winfo_exists():
            if page:
                dialog.show_page(page)
            if embedded_host:
                show_window = activate or not popup.winfo_viewable()
                self._show_main_view("settings", show_window=show_window, activate=activate)
            else:
                dialog.focus()
            if page == "account":
                dialog.focus_account()
            return
        self._settings_dialog = None
        self.settings_window = None
        self.settings_body = None
        dialog = SettingsDialog(self)
        try:
            if embedded_host:
                self._fit_popup()
                window = dialog.open(
                    page or "account",
                    container=self._settings_frame,
                    host_window=self.popup,
                )
            else:
                window = dialog.open(page or "account")
        except Exception:
            logger.exception("Failed to open settings dialog")
            if embedded_host:
                dialog.close(return_to_overview=False)
            else:
                dialog.close()
            raise
        self._settings_dialog = dialog
        self.settings_window = window
        self.settings_body = dialog.body
        if embedded_host:
            show_window = activate or not popup.winfo_viewable()
            self._show_main_view("settings", show_window=show_window, activate=activate)

    def open_history(self, *, activate: bool = True) -> None:
        popup = getattr(self, "popup", None)
        embedded_host = (
            popup is not None
            and getattr(self, "_history_frame", None) is not None
            and popup.winfo_exists()
        )
        if self.history is not None and self.history.window is not None and self.history.window.winfo_exists():
            if embedded_host:
                if getattr(self, "view_mode", "plan") == "metered":
                    self.history.render_metered(self._metered_state)
                else:
                    self.history.render(self._state)
                show_window = activate or not popup.winfo_viewable()
                self._show_main_view("history", show_window=show_window, activate=activate)
            else:
                self.history.focus()
            return
        window = HistoryWindow(self)
        self.history = window
        if embedded_host:
            self._fit_popup()
            window.open(
                self._state,
                container=self._history_frame,
                host_window=self.popup,
                defer_render=True,
            )
            show_window = activate or not popup.winfo_viewable()
            self._show_main_view(
                "history",
                show_window=show_window,
                activate=activate,
                before_flush=lambda: (
                    window.render_metered(self._metered_state)
                    if getattr(self, "view_mode", "plan") == "metered"
                    else window.render(self._state)
                ),
            )
        else:
            window.open(self._state)

    def _close_settings(self,window:tk.Toplevel|None=None,*,commit:bool=False) -> None:
        # App-level entry point kept for existing callers; SettingsDialog owns
        # the teardown, so the window argument is intentionally unused.
        if self._settings_dialog is not None:
            self._settings_dialog.close(commit=commit)

    # Read-only shims for smoke scripts written before the dialog extraction.
    @property
    def _settings_entries(self) -> dict[str,ttk.Entry]:
        return self._settings_dialog.entries if self._settings_dialog is not None else {}

    @property
    def _settings_errors(self) -> dict[str,ttk.Label]:
        return self._settings_dialog.errors if self._settings_dialog is not None else {}

    @property
    def _settings_alert_reset(self) -> tk.BooleanVar|None:
        return self._settings_dialog.alert_reset if self._settings_dialog is not None else None

    @property
    def _settings_alert_enabled(self) -> tk.BooleanVar|None:
        return self._settings_dialog.alert_enabled if self._settings_dialog is not None else None

    @property
    def _settings_theme_var(self) -> tk.StringVar|None:
        return self._settings_dialog.theme_var if self._settings_dialog is not None else None

    def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        # Never leave a drafted inference key reachable past this process.
        self._claude_key_drafts.clear()
        self._claude_drafts.clear()
        self._pending_claude_writes.clear()
        for handle_attr in ("_theme_poll_after", "_event_poll_after"):
            handle = getattr(self, handle_attr, None)
            if handle is not None:
                try:
                    self.root.after_cancel(handle)
                except tk.TclError:
                    pass
                setattr(self, handle_attr, None)
        history_window = self.history.window if self.history is not None else None
        seen_windows: set[int] = set()
        for window in (self.popup, self.settings_window, history_window):
            if window is not None and window.winfo_exists() and id(window) not in seen_windows:
                seen_windows.add(id(window))
                controller = getattr(window, "_geometry", None) or getattr(self, "popup_geometry", None)
                if controller:
                    controller.flush()
        self.monitor.stop()
        if hasattr(self, "agent_monitor") and self.agent_monitor is not None:
            self.agent_monitor.stop()
        if hasattr(self, "metered_monitor") and self.metered_monitor is not None:
            self.metered_monitor.on_state = None
            self.metered_monitor.on_alert = None
            self.metered_monitor.stop()
        if self.agent_island is not None:
            self.agent_island.close()
        if self.desktop_widget is not None:
            self.desktop_widget.close()
        if self.icon is not None:
            self.icon.stop()
        try:
            self.root.destroy()
        except tk.TclError:
            pass
