"""Pointer, hover, drag/snap, and context-menu handlers for AgentIslandWindow."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from typing import Any

from . import agent_island_renderer as _r
from . import motion as motion_tk
from .agent_island_snap import evaluate_top_center_snap, resolve_dropped_position
from .popup_menu import FloatingMenu, MenuAction, MenuEntry, MenuSeparator


def on_enter(island: Any, _event: tk.Event) -> None:
    """Schedule hover expansion when the pointer enters a collapsed island."""
    if island._dragged or FloatingMenu.active() is not None:
        return
    island._cancel_after(island.root, "_hover_leave_after")
    if not island._expanded and island._hover_enter_after is None:
        island._hover_enter_after = island.root.after(180, island._hover_expand)


def on_leave(island: Any, _event: tk.Event) -> None:
    """Clear footer hover and schedule collapse when leaving an unpinned island."""
    had_footer = island._hover_action is not None or getattr(island, "_press_action", None) is not None
    if had_footer:
        island._hover_action = None
        island._press_action = None
        try:
            if hasattr(island.canvas, "configure"):
                island.canvas.configure(cursor="")
        except tk.TclError:
            pass
        if island._expanded:
            driver = getattr(island, "_footer_driver", None)
            if driver is not None:
                driver.set_pressed(False)
                driver.set_hover(False)
            else:
                _r.update_footer_hover(island)
        else:
            island._reset_footer_driver()
    island._cancel_after(island.root, "_hover_enter_after")
    if not island._dragged and island._expanded and not island._pinned and island._hover_leave_after is None:
        island._hover_leave_after = island.root.after(260, island._hover_collapse)


def on_motion(island: Any, event: tk.Event) -> None:
    """Track footer button hover while expanded."""
    if not island._expanded:
        if island._hover_action is not None or getattr(island, "_press_action", None) is not None:
            island._hover_action = None
            island._press_action = None
            island._footer_last_action = None
            island._reset_footer_driver()
            try:
                if hasattr(island.canvas, "configure"):
                    island.canvas.configure(cursor="")
            except tk.TclError:
                pass
        return
    hovered = island._hit_action(event.x, event.y)
    if hovered != island._hover_action:
        island._hover_action = hovered
        island.canvas.configure(cursor="hand2" if hovered else "")
        driver = getattr(island, "_footer_driver", None)
        if driver is not None:
            if hovered is not None:
                island._footer_last_action = hovered
                if not motion_tk.prefers_reduced_motion():
                    driver.snap(0.25, 1.0 if getattr(island, "_press_action", None) == hovered else 0.0)
                driver.set_hover(True)
            else:
                driver.set_hover(False)
        else:
            _r.update_footer_hover(island)


def on_press(island: Any, event: tk.Event) -> None:
    """Begin footer button press or island drag."""
    island._cancel_hover_timers()
    island._press_snap_target = island._snap_to_pos
    island._snap_anim.stop()
    island._snap_from_pos = island._snap_to_pos = None
    ex, ey = getattr(event, "x", None), getattr(event, "y", None)
    if island._expanded and ex is not None and ey is not None:
        hit = island._hit_action(ex, ey)
        if hit is not None:
            island._press_action = hit
            island._hover_action = hit
            island._footer_last_action = hit
            driver = getattr(island, "_footer_driver", None)
            if driver is not None:
                driver.set_pressed(True)
            else:
                _r.update_footer_hover(island)
    island._drag_press = (event.x_root, event.y_root, island.window.winfo_x(), island.window.winfo_y())
    island._dragged = False


def on_drag(island: Any, event: tk.Event) -> None:
    """Drag the island and evaluate magnetic top-center snap."""
    if island._drag_press is None:
        return
    sx, sy, wx, wy = island._drag_press
    dx, dy = event.x_root - sx, event.y_root - sy
    if not island._dragged and abs(dx) + abs(dy) < island.DRAG_THRESHOLD:
        return
    if not island._dragged:
        island._dragged = True
        island._press_snap_target = None
        had_footer = (
            island._hover_action is not None
            or getattr(island, "_press_action", None) is not None
        )
        if had_footer:
            island._hover_action = None
            island._press_action = None
            try:
                if hasattr(island.canvas, "configure"):
                    island.canvas.configure(cursor="")
            except tk.TclError:
                pass
            driver = getattr(island, "_footer_driver", None)
            if driver is not None:
                driver.set_pressed(False)
                driver.set_hover(False)
            elif island._expanded:
                _r.update_footer_hover(island)
        island._cancel_hover_timers()
        island._snap_anim.stop()
        island._snap_from_pos = island._snap_to_pos = None
    raw_x, raw_y = wx + dx, wy + dy
    w, h = island._current_size
    work_area, is_primary = island._work_area_at(round(raw_x + w / 2.0), round(raw_y + h / 2.0))
    ev = evaluate_top_center_snap(
        raw_x, raw_y, w, h, island._last_compact_size[0], work_area, island.scale,
        was_engaged=island._snap_engaged, is_primary=is_primary,
    )
    prev_engaged = island._snap_engaged
    island._snap_engaged, island._snap_strength, island._snap_eval = ev.engaged, ev.strength, ev
    if ev.engaged:
        island._snap_indicator_strength = max(0.35, ev.strength)
    island._anchor_cx = island._anchor_top = None
    island._current_pos = (ev.display_x, ev.display_y)
    island._set_window_geometry(f"+{ev.display_x}+{ev.display_y}")
    if ev.engaged != prev_engaged:
        island._set_snap_indicator(ev.engaged)


def on_release(island: Any, event: tk.Event) -> None:
    """Finish drag/snap or toggle expansion / invoke footer action on click."""
    was_dragged, snap_ev = island._dragged, island._snap_eval
    press_snap_target = island._press_snap_target
    was_snapped = island._snap_engaged and snap_ev is not None and snap_ev.engaged
    island._drag_press = island._snap_eval = island._press_snap_target = None
    island._dragged = False
    if getattr(island, "_press_action", None) is not None:
        island._press_action = None
        island._reset_footer_driver()
    if was_dragged:
        w, h = island._current_size
        compact_w, compact_h = island._last_compact_size
        if was_snapped and snap_ev is not None:
            start_pos = island._current_pos or (island.window.winfo_x(), island.window.winfo_y())
            island._snap_indicator_strength = max(0.35, snap_ev.strength)
            island._snap_engaged, island._snap_strength = False, 0.0
            save_pos = island._commit_snap_position(snap_ev)
            island._snap_from_pos, island._snap_to_pos = start_pos, (snap_ev.dock_x, snap_ev.dock_y)
            island._set_snap_indicator(False)
            island._glide_to(snap_ev.dock_x, snap_ev.dock_y)
            island.on_save_position(*save_pos)
            return
        island._snap_engaged, island._snap_strength = False, 0.0
        x, y = island._current_pos if island._current_pos is not None else (island.window.winfo_x(), island.window.winfo_y())
        work_area, _ = island._work_area_at(round(x + w / 2.0), round(y + h / 2.0))
        clamped_x, clamped_y, compact_x, anchor_cx, anchor_top = resolve_dropped_position(
            x, y, w, h, compact_w, compact_h, work_area,
            centered_anchor=island._expanded or island._morph_from_size is not None,
        )
        if anchor_cx is not None:
            island._anchor_cx, island._anchor_top = anchor_cx, anchor_top
        island._pos = (compact_x, clamped_y)
        if (clamped_x, clamped_y) != (x, y):
            island._glide_to(clamped_x, clamped_y)
        island.on_save_position(compact_x, clamped_y)
        return

    if press_snap_target is not None:
        island._current_pos = press_snap_target
    if island._expanded:
        action = island._hit_action(event.x, event.y)
        island._cancel_hover_timers()
        if action is None and not island._pinned:
            island._pinned = True
            return
        island._pinned = False
        island._set_expanded(False)
        if action in ("details", "overflow_details"):
            defer_action(island, island.on_open)()
        elif action == "settings" and island.on_open_settings is not None:
            defer_action(island, island.on_open_settings)()
        elif action == "tokens" and getattr(island, "on_open_tokens", None) is not None:
            defer_action(island, island.on_open_tokens)()
        elif isinstance(action, str) and action.startswith("token_model:") and getattr(island, "on_open_tokens", None) is not None:
            model_name = action.split(":", 1)[1]
            defer_action(island, lambda m=model_name: island.on_open_tokens(model_filter=m))()
    else:
        island._pinned = True
        island._set_expanded(True)


def defer_action(island: Any, callback: Callable[[], None]) -> Callable[[], None]:
    """Schedule ``callback`` on the next idle tick if the island is still open."""
    def dispatch() -> None:
        def run() -> None:
            if not island._closed:
                callback()
        try:
            island.root.after(0, run)
        except tk.TclError:
            pass
    return dispatch


def show_menu(island: Any, event: tk.Event) -> str:
    """Open the Fluent context menu anchored to the island right-click."""
    if island._closed or getattr(island, "_menu_opening", False):
        return "break"
    island._cancel_hover_timers()
    island._destroy_context_menu()
    items: list[MenuEntry] = [
        MenuAction("打开详细用量", island.on_open, icon="details", primary=True),
        MenuAction("吸附到顶部中央", island.snap_to_top_center, icon="snap"),
    ]
    if island.on_open_settings is not None:
        items.append(MenuAction("Agent 监控设置…", island.on_open_settings, icon="settings"))
    if island.on_hide is not None:
        items.append(MenuSeparator())
        items.append(MenuAction("隐藏悬浮胶囊", island.on_hide, icon="hide", danger=True))

    def _on_menu_closed() -> None:
        island._menu_open = False
        island._context_menu = None

    menu = FloatingMenu(
        island.root,
        colors=island.colors,
        font_family=island.font_family,
        items=items,
        min_width=212,
        on_close=_on_menu_closed,
    )
    island._context_menu = menu
    island._menu_open = True
    island._menu_opening = True
    try:
        menu.popup(event.x_root, event.y_root, align_x="left", align_y="below")
    except Exception:
        island._menu_open = False
        raise
    finally:
        island._menu_opening = False
    return "break"
