"""Metered history filter bar, chart sections, and table builder for HistoryWindow."""
from __future__ import annotations

import time
import tkinter as tk
from datetime import UTC, datetime
from tkinter import ttk
from typing import Any

from ..core.appearance import SECTION_GAP
from ..core.brand_icons import metered_account_brand_icon
from ..core.plan_presentation import disambiguate_titles
from ..core.presentation import HISTORY_TABLE_COLLAPSE, HISTORY_TABLE_TITLE, HISTORY_WINDOW_TITLE
from ..metered.chart import (
    METERED_METRIC_KEYS,
    METERED_METRIC_LABELS,
    MeteredChartGeometry,
    build_metered_chart,
)
from ..metered.presentation import metered_history_columns, metered_history_subtitle
from .brand_icons import set_ttk_label_brand_icon
from .history_export import update_export_buttons
from .history_tree import _parse_sort_key, install_treeview_interactions
from .metered_views import MeteredChartCanvas
from .tk_scrollbar import FluentScrollbar
from .tk_widgets import RoundedPanel


def render_metered_filters(win: Any) -> None:
    if win.window is None:
        return
    win.plan_selector.pack_forget()
    win.kind_selector.pack_forget()
    # History reads the enabled-only published buckets/events (A5), so a
    # disabled account would render an empty chart/export; keep it out of the
    # selector. Its per-account data is retained and reappears when re-enabled.
    accts = [a for a in win.metered_state.accounts if a.config.enabled]
    win.metered_account_choices = [None, *(a.config.account_id for a in accts)]
    acct_titles = disambiguate_titles(
        [a.config.label for a in accts],
        [a.config.account_id for a in accts],
    )
    labels = ["全部按量账户", *acct_titles]
    icons = [None, *(metered_account_brand_icon(a.config.provider, a.config.account_id) for a in accts)]
    win.metered_acct_selector.configure(values=labels, icons=icons)
    if win.metered_account not in win.metered_account_choices:
        win.metered_account = None
    win.metered_acct_selector.current(win.metered_account_choices.index(win.metered_account))
    px = getattr(win, "px", win.app.px)
    win.metered_acct_selector.pack(side="left", padx=(0, px(8)))
    win.metered_metric_selector.current(METERED_METRIC_KEYS.index(win.metered_metric))
    win.metered_metric_selector.pack(side="left", padx=(0, px(8)))
    currencies = list(dict.fromkeys(a.config.currency for a in accts if a.config.currency))
    win.metered_currency_choices = currencies
    cur_sel = getattr(win, "metered_currency_selector", None)
    if cur_sel is not None:
        if win.metered_account is None and len(currencies) > 1:
            if getattr(win, "metered_currency", None) not in currencies:
                win.metered_currency = currencies[0]
            cur_sel.configure(values=currencies)
            cur_sel.current(currencies.index(win.metered_currency))
            cur_sel.pack(side="left")
        else:
            cur_sel.pack_forget()
    win.filters.pack(anchor="w", pady=(px(6), 0))
    title_text = f"按量监控 · {HISTORY_WINDOW_TITLE}"
    if getattr(win, "_embedded", False):
        if getattr(win.app, "_active_view", None) == "history" and hasattr(win.window, "_chrome"):
            win.window._chrome.set_title(title_text)
    else:
        win.window.title(title_text)
    if getattr(win, "refresh_button", None) is not None:
        is_ref = bool(getattr(win.metered_state, "is_refreshing", False))
        win.refresh_button.configure(
            text="刷新中…" if is_ref else "立即刷新",
            state="disabled" if is_ref else "normal",
        )
    sel_acct = (
        next((a for a in accts if a.config.account_id == win.metered_account), None)
        if win.metered_account is not None
        else (accts[0] if len(accts) == 1 else None)
    )
    title_icon = (
        metered_account_brand_icon(sel_acct.config.provider, sel_acct.config.account_id)
        if sel_acct is not None
        else None
    )
    win._title_brand_icon = title_icon
    px_fn = getattr(win, "px", win.app.px)
    title_lbl = getattr(win, "title_label", None)
    if title_lbl is not None:
        set_ttk_label_brand_icon(title_lbl, title_icon, max(14, px_fn(18)), colors=win.app.colors, bg_key="surface")
    if win.context_label is not None:
        win.context_label.configure(text=f"按量计费 · {len(accts)} 个账户")
        ctx_icon = None if title_lbl is not None else title_icon
        set_ttk_label_brand_icon(win.context_label, ctx_icon, max(12, px_fn(14)), colors=win.app.colors, bg_key="surface")
    if win.assign_button is not None and win.assign_button.winfo_manager():
        win.assign_button.pack_forget()
    assign_seam = getattr(win, "_footer_assign_seam", None)
    if assign_seam is not None and assign_seam.winfo_manager():
        assign_seam.pack_forget()


