"""Targeted tests for Wave 3B Windows UI polish & incremental rendering."""
from __future__ import annotations

import sys
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

if sys.platform != "win32":
    pytest.skip("Windows Tk GUI", allow_module_level=True)
pytest.importorskip("pystray")

import tkinter as tk  # noqa: E402

from tests.tk_test_helpers import canvas_text_items  # noqa: E402

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession  # noqa: E402
from token_plan_monitor.core.appearance import resolve_theme  # noqa: E402
from token_plan_monitor.core.models import PLAN_TYPES, MonitorViewState, QuotaWindow, UsageSnapshot  # noqa: E402
from token_plan_monitor.core.plan_profiles import MultiPlanViewState  # noqa: E402
from token_plan_monitor.metered.models import (  # noqa: E402
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredViewState,
    ModelCostSummary,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.presentation import format_metered_model_row_meta  # noqa: E402
from token_plan_monitor.ui_tk.card_hover import CardHoverPreview  # noqa: E402
from token_plan_monitor.ui_tk.popup_agents import render_popup_agents  # noqa: E402
from token_plan_monitor.ui_tk.popup_agents_rows import _PHASE_PHOTO_CACHE, cached_phase_photo  # noqa: E402
from token_plan_monitor.ui_tk.popup_menu import FloatingMenu, MenuAction, MenuSeparator  # noqa: E402
from token_plan_monitor.ui_tk.popup_metered import (  # noqa: E402
    _breakdown_bar_mode,
    _pick_proxy_banner_account,
)
from token_plan_monitor.ui_tk.popup_plans_overview import render_all_plans_overview  # noqa: E402
from token_plan_monitor.ui_tk.quota_card import QuotaCard  # noqa: E402
from token_plan_monitor.ui_tk.quota_card_plans import draw_stacked_plans  # noqa: E402
from token_plan_monitor.ui_tk.tk_containers import ScrollableBody  # noqa: E402
from token_plan_monitor.ui_tk.tk_controls import SegmentedBar, Tooltip  # noqa: E402
from token_plan_monitor.ui_tk.tk_select import FluentSelect  # noqa: E402
from token_plan_monitor.ui_tk.win32_display import dpi_scale, load_win32_dll  # noqa: E402
from token_plan_monitor.ui_tk.window_chrome import WindowChrome  # noqa: E402


def _make_plan_state(target_id: str, label: str, *, used_pct: float = 25.0, status: str = "ok", cached: bool = False) -> MonitorViewState:
    now = datetime.now(UTC)
    snap = UsageSnapshot(
        plan_type=PLAN_TYPES[0],
        windows=(QuotaWindow(kind="five_hour", label="5 小时", used_percent=used_pct, reset_at=now),),
        queried_at=now,
    )
    return MonitorViewState(
        provider="volcengine",
        account_label=label,
        account_id=target_id,
        target_id=target_id,
        status=status,
        snapshot=snap,
        snapshot_from_cache=cached,
    )


def test_load_win32_dll_configures_once_and_dpi_scale_uses_get_dpi_for_window(tk_root) -> None:
    mock_u32 = MagicMock()
    mock_u32.GetAncestor.return_value = 1234
    mock_u32.GetDpiForWindow.return_value = 144
    mock_windll = SimpleNamespace(user32=mock_u32)
    with patch("token_plan_monitor.ui_tk.win32_display.ctypes.windll", mock_windll):
        dll1 = load_win32_dll("user32")
        assert getattr(dll1, "_tpm_win32_configured", None) is True
        assert dll1.GetDpiForWindow.restype is not None
        scale = dpi_scale(tk_root)
        assert scale == pytest.approx(1.5)


def test_window_chrome_propagates_wm_dpichanged(tk_root) -> None:
    win = tk.Toplevel(tk_root)
    win.withdraw()
    colors = resolve_theme("light").colors
    dpi_calls: list[int] = []
    disp_calls: list[str] = []
    chrome = WindowChrome(
        win,
        "Test",
        colors,
        "Segoe UI",
        lambda: None,
        on_display_change=lambda: disp_calls.append("disp"),
        on_dpi_change=lambda d: dpi_calls.append(d),
    )
    chrome._wndproc(0, 0x02E0, (192 << 16) | 192, 0)
    win.update_idletasks()
    assert chrome._dpi == 192
    assert dpi_calls == [192]
    assert disp_calls == ["disp"]
    win.destroy()


def test_segmented_bar_adapts_to_narrow_width_and_tooltip_checks_viewable(tk_root) -> None:
    colors = resolve_theme("light").colors
    items = [(f"p{i}", f"超长套餐名称_{i}") for i in range(5)]
    bar = SegmentedBar(tk_root, colors, "Segoe UI", items, proportional=True)
    bar.pack()
    bar._on_configure(SimpleNamespace(width=320))
    assert bar._total_w == 320
    assert len(bar._segments) == 5
    assert bar._segments[-1][2] <= 320

    tip = Tooltip(bar, "提示", lambda: colors)
    tip._show()
    assert tip.window is None  # root is withdrawn -> not viewable


def test_scrollable_body_clamps_yview_when_content_shrinks(tk_root) -> None:
    colors = resolve_theme("light").colors
    body = ScrollableBody(tk_root, colors)
    body.canvas = MagicMock()
    body.canvas.winfo_height.return_value = 300
    body.canvas.yview.return_value = (0.7, 1.0)
    body.content = MagicMock()
    body.content.winfo_reqheight.return_value = 500
    body._show_overlay_bar = MagicMock()
    with patch.object(body, "winfo_viewable", return_value=True):
        body._update_scrollbar()
    # max_first = 1 - 300/500 = 0.4
    body.canvas.yview_moveto.assert_called_once()
    assert body.canvas.yview_moveto.call_args[0][0] == pytest.approx(0.4)


def test_fluent_select_closes_popover_on_values_configure(tk_root) -> None:
    colors = resolve_theme("light").colors
    sel = FluentSelect(tk_root, colors, "Segoe UI", values=("A", "B"))
    fake_pop = MagicMock()
    fake_pop._closed = False
    sel._popover = fake_pop
    sel.configure(values=("C", "D"))
    fake_pop.close.assert_called_once()


def test_floating_menu_clamps_tall_menu_preserving_danger_exit(tk_root) -> None:
    colors = resolve_theme("light").colors
    entries = [MenuAction("打开详细用量", primary=True)]
    entries.extend(MenuAction(f"中间项 {i}") for i in range(25))
    entries.append(MenuSeparator())
    entries.append(MenuAction("退出", danger=True))
    menu = FloatingMenu(tk_root, colors=colors, font_family="Segoe UI", items=entries)
    _w, h = menu._measure_layout(has_icons=False, max_height=220)
    assert h <= 220
    labels = [e.label for e in menu._visible_items if isinstance(e, MenuAction)]
    assert "打开详细用量" in labels
    assert "退出" in labels


def test_popup_plans_overview_reconciles_in_place(tk_root) -> None:
    colors = resolve_theme("light").colors
    frame = tk.ttk.Frame(tk_root)
    app = SimpleNamespace(
        colors=colors,
        font_family="Segoe UI",
        all_plans_frame=frame,
        px=lambda n: n,
    )
    s1 = _make_plan_state("t1", "Plan 1", used_pct=20.0)
    s2 = _make_plan_state("t2", "Plan 2", used_pct=40.0)
    multi1 = MultiPlanViewState(items=(s1, s2), active_target_id="t1", overview_mode="all")
    render_all_plans_overview(app, multi1, quota_style="default", on_focus_plan=lambda _tid: None)
    cards_before = [c for _tid, c in app._all_plan_cards]
    assert len(cards_before) == 2

    s1_upd = _make_plan_state("t1", "Plan 1", used_pct=55.0)
    multi2 = MultiPlanViewState(items=(s1_upd, s2), active_target_id="t2", overview_mode="all")
    render_all_plans_overview(app, multi2, quota_style="default", on_focus_plan=lambda _tid: None)
    cards_after = [c for _tid, c in app._all_plan_cards]
    assert cards_after == cards_before


def test_popup_metered_helpers_and_zero_cost_token_fallback() -> None:
    from token_plan_monitor.metered.log_reader import LOCAL_LOG_ACCOUNT_IDS

    local_id = next(iter(LOCAL_LOG_ACCOUNT_IDS))
    local_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id=local_id, provider="deepseek", label="Local", enabled=True)
    )
    proxy_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id="api_1", provider="deepseek", label="API 1", enabled=True)
    )
    state = MeteredViewState(accounts=(local_acct, proxy_acct))
    picked = _pick_proxy_banner_account(state)
    assert picked is not None
    assert picked.config.account_id == "api_1"

    m1 = ModelCostSummary(
        model="claude-3-5",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=200),
        cost=Decimal("0"),
        currency="USD",
        has_unpriced=True,
    )
    assert format_metered_model_row_meta(m1, precise=True).endswith("未配置单价")
    m2 = ModelCostSummary(
        model="claude-3-7",
        usage=TokenUsageBreakdown(input_tokens=50, output_tokens=50),
        cost=Decimal("0.0042"),
        currency="USD",
    )
    assert "0.0042" in format_metered_model_row_meta(m2, precise=True)
    assert _breakdown_bar_mode((m1,)) == "tokens"
    assert _breakdown_bar_mode((m2,)) == "cost"


