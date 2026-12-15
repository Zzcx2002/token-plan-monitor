"""Lifecycle helpers (startup, settings, history, shutdown) delegated from MonitorUI."""
from __future__ import annotations

import gc
import logging
import tkinter as tk
from dataclasses import replace
from typing import Any

from .agent_island import AgentIslandWindow
from .controller_base import UiController
from .desktop_widget import DesktopWidget
from .popup_plans import wrap_multi_state

logger = logging.getLogger(__name__)


def maybe_open_first_run_settings(app: Any, *, delay_ms: int = 0) -> None:
    """Open Settings once after initial hydration if no plans or metered accounts are configured."""
    if getattr(app, "_first_run_checked", False):
        return
    items = app._multi_state.items if app._multi_state is not None else ()
    if not items or not any(item.status != "empty" for item in items):
        return
    app._first_run_checked = True
    if app._should_auto_open_settings_on_startup():
        if delay_ms > 0 and getattr(app, "root", None) is not None:
            app._startup_settings_after = app.root.after(delay_ms, app.open_settings)
        else:
            app.open_settings()


def should_auto_open_settings_on_startup(app: Any) -> bool:
    storage = getattr(app, "storage", None)
    widget = getattr(app, "desktop_widget", None)
    widget_prefs = getattr(widget, "preferences", None) or getattr(widget, "_preferences", None)
    if widget_prefs is None and storage is not None:
        widget_prefs = storage.load_widget_preferences()
    if widget_prefs is not None and widget_prefs.onboarding_dismissed:
        return False
    agent_prefs = getattr(app, "agent_preferences", None)
    agents_path = getattr(storage, "agents_path", None) if storage is not None else None
    if agents_path is not None and agents_path.exists() and agent_prefs is not None and agent_prefs.enabled:
        return False
    items = app._multi_state.items if app._multi_state is not None else ()
    all_plans_unconfigured = (
        all(item.status == "unconfigured" for item in items)
        if items
        else app._state.status == "unconfigured"
    )
    return all_plans_unconfigured and not app._metered_state.accounts


def dismiss_onboarding(app: Any) -> None:
    """Persist the onboarding dismissal; callable on lightweight namespace hosts."""
    widget = getattr(app, "desktop_widget", None)
    prefs = (
        getattr(widget, "preferences", None)
        or getattr(widget, "_preferences", None)
        or app.storage.load_widget_preferences()
    )
    if not prefs.onboarding_dismissed:
        updated = replace(prefs, onboarding_dismissed=True)
        mark = getattr(widget, "mark_onboarding_dismissed", None)
        if callable(mark):
            mark()
        app.storage.save_widget_preferences(updated)


class LifecycleController(UiController):
    """Startup, window construction, onboarding, and teardown for the Tk app."""

    def run(self) -> None:
        ui = self._ui
        try:
            ui.runtime.start_all()
            ui._state = ui.monitor.get_state()
            ui._multi_state = wrap_multi_state(ui.monitor, ui._state)
            ui._overview_mode = ui._multi_state.overview_mode
            ui._state = ui._multi_state.active_state or ui._state
            ui._agent_snapshot = ui.agent_monitor.get_snapshot()
            ui._metered_state = ui.metered_monitor.get_state()
            ui._create_popup()
            ui._create_desktop_widget()
            ui._create_agent_island()
            ui._render_multi_state(ui._multi_state)
            ui._render_agents(ui._agent_snapshot)
            ui._render_metered(ui._metered_state)
            ui._tray_ready = False
            icon = ui.tray_ctrl._build_tray_icon()
            with ui._alert_lock:
                ui.icon = icon
            ui._icon_key = ("unconfigured", "none")
            ui._start_tray_icon(icon)
            ui._event_poll_after = ui.root.after(100, ui._process_events)
            ui._maybe_open_first_run_settings(delay_ms=200)
            ui.root.mainloop()
        finally:
            ui.shutdown()

    def dismiss_onboarding(self) -> None:
        dismiss_onboarding(self._ui)

    def _create_agent_island(self) -> None:
        ui = self._ui
        ui.agent_island = AgentIslandWindow(
            ui.root, colors=ui.colors, font_family=ui.font_family,
            on_open=ui.show_popup, on_save_position=self._save_agent_island_position,
            initial_pos=(ui.agent_preferences.island_x, ui.agent_preferences.island_y),
            on_open_settings=lambda: ui.open_settings("agents"), on_hide=self._toggle_agent_island,
        )

    def _save_agent_island_position(self, x: int | None, y: int | None) -> None:
        ui = self._ui
        ui.agent_preferences = replace(ui.agent_preferences, island_x=x, island_y=y)
        try:
            ui.storage.save_agent_preferences(ui.agent_preferences)
        except Exception:
            pass

    def _toggle_agent_island(self) -> None:
        ui = self._ui
        want_show = not ui.agent_preferences.show_floating_island
        want_enabled = True if (want_show and not ui.agent_preferences.enabled) else ui.agent_preferences.enabled
        ui.agent_preferences = replace(
            ui.agent_preferences,
            enabled=want_enabled,
            show_floating_island=want_show,
        )
        try:
            ui.storage.save_agent_preferences(ui.agent_preferences)
        except Exception:
            pass
        ui.agent_monitor.update_preferences(ui.agent_preferences)
        ui._render_agents(ui._agent_snapshot)

    def _create_desktop_widget(self) -> None:
        ui = self._ui
        ui.desktop_widget = DesktopWidget(
            ui.root, ui.storage,
            on_open=ui.show_popup, on_refresh=ui._request_refresh,
            on_settings=lambda: ui.open_settings("account"), on_exit=ui.shutdown,
            on_metered_refresh=lambda: ui.metered_monitor.request_refresh() if ui.metered_monitor is not None else None,
            on_metered_settings=lambda: ui.open_settings("metered"),
            on_preferences_changed=ui._on_widget_preferences_changed,
            on_mode_change=ui.set_view_mode, on_select_plan=ui.select_plan_target,
            on_cycle_plan=ui.cycle_plan_target,
            on_toggle_card_plan_mode=lambda: ui.set_card_plan_mode("single" if ui.card_plan_mode == "stacked" else "stacked"),
            on_toggle_card_metered_mode=lambda: ui.set_card_metered_mode("summary" if ui.card_metered_mode == "stacked" else "stacked"),
            colors=ui.colors, font_family=ui.font_family,
            shadow_opacity=ui.theme.shadow_opacity, quota_style=ui.quota_style,
            card_plan_mode=ui.card_plan_mode, card_metered_mode=ui.card_metered_mode,
        )

    def _report_callback_exception(
        self, exc: type[BaseException], val: BaseException, tb: Any
    ) -> None:
        logger.error("Tkinter callback failed", exc_info=(exc, val, tb))

    def shutdown(self) -> None:
        shutdown_monitor_ui(self._ui)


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
