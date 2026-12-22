"""Phase 1 performance, GDI leak, and background overhead verification tests (T1-T11)."""
from __future__ import annotations

import ctypes
import json
import os
import sqlite3
import sys
import time
import tkinter as tk
from ctypes import wintypes as wt
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PIL import ImageChops

from token_plan_monitor.agent import detector, extra_watchers
from token_plan_monitor.agent.activity import AgentActivitySnapshot
from token_plan_monitor.agent.models import AgentPreferences, CustomAgentSpec
from token_plan_monitor.core import agent_log_common, orca_discovery, process_utils
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered import log_reader as lr_mod
from token_plan_monitor.metered.log_reader import (
    ANTIGRAVITY_LOG_ACCOUNT_ID,
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
    MIMOCODE_LOG_ACCOUNT_ID,
    OPENCODE_LOG_ACCOUNT_ID,
    MeteredLogReader,
)
from token_plan_monitor.metered.models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredPreferences,
    TokenIslandSummary,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.monitor import MeteredMonitor
from token_plan_monitor.metered.reconcile_cache import ReconcileCache
from token_plan_monitor.metered.state_builder import compute_rebuilt_state, run_incremental_rebuild
from token_plan_monitor.metered.token_stats import build_token_island_summary
from token_plan_monitor.ui_tk import aa_text, motion, tk_surfaces, ui_lifecycle
from token_plan_monitor.ui_tk import window_chrome as wc_mod
from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow
from token_plan_monitor.ui_tk.window_chrome import WindowChrome


def _make_log_event(event_id: str, account_id: str, ts: datetime, tokens: int = 100) -> MeteredLedgerEvent:
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=account_id,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model="claude-sonnet-4-6",
        usage=TokenUsageBreakdown(input_tokens=tokens, output_tokens=50, requests=1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )


# ---------------------------------------------------------------------------
# T1: Synthetic log 5 accounts >= 95% ReconcileCache hit rate & equivalence
# ---------------------------------------------------------------------------


def test_t1_synthetic_log_accounts_reconcile_cache_hit_rate_and_equivalence() -> None:
    base_now = datetime(2026, 12, 15, 10, 0, 5, tzinfo=UTC)
    log_ids = (
        CLAUDE_LOG_ACCOUNT_ID,
        CODEX_LOG_ACCOUNT_ID,
        ANTIGRAVITY_LOG_ACCOUNT_ID,
        MIMOCODE_LOG_ACCOUNT_ID,
        OPENCODE_LOG_ACCOUNT_ID,
    )
    events = [
        _make_log_event(f"ev-{i}", aid, base_now - timedelta(minutes=10 - i))
        for i, aid in enumerate(log_ids)
    ]
    prefs = MeteredPreferences(accounts=(), log_reader=MeteredLogReaderConfig(enabled=True))
    memo = ReconcileCache()
    baseline = ReconcileCache(enabled=False)

    for step in range(20):
        now_dt = base_now + timedelta(seconds=step)
        common = dict(
            now_dt=now_dt,
            prefs=prefs,
            events=list(events),
            bills_by_id={},
            balances_by_id={},
            errors_by_id={},
            last_sync_by_id={},
            truncated_by_id={},
            armed_alerts={},
            spike_cooldowns={},
            proxy_running=False,
            proxy_port=18765,
            proxy_error=None,
            revision=step + 1,
            evaluate_alerts=False,
        )
        res_memo = compute_rebuilt_state(reconcile_cache=memo, **common)
        res_base = compute_rebuilt_state(reconcile_cache=baseline, **common)
        assert res_memo == res_base
        for acct_state in res_memo[1].accounts:
            expected_ts = next(e.timestamp for e in events if e.account_id == acct_state.config.account_id)
            assert acct_state.last_synced_at == expected_ts

    total = memo.hits + memo.misses
    assert total == 100
    assert memo.hits / total >= 0.95


