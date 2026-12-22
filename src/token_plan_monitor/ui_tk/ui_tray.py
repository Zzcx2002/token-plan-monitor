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

try:
    import pystray
except ModuleNotFoundError:  # pragma: no cover - non-Windows / headless CI without pystray
    pystray = None  # type: ignore[assignment]

from ..agent.activity import AgentNotificationEvent
from ..agent.presentation import agent_hover_line, agent_menu_lines, agent_notification_copy
from ..core.assets import make_tray_icon
from ..core.controller_base import UiController
from ..core.models import APP_DISPLAY_TITLE, provider_label
from ..core.plan_presentation import (
    aggregate_tray_tone,
    multi_plan_hover_summary,
    multi_plan_menu_lines,
)
from ..core.presentation import (
    alert_notification,
    menu_context_line,
    tray_tooltip,
    truncate_utf16,
)
from ..metered.alerts import MeteredAlertEvent
from ..metered.presentation import metered_alert_notification, metered_menu_lines
from .card_hover import build_menu_summary_header
from .popup_menu import FloatingMenu, MenuAction, MenuEntry, MenuSeparator
from .popup_plans import (
    build_metered_card_menu_items,
    build_plan_menu_items,
    primary_quota_menu_action,
    wrap_multi_state,
)
from .resize_coordinator import WM_APP_WAKE

logger = logging.getLogger(__name__)
_WM_RBUTTONUP = 0x0205
_WM_PAINT = 0x000F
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
        dll.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        dll.PostMessageW.restype = wintypes.BOOL
        _TRAY_USER32 = dll
    except (AttributeError, OSError):
        return None
    return _TRAY_USER32


if pystray is not None:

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

else:  # pragma: no cover - non-Windows / headless CI without pystray
    _CustomMenuTrayIcon = None  # type: ignore[assignment,misc]


