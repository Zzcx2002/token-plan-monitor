"""Cross-platform regression tests for Wave 5 Windows Tk UI audit fixes."""
from __future__ import annotations

import ctypes
import queue
import tkinter as tk
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from token_plan_monitor.core.appearance import LIGHT
from token_plan_monitor.core.models import AlertSettings, MonitorViewState, Settings
from token_plan_monitor.core.plan_profiles import MultiPlanViewState
from token_plan_monitor.metered.models import (
    DailyCostBucket,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredViewState,
    ModelCostSummary,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.providers import METERED_PROVIDER_VOLCENGINE
from token_plan_monitor.ui_tk import (
    history_export,
    history_metered,
    popup_agents_rows,
    popup_dpi,
    settings_prefs_page,
)
from token_plan_monitor.ui_tk.card_hover import HOVER_CARD_RADIUS, CardHoverPreview
from token_plan_monitor.ui_tk.desktop_widget import DesktopWidget
from token_plan_monitor.ui_tk.metered_views import StackedBreakdownBar
from token_plan_monitor.ui_tk.popup_metered import _breakdown_bar_mode
from token_plan_monitor.ui_tk.settings_view import SettingsDialog
from token_plan_monitor.ui_tk.tk_widgets import RoundedPanel
from token_plan_monitor.ui_tk.ui_codex import CodexUiController
from token_plan_monitor.ui_tk.ui_events import EventsController
from token_plan_monitor.ui_tk.ui_popup import PopupController
from token_plan_monitor.ui_tk.ui_theme import ThemeController
from token_plan_monitor.ui_tk.window_chrome import _WINDOWPOS, WindowChrome


def test_p0_1_save_preferences_maps_validation_fields_correctly() -> None:
    def _make_dialog(refresh_val: str, thresh_val: str) -> tuple[SimpleNamespace, MagicMock]:
        show_err = MagicMock()
        dialog = SimpleNamespace(
            app=SimpleNamespace(
                monitor=SimpleNamespace(update_preferences=MagicMock()),
                storage=SimpleNamespace(save_appearance=MagicMock()),
                theme_mode="light",
                quota_style="default",
                card_plan_mode="single",
                card_metered_mode="stacked",
                _set_quota_style=MagicMock(),
            ),
            settings=Settings(refresh_minutes=5, alert=AlertSettings(enabled=True, threshold_percent=80)),
            entries={
                "refresh": SimpleNamespace(get=lambda: refresh_val),
                "alert_threshold": SimpleNamespace(get=lambda: thresh_val),
            },
            alert_enabled=SimpleNamespace(get=lambda: True),
            alert_reset=SimpleNamespace(get=lambda: True),
            quota_style_var=SimpleNamespace(get=lambda: "default"),
            card_plan_mode_var=SimpleNamespace(get=lambda: "single"),
            card_metered_mode_var=SimpleNamespace(get=lambda: "stacked"),
            original_mode="light",
            _clear_errors=MagicMock(),
            _show_validation_error=show_err,
            show_form_message=MagicMock(),
        )
        return dialog, show_err

    d1, err1 = _make_dialog("bad", "50")
    settings_prefs_page.save_preferences_page(d1)
    assert err1.call_args.args[1] == "refresh"

    d2, err2 = _make_dialog("15", "0")
    settings_prefs_page.save_preferences_page(d2)
    assert err2.call_args.args[1] == "alert_threshold"


def test_p1_2_process_events_survives_raise_signal_error_and_tclerror() -> None:
    after_calls: list[tuple[int, object]] = []
    ui = SimpleNamespace(
        _closing=False,
        _event_poll_after=None,
        _events=queue.Queue(),
        _display_second=-1,
        _state=MonitorViewState(),
        _display=None,
        _multi_state=None,
        _render_state=MagicMock(),
        _settings_dialog=None,
        _defer_hidden_popup=False,
        claude_ctrl=SimpleNamespace(_drain_model_catalog=MagicMock()),
        codex_ctrl=SimpleNamespace(_drain_codex_model_catalog=MagicMock()),
        _popup_overview_visible=lambda: False,
        _instance=SimpleNamespace(poll_raise_signal=lambda: True),
        show_popup=MagicMock(side_effect=RuntimeError("boom")),
        root=SimpleNamespace(after=lambda ms, cb: after_calls.append((ms, cb)) or "after#1"),
    )
    ui._process_events = lambda: None
    ctrl = EventsController(ui)
    ctrl._process_events()
    assert len(after_calls) == 1
    assert ui._event_poll_after == "after#1"

    def _raise_tcl(*_a):
        raise tk.TclError("destroyed")

    ui.root.after = _raise_tcl
    ctrl._process_events()  # Must suppress tk.TclError

    theme_ui = SimpleNamespace(
        _closing=False,
        _theme_poll_after=None,
        theme_mode="light",
        root=SimpleNamespace(after=_raise_tcl),
    )
    ThemeController(theme_ui)._poll_theme()  # Must suppress tk.TclError


def test_p1_3_stacked_breakdown_bar_tokens_mode(monkeypatch) -> None:
    m_zero_a = ModelCostSummary(
        model="claude-sonnet",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=200),
        cost=Decimal("0"),
        currency="USD",
    )
    m_zero_b = ModelCostSummary(
        model="claude-haiku",
        usage=TokenUsageBreakdown(input_tokens=50, output_tokens=50),
        cost=Decimal("0"),
        currency="USD",
    )
    m_priced = ModelCostSummary(
        model="gpt-5",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=100),
        cost=Decimal("1.25"),
        currency="USD",
    )
    assert _breakdown_bar_mode((m_zero_a, m_zero_b)) == "tokens"
    assert _breakdown_bar_mode((m_zero_a, m_priced)) == "cost"

    bar = StackedBreakdownBar.__new__(StackedBreakdownBar)
    bar.scale = 1.0
    bar.colors = LIGHT.colors
    bar.font_family = "Segoe UI"
    bar._logical_height = 8
    bar._rows = ()
    bar._value_mode = "cost"
    bar._segments = []
    bar._photo = None
    bar.winfo_width = lambda: 200
    bar.delete = MagicMock()
    bar.cget = lambda _k: LIGHT.colors["card"]
    bar.create_image = MagicMock()
    monkeypatch.setattr("token_plan_monitor.ui_tk.metered_views.ImageTk.PhotoImage", lambda img, **_kw: img)

    bar.set_rows((m_zero_a, m_zero_b), value_mode="tokens")
    assert m_zero_a.cost == Decimal("0")
    assert len(bar._segments) == 2
    assert "300" in bar._segments[0][2]
    assert "75%" in bar._segments[0][2]
    assert "$" not in bar._segments[0][2]

    bar.set_rows((m_priced,), value_mode="cost")
    assert "$" in bar._segments[0][2]