def test_t1b_incremental_rebuild_preserves_unchanged_account_tuple_identity() -> None:
    now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    ev_claude = _make_log_event("cl-1", CLAUDE_LOG_ACCOUNT_ID, now - timedelta(minutes=5))
    ev_codex = _make_log_event("cx-1", CODEX_LOG_ACCOUNT_ID, now - timedelta(minutes=4))
    ev_claude_2 = _make_log_event("cl-2", CLAUDE_LOG_ACCOUNT_ID, now - timedelta(seconds=5))
    by_acct = {
        CLAUDE_LOG_ACCOUNT_ID: (ev_claude,),
        CODEX_LOG_ACCOUNT_ID: (ev_codex,),
    }
    snap = {
        "prefs": MeteredPreferences(accounts=(), log_reader=MeteredLogReaderConfig(enabled=True)),
        "events": (ev_claude, ev_codex),
        "events_by_account": dict(by_acct),
        "pending_events": [ev_claude_2],
        "has_rank_upgrade": False,
        "bills_by_id": {},
        "balances_by_id": {},
        "errors_by_id": {},
        "last_sync_by_id": {},
        "truncated_by_id": {},
        "armed_alerts": {},
        "spike_cooldowns": {},
        "proxy_running": False,
        "proxy_port": 18765,
        "proxy_error": None,
        "is_refreshing": False,
        "next_rev": 2,
    }
    run_incremental_rebuild(now_dt=now, snap=snap, evaluate_alerts=False, reconcile_cache=ReconcileCache())
    next_map = snap["next_events_by_account"]
    assert next_map[CODEX_LOG_ACCOUNT_ID] is by_acct[CODEX_LOG_ACCOUNT_ID]
    assert len(next_map[CLAUDE_LOG_ACCOUNT_ID]) == 2


# ---------------------------------------------------------------------------
# T2: log_cursors.json 12s throttle + auto-flush at 12s + forced flush on stop()
# ---------------------------------------------------------------------------


def test_t2_log_cursors_throttled_12s_and_flushed_on_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cursor_path = tmp_path / "log_cursors.json"
    reader = MeteredLogReader(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
        cursor_path=cursor_path,
    )
    saves = 0
    orig_save = reader._save_cursors

    def spy_save() -> None:
        nonlocal saves
        saves += 1
        orig_save()

    monkeypatch.setattr(reader, "_save_cursors", spy_save)

    now_mono = [100.0]
    monkeypatch.setattr(lr_mod.time, "monotonic", lambda: now_mono[0])

    # 10 no-arg commit_cursors() calls within 12s window -> exactly 1 disk flush
    for i in range(10):
        reader._cursors_dirty = True
        now_mono[0] = 100.0 + i * 1.0  # 100.0 .. 109.0 (all < 112.0 after first save)
        reader.commit_cursors()
    assert saves == 1
    assert reader._cursors_dirty is True

    # After 12s elapsed, idle no-arg commit_cursors() flushes automatically
    now_mono[0] = 112.1
    reader.commit_cursors()
    assert saves == 2
    assert reader._cursors_dirty is False
    assert cursor_path.is_file()

    # Dirty again within 12s window; MeteredMonitor.stop() forces flush synchronously
    reader._cursors_dirty = True
    now_mono[0] = 113.0
    storage = Storage(tmp_path / "data")
    mon = MeteredMonitor(storage, log_reader=reader)
    mon.stop()
    assert saves == 3
    assert reader._cursors_dirty is False


