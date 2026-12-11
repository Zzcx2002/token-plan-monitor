"""CSV/JSON export buttons and save-dialog helpers for Windows HistoryWindow."""
from __future__ import annotations

from tkinter import filedialog, messagebox, ttk
from typing import Any

from ..core.export import (
    export_metered_csv,
    export_metered_json,
    export_plan_history_csv,
    export_plan_history_json,
)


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


def bind_history_shortcuts(win: Any, window: Any) -> None:
    """Bind standard Ctrl+1/2/R/Comma shortcuts on standalone HistoryWindow."""
    app = win.app
    window.bind("<Control-1>", lambda _e: win.set_view_mode("plan"))
    window.bind("<Control-2>", lambda _e: win.set_view_mode("metered"))
    window.bind("<Control-r>", lambda _e: app._quota_action())
    window.bind("<Control-comma>", lambda _e: app.open_settings())


def export_history_file(win: Any, fmt: str) -> None:
    """Prompt for destination path and export active history view as CSV or JSON."""
    is_metered = getattr(win, "view_mode", "plan") == "metered"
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
            events = list(getattr(win.metered_state, "events", ()) or ())
            acct = getattr(win, "metered_account", None)
            if acct:
                events = [ev for ev in events if ev.account_id == acct]
            count = export_metered_csv(events, path) if fmt == "csv" else export_metered_json(events, path)
        else:
            entries = list(getattr(win.state, "history", ()) or ())
            plan = getattr(win, "plan", None)
            if plan:
                entries = [e for e in entries if e.plan_type == plan]
            count = export_plan_history_csv(entries, path) if fmt == "csv" else export_plan_history_json(entries, path)
    except OSError as exc:
        messagebox.showerror("导出失败", str(exc), parent=win.window)
        return
    messagebox.showinfo("导出成功", f"已导出 {count} 条记录至：\n{path}", parent=win.window)
