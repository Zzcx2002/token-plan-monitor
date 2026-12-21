"""Hover wake, pinning, mouse monitors, space transitions, drag, and preferences for macOS Dynamic Island."""
from __future__ import annotations

import logging
from dataclasses import replace

import AppKit as A
import Foundation as F
import Quartz

from ..core.island_snap import clamp_island_position, evaluate_top_center_snap
from ..core.models import CacheError
from . import motion as M
from .agent_island_notch import (
    CANVAS_PAD_X,
    ISLAND_EXPANDED_MAX_WIDTH,
    ISLAND_WINDOW_LEVEL_OFFSET,
    NOTCH_WING_MIN_W,
    appkit_origin_to_top_left_pos,
    appkit_rect_to_top_left_work_area,
    build_dormant_shape_for_metrics,
    compute_notch_layout,
    point_in_rect,
    screen_display_key,
    top_left_pos_to_appkit_origin,
)
from .widgets import rect

logger = logging.getLogger(__name__)

ISLAND_LEAVE_GRACE_SEC = 0.26
ISLAND_HOVER_WAKE_SEC = 0.18


def _int_flag(mod, name: str, default: int = 0) -> int:
    val = getattr(mod, name, default)
    return val if isinstance(val, int) else default


def sync_agent_island_visibility(
    ctrl,
    *,
    animate: bool = True,
    geometry: tuple[float, float] | None = None,
    reassert_order: bool = False,
) -> None:
    ui = ctrl._ui
    panel = getattr(ui, "agent_island", None)
    if panel is None:
        return
    sessions = ctrl._island_sessions()
    desired = ctrl._desired_island_state(sessions)
    prev_state = getattr(ui, "_island_state", "hidden")
    ui._island_state = desired
    was_visible = panel.isVisible()

    if desired in ("compact", "expanded"):
        ui._island_retract_token = getattr(ui, "_island_retract_token", 0) + 1
        ctrl._cancel_retract_timer()
        M.cancel_window_fade(panel)
        plan = getattr(ui, "_island_layout_plan", None)
        if plan is None:
            w, h = geometry if geometry is not None else ctrl._compute_island_geometry(sessions)
            plan = getattr(ui, "_island_layout_plan", None) or ctrl._fallback_plan(w, h)

        ctrl._sync_overscan_panel_frame(plan.canvas_frame)
        view = getattr(ui, "island_view", None)
        metrics = ctrl._current_island_screen_metrics()
        live = bool(animate and getattr(ui, "_live_ui", False) and not M.prefers_reduced_motion())
        content_view = getattr(ui, "island_content_view", None)
        if content_view is not None:
            c_layer = M.ensure_layer(content_view)
            Quartz.CATransaction.begin()
            Quartz.CATransaction.setDisableActions_(True)
            try:
                c_layer.removeAnimationForKey_("motion.island-content-fade")
                c_layer.setOpacity_(1.0)
            finally:
                Quartz.CATransaction.commit()

        if not was_visible:
            if view is not None and hasattr(view, "apply_notch_shape"):
                dormant_spec = build_dormant_shape_for_metrics(metrics, plan.canvas_frame[2])
                view.apply_notch_shape(dormant_spec, animate=False)
            panel.setAlphaValue_(1.0)
            panel.orderFrontRegardless()
            if view is not None and hasattr(view, "apply_notch_shape"):
                spring = M.ISLAND_SPRING_EXPAND if desired == "expanded" else M.ISLAND_SPRING_BLOOM
                view.apply_notch_shape(plan.shape, animate=live, spring=spring)
            if live and content_view is not None:
                M.animate_notch_reveal(
                    M.ensure_layer(content_view),
                    dy=-4.0, duration=M.DUR_STANDARD, key="motion.island-show",
                )
        else:
            if reassert_order and getattr(ui.agent_preferences, "island_follow_active_space", True):
                status_lvl = int(getattr(A, "NSStatusWindowLevel", 25))
                panel.setLevel_(status_lvl + ISLAND_WINDOW_LEVEL_OFFSET)
                panel.orderFrontRegardless()
            if prev_state != desired and live:
                if content_view is not None:
                    M.animate_notch_reveal(
                        M.ensure_layer(content_view),
                        dy=-4.0 if desired == "expanded" else 0.0,
                        duration=M.DUR_FAST, key="motion.island-morph-reveal",
                    )
        ctrl.poll_island_hover_state()
        return

    already_dormant = desired == "dormant" and prev_state == "dormant" and not was_visible
    ui._island_layout_plan = None
    if not already_dormant:
        ui._island_hovered = False
        ui._island_pinned = False
        ui._island_dormant_woken = False
        ctrl._cancel_island_hover_timer()
    ui._last_island_subagent_count = 0
    if hasattr(ui, "island_indicator"):
        ui.island_indicator.set_phase("none", visible=False)
    panel.setIgnoresMouseEvents_(True)

    metrics = ctrl._current_island_screen_metrics()
    cur_w = float(panel.frame().size.width) or (ISLAND_EXPANDED_MAX_WIDTH + 2.0 * CANVAS_PAD_X)
    dormant_spec = build_dormant_shape_for_metrics(metrics, cur_w)
    view = getattr(ui, "island_view", None)

    if (
        desired == "dormant"
        and was_visible
        and animate
        and getattr(ui, "_live_ui", False)
        and not M.prefers_reduced_motion()
    ):
        token = getattr(ui, "_island_retract_token", 0) + 1
        ui._island_retract_token = token
        ctrl._cancel_retract_timer()
        content_view = getattr(ui, "island_content_view", None)
        if content_view is not None:
            c_layer = M.ensure_layer(content_view)
            Quartz.CATransaction.begin()
            Quartz.CATransaction.setDisableActions_(True)
            try:
                c_layer.setOpacity_(0.0)
            finally:
                Quartz.CATransaction.commit()
            M.animate_scalar(
                c_layer, "opacity", 1.0, 0.0,
                M.DUR_EXIT, M.curve_exit(), key="motion.island-content-fade",
            )
        settle = 0.24
        if view is not None and hasattr(view, "apply_notch_shape"):
            settle = view.apply_notch_shape(
                dormant_spec, animate=True, spring=M.ISLAND_SPRING_COLLAPSE,
            )
        delay = min(0.36, max(0.18, settle * 0.65))

        def _finish_retract(_t=None):
            if getattr(ui, "_island_retract_token", 0) != token:
                return
            ui._island_retract_timer = None
            panel.orderOut_(None)
            ctrl._clear_island_rows()

        timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            delay, False, _finish_retract,
        )
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(timer, F.NSRunLoopCommonModes)
        ui._island_retract_timer = timer
        return

    ctrl._cancel_retract_timer()
    if view is not None and hasattr(view, "apply_notch_shape"):
        view.apply_notch_shape(dormant_spec, animate=False)
    if was_visible:
        panel.orderOut_(None)
    ctrl._clear_island_rows()


