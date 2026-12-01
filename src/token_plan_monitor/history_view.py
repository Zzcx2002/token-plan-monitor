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

import tkinter as tk
from datetime import UTC, datetime
from tkinter import messagebox, ttk

from .appearance import OUTER_PADDING, SECTION_GAP
from .history_chart import (
    PLOT_HEIGHT,
    RANGE_KEYS,
    Y_AXIS_WIDTH,
    build_chart,
)
from .history_chart_view import HistoryChart, flatten
from .models import PROVIDER_REGIONS, MonitorViewState, QueryError
from .presentation import (
    HISTORY_RANGE_LABELS,
    HISTORY_TABLE_COLLAPSE,
    HISTORY_TABLE_HEADERS,
    HISTORY_TABLE_TITLE,
    HISTORY_WINDOW_TITLE,
    PLAN_LABELS,
    WINDOW_LABELS,
    format_number,
    history_absolute_header,
    history_chart_title,
    history_context_line,
    history_coverage,
    history_empty_text,
    history_plans,
    history_table_time,
    history_windows,
    quota_display,
    remaining_percent,
)
from .providers import get_provider
from .ui_graphics import (
    RoundedPanel,
    ScrollableBody,
    dpi_scale,
    install_window_effects,
    window_work_area,
)
from .window_chrome import WindowChrome
from .window_geometry import WindowGeometry

