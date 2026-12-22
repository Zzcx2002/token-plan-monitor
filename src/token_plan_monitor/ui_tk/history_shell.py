"""Window skeleton construction and initial layout fitting helpers for HistoryWindow."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from ..core.appearance import OUTER_PADDING
from ..core.history_chart import RANGE_KEYS
from ..core.models import MonitorViewState
from ..core.presentation import HISTORY_RANGE_LABELS, HISTORY_WINDOW_TITLE
from ..metered.chart import METERED_METRIC_KEYS, METERED_METRIC_LABELS
from ..metered.models import MeteredViewState
from . import motion as motion_tk
from .history_export import add_history_export_buttons, bind_history_shortcuts
from .metered_views import SegmentedPill
from .popup_plans import handle_history_plan_account_select
from .tk_containers import ScrollableBody, SegmentedBar
from .tk_select import FluentSelect
from .tk_widgets import HairlineSeam, VerticalSeam
from .win32_display import dpi_scale, window_work_area
from .win32_effects import install_window_effects
from .window_chrome import WindowChrome
from .window_geometry import WindowGeometry


class _RangeButtonProxy:
    def __init__(self, seg: SegmentedBar, k: str) -> None:
        self._seg = seg
        self._k = k

    def invoke(self) -> None:
        self._seg.invoke_key(self._k)

    def focus_set(self) -> None:
        self._seg.focus_set()


def open_history_window(
    win: Any,
    state: MonitorViewState,
    *,
    container: tk.Misc | None = None,
    host_window: tk.Toplevel | None = None,
    defer_render: bool = False,
) -> tk.Toplevel:
    app = win.app
    win.state = state
    win.view_mode = getattr(app, "view_mode", "plan")
    win.metered_state = getattr(app, "_metered_state", MeteredViewState())
    embedded = container is not None and host_window is not None
    win._embedded = embedded
    win.container = container if embedded else None
    if embedded:
        assert host_window is not None and container is not None
        window = host_window
        parent: tk.Misc = container
        win.window = window
    else:
        window = tk.Toplevel(app.root)
        window.withdraw()
        window.configure(background=app.colors["surface"])
        window.resizable(True, True)
        window.title(HISTORY_WINDOW_TITLE)
        app.theme_ctrl._apply_icon(window)
        install_window_effects(window, app.colors["surface"], glass=False)
        win.window = window
        window._geometry = WindowGeometry(window, app.storage, "history", (480, 420))  # type: ignore[attr-defined]
        wake_cb = getattr(getattr(app, "events_ctrl", None), "mark_wake_requested", None)
        window._chrome = WindowChrome(  # type: ignore[attr-defined]
            window, HISTORY_WINDOW_TITLE, app.colors, app.font_family, win.close,
            on_app_wake=wake_cb,
        )
        window.protocol("WM_DELETE_WINDOW", win.close)
        window.bind("<Escape>", lambda _event: win.close())
        window.bind("<Return>", win._activate_shortcut)
        bind_history_shortcuts(win, window)
        parent = window

    win.header = ttk.Frame(parent)
    win.header.pack(
        fill="x", padx=win.px(OUTER_PADDING), pady=(win.px(6 if embedded else 12), win.px(8)),
    )
    title_row = ttk.Frame(win.header)
    title_row.pack(fill="x", pady=(0, win.px(6)) if embedded else (0, 0))
    if not embedded:
        win.title_label = ttk.Label(title_row, text=HISTORY_WINDOW_TITLE, style="Title.TLabel")
        win.title_label.pack(side="left", anchor="w")
    win.mode_pill = SegmentedPill(
        title_row, app.colors, app.font_family,
        labels=("套餐", "按量"),
        selected=1 if win.view_mode == "metered" else 0,
        on_select=lambda idx: win.set_view_mode("metered" if idx == 1 else "plan"),
        bg_key="surface",
        width=108, height=28,
    )
    if win.metered_state.accounts or win.view_mode == "metered":
        win.mode_pill.pack(side="right")
    if embedded:
        win.context_label = ttk.Label(title_row, style="Caption.TLabel")
        win.context_label.pack(side="left", anchor="w")
    else:
        win.context_label = ttk.Label(win.header, style="Caption.TLabel")
        win.context_label.pack(anchor="w", pady=(win.px(4), win.px(8)))
    range_row = ttk.Frame(win.header)
    range_row.pack(anchor="w")
    win.range_var = tk.StringVar(window, win.range_key)
    win.range_segment = SegmentedBar(
        range_row,
        app.colors,
        app.font_family,
        [(key, HISTORY_RANGE_LABELS[key]) for key in RANGE_KEYS],
        selected_key=win.range_key,
        on_select=win._on_range_selected,
        variant="compact",
        bg_key="surface",
        variable=win.range_var,
    )
    win.range_segment.pack(side="left")
    win.range_buttons = {key: _RangeButtonProxy(win.range_segment, key) for key in RANGE_KEYS}

    win.filters = ttk.Frame(win.header)
    win.plan_account_selector = FluentSelect(
        win.filters, app.colors, app.font_family, state="readonly", width=18, bg_key="surface", compact=True,
    )
    win.plan_account_selector.bind("<<ComboboxSelected>>", lambda _e: handle_history_plan_account_select(win))
    win.plan_selector = FluentSelect(
        win.filters, app.colors, app.font_family, state="readonly", width=14, bg_key="surface", compact=True,
    )
    win.plan_selector.bind("<<ComboboxSelected>>", win._select_plan)
    win.kind_selector = FluentSelect(
        win.filters, app.colors, app.font_family, state="readonly", width=9, bg_key="surface", compact=True,
    )
    win.kind_selector.bind("<<ComboboxSelected>>", win._select_kind)
    win.metered_acct_selector = FluentSelect(
        win.filters, app.colors, app.font_family, state="readonly", width=16, bg_key="surface", compact=True,
    )
    win.metered_acct_selector.bind("<<ComboboxSelected>>", win._select_metered_account)
    win.metered_metric_selector = FluentSelect(
        win.filters, app.colors, app.font_family, state="readonly", width=12, bg_key="surface", compact=True,
        values=[METERED_METRIC_LABELS[k] for k in METERED_METRIC_KEYS],
    )
    win.metered_metric_selector.current(METERED_METRIC_KEYS.index(win.metered_metric))
    win.metered_metric_selector.bind("<<ComboboxSelected>>", win._select_metered_metric)
    win.metered_currency_selector = FluentSelect(
        win.filters, app.colors, app.font_family, state="readonly", width=7, bg_key="surface", compact=True,
    )
    win.metered_currency_selector.bind("<<ComboboxSelected>>", win._select_metered_currency)

    win._header_seam = HairlineSeam(parent, app.colors)
    win._header_seam.pack(fill="x")

    win.body = ScrollableBody(parent, app.colors)
    win.body.pack(fill="both", expand=True)
    win.body.set_theme = win._on_body_theme
    win.doc = ttk.Frame(win.body.content)
    win.doc.pack(fill="x")
    win.body.canvas.bind("<Configure>", win._on_canvas_resize, add=True)

    win._footer_seam = HairlineSeam(parent, app.colors)
    win._footer_seam.pack(fill="x")
    win.footer = ttk.Frame(
        parent,
        padding=(win.px(OUTER_PADDING), win.px(8), win.px(OUTER_PADDING), win.px(10)),
    )
    win.footer.pack(fill="x")
    win.assign_button = ttk.Button(
        win.footer, text="", style="Secondary.TButton",
        command=win._assign_legacy_region,
    )
    add_history_export_buttons(win, win.footer)
    win._footer_assign_seam = VerticalSeam(win.footer, app.colors, height=16)
    win.refresh_button = ttk.Button(
        win.footer, text="立即刷新", style="Primary.TButton",
        command=app.popup_ctrl._quota_action,
    )
    win.refresh_button.pack(side="right")
    ttk.Button(
        win.footer, text="关闭", style="Ghost.TButton",
        command=(lambda: app.popup_ctrl._show_main_view("overview")) if embedded else win.close,
    ).pack(side="right", padx=(0, win.px(8)))
    if embedded:
        win._laid_out = True
        if not defer_render:
            win.render(win.state)
    else:
        window.after_idle(win._first_layout)
    return window


def first_history_layout(win: Any) -> None:
    if win._laid_out or win.window is None:
        return
    win._laid_out = True
    if not getattr(win, "_embedded", False):
        win._fit()
    win.render(win.state)
    if not getattr(win, "_embedded", False):
        hid_alpha = False
        if not motion_tk.prefers_reduced_motion():
            try:
                win.window.attributes("-alpha", 0.0)
                hid_alpha = True
            except tk.TclError:
                pass
        try:
            win.window.deiconify()
            win.window.lift()
            win.window.focus_force()
            motion_tk.fade_in_window(win.window, duration_ms=motion_tk.DUR_FAST)
            hid_alpha = False
        except Exception:
            if hid_alpha and win.window.winfo_exists():
                try:
                    win.window.attributes("-alpha", 1.0)
                except tk.TclError:
                    pass
            raise


def fit_history_window(win: Any, *, default_height: int, min_body_height: int) -> None:
    window = win.window
    if window is None or window._geometry.initialized:
        return
    window.update_idletasks()
    scale = dpi_scale(window)
    width = max(
        round(480 * scale),
        win.header.winfo_reqwidth(),
        win.doc.winfo_reqwidth(),
    )
    left, top, right, bottom = window_work_area(window)
    width = min(width, right - left - 40)
    fixed = (
        win.footer.winfo_reqheight()
        + win.header.winfo_reqheight()
        + window._chrome.header.winfo_reqheight()
        + win.app.px(8)
    )
    work_area_limit = max(min_body_height, bottom - top - 70 - fixed)
    default_limit = max(min_body_height, round(default_height * scale) - fixed)
    height = win.body.fit(min(work_area_limit, default_limit))
    window._geometry.fit((width, height + fixed))
