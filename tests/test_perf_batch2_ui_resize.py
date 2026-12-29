"""Perf Batch 2 (pure UI) regression suite: LiveResizeCoordinator, SharedPulseClock,
two-stage resize, Win32 chrome hooks, DesktopWidget/QuotaCard, and main-thread de-blocking.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
import tkinter as tk
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk
from types import SimpleNamespace
from typing import Any

import pytest

from token_plan_monitor.agent.models import AgentActivitySnapshot, AgentSession
from token_plan_monitor.core.agent_discovery_probe import AgentProbeStatus
from token_plan_monitor.core.agent_prefs import AgentPreferences
from token_plan_monitor.core.appearance import LIGHT
from token_plan_monitor.core.models import (
    Credentials,
    MonitorViewState,
    Settings,
)
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import MeteredViewState, TokenIslandSummary
from token_plan_monitor.metered.token_stats import (
    TokenActivityBucket,
    TokenDimensionCounts,
    TokenStatsSnapshot,
    build_token_island_summary,
)
from token_plan_monitor.ui_tk import (
    aa_text,
    agent_island_renderer,
    agent_island_tokens,
    desktop_widget,
    desktop_widget_input,
    motion,
    motion_core,
    popup_agents,
    quota_card,
    resize_coordinator,
    settings_account_state,
    settings_agents_page,
    tk_containers,
    tk_controls,
    tk_widgets,
    token_stats_sparkline,
    ui_events,
    ui_lifecycle,
    ui_popup,
    ui_theme,
    ui_tray,
    window_chrome,
)


def theme_colors(_mode: str = "light") -> dict[str, str]:
    return dict(LIGHT.colors)


@pytest.fixture(scope="module")
def tk_root():
    if sys.platform != "win32":
        pytest.skip("Windows Tk GUI")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    root.withdraw()
    yield root
    resize_coordinator.shared_pulse_clock().stop()
    try:
        root.destroy()
    except tk.TclError:
        pass


def _pump(root: tk.Misc, ms: int = 40) -> None:
    root.update()
    deadline = time.monotonic() + ms / 1000.0
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.005)


def _sample_sparkline_snapshot() -> TokenStatsSnapshot:
    now = datetime.now(UTC)
    buckets = tuple(
        TokenActivityBucket(
            label=f"04-{i + 1:02d}",
            start_at=now - timedelta(days=30 - i),
            end_at=now - timedelta(days=29 - i),
            usage=TokenDimensionCounts(
                input_tokens=1000 * (i + 1),
                pure_output_tokens=500 * (i + 1),
                output_tokens=500 * (i + 1),
                cache_read_tokens=200 * (i + 1),
                cache_write_tokens=100 * (i + 1),
                requests=5,
            ),
            by_model=(
                (
                    "claude-sonnet-4-6",
                    TokenDimensionCounts(
                        input_tokens=1000 * (i + 1),
                        pure_output_tokens=500 * (i + 1),
                        output_tokens=500 * (i + 1),
                        cache_read_tokens=200 * (i + 1),
                        cache_write_tokens=100 * (i + 1),
                        requests=5,
                    ),
                ),
            ),
            is_current=(i == 29),
        )
        for i in range(30)
    )
    totals = TokenDimensionCounts(
        input_tokens=sum(b.usage.input_tokens for b in buckets),
        pure_output_tokens=sum(b.usage.pure_output_tokens for b in buckets),
        output_tokens=sum(b.usage.output_tokens for b in buckets),
        cache_read_tokens=sum(b.usage.cache_read_tokens for b in buckets),
        cache_write_tokens=sum(b.usage.cache_write_tokens for b in buckets),
        requests=sum(b.usage.requests for b in buckets),
    )
    return TokenStatsSnapshot(
        range_key="30d",
        source_filter="all",
        model_filter=None,
        sort_key="total",
        generated_at=now,
        session_started_at=now - timedelta(hours=1),
        totals=totals,
        all_totals=totals,
        models=(),
        all_models=(),
        buckets=buckets,
        live_tokens_per_min=120,
        live_active=True,
        active_model="claude-sonnet-4-6",
        recent_delta_tokens=400,
        available_sources=("all",),
        available_models=("claude-sonnet-4-6",),
        has_any_data=True,
        log_reader_active=True,
        proxy_running=False,
    )


# ---------------------------------------------------------------------------
# 1. 60x <Configure> storm: Stage-A 0 update_idletasks, 0 Font(), coalesced
#    redraws <= 30, Stage-B restores ScrollableBody anchor_y & scrollregion,
#    ScrollableBody Stage-A width batching, coordinator <Destroy> cleanup.
# ---------------------------------------------------------------------------


def test_configure_storm_60x_two_stage_and_scrollable_body_restore(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    colors = theme_colors("light")
    top = tk.Toplevel(tk_root)
    top.geometry("460x360+40+40")
    body = tk_containers.ScrollableBody(top, colors)
    body.pack(fill="both", expand=True)

    panel = tk_widgets.RoundedPanel(
        body.content, fill=colors["card"], outline=colors["border"], background=colors["surface"]
    )
    panel.pack(fill="x", padx=8, pady=6)
    prog = tk_widgets.RoundedProgress(
        panel.content, background=colors["card"], trough=colors["well_inset"], height=8
    )
    prog.pack(fill="x", padx=8, pady=4)
    prog.set(65.0, colors["accent"])
    seg = tk_controls.SegmentedBar(
        panel.content, colors, "Segoe UI", [("a", "A"), ("b", "B")], selected_key="a"
    )
    seg.pack(fill="x", padx=8, pady=4)
    spark = token_stats_sparkline.LiveTokenSparkline(panel.content, colors, "Segoe UI", height=90)
    spark.pack(fill="x", padx=8, pady=4)
    spark.set_snapshot(_sample_sparkline_snapshot())
    for i in range(18):
        ttk.Label(body.content, text=f"Row {i} " + ("long wrapped description " * 5)).pack(
            fill="x", padx=8, pady=4
        )
    _pump(tk_root, 50)

    # Scroll down to establish a non-zero anchor_y before Stage-A resize
    body.canvas.configure(scrollregion=body.canvas.bbox("all"))
    body.canvas.yview_moveto(0.35)
    _pump(tk_root, 20)
    anchor_before = float(body.canvas.canvasy(0))
    assert anchor_before > 10.0

    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None

    idletasks_calls = 0
    font_creations = 0
    item_width_calls = 0
    panel_redraws = 0

    orig_idletasks = tk.Misc.update_idletasks
    orig_font_init = tkfont.Font.__init__
    orig_itemconfigure = body.canvas.itemconfigure
    orig_panel_draw = panel._redraw

    def _spy_idletasks(self: tk.Misc) -> None:
        nonlocal idletasks_calls
        idletasks_calls += 1
        orig_idletasks(self)

    def _spy_font_init(self: tkfont.Font, *args: Any, **kwargs: Any) -> None:
        nonlocal font_creations
        font_creations += 1
        orig_font_init(self, *args, **kwargs)

    def _spy_itemconfigure(tag_or_id: Any, cnf: Any = None, **kw: Any) -> Any:
        nonlocal item_width_calls
        if tag_or_id == body.item and "width" in kw:
            item_width_calls += 1
        return orig_itemconfigure(tag_or_id, cnf, **kw)

    def _spy_panel_draw(*args: Any, **kwargs: Any) -> Any:
        nonlocal panel_redraws
        panel_redraws += 1
        return orig_panel_draw(*args, **kwargs)

    monkeypatch.setattr(tk.Misc, "update_idletasks", _spy_idletasks)
    monkeypatch.setattr(tkfont.Font, "__init__", _spy_font_init)
    monkeypatch.setattr(body.canvas, "itemconfigure", _spy_itemconfigure)
    monkeypatch.setattr(panel, "_redraw", _spy_panel_draw)

    coord.begin_resize(from_win32=True)
    assert coord.in_live_resize is True

    for i in range(60):
        w = 460 + (i % 30) * 8
        h = 360 + (i % 15) * 4
        ev = SimpleNamespace(width=w, height=h)
        body._resize(ev)  # type: ignore[arg-type]
        panel._schedule_redraw(ev)  # type: ignore[arg-type]
        prog._schedule_configure_redraw(ev)  # type: ignore[arg-type]
        seg._on_configure(ev)  # type: ignore[arg-type]
        spark._on_configure(ev)  # type: ignore[arg-type]

    assert idletasks_calls == 0
    assert font_creations == 0
    assert item_width_calls <= 30
    assert panel_redraws <= 30

    # Stage-B atomic settle restores exact width, scrollregion and anchor_y
    top.geometry("620x400+40+40")
    _pump(tk_root, 40)
    coord.end_resize()
    _pump(tk_root, 40)
    assert coord.in_live_resize is False
    assert item_width_calls >= 1
    assert body.canvas.cget("scrollregion")
    anchor_after = float(body.canvas.canvasy(0))
    assert abs(anchor_after - anchor_before) <= 120.0

    # Destroy cleans up coordinator cleanly
    top.destroy()
    _pump(tk_root, 20)
    assert coord._destroyed is True
    assert top not in resize_coordinator._COORDINATORS


# ---------------------------------------------------------------------------
# 2. Win11 WindowChrome skips after_idle(_region) + Win32 WNDPROC messages
# ---------------------------------------------------------------------------


def test_win11_chrome_skips_region_and_handles_win32_messages(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    colors = theme_colors("light")
    top = tk.Toplevel(tk_root)
    top.geometry("480x360+40+40")
    _pump(tk_root, 20)

    setting_hits: list[str] = []
    wake_hits: list[int] = []
    chrome = window_chrome.WindowChrome(
        top,
        "Test",
        colors,
        "Segoe UI",
        lambda: None,
        on_setting_change=lambda: setting_hits.append("changed"),
        on_app_wake=lambda: wake_hits.append(1),
    )
    chrome._use_dwm_round = True
    chrome.pending = None
    region_calls: list[int] = []
    after_idle_calls: list[Any] = []
    with monkeypatch.context() as mp:
        mp.setattr(chrome, "_region", lambda: region_calls.append(1))
        mp.setattr(top, "after_idle", lambda cb, *a: after_idle_calls.append(cb) or "aid")
        chrome._schedule()
        chrome._configure(SimpleNamespace(widget=top, width=500, height=380))
    assert chrome.pending is None
    assert after_idle_calls == []
    assert region_calls == []

    # Win32 message dispatch: WM_ENTERSIZEMOVE / WM_EXITSIZEMOVE / WM_SETTINGCHANGE / WM_APP_WAKE
    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None
    stage_b_fired: list[int] = []
    coord.register_stage_b("test_hook", lambda: stage_b_fired.append(1), persistent=False)

    # Use a scoped monkeypatch context so real DefSubclassProc/user32 are intact during top.destroy()
    get_rect_calls = 0
    is_zoomed_calls = 0

    class _FakeUser:
        def GetWindowRect(self, *_a: Any) -> int:
            nonlocal get_rect_calls
            get_rect_calls += 1
            return 1

        def IsZoomed(self, *_a: Any) -> int:
            nonlocal is_zoomed_calls
            is_zoomed_calls += 1
            return 0

        def IsIconic(self, *_a: Any) -> int:
            return 0

    with monkeypatch.context() as mp:
        mp.setattr(chrome, "_previous", lambda h, m, w, lp: 0)
        mp.setattr(chrome, "user", _FakeUser())
        chrome._wndproc(100, 0x0231, 0, 0)  # WM_ENTERSIZEMOVE
        assert coord.in_live_resize is True

        chrome._wndproc(100, 0x0232, 0, 0)  # WM_EXITSIZEMOVE (pure Python, queues Stage-B)
        assert coord.in_live_resize is False
        assert stage_b_fired == []  # never re-enters _tkinter inside WNDPROC

        # WM_SETTINGCHANGE with "ImmersiveColorSet"
        buf = ctypes.create_unicode_buffer("ImmersiveColorSet")
        chrome._wndproc(100, 0x001A, 0, ctypes.addressof(buf))
        assert len(setting_hits) == 1

        # WM_APP_WAKE (WM_APP + 1 = 0x8001)
        prev_wakes = len(wake_hits)
        chrome._wndproc(100, resize_coordinator.WM_APP_WAKE, 0, 0)
        assert len(wake_hits) == prev_wakes + 1

        # WM_NCHITTEST reuses _cached_rect & _cached_zoomed without calling Win32 GetWindowRect/IsZoomed
        get_rect_calls = 0
        is_zoomed_calls = 0
        chrome._cached_rect = (100, 100, 500, 400)
        chrome._cached_zoomed = False
        lparam = (102 << 16) | 102  # top-left corner inside resize border
        hit = chrome._wndproc(100, 0x84, 0, lparam)
        assert hit == 13  # HTTOPLEFT
        assert get_rect_calls == 0
        assert is_zoomed_calls == 0
    # Tk-thread drain flushes the queued WM_EXITSIZEMOVE Stage-B settle cleanly
    assert resize_coordinator.drain_pending_stage_b() == 1
    assert stage_b_fired == [1]
    assert "0x02000000" in Path(window_chrome.__file__).read_text(encoding="utf-8")
    top.destroy()


# ---------------------------------------------------------------------------
# 3. 200 consecutive resizes GDI handle leak guard (Win32 GetGuiResources)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 GetGuiResources only")
def test_200_consecutive_resizes_gdi_handle_budget(tk_root: tk.Tk) -> None:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    user32.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    user32.GetGuiResources.restype = wintypes.DWORD
    proc = kernel32.GetCurrentProcess()
    GR_GDIOBJECTS = 0

    def gdi_count() -> int:
        return int(user32.GetGuiResources(proc, GR_GDIOBJECTS))

    colors = theme_colors("light")
    top = tk.Toplevel(tk_root)
    top.geometry("360x260+40+40")
    panel = tk_widgets.RoundedPanel(
        top, fill=colors["card"], outline=colors["border"], background=colors["surface"]
    )
    panel.pack(fill="both", expand=True, padx=6, pady=6)
    prog = tk_widgets.RoundedProgress(
        panel.content, background=colors["card"], trough=colors["well_inset"], height=8
    )
    prog.pack(fill="x", padx=8, pady=6)
    prog.set(50.0, colors["accent"])
    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None
    _pump(tk_root, 30)

    # Warm up caches before baseline measurement
    for i in range(10):
        top.geometry(f"{360 + (i % 5) * 16}x{260 + (i % 4) * 10}+40+40")
        tk_root.update()
    _pump(tk_root, 30)
    baseline = gdi_count()
    assert baseline > 0, "GetGuiResources must return real GDI object count"

    quarter_samples: list[int] = []
    for i in range(200):
        if i % 25 == 0:
            coord.begin_resize(from_win32=True)
        w = 340 + (i % 20) * 12
        h = 240 + (i % 15) * 8
        top.geometry(f"{w}x{h}+40+40")
        ev = SimpleNamespace(width=w, height=h)
        panel._schedule_redraw(ev)  # type: ignore[arg-type]
        prog._schedule_configure_redraw(ev)  # type: ignore[arg-type]
        if i % 25 == 24:
            coord.end_resize()
            tk_root.update()
        if (i + 1) % 50 == 0:
            _pump(tk_root, 20)
            quarter_samples.append(gdi_count())

    _pump(tk_root, 40)
    after = gdi_count()
    delta = after - baseline
    top.destroy()
    _pump(tk_root, 20)

    assert delta <= 5, f"GDI objects grew by {delta} (baseline={baseline}, after={after}, quarters={quarter_samples})"
    # Must not grow monotonically across all 4 quarters
    assert not (
        quarter_samples[0] < quarter_samples[1] < quarter_samples[2] < quarter_samples[3]
        and (quarter_samples[3] - quarter_samples[0]) > 5
    )


# ---------------------------------------------------------------------------
# 4. SharedPulseClock auto-stops on 0 subscribers, hidden windows, or resize
# ---------------------------------------------------------------------------


def test_shared_pulse_clock_auto_stops_on_idle_hidden_and_resize(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = resize_coordinator.shared_pulse_clock()
    clock.stop()
    monkeypatch.setattr(motion_core, "_REDUCED_MOTION_OVERRIDE", False)
    monkeypatch.setattr(resize_coordinator, "prefers_reduced_motion", lambda: False)
    monkeypatch.setattr(resize_coordinator, "is_transitions_suppressed", lambda: False)

    top = tk.Toplevel(tk_root)
    top.geometry("200x120+60+60")
    lbl1 = tk.Label(top, text="a")
    lbl2 = tk.Label(top, text="b")
    lbl1.pack()
    lbl2.pack()
    _pump(tk_root, 30)

    phases_1: list[float] = []
    phases_2: list[float] = []
    d1 = motion.PulseDriver(lbl1, phases_1.append, period_ms=1000)
    d2 = motion.PulseDriver(lbl2, phases_2.append, period_ms=1200)
    d1.set_active(True)
    d2.set_active(True)

    assert clock.subscriber_count == 2
    assert clock.is_running is True

    # Entering live resize pauses the clock immediately (0 idle timers)
    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None
    coord.begin_resize(from_win32=True)
    assert clock.is_running is False

    # Exiting live resize wakes the clock
    coord.end_resize()
    assert clock.is_running is True

    # Hiding the window stops the clock on the next tick
    top.withdraw()
    _pump(tk_root, 90)
    assert clock.is_running is False

    # Unsubscribing all cleans up
    d1.set_active(False)
    d2.set_active(False)
    assert clock.subscriber_count == 0
    assert clock.is_running is False
    top.destroy()


# ---------------------------------------------------------------------------
# 5. ui_tray coalescing daemon queue (non-blocking) + PostMessageW wake
# ---------------------------------------------------------------------------


def test_ui_tray_coalescing_queue_non_blocking_and_post_message_wake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, Any]] = []
    done = threading.Event()

    class _SlowIcon:
        def __init__(self) -> None:
            self._title = ""
            self._icon: Any = None
            self.visible = True

        @property
        def title(self) -> str:
            return self._title

        @title.setter
        def title(self, value: str) -> None:
            time.sleep(0.03)
            self._title = value
            calls.append(("title", value))

        @property
        def icon(self) -> Any:
            return self._icon

        @icon.setter
        def icon(self, value: Any) -> None:
            self._icon = value
            calls.append(("icon", value))

        def update_menu(self) -> None:
            time.sleep(0.03)
            calls.append(("menu", self._title))
            if self._title == "t-14":
                done.set()

    fake_icon = _SlowIcon()
    event_gen_calls: list[Any] = []
    posted_msgs: list[tuple[int, int, int, int]] = []

    class _FakeUser32:
        def PostMessageW(self, hwnd: int, msg: int, wp: int, lp: int) -> int:
            posted_msgs.append((hwnd, msg, wp, lp))
            return 1

    monkeypatch.setattr(ui_tray, "_tray_user32", lambda: _FakeUser32())
    monkeypatch.setattr(ui_tray, "sys", SimpleNamespace(platform="win32"))

    ui = SimpleNamespace(
        icon=fake_icon,
        _tray_async_shell=True,
        _wake_hwnd=0x1234,
        root=SimpleNamespace(event_generate=lambda *a, **kw: event_gen_calls.append(a)),
        _commands=SimpleNamespace(put=lambda _c: None),
    )
    ctrl = ui_tray.TrayController(ui)
    t0 = time.perf_counter()
    for i in range(15):
        ctrl._enqueue_shell_update(fake_icon, icon=f"img-{i}", title=f"t-{i}", update_menu=True)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.08, f"Enqueue blocked caller for {elapsed:.3f}s"

    assert done.wait(timeout=2.0)
    ctrl._stop_shell_worker()
    # Latest title must win and redundant intermediates must be coalesced
    title_calls = [v for k, v in calls if k == "title"]
    assert title_calls[-1] == "t-14"
    assert len(title_calls) < 15

    # Cross-thread wake uses PostMessageW: WM_PAINT when _wake_hwnd is set, WM_APP_WAKE fallback otherwise
    ctrl._wake_main_thread()
    assert posted_msgs == [(0x1234, ui_tray._WM_PAINT, 0, 0)]
    posted_msgs.clear()
    ui._wake_hwnd = 0
    ui.popup = SimpleNamespace(_chrome=SimpleNamespace(hwnd=0x5678))
    ctrl._wake_main_thread()
    assert posted_msgs == [(0x5678, resize_coordinator.WM_APP_WAKE, 0, 0)]
    assert event_gen_calls == []


# ---------------------------------------------------------------------------
# 6. ui_events 8-10ms frame budget + live-resize deferral + WM_APP+1 wake
# ---------------------------------------------------------------------------


def test_ui_events_frame_budget_and_live_resize_deferral(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scheduled: list[tuple[int, Any]] = []
    handled_states: list[Any] = []

    class _FakeRoot:
        def after(self, ms: int, cb: Any) -> str:
            scheduled.append((ms, cb))
            return f"aid-{len(scheduled)}"

        def after_cancel(self, _aid: str) -> None:
            pass

    app = SimpleNamespace(
        root=_FakeRoot(),
        _closing=False,
        _events=ui_events.queue.Queue(),
        _event_poll_after=None,
        _settings_dialog=None,
        _display_second=int(time.time()),
        _state=MonitorViewState(provider="claude", status="ok"),
        _display=None,
        _multi_state=None,
        _last_rendered_multi_sig=None,
        _catalog_results=None,
        _render_state=lambda st, **_kw: (time.sleep(0.012), handled_states.append(("state", st))),
        _render_agents=lambda st: handled_states.append(("agent", st)),
        _render_metered=lambda st: handled_states.append(("metered", st)),
        _popup_overview_visible=lambda: False,
    )
    pump = ui_events.EventsController(app)

    # Frame budget: after 12ms _render_state (> 9ms budget), agent & metered defer to next 16ms tick
    monkeypatch.setattr(ui_events, "any_live_resizing", lambda: False)
    app._events.put(("state", "snap-1"))
    app._events.put(("agent", "agent-1"))
    app._events.put(("metered", "metered-1"))
    pump._process_events()
    assert handled_states == [("state", "snap-1")]
    assert pump._has_deferred_snapshots() is True
    assert scheduled[-1][0] == 16

    # Next tick finishes deferred agent + metered snapshots
    pump._process_events()
    assert ("agent", "agent-1") in handled_states
    assert ("metered", "metered-1") in handled_states

    # During live resize, non-urgent background snapshots remain deferred
    handled_states.clear()
    app._events.put(("state", "snap-2"))
    app._events.put(("agent", "agent-2"))
    app._events.put(("metered", "metered-2"))
    monkeypatch.setattr(ui_events, "any_live_resizing", lambda: True)
    pump._process_events()
    assert handled_states == []
    assert pump._has_deferred_snapshots() is True

    # Once resize ends, queued snapshots drain cleanly
    monkeypatch.setattr(ui_events, "any_live_resizing", lambda: False)
    pump._process_events()
    if pump._has_deferred_snapshots():
        pump._process_events()
    assert len(handled_states) == 3


# ---------------------------------------------------------------------------
# 7. probe_local_agents async placeholder, 60s cache, and destroy guard
# ---------------------------------------------------------------------------


def test_probe_local_agents_async_placeholder_cache_and_destroy_guard(
    tmp_path: Path, tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    from token_plan_monitor.ui_tk.ui import MonitorUI

    gate = threading.Event()
    probe_calls: list[int] = []

    def _slow_probe(active_ids: Any, *, extra_detected_ids: Any = None) -> dict[str, AgentProbeStatus]:
        probe_calls.append(1)
        gate.wait(timeout=2.0)
        return {
            "claude_code": AgentProbeStatus(
                detected=True,
                badge="已安装",
                detail="~/.claude detected",
            )
        }

    monkeypatch.setattr(settings_agents_page, "probe_local_agents", _slow_probe)
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui.tk.Tk", lambda: tk_root)
    monkeypatch.setattr(tk_root, "destroy", lambda: None)

    class _MemKeyring:
        def __init__(self) -> None:
            self.v: dict[tuple[str, str], str] = {}

        def get_password(self, s: str, u: str) -> str | None:
            return self.v.get((s, u))

        def set_password(self, s: str, u: str, val: str) -> None:
            self.v[(s, u)] = val

        def delete_password(self, s: str, u: str) -> None:
            self.v.pop((s, u), None)

    class _FakeMon:
        def update_preferences(self, _s: Settings) -> None:
            return None

        def update_configuration(self, _s: Any, _c: Any, *, query: bool = False) -> tuple[int, int]:
            return (1, 1)

        def stop(self, timeout: float = 0.0) -> None:
            return None

    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings(provider="volcengine", region="cn-beijing"))
    storage.save_credentials(Credentials("ak-b2", "sk-b2"), "volcengine")
    app = MonitorUI(_FakeMon(), storage)
    try:
        t0 = time.perf_counter()
        app.open_settings("agents")
        elapsed = time.perf_counter() - t0
        # Must return promptly with placeholders while slow probe is still blocked
        assert elapsed < 0.8
        dlg = app._settings_dialog
        assert dlg is not None and dlg.window is not None

        gate.set()
        _pump(tk_root, 150)
        assert len(probe_calls) == 1
        assert dlg._agent_probe_cache.get("claude_code") is not None

        # Close and reopen within 60s TTL -> hits cache (no extra probe)
        dlg.close()
        _pump(tk_root, 30)
        app.open_settings("agents")
        _pump(tk_root, 80)
        assert len(probe_calls) == 1
        assert app._settings_dialog is not None
        app._settings_dialog.close()
        _pump(tk_root, 30)

        # Invalidate cache and destroy dialog mid-probe -> 0 TclError when background finishes
        app._agent_probe_ttl_cache = None
        gate.clear()
        app.open_settings("agents")
        assert app._settings_dialog is not None
        app._settings_dialog.close()
        gate.set()
        _pump(tk_root, 120)
    finally:
        if getattr(app, "_settings_dialog", None) is not None:
            app._settings_dialog.close()
        app._closing = True


# ---------------------------------------------------------------------------
# 8. Cold CredentialVault async read with destroy/generation guard
# ---------------------------------------------------------------------------


def test_cold_vault_async_read_and_destroy_guard(tk_root: tk.Tk) -> None:
    gate = threading.Event()
    callbacks: list[Any] = []

    class _SlowStorage:
        def load_credentials(self, _provider: str, *, account_id: str | None = None) -> Credentials:
            gate.wait(timeout=2.0)
            return Credentials(access_key_id="AK-123", secret_access_key="SK-123")

    top = tk.Toplevel(tk_root)
    dialog = SimpleNamespace(window=top, storage=_SlowStorage(), _account_cred_gen=0)
    t0 = time.perf_counter()
    ready, _val, _err = settings_account_state.load_account_credentials_async(
        dialog,
        dialog.storage,
        "claude",
        "acc-1",
        lambda val, err: callbacks.append((val.access_key_id if val else None, err)),
    )
    assert ready is False
    assert (time.perf_counter() - t0) < 0.1
    gate.set()
    _pump(tk_root, 120)
    assert callbacks == [("AK-123", None)]

    # Destroy before vault returns -> callback suppressed, no TclError
    callbacks.clear()
    gate.clear()
    top2 = tk.Toplevel(tk_root)
    dialog2 = SimpleNamespace(window=top2, storage=_SlowStorage(), _account_cred_gen=0)
    settings_account_state.load_account_credentials_async(
        dialog2,
        dialog2.storage,
        "claude",
        "acc-2",
        lambda val, err: callbacks.append((val.token if val else None, err)),
    )
    top2.destroy()
    gate.set()
    _pump(tk_root, 120)
    assert callbacks == []
    top.destroy()


# ---------------------------------------------------------------------------
# 9. popup_agents S3: same-order skips pack_forget/HairlineSeam, after_idle,
#    and defers when overview hidden or in_live_resize
# ---------------------------------------------------------------------------


def test_popup_agents_s3_same_order_skip_rebuild_and_defer(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    colors = theme_colors("light")
    top = tk.Toplevel(tk_root)
    top.geometry("460x400+40+40")
    body = tk_containers.ScrollableBody(top, colors)
    body.pack(fill="both", expand=True)
    agent_panel = ttk.Frame(body.content)
    rows_frame = ttk.Frame(agent_panel)
    rows_frame.pack(fill="both", expand=True)

    now = datetime.now(UTC)
    s1 = AgentSession(
        agent_id="claude_code",
        label="Claude Code",
        phase="running",
        source="session_log",
        session_key="s1",
        detail="Task Alpha",
        started_at=now - timedelta(minutes=2),
        updated_at=now,
    )
    s2 = AgentSession(
        agent_id="codex",
        label="Codex",
        phase="waiting",
        source="session_log",
        session_key="s2",
        detail="Task Beta",
        started_at=now - timedelta(minutes=1),
        updated_at=now,
    )
    snap1 = AgentActivitySnapshot(sessions=(s1, s2), observed_at=now)
    app = SimpleNamespace(
        popup=top,
        popup_body=body,
        agent_panel=agent_panel,
        agent_rows_frame=rows_frame,
        agent_status_pill=None,
        agent_header_summary=None,
        agent_preferences=AgentPreferences(enabled=True),
        _agent_snapshot=snap1,
        _active_view="overview",
        colors=colors,
        px=lambda n: n,
        collapsed_agent_groups=set(),
        _expanded_subagent_groups=set(),
        _agent_groups_expanded_all=False,
        _popup_dirty=False,
    )

    popup_agents.render_popup_agents(app)
    _pump(tk_root, 30)
    assert len(getattr(app, "_agent_group_widgets", {})) == 2

    # Spy on pack_forget, HairlineSeam, and update_idletasks during same-order re-render
    pack_forgets: list[Any] = []
    seam_builds: list[int] = []
    idletasks_calls: list[int] = []
    orig_pack_forget = tk.Widget.pack_forget
    orig_seam_init = popup_agents.HairlineSeam.__init__
    orig_idletasks = body.update_idletasks

    monkeypatch.setattr(
        tk.Widget,
        "pack_forget",
        lambda self: (pack_forgets.append(self), orig_pack_forget(self))[1],
    )
    monkeypatch.setattr(
        popup_agents.HairlineSeam,
        "__init__",
        lambda self, *a, **kw: (seam_builds.append(1), orig_seam_init(self, *a, **kw))[1],
    )
    monkeypatch.setattr(
        body,
        "update_idletasks",
        lambda: (idletasks_calls.append(1), orig_idletasks())[1],
    )

    # Same group keys & order, invalidate sig to force render path
    app._agents_render_sig = None
    popup_agents.render_popup_agents(app)
    assert pack_forgets == []
    assert seam_builds == []
    assert idletasks_calls == []
    assert getattr(app, "_agent_scroll_sync_after", None) is not None
    _pump(tk_root, 30)

    # Inactive tab defers refresh
    app._active_view = "token_stats"
    app._agents_render_sig = None
    app._popup_dirty = False
    popup_agents.render_popup_agents(app)
    assert app._popup_dirty is True
    assert app._agents_render_sig is None

    # Live resize defers refresh and registers Stage-B callback
    app._active_view = "overview"
    app._popup_dirty = False
    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None
    coord.begin_resize(from_win32=True)
    popup_agents.render_popup_agents(app)
    assert app._popup_dirty is True
    assert "popup_agents_render" in coord._stage_b
    coord.end_resize()
    _pump(tk_root, 30)
    top.destroy()


# ---------------------------------------------------------------------------
# 10. DesktopWidget pure move / _on_size short-circuit + QuotaCard fixed
#     16ms throttle and Bento slot background=c["card"] 9-slice fast path
# ---------------------------------------------------------------------------


def test_desktop_widget_move_and_quota_card_throttle_and_bento_9slice(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    colors = theme_colors("light")
    top = tk.Toplevel(tk_root)
    top.geometry("320x220+80+80")
    _pump(tk_root, 20)

    # QuotaCard fixed 16ms throttle does NOT cancel/starve pending handle
    card = quota_card.QuotaCard(top, colors, "Segoe UI")
    card.pack(fill="both", expand=True)
    _pump(tk_root, 20)
    cancel_calls: list[str] = []
    orig_cancel = card.after_cancel
    monkeypatch.setattr(card, "after_cancel", lambda aid: (cancel_calls.append(aid), orig_cancel(aid))[1])
    card._configure_after = None
    card._schedule_configure_draw(None)
    first_id = card._configure_after
    assert first_id is not None
    for _ in range(10):
        card._schedule_configure_draw(None)
    assert card._configure_after == first_id
    assert cancel_calls == []

    # Bento slot uses background=c["card"] matching panel fill (9-slice fast path)
    draw_kwargs: list[dict[str, Any]] = []
    orig_pill = quota_card.pill_photo

    def _spy_pill(*args: Any, **kwargs: Any) -> Any:
        draw_kwargs.append(dict(kwargs))
        return orig_pill(*args, **kwargs)

    monkeypatch.setattr(quota_card, "pill_photo", _spy_pill)
    card._draw_bento_slot(10, 10, 150, 70, active=False)
    assert any(k.get("background") == colors["card"] for k in draw_kwargs)

    # Also verify Stage-A Bento slot uses lightweight vector rectangle (0 PIL pill_photo)
    draw_kwargs.clear()
    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None
    coord.begin_resize(from_win32=True)
    card._draw_bento_slot(10, 10, 150, 70, active=False)
    assert draw_kwargs == []
    coord.end_resize()

    # DesktopWidget._on_size short-circuits when (w, h) unchanged (same DPI) & skips region on Win11
    region_scheduled: list[int] = []
    dw = desktop_widget.DesktopWidget.__new__(desktop_widget.DesktopWidget)
    dw.window = top
    dw._size = (320, 220)
    dw._dpi_scale = 1.0
    dw._use_dwm_round = True
    dw._sync_dpi_scale = lambda: False  # type: ignore[method-assign]
    dw._schedule_size_region = lambda: region_scheduled.append(1)  # type: ignore[method-assign]
    dw.card = SimpleNamespace(configure=lambda **_kw: (_ for _ in ()).throw(AssertionError("should short-circuit")))
    dw._on_size(SimpleNamespace(widget=top, width=320, height=220))
    assert region_scheduled == []

    # Pure move uses SetWindowPos(SWP_NOSIZE|SWP_NOZORDER|SWP_NOACTIVATE)
    swp_calls: list[tuple[Any, ...]] = []

    class _FakeU32:
        def SetWindowPos(self, *args: Any) -> int:
            swp_calls.append(args)
            return 1

    monkeypatch.setattr(desktop_widget_input, "load_win32_dll", lambda _n: _FakeU32())
    monkeypatch.setattr(desktop_widget_input, "native_handle", lambda _w: 0x999)
    monkeypatch.setattr(desktop_widget_input, "sys", SimpleNamespace(platform="win32"))
    desktop_widget_input._apply_move_pos(SimpleNamespace(window=top), 150, 200)
    assert swp_calls and swp_calls[0][0] == 0x999 and swp_calls[0][6] == desktop_widget_input._SWP_MOVE_FLAGS
    top.destroy()


# ---------------------------------------------------------------------------
# 11. LiveTokenSparkline caches role_font & two-stage resize
# ---------------------------------------------------------------------------


def test_token_stats_sparkline_caches_role_font_and_two_stage(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    colors = theme_colors("light")
    top = tk.Toplevel(tk_root)
    top.geometry("500x160+40+40")
    spark = token_stats_sparkline.LiveTokenSparkline(top, colors, "Segoe UI", height=110)
    spark.pack(fill="both", expand=True)
    spark.set_snapshot(_sample_sparkline_snapshot())
    _pump(tk_root, 30)

    font_inits = 0
    orig_font = tkfont.Font.__init__
    monkeypatch.setattr(
        tkfont.Font,
        "__init__",
        lambda self, *a, **kw: (globals(), orig_font(self, *a, **kw))[1],
    )

    def _count_font(self: tkfont.Font, *a: Any, **kw: Any) -> None:
        nonlocal font_inits
        font_inits += 1
        orig_font(self, *a, **kw)

    monkeypatch.setattr(tkfont.Font, "__init__", _count_font)
    for _ in range(10):
        spark._draw()
    assert font_inits == 0

    rebuilds = 0
    orig_rebuild = spark._rebuild_and_draw
    monkeypatch.setattr(
        spark,
        "_rebuild_and_draw",
        lambda *, animate: (rebuilds.__class__, orig_rebuild(animate=animate))[1],
    )

    def _spy_rebuild(*, animate: bool) -> None:
        nonlocal rebuilds
        rebuilds += 1
        orig_rebuild(animate=animate)

    monkeypatch.setattr(spark, "_rebuild_and_draw", _spy_rebuild)
    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None
    coord.begin_resize(from_win32=True)
    for w in range(480, 620, 10):
        spark._on_configure(SimpleNamespace(width=w, height=110))  # type: ignore[arg-type]
    assert rebuilds == 0
    coord.end_resize()
    assert rebuilds == 1
    top.destroy()


# ---------------------------------------------------------------------------
# 12. S2(a): ui_lifecycle.sync_token_views tick=True reuses precomputed
#     within same-day/decay window, recomputes on cross-day & decay boundaries
# ---------------------------------------------------------------------------


def test_ui_lifecycle_s2a_tick_reuses_precomputed_and_decay_boundaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 6, 15, 14, 0, 0, tzinfo=UTC)
    summary = TokenIslandSummary(
        today_total=5000,
        session_total=2000,
        live_tokens_per_min=120,
        recent_delta=300,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.5,
        is_live=True,
        has_data=True,
    )
    state = MeteredViewState(island_summary=summary, updated_at=now - timedelta(seconds=5))

    build_calls: list[datetime | None] = []
    monkeypatch.setattr(
        ui_lifecycle,
        "build_token_island_summary",
        lambda st, **kw: (
            build_calls.append(kw.get("now")),
            build_token_island_summary(st, **kw),
        )[1],
    )

    received: list[Any] = []
    app = SimpleNamespace(
        token_stats_view=None,
        agent_island=SimpleNamespace(
            _visible=True,
            update_token_summary=lambda s: received.append(s),
            needs_token_clock_tick=lambda _now=None: True,
        ),
        agent_preferences=AgentPreferences(enabled=True, show_floating_island=True),
        _metered_state=state,
        runtime=SimpleNamespace(session_started_at=now - timedelta(hours=1)),
    )

    # Within 15s decay window and same day -> reuses precomputed (0 rebuilds)
    ui_lifecycle.sync_token_views(app, now=now, tick=True)
    assert build_calls == []
    assert received[-1] is summary

    # Past 15s recent_delta decay boundary -> recomputes
    ui_lifecycle.sync_token_views(app, now=now + timedelta(seconds=20), tick=True)
    assert len(build_calls) == 1

    # Zero recent_delta but live_tokens_per_min > 0: stays cached at +30s, recomputes past +60s
    summary_lpm = TokenIslandSummary(
        today_total=5000,
        session_total=2000,
        live_tokens_per_min=80,
        recent_delta=0,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.5,
        is_live=True,
        has_data=True,
    )
    app._metered_state = MeteredViewState(island_summary=summary_lpm, updated_at=now)
    build_calls.clear()
    ui_lifecycle.sync_token_views(app, now=now + timedelta(seconds=30), tick=True)
    assert build_calls == []
    ui_lifecycle.sync_token_views(app, now=now + timedelta(seconds=65), tick=True)
    assert len(build_calls) == 1

    # Idle summary: stays cached same day, recomputes on cross-day rollover
    summary_idle = TokenIslandSummary(
        today_total=5000,
        session_total=2000,
        live_tokens_per_min=0,
        recent_delta=0,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.5,
        is_live=False,
        has_data=True,
    )
    app._metered_state = MeteredViewState(island_summary=summary_idle, updated_at=now)
    build_calls.clear()
    ui_lifecycle.sync_token_views(app, now=now + timedelta(minutes=30), tick=True)
    assert build_calls == []
    ui_lifecycle.sync_token_views(app, now=now + timedelta(days=1), tick=True)
    assert len(build_calls) == 1


# ---------------------------------------------------------------------------
# 13. aa_text Stage-A skips cache pollution + T-06 popup width lock + T-04
#     AgentIsland row photo cache & direct DWM border update + ui_theme 30s poll
# ---------------------------------------------------------------------------


def test_aa_text_stage_a_cache_guard_t06_width_lock_and_t04_helpers(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    colors = theme_colors("light")
    top = tk.Toplevel(tk_root)
    top.geometry("420x200+40+40")
    canvas = tk.Canvas(top, width=200, height=40, bg=colors["card"])
    canvas.pack()
    _pump(tk_root, 20)

    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None
    coord.begin_resize(from_win32=True)
    aa_text._AA_PHOTO_CACHE.clear()
    refs: list[Any] = []
    aa_text.draw_canvas_text(
        canvas,
        refs,
        4,
        12,
        text="Transient Resizing String…",
        font=("Segoe UI", 10),
        fill=colors["text"],
    )
    assert sum(len(c) for c in aa_text._AA_PHOTO_CACHE.values()) == 0
    coord.end_resize()

    # T-04: cached_row_card_photo hits cache on repeated identical requests
    fake_win = SimpleNamespace(colors=colors, scale=1.0, canvas=canvas)
    p1 = agent_island_tokens.cached_row_card_photo(
        fake_win, 220, 44, radius=8, fill=colors["card"], outline=colors["border"], background=colors["surface"]
    )
    p2 = agent_island_tokens.cached_row_card_photo(
        fake_win, 220, 44, radius=8, fill=colors["card"], outline=colors["border"], background=colors["surface"]
    )
    assert p1 is p2

    # T-04: _set_dwm_border_color_fast calls DwmSetWindowAttribute directly
    dwm_calls: list[tuple[Any, ...]] = []

    class _FakeDwm:
        def DwmSetWindowAttribute(self, *args: Any) -> int:
            dwm_calls.append(args)
            return 0

    monkeypatch.setattr(agent_island_renderer, "load_win32_dll", lambda _n: _FakeDwm())
    monkeypatch.setattr(agent_island_renderer, "native_handle", lambda _w: 0x777)
    agent_island_renderer._set_dwm_border_color_fast(top, "#4F46E5")
    assert dwm_calls and dwm_calls[0][1] == 34

    # T-06: user-locked width prevents tab switch from shrinking window back
    popup_win = tk.Toplevel(tk_root)
    popup_win.geometry("680x520+40+40")
    _pump(tk_root, 20)
    geoms: list[str] = []
    orig_geom = popup_win.geometry
    monkeypatch.setattr(popup_win, "geometry", lambda s=None: (geoms.append(s), orig_geom(s))[1] if s else orig_geom())

    fake_ui = SimpleNamespace(
        popup=popup_win,
        _active_view="overview",
        _overview_saved_size=(460, 520),
        _auto_expanded_size=None,
        _user_locked_width=680,
        _popup_positioned=True,
        popup_geometry=SimpleNamespace(
            initialized=True,
            suspend_save=False,
            pixel_size=(680, 520),
            set_minimum=lambda _m: None,
        ),
    )
    pc = ui_popup.PopupController(fake_ui)
    pc._apply_view_size("overview")
    # Must NOT shrink below user-locked width 680
    assert geoms == []

    # ThemeController fallback poll is 30_000ms (event-driven via WM_SETTINGCHANGE)
    assert ui_theme._THEME_FALLBACK_POLL_MS == 30_000
    popup_win.destroy()
    top.destroy()


# ---------------------------------------------------------------------------
# 14. Adversarial regressions (Blind Review HIGH 1-3, MEDIUM 1-3, LOW 1-2)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 PostMessageW wake sink test")
def test_wake_sink_interrupts_sleeping_100ms_timer_within_50ms(tk_root: tk.Tk) -> None:
    """HIGH 1: Hidden 1x1 Tk wake sink + PostMessageW(WM_MOUSEMOVE) breaks 100ms sleep in <= 50ms."""
    handled: list[float] = []

    app = SimpleNamespace(
        root=tk_root,
        _closing=False,
        _events=ui_events.queue.Queue(),
        _event_poll_after=None,
        _settings_dialog=None,
        _display_second=int(time.time()),
        _state=MonitorViewState(provider="claude", status="ok"),
        _display=None,
        _multi_state=None,
        _last_rendered_multi_sig=None,
        _render_state=lambda _st, **_kw: None,
        _render_agents=lambda _st: None,
        _render_metered=lambda _st: None,
        show_popup=lambda: handled.append(time.perf_counter()),
        claude_ctrl=SimpleNamespace(_drain_model_catalog=lambda: None),
        codex_ctrl=SimpleNamespace(_drain_codex_model_catalog=lambda: None),
        hookup_ctrl=SimpleNamespace(drain_model_catalog=lambda: None),
    )
    ctrl = ui_events.EventsController(app)
    wake_hwnd = ctrl.ensure_wake_sink()
    assert wake_hwnd > 0

    # Park the event pump on a long 400ms timer (strictly longer than 100ms idle)
    app._event_poll_after = tk_root.after(400, ctrl._process_events)
    tk_root.update()

    t0 = time.perf_counter()

    def _bg_tray_click() -> None:
        app._events.put(("show", None))
        ctrl.post_wake()

    t = threading.Thread(target=_bg_tray_click, daemon=True)
    t.start()
    t.join(timeout=1.0)

    deadline = t0 + 0.35
    while not handled and time.perf_counter() < deadline:
        tk_root.update()
        time.sleep(0.002)

    app._closing = True
    if app._event_poll_after is not None:
        try:
            tk_root.after_cancel(app._event_poll_after)
        except tk.TclError:
            pass
    if getattr(ctrl, "_wake_sink", None) is not None:
        ctrl._wake_sink.destroy()

    assert handled, "Wake sink failed to interrupt sleeping _process_events timer"
    elapsed_ms = (handled[0] - t0) * 1000.0
    assert elapsed_ms <= 50.0, f"Wake took {elapsed_ms:.1f}ms (expected <= 50ms)"


def test_cold_vault_race_cache_hit_new_save_delete_blocks_stale_overwrite(
    tk_root: tk.Tk,
) -> None:
    """HIGH 2 + LOW 2: Cold account A -> cached B / new / save / delete blocks stale overwrite & updates hint."""
    gate_a = threading.Event()
    creds_a = Credentials(access_key_id="AK-COLD-A", secret_access_key="SK-COLD-A")
    creds_b = Credentials(access_key_id="AK-CACHED-B", secret_access_key="SK-CACHED-B")

    class _RaceStorage:
        def load_credentials(self, _provider: str, *, account_id: str | None = None) -> Credentials:
            if account_id == "acc-a":
                gate_a.wait(timeout=2.0)
                return creds_a
            return creds_b

    top = tk.Toplevel(tk_root)
    callbacks_a: list[Any] = []
    dialog = SimpleNamespace(
        window=top,
        storage=_RaceStorage(),
        _account_cred_gen=0,
        _account_cred_cache={("volcengine", "acc-b"): creds_b},
        _selected_account_id="acc-a",
        provider="volcengine",
        _creating_new_account=False,
    )
    # 1. Start slow async read for cold account A
    ready_a, _, _ = settings_account_state.load_account_credentials_async(
        dialog, dialog.storage, "volcengine", "acc-a", lambda v, e: callbacks_a.append((v, e))
    )
    assert ready_a is False
    gen_a = dialog._account_cred_gen

    # 2. Switch to already-cached account B -> MUST bump generation so A's callback is invalidated
    dialog._selected_account_id = "acc-b"
    ready_b, val_b, _ = settings_account_state.load_account_credentials_async(
        dialog, dialog.storage, "volcengine", "acc-b", lambda _v, _e: None
    )
    assert ready_b is True and val_b == creds_b
    assert dialog._account_cred_gen > gen_a

    # 3. Release cold account A -> stale poll must be dropped (0 callbacks)
    gate_a.set()
    _pump(tk_root, 100)
    assert callbacks_a == []

    # 4. Also verify bump_account_cred_gen invalidates an in-flight read (creating_new / save / delete)
    gate_a.clear()
    dialog._account_cred_cache.clear()
    dialog._selected_account_id = "acc-a"
    ready_a2, _, _ = settings_account_state.load_account_credentials_async(
        dialog, dialog.storage, "volcengine", "acc-a", lambda v, e: callbacks_a.append((v, e))
    )
    assert ready_a2 is False
    settings_account_state.bump_account_cred_gen(dialog)
    gate_a.set()
    _pump(tk_root, 100)
    assert callbacks_a == []
    top.destroy()


def test_s2a_next_second_tick_never_reverts_after_midnight_or_decay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HIGH 3: After midnight rollover or recent_delta decay, +1s tick must NOT revert to old precomputed."""
    now = datetime(2026, 6, 15, 23, 59, 55, tzinfo=UTC)
    old_precomputed = TokenIslandSummary(
        today_total=9999,
        session_total=3000,
        live_tokens_per_min=100,
        recent_delta=450,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.4,
        is_live=True,
        has_data=True,
    )
    decayed_summary = TokenIslandSummary(
        today_total=9999,
        session_total=3000,
        live_tokens_per_min=100,
        recent_delta=0,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.4,
        is_live=True,
        has_data=True,
    )
    midnight_summary = TokenIslandSummary(
        today_total=0,
        session_total=3000,
        live_tokens_per_min=0,
        recent_delta=0,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.0,
        is_live=False,
        has_data=True,
    )
    recalc_results = iter([decayed_summary, midnight_summary])
    recalc_calls: list[datetime | None] = []
    monkeypatch.setattr(
        ui_lifecycle,
        "build_token_island_summary",
        lambda _st, **kw: (recalc_calls.append(kw.get("now")), next(recalc_results))[1],
    )

    received: list[TokenIslandSummary] = []
    island = SimpleNamespace(
        _visible=True,
        _token_summary=None,
        needs_token_clock_tick=lambda _now=None: True,
    )

    def _upd(s: TokenIslandSummary) -> None:
        island._token_summary = s
        received.append(s)

    island.update_token_summary = _upd
    app = SimpleNamespace(
        token_stats_view=None,
        agent_island=island,
        agent_preferences=AgentPreferences(enabled=True, show_floating_island=True),
        _metered_state=MeteredViewState(island_summary=old_precomputed, updated_at=now),
        runtime=SimpleNamespace(session_started_at=now - timedelta(hours=1)),
    )

    # Initial tick=False caches precomputed
    ui_lifecycle.sync_token_views(app, now=now, tick=False)
    assert received[-1].recent_delta == 450

    # +16s: crosses 15s decay boundary -> recomputes to recent_delta=0
    t_decay = now + timedelta(seconds=16)
    ui_lifecycle.sync_token_views(app, now=t_decay, tick=True)
    assert len(recalc_calls) == 1
    assert received[-1].recent_delta == 0

    # +17s (+1s later, SAME precomputed object!): must NOT revert to old recent_delta=450
    ui_lifecycle.sync_token_views(app, now=t_decay + timedelta(seconds=1), tick=True)
    assert len(recalc_calls) == 1
    assert received[-1].recent_delta == 0

    # Next day rollover -> recomputes to today_total=0
    t_next_day = now + timedelta(days=1)
    ui_lifecycle.sync_token_views(app, now=t_next_day, tick=True)
    assert len(recalc_calls) == 2
    assert received[-1].today_total == 0

    # +1s after midnight with SAME precomputed object: must NOT revert to yesterday's 9999
    ui_lifecycle.sync_token_views(app, now=t_next_day + timedelta(seconds=1), tick=True)
    assert len(recalc_calls) == 2
    assert received[-1].today_total == 0

    # New background snapshot arrives (new id(precomputed)) -> adopts fresh precomputed
    fresh_precomputed = TokenIslandSummary(
        today_total=512,
        session_total=3512,
        live_tokens_per_min=50,
        recent_delta=128,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.5,
        is_live=True,
        has_data=True,
    )
    app._metered_state = MeteredViewState(island_summary=fresh_precomputed, updated_at=t_next_day + timedelta(seconds=2))
    ui_lifecycle.sync_token_views(app, now=t_next_day + timedelta(seconds=2), tick=True)
    assert received[-1] is fresh_precomputed


