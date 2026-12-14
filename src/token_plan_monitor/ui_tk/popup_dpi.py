"""Popup DPI-change refresh helper for mixed-DPI Windows displays."""
from __future__ import annotations

import tkinter as tk
from contextlib import suppress
from typing import Any

from ..core.appearance import OUTER_PADDING
from .popup_quota import layout_ring_grid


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

    configure_style = getattr(controller, "_configure_style", None)
    if callable(configure_style):
        with suppress(tk.TclError):
            configure_style()

    minimums = {"overview": (360, 340), "history": (480, 420), "settings": (600, 340)}
    active_view = getattr(controller, "_active_view", "overview")
    geom = getattr(controller, "popup_geometry", None)
    if geom is not None:
        with suppress(tk.TclError):
            geom.set_minimum(minimums.get(active_view, (360, 340)))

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

    for method_name in ("_render_popup", "_render_popup_agents"):
        fn = getattr(controller, method_name, None)
        if callable(fn):
            with suppress(tk.TclError):
                fn()

    chrome = getattr(popup, "_chrome", None)
    if chrome is not None:
        chrome.sync_region(redraw=False)
    with suppress(tk.TclError):
        popup.update_idletasks()