def build_metered_table(win: Any, parent: tk.Misc, geom: MeteredChartGeometry) -> None:
    px = getattr(win, "px", win.app.px)
    col_defs = metered_history_columns()
    columns = tuple(k for k, _ in col_defs)
    widths = {"bucket": 74, "source": 72, "cost": 84, "tokens": 84, "cache": 80}
    headings = tuple((k, label, widths.get(k, 80)) for k, label in col_defs)
    border_subtle = win.app.colors.get("border_subtle", win.app.colors["border"])
    holder = tk.Frame(
        parent,
        background=win.app.colors["card"],
        highlightthickness=1,
        highlightbackground=border_subtle,
        highlightcolor=border_subtle,
        borderwidth=0,
    )
    holder._is_history_table_holder = True
    holder.pack(fill="x", pady=(px(8), 0))
    tree = ttk.Treeview(
        holder,
        columns=columns,
        show="headings",
        style="History.Treeview",
        height=min(8, max(2, len(geom.rows))),
    )
    zebra_bg = win.app.colors.get("hud_slot", win.app.colors["surface"])
    tree.tag_configure("zebra", background=zebra_bg)
    for key, label, width in headings:
        anchor = "w" if key in ("bucket", "source") else "e"
        tree.heading(key, text=label, anchor=anchor)
        tree.column(key, width=px(width), anchor=anchor)
    sort_keys: dict[str, dict[str, Any]] = {}
    for idx, row in enumerate(geom.rows):
        iid = f"metered:{idx}:{row.bucket_label}:{row.source_label}"
        tree.insert(
            "",
            "end",
            iid=iid,
            values=(row.bucket_label, row.source_label, row.cost_text, row.tokens_text, row.cache_text),
            tags=("zebra",) if idx % 2 == 1 else (),
        )
        cost_key = _parse_sort_key(row.cost_text)
        tok_key = _parse_sort_key(row.tokens_text)
        cache_key = _parse_sort_key(row.cache_text)
        sort_keys[iid] = {
            "bucket": idx,
            "cost": cost_key[1] if cost_key[0] == 0 else None,
            "tokens": tok_key[1] if tok_key[0] == 0 else None,
            "cache": cache_key[1] if cache_key[0] == 0 else None,
        }
    install_treeview_interactions(tree, dict(col_defs), sort_keys=sort_keys)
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


def build_metered_chart_geometry(win: Any, plot_width: float) -> tuple[MeteredChartGeometry, str, str]:
    sel_acct = win.metered_account
    metric = win.metered_metric
    acct_obj = next(
        (a for a in win.metered_state.accounts if a.config.account_id == sel_acct),
        None,
    )
    currencies = list(dict.fromkeys(
        a.config.currency for a in win.metered_state.accounts if a.config.enabled and a.config.currency
    ))
    if acct_obj is not None:
        currency = acct_obj.config.currency
    elif len(currencies) > 1 and getattr(win, "metered_currency", None) in currencies:
        currency = win.metered_currency
    else:
        currency = currencies[0] if currencies else "CNY"
    daily_budget = acct_obj.config.daily_budget if acct_obj is not None else None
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
    return geom, metric, currency


