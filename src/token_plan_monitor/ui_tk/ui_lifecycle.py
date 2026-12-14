"""Lifecycle helpers (settings, history, shutdown) delegated from MonitorUI."""
from __future__ import annotations

import gc
import logging
import tkinter as tk
from typing import Any

logger = logging.getLogger(__name__)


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