def test_p1_4_show_main_view_clamps_hidden_and_iconic_restore(monkeypatch) -> None:
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_popup.apply_window_effects", lambda *_a, **_kw: None)
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_popup.flush_view_layout", lambda *_a: None)
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_popup.sync_popup_view_switch", lambda *_a, **_kw: None)
    monkeypatch.setattr("token_plan_monitor.ui_tk.motion.cancel_window_fade", lambda *_a: None)
    monkeypatch.setattr("token_plan_monitor.ui_tk.motion.fade_in_window", lambda *_a: None)
    monkeypatch.setattr("token_plan_monitor.ui_tk.motion.prefers_reduced_motion", lambda: True)

    def _make_frame():
        return SimpleNamespace(
            winfo_manager=lambda: "grid",
            grid=MagicMock(),
            tkraise=MagicMock(),
            grid_remove=MagicMock(),
            update_idletasks=MagicMock(),
        )

    popup = SimpleNamespace(
        winfo_exists=lambda: True,
        winfo_viewable=lambda: False,
        state=lambda: "withdrawn",
        deiconify=MagicMock(),
        update_idletasks=MagicMock(),
        lift=MagicMock(),
        focus_force=MagicMock(),
        _chrome=SimpleNamespace(set_title=MagicMock(), sync_region=MagicMock()),
    )
    clamp = MagicMock()
    ui = SimpleNamespace(
        popup=popup,
        popup_geometry=SimpleNamespace(initialized=True, set_minimum=MagicMock(), suspend_save=False, normal=True),
        colors=LIGHT.colors,
        _active_view="overview",
        _nav_var=SimpleNamespace(set=MagicMock()),
        _overview_frame=_make_frame(),
        _tokens_frame=_make_frame(),
        _history_frame=_make_frame(),
        _settings_frame=_make_frame(),
        _view_stack=None,
        _settings_dialog=None,
        _state=MonitorViewState(provider="claude"),
        theme_ctrl=SimpleNamespace(_clamp_toplevel_to_work_area=clamp),
    )
    ctrl = PopupController(ui)
    ctrl._apply_view_size = MagicMock()
    ctrl._ensure_popup_positioned = MagicMock()

    ctrl._show_main_view("overview", show_window=True)
    clamp.assert_called_once_with(popup)

    clamp.reset_mock()
    popup.winfo_viewable = lambda: True
    popup.state = lambda: "iconic"
    ctrl._show_main_view("overview", show_window=True, activate=True)
    popup.deiconify.assert_called()
    clamp.assert_called_once_with(popup)


