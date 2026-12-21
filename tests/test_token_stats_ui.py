"""Headless Tk tests for TokenStatsView, widgets, navigation, and Agent Island linkage."""
from __future__ import annotations

import sys
import tkinter as tk
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from token_plan_monitor.core.appearance import DARK, LIGHT
from token_plan_monitor.metered.log_line_parsers import (
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
)
from token_plan_monitor.metered.models import (
    MeteredLedgerEvent,
    MeteredViewState,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.token_stats import (
    build_token_island_summary,
)
from token_plan_monitor.ui_tk import agent_island_controller as island_ctrl
from token_plan_monitor.ui_tk import motion as motion_tk
from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow
from token_plan_monitor.ui_tk.agent_island_tokens import collapsed_token_suffix
from token_plan_monitor.ui_tk.tk_containers import SegmentedBar
from token_plan_monitor.ui_tk.tk_select import FluentSelect
from token_plan_monitor.ui_tk.token_stats_view import TokenStatsView
from token_plan_monitor.ui_tk.ui_lifecycle import open_token_stats_view


def _make_state(now: datetime) -> MeteredViewState:
    events = (
        MeteredLedgerEvent(
            event_id="e1",
            timestamp=now - timedelta(seconds=5),
            account_id=CLAUDE_LOG_ACCOUNT_ID,
            provider="anthropic",
            model="claude-sonnet-4-20250514",
            usage=TokenUsageBreakdown(
                input_tokens=1200,
                output_tokens=450,
                cache_read_tokens=3000,
                cache_write_tokens=500,
                requests=2,
            ),
            estimated_cost=Decimal("0.01"),
            cache_saved_cost=Decimal("0.005"),
            currency="USD",
            source="local_log",
        ),
        MeteredLedgerEvent(
            event_id="e2",
            timestamp=now - timedelta(minutes=10),
            account_id=CODEX_LOG_ACCOUNT_ID,
            provider="openai",
            model="gpt-5-codex",
            usage=TokenUsageBreakdown(
                input_tokens=800,
                output_tokens=300,
                reasoning_tokens=120,
                cache_read_tokens=400,
                requests=1,
            ),
            estimated_cost=Decimal("0.008"),
            cache_saved_cost=Decimal("0.001"),
            currency="USD",
            source="local_log",
        ),
    )
    return MeteredViewState(events=events, log_reader_active=True, proxy_running=False)


class _DummyApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.colors = dict(LIGHT.colors)
        self.font_family = "Segoe UI"
        self._metered_state = MeteredViewState()
        self.popup: tk.Toplevel | None = None
        self._tokens_frame: tk.Frame | None = None
        self.token_stats_view: TokenStatsView | None = None
        self._active_view = "overview"
        self.opened_settings: list[str] = []
        self.shown_views: list[str] = []
        self.popup_ctrl = SimpleNamespace(_fit_popup=self._fit_popup, _show_main_view=self._show_main_view)

    def px(self, value: int) -> int:
        return value

    def open_settings(self, page: str = "account") -> None:
        self.opened_settings.append(page)

    def _fit_popup(self) -> None:
        pass

    def _show_main_view(self, view: str, **kwargs) -> None:
        self._active_view = view
        self.shown_views.append(view)
        before_flush = kwargs.get("before_flush")
        if callable(before_flush):
            before_flush()


@pytest.fixture(autouse=True)
def _reset_reduced_motion():
    motion_tk.set_reduced_motion_override(True)
    yield
    motion_tk.set_reduced_motion_override(None)


def test_token_stats_view_renders_and_reuses_model_pool(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    state = _make_state(now)
    view = TokenStatsView(app)
    view.open(state, container=container, host_window=host)
    tk_root.update_idletasks()

    assert view.winfo_exists()
    assert len(view._model_pool) == 2
    assert "claude-sonnet-4-20250514" in view._model_pool
    assert "gpt-5-codex" in view._model_pool
    assert view._kpi_widgets[0]["counter"].target_value == 6650

    # Update state with additional tokens: pool instances must be reused in-place.
    first_card_id = id(view._model_pool["claude-sonnet-4-20250514"])
    e3 = MeteredLedgerEvent(
        event_id="e3",
        timestamp=now,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider="anthropic",
        model="claude-sonnet-4-20250514",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50, requests=1),
        estimated_cost=Decimal("0.001"),
        cache_saved_cost=Decimal("0"),
        currency="USD",
        source="local_log",
    )
    state2 = MeteredViewState(events=state.events + (e3,), log_reader_active=True)
    view.update_state(state2, now=now)
    tk_root.update_idletasks()

    assert id(view._model_pool["claude-sonnet-4-20250514"]) == first_card_id
    assert view._kpi_widgets[0]["counter"].target_value == 6800

    view.close()
    host.destroy()


def test_token_stats_view_theme_switch_and_focus_filter(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    state = _make_state(now)
    view = TokenStatsView(app)
    view.open(state, container=container, host_window=host)
    tk_root.update_idletasks()

    # Focus single model: toggle=False keeps focus on repeat selection; toggle=True toggles off
    view.focus_model("gpt-5-codex")
    assert view.model_filter == "gpt-5-codex"
    assert view._back_all_btn.winfo_manager() == "pack"
    assert view._kpi_widgets[0]["counter"].target_value == 1500

    view.focus_model("gpt-5-codex", toggle=False)
    assert view.model_filter == "gpt-5-codex"

    view.focus_model("gpt-5-codex", toggle=True)
    assert view.model_filter is None
    assert view._kpi_widgets[0]["counter"].target_value == 6650

    # Range switch to session shows reset button
    view._on_range_change("session")
    assert view._reset_btn.winfo_manager() == "pack"

    # Theme switch Dark -> Light
    app.colors = dict(DARK.colors)
    view.set_theme(DARK.colors)
    assert view._top_row.cget("bg") == DARK.colors["surface"]
    app.colors = dict(LIGHT.colors)
    view.set_theme(LIGHT.colors)
    assert view._top_row.cget("bg") == LIGHT.colors["surface"]

    view.close()
    host.destroy()


def test_token_stats_view_empty_cta_and_lifecycle_navigation(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    popup = tk.Toplevel(tk_root)
    popup.withdraw()
    tokens_frame = tk.Frame(popup)
    tokens_frame.pack(fill="both", expand=True)
    app.popup = popup
    app._tokens_frame = tokens_frame
    app._metered_state = MeteredViewState(events=(), log_reader_active=False, proxy_running=False)

    open_token_stats_view(app, TokenStatsView, activate=True)
    tk_root.update_idletasks()

    assert app._active_view == "tokens"
    assert app.token_stats_view is not None
    assert app.token_stats_view._empty_card.winfo_manager() == "pack"
    assert app.token_stats_view._empty_cta_btn.winfo_manager() == "pack"

    app.token_stats_view._empty_cta_btn.invoke()
    assert app.opened_settings == ["metered"]

    app.token_stats_view.close()
    popup.destroy()


def test_agent_island_token_summary_and_click_routing(tk_root: tk.Tk) -> None:
    now = datetime.now(UTC)
    state = _make_state(now)
    summary = build_token_island_summary(state, now=now)

    on_open_tokens = MagicMock()
    island = AgentIslandWindow(
        tk_root,
        colors=LIGHT.colors,
        font_family="Segoe UI",
        on_open=lambda: None,
        on_save_position=lambda _x, _y: None,
        on_open_tokens=on_open_tokens,
    )
    island.update_token_summary(summary)
    suffix = collapsed_token_suffix(island, SimpleNamespace(phase="running"))
    assert suffix != ""

    # Simulate expanded click on "tokens" header and "token_model:..." row
    island._expanded = True
    island._action_rects["tokens"] = (0.0, 0.0, 100.0, 20.0)
    island._action_rects["token_model:gpt-5-codex"] = (0.0, 22.0, 100.0, 44.0)

    ev_hdr = SimpleNamespace(x=10, y=10)
    island_ctrl.on_release(island, ev_hdr)  # type: ignore[arg-type]
    tk_root.update()
    on_open_tokens.assert_called_once_with()

    on_open_tokens.reset_mock()
    island._expanded = True
    island._action_rects["token_model:gpt-5-codex"] = (0.0, 22.0, 100.0, 44.0)
    ev_row = SimpleNamespace(x=10, y=30)
    island_ctrl.on_release(island, ev_row)  # type: ignore[arg-type]
    tk_root.update()
    on_open_tokens.assert_called_once_with(model_filter="gpt-5-codex")

    island.close()


def test_token_chart_tooltips_open_and_hide_cleanly(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    host.geometry("460x640")
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    view = TokenStatsView(app)
    view.open(_make_state(now), container=container, host_window=host)
    tk_root.update_idletasks()

    seg_bar = view._global_seg_bar
    assert seg_bar.bind("<Unmap>") and seg_bar.bind("<Destroy>")
    x0, x1, _ = seg_bar._rects[0]
    seg_bar._on_motion(SimpleNamespace(x=round((x0 + x1) / 2), y=4, x_root=120, y_root=120))  # type: ignore[arg-type]
    assert seg_bar._tip.is_visible()
    seg_bar._hide_tooltip()
    assert not seg_bar._tip.is_visible()

    share_bar = view._share_bar
    assert share_bar.bind("<Unmap>") and share_bar.bind("<Destroy>")
    sx0, sx1, _ = share_bar._rects[0]
    share_bar._on_motion(SimpleNamespace(x=round((sx0 + sx1) / 2), y=4, x_root=140, y_root=140))  # type: ignore[arg-type]
    assert share_bar._tip.is_visible()
    share_bar._hide_tooltip()
    assert not share_bar._tip.is_visible()

    spark = view._sparkline
    assert spark.bind("<Unmap>") and spark.bind("<Destroy>")
    assert spark._geom is not None and spark._geom.bars
    b0 = spark._geom.bars[0]
    spark._on_motion(SimpleNamespace(x=round((b0.x0 + b0.x1) / 2), y=20, x_root=160, y_root=160))  # type: ignore[arg-type]
    assert spark._tip.is_visible()
    spark._on_leave()
    assert not spark._tip.is_visible()

    # Unmap on view body hides any open chart tooltips
    seg_bar._on_motion(SimpleNamespace(x=round((x0 + x1) / 2), y=4, x_root=120, y_root=120))  # type: ignore[arg-type]
    assert seg_bar._tip.is_visible()
    view._on_unmap()
    assert not seg_bar._tip.is_visible()

    view.close()
    host.destroy()


def test_tick_clock_preserves_open_fluent_select(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    view = TokenStatsView(app)
    view.open(_make_state(now), container=container, host_window=host)
    tk_root.update_idletasks()

    view._model_select.open_popover()
    assert view._model_select.is_open is True
    view.tick_clock(now + timedelta(seconds=1))
    assert view._model_select.is_open is True

    FluentSelect.close_active(animate=False)
    view.close()
    host.destroy()


def test_nav_segment_fits_360px_without_clipping(tk_root: tk.Tk) -> None:
    host = tk.Toplevel(tk_root)
    host.withdraw()
    nav_items = (("overview", "概览"), ("tokens", "Token 统计"), ("history", "用量历史"), ("settings", "设置"))
    bar = SegmentedBar(
        host, LIGHT.colors, "Segoe UI", nav_items,
        selected_key="overview", variant="nav", bg_key="surface", proportional=True,
    )
    bar.pack(fill="x")
    bar._on_configure(SimpleNamespace(width=328))  # type: ignore[arg-type]
    tk_root.update_idletasks()

    labels = [bar.itemcget(item_id, "text") for item_id in bar._label_items]
    assert labels == ["概览", "Token 统计", "用量历史", "设置"]
    assert bar._segments[-1][2] <= 328
    host.destroy()


def test_pooled_hidden_cards_stop_pulsing(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    motion_tk.set_reduced_motion_override(False)
    try:
        view = TokenStatsView(app)
        view.open(_make_state(now), container=container, host_window=host)
        tk_root.update_idletasks()

        active_card = view._model_pool["claude-sonnet-4-20250514"]
        assert active_card._pulse.active is True
        assert view._live_pill._pulse.active is True

        view.focus_model("gpt-5-codex", toggle=False)
        assert active_card._pulse.active is False

        view.focus_model(None, toggle=False)
        assert active_card._pulse.active is True

        view._on_unmap()
        assert active_card._pulse.active is False
        assert view._live_pill._pulse.active is False

        view._on_map()
        assert active_card._pulse.active is True
        assert view._live_pill._pulse.active is True
    finally:
        motion_tk.set_reduced_motion_override(True)
    view.close()
    host.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")
def test_monitor_ui_tokens_tab_maps_from_all_views(tmp_path, monkeypatch, tk_root: tk.Tk) -> None:
    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.ui_tk import ui as ui_mod

    monkeypatch.setattr(ui_mod.tk, "Tk", lambda: tk_root)
    monkeypatch.setattr(tk_root, "destroy", lambda: None)
    monkeypatch.setattr(tk_root, "report_callback_exception", tk_root.report_callback_exception)

    fake_monitor = SimpleNamespace(
        on_state=None,
        notifier=None,
        get_state=lambda: MonitorViewState(status="ok"),
        request_refresh=lambda: None,
        start=lambda: None,
        stop=lambda: None,
    )
    storage = Storage(tmp_path)
    storage.save_window_size("popup", (600.0, 500.0))
    now = datetime.now(UTC)
    ui = ui_mod.MonitorUI(fake_monitor, storage)  # type: ignore[arg-type]
    try:
        ui._metered_state = _make_state(now)
        ui._create_popup()
        ui._render_state(MonitorViewState(status="ok"))
        ui.show_popup()
        ui.root.update()

        assert ui.popup is not None and ui.nav_segment is not None
        ui.nav_segment.invoke_key("tokens")
        ui.root.update()
        assert ui._active_view == "tokens"
        assert ui._tokens_frame.winfo_ismapped()
        assert ui._tokens_frame.winfo_width() > 1
        assert ui._tokens_frame.winfo_height() > 1
        assert ui.token_stats_view is not None and ui.token_stats_view.body is not None
        assert ui.token_stats_view.body.canvas.winfo_height() > 1

        ui.nav_segment.invoke_key("history")
        ui.root.update()
        ui.nav_segment.invoke_key("tokens")
        ui.root.update()
        assert ui._tokens_frame.winfo_ismapped()
        assert ui._tokens_frame.winfo_width() > 1
        assert ui._tokens_frame.winfo_height() > 1

        ui.nav_segment.invoke_key("settings")
        ui.root.update()
        ui.nav_segment.invoke_key("tokens")
        ui.root.update()
        assert ui._tokens_frame.winfo_ismapped()
        assert ui._tokens_frame.winfo_width() > 1
        assert ui._tokens_frame.winfo_height() > 1

        ui.popup_ctrl._hide_main_window()
        ui.root.update()
        ui.open_token_stats(activate=True)
        ui.root.update()
        assert ui.popup.winfo_viewable()
        assert ui._tokens_frame.winfo_ismapped()
        assert ui._tokens_frame.winfo_width() > 1
        assert ui._tokens_frame.winfo_height() > 1
    finally:
        ui.shutdown()


def test_empty_state_unpacks_models_container_without_stale_void(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    view = TokenStatsView(app)
    view.open(_make_state(now), container=container, host_window=host)
    tk_root.update_idletasks()
    assert view._models_container.winfo_manager() == "pack"
    assert view._empty_card.winfo_manager() == ""

    view.update_state(MeteredViewState(events=(), log_reader_active=True), now=now)
    tk_root.update_idletasks()
    assert view._models_container.winfo_manager() == ""
    assert view._empty_card.winfo_manager() == "pack"

    view.update_state(_make_state(now), now=now)
    tk_root.update_idletasks()
    assert view._empty_card.winfo_manager() == ""
    assert view._models_container.winfo_manager() == "pack"

    view.close()
    host.destroy()


def test_filter_sync_on_absent_source_and_model(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    claude_only = MeteredViewState(events=(_make_state(now).events[0],), log_reader_active=True)
    view = TokenStatsView(app)
    view.open(_make_state(now), container=container, host_window=host)
    tk_root.update_idletasks()

    view.source_filter = "codex"
    view.update_state(claude_only, now=now)
    assert view.source_filter == "all"
    assert view._source_select.get() == "全部来源"

    view.focus_model("missing-model", toggle=False)
    assert view.model_filter == "missing-model"
    assert view._model_select.get() == "Missing Model"

    view.close()
    host.destroy()


def test_model_share_bar_updates_legend_in_place_for_same_models(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    state = _make_state(now)
    view = TokenStatsView(app)
    view.open(state, container=container, host_window=host)
    tk_root.update_idletasks()

    before_paths = [str(item) for item, *_ in view._share_bar._legend_items]
    before_ids = [id(item) for item, *_ in view._share_bar._legend_items]
    before_texts = [lbl.cget("text") for _, _, lbl, _ in view._share_bar._legend_items]
    extra = MeteredLedgerEvent(
        event_id="e-extra",
        timestamp=now,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider="anthropic",
        model="claude-sonnet-4-20250514",
        usage=TokenUsageBreakdown(input_tokens=5000, output_tokens=1000, requests=1),
        estimated_cost=Decimal("0.02"),
        cache_saved_cost=Decimal("0"),
        currency="USD",
        source="local_log",
    )
    view.update_state(MeteredViewState(events=state.events + (extra,), log_reader_active=True), now=now)
    tk_root.update_idletasks()

    after_paths = [str(item) for item, *_ in view._share_bar._legend_items]
    after_ids = [id(item) for item, *_ in view._share_bar._legend_items]
    after_texts = [lbl.cget("text") for _, _, lbl, _ in view._share_bar._legend_items]
    assert after_paths == before_paths
    assert after_ids == before_ids
    assert after_texts != before_texts

    view.close()
    host.destroy()


def test_model_card_seg_bar_click_focuses_model(tk_root: tk.Tk) -> None:
    app = _DummyApp(tk_root)
    host = tk.Toplevel(tk_root)
    host.withdraw()
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    view = TokenStatsView(app)
    view.open(_make_state(now), container=container, host_window=host)
    tk_root.update_idletasks()

    card = view._model_pool["gpt-5-codex"]
    assert card.seg_bar.bind("<Button-1>")
    card.seg_bar.event_generate("<Button-1>", x=10, y=2)
    tk_root.update_idletasks()
    assert view.model_filter == "gpt-5-codex"

    view.close()
    host.destroy()


def test_animated_counter_uses_tabular_numeric_font_and_rescale_refreshes_brand_icons(tk_root: tk.Tk) -> None:
    import tkinter.font as tkfont

    from token_plan_monitor.core.appearance import installed_numeric_font
    from token_plan_monitor.ui_tk.token_stats_widgets import AnimatedTokenCounter
    from token_plan_monitor.ui_tk.typography import px_size

    host = tk.Toplevel(tk_root)
    host.withdraw()
    try:
        ctr = AnimatedTokenCounter(host, LIGHT.colors, "Microsoft YaHei UI", size=16)
        assert ctr.value_label.cget("font")
        actual_fam = ctr._font.actual("family")
        assert actual_fam == installed_numeric_font(tuple(tkfont.families(host)))
        assert ctr._font.measure("111111") == ctr._font.measure("888888")
        ctr.rescale(1.5)
        assert ctr._font.cget("size") == px_size(16, 1.5)

        app = _DummyApp(tk_root)
        app.font_family = "Microsoft YaHei UI"
        scale_box = [1.0]
        app.px = lambda v: round(v * scale_box[0])
        container = tk.Frame(host)
        container.pack(fill="both", expand=True)
        now = datetime.now(UTC)
        view = TokenStatsView(app)
        view.open(_make_state(now), container=container, host_window=host)
        tk_root.update_idletasks()
        card = view._model_pool["gpt-5-codex"]
        old_sz = card._brand_sz
        scale_box[0] = 1.5
        view.rescale(1.5)
        tk_root.update_idletasks()
        assert card._brand_sz > old_sz
        assert card._brand_photo is not None and card._brand_photo.width() == card._brand_sz
        view.close()
    finally:
        host.destroy()


def test_token_stats_dots_and_segment_bar_use_antialiased_images(tk_root: tk.Tk) -> None:
    host = tk.Toplevel(tk_root)
    host.withdraw()
    try:
        app = _DummyApp(tk_root)
        app.font_family = "Microsoft YaHei UI"
        container = tk.Frame(host)
        container.pack(fill="both", expand=True)
        now = datetime.now(UTC)
        view = TokenStatsView(app)
        view.open(_make_state(now), container=container, host_window=host)
        tk_root.update_idletasks()

        card = view._model_pool["claude-sonnet-4-20250514"]
        assert card._full_model_name == "Claude Sonnet 4"
        assert card.name_lbl.cget("text").startswith("Claude Son")
        dot_types = [card.dot_canvas.type(item) for item in card.dot_canvas.find_all()]
        assert dot_types == ["image"]
        assert card._dot_photo is not None and card._dot_photo.width() == card._dot_sz

        old_dot_sz = card._dot_sz
        view.rescale(1.5)
        tk_root.update_idletasks()
        assert card._dot_sz > old_dot_sz
        assert card._dot_photo is not None and card._dot_photo.width() == card._dot_sz

        # Legend dots and 4-segment bar also render via supersampled images, not raw ovals
        for dot_canvas, did, _wkey, _lbl in view._legend_dots:
            assert dot_canvas.type(did) == "image"
        for _item, dot_canvas, _lbl, _seg in view._share_bar._legend_items:
            types = [dot_canvas.type(i) for i in dot_canvas.find_all()]
            assert types == ["image"]
        seg_types = [view._global_seg_bar.type(i) for i in view._global_seg_bar.find_all()]
        assert seg_types == ["image"]
        view.close()
    finally:
        host.destroy()


def test_aa_text_renderer_produces_2d_alpha_and_island_uses_aa_dots(tk_root: tk.Tk) -> None:
    import sys

    from tests.tk_test_helpers import canvas_text_items

    from token_plan_monitor.ui_tk import aa_text
    from token_plan_monitor.ui_tk.agent_island_tokens import draw_expanded_token_section

    host = tk.Toplevel(tk_root)
    host.withdraw()
    try:
        canvas = tk.Canvas(host, width=260, height=60, bg="#1D2028", highlightthickness=0)
        refs: list[object] = []
        item_id = aa_text.draw_canvas_text(
            canvas, refs, 8, 24, text="Claude Sonnet 4 · 剩余 85%", font=("Microsoft YaHei UI", -16, "bold"), fill="#F5F7FA",
        )
        items = canvas_text_items(canvas)
        assert items == [(item_id, "Claude Sonnet 4 · 剩余 85%")]
        if sys.platform == "win32":
            assert canvas.type(item_id) == "image"
            f_spec = aa_text._resolve_font_file("microsoft yahei ui", "bold")
            assert f_spec is not None
            pil_f = aa_text._load_freetype_font(f_spec[0], f_spec[1], 16, "microsoft yahei ui", "bold")
            assert pil_f is not None
            img = aa_text._render_aa_text_runs([("Claude Sonnet 4 · 剩余 85%", pil_f)], (245, 247, 250))
            alpha_vals = set(img.getchannel("A").get_flattened_data() if hasattr(img, "get_flattened_data") else img.getchannel("A").getdata())
            assert len(alpha_vals) > 40
            rgb_colors = {px[:3] for px in (img.get_flattened_data() if hasattr(img, "get_flattened_data") else img.getdata())}
            assert rgb_colors == {(245, 247, 250)}
            assert aa_text.update_canvas_text(canvas, refs, item_id, text="GPT 5.3 Codex") is True
            assert canvas_text_items(canvas) == [(item_id, "GPT 5.3 Codex")]
            multiline_id = aa_text.draw_canvas_text(
                canvas, refs, 8, 44, text="Line 1\nLine 2", font=("Microsoft YaHei UI", -12), fill="#F5F7FA",
            )
            assert canvas.type(multiline_id) == "text"
            assert (multiline_id, "Line 1\nLine 2") in canvas_text_items(canvas)

        # Stub canvas fallback never raises
        created: list[tuple[tuple[object, ...], dict[str, object]]] = []
        stub = SimpleNamespace(create_text=lambda *a, **kw: (created.append((a, kw)) or 99))
        assert aa_text.draw_canvas_text(stub, [], 10, 20, text="Fallback", font=("Segoe UI", -12), fill="#fff") == 99
        assert created and created[0][1]["text"] == "Fallback"

        # AgentIslandWindow disables chroma-key glass and draws AA token dots (no create_oval)
        now = datetime.now(UTC)
        summary = build_token_island_summary(_make_state(now), now=now)
        island = AgentIslandWindow(
            tk_root,
            colors=LIGHT.colors,
            font_family="Microsoft YaHei UI",
            on_open=lambda: None,
            on_save_position=lambda _x, _y: None,
        )
        try:
            assert getattr(island.window, "_material_glass", None) is False
            island.update_token_summary(summary)
            aa_text.clear_aa_text_meta(island.canvas)
            draw_expanded_token_section(island, 0.0, 320.0, 10.0, 10.0, LIGHT.colors["surface"])
            assert not [i for i in island.canvas.find_all() if island.canvas.type(i) == "oval"]
            texts = [t for _i, t in canvas_text_items(island.canvas)]
            assert any("今日 Token" in t for t in texts)
            assert any("Sonnet" in t for t in texts)
        finally:
            island.close()
    finally:
        host.destroy()
