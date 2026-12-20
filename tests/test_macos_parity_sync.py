"""Targeted regression tests for Waves 1-6 macOS vs Windows parity sync."""
from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS parity tests require real AppKit", allow_module_level=True)

import AppKit as A  # noqa: E402
import Foundation as F  # noqa: E402
import Quartz  # noqa: E402

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession  # noqa: E402
from token_plan_monitor.agent.models import AgentNotificationEvent, AgentPreferences  # noqa: E402
from token_plan_monitor.core.history import HistoryEntry  # noqa: E402
from token_plan_monitor.core.history_chart import build_chart  # noqa: E402
from token_plan_monitor.core.models import (  # noqa: E402
    MonitorViewState,
    QuotaWindow,
    UsageSnapshot,
)
from token_plan_monitor.core.plan_profiles import MultiPlanViewState  # noqa: E402
from token_plan_monitor.core.presentation import quota_display  # noqa: E402
from token_plan_monitor.macos import brand_icons as BI  # noqa: E402
from token_plan_monitor.macos import theme as T  # noqa: E402
from token_plan_monitor.macos.agent_details import AgentDetailsController  # noqa: E402
from token_plan_monitor.macos.agent_island_notch import (  # noqa: E402
    NotchScreenMetrics,
    appkit_origin_to_top_left_pos,
    appkit_rect_to_top_left_work_area,
    compute_notch_layout,
    top_left_pos_to_appkit_origin,
)
from token_plan_monitor.macos.agent_island_tokens import expanded_token_height  # noqa: E402
from token_plan_monitor.macos.card_hover import build_card_hover_preview_data  # noqa: E402
from token_plan_monitor.macos.card_layout import compute_card_header_layout  # noqa: E402
from token_plan_monitor.macos.chart import ChartView, HistoryTableDataSource, parse_sort_key  # noqa: E402
from token_plan_monitor.macos.controller_base import resolve_running_proxy_token  # noqa: E402
from token_plan_monitor.macos.details_quota import render_ring_grid  # noqa: E402
from token_plan_monitor.macos.metered_views import (  # noqa: E402
    MeteredTableDataSource,
    StackedBreakdownBar,
)
from token_plan_monitor.macos.token_stats_views import ModelShareBarView, TokenSparklineView  # noqa: E402
from token_plan_monitor.macos.token_stats_window import TokenStatsWindowController  # noqa: E402
from token_plan_monitor.macos.ui_lifecycle import _metered_structural_sig, update_status_item  # noqa: E402
from token_plan_monitor.metered.models import (  # noqa: E402
    MeteredAccountConfig,
    MeteredViewState,
    ModelCostSummary,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.token_stats import (  # noqa: E402
    TokenActivityBucket,
    TokenDimensionCounts,
    TokenStatsSnapshot,
)


def _agent_session(session_key="s1", agent_id="claude_code", label="Claude Code", phase="running", detail=""):
    return AgentSession(
        agent_id=agent_id,
        label=label,
        phase=phase,
        source="hook",
        session_key=session_key,
        detail=detail,
    )


def test_theme_tokens_light_card_slots_mono_and_layer_scale():
    assert T._surface_fill_color("card-slot") is T.CARD_SLOT
    assert T._surface_fill_color("card-slot-active") is T.CARD_SLOT_ACTIVE
    assert T._surface_fill_color("card-hover") is T.HOVER_PILL
    assert "mono" in T.ROLES and "kpi_hero" in T.ROLES
    assert T.mono_font(12.0) is not None

    root = Quartz.CALayer.layer()
    child = Quartz.CAShapeLayer.layer()
    mask = Quartz.CAShapeLayer.layer()
    child.setMask_(mask)
    root.addSublayer_(child)
    T.apply_layer_scale(root, 2.0)
    assert root.contentsScale() == 2.0
    assert child.contentsScale() == 2.0
    assert mask.contentsScale() == 2.0


def test_details_ring_grid_uses_visible_card_slot_and_borders():
    now = datetime.now(UTC)
    snap = UsageSnapshot(
        plan_type="coding_plan",
        queried_at=now,
        windows=(
            QuotaWindow(kind="five_hour", used_percent=80.0, reset_at=now + timedelta(hours=2)),
            QuotaWindow(kind="weekly", used_percent=20.0, reset_at=now + timedelta(days=3)),
        ),
    )
    disp = quota_display(MonitorViewState(status="ok", snapshot=snap), now)
    parent = A.NSView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 440, 220))
    render_ring_grid(
        parent, 0.0, 0.0, 440.0, disp.readings,
        lowest={"five_hour"}, unit="%", threshold=10.0,
        animate_rings=False, prev_rings={}, new_rings={},
    )
    tiles = [v for v in parent.subviews() if isinstance(v, T.SurfaceView)]
    assert len(tiles) == 2
    assert all(t.fill in ("card-slot", "card-slot-active") for t in tiles)
    assert all(t.border_role in ("hairline", "accent") for t in tiles)