def test_p1_5_p2_12_dpi_marshaling_style_scale_invalidation_and_region(monkeypatch) -> None:
    chrome = WindowChrome.__new__(WindowChrome)
    chrome.hwnd = 100
    chrome.old_proc = 0
    chrome._subclassed_hwnd = 0
    chrome._dpi = 96
    chrome._resize_edge = 6
    chrome._corner_radius = 20
    chrome._bg_brush = 0
    chrome.last_region = None
    chrome.pending = None
    chrome._dpi_pending = None
    seen_dpi: list[int] = []
    chrome._on_dpi_change = seen_dpi.append
    chrome._on_display_change = None

    class _ForbiddenTk:
        def __getattr__(self, name):
            raise AssertionError(f"WNDPROC must not touch Tk window: {name}")

    chrome.window = _ForbiddenTk()
    chrome.user = SimpleNamespace(
        IsIconic=lambda _h: False,
        IsZoomed=lambda _h: False,
        GetWindowRect=lambda _h, _r: False,
        SetWindowPos=MagicMock(),
        SetWindowRgn=MagicMock(return_value=0),
    )
    chrome.gdi = SimpleNamespace(CreateRoundRectRgn=MagicMock(return_value=777), DeleteObject=MagicMock())

    assert chrome._wndproc(100, 0x02E0, (144 << 16) | 144, 0) == 0
    assert chrome._dpi == 144
    assert seen_dpi == [144]

    # sync_region must NOT cache last_region when SetWindowRgn fails (non-zoomed)
    def _fill_rect(_h, ptr):
        r = ctypes.cast(ptr, ctypes.POINTER(ctypes.wintypes.RECT)).contents
        r.left, r.top, r.right, r.bottom = 0, 0, 400, 300
        return 1

    chrome.user.GetWindowRect = _fill_rect
    chrome.sync_region(redraw=False)
    assert chrome.last_region is None
    chrome.gdi.DeleteObject.assert_called_once_with(777)

    chrome.user.SetWindowRgn = MagicMock(return_value=1)
    chrome.sync_region(redraw=False)
    assert chrome.last_region == (400, 300, False, chrome._corner_radius)

    # WM_WINDOWPOSCHANGING skips clamping on SWP_HIDEWINDOW (0x0080) and SWP_NOSIZE|SWP_NOMOVE (0x3)
    chrome.user.IsZoomed = lambda _h: True
    chrome.old_proc = 0
    chrome.user.DefWindowProcW = lambda *_a: 0
    monkeypatch.setattr("token_plan_monitor.ui_tk.window_chrome.work_area_for_hwnd", lambda _h: (0, 24, 1920, 1040))
    for skip_flags in (0x0080, 0x3):
        pos = _WINDOWPOS(hwnd=100, after=0, x=10, y=10, cx=500, cy=400, flags=skip_flags)
        chrome._wndproc(100, 0x46, 0, ctypes.addressof(pos))
        assert (pos.x, pos.y, pos.cx, pos.cy, pos.flags) == (10, 10, 500, 400, skip_flags)
    pos_clamp = _WINDOWPOS(hwnd=100, after=0, x=10, y=10, cx=500, cy=400, flags=0x1)
    chrome._wndproc(100, 0x46, 0, ctypes.addressof(pos_clamp))
    assert (pos_clamp.x, pos_clamp.y, pos_clamp.cx, pos_clamp.cy) == (0, 24, 1920, 1016)
    assert (pos_clamp.flags & 0x3) == 0

    # EventsController coalesces dpi_change and calls sync_region + apply_popup_dpi_change
    applied: list[int] = []
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_events.apply_popup_dpi_change", lambda _u, d: applied.append(d))
    ev_chrome = SimpleNamespace(sync_region=MagicMock())
    ev_ui = SimpleNamespace(
        _closing=False,
        _event_poll_after=None,
        _events=queue.Queue(),
        _display_second=-1,
        _state=MonitorViewState(),
        _display=None,
        _multi_state=None,
        _render_state=MagicMock(),
        _settings_dialog=None,
        _defer_hidden_popup=False,
        claude_ctrl=SimpleNamespace(_drain_model_catalog=MagicMock()),
        codex_ctrl=SimpleNamespace(_drain_codex_model_catalog=MagicMock()),
        _popup_overview_visible=lambda: False,
        _instance=None,
        popup=SimpleNamespace(_chrome=ev_chrome),
        root=SimpleNamespace(after=lambda _ms, _cb: "a#1"),
    )
    ev_ui._process_events = lambda: None
    ev_ui._events.put(("dpi_change", 120))
    ev_ui._events.put(("dpi_change", 144))
    EventsController(ev_ui)._process_events()
    ev_chrome.sync_region.assert_called_once_with(redraw=False)
    assert applied == [144]

    # ThemeController._configure_style forwards _popup_scale
    rb = MagicMock()
    cb = MagicMock()
    sb = MagicMock()
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_theme.configure_rounded_buttons", rb)
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_theme.configure_checkbuttons", cb)
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_theme.configure_scrollbars", sb)
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_theme.ttk.Style", lambda _r: SimpleNamespace(theme_names=lambda: (), configure=MagicMock(), map=MagicMock()))
    t_ui = SimpleNamespace(
        root=object(), theme=LIGHT, colors=LIGHT.colors,
        font_family="Segoe UI", latin_font="Segoe UI", _popup_scale=1.5, px=lambda n: n,
    )
    ThemeController(t_ui)._configure_style()
    assert rb.call_args.kwargs["scale"] == 1.5
    assert cb.call_args.kwargs["scale"] == 1.5
    assert sb.call_args.kwargs["scale"] == 1.5

    # apply_popup_dpi_change invalidates all three render signatures
    dpi_chrome = SimpleNamespace(sync_region=MagicMock())
    ctrl = SimpleNamespace(
        popup=SimpleNamespace(winfo_exists=lambda: True, update_idletasks=MagicMock(), _chrome=dpi_chrome),
        _agents_render_sig=("a",),
        _metered_render_sig=("m",),
        _all_plans_sig=("p",),
    )
    popup_dpi.apply_popup_dpi_change(ctrl, 144)
    assert ctrl._agents_render_sig is None
    assert ctrl._metered_render_sig is None
    assert ctrl._all_plans_sig is None
    dpi_chrome.sync_region.assert_called_once_with(redraw=False)


