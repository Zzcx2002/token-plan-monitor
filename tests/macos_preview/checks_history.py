"""History window & chart layer smoke checks."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import AppKit as A
import Foundation as F

from token_plan_monitor.core.history_chart import Y_AXIS_WIDTH, build_chart, x_scale
from token_plan_monitor.core.presentation import format_datetime, history_table_time
from token_plan_monitor.macos.ui import HISTORY_HEIGHT, HISTORY_MIN_HEIGHT, HISTORY_WIDTH

from .assertions import (
    assert_history_width,
    capture,
    collect_texts,
    history_table_view,
    layer_names,
)
from .fixtures import states


def check_history_window(ui, artifacts):
    # --- History window: charts built by the real pure rules ---
    ui.render(states()["history_agent"])
    ui.command("history")
    assert ui.history is not None and ui.history.isVisible()
    assert ui.history.title().endswith("用量历史")
    assert any(str(i.title()) == "用量历史" for i in ui.make_menu().itemArray())
    assert not any(str(i.title()) == "用量历史"
                   for i in ui.make_menu(include_details=False).itemArray())
    assert ui.history_range_control.selectedSegment() == 0
    assert ui.history_range == "24h"
    ui.history_kind_control.keyDown_(SimpleNamespace(
        charactersIgnoringModifiers=lambda: A.NSRightArrowFunctionKey))
    assert set(ui._history_charts) == {"weekly"}
    ui.history_kind_control.keyDown_(SimpleNamespace(
        charactersIgnoringModifiers=lambda: A.NSLeftArrowFunctionKey))
    assert set(ui._history_charts) == {"five_hour"}
    chart = ui._history_charts["five_hour"]
    geometry = ui._history_geometries["five_hour"]
    history_now = ui.history_end
    assert geometry == build_chart(
        ui.state.history, "five_hour", now=history_now, range_key="24h",
        plot_width=chart.frame().size.width - Y_AXIS_WIDTH,
        alert_threshold_percent=ui.state.alert_threshold_percent, plan_type="agent_plan")
    assert len(geometry.cycles) >= 2, "36h of sawtooth must cut cycles"
    names = layer_names(chart)
    assert sum(1 for n in names if n.startswith("series-")) == len(geometry.cycles)
    assert sum(1 for n in names if n.startswith("area-")) == len(geometry.cycles)
    assert {"grid-0", "grid-50", "grid-100", "threshold",
            "endpoint", "crosshair"} <= set(names)
    crosshair = next(layer for layer in chart.chart_layers()
                     if str(layer.name()) == "crosshair")
    assert crosshair.isHidden()
    assert "5 小时" in chart.accessibilityLabel()
    ui.history.displayIfNeeded()
    capture(ui.history, artifacts / "history-agent.png")

    sample = geometry.samples[len(geometry.samples) // 2]
    x = x_scale(sample.queried_at, geometry.range_start,
                geometry.range_end, geometry.plot_width)
    lines = chart.tooltip_lines_at(x)
    assert lines[0].startswith("剩余") and f"已用 {sample.used_percent:.1f}%" in lines[0]
    assert any("AFP" in line for line in lines)
    assert chart.tooltip_lines_at(x - 0.1)[0] == lines[0]
    assert chart.tooltip_lines_at(-1) is None
    chart.show_tooltip_at(x)
    assert not crosshair.isHidden()
    assert chart._tooltip is not None
    chart.hide_tooltip()
    assert crosshair.isHidden() and chart._tooltip is None

    ui.history_range_control.setSelectedSegment_(3)
    ui.command("history-range")
    assert ui.history_range == "90d"
    g90 = ui._history_geometries["five_hour"]
    assert g90.range_end - g90.range_start == timedelta(days=90)
    assert len(g90.x_ticks) == 7
    assert ui._history_charts["five_hour"].tooltip_lines_at(0) is None
    assert len(g90.rows) <= (int(g90.plot_width / 2) + 1) * len(g90.cycles)
    ui.history.displayIfNeeded()
    capture(ui.history, artifacts / "history-agent-90d.png")
    ui.history_range_control.setSelectedSegment_(0)
    ui.command("history-range")

    ui.command("history-table:five_hour")
    assert "five_hour" in ui.history_table_expanded
    table = history_table_view(ui, "five_hour")
    assert table is not None
    g = ui._history_geometries["five_hour"]
    assert table.numberOfRows() == g.sample_count
    assert len(table.tableColumns()) == 4
    source = table.dataSource()
    assert source.tableView_objectValueForTableColumn_row_(
        table, table.tableColumns()[0], 0) == history_table_time(g.rows[0].queried_at)
    assert source.tableView_objectValueForTableColumn_row_(
        table, table.tableColumns()[1], 0) == f"{100 - g.latest.used_percent:.1f}%"
    ui.history.displayIfNeeded()
    capture(ui.history, artifacts / "history-agent-table.png")
    ui.command("history-table:five_hour")
    assert history_table_view(ui, "five_hour") is None

    ui.render(states()["history_percent_only"])
    assert set(ui._history_charts) == {"monthly"}
    po = ui._history_geometries["monthly"]
    po_chart = ui._history_charts["monthly"]
    assert not po.has_absolute
    s = po.samples[-1]
    px = x_scale(s.queried_at, po.range_start, po.range_end, po.plot_width)
    po_lines = po_chart.tooltip_lines_at(px)
    assert len(po_lines) == 2
    assert all("额度" not in line and "AFP" not in line for line in po_lines)
    ui.command("history-table:monthly")
    po_table = history_table_view(ui, "monthly")
    assert po_table is not None and len(po_table.tableColumns()) == 3
    ui.command("history-table:monthly")
    ui.history.displayIfNeeded()
    capture(ui.history, artifacts / "history-percent-only.png")

    offline = states()["history_agent"]
    rows = offline.history[-3:]
    failed_at = rows[-1].queried_at + timedelta(minutes=15)
    ui.render(replace(offline, snapshot=None, history=rows, status="error",
                      error="离线", last_attempt_at=failed_at))
    assert set(ui._history_charts) == {"five_hour"}
    assert "最近查询失败：离线" in collect_texts(ui.history_scroll.documentView())
    assert format_datetime(rows[-1].queried_at) in ui.history_context.stringValue()
    ui.toggle_history_table("five_hour")
    assert history_table_view(ui, "five_hour").numberOfRows() == 3
    capture(ui.history, artifacts / "history-offline.png")
    ui.toggle_history_table("five_hour")

    ui.render(states()["history_empty"])
    assert ui._history_charts == {}
    assert any("尚无历史记录" in t
               for t in collect_texts(ui.history_scroll.documentView()))
    ui.history.displayIfNeeded()
    capture(ui.history, artifacts / "history-empty.png")
    ui.render(states()["history_thin"])
    assert any("记录不足" in t
               for t in collect_texts(ui.history_scroll.documentView()))
    assert set(ui._history_charts) == {"five_hour"}
    ui.render(states()["unconfigured"])
    assert any("请先连接账号" in t
               for t in collect_texts(ui.history_scroll.documentView()))

    ui.render(states()["history_agent"])
    ui.toggle_history_table("five_hour")
    ui.history_scroll.contentView().scrollToPoint_(F.NSMakePoint(0, 100))
    ui.render(states()["history_agent"])
    assert ui.history_scroll.contentView().bounds().origin.y == 100
    ui.history.setContentSize_(F.NSMakeSize(720, 640))
    ui.layout_history()
    ui.render_history_document()
    assert_history_width(ui)
    ui.history.setContentSize_(F.NSMakeSize(HISTORY_WIDTH, HISTORY_MIN_HEIGHT))
    ui.layout_history()
    ui.render_history_document()
    assert_history_width(ui)
    footer = ui.history_footer.frame()
    assert footer.origin.y + footer.size.height <= ui.history_root.bounds().size.height
    assert footer.origin.y >= (ui.history_scroll.frame().origin.y
                               + ui.history_scroll.frame().size.height)
    ui.history.setContentSize_(F.NSMakeSize(HISTORY_WIDTH, HISTORY_HEIGHT))
    ui.layout_history()
    ui.render_history_document()
    assert_history_width(ui)
    ui.render(replace(states()["history_agent"], is_refreshing=True))
    assert set(ui._history_charts) == {"five_hour"}, "refresh must hold, not blank"
    assert ui.history_refresh_button.title() == "正在刷新…"
    assert not ui.history_refresh_button.isEnabled()

    assert not ui.actions.windowShouldClose_(ui.history)
    assert not ui.history.isVisible()
    ui.command("history")
    assert ui.history.isVisible()
    ui.history.orderOut_(None)
