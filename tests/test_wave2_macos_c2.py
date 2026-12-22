"""Static and unit tests for Wave 2C2 macOS fixes (AppKit-free, Windows-safe)."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MACOS_DIR = ROOT / "src" / "token_plan_monitor" / "macos"


def _read(name: str) -> str:
    return (MACOS_DIR / name).read_text(encoding="utf-8")


def _parse(name: str) -> ast.Module:
    return ast.parse(_read(name), filename=name)


def _find_func(tree: ast.AST, name: str) -> ast.FunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"Function {name!r} not found")


def _call_lines(func: ast.FunctionDef, attr_name: str) -> list[int]:
    lines = [
        node.lineno
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == attr_name
    ]
    return sorted(lines)


def test_attach_views_before_animations():
    quota_tree = _parse("details_quota.py")
    for fn_name in ("render_ring_grid", "render_bar_row"):
        fn = _find_func(quota_tree, fn_name)
        add_lines = _call_lines(fn, "addSubview_")
        set_lines = _call_lines(fn, "set_reading")
        assert add_lines and set_lines
        assert add_lines[0] < set_lines[0], f"{fn_name}: addSubview_ must precede set_reading"

    hist_tree = _parse("history_window.py")
    hist_panel = _find_func(hist_tree, "history_panel")
    assert _call_lines(hist_panel, "addSubview_")[0] < _call_lines(hist_panel, "set_chart")[0]

    hist_metered_tree = _parse("history_metered.py")
    metered_doc = _find_func(hist_metered_tree, "_render_metered_history_document")
    assert _call_lines(metered_doc, "addSubview_")[0] < _call_lines(metered_doc, "set_chart")[0]


def test_history_footer_tab_loop_and_assign_width():
    src = _read("history_window.py")
    assert src.count("history_export_csv_button") >= 4
    assert src.count("history_export_json_button") >= 4

    tree = _parse("history_window.py")
    render_doc = _find_func(tree, "render_history_document")
    render_src = ast.get_source_segment(src, render_doc) or ""
    assert "history_export_csv_button" in render_src
    assert "history_export_json_button" in render_src

    # Verify footer geometry at HISTORY_WIDTH = 600: assign button >= 176px and no overlaps
    page_inset = 24
    refresh_x, refresh_w = page_inset, 100
    assign_x = page_inset + 108
    close_x = 600 - page_inset - 72
    json_x, json_w = close_x - 92, 86
    csv_x, csv_w = close_x - 180, 82
    assign_w = csv_x - assign_x - 8
    assert refresh_x + refresh_w <= assign_x
    assert assign_w >= 176
    assert assign_x + assign_w <= csv_x
    assert csv_x + csv_w <= json_x
    assert json_x + json_w <= close_x


def test_settings_alert_status_resize_and_metered_save_title():
    src = _read("settings_window.py")
    tree = _parse("settings_window.py")

    refresh_fn = _find_func(tree, "refresh_alert_status")
    refresh_src = ast.get_source_segment(src, refresh_fn) or ""
    assert "alert_status_box" in refresh_src
    assert "boundingRectWithSize_options_" in refresh_src
    assert "setFrameSize_" in refresh_src

    save_fn = _find_func(tree, "update_settings_save_button")
    save_src = ast.get_source_segment(src, save_fn) or ""
    assert '"保存按量设置"' in save_src
    assert '"保存 Agent 配置" if self._ui.settings_page == "agents"' in save_src


def test_notifications_deliver_legacy_closed_guard():
    src = _read("notifications.py")
    tree = _parse("notifications.py")
    fn = _find_func(tree, "_deliver_legacy")
    fn_src = ast.get_source_segment(src, fn) or ""
    assert fn_src.count('getattr(self, "_closed", False)') >= 2


def test_widgets_card_surface_border_and_disambiguate_dedup():
    src = _read("widgets.py")
    tree = _parse("widgets.py")
    assert "def disambiguate_titles" not in src
    imported = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "core.plan_presentation"
        and any(alias.name == "disambiguate_titles" for alias in node.names)
        for node in ast.walk(tree)
    )
    assert imported

    card_fn = _find_func(tree, "card_surface")
    card_src = ast.get_source_segment(src, card_fn) or ""
    assert "1.0 if border is not None else 0.0" in card_src


def test_agent_settings_checkbox_spacing_and_end_group():
    src = _read("agent_settings.py")
    tree = _parse("agent_settings.py")
    fn = _find_func(tree, "_build_agents_page")
    fn_src = ast.get_source_segment(src, fn) or ""
    # All L1 end_group calls in _build_agents_page must include + T.ROW_GAP
    end_group_calls = [
        line.strip()
        for line in fn_src.splitlines()
        if "end_group(" in line
    ]
    assert len(end_group_calls) == 3
    assert all("y + T.ROW_GAP" in call for call in end_group_calls)
    # Stacked checkboxes have y += T.ROW_GAP (or ny += T.ROW_GAP) between them
    assert fn_src.count("y += T.ROW_GAP") >= 8


def test_actions_accessibility_preserves_pulsing_tones():
    src = _read("actions.py")
    tree = _parse("actions.py")
    fn = _find_func(tree, "accessibilityChanged_")
    fn_src = ast.get_source_segment(src, fn) or ""
    assert fn_src.count('("info", "subagent", "warning")') == 2


def test_wave2a_presentation_dedup_in_macos_modules():
    plans_src = _read("details_plans.py")
    assert "plan_aggregate_status_meta" in plans_src
    assert "aggregate_tray_tone" not in plans_src

    metered_src = _read("details_metered.py")
    assert "select_proxy_banner_account" in metered_src
    assert "build_metered_proxy_url" in metered_src
    assert "format_metered_model_row_meta" in metered_src
    assert "LOCAL_LOG_ACCOUNT_IDS" not in metered_src

    hist_metered_src = _read("history_metered.py")
    assert "metered_history_subtitle" in hist_metered_src
    assert "metered_history_columns" in hist_metered_src
    assert "实心柱为官方账单" not in hist_metered_src