# ---------------------------------------------------------------------------
# T3: Real Tk Canvas 2000 updates -> bounded refs, 1:1 _aa_text_photos, destroy cleanup
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Pillow AA text on real Tk Canvas")
def test_t3_aa_text_2000_updates_no_gdi_or_ref_leak(tk_root: tk.Tk) -> None:
    win = tk.Toplevel(tk_root)
    win.withdraw()
    canvas = tk.Canvas(win, width=240, height=48, bg="#FFFFFF", highlightthickness=0)
    canvas.pack()
    win.update_idletasks()
    try:
        refs: list[object] = []
        item_id = aa_text.draw_canvas_text(
            canvas, refs, 10, 24, text="init", font=("Segoe UI", -12), fill="#111111"
        )
        assert len(refs) == 0
        for i in range(2000):
            assert aa_text.update_canvas_text(canvas, refs, item_id, text=f"tok-{i:04d}")
        assert len(refs) == 0
        assert len(canvas._aa_text_photos) == 1
        assert len(aa_text._AA_PHOTO_CACHE[win]) <= 256

        canvas.destroy()
        win.update_idletasks()
        assert len(canvas._aa_text_photos) == 0
        assert len(canvas._aa_text_meta) == 0
    finally:
        if win.winfo_exists():
            win.destroy()
            tk_root.update_idletasks()
    assert win not in aa_text._AA_PHOTO_CACHE


# ---------------------------------------------------------------------------
# T4: MeteredViewState.island_summary populated in background; sync_token_views reuses it
# ---------------------------------------------------------------------------


def test_t4_island_summary_precomputed_and_reused_without_import_cycles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_architecture import test_zero_import_cycles

    test_zero_import_cycles()

    now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    ev = _make_log_event("ev-t4", CLAUDE_LOG_ACCOUNT_ID, now - timedelta(minutes=2), tokens=500)
    prefs = MeteredPreferences(accounts=(), log_reader=MeteredLogReaderConfig(enabled=True))
    _, state, _, _, _ = compute_rebuilt_state(
        now_dt=now,
        prefs=prefs,
        events=[ev],
        bills_by_id={},
        balances_by_id={},
        errors_by_id={},
        last_sync_by_id={},
        truncated_by_id={},
        armed_alerts={},
        spike_cooldowns={},
        proxy_running=False,
        proxy_port=18765,
        proxy_error=None,
        revision=1,
        evaluate_alerts=False,
    )
    assert state.island_summary is not None
    assert state.island_summary == build_token_island_summary(state, now=now)

    build_calls: list[object] = []
    monkeypatch.setattr(
        ui_lifecycle,
        "build_token_island_summary",
        lambda st, **kw: build_calls.append((st, kw)) or build_token_island_summary(st, **kw),
    )

    received: list[object] = []
    island = SimpleNamespace(
        _visible=True,
        update_token_summary=lambda s: received.append(s),
        needs_token_clock_tick=lambda _now=None: True,
    )
    app = SimpleNamespace(
        token_stats_view=None,
        agent_island=island,
        agent_preferences=AgentPreferences(enabled=True, show_floating_island=True),
        _metered_state=state,
        runtime=SimpleNamespace(session_started_at=now - timedelta(hours=1)),
    )
    ui_lifecycle.sync_token_views(app, tick=False)
    assert build_calls == []
    assert received == [state.island_summary]

    # v1.1 S2(a): tick=True reuses precomputed within same-day/decay window,
    # and recomputes on cross-day rollover.
    ui_lifecycle.sync_token_views(app, now=now, tick=True)
    assert len(build_calls) == 0
    ui_lifecycle.sync_token_views(app, now=now + timedelta(days=1), tick=True)
    assert len(build_calls) == 1


# ---------------------------------------------------------------------------
# T5: PulseDriver 15fps cap + collapsed island skips redraw when suffix unchanged
# ---------------------------------------------------------------------------