def toggle_agent_island_expanded(
    ctrl,
    expanded: bool | None = None,
    *,
    from_click: bool = False,
    dormant_wake: bool = False,
) -> None:
    ui = ctrl._ui
    sessions = ctrl._island_sessions()
    woken = bool(dormant_wake or getattr(ui, "_island_dormant_woken", False))
    if not sessions and not woken:
        return
    if dormant_wake and not sessions:
        ui._island_dormant_woken = True
    if from_click:
        if not ui._island_expanded:
            ui._island_pinned = True
            next_state = True
        elif not getattr(ui, "_island_pinned", False):
            ui._island_pinned = True
            ctrl.render_agent_island(animate=False)
            return
        else:
            ui._island_pinned = False
            next_state = False
    else:
        next_state = (not ui._island_expanded) if expanded is None else bool(expanded)
        if not next_state:
            ui._island_pinned = False
    if next_state == ui._island_expanded:
        return
    ui._island_expanded = next_state
    if not next_state and not sessions:
        ui._island_dormant_woken = False
    ctrl.render_agent_island(animate=True)


def on_island_mouse_entered(ctrl) -> None:
    ui = ctrl._ui
    ui._island_hovered = True
    ctrl._cancel_island_hover_timer()
    if not ui._island_expanded and getattr(ui, "_live_ui", False):
        is_dormant = getattr(ui, "_island_state", "hidden") == "dormant"
        cb = (
            (lambda _t: ctrl._wake_dormant_if_still_hovered())
            if is_dormant
            else (lambda _t: ctrl._expand_if_still_hovered())
        )
        ui._island_hover_timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            ISLAND_HOVER_WAKE_SEC, False, cb,
        )
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(ui._island_hover_timer, F.NSRunLoopCommonModes)