def test_unmap_releases_live_resize_and_shutdown_drains_async_writes(
    tmp_path: Path, tk_root: tk.Tk
) -> None:
    """MEDIUM 1 + MEDIUM 2 + LOW 1: <Unmap> clears in_live_resize; drain_pending_writes never loses writes."""
    from token_plan_monitor.core.models import WidgetPreferences
    from token_plan_monitor.ui_tk import window_geometry

    # 1. <Unmap> clears stuck Win32 live resize
    top = tk.Toplevel(tk_root)
    top.geometry("320x240+40+40")
    _pump(tk_root, 20)
    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None
    coord.set_win32_resize(True)
    assert coord.in_live_resize is True
    assert resize_coordinator.any_live_resizing() is True
    top.withdraw()
    _pump(tk_root, 30)
    assert coord.in_live_resize is False
    assert resize_coordinator.any_live_resizing() is False

    # 2. DesktopWidget cancel_widget_resize clears _resize_press on <Unmap>/<FocusOut>
    fake_dw = SimpleNamespace(
        window=top,
        _resize_press=("se", 0, 0, 40, 40, 320, 240),
        _press=(0, 0, 40, 40),
        _dragged=True,
        _pending_resize_geom=(400, 300, 40, 40),
        _pending_move_pos=None,
        _motion_batch_after=None,
        geometry=SimpleNamespace(flush=lambda **_kw: None),
    )
    coord.begin_resize(from_win32=False)
    desktop_widget_input.cancel_widget_resize(fake_dw, SimpleNamespace(widget=top))
    assert fake_dw._resize_press is None
    assert coord.in_live_resize is False

    # 3. window_geometry & desktop_widget drain_pending_writes flush slow async writes before exit
    saved_sizes: list[tuple[str, tuple[float, float]]] = []
    saved_prefs: list[WidgetPreferences] = []

    class _SlowDiskStorage:
        def save_window_size(self, name: str, size: tuple[float, float]) -> None:
            time.sleep(0.03)
            saved_sizes.append((name, size))

        def save_widget_preferences(self, prefs: WidgetPreferences) -> None:
            time.sleep(0.03)
            saved_prefs.append(prefs)

    slow_st = _SlowDiskStorage()
    window_geometry._enqueue_async_window_size(slow_st, "popup", (520.0, 420.0))  # type: ignore[arg-type]
    window_geometry.drain_pending_writes(timeout=0.5)
    assert saved_sizes == [("popup", (520.0, 420.0))]

    dw_stub = SimpleNamespace(
        storage=slow_st,
        _preferences=WidgetPreferences(),
        on_preferences_changed=lambda: None,
    )
    target_prefs = WidgetPreferences(visible=True, topmost=False, x=123, y=456)
    desktop_widget_input.save_widget_preferences_async(dw_stub, target_prefs)
    desktop_widget_input.drain_widget_preferences_writes(dw_stub, timeout=0.5)
    assert saved_prefs and saved_prefs[-1] == target_prefs

    # 4. LOW 1: WindowChrome._controls_size pre-seeded in __init__ (zero winfo_* in WNDPROC)
    chrome = window_chrome.WindowChrome(top, "T", theme_colors("light"), "Segoe UI", lambda: None)
    assert chrome._controls_size is not None and chrome._controls_size[0] > 0
    assert chrome._in_controls_rect(495, 110, (100, 100, 500, 400)) is True
    top.destroy()