class TrayController(UiController):
    def _active_agent_snapshot(self) -> Any:
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is not None and not prefs.enabled:
            return None
        return getattr(self._ui, "_agent_snapshot", None)

    def _current_multi_state(self) -> Any:
        multi = getattr(self._ui, "_multi_state", None)
        if multi is not None:
            return multi
        return wrap_multi_state(getattr(self._ui, "monitor", None), self._ui._state)

    def _primary_quota_action(self, multi_state: Any = None) -> tuple[str, str, bool]:
        if getattr(self._ui, "view_mode", "plan") == "metered":
            m_state = getattr(self._ui, "_metered_state", None)
            has_accounts = bool(m_state is not None and getattr(m_state, "accounts", ()))
            if not has_accounts:
                return ("配置按量 API", "settings", True)
            if bool(getattr(m_state, "is_refreshing", False)):
                return ("刷新中…", "refresh", False)
            return ("刷新按量数据", "refresh", True)
        multi = self._current_multi_state() if multi_state is None else multi_state
        overview_mode = getattr(self._ui, "_overview_mode", multi.overview_mode if multi is not None else "single")
        return primary_quota_menu_action(self._ui._display, multi, overview_mode=overview_mode)

    def _tray_tooltip_text(self, multi_state: Any, agent_snap: Any) -> str:
        agent_line = agent_hover_line(agent_snap)
        if multi_state is not None and multi_state.has_multiple:
            return truncate_utf16(multi_plan_hover_summary(multi_state, agent_line=agent_line), 127)
        return tray_tooltip(self._ui._state, self._ui._display, agent_line=agent_line)

    def _tray_icon_for(self, tone: str, agent_activity: str = "none") -> Any:
        key = (tone, agent_activity) if agent_activity != "none" else tone
        icon = self._ui._tray_icons.get(key)
        if icon is None:
            icon = (
                make_tray_icon(tone)
                if agent_activity == "none"
                else make_tray_icon(tone, agent_activity=agent_activity)
            )
            self._ui._tray_icons[key] = icon
        return icon

    def _build_tray_icon(self) -> Any:
        if pystray is None or _CustomMenuTrayIcon is None:
            raise RuntimeError("pystray is required to create the tray icon")
        return _CustomMenuTrayIcon(
            "token-plan-monitor",
            self._tray_icon_for("unconfigured", "none"),
            APP_DISPLAY_TITLE,
            menu=pystray.Menu(
                pystray.MenuItem("打开详细用量", self._tray_command("show"), default=True),
            ),
            on_right_click=self._on_tray_right_click,
        )

    def _wake_main_thread(self) -> None:
        """Wake the Tk event pump from the pystray thread via Win32 PostMessageW (never event_generate)."""
        user32 = _tray_user32()
        if user32 is None:
            return
        events_ctrl = getattr(self._ui, "events_ctrl", None)
        wake_hwnd = int(getattr(events_ctrl, "_wake_hwnd", 0) or getattr(self._ui, "_wake_hwnd", 0) or 0)
        if wake_hwnd:
            try:
                user32.PostMessageW(wake_hwnd, _WM_PAINT, 0, 0)
            except (AttributeError, OSError):
                pass
            return
        popup = getattr(self._ui, "popup", None)
        chrome = getattr(popup, "_chrome", None) if popup is not None else None
        hwnd = int(getattr(chrome, "hwnd", 0) or 0)
        if not hwnd:
            return
        try:
            user32.PostMessageW(hwnd, WM_APP_WAKE, 0, 0)
        except (AttributeError, OSError):
            pass

    def _on_tray_right_click(self, anchor: tuple[int, int] | None) -> None:
        self._ui._events.put(("tray_menu", anchor))
        self._wake_main_thread()

    def _show_tray_menu(self, anchor: tuple[int, int] | None = None) -> None:
        if getattr(self._ui, "_closing", False):
            return
        if anchor is None:
            ax = self._ui.root.winfo_pointerx()
            ay = self._ui.root.winfo_pointery()
        else:
            ax, ay = anchor
        agent_snap = self._active_agent_snapshot()
        agent_prefs = getattr(self._ui, "agent_preferences", None)
        multi_state = self._current_multi_state()
        header = build_menu_summary_header(
            self._ui._state,
            self._ui._display,
            metered_state=getattr(self._ui, "_metered_state", None),
            agent_snapshot=agent_snap,
            multi_state=multi_state,
            on_click=self._ui.show_popup,
        )
        widget_visible = self._ui.desktop_widget.visible if self._ui.desktop_widget else True
        widget_topmost = self._ui.desktop_widget.topmost if self._ui.desktop_widget else True
        island_visible = agent_prefs.show_floating_island if agent_prefs is not None else True
        card_mode = getattr(self._ui, "card_plan_mode", "single")
        action_label, action_icon, action_enabled = self._primary_quota_action(multi_state)
        items: list[MenuEntry] = [
            MenuAction("打开详细用量", self._ui.show_popup, icon="details", primary=True),
            MenuAction("按量监控", self._ui.open_metered_details, icon="metered"),
            MenuAction("用量历史", self._ui.open_history, icon="history"),
            MenuAction("Token 统计", getattr(self._ui, "open_token_stats", lambda: None), icon="metered"),
            MenuAction(
                action_label,
                self._ui.popup_ctrl._quota_action,
                icon=action_icon,
                enabled=action_enabled,
            ),
        ]
        items.extend(
            build_plan_menu_items(
                multi_state,
                on_select_plan=getattr(self._ui, "select_plan_target", None),
                card_plan_mode=card_mode,
                on_toggle_card_mode=(
                    (lambda: self._ui.set_card_plan_mode("single" if card_mode == "stacked" else "stacked"))
                    if hasattr(self._ui, "set_card_plan_mode")
                    else None
                ),
            )
        )
        metered_mode = getattr(self._ui, "card_metered_mode", "stacked")
        metered_menu = build_metered_card_menu_items(
            getattr(self._ui, "_metered_state", None),
            card_metered_mode=metered_mode,
            on_toggle_card_metered_mode=(
                (lambda: self._ui.set_card_metered_mode("summary" if metered_mode == "stacked" else "stacked"))
                if hasattr(self._ui, "set_card_metered_mode")
                else None
            ),
        )
        if metered_menu:
            if not (multi_state is not None and multi_state.has_multiple):
                items.append(MenuSeparator())
            items.extend(metered_menu)
        items.extend([
            MenuSeparator(),
            MenuAction(
                "桌面卡片",
                lambda: self._ui._events.put(("toggle_widget", None)),
                icon="card",
                checked=widget_visible,
            ),
            MenuAction(
                "Agent 悬浮胶囊",
                lambda: self._ui._events.put(("toggle_agent_island", None)),
                icon="island",
                checked=island_visible,
            ),
            MenuAction(
                "卡片置顶",
                lambda: self._ui._events.put(("toggle_topmost", None)),
                icon="pin",
                checked=widget_topmost,
            ),
            MenuSeparator(),
            MenuAction("按量设置", lambda: self._ui.open_settings("metered"), icon="tune"),
            MenuAction("设置", self._ui.open_settings, icon="settings"),
            MenuSeparator(),
            MenuAction("退出", self._ui.shutdown, icon="exit", danger=True),
        ])
        menu = FloatingMenu(
            self._ui.root,
            colors=self._ui.colors,
            font_family=self._ui.font_family,
            items=items,
            header=header,
            min_width=252,
        )
        self._ui._tray_popup_menu = menu
        menu.popup(ax, ay, align_x="right", align_y="above")

    def _on_widget_preferences_changed(self) -> None:
        self._update_tray_menu()

    def _update_tray_menu(self) -> None:
        if (
            self._ui.icon is None
            or not getattr(self._ui, "_tray_ready", True)
            or (_CustomMenuTrayIcon is not None and isinstance(self._ui.icon, _CustomMenuTrayIcon))
            or FloatingMenu.active() is not None
        ):
            return
        agent_snap = self._active_agent_snapshot()
        agent_prefs = getattr(self._ui, "agent_preferences", None)
        multi_state = self._current_multi_state()
        m_state = getattr(self._ui, "_metered_state", None)
        action_label, _, action_enabled = self._primary_quota_action(multi_state)
        key = (
            self._tray_tooltip_text(multi_state, agent_snap),
            menu_context_line(self._ui._state, self._ui._display),
            tuple(multi_plan_menu_lines(multi_state))
            if (multi_state is not None and multi_state.has_multiple)
            else (),
            agent_menu_lines(agent_snap) if agent_snap is not None else (),
            metered_menu_lines(m_state) if m_state is not None else (),
            action_label,
            action_enabled,
            self._ui.desktop_widget.visible if self._ui.desktop_widget else True,
            self._ui.desktop_widget.topmost if self._ui.desktop_widget else True,
            agent_prefs.show_floating_island if agent_prefs is not None else True,
            getattr(self._ui, "card_plan_mode", "single"),
            multi_state.active_target_id if multi_state is not None else "",
        )
        if key != getattr(self._ui, "_menu_key", None):
            self._ui._menu_key = key
            if self._use_async_shell(self._ui.icon):
                self._enqueue_shell_update(self._ui.icon, update_menu=True)
                return
            update_menu = getattr(self._ui.icon, "update_menu", None)
            if callable(update_menu):
                try:
                    update_menu()
                except (OSError, RuntimeError, ValueError) as exc:
                    logger.warning("Failed to update tray menu: %s", exc)

    def _tray_command(self, command: str) -> Any:
        def callback(icon: Any = None, item: Any = None) -> None:
            self._ui._events.put((command, None))
            self._wake_main_thread()

        return callback

    def _use_async_shell(self, icon: Any) -> bool:
        override = getattr(self._ui, "_tray_async_shell", None)
        if override is not None:
            return bool(override)
        return pystray is not None and isinstance(icon, pystray.Icon)

    def _ensure_shell_worker(self) -> None:
        lock = getattr(self, "_shell_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._shell_lock = lock
            self._shell_cond = threading.Condition(lock)
            self._shell_stop = False
            self._shell_pending: dict[str, Any] = {}
            self._shell_alerts: list[tuple[Any, Any]] = []
            self._shell_thread: threading.Thread | None = None
        with lock:
            self._shell_stop = False
            if self._shell_thread is None or not self._shell_thread.is_alive():
                self._shell_thread = threading.Thread(
                    target=self._shell_worker_loop, name="tray-shell-rpc", daemon=True
                )
                self._shell_thread.start()

    def _stop_shell_worker(self) -> None:
        lock = getattr(self, "_shell_lock", None)
        if lock is None:
            return
        with lock:
            self._shell_stop = True
            self._shell_pending.clear()
            self._shell_alerts.clear()
            self._shell_cond.notify_all()
            thread = self._shell_thread
        if thread is not None and thread is not threading.current_thread():
            try:
                thread.join(timeout=0.5)
            except Exception:
                pass

    def _enqueue_shell_update(self, target_icon: Any, /, **updates: Any) -> None:
        self._ensure_shell_worker()
        with self._shell_lock:
            self._shell_pending["__icon__"] = target_icon
            self._shell_pending.update(updates)
            self._shell_cond.notify()

    def _enqueue_shell_alerts(self, icon: Any, events: list[Any]) -> None:
        self._ensure_shell_worker()
        with self._shell_lock:
            for ev in events:
                self._shell_alerts.append((icon, ev))
            if len(self._shell_alerts) > 16:
                self._shell_alerts = self._shell_alerts[-16:]
            self._shell_cond.notify()

    def _shell_worker_loop(self) -> None:
        while True:
            with self._shell_lock:
                while not self._shell_stop and not self._shell_pending and not self._shell_alerts:
                    self._shell_cond.wait(timeout=1.0)
                if self._shell_stop:
                    return
                batch = dict(self._shell_pending)
                self._shell_pending.clear()
                alerts = list(self._shell_alerts)
                self._shell_alerts.clear()
            icon = batch.pop("__icon__", None)
            if icon is not None:
                if "icon" in batch:
                    try:
                        icon.icon = batch["icon"]
                    except (OSError, RuntimeError, ValueError) as exc:
                        logger.warning("Failed to update tray icon: %s", exc)
                if "title" in batch:
                    try:
                        icon.title = batch["title"]
                    except (OSError, RuntimeError, ValueError) as exc:
                        logger.warning("Failed to update tray title: %s", exc)
                if batch.get("update_menu"):
                    update_menu = getattr(icon, "update_menu", None)
                    if callable(update_menu):
                        try:
                            update_menu()
                        except (OSError, RuntimeError, ValueError) as exc:
                            logger.warning("Failed to update tray menu: %s", exc)
            for alert_icon, ev in alerts:
                self._deliver_alert(alert_icon, ev)

    def _start_tray_icon(self, icon: Any) -> None:
        thread = threading.Thread(
            target=icon.run,
            kwargs={"setup": self._on_tray_setup},
            name="tray-icon",
            daemon=True,
        )
        self._ui._tray_thread = thread
        thread.start()

    def _on_tray_setup(self, icon: Any) -> None:
        with self._ui._alert_lock:
            active = not self._ui._closing and self._ui.icon is icon
        if not active:
            try:
                icon.stop()
            except Exception:
                # Teardown best-effort: tray icon backend may already be stopped.
                pass
            return
        icon.visible = True
        self._ui._events.put(("tray_ready", None))
        self._wake_main_thread()

    def _stop_tray_icon(self) -> None:
        self._stop_shell_worker()
        FloatingMenu.close_active()
        self._ui._tray_popup_menu = None
        with self._ui._alert_lock:
            icon = self._ui.icon
            tray_thread = getattr(self._ui, "_tray_thread", None) or getattr(icon, "_thread", None)
            self._ui.icon = None
            self._ui._tray_thread = None
            self._ui._tray_ready = False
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
                # Teardown best-effort: tray thread may already be dead or unstarted.
                pass
        setup_thread = getattr(icon, "_setup_thread", None)
        if setup_thread is not None and setup_thread is not threading.current_thread():
            try:
                setup_thread.join(timeout=1.0)
            except Exception:
                # Teardown best-effort: setup thread may already have exited.
                pass
        if hasattr(icon, "_menu"):
            icon._menu = None

    def _update_tray_icon(self) -> None:
        icon = self._ui.icon
        if icon is None or not getattr(self._ui, "_tray_ready", True):
            return
        agent_snap = self._active_agent_snapshot()
        multi_state = self._current_multi_state()
        activity = agent_snap.tray_activity if agent_snap is not None else "none"
        tone = aggregate_tray_tone(multi_state) if (multi_state is not None and multi_state.has_multiple) else self._ui._display.tone
        key = (tone, activity)
        pending_shell: dict[str, Any] = {}
        if key != getattr(self._ui, "_icon_key", None):
            new_img = self._tray_icon_for(tone, activity)
            if self._use_async_shell(icon):
                pending_shell["icon"] = new_img
                self._ui._icon_key = key
            else:
                try:
                    icon.icon = new_img
                    self._ui._icon_key = key
                except (OSError, RuntimeError, ValueError) as exc:
                    logger.warning("Failed to update tray icon: %s", exc)
        new_title = self._tray_tooltip_text(multi_state, agent_snap)
        if new_title != getattr(self._ui, "_tray_title_cache", None):
            if self._use_async_shell(icon):
                pending_shell["title"] = new_title
                self._ui._tray_title_cache = new_title
            else:
                try:
                    icon.title = new_title
                    self._ui._tray_title_cache = new_title
                except (OSError, RuntimeError, ValueError) as exc:
                    logger.warning("Failed to update tray title: %s", exc)
        if pending_shell:
            self._enqueue_shell_update(icon, **pending_shell)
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
        with self._ui._alert_lock:
            self._ui._pending_alerts = [
                queued for queued in self._ui._pending_alerts
                if self._alert_dedup_key(queued) != key
            ]
            self._ui._pending_alerts.append(event)
            if len(self._ui._pending_alerts) > 8:
                self._ui._pending_alerts = self._ui._pending_alerts[-8:]
        self._ui._events.put(("notify", None))
        self._wake_main_thread()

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
        with self._ui._alert_lock:
            icon = self._ui.icon
            if icon is None or not getattr(self._ui, "_tray_ready", True) or not self._ui._pending_alerts:
                return
            pending = self._ui._pending_alerts
            self._ui._pending_alerts = []
        if self._use_async_shell(icon):
            self._enqueue_shell_alerts(icon, pending)
            return
        for event in pending:
            self._deliver_alert(icon, event)
