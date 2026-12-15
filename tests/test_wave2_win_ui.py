"""Targeted unit tests for Wave 2B Windows UI UX & state sync fixes."""
from __future__ import annotations

import queue
import tkinter as tk
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from token_plan_monitor.core.appearance import DARK
from token_plan_monitor.core.models import MonitorViewState, WidgetPreferences
from token_plan_monitor.core.plan_presentation import MultiPlanViewState
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredPreferences,
    MeteredViewState,
    ModelCostSummary,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.presentation import (
    format_metered_model_row_meta,
    metered_history_columns,
    metered_history_subtitle,
)
from token_plan_monitor.ui_tk import settings_account_state as sas
from token_plan_monitor.ui_tk.desktop_widget import DesktopWidget
from token_plan_monitor.ui_tk.history_metered import build_metered_table, rebuild_metered_document
from token_plan_monitor.ui_tk.history_view import HistoryWindow
from token_plan_monitor.ui_tk.metered_settings import MeteredSettingsPanel
from token_plan_monitor.ui_tk.popup_metered import render_popup_metered_inner
from token_plan_monitor.ui_tk.popup_plans import build_desktop_widget_menu_items
from token_plan_monitor.ui_tk.settings_prefs_page import _copy_diagnostics
from token_plan_monitor.ui_tk.settings_view import SettingsDialog
from token_plan_monitor.ui_tk.ui import MonitorUI
from token_plan_monitor.ui_tk.ui_popup import PopupController


def _sample_metered_account(account_id: str = "acct-1", base_url: str = "https://api.example.com/v1") -> MeteredAccountState:
    cfg = MeteredAccountConfig(
        account_id=account_id,
        provider="openai_compatible",
        label="Test API",
        base_url=base_url,
    )
    return MeteredAccountState(config=cfg)


def test_desktop_widget_mark_onboarding_dismissed_and_ui_startup_gate() -> None:
    app = MonitorUI.__new__(MonitorUI)
    prefs = WidgetPreferences(onboarding_dismissed=False)
    storage = MagicMock()
    storage.agents_path = Path("nonexistent_agents.json")
    storage.load_widget_preferences.return_value = prefs

    fake_widget = SimpleNamespace(_preferences=prefs)

    def _mark() -> None:
        fake_widget._preferences = WidgetPreferences(onboarding_dismissed=True)

    fake_widget.mark_onboarding_dismissed = _mark

    app.storage = storage
    app.desktop_widget = fake_widget
    app.agent_preferences = None
    app._multi_state = None
    app._state = MonitorViewState(status="unconfigured")
    app._metered_state = MeteredViewState()

    assert app._should_auto_open_settings_on_startup() is True
    app.dismiss_onboarding()
    assert fake_widget._preferences.onboarding_dismissed is True
    storage.save_widget_preferences.assert_called_once()
    saved = storage.save_widget_preferences.call_args[0][0]
    assert saved.onboarding_dismissed is True
    assert app._should_auto_open_settings_on_startup() is False


def test_desktop_widget_class_mark_onboarding_dismissed() -> None:
    widget = DesktopWidget.__new__(DesktopWidget)
    widget._preferences = WidgetPreferences(onboarding_dismissed=False)
    assert widget.preferences.onboarding_dismissed is False
    widget.mark_onboarding_dismissed()
    assert widget.preferences.onboarding_dismissed is True


def test_render_metered_updates_mode_pill_in_plan_mode() -> None:
    app = MonitorUI.__new__(MonitorUI)
    app.desktop_widget = None
    app.history = None
    app.runtime = SimpleNamespace(view_mode="plan", set_view_mode=lambda m: m)
    app._update_tray_menu = MagicMock()
    app._render_popup = MagicMock()
    app.px = lambda n: n

    pill = MagicMock()
    pill.winfo_manager.return_value = ""
    app.popup_mode_pill = pill

    app._render_metered(MeteredViewState(accounts=(_sample_metered_account(),)))
    pill.set_selected.assert_called_once_with(0)
    pill.pack.assert_called_once()
    app._render_popup.assert_not_called()

    pill.winfo_manager.return_value = "pack"
    app._render_metered(MeteredViewState(accounts=()))
    pill.pack_forget.assert_called_once()


