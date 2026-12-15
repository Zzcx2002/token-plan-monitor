"""Tray-command pump and per-second display tick for the Windows Tk UI."""
from __future__ import annotations

import logging
import queue
import tkinter as tk
from datetime import UTC, datetime
from typing import Any

from ..core.presentation import quota_display
from .controller_base import UiController
from .popup_agents import tick_popup_agent_clocks

logger = logging.getLogger(__name__)


class EventsController(UiController):
    """Drains the Tk event queue and drives clock-based display refreshes."""

    def _process_events(self) -> None:
        ui = self._ui
        ui._event_poll_after = None
        if ui._closing:
            return
        try:
            latest_state = latest_multi = latest_agent = latest_metered = None
            commands: list[tuple[str, Any]] = []
            while True:
                try:
                    command, payload = ui._events.get_nowait()
                except queue.Empty:
                    break
                if command == "exit":
                    ui.shutdown()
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
            ui._defer_hidden_popup = True
            try:
                if latest_multi is not None:
                    try:
                        if ui._multi_state_render_sig(latest_multi) != ui._last_rendered_multi_sig:
                            ui._render_multi_state(latest_multi)
                        if ui._settings_dialog is not None:
                            ui._settings_dialog.update_account_query(latest_multi)
                    except Exception:
                        logger.exception("Failed to render latest multi-plan state")
                elif latest_state is not None:
                    try:
                        ui._render_state(latest_state)
                        if ui._settings_dialog is not None:
                            ui._settings_dialog.update_account_query(latest_state)
                    except Exception:
                        logger.exception("Failed to render latest monitor state")
                if latest_agent is not None:
                    try:
                        ui._render_agents(latest_agent)
                    except Exception:
                        logger.exception("Failed to render latest agent activity")
                if latest_metered is not None:
                    try:
                        ui._render_metered(latest_metered)
                    except Exception:
                        logger.exception("Failed to render latest metered state")
            finally:
                ui._defer_hidden_popup = False
            for command, payload in commands:
                try:
                    if command == "show":
                        ui.show_popup()
                    elif command == "tray_menu":
                        ui.tray_ctrl._show_tray_menu(payload)
                    elif command == "metered_details":
                        ui.open_metered_details()
                    elif command == "history":
                        ui.open_history()
                    elif command == "refresh":
                        ui._request_refresh()
                    elif command == "quota-action":
                        ui._quota_action()
                    elif command == "metered_settings":
                        ui.open_settings("metered")
                    elif command == "settings":
                        ui.open_settings()
                    elif command == "toggle_widget" and ui.desktop_widget is not None:
                        ui.desktop_widget.set_visible(not ui.desktop_widget.visible)
                    elif command == "toggle_topmost" and ui.desktop_widget is not None:
                        ui.desktop_widget.toggle_topmost()
                    elif command == "toggle_agent_island":
                        ui._toggle_agent_island()
                    elif command == "display_change":
                        ui._reclamp_visible_windows()
                    elif command == "notify":
                        if ui.icon is not None and getattr(ui, "_tray_ready", True):
                            ui._flush_pending_alerts()
                    elif command == "tray_ready":
                        if ui.icon is not None and not ui._closing:
                            ui._tray_ready = True
                            ui._update_tray_icon()
                            ui._flush_pending_alerts()
                except Exception:
                    logger.exception("Failed to process tray command: %s", command)
            try:
                now = datetime.now(UTC)
                second = int(now.timestamp())
                if second != ui._display_second:
                    ui._display_second = second
                    display = quota_display(ui._state, now)
                    multi = getattr(ui, "_multi_state", None)
                    multi_changed = False
                    if (
                        multi is not None
                        and multi.has_multiple
                        and (getattr(ui, "_overview_mode", "single") == "all" or getattr(ui, "card_plan_mode", "single") == "stacked")
                    ):
                        multi_displays = tuple(quota_display(it, now) for it in multi.items)
                        if multi_displays != getattr(ui, "_multi_displays", None):
                            ui._multi_displays = multi_displays
                            multi_changed = True
                    if display != ui._display or multi_changed:
                        ui._defer_hidden_popup = True
                        try:
                            ui._render_state(ui._state, multi_state=multi)
                        finally:
                            ui._defer_hidden_popup = False
                    if getattr(ui, "agent_island", None) is not None:
                        ui.agent_island.tick_clock(now)
                    if ui._popup_overview_visible():
                        tick_popup_agent_clocks(ui, now)
                    elif getattr(ui, "_agent_snapshot", None) and getattr(ui._agent_snapshot, "sessions", ()):
                        ui._popup_dirty = True
            except Exception:
                logger.exception("Failed to refresh display clock")
            try:
                ui._drain_model_catalog()
                ui.codex_ctrl._drain_codex_model_catalog()
            except Exception:
                logger.exception("Failed to drain model catalog updates")
            if ui._settings_dialog is not None and getattr(ui._settings_dialog, "metered_panel", None) is not None:
                try:
                    ui._settings_dialog.metered_panel.drain_test_events()
                except Exception:
                    logger.exception("Failed to drain metered test updates")
        finally:
            if getattr(ui, "_instance", None) is not None and ui._instance.poll_raise_signal():
                ui.show_popup()
            if not ui._closing:
                ui._event_poll_after = ui.root.after(100, ui._process_events)

    def _popup_overview_visible(self) -> bool:
        ui = self._ui
        popup = getattr(ui, "popup", None)
        if popup is None:
            return False
        try:
            return bool(popup.winfo_exists() and popup.winfo_viewable()) and getattr(ui, "_active_view", "overview") == "overview"
        except tk.TclError:
            return False