def test_brand_icons_helpers_clear_segment_and_key_first_model_lookup():
    seg = Mock()
    BI.set_segment_brand_icon(seg, 0, None)
    seg.setImage_forSegment_.assert_called_once_with(None, 0)

    icons = BI.token_stats_model_brand_icons([
        ("__all__", "全部模型"),
        ("deepseek-chat", "Ark Code Latest"),
    ])
    assert icons[0] is None
    assert icons[1] == "deepseek"


def test_card_layout_narrow_304pt_degrades_status_to_dot():
    geom = compute_card_header_layout(
        304.0,
        14.0,
        show_pill=True,
        pill_w=64.0,
        show_mode_pill=True,
        mode_w=72.0,
        show_pager=True,
        pager_w=54.0,
        min_title_span=72.0,
    )
    assert geom.status_as_dot is True
    assert geom.title_w >= 64.0


def test_card_hover_gates_agents_and_preserves_footer():
    now = datetime.now(UTC)
    snap = UsageSnapshot(
        plan_type="coding_plan",
        queried_at=now,
        windows=(QuotaWindow(kind="five_hour", used_percent=30.0, reset_at=now + timedelta(hours=3)),),
    )
    state = MonitorViewState(status="ok", snapshot=snap)
    disp = quota_display(state, now)
    agent_snap = AgentActivitySnapshot(
        sessions=(_agent_session(detail="editing"),),
    )
    ui_on = SimpleNamespace(
        view_mode="plan",
        state=state,
        display=disp,
        multi_state=MultiPlanViewState(items=(state,), active_target_id=state.target_id),
        metered_state=MeteredViewState(),
        agent_snapshot=agent_snap,
        agent_preferences=AgentPreferences(enabled=True, show_on_card=True),
    )
    d_on = build_card_hover_preview_data(ui_on)
    assert d_on.agent_chips
    assert d_on.footer == disp.updated
    assert d_on.plan_bars and d_on.plan_bars[0].used_text.startswith("已用 ")

    ui_off = SimpleNamespace(**{**ui_on.__dict__, "agent_preferences": AgentPreferences(enabled=False, show_on_card=True)})
    d_off = build_card_hover_preview_data(ui_off)
    assert not d_off.agent_chips


def test_parse_sort_key_approx_and_missing_always_bottom():
    assert parse_sort_key("≈¥12.50") == parse_sort_key("¥12.50")
    assert parse_sort_key("~42.0%") == parse_sort_key("42.0%")

    rows = [
        SimpleNamespace(queried_at=datetime(2026, 1, 1, 1, tzinfo=UTC), used_percent=0.0, quota=None, used=None),
        SimpleNamespace(queried_at=datetime(2026, 1, 1, 2, tzinfo=UTC), used_percent=20.0, quota=100.0, used=20.0),
        SimpleNamespace(queried_at=datetime(2026, 1, 1, 3, tzinfo=UTC), used_percent=80.0, quota=100.0, used=80.0),
    ]
    ds = HistoryTableDataSource.alloc().initWithRows_columns_(rows, (("time", "时间", 120), ("absolute", "绝对值", 80)))
    table = Mock()
    table.sortDescriptors.return_value = [F.NSSortDescriptor.sortDescriptorWithKey_ascending_("absolute", False)]
    ds.tableView_sortDescriptorsDidChange_(table, [])
    assert [r.used for r in ds._rows] == [80.0, 20.0, None]

    table.sortDescriptors.return_value = [F.NSSortDescriptor.sortDescriptorWithKey_ascending_("absolute", True)]
    ds.tableView_sortDescriptorsDidChange_(table, [])
    assert [r.used for r in ds._rows] == [20.0, 80.0, None]


