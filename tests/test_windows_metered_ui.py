"""Unit & Tk integration tests for Windows v0.4.0 metered & agent UI parity."""
from __future__ import annotations

import sys

import pytest

if sys.platform != "win32":
    pytest.skip("Windows Tk UI tests", allow_module_level=True)
pytest.importorskip("pystray")

import json  # noqa: E402
import tkinter as tk  # noqa: E402
from datetime import UTC, datetime  # noqa: E402
from decimal import Decimal  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession  # noqa: E402
from token_plan_monitor.core.appearance import DARK, LIGHT  # noqa: E402
from token_plan_monitor.core.models import MonitorViewState  # noqa: E402
from token_plan_monitor.core.storage import Storage  # noqa: E402
from token_plan_monitor.metered.alerts import MeteredAlertEvent  # noqa: E402
from token_plan_monitor.metered.models import (  # noqa: E402
    DailyCostBucket,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredViewState,
    TokenUsageBreakdown,
)
from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow, _plan_island_rows  # noqa: E402
from token_plan_monitor.ui_tk.desktop_widget import DesktopWidget  # noqa: E402
from token_plan_monitor.ui_tk.history_view import HistoryWindow  # noqa: E402
from token_plan_monitor.ui_tk.metered_views import (  # noqa: E402
    MeteredChartCanvas,
)
from token_plan_monitor.ui_tk.ui import MonitorUI  # noqa: E402


def _linear(channel: int) -> float:
    v = channel / 255.0
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _luminance(hex_color: str) -> float:
    raw = hex_color.lstrip("#")
    r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    return 0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(b)


def _contrast(fg: str, bg: str) -> float:
    l1, l2 = _luminance(fg), _luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


class _MemKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.data.pop((service, username), None)


def _sample_metered_state(*, proxy_running: bool = True) -> MeteredViewState:
    cfg = MeteredAccountConfig(
        account_id="ds-main",
        provider="deepseek",
        label="DeepSeek",
        enabled=True,
        currency="CNY",
        daily_budget=Decimal("20"),
        proxy_inject_key=True,
    )
    acct_state = MeteredAccountState(
        config=cfg,
        status="ok",
        balance=MeteredBalance(currency="CNY", total_available=Decimal("128.50")),
        today_cost=Decimal("4.20"),
        month_cost=Decimal("52.10"),
        today_usage=TokenUsageBreakdown(input_tokens=12000, cache_read_tokens=8000, output_tokens=3000),
    )
    today_key = datetime.now(UTC).astimezone().strftime("%Y-%m-%d")
    bucket = DailyCostBucket(
        date=today_key,
        account_id="ds-main",
        currency="CNY",
        official_cost=Decimal("4.20"),
        primary_cost=Decimal("4.20"),
        status="official",
        usage=TokenUsageBreakdown(input_tokens=12000, cache_read_tokens=8000, output_tokens=3000),
    )
    event = MeteredLedgerEvent(
        event_id="evt-1",
        timestamp=datetime.now(UTC),
        account_id="ds-main",
        provider="deepseek",
        source="local_proxy",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=1000, cache_read_tokens=500, output_tokens=200),
        estimated_cost=Decimal("0.02"),
        cache_saved_cost=Decimal("0.005"),
        currency="CNY",
    )
    return MeteredViewState(
        accounts=(acct_state,),
        daily_buckets=(bucket,),
        events=(event,),
        proxy_running=proxy_running,
        proxy_port=18765,
    )


def _make_ui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk) -> MonitorUI:
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui.UsageMonitor", MagicMock())
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui.tk.Tk", lambda: tk_root)
    monkeypatch.setattr(tk_root, "destroy", lambda: None)
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    monitor = MagicMock()
    monitor.get_state.return_value = MonitorViewState(status="unconfigured")
    agent_monitor = MagicMock()
    agent_monitor.get_snapshot.return_value = AgentActivitySnapshot()
    metered_monitor = MagicMock()
    metered_monitor.get_state.return_value = MeteredViewState()
    metered_monitor.get_proxy_token.return_value = "tok-local-123"
    ui = MonitorUI(monitor, storage, agent_monitor=agent_monitor, metered_monitor=metered_monitor)
    return ui