def test_p1_6_rounded_panel_binds_map(monkeypatch) -> None:
    binds: list[str] = []
    monkeypatch.setattr(tk.Frame, "__init__", lambda self, *_a, **_kw: None)
    monkeypatch.setattr(tk, "Label", lambda *_a, **_kw: SimpleNamespace(place=MagicMock()))
    monkeypatch.setattr(tk, "Frame", lambda *_a, **_kw: SimpleNamespace(pack=MagicMock()))
    monkeypatch.setattr(RoundedPanel, "bind", lambda self, seq, *_a, **_kw: binds.append(seq))
    monkeypatch.setattr("token_plan_monitor.ui_tk.tk_widgets.dpi_scale", lambda _m: 1.0)
    RoundedPanel(object(), fill=LIGHT.colors["card"], background=LIGHT.colors["surface"])
    assert "<Map>" in binds


def test_p2_7_phase_photo_cache_per_toplevel_and_destroy_cleanup(monkeypatch) -> None:
    popup_agents_rows._PHASE_PHOTO_CACHE.clear()
    monkeypatch.setattr("token_plan_monitor.ui_tk.popup_agents_rows.phase_icon_image", lambda *_a, **_kw: object())
    monkeypatch.setattr("token_plan_monitor.ui_tk.popup_agents_rows.ImageTk.PhotoImage", lambda img, **_kw: SimpleNamespace(img=img))

    class _Host:
        def __init__(self, name: str) -> None:
            self.name = name
            self.bindings: dict[str, list] = {}

        def winfo_toplevel(self):
            return self

        def bind(self, seq: str, fn, add: bool = False):
            self.bindings.setdefault(seq, []).append(fn)

        def __str__(self) -> str:
            return self.name  # Same Tk path string for both hosts

    h1, h2 = _Host(".!toplevel"), _Host(".!toplevel")
    p1 = popup_agents_rows.cached_phase_photo(h1, "running", 9, "#111", "#fff")
    p2 = popup_agents_rows.cached_phase_photo(h2, "running", 9, "#111", "#fff")
    assert p1 is not p2
    assert len(h1._phase_photo_cache) == 1
    assert len(h2._phase_photo_cache) == 1

    # Trigger <Destroy> on h1 only
    for cb in h1.bindings["<Destroy>"]:
        cb(SimpleNamespace(widget=h1))
    assert h1 not in popup_agents_rows._PHASE_PHOTO_CACHE
    assert h1._phase_photo_cache is None
    assert h2 in popup_agents_rows._PHASE_PHOTO_CACHE
    popup_agents_rows._PHASE_PHOTO_CACHE.clear()