def test_metered_table_bucket_chronological_sort():
    rows = [
        SimpleNamespace(bucket_label="01:00", source_label="DS", cost_text="¥2.00", tokens_text="2k", cache_text="—"),
        SimpleNamespace(bucket_label="23:00", source_label="DS", cost_text="¥1.00", tokens_text="1k", cache_text="50%"),
        SimpleNamespace(bucket_label="00:00", source_label="DS", cost_text="¥3.00", tokens_text="3k", cache_text="20%"),
    ]
    ds = MeteredTableDataSource.alloc().initWithRows_(rows)
    table = Mock()
    table.sortDescriptors.return_value = [F.NSSortDescriptor.sortDescriptorWithKey_ascending_("bucket", False)]
    ds.tableView_sortDescriptorsDidChange_(table, [])
    assert [r.bucket_label for r in ds.rows] == ["00:00", "23:00", "01:00"]


def test_stacked_breakdown_bar_supports_value_mode_and_segments():
    bar = StackedBreakdownBar.alloc().initWithFrame_(F.NSMakeRect(0, 0, 320, 22))
    rows = (
        ModelCostSummary(
            model="deepseek-chat",
            currency="CNY",
            cost=Decimal("1.50"),
            usage=TokenUsageBreakdown(input_tokens=800, output_tokens=400),
        ),
        ModelCostSummary(
            model="deepseek-reasoner",
            currency="CNY",
            cost=Decimal("0.50"),
            usage=TokenUsageBreakdown(input_tokens=300, output_tokens=100),
        ),
    )
    bar.set_rows(rows, value_mode="tokens")
    assert len(getattr(bar, "_segments", ())) == 2
    assert len(getattr(bar, "_segment_rects", ())) == 2
    assert "75%" in bar._segment_rects[0][1]


def test_chart_threshold_and_endpoint_labels_do_not_overlap():
    now = datetime.now(UTC)
    entries = tuple(
        HistoryEntry(
            queried_at=now - timedelta(hours=3 - i),
            account="0123456789ab",
            plan_type="coding_plan",
            windows=(QuotaWindow(kind="five_hour", used_percent=89.5, reset_at=now + timedelta(hours=2)),),
        )
        for i in range(4)
    )
    geom = build_chart(entries, "five_hour", now=now, range_key="24h", plot_width=360.0, alert_threshold_percent=10)
    view = ChartView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 394, 150))
    view.set_chart(geom, "百分比", animate=False)
    labels = {str(v.identifier()): v.frame() for v in view.subviews() if isinstance(v, A.NSTextField)}
    if "threshold-label" in labels and "endpoint-label" in labels:
        assert not F.NSIntersectsRect(labels["threshold-label"], labels["endpoint-label"])