def test_aa_text_stage_a_cache_miss_falls_back_to_native_create_text(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MEDIUM 3: During Stage-A live resize, LRU cache miss falls back to create_text with 0 FreeType PIL."""
    colors = theme_colors("light")
    top = tk.Toplevel(tk_root)
    top.geometry("320x120+40+40")
    canvas = tk.Canvas(top, width=280, height=80, bg=colors["card"])
    canvas.pack()
    _pump(tk_root, 20)

    raster_calls: list[int] = []
    orig_render = aa_text._render_aa_text_runs
    monkeypatch.setattr(
        aa_text,
        "_render_aa_text_runs",
        lambda *a, **kw: (raster_calls.append(1), orig_render(*a, **kw))[1],
    )

    coord = resize_coordinator.get_resize_coordinator(top, create=True)
    assert coord is not None
    aa_text._AA_PHOTO_CACHE.clear()
    coord.begin_resize(from_win32=True)
    refs: list[Any] = []
    item_id = aa_text.draw_canvas_text(
        canvas, refs, 8, 20, text="Stage-A Fast Text 99.5%", font=("Segoe UI", 11), fill=colors["text"]
    )
    assert raster_calls == []
    assert canvas.type(item_id) == "text"
    coord.end_resize()
    top.destroy()


# ---------------------------------------------------------------------------
# 15. Batch 2 post-merge hotfix regressions: main-thread wake spin & GDI leak
# ---------------------------------------------------------------------------


def _win32_gdi_count() -> int:
    if sys.platform != "win32":
        return 0
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    u32.GetGuiResources.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    u32.GetGuiResources.restype = ctypes.c_uint32
    return int(u32.GetGuiResources(k32.GetCurrentProcess(), 0))


def _win32_thread_cpu_s() -> float:
    if sys.platform != "win32":
        return time.process_time()
    from ctypes import wintypes as wt

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentThread.restype = wt.HANDLE
    k32.GetThreadTimes.argtypes = [
        wt.HANDLE,
        ctypes.POINTER(wt.FILETIME),
        ctypes.POINTER(wt.FILETIME),
        ctypes.POINTER(wt.FILETIME),
        ctypes.POINTER(wt.FILETIME),
    ]
    k32.GetThreadTimes.restype = wt.BOOL
    c, e, k, u = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
    k32.GetThreadTimes(k32.GetCurrentThread(), ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u))
    return (((k.dwHighDateTime << 32) | k.dwLowDateTime) + ((u.dwHighDateTime << 32) | u.dwLowDateTime)) / 10_000_000.0


def _build_isolated_monitor_ui(
    tmp_path: Path,
    tk_root: tk.Tk,
    monkeypatch: pytest.MonkeyPatch,
    *,
    with_active_agent: bool = True,
) -> Any:
    from token_plan_monitor.core.models import QuotaWindow, UsageSnapshot, WidgetPreferences
    from token_plan_monitor.runtime import AppRuntime
    from token_plan_monitor.ui_tk.popup_plans import wrap_multi_state
    from token_plan_monitor.ui_tk.ui import MonitorUI

    monkeypatch.setattr("token_plan_monitor.ui_tk.ui.tk.Tk", lambda: tk_root)
    monkeypatch.setattr(tk_root, "destroy", lambda: None)

    class _MemKeyring:
        def __init__(self) -> None:
            self._v: dict[tuple[str, str], str] = {}

        def get_password(self, s: str, u: str) -> str | None:
            return self._v.get((s, u))

        def set_password(self, s: str, u: str, v: str) -> None:
            self._v[(s, u)] = v

        def delete_password(self, s: str, u: str) -> None:
            self._v.pop((s, u), None)

    storage = Storage(tmp_path, _MemKeyring())
    storage.save_widget_preferences(WidgetPreferences(visible=True, onboarding_dismissed=True))
    storage.save_agent_preferences(AgentPreferences(enabled=True, show_floating_island=True))
    runtime = AppRuntime(storage)
    runtime.start_all = lambda: None  # type: ignore[method-assign]
    runtime.stop_all = lambda: None  # type: ignore[method-assign]
    app = MonitorUI(runtime.monitor, storage, runtime=runtime)
    now = datetime.now(UTC)
    snap = UsageSnapshot(
        plan_type="codex_plan",
        queried_at=now,
        windows=(
            QuotaWindow(kind="five_hour", used_percent=42.0, reset_at=now + timedelta(hours=3, seconds=45)),
            QuotaWindow(kind="weekly", used_percent=28.0, reset_at=now + timedelta(days=4, seconds=45)),
        ),
    )
    app._state = MonitorViewState(provider="codex", status="ok", snapshot=snap, last_attempt_at=now)
    app._multi_state = wrap_multi_state(app.monitor, app._state)
    app._overview_mode = app._multi_state.overview_mode
    if with_active_agent:
        app._agent_snapshot = AgentActivitySnapshot(
            sessions=(
                AgentSession(
                    agent_id="claude_code",
                    label="Claude Code",
                    phase="running",
                    source="hook",
                    session_key="reg-sess-1",
                    detail="Running",
                    workspace_label="token-plan-monitor",
                    started_at=now - timedelta(minutes=2),
                    updated_at=now,
                ),
            )
        )
    app._create_popup()
    app.lifecycle_ctrl._create_desktop_widget()
    app.lifecycle_ctrl._create_agent_island()
    app._render_multi_state(app._multi_state)
    app._render_agents(app._agent_snapshot)
    app._render_metered(app._metered_state)
    return app


def _teardown_isolated_monitor_ui(app: Any) -> None:
    app._closing = True
    pending = getattr(app, "_event_poll_after", None)
    if pending and getattr(app, "root", None) is not None:
        try:
            app.root.after_cancel(pending)
        except Exception:
            pass
    app._event_poll_after = None
    sink = getattr(app.events_ctrl, "_wake_sink", None)
    app.shutdown()
    if sink is not None:
        try:
            sink.destroy()
        except tk.TclError:
            pass
    resize_coordinator.shared_pulse_clock().stop()


def test_idle_runtime_no_main_thread_wake_spin_or_cpu_runaway(
    tmp_path: Path, tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real MonitorUI runtime must initialize _wake_hwnd and never spin on WM_APP_WAKE."""
    app = _build_isolated_monitor_ui(tmp_path, tk_root, monkeypatch, with_active_agent=True)
    try:
        if sys.platform == "win32":
            assert int(getattr(app.events_ctrl, "_wake_hwnd", 0) or 0) > 0

        counts = {"mark_wake": 0, "post_wake": 0, "process_events": 0}
        orig_mark = app.events_ctrl.mark_wake_requested
        orig_post = app.events_ctrl.post_wake
        orig_proc = app.events_ctrl._process_events

        def _spy_mark() -> None:
            counts["mark_wake"] += 1
            orig_mark()

        def _spy_post() -> None:
            counts["post_wake"] += 1
            orig_post()

        def _spy_proc() -> None:
            counts["process_events"] += 1
            orig_proc()

        monkeypatch.setattr(app.events_ctrl, "mark_wake_requested", _spy_mark)
        monkeypatch.setattr(app.events_ctrl, "post_wake", _spy_post)
        monkeypatch.setattr(app.events_ctrl, "_process_events", _spy_proc)
        # Re-bind chrome wake callback to the spied method so WNDPROC calls are counted
        chrome = getattr(app.popup, "_chrome", None)
        if chrome is not None:
            chrome._on_app_wake = _spy_mark

        app._event_poll_after = app.root.after(100, app.events_ctrl._process_events)
        # Trigger a real cross-thread wake just like TrayController._on_tray_setup
        t = threading.Thread(target=app.events_ctrl.post_wake, daemon=True)
        t.start()
        t.join(timeout=1.0)

        t0_wall = time.perf_counter()
        t0_cpu = _win32_thread_cpu_s()
        app.root.after(2000, app.root.quit)
        app.root.mainloop()
        wall_s = max(time.perf_counter() - t0_wall, 0.001)
        cpu_pct = 100.0 * (_win32_thread_cpu_s() - t0_cpu) / wall_s

        assert counts["post_wake"] <= 2, f"post_wake spun: {counts}"
        assert counts["mark_wake"] <= 2, f"mark_wake_requested spun: {counts}"
        assert counts["process_events"] <= 45, f"_process_events ran too often: {counts}"
        assert cpu_pct < 15.0, f"Main-thread CPU too high while idle: {cpu_pct:.2f}%"

        # Fallback safety: even if _wake_hwnd == 0, WM_APP_WAKE must NEVER re-post WM_APP_WAKE
        if chrome is not None and sys.platform == "win32":
            saved_wake_hwnd = getattr(app.events_ctrl, "_wake_hwnd", 0)
            app.events_ctrl._wake_hwnd = 0
            counts["mark_wake"] = 0
            counts["post_wake"] = 0
            try:
                chrome._wndproc(chrome.hwnd, resize_coordinator.WM_APP_WAKE, 0, 0)
                app.root.after(150, app.root.quit)
                app.root.mainloop()
            finally:
                app.events_ctrl._wake_hwnd = saved_wake_hwnd
            assert counts["mark_wake"] == 1
            assert counts["post_wake"] == 0
    finally:
        _teardown_isolated_monitor_ui(app)


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 GetGuiResources GDI leak guard")
def test_idle_runtime_periodic_ticks_zero_gdi_leak(
    tmp_path: Path, tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real MonitorUI + AgentIsland periodic ticks must reuse photos with zero monotonic GDI growth."""
    import gc

    app = _build_isolated_monitor_ui(tmp_path, tk_root, monkeypatch, with_active_agent=True)
    try:
        island = app.agent_island
        assert island is not None
        pulse_clock = resize_coordinator.shared_pulse_clock()

        def _pause_and_sample_gdi() -> int:
            pending = getattr(app, "_event_poll_after", None)
            if pending:
                try:
                    app.root.after_cancel(pending)
                except Exception:
                    pass
                app._event_poll_after = None
            pulse_clock._cancel()
            app.root.update_idletasks()
            app.root.update()
            gc.collect()
            app.root.update_idletasks()
            app.root.update()
            return _win32_gdi_count()

        def _resume_timers() -> None:
            if getattr(app, "_event_poll_after", None) is None:
                app._event_poll_after = app.root.after(100, app.events_ctrl._process_events)
            pulse_clock.wake()

        app._event_poll_after = app.root.after(100, app.events_ctrl._process_events)
        # Warm up bounded caches (1 full pulse cycle + initial AA labels) before measuring steady state
        for step in range(9):
            agent_island_renderer.apply_pulse_frame(island, step / 8.0)
        app.root.after(1000, app.root.quit)
        app.root.mainloop()

        aa_cache_before = len(aa_text._AA_PHOTO_CACHE.get(island.window, {}))
        g0 = _pause_and_sample_gdi()

        orig_cached_aa = aa_text._cached_aa_text_photo
        photo_stats = {"calls": 0, "reuses": 0, "allocs": 0}

        def _spy_cached_aa(
            canvas: tk.Canvas,
            text: str,
            font: Any,
            fill: str,
            *args: Any,
            **kwargs: Any,
        ) -> Any:
            cache = args[0] if len(args) >= 1 else kwargs.get("cache", True)
            reuse_photo = args[1] if len(args) >= 2 else kwargs.get("reuse_photo", None)
            cache_map = aa_text._AA_PHOTO_CACHE.get(canvas.winfo_toplevel()) if cache else None
            before_len = len(cache_map) if cache_map is not None else 0
            res = orig_cached_aa(canvas, text, font, fill, *args, **kwargs)
            photo_stats["calls"] += 1
            if not cache:
                if reuse_photo is not None and res is reuse_photo:
                    photo_stats["reuses"] += 1
                elif res is not None:
                    photo_stats["allocs"] += 1
            elif cache_map is not None and len(cache_map) > before_len:
                photo_stats["allocs"] += 1
            return res

        monkeypatch.setattr(aa_text, "_cached_aa_text_photo", _spy_cached_aa)

        # Drive 2 consecutive rounds of real elapsed clock ticks (15/round = 30 explicit) + live mainloop (~1.25s/round)
        base_now = datetime.now(UTC) + timedelta(seconds=5)
        samples: list[int] = []
        for rnd in range(2):
            _resume_timers()
            for sec in range(rnd * 15, (rnd + 1) * 15):
                island.tick_clock(base_now + timedelta(seconds=sec))
            app.root.after(1250, app.root.quit)
            app.root.mainloop()
            samples.append(_pause_and_sample_gdi())

        g1, g2 = samples
        total_ticks = photo_stats["calls"]
        aa_cache_after = len(aa_text._AA_PHOTO_CACHE.get(island.window, {}))
        pulse_cache_len = len(getattr(island, "_pulse_photo_cache", {}))

        assert total_ticks >= 30, f"Expected >=30 AA clock updates, got {photo_stats}"
        assert photo_stats["allocs"] == 0, f"Periodic clock ticks allocated new PhotoImage(s): {photo_stats}"
        assert photo_stats["reuses"] == total_ticks, f"Clock ticks failed to reuse PhotoImage: {photo_stats}"
        assert aa_cache_after <= aa_cache_before, (
            f"Transient clock ticks polluted _AA_PHOTO_CACHE: {aa_cache_before} -> {aa_cache_after}"
        )
        assert pulse_cache_len <= 64, f"Bounded _pulse_photo_cache exceeded cap: {pulse_cache_len}"
        assert not (g0 < g1 < g2), (
            f"Win32 GDI handles grew monotonically across steady-state rounds: {g0} -> {g1} -> {g2}"
        )
        assert max(g1 - g0, g2 - g0) <= 5, (
            f"Win32 GDI handles exceeded steady-state budget (+5): g0={g0}, g1={g1} ({g1 - g0:+d}), "
            f"g2={g2} ({g2 - g0:+d})"
        )
    finally:
        _teardown_isolated_monitor_ui(app)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows FreeType Layout.BASIC regression")
def test_aa_text_layout_basic_px12_elapsed_clock_zero_allocs_and_clean_shrink(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under Pillow Layout.BASIC at px=12, trailing '4' overhang must cause 0 allocs and clean shrink."""
    from PIL import Image, ImageFont, ImageTk

    from token_plan_monitor.ui_tk.agent_island_rows import _add_elapsed_text

    orig_truetype = aa_text.ImageFont.truetype

    def _basic_truetype(*args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("layout_engine", ImageFont.Layout.BASIC)
        return orig_truetype(*args, **kwargs)

    host = tk.Toplevel(tk_root)
    host.withdraw()
    canvas = tk.Canvas(host, width=200, height=40, bg="#FFFFFF", highlightthickness=0)
    try:
        aa_text.ImageFont.truetype = _basic_truetype
        aa_text._load_freetype_font.cache_clear()
        aa_text._measure_freetype_width.cache_clear()

        font = ("Segoe UI", -12, "normal")
        started_at = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)
        fake_win = SimpleNamespace(
            canvas=canvas,
            _num_font=font,
            _meta_font=font,
            _pill_images=[],
            _elapsed_items=[],
            _redraw=lambda: None,
        )
        _add_elapsed_text(fake_win, 180, 20, "02:01", started_at, "#5E6675")
        assert len(fake_win._elapsed_items) == 1

        orig_cached_aa = aa_text._cached_aa_text_photo
        stats = {"calls": 0, "reuses": 0, "allocs": 0}

        def _spy(
            c: tk.Canvas,
            text: str,
            fnt: Any,
            fill: str,
            *args: Any,
            **kwargs: Any,
        ) -> Any:
            cache = args[0] if len(args) >= 1 else kwargs.get("cache", True)
            reuse_photo = args[1] if len(args) >= 2 else kwargs.get("reuse_photo", None)
            res = orig_cached_aa(c, text, fnt, fill, *args, **kwargs)
            stats["calls"] += 1
            if not cache and reuse_photo is not None and res is reuse_photo:
                stats["reuses"] += 1
            elif res is not None:
                stats["allocs"] += 1
            return res

        monkeypatch.setattr(aa_text, "_cached_aa_text_photo", _spy)
        for sec in range(6, 36):
            agent_island_renderer.tick_elapsed_items(fake_win, now=started_at + timedelta(minutes=2, seconds=sec))

        assert stats["calls"] == 30, f"Expected 30 BASIC elapsed ticks, got {stats}"
        assert stats["allocs"] == 0, f"Layout.BASIC px=12 elapsed ticks allocated new PhotoImage: {stats}"
        assert stats["reuses"] == 30, f"Layout.BASIC px=12 elapsed ticks failed to reuse PhotoImage: {stats}"

        monkeypatch.setattr(aa_text, "_cached_aa_text_photo", orig_cached_aa)

        for anchor, margin_x in (("e", 0), ("w", 27)):
            opaque_small = Image.new("RGBA", (27, 17), (255, 0, 0, 255))
            padded = aa_text._pad_aa_image(opaque_small, 28, 17, anchor)
            assert padded.size == (28, 17)
            for y in range(17):
                assert padded.getpixel((margin_x, y))[3] == 0

            reuse_photo = ImageTk.PhotoImage(Image.new("RGBA", (28, 17), (255, 0, 0, 255)), master=canvas)
            assert not tk_root.tk.getboolean(tk_root.tk.call(str(reuse_photo), "transparency", "get", margin_x, 0))

            res = aa_text._cached_aa_text_photo(
                canvas,
                "02:15",
                font,
                "#F5F7FA",
                cache=False,
                reuse_photo=reuse_photo,
                reuse_anchor=anchor,
            )
            assert res is reuse_photo
            assert (res.width(), res.height()) == (28, 17)
            for y in range(17):
                assert tk_root.tk.getboolean(
                    tk_root.tk.call(str(reuse_photo), "transparency", "get", margin_x, y)
                ) is True

        sample_img = Image.new("RGBA", (10, 6), (255, 0, 0, 255))
        expected_bboxes = {
            "nw": (0, 0, 10, 6),
            "n": (10, 0, 20, 6),
            "ne": (20, 0, 30, 6),
            "w": (0, 7, 10, 13),
            "center": (10, 7, 20, 13),
            "e": (20, 7, 30, 13),
            "sw": (0, 14, 10, 20),
            "s": (10, 14, 20, 20),
            "se": (20, 14, 30, 20),
        }
        for anc, exp_bbox in expected_bboxes.items():
            padded_anc = aa_text._pad_aa_image(sample_img, 30, 20, anc)
            assert padded_anc.size == (30, 20)
            assert padded_anc.getbbox() == exp_bbox, f"anchor={anc!r}: {padded_anc.getbbox()} != {exp_bbox}"

        center_padded = aa_text._pad_aa_image(sample_img, 30, 20, "center")
        for y in range(20):
            for x in range(10):
                assert center_padded.getpixel((x, y))[3] == 0
            for x in range(20, 30):
                assert center_padded.getpixel((x, y))[3] == 0
        for x in range(30):
            for y in range(7):
                assert center_padded.getpixel((x, y))[3] == 0
            for y in range(13, 20):
                assert center_padded.getpixel((x, y))[3] == 0
    finally:
        aa_text.ImageFont.truetype = orig_truetype
        aa_text._load_freetype_font.cache_clear()
        aa_text._measure_freetype_width.cache_clear()
        host.destroy()