def test_format_metered_model_row_meta_free_and_mixed() -> None:
    free_row = ModelCostSummary(
        model="free-model",
        usage=TokenUsageBreakdown(input_tokens=1000, output_tokens=500),
        cost=Decimal("0"),
        currency="USD",
        has_unpriced=False,
    )
    mixed_row = ModelCostSummary(
        model="mixed-model",
        usage=TokenUsageBreakdown(input_tokens=1000, output_tokens=500),
        cost=Decimal("1.25"),
        currency="USD",
        has_unpriced=True,
    )
    assert "未配置单价" not in format_metered_model_row_meta(free_row, precise=True)
    assert "$0.00" in format_metered_model_row_meta(free_row, precise=True)
    assert "含未配置单价" in format_metered_model_row_meta(mixed_row, precise=True)


def test_popup_metered_empty_state_button_and_proxy_url(tk_root: tk.Tk) -> None:
    frame = tk.Frame(tk_root)
    app = SimpleNamespace(
        colors=DARK.colors,
        font_family="Segoe UI",
        px=lambda n: n,
        plan_label=MagicMock(),
        header_status_pill=MagicMock(),
        header_status_label=MagicMock(),
        status_banner=MagicMock(),
        error_details=MagicMock(),
        quota_frame=MagicMock(),
        empty_frame=MagicMock(),
        updated_label=MagicMock(),
        refresh_button=MagicMock(),
        _metered_state=MeteredViewState(accounts=()),
        metered_expanded_accounts=set(),
        _render_popup_agents=MagicMock(),
    )
    render_popup_metered_inner(app, frame)  # type: ignore[arg-type]
    app.refresh_button.configure.assert_called_with(text="配置按量 API", state="normal")


def test_metered_settings_drain_test_events_persists_message_off_tab() -> None:
    panel = MeteredSettingsPanel.__new__(MeteredSettingsPanel)
    events: queue.SimpleQueue[tuple[int, bool, str]] = queue.SimpleQueue()
    events.put((3, False, "HTTP 401"))
    panel.app = SimpleNamespace(_metered_test_events=events, _metered_test_seq=3, _metered_test_inflight=True)
    panel.test_button = None
    window = MagicMock()
    window.winfo_exists.return_value = True
    panel.dialog = SimpleNamespace(
        window=window,
        page="account",
        messages={},
        show_form_message=MagicMock(),
    )

    panel.drain_test_events()
    assert panel.app._metered_test_inflight is False
    assert panel.dialog.messages["metered"] == ("HTTP 401", "error")
    panel.dialog.show_form_message.assert_not_called()


