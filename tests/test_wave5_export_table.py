"""Targeted tests for Wave 5A export atomicity, filter-aware export, and history table UX."""
from __future__ import annotations

import csv
import json
import tkinter as tk
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from tests.test_macos import fake_cocoa  # noqa: F401

from token_plan_monitor.core import export as export_mod
from token_plan_monitor.core.export import (
    _csv_cell,
    export_metered_csv,
    export_metered_json,
    export_plan_history_csv,
    export_plan_history_json,
    filter_metered_events,
    filter_plan_history_entries,
)
from token_plan_monitor.core.history import HistoryEntry
from token_plan_monitor.core.history_chart import ChartBucketRow, ChartGeometry
from token_plan_monitor.core.models import QuotaWindow
from token_plan_monitor.metered.chart import MeteredChartGeometry, MeteredChartTableRow
from token_plan_monitor.metered.models import MeteredLedgerEvent, TokenUsageBreakdown
from token_plan_monitor.ui_tk import history_export
from token_plan_monitor.ui_tk.history_metered import build_metered_table
from token_plan_monitor.ui_tk.history_table import (
    build_history_kpi_row,
    build_plan_table,
    configure_treeview_style,
)
from token_plan_monitor.ui_tk.history_tree import (
    copy_selected_treeview_rows,
    sort_treeview_column,
)
from token_plan_monitor.ui_tk.tk_widgets import RoundedPanel


def _sample_entries(now: datetime) -> list[HistoryEntry]:
    return [
        HistoryEntry(
            queried_at=now - timedelta(hours=2),
            account="abcdef012345",
            plan_type="coding_plan",
            windows=(
                QuotaWindow("five_hour", 25.0, used=25.0, quota=100.0),
                QuotaWindow("weekly", 10.0, used=10.0, quota=100.0),
            ),
        ),
        HistoryEntry(
            queried_at=now - timedelta(days=3),
            account="abcdef012345",
            plan_type="coding_plan",
            windows=(QuotaWindow("five_hour", 55.0, used=55.0, quota=100.0),),
        ),
        HistoryEntry(
            queried_at=now - timedelta(hours=1),
            account="abcdef012345",
            plan_type="agent_plan",
            windows=(QuotaWindow("five_hour", 80.0),),
        ),
    ]


def _sample_events(now: datetime) -> list[MeteredLedgerEvent]:
    return [
        MeteredLedgerEvent(
            event_id="ev-1",
            timestamp=now - timedelta(hours=1),
            account_id="m-1",
            provider="openai",
            model="gpt-5",
            usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50),
            estimated_cost=Decimal("0.01"),
            cache_saved_cost=Decimal("0"),
            currency="USD",
        ),
        MeteredLedgerEvent(
            event_id="ev-2",
            timestamp=now - timedelta(days=5),
            account_id="m-1",
            provider="openai",
            model="gpt-5",
            usage=TokenUsageBreakdown(input_tokens=200, output_tokens=100),
            estimated_cost=Decimal("0.02"),
            cache_saved_cost=Decimal("0"),
            currency="USD",
        ),
        MeteredLedgerEvent(
            event_id="ev-3",
            timestamp=now - timedelta(hours=2),
            account_id="m-2",
            provider="anthropic",
            model="claude",
            usage=TokenUsageBreakdown(input_tokens=300, output_tokens=150),
            estimated_cost=Decimal("0.03"),
            cache_saved_cost=Decimal("0"),
            currency="USD",
        ),
    ]


# ---------------------------------------------------------------------------
# 1. core/export.py: atomic_write_text & _csv_cell whitespace formula guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("=SUM(A1)", "'=SUM(A1)"),
        (" =SUM(A1)", "' =SUM(A1)"),
        ("\n=1+1", "'\n=1+1"),
        ("\t+cmd", "'\t+cmd"),
        ("  -2+3", "'  -2+3"),
        (" @calc", "' @calc"),
        ("   ", "   "),
        ("normal-text", "normal-text"),
        (42, 42),
    ],
)
def test_csv_cell_neutralizes_leading_whitespace_formulas(raw, expected) -> None:
    assert _csv_cell(raw) == expected


