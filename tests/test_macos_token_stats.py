"""Fake-Cocoa unit tests for macOS Token Usage Statistics UI and Agent Island linkage."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.test_macos import fake_cocoa  # noqa: F401
from tests.test_wave3c_macos_ui import _make_ui


@pytest.fixture(autouse=True)
def _strict_corner_radius(fake_cocoa, monkeypatch):  # noqa: F811
    layer_cls = fake_cocoa.Q.CALayer.layer
    orig = layer_cls.setCornerRadius_

    def _checked(self, r):
        assert isinstance(r, (int, float)), f"cornerRadius must be numeric, got {r!r}"
        return orig(self, r)

    monkeypatch.setattr(layer_cls, "setCornerRadius_", _checked)


def _sample_metered_state(now: datetime | None = None):
    from token_plan_monitor.metered.log_reader import CLAUDE_LOG_ACCOUNT_ID, CODEX_LOG_ACCOUNT_ID
    from token_plan_monitor.metered.models import (
        MeteredAccountConfig,
        MeteredAccountState,
        MeteredLedgerEvent,
        MeteredViewState,
        TokenUsageBreakdown,
    )

    ts = now or datetime.now(UTC)
    ev1 = MeteredLedgerEvent(
        event_id="ev-1",
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider="deepseek",
        timestamp=ts - timedelta(seconds=5),
        model="claude-sonnet-4-20250514",
        usage=TokenUsageBreakdown(
            input_tokens=1200,
            output_tokens=300,
            reasoning_tokens=50,
            cache_read_tokens=800,
            cache_write_tokens=100,
        ),
        estimated_cost=None,
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    ev2 = MeteredLedgerEvent(
        event_id="ev-2",
        account_id=CODEX_LOG_ACCOUNT_ID,
        provider="deepseek",
        timestamp=ts - timedelta(minutes=2),
        model="gpt-5-codex",
        usage=TokenUsageBreakdown(
            input_tokens=500,
            output_tokens=200,
            cache_read_tokens=100,
        ),
        estimated_cost=None,
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    acct1 = MeteredAccountState(
        config=MeteredAccountConfig(account_id=CLAUDE_LOG_ACCOUNT_ID, provider="deepseek", label="Claude Log", enabled=True),
    )
    acct2 = MeteredAccountState(
        config=MeteredAccountConfig(account_id=CODEX_LOG_ACCOUNT_ID, provider="deepseek", label="Codex Log", enabled=True),
    )
    return MeteredViewState(
        accounts=(acct1, acct2),
        events=(ev1, ev2),
        log_reader_active=True,
        proxy_running=False,
    )


def test_macos_token_modules_have_zero_drawrect_or_bezier():
    import ast

    root = Path(__file__).resolve().parent.parent / "src" / "token_plan_monitor" / "macos"
    for name in ("token_stats_views.py", "token_stats_window.py", "agent_island_tokens.py"):
        src = (root / name).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                assert node.name != "drawRect_", f"{name} must not define drawRect_"
            elif isinstance(node, ast.Attribute):
                assert node.attr != "NSBezierPath", f"{name} must not use NSBezierPath"
            elif isinstance(node, ast.Name):
                assert node.id != "NSBezierPath", f"{name} must not use NSBezierPath"


def test_token_stats_views_construct_and_handle_events(fake_cocoa):  # noqa: F811
    from token_plan_monitor.macos.token_stats_views import (
        CacheHitRingView,
        FourSegmentTokenBarView,
        ModelShareBarView,
        TokenModelCardView,
        TokenSparklineView,
    )
    from token_plan_monitor.metered.token_presentation import build_token_stats_view_model
    from token_plan_monitor.metered.token_stats import build_token_stats

    A = fake_cocoa.A
    F = fake_cocoa.F
    state = _sample_metered_state()
    snap = build_token_stats(state, range_key="today")
    vm = build_token_stats_view_model(snap)

    bar = FourSegmentTokenBarView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 300, 8))
    bar.set_segments(vm.global_segments, animate=False)
    bar.updateLayer()
    assert len(bar._seg_layers) >= 3

    selected = []
    share = ModelShareBarView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 300, 32))
    share.set_segments(vm.model_share_segments, on_select=selected.append)
    share.updateLayer()
    assert share._seg_layers
    mid_x = (share._seg_layers[0][2] + share._seg_layers[0][3]) / 2.0
    share.mouseDown_(SimpleNamespace(locationInWindow=lambda: F.NSMakePoint(mid_x, 4.0)))
    assert len(selected) == 1

    spark = TokenSparklineView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 320, 84))
    spark.set_snapshot(snap, mode="dimension")
    spark.updateLayer()
    assert spark._slice_layers
    spark.set_snapshot(snap, mode="model")
    assert spark._slice_layers
    spark.mouseMoved_(SimpleNamespace(locationInWindow=lambda: F.NSMakePoint(310.0, 40.0)))
    spark.mouseExited_(None)

    ring = CacheHitRingView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 36, 36))
    ring.set_ratio(0.0, animate=False)
    assert ring._arc_layer._hidden is True
    ring.set_ratio(0.62, animate=False)
    assert ring._arc_layer._hidden is False
    ring.setFrameSize_(F.NSMakeSize(42, 42))
    ring.updateLayer()
    assert abs(ring._ratio - 0.62) < 1e-6

    card_clicks = []
    card_view = TokenModelCardView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 480, 114))
    card_view.update_model(vm.models[0], width=480.0, on_select=card_clicks.append, animate=False)
    card_view.updateLayer()
    card_view.setFrameSize_(F.NSMakeSize(400.0, 114.0))
    assert card_view._last_width == 400.0
    card_view.mouseDown_(None)
    assert card_clicks == [vm.models[0].model_key]
    assert isinstance(A.NSView, type)

    # Legend click in ModelShareBarView (pt.y > 13.0)
    assert share._legend_rects
    l_key, lx0, ly0, lx1, ly1 = share._legend_rects[0]
    share.mouseDown_(SimpleNamespace(locationInWindow=lambda: F.NSMakePoint((lx0 + lx1) / 2.0, (ly0 + ly1) / 2.0)))
    assert selected[-1] == l_key
    prev_len = len(selected)
    share.mouseDown_(SimpleNamespace(locationInWindow=lambda: F.NSMakePoint(999.0, 22.0)))
    assert len(selected) == prev_len


def test_token_stats_window_controller_lifecycle_and_focus(fake_cocoa, monkeypatch, tmp_path):  # noqa: F811
    F = fake_cocoa.F
    now = datetime.now(UTC)
    ui = _make_ui(tmp_path)
    ui.metered_state = _sample_metered_state(now)

    ui.show_token_stats()
    ctrl = ui.token_stats_ctrl
    assert ui.token_stats_window is not None
    assert len(ctrl._model_cards) == 2
    assert len(ctrl._dim_legend_items) == 5

    # Verify updateLayer() on all window cards passes numeric cornerRadius
    for card, *_ in ctrl._kpi_cards:
        card.updateLayer()
    ctrl._global_card.updateLayer()
    ctrl._empty_card.updateLayer()
    for cv in ctrl._model_cards.values():
        cv.updateLayer()

    first_key = next(iter(ctrl._model_cards))
    ui.focus_token_model(first_key)
    assert ctrl._model_filter == first_key
    assert len(ctrl._model_cards) == 1
    assert not ctrl._clear_focus_btn.isHidden()

    # Re-selecting same model in NSPopUpButton or show_token_stats uses toggle=False
    sel_idx = next(i for i, (k, _) in enumerate(ctrl._model_options) if k == first_key)
    ctrl.select_model_index(sel_idx)
    assert ctrl._model_filter == first_key
    ctrl.show_token_stats(model_filter=first_key)
    assert ctrl._model_filter == first_key

    # Sort popup must not be cleared on re-render
    sort_clears = []
    orig_remove = ctrl._sort_popup.removeAllItems
    monkeypatch.setattr(ctrl._sort_popup, "removeAllItems", lambda: (sort_clears.append(1), orig_remove())[1])
    ctrl.render_token_stats(animate=False, now=now)
    assert sort_clears == []

    ui.focus_token_model(None)
    assert ctrl._model_filter is None
    assert len(ctrl._model_cards) == 2

    # Resize down to 480px min width -> 2x2 KPI grid & no header overlap
    ui.token_stats_root.setFrameSize_(F.NSMakeSize(480.0, 500.0))
    ui.actions.windowDidResize_(SimpleNamespace(object=lambda: ui.token_stats_window))
    kpi_ys = [c[0].frame().origin.y for c in ctrl._kpi_cards]
    assert kpi_ys[2] > kpi_ys[0]
    assert ctrl._model_popup.frame().origin.x + ctrl._model_popup.frame().size.width <= ctrl._source_popup.frame().origin.x
    assert ctrl._source_popup.frame().origin.x + ctrl._source_popup.frame().size.width <= ctrl._sort_popup.frame().origin.x

    ctrl.set_range("7d")
    assert ctrl._range_key == "7d"
    assert ctrl._reset_btn.isHidden()
    ctrl.set_range("session")
    assert not ctrl._reset_btn.isHidden()
    ctrl.reset_token_stats_session()

    # 1s clock decay from LIVE -> 空闲
    ctrl.set_range("today")
    ctrl.render_token_stats(animate=False, now=now)
    assert "LIVE" in ctrl._live_pill._label.stringValue()
    ctrl.refresh_token_stats_clock(now + timedelta(seconds=35))
    assert ctrl._live_pill._label.stringValue() == "空闲"

    # CSV export uses utf-8-sig BOM
    out_csv = tmp_path / "stats.csv"
    fake_panel = SimpleNamespace(
        setNameFieldStringValue_=lambda _v: None,
        setAllowedFileTypes_=lambda _v: None,
        runModal=lambda: getattr(fake_cocoa.A, "NSModalResponseOK", 1),
        URL=lambda: SimpleNamespace(path=lambda: str(out_csv)),
    )
    from token_plan_monitor.macos import token_stats_window as _tsw

    monkeypatch.setattr(_tsw.A, "NSSavePanel", SimpleNamespace(savePanel=lambda: fake_panel))
    monkeypatch.setattr(_tsw, "alert", lambda *a, **kw: None)
    ctrl.export_token_stats_csv()
    raw = out_csv.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert "claude-sonnet-4-20250514" in raw.decode("utf-8-sig")

    ui.save_window_geometry(ui.token_stats_window)
    assert ui.storage.load_window_size("token_stats") is not None


def test_menu_commands_and_first_run_excludes_local_logs(fake_cocoa, monkeypatch, tmp_path):  # noqa: F811
    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState
    from token_plan_monitor.macos.details_plans import build_status_menu, dispatch_macos_command
    from token_plan_monitor.macos.window_views import build_macos_main_menu, cleanup_macos_windows_and_observers
    from token_plan_monitor.metered.log_reader import CLAUDE_LOG_ACCOUNT_ID
    from token_plan_monitor.metered.models import MeteredAccountConfig, MeteredAccountState, MeteredViewState

    ui = _make_ui(tmp_path)
    ui.metered_state = _sample_metered_state()

    menu = build_status_menu(ui)
    cmds = [item.representedObject() for item in menu.itemArray() if hasattr(item, "representedObject")]
    assert "token-stats" in cmds

    monkeypatch.setattr(fake_cocoa.A.NSMenu, "init", lambda self: self.initWithTitle_(""), raising=False)
    build_macos_main_menu(ui)
    dispatch_macos_command(ui, "token-stats")
    assert ui.token_stats_window is not None

    dispatch_macos_command(ui, "island-open-token-model:gpt-5-codex")
    assert ui.token_stats_ctrl._model_filter is not None

    # Onboarding must still trigger when only local log accounts exist and all plans are unconfigured
    ui2 = _make_ui(tmp_path / "u2")
    opened = []
    ui2.settings_ctrl.open_settings = lambda *a, **kw: opened.append(True)
    ui2.multi_state = MultiPlanViewState(items=(MonitorViewState(status="unconfigured"),))
    ui2.metered_state = MeteredViewState(
        accounts=(
            MeteredAccountState(
                config=MeteredAccountConfig(account_id=CLAUDE_LOG_ACCOUNT_ID, provider="deepseek", label="Claude Log", enabled=True),
            ),
        ),
    )
    ui2._maybe_open_first_run_settings()
    assert opened == [True]

    cleanup_macos_windows_and_observers(ui)


def test_agent_island_token_linkage_and_pipeline_subtitle(fake_cocoa, monkeypatch, tmp_path):  # noqa: F811
    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
    from token_plan_monitor.macos.agent_island_tokens import token_signature

    A = fake_cocoa.A
    F = fake_cocoa.F
    monkeypatch.setattr(A, "NSWindowCollectionBehaviorFullScreenAuxiliary", 1, raising=False)
    ui = _make_ui(tmp_path)
    ui.metered_state = _sample_metered_state()
    ui.create_agent_island()

    now = datetime.now(UTC)
    ui.agent_snapshot = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                session_key="s1",
                agent_id="claude",
                label="Claude Code",
                phase="running",
                detail="Editing",
                source="hook",
                started_at=now - timedelta(seconds=10),
            ),
        ),
    )
    ui.render_agent_island(animate=False)
    sig1 = ui._island_render_sig
    assert sig1 is not None
    assert not ui.island_compact_token.isHidden()

    # Expand island and verify direct NSButton subviews on island_content_view
    ui.toggle_agent_island_expanded(True)
    plan = ui._island_layout_plan
    assert ui.island_token_header_btn in ui.island_content_view.subviews()
    assert ui.island_token_header_btn.identifier() == "island-open-tokens"
    visible_rows = [b for b in ui.island_token_row_btns if not b.isHidden()]
    assert len(visible_rows) == 2
    assert all(isinstance(b, A.NSButton) and b in ui.island_content_view.subviews() for b in visible_rows)
    assert visible_rows[0].identifier().startswith("island-open-token-model:")

    # hitTest_ routes clicks to direct NSButton subviews inside active island silhouette
    btn_frame = ui.island_token_header_btn.frame()
    hit = ui.island_view.hitTest_(
        F.NSMakePoint(btn_frame.origin.x + 10.0, btn_frame.origin.y + 5.0)
    )
    assert hit is ui.island_token_header_btn
    assert plan is not None and ui.island_view.hitTest_(F.NSMakePoint(2.0, 2.0)) is None

    # Signature changes when token data changes
    sig_before = token_signature(ui)
    ev3 = _sample_metered_state(now).events[0]
    ui.metered_state = type(ui.metered_state)(
        accounts=ui.metered_state.accounts,
        events=ui.metered_state.events + (type(ev3)(
            event_id="ev-3",
            account_id=ev3.account_id,
            provider=ev3.provider,
            timestamp=now,
            model=ev3.model,
            usage=type(ev3.usage)(input_tokens=999, output_tokens=100),
            estimated_cost=None,
            cache_saved_cost=None,
            currency="USD",
            source="local_log",
        ),),
        log_reader_active=True,
        proxy_running=False,
    )
    assert token_signature(ui) != sig_before

    # 1s clock decay on island clears active dot / +delta when events age out
    ui.render_agent_island(animate=False)
    assert ui._island_token_live is True
    assert "●" in ui.island_token_row_btns[0].accessibilityTitle()
    assert ui.island_token_row_slots[0][1].fill == "ok-dot"
    future_now = now + timedelta(seconds=60)
    from token_plan_monitor.macos import agent_island as _ai
    from token_plan_monitor.macos import agent_island_tokens as _ait

    monkeypatch.setattr(_ai, "datetime", SimpleNamespace(now=lambda _tz=None: future_now))
    monkeypatch.setattr(_ait, "datetime", SimpleNamespace(now=lambda _tz=None: future_now))
    ui.refresh_agent_island_clock()
    assert ui._island_token_live is False
    assert "●" not in ui.island_token_row_btns[0].accessibilityTitle()
    assert ui.island_token_row_slots[0][1].fill == "seam"

    # Pipeline subtitle check
    src = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "token_plan_monitor"
        / "macos"
        / "metered_settings_cards.py"
    ).read_text(encoding="utf-8")
    assert "只读增量解析本机日志（默认开启，均仅本机）" in src