def test_t5_pulse_frame_ms_and_collapsed_island_skips_redundant_redraw() -> None:
    assert motion._PULSE_FRAME_MS >= 60
    assert motion._PULSE_HIDDEN_POLL_MS == 500

    win = AgentIslandWindow.__new__(AgentIslandWindow)
    win._closed = False
    win._visible = True
    win._expanded = False
    win._dragged = False
    win._dirty_during_drag = False
    win._show_idle = True
    win._last_snapshot = AgentActivitySnapshot()
    s1 = TokenIslandSummary(
        today_total=1200,
        session_total=1200,
        live_tokens_per_min=0,
        recent_delta=0,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.0,
        is_live=False,
        has_data=True,
    )
    s2_same_render = TokenIslandSummary(
        today_total=1205,
        session_total=1205,
        live_tokens_per_min=0,
        recent_delta=0,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.0,
        is_live=False,
        has_data=True,
    )
    s3_live_change = TokenIslandSummary(
        today_total=1205,
        session_total=1205,
        live_tokens_per_min=500,
        recent_delta=5,
        active_model="claude-sonnet-4-6",
        active_model_short="Sonnet 4.6",
        cache_hit_ratio=0.0,
        is_live=True,
        has_data=True,
    )
    win._token_summary = s1
    win._refresh_visible_geometry = MagicMock(return_value=False)
    win._redraw = MagicMock()
    win._sync_pulse = MagicMock()

    win.update_token_summary(s2_same_render)
    assert win._token_summary == s2_same_render
    win._refresh_visible_geometry.assert_not_called()
    win._redraw.assert_not_called()

    win.update_token_summary(s3_live_change)
    assert win._token_summary == s3_live_change
    win._redraw.assert_called_once()


# ---------------------------------------------------------------------------
# T6: Vertical gradient rounded card fast path accuracy & >= 60% speedup
# ---------------------------------------------------------------------------


def test_t6_vertical_gradient_rounded_fast_path_accuracy_and_speedup() -> None:
    tk_surfaces.rounded_image.cache_clear()
    tk_surfaces._render_rounded_direct.cache_clear()

    for w, h, r, outline in (
        (360, 180, 14, "#2A3040"),
        (440, 240, 16, None),
        (320, 150, 12, "#384152"),
    ):
        fast = tk_surfaces.rounded_image(w, h, r, "#1E222B", end_fill="#12161E", outline=outline, shadow=False)
        direct = tk_surfaces._render_rounded_direct(w, h, r, "#1E222B", "#12161E", outline, False)
        diff = ImageChops.difference(fast, direct)
        max_diff = max(hi for _lo, hi in diff.getextrema())
        assert max_diff <= 1, f"max_diff={max_diff} for {(w, h, r, outline)}"

    # Benchmark uncached builds across distinct heights to avoid lru_cache hits
    heights = list(range(200, 212))
    w, r = 460, 16
    tk_surfaces.rounded_image.cache_clear()
    tk_surfaces._render_rounded_direct.cache_clear()
    t0 = time.perf_counter()
    for h in heights:
        tk_surfaces._render_rounded_direct(w, h, r, "#1E222B", "#12161E", "#2A3040", False)
    direct_dt = time.perf_counter() - t0

    tk_surfaces.rounded_image.cache_clear()
    tk_surfaces._render_rounded_direct.cache_clear()
    t1 = time.perf_counter()
    for h in heights:
        tk_surfaces.rounded_image(w, h, r, "#1E222B", end_fill="#12161E", outline="#2A3040", shadow=False)
    fast_dt = time.perf_counter() - t1

    reduction = 1.0 - (fast_dt / max(direct_dt, 1e-9))
    assert reduction >= 0.60, f"Expected >=60% speedup, got {reduction:.1%} (fast={fast_dt:.4f}s, direct={direct_dt:.4f}s)"


# ---------------------------------------------------------------------------
# T7: WindowChrome Win11 DWMWCP_ROUND skips HRGN; Win10 falls back & preserves last_region
# ---------------------------------------------------------------------------


