"""Regression tests for Wave 1B Windows & macOS UI P0 fixes."""
from __future__ import annotations

import ast
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from token_plan_monitor.core.appearance import DARK, LIGHT
from token_plan_monitor.core.models import MonitorViewState, QuotaWindow, UsageSnapshot
from token_plan_monitor.core.plan_presentation import resolved_plan_status, status_tone_role
from token_plan_monitor.core.presentation import quota_display

ROOT = Path(__file__).resolve().parent.parent
SRC_MACOS = ROOT / "src" / "token_plan_monitor" / "macos"


def _plan_state(*, used: float, threshold: int = 20, status: str = "ok") -> MonitorViewState:
    snap = UsageSnapshot(
        plan_type="agent_plan",
        plan_name="Agent Plan Large",
        queried_at=datetime(2026, 12, 10, 8, 0, tzinfo=UTC),
        windows=(QuotaWindow(kind="five_hour", used_percent=used),),
    )
    return MonitorViewState(
        status=status,
        snapshot=snap,
        alert_threshold_percent=threshold,
    )


def test_quota_ring_stores_and_updates_colors_and_renders_across_theme_switches(tk_root):
    if sys.platform != "win32":
        pytest.skip("Windows Tk GUI")

    from tkinter import ttk

    from token_plan_monitor.ui_tk.popup_quota import create_quota_cards, render_quota_window
    from token_plan_monitor.ui_tk.tk_widgets import QuotaRing

    root = tk_root
    default_ring = QuotaRing(root, 72, 7, LIGHT.colors["card"])
    assert default_ring.colors is None
    default_ring.set_theme(LIGHT.colors)
    assert default_ring.colors is LIGHT.colors

    light = dict(LIGHT.colors)
    dark = dict(DARK.colors)
    state = _plan_state(used=35.0)
    app = SimpleNamespace(
        colors=light,
        quota_style="ring",
        font_family="Segoe UI",
        _state=state,
        _visible_quota_kinds=("five_hour",),
        rows={},
        px=lambda v: v,
    )
    container = ttk.Frame(root)
    create_quota_cards(app, container)
    widgets = app.rows["five_hour"]
    assert widgets["ring"].colors is light

    display = quota_display(state)
    row = display.readings[0]

    render_quota_window(app, widgets, row, "percent", is_lowest=False)
    assert widgets["ring"].colors is light

    app.colors = dark
    render_quota_window(app, widgets, row, "percent", is_lowest=True)
    assert widgets["ring"].colors is dark
    assert widgets["ring"]._bg_key == "hud_slot_active"

    render_quota_window(app, widgets, row, "percent", is_lowest=False)
    assert widgets["ring"].colors is dark
    assert widgets["ring"]._bg_key == "hud_slot"


def test_resolved_plan_status_depleted_and_low_quota():
    depleted = _plan_state(used=100.0, threshold=20)
    low = _plan_state(used=85.0, threshold=20)
    healthy = _plan_state(used=20.0, threshold=20)

    assert resolved_plan_status(depleted) == ("额度耗尽", "error")
    assert status_tone_role(depleted) == ("额度耗尽", "error")

    assert resolved_plan_status(low) == ("额度偏低", "warning")
    assert status_tone_role(low) == ("额度偏低", "warning")

    assert resolved_plan_status(healthy) == ("数据正常", "ok")
    assert status_tone_role(healthy) == ("数据正常", "ok")


def test_macos_status_pill_delegates_to_core_and_shows_depleted_or_low():
    widgets_src = (SRC_MACOS / "widgets.py").read_text(encoding="utf-8")
    widgets_tree = ast.parse(widgets_src)
    defined_funcs = {
        node.name for node in widgets_tree.body if isinstance(node, ast.FunctionDef)
    }
    assert "status_tone_role" not in defined_funcs
    assert "from ..core.plan_presentation import" in widgets_src
    assert "status_tone_role" in widgets_src

    card_src = (SRC_MACOS / "card_window.py").read_text(encoding="utf-8")
    assert "resolved_plan_status(self._ui.state, display)" in card_src
    assert 'show_pill = text != "数据正常" or self._ui.state.is_refreshing' in card_src

    details_src = (SRC_MACOS / "details_window.py").read_text(encoding="utf-8")
    assert "resolved_plan_status(self._ui.state, display)" in details_src

    details_plans_src = (SRC_MACOS / "details_plans.py").read_text(encoding="utf-8")
    assert "resolved_plan_status(item, item_display)" in details_plans_src


def test_macos_history_export_account_filter_and_alerts():
    history_src = (SRC_MACOS / "history_window.py").read_text(encoding="utf-8")
    assert '"history_metered_account"' not in history_src
    assert 'getattr(self._ui, "metered_history_account", None)' in history_src

    tree = ast.parse(history_src)
    export_fn = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "export_history":
            export_fn = node
            break
    assert export_fn is not None

    alert_calls = [
        call
        for call in ast.walk(export_fn)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "alert"
    ]
    assert len(alert_calls) == 2

    panel_mock = MagicMock()
    panel_mock.runModal.return_value = 1
    url_mock = MagicMock()
    url_mock.path.return_value = "/tmp/metered-history.csv"
    panel_mock.URL.return_value = url_mock
    fake_appkit = SimpleNamespace(
        NSSavePanel=SimpleNamespace(savePanel=lambda: panel_mock),
        NSModalResponseOK=1,
    )

    alerts: list[tuple[tuple[object, ...], dict[str, object]]] = []
    exported: list[tuple[list[object], str]] = []
    ns: dict[str, object] = {
        "A": fake_appkit,
        "alert": lambda *args, **kwargs: alerts.append((args, kwargs)),
        "export_metered_csv": lambda evs, p: exported.append((evs, p)),
        "export_metered_json": MagicMock(),
        "export_plan_history_csv": MagicMock(),
        "export_plan_history_json": MagicMock(),
    }
    mod_ast = ast.Module(body=[export_fn], type_ignores=[])
    ast.fix_missing_locations(mod_ast)
    exec(compile(mod_ast, str(SRC_MACOS / "history_window.py"), "exec"), ns)
    export_history = ns["export_history"]

    ev2 = SimpleNamespace(account_id="acct-2")
    ctrl = SimpleNamespace(
        _ui=SimpleNamespace(view_mode="metered", metered_history_account="acct-2"),
        _filtered_export_items=lambda: [ev2],
    )
    export_history(ctrl, "csv")

    assert exported == [([ev2], "/tmp/metered-history.csv")]
    assert alerts == [(("已导出 1 条记录至：\n/tmp/metered-history.csv",), {"title": "导出成功"})]

    alerts.clear()
    ns["export_metered_csv"] = MagicMock(side_effect=OSError("disk full"))
    export_history(ctrl, "csv")
    assert alerts == [(("disk full",), {"title": "导出失败"})]