def test_popup_return_forwards_to_embedded_settings_and_overview_uses_shared_header() -> None:
    ctrl = PopupController.__new__(PopupController)
    host = SimpleNamespace(
        _active_view="settings",
        _settings_dialog=SimpleNamespace(_on_return_shortcut=MagicMock()),
        history=SimpleNamespace(_activate_shortcut=MagicMock()),
    )
    ctrl._ui = host
    event = SimpleNamespace(widget=None)

    ctrl._on_popup_return(event)  # type: ignore[arg-type]
    host._settings_dialog._on_return_shortcut.assert_called_once_with(event)
    host.history._activate_shortcut.assert_not_called()

    ctrl.plan_label = MagicMock()
    ctrl.quota_frame = MagicMock()
    ctrl.empty_frame = MagicMock()
    ctrl.status_banner = MagicMock()
    ctrl.error_details = MagicMock()
    ctrl.header_status_pill = MagicMock()
    ctrl.header_status_label = MagicMock()
    ctrl.updated_label = MagicMock()
    ctrl.refresh_button = MagicMock()
    ctrl.agent_panel = None
    ctrl.all_plans_frame = MagicMock()
    ctrl._ui = ctrl
    ctrl._state = MonitorViewState(status="ok")
    ctrl._display = SimpleNamespace(updated="刚刚")
    item1 = MonitorViewState(status="ok", target_id="p1")
    item2 = MonitorViewState(status="error", target_id="p2")
    ctrl._multi_state = MultiPlanViewState(items=(item1, item2), active_target_id="p1", overview_mode="all")
    ctrl._overview_mode = "all"
    ctrl.quota_style = "default"
    ctrl.select_plan_target = MagicMock()
    ctrl.set_overview_plan_mode = MagicMock()

    import token_plan_monitor.ui_tk.ui_popup as ui_popup_mod

    orig_switcher = ui_popup_mod.render_plan_switcher
    orig_all = ui_popup_mod.render_all_plans_overview
    ui_popup_mod.render_plan_switcher = MagicMock()
    ui_popup_mod.render_all_plans_overview = MagicMock()
    try:
        ctrl._render_popup_plan()
    finally:
        ui_popup_mod.render_plan_switcher = orig_switcher
        ui_popup_mod.render_all_plans_overview = orig_all

    ctrl.plan_label.config.assert_called_with(text="全部套餐余量")
    ctrl.header_status_pill.set_status.assert_called_with("部分异常", "error")
    # No item carries a snapshot yet: the aggregated update text must be empty,
    # never the active plan's stale display string.
    ctrl.updated_label.config.assert_called_with(text="")


def test_desktop_widget_metered_menu_items_and_quota_action() -> None:
    on_refresh = MagicMock()
    on_settings = MagicMock()
    on_m_refresh = MagicMock()
    on_m_settings = MagicMock()

    widget = DesktopWidget.__new__(DesktopWidget)
    widget.on_open = MagicMock()
    widget.on_refresh = on_refresh
    widget.on_settings = on_settings
    widget.on_metered_refresh = on_m_refresh
    widget.on_metered_settings = on_m_settings
    widget.on_exit = MagicMock()
    widget.toggle_topmost = MagicMock()
    widget.set_visible = MagicMock()
    widget._preferences = WidgetPreferences(topmost=True)
    widget._display = SimpleNamespace(command="refresh", action="立即刷新", action_enabled=True)
    widget._multi_state = None
    widget._card_plan_mode = "single"
    widget._view_mode = "metered"
    widget._metered_state = MeteredViewState(accounts=())

    items_empty = build_desktop_widget_menu_items(widget)
    labels_empty = [getattr(i, "label", "") for i in items_empty]
    assert "配置按量 API" in labels_empty
    widget._quota_action()
    on_m_settings.assert_called_once()
    on_m_refresh.assert_not_called()

    widget._metered_state = MeteredViewState(accounts=(_sample_metered_account(),), is_refreshing=False)
    items_ready = build_desktop_widget_menu_items(widget)
    labels_ready = [getattr(i, "label", "") for i in items_ready]
    assert "刷新按量数据" in labels_ready
    widget._quota_action()
    on_m_refresh.assert_called_once()


def test_copy_diagnostics_loads_metered_preferences_from_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[object] = []
    loaded_prefs = MeteredPreferences()

    def _fake_diag(_storage, _settings, metered_prefs, _agent_prefs) -> str:
        captured.append(metered_prefs)
        return "diag"

    monkeypatch.setattr("token_plan_monitor.ui_tk.settings_prefs_page.build_redacted_diagnostics", _fake_diag)
    storage = SimpleNamespace(load_metered_preferences=MagicMock(return_value=loaded_prefs))
    dialog = SimpleNamespace(
        app=SimpleNamespace(storage=storage, agent_preferences=None),
        settings=SimpleNamespace(),
        window=SimpleNamespace(clipboard_clear=MagicMock(), clipboard_append=MagicMock()),
        show_form_message=MagicMock(),
    )
    _copy_diagnostics(dialog)
    storage.load_metered_preferences.assert_called_once()
    assert captured == [loaded_prefs]


