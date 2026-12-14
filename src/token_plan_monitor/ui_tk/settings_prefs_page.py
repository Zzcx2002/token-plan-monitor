"""Preferences settings tab builder for Windows Tk SettingsDialog."""
from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any

from .. import __version__
from ..core.appearance import (
    CARD_PLAN_MODE_LABEL,
    CARD_PLAN_MODE_LABELS,
    QUOTA_STYLE_LABEL,
    QUOTA_STYLE_LABELS,
    THEME_LABELS,
)
from ..core.export import build_redacted_diagnostics
from ..core.paths import data_directory, log_directory
from .tk_containers import SegmentedBar


def _open_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])


def _copy_diagnostics(dialog: Any) -> None:
    app = dialog.app
    metered_prefs = (
        app.storage.load_metered_preferences()
        if hasattr(app, "storage") and hasattr(app.storage, "load_metered_preferences")
        else getattr(app, "metered_preferences", None)
    )
    summary = build_redacted_diagnostics(
        app.storage,
        dialog.settings,
        metered_prefs,
        getattr(app, "agent_preferences", None),
    )
    dialog.window.clipboard_clear()
    dialog.window.clipboard_append(summary)
    dialog.show_form_message("已复制诊断摘要到剪贴板", "ok")


def build_preferences_page(dialog: Any) -> None:
    app = dialog.app
    current = dialog.settings
    appearance = dialog._panel("preferences", "外观")
    ttk.Label(appearance, text="主题模式", style="Card.TLabel").grid(
        row=1, column=0, sticky="w", pady=(0, app.px(4))
    )
    SegmentedBar(
        appearance,
        app.colors,
        app.font_family,
        tuple(THEME_LABELS.items()),
        selected_key=dialog.theme_var.get(),
        on_select=app._set_theme,
        variant="compact",
        bg_key="card",
        variable=dialog.theme_var,
    ).grid(row=2, column=0, sticky="w")
    ttk.Label(appearance, text=QUOTA_STYLE_LABEL, style="Card.TLabel").grid(
        row=4, column=0, sticky="w", pady=(app.px(12), app.px(4))
    )
    SegmentedBar(
        appearance,
        app.colors,
        app.font_family,
        tuple(QUOTA_STYLE_LABELS.items()),
        selected_key=dialog.quota_style_var.get(),
        variant="compact",
        bg_key="card",
        variable=dialog.quota_style_var,
    ).grid(row=5, column=0, sticky="w")
    if getattr(dialog, "card_plan_mode_var", None) is not None:
        ttk.Label(appearance, text=CARD_PLAN_MODE_LABEL, style="Card.TLabel").grid(
            row=6, column=0, sticky="w", pady=(app.px(12), app.px(4))
        )
        SegmentedBar(
            appearance,
            app.colors,
            app.font_family,
            tuple(CARD_PLAN_MODE_LABELS.items()),
            selected_key=dialog.card_plan_mode_var.get(),
            variant="compact",
            bg_key="card",
            variable=dialog.card_plan_mode_var,
        ).grid(row=7, column=0, sticky="w")
    dialog._entry(
        dialog._panel("preferences", "自动刷新"),
        "refresh",
        "刷新间隔（分钟，5–1440）",
        str(current.refresh_minutes),
        1,
    )
    alerts = dialog._panel("preferences", "低额度告警")
    dialog.alert_enabled = tk.BooleanVar(dialog.window, current.alert.enabled)
    dialog.alert_reset = tk.BooleanVar(dialog.window, current.alert.notify_on_reset)
    ttk.Checkbutton(
        alerts,
        text="启用系统通知（托盘提示）",
        variable=dialog.alert_enabled,
        style="Card.TCheckbutton",
    ).grid(row=1, column=0, sticky="w", pady=(0, app.px(8)))
    dialog._entry(
        alerts,
        "alert_threshold",
        "低额度阈值（%，1–99）",
        str(current.alert.threshold_percent),
        3,
    )
    ttk.Checkbutton(
        alerts,
        text="窗口重置时提醒",
        variable=dialog.alert_reset,
        style="Card.TCheckbutton",
    ).grid(row=7, column=0, sticky="w", pady=(app.px(8), 0))

    about = dialog._panel("preferences", "关于与诊断")
    ttk.Label(
        about, text=f"Token Plan Monitor v{__version__}", style="Card.TLabel"
    ).grid(row=1, column=0, sticky="w", pady=(0, app.px(8)))
    about_btns = ttk.Frame(about, style="Card.TFrame")
    about_btns.grid(row=2, column=0, sticky="w")
    ttk.Button(
        about_btns,
        text="打开日志目录",
        style="CardSecondary.TButton",
        command=lambda: _open_directory(log_directory()),
    ).pack(side="left", padx=(0, app.px(6)))
    ttk.Button(
        about_btns,
        text="打开数据目录",
        style="CardSecondary.TButton",
        command=lambda: _open_directory(getattr(app.storage, "data_dir", None) or data_directory()),
    ).pack(side="left", padx=(0, app.px(6)))
    ttk.Button(
        about_btns,
        text="复制诊断摘要",
        style="CardSecondary.TButton",
        command=lambda: _copy_diagnostics(dialog),
    ).pack(side="left")
