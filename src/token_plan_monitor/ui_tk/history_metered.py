"""Metered history filter bar, chart sections, and table builder for HistoryWindow."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from ..core.appearance import SECTION_GAP
from ..core.presentation import HISTORY_TABLE_COLLAPSE, HISTORY_TABLE_TITLE
from ..metered.chart import (
    METERED_METRIC_KEYS,
    METERED_METRIC_LABELS,
    MeteredChartGeometry,
    build_metered_chart,
)
from .metered_views import MeteredChartCanvas
from .tk_scrollbar import FluentScrollbar
from .tk_widgets import RoundedPanel


def render_metered_filters(win: Any) -> None:
    if win.window is None:
        return
    win.plan_selector.pack_forget()
    win.kind_selector.pack_forget()
    accts = list(win.metered_state.accounts)
    win.metered_account_choices = [None, *(a.config.account_id for a in accts)]
    labels = ["全部按量账户", *(a.config.label for a in accts)]
    win.metered_acct_selector.configure(values=labels)
    if win.metered_account not in win.metered_account_choices:
        win.metered_account = None
    win.metered_acct_selector.current(win.metered_account_choices.index(win.metered_account))
    px = getattr(win, "px", win.app.px)
    win.metered_acct_selector.pack(side="left", padx=(0, px(8)))
    win.metered_metric_selector.current(METERED_METRIC_KEYS.index(win.metered_metric))
    win.metered_metric_selector.pack(side="left")
    win.filters.pack(anchor="w", pady=(px(6), 0))
    if win.context_label is not None:
        win.context_label.configure(text=f"按量计费 · {len(accts)} 个账户")
    if win.assign_button is not None and win.assign_button.winfo_manager():
        win.assign_button.pack_forget()


def build_metered_table(win: Any, parent: tk.Misc, geom: MeteredChartGeometry) -> None:
    px = getattr(win, "px", win.app.px)
    columns = ("bucket", "source", "cost", "tokens", "cache")
    headings = (
        ("bucket", "时间", 74),
        ("source", "口径", 72),
        ("cost", "花费", 84),
        ("tokens", "Tokens", 84),
        ("cache", "缓存命中", 80),
    )
    holder = ttk.Frame(parent, style="Card.TFrame")
    holder.pack(fill="x", pady=(px(8), 0))
    tree = ttk.Treeview(
        holder,
        columns=columns,
        show="headings",
        style="History.Treeview",
        height=min(8, max(2, len(geom.rows))),
    )
    for key, label, width in headings:
        anchor = "w" if key in ("bucket", "source") else "e"
        tree.heading(key, text=label, anchor=anchor)
        tree.column(key, width=px(width), anchor=anchor)
    for row in geom.rows:
        tree.insert(
            "",
            "end",
            values=(row.bucket_label, row.source_label, row.cost_text, row.tokens_text, row.cache_text),
        )
    scrollbar = FluentScrollbar(
        holder,
        win.app.colors,
        command=tree.yview,
        bg_key="card",
        overlay=False,
        auto_hide=True,
    )
    scrollbar._scroll_target = tree
    tree._fluent_scrollbar = scrollbar
    tree.configure(yscrollcommand=scrollbar.set)
    tree.pack(side="left", fill="x", expand=True)
    win.table = tree


def rebuild_metered_document(win: Any, *, focus_disclosure: bool = False) -> None:
    app = win.app
    sel_acct = win.metered_account
    metric = win.metered_metric
    acct_obj = next(
        (a for a in win.metered_state.accounts if a.config.account_id == sel_acct),
        None,
    )
    currency = acct_obj.config.currency if acct_obj is not None else (
        win.metered_state.accounts[0].config.currency if win.metered_state.accounts else "CNY"
    )
    daily_budget = acct_obj.config.daily_budget if acct_obj is not None else None
    plot_width = win._plot_width()
    win._last_plot_width = plot_width
    geom = build_metered_chart(
        win.metered_state.daily_buckets,
        win.metered_state.events,
        win.range_key,
        metric,
        plot_width,
        account_id=sel_acct,
        daily_budget=daily_budget,
        currency=currency,
        now=win.chart_end,
    )
    table_key = f"metered-{metric}"
    win.geometries[table_key] = geom
    if geom.empty_reason:
        win._empty_panel(geom.empty_reason)
        return

    px = getattr(win, "px", app.px)
    panel = RoundedPanel(
        win.doc,
        radius=14,
        fill=app.colors["card"],
        outline=app.colors["border"],
        background=app.colors["surface"],
        padding=(12, 10),
    )
    panel.pack(fill="x", pady=(0, px(SECTION_GAP)))
    frame = panel.content
    top = ttk.Frame(frame, style="Card.TFrame")
    top.pack(fill="x")
    ttk.Label(
        top,
        text=f"按量 · {METERED_METRIC_LABELS.get(metric, metric)}（{currency}）",
        style="Section.TLabel",
    ).pack(side="left")
    expanded = table_key in win.table_expanded
    if geom.rows:
        win.disclosure = ttk.Button(
            top,
            text=HISTORY_TABLE_COLLAPSE if expanded else HISTORY_TABLE_TITLE,
            style="CardSecondary.TButton",
            command=lambda k=table_key: win._toggle_table(k),
        )
        win.disclosure.pack(side="right")
    subtitle = (
        "实心柱为官方账单，虚线框为实时估算"
        if metric == "cost"
        else "蓝=输入 · 绿=缓存命中 · 琥珀=输出 · 紫=推理"
        if metric == "tokens"
        else "提示词缓存命中占比"
    )
    ttk.Label(frame, text=subtitle, style="CardMuted.TLabel").pack(anchor="w", pady=(px(2), px(8)))
    chart = MeteredChartCanvas(frame, app.colors, app.font_family)
    chart.set_chart(geom)
    chart.pack(fill="x")
    win.charts[table_key] = chart
    if expanded and geom.rows:
        win._build_metered_table(frame, geom)
    if focus_disclosure and win.disclosure is not None:
        win.disclosure.focus_set()
