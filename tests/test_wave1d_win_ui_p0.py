"""Regression tests for Wave 1D Windows UI P0 fixes."""
from __future__ import annotations

import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("Windows Tk GUI", allow_module_level=True)
pytest.importorskip("pystray")

from token_plan_monitor.core.appearance import AppearancePreferences  # noqa: E402
from token_plan_monitor.core.models import AlertSettings, MonitorViewState, Settings  # noqa: E402
from token_plan_monitor.metered.models import MeteredViewState  # noqa: E402
from token_plan_monitor.ui_tk.history_view import HistoryWindow  # noqa: E402
from token_plan_monitor.ui_tk.settings_view import SettingsDialog  # noqa: E402
from token_plan_monitor.ui_tk.ui_popup import PopupController  # noqa: E402
from token_plan_monitor.ui_tk.ui_tray import TrayController  # noqa: E402


def _make_settings_dialog_stub(*, theme_mode: str = "light") -> tuple[SettingsDialog, MagicMock]:
    app = SimpleNamespace(
        theme_mode=theme_mode,
        quota_style="default",
        card_plan_mode="single",
        _closing=False,
        popup=None,
        settings_window=None,
        settings_body=None,
        _settings_dialog=None,
        storage=MagicMock(),
        monitor=MagicMock(),
        theme_ctrl=SimpleNamespace(_set_theme=MagicMock(), _set_quota_style=MagicMock()),
        set_card_plan_mode=MagicMock(),
        px=lambda v: v,
    )
    app.storage.load_settings.return_value = Settings()
    dialog = SettingsDialog(app)
    return dialog, app


def test_show_validation_error_skips_scroll_for_unrendered_field():
    dialog, _ = _make_settings_dialog_stub()
    dialog.window = MagicMock()
    dialog._fit = MagicMock()
    dialog.show_form_message = MagicMock()
    dialog.entries = {}

    dialog._show_validation_error("Secret key invalid", field="secret_key")

    dialog.show_form_message.assert_called_once_with("Secret key invalid")
    dialog._fit.assert_called_once()
    dialog.window.update_idletasks.assert_not_called()


def test_settings_close_reverts_uncommitted_theme_even_when_commit_true():
    dialog, app = _make_settings_dialog_stub(theme_mode="light")
    dialog.original_mode = "light"
    dialog._appearance_committed = False
    app.theme_mode = "dark"  # Simulated live preview without saving Preferences

    dialog.close(commit=True)

    app.theme_ctrl._set_theme.assert_called_once_with("light")


def test_settings_save_preferences_commits_appearance_and_delegates_settings_to_monitor():
    dialog, app = _make_settings_dialog_stub(theme_mode="light")
    dialog.settings = Settings(refresh_minutes=5, alert=AlertSettings(enabled=True, threshold_percent=80, notify_on_reset=True))
    dialog.original_mode = "light"
    dialog._appearance_committed = False
    dialog._clear_errors = MagicMock()
    dialog.show_form_message = MagicMock()
    dialog.entries = {
        "refresh": SimpleNamespace(get=lambda: "10"),
        "alert_threshold": SimpleNamespace(get=lambda: "75"),
    }
    dialog.alert_enabled = SimpleNamespace(get=lambda: True)
    dialog.alert_reset = SimpleNamespace(get=lambda: False)
    dialog.quota_style_var = SimpleNamespace(get=lambda: "default")
    dialog.card_plan_mode_var = SimpleNamespace(get=lambda: "single")

    # Simulate live theme preview before saving Preferences
    app.theme_mode = "dark"
    dialog._save_preferences()

    app.storage.save_settings.assert_not_called()
    app.monitor.update_preferences.assert_called_once()
    saved_settings = app.monitor.update_preferences.call_args.args[0]
    assert saved_settings.refresh_minutes == 10
    assert saved_settings.alert == AlertSettings(enabled=True, threshold_percent=75, notify_on_reset=False)
    app.storage.save_appearance.assert_called_once_with(AppearancePreferences("dark", "default", "single"))
    assert dialog._appearance_committed is True

    dialog.close(commit=True)
    app.theme_ctrl._set_theme.assert_not_called()


def test_tray_primary_quota_action_metered_modes():
    ui = SimpleNamespace(
        view_mode="metered",
        _metered_state=MeteredViewState(accounts=()),
        _state=MonitorViewState(),
        _display=SimpleNamespace(action="立即刷新", command="refresh", action_enabled=True),
    )
    tray = TrayController(ui)

    # 0 metered accounts -> configure action
    assert tray._primary_quota_action() == ("配置按量 API", "settings", True)

    acct = SimpleNamespace(account_id="m1")
    # Metered accounts exist, idle
    ui._metered_state = MeteredViewState(accounts=(acct,), is_refreshing=False)
    assert tray._primary_quota_action() == ("刷新按量数据", "refresh", True)

    # Metered accounts exist, refreshing
    ui._metered_state = MeteredViewState(accounts=(acct,), is_refreshing=True)
    assert tray._primary_quota_action() == ("刷新中…", "refresh", False)


def test_popup_quota_action_metered_opens_settings_when_no_accounts():
    ui = SimpleNamespace(
        view_mode="metered",
        _metered_state=MeteredViewState(accounts=()),
        metered_monitor=MagicMock(),
        open_settings=MagicMock(),
    )
    popup = PopupController(ui)

    popup._quota_action()
    ui.open_settings.assert_called_once_with("metered")
    ui.metered_monitor.request_refresh.assert_not_called()

    ui.open_settings.reset_mock()
    acct = SimpleNamespace(account_id="m1")
    ui._metered_state = MeteredViewState(accounts=(acct,))
    popup._quota_action()
    ui.metered_monitor.request_refresh.assert_called_once_with()
    ui.open_settings.assert_not_called()


def test_history_view_metered_refreshes_chart_end_and_tracks_proxy_error():
    app = SimpleNamespace(theme=SimpleNamespace(name="light"))
    hw = HistoryWindow(app)
    stale_end = datetime(2020, 1, 1, tzinfo=UTC)
    hw.chart_end = stale_end
    hw.view_mode = "metered"
    hw._laid_out = True
    hw.window = MagicMock()
    hw.window.winfo_exists.return_value = True
    hw.render_metered_filters = MagicMock()
    hw._rebuild_document = MagicMock()

    state1 = MeteredViewState(revision=1, proxy_error=None)
    hw.render_metered(state1)
    assert hw.chart_end > stale_end
    assert hw.chart_end.tzinfo == UTC

    hw.chart_end = stale_end
    hw._sync_filters_and_render()
    assert hw.chart_end > stale_end

    sig_ok = hw._render_signature(400.0)
    hw.metered_state = MeteredViewState(revision=1, proxy_error="Port 9090 in use")
    sig_err = hw._render_signature(400.0)
    assert sig_ok != sig_err