def test_token_stats_share_bar_sparkline_memo_and_session_reset():
    now = datetime.now(UTC)
    empty_u = TokenDimensionCounts()
    buckets = tuple(
        TokenActivityBucket(
            label=f"{i:02d}:00",
            start_at=now - timedelta(hours=6 - i),
            end_at=now - timedelta(hours=5 - i),
            usage=TokenDimensionCounts(
                input_tokens=100 * (i + 1),
                pure_output_tokens=50 * (i + 1),
                output_tokens=50 * (i + 1),
                cache_read_tokens=20 * (i + 1),
                requests=1,
            ),
            by_model=(),
            is_current=(i == 5),
        )
        for i in range(6)
    )
    base_kw = dict(
        range_key="today",
        source_filter="all",
        model_filter=None,
        sort_key="total",
        session_started_at=now - timedelta(hours=1),
        totals=empty_u,
        all_totals=empty_u,
        models=(),
        all_models=(),
        buckets=buckets,
        live_tokens_per_min=0,
        live_active=False,
        active_model=None,
        recent_delta_tokens=0,
        available_sources=(),
        available_models=(),
        has_any_data=True,
        log_reader_active=True,
        proxy_running=False,
    )
    snap1 = TokenStatsSnapshot(generated_at=now, **base_kw)
    snap2 = TokenStatsSnapshot(generated_at=now + timedelta(seconds=1), **base_kw)

    sp = TokenSparklineView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 360, 84))
    sp.set_snapshot(snap1, mode="dimension", animate=False)
    key1 = sp._last_render_key
    sp.set_snapshot(snap2, mode="dimension", animate=False)
    assert sp._last_render_key == key1

    bar = ModelShareBarView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 420, 48))
    from token_plan_monitor.metered.token_presentation import ModelShareSegmentSpec

    segs = tuple(
        ModelShareSegmentSpec(
            model_key=f"m{i}",
            model=f"m{i}",
            short_label=f"M{i}",
            total_tokens=100,
            ratio=1.0 / 6.0,
            win_color_key="cost_official",
            mac_color_key="cost_official",
            is_focused=False,
        )
        for i in range(6)
    )
    bar.set_segments(segs)
    assert bar.preferred_height(420.0) >= 40.0

    ui_stub = SimpleNamespace(runtime=None, token_stats_window=None, metered_state=MeteredViewState())
    ctrl = TokenStatsWindowController(ui_stub)
    ctrl.reset_token_stats_session()
    assert getattr(ctrl, "_session_started_at", None) is not None


def test_resolve_running_proxy_token_prefers_state_over_monitor():
    mon = Mock()
    mon.get_proxy_token.return_value = "from-monitor"
    ui_state = SimpleNamespace(metered_state=SimpleNamespace(proxy_token="from-state"), metered_monitor=mon)
    assert resolve_running_proxy_token(ui_state) == "from-state"
    mon.get_proxy_token.assert_not_called()

    ui_fallback = SimpleNamespace(metered_state=SimpleNamespace(proxy_token=""), metered_monitor=mon)
    assert resolve_running_proxy_token(ui_fallback) == "from-monitor"


def test_agent_island_coord_conversions_and_empty_token_header():
    primary_h = 1080.0
    wa = appkit_rect_to_top_left_work_area((0.0, 0.0, 1920.0, 1055.0), primary_h)
    assert wa == (0, 25, 1920, 1080)
    tx, ty = appkit_origin_to_top_left_pos(500.0, 600.0, 40.0, primary_h)
    ax, ay = top_left_pos_to_appkit_origin(tx, ty, 40.0, primary_h)
    assert (ax, ay) == (500.0, 600.0)

    wa2 = appkit_rect_to_top_left_work_area((0.0, 1080.0, 1440.0, 875.0), primary_h)
    assert wa2 == (0, -875, 1440, 0)

    metrics = NotchScreenMetrics(
        screen_name="External",
        screen_id=1,
        frame=(0.0, 0.0, 1440.0, 900.0),
        visible_frame=(0.0, 0.0, 1440.0, 875.0),
        has_notch=False,
        notch_width=0.0,
        notch_height=0.0,
        notch_center_x=720.0,
        menu_bar_height=25.0,
        aux_left_width=720.0,
        aux_right_width=720.0,
    )
    docked = compute_notch_layout(
        metrics, "compact",
        left_wing_need=100.0, right_wing_need=80.0, compact_single_need=180.0,
        expanded_content_h=120.0, floating_pos=None, primary_height=900.0,
    )
    assert not docked.is_floating
    assert docked.top_offset > 25.0

    floating = compute_notch_layout(
        metrics, "compact",
        left_wing_need=100.0, right_wing_need=80.0, compact_single_need=180.0,
        expanded_content_h=120.0, floating_pos=(100, 120), primary_height=900.0,
    )
    assert floating.is_floating

    ui_empty = SimpleNamespace(
        metered_state=MeteredViewState(),
        _token_summary=SimpleNamespace(has_data=False, model_rows=()),
    )
    assert expanded_token_height(ui_empty) > 0.0


