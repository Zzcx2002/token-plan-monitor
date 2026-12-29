"""Cross-platform unit tests for Windows UI audit fixes (P0/P1/P2)."""
from __future__ import annotations

import sys
import tkinter as tk
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from token_plan_monitor.agent.activity import AgentActivitySnapshot
from token_plan_monitor.agent.models import AgentPreferences
from token_plan_monitor.core.appearance import DARK
from token_plan_monitor.core.models import Credentials, MonitorViewState, WidgetPreferences
from token_plan_monitor.core.presentation import quota_display
from token_plan_monitor.metered.models import (
    DailyCostBucket,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredLedgerEvent,
    MeteredPreferences,
    MeteredProxyConfig,
    MeteredViewState,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.providers import METERED_PROVIDER_VOLCENGINE
from token_plan_monitor.metered.token_presentation import TokenSegmentSpec
from token_plan_monitor.ui_tk import agent_island_controller as island_ctrl
from token_plan_monitor.ui_tk import (
    history_export,
    motion_core,
    popup_dpi,
    ui_lifecycle,
    ui_tray,
)
from token_plan_monitor.ui_tk import motion as motion_tk
from token_plan_monitor.ui_tk import settings_account_state as sas
from token_plan_monitor.ui_tk import settings_claude_page as claude_page
from token_plan_monitor.ui_tk import settings_codex_page as codex_page
from token_plan_monitor.ui_tk.codex_panel import CodexPanel
from token_plan_monitor.ui_tk.desktop_widget import DesktopWidget
from token_plan_monitor.ui_tk.desktop_widget_input import (
    handle_widget_press,
    handle_widget_release,
    handle_widget_resize_cursor,
)
from token_plan_monitor.ui_tk.history_view import HistoryWindow
from token_plan_monitor.ui_tk.metered_settings import MeteredSettingsPanel
from token_plan_monitor.ui_tk.tk_containers import ScrollableBody
from token_plan_monitor.ui_tk.token_stats_charts import FourSegmentTokenBar, LiveTokenSparkline
from token_plan_monitor.ui_tk.token_stats_view import TokenStatsView
from token_plan_monitor.ui_tk.ui_codex import CodexUiController
from token_plan_monitor.ui_tk.window_chrome import WindowChrome


def test_ui_tray_imports_safely_without_pystray(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "pystray" not in sys.modules or sys.modules["pystray"] is not None
    monkeypatch.setattr(ui_tray, "pystray", None)
    monkeypatch.setattr(ui_tray, "_CustomMenuTrayIcon", None)

    st = MonitorViewState(status="ok")
    host = SimpleNamespace(
        icon=object(),
        _tray_ready=True,
        _ui=None,
        _state=st,
        _display=quota_display(st),
        desktop_widget=None,
    )
    ctrl = ui_tray.TrayController(host)
    ctrl._ui = host
    # Should not crash with TypeError when _CustomMenuTrayIcon is None
    ctrl._update_tray_menu()
    with pytest.raises(RuntimeError, match="pystray"):
        ctrl._build_tray_icon()


def test_value_animator_invokes_on_frame_before_scheduling_next_tick() -> None:
    events: list[str] = []
    running_inside_frame: list[bool] = []

    class _FakeWidget:
        def bind(self, *_a, **_kw) -> None:
            pass

        def winfo_exists(self) -> bool:
            return True

        def winfo_viewable(self) -> bool:
            return True

        def after(self, delay: int, cb) -> str:
            events.append(f"after:{delay}")
            return "after#1"

        def after_cancel(self, _token: str) -> None:
            events.append("cancel")

    anim_holder: list[motion_core.ValueAnimator] = []

    def _on_frame(val: float) -> None:
        events.append(f"frame:{round(val, 2)}")
        running_inside_frame.append(anim_holder[0].is_running)

    motion_core.set_reduced_motion_override(False)
    try:
        anim = motion_core.ValueAnimator(_FakeWidget(), _on_frame, duration_ms=120, initial=0.0)
        anim_holder.append(anim)
        anim.animate_to(1.0)
    finally:
        motion_core.set_reduced_motion_override(None)

    assert events[0].startswith("frame:")
    assert events[1] == f"after:{motion_core._FRAME_MS}"
    assert running_inside_frame == [True]
    assert anim.is_running is True


def test_history_export_daily_buckets_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    bucket = DailyCostBucket(
        date="2026-12-15",
        account_id="acct-1",
        currency="USD",
        estimated_cost=Decimal("0.05"),
        primary_cost=Decimal("0.05"),
        cache_saved_cost=Decimal("0.01"),
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50, requests=1),
    )
    win = SimpleNamespace(
        view_mode="metered",
        range_key="7d",
        chart_end=now,
        metered_account="acct-1",
        metered_currency="USD",
        metered_state=MeteredViewState(events=(), daily_buckets=(bucket,)),
        export_csv_button=MagicMock(),
        export_json_button=MagicMock(),
        window=None,
    )

    filter_calls: list[tuple] = []
    csv_calls: list[tuple] = []
    json_calls: list[tuple] = []

    def _fake_filter_buckets(buckets, range_days, *, account_id=None, now=None):
        filter_calls.append((tuple(buckets), range_days, account_id, now))
        return [b for b in buckets if account_id is None or b.account_id == account_id]

    def _fake_export_csv(buckets, currency_code="USD") -> str:
        csv_calls.append((tuple(buckets), currency_code))
        return "day,account_id\n2026-12-15,acct-1\n"

    def _fake_export_json(buckets, *, range_days, currency_code="USD", exported_at=None) -> str:
        json_calls.append((tuple(buckets), range_days, currency_code, exported_at))
        return '{"ok": true}'

    monkeypatch.setattr(history_export.core_export, "filter_metered_daily_buckets", _fake_filter_buckets, raising=False)
    monkeypatch.setattr(history_export.core_export, "export_metered_daily_buckets_csv", _fake_export_csv, raising=False)
    monkeypatch.setattr(history_export.core_export, "export_metered_daily_buckets_json", _fake_export_json, raising=False)
    monkeypatch.setattr(history_export.messagebox, "showinfo", lambda *_a, **_kw: None)

    assert history_export.update_export_buttons(win) is True
    win.export_csv_button.configure.assert_called_with(state="normal")
    win.export_json_button.configure.assert_called_with(state="normal")
    assert filter_calls[-1] == ((bucket,), 7, "acct-1", now)

    csv_dest = tmp_path / "daily.csv"
    monkeypatch.setattr(history_export.filedialog, "asksaveasfilename", lambda **_kw: str(csv_dest))
    history_export.export_history_file(win, "csv")
    assert csv_calls == [((bucket,), "USD")]
    assert csv_dest.read_text(encoding="utf-8-sig").startswith("day,account_id")

    json_dest = tmp_path / "daily.json"
    monkeypatch.setattr(history_export.filedialog, "asksaveasfilename", lambda **_kw: str(json_dest))
    history_export.export_history_file(win, "json")
    assert json_calls == [((bucket,), 7, "USD", now)]
    assert json_dest.read_text(encoding="utf-8") == '{"ok": true}'


def test_metered_delete_account_preserves_proxy_respect_env_proxy() -> None:
    acct1 = MeteredAccountConfig(account_id="a1", provider="openai_compatible", label="A1", base_url="https://api.example.com/v1")
    acct2 = MeteredAccountConfig(account_id="a2", provider="openai_compatible", label="A2", base_url="https://api.example.com/v1")
    prefs = MeteredPreferences(
        accounts=(acct1, acct2),
        proxy=MeteredProxyConfig(enabled=True, port=18888),
        proxy_respect_env_proxy=True,
        alert_enabled=False,
    )
    saved: list[MeteredPreferences] = []
    storage = SimpleNamespace(
        load_metered_preferences=lambda: prefs,
        save_metered_preferences=lambda p: saved.append(p),
        delete_metered_secrets=MagicMock(),
        delete_metered_account_data=MagicMock(),
    )
    panel = MeteredSettingsPanel.__new__(MeteredSettingsPanel)
    panel._selected_id = "a1"
    panel.dialog = SimpleNamespace(window=None, show_form_message=MagicMock(), _metered_secret_cache={("a1", "api_key"): "k1"})
    panel.app = SimpleNamespace(
        _confirm_override=True,
        storage=storage,
        metered_monitor=SimpleNamespace(update_preferences=MagicMock()),
        _metered_test_seq=0,
    )
    panel.build = MagicMock()

    panel._delete_account()

    assert len(saved) == 1
    assert saved[0].accounts == (acct2,)
    assert saved[0].proxy_respect_env_proxy is True
    assert saved[0].alert_enabled is False
    assert panel.dialog._metered_secret_cache == {}


def test_settings_credential_caches_reuse_and_invalidate() -> None:
    # 1. Plan account credentials cache
    creds = Credentials("ak", "sk")
    load_cred_calls = 0

    def _load_credentials(_prov: str, account_id: str | None = None) -> Credentials:
        nonlocal load_cred_calls
        load_cred_calls += 1
        return creds

    storage = SimpleNamespace(load_credentials=_load_credentials)
    dialog = SimpleNamespace()
    assert sas._load_account_credentials(storage, "volcengine", "a1", dialog=dialog) is creds
    assert sas._load_account_credentials(storage, "volcengine", "a1", dialog=dialog) is creds
    assert load_cred_calls == 1
    sas.invalidate_account_credentials_cache(dialog, "volcengine", "a1")
    assert sas._load_account_credentials(storage, "volcengine", "a1", dialog=dialog) is creds
    assert load_cred_calls == 2

    # 2. Metered secret cache
    load_metered_calls = 0

    def _load_metered_secret(_aid: str, _field: str) -> str:
        nonlocal load_metered_calls
        load_metered_calls += 1
        return "secret-val"

    panel = MeteredSettingsPanel.__new__(MeteredSettingsPanel)
    panel.dialog = dialog
    panel.app = SimpleNamespace(storage=SimpleNamespace(load_metered_secret=_load_metered_secret))
    assert panel._load_metered_secret_cached("m1", "api_key") == "secret-val"
    assert panel._load_metered_secret_cached("m1", "api_key") == "secret-val"
    assert load_metered_calls == 1
    panel._invalidate_metered_secret_cache("m1")
    assert panel._load_metered_secret_cached("m1", "api_key") == "secret-val"
    assert load_metered_calls == 2

    # 3. Claude / Codex inference key cache
    load_inf_calls = 0

    def _load_inference_key(_prov: str) -> str:
        nonlocal load_inf_calls
        load_inf_calls += 1
        return "inf-key"

    inf_storage = SimpleNamespace(load_inference_key=_load_inference_key)
    assert claude_page.load_inference_key_cached(dialog, inf_storage, "volcengine") == "inf-key"
    assert codex_page.load_inference_key_cached(dialog, inf_storage, "volcengine") == "inf-key"
    assert load_inf_calls == 1
    codex_page.set_inference_key_cached(dialog, "volcengine", "new-key")
    assert claude_page.load_inference_key_cached(dialog, inf_storage, "volcengine") == "new-key"
    assert load_inf_calls == 1


def test_token_stats_view_source_filter_sync_and_lazy_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    app = SimpleNamespace(
        colors=dict(DARK.colors),
        font_family="Segoe UI",
        _metered_state=MeteredViewState(),
        runtime=SimpleNamespace(session_started_at=datetime.now(UTC)),
    )
    view = TokenStatsView(app)
    view.source_filter = "deleted_source"
    view.winfo_exists = lambda: True  # type: ignore[method-assign]
    view._live_pill = MagicMock()
    view._model_select = SimpleNamespace(cget=lambda _k: ("全部模型",), configure=MagicMock(), get=lambda: "全部模型", set=MagicMock())
    view._source_select = SimpleNamespace(cget=lambda _k: ("全部来源",), configure=MagicMock(), get=lambda: "全部来源", set=MagicMock())
    view._reset_btn = MagicMock(winfo_manager=lambda: "")
    view._back_all_btn = MagicMock(winfo_manager=lambda: "")
    view._export_btn = MagicMock()
    view._copy_btn = MagicMock()
    view._kpi_widgets = []
    view._share_bar = MagicMock()
    view._global_seg_bar = MagicMock()
    view._sparkline = MagicMock()
    view._models_container = MagicMock()
    view._empty_title_lbl = MagicMock()
    view._empty_sub_lbl = MagicMock()
    view._empty_cta_btn = MagicMock()
    view._empty_card = MagicMock(winfo_manager=lambda: "")
    view._sync_model_pool = MagicMock()

    fmt_calls: list[object] = []
    monkeypatch.setattr(
        "token_plan_monitor.ui_tk.token_stats_view.format_token_stats_clipboard",
        lambda snap: fmt_calls.append(snap) or "summary",
    )

    view.update_state(MeteredViewState(events=()))
    assert view.source_filter == "all"
    view._copy_btn.configure.assert_called_with(state="disabled")
    assert fmt_calls == []

    now = datetime.now(UTC)
    ev = MeteredLedgerEvent(
        event_id="e1",
        timestamp=now,
        account_id="a1",
        provider="openai",
        model="gpt-5",
        usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5, requests=1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=Decimal("0"),
        currency="USD",
        source="local_proxy",
    )
    view.update_state(MeteredViewState(events=(ev,)))
    view._copy_btn.configure.assert_called_with(state="normal")
    # Clipboard string must still be computed lazily (not during update_state)
    assert fmt_calls == []
    _title, copy_arg = view._copy_btn.configure_copy.call_args[0]
    assert callable(copy_arg)
    assert copy_arg() == "summary"
    assert len(fmt_calls) == 1


def test_four_segment_bar_and_sparkline_crosshair_fade() -> None:
    # FourSegmentTokenBar uses native canvas primitives instead of render_pill_segments_photo
    bar = tk.Canvas.__new__(FourSegmentTokenBar)
    bar.scale = 1.0
    bar._logical_h = 8
    bar.colors = dict(DARK.colors)
    bar._bg_key = "card"
    bar._segments = ()
    bar._from_ratios = {}
    bar._to_ratios = {}
    bar._t = 1.0
    bar._rects = []
    created: list[str] = []
    bar.winfo_exists = lambda: True  # type: ignore[method-assign]
    bar.winfo_width = lambda: 120  # type: ignore[method-assign]
    bar.winfo_height = lambda: 8  # type: ignore[method-assign]
    bar.delete = lambda *_a: None  # type: ignore[method-assign]
    bar.create_oval = lambda *_a, **_kw: created.append("oval") or 1  # type: ignore[method-assign]
    bar.create_rectangle = lambda *_a, **_kw: created.append("rect") or 2  # type: ignore[method-assign]
    bar.create_image = lambda *_a, **_kw: created.append("image") or 3  # type: ignore[method-assign]
    bar._redraw()
    assert "image" not in created
    assert "oval" in created and "rect" in created

    # LiveTokenSparkline retains _last_crosshair_x on leave until alpha <= 0.02
    spark = tk.Canvas.__new__(LiveTokenSparkline)
    spark.colors = dict(DARK.colors)
    spark._bg_key = "card"
    spark._geom = SimpleNamespace(plot_top=4.0, plot_bottom=80.0)
    spark._hover_idx = 2
    spark._crosshair_x = 42.0
    spark._last_crosshair_x = 42.0
    spark._crosshair_alpha = 0.5
    spark._tip = MagicMock()
    spark._hover_anim = SimpleNamespace(target=0.0, animate_to=MagicMock(), snap=MagicMock(), stop=MagicMock())
    lines: list[tuple] = []
    spark.delete = lambda *_a: None  # type: ignore[method-assign]
    spark.create_line = lambda *a, **kw: lines.append(a) or 1  # type: ignore[method-assign]

    motion_core.set_reduced_motion_override(False)
    try:
        spark._on_leave()
    finally:
        motion_core.set_reduced_motion_override(None)
    assert spark._hover_idx == 2
    assert spark._last_crosshair_x == 42.0
    spark._draw_crosshair()
    assert len(lines) == 1
    spark._crosshair_alpha = 0.01
    spark._draw_crosshair()
    assert spark._hover_idx is None
    assert spark._last_crosshair_x is None


def test_agent_island_body_click_pins_unpinned_expanded() -> None:
    island = SimpleNamespace(
        _dragged=False,
        _snap_eval=None,
        _press_snap_target=None,
        _snap_engaged=False,
        _drag_press=None,
        _press_action=None,
        _expanded=True,
        _pinned=False,
        _hit_action=lambda _x, _y: None,
        _cancel_hover_timers=MagicMock(),
        _set_expanded=MagicMock(),
        _reset_footer_driver=MagicMock(),
    )
    island_ctrl.on_release(island, SimpleNamespace(x=20, y=20))  # type: ignore[arg-type]
    assert island._pinned is True
    island._set_expanded.assert_not_called()

    # Clicking again once already pinned collapses it
    island_ctrl.on_release(island, SimpleNamespace(x=20, y=20))  # type: ignore[arg-type]
    assert island._pinned is False
    island._set_expanded.assert_called_once_with(False)


def test_desktop_widget_short_circuits_cursor_cache_and_metered_row_click() -> None:
    widget = DesktopWidget.__new__(DesktopWidget)
    widget._closed = False
    widget._state = MonitorViewState(status="ok")
    widget._display = SimpleNamespace()
    widget._view_mode = "plan"
    widget._metered_state = MeteredViewState(accounts=())
    widget._show_agents = False
    widget._agent_chip_sig = ((), 0)
    widget.card = SimpleNamespace(metered_state=None, view_mode="plan", agent_snapshot=None, show_agents=False)
    widget._sync_min_height = MagicMock()
    widget.render = MagicMock()

    # Plan mode with unchanged bool(accounts) short-circuits
    widget.set_metered_state(MeteredViewState(accounts=()), "plan")
    widget.render.assert_not_called()

    # Hidden agents short-circuits
    widget.set_agent_activity(AgentActivitySnapshot(sessions=()), show_on_card=False)
    widget.render.assert_not_called()

    # Cursor caching on handle_widget_resize_cursor
    configure_calls: list[str] = []

    class _FakeCard:
        _refresh_hovered = False

        def configure(self, *, cursor: str = "") -> None:
            configure_calls.append(cursor)

        refresh_hit = staticmethod(lambda _x, _y: False)
        mode_hit = staticmethod(lambda _x, _y: None)
        plan_nav_hit = staticmethod(lambda _x, _y: 0)
        plan_row_hit = staticmethod(lambda _x, _y: None)
        metered_row_hit = staticmethod(lambda _x, _y: "acct-1")

    card = _FakeCard()
    host = SimpleNamespace(
        card=card,
        _edge=lambda _e: "",
        _cancel_hover=MagicMock(),
        _stop_glide=MagicMock(),
        window=SimpleNamespace(winfo_x=lambda: 0, winfo_y=lambda: 0),
        _sync_button_hover=MagicMock(),
        on_open=MagicMock(),
        _state=MonitorViewState(status="ok"),
        _view_mode="metered",
        _resize_press=None,
        _mode_press=None,
        DRAG_THRESHOLD=4,
    )
    ev = SimpleNamespace(widget=card, x=10, y=10, x_root=10, y_root=10)
    handle_widget_resize_cursor(host, ev)  # type: ignore[arg-type]
    handle_widget_resize_cursor(host, ev)  # type: ignore[arg-type]
    assert configure_calls == ["hand2"]

    handle_widget_press(host, ev)  # type: ignore[arg-type]
    handle_widget_release(host, ev)  # type: ignore[arg-type]
    host.on_open.assert_called_once_with(account_id="acct-1")


def test_sync_token_views_skips_hidden_view_and_hidden_island(monkeypatch: pytest.MonkeyPatch) -> None:
    island_calls: list[object] = []
    monkeypatch.setattr(
        ui_lifecycle,
        "build_token_island_summary",
        lambda state, **_kw: island_calls.append(state) or SimpleNamespace(has_data=False),
    )

    view = SimpleNamespace(winfo_exists=lambda: True, _embedded=True, update_state=MagicMock())
    app = SimpleNamespace(
        popup=SimpleNamespace(winfo_exists=lambda: True, winfo_viewable=lambda: False),
        _active_view="tokens",
        token_stats_view=view,
        _metered_state=MeteredViewState(),
        agent_island=SimpleNamespace(_visible=False, update_token_summary=MagicMock()),
        agent_preferences=AgentPreferences(enabled=True, show_floating_island=True),
    )
    ui_lifecycle.sync_token_views(app)
    view.update_state.assert_not_called()
    assert app._tokens_dirty is True
    assert island_calls == []
    app.agent_island.update_token_summary.assert_not_called()


def test_history_metered_debounce_and_scrollable_body_wrap_guard() -> None:
    win = HistoryWindow.__new__(HistoryWindow)
    win.view_mode = "metered"
    win._laid_out = True
    win.doc = SimpleNamespace(winfo_children=lambda: [object()])
    win.mode_pill = None
    win.metered_state = MeteredViewState(accounts=(SimpleNamespace(),))
    win._last_metered_rebuild_at = 100.0
    win._metered_debounce_after = None
    after_calls: list[int] = []
    win.window = SimpleNamespace(
        winfo_exists=lambda: True,
        after=lambda ms, _cb: after_calls.append(ms) or "after#1",
        after_cancel=MagicMock(),
    )
    win._sync_filters_and_render = MagicMock()

    import time as _time
    orig_mono = _time.monotonic
    try:
        _time.monotonic = lambda: 100.2  # type: ignore[assignment]
        win.render_metered(MeteredViewState(accounts=(SimpleNamespace(),)))
    finally:
        _time.monotonic = orig_mono
    win._sync_filters_and_render.assert_not_called()
    assert len(after_calls) == 1 and after_calls[0] >= 1700

    # ScrollableBody skips _apply_wrap when width delta <= 2 and child count unchanged
    body = ScrollableBody.__new__(ScrollableBody)
    body._wrap_pending = None
    body._wrapping = False
    body._last_wrap_width = 400
    body._last_wrap_child_count = 2
    body.winfo_exists = lambda: True  # type: ignore[method-assign]
    body.content = SimpleNamespace(winfo_width=lambda: 401, winfo_children=lambda: [1, 2])
    body.canvas = SimpleNamespace(winfo_width=lambda: 401)
    update_calls = 0
    body.update_idletasks = lambda: (_ for _ in ()).throw(AssertionError("should not update_idletasks"))  # type: ignore[method-assign]
    body._apply_wrap()
    assert update_calls == 0


def test_window_chrome_destroy_cancels_dpi_pending_and_dpi_rescales() -> None:
    cancelled: list[str] = []
    chrome = WindowChrome.__new__(WindowChrome)
    chrome.window = SimpleNamespace(after_cancel=lambda tok: cancelled.append(tok))
    chrome.pending = "after#1"
    chrome._dpi_pending = "after#2"
    chrome.hwnd = 0
    chrome._bg_brush = 0
    chrome._uninstall_subclass = lambda _h: None

    chrome._destroy(SimpleNamespace(widget=chrome.window))  # type: ignore[arg-type]
    assert cancelled == ["after#1", "after#2"]
    assert chrome._dpi_pending is None

    tsv = SimpleNamespace(winfo_exists=lambda: True, rescale=MagicMock())
    hist = SimpleNamespace(
        window=SimpleNamespace(winfo_exists=lambda: True),
        _laid_out=True,
        _last_render_signature=("old",),
        view_mode="plan",
        state=MonitorViewState(),
        render=MagicMock(),
    )
    ctrl = SimpleNamespace(
        popup=SimpleNamespace(winfo_exists=lambda: True, update_idletasks=MagicMock()),
        token_stats_view=tsv,
        history=hist,
    )
    popup_dpi.apply_popup_dpi_change(ctrl, 144)
    tsv.rescale.assert_called_once_with(1.5)
    assert hist._last_render_signature is None
    hist.render.assert_called_once()


def test_codex_panel_and_ui_codex_smoke(monkeypatch: pytest.MonkeyPatch) -> None:
    assert CodexPanel is not None
    entries: dict[str, MagicMock] = {
        "codex_base_url": MagicMock(),
        "codex_api_key": MagicMock(),
    }
    for e in entries.values():
        e.winfo_exists.return_value = True
    dialog = SimpleNamespace(
        entries=entries,
        codex_provider="volcengine",
        codex_panel=SimpleNamespace(feedback_label=MagicMock()),
    )
    acct = MeteredAccountState(
        config=MeteredAccountConfig(
            account_id="acct-v",
            provider=METERED_PROVIDER_VOLCENGINE,
            label="Volc",
            base_url="https://ark.cn-beijing.volces.com/api/v3",
            proxy_inject_key=True,
        )
    )
    m_state = SimpleNamespace(
        accounts=(acct,),
        proxy_running=True,
        proxy_port=19000,
        proxy_token="tok-from-state",
    )
    ui_host = SimpleNamespace(
        _settings_dialog=dialog,
        _metered_state=m_state,
        _codex_drafts={},
        _codex_key_drafts={"volcengine": "draft-k"},
        _pending_codex_writes={},
        storage=SimpleNamespace(),
        runtime=SimpleNamespace(codex_state=None, metered_monitor=SimpleNamespace(get_proxy_token=MagicMock(return_value="fallback-tok"))),
    )
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_codex.show_codex_feedback", lambda *_a, **_kw: None)
    ctrl = CodexUiController(ui_host)
    assert ctrl.stored_codex_inference_key("volcengine") == "draft-k"
    ctrl.fill_codex_metered_proxy("volcengine")
    entries["codex_api_key"].insert.assert_called_once_with(0, "tok-from-state")
    ui_host.runtime.metered_monitor.get_proxy_token.assert_not_called()


def test_pulse_driver_reentrancy_never_leaves_duplicate_timers() -> None:
    scheduled: list[tuple[int, str]] = []
    cancelled: list[str] = []

    class _Widget:
        def __init__(self) -> None:
            self._seq = 0

        def bind(self, *_a, **_kw) -> None:
            pass

        def winfo_exists(self) -> bool:
            return True

        def winfo_viewable(self) -> bool:
            return True

        def after(self, delay: int, _cb) -> str:
            self._seq += 1
            tok = f"pulse#{self._seq}"
            scheduled.append((delay, tok))
            return tok

        def after_cancel(self, tok: str) -> None:
            cancelled.append(tok)

    driver_holder: list[motion_tk.PulseDriver] = []
    toggled = False

    def _on_phase(_phase: float) -> None:
        nonlocal toggled
        if not toggled:
            toggled = True
            d = driver_holder[0]
            d.set_active(False)
            d.set_active(True)

    motion_core.set_reduced_motion_override(False)
    try:
        driver = motion_tk.PulseDriver(_Widget(), _on_phase)
        driver_holder.append(driver)
        driver.set_active(True)
    finally:
        motion_core.set_reduced_motion_override(None)

    # Only the inner set_active(True) should have scheduled a timer; the outer _tick must not schedule a duplicate.
    assert len(scheduled) == 1
    assert driver._after_id == scheduled[0][1]
    assert cancelled == []


def test_four_segment_bar_skips_zero_ratio_segments_and_clips_caps() -> None:
    bar = tk.Canvas.__new__(FourSegmentTokenBar)
    bar.scale = 1.0
    bar._logical_h = 8
    bar.colors = dict(DARK.colors)
    bar._bg_key = "card"
    bar._segments = (
        TokenSegmentSpec(key="input", label="输入", count=0, ratio=0.0, win_color_key="accent", mac_color_key="accent"),
        TokenSegmentSpec(key="cache_read", label="缓存读", count=900, ratio=0.9, win_color_key="success", mac_color_key="success"),
        TokenSegmentSpec(key="output", label="输出", count=100, ratio=0.1, win_color_key="warning", mac_color_key="warning"),
        TokenSegmentSpec(key="cache_write", label="缓存写", count=0, ratio=0.0, win_color_key="error", mac_color_key="error"),
    )
    bar._from_ratios = {}
    bar._to_ratios = {s.key: s.ratio for s in bar._segments}
    bar._t = 1.0
    bar._rects = []

    polys: list[tuple[tuple[float, ...], str]] = []
    rects: list[tuple[tuple[float, ...], str]] = []
    bar.winfo_exists = lambda: True  # type: ignore[method-assign]
    bar.winfo_width = lambda: 100  # type: ignore[method-assign]
    bar.winfo_height = lambda: 8  # type: ignore[method-assign]
    bar.delete = lambda *_a: None  # type: ignore[method-assign]
    bar.create_oval = lambda *_a, **_kw: 1  # type: ignore[method-assign]
    bar.create_rectangle = lambda *a, **kw: rects.append((a, kw.get("fill", ""))) or 2  # type: ignore[method-assign]
    bar.create_polygon = lambda *a, **kw: polys.append((a, kw.get("fill", ""))) or 3  # type: ignore[method-assign]

    bar._redraw()

    assert [seg.key for _, _, seg in bar._rects] == ["cache_read", "output"]
    assert bar._rects[0][0] == 0.0
    assert bar._rects[-1][1] == 100.0
    # Capsule polygons stay strictly within segment x bounds and height [0, 8]
    for coords, _fill in polys:
        xs = coords[0::2]
        ys = coords[1::2]
        assert min(ys) >= 0.0 and max(ys) <= 8.0
        assert max(xs) <= 100.0 and min(xs) >= 0.0


def test_desktop_widget_set_multi_plan_state_marks_dirty_when_hidden() -> None:
    widget = DesktopWidget.__new__(DesktopWidget)
    widget._closed = False
    widget._preferences = WidgetPreferences(visible=False)
    widget._dirty_render = False
    widget._multi_state = None
    widget._card_plan_mode = "single"
    widget._state = MonitorViewState(status="ok")
    widget._display = SimpleNamespace()
    widget.card = SimpleNamespace(multi_state=None, card_plan_mode="single")
    widget._sync_min_height = MagicMock()
    widget.render = MagicMock()

    multi = SimpleNamespace(items=(), active_target_id="", has_multiple=False, overview_mode="single")
    widget.set_multi_plan_state(multi, "stacked", redraw=False)  # type: ignore[arg-type]

    assert widget._dirty_render is True
    widget.render.assert_not_called()


def test_scrollable_body_wrap_invalidates_on_destroy_and_does_not_lock_on_widen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tkinter import ttk as _ttk

    body = ScrollableBody.__new__(ScrollableBody)
    body._wrap_pending = None
    body._wrapping = False
    body._last_wrap_width = 500
    body._last_wrap_child_count = 1
    body._wrap_dirty = False
    body._bound = set()  # type: ignore[assignment]
    body._bound_leaves = set()  # type: ignore[assignment]
    body._tree_wheel_accum = {}
    body.winfo_exists = lambda: True  # type: ignore[method-assign]
    body.update_idletasks = lambda: None  # type: ignore[method-assign]

    configured_wraps: list[int] = []

    class _FakeLabel(_ttk.Label):
        def __init__(self) -> None:
            pass

        def winfo_manager(self) -> str:
            return "grid"

        def winfo_children(self) -> list:
            return []

        def winfo_width(self) -> int:
            return 220

        def winfo_reqwidth(self) -> int:
            return 220

        def grid_info(self) -> dict[str, object]:
            return {"sticky": "ew", "row": 0}

        def cget(self, key: str) -> object:
            return 220 if key == "wraplength" else ""

        def configure(self, **kw: object) -> None:
            if "wraplength" in kw:
                configured_wraps.append(int(kw["wraplength"]))  # type: ignore[arg-type]

    lbl = _FakeLabel()
    content = SimpleNamespace(
        winfo_width=lambda: 500,
        winfo_children=lambda: [lbl],
    )
    lbl.master = content  # type: ignore[assignment]
    body.content = content  # type: ignore[assignment]
    body.canvas = SimpleNamespace(winfo_width=lambda: 500, configure=MagicMock(), bbox=lambda _t: (0, 0, 500, 100))  # type: ignore[assignment]
    body._update_scrollbar = lambda: None  # type: ignore[method-assign]
    monkeypatch.setattr("token_plan_monitor.ui_tk.tk_containers.dpi_scale", lambda _w: 1.0)

    # _on_child_destroy marks _wrap_dirty even if top-level child count and width match
    body._on_child_destroy(lbl)
    assert body._wrap_dirty is True
    body._apply_wrap()
    # Label was 220px wide (equal to reqwidth & cur_wrap); must widen to 500 - 64 = 436 instead of locking at 220
    assert configured_wraps == [436]
    assert body._wrap_dirty is False