def expand_if_still_hovered(ctrl) -> None:
    ui = ctrl._ui
    ui._island_hover_timer = None
    if ui._island_hovered and not ui._island_expanded:
        ctrl.toggle_agent_island_expanded(True)


def wake_dormant_if_still_hovered(ctrl) -> None:
    ui = ctrl._ui
    ui._island_hover_timer = None
    if getattr(ui, "_island_hovered", False) and not ui._island_expanded:
        if not ctrl._is_island_fullscreen_blocked():
            ctrl.toggle_agent_island_expanded(True, dormant_wake=True)


def on_island_mouse_exited(ctrl) -> None:
    ui = ctrl._ui
    if getattr(ui, "_island_menu_open", False):
        return
    ui._island_hovered = False
    ctrl._cancel_island_hover_timer()
    if ui._island_expanded and not getattr(ui, "_island_pinned", False):
        if getattr(ui, "_live_ui", False):
            ui._island_leave_timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                ISLAND_LEAVE_GRACE_SEC, False, lambda _t: ctrl._collapse_if_unpinned(),
            )
            F.NSRunLoop.mainRunLoop().addTimer_forMode_(ui._island_leave_timer, F.NSRunLoopCommonModes)
        else:
            ctrl.toggle_agent_island_expanded(False)


def collapse_if_unpinned(ctrl) -> None:
    ui = ctrl._ui
    ui._island_leave_timer = None
    if getattr(ui, "_island_menu_open", False):
        return
    if not ui._island_hovered and not getattr(ui, "_island_pinned", False) and ui._island_expanded:
        ctrl.toggle_agent_island_expanded(False)


def cancel_island_hover_timer(ui) -> None:
    for attr in ("_island_hover_timer", "_island_leave_timer"):
        timer = getattr(ui, attr, None)
        if timer is not None:
            timer.invalidate()
            setattr(ui, attr, None)


def install_island_mouse_monitors(ctrl) -> None:
    ui = ctrl._ui
    if not getattr(ui, "_live_ui", False):
        return
    ctrl._remove_island_mouse_monitors()
    if not hasattr(A.NSEvent, "addGlobalMonitorForEventsMatchingMask_handler_"):
        return
    move_mask = _int_flag(A, "NSEventMaskMouseMoved")
    click_mask = _int_flag(A, "NSEventMaskLeftMouseDown") | _int_flag(A, "NSEventMaskRightMouseDown")
    left_down = _int_flag(A, "NSEventTypeLeftMouseDown", 1)
    right_down = _int_flag(A, "NSEventTypeRightMouseDown", 3)

    def _on_global(event):
        try:
            etype = event.type() if hasattr(event, "type") else None
            if etype in (left_down, right_down):
                ctrl._on_global_mouse_down()
            else:
                ctrl.poll_island_hover_state()
        except Exception:
            logger.debug("Global island mouse monitor callback failed", exc_info=True)

    def _on_local(event):
        try:
            etype = event.type() if hasattr(event, "type") else None
            if etype in (left_down, right_down):
                ctrl._on_global_mouse_down()
            else:
                ctrl.poll_island_hover_state()
        except Exception:
            logger.debug("Local island mouse monitor callback failed", exc_info=True)
        return event

    ui._island_global_monitor = A.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
        move_mask | click_mask, _on_global,
    )
    if hasattr(A.NSEvent, "addLocalMonitorForEventsMatchingMask_handler_"):
        ui._island_local_monitor = A.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            move_mask | click_mask, _on_local,
        )


def remove_island_mouse_monitors(ui) -> None:
    if not hasattr(A.NSEvent, "removeMonitor_"):
        return
    for attr in ("_island_global_monitor", "_island_local_monitor"):
        mon = getattr(ui, attr, None)
        if mon is not None:
            try:
                A.NSEvent.removeMonitor_(mon)
            except Exception:
                # Teardown best-effort: monitor may already be invalidated on shutdown.
                pass
            setattr(ui, attr, None)


def on_global_mouse_down(ctrl) -> None:
    ui = ctrl._ui
    if not getattr(ui, "_island_expanded", False):
        return
    if not getattr(ui, "_island_pinned", False):
        return
    if getattr(ui, "_island_menu_open", False):
        return
    plan = getattr(ui, "_island_layout_plan", None)
    if plan is None:
        return
    pt = A.NSEvent.mouseLocation()
    if not point_in_rect(float(pt.x), float(pt.y), plan.active_screen_rect):
        ui._island_pinned = False
        ctrl.toggle_agent_island_expanded(False)


