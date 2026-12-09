"""Legacy region assignment and Treeview disclosure table builders for HistoryWindow."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from ..core.appearance import OUTER_PADDING, SECTION_GAP
from ..core.history_chart import ChartGeometry, HistoryKpiSummary, history_kpi_summary
from ..core.models import PROVIDER_REGIONS, QueryError
from ..core.presentation import (
    HISTORY_TABLE_COLLAPSE,
    HISTORY_TABLE_HEADERS,
    HISTORY_TABLE_TITLE,
    format_number,
    history_absolute_header,
    history_chart_title,
    history_coverage,
    history_empty_text,
    history_table_time,
    remaining_percent,
    window_labels_for_state,
)
from .history_chart_view import HistoryChart
from .tk_scrollbar import FluentScrollbar
from .tk_select import FluentSelect
from .tk_widgets import RoundedPanel
from .win32_display import dpi_scale
from .win32_effects import apply_window_effects


def assign_legacy_region(win: Any, plan_type: str = "") -> bool:
    state = win.state
    if state.unassigned_history <= 0 or win.window is None or not win.window.winfo_exists():
        return
    app = win.app
    dialog = tk.Toplevel(win.window)
    dialog.title("旧历史属于哪个地域？")
    dialog.configure(background=app.colors["surface"])
    dialog.resizable(False, False)
    dialog.transient(win.window)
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
        field: FluentSelect | ttk.Entry = FluentSelect(
            body, win.app.colors, win.app.font_family,
            textvariable=region_var, state="readonly", values=list(choices), width=28, bg_key="surface",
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
            try:
                app.monitor.assign_legacy_history(region, state.revision, target_id=state.target_id)
            except TypeError:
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
    dialog.update_idletasks()
    apply_window_effects(dialog, app.colors["surface"], glass=False)
    field.focus_set()


def configure_treeview_style(win: Any) -> None:
    app = win.app
    colors = app.colors
    scale = dpi_scale(win.window)
    numeric_font = getattr(app, "numeric_font", getattr(app, "latin_font", app.font_family))
    style = ttk.Style(win.window)
    style.configure(
        "History.Treeview",
        background=colors["card"],
        fieldbackground=colors["card"],
        foreground=colors["text"],
        bordercolor=colors["border"],
        font=(numeric_font, 9),
        rowheight=max(28, round(28 * scale)),
    )
    style.configure(
        "History.Treeview.Heading",
        background=colors["hover"],
        foreground=colors["text"],
        fieldbackground=colors["hover"],
        font=(app.font_family, 9, "bold"),
        padding=(round(8 * scale), round(6 * scale)),
        relief="flat",
    )
    style.map(
        "History.Treeview",
        background=[("selected", colors["info_surface"])],
        foreground=[("selected", colors["text"])],
    )


def build_plan_table(
    win: Any,
    parent: tk.Misc,
    geometry: ChartGeometry,
    unit_label: str,
) -> None:
    scale = dpi_scale(parent)
    columns = ["time", "remaining", "percent"]
    titles = dict(HISTORY_TABLE_HEADERS)
    if geometry.has_absolute:
        columns.append("absolute")
        titles["absolute"] = history_absolute_header(unit_label)
    holder = ttk.Frame(parent, style="Card.TFrame")
    holder.pack(anchor="w", fill="x", pady=(win.app.px(8), 0))
    table = ttk.Treeview(
        holder,
        columns=columns,
        show="headings",
        height=min(8, len(geometry.samples)),
        style="History.Treeview",
        takefocus=True,
    )
    win.table = table
    for key in columns:
        anchor = "w" if key == "time" else "e"
        table.heading(key, text=titles[key], anchor=anchor)
        if key == "absolute":
            table.column(
                key,
                width=win.app.px(128),
                minwidth=round(116 * scale),
                anchor=anchor,
                stretch=True,
            )
        else:
            table.column(
                key,
                width=win.app.px(98 if key == "time" else 72),
                anchor=anchor,
                stretch=key == "time" and not geometry.has_absolute,
            )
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
    scrollbar = FluentScrollbar(
        holder,
        win.app.colors,
        command=table.yview,
        bg_key="card",
        overlay=False,
        auto_hide=True,
    )
    scrollbar._scroll_target = table
    table._fluent_scrollbar = scrollbar
    table.configure(yscrollcommand=scrollbar.set)
    table.pack(side="left", fill="x", expand=True)


def build_history_kpi_row(
    parent: tk.Misc,
    summary: HistoryKpiSummary,
    colors: dict[str, str] | Any,
    px: Any,
) -> None:
    """Render the 3-card KPI summary row (remaining %, peak used %, reset count)."""
    row = ttk.Frame(parent, style="Card.TFrame")
    row.pack(fill="x", pady=(0, px(8)))
    cards = (
        ("当前余量", f"{summary.remaining_percent:.1f}%", "MetricKPI.TLabel"),
        ("峰值已用", f"{summary.peak_used_percent:.1f}%", "MetricKPIWarning.TLabel" if summary.peak_is_warning else "MetricKPI.TLabel"),
        ("重置次数", f"{summary.reset_count} 次", "MetricKPI.TLabel"),
    )
    slot_bg = colors.get("hud_slot", colors["surface"])
    for idx, (title, value, style_name) in enumerate(cards):
        row.columnconfigure(idx, weight=1, uniform="history_kpi")
        panel = RoundedPanel(
            row, radius=10, fill=slot_bg, background=colors["card"],
            padding=(8, 6), fill_key="hud_slot", bg_key="card", shadow=False,
        )
        panel.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else px(6), 0))
        ttk.Label(panel.content, text=title, style="CardCaption.TLabel", background=slot_bg).pack(anchor="w")
        ttk.Label(panel.content, text=value, style=style_name, background=slot_bg).pack(anchor="w", pady=(px(1), 0))


def build_kind_panel(
    win: Any,
    kind: str,
    geometry: ChartGeometry,
    unit_label: str,
) -> None:
    """Render one plan-window history card with KPI summary, chart, and disclosure table."""
    app = win.app
    panel = RoundedPanel(
        win.doc, radius=14, fill=app.colors["card"],
        outline=app.colors["border"], background=app.colors["surface"],
        padding=(12, 10),
    )
    panel.pack(fill="x", pady=(0, win.px(SECTION_GAP)))
    content = panel.content
    custom_label = window_labels_for_state(win.state).get(kind)
    ttk.Label(
        content, text=history_chart_title(kind, label=custom_label), style="Section.TLabel",
    ).pack(anchor="w", pady=(0, win.px(4)))
    note = history_coverage(geometry) if win.state.history else history_empty_text(win.state, "no_history")
    ttk.Label(content, text=note, style="CardMuted.TLabel").pack(anchor="w", pady=(0, win.px(8)))
    if geometry.empty_reason == "no_history":
        return
    summary = history_kpi_summary(geometry)
    if summary is not None:
        build_history_kpi_row(content, summary, app.colors, win.px)
    chart = HistoryChart(content, app.colors, app.font_family)
    chart.pack(anchor="w", fill="x")
    chart.set_chart(geometry, unit_label)
    win.charts[kind] = chart
    if geometry.empty_reason == "thin":
        ttk.Label(
            content, text=history_empty_text(win.state, "thin"),
            style="CardMuted.TLabel",
        ).pack(anchor="w", pady=(win.px(6), 0))
    expanded = kind in win.table_expanded
    win.disclosure = ttk.Button(
        content,
        text=HISTORY_TABLE_COLLAPSE if expanded else HISTORY_TABLE_TITLE,
        style="CardSecondary.TButton",
        command=lambda chosen=kind: win._toggle_table(chosen),
    )
    win.disclosure.pack(anchor="w", pady=(win.px(8), 0))
    if expanded:
        win._build_table(content, geometry, unit_label)
