"""System tray icon, menu, and toast alert controller for the Windows Tk UI."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

import pystray

from ..agent.activity import AgentNotificationEvent
from ..agent.presentation import agent_menu_lines, agent_notification_copy
from ..core.assets import make_tray_icon
from ..core.models import provider_label
from ..core.presentation import (
    WINDOW_LABELS,
    alert_notification,
    menu_context_line,
    menu_window_line,
    tray_tooltip,
    truncate_utf16,
)
from ..metered.alerts import MeteredAlertEvent
from ..metered.presentation import metered_alert_notification, metered_menu_lines
from .controller_base import UiController

logger = logging.getLogger(__name__)


class TrayController(UiController):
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
        if self.icon is None or not getattr(self, "_tray_ready", True):
            return
        agent_snap = getattr(self, "_agent_snapshot", None)
        agent_prefs = getattr(self, "agent_preferences", None)
        m_state = getattr(self, "_metered_state", None)
        key = (
            tray_tooltip(self._state, self._display, agent_snapshot=agent_snap),
            menu_context_line(self._state, self._display),
            agent_menu_lines(agent_snap),
            metered_menu_lines(m_state) if m_state is not None else (),
            self._display.action,
            self._display.action_enabled,
            self.desktop_widget.visible if self.desktop_widget else True,
            self.desktop_widget.topmost if self.desktop_widget else True,
            agent_prefs.show_floating_island if agent_prefs is not None else True,
        )
        if key != self._menu_key:
            self._menu_key = key
            try:
                self.icon.update_menu()
            except (OSError, RuntimeError, ValueError) as exc:
                logger.warning("Failed to update tray menu: %s", exc)

    def _tray_command(self, command: str) -> Any:
        def callback(icon: Any = None, item: Any = None) -> None:
            self._events.put((command, None))

        return callback

    def _start_tray_icon(self, icon: Any) -> None:
        thread = threading.Thread(
            target=icon.run,
            kwargs={"setup": self._on_tray_setup},
            name="tray-icon",
            daemon=True,
        )
        self._tray_thread = thread
        thread.start()

    def _on_tray_setup(self, icon: Any) -> None:
        with self._alert_lock:
            active = not self._closing and self.icon is icon
        if not active:
            try:
                icon.stop()
            except Exception:
                pass
            return
        icon.visible = True
        self._events.put(("tray_ready", None))

    def _stop_tray_icon(self) -> None:
        with self._alert_lock:
            icon = self.icon
            tray_thread = getattr(self, "_tray_thread", None) or getattr(icon, "_thread", None)
            self.icon = None
            self._tray_thread = None
            self._tray_ready = False
        if icon is None:
            return
        if (
            not getattr(icon, "_running", True)
            and tray_thread is not None
            and tray_thread is not threading.current_thread()
            and tray_thread.is_alive()
        ):
            deadline = time.monotonic() + 0.3
            while not getattr(icon, "_running", True) and tray_thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
        try:
            icon.stop()
        except Exception as exc:
            logger.warning("Failed to stop tray icon: %s", exc)
        if tray_thread is not None and tray_thread is not threading.current_thread():
            try:
                tray_thread.join(timeout=2.0)
            except Exception:
                pass
        setup_thread = getattr(icon, "_setup_thread", None)
        if setup_thread is not None and setup_thread is not threading.current_thread():
            try:
                setup_thread.join(timeout=1.0)
            except Exception:
                pass
        if hasattr(icon, "_menu"):
            icon._menu = None

    def _update_tray_icon(self) -> None:
        if self.icon is None or not getattr(self, "_tray_ready", True):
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
            try:
                self.icon.icon = self._tray_icon_for(self._display.tone, activity)
                self._icon_key = key
            except (OSError, RuntimeError, ValueError) as exc:
                logger.warning("Failed to update tray icon: %s", exc)
        try:
            self.icon.title = tray_tooltip(
                self._state, self._display, agent_snapshot=agent_snap,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("Failed to update tray title: %s", exc)
        self._update_tray_menu()

    def _notify_agent(self, event: AgentNotificationEvent) -> None:
        self._notify_alert(event)

    def _notify_metered(self, event: MeteredAlertEvent) -> None:
        self._notify_alert(event)

    def _notify_alert(self, event: Any) -> None:
        """Quota alert channel: buffer and deliver on the Tk main thread."""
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

        with self._alert_lock:
            self._pending_alerts = [
                queued for queued in self._pending_alerts
                if _event_key(queued) != key
            ]
            self._pending_alerts.append(event)
            if len(self._pending_alerts) > 8:
                self._pending_alerts = self._pending_alerts[-8:]
        self._events.put(("notify", None))

    def _deliver_alert(self, icon: Any, event: Any) -> None:
        if isinstance(event, AgentNotificationEvent):
            title, body = agent_notification_copy(event)
        elif isinstance(event, MeteredAlertEvent):
            title, body = metered_alert_notification(event)
        else:
            title, body = alert_notification(event, provider_label(event.provider))
        title = truncate_utf16(title, 63)
        body = truncate_utf16(body, 255)
        try:
            icon.notify(body, title)
        except Exception:
            logger.exception("Tray notification failed")

    def _flush_pending_alerts(self) -> None:
        with self._alert_lock:
            icon = self.icon
            if icon is None or not getattr(self, "_tray_ready", True) or not self._pending_alerts:
                return
            pending = self._pending_alerts
            self._pending_alerts = []
        for event in pending:
            self._deliver_alert(icon, event)