def poll_island_hover_state(ctrl, mouse_pt=None) -> None:
    ui = ctrl._ui
    panel = getattr(ui, "agent_island", None)
    if panel is None or getattr(ui, "_island_dragging", False):
        return
    if getattr(ui, "_live_ui", False) and getattr(ui, "_island_global_monitor", None) is None:
        ctrl._install_island_mouse_monitors()
    prefs = getattr(ui, "agent_preferences", None)
    if prefs is None or not prefs.enabled or not prefs.show_floating_island:
        panel.setIgnoresMouseEvents_(True)
        return

    state = getattr(ui, "_island_state", "hidden")
    blocked = ctrl._is_island_fullscreen_blocked()
    if blocked:
        if state in ("compact", "expanded"):
            ctrl.render_agent_island(animate=False)
        panel.setIgnoresMouseEvents_(True)
        return
    if state == "hidden":
        ctrl.render_agent_island(animate=False)
        state = getattr(ui, "_island_state", "hidden")
        if state == "hidden":
            panel.setIgnoresMouseEvents_(True)
            return
    if panel.isVisible() and hasattr(panel, "isOnActiveSpace"):
        try:
            if not panel.isOnActiveSpace():
                panel.setIgnoresMouseEvents_(True)
                return
        except (AttributeError, RuntimeError):
            logger.debug("Failed to query island active-space state during hover poll", exc_info=True)

    pt = mouse_pt if mouse_pt is not None else A.NSEvent.mouseLocation()
    px, py = float(pt.x), float(pt.y)
    metrics = ctrl._current_island_screen_metrics()
    plan = getattr(ui, "_island_layout_plan", None)
    if plan is None:
        plan = compute_notch_layout(
            metrics, state,
            left_wing_need=NOTCH_WING_MIN_W,
            right_wing_need=NOTCH_WING_MIN_W,
            compact_single_need=184.0,
            expanded_content_h=120.0,
        )

    if state == "dormant":
        panel.setIgnoresMouseEvents_(True)
        in_wake = point_in_rect(px, py, plan.wake_screen_rect)
        if in_wake and not getattr(ui, "_island_hovered", False):
            ui._island_hovered = True
            if getattr(ui, "_island_hover_timer", None) is None and getattr(ui, "_live_ui", False):
                ui._island_hover_timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                    ISLAND_HOVER_WAKE_SEC, False, lambda _t: ctrl._wake_dormant_if_still_hovered(),
                )
                F.NSRunLoop.mainRunLoop().addTimer_forMode_(ui._island_hover_timer, F.NSRunLoopCommonModes)
        elif not in_wake and getattr(ui, "_island_hovered", False):
            ui._island_hovered = False
            timer = getattr(ui, "_island_hover_timer", None)
            if timer is not None:
                timer.invalidate()
                ui._island_hover_timer = None
        return

    inside = point_in_rect(px, py, plan.active_screen_rect)
    panel.setIgnoresMouseEvents_(not inside)
    if inside and not getattr(ui, "_island_hovered", False):
        ctrl._on_island_mouse_entered()
    elif not inside and getattr(ui, "_island_hovered", False):
        ctrl._on_island_mouse_exited()


def reassert_island_space_order(ctrl) -> None:
    ui = ctrl._ui
    ui._island_space_timer = None
    panel = getattr(ui, "agent_island", None)
    prefs = getattr(ui, "agent_preferences", None)
    if panel is None or not panel.isVisible():
        return
    if not bool(getattr(prefs, "island_follow_active_space", True)):
        return
    status_lvl = int(getattr(A, "NSStatusWindowLevel", 25))
    panel.setLevel_(status_lvl + ISLAND_WINDOW_LEVEL_OFFSET)
    panel.orderFrontRegardless()
    ctrl.poll_island_hover_state()