def test_t7_window_chrome_dwm_round_win11_skip_and_win10_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _make_chrome(*, build: int, dwm_rc: int, set_rgn_rc: int) -> tuple[WindowChrome, dict[str, int]]:
        counts = {"create_rgn": 0, "set_rgn": 0, "del_obj": 0, "dwm": 0}
        monkeypatch.setattr(wc_mod, "_win_build_number", lambda: build)
        monkeypatch.setattr(
            wc_mod,
            "load_win32_dll",
            lambda name: SimpleNamespace(
                DwmSetWindowAttribute=lambda *_a: counts.__setitem__("dwm", counts["dwm"] + 1) or dwm_rc
            )
            if name == "dwmapi"
            else None,
        )

        def _get_rect(_hwnd, rect_ptr):
            rect = ctypes.cast(rect_ptr, ctypes.POINTER(wt.RECT)).contents
            rect.left, rect.top, rect.right, rect.bottom = 10, 20, 410, 320
            return 1

        chrome = WindowChrome.__new__(WindowChrome)
        chrome.hwnd = 0x7777
        chrome._corner_radius = 20
        chrome.last_region = None
        chrome._use_dwm_round = chrome._probe_dwm_round(chrome.hwnd)
        chrome._subclassed_hwnd = 0
        chrome.old_proc = 0
        chrome._comctl32 = None
        chrome._bg_brush = 0
        chrome.user = SimpleNamespace(
            IsIconic=lambda _h: 0,
            IsZoomed=lambda _h: 0,
            GetWindowRect=_get_rect,
            SetWindowRgn=lambda _h, _r, _rd: counts.__setitem__("set_rgn", counts["set_rgn"] + 1) or set_rgn_rc,
            DefWindowProcW=lambda *_a: 0,
        )
        chrome.gdi = SimpleNamespace(
            CreateRoundRectRgn=lambda *_a: counts.__setitem__("create_rgn", counts["create_rgn"] + 1) or 999,
            DeleteObject=lambda _o: counts.__setitem__("del_obj", counts["del_obj"] + 1) or 1,
        )
        return chrome, counts

    # Win11 + DwmSetWindowAttribute == 0 -> skips HRGN on WM_SIZE and sync_region
    c11, cnt11 = _make_chrome(build=22621, dwm_rc=0, set_rgn_rc=1)
    assert c11._use_dwm_round is True
    c11._wndproc(c11.hwnd, 0x0005, 0, (300 << 16) | 400)
    c11.sync_region(redraw=False)
    assert cnt11["create_rgn"] == 0
    assert cnt11["set_rgn"] == 0

    # Win10 -> falls back to HRGN; failed SetWindowRgn frees region and leaves last_region unchanged
    c10, cnt10 = _make_chrome(build=19045, dwm_rc=0, set_rgn_rc=1)
    assert c10._use_dwm_round is False
    c10.sync_region(redraw=False)
    assert cnt10["create_rgn"] == 1
    assert cnt10["set_rgn"] == 1
    prev_region = c10.last_region
    assert prev_region == (400, 300, False, 20)

    c10._corner_radius = 24
    c10.user = SimpleNamespace(
        IsIconic=lambda _h: 0,
        IsZoomed=lambda _h: 0,
        GetWindowRect=c10.user.GetWindowRect,
        SetWindowRgn=lambda _h, _r, _rd: cnt10.__setitem__("set_rgn", cnt10["set_rgn"] + 1) or 0,
        DefWindowProcW=lambda *_a: 0,
    )
    c10.sync_region(redraw=False)
    assert cnt10["del_obj"] == 1
    assert c10.last_region == prev_region


# ---------------------------------------------------------------------------
# T8: OrcaDiscoveryCache cooldown skips profile/agy/domain churn; merges incrementally after cooldown
# ---------------------------------------------------------------------------