def test_p2_8_settings_close_reverts_preview_even_after_prior_commit() -> None:
    app = SimpleNamespace(
        theme_mode="light",
        settings_window=None,
        settings_body=None,
        _settings_dialog=None,
        _closing=False,
        popup=None,
        dismiss_onboarding=MagicMock(),
        theme_ctrl=SimpleNamespace(_set_theme=MagicMock()),
    )
    dialog = SettingsDialog.__new__(SettingsDialog)
    dialog.app = app
    dialog.window = None
    dialog.container = None
    dialog._embedded = False
    dialog.original_mode = "dark"
    dialog._appearance_committed = True  # Saved earlier in session
    dialog.pages = {}
    dialog._built_pages = set()
    dialog.metered_panel = None
    dialog.claude_panel = None
    dialog.codex_panel = None

    dialog.close(commit=False)
    app.theme_ctrl._set_theme.assert_called_once_with("dark")

    app.theme_ctrl._set_theme.reset_mock()
    dialog.original_mode = "light"
    dialog._appearance_committed = False
    dialog.close(commit=False)
    app.theme_ctrl._set_theme.assert_not_called()


def test_p2_9_export_currency_resolution(tmp_path: Path, monkeypatch) -> None:
    now = datetime(2026, 12, 15, tzinfo=UTC)
    bucket = DailyCostBucket(date="2026-12-15", account_id="a1", currency="CNY")
    a1 = MeteredAccountState(config=MeteredAccountConfig(account_id="a1", provider=METERED_PROVIDER_VOLCENGINE, label="A1", currency="CNY"))
    a2 = MeteredAccountState(config=MeteredAccountConfig(account_id="a2", provider="openai_compatible", label="A2", currency="EUR", enabled=True))

    win = SimpleNamespace(
        view_mode="metered",
        range_key="7d",
        chart_end=now,
        metered_account="a1",
        metered_currency="USD",
        metered_state=MeteredViewState(accounts=(a1, a2), daily_buckets=(bucket,)),
        export_csv_button=MagicMock(),
        export_json_button=MagicMock(),
        window=None,
    )
    assert history_export._resolve_export_currency(win) == "CNY"
    win.metered_account = None
    assert history_export._resolve_export_currency(win) == "USD"
    win.metered_currency = None
    assert history_export._resolve_export_currency(win) == "CNY"
    win.metered_state = MeteredViewState(accounts=(), daily_buckets=(bucket,))
    assert history_export._resolve_export_currency(win) == "CNY"

    seen_currencies: list[str] = []
    dest = tmp_path / "out.csv"
    monkeypatch.setattr(history_export.core_export, "filter_metered_daily_buckets", lambda b, *_a, **_kw: list(b), raising=False)
    monkeypatch.setattr(
        history_export.core_export,
        "export_metered_daily_buckets_csv",
        lambda _b, currency_code="": seen_currencies.append(currency_code) or "ok",
        raising=False,
    )
    monkeypatch.setattr(history_export.filedialog, "asksaveasfilename", lambda **_kw: str(dest))
    monkeypatch.setattr(history_export.messagebox, "showinfo", lambda *_a, **_kw: None)
    history_export.export_history_file(win, "csv")
    assert seen_currencies == ["CNY"]