def on_island_space_changed(ctrl) -> None:
    ui = ctrl._ui
    ui._island_fs_cache = None
    ui._island_metrics_cache = None
    ui._island_layout_plan = None
    ctrl._cancel_space_timer()
    panel = getattr(ui, "agent_island", None)
    if (
        panel is not None
        and panel.isVisible()
        and getattr(ui, "_island_dormant_woken", False)
        and hasattr(panel, "isOnActiveSpace")
    ):
        try:
            if not panel.isOnActiveSpace():
                ui._island_dormant_woken = False
                ui._island_expanded = False
                ui._island_pinned = False
        except (AttributeError, RuntimeError):
            logger.debug("Failed to query island active-space state on space change", exc_info=True)
    ctrl.render_agent_island(animate=False, redock=True, reposition=True)
    prefs = getattr(ui, "agent_preferences", None)
    if (
        panel is not None
        and panel.isVisible()
        and bool(getattr(prefs, "island_follow_active_space", True))
        and getattr(ui, "_live_ui", False)
    ):
        timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            0.25, False, lambda _t: ctrl._reassert_island_space_order(),
        )
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(timer, F.NSRunLoopCommonModes)
        ui._island_space_timer = timer


def sync_island_settings_checkboxes(ui) -> None:
    prefs = getattr(ui, "agent_preferences", None)
    if prefs is None:
        return
    on_val = getattr(A, "NSControlStateValueOn", 1)
    off_val = getattr(A, "NSControlStateValueOff", 0)
    for attr, val in (
        ("agent_island_btn", bool(getattr(prefs, "show_floating_island", True))),
        ("agent_island_follow_space_btn", bool(getattr(prefs, "island_follow_active_space", True))),
        ("agent_island_fullscreen_btn", bool(getattr(prefs, "island_hide_in_fullscreen", False))),
    ):
        btn = getattr(ui, attr, None)
        if btn is not None and hasattr(btn, "setState_"):
            btn.setState_(on_val if val else off_val)


def toggle_island_follow_space_pref(ctrl) -> None:
    ui = ctrl._ui
    prefs = getattr(ui, "agent_preferences", None)
    if prefs is None:
        return
    next_follow = not bool(getattr(prefs, "island_follow_active_space", True))
    ui.agent_preferences = replace(prefs, island_follow_active_space=next_follow)
    try:
        ui.storage.save_agent_preferences(ui.agent_preferences)
    except (CacheError, OSError):
        logger.warning("Failed to persist island follow-active-space preference", exc_info=True)
    if hasattr(ui, "agent_monitor") and ui.agent_monitor is not None:
        ui.agent_monitor.update_preferences(ui.agent_preferences)
    ctrl._sync_island_settings_checkboxes()
    ui._island_render_sig = None
    ctrl._sync_island_collection_behavior()
    ctrl.render_agent_island(animate=False, redock=True, reposition=True)


def toggle_island_hide_fullscreen_pref(ctrl) -> None:
    ui = ctrl._ui
    prefs = getattr(ui, "agent_preferences", None)
    if prefs is None:
        return
    next_hide = not bool(getattr(prefs, "island_hide_in_fullscreen", False))
    ui.agent_preferences = replace(prefs, island_hide_in_fullscreen=next_hide)
    try:
        ui.storage.save_agent_preferences(ui.agent_preferences)
    except (CacheError, OSError):
        logger.warning("Failed to persist island hide-in-fullscreen preference", exc_info=True)
    if hasattr(ui, "agent_monitor") and ui.agent_monitor is not None:
        ui.agent_monitor.update_preferences(ui.agent_preferences)
    ctrl._sync_island_settings_checkboxes()
    ui._island_fs_cache = None
    ui._island_render_sig = None
    ctrl._sync_island_collection_behavior()
    ctrl.render_agent_island(animate=False, redock=True, reposition=True)


