"""System tray icon, menu, and toast alert controller for the Windows Tk UI."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

import pystray

from ..agent.activity import AgentNotificationEvent
from ..agent.presentation import agent_menu_lines, agent_notification_copy
from ..core.assets import make_tray_icon
from ..core.models import APP_DISPLAY_TITLE, provider_label
from ..core.plan_presentation import (
    aggregate_tray_tone,
    multi_plan_hover_summary,
    multi_plan_menu_lines,
)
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
from .card_hover import build_menu_summary_header
from .controller_base import UiController
from .popup_menu import FloatingMenu, MenuAction, MenuEntry, MenuSeparator
from .popup_plans import build_plan_menu_items, primary_quota_menu_action, wrap_multi_state

logger = logging.getLogger(__name__)
_WM_RBUTTONUP = 0x0205
_TRAY_USER32: Any = None


def _tray_user32() -> Any:
    """Private WinDLL instance for the pystray thread (avoids cross-thread ctypes race)."""
    global _TRAY_USER32
    if _TRAY_USER32 is not None:
        return _TRAY_USER32
    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        return None
    try:
        dll = win_dll("user32", use_last_error=True)
        dll.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        dll.SetForegroundWindow.restype = wintypes.BOOL
        dll.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        dll.GetCursorPos.restype = wintypes.BOOL
        _TRAY_USER32 = dll
    except (AttributeError, OSError):
        return None
    return _TRAY_USER32


class _CustomMenuTrayIcon(pystray.Icon):
    """Windows tray icon subclass routing WM_RBUTTONUP to the Tk Fluent menu."""

    def __init__(
        self,
        *args: Any,
        on_right_click: Callable[[tuple[int, int] | None], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._on_right_click = on_right_click

    def _on_notify(self, wparam: Any, lparam: Any) -> None:
        if self._on_right_click is not None and sys.platform == "win32" and lparam == _WM_RBUTTONUP:
            try:
                anchor: tuple[int, int] | None = None
                user32 = _tray_user32()
                if user32 is not None:
                    hwnd = getattr(self, "_hwnd", None)
                    if hwnd:
                        user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
                    pt = wintypes.POINT()
                    if user32.GetCursorPos(ctypes.byref(pt)):
                        anchor = (int(pt.x), int(pt.y))
                self._on_right_click(anchor)
                return
            except Exception:
                logger.exception("Custom tray right-click failed; falling back to native menu")
        super()._on_notify(wparam, lparam)


class TrayController(UiController):
    def _active_agent_snapshot(self) -> Any:
        prefs = getattr(self, "agent_preferences", None)
        if prefs is not None and not prefs.enabled:
            return None
        return getattr(self, "_agent_snapshot", None)

    def _current_multi_state(self) -> Any:
        multi = getattr(self, "_multi_state", None)
        if multi is not None:
            return multi
        return wrap_multi_state(getattr(self, "monitor", None), self._state)

    def _primary_quota_action(self, multi_state: Any = None) -> tuple[str, str, bool]:
        multi = self._current_multi_state() if multi_state is None else multi_state
        overview_mode = getattr(self, "_overview_mode", multi.overview_mode if multi is not None else "single")
        return primary_quota_menu_action(self._display, multi, overview_mode=overview_mode)

    def _tray_tooltip_text(self, multi_state: Any, agent_snap: Any) -> str:
        if multi_state is not None and multi_state.has_multiple:
            return truncate_utf16(multi_plan_hover_summary(multi_state, agent_snapshot=agent_snap), 127)
        return tray_tooltip(self._state, self._display, agent_snapshot=agent_snap)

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

        def agent_line_at(idx: int) -> str:
            snap = self._active_agent_snapshot()
            lines = agent_menu_lines(snap) if snap is not None else ()
            return lines[idx] if idx < len(lines) else ""

        def metered_line_text() -> str:
            m_state = getattr(self, "_metered_state", None)
            lines = metered_menu_lines(m_state) if m_state is not None else ()
            return lines[0] if lines else ""

        def is_multi_plan() -> bool:
            multi = self._current_multi_state()
            return bool(multi is not None and multi.has_multiple)

        def multi_plan_line_at(idx: int) -> str:
            multi = self._current_multi_state()
            if multi is None or not multi.has_multiple:
                return ""
            lines = multi_plan_menu_lines(multi, agent_snapshot=None)
            return lines[idx] if idx < len(lines) else ""

        return pystray.Menu(
            pystray.MenuItem(
                lambda item: menu_context_line(self._state, self._display),
                None,
                enabled=False,
                visible=lambda item: not is_multi_plan(),
            ),
            *(
                pystray.MenuItem(
                    lambda item, chosen=kind: window_text(chosen),
                    None,
                    enabled=False,
                    visible=lambda item, chosen=kind: (not is_multi_plan()) and bool(window_text(chosen)),
                )
                for kind in WINDOW_LABELS
            ),
            *(
                pystray.MenuItem(
                    lambda item, i=i: multi_plan_line_at(i),
                    None,
                    enabled=False,
                    visible=lambda item, i=i: bool(multi_plan_line_at(i)),
                )
                for i in range(8)
            ),
            pystray.MenuItem(
                lambda item: metered_line_text(),
                None,
                enabled=False,
                visible=lambda item: bool(metered_line_text()),
            ),
            *(
                pystray.MenuItem(
                    lambda item, i=i: agent_line_at(i),
                    None,
                    enabled=False,
                    visible=lambda item, i=i: bool(agent_line_at(i)),
                )
                for i in range(4)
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
                lambda item: self._primary_quota_action()[0],
                self._tray_command("quota-action"),
                enabled=lambda item: self._primary_quota_action()[2],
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

    def _build_tray_icon(self) -> pystray.Icon:
        return _CustomMenuTrayIcon(
            "token-plan-monitor",
            self._tray_icon_for("unconfigured", "none"),
            APP_DISPLAY_TITLE,
            menu=self._create_tray_menu(),
            on_right_click=self._on_tray_right_click,
        )

    def _on_tray_right_click(self, anchor: tuple[int, int] | None) -> None:
        self._events.put(("tray_menu", anchor))

    def _show_tray_menu(self, anchor: tuple[int, int] | None = None) -> None:
        if getattr(self, "_closing", False):
            return
        if anchor is None:
            ax = self.root.winfo_pointerx()
            ay = self.root.winfo_pointery()
        else:
            ax, ay = anchor
        agent_snap = self._active_agent_snapshot()
        agent_prefs = getattr(self, "agent_preferences", None)
        multi_state = self._current_multi_state()
        header = build_menu_summary_header(
            self._state,
            self._display,
            metered_state=getattr(self, "_metered_state", None),
            agent_snapshot=agent_snap,
            multi_state=multi_state,
            on_click=self.show_popup,
        )
        widget_visible = self.desktop_widget.visible if self.desktop_widget else True
        widget_topmost = self.desktop_widget.topmost if self.desktop_widget else True
        island_visible = agent_prefs.show_floating_island if agent_prefs is not None else True
        card_mode = getattr(self, "card_plan_mode", "single")
        action_label, action_icon, action_enabled = self._primary_quota_action(multi_state)
        items: list[MenuEntry] = [
            MenuAction("打开详细用量", self.show_popup, icon="details", primary=True),
            MenuAction("按量监控", self.open_metered_details, icon="metered"),
            MenuAction("用量历史", self.open_history, icon="history"),
            MenuAction(
                action_label,
                self._quota_action,
                icon=action_icon,
                enabled=action_enabled,
            ),
        ]
        items.extend(
            build_plan_menu_items(
                multi_state,
                on_select_plan=getattr(self, "select_plan_target", None),
                card_plan_mode=card_mode,
                on_toggle_card_mode=(
                    (lambda: self.set_card_plan_mode("single" if card_mode == "stacked" else "stacked"))
                    if hasattr(self, "set_card_plan_mode")
                    else None
                ),
            )
        )
        items.extend([
            MenuSeparator(),
            MenuAction(
                "桌面卡片",
                lambda: self._events.put(("toggle_widget", None)),
                icon="card",
                checked=widget_visible,
            ),
            MenuAction(
                "Agent 悬浮胶囊",
                lambda: self._events.put(("toggle_agent_island", None)),
                icon="island",
                checked=island_visible,
            ),
            MenuAction(
                "卡片置顶",
                lambda: self._events.put(("toggle_topmost", None)),
                icon="pin",
                checked=widget_topmost,
            ),
            MenuSeparator(),
            MenuAction("按量设置", lambda: self.open_settings("metered"), icon="tune"),
            MenuAction("设置", self.open_settings, icon="settings"),
            MenuSeparator(),
            MenuAction("退出", self.shutdown, icon="exit", danger=True),
        ])
        menu = FloatingMenu(
            self.root,
            colors=self.colors,
            font_family=self.font_family,
            items=items,
            header=header,
            min_width=252,
        )
        self._tray_popup_menu = menu
        menu.popup(ax, ay, align_x="right", align_y="above")

    def _on_widget_preferences_changed(self) -> None:
        self._update_tray_menu()

    def _update_tray_menu(self) -> None:
        if (
            self.icon is None
            or not getattr(self, "_tray_ready", True)
            or isinstance(self.icon, _CustomMenuTrayIcon)
            or FloatingMenu.active() is not None
        ):
            return
        agent_snap = self._active_agent_snapshot()
        agent_prefs = getattr(self, "agent_preferences", None)
        multi_state = self._current_multi_state()
        m_state = getattr(self, "_metered_state", None)
        action_label, _, action_enabled = self._primary_quota_action(multi_state)
        key = (
            self._tray_tooltip_text(multi_state, agent_snap),
            menu_context_line(self._state, self._display),
            tuple(multi_plan_menu_lines(multi_state, agent_snapshot=None))
            if (multi_state is not None and multi_state.has_multiple)
            else (),
            agent_menu_lines(agent_snap) if agent_snap is not None else (),
            metered_menu_lines(m_state) if m_state is not None else (),
            action_label,
            action_enabled,
            self.desktop_widget.visible if self.desktop_widget else True,
            self.desktop_widget.topmost if self.desktop_widget else True,
            agent_prefs.show_floating_island if agent_prefs is not None else True,
            getattr(self, "card_plan_mode", "single"),
            multi_state.active_target_id if multi_state is not None else "",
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
        FloatingMenu.close_active()
        self._tray_popup_menu = None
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
        agent_snap = self._active_agent_snapshot()
        multi_state = self._current_multi_state()
        activity = agent_snap.tray_activity if agent_snap is not None else "none"
        tone = aggregate_tray_tone(multi_state) if (multi_state is not None and multi_state.has_multiple) else self._display.tone
        key = (tone, activity)
        if key != getattr(self, "_icon_key", None):
            try:
                self.icon.icon = self._tray_icon_for(tone, activity)
                self._icon_key = key
            except (OSError, RuntimeError, ValueError) as exc:
                logger.warning("Failed to update tray icon: %s", exc)
        new_title = self._tray_tooltip_text(multi_state, agent_snap)
        if new_title != getattr(self, "_tray_title_cache", None):
            try:
                self.icon.title = new_title
                self._tray_title_cache = new_title
            except (OSError, RuntimeError, ValueError) as exc:
                logger.warning("Failed to update tray title: %s", exc)
        self._update_tray_menu()

    def _notify_agent(self, event: AgentNotificationEvent) -> None:
        self._notify_alert(event)

    def _notify_metered(self, event: MeteredAlertEvent) -> None:
        self._notify_alert(event)

    @staticmethod
    def _alert_dedup_key(event: Any) -> tuple[Any, ...]:
        if isinstance(event, AgentNotificationEvent):
            return ("agent", event.category, event.agent_id, event.is_subagent, event.session_key)
        if isinstance(event, MeteredAlertEvent):
            return ("metered", event.category, event.account_id)
        return ("quota", event.category, event.kind, getattr(event, "target_id", "") or getattr(event, "provider", ""))

    def _notify_alert(self, event: Any) -> None:
        """Quota alert channel: buffer and deliver on the Tk main thread."""
        key = self._alert_dedup_key(event)
        with self._alert_lock:
            self._pending_alerts = [
                queued for queued in self._pending_alerts
                if self._alert_dedup_key(queued) != key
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