def test_p2_10_history_render_signature_tracks_multi_state_items() -> None:
    st1 = MonitorViewState(target_id="t1", provider="claude", region="global", account_label="Work")
    st2 = MonitorViewState(target_id="t1", provider="claude", region="global", account_label="Personal")
    win = SimpleNamespace(
        view_mode="plan",
        state=st1,
        metered_state=MeteredViewState(),
        metered_currency="CNY",
        metered_account=None,
        metered_metric="cost",
        app=SimpleNamespace(theme=LIGHT),
        range_key="7d",
        plan="all",
        kind="all",
        table_expanded=set(),
        multi_state=MultiPlanViewState(items=(st1,), active_target_id="t1"),
    )
    sig1 = history_metered.build_history_render_signature(win, 400.0)
    win.multi_state = MultiPlanViewState(items=(st2,), active_target_id="t1")
    sig2 = history_metered.build_history_render_signature(win, 400.0)
    assert sig1 != sig2


def test_p2_11_rounded_radius_updates_on_dpi_change(monkeypatch) -> None:
    monkeypatch.setattr("token_plan_monitor.ui_tk.desktop_widget.dpi_scale", lambda _w: 1.5)
    monkeypatch.setattr("token_plan_monitor.ui_tk.desktop_widget.set_rounded_region", MagicMock())
    dw = DesktopWidget.__new__(DesktopWidget)
    dw._closed = False
    dw._scale = 1.0
    dw._state = MonitorViewState()
    dw._display = SimpleNamespace()
    dw.window = SimpleNamespace(winfo_exists=lambda: True)
    dw.card = SimpleNamespace(scale=1.0, rescale=MagicMock())
    dw.geometry = SimpleNamespace(set_minimum=MagicMock())
    dw.min_size = lambda: (200, 100)
    dw._sync_min_height = MagicMock()
    dw.render = MagicMock()
    assert dw._sync_dpi_scale() is True
    assert dw.window._rounded_radius == round(16 * 1.5)

    monkeypatch.setattr("token_plan_monitor.ui_tk.card_hover.dpi_scale", lambda _w: 1.5)
    hp = CardHoverPreview.__new__(CardHoverPreview)
    hp.root = object()
    hp._win = SimpleNamespace(winfo_exists=lambda: True)
    hp._canvas = None
    hp.scale = 1.0
    hp._visible = False
    hp._last_payload = None
    assert hp._sync_dpi_scale() is True
    assert hp._win._rounded_radius == round(HOVER_CARD_RADIUS * 1.5)


