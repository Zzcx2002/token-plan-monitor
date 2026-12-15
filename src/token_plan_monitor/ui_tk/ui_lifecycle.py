"""Lifecycle helpers (settings, history, shutdown) delegated from MonitorUI."""
from __future__ import annotations

import gc
import logging
import tkinter as tk
from datetime import datetime
from typing import Any

from ..metered.token_stats import build_token_island_summary

logger = logging.getLogger(__name__)

MAIN_VIEW_MINIMUMS: dict[str, tuple[int, int]] = {
    "overview": (360, 340),
    "tokens": (520, 440),
    "history": (480, 420),
    "settings": (600, 340),
}


def main_view_titles(app: Any) -> dict[str, str]:
    history_title = (
        "按量用量历史"
        if getattr(app, "view_mode", "plan") == "metered"
        else f"{app._state.provider_label} · 用量历史"
    )
    return {
        "overview": "订阅用量",
        "tokens": "Token 用量统计",
        "history": history_title,
        "settings": "设置",
    }


def open_settings_dialog(
    app: Any,
    settings_cls: type[Any],
    page: str | None = None,
    *,
    activate: bool = True,
) -> None:
    popup = getattr(app, "popup", None)
    embedded_host = (
        popup is not None
        and getattr(app, "_settings_frame", None) is not None
        and popup.winfo_exists()
    )
    dialog = app._settings_dialog
    if dialog is not None and dialog.window is not None and dialog.window.winfo_exists():
        if page:
            dialog.show_page(page)
        if embedded_host:
            app._show_main_view(
                "settings",
                show_window=(activate or not popup.winfo_viewable()),
                activate=activate,
            )
        else:
            dialog.focus()
        if page == "account":
            dialog.focus_account()
        return
    app._settings_dialog = app.settings_window = app.settings_body = None
    dialog = settings_cls(app)
    try:
        if embedded_host:
            app._fit_popup()
            window = dialog.open(page or "account", container=app._settings_frame, host_window=app.popup)
        else:
            window = dialog.open(page or "account")
    except Exception:
        logger.exception("Failed to open settings dialog")
        dialog.close(return_to_overview=False) if embedded_host else dialog.close()
        raise
    app._settings_dialog, app.settings_window, app.settings_body = dialog, window, dialog.body
    if embedded_host:
        app._show_main_view(
            "settings",
            show_window=(activate or not popup.winfo_viewable()),
            activate=activate,
        )


def open_history_window(app: Any, history_cls: type[Any], *, activate: bool = True) -> None:
    popup = getattr(app, "popup", None)
    embedded_host = (
        popup is not None
        and getattr(app, "_history_frame", None) is not None
        and popup.winfo_exists()
    )
    if app.history is not None and app.history.window is not None and app.history.window.winfo_exists():
        if embedded_host:
            if getattr(app, "view_mode", "plan") == "metered":
                app.history.render_metered(app._metered_state)
            else:
                if hasattr(app.history, "set_multi_state"):
                    app.history.set_multi_state(app._multi_state)
                app.history.render(app._state)
            app._show_main_view(
                "history",
                show_window=(activate or not popup.winfo_viewable()),
                activate=activate,
            )
        else:
            app.history.focus()
        return
    window = history_cls(app)
    app.history = window
    if embedded_host:
        app._fit_popup()
        window.open(app._state, container=app._history_frame, host_window=app.popup, defer_render=True)
        app._show_main_view(
            "history",
            show_window=(activate or not popup.winfo_viewable()),
            activate=activate,
            before_flush=lambda: (
                window.render_metered(app._metered_state)
                if getattr(app, "view_mode", "plan") == "metered"
                else window.render(app._state)
            ),
        )
    else:
        window.open(app._state)


def open_token_stats_view(
    app: Any,
    view_cls: type[Any],
    *,
    activate: bool = True,
    model_filter: str | None = None,
) -> None:
    popup = getattr(app, "popup", None)
    embedded_host = (
        popup is not None
        and getattr(app, "_tokens_frame", None) is not None
        and popup.winfo_exists()
    )
    if not embedded_host:
        return
    view = getattr(app, "token_stats_view", None)
    if view is not None and view.winfo_exists():
        if model_filter is not None:
            view.focus_model(model_filter, toggle=False)
        else:
            view.update_state(app._metered_state)
        app._show_main_view(
            "tokens",
            show_window=(activate or not popup.winfo_viewable()),
            activate=activate,
        )
        return
    view = view_cls(app)
    app.token_stats_view = view
    app._fit_popup()
    view.open(
        app._metered_state,
        container=app._tokens_frame,
        host_window=app.popup,
        defer_render=True,
        model_filter=model_filter,
    )
    app._show_main_view(
        "tokens",
        show_window=(activate or not popup.winfo_viewable()),
        activate=activate,
        before_flush=lambda: view.update_state(app._metered_state),
    )


