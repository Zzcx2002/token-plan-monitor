"""Wave 4C tests for cross-module helper deduplication, overlay utils, and tray cleanup."""
from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from token_plan_monitor.agent import log_parsers
from token_plan_monitor.core import atomic_io, storage
from token_plan_monitor.core.appearance import LIGHT
from token_plan_monitor.core.models import ConfigurationError, validate_region
from token_plan_monitor.metered import monitor as metered_monitor
from token_plan_monitor.metered import storage as metered_storage
from token_plan_monitor.metered.models import MeteredLedgerEvent, TokenUsageBreakdown


def test_backup_corrupt_json_shared_by_core_and_metered(tmp_path: Path) -> None:
    corrupt = tmp_path / "broken.json"
    corrupt.write_text("{bad json", encoding="utf-8")

    atomic_io.backup_corrupt_json(corrupt)

    assert not corrupt.exists()
    assert (tmp_path / "broken.json.bak").read_text(encoding="utf-8") == "{bad json"
    assert not hasattr(storage.Storage, "_backup_corrupt_json")
    assert not hasattr(metered_storage.MeteredStorageMixin, "_backup_corrupt_metered_json")

    st = storage.Storage(data_dir=tmp_path)
    st.metered_path.write_text("{corrupt", encoding="utf-8")
    prefs = st.load_metered_preferences()
    assert prefs is not None
    assert (tmp_path / "metered.json.bak").is_file()


def test_event_rank_is_public_and_reused() -> None:
    assert metered_monitor.event_rank is metered_storage.event_rank
    assert not hasattr(metered_storage, "_event_rank")
    assert not hasattr(metered_monitor, "_event_rank")

    ev_log = MeteredLedgerEvent(
        event_id="e1",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        account_id="a1",
        provider="deepseek",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5),
        estimated_cost=None,
        cache_saved_cost=None,
        currency="CNY",
        source="local_log",
    )
    ev_proxy = MeteredLedgerEvent(
        event_id="e1",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        account_id="a1",
        provider="deepseek",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5),
        estimated_cost=None,
        cache_saved_cost=None,
        currency="CNY",
        source="local_proxy",
    )
    assert metered_storage.event_rank(ev_proxy) > metered_storage.event_rank(ev_log)


def test_log_parsers_reuses_datetime_from_iso() -> None:
    ts = log_parsers._extract_record_timestamp({"timestamp": "2026-03-01T12:34:56Z"})
    assert ts == datetime(2026, 3, 1, 12, 34, 56, tzinfo=UTC)
    assert log_parsers._extract_record_timestamp({"timestamp": "not-a-date"}) is None
    assert log_parsers._extract_record_timestamp({"createdAt": "2026-03-01T12:34:56"}) is None


def test_validate_region_delegates_and_preserves_configuration_error() -> None:
    assert validate_region("volcengine", " cn-beijing ") == "cn-beijing"
    assert validate_region("antigravity", "local") == "local"
    with pytest.raises(ConfigurationError, match="字符串"):
        validate_region("volcengine", 123)
    with pytest.raises(ConfigurationError, match="格式无效"):
        validate_region("volcengine", "bad")
    with pytest.raises(ConfigurationError, match="阿里云百炼"):
        validate_region("bailian", "us-east-1")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_app_icon_path_reused_and_tray_menu_builder_removed() -> None:
    from token_plan_monitor.ui_tk import ui, ui_theme, ui_tray

    assert "APP_ICON_PATH" not in ui.__dict__
    assert ui_theme.APP_ICON_PATH.name == "app.ico"
    assert not hasattr(ui_tray.TrayController, "_create_tray_menu")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_outside_dismiss_watcher_dismisses_on_outside_click() -> None:
    from token_plan_monitor.ui_tk import overlay_utils
    dismissed: list[bool] = []
    scheduled: list[tuple[int, object]] = []
    fake_scheduler = SimpleNamespace(
        after=lambda ms, fn: (scheduled.append((ms, fn)) or "after-1"),
        after_cancel=lambda _tok: None,
    )
    keys = {0x01: 0}
    cursor = [10, 10]

    class _FakeU32:
        def GetAsyncKeyState(self, vk: int) -> int:
            val = keys.get(vk, 0)
            keys[vk] = val & ~0x0001
            return val

        def GetForegroundWindow(self) -> int:
            return 0x100

        def GetCursorPos(self, pt_ref) -> int:
            pt_ref._obj.x, pt_ref._obj.y = cursor
            return 1

    watcher = overlay_utils.OutsideDismissWatcher(
        fake_scheduler,
        on_dismiss=lambda: dismissed.append(True),
        bounds_fn=lambda: (100, 100, 200, 200),
        api_provider=lambda: _FakeU32(),
    )
    watcher.start(hwnd=0x100, enable_win32=True)
    keys[0x01] = 0x0001
    watcher.poll()
    assert dismissed == [True]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_hover_tooltip_shared_across_ui_views(tk_root) -> None:
    from token_plan_monitor.ui_tk import (
        history_chart_view,
        metered_chart_view,
        metered_views,
        overlay_utils,
        popup_menu,
        tk_controls,
        tk_select_popover,
    )

    root = tk_root
    colors = LIGHT.colors
    tip = overlay_utils.HoverTooltip(root)
    win = tip.show(
        ("Header", "Detail"),
        colors=colors,
        scale=1.0,
        header_font=("Segoe UI", 9, "bold"),
        detail_font=("Segoe UI", 9),
        anchor_x=50,
        anchor_y=50,
        fade_ms=0,
        use_effects=False,
    )
    assert win is not None and win.winfo_exists()
    assert len(tip.labels) == 2
    tip.hide()
    assert tip.window is None

    # Verify consumers wire HoverTooltip instances
    assert hasattr(tk_controls.Tooltip(root, "hello", lambda: colors), "_hover_tip")
    hc = history_chart_view.HistoryChart(root, colors, "Segoe UI")
    assert isinstance(hc._hover_tip, overlay_utils.HoverTooltip)
    mc = metered_chart_view.MeteredChartCanvas(root, colors, "Segoe UI")
    assert isinstance(mc._hover_tip, overlay_utils.HoverTooltip)
    sb = metered_views.StackedBreakdownBar(root, colors, "Segoe UI")
    assert isinstance(sb._hover_tip, overlay_utils.HoverTooltip)
    assert popup_menu.FloatingMenu is not None
    assert tk_select_popover._SelectPopover is not None