def test_all_exports_use_atomic_write_text(tmp_path: Path) -> None:
    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    entries = [
        HistoryEntry(
            queried_at=now,
            account="abcdef012345",
            plan_type="coding_plan",
            windows=(QuotaWindow("five_hour", 30.0, label="=cmd"),),
        )
    ]
    ev = _sample_events(now)[0]
    events = [
        MeteredLedgerEvent(
            event_id=ev.event_id,
            timestamp=ev.timestamp,
            account_id=ev.account_id,
            provider=ev.provider,
            model=" =SUM(A1)",
            usage=ev.usage,
            estimated_cost=ev.estimated_cost,
            cache_saved_cost=ev.cache_saved_cost,
            currency=ev.currency,
        )
    ]

    calls: list[Path] = []
    orig_atomic = export_mod.atomic_write_text

    def _spy(path: Path, text: str, **kwargs):
        calls.append(Path(path))
        return orig_atomic(path, text, **kwargs)

    with patch.object(export_mod, "atomic_write_text", side_effect=_spy):
        p_csv = tmp_path / "plan.csv"
        p_json = tmp_path / "plan.json"
        m_csv = tmp_path / "metered.csv"
        m_json = tmp_path / "metered.json"

        assert export_plan_history_csv(entries, p_csv) == 1
        assert export_plan_history_json(entries, p_json) == 1
        assert export_metered_csv(events, m_csv) == 1
        assert export_metered_json(events, m_json) == 1

    assert calls == [p_csv, p_json, m_csv, m_json]
    assert p_csv.read_bytes().startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(p_csv.read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0]["label"] == "'=cmd"
    m_rows = list(csv.DictReader(m_csv.read_text(encoding="utf-8-sig").splitlines()))
    assert m_rows[0]["model"] == "'=SUM(A1)"
    assert len(json.loads(p_json.read_text(encoding="utf-8"))) == 1
    assert len(json.loads(m_json.read_text(encoding="utf-8"))) == 1


def test_filter_helpers_respect_range_kind_plan_and_account() -> None:
    now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    entries = _sample_entries(now)

    filtered_24h = filter_plan_history_entries(
        entries, range_key="24h", kind="five_hour", plan_type="coding_plan", now=now
    )
    assert len(filtered_24h) == 1
    assert [w.kind for w in filtered_24h[0].windows] == ["five_hour"]

    filtered_7d = filter_plan_history_entries(
        entries, range_key="7d", kind="five_hour", plan_type="coding_plan", now=now
    )
    assert len(filtered_7d) == 2

    events = _sample_events(now)
    m_24h_m1 = filter_metered_events(events, range_key="24h", account_id="m-1", now=now)
    assert [e.event_id for e in m_24h_m1] == ["ev-1"]

    m_7d_all = filter_metered_events(events, range_key="7d", account_id=None, now=now)
    assert [e.event_id for e in m_7d_all] == ["ev-1", "ev-2", "ev-3"]


# ---------------------------------------------------------------------------
# 2. Filter-aware export & empty-state button disabling (Tk & macOS)
# ---------------------------------------------------------------------------


def test_tk_export_filters_disables_and_guards_empty(tmp_path: Path) -> None:
    now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    entries = _sample_entries(now)
    csv_btn = MagicMock()
    json_btn = MagicMock()
    win = SimpleNamespace(
        window=MagicMock(),
        view_mode="plan",
        range_key="24h",
        plan="coding_plan",
        kind="five_hour",
        chart_end=now,
        state=SimpleNamespace(history=entries),
        metered_state=SimpleNamespace(events=_sample_events(now)),
        metered_account="m-1",
        export_csv_button=csv_btn,
        export_json_button=json_btn,
    )

    assert history_export.update_export_buttons(win) is True
    csv_btn.configure.assert_called_with(state="normal")
    json_btn.configure.assert_called_with(state="normal")

    out_json = tmp_path / "filtered_plan.json"
    with (
        patch.object(history_export.filedialog, "asksaveasfilename", return_value=str(out_json)),
        patch.object(history_export.messagebox, "showinfo"),
    ):
        history_export.export_history_file(win, "json")

    exported = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(exported) == 1
    assert exported[0]["plan_type"] == "coding_plan"
    assert [w["kind"] for w in exported[0]["windows"]] == ["five_hour"]

    # Switch to empty filtered set (e.g. non-existent plan) -> buttons disabled & dialog not opened
    win.plan = "nonexistent_plan"
    assert history_export.update_export_buttons(win) is False
    csv_btn.configure.assert_called_with(state="disabled")
    json_btn.configure.assert_called_with(state="disabled")

    with patch.object(history_export.filedialog, "asksaveasfilename") as mock_dlg:
        history_export.export_history_file(win, "csv")
    mock_dlg.assert_not_called()