def test_metered_tokens_meet_wcag_contrast() -> None:
    keys = (
        "metered_official",
        "metered_estimate",
        "metered_cache",
        "metered_reasoning",
        "metered_points",
    )
    for theme in (LIGHT, DARK):
        for key in keys:
            fg = theme.colors[key]
            assert _contrast(fg, theme.colors["card"]) >= 4.5, f"{theme.name} {key} on card"
            assert _contrast(fg, theme.colors[f"{key}_tint"]) >= 4.5, f"{theme.name} {key} on tint"


def test_monitor_ui_metered_lifecycle_and_mode_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    ui = _make_ui(tmp_path, monkeypatch, tk_root)
    try:
        ui.metered_monitor.get_proxy_token.return_value = "tok-local-123"
        ui._render_metered(_sample_metered_state())
        assert ui._metered_state.accounts
        ui.set_view_mode("metered")
        assert ui.view_mode == "metered"
        ui._create_popup()
        ui._render_popup()
        assert ui.plan_label.cget("text") == "按量用量监控"
        # Notification formatting path
        fake_icon = MagicMock()
        ui.icon = fake_icon
        ui.tray_ctrl._notify_metered(
            MeteredAlertEvent(
                "daily_budget_80", "ds-main", "DeepSeek", "deepseek", "CNY",
                Decimal("18"), Decimal("20"),
            )
        )
        ui.events_ctrl._process_events()
        fake_icon.notify.assert_called_once()
    finally:
        ui.shutdown()


