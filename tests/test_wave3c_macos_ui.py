"""Targeted tests for Wave 3C macOS UI fixes, lifecycle, and deduplication."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from tests.test_macos import fake_cocoa  # noqa: F401


class _MemKeyring:
    def __init__(self):
        self._data = {}

    def get_password(self, service, account):
        return self._data.get((service, account))

    def set_password(self, service, account, password):
        self._data[(service, account)] = password

    def delete_password(self, service, account):
        self._data.pop((service, account), None)


def _make_ui(tmp_path):
    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.macos.ui import MonitorUI

    mon = SimpleNamespace(
        get_state=lambda: MonitorViewState(),
        refresh_if_due=lambda: None,
        request_refresh=lambda: None,
        stop=lambda: None,
        on_state=None,
        notifier=None,
    )
    storage = Storage(tmp_path, _MemKeyring())
    return MonitorUI(mon, storage)


def test_details_metered_picks_enabled_proxy_account_and_syncs_refresh(fake_cocoa, tmp_path):  # noqa: F811
    from token_plan_monitor.macos.widgets import StatusPill
    from token_plan_monitor.metered.log_reader import CLAUDE_LOG_ACCOUNT_ID
    from token_plan_monitor.metered.models import (
        MeteredAccountConfig,
        MeteredAccountState,
        MeteredViewState,
    )

    ui = _make_ui(tmp_path)
    ui.view_mode = "metered"
    log_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id=CLAUDE_LOG_ACCOUNT_ID, provider="deepseek", label="Claude Log", enabled=True),
    )
    disabled_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id="ds-off", provider="deepseek", label="DS Off", enabled=False),
    )
    enabled_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id="ds-live", provider="deepseek", label="DS Live", enabled=True),
    )
    ui.metered_state = MeteredViewState(
        accounts=(log_acct, disabled_acct, enabled_acct),
        proxy_running=True,
        proxy_port=18923,
        is_refreshing=True,
    )
    ui.show_details()
    assert ui.primary_button.title() == "正在刷新…"
    assert ui.primary_button.isEnabled() is False

    doc = ui.details_scroll.documentView()
    copy_urls = [
        getattr(v, "_copy_text", None)
        for v in doc.subviews()
        if hasattr(v, "_copy_text") and isinstance(getattr(v, "_copy_text", None), str) and "/p/" in v._copy_text
    ]
    assert copy_urls == ["http://127.0.0.1:18923/p/ds-live"]

    pills = [v for v in doc.subviews() if isinstance(v, StatusPill)]
    assert pills and all(p.frame().size.height == 20 for p in pills)


def test_close_history_uses_perform_close(fake_cocoa, tmp_path):  # noqa: F811
    from token_plan_monitor.macos.details_plans import dispatch_macos_command

    ui = _make_ui(tmp_path)
    closed = []
    ui.history = SimpleNamespace(performClose_=lambda sender: closed.append(sender))
    dispatch_macos_command(ui, "close-history")
    assert closed == [None]


def test_agent_details_clock_preserves_waiting_for_subagents_and_renders_multiple_orphans(fake_cocoa):  # noqa: F811
    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
    from token_plan_monitor.macos.agent_details import AgentDetailsController

    now = datetime(2026, 12, 10, 8, 0, 0, tzinfo=UTC)
    host = SimpleNamespace(
        details=SimpleNamespace(isVisible=lambda: True),
        actions=SimpleNamespace(),
        collapsed_agent_groups=set(),
        _details_agent_indicators=[],
        _details_document_pills=[],
        agent_snapshot=AgentActivitySnapshot(
            sessions=(
                AgentSession(
                    session_key="hook:claude_code:p1",
                    agent_id="claude_code",
                    label="Claude Code",
                    phase="idle",
                    source="hook",
                    started_at=now - timedelta(seconds=10),
                ),
                AgentSession(
                    session_key="hook:claude_code:p1:sub1",
                    agent_id="claude_code",
                    label="Claude Code",
                    phase="running",
                    is_subagent=True,
                    parent_session_id="p1",
                    subagent_id="sub1",
                    subagent_type="Explore",
                    source="hook",
                    started_at=now - timedelta(seconds=5),
                ),
                AgentSession(
                    session_key="hook:claude_code:orphan1",
                    agent_id="claude_code",
                    label="Claude Code",
                    phase="running",
                    is_subagent=True,
                    subagent_id="o1",
                    subagent_type="Plan",
                    source="hook",
                    started_at=now - timedelta(seconds=5),
                ),
                AgentSession(
                    session_key="hook:claude_code:orphan2",
                    agent_id="claude_code",
                    label="Claude Code",
                    phase="running",
                    is_subagent=True,
                    subagent_id="o2",
                    subagent_type="Search",
                    source="hook",
                    started_at=now - timedelta(seconds=5),
                ),
            ),
        ),
    )
    ctrl = AgentDetailsController(host)
    content = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 456, 500))
    ctrl._render_details_agents_section(content, 10, 456, 408)
    assert len(host._details_agent_meta_bindings) == 4
    ctrl.refresh_agent_details_clock(now=now + timedelta(seconds=30))
    assert len(host._details_agent_waiting_labels) == 1
    texts = [str(lbl.stringValue()) for lbl, _ in host._details_agent_meta_bindings]
    assert any("Hook" in t for t in texts)


def test_agent_island_secondary_snap_persists_coords_and_ctrl_click(fake_cocoa):  # noqa: F811
    from token_plan_monitor.macos.agent_island_notch import (
        extract_screen_metrics,
        resolve_island_screen,
        screen_display_key,
    )
    from token_plan_monitor.macos.agent_island_view import AgentIslandView

    primary = SimpleNamespace(
        localizedName=lambda: "Primary",
        deviceDescription=lambda: {"NSScreenNumber": 1},
        frame=lambda: fake_cocoa.Rect(0.0, 0.0, 1440.0, 900.0),
        visibleFrame=lambda: fake_cocoa.Rect(0.0, 0.0, 1440.0, 875.0),
    )
    secondary = SimpleNamespace(
        localizedName=lambda: "Secondary",
        deviceDescription=lambda: {"NSScreenNumber": 2},
        frame=lambda: fake_cocoa.Rect(1920.0, 0.0, 1440.0, 1080.0),
        visibleFrame=lambda: fake_cocoa.Rect(1920.0, 0.0, 1440.0, 1055.0),
    )
    m1 = extract_screen_metrics(primary)
    m2 = extract_screen_metrics(secondary)
    chosen = resolve_island_screen([m1, m2], screen_display_key(m2))
    assert chosen == m2

    view = AgentIslandView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 260, 32))
    right_clicks = []
    view.rightMouseDown_ = lambda ev: right_clicks.append(ev)
    ctrl_event = SimpleNamespace(
        modifierFlags=lambda: fake_cocoa.A.NSEventModifierFlagControl,
        locationInWindow=lambda: fake_cocoa.F.NSMakePoint(10, 10),
    )
    view.mouseDown_(ctrl_event)
    assert len(right_clicks) == 1


def test_agent_widgets_drag_forwarding_and_window_views_none_owner(fake_cocoa):  # noqa: F811
    from token_plan_monitor.macos.agent_widgets import AgentChipView, AgentStripView
    from token_plan_monitor.macos.window_views import CardPanel, CardView

    panel = CardPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        fake_cocoa.Rect(0, 0, 320, 138), 0, 0, False,
    )
    panel.owner = None
    panel.cancelOperation_(None)

    card_view = CardView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 320, 138))
    card_view.owner = None
    fake_cocoa.A.NSView.resizeSubviewsWithOldSize_ = lambda self, s: None
    card_view.resizeSubviewsWithOldSize_(fake_cocoa.F.NSMakeSize(320, 138))
    card_view.rightMouseDown_(SimpleNamespace())

    forwarded = []
    parent = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 320, 138))
    parent.mouseDown_ = lambda e: forwarded.append("down")
    parent.mouseDragged_ = lambda e: forwarded.append("drag")
    parent.mouseUp_ = lambda e: forwarded.append("up")
    strip = AgentStripView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 280, 24))
    parent.addSubview_(strip)
    chip = AgentChipView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 90, 22))
    strip.addSubview_(chip)

    clicked = []
    chip._on_click = lambda: clicked.append(True)
    chip.mouseDown_(SimpleNamespace(modifierFlags=lambda: 0, locationInWindow=lambda: fake_cocoa.F.NSMakePoint(10, 10)))
    chip.mouseDragged_(SimpleNamespace(locationInWindow=lambda: fake_cocoa.F.NSMakePoint(30, 10)))
    chip.mouseUp_(SimpleNamespace(locationInWindow=lambda: fake_cocoa.F.NSMakePoint(30, 10)))
    assert forwarded == ["down", "drag", "up"]
    assert clicked == []


def test_card_unexpanded_y_persistence_and_stacked_sliding_window(fake_cocoa, tmp_path):  # noqa: F811
    from token_plan_monitor.agent.activity import AgentActivitySnapshot
    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig

    ui = _make_ui(tmp_path)
    ui.create_card()
    ui.preferences = replace(ui.preferences, x=100, y=200, width=320, height=138)
    ui.card.setFrame_display_(fake_cocoa.Rect(100, 200, 320, 138), False)
    ui._card_show_agents = True
    ui.position_card(animate=False)
    assert ui.preferences.y == 200

    items = tuple(
        MonitorViewState(
            provider="volcengine",
            target_id=f"acct-{i}",
            account_label=f"Plan {i}",
            status="ok",
        )
        for i in range(5)
    )
    ui.multi_state = MultiPlanViewState(
        items=items,
        active_target_id="acct-4",
        accounts=tuple(PlanAccountConfig(account_id=f"acct-{i}", provider="volcengine", label=f"Plan {i}") for i in range(5)),
    )
    ui.card_plan_mode = "stacked"
    ui._card_show_agents = False
    ui.agent_snapshot = AgentActivitySnapshot(sessions=())
    ui.render_card()
    shown_ids = [r._target_id for r in ui.card_stacked_rows if not r.isHidden()]
    assert "acct-4" in shown_ids
    assert len(shown_ids) == 4


def test_settings_focus_dedup_theme_preview_and_notifier_close(fake_cocoa, tmp_path):  # noqa: F811
    from token_plan_monitor.macos.notifications import MacNotifier

    ui = _make_ui(tmp_path)
    ui.open_settings("preferences")
    ui.theme_segments.setSelectedSegment_(1)
    ui.preview_appearance_theme()
    assert ui.theme_mode == "dark"
    ui.close_settings()
    assert ui.theme_mode == "system"

    calls = []
    orig_set_focused = ui.field_wells["alert_threshold"].set_focused
    ui.field_wells["alert_threshold"].set_focused = lambda focused: (calls.append(focused), orig_set_focused(focused))
    ui._last_focus_state = None
    ui.refresh_field_focus()
    ui.refresh_field_focus()
    assert len(calls) == 1

    ui.show_settings_page("metered")
    # L1 controls + 3 collapsible section headers when collapsed; expanding all yields >= 24 key views
    total_metered_keys = len(ui.settings_key_order["metered"]) + sum(
        len(sec.key_views) for sec in getattr(ui.settings_body, "_collapsible_sections", ())
    )
    assert total_metered_keys >= 24

    clicks = []
    notifier = MacNotifier(on_click=lambda: clicks.append(True))
    notifier._center = SimpleNamespace(setDelegate_=lambda d: None)
    assert notifier._delegate is not None
    notifier.close()
    assert notifier._delegate is None
    notifier._click_on_main_thread()
    assert clicks == []


def test_metered_chart_y_bounds_and_history_refreshing(fake_cocoa, tmp_path):  # noqa: F811
    from token_plan_monitor.macos.metered_views import MeteredChartView, SegmentedPillView
    from token_plan_monitor.metered.models import MeteredViewState

    pill = SegmentedPillView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 100, 22))
    labels_set = []
    pill._buttons[0].setAccessibilityLabel_ = lambda s: labels_set.append(s)
    pill.configure(("A视图", "B视图"), 0, lambda _i: None)
    assert labels_set == ["切换到A视图视图"]

    chart = MeteredChartView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 300, 140))
    chart.geometry = SimpleNamespace(plot_height=100.0)
    hidden = []
    shown = []
    chart.hide_tooltip = lambda: hidden.append(True)
    chart.show_tooltip_at = lambda x: shown.append(x)
    chart.mouseMoved_(SimpleNamespace(locationInWindow=lambda: fake_cocoa.F.NSMakePoint(80, 120)))
    assert hidden == [True]
    assert shown == []

    ui = _make_ui(tmp_path)
    ui.view_mode = "metered"
    ui.metered_state = MeteredViewState(is_refreshing=True)
    ui.show_history()
    assert ui.history_refresh_button.title() == "正在刷新…"
    assert ui.history_refresh_button.isEnabled() is False
