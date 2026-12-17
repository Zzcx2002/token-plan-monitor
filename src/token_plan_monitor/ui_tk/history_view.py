"""Usage-history window for the Windows Tk shell.

The Tk counterpart of the macOS history panel. Every rule stays in the shared
pure modules: :mod:`history_chart` turns the raw ``HistoryEntry`` rows into
draw-ready geometry (cycle breaks, buckets, ticks, threshold) and
:mod:`presentation` owns all user-facing copy. This module only paints the
geometry on a ``tk.Canvas`` and wires the window, range buttons and the
disclosure tables.

Honesty rules inherited from the chart backend:

* The line never connects across a reset -- every cycle is its own segment.
* Percent-only plans never gain a fabricated absolute column or tooltip line.
* Thin or missing evidence renders the shared empty captions, never a curve
  built from a single point.
"""
from __future__ import annotations

import time
import tkinter as tk
from datetime import UTC, datetime
from tkinter import ttk

from ..core.appearance import OUTER_PADDING, SECTION_GAP
from ..core.brand_icons import provider_brand_icon
from ..core.history_chart import (
    PLOT_HEIGHT,
    RANGE_KEYS,
    Y_AXIS_WIDTH,
    ChartGeometry,
    build_chart,
)
from ..core.models import MonitorViewState
from ..core.presentation import (
    HISTORY_RANGE_LABELS,
    HISTORY_WINDOW_TITLE,
    history_context_line,
    history_empty_text,
    quota_display,
)
from ..metered.chart import METERED_METRIC_KEYS, METERED_METRIC_LABELS, MeteredChartGeometry
from ..metered.models import MeteredViewState
from ..providers import get_provider
from . import motion as motion_tk
from .brand_icons import set_ttk_label_brand_icon
from .history_chart_view import HistoryChart
from .history_export import add_history_export_buttons, bind_history_shortcuts
from .history_metered import (
    build_history_render_signature,
    build_metered_table,
    rebuild_metered_document,
    render_metered_filters,
    schedule_metered_render,
)
from .metered_views import MeteredChartCanvas, SegmentedPill
from .popup_plans import handle_history_plan_account_select, resolve_history_plan_state, sync_history_plan_filters
from .tk_containers import ScrollableBody, SegmentedBar
from .tk_select import FluentSelect
from .tk_widgets import HairlineSeam, RoundedPanel, VerticalSeam
from .win32_display import dpi_scale, window_work_area
from .win32_effects import (
    flush_view_layout,
    freeze_widget_redraw,
    install_window_effects,
)
from .window_chrome import WindowChrome
from .window_geometry import WindowGeometry

#: RoundedPanel(radius=14, padding=(12, 10)) reserves a 7px shadow margin plus 12dp padding per side.
_PANEL_CHROME_X = 2 * (7 + 12)
#: Fallback plot width before the first geometry pass has measured the doc.
_FALLBACK_PLOT_WIDTH = 360
#: Default window height, matching the macOS history panel; taller documents
#: scroll inside the body instead of growing the window to the screen.
_DEFAULT_HEIGHT = 500
_MIN_BODY_HEIGHT = 220