def test_macos_export_filters_disables_and_guards_empty(tmp_path: Path, fake_cocoa) -> None:  # noqa: F811
    from token_plan_monitor.macos import history_window as mac_hw
    from token_plan_monitor.macos.history_window import HistoryWindowController

    now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    ctrl = HistoryWindowController.__new__(HistoryWindowController)
    object.__setattr__(ctrl, "_ui", ctrl)
    ctrl.view_mode = "metered"
    ctrl.history_range = "24h"
    ctrl.history_end = now
    ctrl.metered_history_account = "m-1"
    ctrl.metered_state = SimpleNamespace(events=_sample_events(now))
    ctrl.state = SimpleNamespace(history=_sample_entries(now))
    ctrl.history_export_csv_button = MagicMock()
    ctrl.history_export_json_button = MagicMock()

    assert ctrl._update_export_buttons() is True
    ctrl.history_export_csv_button.setEnabled_.assert_called_with(True)
    ctrl.history_export_json_button.setEnabled_.assert_called_with(True)

    out_csv = tmp_path / "macos_metered.csv"
    panel = MagicMock()
    panel.runModal.return_value = getattr(mac_hw.A, "NSModalResponseOK", 1)
    url = MagicMock()
    url.path.return_value = str(out_csv)
    panel.URL.return_value = url

    save_panel_cls = MagicMock()
    save_panel_cls.savePanel.return_value = panel
    with (
        patch("token_plan_monitor.macos.history_window.A.NSSavePanel", save_panel_cls),
        patch("token_plan_monitor.macos.history_window.alert"),
    ):
        ctrl.export_history("csv")

    rows = list(csv.DictReader(out_csv.read_text(encoding="utf-8-sig").splitlines()))
    assert [r["event_id"] for r in rows] == ["ev-1"]

    # Empty metered account -> disabled and NSSavePanel never opened
    ctrl.metered_history_account = "missing"
    assert ctrl._update_export_buttons() is False
    ctrl.history_export_csv_button.setEnabled_.assert_called_with(False)
    ctrl.history_export_json_button.setEnabled_.assert_called_with(False)

    save_panel_cls_empty = MagicMock()
    with patch("token_plan_monitor.macos.history_window.A.NSSavePanel", save_panel_cls_empty):
        ctrl.export_history("json")
    save_panel_cls_empty.savePanel.assert_not_called()


# ---------------------------------------------------------------------------
# 3. History tables: click-to-sort, Ctrl+C copy, and no monkey-patched set_theme
# ---------------------------------------------------------------------------


def test_plan_table_sort_copy_and_clean_kpi_theme(tk_root: tk.Tk) -> None:
    root = tk_root
    frame = tk.Frame(root)
    frame.pack()
    try:
        colors = {
            "surface": "#ffffff",
            "card": "#f8f9fa",
            "text": "#111111",
            "border": "#dddddd",
            "hover": "#eeeeee",
            "info_surface": "#e6f0ff",
            "hud_slot": "#f0f2f5",
        }
        app = SimpleNamespace(
            colors=colors,
            font_family="Segoe UI",
            px=lambda v: v,
        )
        win = SimpleNamespace(
            app=app,
            window=root,
            doc=root,
            table=None,
            _kpi_labels=[],
            view_mode="plan",
            range_key="24h",
            plan="coding_plan",
            kind="five_hour",
            chart_end=datetime(2026, 5, 10, 12, 0, tzinfo=UTC),
            state=SimpleNamespace(history=[]),
        )
        t0 = datetime(2026, 5, 10, 10, 0, tzinfo=UTC)
        samples = (
            ChartBucketRow(t0, 40.0, 100.0, 40.0, 0),
            ChartBucketRow(t0 + timedelta(minutes=10), 10.0, 100.0, 10.0, 0),
            ChartBucketRow(t0 + timedelta(minutes=20), 75.0, 100.0, 75.0, 0),
        )
        geom = ChartGeometry(
            kind="five_hour",
            range_key="24h",
            range_start=t0,
            range_end=t0 + timedelta(hours=1),
            plot_width=320.0,
            plot_height=160.0,
            cycles=(),
            samples=samples,
            sample_xs=(),
            rows=samples,
            y_ticks=(),
            x_ticks=(),
            reset_marks=(),
            reset_count=0,
            threshold_percent=10,
            threshold_y=0.0,
            latest=None,
            sample_count=len(samples),
            has_absolute=True,
            empty_reason=None,
        )
        build_plan_table(win, frame, geom, "tokens")
        tree = win.table
        assert tree is not None

        # Sort ascending by percent -> 10.0%, 40.0%, 75.0%
        sort_treeview_column(tree, "percent")
        pcts_asc = [tree.set(iid, "percent") for iid in tree.get_children("")]
        assert pcts_asc == ["10.0%", "40.0%", "75.0%"]
        assert tree.heading("percent", "text").endswith("▲")

        # Toggle descending -> 75.0%, 40.0%, 10.0%
        sort_treeview_column(tree, "percent")
        pcts_desc = [tree.set(iid, "percent") for iid in tree.get_children("")]
        assert pcts_desc == ["75.0%", "40.0%", "10.0%"]
        assert tree.heading("percent", "text").endswith("▼")

        # Select two rows and copy to clipboard
        children = tree.get_children("")
        tree.selection_set(children[:2])
        copied = copy_selected_treeview_rows(tree)
        assert "\n" in copied
        assert root.clipboard_get() == copied
        assert "<Control-Key-c>" in tree.bind()

        # Verify build_history_kpi_row does NOT monkey-patch RoundedPanel.set_theme
        kpi_summary = SimpleNamespace(remaining_percent=25.0, peak_used_percent=75.0, peak_is_warning=False, reset_count=1)
        build_history_kpi_row(frame, kpi_summary, colors, app.px, kpi_labels=win._kpi_labels)
        rounded_panels: list[RoundedPanel] = []

        def _collect(node: tk.Misc) -> None:
            for ch in node.winfo_children():
                if isinstance(ch, RoundedPanel):
                    rounded_panels.append(ch)
                _collect(ch)

        _collect(frame)
        assert rounded_panels
        for panel in rounded_panels:
            assert panel.set_theme.__func__ is RoundedPanel.set_theme
        assert len(win._kpi_labels) == 6
        colors["hud_slot"] = "#abcdef"
        configure_treeview_style(win)
        assert str(win._kpi_labels[0].cget("background")) == "#abcdef"
    finally:
        frame.destroy()