def rebuild_metered_document(win: Any, *, focus_disclosure: bool = False) -> None:
    update_export_buttons(win)
    app = win.app
    plot_width = win._plot_width()
    win._last_plot_width = plot_width
    geom, metric, currency = build_metered_chart_geometry(win, plot_width)
    table_key = f"metered-{metric}"
    win.geometries[table_key] = geom
    win._last_metered_metric_rendered = metric
    win._last_metered_account_rendered = getattr(win, "metered_account", None)
    win._last_metered_currency_rendered = currency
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
            style="CompactCardGhost.TButton",
            command=lambda k=table_key: win._toggle_table(k),
        )
        win.disclosure.pack(side="right")
    subtitle = metered_history_subtitle(metric)
    ttk.Label(frame, text=subtitle, style="CardCaption.TLabel").pack(anchor="w", pady=(px(2), px(8)))
    chart = MeteredChartCanvas(frame, app.colors, app.font_family)
    chart.pack(fill="x")
    chart.set_chart(geom)
    win.charts[table_key] = chart
    if expanded and geom.rows:
        win._build_metered_table(frame, geom)
    if focus_disclosure and win.disclosure is not None:
        win.disclosure.focus_set()


def schedule_metered_render(win: Any, state: Any) -> None:
    """Update metered state and debounce streaming rebuilds by >= 2.0s."""
    prev = getattr(win, "metered_state", None)
    win.metered_state = state
    win.chart_end = datetime.now(UTC)
    if win.mode_pill is not None and win.window is not None and win.window.winfo_exists():
        if state.accounts or win.view_mode == "metered":
            if not win.mode_pill.winfo_manager():
                win.mode_pill.pack(side="right")
        elif win.mode_pill.winfo_manager():
            win.mode_pill.pack_forget()
    if win.view_mode != "metered" or not win._laid_out or win.window is None:
        return
    structural = (
        win.doc is None
        or not win.doc.winfo_children()
        or prev is None
        or getattr(win, "_last_metered_metric_rendered", None) != getattr(win, "metered_metric", None)
        or getattr(win, "_last_metered_account_rendered", None) != getattr(win, "metered_account", None)
        or getattr(win, "_last_metered_currency_rendered", None) != getattr(win, "metered_currency", None)
        or len(getattr(prev, "accounts", ())) != len(getattr(state, "accounts", ()))
        or getattr(prev, "proxy_error", None) != getattr(state, "proxy_error", None)
        or bool(getattr(prev, "is_refreshing", False)) != bool(getattr(state, "is_refreshing", False))
    )
    now_mono = time.monotonic()
    elapsed = now_mono - getattr(win, "_last_metered_rebuild_at", 0.0)
    if structural or elapsed >= 2.0:
        win._cancel_metered_debounce()
        win._sync_filters_and_render()
        return
    if getattr(win, "_metered_debounce_after", None) is None:
        delay_ms = max(100, round((2.0 - elapsed) * 1000))
        win._metered_debounce_after = win.window.after(delay_ms, win._flush_metered_debounce)


def build_history_render_signature(
    win: Any, plot_width: float, *, local_date: object = None,
) -> tuple:
    state = win.state
    metered_state = win.metered_state
    theme = getattr(win.app, "theme", None)
    theme_name = getattr(theme, "name", "")
    tail_entry = state.history[-1] if state.history else None
    history_tail = (tail_entry.queried_at, tail_entry.plan_type, tail_entry.windows) if tail_entry else None
    snap_plan = state.snapshot.plan_type if state.snapshot is not None else None
    multi_state = getattr(win, "multi_state", None)
    multi_sig = (
        tuple((it.target_id, it.provider, it.region, it.account_label) for it in multi_state.items)
        if multi_state is not None
        else None
    )
    metered_sig = (
        getattr(metered_state, "revision", None),
        len(getattr(metered_state, "accounts", ())),
        len(getattr(metered_state, "daily_buckets", ())),
        len(getattr(metered_state, "events", ())),
        bool(getattr(metered_state, "is_refreshing", False)),
        getattr(metered_state, "proxy_error", None),
        win.metered_currency,
    )
    return (
        getattr(win, "view_mode", "plan"),
        state.target_id,
        state.provider,
        state.region,
        state.revision,
        state.is_refreshing,
        state.last_attempt_at,
        state.unassigned_history,
        state.account_label,
        local_date,
        state.status,
        state.error,
        snap_plan,
        history_tail,
        len(state.history),
        state.alert_threshold_percent,
        win.range_key,
        win.plan,
        win.kind,
        win.metered_account,
        win.metered_metric,
        metered_sig,
        round(plot_width),
        theme_name,
        tuple(sorted(win.table_expanded)),
        multi_sig,
    )
