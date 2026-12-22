"""Tray-command pump and per-second display tick for the Windows Tk UI."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import queue
import sys
import time
import tkinter as tk
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from ..core.controller_base import UiController
from ..core.presentation import quota_display
from .popup_agents import tick_popup_agent_clocks
from .popup_dpi import apply_popup_dpi_change
from .resize_coordinator import WM_APP_WAKE, any_live_resizing, drain_pending_stage_b
from .ui_lifecycle import dispatch_ui_command, sync_token_views

logger = logging.getLogger(__name__)
_EVENT_FRAME_BUDGET_S = 0.009
_WM_PAINT = 0x000F
_WAKE_USER32: Any = None


def _wake_user32() -> Any:
    global _WAKE_USER32
    if _WAKE_USER32 is not None:
        return _WAKE_USER32
    win_dll = getattr(ctypes, "WinDLL", None)
    if sys.platform != "win32" or win_dll is None:
        return None
    try:
        dll = win_dll("user32", use_last_error=True)
        dll.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        dll.PostMessageW.restype = wintypes.BOOL
        _WAKE_USER32 = dll
    except (AttributeError, OSError):
        return None
    return _WAKE_USER32


class EventsController(UiController):
    """Drains the Tk event queue with frame budgeting and live-resize deferral."""

    def ensure_wake_sink(self) -> int:
        """Create a dedicated hidden 1x1 Tk Frame whose HWND wakes the Tk loop via WM_PAINT."""
        hwnd = int(getattr(self, "_wake_hwnd", 0) or 0)
        if hwnd:
            return hwnd
        root = getattr(self._ui, "root", None)
        if not isinstance(root, tk.Misc):
            return 0
        try:
            if not root.winfo_exists():
                return 0
            sink = tk.Frame(root, width=1, height=1, borderwidth=0, highlightthickness=0)
            sink.place(x=-10, y=-10, width=1, height=1)
            sink.bind("<Expose>", lambda _e: self.wake_now(), add=True)
            sink.bind("<Motion>", lambda _e: self.wake_now(), add=True)
            sink.bind("<Destroy>", self._on_wake_sink_destroy, add=True)
            sink.update_idletasks()
            hwnd = int(sink.winfo_id())
            self._wake_sink: tk.Frame | None = sink
            self._wake_hwnd = hwnd
            return hwnd
        except (tk.TclError, AttributeError, ValueError):
            return 0

    def _on_wake_sink_destroy(self, event: Any = None) -> None:
        sink = getattr(self, "_wake_sink", None)
        if event is None or getattr(event, "widget", None) in (None, sink):
            self._wake_hwnd = 0
            self._wake_sink = None

    def mark_wake_requested(self) -> None:
        """Pure-Python WNDPROC-safe wake hook (zero _tkinter calls); bridges WM_APP_WAKE to wake sink only."""
        self._wake_requested = True
        wake_hwnd = int(getattr(self, "_wake_hwnd", 0) or 0)
        if not wake_hwnd:
            return
        user32 = _wake_user32()
        if user32 is not None:
            with suppress(AttributeError, OSError):
                user32.PostMessageW(wake_hwnd, _WM_PAINT, 0, 0)

    def wake_now(self) -> None:
        """Schedule an immediate main-thread event pump tick (called on Tk main thread)."""
        ui = self._ui
        if getattr(ui, "_closing", False) or getattr(self, "_wake_pending", False):
            return
        root = getattr(ui, "root", None)
        if root is None:
            return
        pending = getattr(ui, "_event_poll_after", None)
        if pending is not None:
            with suppress(tk.TclError):
                root.after_cancel(pending)
            ui._event_poll_after = None
        self._wake_pending = True
        with suppress(tk.TclError):
            ui._event_poll_after = root.after(0, self._process_events)

    def post_wake(self) -> None:
        """Thread-safe and WNDPROC-safe Win32 PostMessageW wake (never calls _tkinter)."""
        self._wake_requested = True
        user32 = _wake_user32()
        if user32 is None:
            return
        wake_hwnd = int(getattr(self, "_wake_hwnd", 0) or 0)
        if wake_hwnd:
            with suppress(AttributeError, OSError):
                user32.PostMessageW(wake_hwnd, _WM_PAINT, 0, 0)
            return
        popup = getattr(self._ui, "popup", None)
        chrome = getattr(popup, "_chrome", None) if popup is not None else None
        hwnd = int(getattr(chrome, "hwnd", 0) or 0)
        if hwnd:
            with suppress(AttributeError, OSError):
                user32.PostMessageW(hwnd, WM_APP_WAKE, 0, 0)

    def _has_deferred_snapshots(self) -> bool:
        return any(
            getattr(self, attr, None) is not None
            for attr in ("_deferred_multi", "_deferred_state", "_deferred_agent", "_deferred_metered")
        )

    def _process_events(self) -> None:
        ui = self._ui
        ui._event_poll_after = None
        self._wake_pending = False
        self._wake_requested = False
        if ui._closing:
            return
        drain_pending_stage_b()
        t0 = time.perf_counter()
        budget_exceeded = False
        resizing = any_live_resizing()
        try:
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
                    self._deferred_multi = payload
                    self._deferred_state = None
                elif command == "state":
                    self._deferred_state = payload
                elif command == "agent":
                    self._deferred_agent = payload
                elif command == "metered":
                    self._deferred_metered = payload
                elif command in {"display_change", "notify", "tray_ready", "theme_change"}:
                    if not any(item[0] == command for item in commands):
                        commands.append((command, payload))
                elif command == "tray_menu":
                    commands = [item for item in commands if item[0] != "tray_menu"]
                    commands.append((command, payload))
                elif command == "dpi_change":
                    commands = [item for item in commands if item[0] != "dpi_change"]
                    commands.append((command, payload))
                else:
                    commands.append((command, payload))

            for command, payload in commands:
                try:
                    if command == "dpi_change":
                        popup = getattr(ui, "popup", None)
                        chrome = getattr(popup, "_chrome", None) if popup is not None else None
                        if chrome is not None:
                            chrome.sync_region(redraw=False)
                        apply_popup_dpi_change(ui, int(payload))
                    else:
                        dispatch_ui_command(ui, command, payload)
                except Exception:
                    logger.exception("Failed to process tray command: %s", command)

            resizing = any_live_resizing()
            if not resizing:
                ui._defer_hidden_popup = True
                try:
                    latest_multi = getattr(self, "_deferred_multi", None)
                    latest_state = getattr(self, "_deferred_state", None)
                    if latest_multi is not None:
                        self._deferred_multi = None
                        try:
                            if ui._multi_state_render_sig(latest_multi) != ui._last_rendered_multi_sig:
                                ui._render_multi_state(latest_multi)
                            if ui._settings_dialog is not None:
                                ui._settings_dialog.update_account_query(latest_multi)
                        except Exception:
                            logger.exception("Failed to render latest multi-plan state")
                    elif latest_state is not None:
                        self._deferred_state = None
                        try:
                            ui._render_state(latest_state)
                            if ui._settings_dialog is not None:
                                ui._settings_dialog.update_account_query(latest_state)
                        except Exception:
                            logger.exception("Failed to render latest monitor state")
                    if (time.perf_counter() - t0) >= _EVENT_FRAME_BUDGET_S:
                        budget_exceeded = True
                    elif (latest_agent := getattr(self, "_deferred_agent", None)) is not None:
                        self._deferred_agent = None
                        try:
                            ui._render_agents(latest_agent)
                        except Exception:
                            logger.exception("Failed to render latest agent activity")
                    if not budget_exceeded and (time.perf_counter() - t0) >= _EVENT_FRAME_BUDGET_S:
                        budget_exceeded = True
                    elif not budget_exceeded and (latest_metered := getattr(self, "_deferred_metered", None)) is not None:
                        self._deferred_metered = None
                        try:
                            ui._render_metered(latest_metered)
                        except Exception:
                            logger.exception("Failed to render latest metered state")
                finally:
                    ui._defer_hidden_popup = False

            if not resizing and not budget_exceeded and (time.perf_counter() - t0) < _EVENT_FRAME_BUDGET_S:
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
                        sync_token_views(ui, now=now, tick=True)
                        if self._popup_overview_visible():
                            tick_popup_agent_clocks(ui, now)
                        elif getattr(ui, "_agent_snapshot", None) and getattr(ui._agent_snapshot, "sessions", ()):
                            ui._popup_dirty = True
                except Exception:
                    logger.exception("Failed to refresh display clock")
                try:
                    ui.claude_ctrl._drain_model_catalog()
                except Exception:
                    logger.exception("Failed to drain Claude model catalog updates")
                try:
                    ui.codex_ctrl._drain_codex_model_catalog()
                except Exception:
                    logger.exception("Failed to drain Codex model catalog updates")
                try:
                    ui.hookup_ctrl.drain_model_catalog()
                except Exception:
                    logger.exception("Failed to drain generic hookup model catalog updates")
                if ui._settings_dialog is not None and getattr(ui._settings_dialog, "metered_panel", None) is not None:
                    try:
                        ui._settings_dialog.metered_panel.drain_test_events()
                    except Exception:
                        logger.exception("Failed to drain metered test updates")
            elif not resizing:
                budget_exceeded = True
        finally:
            try:
                if getattr(ui, "_instance", None) is not None and ui._instance.poll_raise_signal():
                    ui.show_popup()
            except Exception:
                logger.exception("Failed to handle raise signal")
            if not ui._closing and ui._event_poll_after is None:
                fast = budget_exceeded or getattr(self, "_wake_requested", False) or (self._has_deferred_snapshots() and not resizing)
                delay_ms = 16 if fast else 100
                with suppress(tk.TclError):
                    ui._event_poll_after = ui.root.after(delay_ms, self._process_events)

    def _popup_overview_visible(self) -> bool:
        ui = self._ui
        popup = getattr(ui, "popup", None)
        if popup is None:
            return False
        try:
            return bool(popup.winfo_exists() and popup.winfo_viewable()) and getattr(ui, "_active_view", "overview") == "overview"
        except tk.TclError:
            return False
