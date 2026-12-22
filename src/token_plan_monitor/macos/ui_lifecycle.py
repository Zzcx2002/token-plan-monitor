"""Lifecycle, target-switching, clock, and tray-icon helpers for MonitorUI."""
from __future__ import annotations

import io
import logging
import time
from dataclasses import replace
from datetime import UTC, datetime

import AppKit as A
import Foundation as F

from ..agent.presentation import agent_hover_line
from ..core.assets import make_tray_icon
from ..core.models import MonitorViewState, QueryError
from ..core.plan_presentation import aggregate_tray_tone, multi_plan_hover_summary
from ..core.plan_profiles import OVERVIEW_MODES, MultiPlanViewState, next_plan_target_id
from ..core.presentation import hover_summary, quota_display
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..metered.presentation import metered_hover_line
from .widgets import alert
from .window_views import cleanup_macos_windows_and_observers

logger = logging.getLogger(__name__)

__all__ = [
    "cycle_plan_target",
    "icon_data",
    "maybe_open_first_run_settings",
    "refresh_display_clock",
    "render_agents",
    "render_metered",
    "render_plan_state",
    "render_quota",
    "select_plan_target",
    "set_overview_plan_mode",
    "shutdown_ui",
    "update_status_item",
]


def maybe_open_first_run_settings(ui) -> None:
    """Open Settings once after initial hydration if no plans or metered accounts are configured."""
    if getattr(ui, "_first_run_checked", False):
        return
    items = getattr(ui.multi_state, "items", ())
    if not items or not any(item.status != "empty" for item in items):
        return
    ui._first_run_checked = True
    storage = getattr(ui, "storage", None)
    prefs = getattr(ui, "preferences", None) or (storage.load_widget_preferences() if storage is not None else None)
    if prefs is not None and prefs.onboarding_dismissed:
        return
    agents_path = getattr(storage, "agents_path", None) if storage is not None else None
    if agents_path is not None and agents_path.exists() and ui.agent_preferences.enabled:
        return
    all_plans_unconfigured = all(item.status == "unconfigured" for item in items)
    has_metered = any(
        getattr(getattr(a, "config", None), "account_id", None) not in LOCAL_LOG_ACCOUNT_IDS
        for a in (getattr(ui.metered_state, "accounts", ()) or ())
    )
    if all_plans_unconfigured and not has_metered:
        ui.settings_ctrl.open_settings()


def select_plan_target(ui, target_id: str, *, switch_overview_to_single: bool = False, alert_fn=None) -> None:
    show_alert = alert_fn or alert
    switch_fn = getattr(ui.monitor, "switch_plan_view", None)
    if callable(switch_fn):
        try:
            updated = switch_fn(
                target_id,
                overview_mode="single" if switch_overview_to_single else None,
                persist_async=True,
            )
        except QueryError as exc:
            show_alert(exc.message)
            return
        if isinstance(updated, MultiPlanViewState):
            ui.render(updated)
            return
    if switch_overview_to_single and ui.multi_state.overview_mode != "single":
        set_overview = getattr(ui.monitor, "set_overview_mode", None)
        if callable(set_overview):
            try:
                set_overview("single", persist=True)
            except QueryError as exc:
                show_alert(exc.message)
                return
        ui.multi_state = replace(ui.multi_state, overview_mode="single")
    set_active = getattr(ui.monitor, "set_active_target", None)
    if callable(set_active):
        try:
            updated = set_active(target_id, persist=True)
        except QueryError as exc:
            show_alert(exc.message)
            return
        if isinstance(updated, MultiPlanViewState):
            ui.render(updated)
            return
    ui.render(replace(ui.multi_state, active_target_id=target_id))


def cycle_plan_target(ui, delta: int) -> None:
    next_id = next_plan_target_id(ui.multi_state, delta)
    if next_id:
        ui.select_plan_target(next_id)


