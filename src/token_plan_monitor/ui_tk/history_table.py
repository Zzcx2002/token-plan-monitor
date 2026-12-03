"""Legacy region assignment and Treeview disclosure table builders for HistoryWindow."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from ..core.appearance import OUTER_PADDING
from ..core.history_chart import ChartGeometry
from ..core.models import PROVIDER_REGIONS, QueryError
from ..core.presentation import (
    HISTORY_TABLE_HEADERS,
    format_number,
    history_absolute_header,
    history_table_time,
    remaining_percent,
)
from .win32_display import dpi_scale


def assign_legacy_region(win: Any, plan_type: str) -> bool:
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


def configure_treeview_style(win: Any) -> None:
    colors = win.app.colors
    style = ttk.Style(win.window)
    style.configure(
        "History.Treeview",
        background=colors["card"], fieldbackground=colors["card"],
        foreground=colors["text"], bordercolor=colors["border"],
        rowheight=max(20, round(20 * dpi_scale(win.window))),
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


def build_plan_table(
    win: Any,
    parent: tk.Misc,
    geometry: ChartGeometry,
    unit_label: str,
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
    win.table = table
    for key in columns:
        table.heading(key, text=titles[key])
        table.column(key, width=win.app.px(98 if key == "time" else 72), anchor="w")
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
