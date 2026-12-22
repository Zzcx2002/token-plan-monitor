"""Pointer hit-testing, drag, resize, and release handlers for DesktopWidget."""
from __future__ import annotations

import inspect
import logging
import sys
import threading
import time
import tkinter as tk
from contextlib import suppress
from dataclasses import replace
from typing import Any

from ..agent.presentation import agent_chips
from ..core.models import CacheError, WidgetPreferences
from .resize_coordinator import get_resize_coordinator
from .win32_display import dpi_scale, load_win32_dll, native_handle

logger = logging.getLogger(__name__)

_SWP_MOVE_FLAGS = 0x0001 | 0x0004 | 0x0010  # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
_MOTION_BATCH_MS = 16


def apply_widget_agent_activity(widget: Any, snapshot: Any, *, show_on_card: bool) -> None:
    if widget._closed:
        return
    prev_show = getattr(widget, "_show_agents", True)
    prev_sig = getattr(widget, "_agent_chip_sig", None)
    if show_on_card:
        chips, overflow = agent_chips(snapshot, max_visible=2, include_idle=False)
        new_sig: tuple[Any, ...] = (
            tuple(
                (
                    c.agent_id, c.short_label, c.phase, c.phase_label, c.tone_role,
                    c.is_subagent, c.subagent_count, c.subagent_waiting_count,
                    c.subagent_type, c.lead_is_subagent,
                )
                for c in chips
            ),
            overflow,
        )
    else:
        new_sig = ((), 0)
    widget._agent_snapshot = snapshot
    widget._show_agents = show_on_card
    widget._agent_chip_sig = new_sig
    if hasattr(widget.card, "agent_snapshot"):
        widget.card.agent_snapshot = snapshot
    if hasattr(widget.card, "show_agents"):
        widget.card.show_agents = show_on_card
    if not show_on_card and not prev_show:
        return
    if show_on_card and prev_show and prev_sig == new_sig:
        return
    widget._sync_min_height()
    widget.render(widget._state, widget._display)


def apply_widget_metered_state(widget: Any, state: Any, view_mode: str) -> None:
    if widget._closed:
        return
    prev_state = getattr(widget, "_metered_state", None)
    prev_mode = getattr(widget, "_view_mode", "plan")
    widget._metered_state = state
    widget._view_mode = view_mode
    if hasattr(widget.card, "metered_state"):
        widget.card.metered_state = state
    if hasattr(widget.card, "set_view_mode"):
        widget.card.set_view_mode(view_mode)
    elif hasattr(widget.card, "view_mode"):
        widget.card.view_mode = view_mode
    if (
        prev_mode == "plan"
        and view_mode == "plan"
        and bool(prev_state is not None and prev_state.accounts) == bool(state and state.accounts)
    ):
        return
    widget._sync_min_height()
    widget.render(widget._state, widget._display)


def _set_cursor(target: Any, cursor: str) -> None:
    if getattr(target, "_last_cursor", None) == cursor:
        return
    target._last_cursor = cursor
    target.configure(cursor=cursor)


def _invoke_open(on_open: Any, account_id: str | None = None) -> None:
    if account_id is not None:
        try:
            sig = inspect.signature(on_open)
            if "account_id" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                on_open(account_id=account_id)
                return
        except (TypeError, ValueError):
            pass
    on_open()


