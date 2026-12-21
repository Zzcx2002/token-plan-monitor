"""Tests for Wave 5A cross-platform product features."""
from __future__ import annotations

import csv
import json
import sys
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from tests.test_macos import fake_cocoa  # noqa: F401

from token_plan_monitor import __version__
from token_plan_monitor.agent.models import AgentPreferences
from token_plan_monitor.core.export import (
    build_redacted_diagnostics,
    export_metered_csv,
    export_metered_json,
    export_plan_history_csv,
    export_plan_history_json,
)
from token_plan_monitor.core.history import HistoryEntry
from token_plan_monitor.core.instance import SingleInstance, default_instance_id
from token_plan_monitor.core.models import (
    Credentials,
    PlanAccountConfig,
    QuotaWindow,
    Settings,
    WidgetPreferences,
)
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredLedgerEvent,
    MeteredPreferences,
    MeteredProxyConfig,
    TokenUsageBreakdown,
)


def test_redacted_diagnostics_contains_summary_and_zero_secrets(tmp_path: Path) -> None:
    storage = Storage(data_dir=tmp_path)
    secret_ak = "AKIASECRETKEY12345"
    secret_sk = "super-secret-sk-98765"
    secret_proxy = "proxy-secret-token-xyz"
    secret_api = "sk-ant-secret-api-key-111"

    settings = Settings(
        provider="volcengine",
        region="cn-beijing",
        refresh_minutes=15,
        accounts=(PlanAccountConfig(account_id="acct-1", label="主力套餐", provider="volcengine", region="cn-beijing"),),
    )
    storage.save_credentials(Credentials(secret_ak, secret_sk), account_id="acct-1")
    metered_prefs = MeteredPreferences(
        accounts=(MeteredAccountConfig(account_id="m-1", label="按量1", provider="volcengine_metered"),),
        proxy=MeteredProxyConfig(enabled=True, port=8765),
    )
    agent_prefs = AgentPreferences(enabled=True, notify_cooldown_seconds=45)

    out = build_redacted_diagnostics(storage, settings, metered_prefs, agent_prefs)
    assert f"Token Plan Monitor v{__version__}" in out
    assert "provider=volcengine" in out
    assert "accounts=1" in out
    assert "proxy_enabled=True" in out
    assert "port=8765" in out
    assert "enabled=True" in out
    assert "cooldown=45s" in out
    assert str(tmp_path) in out
    for secret in (secret_ak, secret_sk, secret_proxy, secret_api):
        assert secret not in out


def test_plan_and_metered_csv_json_exports(tmp_path: Path) -> None:
    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    entries = [
        HistoryEntry(
            queried_at=now,
            account="abcdef012345",
            plan_type="coding_plan",
            windows=(
                QuotaWindow("five_hour", 32.5, used=10.0, quota=100.0, label="pts"),
            ),
        )
    ]
    plan_csv = tmp_path / "plan.csv"
    plan_json = tmp_path / "plan.json"
    assert export_plan_history_csv(entries, plan_csv) == 1
    assert export_plan_history_json(entries, plan_json) == 1

    raw_csv = plan_csv.read_bytes()
    assert raw_csv.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(plan_csv.read_text(encoding="utf-8-sig").splitlines()))
    assert len(rows) == 1
    assert rows[0]["plan_type"] == "coding_plan"
    assert rows[0]["window_kind"] == "five_hour"
    assert rows[0]["used_percent"] == "32.50"

    parsed_plan = json.loads(plan_json.read_text(encoding="utf-8"))
    assert len(parsed_plan) == 1
    assert parsed_plan[0]["account"] == "abcdef012345"

    events = [
        MeteredLedgerEvent(
            event_id="ev-1",
            timestamp=now,
            account_id="m-1",
            provider="openai",
            model="gpt-5",
            usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50),
            estimated_cost=Decimal("0.0123"),
            cache_saved_cost=Decimal("0.0010"),
            currency="USD",
        )
    ]
    m_csv = tmp_path / "metered.csv"
    m_json = tmp_path / "metered.json"
    assert export_metered_csv(events, m_csv) == 1
    assert export_metered_json(events, m_json) == 1
    assert m_csv.read_bytes().startswith(b"\xef\xbb\xbf")
    m_rows = list(csv.DictReader(m_csv.read_text(encoding="utf-8-sig").splitlines()))
    assert m_rows[0]["model"] == "gpt-5"
    assert m_rows[0]["total_tokens"] == "150"
    parsed_m = json.loads(m_json.read_text(encoding="utf-8"))
    assert parsed_m[0]["event_id"] == "ev-1"