def test_popup_agents_renders_all_orphans_and_shares_phase_cache(tk_root) -> None:
    colors = resolve_theme("light").colors
    rows_frame = tk.ttk.Frame(tk_root)
    panel = tk.ttk.Frame(tk_root)
    now = datetime.now(UTC)
    sub1 = AgentSession(
        session_key="sub1", agent_id="claude", label="Sub 1", phase="running", source="hook",
        started_at=now, updated_at=now, is_subagent=True, parent_session_id="missing_p",
    )
    sub2 = AgentSession(
        session_key="sub2", agent_id="claude", label="Sub 2", phase="running", source="hook",
        started_at=now, updated_at=now, is_subagent=True, parent_session_id="missing_p",
    )
    snap = AgentActivitySnapshot(sessions=(sub1, sub2))
    app = SimpleNamespace(
        colors=colors,
        font_family="Segoe UI",
        agent_panel=panel,
        agent_rows_frame=rows_frame,
        agent_status_pill=None,
        agent_preferences=SimpleNamespace(enabled=True),
        _agent_snapshot=snap,
        collapsed_agent_groups=set(),
        popup=None,
        px=lambda n: n,
    )
    render_popup_agents(app)
    group_boxes = list(app._agent_group_widgets.values())
    assert len(group_boxes) == 1
    # Orphan group box should contain 2 RoundedPanel cards (one per orphan subagent)
    assert len(group_boxes[0][1].winfo_children()) == 2

    p1 = cached_phase_photo(tk_root, "running", 9, colors["accent"], colors["card"])
    p2 = cached_phase_photo(tk_root, "running", 9, colors["accent"], colors["card"])
    assert p1 is p2
    assert len(_PHASE_PHOTO_CACHE) >= 1