def set_overview_plan_mode(ui, mode: str, *, alert_fn=None) -> None:
    show_alert = alert_fn or alert
    if mode not in OVERVIEW_MODES:
        return
    switch_fn = getattr(ui.monitor, "switch_plan_view", None)
    if callable(switch_fn):
        try:
            updated = switch_fn(None, overview_mode=mode, persist_async=True)
        except QueryError as exc:
            show_alert(exc.message)
            return
        if isinstance(updated, MultiPlanViewState):
            ui.multi_state = updated
        else:
            ui.multi_state = replace(ui.multi_state, overview_mode=mode)
    else:
        set_overview = getattr(ui.monitor, "set_overview_mode", None)
        if callable(set_overview):
            try:
                set_overview(mode, persist=True)
            except QueryError as exc:
                show_alert(exc.message)
                return
        ui.multi_state = replace(ui.multi_state, overview_mode=mode)
    if ui.details is not None and ui.details.isVisible():
        ui.details_ctrl.render_details()


def _metered_structural_sig(ui, state):
    accts = tuple(getattr(state, "accounts", ()) or ())
    return (
        len(accts),
        tuple(getattr(getattr(a, "config", None), "account_id", "") for a in accts),
        bool(getattr(state, "is_refreshing", False)),
        bool(getattr(state, "proxy_error", None)),
        getattr(ui, "metered_history_account", None),
        getattr(ui, "metered_history_metric", None),
    )


def _agent_card_sig(snapshot, prefs) -> tuple:
    enabled = bool(getattr(prefs, "enabled", True))
    show = bool(getattr(prefs, "show_on_card", True))
    if not enabled or not show or snapshot is None:
        return (enabled, show, False)
    sessions = getattr(snapshot, "sessions", ()) or ()
    return (
        enabled,
        show,
        True,
        getattr(snapshot, "tray_activity", "none"),
        tuple(
            (
                getattr(s, "session_key", ""),
                getattr(s, "agent_id", ""),
                getattr(s, "phase", ""),
                getattr(s, "label", ""),
                getattr(s, "detail", ""),
                bool(getattr(s, "is_subagent", False)),
                getattr(s, "subagent_type", ""),
                getattr(s, "host_app", ""),
                getattr(s, "workspace_label", ""),
                getattr(s, "source", ""),
            )
            for s in sessions
        ),
    )


def _multi_state_render_sig(multi):
    if multi is None:
        return None
    return (
        getattr(multi, "active_target_id", None),
        getattr(multi, "overview_mode", None),
        getattr(multi, "revision", 0),
        getattr(multi, "is_refreshing", False),
        tuple(getattr(multi, "items", ()) or ()),
        tuple(getattr(multi, "accounts", ()) or ()),
    )


def render_metered(ui, state) -> None:
    prev_state = getattr(ui, "metered_state", None)
    prev_has_metered = bool(prev_state and prev_state.accounts)
    prev_struct = _metered_structural_sig(ui, prev_state) if prev_state is not None else None
    ui.metered_state = state
    ui._update_status_item()
    ui.token_stats_ctrl.refresh_if_visible(animate=True)
    ui.island_ctrl.render_agent_island(animate=True)
    has_metered = bool(state and state.accounts)
    new_struct = _metered_structural_sig(ui, state)
    if ui.view_mode != "metered":
        if has_metered != prev_has_metered:
            if ui.card is not None and ui.card.isVisible():
                ui.card_ctrl.render_card()
            if ui.details is not None and ui.details.isVisible():
                ui.details_ctrl.render_details()
            if ui.history is not None and ui.history.isVisible():
                ui.history_ctrl.render_history(animate_chart=False)
        return
    if ui.card is not None and ui.card.isVisible():
        ui.card_ctrl.render_card()
    if ui.details is not None and ui.details.isVisible():
        ui.details_ctrl.render_details()
    if ui.history is not None and ui.history.isVisible():
        now_m = time.monotonic()
        last_m = getattr(ui, "_last_metered_history_render_mono", 0.0)
        structural_change = prev_struct is not None and new_struct != prev_struct
        if structural_change or (now_m - last_m) >= 2.0:
            ui._last_metered_history_render_mono = now_m
            ui._metered_history_pending = False
            ui.history_ctrl.render_history(animate_chart=False)
        else:
            ui._metered_history_pending = True