def sync_token_views(app: Any, *, now: datetime | None = None, tick: bool = False) -> None:
    """Push latest metered state or 1s clock ticks to TokenStatsView and Agent Island."""
    view = getattr(app, "token_stats_view", None)
    if view is not None and view.winfo_exists() and getattr(app, "_active_view", None) == "tokens":
        if not tick:
            view.update_state(app._metered_state, now=now)
        else:
            popup = getattr(app, "popup", None)
            popup_visible = False
            if popup is not None:
                try:
                    popup_visible = bool(popup.winfo_exists() and popup.winfo_viewable())
                except tk.TclError:
                    popup_visible = False
            if popup_visible and view.needs_clock_tick(now):
                view.tick_clock(now)
    island = getattr(app, "agent_island", None)
    if island is not None and hasattr(island, "update_token_summary"):
        if tick:
            if not getattr(island, "_visible", False):
                return
            if hasattr(island, "needs_token_clock_tick") and not island.needs_token_clock_tick(now):
                return
        sess_at = getattr(getattr(app, "runtime", None), "session_started_at", None)
        island.update_token_summary(
            build_token_island_summary(app._metered_state, now=now, session_started_at=sess_at)
        )


def dispatch_ui_command(app: Any, command: str, payload: Any) -> None:
    """Dispatch a single queued UI command from MonitorUI._process_events."""
    if command == "show":
        app.show_popup()
    elif command == "tray_menu":
        app.tray_ctrl._show_tray_menu(payload)
    elif command == "metered_details":
        app.open_metered_details()
    elif command == "history":
        app.open_history()
    elif command == "token_stats":
        app.open_token_stats(model_filter=payload)
    elif command == "refresh":
        app._request_refresh()
    elif command == "quota-action":
        app._quota_action()
    elif command == "metered_settings":
        app.open_settings("metered")
    elif command == "settings":
        app.open_settings()
    elif command == "toggle_widget" and app.desktop_widget is not None:
        app.desktop_widget.set_visible(not app.desktop_widget.visible)
    elif command == "toggle_topmost" and app.desktop_widget is not None:
        app.desktop_widget.toggle_topmost()
    elif command == "toggle_agent_island":
        app._toggle_agent_island()
    elif command == "display_change":
        app._reclamp_visible_windows()
    elif command == "notify":
        if app.icon is not None and getattr(app, "_tray_ready", True):
            app._flush_pending_alerts()
    elif command == "tray_ready":
        if app.icon is not None and not app._closing:
            app._tray_ready = True
            app._update_tray_icon()
            app._flush_pending_alerts()


def shutdown_monitor_ui(app: Any) -> None:
    if app._closing:
        return
    app._closing = True
    app._claude_key_drafts.clear()
    app._claude_drafts.clear()
    app._pending_claude_writes.clear()
    if hasattr(app, "_codex_key_drafts"):
        app._codex_key_drafts.clear()
    if hasattr(app, "_codex_drafts"):
        app._codex_drafts.clear()
    if hasattr(app, "_pending_codex_writes"):
        app._pending_codex_writes.clear()
    for handle_attr in ("_theme_poll_after", "_event_poll_after", "_startup_settings_after"):
        handle = getattr(app, handle_attr, None)
        if handle is not None:
            try:
                app.root.after_cancel(handle)
            except tk.TclError:
                pass
            setattr(app, handle_attr, None)
    history_window = app.history.window if app.history is not None else None
    seen_windows: set[int] = set()
    for window in (app.popup, app.settings_window, history_window):
        if window is not None and window.winfo_exists() and id(window) not in seen_windows:
            seen_windows.add(id(window))
            controller = getattr(window, "_geometry", None) or getattr(app, "popup_geometry", None)
            if controller:
                controller.flush()
    if hasattr(app, "runtime") and app.runtime is not None:
        app.runtime.stop_all()
    else:
        for mon, attrs in (
            (app.monitor, ("on_state", "on_multi_state", "notifier")),
            (getattr(app, "agent_monitor", None), ("on_snapshot", "on_notify")),
            (getattr(app, "metered_monitor", None), ("on_state", "on_alert")),
        ):
            if mon is not None:
                for attr in attrs:
                    if hasattr(mon, attr):
                        setattr(mon, attr, None)
                mon.stop()
    app._stop_tray_icon()
    if app._settings_dialog is not None:
        app._settings_dialog.close(commit=False, return_to_overview=False)
    if app.history is not None:
        app.history.close(return_to_overview=False)
    if getattr(app, "token_stats_view", None) is not None:
        app.token_stats_view.close(return_to_overview=False)
        app.token_stats_view = None
    if app.desktop_widget is not None:
        app.desktop_widget.close()
    if app.agent_island is not None:
        app.agent_island.close()
    if app.popup is not None:
        try:
            if app.popup.winfo_exists():
                app.popup.destroy()
        except tk.TclError:
            pass
        app.popup = None
    gc.collect()
    try:
        app.root.destroy()
    except tk.TclError:
        pass