class HistoryWindow:
    """Frameless ``Toplevel`` carrying the charts and disclosure tables."""

    def __init__(self, app):
        self.app = app
        self.window: tk.Toplevel | None = None
        self.container: tk.Misc | None = None
        self._embedded: bool = False
        self.body: ScrollableBody | None = None
        self.doc: ttk.Frame | None = None
        self.header: ttk.Frame | None = None
        self.footer: ttk.Frame | None = None
        self.title_label: ttk.Label | None = None
        self._title_brand_icon: str | None = None
        self.context_label: ttk.Label | None = None
        self.refresh_button: ttk.Button | None = None
        self.assign_button: ttk.Button | None = None
        self.range_var: tk.StringVar | None = None
        self.range_buttons: dict[str, ttk.Radiobutton] = {}
        self.state: MonitorViewState = MonitorViewState()
        self.multi_state = getattr(app, "_multi_state", None)
        self.plan_account_choices: list[str] = []
        self.selected_plan_target_id: str | None = None
        self.metered_state: MeteredViewState = getattr(app, "_metered_state", MeteredViewState())
        self.view_mode: str = getattr(app, "view_mode", "plan")
        self.metered_account: str | None = None
        self.metered_metric: str = "cost"
        self.metered_currency: str | None = None
        self.metered_account_choices: list[str | None] = [None]
        self.metered_currency_choices: list[str] = []
        self.mode_pill: SegmentedPill | None = None
        self.range_key = RANGE_KEYS[0]
        self.plan: str | None = None
        self.kind: str | None = None
        self.plan_choices: tuple[str, ...] = ()
        self.kind_choices: tuple[str, ...] = ()
        self.chart_end = datetime.now(UTC)
        self.disclosure: ttk.Button | None = None
        self.table: ttk.Treeview | None = None
        self.table_expanded: set[str] = set()
        self.charts: dict[str, HistoryChart | MeteredChartCanvas] = {}
        self.geometries: dict[str, ChartGeometry | MeteredChartGeometry] = {}
        self._laid_out = False
        self._last_plot_width = 0.0
        self._last_render_signature: tuple | None = None
        self._resize_after: str | None = None
        self._scroll_after: str | None = None
        self._metered_debounce_after: str | None = None
        self._last_metered_rebuild_at: float = 0.0
        self._scroll_fraction = 0.0
        self._header_seam: HairlineSeam | None = None
        self._footer_seam: HairlineSeam | None = None
        self._footer_assign_seam: VerticalSeam | None = None

    def px(self, value: int) -> int:
        app = getattr(self, "app", None)
        if app is not None and hasattr(app, "px"):
            return app.px(value)
        win = getattr(self, "window", None)
        if win is not None and hasattr(win, "tk"):
            return max(1, round(value * dpi_scale(win)))
        return value

    # ------------------------------------------------------------ lifecycle
    def open(
        self,
        state: MonitorViewState,
        *,
        container: tk.Misc | None = None,
        host_window: tk.Toplevel | None = None,
        defer_render: bool = False,
    ) -> tk.Toplevel:
        app = self.app
        self.state = state
        self.view_mode = getattr(app, "view_mode", "plan")
        self.metered_state = getattr(app, "_metered_state", MeteredViewState())
        embedded = container is not None and host_window is not None
        self._embedded = embedded
        self.container = container if embedded else None
        if embedded:
            window = host_window
            parent: tk.Misc = container
            self.window = window
        else:
            window = tk.Toplevel(app.root)
            window.withdraw()
            window.configure(background=app.colors["surface"])
            window.resizable(True, True)
            window.title(HISTORY_WINDOW_TITLE)
            app._apply_icon(window)
            install_window_effects(window, app.colors["surface"], glass=False)
            self.window = window
            window._geometry = WindowGeometry(window, app.storage, "history", (480, 420))
            window._chrome = WindowChrome(
                window, HISTORY_WINDOW_TITLE, app.colors, app.font_family, self.close
            )
            window.protocol("WM_DELETE_WINDOW", self.close)
            window.bind("<Escape>", lambda event: self.close())
            window.bind("<Return>", self._activate_shortcut)
            bind_history_shortcuts(self, window)
            parent = window

        self.header = ttk.Frame(parent)
        self.header.pack(
            fill="x", padx=self.px(OUTER_PADDING), pady=(self.px(6 if embedded else 12), self.px(8)),
        )
        title_row = ttk.Frame(self.header)
        title_row.pack(fill="x", pady=(0, self.px(6)) if embedded else (0, 0))
        if not embedded:
            self.title_label = ttk.Label(title_row, text=HISTORY_WINDOW_TITLE, style="Title.TLabel")
            self.title_label.pack(side="left", anchor="w")
        self.mode_pill = SegmentedPill(
            title_row, app.colors, app.font_family,
            labels=("套餐", "按量"),
            selected=1 if self.view_mode == "metered" else 0,
            on_select=lambda idx: self.set_view_mode("metered" if idx == 1 else "plan"),
            bg_key="surface",
            width=108, height=28,
        )
        if self.metered_state.accounts or self.view_mode == "metered":
            self.mode_pill.pack(side="right")
        if embedded:
            self.context_label = ttk.Label(title_row, style="Caption.TLabel")
            self.context_label.pack(side="left", anchor="w")
        else:
            self.context_label = ttk.Label(self.header, style="Caption.TLabel")
            self.context_label.pack(anchor="w", pady=(self.px(4), self.px(8)))
        range_row = ttk.Frame(self.header)
        range_row.pack(anchor="w")
        self.range_var = tk.StringVar(window, self.range_key)
        self.range_segment = SegmentedBar(
            range_row,
            app.colors,
            app.font_family,
            [(key, HISTORY_RANGE_LABELS[key]) for key in RANGE_KEYS],
            selected_key=self.range_key,
            on_select=self._on_range_selected,
            variant="compact",
            bg_key="surface",
            variable=self.range_var,
        )
        self.range_segment.pack(side="left")

        class _RangeButtonProxy:
            def __init__(self, seg: SegmentedBar, k: str):
                self._seg = seg
                self._k = k
            def invoke(self) -> None:
                self._seg.invoke_key(self._k)
            def focus_set(self) -> None:
                self._seg.focus_set()

        self.range_buttons = {key: _RangeButtonProxy(self.range_segment, key) for key in RANGE_KEYS}

        self.filters = ttk.Frame(self.header)
        self.plan_account_selector = FluentSelect(
            self.filters, app.colors, app.font_family, state="readonly", width=18, bg_key="surface", compact=True,
        )
        self.plan_account_selector.bind("<<ComboboxSelected>>", lambda _e: handle_history_plan_account_select(self))
        self.plan_selector = FluentSelect(
            self.filters, app.colors, app.font_family, state="readonly", width=14, bg_key="surface", compact=True,
        )
        self.plan_selector.bind("<<ComboboxSelected>>", self._select_plan)
        self.kind_selector = FluentSelect(
            self.filters, app.colors, app.font_family, state="readonly", width=9, bg_key="surface", compact=True,
        )
        self.kind_selector.bind("<<ComboboxSelected>>", self._select_kind)
        self.metered_acct_selector = FluentSelect(
            self.filters, app.colors, app.font_family, state="readonly", width=16, bg_key="surface", compact=True,
        )
        self.metered_acct_selector.bind("<<ComboboxSelected>>", self._select_metered_account)
        self.metered_metric_selector = FluentSelect(
            self.filters, app.colors, app.font_family, state="readonly", width=12, bg_key="surface", compact=True,
            values=[METERED_METRIC_LABELS[k] for k in METERED_METRIC_KEYS],
        )
        self.metered_metric_selector.current(METERED_METRIC_KEYS.index(self.metered_metric))
        self.metered_metric_selector.bind("<<ComboboxSelected>>", self._select_metered_metric)
        self.metered_currency_selector = FluentSelect(
            self.filters, app.colors, app.font_family, state="readonly", width=7, bg_key="surface", compact=True,
        )
        self.metered_currency_selector.bind("<<ComboboxSelected>>", self._select_metered_currency)

        self._header_seam = HairlineSeam(parent, app.colors)
        self._header_seam.pack(fill="x")

        self.body = ScrollableBody(parent, app.colors)
        self.body.pack(fill="both", expand=True)
        self.body.set_theme = self._on_body_theme  # type: ignore[method-assign]
        self.doc = ttk.Frame(self.body.content)
        self.doc.pack(fill="x")
        self.body.canvas.bind("<Configure>", self._on_canvas_resize, add=True)

        self._footer_seam = HairlineSeam(parent, app.colors)
        self._footer_seam.pack(fill="x")
        self.footer = ttk.Frame(
            parent,
            padding=(self.px(OUTER_PADDING), self.px(8), self.px(OUTER_PADDING), self.px(10)),
        )
        self.footer.pack(fill="x")
        self.assign_button = ttk.Button(
            self.footer, text="", style="Secondary.TButton",
            command=self._assign_legacy_region,
        )
        add_history_export_buttons(self, self.footer)
        self._footer_assign_seam = VerticalSeam(self.footer, app.colors, height=16)
        self.refresh_button = ttk.Button(
            self.footer, text="立即刷新", style="Primary.TButton",
            command=app._quota_action,
        )
        self.refresh_button.pack(side="right")
        ttk.Button(
            self.footer, text="关闭", style="Ghost.TButton",
            command=(lambda: app._show_main_view("overview")) if embedded else self.close,
        ).pack(side="right", padx=(0, self.px(8)))
        if embedded:
            self._laid_out = True
            if not defer_render:
                self.render(self.state)
        else:
            window.after_idle(self._first_layout)
        return window

    def _first_layout(self) -> None:
        if self._laid_out or self.window is None:
            return
        self._laid_out = True
        if not getattr(self, "_embedded", False):
            self._fit()
        self.render(self.state)
        if not getattr(self, "_embedded", False):
            # A tray dispatch opens from behind other windows; raise explicitly
            # like the popup does instead of relying on implicit Toplevel focus.
            hid_alpha = False
            if not motion_tk.prefers_reduced_motion():
                try:
                    self.window.attributes("-alpha", 0.0)
                    hid_alpha = True
                except tk.TclError:
                    pass
            try:
                self.window.deiconify()
                self.window.lift()
                self.window.focus_force()
                motion_tk.fade_in_window(self.window, duration_ms=motion_tk.DUR_FAST)
                hid_alpha = False
            except Exception:
                if hid_alpha and self.window.winfo_exists():
                    try:
                        self.window.attributes("-alpha", 1.0)
                    except tk.TclError:
                        pass
                raise

    def focus(self) -> None:
        if getattr(self, "_embedded", False) and hasattr(self.app, "_show_main_view"):
            self.app._show_main_view("history", show_window=True)
            return
        if self.window is not None and self.window.winfo_exists():
            self.window.deiconify()
            self.window.lift()
            self.window.focus_force()

    def close(self, *, return_to_overview: bool = True) -> None:
        app = self.app
        window = self.window
        container = getattr(self, "container", None)
        embedded = getattr(self, "_embedded", False)
        if window is not None and window.winfo_exists():
            self._cancel_resize_timer()
            self._cancel_metered_debounce()
            if self._scroll_after is not None:
                window.after_cancel(self._scroll_after)
                self._scroll_after = None
            if not embedded:
                motion_tk.cancel_window_fade(window)
                window._geometry.flush()
                window.destroy()
        if embedded and container is not None and container.winfo_exists():
            for child in list(container.winfo_children()):
                child.destroy()
        self.window = None
        self.container = None
        self._embedded = False
        self.body = None
        self.doc = None
        self.title_label = None
        self._title_brand_icon = None
        self.assign_button = None
        self._header_seam = None
        self._footer_seam = None
        self._footer_assign_seam = None
        self.charts = {}
        self.geometries = {}
        app.history = None
        if embedded and return_to_overview and getattr(app, "_active_view", None) == "history":
            app._show_main_view("overview")

    # ---------------------------------------------------------------- layout
    def _fit(self) -> None:
        window = self.window
        if window is None or window._geometry.initialized:
            return
        window.update_idletasks()
        scale = dpi_scale(window)
        width = max(
            round(480 * scale),
            self.header.winfo_reqwidth(),
            self.doc.winfo_reqwidth(),
        )
        left, top, right, bottom = window_work_area(window)
        width = min(width, right - left - 40)
        fixed = (
            self.footer.winfo_reqheight()
            + self.header.winfo_reqheight()
            + window._chrome.header.winfo_reqheight()
            + self.app.px(8)
        )
        work_area_limit = max(_MIN_BODY_HEIGHT, bottom - top - 70 - fixed)
        default_limit = max(_MIN_BODY_HEIGHT, round(_DEFAULT_HEIGHT * scale) - fixed)
        height = self.body.fit(min(work_area_limit, default_limit))
        window._geometry.fit((width, height + fixed))

    def _cancel_resize_timer(self) -> None:
        if self._resize_after is not None and self.window is not None:
            self.window.after_cancel(self._resize_after)
            self._resize_after = None

    def _cancel_metered_debounce(self) -> None:
        token = getattr(self, "_metered_debounce_after", None)
        if token is not None and self.window is not None:
            try:
                self.window.after_cancel(token)
            except tk.TclError:
                pass
            self._metered_debounce_after = None

    def _on_canvas_resize(self, event: tk.Event) -> None:
        if not self._laid_out or self.window is None:
            return
        plot_width = self._plot_width()
        if plot_width != self._last_plot_width:
            self._cancel_resize_timer()
            self._resize_after = self.window.after(80, self._resize_charts_in_place)

    def _resize_charts_in_place(self) -> None:
        self._resize_after = None
        from .history_table import resize_history_charts_in_place
        resize_history_charts_in_place(self)

    def _on_range_selected(self, key: str) -> None:
        if self.range_var is not None and self.range_var.get() != key:
            self.range_var.set(key)
        self._on_range_change()

    def _on_range_change(self) -> None:
        self.range_key = self.range_var.get()
        self.chart_end = datetime.now(UTC)
        self._rebuild_document()

    def _activate_shortcut(self, event) -> None:
        if not isinstance(event.widget, (ttk.Button, ttk.Radiobutton, ttk.Combobox, ttk.Treeview, FluentSelect)):
            self.app._quota_action()

    def _select_plan(self, event) -> None:
        self.plan = self.plan_selector.selected_value(self.plan, values=self.plan_choices)
        self.kind = None
        self.render(self.state)

    def _select_kind(self, event) -> None:
        self.kind = self.kind_selector.selected_value(self.kind, values=self.kind_choices)
        self._rebuild_document()

    def _select_metered_account(self, _event=None) -> None:
        idx = self.metered_acct_selector.current()
        if 0 <= idx < len(self.metered_account_choices):
            self.metered_account = self.metered_account_choices[idx]
            self.render_metered_filters()
            self._rebuild_document()

    def _select_metered_metric(self, _event=None) -> None:
        idx = self.metered_metric_selector.current()
        if 0 <= idx < len(METERED_METRIC_KEYS):
            self.metered_metric = METERED_METRIC_KEYS[idx]
            self._rebuild_document()

    def _select_metered_currency(self, _event=None) -> None:
        idx = self.metered_currency_selector.current()
        if 0 <= idx < len(self.metered_currency_choices):
            self.metered_currency = self.metered_currency_choices[idx]
            self._rebuild_document()

    def set_view_mode(self, mode: str) -> None:
        mode = "metered" if mode == "metered" else "plan"
        if self.view_mode == mode:
            return
        self._cancel_metered_debounce()
        self.view_mode = mode
        if self.mode_pill is not None:
            self.mode_pill.set_selected(1 if mode == "metered" else 0)
        if getattr(self.app, "view_mode", None) != mode and hasattr(self.app, "set_view_mode"):
            self.app.set_view_mode(mode)
        self._sync_filters_and_render()

    def render_metered(self, state: MeteredViewState) -> None:
        schedule_metered_render(self, state)

    def _flush_metered_debounce(self) -> None:
        self._metered_debounce_after = None
        if self.window is None or not self._laid_out or self.view_mode != "metered":
            return
        self._sync_filters_and_render()

    def _sync_filters_and_render(self) -> None:
        if not self._laid_out or self.window is None:
            return
        if self._render_is_current():
            return
        if self.view_mode == "metered":
            self._last_metered_rebuild_at = time.monotonic()
            self.chart_end = datetime.now(UTC)
            self.render_metered_filters()
            self._rebuild_document()
        else:
            self.render(self.state)

    def set_multi_state(self, multi_state) -> None:
        self.multi_state = multi_state

    def render_metered_filters(self) -> None:
        if getattr(self, "plan_account_selector", None) is not None:
            self.plan_account_selector.pack_forget()
        render_metered_filters(self)

    def _plot_width(self) -> float:
        if self.window is None or self.doc is None:
            return float(_FALLBACK_PLOT_WIDTH)
        s = dpi_scale(self.window)
        available = self.doc.winfo_width()
        if available <= 1:
            win_w = self.window.winfo_width()
            if win_w <= 1:
                geom = getattr(self.window, "_geometry", None)
                pixel_size = getattr(geom, "pixel_size", None)
                if pixel_size is not None:
                    win_w = pixel_size[0]
            if win_w > 1:
                available = max(1, win_w - round(2 * OUTER_PADDING * s))
            else:
                available = round((_FALLBACK_PLOT_WIDTH + _PANEL_CHROME_X) * s)
        gutter = round(Y_AXIS_WIDTH * s)
        return max(1.0, available - _PANEL_CHROME_X * s - gutter)

    # ---------------------------------------------------------------- render
    def render(self, state: MonitorViewState) -> None:
        state = resolve_history_plan_state(self, state)
        if (state.target_id, state.provider, state.region, state.revision) != (
                self.state.target_id, self.state.provider, self.state.region, self.state.revision):
            self.plan = self.kind = None
            self.table_expanded.clear()
        self.state = state
        app = getattr(self, "app", None)
        if not self._laid_out or self.window is None:
            return
        self.chart_end = datetime.now(UTC)
        if self._render_is_current():
            return
        if getattr(self, "view_mode", "plan") == "metered":
            self.render_metered_filters()
            self._rebuild_document()
            return
        for sel in (
            getattr(self, "metered_acct_selector", None),
            getattr(self, "metered_metric_selector", None),
            getattr(self, "metered_currency_selector", None),
        ):
            if sel is not None:
                sel.pack_forget()
        title_text = f"{state.provider_label} · {HISTORY_WINDOW_TITLE}"
        if getattr(self, "_embedded", False):
            if getattr(app, "_active_view", None) == "history" and hasattr(self.window, "_chrome"):
                self.window._chrome.set_title(title_text)
        else:
            self.window.title(title_text)
        title_icon = provider_brand_icon(state.provider)
        self._title_brand_icon = title_icon
        title_lbl = getattr(self, "title_label", None)
        if title_lbl is not None:
            set_ttk_label_brand_icon(title_lbl, title_icon, max(14, self.px(18)), colors=self.app.colors, bg_key="surface")
        plan = sync_history_plan_filters(self, state)
        if self.context_label is not None:
            self.context_label.configure(text=history_context_line(state, plan))
            ctx_icon = None if title_lbl is not None else title_icon
            set_ttk_label_brand_icon(self.context_label, ctx_icon, max(12, self.px(14)), colors=self.app.colors, bg_key="surface")
        if self.assign_button is not None:
            count = state.unassigned_history
            assign_seam = getattr(self, "_footer_assign_seam", None)
            if count > 0:
                self.assign_button.configure(text=f"为 {count} 条旧记录指定地域…")
                if assign_seam is not None and not assign_seam.winfo_manager():
                    assign_seam.pack(side="left")
                if not self.assign_button.winfo_manager():
                    self.assign_button.pack(side="left", padx=(self.px(8), 0))
            else:
                if self.assign_button.winfo_manager():
                    self.assign_button.pack_forget()
                if assign_seam is not None and assign_seam.winfo_manager():
                    assign_seam.pack_forget()
        if self.refresh_button is not None:
            display = quota_display(state)
            self.refresh_button.configure(
                text=display.action, state="normal" if display.action_enabled else "disabled",
            )
        self._rebuild_document()

    def _assign_legacy_region(self, plan_type: str = "") -> bool:
        from .history_table import assign_legacy_region
        return assign_legacy_region(self, plan_type)

    def _render_signature(self, plot_width: float) -> tuple:
        return build_history_render_signature(
            self, plot_width, local_date=datetime.now(UTC).astimezone().date(),
        )

    def _render_is_current(self) -> bool:
        return getattr(self, "doc", None) is not None and bool(self.doc.winfo_children()) and getattr(
            self, "_last_render_signature", None) is not None and self._render_signature(
            self._plot_width()) == self._last_render_signature

    def _rebuild_document(self, *, focus_disclosure: bool = False) -> None:
        if self.doc is None or self.window is None or not self._laid_out:
            return
        self._cancel_resize_timer()
        if not focus_disclosure and self._render_is_current():
            return
        self._last_render_signature = self._render_signature(self._plot_width())
        freeze_target = self.body if self.window.winfo_viewable() else None
        with freeze_widget_redraw(freeze_target):
            self._rebuild_document_inner(focus_disclosure=focus_disclosure)
            flush_view_layout(self.doc)

    def _rebuild_document_inner(self, *, focus_disclosure: bool = False) -> None:
        self._scroll_fraction = self.body.canvas.yview()[0]
        focus = self.window.focus_get()
        focus_disclosure = focus_disclosure or (self.disclosure is not None and focus == self.disclosure)
        old_table = self.table
        selected = old_table.selection() if old_table is not None else ()
        table_scroll = old_table.yview()[0] if old_table is not None else 0
        self.disclosure = self.table = None
        for child in self.doc.winfo_children():
            child.destroy()
        self.charts = {}
        self.geometries = {}
        self._configure_treeview_style()
        if getattr(self, "view_mode", "plan") == "metered":
            self._rebuild_metered_document(focus_disclosure=focus_disclosure)
        else:
            state = self.state
            if state.error and state.status in ("stale", "error"):
                ttk.Label(self.doc, text=state.error, style="Warning.TLabel",
                          wraplength=self.px(375)).pack(anchor="w", pady=(0, self.px(6)))
            kind = self.kind
            if kind is None:
                self._empty_panel(history_empty_text(state, "no_history"))
                self._restore_scroll()
                return
            unit_label = get_provider(state.provider).unit_label
            plan = self.plan if self.plan in self.plan_choices else self.plan_choices[0]
            plot_width = self._plot_width()
            self._last_plot_width = plot_width
            plot_height = round(PLOT_HEIGHT * dpi_scale(self.window))
            geometry = build_chart(
                state.history, kind, now=self.chart_end, range_key=self.range_key,
                plot_width=plot_width, plot_height=plot_height,
                alert_threshold_percent=state.alert_threshold_percent, plan_type=plan)
            self.geometries[kind] = geometry
            self._kind_panel(kind, geometry, unit_label)
        if self.table is not None and old_table is not None:
            if selected and self.table.exists(selected[0]):
                self.table.selection_set(selected[0])
                self.table.focus(selected[0])
            self.table.yview_moveto(table_scroll)
            if focus == old_table:
                self.table.focus_set()
        if focus_disclosure and self.disclosure is not None:
            self.disclosure.focus_set()
        self._restore_scroll()

    def _empty_panel(self, text: str) -> None:
        app = self.app
        panel = RoundedPanel(
            self.doc, radius=14, fill=app.colors["card"],
            outline=app.colors["border"], background=app.colors["surface"],
            padding=(12, 10),
        )
        panel.pack(fill="x", pady=(0, self.px(SECTION_GAP)))
        ttk.Label(
            panel.content, text=text, style="CardMuted.TLabel",
            wraplength=round(380 * dpi_scale(self.window)), justify="left",
        ).pack(anchor="w")

    def _rebuild_metered_document(self, *, focus_disclosure: bool = False) -> None:
        rebuild_metered_document(self, focus_disclosure=focus_disclosure)

    def _build_metered_table(self, parent: tk.Misc, geom) -> None:
        build_metered_table(self, parent, geom)

    def _kind_panel(self, kind: str, geometry: ChartGeometry, unit_label: str) -> None:
        from .history_table import build_kind_panel
        build_kind_panel(self, kind, geometry, unit_label)

    def _toggle_table(self, kind: str) -> None:
        if kind in self.table_expanded:
            self.table_expanded.discard(kind)
        else:
            self.table_expanded.add(kind)
        self._rebuild_document(focus_disclosure=True)

    def _build_table(self, parent: tk.Misc, geometry, unit_label: str) -> None:
        from .history_table import build_plan_table
        build_plan_table(self, parent, geometry, unit_label)

    def _on_body_theme(self, colors) -> None:
        if self.body is not None:
            ScrollableBody.set_theme(self.body, colors)
        self.set_theme(colors)

    def set_theme(self, colors) -> None:
        for seam_attr in ("_header_seam", "_footer_seam", "_footer_assign_seam"):
            seam = getattr(self, seam_attr, None)
            if seam is not None and seam.winfo_exists():
                seam.set_theme(colors)
        self._configure_treeview_style()
        title_lbl = getattr(self, "title_label", None)
        icon_id = getattr(self, "_title_brand_icon", None)
        if title_lbl is not None and title_lbl.winfo_exists():
            set_ttk_label_brand_icon(title_lbl, icon_id, max(14, self.px(18)), colors=colors, bg_key="surface")
        if self.context_label is not None and self.context_label.winfo_exists():
            ctx_icon = None if title_lbl is not None else icon_id
            set_ttk_label_brand_icon(self.context_label, ctx_icon, max(12, self.px(14)), colors=colors, bg_key="surface")

    def _configure_treeview_style(self) -> None:
        from .history_table import configure_treeview_style
        configure_treeview_style(self)

    def _restore_scroll(self) -> None:
        if self.window is None:
            return
        if self._scroll_after is not None:
            self.window.after_cancel(self._scroll_after)
        fraction = self._scroll_fraction

        def apply() -> None:
            self._scroll_after = None
            if self.body is not None and fraction:
                self.body.canvas.yview_moveto(fraction)

        self._scroll_after = self.window.after_idle(apply)