def test_stacked_plans_sliding_window_and_empty_metered_consistency(tk_root) -> None:
    colors = resolve_theme("light").colors
    items = tuple(_make_plan_state(f"t{i}", f"Plan {i}", status="stale" if i == 4 else "ok", cached=(i == 4)) for i in range(5))
    multi = MultiPlanViewState(items=items, active_target_id="t4", overview_mode="all")
    card = QuotaCard(tk_root, colors, "Segoe UI")
    card.configure(width=340, height=220)
    card._pill_images = []
    card._progress_images = []
    card._slot_images = []
    card.display = SimpleNamespace(updated="刚刚")
    draw_stacked_plans(card, 340, 220, 14, 16, multi, show_agent_strip=False, show_updated=True)
    shown_ids = [tid for _rect, tid in card._plan_row_rects]
    assert len(shown_ids) == 4
    assert "t4" in shown_ids

    # Consistent empty metered state on QuotaCard and CardHoverPreview
    card.pack()
    tk_root.update_idletasks()
    card.view_mode = "metered"
    card.metered_state = MeteredViewState()
    card.draw()
    texts = [txt for _item, txt in canvas_text_items(card)]
    assert "在「按量」设置页添加 API 账号" in texts

    preview = CardHoverPreview(tk_root, colors, "Segoe UI")
    c = tk.Canvas(tk_root)
    from token_plan_monitor.ui_tk.card_hover import _RenderPayload
    payload = _RenderPayload(
        state=items[0],
        display=SimpleNamespace(readings=(), status="数据正常", tone="ok", updated="刚刚"),
        anchor_rect=(0, 0, 340, 220),
        work_area=(0, 0, 1920, 1080),
        agent_snapshot=None,
        metered_state=MeteredViewState(),
        multi_state=None,
        view_mode="metered",
    )
    preview._render(c, payload)
    hover_texts = [txt for _item, txt in canvas_text_items(c)]
    assert "在「按量」设置页添加 API 账号" in hover_texts
