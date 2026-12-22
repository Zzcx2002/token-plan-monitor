"""Preferences settings tab builder for Windows Tk SettingsDialog."""
from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import ttk
from typing import Any

from .. import __version__
from ..core.appearance import (
    CARD_METERED_MODE_LABEL,
    CARD_METERED_MODE_LABELS,
    CARD_PLAN_MODE_LABEL,
    CARD_PLAN_MODE_LABELS,
    QUOTA_STYLE_LABEL,
    QUOTA_STYLE_LABELS,
    THEME_LABELS,
    AppearancePreferences,
)
from ..core.export import build_redacted_diagnostics
from ..core.models import QueryError, Settings
from ..core.paths import data_directory, log_directory
from ..core.settings_rules import FieldValidationError, validate_preferences
from .metered_views import CopyPillButton
from .tk_collapsible import CollapsibleSection
from .tk_containers import SegmentedBar
from .tk_widgets import HairlineSeam, VerticalSeam


def _open_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])


def _diagnostics_summary(dialog: Any) -> str:
    app = dialog.app
    metered_prefs = (
        app.storage.load_metered_preferences()
        if hasattr(app, "storage") and hasattr(app.storage, "load_metered_preferences")
        else getattr(app, "metered_preferences", None)
    )
    return build_redacted_diagnostics(
        app.storage,
        dialog.settings,
        metered_prefs,
        getattr(app, "agent_preferences", None),
    )


def build_preferences_page(dialog: Any) -> None:
    app = dialog.app
    current = dialog.settings
    appearance = dialog._panel("preferences", "外观")
    ttk.Label(appearance, text="主题模式", style="CardFieldLabel.TLabel").grid(
        row=1, column=0, sticky="w", pady=(0, app.px(4))
    )
    SegmentedBar(
        appearance,
        app.colors,
        app.font_family,
        tuple(THEME_LABELS.items()),
        selected_key=dialog.theme_var.get(),
        on_select=app.theme_ctrl._set_theme,
        variant="compact",
        bg_key="card",
        variable=dialog.theme_var,
    ).grid(row=2, column=0, sticky="w")
    ttk.Label(appearance, text=QUOTA_STYLE_LABEL, style="CardFieldLabel.TLabel").grid(
        row=3, column=0, sticky="w", pady=(app.px(12), app.px(4))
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
    ).grid(row=4, column=0, sticky="w")
    next_row = 5
    if getattr(dialog, "card_plan_mode_var", None) is not None:
        ttk.Label(appearance, text=CARD_PLAN_MODE_LABEL, style="CardFieldLabel.TLabel").grid(
            row=next_row, column=0, sticky="w", pady=(app.px(12), app.px(4))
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
        ).grid(row=next_row + 1, column=0, sticky="w")
        next_row += 2
    if getattr(dialog, "card_metered_mode_var", None) is not None:
        ttk.Label(appearance, text=CARD_METERED_MODE_LABEL, style="CardFieldLabel.TLabel").grid(
            row=next_row, column=0, sticky="w", pady=(app.px(12), app.px(4))
        )
        SegmentedBar(
            appearance,
            app.colors,
            app.font_family,
            tuple(CARD_METERED_MODE_LABELS.items()),
            selected_key=dialog.card_metered_mode_var.get(),
            variant="compact",
            bg_key="card",
            variable=dialog.card_metered_mode_var,
        ).grid(row=next_row + 1, column=0, sticky="w")
    dialog._entry(
        dialog._panel("preferences", "自动刷新"),
        "refresh",
        "刷新间隔",
        str(current.refresh_minutes),
        1,
        style="Mono.TEntry",
        hint="分钟，5–1440",
    )
    advanced_card = dialog._panel("preferences", "高级设置")
    dialog.alert_enabled = tk.BooleanVar(dialog.window, current.alert.enabled)
    dialog.alert_reset = tk.BooleanVar(dialog.window, current.alert.notify_on_reset)
    if current.alert.enabled:
        alert_summary = f"阈值 {current.alert.threshold_percent}%" + (
            " · 重置提醒" if current.alert.notify_on_reset else ""
        )
        alert_tone = "info"
    else:
        alert_summary, alert_tone = "已关闭", "default"
    alert_sec = CollapsibleSection(
        advanced_card, app.colors, app.font_family, "低额度告警与重置提醒",
        summary=alert_summary, summary_tone=alert_tone,
        section_key="prefs:alerts", state_store=getattr(dialog, "_section_expanded_state", None),
        scroll_body=getattr(dialog, "body", None), bg_key="card", px=app.px,
    )
    alert_sec.grid(row=1, column=0, sticky="ew")
    ttk.Checkbutton(
        alert_sec.body,
        text="启用系统通知（托盘提示）",
        variable=dialog.alert_enabled,
        style="Card.TCheckbutton",
    ).grid(row=0, column=0, sticky="w", pady=(0, app.px(6)))
    indent = (app.px(16), 0)
    dialog._entry(
        alert_sec.body,
        "alert_threshold",
        "低额度阈值",
        str(current.alert.threshold_percent),
        1,
        style="Mono.TEntry",
        hint="%，1–99",
        padx=indent,
    )
    ttk.Checkbutton(
        alert_sec.body,
        text="窗口重置时提醒",
        variable=dialog.alert_reset,
        style="Card.TCheckbutton",
    ).grid(row=5, column=0, sticky="w", padx=indent, pady=(app.px(8), 0))
    alert_sec.register_fields(dialog, "alert_threshold")
    dialog.prefs_alerts_section = alert_sec

    about_sec = CollapsibleSection(
        advanced_card, app.colors, app.font_family, "关于与诊断",
        summary=f"v{__version__}", summary_tone="default",
        section_key="prefs:about", state_store=getattr(dialog, "_section_expanded_state", None),
        scroll_body=getattr(dialog, "body", None), bg_key="card", px=app.px,
    )
    about_sec.grid(row=2, column=0, sticky="ew", pady=(app.px(4), 0))
    ttk.Label(
        about_sec.body, text=f"Token Plan Monitor v{__version__}", style="CardSubhead.TLabel"
    ).grid(row=0, column=0, sticky="w")
    HairlineSeam(about_sec.body, app.colors).grid(row=1, column=0, sticky="ew", pady=(app.px(8), app.px(8)))
    about_btns = ttk.Frame(about_sec.body, style="Card.TFrame")
    about_btns.grid(row=2, column=0, sticky="w")
    ttk.Button(
        about_btns,
        text="打开日志目录",
        style="CardSecondary.TButton",
        command=lambda: _open_directory(log_directory()),
    ).pack(side="left", padx=(0, app.px(8)))
    ttk.Button(
        about_btns,
        text="打开数据目录",
        style="CardSecondary.TButton",
        command=lambda: _open_directory(getattr(app.storage, "data_dir", None) or data_directory()),
    ).pack(side="left")
    VerticalSeam(about_btns, app.colors).pack(side="left", padx=app.px(8))
    CopyPillButton(
        about_btns,
        "复制诊断摘要",
        lambda: _diagnostics_summary(dialog),
        style="CardSecondary.TButton",
        on_copied=lambda: dialog.show_form_message("已复制诊断摘要到剪贴板", "ok"),
    ).pack(side="left")
    dialog.prefs_about_section = about_sec


