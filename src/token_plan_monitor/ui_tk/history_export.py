"""CSV/JSON export buttons and save-dialog helpers for Windows HistoryWindow."""
from __future__ import annotations

from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from ..core import export as core_export
from ..core.atomic_io import atomic_write_text
from ..core.export import (
    export_metered_csv,
    export_metered_json,
    export_plan_history_csv,
    export_plan_history_json,
    filter_metered_events,
    filter_plan_history_entries,
)


def _range_days_for(range_key: str | None) -> int:
    return {"24h": 1, "7d": 7, "30d": 30, "90d": 90}.get(range_key or "24h", 1)


def _filtered_metered_dataset(win: Any) -> tuple[str, list[Any]]:
    """Return ('events', [...]) or fallback ('daily_buckets', [...])."""
    range_key = getattr(win, "range_key", None)
    now = getattr(win, "chart_end", None)
    m_state = getattr(win, "metered_state", None)
    acct = getattr(win, "metered_account", None)
    events = getattr(m_state, "events", ()) or ()
    filtered_events = filter_metered_events(events, range_key=range_key, account_id=acct, now=now)
    if filtered_events:
        return "events", filtered_events
    filter_buckets = getattr(core_export, "filter_metered_daily_buckets", None)
    buckets = getattr(m_state, "daily_buckets", ()) or ()
    if callable(filter_buckets) and buckets:
        filtered_buckets = list(filter_buckets(buckets, _range_days_for(range_key), account_id=acct, now=now))
        if filtered_buckets:
            return "daily_buckets", filtered_buckets
    return "events", []


def add_history_export_buttons(win: Any, footer: ttk.Frame) -> None:
    """Mount CSV and JSON export buttons on the history footer."""
    px = getattr(win, "px", win.app.px)
    win.export_csv_button = ttk.Button(
        footer,
        text="导出 CSV",
        style="Secondary.TButton",
        command=lambda: export_history_file(win, "csv"),
    )
    win.export_csv_button.pack(side="left", padx=(0, px(6)))
    win.export_json_button = ttk.Button(
        footer,
        text="导出 JSON",
        style="Secondary.TButton",
        command=lambda: export_history_file(win, "json"),
    )
    win.export_json_button.pack(side="left", padx=(0, px(8)))
    update_export_buttons(win)


def filtered_export_items(win: Any) -> list[Any]:
    """Return the active filtered dataset matching current mode, range, and filters."""
    range_key = getattr(win, "range_key", None)
    now = getattr(win, "chart_end", None)
    if getattr(win, "view_mode", "plan") == "metered":
        _kind, items = _filtered_metered_dataset(win)
        return items
    entries = getattr(getattr(win, "state", None), "history", ()) or ()
    return filter_plan_history_entries(
        entries,
        range_key=range_key,
        kind=getattr(win, "kind", None),
        plan_type=getattr(win, "plan", None),
        now=now,
    )


def update_export_buttons(win: Any) -> bool:
    """Enable export buttons only when the active filtered dataset is non-empty."""
    has_items = bool(filtered_export_items(win))
    state = "normal" if has_items else "disabled"
    for attr in ("export_csv_button", "export_json_button"):
        btn = getattr(win, attr, None)
        if btn is not None:
            btn.configure(state=state)
    return has_items


def bind_history_shortcuts(win: Any, window: Any) -> None:
    """Bind standard Ctrl+1/2/R/Comma shortcuts on standalone HistoryWindow."""
    app = win.app
    window.bind("<Control-1>", lambda _e: win.set_view_mode("plan"))
    window.bind("<Control-2>", lambda _e: win.set_view_mode("metered"))
    window.bind("<Control-r>", lambda _e: app._quota_action())
    window.bind("<Control-comma>", lambda _e: app.open_settings())


def _resolve_export_currency(win: Any) -> str:
    metered_state = getattr(win, "metered_state", None)
    accounts = getattr(metered_state, "accounts", ()) or ()
    sel_acct = getattr(win, "metered_account", None)
    acct_obj = next((a for a in accounts if a.config.account_id == sel_acct), None)
    if acct_obj is not None and acct_obj.config.currency:
        return acct_obj.config.currency
    if getattr(win, "metered_currency", None):
        return win.metered_currency
    first = next((a.config.currency for a in accounts if a.config.enabled and a.config.currency), None)
    return first or "CNY"


def export_history_file(win: Any, fmt: str) -> None:
    """Prompt for destination path and export active history view as CSV or JSON."""
    is_metered = getattr(win, "view_mode", "plan") == "metered"
    metered_kind = "events"
    if is_metered:
        metered_kind, items = _filtered_metered_dataset(win)
    else:
        items = filtered_export_items(win)
    if not items:
        update_export_buttons(win)
        return
    default_name = f"{'metered' if is_metered else 'plan'}-history.{fmt}"
    filetypes = (
        [("CSV 文件", "*.csv"), ("所有文件", "*.*")]
        if fmt == "csv"
        else [("JSON 文件", "*.json"), ("所有文件", "*.*")]
    )
    path = filedialog.asksaveasfilename(
        parent=win.window,
        title="导出历史记录",
        initialfile=default_name,
        defaultextension=f".{fmt}",
        filetypes=filetypes,
    )
    if not path:
        return
    try:
        if is_metered:
            if metered_kind == "daily_buckets":
                currency_code = _resolve_export_currency(win)
                range_days = _range_days_for(getattr(win, "range_key", None))
                if fmt == "csv":
                    exp_csv = getattr(core_export, "export_metered_daily_buckets_csv")
                    text = exp_csv(items, currency_code=currency_code)
                    atomic_write_text(Path(path), text if text.startswith("\ufeff") else ("\ufeff" + text))
                else:
                    exp_json = getattr(core_export, "export_metered_daily_buckets_json")
                    text = exp_json(
                        items,
                        range_days=range_days,
                        currency_code=currency_code,
                        exported_at=getattr(win, "chart_end", None),
                    )
                    atomic_write_text(Path(path), text)
                count = len(items)
            else:
                count = export_metered_csv(items, path) if fmt == "csv" else export_metered_json(items, path)
        else:
            count = export_plan_history_csv(items, path) if fmt == "csv" else export_plan_history_json(items, path)
    except OSError as exc:
        messagebox.showerror("导出失败", str(exc), parent=win.window)
        return
    messagebox.showinfo("导出成功", f"已导出 {count} 条记录至：\n{path}", parent=win.window)