def render_plan_state(ui, state) -> None:
    multi = ui._wrap_multi_state(state)
    active = multi.active_state or MonitorViewState()
    prev_sig = getattr(ui, "_last_multi_state_render_sig", None)
    new_sig = _multi_state_render_sig(multi)
    ui.multi_state = multi
    ui.state = active
    if prev_sig is not None and new_sig == prev_sig:
        ui.settings_ctrl.update_account_query(active)
        ui._maybe_open_first_run_settings()
        return
    ui._last_multi_state_render_sig = new_sig
    ui.render_quota(quota_display(active))
    if ui.history is not None and ui.history.isVisible() and ui.view_mode != "metered":
        ui.history_ctrl.render_history()
    ui.settings_ctrl.update_account_query(active)
    ui._maybe_open_first_run_settings()


def render_agents(ui, snapshot) -> None:
    ui.agent_snapshot = snapshot
    ui._update_status_item()
    card_sig = _agent_card_sig(snapshot, getattr(ui, "agent_preferences", None))
    if (
        ui.card is not None
        and ui.card.isVisible()
        and bool(getattr(ui.agent_preferences, "show_on_card", True))
        and card_sig != getattr(ui, "_last_agent_card_sig", None)
    ):
        ui._last_agent_card_sig = card_sig
        ui.card_ctrl.render_card()
    else:
        ui._last_agent_card_sig = card_sig
    if ui.details is not None and ui.details.isVisible():
        sig = ui.agent_details_ctrl._agent_details_signature(
            snapshot,
            ui.collapsed_agent_groups,
            enabled=bool(ui.agent_preferences.enabled),
            expanded_all=bool(getattr(ui, "_agent_groups_expanded_all", False)),
            expanded_subagent_groups=getattr(ui, "_expanded_subagent_groups", ()),
        )
        if sig != getattr(ui, "_last_agent_details_sig", None):
            ui._last_agent_details_sig = sig
            ui.details_ctrl.render_details()
        else:
            ui.agent_details_ctrl.refresh_agent_details_clock(datetime.now(UTC))
    ui.island_ctrl.render_agent_island(animate=True)


def refresh_display_clock(ui) -> None:
    now = datetime.now(UTC)
    second = int(now.timestamp())
    if second == ui._display_second:
        return
    ui._display_second = second
    display = quota_display(ui.state, now)
    if display != ui.display:
        ui.render_quota(display)
    elif ui.multi_state.has_multiple:
        card_stacked = (
            ui.card is not None and ui.card.isVisible()
            and ui.card_plan_mode == "stacked" and ui.view_mode != "metered"
        )
        details_all = (
            ui.details is not None and ui.details.isVisible()
            and ui.multi_state.overview_mode == "all" and ui.view_mode != "metered"
        )
        if card_stacked or details_all:
            sig = tuple(quota_display(it, now) for it in ui.multi_state.items)
            if sig != getattr(ui, "_last_multi_display_sig", None):
                ui._last_multi_display_sig = sig
                if card_stacked:
                    ui.card_ctrl.render_card()
                if details_all:
                    ui.details_ctrl.render_details()
    ui.island_ctrl.refresh_agent_island_clock()
    ui.agent_details_ctrl.refresh_agent_details_clock(now)
    ui.token_stats_ctrl.refresh_token_stats_clock(now)
    hover_panel = getattr(ui, "_card_hover_panel", None)
    if hover_panel is not None and hasattr(hover_panel, "refresh_if_visible"):
        hover_panel.refresh_if_visible(ui)
    if (
        getattr(ui, "_metered_history_pending", False)
        and ui.history is not None
        and ui.history.isVisible()
        and ui.view_mode == "metered"
        and (time.monotonic() - getattr(ui, "_last_metered_history_render_mono", 0.0)) >= 2.0
    ):
        ui._metered_history_pending = False
        ui._last_metered_history_render_mono = time.monotonic()
        ui.history_ctrl.render_history(animate_chart=False)