def test_settings_five_tabs_metered_save_and_claude_proxy_button(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    ui = _make_ui(tmp_path, monkeypatch, tk_root)
    try:
        ui._metered_state = _sample_metered_state(proxy_running=True)
        # Old hook without SubagentStart/SubagentStop triggers upgrade prompt
        from token_plan_monitor.agent.hooks import CLAUDE_HOOK_MARKER
        claude_settings = tmp_path / "claude_settings.json"
        claude_settings.write_text(
            json.dumps({
                "hooks": {
                    "PreToolUse": [{"hooks": [{"type": "command", "command": f"python -m token_plan_monitor agent-hook --marker {CLAUDE_HOOK_MARKER}"}]}]
                }
            }),
            encoding="utf-8",
        )
        ui.claude_paths_override = (claude_settings, tmp_path / ".claude.json")
        ui.open_settings("metered")
        dlg = ui._settings_dialog
        assert dlg is not None
        assert dlg.metered_panel is not None
        assert "升级 Hook" in dlg.agent_install_hook_btn.cget("text")

        # Create and save a DeepSeek metered account
        dlg.metered_panel.build(override_provider="deepseek", creating_new=True)
        dlg.metered_panel.entries["m_id"].delete(0, "end")
        dlg.metered_panel.entries["m_id"].insert(0, "ds-test")
        dlg.metered_panel.entries["m_label"].delete(0, "end")
        dlg.metered_panel.entries["m_label"].insert(0, "DeepSeek Test")
        dlg.metered_panel.entries["m_api_key"].insert(0, "sk-test-123456")
        dlg.metered_panel.save()
        saved = ui.storage.load_metered_preferences()
        assert any(a.account_id == "ds-test" for a in saved.accounts)
        assert ui.storage.load_metered_secret("ds-test", "api_key") == "sk-test-123456"

        # Switch to Claude Code tab and fill metered proxy
        dlg.show_page("claude")
        assert dlg.claude_panel is not None
        dlg.claude_panel._fill_metered_proxy()
        assert "http://127.0.0.1:18765/p/ds-main" in dlg.claude_panel.entries["base_url"].get()
        assert dlg.claude_panel.entries["api_key"].get() == "tok-local-123"
    finally:
        ui.shutdown()


def test_desktop_widget_dual_mode_and_unconfigured_click(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    settings_called = []
    modes_chosen = []
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    widget = DesktopWidget(
        tk_root,
        storage,
        on_open=lambda: None,
        on_refresh=lambda: None,
        on_settings=lambda: settings_called.append(True),
        on_exit=lambda: None,
        on_preferences_changed=lambda: None,
        on_mode_change=lambda m: modes_chosen.append(m),
        colors=LIGHT.colors,
        font_family="Segoe UI",
    )
    try:
        widget.window.geometry("320x168+20+20")
        widget.window.update_idletasks()
        widget.set_metered_state(_sample_metered_state(), "metered")
        widget.card.draw()
        assert widget.card.mode_hit(0, 0) is None
        # Clicking unconfigured card in plan mode opens settings
        widget.set_metered_state(_sample_metered_state(), "plan")
        widget._press = (10, 10, 20, 20)
        widget._dragged = False
        widget._mode_press = None
        widget._on_release(tk.Event())
        assert settings_called == [True]
    finally:
        widget.close()


def test_history_window_metered_modes_and_charts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    ui = _make_ui(tmp_path, monkeypatch, tk_root)
    try:
        ui._metered_state = _sample_metered_state()
        ui.view_mode = "metered"
        hw = HistoryWindow(ui)
        win = hw.open(MonitorViewState(status="unconfigured"))
        win.update_idletasks()
        hw._laid_out = True
        for metric in ("cost", "tokens", "cache_rate"):
            hw.metered_metric = metric
            hw.render_metered(ui._metered_state)
            assert f"metered-{metric}" in hw.charts
            assert isinstance(hw.charts[f"metered-{metric}"], MeteredChartCanvas)
        hw.close()
    finally:
        ui.shutdown()


def test_agent_island_expand_and_plan_rows(tk_root: tk.Tk) -> None:
    now = datetime.now(UTC)
    parent = AgentSession(
        agent_id="claude_code", label="Claude Code",
        phase="running", source="hook", session_key="p1",
        detail="Editing", started_at=now, updated_at=now,
    )
    sub = AgentSession(
        agent_id="claude_code", label="Claude Code",
        phase="running", source="hook", session_key="s1",
        detail="Searching", started_at=now, updated_at=now,
        is_subagent=True, parent_session_id="p1", subagent_id="s1", subagent_type="Explore",
    )
    snap = AgentActivitySnapshot(sessions=(parent, sub))
    from token_plan_monitor.agent.presentation import group_agent_sessions
    groups = group_agent_sessions(snap)
    rows, overflow = _plan_island_rows(groups, 6)
    assert len(rows) == 2 and overflow == 0

    opened, settings = [], []
    island = AgentIslandWindow(
        tk_root, colors=LIGHT.colors, font_family="Segoe UI",
        on_open=lambda: opened.append(True),
        on_save_position=lambda _x, _y: None,
        on_open_settings=lambda: settings.append(True),
    )
    try:
        island.update_state(snap, enabled=True, show_idle=False)
        assert island._visible
        island._expanded = True
        island._redraw()
        assert "details" in island._action_rects
        assert "settings" in island._action_rects
        island.set_theme(DARK.colors)
    finally:
        island.close()


def test_agent_island_symmetric_morph_and_subagent_hierarchy(tk_root: tk.Tk, monkeypatch) -> None:
    import token_plan_monitor.ui_tk.agent_island as mod
    from token_plan_monitor.ui_tk import motion as motion_tk

    now = datetime.now(UTC)
    parent = AgentSession(
        agent_id="claude_code", label="Claude Code",
        phase="running", source="hook", session_key="p1",
        detail="Editing", started_at=now, updated_at=now,
    )
    sub = AgentSession(
        agent_id="claude_code", label="Claude Code",
        phase="running", source="hook", session_key="s1",
        detail="Searching", started_at=now, updated_at=now,
        is_subagent=True, parent_session_id="p1", subagent_id="s1", subagent_type="Explore",
    )
    orphan = AgentSession(
        agent_id="antigravity", label="Antigravity",
        phase="waiting_approval", source="session_log", session_key="o1",
        detail="Run command", started_at=now, updated_at=now,
        is_subagent=True, parent_session_id="missing", subagent_id="o1", subagent_type="Researcher",
    )
    snap = AgentActivitySnapshot(sessions=(parent, sub, orphan))

    region_calls: list[tuple[int | None, int | None, int]] = []

    def _capture_region(win, radius, *, width=None, height=None, redraw=True):
        region_calls.append((width, height, radius))

    monkeypatch.setattr(mod, "set_rounded_region", _capture_region)
    monkeypatch.setattr(mod, "window_work_area", lambda _w: (0, 0, 1920, 1080))
    motion_tk.set_reduced_motion_override(False)
    island = AgentIslandWindow(
        tk_root, colors=LIGHT.colors, font_family="Segoe UI",
        on_open=lambda: None,
        on_save_position=lambda _x, _y: None,
        initial_pos=(700, 40),
        on_open_settings=lambda: None,
    )
    try:
        island.update_state(snap, enabled=True, show_idle=False)
        compact_w, compact_h = island._current_size
        anchor_cx = 700 + compact_w / 2.0

        island._set_expanded(True)
        # Frame 0 must NOT wipe _morph_from_size
        assert island._morph_from_size == (compact_w, compact_h)
        assert island._anchor_cx == pytest.approx(anchor_cx, abs=1.0)
        assert island._anchor_top == 40

        geoms: list[tuple[int, int, int, int]] = []
        orig_geom = island.window.geometry

        def _rec_geom(spec=None):
            if spec and "x" in spec and "+" in spec:
                wh, xy = spec.split("+", 1)
                gw, gh = (int(v) for v in wh.split("x"))
                gx, gy = (int(v) for v in xy.split("+"))
                geoms.append((gw, gh, gx, gy))
            return orig_geom(spec) if spec is not None else orig_geom()

        monkeypatch.setattr(island.window, "geometry", _rec_geom)
        for p in (0.25, 0.5, 0.75, 1.0):
            if p == 1.0:
                island._morph_anim.stop()
            island._on_morph_frame(p)
            if p == 0.25:
                assert "details" not in island._action_rects
                assert "settings" not in island._action_rects

        assert len(geoms) == 4
        widths = [g[0] for g in geoms]
        assert widths == sorted(widths)
        assert widths[-1] > compact_w
        for gw, _gh, gx, gy in geoms:
            assert gy == 40
            assert abs((gx + gw / 2.0) - anchor_cx) <= 1.0
        # Explicit dimensions passed to set_rounded_region on last frame
        assert region_calls[-1][0] == geoms[-1][0]
        assert region_calls[-1][1] == geoms[-1][1]
        # 2 running indicators (3 wave bars each = 6) + 2 waiting_approval phase icons
        assert len(island._wave_bars) == 6
        assert len(island._icon_images) >= 2
        assert "details" in island._action_rects
        assert "settings" in island._action_rects
    finally:
        motion_tk.set_reduced_motion_override(None)
        island.close()


def test_claude_field_mapping_and_metered_refresh_button_state():
    from types import SimpleNamespace

    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.ui_tk.quota_card_plans import card_is_refreshing
    from token_plan_monitor.ui_tk.settings_claude_page import _CLAUDE_FIELD_TO_ENTRY

    assert _CLAUDE_FIELD_TO_ENTRY["model"] == "claude_model"
    assert _CLAUDE_FIELD_TO_ENTRY["auto_model"] == "claude_auto_model"
    assert _CLAUDE_FIELD_TO_ENTRY["subagent_model"] == "claude_subagent_model"

    obj = SimpleNamespace(
        view_mode="metered",
        metered_state=MeteredViewState(is_refreshing=True),
        state=MonitorViewState(is_refreshing=False),
    )
    assert card_is_refreshing(obj) is True
    obj.metered_state = MeteredViewState(is_refreshing=False)
    assert card_is_refreshing(obj) is False