def test_t8_orca_discovery_cooldown_and_incremental_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    orca_dir = tmp_path / "orca"
    orca_dir.mkdir()
    (orca_dir / "orca-profile-index.json").write_text(json.dumps({"activeProfileId": "p1"}), encoding="utf-8")

    # profile-state.db
    prof_db = orca_dir / "profiles" / "p1" / "profile-state.db"
    prof_db.parent.mkdir(parents=True)
    pconn = sqlite3.connect(prof_db)
    pconn.execute("CREATE TABLE profile_state_documents (domain TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    pconn.execute("INSERT INTO profile_state_documents VALUES ('folderWorkspaces', '[]')")
    pconn.commit()
    pconn.close()

    # agy-sessions
    (orca_dir / "agy-sessions" / "conv1" / "brain").mkdir(parents=True)

    # agent-session-domain.db with updatedAt column
    domain_db = orca_dir / "agent-session-domain.db"
    dconn = sqlite3.connect(domain_db)
    dconn.execute("PRAGMA journal_mode=WAL;")
    dconn.execute(
        "CREATE TABLE agent_session_records ("
        "session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT NOT NULL, updatedAt INTEGER NOT NULL)"
    )
    dconn.execute(
        "INSERT INTO agent_session_records VALUES (?, ?, ?, ?)",
        ("s1", "nat-1", json.dumps({"provider": "claude", "updatedAt": 1000}), 1000),
    )
    dconn.commit()
    dconn.close()

    cache = orca_discovery.OrcaDiscoveryCache(user_data_dir=orca_dir, min_refresh_cooldown_seconds=2.5)
    profile_calls = 0
    agy_calls = 0
    orig_load_prof = orca_discovery.load_profile_workspace_maps
    orig_scan_agy = orca_discovery.OrcaDiscoveryCache._scan_agy_roots

    def spy_prof(path: Path):
        nonlocal profile_calls
        profile_calls += 1
        return orig_load_prof(path)

    def spy_agy(agy_dir: Path):
        nonlocal agy_calls
        agy_calls += 1
        return orig_scan_agy(agy_dir)

    monkeypatch.setattr(orca_discovery, "load_profile_workspace_maps", spy_prof)
    monkeypatch.setattr(orca_discovery.OrcaDiscoveryCache, "_scan_agy_roots", staticmethod(spy_agy))

    _, idx1 = cache.refresh_index(now_mono=100.0)
    assert set(idx1.sessions_by_id) == {"s1"}
    assert profile_calls == 1
    assert agy_calls == 1

    # Mutate domain DB (-wal / mtime)
    dconn = sqlite3.connect(domain_db)
    dconn.execute(
        "INSERT INTO agent_session_records VALUES (?, ?, ?, ?)",
        ("s2", "nat-2", json.dumps({"provider": "codex", "updatedAt": 2000}), 2000),
    )
    dconn.commit()
    dconn.close()
    st = domain_db.stat()
    os.utime(domain_db, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))

    # Within 2.5s cooldown: skip profile, agy, and domain reload
    _, idx_cool = cache.refresh_index(now_mono=101.0)
    assert set(idx_cool.sessions_by_id) == {"s1"}
    assert profile_calls == 1
    assert agy_calls == 1

    # After 2.5s cooldown: incremental merge sees s2 without re-reading profile or agy
    _, idx2 = cache.refresh_index(now_mono=103.0)
    assert set(idx2.sessions_by_id) == {"s1", "s2"}
    assert profile_calls == 1
    assert agy_calls == 1

    # Row deletion triggers fallback full scan
    dconn = sqlite3.connect(domain_db)
    dconn.execute("DELETE FROM agent_session_records WHERE session_id = 's1'")
    dconn.commit()
    dconn.close()
    st2 = domain_db.stat()
    os.utime(domain_db, ns=(st2.st_atime_ns, st2.st_mtime_ns + 5_000_000))

    _, idx3 = cache.refresh_index(now_mono=106.0)
    assert set(idx3.sessions_by_id) == {"s2"}


# ---------------------------------------------------------------------------
# T9: candidate_exes_for / candidate_markers_for pruning + language_server guard
# ---------------------------------------------------------------------------