def test_agent_details_signature_preserves_index_and_tracks_expanded_all():
    snap = AgentActivitySnapshot(
        sessions=(_agent_session(session_key="k1", label="Claude"),),
    )
    s0 = AgentDetailsController._agent_details_signature(snap, set(), enabled=True, expanded_all=False)
    s1 = AgentDetailsController._agent_details_signature(snap, set(), enabled=True, expanded_all=True)
    assert s0[0] is True and s0[1][0][0] == "k1"
    assert s0 != s1


def test_metered_structural_sig_tracks_refreshing_and_accounts():
    acct = SimpleNamespace(config=MeteredAccountConfig(account_id="a1", provider="deepseek", label="DS"))
    st1 = SimpleNamespace(accounts=(acct,), is_refreshing=False, proxy_error=None)
    st2 = SimpleNamespace(accounts=(acct,), is_refreshing=True, proxy_error=None)
    ui = SimpleNamespace(metered_history_account=None, metered_history_metric="cost")
    assert _metered_structural_sig(ui, st1) != _metered_structural_sig(ui, st2)


def test_status_item_gates_disabled_agent_snapshot():
    btn = Mock()
    item = Mock()
    item.button.return_value = btn
    agent_snap = AgentActivitySnapshot(
        sessions=(_agent_session(label="Claude"),),
    )
    import io

    from token_plan_monitor.core.assets import make_tray_icon

    def _real_png(activity="none", tone=None):
        buf = io.BytesIO()
        make_tray_icon(tone or "ok", agent_activity=activity).save(buf, format="PNG")
        b = buf.getvalue()
        return b, len(b)

    ui = SimpleNamespace(
        status_item=item,
        multi_state=MultiPlanViewState(),
        display=quota_display(MonitorViewState()),
        state=MonitorViewState(),
        agent_snapshot=agent_snap,
        agent_preferences=AgentPreferences(enabled=False),
        metered_state=MeteredViewState(),
        _icon_cache={},
        status_image=None,
        icon_data=_real_png,
    )
    update_status_item(ui)
    tooltip = btn.setToolTip_.call_args.args[0]
    assert "Claude" not in tooltip


def test_waiting_approval_notification_is_time_sensitive():
    from token_plan_monitor.macos.notifications import MacNotifier

    notifier = object.__new__(MacNotifier)
    mock_un = Mock()
    mock_un.UNNotificationInterruptionLevelTimeSensitive = "TIME_SENSITIVE"
    notifier._UN = mock_un
    notifier._center = Mock()
    notifier._event_copy = lambda ev: ("Title", "Body")
    notifier._event_request_id = lambda ev: "req-1"
    notifier._log_delivery_error = lambda *a: None
    event = AgentNotificationEvent(
        category="agent_waiting_approval",
        session_key="s1",
        agent_id="claude_code",
        label="Claude Code",
        detail="Needs approval",
    )
    notifier._deliver_un(event)
    content = mock_un.UNMutableNotificationContent.alloc.return_value.init.return_value
    content.setInterruptionLevel_.assert_called_once_with("TIME_SENSITIVE")


def test_redirect_native_stderr_does_not_import_msvcrt_on_darwin(tmp_path):
    from token_plan_monitor import __main__ as main_mod

    log_path = tmp_path / "fatal.log"
    orig_fd = main_mod._ORIG_STDERR_FD
    handle = log_path.open("a", encoding="utf-8", buffering=1)
    try:
        main_mod._redirect_native_stderr(handle)
        assert "msvcrt" not in sys.modules
    finally:
        main_mod._release_previous_fatal_handle(handle)
        main_mod._ORIG_STDERR_FD = orig_fd