def test_history_metered_reuses_shared_columns_and_subtitles(tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = tk.Frame(tk_root)
    doc = tk.Frame(tk_root)
    win = SimpleNamespace(
        px=lambda n: n,
        app=SimpleNamespace(colors=DARK.colors, font_family="Segoe UI", px=lambda n: n),
        doc=doc,
        charts={},
        geometries={},
        table_expanded=set(),
        disclosure=None,
        _plot_width=lambda: 400,
        _toggle_table=MagicMock(),
        _build_metered_table=MagicMock(),
    )
    geom = SimpleNamespace(
        title="花费趋势",
        buckets=(),
        rows=(),
        max_value=Decimal("1"),
        currency="USD",
        metric="tokens",
        empty_reason="",
    )
    build_metered_table(win, parent, geom)
    trees = [w for w in parent.winfo_children()[0].winfo_children() if w.winfo_class() == "Treeview"]
    assert len(trees) == 1
    assert tuple(trees[0]["columns"]) == tuple(k for k, _ in metered_history_columns())

    monkeypatch.setattr(
        "token_plan_monitor.ui_tk.history_metered.build_metered_chart_geometry",
        lambda _w, _pw: (geom, "tokens", "USD"),
    )
    monkeypatch.setattr(
        "token_plan_monitor.ui_tk.history_metered.MeteredChartCanvas.set_chart",
        lambda _self, _g: None,
    )
    rebuild_metered_document(win)
    panel = doc.winfo_children()[0]
    labels = [w.cget("text") for w in panel.content.winfo_children() if w.winfo_class() == "TLabel"]
    assert metered_history_subtitle("tokens") in labels


def test_history_view_rebuild_document_cancels_resize_after() -> None:
    win = HistoryWindow.__new__(HistoryWindow)
    win.doc = MagicMock()
    win.doc.winfo_children.return_value = [object()]
    win.window = MagicMock()
    win._laid_out = True
    win._resize_after = "after#42"
    win._last_render_signature = ("sig",)
    win._plot_width = lambda: 400
    win._render_signature = lambda _w: ("sig",)

    win._rebuild_document()
    win.window.after_cancel.assert_called_once_with("after#42")
    assert win._resize_after is None


def test_settings_account_test_poll_handle_cancelled_on_close(tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch) -> None:
    app = SimpleNamespace(
        monitor=SimpleNamespace(test_plan_account=lambda *_a: []),
        settings_window=None,
        settings_body=None,
        _settings_dialog=None,
        _closing=False,
        popup=None,
        dismiss_onboarding=MagicMock(),
    )
    dialog = SettingsDialog.__new__(SettingsDialog)
    dialog.app = app
    dialog.window = tk_root
    dialog.container = None
    dialog._embedded = True
    dialog.original_mode = None
    dialog._appearance_committed = True
    dialog.pages = {}
    dialog._built_pages = set()
    dialog.metered_panel = None
    dialog.claude_panel = None
    dialog.entries = {}
    dialog.account_query = None
    dialog.messages = {}
    dialog.page = "account"
    dialog.show_form_message = MagicMock()
    dialog._clear_errors = MagicMock()

    monkeypatch.setattr(
        "token_plan_monitor.ui_tk.settings_account_state._collect_account_form",
        lambda _d: (SimpleNamespace(), SimpleNamespace(), [], None),
    )

    class _NoopThread:
        def __init__(self, **_kw):
            pass

        def start(self) -> None:
            pass

    monkeypatch.setattr("token_plan_monitor.ui_tk.settings_account_state.threading.Thread", _NoopThread)

    sas.test_account_connection(dialog, app)
    token = getattr(dialog, "_plan_test_after", None)
    assert token is not None

    cancelled: list[str] = []
    orig_cancel = tk_root.after_cancel

    def _spy_cancel(tid: str) -> None:
        cancelled.append(tid)
        orig_cancel(tid)

    monkeypatch.setattr(tk_root, "after_cancel", _spy_cancel)
    dialog.close(commit=False)
    assert token in cancelled
    assert dialog._plan_test_after is None
