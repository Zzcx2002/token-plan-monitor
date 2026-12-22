"""Lifecycle helpers (startup, settings, history, shutdown) delegated from MonitorUI."""
from __future__ import annotations

import gc
import logging
import tkinter as tk
from dataclasses import replace
from datetime import datetime
from typing import Any

from ..core.controller_base import UiController
from ..core.models import CacheError
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..metered.token_stats import build_token_island_summary
from .agent_island import AgentIslandWindow
from .desktop_widget import DesktopWidget
from .popup_plans import wrap_multi_state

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
    metered_state = getattr(app, "_metered_state", None)
    metered_accounts = getattr(metered_state, "accounts", ()) or ()
    has_real_metered = any(
        getattr(getattr(a, "config", None), "account_id", None) not in LOCAL_LOG_ACCOUNT_IDS
        for a in metered_accounts
    )
    return all_plans_unconfigured and not has_real_metered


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
            self._create_desktop_widget()
            self._create_agent_island()
            ui._render_multi_state(ui._multi_state)
            ui._render_agents(ui._agent_snapshot)
            ui._render_metered(ui._metered_state)
            ui._tray_ready = False
            icon = ui.tray_ctrl._build_tray_icon()
            with ui._alert_lock:
                ui.icon = icon
            ui._icon_key = ("unconfigured", "none")
            ui.tray_ctrl._start_tray_icon(icon)
            ui._event_poll_after = ui.root.after(100, ui.events_ctrl._process_events)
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
            on_open_tokens=ui.open_token_stats,
        )

    def _save_agent_island_position(self, x: int | None, y: int | None) -> None:
        ui = self._ui
        ui.agent_preferences = replace(ui.agent_preferences, island_x=x, island_y=y)
        try:
            ui.storage.save_agent_preferences(ui.agent_preferences)
        except (CacheError, OSError):
            logger.warning("Failed to persist agent island position", exc_info=True)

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
        except (CacheError, OSError):
            logger.warning("Failed to persist agent island visibility preference", exc_info=True)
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
            on_preferences_changed=ui.tray_ctrl._on_widget_preferences_changed,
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
            app.popup_ctrl._show_main_view(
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
            app.popup_ctrl._fit_popup()
            window = dialog.open(page or "account", container=app._settings_frame, host_window=app.popup)
        else:
            window = dialog.open(page or "account")
    except Exception:
        logger.exception("Failed to open settings dialog")
        dialog.close(return_to_overview=False) if embedded_host else dialog.close()
        raise
    app._settings_dialog, app.settings_window, app.settings_body = dialog, window, dialog.body
    if embedded_host:
        app.popup_ctrl._show_main_view(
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
            app._history_dirty = False
            if getattr(app, "view_mode", "plan") == "metered":
                app.history.render_metered(app._metered_state)
            else:
                if hasattr(app.history, "set_multi_state"):
                    app.history.set_multi_state(app._multi_state)
                app.history.render(app._state)
            app.popup_ctrl._show_main_view(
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
        app.popup_ctrl._fit_popup()
        window.open(app._state, container=app._history_frame, host_window=app.popup, defer_render=True)
        app._history_dirty = False
        app.popup_ctrl._show_main_view(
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
        def _refresh_existing() -> None:
            app._tokens_dirty = False
            if model_filter is not None:
                view.focus_model(model_filter, toggle=False)
            else:
                view.update_state(app._metered_state)
        app.popup_ctrl._show_main_view(
            "tokens",
            show_window=(activate or not popup.winfo_viewable()),
            activate=activate,
            before_flush=_refresh_existing,
        )
        return
    view = view_cls(app)
    app.token_stats_view = view
    app.popup_ctrl._fit_popup()
    view.open(
        app._metered_state,
        container=app._tokens_frame,
        host_window=app.popup,
        defer_render=True,
        model_filter=model_filter,
    )
    app._tokens_dirty = False
    app.popup_ctrl._show_main_view(
        "tokens",
        show_window=(activate or not popup.winfo_viewable()),
        activate=activate,
        before_flush=lambda: view.update_state(app._metered_state),
    )


def sync_token_views(app: Any, *, now: datetime | None = None, tick: bool = False) -> None:
    """Push latest metered state or 1s clock ticks to TokenStatsView and Agent Island."""
    view = getattr(app, "token_stats_view", None)
    if view is not None and view.winfo_exists():
        if getattr(view, "_embedded", True):
            popup = getattr(app, "popup", None)
            popup_visible = False
            if popup is not None:
                try:
                    popup_visible = bool(popup.winfo_exists() and popup.winfo_viewable())
                except tk.TclError:
                    popup_visible = False
            view_active = popup_visible and getattr(app, "_active_view", None) == "tokens"
        else:
            try:
                view_active = bool(view.winfo_viewable())
            except tk.TclError:
                view_active = False
        if view_active:
            if not tick:
                app._tokens_dirty = False
                view.update_state(app._metered_state, now=now)
            elif view.needs_clock_tick(now):
                view.tick_clock(now)
        elif not tick:
            app._tokens_dirty = True
    island = getattr(app, "agent_island", None)
    if island is not None and hasattr(island, "update_token_summary"):
        agent_prefs = getattr(app, "agent_preferences", None)
        island_enabled = (agent_prefs is None) or (
            bool(getattr(agent_prefs, "enabled", True))
            and bool(getattr(agent_prefs, "show_floating_island", True))
        )
        if not island_enabled or not getattr(island, "_visible", False):
            if not tick:
                app._island_tokens_dirty = True
            return
        if tick and hasattr(island, "needs_token_clock_tick") and not island.needs_token_clock_tick(now):
            return
        app._island_tokens_dirty = False
        precomputed = getattr(app._metered_state, "island_summary", None)
        need_recalc = precomputed is None
        cached_recomp = getattr(app, "_island_recomputed_for", None)
        base_summary = precomputed
        if not need_recalc and tick and precomputed is not None:
            from datetime import UTC as _UTC

            cur_now = now or datetime.now(_UTC)
            cur_date = cur_now.astimezone().date()
            seen = getattr(app, "_island_precomputed_seen", None)
            if not isinstance(seen, tuple) or len(seen) != 2 or seen[0] != id(precomputed):
                ref_ts = getattr(app._metered_state, "updated_at", None) or cur_now
                app._island_precomputed_seen = (id(precomputed), ref_ts)
                app._island_decay_recalc_at = ref_ts
                app._island_summary_date = ref_ts.astimezone().date()
                app._island_recomputed_for = None
                cached_recomp = None
            if isinstance(cached_recomp, tuple) and len(cached_recomp) == 2 and cached_recomp[0] == id(precomputed):
                base_summary = cached_recomp[1]
            prev_date = getattr(app, "_island_summary_date", None)
            if prev_date is not None and prev_date != cur_date:
                need_recalc = True
                app._island_summary_date = cur_date
                app._island_decay_recalc_at = cur_now
            else:
                cur_summary = base_summary or getattr(island, "_token_summary", None) or precomputed
                last_ref = getattr(app, "_island_decay_recalc_at", None) or app._island_precomputed_seen[1]
                elapsed_s = (cur_now - last_ref).total_seconds()
                boundary_s = (
                    15.0 if getattr(cur_summary, "recent_delta", 0) > 0
                    else (60.0 if getattr(cur_summary, "live_tokens_per_min", 0) > 0 else (120.0 if getattr(cur_summary, "is_live", False) else None))
                )
                if boundary_s is not None and elapsed_s >= boundary_s:
                    need_recalc = True
                    app._island_decay_recalc_at = cur_now
        elif not tick and precomputed is not None:
            from datetime import UTC as _UTC

            cur_now = now or datetime.now(_UTC)
            ref_ts = getattr(app._metered_state, "updated_at", None) or cur_now
            app._island_precomputed_seen = (id(precomputed), ref_ts)
            app._island_decay_recalc_at = ref_ts
            app._island_summary_date = ref_ts.astimezone().date()
            app._island_recomputed_for = None
        if not need_recalc and base_summary is not None:
            summary = base_summary
        else:
            sess_at = getattr(getattr(app, "runtime", None), "session_started_at", None)
            summary = build_token_island_summary(app._metered_state, now=now, session_started_at=sess_at)
            if precomputed is not None:
                app._island_recomputed_for = (id(precomputed), summary)
        island.update_token_summary(summary)


def popup_view_visible(app: Any, view: str) -> bool:
    popup = getattr(app, "popup", None)
    if popup is None:
        return False
    try:
        return bool(popup.winfo_exists() and popup.winfo_viewable()) and getattr(app, "_active_view", "overview") == view
    except tk.TclError:
        return False


def flush_history_dirty(app: Any) -> None:
    if not getattr(app, "_history_dirty", False):
        return
    if app.history is None or app.history.window is None or not app.history.window.winfo_exists():
        return
    app._history_dirty = False
    app.history.set_view_mode(getattr(app, "view_mode", "plan"))
    if getattr(app, "view_mode", "plan") == "metered":
        app.history.render_metered(app._metered_state)
    else:
        if hasattr(app.history, "set_multi_state"):
            app.history.set_multi_state(app._multi_state)
        app.history.render(app._state)


def flush_tokens_dirty(app: Any) -> None:
    if not getattr(app, "_tokens_dirty", False):
        return
    tsv = getattr(app, "token_stats_view", None)
    if tsv is None or not tsv.winfo_exists():
        return
    app._tokens_dirty = False
    tsv.update_state(app._metered_state)


def pause_token_stats_pulses(app: Any) -> None:
    tsv = getattr(app, "token_stats_view", None)
    if tsv is not None and tsv.winfo_exists() and hasattr(tsv, "pause_pulses"):
        tsv.pause_pulses()


def resume_token_stats_pulses(app: Any) -> None:
    tsv = getattr(app, "token_stats_view", None)
    if tsv is not None and tsv.winfo_exists() and hasattr(tsv, "resume_pulses"):
        tsv.resume_pulses()


def on_popup_map(app: Any) -> None:
    app._flush_popup_dirty()
    if popup_view_visible(app, "history"):
        flush_history_dirty(app)
    elif popup_view_visible(app, "tokens"):
        flush_tokens_dirty(app)
        resume_token_stats_pulses(app)


def sync_popup_view_switch(
    app: Any, previous: str, view: str, *, before_flush: Any, was_visible: bool, show_window: bool,
) -> None:
    if previous == "tokens" and view != "tokens":
        pause_token_stats_pulses(app)
    if before_flush is not None:
        before_flush()
    elif view == "tokens":
        flush_tokens_dirty(app)
    elif view == "history":
        flush_history_dirty(app)
    if view == "tokens" and (was_visible or show_window):
        resume_token_stats_pulses(app)


def prepare_focus_metered_account(app: Any, focus_account_id: str | None) -> None:
    if focus_account_id is not None:
        app._focus_metered_account_id = focus_account_id
        expanded = getattr(app, "metered_expanded_accounts", None)
        if isinstance(expanded, set):
            expanded.add(focus_account_id)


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
        app.popup_ctrl._quota_action()
    elif command == "metered_settings":
        app.open_settings("metered")
    elif command == "settings":
        app.open_settings()
    elif command == "toggle_widget" and app.desktop_widget is not None:
        app.desktop_widget.set_visible(not app.desktop_widget.visible)
    elif command == "toggle_topmost" and app.desktop_widget is not None:
        app.desktop_widget.toggle_topmost()
    elif command == "toggle_agent_island":
        app.lifecycle_ctrl._toggle_agent_island()
    elif command == "display_change":
        app.theme_ctrl._reclamp_visible_windows()
    elif command == "theme_change":
        app.theme_ctrl._on_system_theme_change()
    elif command == "notify":
        if app.icon is not None and getattr(app, "_tray_ready", True):
            app.tray_ctrl._flush_pending_alerts()
    elif command == "tray_ready":
        if app.icon is not None and not app._closing:
            app._tray_ready = True
            app.tray_ctrl._update_tray_icon()
            app.tray_ctrl._flush_pending_alerts()


def shutdown_monitor_ui(app: Any) -> None:
    if app._closing:
        return
    app._closing = True
    runtime = getattr(app, "runtime", None)
    if runtime is not None:
        if getattr(runtime, "claude_state", None) is not None:
            runtime.claude_state.clear_secrets()
        if getattr(runtime, "codex_state", None) is not None:
            runtime.codex_state.clear_secrets()
    else:
        for attr in (
            "_claude_key_drafts",
            "_claude_drafts",
            "_pending_claude_writes",
            "_codex_key_drafts",
            "_codex_drafts",
            "_pending_codex_writes",
        ):
            d = getattr(app, attr, None)
            if isinstance(d, dict):
                d.clear()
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
        if window is None or id(window) in seen_windows:
            continue
        try:
            exists = window.winfo_exists()
        except tk.TclError:
            continue
        if exists:
            seen_windows.add(id(window))
            controller = getattr(window, "_geometry", None) or getattr(app, "popup_geometry", None)
            if controller:
                controller.flush()
    from .window_geometry import drain_pending_writes as _drain_geom_writes

    _drain_geom_writes(timeout=0.5)
    if app.desktop_widget is not None and hasattr(app.desktop_widget, "drain_pending_writes"):
        app.desktop_widget.drain_pending_writes(timeout=0.5)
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
    app.tray_ctrl._stop_tray_icon()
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
