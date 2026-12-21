"""Hover preview and context-menu orchestration helpers for DesktopWidget."""
from __future__ import annotations

import tkinter as tk
from typing import Any

from .card_hover import CardHoverPreview, build_menu_summary_header
from .popup_menu import FloatingMenu
from .popup_plans import build_desktop_widget_menu_items


def cancel_widget_hover(widget: Any) -> None:
    widget._cancel_hover_timers()
    preview = getattr(widget, "_hover_preview", None)
    if preview is not None:
        preview.hide()
        widget._hover = preview.window


def destroy_widget_context_menu(widget: Any) -> None:
    if widget._context_menu is not None:
        try:
            widget._context_menu.close()
        except tk.TclError:
            pass
        widget._context_menu = None


def handle_widget_enter(widget: Any, *, floating_menu_cls: Any = FloatingMenu) -> None:
    if widget._closed:
        return
    widget._cancel_hover()
    if hasattr(widget.card, "set_card_hovered"):
        widget.card.set_card_hovered(True)
    elif not widget.card._card_hovered:
        widget.card._card_hovered = True
        widget.card.draw()
    if widget.visible and floating_menu_cls.active() is None:
        widget._hover_after = widget.root.after(350, widget._show_hover)


def hide_hover_if_outside(widget: Any) -> None:
    widget._hover_leave_after = None
    if widget._closed:
        return
    try:
        containing = widget.root.winfo_containing(
            widget.root.winfo_pointerx(), widget.root.winfo_pointery()
        )
    except (KeyError, tk.TclError):
        containing = None
    while containing is not None:
        if containing == widget.window:
            return
        containing = getattr(containing, "master", None)
    widget._refresh_press = False
    widget._mode_press = None
    widget._plan_nav_press = 0
    widget._plan_row_press = None
    for setter, arg in (
        ("set_refresh_pressed", False),
        ("set_refresh_hovered", False),
        ("set_mode_pressed", None),
        ("set_mode_hovered", None),
        ("set_plan_nav_hovered", 0),
        ("set_plan_row_hovered", None),
        ("set_metered_row_hovered", None),
    ):
        if hasattr(widget.card, setter):
            getattr(widget.card, setter)(arg)
    if hasattr(widget.card, "set_card_hovered"):
        widget.card.set_card_hovered(False)
    elif widget.card._card_hovered or widget.card._refresh_hovered:
        widget.card._card_hovered = False
        widget.card._refresh_hovered = False
        widget.card.draw()
    widget._cancel_hover()


def show_widget_hover(
    widget: Any,
    *,
    hover_preview_cls: Any = CardHoverPreview,
    floating_menu_cls: Any = FloatingMenu,
) -> None:
    widget._hover_after = None
    if widget._closed or not widget.visible or floating_menu_cls.active() is not None:
        return
    try:
        if not widget.window.winfo_viewable():
            return
    except tk.TclError:
        return
    preview = getattr(widget, "_hover_preview", None)
    if preview is None:
        preview = hover_preview_cls(widget.root, widget.colors, widget.font_family)
        widget._hover_preview = preview
    ax, ay = widget.window.winfo_x(), widget.window.winfo_y()
    aw, ah = max(1, widget.window.winfo_width()), max(1, widget.window.winfo_height())
    work_area = widget._work_area(ax, ay, aw, ah)
    preview.show(
        anchor_rect=(ax, ay, aw, ah),
        work_area=work_area,
        state=widget._state,
        display=widget._display,
        metered_state=getattr(widget, "_metered_state", None),
        agent_snapshot=getattr(widget, "_agent_snapshot", None) if getattr(widget, "_show_agents", True) else None,
        view_mode=getattr(widget, "_view_mode", "plan"),
        multi_state=getattr(widget, "_multi_state", None),
    )
    widget._hover = preview.window


def show_widget_menu(
    widget: Any,
    event: tk.Event,
    *,
    floating_menu_cls: Any = FloatingMenu,
    header_fn: Any = build_menu_summary_header,
    items_fn: Any = build_desktop_widget_menu_items,
) -> str:
    if widget._closed or getattr(widget, "_menu_opening", False):
        return "break"
    widget._cancel_hover()
    widget._destroy_context_menu()
    metered_state = getattr(widget, "_metered_state", None)
    agent_snap = getattr(widget, "_agent_snapshot", None) if getattr(widget, "_show_agents", True) else None
    header = header_fn(
        widget._state, widget._display, metered_state=metered_state,
        agent_snapshot=agent_snap, multi_state=getattr(widget, "_multi_state", None), on_click=widget.on_open,
    )
    items = items_fn(widget)
    menu = floating_menu_cls(
        widget.root, colors=widget.colors, font_family=widget.font_family,
        items=items, header=header, min_width=244, on_close=widget._on_menu_closed,
    )
    widget._context_menu = menu
    widget._menu_open = True
    widget._menu_opening = True
    try:
        menu.popup(event.x_root, event.y_root, align_x="left", align_y="below")
    except Exception:
        widget._menu_open = False
        raise
    finally:
        widget._menu_opening = False
    return "break"


def run_widget_quota_action(widget: Any) -> None:
    if getattr(widget, "_view_mode", "plan") == "metered":
        m_state = getattr(widget, "_metered_state", None)
        has_accounts = bool(m_state is not None and getattr(m_state, "accounts", ()))
        if not has_accounts:
            cb = getattr(widget, "on_metered_settings", None) or widget.on_settings
            cb()
            return
        cb = getattr(widget, "on_metered_refresh", None) or widget.on_refresh
        cb()
        return
    if widget._display.command == "check-credentials":
        widget.on_settings()
    else:
        widget.on_refresh()