def test_t9_candidate_exes_pruning_by_enabled_agents_and_custom() -> None:
    assert detector.candidate_exes_for(None) == detector._CANDIDATE_WIN_EXES
    assert detector.candidate_markers_for(None) == detector._CANDIDATE_CMDLINE_MARKERS

    ide_only = AgentPreferences(enabled_agents=("cursor",), custom_agents=())
    ide_exes = detector.candidate_exes_for(ide_only)
    assert "cursor" in ide_exes
    assert "claude" not in ide_exes
    assert "node" not in ide_exes
    assert "python" not in ide_exes
    assert "language_server" not in ide_exes
    ide_markers = detector.candidate_markers_for(ide_only)
    assert "cursor" in ide_markers and "claude" not in ide_markers

    script_only = AgentPreferences(enabled_agents=("claude_code",), custom_agents=())
    script_exes = detector.candidate_exes_for(script_only)
    assert "claude" in script_exes and "node" in script_exes
    assert "cursor" not in script_exes and "language_server" not in script_exes

    custom_only = AgentPreferences(
        enabled_agents=(),
        custom_agents=(CustomAgentSpec(agent_id="custom:mybot", label="MyBot", pattern="mybot --serve"),),
    )
    custom_exes = detector.candidate_exes_for(custom_only)
    assert "mybot" in custom_exes and "python" in custom_exes
    assert "claude" not in custom_exes

    if sys.platform == "win32":
        entries = [(901, 1, "language_server_windows_x64.exe")]

        class _FakeK32:
            def __init__(self) -> None:
                self._i = 0

            def CreateToolhelp32Snapshot(self, _f, _p):
                return 1

            def Process32FirstW(self, _h, ref):
                self._i = 0
                return self._fill(ref)

            def Process32NextW(self, _h, ref):
                self._i += 1
                return self._fill(ref)

            def _fill(self, ref):
                if self._i >= len(entries):
                    return 0
                pid, ppid, exe = entries[self._i]
                ent = ref._obj
                ent.th32ProcessID = pid
                ent.th32ParentProcessID = ppid
                ent.szExeFile = exe
                return 1

            def CloseHandle(self, _h):
                return 1

        queried: list[int] = []
        orig_apis = process_utils._get_win32_process_apis
        orig_det = process_utils._read_windows_process_details
        try:
            process_utils._get_win32_process_apis = lambda: (_FakeK32(), None)
            process_utils._read_windows_process_details = (
                lambda _k, _n, pid, **_kw: queried.append(pid) or (0.0, None, False)
            )
            process_utils.sample_processes_windows(candidate_exes=frozenset({"claude"}))
            assert queried == []
            process_utils.sample_processes_windows(candidate_exes=frozenset({"language_server"}))
            assert queried == [901]
        finally:
            process_utils._get_win32_process_apis = orig_apis
            process_utils._read_windows_process_details = orig_det


# ---------------------------------------------------------------------------
# T10: Hermes 20 sessions executes messages SQL exactly once & never reads content
# ---------------------------------------------------------------------------