def handle_widget_resize_cursor(widget: Any, event: tk.Event) -> None:
    """Update hover state and pointer cursor across resize edges and card controls."""
    edge = widget._edge(event)
    cursors = {
        "n": "size_ns", "s": "size_ns", "e": "size_we", "w": "size_we",
        "ne": "size_ne_sw", "sw": "size_ne_sw", "nw": "size_nw_se", "se": "size_nw_se",
    }
    if edge:
        for setter, arg in (
            ("set_refresh_hovered", False),
            ("set_mode_hovered", None),
            ("set_plan_nav_hovered", 0),
            ("set_plan_row_hovered", None),
            ("set_metered_row_hovered", None),
        ):
            if hasattr(widget.card, setter):
                getattr(widget.card, setter)(arg)
        _set_cursor(event.widget, cursors[edge])
        return
    if getattr(event, "widget", None) is widget.card:
        ref_hit = widget.card.refresh_hit(event.x, event.y)
        hit_mode = None if ref_hit else widget.card.mode_hit(event.x, event.y)
        nav_hit = (
            0
            if (ref_hit or hit_mode is not None or not hasattr(widget.card, "plan_nav_hit"))
            else widget.card.plan_nav_hit(event.x, event.y)
        )
        row_hit = (
            None
            if (ref_hit or hit_mode is not None or nav_hit != 0 or not hasattr(widget.card, "plan_row_hit"))
            else widget.card.plan_row_hit(event.x, event.y)
        )
        m_row_hit = (
            None
            if (ref_hit or hit_mode is not None or nav_hit != 0 or row_hit is not None or not hasattr(widget.card, "metered_row_hit"))
            else widget.card.metered_row_hit(event.x, event.y)
        )
        if hasattr(widget.card, "set_refresh_hovered"):
            widget.card.set_refresh_hovered(ref_hit)
        elif ref_hit != widget.card._refresh_hovered:
            widget.card._refresh_hovered = ref_hit
            widget.card.draw()
        if hasattr(widget.card, "set_mode_hovered"):
            widget.card.set_mode_hovered(hit_mode)
        if hasattr(widget.card, "set_plan_nav_hovered"):
            widget.card.set_plan_nav_hovered(nav_hit)
        if hasattr(widget.card, "set_plan_row_hovered"):
            widget.card.set_plan_row_hovered(row_hit)
        if hasattr(widget.card, "set_metered_row_hovered"):
            widget.card.set_metered_row_hovered(m_row_hit)
        _set_cursor(
            event.widget,
            "hand2" if (ref_hit or hit_mode is not None or nav_hit != 0 or row_hit is not None or m_row_hit is not None) else "",
        )
        return
    _set_cursor(event.widget, "")


def handle_widget_press(widget: Any, event: tk.Event) -> None:
    """Start refresh, mode, plan-nav, resize, or window-drag interaction on press."""
    widget._cancel_hover()
    widget._stop_glide()
    if getattr(event, "widget", None) is widget.card:
        if widget.card.refresh_hit(event.x, event.y):
            widget._refresh_press = True
            if hasattr(widget.card, "set_refresh_pressed"):
                widget.card.set_refresh_pressed(True)
            return
        hit_mode = widget.card.mode_hit(event.x, event.y)
        if hit_mode is not None:
            widget._mode_press = hit_mode
            if hasattr(widget.card, "set_mode_pressed"):
                widget.card.set_mode_pressed(hit_mode)
            return
        nav_hit = widget.card.plan_nav_hit(event.x, event.y) if hasattr(widget.card, "plan_nav_hit") else 0
        if nav_hit != 0:
            widget._plan_nav_press = nav_hit
            return
        widget._plan_row_press = widget.card.plan_row_hit(event.x, event.y) if hasattr(widget.card, "plan_row_hit") else None
        widget._metered_row_press = (
            widget.card.metered_row_hit(event.x, event.y)
            if widget._plan_row_press is None and hasattr(widget.card, "metered_row_hit")
            else None
        )
    else:
        widget._plan_row_press = None
        widget._metered_row_press = None
    widget._refresh_press = False
    widget._mode_press = None
    widget._plan_nav_press = 0
    edge = widget._edge(event)
    if edge:
        x, y = widget.window.winfo_x(), widget.window.winfo_y()
        w, h = widget.window.winfo_width(), widget.window.winfo_height()
        work_area = widget._work_area(x, y, w, h)
        scale = dpi_scale(widget.window)
        widget._resize_press = (
            edge, event.x_root, event.y_root, x, y, w, h, scale, work_area,
        )
        coord = get_resize_coordinator(widget.window)
        if coord is not None:
            coord.begin_resize(from_win32=False)
        return
    widget._press = (event.x_root, event.y_root, widget.window.winfo_x(), widget.window.winfo_y())
    widget._dragged = False


def _cancel_motion_batch(widget: Any) -> None:
    token = getattr(widget, "_motion_batch_after", None)
    if token is not None:
        with suppress(tk.TclError, AttributeError):
            widget.window.after_cancel(token)
        widget._motion_batch_after = None


def _widget_prefs_lock(widget: Any) -> threading.Lock:
    lock = getattr(widget, "_prefs_save_lock", None)
    if lock is None:
        lock = threading.Lock()
        widget._prefs_save_lock = lock
    return lock


def save_widget_preferences_sync(widget: Any, preferences: WidgetPreferences) -> None:
    """Persist widget preferences synchronously under the shared lock (cancels stale async writes)."""
    widget._preferences = preferences
    with _widget_prefs_lock(widget):
        widget._prefs_save_latest = None
        try:
            widget.storage.save_widget_preferences(preferences)
        except CacheError as exc:
            logger.warning("Could not save desktop widget preferences: %s", exc.message)
    widget.on_preferences_changed()