def test_widget_preferences_onboarding_dismissed_roundtrip(tmp_path: Path) -> None:
    storage = Storage(data_dir=tmp_path)
    default_prefs = storage.load_widget_preferences()
    assert default_prefs.onboarding_dismissed is False

    updated = WidgetPreferences(onboarding_dismissed=True)
    storage.save_widget_preferences(updated)
    reloaded = storage.load_widget_preferences()
    assert reloaded.onboarding_dismissed is True
    assert WidgetPreferences.from_dict({"onboarding_dismissed": True}).onboarding_dismissed is True

    with pytest.raises(ValueError):
        WidgetPreferences(onboarding_dismissed="yes")  # type: ignore[arg-type]


def test_single_instance_scoped_by_data_dir_and_raise_signal(tmp_path: Path) -> None:
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    assert default_instance_id(dir_a) != default_instance_id(dir_b)

    name = rf"Local\TokenPlanMonitor.Wave5A.{uuid.uuid4().hex}"
    first = SingleInstance(name, lock_dir=dir_a)
    second = SingleInstance(name, lock_dir=dir_a)
    try:
        assert first.acquire() is True
        assert second.acquire() is False
        if sys.platform == "win32":
            assert first.poll_raise_signal() is False
            assert second.signal_existing() is True
            assert first.poll_raise_signal() is True
            assert first.poll_raise_signal() is False
    finally:
        second.release()
        first.release()