#: RoundedPanel(radius=14, padding=(12, 10)) reserves inset 14 + ipadx 12 on
#: each side, so a panel eats 52 scaled px of the document's width.
_PANEL_CHROME_X = 2 * (14 + 12)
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
        self.body: ScrollableBody | None = None
        self.doc: ttk.Frame | None = None
        self.header: ttk.Frame | None = None
        self.footer: ttk.Frame | None = None
        self.context_label: ttk.Label | None = None
        self.refresh_button: ttk.Button | None = None
        self.assign_button: ttk.Button | None = None
        self.range_var: tk.StringVar | None = None
        self.range_buttons: dict[str, ttk.Radiobutton] = {}
        self.state: MonitorViewState = MonitorViewState()
        self.range_key = RANGE_KEYS[0]
        self.plan: str | None = None
        self.kind: str | None = None
        self.plan_choices: tuple[str, ...] = ()
        self.kind_choices: tuple[str, ...] = ()
        self.chart_end = datetime.now(UTC)
        self.disclosure: ttk.Button | None = None
        self.table: ttk.Treeview | None = None
        self.table_expanded: set[str] = set()
        self.charts: dict[str, HistoryChart] = {}
        self.geometries: dict[str, ChartGeometry] = {}
        self._laid_out = False
        self._last_plot_width = 0.0
        self._resize_after: str | None = None
        self._scroll_after: str | None = None
        self._scroll_fraction = 0.0

    # ------------------------------------------------------------ lifecycle
    def open(self, state: MonitorViewState) -> tk.Toplevel:
        app = self.app
        self.state = state
        window = tk.Toplevel(app.root)
        window.configure(background=app.colors["surface"])
        window.resizable(True, True)
        window.title(HISTORY_WINDOW_TITLE)
        app._apply_icon(window)
        install_window_effects(window, app.colors["surface"])
        self.window = window
        window._geometry = WindowGeometry(window, app.storage, "history", (480, 420))
        window._chrome = WindowChrome(
            window, HISTORY_WINDOW_TITLE, app.colors, app.font_family, self.close
        )
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", lambda event: self.close())
        window.bind("<Return>", self._activate_shortcut)

        self.header = ttk.Frame(window, style="Card.TFrame")
        self.header.pack(
            fill="x", padx=app.px(OUTER_PADDING), pady=(app.px(12), 0),
        )
        ttk.Label(
            self.header, text=HISTORY_WINDOW_TITLE, style="Title.TLabel",
        ).pack(anchor="w")
        self.context_label = ttk.Label(self.header, style="Muted.TLabel")
        self.context_label.pack(anchor="w", pady=(4, 8))
        range_row = ttk.Frame(self.header, style="Card.TFrame")
        range_row.pack(anchor="w")
        self.range_var = tk.StringVar(window, self.range_key)
        for key in RANGE_KEYS:
            button = ttk.Radiobutton(
                range_row, text=HISTORY_RANGE_LABELS[key], value=key,
                variable=self.range_var, style="Theme.TRadiobutton",
                command=self._on_range_change,
            )
            button.pack(side="left", padx=2)
            self.range_buttons[key] = button

        self.filters = ttk.Frame(self.header, style="Card.TFrame")
        self.plan_selector = ttk.Combobox(self.filters, state="readonly", width=14)
        self.plan_selector.bind("<<ComboboxSelected>>", self._select_plan)
        self.kind_selector = ttk.Combobox(self.filters, state="readonly", width=9)
        self.kind_selector.bind("<<ComboboxSelected>>", self._select_kind)
        for index, key in enumerate(RANGE_KEYS):
            for arrow, step in (("Left", -1), ("Right", 1)):
                target = RANGE_KEYS[max(0, min(len(RANGE_KEYS) - 1, index + step))]
                self.range_buttons[key].bind(f"<{arrow}>", lambda event, value=target: self._focus_range(value))

        self.body = ScrollableBody(window, app.colors)
        self.body.pack(fill="both", expand=True)
        self.doc = ttk.Frame(self.body.content, style="Card.TFrame")
        self.doc.pack(fill="x")
        self.body.canvas.bind("<Configure>", self._on_canvas_resize, add=True)

        self.footer = ttk.Frame(
            window,
            padding=(app.px(OUTER_PADDING), 0, app.px(OUTER_PADDING), app.px(12)),
        )
        self.footer.pack(fill="x")
        self.assign_button = ttk.Button(
            self.footer, text="", style="Secondary.TButton",
            command=self._assign_legacy_region,
        )
        self.refresh_button = ttk.Button(
            self.footer, text="立即刷新", style="Primary.TButton",
            command=app._quota_action,
        )
        self.refresh_button.pack(side="right")
        ttk.Button(
            self.footer, text="关闭", style="Secondary.TButton",
            command=self.close,
        ).pack(side="right", padx=(0, 8))
        window.after_idle(self._first_layout)
        return window

    def _first_layout(self) -> None:
        if self._laid_out or self.window is None:
            return
        self._laid_out = True
        self._fit()
        self.render(self.state)
        # A tray dispatch opens from behind other windows; raise explicitly
        # like the popup does instead of relying on implicit Toplevel focus.
        self.window.deiconify()
        self.window.lift()
        self.window.focus_force()

    def focus(self) -> None:
        if self.window is not None and self.window.winfo_exists():
            self.window.deiconify()
            self.window.lift()
            self.window.focus_force()

    def close(self) -> None:
        app = self.app
        window = self.window
        if window is not None and window.winfo_exists():
            if self._resize_after is not None:
                window.after_cancel(self._resize_after)
            if self._scroll_after is not None:
                window.after_cancel(self._scroll_after)
            window._geometry.flush()
            window.destroy()
        self.window = None
        self.body = None
        self.doc = None
        self.assign_button = None
        self.charts = {}
        self.geometries = {}
        app.history = None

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

    def _on_canvas_resize(self, event: tk.Event) -> None:
        if not self._laid_out or self.window is None:
            return
        plot_width = self._plot_width()
        if plot_width != self._last_plot_width:
            if self._resize_after is not None:
                self.window.after_cancel(self._resize_after)
            self._resize_after = self.window.after(80, self._rebuild_document)

    def _on_range_change(self) -> None:
        self.range_key = self.range_var.get()
        self.chart_end = datetime.now(UTC)
        self._rebuild_document()

    def _focus_range(self, value: str) -> str:
        self.range_buttons[value].focus_set()
        self.range_var.set(value)
        self._on_range_change()
        return "break"

    def _activate_shortcut(self, event) -> None:
        if not isinstance(event.widget, (ttk.Button, ttk.Radiobutton, ttk.Combobox, ttk.Treeview)):
            self.app._quota_action()

    def _select_plan(self, event) -> None:
        self.plan = self.plan_choices[self.plan_selector.current()]
        self.kind = None
        self.render(self.state)

    def _select_kind(self, event) -> None:
        self.kind = self.kind_choices[self.kind_selector.current()]
        self._rebuild_document()

    def _plot_width(self) -> float:
        if self.window is None or self.doc is None:
            return float(_FALLBACK_PLOT_WIDTH)
        s = dpi_scale(self.window)
        available = self.doc.winfo_width()
        if available <= 1:
            available = round((_FALLBACK_PLOT_WIDTH + _PANEL_CHROME_X) * s)
        gutter = round(Y_AXIS_WIDTH * s)
        return max(1.0, available - _PANEL_CHROME_X * s - gutter)

    # ---------------------------------------------------------------- render
    def render(self, state: MonitorViewState) -> None:
        if (state.provider, state.region, state.revision) != (
                self.state.provider, self.state.region, self.state.revision):
            self.plan = self.kind = None
            self.table_expanded.clear()
        self.state = state
        if not self._laid_out or self.window is None:
            return
        self.window.title(f"{state.provider_label} · {HISTORY_WINDOW_TITLE}")
        self.chart_end = datetime.now(UTC)
        self.plan_choices = history_plans(state)
        plan = self.plan if self.plan in self.plan_choices else self.plan_choices[0] if self.plan_choices else None
        self.kind_choices = history_windows(state, plan)
        if self.kind not in self.kind_choices:
            self.kind = self.kind_choices[0] if self.kind_choices else None
        for selector, choices, selected, labels in (
                (self.plan_selector, self.plan_choices, plan, PLAN_LABELS),
                (self.kind_selector, self.kind_choices, self.kind, WINDOW_LABELS)):
            selector.configure(values=[labels.get(item, item) for item in choices])
            if selected:
                selector.current(choices.index(selected))
            if len(choices) > 1:
                selector.pack(side="left", padx=(0, 8))
            else:
                selector.pack_forget()
        if len(self.plan_choices) > 1 or len(self.kind_choices) > 1:
            self.filters.pack(anchor="w", pady=(6, 0))
        else:
            self.filters.pack_forget()
        if self.context_label is not None:
            self.context_label.configure(text=history_context_line(state, plan))
        if self.assign_button is not None:
            count = state.unassigned_history
            if count > 0:
                self.assign_button.configure(text=f"为 {count} 条旧记录指定地域…")
                if not self.assign_button.winfo_manager():
                    self.assign_button.pack(side="left")
            elif self.assign_button.winfo_manager():
                self.assign_button.pack_forget()
        if self.refresh_button is not None:
            display = quota_display(state)
            self.refresh_button.configure(
                text=display.action, state="normal" if display.action_enabled else "disabled",
            )
        self._rebuild_document()

    def _assign_legacy_region(self) -> None:
        state = self.state
        if state.unassigned_history <= 0 or self.window is None or not self.window.winfo_exists():
            return
        app = self.app
        dialog = tk.Toplevel(self.window)
        dialog.title("旧历史属于哪个地域？")
        dialog.configure(background=app.colors["surface"])
        dialog.resizable(False, False)
        dialog.transient(self.window)
        dialog.grab_set()
        app._apply_icon(dialog)
        body = ttk.Frame(dialog, padding=app.px(OUTER_PADDING))
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=f"{state.provider_label}当前账号的 {state.unassigned_history} 条旧记录将一起归入所选地域。",
            wraplength=app.px(320),
            justify="left",
        ).pack(anchor="w", pady=(0, app.px(10)))
        choices = PROVIDER_REGIONS.get(state.provider)
        if choices:
            region_var = tk.StringVar(dialog, state.region if state.region in choices else choices[0])
            field: ttk.Combobox | ttk.Entry = ttk.Combobox(
                body, textvariable=region_var, state="readonly", values=list(choices), width=28,
            )
            field.pack(fill="x", pady=(0, app.px(12)))
        else:
            field = ttk.Entry(body, width=30)
            field.insert(0, state.region)
            field.pack(fill="x", pady=(0, app.px(12)))
        actions = ttk.Frame(body)
        actions.pack(fill="x")

        def close_dialog(_event=None) -> None:
            if dialog.winfo_exists():
                dialog.destroy()

        def confirm() -> None:
            region = field.get().strip()
            try:
                app.monitor.assign_legacy_history(region, state.revision)
            except QueryError as exc:
                messagebox.showerror("无法归入旧历史", exc.message, parent=dialog)
                return
            close_dialog()

        ttk.Button(actions, text="确认归入", style="Primary.TButton", command=confirm).pack(side="right")
        ttk.Button(actions, text="取消", style="Secondary.TButton", command=close_dialog).pack(
            side="right", padx=(0, app.px(8))
        )
        dialog.bind("<Escape>", close_dialog)
        dialog.protocol("WM_DELETE_WINDOW", close_dialog)
        field.focus_set()

    def _rebuild_document(self, *, focus_disclosure: bool = False) -> None:
        if self.doc is None or self.window is None or not self._laid_out:
            return
        self._resize_after = None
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
        state = self.state
        if state.error and state.status in ("stale", "error"):
            ttk.Label(self.doc, text=state.error, style="Warning.TLabel",
                      wraplength=self.app.px(375)).pack(anchor="w", pady=(0, self.app.px(6)))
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
        panel.pack(fill="x", pady=(0, SECTION_GAP))
        ttk.Label(
            panel.content, text=text, style="CardMuted.TLabel",
            wraplength=round(380 * dpi_scale(self.window)), justify="left",
        ).pack(anchor="w")

    def _kind_panel(
        self, kind: str, geometry: ChartGeometry, unit_label: str
    ) -> None:
        app = self.app
        panel = RoundedPanel(
            self.doc, radius=14, fill=app.colors["card"],
            outline=app.colors["border"], background=app.colors["surface"],
            padding=(12, 10),
        )
        panel.pack(fill="x", pady=(0, SECTION_GAP))
        content = panel.content
        ttk.Label(
            content, text=history_chart_title(kind), style="Section.TLabel",
        ).pack(anchor="w", pady=(0, 4))
        note = history_coverage(geometry) if self.state.history else history_empty_text(self.state, "no_history")
        ttk.Label(content, text=note, style="CardMuted.TLabel").pack(anchor="w", pady=(0, 8))
        if geometry.empty_reason == "no_history":
            return
        chart = HistoryChart(content, app.colors, app.font_family)
        chart.pack(anchor="w", fill="x")
        chart.set_chart(geometry, unit_label)
        self.charts[kind] = chart
        if geometry.empty_reason == "thin":
            ttk.Label(
                content, text=history_empty_text(self.state, "thin"),
                style="CardMuted.TLabel",
            ).pack(anchor="w", pady=(6, 0))
        expanded = kind in self.table_expanded
        self.disclosure = ttk.Button(
            content,
            text=HISTORY_TABLE_COLLAPSE if expanded else HISTORY_TABLE_TITLE,
            style="Secondary.TButton",
            command=lambda chosen=kind: self._toggle_table(chosen),
        )
        self.disclosure.pack(anchor="w", pady=(8, 0))
        if expanded:
            self._build_table(content, geometry, unit_label)

    def _toggle_table(self, kind: str) -> None:
        if kind in self.table_expanded:
            self.table_expanded.discard(kind)
        else:
            self.table_expanded.add(kind)
        self._rebuild_document(focus_disclosure=True)

    def _build_table(
        self, parent: tk.Misc, geometry: ChartGeometry, unit_label: str
    ) -> None:
        columns = ["time", "remaining", "percent"]
        titles = dict(HISTORY_TABLE_HEADERS)
        if geometry.has_absolute:
            columns.append("absolute")
            titles["absolute"] = history_absolute_header(unit_label)
        holder = ttk.Frame(parent, style="Card.TFrame")
        holder.pack(anchor="w", fill="x", pady=(8, 0))
        table = ttk.Treeview(
            holder, columns=columns, show="headings",
            height=min(8, len(geometry.samples)),
            style="History.Treeview", takefocus=True,
        )
        self.table = table
        for key in columns:
            table.heading(key, text=titles[key])
            table.column(key, width=self.app.px(98 if key == "time" else 72), anchor="w")
        seen = {}
        for row in reversed(geometry.samples):
            stamp = row.queried_at.isoformat()
            count = seen.get(stamp, 0)
            seen[stamp] = count + 1
            values = [
                history_table_time(row.queried_at),
                f"{remaining_percent(row.used_percent):.1f}%",
                f"{row.used_percent:.1f}%",
            ]
            if "absolute" in columns:
                if row.quota is None or row.used is None:
                    values.append("—")
                else:
                    values.append(
                        f"{format_number(row.used)} / {format_number(row.quota)}"
                    )
            table.insert("", "end", iid=f"{geometry.kind}:{stamp}:{count}", values=values)
        scrollbar = ttk.Scrollbar(holder, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        table.pack(side="left", fill="x", expand=True)
        if len(geometry.samples) > 8:
            scrollbar.pack(side="right", fill="y")

    def _configure_treeview_style(self) -> None:
        colors = self.app.colors
        style = ttk.Style(self.window)
        style.configure(
            "History.Treeview",
            background=colors["card"], fieldbackground=colors["card"],
            foreground=colors["text"], bordercolor=colors["border"],
            rowheight=max(20, round(20 * dpi_scale(self.window))),
        )
        style.configure(
            "History.Treeview.Heading",
            background=colors["hover"], foreground=colors["text"],
            fieldbackground=colors["hover"],
        )
        style.map(
            "History.Treeview",
            background=[("selected", colors["info_surface"])],
            foreground=[("selected", colors["text"])],
        )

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