def save_widget_preferences_async(widget: Any, preferences: WidgetPreferences) -> None:
    """Coalesce and persist widget preferences asynchronously under the shared lock."""
    widget._preferences = preferences
    lock = _widget_prefs_lock(widget)
    done = getattr(widget, "_prefs_save_done", None)
    if done is None:
        done = threading.Event()
        widget._prefs_save_done = done
    with lock:
        widget._prefs_save_latest = preferences
        done.clear()
        thread = getattr(widget, "_prefs_save_thread", None)
        if thread is None or not thread.is_alive():
            def _worker() -> None:
                while True:
                    with lock:
                        latest = getattr(widget, "_prefs_save_latest", None)
                        if latest is None:
                            done.set()
                            return
                        widget._prefs_save_latest = None
                        try:
                            widget.storage.save_widget_preferences(latest)
                        except CacheError as exc:
                            logger.warning("Could not save desktop widget preferences: %s", exc.message)

            widget._prefs_save_thread = threading.Thread(
                target=_worker, name="widget-prefs-writer", daemon=True
            )
            widget._prefs_save_thread.start()
    widget.on_preferences_changed()


def drain_widget_preferences_writes(widget: Any, *, timeout: float = 0.5) -> None:
    """Wait for any in-flight async widget preference write and flush remaining state synchronously."""
    done = getattr(widget, "_prefs_save_done", None)
    if done is not None:
        done.wait(timeout=max(0.0, float(timeout)))
    with _widget_prefs_lock(widget):
        latest = getattr(widget, "_prefs_save_latest", None)
        if latest is not None:
            widget._prefs_save_latest = None
            try:
                widget.storage.save_widget_preferences(latest)
            except CacheError as exc:
                logger.warning("Could not flush desktop widget preferences: %s", exc.message)
            if done is not None:
                done.set()


def cancel_widget_resize(widget: Any, event: Any = None) -> None:
    """Clean up an in-progress resize/drag if the widget unmaps or loses focus mid-gesture."""
    if event is not None and getattr(event, "widget", None) not in (None, widget.window):
        return
    had_resize = widget._resize_press is not None
    had_press = getattr(widget, "_press", None) is not None
    if not had_resize and not had_press:
        return
    _cancel_motion_batch(widget)
    widget._pending_resize_geom = None
    widget._pending_move_pos = None
    widget._resize_press = None
    widget._press = None
    widget._dragged = False
    if had_resize:
        coord = get_resize_coordinator(widget.window, create=False)
        if coord is not None:
            coord.end_resize()
        with suppress(Exception):
            widget.geometry.flush(async_write=True)


def _apply_move_pos(widget: Any, nx: int, ny: int) -> None:
    if sys.platform == "win32" and isinstance(widget.window, tk.Misc):
        user32 = load_win32_dll("user32")
        if user32 is not None:
            try:
                hwnd = native_handle(widget.window)
                if hwnd and user32.SetWindowPos(hwnd, None, int(nx), int(ny), 0, 0, _SWP_MOVE_FLAGS):
                    return
            except (AttributeError, OSError, tk.TclError):
                pass
    widget.window.geometry(f"+{nx}+{ny}")


def _commit_pending_motion(widget: Any) -> None:
    widget._motion_batch_after = None
    widget._last_motion_commit_ts = time.monotonic()
    pending_resize = getattr(widget, "_pending_resize_geom", None)
    if pending_resize is not None:
        widget._pending_resize_geom = None
        nw, nh, nx, ny = pending_resize
        widget.window.geometry(f"{nw}x{nh}+{nx}+{ny}")
        return
    pending_move = getattr(widget, "_pending_move_pos", None)
    if pending_move is not None:
        widget._pending_move_pos = None
        _apply_move_pos(widget, pending_move[0], pending_move[1])


def _schedule_motion_commit(widget: Any) -> None:
    now = time.monotonic()
    last_ts = float(getattr(widget, "_last_motion_commit_ts", 0.0) or 0.0)
    if (now - last_ts) >= (_MOTION_BATCH_MS / 1000.0):
        _cancel_motion_batch(widget)
        _commit_pending_motion(widget)
        return
    if getattr(widget, "_motion_batch_after", None) is None:
        after_fn = getattr(widget.window, "after", None)
        if callable(after_fn):
            try:
                widget._motion_batch_after = after_fn(_MOTION_BATCH_MS, lambda: _commit_pending_motion(widget))
                return
            except tk.TclError:
                pass
        _commit_pending_motion(widget)