def test_macos_main_menu_and_extra_commands(tmp_path: Path, fake_cocoa) -> None:  # noqa: F811
    from token_plan_monitor.macos.window_views import build_macos_main_menu, handle_macos_extra_command

    added: list[tuple[str, str | None, str]] = []

    class FakeItem:
        def __init__(self, title="", action=None, key=""):
            self.title = title
            self.action = action
            self.key = key
            self.submenu = None
            self.target = None
            self.rep = None
            if key:
                added.append((title, action, key))

        def setSubmenu_(self, sub):
            self.submenu = sub

        def setTarget_(self, t):
            self.target = t

        def setRepresentedObject_(self, obj):
            self.rep = obj

    class FakeMenu:
        def __init__(self, title=""):
            self.title = title
            self.items = []

        def addItem_(self, item):
            self.items.append(item)

        def addItemWithTitle_action_keyEquivalent_(self, title, action, key):
            item = FakeItem(title, action, key)
            self.items.append(item)
            added.append((title, action, key))
            return item

    fake_nsmenu = SimpleNamespace(alloc=lambda: SimpleNamespace(init=FakeMenu, initWithTitle_=FakeMenu))
    fake_nsmenuitem = SimpleNamespace(
        alloc=lambda: SimpleNamespace(initWithTitle_action_keyEquivalent_=FakeItem),
        separatorItem=lambda: FakeItem("---"),
    )
    modes: list[str] = []
    exported: list[str] = []
    closed: list[bool] = []
    messages: list[str] = []
    fake_ui = SimpleNamespace(
        actions=object(),
        storage=Storage(data_dir=tmp_path),
        app=SimpleNamespace(
            setMainMenu_=lambda m: setattr(fake_ui, "_menu", m),
            keyWindow=lambda: SimpleNamespace(performClose_=lambda _s: closed.append(True)),
        ),
        set_view_mode=lambda m, animate=True: modes.append(m),
        history_ctrl=SimpleNamespace(export_history=lambda fmt: exported.append(fmt)),
        settings_ctrl=SimpleNamespace(show_form_message=lambda msg, _tone="": messages.append(msg)),
    )

    with patch("token_plan_monitor.macos.window_views.A.NSMenu", fake_nsmenu), patch(
        "token_plan_monitor.macos.window_views.A.NSMenuItem", fake_nsmenuitem
    ):
        build_macos_main_menu(fake_ui)

    keys = {k for _, _, k in added if k}
    assert {"q", "w", ",", "r", "1", "2"}.issubset(keys)

    assert handle_macos_extra_command(fake_ui, "show-history-plan") is True
    assert handle_macos_extra_command(fake_ui, "show-history-metered") is True
    assert modes == ["plan", "metered"]
    assert handle_macos_extra_command(fake_ui, "export-history-csv") is True
    assert handle_macos_extra_command(fake_ui, "export-history-json") is True
    assert exported == ["csv", "json"]
    assert handle_macos_extra_command(fake_ui, "close-active-window") is True
    assert closed == [True]
    assert handle_macos_extra_command(fake_ui, "copy-diagnostics") is True
    assert messages == ["已复制诊断摘要到剪贴板"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_windows_onboarding_and_history_export_and_cooldown(tmp_path: Path) -> None:
    import tkinter as tk

    from token_plan_monitor.ui_tk.history_export import export_history_file
    from token_plan_monitor.ui_tk.settings_agents_page import save_agents_page

    storage = Storage(data_dir=tmp_path)
    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    fake_win = SimpleNamespace(
        window=None,
        view_mode="plan",
        plan=None,
        state=SimpleNamespace(
            history=(HistoryEntry(now, "abcdef012345", "coding_plan", (QuotaWindow("five_hour", 10.0),)),)
        ),
        metered_state=SimpleNamespace(events=()),
    )
    out_csv = tmp_path / "win-plan.csv"
    with patch("token_plan_monitor.ui_tk.history_export.filedialog.asksaveasfilename", return_value=str(out_csv)), patch(
        "token_plan_monitor.ui_tk.history_export.messagebox.showinfo"
    ) as info_mock:
        export_history_file(fake_win, "csv")
    assert out_csv.exists()
    assert info_mock.called

    # Agent cooldown validation & save
    saved_prefs: list[AgentPreferences] = []
    errors: list[tuple[str, str | None]] = []

    class FakeVar:
        def __init__(self, val):
            self._v = val

        def get(self):
            return self._v

    fake_app = SimpleNamespace(
        storage=SimpleNamespace(
            load_agent_preferences=lambda: AgentPreferences(),
            save_agent_preferences=lambda p: saved_prefs.append(p),
        ),
        agent_monitor=SimpleNamespace(update_preferences=lambda _p: None),
        _agent_snapshot=None,
        _render_agents=lambda _s: None,
    )
    from token_plan_monitor.agent.activity import AGENT_CATALOG

    dialog = SimpleNamespace(
        app=fake_app,
        entries={"agent_custom": FakeVar(""), "agent_cooldown": FakeVar("120")},
        agent_enabled_var=FakeVar(True),
        agent_card_var=FakeVar(True),
        agent_island_var=FakeVar(False),
        agent_island_idle_var=FakeVar(False),
        agent_notify_complete_var=FakeVar(True),
        agent_notify_subagent_complete_var=FakeVar(False),
        agent_notify_approval_var=FakeVar(True),
        agent_catalog_vars={entry.agent_id: FakeVar(entry.agent_id == "claude_code") for entry in AGENT_CATALOG},
        _clear_errors=lambda _keys: None,
        _show_validation_error=lambda msg, key=None: errors.append((msg, key)),
        show_form_message=lambda _msg, _tone="": None,
    )
    save_agents_page(dialog)
    assert saved_prefs and saved_prefs[-1].notify_cooldown_seconds == 120

    dialog.entries["agent_cooldown"] = FakeVar("999")
    save_agents_page(dialog)
    assert errors and errors[-1][1] == "agent_cooldown"

    # Onboarding suppression when dismissed or agent-enabled
    from token_plan_monitor.ui_tk.ui import MonitorUI

    fake_tk_ui = SimpleNamespace(
        storage=storage,
        widget=SimpleNamespace(preferences=WidgetPreferences(onboarding_dismissed=False)),
        agent_preferences=AgentPreferences(enabled=True),
        _multi_state=None,
        _state=SimpleNamespace(status="unconfigured"),
        _metered_state=SimpleNamespace(accounts=()),
    )
    storage.save_agent_preferences(AgentPreferences(enabled=True))
    assert MonitorUI._should_auto_open_settings_on_startup(fake_tk_ui) is False
    storage.agents_path.unlink()
    fake_tk_ui.agent_preferences = AgentPreferences(enabled=False)
    assert MonitorUI._should_auto_open_settings_on_startup(fake_tk_ui) is True
    MonitorUI.dismiss_onboarding(fake_tk_ui)
    assert storage.load_widget_preferences().onboarding_dismissed is True
    assert MonitorUI._should_auto_open_settings_on_startup(fake_tk_ui) is False
    assert tk.Text is not None