def update_status_item(ui) -> None:
    if ui.status_item is None:
        return
    tone = aggregate_tray_tone(ui.multi_state) if ui.multi_state.has_multiple else ui.display.tone
    activity = ui.agent_snapshot.tray_activity if ui.agent_preferences.enabled else "none"
    cache_key = (tone, activity)
    image = ui._icon_cache.get(cache_key)
    if image is None:
        data = F.NSData.dataWithBytes_length_(*ui.icon_data(activity, tone=tone))
        image = A.NSImage.alloc().initWithData_(data)
        image.setSize_(F.NSMakeSize(20, 20))
        ui._icon_cache[cache_key] = image
    if image is not ui.status_image:
        ui.status_image = image
        ui.status_item.button().setImage_(image)
    active_agent_snap = ui.agent_snapshot if getattr(ui.agent_preferences, "enabled", True) else None
    agent_line = agent_hover_line(active_agent_snap)
    tip = (
        multi_plan_hover_summary(ui.multi_state, agent_line=agent_line)
        if ui.multi_state.has_multiple
        else hover_summary(ui.state, ui.display, agent_line=agent_line)
    )
    m_line = metered_hover_line(ui.metered_state)
    ui.status_item.button().setToolTip_(f"{tip}\n{m_line}" if m_line else tip)


def render_quota(ui, display) -> None:
    ui.display = display
    ui._update_status_item()
    if ui.card is not None and ui.card.isVisible():
        ui.card_ctrl.render_card()
    if ui.details is not None and ui.details.isVisible():
        ui.details_ctrl.render_details()


def icon_data(ui, agent_activity="none", *, tone=None):
    output = io.BytesIO()
    make_tray_icon(tone or ui.display.tone, agent_activity=agent_activity).save(output, format="PNG")
    data = output.getvalue()
    return data, len(data)


def shutdown_ui(ui) -> None:
    if ui.closed:
        return
    ui.closed = True
    save_geom = getattr(ui, "save_window_geometry", None)
    if callable(save_geom):
        for win_attr in ("details", "history", "settings", "token_stats_window"):
            win = getattr(ui, win_attr, None)
            if win is not None:
                try:
                    save_geom(win)
                except Exception:
                    logger.debug("Failed to persist window geometry during shutdown", exc_info=True)
    # Never leave a drafted inference key reachable past this process.
    runtime = getattr(ui, "runtime", None)
    if runtime is not None:
        if getattr(runtime, "claude_state", None) is not None:
            runtime.claude_state.clear_secrets()
        if getattr(runtime, "codex_state", None) is not None:
            runtime.codex_state.clear_secrets()
    else:
        for attr in ("_claude_key_drafts", "_claude_drafts", "_pending_claude_writes"):
            d = getattr(ui, attr, None)
            if isinstance(d, dict):
                d.clear()
        codex_ctrl = getattr(ui, "codex_ctrl", None)
        if codex_ctrl is not None and hasattr(codex_ctrl, "_codex_ctrl"):
            cstate = codex_ctrl._codex_ctrl()
            cstate.key_drafts.clear()
            cstate.drafts.clear()
            cstate.pending_writes.clear()
    if ui.timer:
        ui.timer.invalidate()
        ui.timer = None
    if hasattr(ui, "island_ctrl"):
        ui.island_ctrl._remove_island_mouse_monitors()
        ui.island_ctrl._cancel_retract_timer()
        ui.island_ctrl._cancel_space_timer()
        ui.island_ctrl._cancel_island_hover_timer()
        ui.island_ctrl._clear_island_rows()
    if hasattr(ui, "agent_details_ctrl"):
        ui.agent_details_ctrl.stop_details_agent_animations()
    if hasattr(ui, "details_ctrl"):
        ui.details_ctrl.stop_details_pills()
    for pill in (getattr(ui, "header_status_pill", None), getattr(ui, "card_status_pill", None)):
        if pill is not None:
            pill.set_pulsing(False)
    if hasattr(ui, "runtime") and ui.runtime is not None:
        ui.runtime.stop_all()
    else:
        ui.monitor.on_state = None
        if hasattr(ui.monitor, "on_multi_state"):
            ui.monitor.on_multi_state = None
        ui.monitor.notifier = None
        ui.monitor.stop()
        if hasattr(ui, "agent_monitor") and ui.agent_monitor is not None:
            ui.agent_monitor.on_snapshot = None
            ui.agent_monitor.on_notify = None
            ui.agent_monitor.stop()
        if hasattr(ui, "metered_monitor") and ui.metered_monitor is not None:
            ui.metered_monitor.on_state = None
            ui.metered_monitor.on_alert = None
            ui.metered_monitor.stop()
    notifier = getattr(ui, "notifier", None)
    if notifier is not None and hasattr(notifier, "close"):
        notifier.close()
    cleanup_macos_windows_and_observers(ui)