def handle_widget_drag(widget: Any, event: tk.Event) -> None:
    """Handle pointer drag for button tracking, edge resize, or card repositioning."""
    if getattr(widget, "_refresh_press", False):
        inside = widget.card.refresh_hit(event.x, event.y)
        if hasattr(widget.card, "set_refresh_pressed"):
            widget.card.set_refresh_pressed(inside)
        if hasattr(widget.card, "set_refresh_hovered"):
            widget.card.set_refresh_hovered(inside)
        if hasattr(widget.card, "configure"):
            try:
                _set_cursor(widget.card, "hand2" if inside else "")
            except tk.TclError:
                pass
        return
    if widget._mode_press is not None:
        inside = widget.card.mode_hit(event.x, event.y) == widget._mode_press
        target = widget._mode_press if inside else None
        if hasattr(widget.card, "set_mode_pressed"):
            widget.card.set_mode_pressed(target)
        if hasattr(widget.card, "set_mode_hovered"):
            widget.card.set_mode_hovered(target)
        if hasattr(widget.card, "configure"):
            try:
                _set_cursor(widget.card, "hand2" if inside else "")
            except tk.TclError:
                pass
        return
    if widget._resize_press is not None:
        if len(widget._resize_press) >= 9:
            edge, sx, sy, x, y, w, h, scale, (left, top, right, bottom) = widget._resize_press[:9]
        else:
            edge, sx, sy, x, y, w, h = widget._resize_press
            left, top, right, bottom = widget._work_area(x, y, w, h)
            scale = dpi_scale(widget.window)
        dx, dy = event.x_root - sx, event.y_root - sy
        minw, minh = (round(n * scale) for n in widget.geometry.minimum)
        nw = min(max(minw, w + dx if "e" in edge else w - dx if "w" in edge else w), right - left)
        nh = min(max(minh, h + dy if "s" in edge else h - dy if "n" in edge else h), bottom - top)
        nx = x + w - nw if "w" in edge else x
        ny = y + h - nh if "n" in edge else y
        max_x, max_y = max(left, right - nw), max(top, bottom - nh)
        nx, ny = min(max(nx, left), max_x), min(max(ny, top), max_y)
        widget._pending_resize_geom = (nw, nh, nx, ny)
        widget._pending_move_pos = None
        _schedule_motion_commit(widget)
        return
    if widget._press is None:
        return
    start_x, start_y, window_x, window_y = widget._press
    dx, dy = event.x_root - start_x, event.y_root - start_y
    if not widget._dragged and max(abs(dx), abs(dy)) < widget.DRAG_THRESHOLD:
        return
    widget._dragged = True
    widget._pending_move_pos = (window_x + dx, window_y + dy)
    widget._pending_resize_geom = None
    _schedule_motion_commit(widget)