def test_p2_13_fill_codex_metered_proxy_switches_to_bearer(monkeypatch) -> None:
    events: list[tuple[str, object]] = []
    api_entry = SimpleNamespace(
        winfo_exists=lambda: True,
        delete=lambda a, b: events.append(("delete", (a, b))),
        insert=lambda i, val: events.append(("insert", (i, val))),
    )
    base_entry = SimpleNamespace(winfo_exists=lambda: True, delete=MagicMock(), insert=MagicMock())
    auth_var = SimpleNamespace(set=lambda v: events.append(("var_set", v)))
    auth_seg = SimpleNamespace(set_selected=lambda k, animate=True: events.append(("seg_set", (k, animate))))
    panel = SimpleNamespace(
        feedback_label=MagicMock(),
        auth_style_var=auth_var,
        auth_seg=auth_seg,
        _sync_auth_fields=lambda k: events.append(("sync", k)),
    )
    dialog = SimpleNamespace(
        entries={"codex_base_url": base_entry, "codex_api_key": api_entry},
        codex_provider="volcengine",
        codex_panel=panel,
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
    ui_host = SimpleNamespace(
        _settings_dialog=dialog,
        _metered_state=SimpleNamespace(accounts=(acct,), proxy_running=True, proxy_port=19000, proxy_token="tok-123"),
        runtime=SimpleNamespace(codex_state=None, metered_monitor=None),
    )
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_codex.show_codex_feedback", lambda *_a, **_kw: None)
    CodexUiController(ui_host).fill_codex_metered_proxy("volcengine")
    assert events == [
        ("seg_set", ("bearer", False)),
        ("sync", "bearer"),
        ("delete", (0, "end")),
        ("insert", (0, "tok-123")),
    ]


def test_tk_codex_modal_close_claude_region_guard_and_env_key_refresh(monkeypatch) -> None:
    from token_plan_monitor.ui_tk.ui_claude import ClaudeUiController

    # 1. Codex refresh aborts cleanly without AttributeError if dialog closes during confirmation modal
    codex_ctrl_state = SimpleNamespace(
        catalog_inflight=set(),
        catalog_status={},
        set_catalog_status_entry=MagicMock(),
        check_catalog_origin=lambda _p, _u: ("https://proxy.example.com", False),
        start_model_fetch=MagicMock(return_value=True),
        catalog_status_for=lambda _p, **_kw: ("ok", "neutral"),
    )
    panel = SimpleNamespace(
        auth_style_var=SimpleNamespace(get=lambda: "bearer"),
        plan_combo=None,
        catalog_status_label=SimpleNamespace(winfo_exists=lambda: True, configure=MagicMock()),
        set_status=MagicMock(),
        set_refreshing=MagicMock(),
    )
    entries = {
        "codex_base_url": SimpleNamespace(winfo_exists=lambda: True, get=lambda: "https://proxy.example.com/v1"),
        "codex_api_key": SimpleNamespace(winfo_exists=lambda: True, get=lambda: "sk-custom"),
        "codex_region": SimpleNamespace(winfo_exists=lambda: True, get=lambda: "cn-beijing"),
        "codex_env_key": SimpleNamespace(winfo_exists=lambda: True, get=lambda: ""),
    }
    dialog = SimpleNamespace(
        window=SimpleNamespace(winfo_exists=lambda: True),
        hookup_target="codex",
        codex_provider="volcengine",
        codex_panel=panel,
        entries=entries,
    )
    ui_host = SimpleNamespace(
        _settings_dialog=dialog,
        _metered_state=None,
        _codex_key_drafts={},
        codex_inference_key=None,
        codex_path_override=None,
        settings_window=None,
        root=None,
        runtime=SimpleNamespace(codex_state=codex_ctrl_state, metered_monitor=None),
    )

    def _confirm_and_close(_lines, **_kw):
        dialog.codex_panel = None
        ui_host._settings_dialog = None
        return True

    codex_ui = CodexUiController(ui_host)
    codex_ui.confirm_codex_write = _confirm_and_close
    codex_ui.refresh_codex_models("volcengine")
    codex_ctrl_state.start_model_fetch.assert_not_called()

    # 2. Codex env_key mode reads os.environ[env_key]
    dialog.codex_panel = panel
    ui_host._settings_dialog = dialog
    panel.auth_style_var = SimpleNamespace(get=lambda: "env_key")
    entries["codex_env_key"] = SimpleNamespace(winfo_exists=lambda: True, get=lambda: "TEST_ARK_ENV_KEY")
    entries["codex_base_url"] = SimpleNamespace(winfo_exists=lambda: True, get=lambda: "https://ark.cn-beijing.volces.com/api/plan/v3")
    codex_ctrl_state.check_catalog_origin = lambda _p, _u: ("https://ark.cn-beijing.volces.com", True)
    monkeypatch.setenv("TEST_ARK_ENV_KEY", "sk-from-env")
    codex_ui.refresh_codex_models("volcengine")
    codex_ctrl_state.start_model_fetch.assert_called_once_with(
        "volcengine", "https://ark.cn-beijing.volces.com/api/plan/v3", "sk-from-env", manual=True, proxy_token=""
    )

    # 3. Claude catalog_fetch_target does not KeyError on claude_region when hookup_target == "codex"
    c_dialog = SimpleNamespace(
        window=SimpleNamespace(winfo_exists=lambda: True),
        hookup_target="codex",
        claude_provider="bailian",
        claude_panel=None,
        entries={},
    )
    c_ui_host = SimpleNamespace(
        _settings_dialog=c_dialog,
        _claude_key_drafts={},
        inference_key=None,
        _fetch_model_ids=lambda *_a, **_kw: (),
        claude_paths_override=None,
        storage=SimpleNamespace(),
        runtime=None,
    )
    c_ui = ClaudeUiController(c_ui_host)
    base_url, key = c_ui.catalog_fetch_target("bailian")
    assert "maas.aliyuncs.com" in base_url
    assert key == ""

    # 4. Own local proxy bypasses confirmation, allows empty api_key with proxy_token, and skips stale URL status
    cl_panel = SimpleNamespace(
        entries={
            "base_url": SimpleNamespace(winfo_exists=lambda: True, get=lambda: "http://127.0.0.1:18123/p/acct1/anthropic"),
            "api_key": SimpleNamespace(winfo_exists=lambda: True, get=lambda: ""),
        },
        ark_plan_combo=None,
        set_status=MagicMock(),
        set_refreshing=MagicMock(),
        apply_catalog_options=MagicMock(),
    )
    cl_dialog = SimpleNamespace(
        window=SimpleNamespace(winfo_exists=lambda: True),
        hookup_target="claude",
        claude_provider="bailian",
        claude_panel=cl_panel,
        entries={"claude_region": SimpleNamespace(winfo_exists=lambda: True, get=lambda: "cn-beijing")},
    )
    cl_state = SimpleNamespace(
        catalog_inflight=set(),
        catalog_status={},
        key_drafts={},
        last_fetched_url={"bailian": "https://other-url.example.com/apps/anthropic"},
        set_catalog_status_entry=MagicMock(),
        start_model_fetch=MagicMock(return_value=True),
        drain_catalog_events=lambda: [("bailian", ("m1",), None)],
    )
    cl_host = SimpleNamespace(
        _settings_dialog=cl_dialog,
        _metered_state=SimpleNamespace(proxy_running=True, proxy_port=18123, proxy_token="ptok-xyz"),
        _claude_key_drafts={},
        _catalog_inflight=set(),
        _applying_claude=False,
        inference_key=None,
        _fetch_model_ids=lambda *_a, **_kw: (),
        claude_paths_override=None,
        storage=SimpleNamespace(),
        runtime=SimpleNamespace(claude_state=cl_state, metered_monitor=None),
    )
    cl_ui = ClaudeUiController(cl_host)
    cl_ui._confirm_catalog_origin = MagicMock(side_effect=AssertionError("must not prompt for own proxy"))
    cl_ui.refresh_models("bailian")
    cl_state.start_model_fetch.assert_called_once_with(
        "bailian", "http://127.0.0.1:18123/p/acct1/anthropic", "", manual=True, proxy_token="ptok-xyz"
    )
    cl_panel.set_status.reset_mock()
    cl_ui._drain_model_catalog()
    cl_panel.set_status.assert_not_called()
    cl_panel.apply_catalog_options.assert_not_called()

    # 5. Volcengine Agent Plan manual refresh proceeds without inference api_key; blank base_url warns URL
    cl_state.start_model_fetch.reset_mock()
    cl_dialog.claude_provider = "volcengine"
    cl_panel.entries["base_url"] = SimpleNamespace(
        winfo_exists=lambda: True, get=lambda: "https://ark.cn-beijing.volces.com/api/plan"
    )
    cl_panel.entries["api_key"] = SimpleNamespace(winfo_exists=lambda: True, get=lambda: "")
    cl_ui.refresh_models("volcengine")
    cl_state.start_model_fetch.assert_called_once_with(
        "volcengine", "https://ark.cn-beijing.volces.com/api/plan", "", manual=True, proxy_token=""
    )
    cl_state.start_model_fetch.reset_mock()
    cl_panel.entries["base_url"] = SimpleNamespace(winfo_exists=lambda: True, get=lambda: "")
    cl_ui.refresh_models("volcengine")
    cl_state.start_model_fetch.assert_not_called()
    assert "Base URL" in cl_state.set_catalog_status_entry.call_args[0][1]

    # 6. Codex manual refresh & auto-fetch bypass missing env_key / api_key for Volcengine Plan
    codex_ctrl_state.start_model_fetch.reset_mock()
    codex_ctrl_state.should_auto_fetch = lambda *_a, **_kw: True
    monkeypatch.delenv("TEST_ARK_ENV_KEY", raising=False)
    ui_host._state = SimpleNamespace(provider="volcengine", snapshot=object())
    ui_host._multi_state = None
    codex_ui.refresh_codex_models("volcengine")
    codex_ctrl_state.start_model_fetch.assert_called_once_with(
        "volcengine", "https://ark.cn-beijing.volces.com/api/plan/v3", "", manual=True, proxy_token=""
    )
    codex_ctrl_state.start_model_fetch.reset_mock()
    codex_ui.maybe_auto_fetch_codex("volcengine")
    codex_ctrl_state.start_model_fetch.assert_called_once_with(
        "volcengine", "https://ark.cn-beijing.volces.com/api/plan/v3", "", manual=False
    )