_PREF_FIELD_TO_ENTRY = {"interval": "refresh", "alert_threshold": "alert_threshold"}


def save_preferences_page(dialog: Any) -> None:
    app = dialog.app
    dialog._clear_errors(("refresh", "alert_threshold"))
    try:
        interval, alerts = validate_preferences(
            dialog.entries["refresh"].get(),
            dialog.alert_enabled.get(),
            dialog.entries["alert_threshold"].get(),
            dialog.alert_reset.get(),
        )
        base = dialog.settings if dialog.settings is not None else Settings()
        dialog.settings = replace(base, refresh_minutes=interval, alert=alerts)
        app.monitor.update_preferences(dialog.settings)
        plan_var = getattr(dialog, "card_plan_mode_var", None)
        metered_var = getattr(dialog, "card_metered_mode_var", None)
        card_mode = plan_var.get() if plan_var is not None else getattr(app, "card_plan_mode", "single")
        metered_mode = metered_var.get() if metered_var is not None else getattr(app, "card_metered_mode", "stacked")
        appearance = AppearancePreferences(app.theme_mode, dialog.quota_style_var.get(), card_mode, metered_mode)
        prev_appearance = (
            dialog.original_mode,
            app.quota_style,
            getattr(app, "card_plan_mode", "single"),
            getattr(app, "card_metered_mode", "stacked"),
        )
        cur_appearance = (
            appearance.theme, appearance.quota_style, appearance.card_plan_mode, appearance.card_metered_mode,
        )
        if cur_appearance != prev_appearance:
            app.storage.save_appearance(appearance)
            dialog._appearance_committed = True
        dialog.original_mode = app.theme_mode
        app.theme_ctrl._set_quota_style(appearance.quota_style)
        if hasattr(app, "set_card_plan_mode"):
            app.set_card_plan_mode(appearance.card_plan_mode, persist=False)
        if hasattr(app, "set_card_metered_mode"):
            app.set_card_metered_mode(appearance.card_metered_mode, persist=False)
    except FieldValidationError as exc:
        dialog._show_validation_error(exc.message, _PREF_FIELD_TO_ENTRY.get(exc.field))
        return
    except QueryError as exc:
        dialog.show_form_message(exc.message)
        return
    dialog.show_form_message("偏好已保存", "ok")