def handle_widget_release(widget: Any, event: tk.Event) -> None:
    """Complete refresh, mode, plan-nav, resize, or drag/click interaction on button release."""
    if getattr(widget, "_refresh_press", False):
        widget._refresh_press = False
        if hasattr(widget.card, "set_refresh_pressed"):
            widget.card.set_refresh_pressed(False)
        hit = getattr(event, "widget", None) is widget.card and widget.card.refresh_hit(event.x, event.y)
        widget._sync_button_hover(event)
        if hit:
            if getattr(widget, "_view_mode", "plan") == "metered":
                cb = getattr(widget, "on_metered_refresh", None) or widget.on_refresh
                cb()
            else:
                widget.on_refresh()
        return
    if widget._mode_press is not None:
        mode = widget._mode_press
        widget._mode_press = None
        if hasattr(widget.card, "set_mode_pressed"):
            widget.card.set_mode_pressed(None)
        hit = getattr(event, "widget", None) is widget.card and widget.card.mode_hit(event.x, event.y) == mode
        widget._sync_button_hover(event)
        if hit and widget.on_mode_change is not None:
            widget.on_mode_change(mode)
        return
    if getattr(widget, "_plan_nav_press", 0) != 0:
        nav = widget._plan_nav_press
        widget._plan_nav_press = 0
        hit = (
            getattr(event, "widget", None) is widget.card
            and hasattr(widget.card, "plan_nav_hit")
            and widget.card.plan_nav_hit(event.x, event.y) == nav
        )
        widget._sync_button_hover(event)
        if hit and widget.on_cycle_plan is not None:
            widget.on_cycle_plan(nav)
        return
    if widget._resize_press is not None:
        _cancel_motion_batch(widget)
        if getattr(widget, "_pending_resize_geom", None) is not None:
            _commit_pending_motion(widget)
        widget._resize_press = None
        coord = get_resize_coordinator(widget.window, create=False)
        if coord is not None:
            coord.end_resize()
        try:
            widget.geometry.flush(async_write=True)
        except TypeError:
            widget.geometry.flush()
        sync_region = getattr(widget, "_sync_rounded_region", None)
        if callable(sync_region):
            sync_region(widget.window.winfo_width(), widget.window.winfo_height(), redraw=True, defer=False)
        save_async = getattr(widget, "_save_preferences_async", None)
        next_prefs = replace(widget._preferences, x=widget.window.winfo_x(), y=widget.window.winfo_y())
        if callable(save_async):
            save_async(next_prefs)
        else:
            widget._save_preferences(next_prefs)
        return
    if widget._press is None:
        return
    _cancel_motion_batch(widget)
    if getattr(widget, "_pending_move_pos", None) is not None:
        _commit_pending_motion(widget)
    dragged = widget._dragged
    row_press = getattr(widget, "_plan_row_press", None)
    m_row_press = getattr(widget, "_metered_row_press", None)
    widget._press = None
    widget._dragged = False
    widget._plan_row_press = None
    widget._metered_row_press = None
    if dragged:
        cur_x, cur_y = widget.window.winfo_x(), widget.window.winfo_y()
        x, y = widget._clamp_position(cur_x, cur_y, widget.window.winfo_width(), widget.window.winfo_height())
        widget._glide_to(cur_x, cur_y, x, y)
        save_async = getattr(widget, "_save_preferences_async", None)
        next_prefs = replace(widget._preferences, x=x, y=y)
        if callable(save_async):
            save_async(next_prefs)
        else:
            widget._save_preferences(next_prefs)
    elif (
        row_press is not None
        and getattr(event, "widget", None) is widget.card
        and hasattr(widget.card, "plan_row_hit")
        and widget.card.plan_row_hit(event.x, event.y) == row_press
    ):
        multi = getattr(widget, "_multi_state", None)
        active = multi.active_state if multi is not None else None
        active_id = active.target_id if active is not None else ""
        if row_press != active_id and widget.on_select_plan is not None:
            widget.on_select_plan(row_press)
        else:
            _invoke_open(widget.on_open)
    elif (
        m_row_press is not None
        and getattr(event, "widget", None) is widget.card
        and hasattr(widget.card, "metered_row_hit")
        and widget.card.metered_row_hit(event.x, event.y) == m_row_press
    ):
        _invoke_open(widget.on_open, account_id=m_row_press)
    elif getattr(widget, "_view_mode", "plan") == "plan" and widget._state.status == "unconfigured":
        widget.on_settings()
    else:
        _invoke_open(widget.on_open)


def sync_button_hover(widget: Any, event: tk.Event) -> None:
    """Re-synchronize card button hover state after a pointer release."""
    if getattr(event, "widget", None) is widget.card and hasattr(event, "x") and hasattr(event, "y"):
        try:
            w = widget.card.winfo_width()
            h = widget.card.winfo_height()
        except (AttributeError, tk.TclError):
            w = h = 0
        if w <= 1 or h <= 1:
            try:
                w = max(w, int(widget.card["width"]))
                h = max(h, int(widget.card["height"]))
            except (KeyError, TypeError, ValueError, tk.TclError):
                pass
        inside_card = 0 <= event.x < w and 0 <= event.y < h
        if inside_card and hasattr(event, "x_root") and hasattr(event, "y_root"):
            widget._resize_cursor(event)
            return
        ref_hit = inside_card and widget.card.refresh_hit(event.x, event.y)
        hit_mode = None if ref_hit else (widget.card.mode_hit(event.x, event.y) if inside_card else None)
    else:
        ref_hit, hit_mode = False, None
    for setter, arg in (
        ("set_refresh_hovered", ref_hit),
        ("set_mode_hovered", hit_mode),
        ("set_plan_nav_hovered", 0),
        ("set_plan_row_hovered", None),
        ("set_metered_row_hovered", None),
    ):
        if hasattr(widget.card, setter):
            getattr(widget.card, setter)(arg)
    if hasattr(widget.card, "configure"):
        try:
            widget.card.configure(cursor="hand2" if (ref_hit or hit_mode is not None) else "")
        except tk.TclError:
            pass
