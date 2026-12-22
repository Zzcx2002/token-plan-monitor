"""Popup DPI-change refresh helper for mixed-DPI Windows displays."""
from __future__ import annotations

import tkinter as tk
from contextlib import suppress
from tkinter import ttk
from typing import Any

from ..core.appearance import OUTER_PADDING
from .chrome_buttons import ChromeButton, ThemeIconButton
from .metered_views import SegmentedPill
from .popup_quota import layout_ring_grid
from .tk_controls import SegmentedBar
from .tk_select import FluentSelect
from .tk_widgets import RoundedPanel, StatusPill
from .typography import make_font_bundle, role_font
from .ui_lifecycle import MAIN_VIEW_MINIMUMS


def _rescale_custom_controls(widget: tk.Misc, scale: float, *, bundle: Any = None) -> None:
    if not hasattr(widget, "winfo_children"):
        return
    try:
        children = list(widget.winfo_children())
    except tk.TclError:
        return
    for child in children:
        if isinstance(
            child,
            (SegmentedBar, FluentSelect, StatusPill, SegmentedPill, RoundedPanel, ChromeButton, ThemeIconButton),
        ):
            with suppress(tk.TclError):
                child.rescale(scale)
        elif isinstance(child, ttk.Entry):
            with suppress(tk.TclError):
                if str(child.cget("style")) == "Mono.TEntry":
                    b = bundle or make_font_bundle(child.winfo_toplevel(), child)
                    child.configure(font=role_font(child, b, "mono", scale))
        elif callable(rescale_dpi := getattr(child, "_rescale_dpi", None)):
            with suppress(tk.TclError):
                rescale_dpi(scale)
        _rescale_custom_controls(child, scale, bundle=bundle)


def apply_popup_dpi_change(controller: Any, new_dpi: int) -> None:
    """Refresh popup scale, Tk scaling/fonts, ring canvas sizing, and re-render on DPI change."""
    popup = getattr(controller, "popup", None)
    if popup is None or new_dpi <= 0:
        return
    try:
        if not popup.winfo_exists():
            return
    except tk.TclError:
        return

    scale = max(0.75, new_dpi / 96.0)
    controller._popup_dpi = new_dpi
    controller._popup_scale = scale

    theme_ctrl = getattr(controller, "theme_ctrl", None)
    configure_style = (
        getattr(theme_ctrl, "_configure_style", None)
        if theme_ctrl is not None
        else getattr(controller, "_configure_style", None)
    )
    if callable(configure_style):
        with suppress(tk.TclError):
            configure_style()

    _rescale_custom_controls(popup, scale, bundle=getattr(getattr(controller, "_ui", controller), "font_bundle", None))

    active_view = getattr(controller, "_active_view", "overview")
    geom = getattr(controller, "popup_geometry", None)
    if geom is not None:
        with suppress(tk.TclError):
            geom.set_minimum(MAIN_VIEW_MINIMUMS.get(active_view, (360, 340)))

    plan_label = getattr(controller, "plan_label", None)
    if plan_label is not None:
        with suppress(tk.TclError):
            plan_label.configure(wraplength=round(230 * scale))

    nav_bar = getattr(controller, "nav_bar", None)
    if nav_bar is not None:
        with suppress(tk.TclError):
            nav_bar.configure(
                padding=(round(OUTER_PADDING * scale), round(6 * scale), round(OUTER_PADDING * scale), round(6 * scale))
            )

    ring_grid = getattr(controller, "ring_grid_frame", None)
    if ring_grid is not None:
        with suppress(tk.TclError):
            if ring_grid.winfo_exists():
                grid_w = ring_grid.winfo_width()
                if grid_w > 1:
                    layout_ring_grid(getattr(controller, "_ui", controller), grid_w)

    ui = getattr(controller, "_ui", controller)
    ui._agents_render_sig = None
    ui._metered_render_sig = None
    ui._all_plans_sig = None

    for method_name in ("_render_popup", "_render_popup_agents"):
        fn = getattr(controller, method_name, None)
        if callable(fn):
            with suppress(tk.TclError):
                fn()

    tsv = getattr(ui, "token_stats_view", None)
    if tsv is not None:
        with suppress(tk.TclError):
            if tsv.winfo_exists() and hasattr(tsv, "rescale"):
                tsv.rescale(scale)

    settings_dlg = getattr(ui, "_settings_dialog", None)
    if settings_dlg is not None and not getattr(settings_dlg, "_embedded", False):
        rescale_agents = getattr(settings_dlg, "_rescale_agent_icons", None)
        if callable(rescale_agents):
            with suppress(tk.TclError):
                rescale_agents(scale)

    history = getattr(ui, "history", None)
    if history is not None and getattr(history, "window", None) is not None:
        with suppress(tk.TclError):
            if history.window.winfo_exists() and getattr(history, "_laid_out", False):
                history._last_render_signature = None
                if getattr(history, "view_mode", "plan") == "metered":
                    history._sync_filters_and_render()
                else:
                    history.render(history.state)

    chrome = getattr(popup, "_chrome", None)
    if chrome is not None:
        if hasattr(chrome, "rescale"):
            with suppress(tk.TclError):
                chrome.rescale(scale)
        chrome.sync_region(redraw=False)
    with suppress(tk.TclError):
        popup.update_idletasks()