def test_metered_table_sort_and_copy(tk_root: tk.Tk) -> None:
    root = tk_root
    frame = tk.Frame(root)
    frame.pack()
    try:
        app = SimpleNamespace(
            colors={
                "surface": "#ffffff",
                "card": "#f8f9fa",
                "text": "#111111",
                "border": "#dddddd",
                "hover": "#eeeeee",
                "info_surface": "#e6f0ff",
            },
            font_family="Segoe UI",
            px=lambda v: v,
        )
        win = SimpleNamespace(app=app, table=None)
        geom = MeteredChartGeometry(
            metric_key="cost",
            range_key="7d",
            plot_width=320.0,
            plot_height=160.0,
            currency="USD",
            rows=(
                MeteredChartTableRow("05-01", "OpenAI", "$1.50", "12.0K", "10.0%"),
                MeteredChartTableRow("05-02", "Anthropic", "$0.25", "1.5M", "45.0%"),
                MeteredChartTableRow("05-03", "Volc", "$3.00", "800", "—"),
            ),
        )
        build_metered_table(win, frame, geom)
        tree = win.table
        assert tree is not None

        sort_treeview_column(tree, "cost")
        costs = [tree.set(iid, "cost") for iid in tree.get_children("")]
        assert costs == ["$0.25", "$1.50", "$3.00"]

        sort_treeview_column(tree, "tokens")
        tokens = [tree.set(iid, "tokens") for iid in tree.get_children("")]
        assert tokens == ["800", "12.0K", "1.5M"]

        first_iid = tree.get_children("")[0]
        tree.selection_set((first_iid,))
        copied = copy_selected_treeview_rows(tree)
        assert copied == "05-03\tVolc\t$3.00\t800\t—"
        assert root.clipboard_get() == copied

        # Missing ("—") rows stay pinned at the bottom in both ascending and descending sorts.
        sort_treeview_column(tree, "cache")
        assert [tree.set(iid, "cache") for iid in tree.get_children("")] == ["10.0%", "45.0%", "—"]
        sort_treeview_column(tree, "cache")
        assert [tree.set(iid, "cache") for iid in tree.get_children("")] == ["45.0%", "10.0%", "—"]
        assert isinstance(next(iter(tree._sort_keys.values()))["cost"], float)
    finally:
        frame.destroy()


def test_parse_sort_key_strips_approx_sign_and_negative_currency() -> None:
    from token_plan_monitor.ui_tk.history_tree import _parse_sort_key

    assert _parse_sort_key("≈¥12.50") == (0, 12.5, "")
    assert _parse_sort_key("-¥12.50") == (0, -12.5, "")
    assert _parse_sort_key("+1.2k") == (0, 1200.0, "")
    assert _parse_sort_key("~ $3.4M") == (0, 3_400_000.0, "")
    assert _parse_sort_key("—") == (1, 0.0, "")