def on_island_drag_move(ctrl, target_panel_ax: float, target_panel_ay: float) -> None:
    ui = ctrl._ui
    panel = getattr(ui, "agent_island", None)
    plan = getattr(ui, "_island_layout_plan", None)
    if panel is None or plan is None or plan.has_notch:
        return
    ctrl._cancel_island_hover_timer()
    ui._island_dragging = True
    canvas_h = float(panel.frame().size.height)
    bw = float(plan.body_width)
    bh = float(plan.body_height)
    primary_h = ctrl._primary_screen_height()
    body_ax = float(target_panel_ax) + float(plan.body_x)
    body_ay = float(target_panel_ay) + (canvas_h - float(plan.top_offset) - bh)
    raw_tl_x, raw_tl_y = appkit_origin_to_top_left_pos(body_ax, body_ay, bh, primary_h)

    target_metrics, is_primary = ctrl._screen_metrics_for_point(body_ax + bw * 0.5, body_ay + bh * 0.5)
    work_area = appkit_rect_to_top_left_work_area(target_metrics.visible_frame, primary_h)
    was_engaged = bool(getattr(ui, "_island_snap_engaged", False))
    ev = evaluate_top_center_snap(
        raw_tl_x, raw_tl_y, round(bw), round(bh), round(bw),
        work_area, 1.0, was_engaged=was_engaged, is_primary=is_primary,
    )
    ui._island_snap_engaged = ev.engaged
    ui._island_snap_eval = ev
    disp_body_ax, disp_body_ay = top_left_pos_to_appkit_origin(ev.display_x, ev.display_y, bh, primary_h)
    disp_panel_ax = disp_body_ax - float(plan.body_x)
    disp_panel_ay = disp_body_ay - (canvas_h - float(plan.top_offset) - bh)
    if hasattr(panel, "setFrameOrigin_"):
        panel.setFrameOrigin_(F.NSMakePoint(disp_panel_ax, disp_panel_ay))
    else:
        sz = panel.frame().size
        panel.setFrame_display_(rect(disp_panel_ax, disp_panel_ay, float(sz.width), float(sz.height)), True)
    if ev.engaged != was_engaged:
        view = getattr(ui, "island_view", None)
        if view is not None and hasattr(view, "set_snap_highlight"):
            view.set_snap_highlight(ev.engaged)


def on_island_drag_end(ctrl) -> None:
    ui = ctrl._ui
    panel = getattr(ui, "agent_island", None)
    plan = getattr(ui, "_island_layout_plan", None)
    was_engaged = bool(getattr(ui, "_island_snap_engaged", False))
    ev = getattr(ui, "_island_snap_eval", None)
    ui._island_dragging = False
    ui._island_snap_engaged = False
    ui._island_snap_eval = None
    view = getattr(ui, "island_view", None)
    if view is not None and hasattr(view, "set_snap_highlight"):
        view.set_snap_highlight(False)
    prefs = getattr(ui, "agent_preferences", None)
    if panel is None or plan is None or plan.has_notch or prefs is None:
        return
    frame = panel.frame()
    canvas_h = float(frame.size.height)
    bw = float(plan.body_width)
    bh = float(plan.body_height)
    primary_h = ctrl._primary_screen_height()
    body_ax = float(frame.origin.x) + float(plan.body_x)
    body_ay = float(frame.origin.y) + (canvas_h - float(plan.top_offset) - bh)
    target_metrics, _ = ctrl._screen_metrics_for_point(body_ax + bw * 0.5, body_ay + bh * 0.5)
    target_display = screen_display_key(target_metrics)
    if was_engaged and ev is not None:
        new_prefs = replace(prefs, island_display=target_display, island_x=None, island_y=None)
        ctrl._save_island_prefs(new_prefs)
        ui._island_render_sig = None
        ctrl.render_agent_island(animate=True, redock=True, reposition=True)
        return
    tl_x, tl_y = appkit_origin_to_top_left_pos(body_ax, body_ay, bh, primary_h)
    work_area = appkit_rect_to_top_left_work_area(target_metrics.visible_frame, primary_h)
    clamped_x, clamped_y = clamp_island_position(tl_x, tl_y, round(bw), round(bh), work_area)
    new_prefs = replace(prefs, island_display=target_display, island_x=clamped_x, island_y=clamped_y)
    ctrl._save_island_prefs(new_prefs)
    ui._island_render_sig = None
    ctrl.render_agent_island(animate=False, redock=True, reposition=True)


def set_island_display(ctrl, display_key: str | None) -> None:
    cleaned = display_key.strip() if isinstance(display_key, str) else None
    cleaned = cleaned or None
    prefs = getattr(ctrl._ui, "agent_preferences", None)
    if prefs is None:
        return
    ctrl._save_island_prefs(replace(prefs, island_display=cleaned, island_x=None, island_y=None))
    ctrl._ui._island_metrics_cache = None
    ctrl._ui._island_layout_plan = None
    ctrl._ui._island_render_sig = None
    ctrl.render_agent_island(animate=False, redock=True, reposition=True)


def toggle_agent_island_pref(ctrl) -> None:
    ui = ctrl._ui
    next_show = not ui.agent_preferences.show_floating_island
    ctrl._save_island_prefs(replace(
        ui.agent_preferences,
        show_floating_island=next_show,
        enabled=True if next_show else ui.agent_preferences.enabled,
    ))
    ctrl._sync_island_settings_checkboxes()
    ctrl.render_agent_island(animate=True)