def test_t10_hermes_20_sessions_single_messages_sql_without_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "state.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE sessions ("
        "id TEXT PRIMARY KEY, source TEXT, parent_session_id TEXT, started_at REAL, "
        "ended_at REAL, end_reason TEXT, cwd TEXT, last_activity_at REAL)"
    )
    conn.execute(
        "CREATE TABLE messages ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT, "
        "tool_name TEXT, finish_reason TEXT, timestamp REAL, content TEXT)"
    )
    base_ts = 1_760_000_000.0
    for i in range(20):
        sid = f"hermes-s-{i:02d}"
        conn.execute(
            "INSERT INTO sessions VALUES (?, 'cli', '', ?, NULL, '', '/tmp/proj', ?)",
            (sid, base_ts + i, base_ts + i + 10.0),
        )
        conn.execute(
            "INSERT INTO messages (session_id, role, tool_name, finish_reason, timestamp, content) "
            "VALUES (?, 'user', NULL, NULL, ?, 'SECRET PROMPT DO NOT READ')",
            (sid, base_ts + i + 1.0),
        )
        conn.execute(
            "INSERT INTO messages (session_id, role, tool_name, finish_reason, timestamp, content) "
            "VALUES (?, 'assistant', ?, 'tool_calls', ?, 'SECRET REPLY DO NOT READ')",
            (sid, f"tool_{i}", base_ts + i + 5.0),
        )
    conn.commit()
    conn.close()

    executed_sqls: list[str] = []
    orig_open = extra_watchers.open_sqlite_readonly

    class _TracingConn:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def execute(self, sql: str, *args, **kwargs):
            executed_sqls.append(sql)
            return self._inner.execute(sql, *args, **kwargs)

        def close(self) -> None:
            self._inner.close()

    monkeypatch.setattr(
        extra_watchers,
        "open_sqlite_readonly",
        lambda p: _TracingConn(c) if (c := orig_open(p)) is not None else None,
    )

    snap = extra_watchers._read_hermes_db(db_path)
    assert snap is not None
    assert len(snap.sessions) == 20
    msg_queries = [s for s in executed_sqls if "FROM messages" in s]
    assert len(msg_queries) == 1
    assert all("content" not in s.lower() for s in msg_queries)
    by_sid = {s.session_id: s for s in snap.sessions}
    for i in range(20):
        row = by_sid[f"hermes-s-{i:02d}"]
        assert row.msg_role == "assistant"
        assert row.msg_tool_name == f"tool_{i}"
        assert row.msg_finish_reason == "tool_calls"


# ---------------------------------------------------------------------------
# T11: 50 cold Antigravity transcripts -> poll #2 calls is_unsafe_path O(1) times
# ---------------------------------------------------------------------------


def test_t11_cold_antigravity_transcripts_skip_per_file_is_unsafe_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agy_root = tmp_path / "agy_brain"
    agy_root.mkdir()
    cold_wall = time.time() - (agent_log_common.MtimeDirCache.COLD_AGE_SECONDS + 7200.0)
    cold_ns = int(cold_wall * 1_000_000_000)

    sample_line = json.dumps({
        "type": "usage",
        "timestamp": "2026-12-10T10:00:00Z",
        "model": "gemini-2.5-pro",
        "usage": {"input_tokens": 10, "output_tokens": 5},
    })
    transcripts: list[Path] = []
    for i in range(50):
        tr = agy_root / f"conv-{i:02d}" / ".system_generated" / "logs" / "transcript.jsonl"
        tr.parent.mkdir(parents=True)
        tr.write_text(sample_line + "\n", encoding="utf-8")
        os.utime(tr, ns=(cold_ns, cold_ns))
        transcripts.append(tr)

    reader = MeteredLogReader(
        claude_root=tmp_path / "empty_claude",
        codex_root=tmp_path / "empty_codex",
        antigravity_root=agy_root,
    )
    cfg = MeteredLogReaderConfig(
        enabled=True,
        claude_enabled=False,
        codex_enabled=False,
        antigravity_enabled=True,
        mimocode_enabled=False,
        opencode_enabled=False,
        orca_enabled=False,
    )

    # Warm pass: populates _dir_cache and _cold_agy_stats
    reader.poll(cfg, commit=False)
    assert len(reader._cold_agy_stats) == 50

    unsafe_calls: list[Path] = []
    orig_unsafe = lr_mod.is_unsafe_path

    def spy_unsafe(path: Path) -> bool:
        unsafe_calls.append(path)
        return orig_unsafe(path)

    monkeypatch.setattr(lr_mod, "is_unsafe_path", spy_unsafe)

    # 2nd poll on cold files: O(1) is_unsafe_path calls (only root check, zero per-file checks)
    reader.poll(cfg, commit=False)
    assert len(unsafe_calls) <= 1, f"Expected O(1) is_unsafe_path calls, got {len(unsafe_calls)}"
